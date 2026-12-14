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
CANONICAL_TASK_AUTHORITY_PROJECTION_SCHEMA = "canonical-task-authority-v1"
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


def _allocation_projection(
    item: object, *, source_ids: set[str], task_ids: set[str],
    phase_ids: set[str], validation_ids: set[str],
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
    return result


def _root_authority_projection(
    root: Mapping[str, object], *, source_ids: set[str], task_ids: set[str],
    phase_ids: set[str], validation_ids: set[str],
) -> dict[str, object]:
    """Return global policy plus only the root allocations applicable to a task closure."""

    value = canonical_yaml_plan_value(root)
    projected = {
        key: value[key]
        for key in (
            "artifact_type", "schema_version", "id", "goal", "purpose", "component",
            "version", "source_spec_id", "semantic_loop",
            "execution_workspace", "completion_criteria",
        )
        if key in value
    }
    for key in ("authority", "strategy"):
        if key in value:
            projected[key] = _root_policy_projection(
                value[key], source_ids=source_ids, task_ids=task_ids
            )
    allocation_scope = dict(source_ids=source_ids, task_ids=task_ids,
                            phase_ids=phase_ids, validation_ids=validation_ids)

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
        projected["phase_index"] = [
            item for item in phase_index
            if isinstance(item, Mapping) and str(item.get("id") or "") in phase_ids
        ]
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
) -> dict[str, object]:
    """Return phase-wide policy and the task-local membership/allocation slice."""

    value = canonical_yaml_plan_value(phase)
    projected = {
        key: value[key]
        for key in (
            "artifact_type", "schema_version", "id", "plan_id", "order", "depends_on",
            "barriers", "completion_criteria", "allocated_rules", "allocated_skills",
        )
        if key in value
    }
    raw_sources = value.get("source_ids")
    if isinstance(raw_sources, list):
        projected["source_ids"] = [
            item for item in raw_sources if str(item) in source_ids
        ]
    task_index = value.get("task_index")
    if isinstance(task_index, list):
        projected["task_index"] = [
            item for item in task_index
            if isinstance(item, Mapping) and str(item.get("id") or "") in task_ids
        ]
    validation = value.get("validation")
    if isinstance(validation, list):
        projected["validation"] = [
            selected for item in validation
            if (selected := _allocation_projection(
                item, source_ids=source_ids, task_ids=task_ids,
                phase_ids={str(value.get("id") or "")}, validation_ids=validation_ids,
            )) is not None
        ]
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


