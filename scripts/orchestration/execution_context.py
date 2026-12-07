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
SENSITIVE_KEY_RE = re.compile(
    r"(?:^|[_-])(credential_values?|password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)(?:$|[_-])",
    re.IGNORECASE,
)
SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(credential_values?|password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key)"
    r"\s*[:=]\s*(?!<redacted>(?:\s|$)|null\b|none\b|false\b|true\b)([^\s,}\]]+)"
)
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
    return dict(profile)
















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
    elif isinstance(value, str) and SENSITIVE_ASSIGNMENT_RE.search(value):
        raise SystemExit(f"Blocked credential-like value in {context}")


def _assert_not_excellence_proposal_id(identifier: str, context: str) -> None:
    if EXCELLENCE_PROPOSAL_RE.fullmatch(identifier):
        raise SystemExit(
            f"Non-authoritative source ID {identifier}: excellence proposal IDs are excluded from {context}"
        )


def _resolve_reference(value: Any, records: dict[str, str], source_paths: list[Path]) -> Any:
    if isinstance(value, str) and SOURCE_ID_RE.fullmatch(value):
        _assert_not_excellence_proposal_id(value, "compiled briefs")
        if value not in records:
            sources = ", ".join(path.as_posix() for path in source_paths)
            raise SystemExit(f"Unresolved source ID {value}; searched: {sources}")
        return f"{value}: {records[value]}"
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
        return _SemanticReference(f"{value}: {records[value]}", value)
    if isinstance(value, list):
        return [_compile_validation_references(item, records) for item in value]
    if isinstance(value, dict):
        return {key: _compile_validation_references(item, records) for key, item in value.items()}
    return value


