"""Versioned structural identity projections for orchestration plan artifacts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from artifact_store import (
    CURRENT_CATALOG_PATH,
    canonical_artifact_path,
    family_policy,
    load_catalog,
    read_artifact,
    read_yaml_mapping,
    serialize_artifact,
)


CANONICAL_YAML_PLAN_PROJECTION_SCHEMA = "canonical-yaml-plan-tree-v2"
CANONICAL_NARROWED_PLAN_PROJECTION_SCHEMA = "canonical-yaml-plan-tree-v3"
CANONICAL_TASK_AUTHORITY_PROJECTION_SCHEMA = "canonical-task-authority-v1"
_NARROWED_ROOT_EXCLUDED_FIELDS = frozenset({
    "schema_version", "goal", "purpose", "component", "version",
    "semantic_loop", "completion_criteria",
})
_NARROWED_PLAN_ROOT_EXTRA_EXCLUDED_FIELDS = frozenset({
    "knowledge_base_update", "risks",
})
_ACCEPTED_RESULT_PRIOR_STRIPPED_FIELDS = frozenset({"started_at", "accepted_at"})
_ACCEPTED_RESULT_NARROWED_STRIPPED_FIELDS = frozenset({
    "started_at",
    "accepted_at",
    "date_created",
    "last_updated",
    "semantic_model_disposition",
    "knowledge_disposition",
    "knowledge_action",
})
_BARRIER_TASK_LIST_KEYS = frozenset({
    "participants", "releases_tasks", "barrier_participants", "task_ids",
    "tasks", "depends_on", "after_tasks", "requires_tasks", "blocked_tasks",
})
_BARRIER_TASK_SINGLE_KEYS = frozenset({"convergence_owner", "owner_task_id", "task_id"})
_BARRIER_PHASE_LIST_KEYS = frozenset({"after_phases", "requires_phases", "phase_ids", "blocks_phases"})
_BARRIER_PHASE_SINGLE_KEYS = frozenset({"phase_id", "target_phase_id"})
SOURCE_ID_PATTERN = r"[A-Z][A-Z0-9_-]*-\d+[A-Z]?"
SOURCE_ID_RE = re.compile(rf"^{SOURCE_ID_PATTERN}$")
SOURCE_BULLET_RE = re.compile(
    rf"^(?P<indent>\s*)[-*+]\s+(?:"
    rf"\*\*(?P<id_bold>{SOURCE_ID_PATTERN})(?P<label>[^*]*)\*\*\s*:?[ \t]*"
    rf"|(?P<id_plain>{SOURCE_ID_PATTERN})\s*(?:—|:|-)[ \t]*)"
)
SOURCE_HEADING_RE = re.compile(
    rf"^(?P<marks>#+)\s+(?:\*\*)?(?P<id_heading>{SOURCE_ID_PATTERN})"
    rf"(?:\*\*)?(?:\s*(?:—|:|-)[ \t]*|\s*$)"
)
SOURCE_TABLE_RE = re.compile(
    rf"^\s*\|\s*(?:\*\*)?(?P<id_table>{SOURCE_ID_PATTERN})(?:\*\*)?\s*\|"
)
CURRENT_PLAN_CATALOG = CURRENT_CATALOG_PATH
CANONICAL_CONTRACT_INTERFACE_FIELDS = ("consumes", "produces")
_CONTRACT_URI_SCHEMES = frozenset({
    "http", "https", "ssh", "ftp", "ftps", "file", "ws", "wss",
    "mailto", "urn", "data", "tel", "git", "s3", "gs", "tcp", "udp", "unix",
})
_CONTRACT_ID_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_:-])(?:API|IFACE|CON|CTR)-[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?![A-Za-z0-9_-])"
)
_NODE_OUTPUT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9._/@:\\-])([A-Za-z][A-Za-z0-9._-]*):([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?![A-Za-z0-9_/:@\\-])"
)


def extract_interface_contract_tokens(value: Any) -> set[str]:
    """Extract guarded canonical contract tokens strictly from one string entry."""
    if not isinstance(value, str) or not value:
        return set()
    tokens: set[str] = set(_CONTRACT_ID_TOKEN_RE.findall(value))
    for match in _NODE_OUTPUT_TOKEN_RE.finditer(value):
        left, right = match.group(1), match.group(2)
        if left.endswith(".") or left.lower() in _CONTRACT_URI_SCHEMES or right.isdigit():
            continue
        tokens.add(f"{left}:{right}")
    return tokens


def interface_contract_tokens(interfaces: Mapping[str, Any] | None) -> set[str]:
    """Extract canonical contract tokens strictly from string entries in consumes/produces."""
    if not isinstance(interfaces, Mapping):
        return set()
    tokens: set[str] = set()
    for field in CANONICAL_CONTRACT_INTERFACE_FIELDS:
        values = interfaces.get(field)
        if not isinstance(values, list):
            continue
        for item in values:
            if isinstance(item, str):
                tokens.update(extract_interface_contract_tokens(item))
    return tokens


CANONICAL_YAML_CONTROL_FIELDS = frozenset(
    {
        "status", "date_created", "last_updated", "updated_at", "review_id",
        "target_identity", "review_mode", "repair_frontier", "review_reset",
        "repository_ids",
    }
)

def canonical_yaml_plan_value(value: Mapping[str, object]) -> dict[str, object]:
    """Remove only declared top-level lifecycle/control fields from one YAML member."""

    from flow_specs import is_flow_spec, semantic_specification_value
    if is_flow_spec(value):
        value = semantic_specification_value(value)
    return {
        key: child
        for key, child in sorted(value.items())
        if key not in CANONICAL_YAML_CONTROL_FIELDS
        and not (
            value.get("artifact_type") == "task"
            and type(value.get("schema_version")) is int
            and value["schema_version"] >= 4
            and key == "source_node_ids"
        )
        and not key.startswith("accepted_result")
        and not key.startswith("evidence_reference")
    }


def _normalized_semantic(lines: list[str]) -> str:
    return " ".join(" ".join(line.strip().split()) for line in lines if line.strip())


def _specification_source_records(
    body: str, source_knowledge: object,
) -> dict[str, str]:
    """Project stable named semantic units from a verified specification."""

    lines = body.splitlines()
    records: dict[str, str] = {}
    cursor = 0
    while cursor < len(lines):
        line = lines[cursor]
        heading = SOURCE_HEADING_RE.match(line)
        bullet = SOURCE_BULLET_RE.match(line)
        table = SOURCE_TABLE_RE.match(line)
        match = heading or bullet or table
        if match is None:
            cursor += 1
            continue
        groups = match.groupdict()
        source_id = str(
            groups.get("id_bold")
            or groups.get("id_plain")
            or groups.get("id_heading")
            or groups.get("id_table")
        )
        label = str(groups.get("label") or "").strip().strip("—:- ")
        anchor_semantic = " ".join(
            part for part in (label, line[match.end():].replace("**", "").strip())
            if part
        )
        semantic_lines = [f"{source_id}: {anchor_semantic}".rstrip()]
        next_cursor = cursor + 1
        if heading is not None:
            level = len(str(heading.group("marks")))
            while next_cursor < len(lines):
                next_heading = re.match(r"^(#+)\s+", lines[next_cursor])
                if next_heading is not None and len(next_heading.group(1)) <= level:
                    break
                semantic_lines.append(lines[next_cursor])
                next_cursor += 1
        elif bullet is not None:
            indent = len(str(bullet.group("indent")))
            while next_cursor < len(lines):
                candidate = lines[next_cursor]
                if not candidate.strip():
                    break
                candidate_indent = len(candidate) - len(candidate.lstrip())
                if candidate_indent <= indent:
                    break
                semantic_lines.append(candidate)
                next_cursor += 1
        semantic = _normalized_semantic(semantic_lines)
        if source_id in records:
            raise SystemExit(
                f"Specification contains duplicate source definition: {source_id}"
            )
        records[source_id] = semantic
        cursor = max(next_cursor, cursor + 1)

    if isinstance(source_knowledge, list):
        for index, entry in enumerate(source_knowledge, start=1):
            if not isinstance(entry, Mapping):
                continue
            constraint = entry.get("constraint")
            if isinstance(constraint, str) and constraint.strip():
                records[f"AUTH-{index:03d}"] = " ".join(constraint.split())
    return records


def _source_ids_in(value: object) -> set[str]:
    if isinstance(value, str):
        return {value} if SOURCE_ID_RE.fullmatch(value) else set()
    if isinstance(value, Mapping):
        result: set[str] = set()
        for child in value.values():
            result.update(_source_ids_in(child))
        return result
    if isinstance(value, list):
        result = set()
        for child in value:
            result.update(_source_ids_in(child))
        return result
    return set()


def _global_source_ids(value: object) -> set[str]:
    """Read explicit global decision declarations without promoting alias catalogs."""

    if isinstance(value, str):
        return {value} if SOURCE_ID_RE.fullmatch(value) else set()
    if isinstance(value, Mapping):
        result: set[str] = set()
        for key, child in value.items():
            if key in {"aliases", "production_owners"}:
                continue
            if SOURCE_ID_RE.fullmatch(str(key)):
                result.add(str(key))
            result.update(_global_source_ids(child))
        return result
    if isinstance(value, list):
        result = set()
        for child in value:
            result.update(_global_source_ids(child))
        return result
    return set()


def _applicable_root_allocations(
    root: Mapping[str, object], *, task_ids: set[str], phase_ids: set[str],
) -> tuple[set[str], set[str]]:
    sources: set[str] = set()
    validations: set[str] = set()
    coverage = root.get("source_coverage")
    if not isinstance(coverage, list):
        return sources, validations
    for item in coverage:
        if not isinstance(item, Mapping):
            continue
        allocation = _allocation_projection(
            item, source_ids=set(), task_ids=task_ids, phase_ids=phase_ids,
            validation_ids=set(),
        )
        if allocation is None:
            continue
        source_id = item.get("source_id")
        if isinstance(source_id, str) and SOURCE_ID_RE.fullmatch(source_id):
            sources.add(source_id)
        raw_validations = item.get("validation_ids")
        if isinstance(raw_validations, list):
            validations.update(map(str, raw_validations))
    return sources, validations


def _validation_ids(value: Mapping[str, object]) -> set[str]:
    raw = value.get("validation")
    if not isinstance(raw, list):
        return set()
    return {
        str(item.get("id"))
        for item in raw
        if isinstance(item, Mapping) and item.get("id")
    }


def _root_policy_projection(
    value: object, *, source_ids: set[str], task_ids: set[str],
) -> object:
    if not isinstance(value, Mapping):
        return value
    projected: dict[str, object] = {}
    for key, child in value.items():
        if key == "aliases" and isinstance(child, Mapping):
            projected[key] = {
                alias: semantic for alias, semantic in child.items()
                if str(alias) in source_ids
            }
            continue
        if key == "production_owners" and isinstance(child, Mapping):
            projected[key] = {
                owner: task for owner, task in child.items()
                if str(task) in task_ids
            }
            continue
        if SOURCE_ID_RE.fullmatch(str(key)):
            if str(key) in source_ids:
                projected[key] = child
            continue
        if isinstance(child, list) and child and all(
            isinstance(item, str) and SOURCE_ID_RE.fullmatch(item) for item in child
        ):
            projected[key] = [item for item in child if item in source_ids]
            continue
        projected[key] = child
    return projected


def _strip_order_entries(items: list[object]) -> list[dict[str, object]]:
    """Strip cosmetic order fields from index entries and canonicalize order by ID."""
    projected = [
        {key: value for key, value in item.items() if key != "order"}
        for item in items
        if isinstance(item, Mapping)
    ]
    projected.sort(key=lambda item: str(item.get("id") or ""))
    return projected


def _barrier_touches_closure(
    barrier: object, *, task_ids: set[str], phase_ids: set[str],
) -> bool:
    """Return True when a phase barrier references any task or phase in the closure."""
    if not isinstance(barrier, Mapping):
        return False
    referenced_tasks: set[str] = set()
    for key in _BARRIER_TASK_LIST_KEYS:
        vals = barrier.get(key)
        if isinstance(vals, list):
            referenced_tasks.update(str(v) for v in vals if isinstance(v, str))
    for key in _BARRIER_TASK_SINGLE_KEYS:
        val = barrier.get(key)
        if isinstance(val, str) and val:
            referenced_tasks.add(val)
    if referenced_tasks.intersection(task_ids):
        return True
    referenced_phases: set[str] = set()
    for key in _BARRIER_PHASE_LIST_KEYS:
        vals = barrier.get(key)
        if isinstance(vals, list):
            referenced_phases.update(str(v) for v in vals if isinstance(v, str))
    for key in _BARRIER_PHASE_SINGLE_KEYS:
        val = barrier.get(key)
        if isinstance(val, str) and val:
            referenced_phases.add(val)
    return bool(referenced_phases.intersection(phase_ids))


def _allocation_projection(
    item: object, *, source_ids: set[str], task_ids: set[str],
    phase_ids: set[str], validation_ids: set[str],
    narrowed: bool = False,
) -> dict[str, object] | None:
    """Select the declared allocation scope before source/validation fallback."""

    if not isinstance(item, Mapping):
        return None
    allocated_tasks = set(map(str, item.get("task_ids", [])))
    allocated_phases = set(map(str, item.get("phase_ids", [])))
    if allocated_tasks:
        if not allocated_tasks.intersection(task_ids):
            return None
    elif allocated_phases:
        if not allocated_phases.intersection(phase_ids):
            return None
    elif not (
        not item.get("id") or str(item["id"]) in validation_ids
        or _source_ids_in(item).intersection(source_ids)
    ):
        return None
    result = dict(item)
    if allocated_tasks:
        result["task_ids"] = sorted(allocated_tasks.intersection(task_ids))
        result.pop("phase_ids", None)
    elif allocated_phases:
        result["phase_ids"] = sorted(allocated_phases.intersection(phase_ids))
    if narrowed and isinstance(result.get("validation_ids"), list):
        result["validation_ids"] = sorted(
            str(vid) for vid in result["validation_ids"]
            if str(vid) in validation_ids
        )
    return result


def _root_authority_projection(
    root: Mapping[str, object], *, source_ids: set[str], task_ids: set[str],
    phase_ids: set[str], validation_ids: set[str],
    narrowed: bool = False,
) -> dict[str, object]:
    """Return global policy plus only the root allocations applicable to a task closure."""

    value = canonical_yaml_plan_value(root)
    root_keys = (
        ("artifact_type", "id", "source_spec_id", "execution_workspace")
        if narrowed
        else (
            "artifact_type", "schema_version", "id", "goal", "purpose", "component",
            "version", "source_spec_id", "semantic_loop",
            "execution_workspace", "completion_criteria",
        )
    )
    projected = {key: value[key] for key in root_keys if key in value}
    for key in ("authority", "strategy"):
        if key in value:
            policy_value = _root_policy_projection(
                value[key], source_ids=source_ids, task_ids=task_ids
            )
            if narrowed and key == "strategy" and isinstance(policy_value, dict):
                policy_value.pop("summary", None)
            projected[key] = policy_value
    allocation_scope = dict(
        source_ids=source_ids,
        task_ids=task_ids,
        phase_ids=phase_ids,
        validation_ids=validation_ids,
        narrowed=narrowed,
    )

    coverage = value.get("source_coverage")
    if isinstance(coverage, list):
        projected["source_coverage"] = [
            selected for item in coverage
            if (selected := _allocation_projection(item, **allocation_scope)) is not None
        ]
    strategy = value.get("validation_strategy")
    if isinstance(strategy, list):
        projected["validation_strategy"] = [
            selected for item in strategy
            if (selected := _allocation_projection(item, **allocation_scope)) is not None
        ]
    phase_index = value.get("phase_index")
    if isinstance(phase_index, list):
        kept_phases = [
            item for item in phase_index
            if isinstance(item, Mapping) and str(item.get("id") or "") in phase_ids
        ]
        projected["phase_index"] = (
            _strip_order_entries(kept_phases) if narrowed else kept_phases
        )
    graph = value.get("dependency_graph")
    if isinstance(graph, Mapping):
        projected["dependency_graph"] = {
            key: child for key, child in graph.items()
            if str(key) in task_ids
        }
    return projected


def _phase_authority_projection(
    phase: Mapping[str, object], *, source_ids: set[str], task_ids: set[str],
    validation_ids: set[str],
    phase_ids: set[str] | None = None,
    narrowed: bool = False,
) -> dict[str, object]:
    """Return phase-wide policy and the task-local membership/allocation slice."""

    value = canonical_yaml_plan_value(phase)
    phase_keys = (
        (
            "artifact_type", "id", "plan_id", "depends_on",
            "completion_criteria", "allocated_rules", "allocated_skills",
        )
        if narrowed
        else (
            "artifact_type", "schema_version", "id", "plan_id", "order", "depends_on",
            "barriers", "completion_criteria", "allocated_rules", "allocated_skills",
        )
    )
    projected = {key: value[key] for key in phase_keys if key in value}
    if narrowed and "barriers" in value:
        raw_barriers = value.get("barriers")
        if isinstance(raw_barriers, list):
            effective_phase_ids = (
                phase_ids if phase_ids is not None else {str(value.get("id") or "")}
            )
            projected["barriers"] = [
                barrier for barrier in raw_barriers
                if _barrier_touches_closure(
                    barrier, task_ids=task_ids, phase_ids=effective_phase_ids,
                )
            ]
        else:
            projected["barriers"] = raw_barriers
    raw_sources = value.get("source_ids")
    if isinstance(raw_sources, list):
        projected["source_ids"] = [
            item for item in raw_sources if str(item) in source_ids
        ]
    task_index = value.get("task_index")
    if isinstance(task_index, list):
        kept_tasks = [
            item for item in task_index
            if isinstance(item, Mapping) and str(item.get("id") or "") in task_ids
        ]
        projected["task_index"] = (
            _strip_order_entries(kept_tasks) if narrowed else kept_tasks
        )
    validation = value.get("validation")
    if isinstance(validation, list):
        projected["validation"] = [
            selected for item in validation
            if (selected := _allocation_projection(
                item, source_ids=source_ids, task_ids=task_ids,
                phase_ids={str(value.get("id") or "")}, validation_ids=validation_ids,
                narrowed=narrowed,
            )) is not None
        ]
    return projected


def _task_authority_value(
    task_data: Mapping[str, object], *, narrowed: bool = False,
) -> dict[str, object]:
    """Project one task's governing content, stripping cosmetic order when narrowed."""
    projected = canonical_yaml_plan_value(task_data)
    if narrowed:
        projected.pop("order", None)
    return projected


