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

from core import (
    EVIDENCE_RELATIONS,
    FILE_EVIDENCE_TYPES,
    is_relative_to,
    read_front_matter,
    skill_root,
)

ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
BINDING_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
URL_PATTERN = re.compile(r"^https?://", re.IGNORECASE)

LEGACY_FILE_TYPES = frozenset({
    "test",
    "script",
    "rule",
    "contract",
    "workflow",
    "catalog",
    "design_doc",
    "source_commit",
    "pull_request",
    "review",
})

LEGACY_RELATION_MAP: dict[str, str] = {
    "enforces": "implements",
    "defines": "confirms",
    "locates": "observes",
    "accepts": "validates",
    "references": "confirms",
    "documents": "confirms",
    "supports": "confirms",
    "carries": "implements",
    "refines": "derives_from",
}

PRECATALOG_FAMILY_DIRS: dict[str, tuple[tuple[str, bool], ...]] = {
    "specification": ((".work-bundle/orchestration/spec/archived", False),),
    "root-plan": ((".work-bundle/orchestration/plan/archived", False),),
    "executor-result": ((".work-bundle/orchestration/handoff/executor/archived", False),),
    "implementation-review": (
        (".work-bundle/orchestration/review/implementation/archived", True),
        (".work-bundle/orchestration/reviews", False),
    ),
    "final-workflow-review": ((".work-bundle/orchestration/review/final/archived", False),),
    "outline-specification": ((".work-bundle/orchestration/outline/archived", False),),
}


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
NOTE_SCHEMA_V2_PATH = skill_root() / "references/assets/keep-summarizing/contract/note-contract-v2.schema.json"
NOTE_SCHEMA_V3_PATH = skill_root() / "references/assets/keep-summarizing/contract/note-contract-v3.schema.json"
NOTE_SCHEMA_PATH = NOTE_SCHEMA_V3_PATH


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
    """A path-based or legacy identity shape, not a note maturity or meaning verdict."""
    if not isinstance(reference, dict):
        return False
    if "id" in reference:
        return False
    if isinstance(reference.get("url"), str):
        return True
    path_value = reference.get("path")
    if not isinstance(path_value, str):
        return False
    return (
        reference.get("type") not in FILE_EVIDENCE_TYPES
        or reference.get("relation") not in EVIDENCE_RELATIONS
        or bool(artifact_location_policies(path_value))
        or (knowledge is not None and canonical_note_target(knowledge, path_value) is not None)
    )


def workspace_root(knowledge: Path) -> Path:
    return knowledge.parent.parent if knowledge.name == "knowledge" and knowledge.parent.name == ".work-bundle" else knowledge


def protected_file(root: Path, value: str) -> Path | None:
    if not isinstance(value, str) or not value or URL_PATTERN.match(value):
        return None
    rel = Path(value)
    target = root / rel
    if (
        rel.is_absolute()
        or ".." in rel.parts
        or "credentials" in rel.parts
        or rel.as_posix() != value
        or not is_relative_to(target, root)
        or any(parent.is_symlink() for parent in [target, *target.parents] if parent != root)
    ):
        return None
    return target


def validate_note_schema(record: dict) -> None:
    schema_version = record.get("schema_version")
    if type(schema_version) is int and schema_version == 2:
        schema_path = NOTE_SCHEMA_V2_PATH
        label = "note-contract-v2"
    elif type(schema_version) is int and schema_version == 3:
        schema_path = NOTE_SCHEMA_V3_PATH
        label = "note-contract-v3"
    else:
        raise ValueError(f"unsupported note schema_version: {schema_version!r}")
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = sorted(validator.iter_errors(record), key=lambda error: str(list(error.path)))
    if errors:
        error = errors[0]
        location = "/" + "/".join(str(part) for part in error.absolute_path)
        raise ValueError(f"{label}: {location}: {error.validator}")