def semantic_digest(value: Any) -> str:
    """Return a stable digest for projected semantic or evidence identity."""

    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _compile_semantic_authority(
    source_ids: list[str],
    records: dict[str, str],
    truth_basis: dict[str, Any],
    source_kinds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Index each accepted meaning at its single canonical packet location."""

    index: dict[str, dict[str, str]] = {}
    interface_semantics: dict[str, str] = {}
    validation_semantics: dict[str, str] = {}
    for source_id in source_ids:
        kind = (source_kinds or {}).get(source_id)
        if kind == "constraint" or (kind is None and source_id.startswith("CON-")):
            field = "constraints"
        elif kind == "interface" or (kind is None and source_id.startswith(("API-", "IFACE-"))):
            field = "interface_semantics"
            interface_semantics[source_id] = f"{source_id}: {records[source_id]}"
        elif kind == "validation" or (kind is None and source_id.startswith("TEST-")):
            field = "validation_semantics"
            validation_semantics[source_id] = f"{source_id}: {records[source_id]}"
        else:
            field = "requirements"
        index[source_id] = {
            "canonical_field": field,
            "digest": semantic_digest(records[source_id]),
        }
    for authority in _as_list(truth_basis.get("decision_authority")):
        alias = str(authority).split(":", 1)[0].strip()
        if AUTH_ALIAS_RE.fullmatch(alias):
            index[alias] = {
                "canonical_field": "truth_basis.decision_authority",
                "digest": semantic_digest(authority),
            }
    return {
        "records": index,
        "interface_semantics": interface_semantics,
        "validation_semantics": validation_semantics,
    }


def _compile_capability_projection(
    executor_profile: dict[str, Any], rules: list[dict[str, Any]], skill_names: list[Any]
) -> dict[str, Any]:
    return {
        "executor": {
            "capability": executor_profile["capability"],
            "reason": "task executor_profile allocation",
        },
        "rules": [
            {"id": str(item["id"]), "reason": str(item["requirement"])}
            for item in rules
        ],
        "skills": [
            {"id": str(name), "reason": "task methodology allocation"}
            for name in skill_names
        ],
        "traversal": "runtime_only",
    }


def _encoded_bytes(value: Any) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def compiled_context_metrics(
    task_brief: dict[str, Any],
    *,
    evidence_projection: list[dict[str, Any]] | None = None,
    omitted_by_reference_bytes: int = 0,
    expansion_reason: str | None = None,
) -> dict[str, Any]:
    """Measure a compiled packet without imposing a global size policy."""

    if expansion_reason not in CONTEXT_EXPANSION_REASONS:
        raise SystemExit("compiled context expansion_reason is invalid")
    semantic_projection = {
        "semantic_authority": task_brief.get("semantic_authority", {}),
        "requirements": task_brief.get("requirements", []),
        "constraints": task_brief.get("constraints", []),
        "decision_authority": (task_brief.get("truth_basis") or {}).get("decision_authority", []),
    }
    return {
        "task_brief_bytes": len(("\n".join(_dump_yaml({"task_brief": task_brief})) + "\n").encode("utf-8")),
        "semantic_authority_bytes": _encoded_bytes(semantic_projection),
        "allocated_rule_bytes": _encoded_bytes(task_brief.get("allocated_rules", [])),
        "allocated_skill_bytes": _encoded_bytes((task_brief.get("methodology") or {}).get("skills", [])),
        "capability_projection_bytes": _encoded_bytes(task_brief.get("capability_projection", {})),
        "evidence_projection_bytes": _encoded_bytes(
            evidence_projection if evidence_projection is not None else task_brief.get("evidence_capability", {})
        ),
        "omitted_by_reference_bytes": max(0, int(omitted_by_reference_bytes)),
        "expansion_reason": expansion_reason,
    }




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
) -> dict[str, Any]:
    """Capture runtime provenance once; approved scope lives in the current task.

    Reuse preserves initial scope snapshots and baseline, not a second authority
    over an active same-owner task's subsequently qualified amendment.
    """
    control_root = control_root.expanduser().resolve()
    runtime_root = runtime_root.expanduser().resolve()
    try:
        canonical_write_scope = [canonical_relative_path(path) for path in (write_scope or [])]
        canonical_forbidden_scope = [
            canonical_relative_path(path, allow_tree_pattern=True)
            for path in (forbidden_scope or [])
        ]
    except OwnershipBlocker as error:
        raise SystemExit(f"Task execution binding scope is unsafe: {error.reason}") from error
    plan_path, _ = _find_plan(control_root, plan_id)
    plan = read_structured_artifact(plan_path)
    if str(plan.get("status") or "").lower() != "verified":
        raise SystemExit("Task execution binding requires a verified canonical plan")
    if (control_root / ".work-bundle/project.yaml").is_file():
        from repository_preflight import resolve_target_repositories

        task_paths = list((plan_path.parent / plan_id).glob(f"*/{task_id}.task.yaml"))
        if len(task_paths) != 1:
            raise SystemExit("Task execution binding requires one canonical task")
        task = read_yaml_mapping(task_paths[0])
        if task.get("id") != task_id or task.get("plan_id") != plan_id or task.get("phase_id") != task_paths[0].parent.name:
            raise SystemExit("Task execution binding canonical task identity mismatch")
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
        if Path(str(binding.get("runtime_root") or "")).resolve() != runtime_root:
            raise SystemExit("Task execution binding runtime root mismatch")
        _verify_binding_provenance(binding)
        _assert_no_overlapping_mutating_siblings(control_root, binding)
        return binding
    loaded = _execution_workspace_module().load_state(runtime_root, workspace_id, execution_id, repository_id)
    state = loaded["execution_workspace_state"]
    identity = loaded["git_identity"]
    source = Path(str(identity['source_repository'])).resolve()
    if (control_root / '.work-bundle/project.yaml').is_file():
        selected = [row for row in targets if isinstance(row.get('metadata'), dict)
                    and row['metadata'].get('id') == repository_id]
        if selected:
            source = Path(str(selected[0]['path'])).resolve()
        common = subprocess.run(['git', '-C', str(source), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                capture_output=True, text=True, check=False)
        if common.returncode or Path(common.stdout.strip()).resolve() != Path(str(identity['git_common_dir'])).resolve():
            raise SystemExit('Task execution binding source Git identity does not match the selected repository')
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
    binding = {
        "plan_id": plan_id,
        "task_id": task_id,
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
    task_path = canonical_artifact_path(family_policy(load_catalog(PLAN_CATALOG), "task"),
        {"workspace_root": control_root}, identity=task_id, state="active",
        bindings={"plan": plan_id, "phase": str(task["phase_id"])})
    brief = compile_task_authority(control_root, task_path)
    authority_identity = canonical_task_authority_identity(control_root, plan_id, task_id)
    approved_write = _task_scope_paths(write_scope, control_root, "write scope")
    approved_forbidden = _task_scope_paths(forbidden_scope or [], control_root, "forbidden scope")
    if (not approved_write or sorted(approved_write) != sorted(brief["files"]["write"])
        or sorted(approved_forbidden) != sorted(brief["files"]["forbidden"])):
        raise SystemExit("Task binding renewal scope does not match current canonical approved scope")
    from task_ownership import _scopes_overlap
    if _scopes_overlap(approved_write, approved_forbidden):
        raise SystemExit("Task binding renewal write scope overlaps forbidden scope")
    from repository_preflight import resolve_target_repositories
    metadata = _loaded_core._infrastructure.load_workspace_metadata(control_root)
    if metadata["workspace"]["id"] != workspace_id:
        raise SystemExit("Task binding renewal workspace mismatch")
    targets = [row for row in resolve_target_repositories(control_root, task_files=[task_path])
               if row["source"] == "task-write-scope"]
    if len(targets) != 1 or str(targets[0]["metadata"]["id"]) != repository_id:
        raise SystemExit("Task binding renewal repository mismatch with canonical write target")
    selected_source = Path(str(targets[0]["path"])).resolve()
    current = _load_task_binding_ownership(control_root, plan_id, task_id)
    if current["workspace_id"] != workspace_id or current["repository_id"] != repository_id:
        raise SystemExit("Task binding renewal prior workspace/repository mismatch")
    renewal = {"execution_id": prior_execution_id, "ownership_transition_id": prior_ownership_transition_id}
    if execution_id == prior_execution_id:
        raise SystemExit("Task binding renewal requires a fresh execution identity")
    if current["execution_id"] == execution_id:
        if (current.get("renewal") != renewal or current.get("runtime_root") != str(runtime_root)
            or current.get("write_scope") != approved_write or current.get("forbidden_scope") != approved_forbidden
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
    for path in approved_write:
        relative = (control_root / path).relative_to(selected_source)
        if not (execution_path / relative).resolve().is_relative_to(execution_path):
            raise SystemExit("Task binding renewal write scope escapes fresh execution workspace")
    baseline = capture_repository_evidence(execution_path)
    if baseline["status"] != "clean" or baseline["entries"]:
        raise SystemExit("Task binding renewal requires a clean baseline")
    if baseline["head"] != identity["head"] or baseline["head"] != _git_head(selected_source):
        raise SystemExit("Task binding renewal baseline does not match the current selected repository")
    fresh = {**current, "execution_id": execution_id, "runtime_root": str(runtime_root),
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
    if re.fullmatch(r"[A-Za-z0-9_./*:-]+", text) and ": " not in text:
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
                    lines.append(f"{prefix}- {key}:")
                    lines.extend(_dump_yaml(first, indent + 4))
                else:
                    lines.append(f"{prefix}- {key}: {_yaml_scalar(first)}")
                for key, item in items[1:]:
                    if isinstance(item, (dict, list)):
                        lines.append(f"{prefix}  {key}:")
                        lines.extend(_dump_yaml(item, indent + 4))
                    else:
                        lines.append(f"{prefix}  {key}: {_yaml_scalar(item)}")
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
            if "arch" in env_spec:
                env_row["arch"] = str(env_spec["arch"])
            if "purpose" in env_spec:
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
    phase: Mapping[str, Any], task: Mapping[str, Any], task_path: Path,
) -> list[dict[str, str]]:
    merged: dict[str, dict[str, str]] = {}
    phase_label = f"phase {phase.get('id', task_path)}"
    for entries, label in (
        (_as_list(phase.get("allocated_rules")), phase_label),
        (_as_list(task.get("allocated_rules")), str(task_path)),
    ):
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
    phase: Mapping[str, Any], task: Mapping[str, Any], methodology: Mapping[str, Any],
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for collection in (
        _as_list(methodology.get("skills")),
        _as_list(methodology.get("required_skills")),
        _as_list(phase.get("allocated_skills")),
        _as_list(task.get("allocated_skills")),
    ):
        for item in collection:
            name = _normalize_skill_name(item)
            if name and name not in seen:
                seen.add(name)
                merged.append(name)
    return merged


def _compile_task_brief(
    args: argparse.Namespace,
    *,
    task_override: dict[str, Any] | None = None,
) -> tuple[Path, dict[str, Any]]:
    root, task_path, task, phase, records, source_paths = _task_context(
        args, task_override=task_override
    )
    task_id = _artifact_id(task, "id", task_path)
    plan_id = _artifact_id(task, "plan_id", task_path)
    source_ids = [str(item) for item in _as_list(task.get("source_ids"))]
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
    forbidden_files = _task_scope_paths(
        _as_list(files.get("forbidden")) or _as_list(task.get("forbidden_files")),
        root,
        "forbidden scope",
    )

    methodology = task.get("methodology") if isinstance(task.get("methodology"), dict) else {}
    skill_names = _merge_allocated_skills(phase, task, methodology)
    rules = _merge_allocated_rules(phase, task, task_path)

    interfaces = dict(task["interfaces"])
    _validate_portable_remote_external_targets(root, _as_list(interfaces.get("external_targets")))

    validation_value = _compile_task_validation(task)
    executor_profile = _compile_executor_profile(task, task_path)
    evidence_applicability = task_evidence_applicability(task)

    resolved_goal = task.get("name") or task_id
    from flow_specs import read_source, is_flow_spec, obligation_definitions, selected_context
    source_kinds, flow_context = {}, []
    for path in source_paths:
        source, _ = read_source(path)
        if is_flow_spec(source):
            source_kinds.update({item["id"]: item["kind"] for item in obligation_definitions(source)})
            flow_context.append(selected_context(source, task.get("source_node_ids", [])))
    def source_kind(identifier):
        return source_kinds.get(identifier) or ("constraint" if identifier.startswith("CON-") else
            "interface" if identifier.startswith(("API-", "IFACE-")) else "validation" if identifier.startswith("TEST-") else "requirement")
    truth_basis = _compile_truth_basis(task, records, source_paths)
    carried_authority = {str(value).split(":", 1)[0] for value in truth_basis["decision_authority"]}
    source_by_kind = {
        "requirements": [f"{sid}: {records[sid]}" for sid in source_ids if source_kind(sid) not in {"constraint", "interface", "validation"} and sid not in carried_authority],
        "constraints": [f"{sid}: {records[sid]}" for sid in source_ids if source_kind(sid) == "constraint"],
    }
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
    semantic_authority = _compile_semantic_authority(source_ids, records, truth_basis, source_kinds)
    capability_projection = _compile_capability_projection(executor_profile, rules, skill_names)
    task_brief = {
            "task_id": task_id,
            "plan_id": plan_id,
            "depends_on": [str(value) for value in _as_list(task.get("depends_on"))],
            "source_ids": source_ids,
            **({"source_node_ids": list(task["source_node_ids"])} if "source_node_ids" in task else {}),
            **({"source_flow_context": flow_context} if flow_context else {}),
            "goal": resolved_goal,
            "steps": list(_as_list(task.get("steps"))),
            "completion_criteria": list(_as_list(task.get("completion_criteria"))),
            "truth_basis": truth_basis,
            "semantic_authority": semantic_authority,
            "requirements": source_by_kind["requirements"],
            "constraints": source_by_kind["constraints"],
            "interfaces": {
                "consumes": _retain_source_references(_as_list(interfaces.get("consumes")), records),
                "produces": _retain_source_references(_as_list(interfaces.get("produces")), records),
                "external_targets": list(_as_list(interfaces.get("external_targets"))),
            },
            "files": {"read": read_files, "write": write_files, "forbidden": forbidden_files},
            "methodology": {"primary": methodology.get("primary", "direct"), "skills": skill_names},
            "allocated_rules": rules,
            "capability_projection": capability_projection,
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
    }
    omitted = 0
    serialized_task = json.dumps(task, sort_keys=True, ensure_ascii=False)
    for identifier in source_ids:
        duplicate_references = max(0, serialized_task.count(identifier) - 1)
        omitted += duplicate_references * max(0, len(records[identifier].encode("utf-8")) - len(identifier.encode("utf-8")))
    brief = {
        "task_brief": task_brief,
        "compiled_context_metrics": compiled_context_metrics(
            task_brief, omitted_by_reference_bytes=omitted
        ),
    }
    for identifier in source_ids:
        if not _contains_resolved_source_record(brief, records[identifier]):
            raise SystemExit(
                f"Source ID {identifier} from {', '.join(path.as_posix() for path in source_paths)} "
                "is not allocated to a resolved task-brief field"
            )
    _assert_no_credential_values(brief, "task brief")
    target = root / ".work-bundle/runtime/execution" / plan_id / task_id / "task-brief.yaml"
    return target, brief


def build_task_brief(args: argparse.Namespace) -> Path:
    target, brief = _compile_task_brief(args)
    _apply_local_remote_execution_preflight(args, brief["task_brief"])
    _assert_no_credential_values(brief, "task brief")
    _maybe_bind_execution_from_args(args, brief["task_brief"])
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
    binding = create_or_load_task_execution_binding(
        control_root=control_root,
        plan_id=str(brief["plan_id"]),
        task_id=str(brief["task_id"]),
        workspace_id=str(kwargs["workspace_id"]),
        execution_id=str(kwargs["execution_id"]),
        repository_id=str(kwargs["repository_id"]),
        runtime_root=runtime,
        write_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("write"))],
        forbidden_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("forbidden"))],
    )
    capture_task_baseline_once(binding, control_root)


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