def load_canonical_plan_tree(
    root: Path,
    plan_id: str,
    *,
    state: str | None = None,
    finalization: bool = False,
) -> dict[str, Any]:
    """Load one schema-valid plan tree through its declared canonical relationships."""

    anchors = {"workspace_root": root.expanduser().resolve()}
    catalog = load_catalog(CURRENT_PLAN_CATALOG)
    root_policy = family_policy(catalog, "root-plan")
    states = [state] if state is not None else ["active", "archived"]
    roots: list[dict[str, Any]] = []
    for candidate_state in states:
        path = canonical_artifact_path(
            root_policy,
            anchors,
            identity=plan_id,
            state=str(candidate_state),
        )
        if not path.is_file():
            continue
        candidate = read_yaml_mapping(path)
        source_spec_id = str(candidate.get("source_spec_id") or "")
        roots.append(
            read_artifact(
                CURRENT_PLAN_CATALOG,
                "root-plan",
                anchors,
                identity=plan_id,
                state=str(candidate_state),
                bindings={"source_spec": source_spec_id},
            )
        )
    if len(roots) != 1:
        raise SystemExit(f"Plan identity requires one canonical root plan: {plan_id}")

    root_record = roots[0]
    root_data = dict(root_record["data"])
    lifecycle_state = str(root_record["state"])
    phase_ids = [
        str(item.get("id") or "")
        for item in root_data.get("phase_index", [])
        if isinstance(item, dict)
    ]
    if not phase_ids or len(phase_ids) != len(set(phase_ids)):
        raise SystemExit(f"Plan identity requires a unique canonical phase index: {plan_id}")

    phases: dict[str, dict[str, Any]] = {}
    tasks: dict[str, dict[str, Any]] = {}
    def current_member(family: str, identity: str, bindings: dict[str, str]) -> dict[str, Any]:
        if not finalization:
            return read_artifact(CURRENT_PLAN_CATALOG, family, anchors, identity=identity,
                                 state=lifecycle_state, bindings=bindings)
        matches = []
        for location in ("active", "archived"):
            path = canonical_artifact_path(family_policy(catalog, family), anchors,
                                           identity=identity, state=location, bindings=bindings)
            if path.exists():
                matches.append(read_artifact(CURRENT_PLAN_CATALOG, family, anchors,
                                             identity=identity, state=location, bindings=bindings))
        if len(matches) != 1:
            raise SystemExit(f"Finalization requires one current canonical {family}: {identity}")
        return matches[0]
    for phase_id in phase_ids:
        phase_record = current_member("phase", phase_id, {"plan": plan_id})
        phase_data = dict(phase_record["data"])
        phases[phase_id] = phase_data
        task_ids = [
            str(item.get("id") or "")
            for item in phase_data.get("task_index", [])
            if isinstance(item, dict)
        ]
        if not task_ids or len(task_ids) != len(set(task_ids)):
            raise SystemExit(
                f"Plan identity requires a unique canonical task index: {phase_id}"
            )
        for task_id in task_ids:
            if task_id in tasks:
                raise SystemExit(f"Plan identity contains duplicate task: {task_id}")
            task_record = current_member("task", task_id, {"plan": plan_id, "phase": phase_id})
            tasks[task_id] = dict(task_record["data"])
    return {
        "state": lifecycle_state,
        "root": root_data,
        "phases": phases,
        "tasks": tasks,
    }