def _read_precatalog_record(path: Path) -> dict | None:
    try:
        if path.suffix == ".md":
            data, _ = read_front_matter(path)
            return data if isinstance(data, dict) and data else None
        if path.suffix in {".yaml", ".yml"}:
            from core import KnowledgeLoader
            loaded = yaml.load(path.read_text(encoding="utf-8"), Loader=KnowledgeLoader)
            return loaded if isinstance(loaded, dict) else None
        if path.suffix == ".json":
            loaded = json.loads(path.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, yaml.YAMLError, json.JSONDecodeError):
        return None
    return None


def _precatalog_family_from_path(relative: str, data: dict) -> str | None:
    if relative.startswith(".work-bundle/orchestration/spec/"):
        return "specification"
    if relative.startswith(".work-bundle/orchestration/plan/"):
        return "root-plan"
    if relative.startswith(".work-bundle/orchestration/handoff/executor/") or relative.startswith(".work-bundle/orchestration/result/executor/"):
        return "executor-result"
    if relative.startswith(".work-bundle/orchestration/review/implementation/") or relative.startswith(".work-bundle/orchestration/reviews/"):
        return "implementation-review"
    if relative.startswith(".work-bundle/orchestration/review/final/"):
        return "final-workflow-review"
    if relative.startswith(".work-bundle/orchestration/outline/"):
        return "outline-specification"
    declared = data.get("artifact_type") or data.get("type")
    if isinstance(declared, str) and declared in PRECATALOG_FAMILY_DIRS:
        return declared
    return None


def _precatalog_bindings(family: str, data: dict) -> dict[str, str]:
    related = data.get("related") if isinstance(data.get("related"), dict) else {}
    bindings: dict[str, str] = {}
    if family == "executor-result":
        plan = data.get("plan_id") or related.get("plan") or data.get("related_plan")
        task = data.get("task_id") or related.get("task") or data.get("related_task")
        if isinstance(plan, str) and BINDING_PATTERN.fullmatch(plan):
            bindings["plan"] = plan
        if isinstance(task, str) and BINDING_PATTERN.fullmatch(task):
            bindings["task"] = task
    elif family in {"implementation-review", "final-workflow-review"}:
        plan = data.get("plan_id") or related.get("plan") or data.get("related_plan")
        if isinstance(plan, str) and BINDING_PATTERN.fullmatch(plan):
            bindings["plan"] = plan
    return bindings


