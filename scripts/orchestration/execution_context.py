#!/usr/bin/env python3
"""Compile disposable, task-bounded executor and reviewer context packets."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

import jsonschema


# Both CLI families contain a top-level ``core.py``.  Mixed-process harnesses
# must bind this module and its downstream imports to the orchestration sibling.
_CORE_PATH = Path(__file__).with_name("core.py").resolve()
_loaded_core = sys.modules.get("core")
if _loaded_core is None or Path(str(getattr(_loaded_core, "__file__", ""))).resolve() != _CORE_PATH:
    _core_spec = importlib.util.spec_from_file_location("core", _CORE_PATH)
    if _core_spec is None or _core_spec.loader is None:
        raise ImportError("cannot load orchestration core")
    _loaded_core = importlib.util.module_from_spec(_core_spec)
    sys.modules["core"] = _loaded_core
    _core_spec.loader.exec_module(_loaded_core)

from core import _member_roots, resolve_workspace_root
from artifact_inputs import _read_structured, _as_list, _input_path, _resolve_spec_paths
from artifact_store import (
    CURRENT_CATALOG_PATH,
    ArtifactError,
    atomic_write_bytes,
    canonical_artifact_path,
    family_policy,
    load_catalog,
    read_artifact,
    read_yaml_mapping,
    rebuild_index,
    validate_artifact,
)
from repository_preflight import capture_repository_evidence
from task_ownership import (
    canonical_relative_path,
    OwnershipBlocker,
    _scopes_overlap,
)
from review_identity import source_obligation_records


SOURCE_ID_TOKEN = r"[A-Z][A-Z0-9_-]*-\d+[A-Z]?"
SOURCE_ID_RE = re.compile(rf"^{SOURCE_ID_TOKEN}$")
AUTH_ALIAS_RE = re.compile(r"^AUTH-\d+[A-Z]?$")
EXCELLENCE_PROPOSAL_RE = re.compile(r"^EXC-\d+$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PLAN_CATALOG = CURRENT_CATALOG_PATH
BRIEF_V2_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/compiled-task-brief-v2.schema.json"
_OBLIGATION_KIND_BUCKETS = {
    "requirement": "requirement",
    "constraint": "constraint",
    "interface": "interface",
    "validation": "validation",
    "acceptance": "requirement",
    "decision": "requirement",
    "guideline": "requirement",
}
SENSITIVE_KEY_RE = re.compile(
    r"(?:^|[_-])(credential_values?|password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)(?:$|[_-])",
    re.IGNORECASE,
)
SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(credential_values?|password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)"
    r"\s*[:=]\s*(?!<redacted>(?:\s|$)|null\b|none\b|false\b|true\b)([^\s,}\]]+)"
)
PEM_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
MAX_DIFF_BYTES = 120_000
MAX_DIFF_LINES = 4_000
WORKTREE_REFS = {"worktree", "working-tree", "working_tree"}
TRUTH_BASIS_FIELDS = (
    "purpose",
    "as_is_evidence",
    "decision_authority",
    "expected_delta",
    "conflict_status",
)
KNOWLEDGE_DISPOSITION_ACTIONS = {"none", "update", "supersede", "reclassify"}
EVIDENCE_CAPABILITY_RESULTS = {"mapped", "no_validation_bearing_obligation"}
EVIDENCE_BOUNDARIES = {"unit", "component", "integration", "runtime", "ui_visual", "performance", "accessibility", "inspection", "other"}
EVIDENCE_CLOSURE_RESULTS = {"pending", "passed", "incapable", "contradictory", "stale", "wrong_boundary", "failed", "missing", "unexecuted"}
EVIDENCE_REPAIR_OWNERS = {
    "pending": "task",
    "incapable": "plan",
    "contradictory": "specification",
    "stale": "task",
    "wrong_boundary": "plan",
    "failed": "task",
    "missing": "plan",
    "unexecuted": "task",
}
CONTEXT_EXPANSION_REASONS = {
    None,
    "failed_validation",
    "ambiguity",
    "reviewer_request",
    "authority_gap",
}


class AcceptanceOwnershipError(SystemExit):
    """A completed result failed mandatory harness-owned ownership evidence."""


class _SemanticReference(str):
    """Legacy in-memory semantic view that serializes as its stable ID."""

    def __new__(cls, semantic: str, reference_id: str):
        value = super().__new__(cls, semantic)
        value.reference_id = reference_id
        return value

    def __reduce__(self):
        return self.__class__, (str(self), self.reference_id)


KNOWLEDGE_PERSISTENCE_INSTRUCTION_RE = re.compile(
    r"(?:\.work-bundle/knowledge(?:/|\b)|\bks-[a-z0-9-]+\b)",
    re.IGNORECASE,
)
FORBIDDEN_EXECUTOR_RESULT_FIELDS = {
    "suggested_durable_conclusions",
    "durable_candidate_facts",
    "recommended_orchestration_review",
    "recommended_next_actions",
    "delegation",
    "deviations",
    "strategy_advice",
    "knowledge_persistence",
    "baseline",
    "mutation_events",
    "accepted_dependency_deltas",
}
FORBIDDEN_CREATION_CONTROL_FIELDS = {
    "acceptance_review",
    "accepted_result",
    "accepted_result_id",
    "accepted_at",
    "accepted_observations",
    "reviewer",
    "verdict",
    "target_identity",
    "review_mode",
    "repair_frontier",
    "review_reset",
    "reviewer_run",
    "publication",
    "receipt",
}
VALID_RESULT_STATES = {"completed", "blocked", "partial", "failed"}
TASK_FIT_RESULTS = {"clean", "repaired", "unresolved", "skipped"}
EXECUTOR_CAPABILITIES = {"mechanical", "standard", "judgment"}
SOURCE_SUFFIXES = {
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".go",
    ".h",
    ".hpp",
    ".java",
    ".js",
    ".jsx",
    ".kt",
    ".kts",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".scala",
    ".sh",
    ".swift",
    ".ts",
    ".tsx",
    ".vue",
}

REQUIRED_EVALUATION_NEIGHBOR_FAMILIES = (
    "production composition",
    "identity replay",
    "owner state",
    "symlink containment",
    "effect boundary",
    "evidence provenance",
    "evaluator context",
)


def required_evaluation_neighbors() -> tuple[str, ...]:
    """Return the fixed REQ-064 risk-neighbor obligations in authority order."""
    return REQUIRED_EVALUATION_NEIGHBOR_FAMILIES


def _source_paths(values: Any) -> list[str]:
    return [
        str(value)
        for value in _as_list(values)
        if Path(str(value).split("#", 1)[0]).suffix.lower() in SOURCE_SUFFIXES
    ]


def task_evidence_applicability(task: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the monotonic, reason-coded evidence requirements owned by a task."""

    reasons: dict[str, list[str]] = {"metadata": [], "repository": [], "codegraph": []}

    def require(kind: str, reason: str) -> None:
        if reason not in reasons[kind]:
            reasons[kind].append(reason)

    if task.get("project_metadata_required") is True or task.get("metadata_preflight"):
        require("metadata", "project-metadata-preflight")

    binding = task.get("execution_binding")
    if isinstance(binding, dict) and binding.get("target_kind") == "git-backed":
        require("repository", "repository-target-binding")
    if task.get("repository_id") or task.get("repository_target"):
        require("repository", "repository-target")
    if task.get("repository_preflight"):
        require("repository", "repository-preflight")
    if task.get("accepted_repository_baseline") or task.get("repository_baseline"):
        require("repository", "accepted-repository-baseline")
    if _as_list(task.get("changed_paths")):
        require("repository", "changed-paths")
    if task.get("repository_blocker_state"):
        require("repository", "repository-blocker-state")

    files = task.get("files") if isinstance(task.get("files"), dict) else {}
    read_paths = _source_paths([*_as_list(files.get("read")), *_as_list(task.get("source_files"))])
    write_paths = _source_paths([*_as_list(files.get("write")), *_as_list(task.get("target_files"))])
    source_reasons: list[str] = []
    if read_paths:
        source_reasons.append("source-inspection")
    if write_paths:
        source_reasons.append("source-editing")
    if _as_list(task.get("target_symbols")) or _as_list(task.get("dependency_paths")) or _as_list(
        task.get("call_chains")
    ):
        source_reasons.append("source-analysis")
    validation = [item for item in _as_list(task.get("validation")) if isinstance(item, dict)]
    if any(
        _source_paths(item.get("command"))
        or re.search(
            r"(?:^|\s)(?:pytest|unittest|cargo test|go test|pnpm test|npm test)(?:\s|$)",
            " ".join(map(str, item.get("process", {}).get("argv", [])))
            if isinstance(item.get("process"), dict)
            else str(item.get("command") or ""),
        )
        for item in validation
    ):
        source_reasons.append("source-validation")
    for reason in source_reasons:
        require("repository", reason)
        require("codegraph", reason)

    return {
        kind: {"required": bool(kind_reasons), "reasons": kind_reasons}
        for kind, kind_reasons in reasons.items()
    }


