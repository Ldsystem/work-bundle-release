"""Schema-backed structural mechanics for registered orchestration artifacts.

This module reports structural facts and failures.  It does not decide semantic
correctness, evidence sufficiency, qualification, review, or acceptance.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import stat
import string
import sys
import tempfile
from typing import Any, Mapping
from urllib.parse import urlsplit
from urllib.request import url2pathname

import jsonschema
from referencing import Registry, Resource
import yaml


_CATALOG_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "references/assets/orchestration/contract/artifact-family-catalog-v1.schema.json"
)
_ASSETS_ROOT = Path(__file__).resolve().parents[2] / "references/assets"

_JSON_MAPPING_CACHE: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}
_CATALOG_META_VALIDATOR_CACHE: dict[Path, tuple[tuple[int, int], jsonschema.Draft202012Validator]] = {}
_CATALOG_CACHE: dict[Path, tuple[tuple[tuple[Path, int, int], ...], dict[str, Any]]] = {}
_ARTIFACT_VALIDATOR_CACHE: dict[
    tuple[Path, bool],
    tuple[dict[Path, tuple[int, int]], jsonschema.Draft202012Validator],
] = {}


def _stat_pair(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)

DIAGNOSTIC_LIMIT = 20
ALTERNATIVE_LIMIT = 3


def _planning_owner():
    """Load the domain sibling for both CLI families without borrowing core."""
    prior_path = sys.path[:]
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        return importlib.import_module("planning")
    finally:
        sys.path[:] = prior_path


@contextmanager
def _outline_owner():
    """Use the outline sibling while preserving the knowledge CLI's core."""
    directory = Path(__file__).resolve().parent
    owner = sys.modules[__name__]
    core = sys.modules.get("core")
    if (sys.modules.get("artifact_store") is owner and core is not None
            and Path(core.__file__).resolve() == directory / "core.py"):
        yield importlib.import_module("outlines")
        return
    # Follow the existing cross-family scoped import pattern. Both siblings use
    # absolute imports, so retain the caller's bindings throughout the operation.
    names = ("core", "artifact_store", "outlines")
    prior = {name: sys.modules.get(name) for name in names}
    prior_path = sys.path[:]
    try:
        sys.path.insert(0, str(directory))
        for name in names:
            sys.modules.pop(name, None)
        sys.modules["artifact_store"] = owner
        yield importlib.import_module("outlines")
    finally:
        sys.path[:] = prior_path
        for name, module in prior.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


_SAFE_DIAGNOSTIC_CODE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9._-]{0,63}$")


def _build_safe_invocation_diagnostic(diagnostics: list[dict[str, Any]]) -> Any:
    if not diagnostics or not isinstance(diagnostics[0], dict):
        return None
    primary = diagnostics[0]
    code = primary.get("code")
    if not isinstance(code, str) or not _SAFE_DIAGNOSTIC_CODE_RE.fullmatch(code):
        return None
    message: str | None = None
    family = primary.get("family")
    keyword = primary.get("keyword")
    schema_path = primary.get("schema_path")
    # Never include instance_path or raw payload text (could carry unknown caller tokens).
    if (
        isinstance(family, str) and _SAFE_DIAGNOSTIC_CODE_RE.fullmatch(family)
        and isinstance(keyword, str) and _SAFE_DIAGNOSTIC_CODE_RE.fullmatch(keyword)
        and isinstance(schema_path, str)
    ):
        message = f"{family}: {keyword} at schema {schema_path}"
    try:
        scripts_dir = str(Path(__file__).resolve().parents[1])
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from invocation_observation import SafeDiagnostic
        return SafeDiagnostic(code=code, message=message)
    except Exception:
        return None


class ArtifactError(SystemExit):
    """Human failure and structured observations from the same safe result."""

    def __init__(self, message: str, diagnostics: list[dict[str, Any]], *, total: int | None = None,
                 write_effect: str = "rejected", index_effect: str = "not-requested"):
        self.diagnostics = diagnostics
        self.diagnostic = self.diagnostics[0] if self.diagnostics else None
        self.diagnostic_count = len(diagnostics) if total is None else total
        self.write_effect = write_effect
        self.index_effect = index_effect
        self.partial_effect = write_effect == "applied"
        self.invocation_diagnostic = _build_safe_invocation_diagnostic(diagnostics)
        super().__init__(message)


def _safe_text(value: Any, limit: int | None = 120) -> str:
    # Escape terminal controls; never render validation exception messages containing instances.
    return json.dumps(str(value), ensure_ascii=True)[1:-1][:limit]