def _resolve_precatalog_archived(
    workspace: Path,
    kind: str,
    identity: str,
    bindings: dict[str, str],
) -> dict | None:
    rel_dirs = PRECATALOG_FAMILY_DIRS.get(kind)
    if not rel_dirs:
        return None
    matches: list[tuple[Path, dict[str, str]]] = []
    for rel_dir, recursive in rel_dirs:
        base = protected_file(workspace, rel_dir)
        if base is None or not base.is_dir():
            continue
        candidates = sorted(base.rglob("*")) if recursive else sorted(base.iterdir())
        for candidate in candidates:
            if not candidate.is_file() or candidate.suffix not in {".md", ".yaml", ".yml", ".json"}:
                continue
            rel = candidate.relative_to(workspace).as_posix()
            if protected_file(workspace, rel) is None:
                continue
            data = _read_precatalog_record(candidate)
            if not data or data.get("id") != identity:
                continue
            extracted = _precatalog_bindings(kind, data)
            if any(extracted.get(k) != v for k, v in bindings.items()):
                continue
            matches.append((candidate, extracted))
    if not matches:
        return None
    if len(matches) > 1:
        return {"status": "ambiguous", "code": "KS_REFERENCE_DUPLICATE"}
    path, extracted = matches[0]
    return {
        "status": "resolved",
        "code": None,
        "bindings": extracted,
        "resolved": {"path": str(path), "state": "archived"},
    }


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
        notes_dir = knowledge / "notes"
        if notes_dir.exists():
            for path in sorted(notes_dir.glob("**/*.md")):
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
        sv = data.get("schema_version", 1)
        if type(sv) is not int or sv not in (1, 2, 3):
            return result("invalid", "KS_REFERENCE_VERSION")
        try:
            if sv == 1:
                emb = data.get("embedding")
                target_v = 2 if (isinstance(emb, dict) and "chunk_strategy" in emb) else 3
                validate_note_schema({**data, "schema_version": target_v})
            else:
                validate_note_schema(data)
            from indexes import v3_note_issues
            from transactions import record_path
            if record_path(knowledge, "note", path.relative_to(knowledge).as_posix(), data) != path or v3_note_issues(knowledge, path, data):
                return result("invalid", "KS_REFERENCE_TARGET")
        except ValueError:
            return result("invalid", "KS_REFERENCE_TARGET")
        return result("resolved", None, resolved={"path": str(path), "state": data.get("status")})
    owner = artifact_store()
    workspace = workspace_root(knowledge)
    try:
        policy = owner.family_policy(owner.load_catalog(catalog_path), kind)
        if policy["anchor"] != "workspace_root":
            return result("invalid", "KS_REFERENCE_FAMILY")
        bindings = reference.get("bindings", {})
        names = {item["name"] for item in policy["relationships"]["bindings"]}
        namespace = set(policy["locator"]["variables"]) - {"state", "id"}
        valid_bindings_shape = (
            isinstance(bindings, dict)
            and set(bindings) <= names
            and all(isinstance(value, str) and BINDING_PATTERN.fullmatch(value) for value in bindings.values())
        )
        valid_id = bool(re.fullmatch(policy["identity"]["pattern"], identity))
        if not valid_bindings_shape:
            return result("invalid", "KS_REFERENCE_BINDINGS")
        if not namespace <= set(bindings) or not valid_id:
            if ID_PATTERN.fullmatch(identity):
                precatalog = _resolve_precatalog_archived(workspace, kind, identity, bindings)
                if precatalog is not None:
                    return {**observation, **precatalog}
            return result("invalid", "KS_REFERENCE_BINDINGS")
        scoped = copy.deepcopy(policy)
        for variant in [scoped, *scoped.get("read_variants", [])]:
            if "locator" in variant:
                for name in namespace:
                    variant["locator"]["template"] = variant["locator"]["template"].replace("{" + name + "}", bindings[name])
        anchors = {"workspace_root": workspace, "toolkit_root": skill_root()}
        candidates = owner._scan_candidates(catalog_path, scoped, anchors, policy["lifecycle"]["states"])
        matches = [
            item
            for item in candidates
            if isinstance(item.get("data"), dict) and item["data"].get(policy["identity"]["field"]) == identity
        ]
        if len(matches) > 1:
            return result("ambiguous", "KS_REFERENCE_DUPLICATE")
        if not matches:
            for location in owner.artifact_locations(policy, anchors, identity=identity, bindings=bindings):
                if location["path"].exists():
                    return result("invalid", "KS_REFERENCE_TARGET")
            precatalog = _resolve_precatalog_archived(workspace, kind, identity, bindings)
            if precatalog is not None:
                return {**observation, **precatalog}
            return result("missing", "KS_REFERENCE_MISSING")
        match = matches[0]
        if match.get("diagnostic") or any(match["bindings"].get(name) != value for name, value in bindings.items()):
            return result("invalid", "KS_REFERENCE_TARGET")
        stored = owner.read_artifact(
            catalog_path,
            kind,
            anchors,
            identity=identity,
            state=match["state"],
            bindings=match["bindings"],
        )
        return result(
            "resolved",
            None,
            bindings={name: stored["validated_bindings"][name] for name in namespace},
            resolved={"path": stored["path"], "state": stored["state"]},
        )
    except (OSError, ValueError, yaml.YAMLError, SystemExit):
        return result("invalid", "KS_REFERENCE_TARGET")