def _compile_executor_profile(task: dict[str, Any], task_path: Path) -> dict[str, Any]:
    if "executor_profile" not in task:
        return {"capability": "standard", "context_mode": "compiled-brief"}
    profile = task["executor_profile"]
    if not isinstance(profile, dict):
        raise SystemExit(f"Task executor_profile must be a mapping: {task_path}")
    capability = profile.get("capability")
    if capability not in EXECUTOR_CAPABILITIES:
        allowed = ", ".join(sorted(EXECUTOR_CAPABILITIES))
        raise SystemExit(f"Task executor_profile.capability must be one of {allowed}: {task_path}")
    compiled = dict(profile)
    if not isinstance(compiled.get("context_mode"), str) or not compiled["context_mode"].strip():
        compiled["context_mode"] = "compiled-brief"
    return compiled


def _protected_project_path(raw: object, root: Path) -> bool:
    text = str(raw).strip()
    path = Path(text).expanduser()
    if path.is_absolute():
        try:
            text = path.resolve(strict=False).relative_to(root.resolve()).as_posix()
        except ValueError:
            return True
    text = text.removeprefix("./")
    return (
        text == "credentials"
        or text.startswith("credentials/")
        or text == ".work-bundle/knowledge"
        or text.startswith(".work-bundle/knowledge/")
    )


def _task_scope_paths(values: list[Any], root: Path, label: str) -> list[str]:
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        try:
            text = canonical_relative_path(text, allow_tree_pattern=label == "forbidden scope")
        except OwnershipBlocker as error:
            raise SystemExit(f"Task {label} contains an unsafe path: {value}") from error
        if label != "forbidden scope" and _protected_project_path(text, root):
            raise SystemExit(f"Task {label} uses a forbidden protected path: {text}")
        if label == "write scope" and _directory_or_module_write_path(text, root):
            raise SystemExit(f"Task write scope is a directory or module path and fails closed: {text}")
        result.append(text)
    return result


def _directory_or_module_write_path(text: str, root: Path) -> bool:
    candidate = root / text
    if text.endswith(("/", "\\")):
        return True
    if candidate.exists():
        return candidate.is_dir()
    dotted_module = "/" not in text and "\\" not in text and "." in text and not text.startswith(".")
    if dotted_module and Path(text).suffix not in {".py", ".md", ".ts", ".js", ".yaml", ".yml", ".json"}:
        return True
    return False


def _artifact_id(data: dict[str, Any], key: str, path: Path) -> str:
    value = str(data.get(key, "")).strip()
    if not value or not SAFE_ID_RE.fullmatch(value):
        raise SystemExit(f"Missing or unsafe {key} in {path}")
    return value


def _find_plan(root: Path, plan_id: str) -> tuple[Path, dict[str, Any]]:
    plan_root = root / ".work-bundle/orchestration/plan"
    matches: list[tuple[Path, dict[str, Any]]] = []
    policy = family_policy(load_catalog(PLAN_CATALOG), "root-plan")
    anchors = {"workspace_root": root}
    for state in ("active", "archived"):
        candidate = canonical_artifact_path(
            policy, anchors, identity=plan_id, state=state
        )
        if not candidate.is_file():
            continue
        raw = read_yaml_mapping(candidate)
        source_spec_id = str(raw.get("source_spec_id") or "")
        result = read_artifact(
            PLAN_CATALOG, "root-plan", anchors, identity=plan_id, state=state,
            bindings={"source_spec": source_spec_id},
        )
        matches.append((candidate, dict(result["data"])))
    if len(matches) != 1:
        raise SystemExit(f"Expected one root plan for {plan_id}; found {len(matches)} under {plan_root}")
    return matches[0]


def _assert_no_credential_values(value: Any, context: str = "packet") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if SENSITIVE_KEY_RE.search(str(key)) and child not in (None, "", [], {}):
                raise SystemExit(f"Blocked credential-like value in {context}")
            _assert_no_credential_values(child, context)
    elif isinstance(value, list):
        for child in value:
            _assert_no_credential_values(child, context)
    elif isinstance(value, str) and (
        SENSITIVE_ASSIGNMENT_RE.search(value) or PEM_PRIVATE_KEY_RE.search(value)
    ):
        raise SystemExit(f"Blocked credential-like value in {context}")