def _pointer(parts: Any) -> str:
    return "".join("/" + _safe_text(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _instance_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "non-json"


def _safe_expected(value: Any) -> Any:
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, list):
        return [_safe_expected(item) for item in value[:8]]
    if isinstance(value, dict):
        return {"schema_keys": [_safe_text(key) for key in list(value)[:8]]}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return "non-json constraint"


def _schema_diagnostic(policy: Mapping[str, Any], error: jsonschema.ValidationError) -> dict[str, Any]:
    parts = list(error.absolute_path)
    expected = error.validator_value
    if error.validator == "required" and isinstance(error.instance, dict):
        missing = [field for field in expected if field not in error.instance]
        if missing:
            # jsonschema emits one error per field but exposes the entire required list.
            # Match schema-owned names only; never render the exception's payload text.
            expected = next((field for field in missing
                             if error.message == f"{field!r} is a required property"), missing[0])
            parts.append(expected)
    elif error.validator == "additionalProperties" and isinstance(error.instance, dict):
        properties = error.schema.get("properties", {})
        patterns = error.schema.get("patternProperties", {})
        unexpected = sorted(str(key) for key in error.instance if key not in properties
                            and not any(re.search(pattern, str(key)) for pattern in patterns))
        expected = {"additional_properties": error.validator_value,
                    "allowed_properties": [_safe_text(field) for field in list(properties)[:8]]}
        if unexpected:
            parts.append(unexpected[0])
    actual_type = _instance_type(error.instance)
    size = len(error.instance) if isinstance(error.instance, (str, list, dict)) else None
    return {
        "code": f"schema.{error.validator}", "family": policy["name"],
        "schema": policy["schema"]["id"], "instance_path": _pointer(parts),
        "schema_path": _pointer(error.absolute_schema_path), "keyword": error.validator,
        "expected": expected if error.validator == "additionalProperties" else _safe_expected(expected),
        "actual_type": actual_type,
        "excerpt": f"<{actual_type}" + (f" length={size}" if size is not None else "") + ">",
    }


def _validation_diagnostics(policy: Mapping[str, Any], errors: Any) -> dict[str, Any] | None:
    leaves: list[tuple[jsonschema.ValidationError, tuple[int, ...]]] = []

    def flatten(error: jsonschema.ValidationError, branch_counts: tuple[int, ...] = ()) -> None:
        if not error.context:
            leaves.append((error, branch_counts))
            return
        branches: dict[Any, list[jsonschema.ValidationError]] = {}
        for child in error.context:
            branch = child.schema_path[0] if child.schema_path else 0
            branches.setdefault(branch, []).append(child)

        def count(error: jsonschema.ValidationError) -> int:
            return sum(count(child) for child in error.context) if error.context else 1

        for children in branches.values():
            size = sum(count(child) for child in children)
            for child in children:
                flatten(child, (*branch_counts, size))

    for error in errors:
        flatten(error)
    if not leaves:
        return None
    # Longest actual instance path, smallest failing branch, stable schema traversal.
    def rank(item: tuple[jsonschema.ValidationError, tuple[int, ...]]) -> Any:
        error, counts = item
        schema_order = tuple((0, part) if isinstance(part, int) else (1, str(part))
                             for part in error.absolute_schema_path)
        return (-len(error.absolute_path), counts or (1,), schema_order)

    leaves.sort(key=rank)
    selected = _schema_diagnostic(policy, leaves[0][0])
    selected["alternatives"] = [_schema_diagnostic(policy, error)
                                for error, _counts in leaves[1:ALTERNATIVE_LIMIT + 1]]
    selected["alternative_count"] = len(leaves) - 1
    return selected


def _raise_schema(policy: Mapping[str, Any], errors: Any) -> None:
    diagnostic = _validation_diagnostics(policy, errors)
    if diagnostic is not None:
        message = (f"Artifact schema validation failed for {policy['name']}: "
                   f"{diagnostic['instance_path'] or '/'}: {diagnostic['keyword']} "
                   f"expected {json.dumps(diagnostic['expected'], ensure_ascii=True)}; "
                   f"found {diagnostic['actual_type']} (schema {diagnostic['schema_path']})")
        raise ArtifactError(message, [diagnostic])


_SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _MaintainedLoader(_SafeLoader):
    """Safe maintained YAML with date-like orchestration scalars kept as text."""


_MaintainedLoader.yaml_implicit_resolvers = copy.deepcopy(_SafeLoader.yaml_implicit_resolvers)
for _key, _resolvers in list(_MaintainedLoader.yaml_implicit_resolvers.items()):
    _MaintainedLoader.yaml_implicit_resolvers[_key] = [
        resolver for resolver in _resolvers if resolver[0] != "tag:yaml.org,2002:timestamp"
    ]


def _fail(message: str, *, code: str = "artifact.invalid") -> None:
    raise ArtifactError(message, [{"code": code}])


def _yaml_mapping(text: str, *, source: str) -> dict[str, Any]:
    try:
        value = yaml.load(text, Loader=_MaintainedLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        _fail(f"Invalid YAML in {_safe_text(source, 400)}{location}", code="parse.yaml")
    if not isinstance(value, dict):
        _fail(f"Expected a YAML mapping in {source}", code="parse.mapping")
    return value


def read_yaml_mapping(path: Path) -> dict[str, Any]:
    return _yaml_mapping(_read_text(path), source=str(path))


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeError:
        _fail(f"Invalid UTF-8 artifact at {_safe_text(path, 400)}", code="parse.encoding")


def read_markdown_artifact(path: Path) -> tuple[dict[str, Any], str]:
    text = _read_text(path)
    return parse_markdown_artifact(text, source=str(path))


def parse_markdown_artifact(text: str, *, source: str = "content") -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        _fail(f"Missing Markdown front matter: {source}")
    end = text.find("\n---\n", 4)
    if end < 0:
        _fail(f"Unterminated front matter: {source}")
    return _yaml_mapping(text[4:end], source=f"{source} front matter"), text[end + 5 :]


def parse_yaml_mapping(text: str, *, source: str = "content") -> dict[str, Any]:
    return _yaml_mapping(text, source=source)


def parse_yaml_value(text: str, *, source: str = "content") -> Any:
    try:
        return yaml.load(text, Loader=_MaintainedLoader)
    except yaml.YAMLError as exc:
        _fail(f"Invalid YAML in {_safe_text(source, 400)}")


def _json_mapping(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    sig = _stat_pair(resolved)
    if sig is not None:
        cached = _JSON_MAPPING_CACHE.get(resolved)
        if cached is not None and cached[0] == sig:
            return cached[1]
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"Invalid JSON Schema {path}: {exc}")
    if not isinstance(value, dict):
        _fail(f"Expected JSON Schema mapping: {path}")
    if sig is not None:
        _JSON_MAPPING_CACHE[resolved] = (sig, value)
    return value


def _schema_path(catalog_path: Path, policy: Mapping[str, Any]) -> Path:
    raw = str(policy["schema"]["path"])
    candidate = Path(raw)
    if candidate.is_absolute():
        _fail(f"Artifact schema path escapes catalog directory: {raw}")
    resolved = (catalog_path.parent / candidate).resolve()
    catalog_root = catalog_path.parent.resolve()
    if resolved != catalog_root and catalog_root not in resolved.parents:
        _fail(f"Artifact schema path escapes catalog directory: {raw}")
    if not resolved.is_file():
        _fail(f"Artifact schema not found: {resolved}")
    return resolved


def _safe_relative(raw: str, *, label: str, reject_glob: bool = False) -> Path:
    path = Path(raw)
    segments = raw.split("/")
    if (
        path.is_absolute()
        or not raw
        or "\\" in raw
        or any(part in {"", ".", ".."} for part in segments)
        or path.as_posix() != raw
    ):
        _fail(f"{label} is not a canonical relative path: {raw}")
    if reject_glob and any(character in raw for character in "*?[]"):
        _fail(f"{label} contains literal glob syntax: {raw}")
    return path


def load_catalog(catalog_path: Path) -> dict[str, Any]:
    catalog_path = catalog_path.resolve()
    cached_entry = _CATALOG_CACHE.get(catalog_path)
    if cached_entry is not None:
        fingerprints, cached_catalog = cached_entry
        if all(_stat_pair(dep_path) == (mtime_ns, size) for dep_path, mtime_ns, size in fingerprints):
            return copy.deepcopy(cached_catalog)
    deps: dict[Path, tuple[int, int]] = {}
    cat_sig = _stat_pair(catalog_path)
    if cat_sig is not None:
        deps[catalog_path] = cat_sig
    catalog = read_yaml_mapping(catalog_path)
    version = catalog.get("schema_version")
    if type(version) is not int or version not in {1, 2}:
        _fail(f"Unsupported artifact-family catalog schema version: {version}")
    meta_path = _CATALOG_SCHEMA.with_name(f"artifact-family-catalog-v{version}.schema.json").resolve()
    meta_sig = _stat_pair(meta_path)
    if meta_sig is not None:
        deps[meta_path] = meta_sig
    cached_meta = _CATALOG_META_VALIDATOR_CACHE.get(meta_path)
    if cached_meta is not None and meta_sig is not None and cached_meta[0] == meta_sig:
        meta_validator = cached_meta[1]
    else:
        meta_validator = jsonschema.Draft202012Validator(_json_mapping(meta_path))
        if meta_sig is not None:
            _CATALOG_META_VALIDATOR_CACHE[meta_path] = (meta_sig, meta_validator)
    try:
        meta_validator.validate(catalog)
    except jsonschema.ValidationError as exc:
        _fail(f"Invalid artifact-family catalog {catalog_path}: {exc.message}")
    names: set[str] = set()
    for policy in catalog["families"]:
        name = str(policy["name"])
        if name in names:
            _fail(f"Duplicate artifact family: {name}")
        names.add(name)
        binding_names = [str(item["name"]) for item in policy["relationships"]["bindings"]]
        binding_fields = [str(item["field"]) for item in policy["relationships"]["bindings"]]
        if len(binding_names) != len(set(binding_names)) or len(binding_fields) != len(set(binding_fields)):
            _fail(f"Incomplete artifact binding policy for {name}: duplicate name or field")
        variants = family_variants(policy)
        declarations: set[tuple[str, str, str]] = set()
        namespace = set(policy["locator"]["variables"]) - {"id", "state"}
        for variant in variants:
            schema_path = _schema_path(catalog_path, variant)
            s_sig = _stat_pair(schema_path)
            if s_sig is not None:
                deps[schema_path] = s_sig
            artifact_schema = _json_mapping(schema_path)
            expected = str(variant["schema"]["id"])
            if artifact_schema.get("$id") != expected:
                _fail(f"Artifact schema identity mismatch for {name}: "
                      f"expected {expected}, found {artifact_schema.get('$id', '<missing>')}")
            declaration = (str(schema_path), variant["representation"], variant["locator"]["template"])
            if declaration in declarations:
                _fail(f"Duplicate artifact read variant for {name}")
            declarations.add(declaration)
            if set(variant["locator"]["variables"]) - {"id", "state"} != namespace:
                _fail(f"Artifact read variant changes identity namespace for {name}")
            _validate_locator_policy(variant, binding_names)
        states = set(policy["lifecycle"]["states"])
        transitions = policy["lifecycle"]["transitions"]
        if not set(transitions).issubset(states) or any(
            not set(targets).issubset(states) for targets in transitions.values()
        ):
            _fail(f"Incomplete artifact lifecycle policy for {name}: unknown state")
        index = policy["index"]
        if index.get("policy") != "none":
            _safe_relative(
                str(index["path"]),
                label=f"Artifact index policy for {name}",
                reject_glob=True,
            )
            if (
                not set(index["source_states"]).issubset(states)
                or policy["identity"]["field"] not in index["projection"]
            ):
                _fail(f"Incomplete artifact index policy for {name}")
    if len(deps) == len(set(deps)):
        fingerprints = tuple((dep_path, sig[0], sig[1]) for dep_path, sig in sorted(deps.items()))
        _CATALOG_CACHE[catalog_path] = (fingerprints, copy.deepcopy(catalog))
    return catalog


def family_variants(policy: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Expand declared representations while retaining one family authority."""
    inherited = {key: value for key, value in policy.items() if key != "read_variants"}
    return [inherited, *({**inherited, **variant} for variant in policy.get("read_variants", []))]


def _validate_locator_policy(policy: Mapping[str, Any], binding_names: list[str]) -> None:
    name = policy["name"]
    locator_template = str(policy["locator"]["template"])
    _safe_relative(locator_template, label=f"Artifact locator policy for {name}", reject_glob=True)
    parsed_template = list(string.Formatter().parse(locator_template))
    if any(format_spec or conversion for _literal, _field, format_spec, conversion in parsed_template):
        _fail(f"Incomplete artifact locator policy for {name}: formatting is not supported")
    placeholders = {
        field_name for _literal, field_name, _format, _conversion in parsed_template
        if field_name is not None
    }
    locator_variables = set(policy["locator"]["variables"])
    if placeholders != locator_variables:
        _fail(f"Incomplete artifact locator policy for {name}: variables do not match template")
    unsupported = sorted(locator_variables - {"id", "state", *binding_names})
    if unsupported:
        _fail(f"Incomplete artifact locator policy for {name}: unsupported variables: {', '.join(unsupported)}")
    states = set(policy["lifecycle"]["states"])
    if policy["lifecycle"]["authority"] in {"location", "current"}:
        if "id" not in locator_variables:
            _fail(f"Incomplete artifact locator policy for {name}: does not distinguish identity")
        if (len(states) > 1 or any(policy["lifecycle"]["transitions"].values())) and "state" not in locator_variables:
            _fail(f"Incomplete artifact locator policy for {name}: does not distinguish lifecycle state")


def family_policy(catalog: Mapping[str, Any], family: str) -> dict[str, Any]:
    matches = [item for item in catalog.get("families", []) if item.get("name") == family]
    if len(matches) != 1:
        _fail(f"Unregistered artifact family: {family}")
    return dict(matches[0])


def _validated_bindings(
    policy: Mapping[str, Any],
    data: Mapping[str, Any],
    bindings: Mapping[str, str] | None,
    *,
    derive_from_data: bool = False,
) -> dict[str, str]:
    supplied = dict(bindings or {})
    result: dict[str, str] = {}
    definitions = policy["relationships"]["bindings"]
    declared_names = {str(binding["name"]) for binding in definitions}
    unknown = sorted(set(supplied) - declared_names)
    if unknown:
        _fail(f"Unknown artifact binding: {', '.join(unknown)}")
    for binding in definitions:
        name = str(binding["name"])
        field = str(binding["field"])
        actual = data.get(field)
        expected = supplied.get(name)
        if derive_from_data and expected is None and actual is not None:
            expected = str(actual)
        if binding["required"] and expected is None:
            _fail(f"Missing required artifact binding: {name}")
        if expected is not None and str(actual) != str(expected):
            _fail(f"Artifact binding mismatch for {name}", code="binding.mismatch")
        if expected is not None:
            result[name] = str(expected)
    return result


def validate_artifact(
    policy: Mapping[str, Any],
    data: Mapping[str, Any],
    *,
    catalog_path: Path,
    bindings: Mapping[str, str] | None = None,
    derive_bindings: bool = False,
) -> dict[str, str]:
    policy = select_artifact_policy(policy, data, catalog_path=catalog_path)
    _raise_schema(policy, _artifact_validator(catalog_path, policy).iter_errors(dict(data)))
    if policy["name"] == "outline-specification":
        with _outline_owner() as owner:
            owner._structure(data)
    elif policy["name"] in {"agenda", "sprint"}:
        _planning_owner().validate_structure(data)
    return _validated_bindings(
        policy, data, bindings, derive_from_data=derive_bindings
    )


def _artifact_validator(catalog_path: Path, policy: Mapping[str, Any]) -> jsonschema.Draft202012Validator:
    schema_path = _schema_path(catalog_path.resolve(), policy)
    use_format_checker = policy["name"] in {"outline-specification", "agenda", "sprint"}
    cache_key = (schema_path, use_format_checker)
    cached_entry = _ARTIFACT_VALIDATOR_CACHE.get(cache_key)
    if cached_entry is not None:
        dep_stats, cached_validator = cached_entry
        if all(_stat_pair(dep_path) == sig for dep_path, sig in dep_stats.items()):
            return cached_validator

    dep_stats: dict[Path, tuple[int, int]] = {}
    root_sig = _stat_pair(schema_path)
    if root_sig is not None:
        dep_stats[schema_path] = root_sig
    resource = Resource.from_contents(_json_mapping(schema_path))

    def retrieve(uri: str) -> Resource:
        # Resolve from the actual schema file, bounded to maintained toolkit assets.
        parsed = urlsplit(uri)
        if parsed.scheme != "file" or parsed.netloc or parsed.query:
            _fail("Artifact schema reference must name a toolkit-local contract", code="schema.reference")
        path = Path(url2pathname(parsed.path)).resolve()
        if (not path.is_relative_to(_ASSETS_ROOT.resolve())
                or re.fullmatch(r"[a-z0-9-]+\.schema\.json", path.name) is None):
            _fail("Artifact schema reference escapes toolkit assets", code="schema.reference")
        dep_sig = _stat_pair(path)
        if dep_sig is not None:
            dep_stats[path] = dep_sig
        return Resource.from_contents(_json_mapping(path))

    uri = schema_path.as_uri()
    registry = Registry(retrieve=retrieve).with_resource(uri, resource)
    checker = jsonschema.FormatChecker() if use_format_checker else None
    validator = jsonschema.Draft202012Validator(
        {"$schema": "https://json-schema.org/draft/2020-12/schema", "$ref": uri},
        format_checker=checker, registry=registry,
    )
    if root_sig is not None:
        _ARTIFACT_VALIDATOR_CACHE[cache_key] = (dep_stats, validator)
    return validator


def select_artifact_policy(
    policy: Mapping[str, Any], data: Mapping[str, Any], *, catalog_path: Path,
) -> dict[str, Any]:
    """Select one declared schema from the payload, never its requested filename."""
    identity_field = str(policy["identity"]["field"])
    identity = data.get(identity_field)
    if not isinstance(identity, str) or re.fullmatch(str(policy["identity"]["pattern"]), identity) is None:
        diagnostic = {"code": "identity.invalid", "family": policy["name"],
                      "schema": policy["schema"]["id"], "instance_path": _pointer([identity_field]),
                      "keyword": "pattern", "expected": policy["identity"]["pattern"],
                      "actual_type": _instance_type(identity)}
        raise ArtifactError(f"Invalid artifact identity for {identity_field}: expected {diagnostic['expected']}", [diagnostic])
    variants = family_variants(policy)
    if len(variants) == 1:
        return variants[0]
    matches, failures = [], []
    for variant in variants:
        errors = list(_artifact_validator(catalog_path, variant).iter_errors(dict(data)))
        if not errors:
            matches.append(variant)
        else:
            failures.append(_validation_diagnostics(variant, errors))
    if len(matches) > 1:
        _fail(f"Ambiguous artifact schema/representation for {policy['name']}", code="schema.ambiguous")
    if matches:
        return matches[0]
    # Retain the existing actionable leaf diagnostics, including the actual schema.
    failures.sort(key=lambda item: (-len(item["instance_path"].split("/")), item["alternative_count"]))
    diagnostic = failures[0]
    raise ArtifactError(f"Artifact does not match a supported schema for {policy['name']}: "
                        f"{diagnostic['instance_path'] or '/'}: {diagnostic['keyword']}", [diagnostic])


def canonical_artifact_path(
    policy: Mapping[str, Any],
    anchors: Mapping[str, Path],
    *,
    identity: str,
    state: str,
    bindings: Mapping[str, str] | None = None,
) -> Path:
    if re.fullmatch(str(policy["identity"]["pattern"]), identity) is None:
        _fail(f"Invalid artifact identity: {identity}")
    anchor_name = str(policy["anchor"])
    if anchor_name not in anchors:
        _fail(f"Missing artifact anchor: {anchor_name}")
    states = [str(item) for item in policy["lifecycle"]["states"]]
    if state not in states:
        _fail(f"Invalid artifact lifecycle state for {policy['name']}: {state}")
    variables = {"id": identity, "state": state, **dict(bindings or {})}
    declared = set(policy["locator"]["variables"])
    missing = sorted(declared - set(variables))
    if missing:
        _fail(f"Missing artifact locator variables: {', '.join(missing)}")
    try:
        rendered = str(policy["locator"]["template"]).format(**{key: variables[key] for key in declared})
    except (KeyError, ValueError) as exc:
        _fail(f"Invalid artifact locator template for {policy['name']}: {exc}")
    relative = _safe_relative(rendered, label="Artifact locator")
    anchor = Path(anchors[anchor_name]).resolve()
    nominal = anchor / relative
    target = nominal.resolve()
    if target != anchor and anchor not in target.parents:
        _fail(f"Artifact locator escapes anchor: {rendered}")
    if target != nominal:
        _fail(f"Artifact locator uses a symlink: {rendered}", code="location.noncanonical")
    return target


def artifact_locations(
    policy: Mapping[str, Any], anchors: Mapping[str, Path], *, identity: str,
    bindings: Mapping[str, str] | None = None, states: Any = None,
) -> list[dict[str, Any]]:
    """Exact declared locations, with the representation that owns each one."""
    return _group_locations([
        {"policy": variant, "state": str(state), "path": canonical_artifact_path(
            variant, anchors, identity=identity, state=str(state), bindings=bindings)}
        for variant in family_variants(policy)
        for state in (policy["lifecycle"]["states"] if states is None else states)
    ])


def _group_locations(locations: Any) -> list[dict[str, Any]]:
    """Several schema versions may describe one physical record location."""
    grouped: dict[tuple[Path, str], dict[str, Any]] = {}
    for location in locations:
        key = (location["path"], location["state"])
        if key not in grouped:
            grouped[key] = location
        else:
            policy = grouped[key]["policy"]
            variant = {field: location["policy"][field] for field in ("schema", "representation", "locator")}
            grouped[key]["policy"] = {**policy, "read_variants": [*policy.get("read_variants", []), variant]}
    return list(grouped.values())


def serialize_artifact(
    policy: Mapping[str, Any], data: Mapping[str, Any], body: str | None = None
) -> bytes:
    encoded = yaml.safe_dump(dict(data), allow_unicode=True, sort_keys=True)
    if policy["representation"] == "yaml":
        if body not in {None, ""}:
            _fail(f"YAML artifact family does not accept a semantic body: {policy['name']}")
        return encoded.encode("utf-8")
    if policy["representation"] == "markdown-front-matter":
        semantic_body = (body or "").rstrip()
        return (f"---\n{encoded}---\n" + (f"{semantic_body}\n" if semantic_body else "")).encode("utf-8")
    _fail(f"Unsupported artifact representation: {policy['representation']}")


def serialize_markdown_mapping(data: Mapping[str, Any], body: str) -> bytes:
    encoded = yaml.safe_dump(dict(data), allow_unicode=True, sort_keys=False)
    return (f"---\n{encoded}---\n" + body).encode("utf-8")


def atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    if existing_mode is None:
        current_umask = os.umask(0)
        os.umask(current_umask)
        creation_mode = 0o666 & ~current_umask
    else:
        creation_mode = existing_mode
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, creation_mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _read_stored(
    catalog_path: Path,
    policy: Mapping[str, Any],
    path: Path,
    *,
    bindings: Mapping[str, str] | None,
    derive_bindings: bool = False,
) -> tuple[dict[str, Any], str, dict[str, str], dict[str, Any]]:
    observed = _stored_candidates(catalog_path, policy, path, bindings=bindings, derive_bindings=derive_bindings)
    return _one_stored_candidate(observed, path)


def _stored_candidates(
    catalog_path: Path, policy: Mapping[str, Any], path: Path, *,
    bindings: Mapping[str, str] | None, derive_bindings: bool = False,
) -> dict[str, Any]:
    text = _read_text(path)
    observed: dict[str, Any] = {"data": None, "matches": [], "errors": []}
    parsed: dict[str, tuple[dict[str, Any], str]] = {}
    for variant in family_variants(policy):
        try:
            representation = variant["representation"]
            if representation not in parsed:
                parsed[representation] = ((parse_yaml_mapping(text, source=str(path)), "")
                                         if representation == "yaml" else parse_markdown_artifact(text, source=str(path)))
            data, body = parsed[representation]
            observed["data"] = data
            validated = validate_artifact(variant, data, catalog_path=catalog_path, bindings=bindings,
                                          derive_bindings=derive_bindings)
            observed["matches"].append((data, body, validated, variant))
        except (OSError, SystemExit) as exc:
            observed["errors"].append(exc)
    return observed


def _one_stored_candidate(observed: Mapping[str, Any], path: Path) -> tuple[dict, str, dict, dict]:
    if len(observed["matches"]) > 1:
        _fail(f"Ambiguous artifact schema/representation at {path}", code="schema.ambiguous")
    if not observed["matches"]:
        raise observed["errors"][0]
    return observed["matches"][0]


def read_artifact(
    catalog_path: Path,
    family: str,
    anchors: Mapping[str, Path],
    *,
    identity: str,
    state: str,
    bindings: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    catalog_path = catalog_path.resolve()
    policy = family_policy(load_catalog(catalog_path), family)
    locations = artifact_locations(policy, anchors, identity=identity, bindings=bindings)
    occupied = [item for item in locations if item["path"].exists()]
    if len(occupied) > 1:
        raise ArtifactError(f"Ambiguous artifact identity: {identity}", [
            {"code": "identity.duplicate", "path": str(item["path"]), "family": family,
             "schema": item["policy"]["schema"]["id"], "state": item["state"]}
            for item in occupied
        ])
    matches = [item for item in occupied if item["state"] == state and item["path"].is_file()]
    if not matches:
        path = canonical_artifact_path(policy, anchors, identity=identity, state=state, bindings=bindings)
        _fail(f"Artifact not found at canonical location: {path}")
    policy, path = matches[0]["policy"], matches[0]["path"]
    data, body, validated, policy = _read_stored(catalog_path, policy, path, bindings=bindings)
    if family in {"agenda", "sprint"}:
        _planning_owner().validate_workspace(Path(anchors["workspace_root"]), data)
    if str(data[policy["identity"]["field"]]) != identity:
        _fail(f"Artifact identity does not match canonical location: {path}")
    result = _result(
        policy, path, data, validated, state=state, index_effect="none", partial_effect=False
    )
    result["data"] = data
    result["body"] = body
    return result


def _result(
    policy: Mapping[str, Any], path: Path, data: Mapping[str, Any], bindings: Mapping[str, str],
    *, state: str, index_effect: str, partial_effect: bool, digest: str | None = None,
) -> dict[str, Any]:
    return {
        "family": policy["name"],
        "identity": data[policy["identity"]["field"]],
        "path": str(path),
        "schema": policy["schema"]["id"],
        "representation": policy["representation"],
        "state": state,
        "digest": digest if digest is not None else hashlib.sha256(path.read_bytes()).hexdigest(),
        "validated_bindings": dict(bindings),
        "index_effect": index_effect,
        "partial_effect": partial_effect,
    }


def write_artifact(
    catalog_path: Path,
    family: str,
    anchors: Mapping[str, Path],
    data: Mapping[str, Any],
    *,
    state: str,
    bindings: Mapping[str, str] | None = None,
    body: str | None = None,
    rebuild: bool = True,
    expected_digest: str | None = None,
) -> dict[str, Any]:
    catalog_path = catalog_path.resolve()
    family_definition = family_policy(load_catalog(catalog_path), family)
    policy = select_artifact_policy(family_definition, data, catalog_path=catalog_path)
    validated = validate_artifact(policy, data, catalog_path=catalog_path, bindings=bindings)
    identity = str(data[policy["identity"]["field"]])
    path = canonical_artifact_path(policy, anchors, identity=identity, state=state, bindings=validated)
    content = serialize_artifact(policy, data, body)
    # Validate the staged representation before replacing authoritative bytes.
    staged = content.decode("utf-8")
    staged_data = (parse_yaml_mapping(staged) if policy["representation"] == "yaml"
                   else parse_markdown_artifact(staged)[0])
    validate_artifact(policy, staged_data, catalog_path=catalog_path, bindings=validated)
    _check_target_conflicts(catalog_path, family_definition, anchors, path, identity, validated)
    from artifact_presentation import validate_write as validate_presentation_write
    validate_presentation_write(catalog_path, policy, anchors, data, state, validated, path)
    if family == "outline-specification":
        with _outline_owner() as owner:
            owner.validate_outline_write(anchors, data)
    elif family == "specification":
        with _outline_owner() as owner:
            owner.validate_specification_association(anchors, data)
    if state == "archived":
        with _outline_owner() as owner:
            owner.require_archive_allowed(anchors, family, data)
    if family in {"agenda", "sprint"}:
        if state != "active":
            _fail("Planning authoring writes active records; archive through transition", code="planning.archived")
        _planning_owner().validate_write(Path(anchors["workspace_root"]), data, target=path, expected_digest=expected_digest)
    atomic_write_bytes(path, content)
    try:
        intact = path.read_bytes() == content
    except OSError:
        intact = False
    if not intact:
        raise ArtifactError("Artifact was written but its integrity check failed",
                            [{"code": "write.integrity", "path": str(path)}], write_effect="applied")
    index_effect = "not-requested"
    index_diagnostics: list[dict[str, Any]] = []
    diagnostic_count = 0
    if rebuild and policy["index"].get("policy") != "none":
        try:
            rebuild_index(catalog_path, family, anchors)
            index_effect = "rebuilt"
        except (OSError, SystemExit) as exc:
            index_effect = "stale"
            index_path = Path(anchors[str(policy["anchor"])]) / str(policy["index"]["path"])
            index_diagnostics = getattr(exc, "diagnostics", [{"code": "index.io", "path": str(index_path)}])
            diagnostic_count = getattr(exc, "diagnostic_count", len(index_diagnostics))
    result = _result(
        policy, path, staged_data, validated, state=state,
        index_effect=index_effect, partial_effect=index_effect == "stale",
        digest=hashlib.sha256(content).hexdigest(),
    )
    result.update(write_effect="applied", index_diagnostics=index_diagnostics,
                  index_diagnostic_count=diagnostic_count)
    return result


def transition_artifact(
    catalog_path: Path,
    family: str,
    anchors: Mapping[str, Path],
    *,
    identity: str,
    current_state: str,
    target_state: str,
    bindings: Mapping[str, str] | None = None,
    # Internal preflighted group-finalizer context, not a public payload or
    # security token. Ordinary callers must leave this unset.
    group_archive_id: str | None = None,
    expected_digest: str | None = None,
) -> dict[str, Any]:
    catalog_path = catalog_path.resolve()
    family_definition = family_policy(load_catalog(catalog_path), family)
    locations = artifact_locations(family_definition, anchors, identity=identity, bindings=bindings,
                                   states=[current_state])
    occupied = [item for item in locations if item["path"].exists()]
    if len(occupied) > 1:
        _fail(f"Ambiguous artifact source identity: {identity}", code="identity.duplicate")
    if not occupied or not occupied[0]["path"].is_file():
        _fail(f"Artifact source not found: {identity}")
    policy, source = occupied[0]["policy"], occupied[0]["path"]
    data, _body, validated, policy = _read_stored(catalog_path, policy, source, bindings=bindings)
    canonical_source = canonical_artifact_path(
        policy, anchors, identity=str(data[policy["identity"]["field"]]), state=current_state, bindings=validated
    )
    if canonical_source != source:
        _fail(f"Artifact source is in the wrong canonical location: {source}")
    if target_state != current_state:
        for location in artifact_locations(family_definition, anchors, identity=identity, bindings=validated,
                                           states=[target_state]):
            if location["path"].exists():
                _fail(f"Artifact lifecycle destination collision: {location['path']}", code="target.identity-conflict")
    _check_target_conflicts(catalog_path, family_definition, anchors, source, identity, validated)
    if target_state == current_state:
        return _result(policy, source, data, validated, state=current_state, index_effect="none", partial_effect=False)
    allowed = policy["lifecycle"]["transitions"].get(current_state, [])
    if target_state not in allowed:
        _fail(f"Artifact lifecycle transition is not allowed: {current_state} -> {target_state}")
    if target_state == "archived":
        with _outline_owner() as owner:
            owner.require_archive_allowed(anchors, family, data, group_archive_id=group_archive_id)
        if family in {"agenda", "sprint"}:
            _planning_owner().validate_archive(Path(anchors["workspace_root"]), data, source, expected_digest)
    target = canonical_artifact_path(policy, anchors, identity=identity, state=target_state, bindings=validated)
    if target.exists():
        _fail(f"Artifact lifecycle destination collision: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)
    moved, _moved_body, moved_bindings, policy = _read_stored(catalog_path, policy, target, bindings=validated)
    return _result(policy, target, moved, moved_bindings, state=target_state, index_effect="not-rebuilt", partial_effect=False)


def plan_descendants(
    catalog_path: Path, anchors: Mapping[str, Path], plan_ids: set[str],
) -> list[dict[str, Any]]:
    """Resolve every canonical plan-owned record for retention, not acceptance."""
    catalog = load_catalog(catalog_path)
    members: list[dict[str, Any]] = []
    for family in ("phase", "task", "executor-result", "implementation-review",
                   "accepted-task-result", "final-workflow-review"):
        policy = family_policy(catalog, family)
        for plan_id in sorted(plan_ids):
            scoped = copy.deepcopy(policy)
            scoped["locator"]["template"] = policy["locator"]["template"].replace("{plan}", plan_id)
            for item in _scan_candidates(catalog_path, scoped, anchors, policy["lifecycle"]["states"]):
                if "diagnostic" in item:
                    raise ArtifactError("Invalid plan archive member", [item["diagnostic"]])
                if item["data"]["plan_id"] != plan_id:
                    _fail("Archive member has a foreign plan binding")
                members.append({**item, "family": family})
    phases = {(item["data"]["plan_id"], item["data"]["id"]) for item in members if item["family"] == "phase"}
    tasks = {(item["data"]["plan_id"], item["data"]["id"]) for item in members if item["family"] == "task"}
    for item in members:
        data = item["data"]
        if item["family"] == "task" and (data["plan_id"], data["phase_id"]) not in phases:
            _fail("Archive task has no canonical parent phase")
        if item["family"] in {"executor-result", "accepted-task-result", "implementation-review"} and data.get("task_id") is not None:
            if (data["plan_id"], data["task_id"]) not in tasks:
                _fail("Archive record has no canonical parent task")
    return members


def _candidate_pattern(policy: Mapping[str, Any], state: str) -> str:
    template = str(policy["locator"]["template"])
    values = {name: "*" for name in policy["locator"]["variables"]}
    values["state"] = state
    try:
        return template.format(**values)
    except (KeyError, ValueError) as exc:
        _fail(f"Invalid artifact index locator for {policy['name']}: {exc}")


def _scoped_identity(
    policy: Mapping[str, Any], identity: Any, bindings: Mapping[str, Any],
) -> tuple[Any, ...]:
    """Lifecycle states share an identity within the catalog's locator namespace."""
    return (identity, *(bindings.get(item["name"])
                        for item in policy["relationships"]["bindings"]
                        if item["name"] in policy["locator"]["variables"]))


def _scan_candidates(
    catalog_path: Path, policy: Mapping[str, Any], anchors: Mapping[str, Path],
    states: Any, *, replacement: Path | None = None,
) -> list[dict[str, Any]]:
    """Declared catalog discovery only; raw identity remains a fact even if schema fails."""
    anchor = Path(anchors[str(policy["anchor"])]).resolve()
    observations: list[dict[str, Any]] = []
    identities: dict[tuple[Any, ...], dict[str, Any]] = {}
    locations = _group_locations(
        {"policy": variant, "state": str(state), "path": candidate}
        for variant in family_variants(policy) for state in states
        for candidate in sorted(anchor.glob(_candidate_pattern(variant, str(state))))
    )
    for location in locations:
        variant, state, candidate = location["policy"], location["state"], location["path"]
        observation: dict[str, Any] = {"path": candidate, "state": state, "data": None,
                                       "schema": variant["schema"]["id"],
                                       "representation": variant["representation"]}
        observations.append(observation)
        try:
            if candidate.resolve() != candidate.absolute():
                _fail("Artifact discovery candidate uses a symlink", code="location.noncanonical")
            observed = _stored_candidates(catalog_path, variant, candidate, bindings=None, derive_bindings=True)
            observation["data"] = observed["data"]
            if replacement is not None and candidate == replacement:
                continue
            data, _body, bindings, variant = _one_stored_candidate(observed, candidate)
            observation.update(data=data, schema=variant["schema"]["id"], representation=variant["representation"])
            if policy["name"] in {"agenda", "sprint"}:
                _planning_owner().validate_workspace(Path(anchors["workspace_root"]), data)
            identity = str(data[policy["identity"]["field"]])
            expected = canonical_artifact_path(variant, anchors, identity=identity,
                                               state=str(state), bindings=bindings)
            if candidate.resolve() != expected:
                _fail(f"wrong canonical placement: expected {expected}", code="location.noncanonical")
            scoped_identity = _scoped_identity(variant, identity, bindings)
            if scoped_identity in identities:
                prior = identities[scoped_identity]
                prior["diagnostic"] = {"code": "identity.duplicate", "path": str(prior["path"]),
                                       "family": policy["name"], "schema": prior["schema"]}
                _fail(f"duplicate identity: {identity}", code="identity.duplicate")
            identities[scoped_identity] = observation
            observation["bindings"] = bindings
        except (OSError, SystemExit) as exc:
            diagnostic = dict(getattr(exc, "diagnostic", None) or {"code": "read.io"})
            diagnostic.update(path=str(candidate), family=policy["name"], schema=variant["schema"]["id"])
            observation["diagnostic"] = diagnostic
    return observations


def _check_target_conflicts(
    catalog_path: Path, policy: Mapping[str, Any], anchors: Mapping[str, Path],
    target: Path, identity: str, bindings: Mapping[str, str],
) -> None:
    conflicts: list[dict[str, Any]] = []
    occupied_states: set[Path] = set()
    target_identity = _scoped_identity(policy, identity, bindings)
    # These are exact catalog-owned locations, not identities inferred from discovery names.
    for location in artifact_locations(policy, anchors, identity=identity, bindings=bindings):
        candidate, state = location["path"], location["state"]
        if candidate != target and candidate.exists():
            occupied_states.add(candidate)
            conflicts.append({"code": "target.identity-conflict", "path": str(candidate),
                              "family": policy["name"], "schema": location["policy"]["schema"]["id"],
                              "state": str(state)})
    for observation in _scan_candidates(catalog_path, policy, anchors,
                                        policy["lifecycle"]["states"], replacement=target):
        candidate = observation["path"]
        if candidate.resolve() in occupied_states:
            continue
        data = observation["data"]
        if data is None:
            continue  # An unreadable current target can be repaired; unrelated names confer no identity.
        actual = data.get(policy["identity"]["field"])
        actual_bindings = {item["name"]: data.get(item["field"])
                           for item in policy["relationships"]["bindings"]}
        code = None
        if candidate != target and _scoped_identity(policy, actual, actual_bindings) == target_identity:
            code = "target.identity-conflict"
        elif candidate == target:
            if actual is not None and actual != identity:
                code = "target.identity-conflict"
            else:
                for binding in policy["relationships"]["bindings"]:
                    existing = data.get(binding["field"])
                    if existing is not None and existing != bindings.get(binding["name"]):
                        code = "target.binding-conflict"
                        break
        if code:
            conflicts.append({"code": code, "path": str(candidate), "family": policy["name"],
                              "schema": observation["schema"], "state": observation["state"]})
    if conflicts:
        raise ArtifactError("Artifact target conflict: " + "; ".join(
            f"{item['code']} at {_safe_text(item['path'], 400)}" for item in conflicts[:DIAGNOSTIC_LIMIT]), conflicts)


def rebuild_index(
    catalog_path: Path, family: str, anchors: Mapping[str, Path]
) -> dict[str, Any]:
    catalog_path = catalog_path.resolve()
    policy = family_policy(load_catalog(catalog_path), family)
    index_policy = policy["index"]
    if index_policy.get("policy") == "none":
        _fail(f"Artifact family has no index policy: {family}")
    anchor = Path(anchors[str(policy["anchor"])]).resolve()
    observations = _scan_candidates(catalog_path, policy, anchors, index_policy["source_states"])
    diagnostics = [item["diagnostic"] for item in observations if "diagnostic" in item]
    if diagnostics:
        raise ArtifactError("Invalid index candidate(s): " + "; ".join(
            f"{item['code']} at {_safe_text(item['path'], None)}" for item in diagnostics), diagnostics)
    rows = [{field: item["data"][field] for field in index_policy["projection"]} for item in observations]
    rows.sort(key=lambda row: str(row[policy["identity"]["field"]]))
    index_relative = _safe_relative(str(index_policy["path"]), label="Artifact index path")
    target = (anchor / index_relative).resolve()
    if target != anchor and anchor not in target.parents:
        _fail(f"Artifact index path escapes anchor: {index_policy['path']}")
    content = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows).encode("utf-8")
    atomic_write_bytes(target, content)
    return {"path": str(target), "count": len(rows), "digest": hashlib.sha256(content).hexdigest()}