def require_qualified_plan_and_spec(
    root: Path,
    plan_id: str,
    *,
    tree: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Require an active verified root plan bound to an active verified specification."""

    resolved_root = root.expanduser().resolve()
    plan_tree = (
        dict(tree)
        if tree is not None
        else load_canonical_plan_tree(resolved_root, plan_id, state="active")
    )
    if plan_tree.get("state") != "active":
        raise SystemExit(f"Active execution requires an active root plan: {plan_id}")
    plan_root = plan_tree.get("root")
    if not isinstance(plan_root, Mapping) or plan_root.get("status") != "verified":
        raise SystemExit(f"Active execution requires a verified root plan: {plan_id}")
    source_spec_id = str(plan_root.get("source_spec_id") or "")
    if not source_spec_id:
        raise SystemExit(f"Active execution requires a canonical source specification: {plan_id}")
    spec_record = read_artifact(
        CURRENT_PLAN_CATALOG,
        "specification",
        {"workspace_root": resolved_root},
        identity=source_spec_id,
        state="active",
    )
    if spec_record["data"].get("status") != "verified":
        raise SystemExit(
            f"Active execution requires a verified source specification: {source_spec_id}"
        )
    return plan_tree


def _canonical_specification_record(root: Path, specification_id: str) -> dict[str, Any]:
    from planning import located
    record = located(root.expanduser().resolve(), "specification", specification_id, catalog=CURRENT_PLAN_CATALOG)
    if record is None:
        raise SystemExit(f"Authority requires one canonical specification: {specification_id}")
    from flow_specs import validate_specification
    validate_specification(record["data"])
    return record


def _projected_settled_decisions(
    spec_data: Mapping[str, Any],
    node_ids: list[str],
    source_ids: set[str],
    *,
    narrowed: bool = False,
) -> list[dict[str, Any]]:
    from flow_specs import slice_settled_decisions

    projected: list[dict[str, Any]] = []
    for decision in slice_settled_decisions(spec_data, node_ids, source_ids):
        entry = {
            key: value for key, value in decision.items()
            if not narrowed or key != "title"
        }
        if "obligation_ids" in entry:
            entry["obligation_ids"] = sorted(entry["obligation_ids"])
        projected.append(entry)
    return projected


def _projected_flow_contract_ports(
    spec_data: Mapping[str, Any],
    node_ids: list[str],
    *,
    narrowed: bool = False,
) -> list[dict[str, Any]]:
    from flow_specs import is_flow_spec

    flow_contract_ports: list[dict[str, Any]] = []
    if not is_flow_spec(spec_data):
        return flow_contract_ports
    impl_nodes = {
        str(node["id"]): node
        for node in spec_data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    for nid in sorted({node_id for node_id in node_ids if node_id in impl_nodes}):
        node = impl_nodes[nid]
        seen_inputs: set[tuple[str, str]] = set()
        inputs_from: list[dict[str, str]] = []
        for inp in node.get("inputs", []):
            if not isinstance(inp, Mapping):
                continue
            src = inp.get("from")
            if not isinstance(src, Mapping):
                continue
            prod_id = src.get("node_id")
            out_id = src.get("output_id")
            if isinstance(prod_id, str) and isinstance(out_id, str):
                pair = (prod_id, out_id)
                if pair not in seen_inputs:
                    seen_inputs.add(pair)
                    inputs_from.append({"node_id": prod_id, "output_id": out_id})
        inputs_from.sort(key=lambda item: (item["node_id"], item["output_id"]))
        outputs: list[dict[str, Any]] = []
        for out in node.get("outputs", []):
            if not isinstance(out, Mapping):
                continue
            port: dict[str, Any] = {
                "id": str(out.get("id") or ""),
                "obligation_ids": sorted(
                    str(oid) for oid in out.get("obligation_ids", [])
                    if isinstance(oid, str)
                ),
            }
            if not narrowed:
                port["description"] = str(out.get("description") or "")
            outputs.append(port)
        outputs.sort(key=lambda item: item["id"])
        flow_contract_ports.append({
            "node_id": nid,
            "inputs_from": inputs_from,
            "outputs": outputs,
        })
    return flow_contract_ports


def _narrowed_plan_spec_member(
    specification_id: str,
    specification: Mapping[str, Any],
    tree: Mapping[str, Any],
) -> dict[str, object]:
    """Project only plan-allocated specification obligations, decisions, and contract ports."""
    from flow_specs import is_flow_spec, obligation_definitions, source_records

    root_value = tree["root"]
    plan_source_ids: set[str] = set()
    plan_node_ids_set: set[str] = set()
    for task in tree["tasks"].values():
        plan_source_ids.update(str(sid) for sid in task.get("source_ids", []) if isinstance(sid, str))
        task_sv = task.get("schema_version")
        if type(task_sv) is int and task_sv >= 4:
            plan_source_ids.update(_source_ids_in(task.get("truth_basis", {}).get("decision_authority")))
        for nid in task.get("source_node_ids", []):
            if isinstance(nid, str) and nid:
                plan_node_ids_set.add(nid)
    for phase in tree["phases"].values():
        plan_source_ids.update(str(sid) for sid in phase.get("source_ids", []) if isinstance(sid, str))
    for item in root_value.get("source_coverage", []):
        if isinstance(item, Mapping):
            sid = item.get("source_id")
            if isinstance(sid, str) and SOURCE_ID_RE.fullmatch(sid):
                plan_source_ids.add(sid)
    plan_source_ids.update(_global_source_ids(root_value.get("authority")))
    plan_source_ids.update(_global_source_ids(root_value.get("strategy")))

    spec_data = specification["data"]
    spec_sources = source_records(spec_data, str(specification.get("body") or ""))
    flow = is_flow_spec(spec_data)
    obligation_kinds = (
        {
            str(item["id"]): str(item["kind"])
            for item in obligation_definitions(spec_data)
            if isinstance(item, Mapping)
            and isinstance(item.get("id"), str)
            and isinstance(item.get("kind"), str)
        }
        if flow
        else {}
    )
    member: dict[str, object] = {
        "family": "specification",
        "id": specification_id,
        "sources": [
            {
                "source_id": sid,
                "semantic": spec_sources[sid],
                **({"kind": obligation_kinds[sid]} if sid in obligation_kinds else {}),
            }
            for sid in sorted(plan_source_ids)
            if sid in spec_sources
        ],
    }
    if flow:
        plan_node_ids = sorted(plan_node_ids_set)
        member["settled_decisions"] = _projected_settled_decisions(
            spec_data, plan_node_ids, plan_source_ids, narrowed=True,
        )
        member["flow_contract_ports"] = _projected_flow_contract_ports(
            spec_data, plan_node_ids, narrowed=True,
        )
    return member


def _narrowed_plan_root_value(root_data: Mapping[str, object]) -> dict[str, object]:
    value = canonical_yaml_plan_value(root_data)
    for key in _NARROWED_ROOT_EXCLUDED_FIELDS | _NARROWED_PLAN_ROOT_EXTRA_EXCLUDED_FIELDS:
        value.pop(key, None)
    strategy = value.get("strategy")
    if isinstance(strategy, Mapping):
        value["strategy"] = {
            key: child for key, child in strategy.items() if key != "summary"
        }
    phase_index = value.get("phase_index")
    if isinstance(phase_index, list):
        value["phase_index"] = _strip_order_entries(phase_index)
    return value


def _narrowed_plan_phase_value(phase_data: Mapping[str, object]) -> dict[str, object]:
    value = canonical_yaml_plan_value(phase_data)
    value.pop("schema_version", None)
    value.pop("order", None)
    task_index = value.get("task_index")
    if isinstance(task_index, list):
        value["task_index"] = _strip_order_entries(task_index)
    return value


def _narrowed_plan_task_value(task_data: Mapping[str, object]) -> dict[str, object]:
    value = canonical_yaml_plan_value(task_data)
    value.pop("schema_version", None)
    value.pop("order", None)
    return value


def canonical_plan_tree_identities(
    root: Path,
    plan_id: str,
    *,
    state: str | None = None,
    finalization: bool = False,
    plan_tree: Mapping[str, Any] | None = None,
    specification_record: Mapping[str, Any] | None = None,
) -> tuple[dict[str, str], ...]:
    """Return (current_narrowed, prior_full_tree) plan-tree identities in generation order."""

    tree = (
        plan_tree
        if plan_tree is not None
        else load_canonical_plan_tree(root, plan_id, state=state, finalization=finalization)
    )
    specification_id = str(tree["root"].get("source_spec_id") or "")
    specification = (
        specification_record
        if specification_record is not None
        else _canonical_specification_record(root, specification_id)
    )

    narrowed_members: list[dict[str, object]] = [
        _narrowed_plan_spec_member(specification_id, specification, tree),
        {
            "family": "root-plan",
            "id": plan_id,
            "value": _narrowed_plan_root_value(tree["root"]),
        },
    ]
    narrowed_members.extend(
        {
            "family": "phase",
            "id": phase_id,
            "value": _narrowed_plan_phase_value(data),
        }
        for phase_id, data in sorted(tree["phases"].items())
    )
    narrowed_members.extend(
        {
            "family": "task",
            "id": task_id,
            "value": _narrowed_plan_task_value(data),
        }
        for task_id, data in sorted(tree["tasks"].items())
    )
    narrowed_payload = {
        "projection_schema": CANONICAL_NARROWED_PLAN_PROJECTION_SCHEMA,
        "members": narrowed_members,
    }
    narrowed_id = {
        "id": plan_id,
        "sha256": hashlib.sha256(
            json.dumps(narrowed_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }

    prior_members: list[dict[str, object]] = [
        {
            "family": "specification",
            "id": specification_id,
            "value": canonical_yaml_plan_value(specification["data"]),
            "body": str(specification.get("body") or "").replace("\r\n", "\n"),
        },
        {
            "family": "root-plan",
            "id": plan_id,
            "value": canonical_yaml_plan_value(tree["root"]),
        },
    ]
    prior_members.extend(
        {
            "family": "phase",
            "id": phase_id,
            "value": canonical_yaml_plan_value(data),
        }
        for phase_id, data in sorted(tree["phases"].items())
    )
    prior_members.extend(
        {
            "family": "task",
            "id": task_id,
            "value": canonical_yaml_plan_value(data),
        }
        for task_id, data in sorted(tree["tasks"].items())
    )
    prior_payload = {
        "projection_schema": CANONICAL_YAML_PLAN_PROJECTION_SCHEMA,
        "members": prior_members,
    }
    prior_id = {
        "id": plan_id,
        "sha256": hashlib.sha256(
            json.dumps(prior_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    if prior_id == narrowed_id:
        return (narrowed_id,)
    return (narrowed_id, prior_id)


def canonical_plan_tree_identity(
    root: Path,
    plan_id: str,
    *,
    state: str | None = None,
    finalization: bool = False,
    plan_tree: Mapping[str, Any] | None = None,
    specification_record: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Digest plan-allocated canonical authority, independent of filenames and indexes."""

    return canonical_plan_tree_identities(
        root,
        plan_id,
        state=state,
        finalization=finalization,
        plan_tree=plan_tree,
        specification_record=specification_record,
    )[0]


def plan_tree_identity_is_current(
    root: Path,
    plan_id: str,
    recorded: object,
    *,
    state: str | None = None,
    finalization: bool = False,
    plan_tree: Mapping[str, Any] | None = None,
    specification_record: Mapping[str, Any] | None = None,
) -> bool:
    """Match recorded plan-tree identity against current narrowed or prior full-tree projections."""

    return recorded in canonical_plan_tree_identities(
        root,
        plan_id,
        state=state,
        finalization=finalization,
        plan_tree=plan_tree,
        specification_record=specification_record,
    )


def _carrier_task_authority(
    root: Path,
    specification_id: str,
    spec_data: Mapping[str, Any],
    task: Mapping[str, Any],
    source_ids: set[str],
    closure_contract_tokens: set[str],
    *,
    narrowed: bool = False,
    association: Mapping[str, Any] | None = None,
    association_loaded: bool = False,
) -> dict[str, Any]:
    """Project task-bound outline contracts/rules, slice decisions, and flow contract ports."""
    from outlines import project_stage_outline, specification_association

    outline_authority: dict[str, Any] | None = None
    resolved_association = (
        association
        if association_loaded
        else specification_association(root, specification_id)
    )
    if resolved_association is not None:
        stage_proj = project_stage_outline(
            resolved_association["outline"], resolved_association["stage"]
        )
        outline_contracts_by_id = {
            str(contract["id"]): contract
            for contract in resolved_association["outline"].get("contracts", [])
            if isinstance(contract, Mapping) and isinstance(contract.get("id"), str)
        }
        bound_contract_ids = {
            token for token in closure_contract_tokens if token in outline_contracts_by_id
        }
        if not narrowed:
            bound_contract_ids.update(
                str(contract["id"]) for contract in stage_proj["contracts"]
            )
        bound_contracts = []
        for cid in sorted(bound_contract_ids):
            contract = outline_contracts_by_id[cid]
            projected_contract: dict[str, Any] = {
                "id": cid,
                "kind": str(contract.get("kind") or ""),
                "owner_stage_id": str(contract.get("owner_stage_id") or ""),
                "producer_module_id": contract.get("producer_module_id"),
                "statement": str(contract.get("statement") or ""),
                "source_ids": sorted(
                    str(sid) for sid in contract.get("source_ids", [])
                    if isinstance(sid, str)
                ),
            }
            if not narrowed:
                projected_contract["consumer_stage_ids"] = sorted(
                    str(stage_id) for stage_id in contract.get("consumer_stage_ids", [])
                    if isinstance(stage_id, str)
                )
                projected_contract["consumer_module_ids"] = sorted(
                    str(mod_id) for mod_id in contract.get("consumer_module_ids", [])
                    if isinstance(mod_id, str)
                )
            bound_contracts.append(projected_contract)
        stage_rules = sorted(stage_proj["allocated_rules"])
        if stage_rules or bound_contracts:
            outline_authority = {
                "outline_id": stage_proj["outline_id"],
                "stage_id": stage_proj["stage_id"],
                "allocated_rules": stage_rules,
                "contracts": bound_contracts,
            }

    task_node_ids = [
        str(nid) for nid in task.get("source_node_ids", [])
        if isinstance(nid, str) and nid
    ]
    settled_decisions = _projected_settled_decisions(
        spec_data, task_node_ids, source_ids, narrowed=narrowed,
    )
    flow_contract_ports = _projected_flow_contract_ports(
        spec_data, task_node_ids, narrowed=narrowed,
    )

    return {
        "outline": outline_authority,
        "settled_decisions": settled_decisions,
        "flow_contract_ports": flow_contract_ports,
    }


def _task_authority_identities(
    root: Path,
    plan_id: str,
    task_id: str,
    *,
    state: str | None = None,
    finalization: bool = False,
    accepted_results: list[dict[str, Any]] | None = None,
    plan_tree: Mapping[str, Any] | None = None,
    specification_record: Mapping[str, Any] | None = None,
) -> tuple[dict[str, str], ...]:
    """Project current authority and exact supported historical projections."""

    tree = (
        plan_tree
        if plan_tree is not None
        else load_canonical_plan_tree(root, plan_id, state=state, finalization=finalization)
    )
    tasks = tree["tasks"]
    try:
        task = tasks[task_id]
    except KeyError as error:
        raise SystemExit(
            f"Canonical plan {plan_id} does not contain task {task_id}"
        ) from error

    phase_id = str(task.get("phase_id") or "")
    if phase_id not in tree["phases"]:
        raise SystemExit(
            f"Canonical task {task_id} has no owning phase in plan {plan_id}"
        )

    dependencies: set[str] = set()
    visiting: set[str] = set()

    def visit(current_id: str) -> None:
        if current_id in visiting:
            raise SystemExit(
                f"Task authority dependency cycle reaches {current_id}"
            )
        visiting.add(current_id)
        current = tasks[current_id]
        raw_dependencies = current.get("depends_on", [])
        if not isinstance(raw_dependencies, list):
            raise SystemExit(f"Canonical task depends_on is invalid: {current_id}")
        for dependency_id in map(str, raw_dependencies):
            if dependency_id not in tasks:
                raise SystemExit(
                    f"Task authority dependency is not canonical: {dependency_id}"
                )
            if dependency_id not in dependencies:
                visit(dependency_id)
                dependencies.add(dependency_id)
        visiting.remove(current_id)

    visit(task_id)
    anchors = {"workspace_root": root.expanduser().resolve()}
    catalog = load_catalog(CURRENT_PLAN_CATALOG)
    specification_id = str(tree["root"].get("source_spec_id") or "")
    if specification_record is None:
        specification_record = _canonical_specification_record(root, specification_id)

    def write_paths(value: Mapping[str, object]) -> list[str]:
        files = value.get("files")
        if isinstance(files, Mapping) and isinstance(files.get("write"), list):
            return sorted(map(str, files["write"]))
        raw = value.get("target_files")
        return sorted(map(str, raw)) if isinstance(raw, list) else []

    def overlaps(left: str, right: str) -> bool:
        left = left.removesuffix("/**").rstrip("/")
        right = right.removesuffix("/**").rstrip("/")
        return left == right or left.startswith(right + "/") or right.startswith(left + "/")

    def _downstream_successors(seed_id: str) -> set[str]:
        found = {seed_id}
        while True:
            expanded = found | {
                identifier for identifier, value in tasks.items()
                if any(str(dependency) in found for dependency in value.get("depends_on", []))
            }
            if expanded == found:
                break
            found = expanded
        return found

    closure_seed_ids = {task_id, *dependencies}
    owner_write_paths = {
        owner_id: write_paths(tasks[owner_id]) for owner_id in closure_seed_ids
    }
    successors_by_owner = {
        owner_id: _downstream_successors(owner_id) for owner_id in closure_seed_ids
    }
    closure_paths = [
        path for current_id in closure_seed_ids for path in owner_write_paths[current_id]
    ]
    closure_interface_values = {
        str(value)
        for current_id in closure_seed_ids
        for values in (
            tasks[current_id].get("interfaces", {}).values()
            if isinstance(tasks[current_id].get("interfaces"), Mapping) else []
        )
        if isinstance(values, list)
        for value in values
    }
    closure_contract_tokens: set[str] = set()
    owner_produces_values: dict[str, set[str]] = {}
    owner_produces_tokens: dict[str, set[str]] = {}
    owner_interface_values: dict[str, set[str]] = {}
    for current_id in closure_seed_ids:
        current_interfaces = tasks[current_id].get("interfaces")
        closure_contract_tokens.update(interface_contract_tokens(current_interfaces))
        owner_interface_values[current_id] = {
            str(value)
            for values in (
                current_interfaces.values()
                if isinstance(current_interfaces, Mapping) else []
            )
            if isinstance(values, list)
            for value in values
        }
        produces = current_interfaces.get("produces") if isinstance(current_interfaces, Mapping) else None
        if isinstance(produces, list):
            owner_produces_values[current_id] = {str(v) for v in produces}
            owner_produces_tokens[current_id] = interface_contract_tokens({"produces": produces})
        else:
            owner_produces_values[current_id] = set()
            owner_produces_tokens[current_id] = set()
    # Successor implementation allocation consumes its predecessor; it is not
    # authority over its predecessor or over unrelated sibling consumers.
    successors = successors_by_owner[task_id]
    narrowed_scoped_shared_records: list[dict[str, object]] = []
    prior_scoped_shared_records: list[dict[str, object]] = []
    scoped_historical_shared_records: list[dict[str, object]] = []
    shared_records: list[dict[str, object]] = []
    exact_historical_shared_records: list[dict[str, object]] = []
    for peer_id, peer in sorted(tasks.items()):
        if peer_id in closure_seed_ids:
            continue
        peer_paths = write_paths(peer)
        peer_interfaces = peer.get("interfaces") if isinstance(peer.get("interfaces"), Mapping) else {}
        connected_paths = [
            path for path in peer_paths
            if any(overlaps(path, owned) for owned in closure_paths)
        ]
        shared_paths = [] if peer_id in successors else connected_paths
        scoped_shared_paths = [
            path for path in peer_paths
            if any(
                peer_id not in successors_by_owner[owner_id]
                and any(overlaps(path, owned) for owned in owner_write_paths[owner_id])
                for owner_id in closure_seed_ids
            )
        ]
        exact_shared_interfaces = {
            key: [value for value in values if str(value) in closure_interface_values]
            for key, values in peer_interfaces.items()
            if isinstance(values, list)
            and any(str(value) in closure_interface_values for value in values)
        }
        shared_interfaces = {}
        for key, values in peer_interfaces.items():
            if not isinstance(values, list):
                continue
            matched = [
                value for value in values
                if str(value) in closure_interface_values
                or (
                    key in CANONICAL_CONTRACT_INTERFACE_FIELDS
                    and isinstance(value, str)
                    and bool(extract_interface_contract_tokens(value) & closure_contract_tokens)
                )
            ]
            if matched:
                shared_interfaces[key] = matched
        narrowed_scoped_shared_interfaces: dict[str, list[Any]] = {}
        prior_scoped_shared_interfaces: dict[str, list[Any]] = {}
        scoped_historical_interfaces: dict[str, list[Any]] = {}
        for key, matched in shared_interfaces.items():
            if key == "consumes":
                producer_matched = [
                    value for value in matched
                    if any(
                        str(value) in owner_produces_values[owner_id]
                        or (
                            isinstance(value, str)
                            and bool(extract_interface_contract_tokens(value) & owner_produces_tokens[owner_id])
                        )
                        for owner_id in closure_seed_ids
                    )
                ]
                if producer_matched:
                    scoped_historical_interfaces[key] = producer_matched
                unserialized_consumes = [
                    value for value in matched
                    if any(
                        peer_id not in successors_by_owner[owner_id]
                        and (
                            str(value) in owner_produces_values[owner_id]
                            or (
                                isinstance(value, str)
                                and bool(extract_interface_contract_tokens(value) & owner_produces_tokens[owner_id])
                            )
                        )
                        for owner_id in closure_seed_ids
                    )
                ]
                if unserialized_consumes:
                    narrowed_scoped_shared_interfaces[key] = unserialized_consumes
                    prior_scoped_shared_interfaces[key] = unserialized_consumes
            elif key == "external_targets":
                prior_scoped_shared_interfaces[key] = matched
                scoped_historical_interfaces[key] = matched
                unserialized_external = [
                    value for value in matched
                    if any(
                        peer_id not in successors_by_owner[owner_id]
                        and str(value) in owner_interface_values[owner_id]
                        for owner_id in closure_seed_ids
                    )
                ]
                if unserialized_external:
                    narrowed_scoped_shared_interfaces[key] = unserialized_external
            else:
                narrowed_scoped_shared_interfaces[key] = matched
                prior_scoped_shared_interfaces[key] = matched
                scoped_historical_interfaces[key] = matched
        if scoped_shared_paths or narrowed_scoped_shared_interfaces:
            narrowed_scoped_shared_records.append({
                "id": peer_id, "write_paths": scoped_shared_paths,
                "interfaces": narrowed_scoped_shared_interfaces,
            })
        if scoped_shared_paths or prior_scoped_shared_interfaces:
            prior_scoped_shared_records.append({
                "id": peer_id, "write_paths": scoped_shared_paths,
                "interfaces": prior_scoped_shared_interfaces,
            })
        if connected_paths or scoped_historical_interfaces:
            scoped_historical_shared_records.append({
                "id": peer_id, "write_paths": connected_paths,
                "interfaces": scoped_historical_interfaces,
            })
        if shared_paths or shared_interfaces:
            shared_records.append({
                "id": peer_id, "write_paths": shared_paths,
                "interfaces": shared_interfaces,
            })
        if connected_paths or exact_shared_interfaces:
            exact_historical_shared_records.append({
                "id": peer_id, "write_paths": connected_paths,
                "interfaces": exact_shared_interfaces,
            })

    accepted_policy = family_policy(catalog, "accepted-task-result")
    narrowed_accepted_dependencies: list[dict[str, object]] = []
    prior_accepted_dependencies: list[dict[str, object]] = []
    for dependency_id in sorted(dependencies):
        records: list[dict[str, Any]] = []
        selected = [row for row in (accepted_results or []) if row.get("task_id") == dependency_id] if finalization else []
        if len(selected) > 1:
            raise SystemExit(f"Task authority has competing declared accepted dependency results: {dependency_id}")
        reference = selected[0] if selected else None
        for dependency_state in (("active", "archived") if finalization else ("active",)):
            if dependency_state == "archived" and records:
                break  # Retired history does not compete with current active authority.
            directory = canonical_artifact_path(accepted_policy, anchors, identity="accepted-probe",
                state=dependency_state, bindings={"plan": plan_id, "task": dependency_id}).parent
            for candidate in sorted(directory.glob("*.accepted-task-result.yaml")):
                if not candidate.is_file() or not candidate.name.endswith(
                    ".accepted-task-result.yaml"
                ):
                    continue
                candidate_data = read_yaml_mapping(candidate)
                candidate_id = str(candidate_data.get("id") or "")
                if not candidate_id:
                    continue
                if dependency_state == "archived" and reference is not None and candidate_id != reference.get("id"):
                    continue
                canonical = canonical_artifact_path(
                    accepted_policy, anchors, identity=candidate_id, state=dependency_state,
                    bindings={"plan": plan_id, "task": dependency_id},
                )
                if canonical.resolve() != candidate.resolve():
                    continue
                records.append(
                    read_artifact(
                        CURRENT_PLAN_CATALOG, "accepted-task-result", anchors,
                        identity=candidate_id, state=dependency_state,
                        bindings={"plan": plan_id, "task": dependency_id},
                    )
                )
        if len(records) > 1:
            raise SystemExit(
                f"Task authority requires at most one active accepted dependency result: {dependency_id}"
            )
        if reference is not None and (not records or records[0]["data"]["id"] != reference.get("id")
                                      or records[0]["digest"] != reference.get("sha256")):
            raise SystemExit(f"Task authority declared accepted dependency result does not match current selection: {dependency_id}")
        narrowed_identity = None
        prior_identity = None
        if records:
            record = records[0]
            narrowed_digest = record["digest"]
            prior_digest = record["digest"]
            if type(record["data"].get("schema_version")) is int and record["data"]["schema_version"] >= 3:
                narrowed_data = {
                    key: value for key, value in record["data"].items()
                    if key not in _ACCEPTED_RESULT_NARROWED_STRIPPED_FIELDS
                }
                narrowed_digest = hashlib.sha256(
                    serialize_artifact(accepted_policy, narrowed_data)
                ).hexdigest()
                prior_data = {
                    key: value for key, value in record["data"].items()
                    if key not in _ACCEPTED_RESULT_PRIOR_STRIPPED_FIELDS
                }
                prior_digest = hashlib.sha256(
                    serialize_artifact(accepted_policy, prior_data)
                ).hexdigest()
            narrowed_identity = {"id": record["data"]["id"], "sha256": narrowed_digest}
            prior_identity = {"id": record["data"]["id"], "sha256": prior_digest}
        narrowed_accepted_dependencies.append({
            "task_id": dependency_id,
            "accepted_result": narrowed_identity,
        })
        prior_accepted_dependencies.append({
            "task_id": dependency_id,
            "accepted_result": prior_identity,
        })

    closure_task_ids = closure_seed_ids
    phase_ids = {
        str(tasks[current_id].get("phase_id") or "")
        for current_id in closure_task_ids
    }
    source_ids = {
        str(source_id)
        for current_id in closure_task_ids
        for source_id in tasks[current_id].get("source_ids", [])
    }
    for current_id in closure_task_ids:
        task_sv = tasks[current_id].get("schema_version")
        if type(task_sv) is int and task_sv >= 4:
            source_ids.update(_source_ids_in(tasks[current_id].get("truth_basis", {}).get("decision_authority")))
    root_value = tree["root"]
    source_ids.update(_global_source_ids(root_value.get("authority")))
    source_ids.update(_global_source_ids(root_value.get("strategy")))
    task_validation_ids = set().union(
        *(_validation_ids(tasks[current_id]) for current_id in closure_task_ids)
    )
    phase_closure_validation_ids: set[str] = set()
    for pid in phase_ids:
        raw_val = tree["phases"][pid].get("validation")
        if not isinstance(raw_val, list):
            continue
        for item in raw_val:
            if not isinstance(item, Mapping) or not item.get("id"):
                continue
            allocated_tasks = set(map(str, item.get("task_ids", [])))
            allocated_phases = set(map(str, item.get("phase_ids", [])))
            if allocated_tasks:
                if allocated_tasks.intersection(closure_task_ids):
                    phase_closure_validation_ids.add(str(item["id"]))
            elif allocated_phases and allocated_phases.intersection(phase_ids):
                phase_closure_validation_ids.add(str(item["id"]))
    closure_validation_ids = task_validation_ids | phase_closure_validation_ids
    allocated_sources, allocated_validations = _applicable_root_allocations(
        root_value, task_ids=closure_task_ids, phase_ids=phase_ids
    )
    source_ids.update(allocated_sources)
    prior_validation_ids = task_validation_ids | allocated_validations
    from flow_specs import source_records
    specification_sources = source_records(specification_record["data"], str(specification_record.get("body") or ""))
    missing_sources = sorted(source_ids.difference(specification_sources))
    if missing_sources:
        raise SystemExit(
            "Task authority source IDs are not defined by the canonical specification: "
            + ", ".join(missing_sources)
        )

    spec_member: dict[str, object] = {
        "family": "specification",
        "id": specification_id,
        "sources": [
            {"source_id": source_id, "semantic": specification_sources[source_id]}
            for source_id in sorted(source_ids)
        ],
    }
    dependency_phase_ids = phase_ids - {phase_id}

    def _build_members(*, narrowed: bool) -> list[dict[str, object]]:
        effective_validations = closure_validation_ids if narrowed else prior_validation_ids
        built: list[dict[str, object]] = [
            spec_member,
            {
                "family": "root-plan",
                "id": plan_id,
                "value": _root_authority_projection(
                    root_value,
                    source_ids=source_ids,
                    task_ids=closure_task_ids,
                    phase_ids=phase_ids,
                    validation_ids=effective_validations,
                    narrowed=narrowed,
                ),
            },
            {
                "family": "phase",
                "id": phase_id,
                "value": _phase_authority_projection(
                    tree["phases"][phase_id],
                    source_ids=source_ids,
                    task_ids=closure_task_ids,
                    validation_ids=effective_validations,
                    phase_ids=phase_ids,
                    narrowed=narrowed,
                ),
            },
        ]
        built.extend(
            {
                "family": "dependency-phase",
                "id": dependency_phase_id,
                "value": _phase_authority_projection(
                    tree["phases"][dependency_phase_id],
                    source_ids=source_ids,
                    task_ids=closure_task_ids,
                    validation_ids=effective_validations,
                    phase_ids=phase_ids,
                    narrowed=narrowed,
                ),
            }
            for dependency_phase_id in sorted(dependency_phase_ids)
        )
        built.extend(
            {
                "family": "dependency-task",
                "id": dependency_id,
                "value": _task_authority_value(tasks[dependency_id], narrowed=narrowed),
            }
            for dependency_id in sorted(dependencies)
        )
        built.append({
            "family": "task",
            "id": task_id,
            "value": _task_authority_value(task, narrowed=narrowed),
        })
        return built

    narrowed_members = _build_members(narrowed=True)
    prior_members = _build_members(narrowed=False)

    from outlines import specification_association
    outline_association = specification_association(anchors["workspace_root"], specification_id)
    narrowed_carrier_authority = _carrier_task_authority(
        anchors["workspace_root"],
        specification_id,
        specification_record["data"],
        task,
        source_ids,
        closure_contract_tokens,
        narrowed=True,
        association=outline_association,
        association_loaded=True,
    )
    prior_carrier_authority = _carrier_task_authority(
        anchors["workspace_root"],
        specification_id,
        specification_record["data"],
        task,
        source_ids,
        closure_contract_tokens,
        narrowed=False,
        association=outline_association,
        association_loaded=True,
    )

    def _encode_authority(
        member_list: list[dict[str, object]],
        dep_list: list[dict[str, object]],
        records: list[dict[str, object]],
        *,
        carrier: dict[str, Any] | None = None,
        scope_mode: str | None = None,
    ) -> dict[str, str]:
        payload: dict[str, object] = {
            "projection_schema": CANONICAL_TASK_AUTHORITY_PROJECTION_SCHEMA,
            "members": member_list,
            "accepted_dependencies": dep_list,
            "shared_authority_records": records,
        }
        if carrier is not None:
            payload["carrier_authority"] = carrier
        if scope_mode is not None:
            payload["shared_authority_scope"] = scope_mode
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return {"id": task_id, "sha256": hashlib.sha256(encoded).hexdigest()}

    generations = (
        (
            narrowed_members,
            narrowed_accepted_dependencies,
            narrowed_carrier_authority,
            "narrowed-owner-scoped",
            (narrowed_scoped_shared_records, scoped_historical_shared_records),
        ),
        (
            prior_members,
            prior_accepted_dependencies,
            prior_carrier_authority,
            "owner-scoped",
            (prior_scoped_shared_records,),
        ),
        (
            prior_members,
            prior_accepted_dependencies,
            prior_carrier_authority,
            None,
            (shared_records,),
        ),
        (
            prior_members,
            prior_accepted_dependencies,
            None,
            None,
            (exact_historical_shared_records,),
        ),
    )
    identities: list[dict[str, str]] = []
    for member_list, dep_list, carrier, scope_mode, record_variants in generations:
        for candidate_records in record_variants:
            candidate_id = _encode_authority(
                member_list,
                dep_list,
                candidate_records,
                carrier=carrier,
                scope_mode=scope_mode,
            )
            if candidate_id not in identities:
                identities.append(candidate_id)
    return tuple(identities)


def canonical_task_authority_identity(root: Path, plan_id: str, task_id: str, *,
    state: str | None = None, finalization: bool = False) -> dict[str, str]:
    return _task_authority_identities(root, plan_id, task_id, state=state, finalization=finalization)[0]


def task_authority_identity_is_current(root: Path, plan_id: str, task_id: str, recorded: object, *,
    state: str | None = None, finalization: bool = False,
    accepted_results: list[dict[str, Any]] | None = None,
    plan_tree: Mapping[str, Any] | None = None,
    specification_record: Mapping[str, Any] | None = None) -> bool:
    # A retained hash must match an exact projection of current governing input.
    # No historical payload is rewritten or guessed from prior task revisions.
    return recorded in _task_authority_identities(root, plan_id, task_id, state=state,
        finalization=finalization, accepted_results=accepted_results,
        plan_tree=plan_tree, specification_record=specification_record)


def canonical_task_data(root: Path, plan_id: str, task_id: str) -> dict[str, Any]:
    tree = load_canonical_plan_tree(root, plan_id)
    try:
        return dict(tree["tasks"][task_id])
    except KeyError as error:
        raise SystemExit(
            f"Canonical plan {plan_id} does not contain task {task_id}"
        ) from error


def source_obligation_records(
    data: Mapping[str, object], *, label: str = "Task"
) -> dict[str, str]:
    """Validate the mechanical binding between task source IDs and supplied semantics."""

    raw_source_ids = data.get("source_ids")
    if not isinstance(raw_source_ids, list):
        raise SystemExit(f"{label} requires source_ids")
    source_ids = [str(value) for value in raw_source_ids]
    obligations = data.get("source_obligations")
    if not isinstance(obligations, list):
        raise SystemExit(f"{label} requires source_obligations")
    records: dict[str, str] = {}
    for item in obligations:
        if not isinstance(item, dict):
            raise SystemExit(f"{label} source_obligations entries must be mappings")
        source_id = str(item.get("source_id") or "")
        semantic = item.get("semantic")
        if source_id in records:
            raise SystemExit(f"{label} source_obligations duplicate source_id: {source_id}")
        if not isinstance(semantic, str) or not semantic.strip():
            raise SystemExit(f"{label} source_obligations require non-empty semantic values")
        records[source_id] = semantic.strip()
    if set(records) != set(source_ids) or len(records) != len(source_ids):
        raise SystemExit(f"{label} source_obligations must exactly bind source_ids")
    return records