def _assert_not_excellence_proposal_id(identifier: str, context: str) -> None:
    if EXCELLENCE_PROPOSAL_RE.fullmatch(identifier):
        raise SystemExit(
            f"Non-authoritative source ID {identifier}: excellence proposal IDs are excluded from {context}"
        )


def _strip_source_id_prefix(source_id: str, text: str) -> str:
    cleaned = str(text).strip()
    prefix = f"{source_id}:"
    while cleaned.startswith(prefix):
        stripped = cleaned[len(prefix):].strip()
        if not stripped:
            break
        cleaned = stripped
    return cleaned


def _resolve_reference(value: Any, records: dict[str, str], source_paths: list[Path]) -> Any:
    if isinstance(value, str) and SOURCE_ID_RE.fullmatch(value):
        _assert_not_excellence_proposal_id(value, "compiled briefs")
        if value not in records:
            sources = ", ".join(path.as_posix() for path in source_paths)
            raise SystemExit(f"Unresolved source ID {value}; searched: {sources}")
        return f"{value}: {_strip_source_id_prefix(value, records[value])}"
    if isinstance(value, list):
        return [_resolve_reference(item, records, source_paths) for item in value]
    if isinstance(value, dict):
        return {key: _resolve_reference(item, records, source_paths) for key, item in value.items()}
    return value


def _nonempty_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _source_knowledge_entry(entry: Any) -> tuple[str | None, str | None]:
    if isinstance(entry, str):
        return _nonempty_text(entry), None
    if isinstance(entry, dict):
        return _nonempty_text(entry.get("path")), _nonempty_text(entry.get("constraint"))
    return None, None


def _constraint_exposes_knowledge_path(constraint: str) -> bool:
    normalized = constraint.strip().removeprefix("./")
    return (
        normalized == ".work-bundle/knowledge"
        or normalized.startswith(".work-bundle/knowledge/")
        or ".work-bundle/knowledge/" in normalized
    )


def _verified_specification_authority(source_paths: list[Path]) -> dict[str, str]:
    accepted: dict[str, str] = {}
    authority_index = 0
    for source_path in source_paths:
        from flow_specs import read_source
        metadata, _ = read_source(source_path)
        if metadata.get("status") != "verified":
            raise SystemExit(f"Task decision_authority requires a verified specification: {source_path}")
        from flow_specs import is_flow_spec, authority_records
        if is_flow_spec(metadata):
            for identity, constraint in authority_records(metadata).items():
                if identity in accepted:
                    raise SystemExit(f"Duplicate accepted source authority: {identity}")
                accepted[identity] = constraint
            continue
        for entry in _as_list(metadata.get("source_knowledge")):
            path, constraint = _source_knowledge_entry(entry)
            if path is None and constraint is None:
                continue
            authority_index += 1
            if f"AUTH-{authority_index:03d}" in accepted:
                raise SystemExit(f"Duplicate accepted source authority: AUTH-{authority_index:03d}")
            accepted[f"AUTH-{authority_index:03d}"] = constraint or ""
    return accepted


def read_structured_artifact(path: Path) -> dict[str, Any]:
    data, _ = _read_structured(path)
    return data


def _compile_truth_basis(
    task: dict[str, Any],
    records: dict[str, str],
    source_paths: list[Path],
) -> dict[str, Any]:
    raw = task.get("truth_basis")
    if not isinstance(raw, dict):
        raise SystemExit("Task Truth Basis is required")
    missing = [field for field in TRUTH_BASIS_FIELDS if field not in raw]
    if missing:
        raise SystemExit(f"Task Truth Basis missing fields: {', '.join(missing)}")
    purpose = raw.get("purpose")
    if not isinstance(purpose, str) or not purpose.strip():
        raise SystemExit("Task Truth Basis purpose must be non-empty")
    list_fields: dict[str, list[Any]] = {}
    for field in ("as_is_evidence", "decision_authority", "expected_delta"):
        values = _as_list(raw.get(field))
        if not values or any(not isinstance(value, str) or not value.strip() for value in values):
            raise SystemExit(f"Task Truth Basis {field} must be a non-empty string list")
        list_fields[field] = values
    decision_authority = list_fields["decision_authority"]
    accepted_authority = _verified_specification_authority(source_paths)
    if decision_authority == ["none-relevant"]:
        compiled_authority = decision_authority
    else:
        compiled_authority = []
        if "none-relevant" in decision_authority:
            raise SystemExit(
                "Task Truth Basis decision_authority must use none-relevant or verified specification authority"
            )
        for value in decision_authority:
            if value not in accepted_authority:
                raise SystemExit(
                    "Task Truth Basis decision_authority must use none-relevant or verified specification authority"
                )
            constraint = accepted_authority[value]
            if not constraint:
                raise SystemExit(
                    f"Task Truth Basis {value} is missing a carried semantic constraint from verified specification source_knowledge"
                )
            if _constraint_exposes_knowledge_path(constraint):
                raise SystemExit(
                    f"Task Truth Basis {value} carried constraint must not expose a knowledge path"
                )
            compiled_authority.append(f"{value}: {constraint}")
    conflict_status = raw.get("conflict_status")
    if conflict_status not in {"clear", "escalate"}:
        raise SystemExit("Task Truth Basis conflict_status must be clear or escalate")
    if conflict_status == "escalate":
        raise SystemExit("decision-blocked: Task Truth Basis conflict requires authority repair")
    return {
        "purpose": purpose.strip(),
        "as_is_evidence": _resolve_reference(list_fields["as_is_evidence"], records, source_paths),
        "decision_authority": compiled_authority,
        # Source meanings are projected once elsewhere; the Truth Basis carries
        # their stable IDs rather than duplicating accepted prose.
        "expected_delta": _retain_source_references(list_fields["expected_delta"], records),
        "conflict_status": conflict_status,
    }


def _retain_source_references(value: Any, records: dict[str, str]) -> Any:
    if isinstance(value, str) and value in records:
        return value
    if isinstance(value, list):
        return [_retain_source_references(item, records) for item in value]
    if isinstance(value, dict):
        return {key: _retain_source_references(item, records) for key, item in value.items()}
    return value


