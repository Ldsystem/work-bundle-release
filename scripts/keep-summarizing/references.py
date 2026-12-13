"""Workspace-local reference observations; canonical records, never indexes."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import re
import sys

import jsonschema
import yaml

from core import FILE_EVIDENCE_TYPES, read_front_matter, skill_root, is_relative_to

def artifact_store():
    """Load the independent catalog owner without colliding with knowledge core."""
    name = "knowledge_artifact_store"
    path = skill_root() / "scripts/orchestration/artifact_store.py"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
    elif Path(module.__file__).resolve() != path.resolve():
        raise ImportError("artifact store module collision")
    return module


CATALOG_PATH = artifact_store().CURRENT_CATALOG_PATH
NOTE_SCHEMA_PATH = skill_root() / "references/assets/keep-summarizing/contract/note-contract-v2.schema.json"


def artifact_location_policies(relative: str) -> list[dict]:
    """Catalog-owned location patterns; never extract an ID from a filename."""
    owner = artifact_store()
    grouped: dict[tuple[str, str, str], dict] = {}
    for policy in owner.load_catalog(CATALOG_PATH)["families"]:
        if policy["anchor"] != "workspace_root":
            continue
        for variant in owner.family_variants(policy):
            for state in variant["lifecycle"]["states"]:
                template = variant["locator"]["template"].replace("{state}", state)
                pattern = re.escape(template)
                for name in variant["locator"]["variables"]:
                    pattern = pattern.replace(re.escape("{" + name + "}"), "[^/]+")
                if re.fullmatch(pattern, relative):
                    key = (policy["name"], variant["representation"], variant["locator"]["template"])
                    if key not in grouped:
                        grouped[key] = copy.deepcopy(variant)
                        grouped[key]["read_variants"] = []
                    else:
                        grouped[key]["read_variants"].append(copy.deepcopy(variant))
                    break
    return list(grouped.values())


def canonical_note_target(knowledge: Path, value: str) -> tuple[Path, dict] | None:
    target = protected_file(workspace_root(knowledge), value)
    if target is None or not target.is_file() or not is_relative_to(target, knowledge / "notes"):
        return None
    try:
        data, _ = read_front_matter(target)
        if data.get("owner") != "keep-summarizing" or not isinstance(data.get("id"), str):
            return None
        from transactions import record_path
        if record_path(knowledge, "note", target.relative_to(knowledge).as_posix(), data) == target:
            return target, data
    except (OSError, ValueError, yaml.YAMLError):
        pass
    return None


def requires_reference_migration(reference: object, knowledge: Path | None = None) -> bool:
    """A path-based identity shape, not a note maturity or meaning verdict."""
    return (isinstance(reference, dict) and isinstance(reference.get("path"), str)
            and (reference.get("type") not in FILE_EVIDENCE_TYPES
                 or bool(artifact_location_policies(reference["path"]))
                 or (knowledge is not None and canonical_note_target(knowledge, reference["path"]) is not None)))


def workspace_root(knowledge: Path) -> Path:
    return knowledge.parent.parent if knowledge.name == "knowledge" and knowledge.parent.name == ".work-bundle" else knowledge


def protected_file(root: Path, value: str) -> Path | None:
    rel = Path(value)
    target = root / rel
    if (not value or rel.is_absolute() or ".." in rel.parts or "credentials" in rel.parts
            or rel.as_posix() != value or not is_relative_to(target, root)
            or any(parent.is_symlink() for parent in [target, *target.parents] if parent != root)):
        return None
    return target


def validate_note_schema(record: dict) -> None:
    schema = json.loads(NOTE_SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(validator.iter_errors(record), key=lambda error: str(list(error.path)))
    if errors:
        error = errors[0]
        location = "/" + "/".join(str(part) for part in error.absolute_path)
        raise ValueError(f"note-contract-v2: {location}: {error.validator}")


def resolve_reference(knowledge: Path, reference: dict, *, catalog_path: Path = CATALOG_PATH) -> dict:
    """Return resolved/missing/ambiguous/invalid, without asserting relevance."""
    observation = {"type": reference.get("type"), "id": reference.get("id")}
    def result(status, code, **facts):
        return {**observation, "status": status, "code": code, **facts}
    kind, identity = reference.get("type"), reference.get("id")
    if not isinstance(kind, str) or not isinstance(identity, str) or not identity:
        return result("invalid", "KS_REFERENCE_SHAPE")
    if kind == "source_note":
        if reference.get("bindings"):
            return result("invalid", "KS_REFERENCE_BINDINGS")
        matches = []
        for path in sorted((knowledge / "notes").glob("**/*.md")):
            if protected_file(knowledge, path.relative_to(knowledge).as_posix()) is None:
                continue
            try:
                data, _ = read_front_matter(path)
            except (OSError, ValueError, yaml.YAMLError):
                continue
            if data.get("id") == identity:
                matches.append(path)
        if len(matches) > 1:
            return result("ambiguous", "KS_REFERENCE_DUPLICATE")
        if not matches:
            return result("missing", "KS_REFERENCE_MISSING")
        path = matches[0]
        if protected_file(knowledge, path.relative_to(knowledge).as_posix()) is None:
            return result("invalid", "KS_REFERENCE_UNSAFE")
        try:
            data, _ = read_front_matter(path)
        except (OSError, ValueError, yaml.YAMLError):
            return result("invalid", "KS_REFERENCE_TARGET")
        if data.get("schema_version", 1) not in (1, 2) or isinstance(data.get("schema_version"), bool):
            return result("invalid", "KS_REFERENCE_VERSION")
        try:
            validate_note_schema({**data, "schema_version": 2})
            from indexes import v3_note_issues
            from transactions import record_path
            if record_path(knowledge, "note", path.relative_to(knowledge).as_posix(), data) != path or v3_note_issues(knowledge, path, data):
                return result("invalid", "KS_REFERENCE_TARGET")
        except ValueError:
            return result("invalid", "KS_REFERENCE_TARGET")
        return result("resolved", None, resolved={"path": str(path), "state": data.get("status")})
    owner = artifact_store()
    try:
        policy = owner.family_policy(owner.load_catalog(catalog_path), kind)
        if policy["anchor"] != "workspace_root":
            return result("invalid", "KS_REFERENCE_FAMILY")
        bindings = reference.get("bindings", {})
        names = {item["name"] for item in policy["relationships"]["bindings"]}
        namespace = set(policy["locator"]["variables"]) - {"state", "id"}
        if (not isinstance(bindings, dict) or not namespace <= set(bindings) or not set(bindings) <= names
                or any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value) for value in bindings.values())
                or not re.fullmatch(policy["identity"]["pattern"], identity)):
            return result("invalid", "KS_REFERENCE_BINDINGS")
        scoped = copy.deepcopy(policy)
        for variant in [scoped, *scoped.get("read_variants", [])]:
            if "locator" in variant:
                for name in namespace:
                    variant["locator"]["template"] = variant["locator"]["template"].replace("{" + name + "}", bindings[name])
        anchors = {"workspace_root": workspace_root(knowledge), "toolkit_root": skill_root()}
        candidates = owner._scan_candidates(catalog_path, scoped, anchors, policy["lifecycle"]["states"])
        matches = [item for item in candidates if isinstance(item.get("data"), dict)
                   and item["data"].get(policy["identity"]["field"]) == identity]
        if len(matches) > 1:
            return result("ambiguous", "KS_REFERENCE_DUPLICATE")
        if not matches:
            for location in owner.artifact_locations(policy, anchors, identity=identity, bindings=bindings):
                if location["path"].exists():
                    return result("invalid", "KS_REFERENCE_TARGET")
            return result("missing", "KS_REFERENCE_MISSING")
        match = matches[0]
        if match.get("diagnostic") or any(match["bindings"].get(name) != value for name, value in bindings.items()):
            return result("invalid", "KS_REFERENCE_TARGET")
        stored = owner.read_artifact(catalog_path, kind, anchors, identity=identity,
                                     state=match["state"], bindings=match["bindings"])
        return result("resolved", None, bindings={name: stored["validated_bindings"][name] for name in namespace},
                      resolved={"path": stored["path"], "state": stored["state"]})
    except (OSError, ValueError, yaml.YAMLError, SystemExit):
        return result("invalid", "KS_REFERENCE_TARGET")


def validate_new_reference(knowledge: Path, reference: dict) -> None:
    if "id" in reference:
        observed = resolve_reference(knowledge, reference)
        if observed["status"] != "resolved":
            raise ValueError(observed["code"])
        return
    if reference["type"] not in FILE_EVIDENCE_TYPES:
        raise ValueError("KS_REFERENCE_ID_REQUIRED")
    target = protected_file(workspace_root(knowledge), reference["path"])
    # A file label cannot turn an orchestration artifact into a source-file ref.
    if target is None or requires_reference_migration(reference, knowledge) or not target.is_file():
        raise ValueError("KS_REFERENCE_FILE_INVALID")


def convert_legacy_reference(knowledge: Path, reference: dict) -> tuple[dict | None, str | None]:
    """Inspect only the declared target, then resolve its parsed identity."""
    if "id" in reference:
        return reference, None
    if reference["type"] in FILE_EVIDENCE_TYPES and not requires_reference_migration(reference, knowledge):
        return reference, None
    root = workspace_root(knowledge)
    value = reference.get("path", "")
    target = protected_file(root, value)
    if reference["type"] == "source_note" and value.startswith("notes/"):
        target = protected_file(knowledge, value)
    if target is None or not target.is_file():
        return None, "KS_REFERENCE_MISSING"
    try:
        note_target = canonical_note_target(knowledge, value)
        if reference["type"] == "source_note" or note_target is not None:
            data = note_target[1] if note_target is not None else read_front_matter(target)[0]
            converted = {"type": "source_note", "id": data.get("id"), "relation": reference["relation"]}
        else:
            owner = artifact_store()
            relative = target.relative_to(root).as_posix()
            matching = artifact_location_policies(relative)
            if len(matching) != 1:
                return None, "KS_REFERENCE_UNREGISTERED"
            policy = matching[0]
            data = owner.read_yaml_mapping(target) if policy["representation"] == "yaml" else owner.read_markdown_artifact(target)[0]
            bindings = owner.validate_artifact(policy, data, catalog_path=CATALOG_PATH, derive_bindings=True)
            namespace = set(policy["locator"]["variables"]) - {"state", "id"}
            converted = {"type": policy["name"], "id": data[policy["identity"]["field"]], "relation": reference["relation"]}
            if namespace:
                converted["bindings"] = {name: bindings[name] for name in sorted(namespace)}
        observed = resolve_reference(knowledge, converted)
        if observed["status"] != "resolved" or Path(observed["resolved"]["path"]).resolve() != target.resolve():
            return None, observed["code"] or "KS_REFERENCE_TARGET"
        return converted, None
    except (OSError, ValueError, yaml.YAMLError, SystemExit):
        return None, "KS_REFERENCE_TARGET"
