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
from pathlib import Path, PurePosixPath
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
REMOTE_TARGET_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REMOTE_TARGET_ENV_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
PLAN_CATALOG = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/artifact-family-catalog-v16.yaml"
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


def _capability_index_module() -> Any:
    name = "_work_bundle_semantic_capability_index"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    path = Path(__file__).resolve().parents[1] / "keep-summarizing" / "capability_index.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Unable to load semantic capability runtime: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


def _trusted_capability_node(index: Any, node: Any) -> bool:
    authority = {
        item.evidence_id
        for item in index.evidence
        if item.authority is True
        or isinstance(item.authority, str)
        and item.authority.casefold() in {"authoritative", "accepted", "current", "confirmed"}
    }
    return (
        node.lifecycle in {"grounded", "accepted"}
        and node.freshness == "current"
        and bool(set(node.evidence_ids) & authority)
    )


def capability_authority_delta(before: Any, after: Any) -> dict[str, list[str]]:
    """Describe authority changes without promoting candidate or stale semantic data."""
    before_nodes = {node.node_id: node for node in before.nodes}
    after_nodes = {node.node_id: node for node in after.nodes}
    before_trusted = {key for key, node in before_nodes.items() if _trusted_capability_node(before, node)}
    after_trusted = {key for key, node in after_nodes.items() if _trusted_capability_node(after, node)}
    shared = before_trusted & after_trusted
    changed = sorted(
        node_id
        for node_id in shared
        if before_nodes[node_id].to_dict() != after_nodes[node_id].to_dict()
    )
    advisory_only = sorted(
        node_id
        for node_id in after_nodes.keys() - before_nodes.keys()
        if not _trusted_capability_node(after, after_nodes[node_id])
    )
    return {
        "added": sorted(after_trusted - before_trusted),
        "removed": sorted(before_trusted - after_trusted),
        "changed": changed,
        "advisory_only": advisory_only,
    }


def project_capability_neighborhood(
    index: Any,
    query_text: str,
    *,
    depth: str = "standard",
    max_nodes: int = 32,
) -> dict[str, Any]:
    """Project a bounded, provenance-bearing semantic neighborhood into executor context."""
    capability = _capability_index_module()
    if depth not in capability.TRAVERSAL_DEPTHS:
        raise SystemExit("Capability projection depth must be light, standard, or deep")
    if not isinstance(max_nodes, int) or isinstance(max_nodes, bool) or max_nodes < 1:
        raise SystemExit("Capability projection max_nodes must be a positive integer")
    ranked = capability.rank_candidates(index, query_text)
    chosen: list[tuple[str, str, str | None]] = []
    seen: set[str] = set()
    gaps: list[str] = []
    obligations: list[dict[str, Any]] = []
    for family in required_evaluation_neighbors():
        matches = capability.rank_candidates(index, family)
        match = next((item for item in matches if item.trusted), None)
        if match is None:
            gaps.append(f"missing required evaluation neighbor: {family}")
            obligations.append({"obligation_id": f"neighbor:{family.replace(' ', '-')}", "kind": "evaluation_neighbor", "status": "blocked", "evidence_ids": []})
            continue
        obligations.append({"obligation_id": f"neighbor:{family.replace(' ', '-')}", "kind": "evaluation_neighbor", "status": "satisfied", "evidence_ids": list(index.node(match.node_id).evidence_ids)})
        if match.node_id not in seen:
            chosen.append((match.node_id, f"required_evaluation_neighbor:{family}", None))
            seen.add(match.node_id)
    for item in ranked:
        if item.trusted and item.node_id not in seen:
            chosen.append((item.node_id, "intent_match", None))
            seen.add(item.node_id)

    from dataclasses import replace
    trusted = {node.node_id for node in index.nodes if _trusted_capability_node(index, node)}
    graph = replace(index, nodes=tuple(node for node in index.nodes if node.node_id in trusted),
                    relations=tuple(edge for edge in index.relations
                                    if edge.from_id in trusted and edge.to_id in trusted))
    traversal = capability.traverse_capabilities(graph, list(seen), depth=depth, max_nodes=max_nodes) if seen else None
    if traversal:
        for entry in traversal.inclusions:
            if entry.node_id not in seen:
                chosen.append((entry.node_id, "typed_relation", None))
                seen.add(entry.node_id)
    included_candidates = chosen[:max_nodes]
    included_ids = {item[0] for item in included_candidates}
    frontier = sorted(({node_id for node_id, _, _ in chosen[max_nodes:]} |
                       set(traversal.frontier if traversal else ())) - included_ids)
    inclusions: list[dict[str, Any]] = []
    for rank, (node_id, reason, family) in enumerate(included_candidates, start=1):
        node = index.node(node_id)
        inclusion: dict[str, Any] = {
            "node_id": node_id, "reason": reason, "rank": rank,
            "evidence_ids": list(node.evidence_ids),
        }
        inclusions.append(inclusion)
    exclusions = []
    for node in sorted(index.nodes, key=lambda item: item.node_id):
        if _trusted_capability_node(index, node):
            continue
        reason = "stale" if node.freshness == "stale" else "non_authoritative"
        exclusions.append({"node_id": node.node_id, "reason": reason})
    query_tokens = {token.casefold() for token in re.findall(r"[A-Za-z0-9_]+", query_text)}
    trigger_map = {
        "permission": {"permission", "access"}, "ownership": {"owner", "ownership"},
        "destructive_effect": {"delete", "destructive", "remove"}, "data_effect": {"data", "database"},
        "external_effect": {"external", "remote", "network"}, "state_transition": {"state", "transition"},
        "compatibility": {"compatibility", "legacy"}, "evidence_conflict": {"conflict", "contradiction"},
    }
    triggers = [name for name, tokens in trigger_map.items() if query_tokens & tokens]
    source_payload = json.dumps(index.to_dict(), sort_keys=True, separators=(",", ":"))
    return {
        "query_id": f"query:{hashlib.sha256(query_text.encode('utf-8')).hexdigest()[:20]}",
        "query_text_digest": f"sha256:{hashlib.sha256(query_text.encode('utf-8')).hexdigest()}",
        "depth": depth,
        "obligations": obligations,
        "triggers": triggers,
        "inclusions": inclusions,
        "exclusions": exclusions,
        "frontier": [
            {"node_id": node_id, "information_value": 1.0, "evidence_cost": 1.0, "miss_risk": 1.0, "expand": True}
            for node_id in frontier
        ],
        "gaps": gaps,
        "stopping_reason": ("node_budget" if len(chosen) > max_nodes else
                            traversal.stopping_reason if traversal else "frontier_exhausted"),
        "source_index_digest": f"sha256:{hashlib.sha256(source_payload.encode('utf-8')).hexdigest()}",
    }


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


def _binding_path(control_root: Path, plan_id: str, task_id: str) -> Path:
    return control_root / ".work-bundle/runtime/execution" / plan_id / task_id / "execution-binding.json"