def canonical_plan_tree_identity(
    root: Path,
    plan_id: str,
    *,
    state: str | None = None,
    finalization: bool = False,
) -> dict[str, str]:
    """Digest schema-valid canonical content, independent of filenames and indexes."""

    tree = load_canonical_plan_tree(root, plan_id, state=state, finalization=finalization)
    specification_id = str(tree["root"].get("source_spec_id") or "")
    specification = _canonical_specification_record(root, specification_id)
    members: list[dict[str, object]] = [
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
        }
    ]
    members.extend(
        {
            "family": "phase",
            "id": phase_id,
            "value": canonical_yaml_plan_value(data),
        }
        for phase_id, data in sorted(tree["phases"].items())
    )
    members.extend(
        {
            "family": "task",
            "id": task_id,
            "value": canonical_yaml_plan_value(data),
        }
        for task_id, data in sorted(tree["tasks"].items())
    )
    payload = {
        "projection_schema": CANONICAL_YAML_PLAN_PROJECTION_SCHEMA,
        "members": members,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return {"id": plan_id, "sha256": hashlib.sha256(encoded).hexdigest()}


def _carrier_task_authority(
    root: Path,
    specification_id: str,
    spec_data: Mapping[str, Any],
    task: Mapping[str, Any],
    source_ids: set[str],
    closure_contract_tokens: set[str],
) -> dict[str, Any]:
    """Project task-bound outline contracts/rules, slice decisions, and flow contract ports."""
    from flow_specs import is_flow_spec, slice_settled_decisions
    from outlines import project_stage_outline, specification_association

    outline_authority: dict[str, Any] | None = None
    association = specification_association(root, specification_id)
    if association is not None:
        stage_proj = project_stage_outline(association["outline"], association["stage"])
        outline_contracts_by_id = {
            str(contract["id"]): contract
            for contract in association["outline"].get("contracts", [])
            if isinstance(contract, Mapping) and isinstance(contract.get("id"), str)
        }
        bound_contract_ids = {str(contract["id"]) for contract in stage_proj["contracts"]}
        bound_contract_ids.update(
            token for token in closure_contract_tokens if token in outline_contracts_by_id
        )
        bound_contracts = []
        for cid in sorted(bound_contract_ids):
            contract = outline_contracts_by_id[cid]
            bound_contracts.append({
                "id": cid,
                "kind": str(contract.get("kind") or ""),
                "owner_stage_id": str(contract.get("owner_stage_id") or ""),
                "consumer_stage_ids": sorted(
                    str(stage_id) for stage_id in contract.get("consumer_stage_ids", [])
                    if isinstance(stage_id, str)
                ),
                "producer_module_id": contract.get("producer_module_id"),
                "consumer_module_ids": sorted(
                    str(mod_id) for mod_id in contract.get("consumer_module_ids", [])
                    if isinstance(mod_id, str)
                ),
                "statement": str(contract.get("statement") or ""),
                "source_ids": sorted(
                    str(sid) for sid in contract.get("source_ids", [])
                    if isinstance(sid, str)
                ),
            })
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
    settled_decisions = [
        {
            **decision,
            **({"obligation_ids": sorted(decision["obligation_ids"])} if "obligation_ids" in decision else {}),
        }
        for decision in slice_settled_decisions(spec_data, task_node_ids, source_ids)
    ]

    flow_contract_ports: list[dict[str, Any]] = []
    if is_flow_spec(spec_data):
        impl_nodes = {
            str(node["id"]): node
            for node in spec_data.get("implementation_flow", {}).get("nodes", [])
            if isinstance(node, Mapping) and isinstance(node.get("id"), str)
        }
        for nid in sorted({node_id for node_id in task_node_ids if node_id in impl_nodes}):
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
            outputs = [
                {
                    "id": str(out.get("id") or ""),
                    "description": str(out.get("description") or ""),
                    "obligation_ids": sorted(
                        str(oid) for oid in out.get("obligation_ids", [])
                        if isinstance(oid, str)
                    ),
                }
                for out in node.get("outputs", [])
                if isinstance(out, Mapping)
            ]
            outputs.sort(key=lambda item: item["id"])
            flow_contract_ports.append({
                "node_id": nid,
                "inputs_from": inputs_from,
                "outputs": outputs,
            })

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
    for current_id in closure_seed_ids:
        current_interfaces = tasks[current_id].get("interfaces")
        closure_contract_tokens.update(interface_contract_tokens(current_interfaces))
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
    scoped_shared_records: list[dict[str, object]] = []
    scoped_historical_shared_records: list[dict[str, object]] = []
    shared_records: list[dict[str, object]] = []
    historical_shared_records: list[dict[str, object]] = []
    exact_shared_records: list[dict[str, object]] = []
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
        scoped_shared_interfaces: dict[str, list[Any]] = {}
        scoped_historical_interfaces: dict[str, list[Any]] = {}
        for key, matched in shared_interfaces.items():
            if key != "consumes":
                scoped_shared_interfaces[key] = matched
                scoped_historical_interfaces[key] = matched
                continue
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
                scoped_shared_interfaces[key] = unserialized_consumes
        if scoped_shared_paths or scoped_shared_interfaces:
            scoped_shared_records.append({"id": peer_id, "write_paths": scoped_shared_paths,
                                          "interfaces": scoped_shared_interfaces})
        if connected_paths or scoped_historical_interfaces:
            scoped_historical_shared_records.append({"id": peer_id, "write_paths": connected_paths,
                                                     "interfaces": scoped_historical_interfaces})
        if connected_paths or shared_interfaces:
            historical_shared_records.append({"id": peer_id, "write_paths": connected_paths,
                                              "interfaces": shared_interfaces})
        if shared_paths or shared_interfaces:
            shared_records.append({"id": peer_id, "write_paths": shared_paths,
                                   "interfaces": shared_interfaces})
        if connected_paths or exact_shared_interfaces:
            exact_historical_shared_records.append({"id": peer_id, "write_paths": connected_paths,
                                                    "interfaces": exact_shared_interfaces})
        if shared_paths or exact_shared_interfaces:
            exact_shared_records.append({"id": peer_id, "write_paths": shared_paths,
                                         "interfaces": exact_shared_interfaces})

    accepted_policy = family_policy(catalog, "accepted-task-result")
    accepted_dependencies: list[dict[str, object]] = []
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
        accepted_identity = None
        if records:
            record = records[0]
            dependency_digest = record["digest"]
            if type(record["data"].get("schema_version")) is int and record["data"]["schema_version"] >= 3:
                observation_free = {
                    key: value for key, value in record["data"].items()
                    if key not in {"started_at", "accepted_at"}
                }
                dependency_digest = hashlib.sha256(
                    serialize_artifact(accepted_policy, observation_free)
                ).hexdigest()
            accepted_identity = {"id": record["data"]["id"], "sha256": dependency_digest}
        accepted_dependencies.append(
            {
                "task_id": dependency_id,
                "accepted_result": accepted_identity,
            }
        )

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
    validation_ids = set().union(
        *(_validation_ids(tasks[current_id]) for current_id in closure_task_ids)
    )
    allocated_sources, allocated_validations = _applicable_root_allocations(
        root_value, task_ids=closure_task_ids, phase_ids=phase_ids
    )
    source_ids.update(allocated_sources)
    validation_ids.update(allocated_validations)
    from flow_specs import source_records
    specification_sources = source_records(specification_record["data"], str(specification_record.get("body") or ""))
    missing_sources = sorted(source_ids.difference(specification_sources))
    if missing_sources:
        raise SystemExit(
            "Task authority source IDs are not defined by the canonical specification: "
            + ", ".join(missing_sources)
        )

    members: list[dict[str, object]] = [
        {
            "family": "specification",
            "id": specification_id,
            "sources": [
                {"source_id": source_id, "semantic": specification_sources[source_id]}
                for source_id in sorted(source_ids)
            ],
        },
        {
            "family": "root-plan",
            "id": plan_id,
            "value": _root_authority_projection(
                root_value,
                source_ids=source_ids,
                task_ids=closure_task_ids,
                phase_ids=phase_ids,
                validation_ids=validation_ids,
            ),
        },
        {
            "family": "phase",
            "id": phase_id,
            "value": _phase_authority_projection(
                tree["phases"][phase_id],
                source_ids=source_ids,
                task_ids=closure_task_ids,
                validation_ids=validation_ids,
            ),
        },
    ]
    dependency_phase_ids = phase_ids - {phase_id}
    members.extend(
        {
            "family": "dependency-phase",
            "id": dependency_phase_id,
            "value": _phase_authority_projection(
                tree["phases"][dependency_phase_id],
                source_ids=source_ids,
                task_ids=closure_task_ids,
                validation_ids=validation_ids,
            ),
        }
        for dependency_phase_id in sorted(dependency_phase_ids)
    )
    members.extend(
        {
            "family": "dependency-task",
            "id": dependency_id,
            "value": canonical_yaml_plan_value(tasks[dependency_id]),
        }
        for dependency_id in sorted(dependencies)
    )
    members.append(
        {
            "family": "task",
            "id": task_id,
            "value": canonical_yaml_plan_value(task),
        }
    )
    carrier_authority = _carrier_task_authority(
        anchors["workspace_root"],
        specification_id,
        specification_record["data"],
        task,
        source_ids,
        closure_contract_tokens,
    )

    def _encode_authority(
        records: list[dict[str, object]],
        *,
        include_carrier: bool = False,
        scope_mode: str | None = None,
    ) -> dict[str, str]:
        payload: dict[str, object] = {
            "projection_schema": CANONICAL_TASK_AUTHORITY_PROJECTION_SCHEMA,
            "members": members,
            "accepted_dependencies": accepted_dependencies,
            "shared_authority_records": records,
        }
        if include_carrier:
            payload["carrier_authority"] = carrier_authority
        if scope_mode is not None:
            payload["shared_authority_scope"] = scope_mode
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return {"id": task_id, "sha256": hashlib.sha256(encoded).hexdigest()}

    identities: list[dict[str, str]] = []
    for candidate_records in (scoped_shared_records, scoped_historical_shared_records):
        candidate_id = _encode_authority(
            candidate_records, include_carrier=True, scope_mode="owner-scoped",
        )
        if candidate_id not in identities:
            identities.append(candidate_id)
    for include_carrier in (True, False):
        for candidate_records in (
            shared_records,
            historical_shared_records,
            exact_shared_records,
            exact_historical_shared_records,
        ):
            candidate_id = _encode_authority(candidate_records, include_carrier=include_carrier)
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