def _compile_validation_references(value: Any, records: dict[str, str]) -> Any:
    if isinstance(value, str) and value in records:
        clean = _strip_source_id_prefix(value, records[value])
        return _SemanticReference(f"{value}: {clean}", value)
    if isinstance(value, list):
        return [_compile_validation_references(item, records) for item in value]
    if isinstance(value, dict):
        return {key: _compile_validation_references(item, records) for key, item in value.items()}
    return value


def semantic_digest(value: Any) -> str:
    """Return a stable digest for projected semantic or evidence identity."""

    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _compiled_obligation_kind(identifier: str, raw_kind: str | None) -> str:
    if raw_kind in _OBLIGATION_KIND_BUCKETS:
        return _OBLIGATION_KIND_BUCKETS[raw_kind]
    if identifier.startswith("CON-"):
        return "constraint"
    if identifier.startswith(("API-", "IFACE-")):
        return "interface"
    if identifier.startswith(("TEST-", "VAL-")):
        return "validation"
    return "requirement"


def _compile_obligations(
    source_ids: list[str],
    records: dict[str, str],
    truth_basis: Mapping[str, Any],
    source_kinds: Mapping[str, str],
    source_origins: Mapping[str, str | None],
) -> list[dict[str, str]]:
    """Emit single-source typed obligations without double-prefixing or AUTH-* duplication."""
    carried_authority = {
        str(value).split(":", 1)[0].strip()
        for value in _as_list(truth_basis.get("decision_authority"))
    }
    compiled: list[dict[str, str]] = []
    for source_id in source_ids:
        if source_id in carried_authority:
            continue
        clean_text = _strip_source_id_prefix(source_id, records[source_id])
        entry: dict[str, str] = {
            "id": source_id,
            "kind": _compiled_obligation_kind(source_id, source_kinds.get(source_id)),
            "text": clean_text,
            "digest": semantic_digest(clean_text),
        }
        origin_node_id = source_origins.get(source_id)
        if isinstance(origin_node_id, str) and origin_node_id.strip():
            entry["origin_node_id"] = origin_node_id.strip()
        compiled.append(entry)
    return compiled