def validate_new_reference(knowledge: Path, reference: dict) -> None:
    if not isinstance(reference, dict):
        raise ValueError("KS_REFERENCE_SHAPE")
    if "id" in reference:
        observed = resolve_reference(knowledge, reference)
        if observed["status"] != "resolved":
            raise ValueError(observed["code"])
        return
    if reference.get("type") not in FILE_EVIDENCE_TYPES:
        raise ValueError("KS_REFERENCE_ID_REQUIRED")
    path_value = reference.get("path")
    if not isinstance(path_value, str):
        raise ValueError("KS_REFERENCE_SHAPE")
    target = protected_file(workspace_root(knowledge), path_value)
    # A file label cannot turn an orchestration artifact into a source-file ref.
    if target is None or requires_reference_migration(reference, knowledge) or not target.is_file():
        raise ValueError("KS_REFERENCE_FILE_INVALID")


def _normalize_relation(raw_relation: object, raw_type: object) -> tuple[str | None, str | None]:
    if raw_relation is None:
        if raw_type in {"test", "review", "handoff", "plan_review"}:
            return "validates", None
        if raw_type in {"script", "source_code"}:
            return "implements", None
        if raw_type == "runtime_observation":
            return "observes", None
        return "confirms", None
    if not isinstance(raw_relation, str) or not raw_relation.strip():
        return None, "KS_REFERENCE_SHAPE"
    if raw_relation in EVIDENCE_RELATIONS:
        return raw_relation, None
    mapped = LEGACY_RELATION_MAP.get(raw_relation)
    if mapped is not None:
        return mapped, None
    return None, "KS_REFERENCE_RELATION_INVALID"