def _write_binding(path: Path, binding: dict[str, Any]) -> None:
    atomic_write_bytes(path, (json.dumps(binding, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _persist_binding(binding: dict[str, Any], control_root: Path) -> None:
    _write_binding(_binding_path(control_root, str(binding["plan_id"]), str(binding["task_id"])), binding)


def _read_binding_file(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise SystemExit("Task execution binding is missing harness provenance")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit("Task execution binding provenance is invalid") from error
    if not isinstance(document, dict):
        raise SystemExit("Task execution binding provenance is invalid")
    return document


def task_binding_started_at(control_root: Path, plan_id: str, task_id: str) -> str | None:
    """Observe creation of the exact current binding without rebuilding history."""
    try:
        binding = _read_binding_file(_binding_path(control_root.expanduser().resolve(), plan_id, task_id))
        if binding.get("plan_id") != plan_id or binding.get("task_id") != task_id:
            return None
        ownership = binding.get("ownership")
        if not isinstance(ownership, dict) or not _completion_provenance_module().matches_execution_binding_id(
            ownership.get("binding_id"),
            plan_id=plan_id,
            task_id=task_id,
            execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
        ):
            return None
        history = ownership.get("history")
        if not isinstance(history, list) or not history or not isinstance(history[0], dict):
            return None
        creation = history[0]
        if creation.get("from") != "active" or creation.get("to") != "active" or creation.get("owner") != task_id:
            return None
        timestamp = creation.get("timestamp")
        if not isinstance(timestamp, str) or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z", timestamp
        ) is None:
            return None
        _completion_provenance_module()._utc(timestamp, "binding creation timestamp")
        return timestamp
    except (OSError, SystemExit, ValueError, TypeError):
        return None


def _iter_task_bindings(control_root: Path) -> list[dict[str, Any]]:
    root = control_root / ".work-bundle/runtime/execution"
    if not root.is_dir():
        return []
    bindings: list[dict[str, Any]] = []
    for path in sorted(root.glob("*/*/execution-binding.json")):
        if path.is_file() and not path.is_symlink():
            bindings.append(_read_binding_file(path))
    return bindings


def _is_accepted_serial_predecessor(
    control_root: Path, binding: dict[str, Any], other: dict[str, Any],
) -> bool:
    """Observe compact acceptance; never release or rewrite retained ownership.

    Controllers stop executors before serial dispatch. Retained lifecycle
    ownership is not itself evidence that a completed executor is still running.
    """
    from review_identity import task_authority_identity_is_current, load_canonical_plan_tree

    if any(other.get(key) != binding.get(key) for key in ('plan_id', 'workspace_id', 'repository_id')):
        return False
    plan_id, task_id = str(other['plan_id']), str(other['task_id'])
    try:
        retained = _load_task_binding_ownership(control_root, plan_id, task_id)
        owner = retained['ownership']
        if (owner['state'] not in {'active', 'releasable'}
                or owner['original_owner'] != task_id or owner['current_owner'] != task_id
                or owner['repair_owner'] is not None or owner['rereview_owner'] is not None):
            return False
        _verify_binding_provenance(retained)
        tree = load_canonical_plan_tree(control_root, plan_id, state='active')
        tasks = tree['tasks']
        ancestors: set[str] = set()
        pending = list(tasks[str(binding['task_id'])]['depends_on'])
        while pending:
            dependency = str(pending.pop())
            if dependency not in ancestors:
                ancestors.add(dependency)
                pending.extend(tasks[dependency]['depends_on'])
        if task_id not in ancestors:
            return False
        anchors, bindings = {'workspace_root': control_root}, {'plan': plan_id, 'task': task_id}
        policy = family_policy(load_catalog(PLAN_CATALOG), 'accepted-task-result')
        directory = canonical_artifact_path(policy, anchors, identity='accepted-probe',
            state='active', bindings=bindings).parent
        records = []
        for path in directory.glob('*.accepted-task-result.yaml'):
            identity = str(read_yaml_mapping(path).get('id') or '')
            record = read_artifact(PLAN_CATALOG, 'accepted-task-result', anchors,
                identity=identity, state='active', bindings=bindings)
            if Path(record['path']) != path:
                return False
            records.append(record['data'])
        if len(records) != 1:
            return False
        accepted = records[0]
        current_authority = task_authority_identity_is_current(
            control_root, plan_id, task_id, accepted.get('authority_identity'))
        if (accepted.get('unresolved_material_defects')
                or not accepted.get('started_at')
                or accepted['started_at'] != task_binding_started_at(control_root, plan_id, task_id)):
            return False
        provenance = _completion_provenance_module()
        if provenance._utc(accepted.get('accepted_at'), 'acceptance time') < provenance._utc(
                owner['history'][-1]['timestamp'], 'ownership time'):
            return False
    except (OSError, SystemExit, ValueError, KeyError, TypeError):
        return False
    if not current_authority:
        raise SystemExit(
            'workspace-blocked: accepted predecessor authority is stale or unverifiable; '
            'historical acceptance is retained. The controller assesses current governing scope; '
            'this is not a concurrent-writer finding.'
        )
    return True


def _assert_no_overlapping_mutating_siblings(control_root: Path, binding: dict[str, Any]) -> None:
    execution_path = Path(str(binding.get("execution_path") or "")).resolve()
    for other in _iter_task_bindings(control_root):
        if other.get("plan_id") == binding.get("plan_id") and other.get("task_id") == binding.get("task_id"):
            continue
        other_path = Path(str(other.get("execution_path") or "")).resolve()
        if other_path != execution_path:
            continue
        if isinstance(other.get("ownership"), dict) and other["ownership"].get("state") == "released":
            _completion_provenance_module().validate_execution_binding_ownership(
                control_root / ".work-bundle/runtime/completion-provenance", other["ownership"])
            continue
        if other.get("mutating") is True and not _is_accepted_serial_predecessor(control_root, binding, other):
            raise SystemExit(
                "workspace-blocked: mutating sibling tasks on the same execution path must isolate via prepare_worktree or serialize"
            )


def _verify_binding_provenance(binding: dict[str, Any]) -> dict[str, Any]:
    ew = _execution_workspace_module()
    runtime_root = Path(str(binding.get("runtime_root") or ""))
    try:
        loaded = ew.load_state(
            runtime_root,
            str(binding.get("workspace_id") or ""),
            str(binding.get("execution_id") or ""),
            str(binding.get("repository_id") or ""),
        )
        status = ew.workspace_status(
            runtime_root,
            str(binding.get("workspace_id") or ""),
            str(binding.get("execution_id") or ""),
            str(binding.get("repository_id") or ""),
        )
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(f"Task execution binding provenance is stale: {error.code}") from error
    if status.get("status") != "active":
        raise SystemExit("Task execution binding provenance is stale or mismatched")
    state = loaded.get("execution_workspace_state") if isinstance(loaded.get("execution_workspace_state"), dict) else {}
    identity = loaded.get("git_identity") if isinstance(loaded.get("git_identity"), dict) else {}
    expected_path = Path(str(binding.get("execution_path") or "")).resolve()
    actual_path = Path(str(state.get("path") or "")).resolve()
    if expected_path != actual_path:
        raise SystemExit("Task execution binding path does not match execution-workspace provenance")
    stored_identity = binding.get("git_identity") if isinstance(binding.get("git_identity"), dict) else {}
    for key in ("source_repository", "git_common_dir", "git_dir", "branch_ref"):
        if stored_identity.get(key) != identity.get(key):
            raise SystemExit("Task execution binding Git provenance mismatch")
    return loaded


def _portable_workspace_members(root: Path) -> list[dict[str, str]]:
    """Read declared source_repositories from portable .work-bundle/project.yaml only."""
    metadata_path = root / ".work-bundle/project.yaml"
    if not metadata_path.is_file():
        return []
    try:
        metadata = _loaded_core._infrastructure.load_workspace_metadata(root)
    except _loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error
    members: list[dict[str, str]] = []
    for item in metadata.get("source_repositories", []):
        if not isinstance(item, Mapping):
            continue
        rid = str(item.get("id") or "").strip()
        if not rid:
            continue
        wb = item.get("workspace_binding")
        member_name = (
            str(wb.get("name") or "").strip()
            if isinstance(wb, Mapping)
            else ""
        ) or rid
        members.append({"id": rid, "member_name": member_name})
    return members


def _members_from_resolved_targets(
    control_root: Path, targets: Iterable[Mapping[str, Any]] | None
) -> list[dict[str, str]]:
    members: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in targets or ():
        if not isinstance(row, Mapping):
            continue
        meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        rid = str(meta.get("id") or "").strip()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        wb = meta.get("workspace_binding")
        member_name = (
            str(wb.get("name") or "").strip() if isinstance(wb, Mapping) else ""
        )
        if not member_name and row.get("path"):
            try:
                resolved_row = Path(str(row["path"])).resolve()
                if resolved_row != control_root and resolved_row.is_relative_to(control_root):
                    member_name = resolved_row.relative_to(control_root).as_posix()
            except OSError:
                pass
        members.append({"id": rid, "member_name": member_name or rid})
    return members


def _source_member_prefixes(
    control_root: Path,
    selected_source: Path,
    repository_id: str | None,
    *,
    resolved_targets: Iterable[Mapping[str, Any]] | None = None,
) -> tuple[list[str], set[str]]:
    """Return ordered member prefixes for selected_source plus other member prefixes."""
    resolved_control = control_root.expanduser().resolve()
    resolved_source = selected_source.expanduser().resolve()
    try:
        members = _portable_workspace_members(resolved_control)
    except SystemExit:
        if resolved_targets is None:
            raise
        members = _members_from_resolved_targets(resolved_control, resolved_targets)
    if not members and resolved_targets:
        members = _members_from_resolved_targets(resolved_control, resolved_targets)
    selected_prefixes: list[str] = []

    def _add_prefix(candidate: str | None) -> None:
        if not candidate:
            return
        cleaned = candidate.strip().strip("/")
        if cleaned and cleaned != "." and cleaned not in selected_prefixes:
            selected_prefixes.append(cleaned)

    if resolved_source != resolved_control:
        if resolved_source.is_relative_to(resolved_control):
            _add_prefix(resolved_source.relative_to(resolved_control).as_posix())
        if repository_id:
            for member in members:
                if member["id"] == repository_id:
                    _add_prefix(member["member_name"])
                    _add_prefix(member["id"])
            _add_prefix(repository_id)
    other_prefixes: set[str] = set()
    selected_set = set(selected_prefixes)
    for member in members:
        if repository_id and member["id"] == repository_id:
            continue
        for token in (member["member_name"], member["id"]):
            if token and token not in selected_set:
                other_prefixes.add(token)
    return selected_prefixes, other_prefixes


def _normalize_bound_path(
    raw_path: str,
    *,
    selected_prefixes: list[str],
    other_member_prefixes: set[str],
    allow_tree_pattern: bool = False,
    allow_cross_repo: bool = False,
) -> str:
    canonical = canonical_relative_path(raw_path, allow_tree_pattern=allow_tree_pattern)
    is_tree = allow_tree_pattern and canonical.endswith("/**")
    base = canonical[:-3] if is_tree else canonical
    for prefix in selected_prefixes:
        if base == prefix:
            if allow_cross_repo:
                return canonical
            raise OwnershipBlocker("workspace-blocked", "scope path names repository root")
        if base.startswith(prefix + "/"):
            inner = base[len(prefix) + 1:]
            return f"{inner}/**" if is_tree else inner
    first = PurePosixPath(base).parts[0] if PurePosixPath(base).parts else ""
    if first in other_member_prefixes or first == ".work-bundle":
        if allow_cross_repo:
            return canonical
        raise OwnershipBlocker("workspace-blocked", f"scope path escapes selected repository: {raw_path}")
    return canonical


def _normalize_scope_paths_for_source(
    paths: Iterable[str],
    *,
    selected_prefixes: list[str],
    other_member_prefixes: set[str],
    allow_tree_pattern: bool = False,
    allow_cross_repo: bool = False,
    label: str = "scope",
) -> list[str]:
    normalized: list[str] = []
    for raw in paths:
        try:
            item = _normalize_bound_path(
                str(raw),
                selected_prefixes=selected_prefixes,
                other_member_prefixes=other_member_prefixes,
                allow_tree_pattern=allow_tree_pattern,
                allow_cross_repo=allow_cross_repo,
            )
        except OwnershipBlocker as error:
            raise SystemExit(f"Task {label} is invalid for selected repository: {error.reason}") from error
        if item not in normalized:
            normalized.append(item)
    return normalized


def create_or_load_task_execution_binding(
    *,
    control_root: Path,
    plan_id: str,
    task_id: str,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    runtime_root: Path,
    write_scope: list[str] | None = None,
    forbidden_scope: list[str] | None = None,
    phase_id: str | None = None,
) -> dict[str, Any]:
    """Capture runtime provenance once; approved scope lives in the current task.

    Reuse preserves initial scope snapshots and baseline, not a second authority
    over an active same-owner task's subsequently qualified amendment.
    """
    control_root = control_root.expanduser().resolve()
    runtime_root = runtime_root.expanduser().resolve()
    try:
        raw_write_scope = [canonical_relative_path(path) for path in (write_scope or [])]
        raw_forbidden_scope = [
            canonical_relative_path(path, allow_tree_pattern=True)
            for path in (forbidden_scope or [])
        ]
    except OwnershipBlocker as error:
        raise SystemExit(f"Task execution binding scope is unsafe: {error.reason}") from error
    if phase_id is not None and (not isinstance(phase_id, str) or not SAFE_ID_RE.fullmatch(phase_id)):
        raise SystemExit("Task execution binding phase_id is invalid")
    plan_path, _ = _find_plan(control_root, plan_id)
    plan = read_structured_artifact(plan_path)
    if str(plan.get("status") or "").lower() != "verified":
        raise SystemExit("Task execution binding requires a verified canonical plan")
    targets: list[dict[str, Any]] = []
    canonical_phase_id: str | None = None
    task_paths = list((plan_path.parent / plan_id).glob(f"*/{task_id}.task.yaml"))
    if (control_root / ".work-bundle/project.yaml").is_file():
        from repository_preflight import resolve_target_repositories

        if len(task_paths) != 1:
            raise SystemExit("Task execution binding requires one canonical task")
        task = read_yaml_mapping(task_paths[0])
        if task.get("id") != task_id or task.get("plan_id") != plan_id or task.get("phase_id") != task_paths[0].parent.name:
            raise SystemExit("Task execution binding canonical task identity mismatch")
        canonical_phase_id = str(task["phase_id"])
        files = task.get("files") if isinstance(task.get("files"), dict) else {}
        if not (_as_list(files.get("write")) or _as_list(task.get("target_files"))):
            raise SystemExit("Task execution binding requires a canonical write target")
        targets = resolve_target_repositories(control_root, task_files=[task_paths[0]])
        write_members = {
            str(row["metadata"]["id"])
            for row in targets
            if row["source"] == "task-write-scope" and isinstance(row.get("metadata"), dict)
        }
        if write_members != {repository_id}:
            raise SystemExit("Task execution binding repository mismatch with canonical write target")
    elif len(task_paths) == 1:
        task = read_yaml_mapping(task_paths[0])
        if isinstance(task.get("phase_id"), str) and SAFE_ID_RE.fullmatch(task["phase_id"]):
            canonical_phase_id = str(task["phase_id"])
    resolved_phase_id = phase_id if phase_id is not None else canonical_phase_id
    if phase_id is not None and canonical_phase_id is not None and phase_id != canonical_phase_id:
        raise SystemExit("Task execution binding phase_id mismatch with canonical task")
    path = _binding_path(control_root, plan_id, task_id)
    if path.exists():
        binding = load_task_execution_binding(control_root, plan_id, task_id)
        for field, value in (
            ("workspace_id", workspace_id),
            ("execution_id", execution_id),
            ("repository_id", repository_id),
        ):
            if str(binding.get(field) or "") != str(value):
                raise SystemExit(f"Task execution binding {field} mismatch")
        if phase_id is not None and binding.get("phase_id") not in (None, phase_id):
            raise SystemExit("Task execution binding phase_id mismatch")
        if Path(str(binding.get("runtime_root") or "")).resolve() != runtime_root:
            raise SystemExit("Task execution binding runtime root mismatch")
        _verify_binding_provenance(binding)
        _assert_no_overlapping_mutating_siblings(control_root, binding)
        return binding
    loaded = _execution_workspace_module().load_state(runtime_root, workspace_id, execution_id, repository_id)
    state = loaded["execution_workspace_state"]
    identity = loaded["git_identity"]
    source = Path(str(identity['source_repository'])).resolve()
    selected: list[dict[str, Any]] = []
    if (control_root / '.work-bundle/project.yaml').is_file():
        selected = [row for row in targets if isinstance(row.get('metadata'), dict)
                    and row['metadata'].get('id') == repository_id]
        if selected:
            source = Path(str(selected[0]['path'])).resolve()
        common = subprocess.run(['git', '-C', str(source), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                capture_output=True, text=True, check=False)
        if common.returncode or Path(common.stdout.strip()).resolve() != Path(str(identity['git_common_dir'])).resolve():
            raise SystemExit('Task execution binding source Git identity does not match the selected repository')
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, source, repository_id, resolved_targets=targets
    )
    canonical_write_scope = _normalize_scope_paths_for_source(
        raw_write_scope,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="execution binding write scope",
    )
    canonical_forbidden_scope = _normalize_scope_paths_for_source(
        raw_forbidden_scope,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="execution binding forbidden scope",
    )
    repository = selected[0]["metadata"] if (control_root / '.work-bundle/project.yaml').is_file() and selected else None
    ew = _execution_workspace_module()
    try:
        ew._require_working_branch(str(state["branch"]), repository)
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(error.code) from error
    source_spec = read_artifact(PLAN_CATALOG, 'specification', {'workspace_root': control_root},
                                identity=str(plan['source_spec_id']), state='active')['data']
    required = any((authority.get('execution_workspace') or {}).get('isolation') == 'required'
                   for authority in (source_spec, plan))
    if required:
        actual = Path(str(state['path'])).resolve()
        branch = subprocess.run(['git', '-C', str(source), 'symbolic-ref', '-q', 'HEAD'],
                                capture_output=True, text=True, check=False)
        if actual == source or branch.returncode != 0 or not identity.get('branch_ref') or identity['branch_ref'] == branch.stdout.strip():
            raise SystemExit('Task policy requires an isolated execution checkout and branch, not the permanent source member')
    target_kind = "isolated_worktree" if state.get("kind") == "worktree" else "git_backed"
    binding: dict[str, Any] = {
        "plan_id": plan_id,
        "task_id": task_id,
        **({"phase_id": resolved_phase_id} if resolved_phase_id is not None else {}),
        "control_root": str(control_root),
        "workspace_id": workspace_id,
        "execution_id": execution_id,
        "repository_id": repository_id,
        "runtime_root": str(runtime_root),
        "execution_path": str(Path(str(state["path"])).resolve()),
        "state_path": loaded["state_path"],
        "git_identity": identity,
        "write_scope": canonical_write_scope,
        "forbidden_scope": canonical_forbidden_scope,
        "mutating": True,
        "baseline": None,
    }
    _verify_binding_provenance(binding)
    _assert_no_overlapping_mutating_siblings(control_root, binding)
    provenance = _completion_provenance_module()
    store_root = control_root / ".work-bundle/runtime/completion-provenance"
    binding["ownership"] = provenance.execution_binding_ownership(
        store_root, binding_id=provenance.execution_binding_id(plan_id, task_id, execution_id),
        target_kind=target_kind, owner=task_id,
    )
    try:
        _persist_binding(binding, control_root)
    except (Exception, SystemExit) as error:
        try:
            provenance.discard_uninstalled_execution_binding_registration(
                store_root, ownership=binding["ownership"], owner=task_id,
                target_kind=target_kind, binding_path=path,
            )
        except (Exception, SystemExit) as rollback_error:
            raise SystemExit(json.dumps({
                "status": "partial", "code": "WB_BINDING_CREATION_PARTIAL_EFFECT",
                "plan_id": plan_id, "task_id": task_id, "execution_id": execution_id,
                "completed_operations": ["execution-binding-ownership"],
                "binding_path_present": path.exists() or path.is_symlink(),
                "error": str(error), "rollback_refusal": str(rollback_error),
            }, sort_keys=True)) from error
        raise
    return binding


def _load_task_binding_ownership(control_root: Path, plan_id: str, task_id: str) -> dict[str, Any]:
    """Read current ownership without depending on a released execution's workspace."""
    binding = _read_binding_file(_binding_path(control_root.expanduser().resolve(), plan_id, task_id))
    if "ownership" not in binding:
        raise SystemExit("Task execution binding ownership is invalid")
    required = {
        "plan_id",
        "task_id",
        "workspace_id",
        "execution_id",
        "repository_id",
        "runtime_root",
        "execution_path",
        "state_path",
        "git_identity",
        "ownership",
    }
    if not required.issubset(binding):
        raise SystemExit("Task execution binding provenance is invalid")
    if binding.get("plan_id") != plan_id or binding.get("task_id") != task_id:
        raise SystemExit("Task execution binding identity mismatch")
    provenance = _completion_provenance_module()
    try:
        ownership, reconciled = provenance.reconcile_released_binding_ownership(
            control_root.expanduser().resolve() / ".work-bundle/runtime/completion-provenance",
            binding["ownership"],
        )
    except (KeyError, TypeError, provenance.CompletionProvenanceError) as error:
        raise SystemExit("Task execution binding ownership is invalid") from error
    if not provenance.matches_execution_binding_id(
        ownership.get("binding_id"),
        plan_id=plan_id,
        task_id=task_id,
        execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
    ):
        raise SystemExit("Task execution binding ownership identity mismatch")
    if reconciled:
        return {**binding, "ownership": ownership}
    return binding


def load_task_execution_binding(control_root: Path, plan_id: str, task_id: str) -> dict[str, Any]:
    binding = _load_task_binding_ownership(control_root, plan_id, task_id)
    if binding["ownership"]["state"] == "released":
        raise SystemExit("Task execution binding is released; explicit renewal is required")
    _verify_binding_provenance(binding)
    return binding


def renew_task_execution_binding(
    *, control_root: Path, plan_id: str, task_id: str, controller_authorized: bool,
    prior_execution_id: str, prior_ownership_transition_id: str,
    workspace_id: str, execution_id: str, repository_id: str, runtime_root: Path,
    write_scope: list[str], forbidden_scope: list[str] | None = None,
) -> dict[str, Any]:
    """Install one fresh binding for an explicitly authorized affected-task amendment.

    Controller judgment authorizes the amendment. This owner checks exact current
    identities, declared scope, released prior ownership, and fresh execution facts.
    """
    if controller_authorized is not True:
        raise SystemExit("Task binding renewal requires explicit controller authorization")
    control_root = control_root.expanduser().resolve()
    runtime_root = runtime_root.expanduser().resolve()
    plan_path, plan = _find_plan(control_root, plan_id)
    if plan_path.parent.name != "active" or plan.get("status") != "verified":
        raise SystemExit("Task binding renewal requires a current qualified canonical plan")
    from review_identity import load_canonical_plan_tree, canonical_task_authority_identity
    tree = load_canonical_plan_tree(control_root, plan_id, state="active")
    if task_id not in tree["tasks"]:
        raise SystemExit("Task binding renewal requires the exact canonical task")
    task = tree["tasks"][task_id]
    task_phase_id = str(task["phase_id"])
    task_path = canonical_artifact_path(family_policy(load_catalog(PLAN_CATALOG), "task"),
        {"workspace_root": control_root}, identity=task_id, state="active",
        bindings={"plan": plan_id, "phase": task_phase_id})
    from repository_preflight import resolve_target_repositories
    metadata = _loaded_core._infrastructure.load_workspace_metadata(control_root)
    if metadata["workspace"]["id"] != workspace_id:
        raise SystemExit("Task binding renewal workspace mismatch")
    targets = [row for row in resolve_target_repositories(control_root, task_files=[task_path])
               if row["source"] == "task-write-scope"]
    if len(targets) != 1 or str(targets[0]["metadata"]["id"]) != repository_id:
        raise SystemExit("Task binding renewal repository mismatch with canonical write target")
    selected_source = Path(str(targets[0]["path"])).resolve()
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, selected_source, repository_id, resolved_targets=targets
    )

    compile_args = argparse.Namespace(
        workspace_root=str(control_root),
        task=str(task_path),
        handoff=None,
        base=None,
        head=None,
        _resolved_root=str(control_root),
    )
    _target, compiled_envelope, compile_meta = _compile_task_brief_with_meta(compile_args)
    brief = compiled_envelope["task_brief"]
    authority_identity = canonical_task_authority_identity(control_root, plan_id, task_id)

    canonical_write = _normalize_scope_paths_for_source(
        brief["files"]["write"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="write scope",
    )
    canonical_forbidden = _normalize_scope_paths_for_source(
        brief["files"]["forbidden"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="forbidden scope",
    )
    canonical_static_forbidden = _normalize_scope_paths_for_source(
        compile_meta["static_forbidden"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="forbidden scope",
    )

    raw_write = _task_scope_paths(write_scope, control_root, "write scope")
    approved_write = _normalize_scope_paths_for_source(
        raw_write,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="binding renewal write scope",
    )
    for item in approved_write:
        if _directory_or_module_write_path(item, selected_source):
            raise SystemExit(f"Task write scope is a directory or module path and fails closed: {item}")
    if not approved_write or sorted(approved_write) != sorted(canonical_write):
        raise SystemExit("Task binding renewal scope does not match current canonical approved scope")
    if forbidden_scope is None:
        approved_forbidden = list(canonical_forbidden)
    else:
        raw_forbidden = _task_scope_paths(forbidden_scope, control_root, "forbidden scope")
        caller_forbidden = _normalize_scope_paths_for_source(
            raw_forbidden,
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="binding renewal forbidden scope",
        )
        if _scopes_overlap(approved_write, caller_forbidden):
            raise SystemExit("Task binding renewal write scope overlaps forbidden scope")
        if sorted(caller_forbidden) in (
            sorted(canonical_forbidden),
            sorted(canonical_static_forbidden),
        ):
            approved_forbidden = list(canonical_forbidden)
        else:
            raise SystemExit("Task binding renewal scope does not match current canonical approved scope")
    if _scopes_overlap(approved_write, approved_forbidden):
        raise SystemExit("Task binding renewal write scope overlaps forbidden scope")

    current = _load_task_binding_ownership(control_root, plan_id, task_id)
    if current["workspace_id"] != workspace_id or current["repository_id"] != repository_id:
        raise SystemExit("Task binding renewal prior workspace/repository mismatch")
    renewal = {"execution_id": prior_execution_id, "ownership_transition_id": prior_ownership_transition_id}
    if execution_id == prior_execution_id:
        raise SystemExit("Task binding renewal requires a fresh execution identity")
    if current["execution_id"] == execution_id:
        current_forbidden = _normalize_scope_paths_for_source(
            current.get("forbidden_scope") or [],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="current binding forbidden scope",
        )
        all_sibling_targets = _normalize_scope_paths_for_source(
            compile_meta.get("all_plan_sibling_targets") or [],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="plan sibling targets",
        )
        static_set = set(canonical_static_forbidden)
        current_forbidden_set = set(current_forbidden)
        allowed_dynamic_universe = static_set | set(approved_forbidden) | set(all_sibling_targets)
        forbidden_matches = (
            sorted(current_forbidden) == sorted(approved_forbidden)
            or (
                static_set.issubset(current_forbidden_set)
                and current_forbidden_set.issubset(allowed_dynamic_universe)
                and not _scopes_overlap(approved_write, current_forbidden)
            )
        )
        if (current.get("renewal") != renewal or current.get("runtime_root") != str(runtime_root)
            or current.get("phase_id") not in (None, task_phase_id)
            or sorted(current.get("write_scope") or []) != sorted(approved_write)
            or not forbidden_matches
            or current.get("task_authority_identity") != authority_identity
            or current["ownership"]["state"] != "active" or current["ownership"]["current_owner"] != task_id):
            raise SystemExit("Task binding renewal retry identity mismatch")
        _verify_binding_provenance(current)
        _assert_no_overlapping_mutating_siblings(control_root, current)
        return current
    prior = current["ownership"]
    if (current["execution_id"] != prior_execution_id
        or prior["history"][-1]["transition_id"] != prior_ownership_transition_id):
        raise SystemExit("Task binding renewal prior identity mismatch")
    if (prior["state"] != "released" or prior["original_owner"] != task_id
        or prior["current_owner"] != task_id or prior["repair_owner"] is not None
        or prior["rereview_owner"] is not None or prior["releasable"] is not True):
        raise SystemExit("Task binding renewal requires released ownership; return to the current owner")
    ew = _execution_workspace_module()
    try:
        loaded = ew.preflight_fresh_binding(runtime_root, workspace_id, execution_id, repository_id,
            created_for=task_id, source_repository=selected_source, repository=targets[0]["metadata"])
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(f"Task binding renewal workspace refused: {error.code}") from error
    state, identity = loaded["execution_workspace_state"], loaded["git_identity"]
    execution_path = Path(str(state["path"])).resolve()
    if execution_path == Path(str(current["execution_path"])).resolve():
        raise SystemExit("Task binding renewal cannot reuse the old execution workspace")
    for relative in approved_write:
        if not (execution_path / relative).resolve(strict=False).is_relative_to(execution_path):
            raise SystemExit("Task binding renewal write scope escapes fresh execution workspace")
    baseline = capture_repository_evidence(execution_path)
    if baseline["status"] != "clean" or baseline["entries"]:
        raise SystemExit("Task binding renewal requires a clean baseline")
    if baseline["head"] != identity["head"] or baseline["head"] != _git_head(selected_source):
        raise SystemExit("Task binding renewal baseline does not match the current selected repository")
    fresh = {**current, "phase_id": task_phase_id, "execution_id": execution_id, "runtime_root": str(runtime_root),
        "execution_path": str(execution_path), "state_path": loaded["state_path"], "git_identity": identity,
        "write_scope": approved_write, "forbidden_scope": approved_forbidden, "baseline": baseline,
        "renewal": renewal, "task_authority_identity": authority_identity, "mutating": True}
    _assert_no_overlapping_mutating_siblings(control_root, fresh)
    effects: list[str] = []
    provenance = _completion_provenance_module()
    def install(ownership: dict[str, Any]) -> None:
        if _read_binding_file(_binding_path(control_root, plan_id, task_id)) != current:
            raise SystemExit("Task binding renewal current binding changed concurrently")
        fresh["ownership"] = ownership
        _persist_binding(fresh, control_root)
        effects.append("current-task-binding")
    try:
        provenance.renew_execution_binding_ownership(
            control_root / ".work-bundle/runtime/completion-provenance", prior_ownership=prior,
            target_kind="isolated_worktree" if state["kind"] == "worktree" else "git_backed",
            owner=task_id, install=install,
            new_binding_id=provenance.execution_binding_id(plan_id, task_id, execution_id))
    except (Exception, SystemExit) as error:
        if effects:
            raise SystemExit(json.dumps({"status": "partial", "code": "WB_BINDING_RENEWAL_PARTIAL_EFFECT",
                "plan_id": plan_id, "task_id": task_id, "execution_id": execution_id,
                "completed_operations": effects, "error": str(error)}, sort_keys=True)) from error
        raise SystemExit(f"Task binding renewal refused: {error}") from error
    return fresh


def _git_head(root: Path) -> str:
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit("Task binding renewal selected repository HEAD is unavailable")
    return result.stdout.strip()


def cmd_renew_task_execution_binding(args: argparse.Namespace) -> None:
    if not (args.workspace_id and args.execution_id and args.repository_id):
        raise SystemExit("Task binding renewal requires workspace, execution, and repository IDs")
    binding = renew_task_execution_binding(control_root=resolve_workspace_root(args),
        plan_id=args.plan_id, task_id=args.task_id, controller_authorized=args.controller_authorized,
        prior_execution_id=args.prior_execution_id, prior_ownership_transition_id=args.prior_ownership_transition_id,
        workspace_id=args.workspace_id, execution_id=args.execution_id, repository_id=args.repository_id,
        runtime_root=Path(args.execution_runtime_root or str(_execution_workspace_module().default_runtime_root())),
        write_scope=args.write_scope, forbidden_scope=args.forbidden_scope)
    print(json.dumps(binding, sort_keys=True))














def capture_task_baseline_once(binding: dict[str, Any], control_root: Path | None = None) -> dict[str, Any]:
    existing = binding.get("baseline")
    if isinstance(existing, dict) and existing.get("head"):
        return binding
    try:
        evidence = capture_repository_evidence(Path(str(binding["execution_path"])))
    except RuntimeError as error:
        raise SystemExit(str(error)) from error
    updated = dict(binding)
    updated["baseline"] = evidence
    root = control_root or Path(str(binding.get("control_root") or ""))
    if not root.is_dir():
        raise SystemExit("Task execution binding control root is required to persist baseline")
    _persist_binding(updated, root)
    return updated

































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
) -> tuple[Path, Path, dict[str, Any], dict[str, str], list[Path]]:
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


def compile_task_authority(root: Path, task_path: Path) -> dict[str, Any]:
    """Compile current task authority without materializing runtime artifacts."""

    compile_args = argparse.Namespace(
        workspace_root=str(root),
        task=str(task_path),
        handoff=None,
        base=None,
        head=None,
    )
    return _compile_task_brief(compile_args)[1]["task_brief"]


def static_task_brief(root: Path, task_path: Path) -> dict[str, Any]:
    """Compile one task's static authority without runtime bindings or dependency results."""

    task, _ = _read_structured(task_path)
    _assert_static_task_fields(task, task_path)
    cleanup_baselines: dict[Path, str] = {}
    task_plan_id = str(task.get("plan_id") or "")
    task_id = str(task.get("id") or "")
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
    planning_sources = _member_roots(root) if (root / ".work-bundle/project.yaml").is_file() else []
    if not planning_sources and (root / ".git").exists():
        planning_sources = [root]
    _assert_no_source_local_execution_artifacts(
        task,
        task_path,
        cleanup_baselines=cleanup_baselines,
        planning_sources=planning_sources,
    )
    return compile_task_authority(root, task_path)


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


def static_plan_task_admission(
    root: Path, plan_path: Path, *, content: str | None = None
) -> list[dict[str, Any]]:
    """Compile and statically admit every task belonging to one executable plan."""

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
    state = canonical_plan_path.relative_to(plan_root).parts[0]
    phase_index = rebuild_index(
        PLAN_CATALOG, "phase", {"workspace_root": root}
    )
    phase_rows = [
        json.loads(line)
        for line in Path(str(phase_index["path"])).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    phase_rows = [row for row in phase_rows if str(row.get("plan_id") or "") == plan_id]
    phase_data: dict[str, dict[str, Any]] = {}
    for row in phase_rows:
        phase_id = str(row["id"])
        stored = read_artifact(
            PLAN_CATALOG, "phase", {"workspace_root": root}, identity=phase_id,
            state=state, bindings={"plan": plan_id},
        )
        phase_data[phase_id] = dict(stored["data"])
    declared_phase_ids = {
        str(item.get("id") or "") for item in _as_list(plan.get("phase_index"))
        if isinstance(item, dict)
    }
    if declared_phase_ids != set(phase_data):
        raise SystemExit(
            "plan review static-admission-blocked: root phase_index does not match canonical phases"
        )
    task_paths: list[Path] = []
    task_index = rebuild_index(
        PLAN_CATALOG, "task", {"workspace_root": root}
    )
    task_rows: list[dict[str, Any]] = []
    for line in Path(str(task_index["path"])).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        if str(data.get("plan_id") or "") != plan_id:
            continue
        task_rows.append(data)
        path = canonical_artifact_path(
            family_policy(load_catalog(PLAN_CATALOG), "task"),
            {"workspace_root": root}, identity=str(data["id"]), state=state,
            bindings={"plan": plan_id, "phase": str(data["phase_id"])},
        )
        if not path.is_file():
            raise SystemExit(
                f"plan review static-admission-blocked: task is not in plan lifecycle state: {data['id']}"
            )
        task_paths.append(path)
    task_ids_by_phase = {
        phase_id: {
            str(row["id"]) for row in task_rows if str(row.get("phase_id") or "") == phase_id
        }
        for phase_id in phase_data
    }
    for phase_id, data in phase_data.items():
        declared = {
            str(item.get("id") or "") for item in _as_list(data.get("task_index"))
            if isinstance(item, dict)
        }
        if declared != task_ids_by_phase[phase_id]:
            raise SystemExit(
                f"plan review static-admission-blocked: {phase_id} task_index does not match canonical tasks"
            )
    all_task_ids = {str(row["id"]) for row in task_rows}
    validation_ids = {
        str(item.get("id") or "") for item in _as_list(plan.get("validation_strategy"))
        if isinstance(item, dict)
    }
    for coverage in _as_list(plan.get("source_coverage")):
        if not isinstance(coverage, dict):
            continue
        unknown_phases = set(map(str, _as_list(coverage.get("phase_ids")))) - set(phase_data)
        unknown_tasks = set(map(str, _as_list(coverage.get("task_ids")))) - all_task_ids
        unknown_validation = set(map(str, _as_list(coverage.get("validation_ids")))) - validation_ids
        if unknown_phases or unknown_tasks or unknown_validation:
            raise SystemExit(
                "plan review static-admission-blocked: source_coverage references unknown plan members or validation IDs"
            )
    try:
        _validate_phase_dependencies(phase_data)
    except SystemExit as error:
        raise SystemExit(f"plan review static-admission-blocked: {error}") from error
    compiled: list[dict[str, Any]] = []
    by_id: dict[str, Path] = {}
    for task_path in task_paths:
        try:
            brief = static_task_brief(root, task_path)
        except SystemExit as error:
            raise SystemExit(
                f"plan review static-admission-blocked: {task_path}: {error}"
            ) from error
        task_id = str(brief["task_id"])
        if task_id in by_id:
            raise SystemExit(
                f"plan review static-admission-blocked: duplicate task ID {task_id}: "
                f"{by_id[task_id]} and {task_path}"
            )
        by_id[task_id] = task_path
        compiled.append(brief)
    task_ids = set(by_id)
    dependencies = {
        str(brief["task_id"]): [str(value) for value in _as_list(brief.get("depends_on"))]
        for brief in compiled
    }
    for task_id, required in dependencies.items():
        invalid = [value for value in required if value == task_id or value not in task_ids]
        if invalid:
            raise SystemExit(
                f"plan review static-admission-blocked: {task_id} has impossible dependency "
                f"{', '.join(invalid)}"
            )
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise SystemExit(
                f"plan review static-admission-blocked: dependency cycle includes {task_id}"
            )
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in dependencies[task_id]:
            visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task_id in dependencies:
        visit(task_id)
    try:
        repository_ids = _catalog_repository_ids(root)
        for task_id, path in by_id.items():
            _validate_task_processes(_read_structured(path)[0], repository_ids=repository_ids)
    except SystemExit as error:
        raise SystemExit(f"plan review static-admission-blocked: {error}") from error
    return compiled


def _load_remote_module(name: str) -> Any:
    """Lazily load a module from scripts/remote/ without colliding across script families."""
    remote_dir = Path(__file__).resolve().parents[1] / "remote"
    models_path = remote_dir / "models.py"
    existing_models = sys.modules.get("wb_remote_models")
    if (
        existing_models is None
        or Path(str(getattr(existing_models, "__file__", ""))).resolve() != models_path.resolve()
    ):
        spec = importlib.util.spec_from_file_location("wb_remote_models", models_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load remote models module: {models_path}")
        models_mod = importlib.util.module_from_spec(spec)
        sys.modules["wb_remote_models"] = models_mod
        spec.loader.exec_module(models_mod)
    else:
        models_mod = existing_models
    if name == "models":
        return models_mod
    return models_mod.load_remote_module(name)


def _parse_remote_external_targets(
    external_targets: Iterable[Any],
) -> list[tuple[str, str, str]]:
    """Extract (target_id, repository_id, env) tuples for remote.<repository_id>.<env> targets."""
    parsed: list[tuple[str, str, str]] = []
    for item in external_targets:
        if not isinstance(item, Mapping):
            continue
        target_id = item.get("target_id")
        if not isinstance(target_id, str) or not target_id.startswith("remote."):
            continue
        parts = target_id.split(".")
        if (
            len(parts) != 3
            or not REMOTE_TARGET_REPO_RE.fullmatch(parts[1])
            or not REMOTE_TARGET_ENV_RE.fullmatch(parts[2])
        ):
            raise SystemExit(
                f"Invalid remote external_target '{target_id}': "
                "expected 'remote.<repository_id>.<env>' where repository_id matches "
                "^[a-z0-9][a-z0-9-]*$ and env matches ^[a-z0-9][a-z0-9_-]*$"
            )
        parsed.append((target_id, parts[1], parts[2]))
    return parsed


def _validate_portable_remote_external_targets(
    root: Path, external_targets: Iterable[Any]
) -> list[tuple[str, str, str]]:
    """Phase (a) portable check: validate remote.<repo>.<env> against project.yaml only (zero bindings.yaml I/O)."""
    parsed = _parse_remote_external_targets(external_targets)
    if not parsed:
        return []
    metadata_path = root / ".work-bundle/project.yaml"
    if not metadata_path.is_file():
        target_id, repo_id, env_name = parsed[0]
        raise SystemExit(
            f"Remote external_target '{target_id}' requires .work-bundle/project.yaml "
            f"declaring repository '{repo_id}' and environment '{env_name}'"
        )
    try:
        metadata = _loaded_core._infrastructure.load_workspace_metadata(root)
    except _loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error
    repos_by_id = {
        str(item["id"]): item
        for item in metadata.get("source_repositories", [])
        if isinstance(item, Mapping) and item.get("id")
    }
    for target_id, repo_id, env_name in parsed:
        repo = repos_by_id.get(repo_id)
        if repo is None:
            raise SystemExit(
                f"Remote external_target '{target_id}' references unknown repository '{repo_id}'"
            )
        marker = repo.get("remote_execution")
        if not isinstance(marker, Mapping):
            raise SystemExit(
                f"Remote external_target '{target_id}' references repository '{repo_id}' "
                "which has no remote_execution marker in .work-bundle/project.yaml"
            )
        environments = marker.get("environments")
        if not isinstance(environments, Mapping) or env_name not in environments:
            raise SystemExit(
                f"Remote external_target '{target_id}' references undeclared environment "
                f"'{env_name}' on repository '{repo_id}'"
            )
    return parsed


def _apply_local_remote_execution_preflight(
    args: argparse.Namespace, task_brief: dict[str, Any]
) -> None:
    """Phase (b) device-local check: strictly in build_task_brief() only (never in static admission).

    Enforces local bindings for explicitly selected remote.<repo>.<env> targets and for
    mode='required' repos targeted by >=1 kind='process' validation item (unless an explicit
    remote target was chosen for that repo), and projects non-secret remote_execution context.
    """
    root = Path(str((task_brief.get("workspace") or {}).get("root") or resolve_workspace_root(args)))
    if not (root / ".work-bundle/project.yaml").is_file():
        return
    try:
        metadata = _loaded_core._infrastructure.load_workspace_metadata(root)
    except _loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error

    workspace_id = str((metadata.get("workspace") or {}).get("id") or "")
    source_repos = [
        item
        for item in metadata.get("source_repositories", [])
        if isinstance(item, Mapping) and item.get("id")
    ]
    repo_markers: dict[str, dict[str, Any]] = {
        str(item["id"]): dict(item["remote_execution"])
        for item in source_repos
        if isinstance(item.get("remote_execution"), Mapping)
    }
    if not repo_markers:
        return

    explicit_targets = _parse_remote_external_targets(
        (task_brief.get("interfaces") or {}).get("external_targets") or ()
    )
    explicit_envs_by_repo: dict[str, list[str]] = {}
    for _target_id, repo_id, env_name in explicit_targets:
        explicit_envs_by_repo.setdefault(repo_id, []).append(env_name)

    process_repo_ids: set[str] = set()
    for item in task_brief.get("validation") or []:
        if not isinstance(item, Mapping) or item.get("kind") != "process":
            continue
        process = item.get("process")
        if isinstance(process, Mapping) and process.get("repository_id"):
            process_repo_ids.add(str(process["repository_id"]))

    scoped_repo_ids: set[str] = set(explicit_envs_by_repo) | process_repo_ids
    member_name_to_id: dict[str, str] = {}
    for repo in source_repos:
        rid = str(repo["id"])
        member_name_to_id[rid] = rid
        wb = repo.get("workspace_binding")
        if isinstance(wb, Mapping) and wb.get("name"):
            member_name_to_id[str(wb["name"])] = rid
    files_map = task_brief.get("files") if isinstance(task_brief.get("files"), Mapping) else {}
    for scope_key in ("read", "write"):
        for raw_path in files_map.get(scope_key) or []:
            first = Path(str(raw_path)).parts[0] if Path(str(raw_path)).parts else ""
            if first in member_name_to_id:
                scoped_repo_ids.add(member_name_to_id[first])
    if len(source_repos) == 1:
        scoped_repo_ids.add(str(source_repos[0]["id"]))

    relevant_repo_ids = sorted(rid for rid in scoped_repo_ids if rid in repo_markers)
    if not relevant_repo_ids and not explicit_targets:
        return

    cfg = _loaded_core._infrastructure.resolve_config_root(getattr(args, "config_root", None))
    models = _load_remote_module("models")
    remote_registry = _load_remote_module("registry")

    machines: dict[str, Any] = {}
    ws_bindings: Mapping[str, Any] = {}
    legacy_bindings = False
    remote_config_error: str | None = None

    if (cfg / "ssh-remote").is_dir():
        try:
            machines = remote_registry.load_machines(cfg)
        except models.SshRemoteError as exc:
            remote_config_error = exc.code
        try:
            bindings_doc = remote_registry.load_bindings_doc(cfg, allow_legacy=True)
            legacy_bindings = bool(remote_registry.is_legacy_bindings_doc(bindings_doc))
            if not legacy_bindings and workspace_id:
                ws_bindings = ((bindings_doc.get("workspaces") or {}).get(workspace_id) or {}).get("repositories") or {}
        except models.SshRemoteError as exc:
            remote_config_error = remote_config_error or exc.code

    def _resolve_env_binding(repo_id: str, env_name: str) -> tuple[bool, str | None, str, str, str | None]:
        marker = repo_markers[repo_id]
        env_spec = (marker.get("environments") or {}).get(env_name) or {}
        declared_os = str(env_spec.get("os_family") or "")
        repo_b = (ws_bindings.get(repo_id) or {}).get("environments") if isinstance(ws_bindings, Mapping) else {}
        bound_entry = repo_b.get(env_name) if isinstance(repo_b, Mapping) else None
        bound_mid = str(bound_entry["machine_id"]) if isinstance(bound_entry, Mapping) and bound_entry.get("machine_id") else None
        eff_sync = str(
            (bound_entry.get("preferred_sync") if isinstance(bound_entry, Mapping) else None)
            or env_spec.get("preferred_sync")
            or "auto"
        )
        slug = models.compute_mirror_slug(repository_id=repo_id, environment=env_name)
        if remote_config_error:
            return False, bound_mid, eff_sync, slug, f"remote config error ({remote_config_error})"
        if legacy_bindings and not bound_mid:
            return False, None, eff_sync, slug, "legacy bindings.yaml detected; run 'scripts/remote.py migrate-bindings'"
        if not bound_mid:
            return False, None, eff_sync, slug, "unbound"
        machine = machines.get(bound_mid)
        if machine is None:
            return False, bound_mid, eff_sync, slug, f"bound machine '{bound_mid}' is not registered"
        if declared_os and machine.os_family != declared_os:
            return (
                False,
                bound_mid,
                eff_sync,
                slug,
                f"os_family mismatch (required {declared_os!r}, machine '{bound_mid}' has {machine.os_family!r})",
            )
        return True, bound_mid, eff_sync, slug, None

    selected_targets_out: list[dict[str, Any]] = []
    seen_selected: set[tuple[str, str]] = set()

    # 1. Fail fast if any explicitly selected remote.<repository_id>.<env> is unbound or invalid
    for target_id, repo_id, env_name in explicit_targets:
        ok, mid, eff_sync, slug, reason = _resolve_env_binding(repo_id, env_name)
        if not ok:
            raise SystemExit(
                f"WB_REMOTE_EXECUTION_BINDING_MISSING: selected external_target '{target_id}' "
                f"is not ready ({reason}) for workspace '{workspace_id}'; "
                f"run 'scripts/remote.py repo-bind --repo {repo_id} --env {env_name} --machine <machine_id>'"
            )
        env_spec = (repo_markers[repo_id].get("environments") or {}).get(env_name) or {}
        if (repo_id, env_name) not in seen_selected:
            seen_selected.add((repo_id, env_name))
            selected_targets_out.append(
                {
                    "target_id": target_id,
                    "repository_id": repo_id,
                    "environment": env_name,
                    "selection": "explicit",
                    "machine_id": mid,
                    "os_family": str(env_spec.get("os_family") or ""),
                    "mirror_slug": slug,
                    "preferred_sync": eff_sync,
                }
            )

    # 2. Fail fast when task has >=1 kind='process' validation targeting a mode='required' repo
    #    without an explicit remote target for that repo and its default_environment is unbound.
    for repo_id in sorted(process_repo_ids):
        if repo_id not in repo_markers or repo_id in explicit_envs_by_repo:
            continue
        marker = repo_markers[repo_id]
        if marker.get("mode") != "required":
            continue
        default_env = str(marker.get("default_environment") or "")
        ok, mid, eff_sync, slug, reason = _resolve_env_binding(repo_id, default_env)
        if not ok:
            raise SystemExit(
                f"WB_REMOTE_EXECUTION_BINDING_MISSING: repository '{repo_id}' declares "
                f"remote_execution.mode='required' and task has kind='process' validation, "
                f"but default_environment '{default_env}' is not ready ({reason}) for workspace "
                f"'{workspace_id}'; run 'scripts/remote.py repo-bind --repo {repo_id} "
                f"--env {default_env} --machine <machine_id>'"
            )
        env_spec = (marker.get("environments") or {}).get(default_env) or {}
        if (repo_id, default_env) not in seen_selected:
            seen_selected.add((repo_id, default_env))
            selected_targets_out.append(
                {
                    "target_id": f"remote.{repo_id}.{default_env}",
                    "repository_id": repo_id,
                    "environment": default_env,
                    "selection": "required_default",
                    "machine_id": mid,
                    "os_family": str(env_spec.get("os_family") or ""),
                    "mirror_slug": slug,
                    "preferred_sync": eff_sync,
                }
            )

    # 3. Project strictly non-secret per-repository remote_execution context into task_brief
    repositories_out: dict[str, dict[str, Any]] = {}
    for repo_id in relevant_repo_ids:
        marker = repo_markers[repo_id]
        envs_out: dict[str, dict[str, Any]] = {}
        for env_name, env_spec in sorted((marker.get("environments") or {}).items()):
            if not isinstance(env_spec, Mapping):
                continue
            ok, mid, eff_sync, slug, _reason = _resolve_env_binding(repo_id, env_name)
            env_row: dict[str, Any] = {
                "os_family": str(env_spec.get("os_family") or ""),
                "preferred_sync": eff_sync,
                "bound": ok,
                "machine_id": mid if ok else None,
                "mirror_slug": slug if ok else None,
            }
            if env_spec.get("arch"):
                env_row["arch"] = str(env_spec["arch"])
            if env_spec.get("purpose"):
                env_row["purpose"] = str(env_spec["purpose"])
            envs_out[env_name] = env_row
        repositories_out[repo_id] = {
            "mode": str(marker.get("mode") or ""),
            "default_environment": str(marker.get("default_environment") or ""),
            "environments": envs_out,
        }

    task_brief["remote_execution"] = {
        "selected_targets": selected_targets_out,
        "repositories": repositories_out,
    }


def _resolve_outline_projection(root: Path, spec_ids: Iterable[str]) -> dict[str, Any] | None:
    from outlines import project_stage_outline, specification_association

    for spec_id in dict.fromkeys(str(sid) for sid in spec_ids if isinstance(sid, str) and sid):
        association = specification_association(root, spec_id)
        if association is not None:
            return project_stage_outline(association["outline"], association["stage"])
    return None


def _compile_outline_context(projection: Mapping[str, Any]) -> dict[str, Any]:
    """Project validated stage outline facts into compiled-task-brief-v2 outlineContext shape."""
    context: dict[str, Any] = {
        "outline_id": str(projection["outline_id"]),
        "stage_id": str(projection["stage_id"]),
    }
    stage_title = _nonempty_text(projection.get("stage_title"))
    if stage_title is not None:
        context["stage_title"] = stage_title
    intended_outcome = _nonempty_text(projection.get("intended_outcome"))
    if intended_outcome is not None:
        context["intended_outcome"] = intended_outcome
    source_ids = list(dict.fromkeys(
        str(sid).strip() for sid in _as_list(projection.get("source_ids"))
        if isinstance(sid, str) and sid.strip()
    ))
    if source_ids:
        context["source_ids"] = source_ids
    outcomes = [
        {"id": str(item["id"]), "statement": str(item["statement"])}
        for item in _as_list(projection.get("outcomes"))
        if isinstance(item, Mapping) and _nonempty_text(item.get("id")) and _nonempty_text(item.get("statement"))
    ]
    if outcomes:
        context["outcomes"] = outcomes
    boundaries = [
        {"id": str(item["id"]), "statement": str(item["statement"])}
        for item in _as_list(projection.get("boundaries"))
        if isinstance(item, Mapping) and _nonempty_text(item.get("id")) and _nonempty_text(item.get("statement"))
    ]
    if boundaries:
        context["boundaries"] = boundaries

    produced_ids = {
        str(item["id"])
        for item in _as_list(projection.get("produced_contracts"))
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    consumed_ids = {
        str(item["id"])
        for item in _as_list(projection.get("consumed_contracts"))
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    contracts: list[dict[str, Any]] = []
    for contract in _as_list(projection.get("contracts")):
        if not isinstance(contract, Mapping):
            continue
        cid = _nonempty_text(contract.get("id"))
        kind = _nonempty_text(contract.get("kind"))
        owner_stage = _nonempty_text(contract.get("owner_stage_id"))
        statement = _nonempty_text(contract.get("statement"))
        if not (cid and kind and owner_stage and statement):
            continue
        row: dict[str, Any] = {
            "id": cid,
            "kind": kind,
            "owner_stage_id": owner_stage,
            "statement": statement,
        }
        if isinstance(contract.get("consumer_stage_ids"), list):
            row["consumer_stage_ids"] = list(dict.fromkeys(
                str(s).strip() for s in contract["consumer_stage_ids"]
                if isinstance(s, str) and s.strip()
            ))
        producer_mod = _nonempty_text(contract.get("producer_module_id"))
        if producer_mod is not None:
            row["producer_module_id"] = producer_mod
        if isinstance(contract.get("consumer_module_ids"), list):
            row["consumer_module_ids"] = list(dict.fromkeys(
                str(m).strip() for m in contract["consumer_module_ids"]
                if isinstance(m, str) and m.strip()
            ))
        if isinstance(contract.get("source_ids"), list):
            row["source_ids"] = list(dict.fromkeys(
                str(s).strip() for s in contract["source_ids"]
                if isinstance(s, str) and s.strip()
            ))
        if cid in produced_ids:
            row["role"] = "produces"
        elif cid in consumed_ids:
            row["role"] = "consumes"
        contracts.append(row)
    if contracts:
        context["contracts"] = contracts

    modules: list[dict[str, Any]] = []
    for mod in _as_list(projection.get("modules")):
        if not isinstance(mod, Mapping):
            continue
        mid = _nonempty_text(mod.get("id"))
        responsibility = _nonempty_text(mod.get("responsibility"))
        owns = list(dict.fromkeys(
            str(p).strip() for p in _as_list(mod.get("owns"))
            if isinstance(p, str) and p.strip()
        ))
        if not (mid and responsibility and owns):
            continue
        excludes = list(dict.fromkeys(
            str(p).strip() for p in _as_list(mod.get("excludes"))
            if isinstance(p, str) and p.strip()
        ))
        mod_row: dict[str, Any] = {
            "id": mid,
            "responsibility": responsibility,
            "owns": owns,
            "excludes": excludes,
        }
        mod_title = _nonempty_text(mod.get("title"))
        if mod_title is not None:
            mod_row["title"] = mod_title
        mod_repo = _nonempty_text(mod.get("repository_id"))
        if mod_repo is not None:
            mod_row["repository_id"] = mod_repo
        modules.append(mod_row)
    if modules:
        context["modules"] = modules

    flows: list[dict[str, Any]] = []
    for flow in _as_list(projection.get("business_flows")):
        if not isinstance(flow, Mapping):
            continue
        fid = _nonempty_text(flow.get("id"))
        fkind = _nonempty_text(flow.get("kind"))
        fsteps = [str(s).strip() for s in _as_list(flow.get("steps")) if isinstance(s, str) and s.strip()]
        fstages = list(dict.fromkeys(
            str(s).strip() for s in _as_list(flow.get("stage_ids"))
            if isinstance(s, str) and s.strip()
        ))
        if not (fid and fkind and fsteps and fstages):
            continue
        flow_row: dict[str, Any] = {
            "id": fid,
            "kind": fkind,
            "steps": fsteps,
            "stage_ids": fstages,
        }
        ftitle = _nonempty_text(flow.get("title"))
        if ftitle is not None:
            flow_row["title"] = ftitle
        fsummary = _nonempty_text(flow.get("summary"))
        if fsummary is not None:
            flow_row["summary"] = fsummary
        flows.append(flow_row)
    if flows:
        context["business_flow_outline"] = flows

    outline_rules = list(dict.fromkeys(
        str(r).strip() for r in _as_list(projection.get("allocated_rules"))
        if isinstance(r, str) and r.strip()
    ))
    if outline_rules:
        context["allocated_rules"] = outline_rules
    outline_skills = list(dict.fromkeys(
        str(s).strip() for s in _as_list(projection.get("allocated_skills"))
        if isinstance(s, str) and s.strip()
    ))
    if outline_skills:
        context["allocated_skills"] = outline_skills
    return context


def _compile_accepted_dependencies(
    root: Path, plan_id: str, depends_on: list[str],
) -> list[dict[str, Any]]:
    """Project compact accepted_dependencies strictly anchored on active accepted-task-result."""
    if not depends_on:
        return []
    catalog = load_catalog(PLAN_CATALOG)
    accepted_policy = family_policy(catalog, "accepted-task-result")
    executor_policy = family_policy(catalog, "executor-result")
    anchors = {"workspace_root": root}
    projected: list[dict[str, Any]] = []
    for dep_id in depends_on:
        bindings = {"plan": plan_id, "task": dep_id}
        directory = canonical_artifact_path(
            accepted_policy, anchors, identity="accepted-probe", state="active", bindings=bindings
        ).parent
        if not directory.is_dir() or directory.is_symlink():
            continue
        records: list[dict[str, Any]] = []
        for candidate in sorted(directory.glob("*.accepted-task-result.yaml")):
            if not candidate.is_file() or candidate.is_symlink():
                continue
            try:
                candidate_data = read_yaml_mapping(candidate)
            except (OSError, SystemExit, ArtifactError):
                continue
            candidate_id = str(candidate_data.get("id") or "")
            if not candidate_id:
                continue
            canonical = canonical_artifact_path(
                accepted_policy, anchors, identity=candidate_id, state="active", bindings=bindings
            )
            if canonical.resolve() != candidate.resolve():
                continue
            records.append(
                read_artifact(
                    PLAN_CATALOG, "accepted-task-result", anchors,
                    identity=candidate_id, state="active", bindings=bindings,
                )
            )
        if not records:
            continue
        if len(records) > 1:
            raise SystemExit(
                f"Task brief requires at most one active accepted dependency result: {dep_id}"
            )
        record = records[0]
        data = record["data"]
        exec_ref = data.get("executor_result")
        if not isinstance(exec_ref, Mapping):
            continue
        exec_id = _nonempty_text(exec_ref.get("id"))
        expected_sha = _nonempty_text(exec_ref.get("sha256"))
        if not (exec_id and expected_sha):
            continue
        summary: str | None = None
        changes: list[dict[str, str]] = []
        for exec_state in ("reviewed", "active", "archived", "superseded"):
            exec_path = canonical_artifact_path(
                executor_policy, anchors, identity=exec_id, state=exec_state, bindings=bindings
            )
            if not exec_path.is_file() or exec_path.is_symlink():
                continue
            try:
                raw_bytes = exec_path.read_bytes()
            except OSError:
                continue
            if hashlib.sha256(raw_bytes).hexdigest() != expected_sha:
                continue
            try:
                exec_record = read_artifact(
                    PLAN_CATALOG, "executor-result", anchors,
                    identity=exec_id, state=exec_state, bindings=bindings,
                )
            except (OSError, SystemExit, ArtifactError):
                continue
            if exec_record.get("digest") != expected_sha:
                continue
            exec_data = exec_record["data"]
            if (
                exec_data.get("id") != exec_id
                or exec_data.get("plan_id") != plan_id
                or exec_data.get("task_id") != dep_id
            ):
                continue
            summary = _nonempty_text(exec_data.get("summary"))
            for change in _as_list(exec_data.get("changes")):
                if not isinstance(change, Mapping):
                    continue
                c_path = _nonempty_text(change.get("path"))
                c_summary = _nonempty_text(change.get("summary"))
                if c_path and c_summary:
                    changes.append({"path": c_path, "summary": c_summary})
            break

        entry: dict[str, Any] = {
            "task_id": dep_id,
            "accepted_result_id": str(data["id"]),
            "accepted_result_sha256": str(record["digest"]),
            "product_sha256": str(data["product_sha256"]),
            "executor_result": {"id": exec_id, "sha256": expected_sha},
            "summary": summary,
            "changes": changes,
        }
        product_identity = data.get("product_identity")
        if (
            isinstance(product_identity, Mapping)
            and product_identity.get("kind") in {"commit", "worktree"}
            and isinstance(product_identity.get("sha256"), str)
        ):
            entry["product_identity"] = {
                "kind": str(product_identity["kind"]),
                "sha256": str(product_identity["sha256"]),
            }
        raw_outcomes = _as_list(data.get("validation_outcomes"))
        outcomes: list[dict[str, str]] = []
        for outcome in raw_outcomes:
            if not isinstance(outcome, Mapping):
                continue
            oid = _nonempty_text(outcome.get("id"))
            ores = _nonempty_text(outcome.get("result"))
            osum = _nonempty_text(outcome.get("summary"))
            if oid and ores in {"passed", "failed", "blocked", "not-run"} and osum:
                outcomes.append({"id": oid, "result": ores, "summary": osum})
        if outcomes:
            entry["validation_outcomes"] = outcomes
        if "accepted_at" in data:
            raw_acc_at = data.get("accepted_at")
            if raw_acc_at is None:
                entry["accepted_at"] = None
            elif isinstance(raw_acc_at, str) and raw_acc_at.strip():
                entry["accepted_at"] = raw_acc_at.strip()
        projected.append(entry)
    return projected


def _infer_task_write_members(
    write_files: list[str], members: list[dict[str, str]],
) -> tuple[set[str], set[str], bool]:
    """Return (member_names, repo_ids, uses_member_prefix) from portable project.yaml."""
    if not members:
        return set(), set(), False
    by_token: dict[str, dict[str, str]] = {}
    for member in members:
        by_token[member["member_name"]] = member
        by_token[member["id"]] = member
    matched_names: set[str] = set()
    matched_ids: set[str] = set()
    for path in write_files:
        parts = PurePosixPath(path).parts
        if parts and parts[0] in by_token:
            m = by_token[parts[0]]
            matched_names.add(m["member_name"])
            matched_ids.add(m["id"])
    if matched_names:
        return matched_names, matched_ids, True
    if len(members) == 1:
        return {members[0]["member_name"]}, {members[0]["id"]}, False
    return set(), set(), False


_FORBIDDEN_PROSE_CHARS_RE = re.compile(r'[\s,:;()"\']|://')


def _normalize_forbidden_candidate(
    raw: Any,
    *,
    write_files: list[str],
    members: list[dict[str, str]],
    task_member_names: set[str],
    task_repo_ids: set[str],
    uses_member_prefix: bool,
    module_repo_id: str | None = None,
    allow_unprefixed_in_v4: bool = False,
) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or _FORBIDDEN_PROSE_CHARS_RE.search(text):
        return None
    if "/" not in text and "." not in text:
        return None
    try:
        normalized = canonical_relative_path(text, allow_tree_pattern=True)
    except OwnershipBlocker:
        return None
    is_tree = normalized.endswith("/**")
    base = normalized[:-3] if is_tree else normalized
    parts = PurePosixPath(base).parts
    if not parts:
        return None

    candidate = normalized
    task_allowed_tokens = task_member_names | task_repo_ids
    token_to_repo_id = {
        token: member["id"]
        for member in members
        for token in (member["member_name"], member["id"])
        if token
    }
    if members:
        all_member_tokens = set(token_to_repo_id)
        repo_id_to_member = {member["id"]: member["member_name"] for member in members}
        if module_repo_id is not None and task_repo_ids and module_repo_id not in task_repo_ids:
            return None
        if uses_member_prefix:
            if parts[0] in task_allowed_tokens:
                if len(parts) == 1:
                    return None
                candidate = normalized
            elif parts[0] in all_member_tokens:
                return None
            elif allow_unprefixed_in_v4:
                if parts[0] == ".work-bundle":
                    return None
                if module_repo_id is not None and module_repo_id in repo_id_to_member:
                    prefix = repo_id_to_member[module_repo_id]
                    candidate = f"{prefix}/{normalized}"
                elif len(task_member_names) == 1 and not (len(parts) == 1 and is_tree):
                    prefix = next(iter(task_member_names))
                    candidate = f"{prefix}/{normalized}"
                else:
                    return None
            else:
                return None
        else:
            if parts[0] in all_member_tokens and parts[0] not in task_allowed_tokens:
                return None
            if parts[0] in task_allowed_tokens and len(parts) == 1:
                return None

    if write_files:
        def _overlap_key(raw_base: str) -> str:
            base_parts = PurePosixPath(raw_base).parts
            if base_parts and base_parts[0] in token_to_repo_id:
                return "/".join((token_to_repo_id[base_parts[0]], *base_parts[1:]))
            if len(task_repo_ids) == 1:
                return f"{next(iter(task_repo_ids))}/{raw_base}"
            return raw_base

        candidate_base = _overlap_key(
            canonical_relative_path(candidate, allow_tree_pattern=True).removesuffix("/**")
        )
        for write_path in write_files:
            try:
                write_base = _overlap_key(
                    canonical_relative_path(write_path, allow_tree_pattern=True).removesuffix("/**")
                )
            except OwnershipBlocker:
                if candidate == write_path:
                    return None
                continue
            if (
                candidate_base == write_base
                or candidate_base.startswith(write_base + "/")
                or write_base.startswith(candidate_base + "/")
            ):
                return None
    return candidate


def _load_plan_sibling_tasks(
    root: Path, plan_id: str, state: str, task_id: str, task: Mapping[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    plan_dir = root / ".work-bundle/orchestration/plan" / state / plan_id
    plan_tasks: dict[str, dict[str, Any]] = {task_id: dict(task)}
    phase_deps: dict[str, set[str]] = {}
    if not plan_dir.is_dir() or plan_dir.is_symlink():
        return plan_tasks, phase_deps
    for phase_file in sorted(plan_dir.glob("*.phase.yaml")):
        if not phase_file.is_file() or phase_file.is_symlink():
            continue
        try:
            pdata = read_yaml_mapping(phase_file)
        except (OSError, SystemExit):
            continue
        pid = _nonempty_text(pdata.get("id"))
        if pid:
            phase_deps[pid] = {str(dep) for dep in _as_list(pdata.get("depends_on")) if isinstance(dep, str) and dep}
    for task_file in sorted(plan_dir.glob("*/*.task.yaml")):
        if not task_file.is_file() or task_file.is_symlink():
            continue
        try:
            tdata = read_yaml_mapping(task_file)
        except (OSError, SystemExit):
            continue
        tid = _nonempty_text(tdata.get("id"))
        if tid and tid != task_id:
            plan_tasks[tid] = dict(tdata)
    return plan_tasks, phase_deps


def _graph_ancestors(adjacency: Mapping[str, Iterable[str]], start: str) -> set[str]:
    visited: set[str] = set()
    stack = list(adjacency.get(start, ()))
    while stack:
        current = str(stack.pop())
        if current in visited or current == start:
            continue
        visited.add(current)
        stack.extend(adjacency.get(current, ()))
    return visited


def _concurrent_sibling_target_files(
    root: Path,
    plan_id: str,
    state: str,
    task_id: str,
    task: Mapping[str, Any],
    *,
    write_files: list[str],
    members: list[dict[str, str]],
    task_member_names: set[str],
    task_repo_ids: set[str],
    uses_member_prefix: bool,
) -> tuple[list[str], list[str]]:
    plan_tasks, phase_deps = _load_plan_sibling_tasks(root, plan_id, state, task_id, task)
    task_deps: dict[str, set[str]] = {
        tid: {str(dep) for dep in _as_list(row.get("depends_on")) if isinstance(dep, str) and dep}
        for tid, row in plan_tasks.items()
    }
    reverse_task_deps: dict[str, set[str]] = {}
    for tid, deps in task_deps.items():
        for dep in deps:
            reverse_task_deps.setdefault(dep, set()).add(tid)
    task_ancestors = _graph_ancestors(task_deps, task_id)
    task_descendants = _graph_ancestors(reverse_task_deps, task_id)

    task_phase_id = str(task.get("phase_id") or "")
    reverse_phase_deps: dict[str, set[str]] = {}
    for pid, deps in phase_deps.items():
        for dep in deps:
            reverse_phase_deps.setdefault(dep, set()).add(pid)
    phase_ancestors = _graph_ancestors(phase_deps, task_phase_id) if task_phase_id else set()
    phase_descendants = _graph_ancestors(reverse_phase_deps, task_phase_id) if task_phase_id else set()

    derived: list[str] = []
    all_siblings: list[str] = []
    for other_id, other_task in sorted(plan_tasks.items()):
        if other_id == task_id:
            continue
        other_phase = str(other_task.get("phase_id") or "")
        is_ordered = (
            other_id in task_ancestors
            or other_id in task_descendants
            or (bool(other_phase) and (other_phase in phase_ancestors or other_phase in phase_descendants))
        )
        other_files = other_task.get("files") if isinstance(other_task.get("files"), Mapping) else {}
        other_targets = _as_list(other_files.get("write")) or _as_list(other_task.get("target_files"))
        for raw_target in other_targets:
            normalized = _normalize_forbidden_candidate(
                raw_target,
                write_files=write_files,
                members=members,
                task_member_names=task_member_names,
                task_repo_ids=task_repo_ids,
                uses_member_prefix=uses_member_prefix,
                allow_unprefixed_in_v4=False,
            )
            if not normalized:
                continue
            if normalized not in all_siblings:
                all_siblings.append(normalized)
            if not is_ordered and normalized not in derived:
                derived.append(normalized)
    return derived, all_siblings


def _compile_forbidden_scopes(
    root: Path,
    plan_id: str,
    state: str,
    task_id: str,
    task: Mapping[str, Any],
    *,
    write_files: list[str],
    spec_forbidden_raw: Iterable[Any],
    outline_projection: Mapping[str, Any] | None,
) -> tuple[list[str], list[str], list[str]]:
    """Return (combined_forbidden, static_forbidden, all_plan_sibling_targets)."""
    members = _portable_workspace_members(root)
    task_member_names, task_repo_ids, uses_member_prefix = _infer_task_write_members(
        write_files, members
    )
    files = task.get("files") if isinstance(task.get("files"), Mapping) else {}
    task_forbidden_raw = _as_list(files.get("forbidden")) or _as_list(task.get("forbidden_files"))

    static_forbidden: list[str] = []

    def _add_static(candidate: str | None) -> None:
        if candidate and candidate not in static_forbidden:
            static_forbidden.append(candidate)

    for raw in task_forbidden_raw:
        _add_static(
            _normalize_forbidden_candidate(
                raw,
                write_files=write_files,
                members=members,
                task_member_names=task_member_names,
                task_repo_ids=task_repo_ids,
                uses_member_prefix=uses_member_prefix,
                allow_unprefixed_in_v4=True,
            )
        )
    for raw in spec_forbidden_raw:
        _add_static(
            _normalize_forbidden_candidate(
                raw,
                write_files=write_files,
                members=members,
                task_member_names=task_member_names,
                task_repo_ids=task_repo_ids,
                uses_member_prefix=uses_member_prefix,
                allow_unprefixed_in_v4=False,
            )
        )
    if outline_projection is not None:
        for mod in _as_list(outline_projection.get("modules")):
            if not isinstance(mod, Mapping):
                continue
            mod_repo = _nonempty_text(mod.get("repository_id"))
            for raw in _as_list(mod.get("excludes")):
                _add_static(
                    _normalize_forbidden_candidate(
                        raw,
                        write_files=write_files,
                        members=members,
                        task_member_names=task_member_names,
                        task_repo_ids=task_repo_ids,
                        uses_member_prefix=uses_member_prefix,
                        module_repo_id=mod_repo,
                        allow_unprefixed_in_v4=(mod_repo is not None or len(members) == 1),
                    )
                )

    sibling_forbidden, all_sibling_targets = _concurrent_sibling_target_files(
        root,
        plan_id,
        state,
        task_id,
        task,
        write_files=write_files,
        members=members,
        task_member_names=task_member_names,
        task_repo_ids=task_repo_ids,
        uses_member_prefix=uses_member_prefix,
    )
    combined = list(static_forbidden)
    for item in sibling_forbidden:
        if item not in combined:
            combined.append(item)
    return combined, static_forbidden, all_sibling_targets


def _parse_allocated_rule(item: Any, source_label: str) -> tuple[str, str | None]:
    if isinstance(item, str):
        rule_id = item.strip()
        if not rule_id:
            raise SystemExit(f"Invalid allocated_rules entry in {source_label}")
        return rule_id, None
    if isinstance(item, Mapping):
        raw_id = item.get("id") if "id" in item else item.get("name")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise SystemExit(f"Invalid allocated_rules entry in {source_label}")
        rule_id = raw_id.strip()
        raw_req = item.get("requirement") or item.get("applies_when") or item.get("enforcement")
        req = raw_req.strip() if isinstance(raw_req, str) and raw_req.strip() else None
        return rule_id, req
    raise SystemExit(f"Invalid allocated_rules entry in {source_label}")


def _merge_allocated_rules(
    phase: Mapping[str, Any],
    task: Mapping[str, Any],
    task_path: Path,
    *,
    outline_projection: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    merged: dict[str, dict[str, str]] = {}
    phase_label = f"phase {phase.get('id', task_path)}"
    sources: list[tuple[list[Any], str]] = []
    if outline_projection is not None:
        outline_label = f"outline {outline_projection.get('outline_id')}/{outline_projection.get('stage_id')}"
        sources.append((_as_list(outline_projection.get("allocated_rules")), outline_label))
    sources.append((_as_list(phase.get("allocated_rules")), phase_label))
    sources.append((_as_list(task.get("allocated_rules")), str(task_path)))
    for entries, label in sources:
        for item in entries:
            rule_id, explicit_req = _parse_allocated_rule(item, label)
            if rule_id in merged:
                if explicit_req is not None:
                    merged[rule_id]["requirement"] = explicit_req
            else:
                merged[rule_id] = {
                    "id": rule_id,
                    "requirement": explicit_req or "Apply this allocated rule.",
                }
    return list(merged.values())


def _normalize_skill_name(item: Any) -> str | None:
    if isinstance(item, str):
        value = item.strip()
        return value or None
    if isinstance(item, Mapping):
        raw = item.get("name") if item.get("name") is not None else item.get("id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _merge_allocated_skills(
    phase: Mapping[str, Any],
    task: Mapping[str, Any],
    methodology: Mapping[str, Any],
    *,
    outline_projection: Mapping[str, Any] | None = None,
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    collections: list[list[Any]] = []
    if outline_projection is not None:
        collections.append(_as_list(outline_projection.get("allocated_skills")))
    collections.extend([
        _as_list(methodology.get("skills")),
        _as_list(methodology.get("required_skills")),
        _as_list(phase.get("allocated_skills")),
        _as_list(task.get("allocated_skills")),
    ])
    for collection in collections:
        for item in collection:
            name = _normalize_skill_name(item)
            if name and name not in seen:
                seen.add(name)
                merged.append(name)
    return merged


def _compile_task_brief_with_meta(
    args: argparse.Namespace,
    *,
    task_override: dict[str, Any] | None = None,
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    root, task_path, task, phase, records, source_paths = _task_context(
        args, task_override=task_override
    )
    task_id = _artifact_id(task, "id", task_path)
    plan_id = _artifact_id(task, "plan_id", task_path)
    phase_id = _artifact_id(task, "phase_id", task_path)
    task_root = root / ".work-bundle/orchestration/plan"
    plan_state = task_path.resolve().relative_to(task_root.resolve()).parts[0]
    source_ids = list(dict.fromkeys(str(item) for item in _as_list(task.get("source_ids"))))
    if not source_ids:
        raise SystemExit(f"Task has no source_ids: {task_path}")
    for identifier in source_ids:
        _assert_not_excellence_proposal_id(identifier, "compiled briefs")
        if not SOURCE_ID_RE.fullmatch(identifier) or identifier not in records:
            sources = ", ".join(path.as_posix() for path in source_paths)
            raise SystemExit(f"Unresolved source ID {identifier}; searched: {sources}")

    files = task.get("files") if isinstance(task.get("files"), dict) else {}
    read_files = _task_scope_paths(
        _as_list(files.get("read")) or _as_list(task.get("source_files")), root, "read scope"
    )
    write_files = _task_scope_paths(
        _as_list(files.get("write")) or _as_list(task.get("target_files")), root, "write scope"
    )

    from flow_specs import (
        is_flow_spec,
        obligation_definitions,
        obligation_origins,
        read_source,
        selected_context,
        slice_settled_decisions,
    )

    source_kinds: dict[str, str] = {}
    source_origins: dict[str, str | None] = {}
    flow_context: list[dict[str, Any]] = []
    decisions_by_id: dict[str, dict[str, Any]] = {}
    spec_ids: list[str] = []
    spec_forbidden_raw: list[Any] = []
    task_node_ids = list(dict.fromkeys(
        str(nid) for nid in _as_list(task.get("source_node_ids")) if isinstance(nid, str) and nid
    ))
    for path in source_paths:
        source, _ = read_source(path)
        spec_id = _nonempty_text(source.get("id"))
        if spec_id:
            spec_ids.append(spec_id)
        scope = source.get("scope")
        if isinstance(scope, Mapping):
            spec_forbidden_raw.extend(_as_list(scope.get("forbidden")))
        if is_flow_spec(source):
            source_kinds.update({item["id"]: item["kind"] for item in obligation_definitions(source)})
            source_origins.update(obligation_origins(source))
            if task_node_ids:
                ctx = selected_context(source, task_node_ids)
                for node in ctx.get("nodes", []):
                    if isinstance(node, dict) and "repository_ids" not in node:
                        node["repository_ids"] = []
                flow_context.append(ctx)
            for decision in slice_settled_decisions(source, task_node_ids, source_ids):
                decisions_by_id.setdefault(str(decision["id"]), decision)

    outline_projection = _resolve_outline_projection(root, spec_ids)
    outline_context = (
        _compile_outline_context(outline_projection) if outline_projection is not None else None
    )

    forbidden_files, static_forbidden_files, all_plan_sibling_targets = _compile_forbidden_scopes(
        root,
        plan_id,
        plan_state,
        task_id,
        task,
        write_files=write_files,
        spec_forbidden_raw=spec_forbidden_raw,
        outline_projection=outline_projection,
    )

    methodology = task.get("methodology") if isinstance(task.get("methodology"), dict) else {}
    skill_names = _merge_allocated_skills(
        phase, task, methodology, outline_projection=outline_projection
    )
    rules = _merge_allocated_rules(
        phase, task, task_path, outline_projection=outline_projection
    )

    interfaces = dict(task["interfaces"])
    _validate_portable_remote_external_targets(root, _as_list(interfaces.get("external_targets")))

    validation_value = _compile_task_validation(task)
    executor_profile = _compile_executor_profile(task, task_path)
    evidence_applicability = task_evidence_applicability(task)

    resolved_goal = _nonempty_text(task.get("name")) or task_id
    truth_basis = _compile_truth_basis(task, records, source_paths)
    obligations = _compile_obligations(
        source_ids, records, truth_basis, source_kinds, source_origins
    )
    decisions = [decisions_by_id[dec_id] for dec_id in sorted(decisions_by_id)]
    validation = [
        {
            key: (
                _compile_validation_references(value, records)
                if key == "proves"
                else value
            )
            for key, value in item.items()
        }
        for item in validation_value
    ]
    evidence_capability = _compile_evidence_capability(task, task_id, source_ids, validation)
    acceptance_review = task.get("acceptance_review")
    if acceptance_review in (None, {}):
        review_required = False
    elif not isinstance(acceptance_review, dict):
        raise SystemExit(f"Task acceptance_review must be a mapping: {task_path}")
    else:
        review_required = acceptance_review.get("required", False)
        if not isinstance(review_required, bool):
            raise SystemExit(f"Task acceptance_review.required must be boolean: {task_path}")

    depends_on = list(dict.fromkeys(str(value) for value in _as_list(task.get("depends_on"))))
    accepted_dependencies = _compile_accepted_dependencies(root, plan_id, depends_on)
    target_symbols = [
        str(symbol).strip()
        for symbol in _as_list(task.get("target_symbols"))
        if isinstance(symbol, str) and symbol.strip()
    ]
    task_brief: dict[str, Any] = {
        "schema_version": 2,
        "plan_id": plan_id,
        "phase_id": phase_id,
        "task_id": task_id,
        "depends_on": depends_on,
        "accepted_dependencies": accepted_dependencies,
        "source_ids": source_ids,
        **({"source_node_ids": task_node_ids} if task_node_ids else {}),
        **({"source_flow_context": flow_context} if flow_context else {}),
        "goal": resolved_goal,
        "steps": list(_as_list(task.get("steps"))),
        "completion_criteria": list(_as_list(task.get("completion_criteria"))),
        "truth_basis": truth_basis,
        "obligations": obligations,
        **({"decisions": decisions} if decisions else {}),
        "interfaces": {
            "consumes": _retain_source_references(_as_list(interfaces.get("consumes")), records),
            "produces": _retain_source_references(_as_list(interfaces.get("produces")), records),
            "external_targets": list(_as_list(interfaces.get("external_targets"))),
        },
        "files": {
            "path_base": "workspace_root",
            "read": read_files,
            "write": write_files,
            "forbidden": forbidden_files,
        },
        "target_symbols": target_symbols,
        "methodology": {"primary": methodology.get("primary", "direct"), "skills": skill_names},
        "allocated_rules": rules,
        "executor_profile": executor_profile,
        "evidence_applicability": evidence_applicability,
        "workspace": {"root": str(root)},
        "runtime_context": {
            "authority": "compiled",
            "histories": "runtime_lazy",
            "executor_retrieval": "forbidden",
        },
        "validation": validation,
        "evidence_capability": evidence_capability,
        "handoff_contract": "executor-result-v2",
        "review_required": review_required,
        **({"outline_context": outline_context} if outline_context is not None else {}),
    }
    brief = {"task_brief": task_brief}
    for identifier in source_ids:
        clean_record = _strip_source_id_prefix(identifier, records[identifier])
        if not _contains_resolved_source_record(brief, clean_record):
            raise SystemExit(
                f"Source ID {identifier} from {', '.join(path.as_posix() for path in source_paths)} "
                "is not allocated to a resolved task-brief field"
            )
    _assert_no_credential_values(brief, "task brief")
    _validate_compiled_task_brief_v2(brief)
    target = root / ".work-bundle/runtime/execution" / plan_id / task_id / "task-brief.yaml"
    meta = {
        "static_forbidden": static_forbidden_files,
        "all_plan_sibling_targets": all_plan_sibling_targets,
        "plan_state": plan_state,
    }
    return target, brief, meta


def _compile_task_brief(
    args: argparse.Namespace,
    *,
    task_override: dict[str, Any] | None = None,
) -> tuple[Path, dict[str, Any]]:
    target, brief, _meta = _compile_task_brief_with_meta(args, task_override=task_override)
    return target, brief


def build_task_brief(args: argparse.Namespace) -> Path:
    target, brief = _compile_task_brief(args)
    _apply_local_remote_execution_preflight(args, brief["task_brief"])
    _assert_no_credential_values(brief, "task brief")
    _maybe_bind_execution_from_args(args, brief["task_brief"])
    _assert_no_credential_values(brief, "task brief")
    _validate_compiled_task_brief_v2(brief)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, ("\n".join(_dump_yaml(brief)) + "\n").encode("utf-8"))
    from execution_status import best_effort_sync_task_progress
    control_root = Path(str((brief["task_brief"].get("workspace") or {}).get("root") or resolve_workspace_root(args)))
    best_effort_sync_task_progress(
        control_root,
        plan_id=str(brief["task_brief"]["plan_id"]),
        task_id=str(brief["task_brief"]["task_id"]),
        state="in_progress",
        source="build-task-brief",
        preserve_owner=True,
    )
    return target


def compile_task_candidate(
    root: Path, task_path: Path, candidate: dict[str, Any]
) -> tuple[Path, dict[str, Any]]:
    """Compile a task amendment without mutating canonical or runtime state."""

    args = argparse.Namespace(
        workspace_root=str(root), task=str(task_path),
        handoff=None, base=None, head=None, _resolved_root=str(root),
    )
    return _compile_task_brief(args, task_override=candidate)




































def cmd_build_task_brief(args: argparse.Namespace) -> None:
    target = build_task_brief(args)
    print(target.relative_to(resolve_workspace_root(args)).as_posix())












def _observation_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "workspace_id": getattr(args, "workspace_id", None) or None,
        "execution_id": getattr(args, "execution_id", None) or None,
        "repository_id": getattr(args, "repository_id", None) or None,
        "execution_runtime_root": getattr(args, "execution_runtime_root", None) or None,
        "accepted_dependency_deltas": (
            getattr(args, "accepted_dependency_deltas", None) or None
        ),
        "mutation_events": getattr(args, "mutation_events", None),
        "prior_ownership": getattr(args, "prior_ownership", None) or None,
        "repair_continuity": getattr(args, "repair_continuity", None) or None,
        "authorized_replacements": getattr(args, "authorized_replacements", None) or None,
    }


def _maybe_bind_execution_from_args(args: argparse.Namespace, brief: dict[str, Any]) -> None:
    kwargs = _observation_kwargs(args)
    if not (kwargs["workspace_id"] and kwargs["execution_id"] and kwargs["repository_id"]):
        return
    runtime = Path(
        kwargs["execution_runtime_root"] or str(_execution_workspace_module().default_runtime_root())
    )
    control_root = Path(str((brief.get("workspace") or {}).get("root") or resolve_workspace_root(args)))
    repository_id = str(kwargs["repository_id"])
    binding = create_or_load_task_execution_binding(
        control_root=control_root,
        plan_id=str(brief["plan_id"]),
        task_id=str(brief["task_id"]),
        phase_id=str(brief["phase_id"]) if brief.get("phase_id") else None,
        workspace_id=str(kwargs["workspace_id"]),
        execution_id=str(kwargs["execution_id"]),
        repository_id=repository_id,
        runtime_root=runtime,
        write_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("write"))],
        forbidden_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("forbidden"))],
    )
    capture_task_baseline_once(binding, control_root)
    source_repo_raw = (binding.get("git_identity") or {}).get("source_repository")
    selected_source = (
        Path(str(source_repo_raw)).expanduser().resolve()
        if isinstance(source_repo_raw, str) and source_repo_raw
        else control_root
    )
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, selected_source, repository_id
    )
    files_map = brief.get("files") if isinstance(brief.get("files"), dict) else {}
    brief["files"] = {
        "path_base": "execution_root",
        "read": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("read"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_cross_repo=True,
            label="read scope",
        ),
        "write": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("write"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            label="write scope",
        ),
        "forbidden": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("forbidden"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            label="forbidden scope",
        ),
    }
    workspace_map = dict(brief.get("workspace") or {})
    workspace_map["repository_id"] = repository_id
    brief["workspace"] = workspace_map


def build_implementation_review_candidate(
    *,
    source_root: Path,
    kind: str,
    changed_paths: Iterable[str],
    candidate_commit: str | None = None,
    base_commit: str | None = None,
) -> dict[str, Any]:
    """Freeze an exact commit or worktree manifest without requiring clean HEAD.

    This function validates identity and scope facts only. It does not judge the
    implementation, its tests, or its acceptability.

    Commit mode reads candidate_commit; worktree mode uses base_commit to admit
    deleted paths. The persisted target.base_commit contract carries that commit
    in either mode for supported active review records.
    """

    root = source_root.expanduser().resolve()
    if kind not in {"commit", "worktree"}:
        raise SystemExit(f"Unsupported implementation candidate kind: {kind}")
    if kind == "commit":
        if candidate_commit is None or base_commit is not None:
            raise SystemExit("Commit candidate requires only candidate_commit")
        commit, label = candidate_commit, "candidate commit"
    else:
        if base_commit is None or candidate_commit is not None:
            raise SystemExit("Worktree candidate requires only base_commit")
        commit, label = base_commit, "base commit"
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise SystemExit(f"Implementation candidate requires a 40-character {label}")
    resolved = subprocess.run(
        ["git", "-C", str(root), "rev-parse", f"{commit}^{{commit}}"],
        capture_output=True, text=True, check=False,
    )
    if resolved.returncode or resolved.stdout.strip() != commit:
        raise SystemExit(f"Implementation candidate {label} is not a canonical Git commit")
    graph_policy = _codegraph_policy_module()
    normalized: list[str] = []
    for raw in changed_paths:
        path = Path(str(raw))
        if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
            raise SystemExit(f"Implementation candidate path is not canonical: {raw}")
        value = path.as_posix()
        if graph_policy.is_generated_graph_path(value):
            raise SystemExit(f'WB_REVIEW_GENERATED_CODEGRAPH_PATH: {value}')
        if value in normalized:
            raise SystemExit(f"Implementation candidate path is duplicated: {value}")
        normalized.append(value)
    manifest: list[dict[str, str]] = []
    reviewer_ws = _reviewer_workspace_module() if kind == "commit" else None
    for relative in sorted(normalized):
        if kind == "commit":
            assert reviewer_ws is not None
            try:
                entry_state, content = reviewer_ws.resolve_commit_path(
                    root, candidate_commit, relative
                )
            except reviewer_ws.ReviewerWorkspaceError as error:
                raise SystemExit(
                    f"Implementation candidate commit path is unavailable: {relative}"
                ) from error
            if entry_state == "present":
                assert content is not None
                entry = {
                    "path": relative,
                    "state": "present",
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            else:
                entry = {"path": relative, "state": "deleted"}
        else:
            worktree_path = root / relative
            path = worktree_path.resolve(strict=False)
            if root not in path.parents or worktree_path.is_symlink():
                raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
            if worktree_path.is_file():
                content = worktree_path.read_bytes()
                entry = {
                    "path": relative,
                    "state": "present",
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            elif worktree_path.exists():
                raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
            else:
                base_type = subprocess.run(
                    ["git", "-C", str(root), "cat-file", "-t", f"{base_commit}:{relative}"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if base_type.returncode or base_type.stdout.strip() != "blob":
                    raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
                entry = {"path": relative, "state": "deleted"}
        manifest.append(entry)
    manifest_bytes = "".join(
        (
            f"present {item['sha256']}  {item['path']}\n"
            if item["state"] == "present"
            else f"deleted -  {item['path']}\n"
        )
        for item in manifest
    ).encode("utf-8")
    return {
        "kind": kind,
        "base_commit": commit,
        "manifest": manifest,
        "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }


def cmd_build_implementation_review_candidate(args: argparse.Namespace) -> None:
    source_root = Path(str(args.source_root)).expanduser().resolve()
    candidate = build_implementation_review_candidate(
        source_root=source_root,
        kind=str(args.kind),
        candidate_commit=args.candidate_commit,
        base_commit=args.base_commit,
        changed_paths=getattr(args, "changed_path", []),
    )
    print(json.dumps(candidate, ensure_ascii=False, sort_keys=True))