def _plain_brief_for_validation(value: Any) -> Any:
    if isinstance(value, _SemanticReference):
        return value.reference_id
    if isinstance(value, dict):
        return {key: _plain_brief_for_validation(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_plain_brief_for_validation(child) for child in value]
    return value


def _brief_v2_validator() -> jsonschema.Draft202012Validator:
    global _BRIEF_V2_VALIDATOR
    if _BRIEF_V2_VALIDATOR is None:
        schema = json.loads(BRIEF_V2_SCHEMA_PATH.read_text(encoding="utf-8"))
        _BRIEF_V2_VALIDATOR = jsonschema.Draft202012Validator(schema)
    return _BRIEF_V2_VALIDATOR


def _validate_compiled_task_brief_v2(brief: Mapping[str, Any]) -> None:
    validator = _brief_v2_validator()
    plain = _plain_brief_for_validation(dict(brief))
    errors = sorted(
        validator.iter_errors(plain),
        key=lambda err: (list(err.absolute_path), list(err.absolute_schema_path)),
    )
    if errors:
        first = errors[0]
        instance_path = "/" + "/".join(str(part) for part in first.absolute_path)
        schema_path = "/" + "/".join(str(part) for part in first.absolute_schema_path)
        raise SystemExit(
            f"Compiled task brief failed compiled-task-brief-v2 schema validation: "
            f"{first.validator} at {instance_path} (schema {schema_path})"
        )


def compiled_context_metrics(
    task_brief: Path | os.PathLike[str] | Mapping[str, Any],
    *,
    task_data: Mapping[str, Any] | None = None,
    evidence_projection: Any = None,
    omitted_by_reference_bytes: int | None = None,
    expansion_reason: str | None = None,
) -> dict[str, Any]:
    """Measure a compiled packet on demand via stage_events without writing sidecars."""

    if expansion_reason not in CONTEXT_EXPANSION_REASONS:
        raise SystemExit("compiled context expansion_reason is invalid")
    stage_events = _stage_events_module()
    target = (
        _plain_brief_for_validation(dict(task_brief))
        if isinstance(task_brief, Mapping)
        else task_brief
    )
    try:
        metrics = stage_events.measure_task_brief_metrics(
            target,
            task_data=task_data,
            evidence_projection=evidence_projection,
            expansion_reason=expansion_reason,
        )
    except stage_events.StageEventError as error:
        raise SystemExit(str(error)) from error
    if omitted_by_reference_bytes is not None and task_data is None:
        metrics["omitted_by_reference_bytes"] = max(0, int(omitted_by_reference_bytes))
    return metrics


def _compile_evidence_capability(
    task: dict[str, Any], task_id: str, source_ids: list[str], validation: list[dict[str, Any]]
) -> dict[str, Any] | None:
    raw = task.get("evidence_capability")
    if raw is None:
        raise SystemExit("Task evidence_capability is required")
    if not isinstance(raw, dict) or raw.get("result") not in EVIDENCE_CAPABILITY_RESULTS:
        raise SystemExit("Task evidence_capability result must be mapped or no_validation_bearing_obligation")
    reason = _nonempty_text(raw.get("reason"))
    if reason is None:
        raise SystemExit("Task evidence_capability reason must be non-empty")
    invariants = [item for item in _as_list(raw.get("invariants")) if isinstance(item, dict)]
    if raw["result"] == "no_validation_bearing_obligation":
        if invariants:
            raise SystemExit("no_validation_bearing_obligation requires an empty invariant map")
        return {"result": raw["result"], "reason": reason, "invariants": []}
    if not invariants:
        raise SystemExit("mapped evidence_capability requires at least one invariant")
    validation_by_id = {str(item.get("id")): item for item in validation if _nonempty_text(item.get("id"))}
    compiled: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in invariants:
        invariant_id = _nonempty_text(item.get("id"))
        if invariant_id is None or invariant_id in seen:
            raise SystemExit("Evidence capability invariant IDs must be stable and unique")
        seen.add(invariant_id)
        allocated_sources = [str(value) for value in _as_list(item.get("source_ids"))]
        if not allocated_sources or any(value not in source_ids for value in allocated_sources):
            raise SystemExit(f"Evidence capability {invariant_id} cites unallocated source IDs")
        if item.get("boundary") not in EVIDENCE_BOUNDARIES:
            raise SystemExit(f"Evidence capability {invariant_id} has an invalid boundary")
        if item.get("boundary") == "other" and _nonempty_text(item.get("other_mechanism")) is None:
            raise SystemExit(f"Evidence capability {invariant_id} other boundary requires other_mechanism")
        if item.get("task_id") != task_id:
            raise SystemExit(f"Evidence capability {invariant_id} has the wrong task owner")
        evidence_ids = [str(value) for value in _as_list(item.get("evidence_ids"))]
        if not evidence_ids or any(value not in validation_by_id for value in evidence_ids):
            raise SystemExit(f"Evidence capability {invariant_id} cites missing validation evidence")
        for field in ("invariant", "oracle", "capability_reason", "freshness"):
            if _nonempty_text(item.get(field)) is None:
                raise SystemExit(f"Evidence capability {invariant_id} missing {field}")
        if str(item.get("oracle")) not in evidence_ids:
            raise SystemExit(f"Evidence capability {invariant_id} oracle must name an allocated evidence ID")
        if item.get("closure_result") != "pending":
            raise SystemExit(f"Evidence capability {invariant_id} closure_result must be initialized to pending")
        for evidence_id in evidence_ids:
            if invariant_id not in _as_list(validation_by_id[evidence_id].get("invariant_ids")):
                raise SystemExit(f"Validation {evidence_id} does not bind {invariant_id}")
            if _nonempty_text(validation_by_id[evidence_id].get("capability_reason")) is None:
                raise SystemExit(f"Validation {evidence_id} missing capability_reason")
        compiled.append(dict(item))
    return {"result": "mapped", "reason": reason, "invariants": compiled}


_EW_MODULE = None
_CP_MODULE = None
_CODEGRAPH_POLICY_MODULE = None
_REVIEWER_WORKSPACE_MODULE = None
_STAGE_EVENTS_MODULE = None
_BRIEF_V2_VALIDATOR = None


def _stage_events_module():
    global _STAGE_EVENTS_MODULE
    if _STAGE_EVENTS_MODULE is None:
        path = Path(__file__).resolve().parents[1] / "work-bundle" / "stage_events.py"
        helper_dir = str(path.parent)
        if helper_dir not in sys.path:
            sys.path.append(helper_dir)
        spec = importlib.util.spec_from_file_location("_wb_stage_events", path)
        if spec is None or spec.loader is None:
            raise SystemExit("Stage events helper is unavailable")
        module = importlib.util.module_from_spec(spec)
        sys.modules["_wb_stage_events"] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop("_wb_stage_events", None)
            raise
        _STAGE_EVENTS_MODULE = module
    return _STAGE_EVENTS_MODULE


def _reviewer_workspace_module():
    global _REVIEWER_WORKSPACE_MODULE
    if _REVIEWER_WORKSPACE_MODULE is None:
        rw_path = Path(__file__).resolve().parents[1] / "work-bundle/reviewer_workspace.py"
        rw_spec = importlib.util.spec_from_file_location("_candidate_reviewer_workspace", rw_path)
        if rw_spec is None or rw_spec.loader is None:
            raise SystemExit("Reviewer workspace helper is unavailable")
        module = importlib.util.module_from_spec(rw_spec)
        rw_spec.loader.exec_module(module)
        _REVIEWER_WORKSPACE_MODULE = module
    return _REVIEWER_WORKSPACE_MODULE


def _codegraph_policy_module():
    global _CODEGRAPH_POLICY_MODULE
    if _CODEGRAPH_POLICY_MODULE is None:
        graph_path = Path(__file__).resolve().parents[1] / "work-bundle/codegraph.py"
        graph_spec = importlib.util.spec_from_file_location("_candidate_codegraph", graph_path)
        if graph_spec is None or graph_spec.loader is None:
            raise SystemExit("CodeGraph policy helper is unavailable")
        graph_policy = importlib.util.module_from_spec(graph_spec)
        graph_spec.loader.exec_module(graph_policy)
        _CODEGRAPH_POLICY_MODULE = graph_policy
    return _CODEGRAPH_POLICY_MODULE


def _execution_workspace_module():
    global _EW_MODULE
    if _EW_MODULE is None:
        path = Path(__file__).resolve().parents[1] / "work-bundle" / "execution_workspace.py"
        helper_dir = str(path.parent)
        if helper_dir not in sys.path:
            sys.path.append(helper_dir)
        spec = importlib.util.spec_from_file_location("_wb_execution_workspace", path)
        if spec is None or spec.loader is None:
            raise SystemExit("Execution workspace helper is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _EW_MODULE = module
    return _EW_MODULE


def _completion_provenance_module():
    global _CP_MODULE
    if _CP_MODULE is None:
        import completion_provenance

        _CP_MODULE = completion_provenance
    return _CP_MODULE


_YAML_RESERVED_SCALARS = frozenset({
    "true", "false", "null", "none", "yes", "no", "on", "off", "y", "n",
    "nan", "inf", "+inf", "-inf", ".nan", ".inf", "-.inf", "+.inf", "~",
})


def _yaml_scalar(value: Any) -> str:
    if isinstance(value, _SemanticReference):
        return value.reference_id
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if (
        re.fullmatch(r"[A-Za-z][A-Za-z0-9_./-]*", text)
        and text.lower() not in _YAML_RESERVED_SCALARS
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def _dump_yaml(value: Any, indent: int = 0) -> list[str]:
    prefix = " " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, child in value.items():
            if isinstance(child, (dict, list)):
                if not child:
                    lines.append(f"{prefix}{key}: {'[]' if isinstance(child, list) else '{}'}")
                else:
                    lines.append(f"{prefix}{key}:")
                    lines.extend(_dump_yaml(child, indent + 2))
            else:
                lines.append(f"{prefix}{key}: {_yaml_scalar(child)}")
        return lines
    if isinstance(value, list):
        lines = []
        for child in value:
            if isinstance(child, dict):
                if not child:
                    lines.append(f"{prefix}- {{}}")
                    continue
                items = list(child.items())
                key, first = items[0]
                if isinstance(first, (dict, list)):
                    if not first:
                        lines.append(f"{prefix}- {key}: {'[]' if isinstance(first, list) else '{}'}")
                    else:
                        lines.append(f"{prefix}- {key}:")
                        lines.extend(_dump_yaml(first, indent + 4))
                else:
                    lines.append(f"{prefix}- {key}: {_yaml_scalar(first)}")
                for key, item in items[1:]:
                    if isinstance(item, (dict, list)):
                        if not item:
                            lines.append(f"{prefix}  {key}: {'[]' if isinstance(item, list) else '{}'}")
                        else:
                            lines.append(f"{prefix}  {key}:")
                            lines.extend(_dump_yaml(item, indent + 4))
                    else:
                        lines.append(f"{prefix}  {key}: {_yaml_scalar(item)}")
            elif isinstance(child, list):
                if not child:
                    lines.append(f"{prefix}- []")
                else:
                    lines.append(f"{prefix}-")
                    lines.extend(_dump_yaml(child, indent + 2))
            else:
                lines.append(f"{prefix}- {_yaml_scalar(child)}")
        return lines
    return [f"{prefix}{_yaml_scalar(value)}"]


VALIDATION_KINDS = {"process", "inspection"}


def _compile_structured_validation_item(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise SystemExit("Task validation items must be mappings")
    compiled: dict[str, Any] = {}
    kind = str(item.get("kind") or "").strip().lower()
    if kind not in VALIDATION_KINDS:
        raise SystemExit(
            "Task validation kind must be process or inspection; untyped structured validation is legacy-untyped"
        )
    compiled["kind"] = kind
    if "reuse_seconds" in item or "evidence_reuse" in item:
        try:
            compiled["evidence_reuse"] = _completion_provenance_module().validation_reuse_policy(item)
        except ValueError as error:
            raise SystemExit(str(error)) from error
    for key in ("id", "invariant_ids", "capability_reason", "proves", "expected", "acceptable_results", "digest"):
        if key in item:
            compiled[key] = item[key]
    if kind == "process":
        process = item.get("process")
        validation_id = str(item.get("id") or "").strip()
        if not validation_id:
            raise SystemExit("Process validation requires its canonical validation id")
        if not isinstance(process, dict):
            raise SystemExit("Process validation requires a closed process descriptor")
        compiled["process"] = dict(process)
    else:
        mechanism = str(item.get("mechanism") or "").strip()
        if not mechanism:
            raise SystemExit("Inspection validation requires a named harness-owned mechanism")
        compiled["mechanism"] = mechanism
    return compiled


def _compile_task_validation(task: dict[str, Any]) -> list[Any]:
    validation_items = _as_list(task.get("validation"))
    if validation_items:
        task_policy = task.get("evidence_reuse")
        compiled: list[dict[str, Any]] = []
        for item in validation_items:
            if task_policy is not None and isinstance(item, dict) and not (
                "evidence_reuse" in item or "reuse_seconds" in item
            ):
                item = {**item, "evidence_reuse": task_policy}
            elif task_policy is not None and not isinstance(item, dict):
                raise SystemExit("Task validation items must be mappings")
            compiled.append(_compile_structured_validation_item(item))
        return compiled
    raise SystemExit(
        "Task validation must declare structured items with explicit kind"
    )


def _validate_task_selector_args(args: argparse.Namespace) -> None:
    raw_task = getattr(args, "task", None)
    plan_id = getattr(args, "plan_id", None)
    task_id = getattr(args, "task_id", None)
    if raw_task and (plan_id or task_id):
        from invocation_observation import report_failure
        msg = "Mutually exclusive arguments: --task cannot be combined with --plan-id/--task-id. Run 'orch.py guide build-task-brief'."
        report_failure(code="CLI_ARGUMENT_ERROR", message=msg, code_safe=True, message_safe=True)
        print(f"orch.py build-task-brief: error: {msg}", file=sys.stderr)
        raise SystemExit(2)
    if not raw_task and not (plan_id and task_id):
        from invocation_observation import report_failure
        msg = "Missing required arguments: --task (or both --plan-id and --task-id). Run 'orch.py guide build-task-brief'."
        report_failure(code="CLI_ARGUMENT_ERROR", message=msg, code_safe=True, message_safe=True)
        print(f"orch.py build-task-brief: error: {msg}", file=sys.stderr)
        raise SystemExit(2)


def _resolve_task_selector_path(args: argparse.Namespace, root: Path, task_root: Path, policy: dict[str, Any]) -> Path:
    _validate_task_selector_args(args)
    raw_task = getattr(args, "task", None)
    if raw_task:
        return _input_path(raw_task, root, task_root, "task")
    plan_id = getattr(args, "plan_id", None)
    task_id = getattr(args, "task_id", None)
    from review_identity import load_canonical_plan_tree
    plan_path, _plan_data = _find_plan(root, str(plan_id))
    state = plan_path.relative_to(task_root).parts[0]
    tree = load_canonical_plan_tree(root, str(plan_id), state=state)
    task_entry = tree["tasks"].get(str(task_id))
    if task_entry is None:
        raise SystemExit(f"Unknown canonical task binding: {task_id} under {plan_id}")
    return canonical_artifact_path(
        policy, {"workspace_root": root}, identity=str(task_id),
        state=state, bindings={"plan": str(plan_id), "phase": str(task_entry["phase_id"])},
    )


def _task_context(
    args: argparse.Namespace,
    *,
    task_override: dict[str, Any] | None = None,
) -> tuple[Path, Path, dict[str, Any], dict[str, Any], dict[str, str], list[Path]]:
    _validate_task_selector_args(args)
    explicit_root = getattr(args, "_resolved_root", None)
    root = Path(str(explicit_root)).resolve() if explicit_root else resolve_workspace_root(args)
    task_root = root / ".work-bundle/orchestration/plan"
    policy = family_policy(load_catalog(PLAN_CATALOG), "task")
    task_path = _resolve_task_selector_path(args, root, task_root, policy)
    task_data = dict(task_override) if task_override is not None else _read_structured(task_path)[0]
    if task_override is not None:
        # A staged amendment is the content being compiled. Malformed editable
        # target bytes are not authority for that candidate's semantic payload.
        validate_artifact(policy, task_data, catalog_path=PLAN_CATALOG, derive_bindings=True)
    task_id = _artifact_id(task_data, "id", task_path)
    plan_id = _artifact_id(task_data, "plan_id", task_path)
    phase_id = _artifact_id(task_data, "phase_id", task_path)
    plan_path, plan_data = _find_plan(root, plan_id)
    state = plan_path.relative_to(task_root).parts[0]
    expected = canonical_artifact_path(
        policy, {"workspace_root": root}, identity=task_id,
        state=state, bindings={"plan": plan_id, "phase": phase_id},
    )
    if expected.resolve() != task_path.resolve():
        raise SystemExit(f"Task is not at its canonical location: {task_path}")
    if task_override is None:
        read_artifact(
            PLAN_CATALOG, "task", {"workspace_root": root}, identity=task_id,
            state=state, bindings={"plan": plan_id, "phase": phase_id},
        )
    phase_record = read_artifact(
        PLAN_CATALOG, "phase", {"workspace_root": root}, identity=phase_id,
        state=state, bindings={"plan": plan_id},
    )
    source_paths = _resolve_spec_paths(root, task_data, plan_data)
    records = source_obligation_records(task_data, label="Canonical task")
    for source_path in source_paths:
        from flow_specs import read_source, validate_source_links, is_flow_spec
        source_data, _body = read_source(source_path)
        if source_path.parent.name != "active" or source_data.get("status") != "verified":
            raise SystemExit(
                f"Task source specification must be canonical, active, and verified: {source_path}"
            )
        if is_flow_spec(source_data) or "source_node_ids" in task_data:
            validate_source_links({"data": source_data, "body": _body}, task_data, require_nodes=True)
    return root, task_path, task_data, phase_record["data"], records, source_paths


def _contains_resolved_source_record(value: Any, record: str) -> bool:
    if isinstance(value, str):
        return record in value
    if isinstance(value, dict):
        return any(_contains_resolved_source_record(item, record) for item in value.values())
    if isinstance(value, list):
        return any(_contains_resolved_source_record(item, record) for item in value)
    return False


STATIC_TASK_FIELDS = frozenset(
    {
        "id",
        "artifact_type",
        "schema_version",
        "plan_id",
        "phase_id",
        "name",
        "goal",
        "status",
        "order",
        "task_type",
        "date_created",
        "last_updated",
        "updated_at",
        "owner",
        "depends_on",
        "source_ids",
        "source_node_ids",
        "source_obligations",
        "truth_basis",
        "source_files",
        "target_files",
        "forbidden_files",
        "target_symbols",
        "interfaces",
        "steps",
        "completion_criteria",
        "methodology",
        "executor_profile",
        "acceptance_review",
        "allocated_rules",
        "allocated_skills",
        "validation",
        "evidence_reuse",
        "evidence_capability",
        "files",
        "project_metadata_required",
        "metadata_preflight",
        "repository_id",
        "repository_ids",
        "repository_target",
        "repository_preflight",
        "accepted_repository_baseline",
        "repository_baseline",
        "dependency_paths",
        "call_chains",
        "path",
        "accepted_result",
        "accepted_results",
        "accepted_result_reference",
        "accepted_result_references",
        "evidence_reference",
        "evidence_references",
        "handoff_contract",
    }
)


def _assert_static_task_fields(task: dict[str, Any], task_path: Path) -> None:
    unsupported = sorted(set(task) - STATIC_TASK_FIELDS)
    if unsupported:
        raise SystemExit(
            f"Task has unsupported static contract fields {', '.join(unsupported)}: {task_path}"
        )


def _is_proven_historical_cleanup_target(
    task: dict[str, Any],
    path: str,
    cleanup_baselines: Mapping[Path, str],
    planning_sources: Iterable[Path],
) -> bool:
    truth_basis = task.get("truth_basis") if isinstance(task.get("truth_basis"), dict) else {}
    purpose = str(truth_basis.get("purpose") or "").lower()
    criteria = " ".join(str(value).lower() for value in _as_list(task.get("completion_criteria")))
    if "remove" not in purpose or "absent from source" not in criteria:
        return False
    if not cleanup_baselines:
        for source_member in planning_sources:
            at_plan_head = subprocess.run(
                ["git", "-C", str(source_member), "cat-file", "-e", f"HEAD:{path}"],
                capture_output=True,
                text=True,
                check=False,
            )
            if at_plan_head.returncode == 0 and os.path.lexists(source_member / path):
                return True
        return False
    for source_member, baseline in cleanup_baselines.items():
        at_baseline = subprocess.run(
            ["git", "-C", str(source_member), "cat-file", "-e", f"{baseline}:{path}"],
            capture_output=True,
            text=True,
            check=False,
        )
        at_result = subprocess.run(
            ["git", "-C", str(source_member), "cat-file", "-e", f"HEAD:{path}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if at_baseline.returncode == 0 and at_result.returncode != 0 and not os.path.lexists(
            source_member / path
        ):
            return True
    return False


def _assert_no_source_local_execution_artifacts(
    task: dict[str, Any],
    task_path: Path,
    *,
    cleanup_baselines: Mapping[Path, str] | None = None,
    planning_sources: Iterable[Path] = (),
) -> None:
    files = task.get("files") if isinstance(task.get("files"), dict) else {}
    write_paths = _as_list(files.get("write")) or _as_list(task.get("target_files"))
    for value in write_paths:
        try:
            path = canonical_relative_path(str(value))
        except OwnershipBlocker:
            continue
        parts = Path(path).parts
        issue_eval = (
            len(parts) >= 2
            and parts[0] == "evals"
            and re.fullmatch(r"(?:wor|issue)[-_]?\d+", parts[1], re.IGNORECASE)
        )
        issue_test = (
            len(parts) == 2
            and parts[0] == "tests"
            and re.match(r"test_(?:wor|issue)[-_]?\d+(?:_|\.py)", parts[1], re.IGNORECASE)
        )
        workspace_execution = path == "orchestration/executions" or path.startswith(
            "orchestration/executions/"
        )
        historical_cleanup = (issue_eval or issue_test) and _is_proven_historical_cleanup_target(
            task, path, cleanup_baselines or {}, planning_sources
        )
        if workspace_execution or ((issue_eval or issue_test) and not historical_cleanup):
            raise SystemExit(
                f"Task write scope uses a source-local execution artifact path: {task_path}: {path}"
            )


def _portable_planning_sources(root: Path, *, allow_registry: bool = True) -> list[Path]:
    resolved_root = root.expanduser().resolve()
    sources: list[Path] = []
    if (resolved_root / ".work-bundle/project.yaml").is_file():
        if allow_registry:
            sources = _member_roots(resolved_root)
        if not sources:
            try:
                members = _portable_workspace_members(resolved_root)
            except SystemExit:
                members = []
            for member in members:
                candidate = (resolved_root / member["member_name"]).resolve()
                if candidate.is_dir() and candidate not in sources:
                    sources.append(candidate)
    if not sources and (resolved_root / ".git").exists():
        sources = [resolved_root]
    return sources


def _check_task_source_local_execution_artifacts(
    root: Path,
    task: dict[str, Any],
    task_path: Path,
    *,
    allow_registry: bool = True,
) -> None:
    cleanup_baselines: dict[Path, str] = {}
    task_plan_id = str(task.get("plan_id") or "")
    task_id = str(task.get("id") or "")
    if (
        task_plan_id
        and task_id
        and SAFE_ID_RE.fullmatch(task_plan_id)
        and SAFE_ID_RE.fullmatch(task_id)
    ):
        binding_path = _binding_path(root, task_plan_id, task_id)
        if binding_path.is_file():
            binding = _load_task_binding_ownership(root, task_plan_id, task_id)
            if binding["ownership"]["state"] != "released":
                _verify_binding_provenance(binding)
            baseline = binding.get("baseline") if isinstance(binding.get("baseline"), dict) else {}
            execution_path = str(binding.get("execution_path") or "")
            baseline_head = str(baseline.get("head") or "")
            if (
                binding["ownership"]["state"] != "released"
                and binding.get("plan_id") == task.get("plan_id")
                and binding.get("task_id") == task.get("id")
                and execution_path
                and baseline_head
            ):
                cleanup_baselines[Path(execution_path).expanduser().resolve()] = baseline_head
    planning_sources = _portable_planning_sources(root, allow_registry=allow_registry)
    _assert_no_source_local_execution_artifacts(
        task,
        task_path,
        cleanup_baselines=cleanup_baselines,
        planning_sources=planning_sources,
    )


def compile_task_authority(root: Path, task_path: Path) -> dict[str, Any]:
    """Compile current task authority without materializing runtime artifacts."""

    compile_args = argparse.Namespace(
        workspace_root=str(root),
        task=str(task_path),
        handoff=None,
        base=None,
        head=None,
        _resolved_root=str(root),
    )
    return _compile_task_brief(compile_args)[1]["task_brief"]


def _catalog_repository_ids(root: Path) -> set[str] | None:
    if not (root / ".work-bundle/project.yaml").is_file():
        return None
    try:
        metadata = _loaded_core._infrastructure.load_workspace_metadata(root)
    except _loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error
    return {str(item["id"]) for item in metadata["source_repositories"]}


def _validate_task_processes(
    task: dict[str, Any], *, repository_ids: set[str] | None = None,
) -> None:
    """Check declared process repository bindings without choosing validation."""
    for observation in task["validation"]:
        process = observation.get("process")
        if observation.get("kind") != "process" or not isinstance(process, dict):
            continue
        if repository_ids is not None and process["repository_id"] not in repository_ids:
            raise SystemExit(
                f"Task validation process references an unknown repository: "
                f"{observation['id']} -> {process['repository_id']}"
            )


def _validate_phase_dependencies(phases: dict[str, dict[str, Any]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(phase_id: str) -> None:
        if phase_id in visiting:
            raise SystemExit(f"phase dependency cycle includes {phase_id}")
        if phase_id in visited:
            return
        visiting.add(phase_id)
        for dependency in map(str, phases[phase_id]["depends_on"]):
            if dependency == phase_id or dependency not in phases:
                raise SystemExit(f"{phase_id} has impossible dependency {dependency}")
            visit(dependency)
        visiting.remove(phase_id)
        visited.add(phase_id)

    for phase_id in phases:
        visit(phase_id)


def _format_static_admission_error(err: Mapping[str, Any]) -> str:
    code = str(err.get("code") or "")
    if code == "task.dependency-cycle":
        return f"dependency cycle includes {err.get('task_id') or ''}".strip()
    if code == "phase.dependency-cycle":
        return f"phase dependency cycle includes {err.get('phase_id') or ''}".strip()
    return str(err.get("message") or code or "plan validation failed")


def static_plan_task_admission(
    root: Path, plan_path: Path, *, content: str | None = None
) -> list[dict[str, Any]]:
    """Thin compatibility wrapper delegating plan-wide admission to plan_validation."""

    plan_root = root / ".work-bundle/orchestration/plan"
    if not plan_path.resolve().is_relative_to(plan_root.resolve()):
        raise SystemExit("plan review static-admission-blocked: root plan escapes plan store")
    if content is not None:
        raise SystemExit(
            "plan review static-admission-blocked: in-memory plan content is not canonical stored authority"
        )
    plan, _ = _read_structured(plan_path)
    plan_id = _artifact_id(plan, "id", plan_path)
    canonical_plan_path, _canonical_plan = _find_plan(root, plan_id)
    if canonical_plan_path.resolve() != plan_path.resolve():
        raise SystemExit("plan review static-admission-blocked: root plan is not canonical")
    state = canonical_plan_path.resolve().relative_to(plan_root.resolve()).parts[0]
    from plan_validation import _validate_plan_core

    report, compiled = _validate_plan_core(root, plan_id, state=state, collect_briefs=True)
    if not report["valid"]:
        details = "; ".join(_format_static_admission_error(err) for err in report["errors"])
        raise SystemExit(f"plan review static-admission-blocked: {details}")
    return compiled


# Public and compatibility re-exports from extracted cohesive submodules.
from remote_preflight import (  # noqa: E402,F401
    REMOTE_TARGET_ENV_RE,
    REMOTE_TARGET_REPO_RE,
    _apply_local_remote_execution_preflight,
    _load_remote_module,
    _parse_remote_external_targets,
    _validate_portable_remote_external_targets,
)
from execution_bindings import (  # noqa: E402,F401
    _assert_no_overlapping_mutating_siblings,
    _binding_path,
    _git_head,
    _is_accepted_serial_predecessor,
    _iter_task_bindings,
    _load_task_binding_ownership,
    _maybe_bind_execution_from_args,
    _members_from_resolved_targets,
    _normalize_bound_path,
    _normalize_scope_paths_for_source,
    _observation_kwargs,
    _persist_binding,
    _portable_workspace_members,
    _read_binding_file,
    _source_member_prefixes,
    _verify_binding_provenance,
    _write_binding,
    capture_task_baseline_once,
    cmd_force_retire_task_binding,
    cmd_renew_task_execution_binding,
    create_or_load_task_execution_binding,
    force_retire_task_binding,
    load_task_execution_binding,
    renew_task_execution_binding,
    task_binding_started_at,
)
from brief_compiler import (  # noqa: E402,F401
    _FORBIDDEN_PROSE_CHARS_RE,
    _compile_accepted_dependencies,
    _compile_forbidden_scopes,
    _compile_outline_context,
    _compile_task_brief,
    _compile_task_brief_with_meta,
    _concurrent_sibling_target_files,
    _graph_ancestors,
    _infer_task_write_members,
    _load_plan_sibling_tasks,
    _merge_allocated_rules,
    _merge_allocated_skills,
    _normalize_forbidden_candidate,
    _normalize_skill_name,
    _parse_allocated_rule,
    _resolve_outline_projection,
    build_task_brief,
    cmd_build_task_brief,
    compile_task_candidate,
    static_task_brief,
)
from review_candidate import (  # noqa: E402,F401
    build_implementation_review_candidate,
    cmd_build_implementation_review_candidate,
)