def _resolve_member_file(root: Path, value: str) -> Path | None:
    rel = Path(value)
    if not value or rel.is_absolute() or ".." in rel.parts or "credentials" in rel.parts or rel.as_posix() != value:
        return None
    matches: list[Path] = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return None
    for child in entries:
        if child.name.startswith(".") or child.name == "credentials" or child.is_symlink() or not child.is_dir():
            continue
        candidate = protected_file(root, f"{child.name}/{value}")
        if candidate is not None and candidate.is_file():
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def convert_legacy_reference(knowledge: Path, reference: object) -> tuple[dict | None, str | None]:
    """Inspect only the declared target, then resolve its parsed identity."""
    if not isinstance(reference, dict):
        return None, "KS_REFERENCE_SHAPE"
    if "id" in reference:
        if not isinstance(reference.get("type"), str) or not isinstance(reference.get("id"), str):
            return None, "KS_REFERENCE_SHAPE"
        relation, rel_err = _normalize_relation(reference.get("relation"), reference.get("type"))
        if rel_err:
            return None, rel_err
        if reference.get("relation") == relation:
            return reference, None
        return {**reference, "relation": relation}, None

    raw_type = reference.get("type")
    if raw_type is not None and not isinstance(raw_type, str):
        return None, "KS_REFERENCE_SHAPE"

    raw_url = reference.get("url")
    raw_path = reference.get("path")
    if (isinstance(raw_url, str) and URL_PATTERN.match(raw_url)) or (
        isinstance(raw_path, str) and URL_PATTERN.match(raw_path)
    ):
        return None, "KS_REFERENCE_EXTERNAL_URL"

    if not isinstance(raw_path, str) or not raw_path.strip():
        return None, "KS_REFERENCE_SHAPE"

    relation, rel_err = _normalize_relation(reference.get("relation"), raw_type)
    if rel_err:
        return None, rel_err

    if raw_type in FILE_EVIDENCE_TYPES and not requires_reference_migration(reference, knowledge):
        return reference, None

    root = workspace_root(knowledge)
    value = raw_path
    target: Path | None = None
    if raw_type == "source_note" and value.startswith("notes/"):
        target = protected_file(knowledge, value)
    else:
        target = protected_file(root, value)

    if (target is None or not target.is_file()) and "/active/" in value:
        archived_value = value.replace("/active/", "/archived/", 1)
        archived_target = protected_file(root, archived_value)
        if archived_target is not None and archived_target.is_file():
            target = archived_target
            value = archived_value

    if (target is None or not target.is_file()) and value.startswith("notes/"):
        note_candidate = protected_file(knowledge, value)
        if note_candidate is not None and note_candidate.is_file():
            target = note_candidate

    if (
        (target is None or not target.is_file())
        and not value.startswith(".work-bundle/")
        and (raw_type is None or raw_type in LEGACY_FILE_TYPES or raw_type in FILE_EVIDENCE_TYPES)
    ):
        member_target = _resolve_member_file(root, value)
        if member_target is not None:
            target = member_target

    if target is None or not target.is_file():
        return None, "KS_REFERENCE_MISSING"

    try:
        # 1. Canonical knowledge note target
        rel_from_ws = target.relative_to(root).as_posix() if is_relative_to(target, root) else value
        note_target = canonical_note_target(knowledge, rel_from_ws)
        if raw_type == "source_note" or note_target is not None:
            data = note_target[1] if note_target is not None else read_front_matter(target)[0]
            converted = {"type": "source_note", "id": data.get("id"), "relation": relation}
            observed = resolve_reference(knowledge, converted)
            if observed["status"] != "resolved" or Path(observed["resolved"]["path"]).resolve() != target.resolve():
                return None, observed["code"] or "KS_REFERENCE_TARGET"
            return converted, None

        # 2. Orchestration artifact target (catalog-registered or pre-catalog archived)
        if rel_from_ws.startswith(".work-bundle/orchestration/"):
            owner = artifact_store()
            matching = artifact_location_policies(rel_from_ws)
            if len(matching) == 1:
                policy = matching[0]
                try:
                    data = (
                        owner.read_yaml_mapping(target)
                        if policy["representation"] == "yaml"
                        else owner.read_markdown_artifact(target)[0]
                    )
                    bindings = owner.validate_artifact(policy, data, catalog_path=CATALOG_PATH, derive_bindings=True)
                    namespace = set(policy["locator"]["variables"]) - {"state", "id"}
                    converted = {
                        "type": policy["name"],
                        "id": data[policy["identity"]["field"]],
                        "relation": relation,
                    }
                    if namespace:
                        converted["bindings"] = {name: bindings[name] for name in sorted(namespace)}
                    observed = resolve_reference(knowledge, converted)
                    if observed["status"] == "resolved" and Path(observed["resolved"]["path"]).resolve() == target.resolve():
                        return converted, None
                except (OSError, ValueError, KeyError, yaml.YAMLError, SystemExit):
                    pass

            # Pre-catalog archived .md / .yaml / .json extraction
            data = _read_precatalog_record(target)
            if data is not None:
                family = _precatalog_family_from_path(rel_from_ws, data)
                artifact_id = data.get("id")
                if family and isinstance(artifact_id, str) and ID_PATTERN.fullmatch(artifact_id):
                    bindings = _precatalog_bindings(family, data)
                    converted = {"type": family, "id": artifact_id, "relation": relation}
                    if bindings:
                        converted["bindings"] = {k: bindings[k] for k in sorted(bindings)}
                    observed = resolve_reference(knowledge, converted)
                    if observed["status"] == "resolved" and Path(observed["resolved"]["path"]).resolve() == target.resolve():
                        return converted, None
                    return None, observed["code"] or "KS_REFERENCE_TARGET"
            return None, "KS_REFERENCE_UNREGISTERED"

        # 3. Legacy workspace file evidence (v0 {path, reason}, test, script, rule, contract, etc.)
        if raw_type is None or raw_type in LEGACY_FILE_TYPES or raw_type in FILE_EVIDENCE_TYPES:
            normalized_type = raw_type if raw_type in FILE_EVIDENCE_TYPES else "source_code"
            converted = {
                "type": normalized_type,
                "path": rel_from_ws,
                "relation": relation,
            }
            validate_new_reference(knowledge, converted)
            return converted, None

        return None, "KS_REFERENCE_UNREGISTERED"
    except (OSError, ValueError, KeyError, yaml.YAMLError, SystemExit):
        return None, "KS_REFERENCE_TARGET"
