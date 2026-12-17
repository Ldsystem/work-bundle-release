#!/usr/bin/env python3
"""Read-only plan admission, DAG/scope/contract checks, and barrier validation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from artifact_store import (
    CURRENT_CATALOG_PATH,
    ArtifactError,
    _load_catalog_readonly,
    _scan_candidates,
    canonical_artifact_path,
    family_policy,
    raise_safe_exit,
    read_artifact,
    read_yaml_mapping,
)
from execution_context import (
    _assert_static_task_fields,
    _catalog_repository_ids,
    _check_task_source_local_execution_artifacts,
    _portable_workspace_members,
    _validate_task_processes,
    compile_task_authority,
)
from review_identity import (
    extract_interface_contract_tokens,
    interface_contract_tokens,
)
from task_ownership import (
    OwnershipBlocker,
    canonical_relative_path,
)


def _plans():
    import plans

    return plans


def _portable_v4_member_prefixes(root: Path) -> list[str]:
    """Return declared portable member prefixes from .work-bundle/project.yaml only."""
    members = _portable_workspace_members(root)
    prefixes: list[str] = []
    for member in members:
        for token in (member.get("member_name"), member.get("id")):
            cleaned = str(token or "").strip().strip("/")
            if cleaned and cleaned != "." and cleaned not in prefixes:
                prefixes.append(cleaned)
    return prefixes


def _check_portable_target_file_prefixes(
    root: Path,
    task: Mapping[str, object],
    *,
    prefixes: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Validate task write paths against portable .work-bundle/project.yaml member prefixes."""
    allowed = list(_portable_v4_member_prefixes(root) if prefixes is None else prefixes)
    if not allowed:
        return []
    files = task.get("files")
    raw_paths = files.get("write") if isinstance(files, Mapping) else None
    if not isinstance(raw_paths, list):
        raw_paths = task.get("target_files")
    if not isinstance(raw_paths, list):
        return []
    task_id = str(task.get("id") or "")
    errors: list[dict[str, Any]] = []
    for raw in raw_paths:
        raw_text = str(raw).strip()
        try:
            canonical = canonical_relative_path(raw_text, allow_tree_pattern=True)
        except OwnershipBlocker as error:
            errors.append({
                "code": "task.target-path-unsafe",
                "task_id": task_id,
                "path": raw_text,
                "message": f"Task {task_id} target_files path is unsafe: {raw_text} ({error.reason})",
            })
            continue
        base = canonical.removesuffix("/**")
        if base.startswith(".work-bundle/"):
            continue
        if base == ".work-bundle" or base in allowed:
            errors.append({
                "code": "task.target-prefix-invalid",
                "task_id": task_id,
                "path": raw_text,
                "declared_prefixes": allowed,
                "message": (
                    f"Task {task_id} target_files path names a workspace/member root instead of a member-scoped path: "
                    f"{raw_text}"
                ),
            })
            continue
        if not any(base.startswith(prefix + "/") for prefix in allowed):
            errors.append({
                "code": "task.target-prefix-invalid",
                "task_id": task_id,
                "path": raw_text,
                "declared_prefixes": allowed,
                "message": (
                    f"Task {task_id} target_files path must start with a declared member prefix from "
                    f".work-bundle/project.yaml ({', '.join(allowed)}): {raw_text}"
                ),
            })
    return errors


def _interface_field_tokens(
    interfaces: Mapping[str, object] | None, field: str,
) -> list[tuple[str, str, bool]]:
    """Extract (token, raw_text, prose_embedded) tuples from interfaces.{consumes,produces}."""
    if not isinstance(interfaces, Mapping):
        return []
    raw_values = interfaces.get(field)
    if not isinstance(raw_values, list):
        return []
    extracted: list[tuple[str, str, bool]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_values:
        candidates: list[str] = []
        if isinstance(item, str):
            candidates.append(item)
        elif isinstance(item, Mapping):
            val = item.get("id")
            if isinstance(val, str) and val.strip():
                candidates.append(val)
        for text in candidates:
            for token in sorted(extract_interface_contract_tokens(text)):
                pair = (token, text)
                if pair in seen:
                    continue
                seen.add(pair)
                prose_embedded = text.strip() != token
                extracted.append((token, text, prose_embedded))
    return extracted


def _implementation_flow_composition_edges(
    spec_data: Mapping[str, Any] | None,
    tasks: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve primary cross-task implementation_flow inputs[].from edges and bounded observations."""
    from flow_specs import is_flow_spec

    if not isinstance(spec_data, Mapping) or not is_flow_spec(spec_data):
        return [], []
    impl_nodes = {
        str(node["id"]): node
        for node in spec_data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    if not impl_nodes:
        return [], []

    owners_by_node: dict[str, list[str]] = {}
    task_produced_tokens: dict[str, set[str]] = {}
    for task_id in sorted(tasks):
        task = tasks[task_id]
        raw_nodes = task.get("source_node_ids")
        if isinstance(raw_nodes, list):
            for nid in raw_nodes:
                if isinstance(nid, str) and nid in impl_nodes:
                    bucket = owners_by_node.setdefault(nid, [])
                    if task_id not in bucket:
                        bucket.append(task_id)
        task_produced_tokens[task_id] = {
            token for token, _, _ in _interface_field_tokens(
                task.get("interfaces") if isinstance(task.get("interfaces"), Mapping) else None,
                "produces",
            )
        }

    resolved_edges: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str, str]] = set()
    seen_obs: set[tuple[str, str, str, str]] = set()

    for consumer_id in sorted(tasks):
        consumer = tasks[consumer_id]
        raw_nodes = consumer.get("source_node_ids")
        if not isinstance(raw_nodes, list):
            continue
        consumer_node_set = {str(nid) for nid in raw_nodes if isinstance(nid, str)}
        for nid in raw_nodes:
            if not isinstance(nid, str) or nid not in impl_nodes:
                continue
            node = impl_nodes[nid]
            for inp in node.get("inputs", []):
                if not isinstance(inp, Mapping):
                    continue
                src = inp.get("from")
                if not isinstance(src, Mapping):
                    continue
                prod_node_id = src.get("node_id")
                prod_output_id = src.get("output_id")
                if not isinstance(prod_node_id, str) or not isinstance(prod_output_id, str):
                    continue
                # Exclude descriptive business_flow producers and same-task self-edges.
                if prod_node_id not in impl_nodes or prod_node_id in consumer_node_set:
                    continue
                edge_token = f"{prod_node_id}:{prod_output_id}"
                candidate_owners = [
                    tid for tid in owners_by_node.get(prod_node_id, []) if tid != consumer_id
                ]
                if not candidate_owners:
                    obs_key = ("uncovered", consumer_id, prod_node_id, prod_output_id)
                    if obs_key not in seen_obs:
                        seen_obs.add(obs_key)
                        observations.append({
                            "code": "flow.uncovered-producer",
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "message": (
                                f"Task {consumer_id} ({nid}) consumes implementation_flow output {edge_token}, "
                                f"but no plan task owns {prod_node_id} in source_node_ids."
                            ),
                        })
                    continue
                if len(candidate_owners) == 1:
                    producer_id = candidate_owners[0]
                    edge_key = (producer_id, consumer_id, prod_node_id, prod_output_id)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        resolved_edges.append({
                            "producer_task_id": producer_id,
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "resolution": "unique-node-owner",
                        })
                    continue
                explicit_producers = [
                    tid for tid in candidate_owners if edge_token in task_produced_tokens.get(tid, set())
                ]
                if len(explicit_producers) == 1:
                    producer_id = explicit_producers[0]
                    edge_key = (producer_id, consumer_id, prod_node_id, prod_output_id)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        resolved_edges.append({
                            "producer_task_id": producer_id,
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "resolution": "unique-split-producer",
                        })
                else:
                    obs_key = ("ambiguous", consumer_id, prod_node_id, prod_output_id)
                    if obs_key not in seen_obs:
                        seen_obs.add(obs_key)
                        observations.append({
                            "code": "flow.ambiguous-split-producer",
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "candidate_owner_task_ids": candidate_owners,
                            "explicit_producer_task_ids": explicit_producers,
                            "message": (
                                f"Task {consumer_id} ({nid}) consumes {edge_token}, but multiple tasks split "
                                f"{prod_node_id} ({', '.join(candidate_owners)}) without a unique interfaces.produces owner."
                            ),
                        })
    return resolved_edges, observations


def _mechanically_affected_tasks(
    args: argparse.Namespace, candidate: dict[str, object]
) -> list[str]:
    """Report candidates for controller semantic impact assessment without qualifying scope."""
    plans_mod = _plans()
    plan_id = str(candidate["plan_id"])
    tasks = plans_mod._current_plan_tasks(args, plan_id)
    candidate_id = str(candidate["id"])
    tasks[candidate_id] = candidate
    affected = {candidate_id}

    # Primary implementation_flow inputs[].from composition edges (DEC-009 / DEC-014)
    flow_edges: list[dict[str, Any]] = []
    try:
        plan = plans_mod._active_root_plan(args, plan_id)
        spec_record = read_artifact(
            plans_mod.CATALOG_PATH,
            "specification",
            plans_mod._plan_anchors(args),
            identity=str(plan["source_spec_id"]),
            state="active",
        )
        flow_edges, _ = _implementation_flow_composition_edges(spec_record["data"], tasks)
    except (ArtifactError, FileNotFoundError, KeyError, SystemExit):
        flow_edges = []

    flow_upstream: dict[str, set[str]] = {}
    flow_downstream: dict[str, set[str]] = {}
    for edge in flow_edges:
        prod_id = str(edge["producer_task_id"])
        cons_id = str(edge["consumer_task_id"])
        flow_upstream.setdefault(cons_id, set()).add(prod_id)
        flow_downstream.setdefault(prod_id, set()).add(cons_id)

    dependency_frontier = list(map(str, candidate.get("depends_on", [])))
    dependency_frontier.extend(sorted(flow_upstream.get(candidate_id, set())))
    while dependency_frontier:
        dependency_id = dependency_frontier.pop()
        if dependency_id in affected or dependency_id not in tasks:
            continue
        affected.add(dependency_id)
        dependency_frontier.extend(map(str, tasks[dependency_id].get("depends_on", [])))
        dependency_frontier.extend(sorted(flow_upstream.get(dependency_id, set())))
    changed = True
    while changed:
        changed = False
        for task_id, task in tasks.items():
            if task_id in affected:
                continue
            dependencies = set(map(str, task.get("depends_on", []))) | flow_upstream.get(task_id, set())
            if dependencies.intersection(affected):
                affected.add(task_id)
                changed = True
    candidate_interfaces = candidate.get("interfaces") if isinstance(candidate.get("interfaces"), dict) else {}
    candidate_sources = set(map(str, candidate.get("source_ids", [])))
    tokens = {
        str(value)
        for values in candidate_interfaces.values()
        if isinstance(values, list)
        for value in values
    }
    contract_tokens = interface_contract_tokens(candidate_interfaces)
    for task_id, task in tasks.items():
        interfaces = task.get("interfaces") if isinstance(task.get("interfaces"), dict) else {}
        peer_tokens = {
            str(value)
            for values in interfaces.values()
            if isinstance(values, list)
            for value in values
        }
        peer_contracts = interface_contract_tokens(interfaces)
        peer_sources = set(map(str, task.get("source_ids", [])))
        if (
            tokens.intersection(peer_tokens)
            or contract_tokens.intersection(peer_contracts)
            or candidate_sources.intersection(peer_sources)
        ):
            affected.add(task_id)
    return sorted(affected)


# Canonical phase-v4 ($defs/barrier) keys.
_CANONICAL_BARRIER_TASK_LIST_KEYS = frozenset({"participants", "releases_tasks"})
_CANONICAL_BARRIER_TASK_SINGLE_KEYS = frozenset({"convergence_owner"})
_CANONICAL_BARRIER_PHASE_LIST_KEYS = frozenset({"after_phases"})
_CANONICAL_BARRIER_METADATA_KEYS = frozenset({"id", "common_contract", "condition", "summary"})
_CANONICAL_BARRIER_KEYS = (
    _CANONICAL_BARRIER_TASK_LIST_KEYS
    | _CANONICAL_BARRIER_TASK_SINGLE_KEYS
    | _CANONICAL_BARRIER_PHASE_LIST_KEYS
    | _CANONICAL_BARRIER_METADATA_KEYS
)

# Legacy phase-v3 (schema_version < 3) untyped barrier key synonyms retained read-only.
_BARRIER_TASK_LIST_KEYS = frozenset({
    "participants", "barrier_participants", "task_ids", "tasks",
    "depends_on", "after_tasks", "requires_tasks", "blocked_tasks", "releases_tasks",
})
_BARRIER_TASK_SINGLE_KEYS = frozenset({"convergence_owner", "owner_task_id", "task_id"})
_BARRIER_PHASE_LIST_KEYS = frozenset({"phase_ids", "after_phases", "requires_phases", "blocks_phases"})
_BARRIER_PHASE_SINGLE_KEYS = frozenset({"phase_id", "target_phase_id"})
_BARRIER_METADATA_KEYS = frozenset({
    "id", "name", "kind", "type", "condition", "description", "summary", "reason",
    "common_contract", "contract", "contract_id", "contract_ids", "validation_ids", "notes",
})
_BARRIER_RECOGNIZED_KEYS = (
    _BARRIER_TASK_LIST_KEYS
    | _BARRIER_TASK_SINGLE_KEYS
    | _BARRIER_PHASE_LIST_KEYS
    | _BARRIER_PHASE_SINGLE_KEYS
    | _BARRIER_METADATA_KEYS
)
_BARRIER_REF_KEYS = (
    _BARRIER_TASK_LIST_KEYS
    | _BARRIER_TASK_SINGLE_KEYS
    | _BARRIER_PHASE_LIST_KEYS
    | _BARRIER_PHASE_SINGLE_KEYS
)
_DEP_GRAPH_RECOGNIZED_KEYS = frozenset({
    "nodes", "edges", "parallel_groups", "waves", "phases", "phase_edges",
    "tasks", "task_edges", "adjacency", "summary", "description", "notes", "mode", "kind",
})


def _is_typed_phase_barriers(phase: Mapping[str, object]) -> bool:
    sv = phase.get("schema_version")
    return type(sv) is int and sv >= 3


def _validate_barriers_and_dependency_graph(
    plan: Mapping[str, object],
    phases: Mapping[str, Mapping[str, object]],
    tasks: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate typed phase-v4 barriers, legacy untyped phase-v3 barriers, and dependency_graph refs."""
    errors: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    all_task_ids = set(tasks)
    all_phase_ids = set(phases)

    def _check_ref_id(
        ref_id: str,
        *,
        expected_kind: str,
        code_prefix: str,
        context: dict[str, Any],
    ) -> None:
        if expected_kind == "task":
            if ref_id not in all_task_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-task-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling task reference {ref_id} in {code_prefix}",
                })
        elif expected_kind == "phase":
            if ref_id not in all_phase_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-phase-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling phase reference {ref_id} in {code_prefix}",
                })
        else:
            if ref_id.startswith("phase-"):
                if ref_id not in all_phase_ids:
                    errors.append({
                        **context,
                        "code": f"{code_prefix}.dangling-phase-ref",
                        "missing_id": ref_id,
                        "message": f"Dangling phase reference {ref_id} in {code_prefix}",
                    })
            elif ref_id not in all_task_ids and ref_id not in all_phase_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-task-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling task/phase reference {ref_id} in {code_prefix}",
                })

    # 1. phase.barriers
    for phase_id in sorted(phases):
        phase = phases[phase_id]
        raw_barriers = phase.get("barriers")
        if not isinstance(raw_barriers, list):
            continue
        typed_barriers = _is_typed_phase_barriers(phase)
        task_list_keys = _CANONICAL_BARRIER_TASK_LIST_KEYS if typed_barriers else _BARRIER_TASK_LIST_KEYS
        task_single_keys = _CANONICAL_BARRIER_TASK_SINGLE_KEYS if typed_barriers else _BARRIER_TASK_SINGLE_KEYS
        phase_list_keys = _CANONICAL_BARRIER_PHASE_LIST_KEYS if typed_barriers else _BARRIER_PHASE_LIST_KEYS
        phase_single_keys = frozenset() if typed_barriers else _BARRIER_PHASE_SINGLE_KEYS
        recognized_keys = _CANONICAL_BARRIER_KEYS if typed_barriers else _BARRIER_RECOGNIZED_KEYS
        for idx, barrier in enumerate(raw_barriers):
            if not isinstance(barrier, Mapping):
                observations.append({
                    "code": "barrier.unrecognized-shape",
                    "phase_id": phase_id,
                    "barrier_index": idx,
                    "message": f"Phase {phase_id} barrier[{idx}] is not a mapping.",
                })
                continue
            barrier_id = str(barrier.get("id") or f"{phase_id}:barrier-{idx}")
            ctx = {"phase_id": phase_id, "barrier_id": barrier_id}
            unknown_keys = sorted(set(barrier) - recognized_keys)
            if typed_barriers:
                if unknown_keys:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "unrecognized_keys": unknown_keys,
                        "message": (
                            f"Phase {phase_id} barrier {barrier_id} uses unrecognized keys "
                            f"({', '.join(unknown_keys)})."
                        ),
                    })
            else:
                has_recognized_ref = any(key in _BARRIER_REF_KEYS for key in barrier)
                if unknown_keys or not has_recognized_ref:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        **({"unrecognized_keys": unknown_keys} if unknown_keys else {}),
                        "message": (
                            f"Phase {phase_id} barrier {barrier_id} uses unrecognized or free-form keys "
                            f"({', '.join(unknown_keys) if unknown_keys else 'no recognized ref keys'})."
                        ),
                    })
            for key in task_list_keys:
                if key not in barrier:
                    continue
                val = barrier[key]
                if isinstance(val, list) and all(isinstance(item, str) for item in val):
                    for tid in val:
                        _check_ref_id(tid, expected_kind="task", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a list of task IDs.",
                    })
            for key in task_single_keys:
                if key not in barrier or barrier[key] is None:
                    continue
                val = barrier[key]
                if isinstance(val, str) and val.strip():
                    _check_ref_id(val.strip(), expected_kind="task", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a task ID string.",
                    })
            for key in phase_list_keys:
                if key not in barrier:
                    continue
                val = barrier[key]
                if isinstance(val, list) and all(isinstance(item, str) for item in val):
                    for pid in val:
                        _check_ref_id(pid, expected_kind="phase", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a list of phase IDs.",
                    })
            for key in phase_single_keys:
                if key not in barrier or barrier[key] is None:
                    continue
                val = barrier[key]
                if isinstance(val, str) and val.strip():
                    _check_ref_id(val.strip(), expected_kind="phase", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a phase ID string.",
                    })

    # 2. plan.dependency_graph
    graph = plan.get("dependency_graph")
    if isinstance(graph, Mapping):
        unrecognized_top: list[str] = []
        for key, value in graph.items():
            key_str = str(key)
            if key_str in {"summary", "description", "notes", "mode", "kind"}:
                continue
            if key_str == "nodes":
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": "nodes",
                        "message": "plan.dependency_graph.nodes is not a list.",
                    })
                    continue
                for idx, item in enumerate(value):
                    if isinstance(item, str):
                        _check_ref_id(item, expected_kind="any", code_prefix="dependency_graph", context={"field": f"nodes[{idx}]"})
                    elif isinstance(item, Mapping) and isinstance(item.get("id"), str):
                        _check_ref_id(item["id"], expected_kind="any", code_prefix="dependency_graph", context={"field": f"nodes[{idx}].id"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"nodes[{idx}]",
                            "message": f"plan.dependency_graph.nodes[{idx}] has an unrecognized shape.",
                        })
                continue
            if key_str in {"edges", "phase_edges", "task_edges"}:
                expected_kind = "phase" if key_str == "phase_edges" else "task" if key_str == "task_edges" else "any"
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a list.",
                    })
                    continue
                for idx, edge in enumerate(value):
                    if isinstance(edge, Mapping):
                        matched_pair = False
                        for left_k, right_k in (("from", "to"), ("source", "target"), ("source_id", "target_id")):
                            if left_k in edge and right_k in edge:
                                matched_pair = True
                                for side_k in (left_k, right_k):
                                    side_val = edge[side_k]
                                    if isinstance(side_val, str):
                                        _check_ref_id(
                                            side_val,
                                            expected_kind=expected_kind,
                                            code_prefix="dependency_graph",
                                            context={"field": f"{key_str}[{idx}].{side_k}"},
                                        )
                                    else:
                                        observations.append({
                                            "code": "dependency_graph.unrecognized-shape",
                                            "field": f"{key_str}[{idx}].{side_k}",
                                            "message": f"plan.dependency_graph.{key_str}[{idx}].{side_k} is not a string ID.",
                                        })
                                break
                        if not matched_pair and "task_id" in edge and "depends_on" in edge:
                            matched_pair = True
                            if isinstance(edge["task_id"], str):
                                _check_ref_id(edge["task_id"], expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].task_id"})
                            deps = edge["depends_on"]
                            if isinstance(deps, list) and all(isinstance(d, str) for d in deps):
                                for dep_id in deps:
                                    _check_ref_id(dep_id, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].depends_on"})
                            else:
                                observations.append({
                                    "code": "dependency_graph.unrecognized-shape",
                                    "field": f"{key_str}[{idx}].depends_on",
                                    "message": f"plan.dependency_graph.{key_str}[{idx}].depends_on is not a string list.",
                                })
                        if not matched_pair:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}[{idx}]",
                                "message": f"plan.dependency_graph.{key_str}[{idx}] has unrecognized edge keys.",
                            })
                    elif isinstance(edge, list) and len(edge) == 2 and all(isinstance(s, str) for s in edge):
                        _check_ref_id(edge[0], expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}][0]"})
                        _check_ref_id(edge[1], expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}][1]"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"{key_str}[{idx}]",
                            "message": f"plan.dependency_graph.{key_str}[{idx}] is free-form or unrecognized.",
                        })
                continue
            if key_str in {"parallel_groups", "waves"}:
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a list.",
                    })
                    continue
                for idx, group in enumerate(value):
                    if isinstance(group, Mapping):
                        recognized_group_field = False
                        if isinstance(group.get("phase_id"), str):
                            recognized_group_field = True
                            _check_ref_id(group["phase_id"], expected_kind="phase", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].phase_id"})
                        for tkey in ("tasks", "task_ids"):
                            if tkey in group:
                                recognized_group_field = True
                                tlist = group[tkey]
                                if isinstance(tlist, list) and all(isinstance(t, str) for t in tlist):
                                    for tid in tlist:
                                        _check_ref_id(tid, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].{tkey}"})
                                else:
                                    observations.append({
                                        "code": "dependency_graph.unrecognized-shape",
                                        "field": f"{key_str}[{idx}].{tkey}",
                                        "message": f"plan.dependency_graph.{key_str}[{idx}].{tkey} is not a task ID list.",
                                    })
                        if not recognized_group_field:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}[{idx}]",
                                "message": f"plan.dependency_graph.{key_str}[{idx}] has no recognized task/phase keys.",
                            })
                    elif isinstance(group, list) and all(isinstance(t, str) for t in group):
                        for tid in group:
                            _check_ref_id(tid, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}]"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"{key_str}[{idx}]",
                            "message": f"plan.dependency_graph.{key_str}[{idx}] has an unrecognized shape.",
                        })
                continue
            if key_str in {"tasks", "phases", "adjacency"}:
                expected_kind = "phase" if key_str == "phases" else "task" if key_str == "tasks" else "any"
                if isinstance(value, Mapping):
                    for k_id, deps in value.items():
                        _check_ref_id(str(k_id), expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.{k_id}"})
                        if isinstance(deps, list) and all(isinstance(d, str) for d in deps):
                            for dep_id in deps:
                                _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.{k_id}"})
                        else:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}.{k_id}",
                                "message": f"plan.dependency_graph.{key_str}.{k_id} is not a string ID list.",
                            })
                else:
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a mapping.",
                    })
                continue
            if key_str.startswith("task-") or key_str.startswith("phase-"):
                expected_kind = "phase" if key_str.startswith("phase-") else "task"
                _check_ref_id(key_str, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": key_str})
                if isinstance(value, list) and all(isinstance(d, str) for d in value):
                    for dep_id in value:
                        _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": key_str})
                elif isinstance(value, Mapping) and isinstance(value.get("depends_on"), list) and all(isinstance(d, str) for d in value["depends_on"]):
                    for dep_id in value["depends_on"]:
                        _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.depends_on"})
                else:
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} has an unrecognized adjacency shape.",
                    })
                continue
            unrecognized_top.append(key_str)
        if unrecognized_top:
            observations.append({
                "code": "dependency_graph.unrecognized-shape",
                "unrecognized_keys": sorted(unrecognized_top),
                "message": f"plan.dependency_graph contains unrecognized keys: {', '.join(sorted(unrecognized_top))}",
            })
    return errors, observations


def _read_plan_tree_readonly(
    root: Path, plan_id: str, *, state: str = "active",
) -> tuple[dict[str, Any] | None, Path | None, dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Path], list[dict[str, Any]]]:
    """Read a plan tree in the specified lifecycle state strictly read-only without rewriting indexes."""
    catalog_path = CURRENT_CATALOG_PATH
    anchors = {"workspace_root": root}
    catalog = _load_catalog_readonly(catalog_path)
    errors: list[dict[str, Any]] = []
    root_policy = family_policy(catalog, "root-plan")
    plan_path = canonical_artifact_path(root_policy, anchors, identity=plan_id, state=state)
    if not plan_path.is_file():
        errors.append({
            "code": "plan.missing",
            "plan_id": plan_id,
            "message": f"{state.capitalize()} canonical root plan not found: {plan_id}",
        })
        return None, None, {}, {}, {}, errors
    try:
        raw_plan = read_yaml_mapping(plan_path)
        source_spec_id = str(raw_plan.get("source_spec_id") or "")
        plan_record = read_artifact(
            catalog_path, "root-plan", anchors, identity=plan_id,
            state=state, bindings={"source_spec": source_spec_id},
        )
        plan = dict(plan_record["data"])
    except (ArtifactError, FileNotFoundError, SystemExit, OSError) as error:
        errors.append({
            "code": "plan.invalid",
            "plan_id": plan_id,
            "message": f"Root plan {plan_id} failed canonical validation: {error}",
        })
        return None, plan_path, {}, {}, {}, errors

    # Scan phases belonging to plan_id without writing indexes.
    phase_policy = family_policy(catalog, "phase")
    phases: dict[str, dict[str, Any]] = {}
    for obs in _scan_candidates(catalog_path, phase_policy, anchors, [state], readonly=True):
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        if "diagnostic" in obs:
            errors.append({
                "code": "phase.invalid",
                "phase_id": str(data.get("id") or ""),
                "path": str(obs.get("path") or ""),
                "message": f"Phase artifact under plan {plan_id} is invalid: {obs['diagnostic']}",
            })
            continue
        pid = str(data["id"])
        phases[pid] = dict(data)

    # Scan tasks belonging to plan_id without writing indexes.
    task_policy = family_policy(catalog, "task")
    tasks: dict[str, dict[str, Any]] = {}
    task_paths: dict[str, Path] = {}
    for obs in _scan_candidates(catalog_path, task_policy, anchors, [state], readonly=True):
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        if "diagnostic" in obs:
            errors.append({
                "code": "task.invalid",
                "task_id": str(data.get("id") or ""),
                "path": str(obs.get("path") or ""),
                "message": f"Task artifact under plan {plan_id} is invalid: {obs['diagnostic']}",
            })
            continue
        tid = str(data["id"])
        if tid in tasks:
            errors.append({
                "code": "plan.duplicate-task",
                "task_id": tid,
                "message": f"Duplicate task ID {tid} in plan {plan_id}",
            })
            continue
        tasks[tid] = dict(data)
        task_paths[tid] = Path(str(obs["path"]))

    return plan, plan_path, phases, tasks, task_paths, errors


def _read_active_plan_tree_readonly(
    root: Path, plan_id: str,
) -> tuple[dict[str, Any] | None, Path | None, dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Path], list[dict[str, Any]]]:
    """Read an active plan tree (draft or verified) strictly read-only without rewriting indexes."""
    return _read_plan_tree_readonly(root, plan_id, state="active")


def _phase_ancestor_map(
    phases: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Compute transitive phase dependency ancestors and report invalid/cyclic phase dependencies."""
    errors: list[dict[str, Any]] = []
    ancestors: dict[str, set[str]] = {}
    for phase_id in sorted(phases):
        visiting: set[str] = set()
        visited: set[str] = set()
        seen_anc: set[str] = set()

        def visit(current_id: str) -> None:
            if current_id in visiting:
                errors.append({
                    "code": "phase.dependency-cycle",
                    "phase_id": current_id,
                    "message": f"phase dependency cycle includes {current_id}",
                })
                return
            if current_id in visited:
                return
            visiting.add(current_id)
            raw_deps = phases[current_id].get("depends_on")
            if not isinstance(raw_deps, list):
                errors.append({
                    "code": "phase.dependency-invalid",
                    "phase_id": current_id,
                    "message": f"Phase {current_id} depends_on is invalid",
                })
            else:
                for dep_id in map(str, raw_deps):
                    if dep_id == current_id or dep_id not in phases:
                        errors.append({
                            "code": "phase.dependency-invalid",
                            "phase_id": current_id,
                            "dependency_id": dep_id,
                            "message": f"{current_id} has impossible dependency {dep_id}",
                        })
                        continue
                    seen_anc.add(dep_id)
                    visit(dep_id)
            visiting.remove(current_id)
            visited.add(current_id)

        visit(phase_id)
        ancestors[phase_id] = seen_anc
    deduped: list[dict[str, Any]] = []
    seen_err: set[tuple[str, str, str]] = set()
    for err in errors:
        key = (str(err.get("code") or ""), str(err.get("phase_id") or ""), str(err.get("dependency_id") or ""))
        if key not in seen_err:
            seen_err.add(key)
            deduped.append(err)
    return ancestors, deduped


def _task_ancestor_map(
    tasks: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Compute transitive task dependency ancestors and report invalid/cyclic task dependencies."""
    errors: list[dict[str, Any]] = []
    ancestors: dict[str, set[str]] = {}
    for task_id in sorted(tasks):
        visiting: set[str] = set()
        visited: set[str] = set()
        seen_anc: set[str] = set()

        def visit(current_id: str) -> None:
            if current_id in visiting:
                errors.append({
                    "code": "task.dependency-cycle",
                    "task_id": current_id,
                    "message": f"Task dependency cycle includes {current_id}",
                })
                return
            if current_id in visited:
                return
            visiting.add(current_id)
            raw_deps = tasks[current_id].get("depends_on", [])
            if not isinstance(raw_deps, list):
                errors.append({
                    "code": "task.dependency-invalid",
                    "task_id": current_id,
                    "message": f"Task {current_id} depends_on is invalid",
                })
            else:
                for dep_id in map(str, raw_deps):
                    if dep_id == current_id or dep_id not in tasks:
                        errors.append({
                            "code": "task.dependency-invalid",
                            "task_id": current_id,
                            "dependency_id": dep_id,
                            "message": f"{current_id} has impossible dependency {dep_id}",
                        })
                        continue
                    seen_anc.add(dep_id)
                    visit(dep_id)
            visiting.remove(current_id)
            visited.add(current_id)

        visit(task_id)
        ancestors[task_id] = seen_anc
    deduped: list[dict[str, Any]] = []
    seen_err: set[tuple[str, str, str]] = set()
    for err in errors:
        key = (str(err.get("code") or ""), str(err.get("task_id") or ""), str(err.get("dependency_id") or ""))
        if key not in seen_err:
            seen_err.add(key)
            deduped.append(err)
    return ancestors, deduped


def _validate_plan_core(
    root: Path,
    plan_id: str,
    *,
    state: str = "active",
    collect_briefs: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run read-only deterministic static admission for a canonical plan tree."""
    from flow_specs import flow_nodes, is_flow_spec, source_records, validate_source_links
    from outlines import specification_association

    plans_mod = _plans()
    catalog_path = plans_mod.CATALOG_PATH
    resolved_root = root.expanduser().resolve()
    plan, _plan_path, phases, tasks, task_paths, errors = _read_plan_tree_readonly(
        resolved_root, plan_id, state=state
    )
    observations: list[dict[str, Any]] = []
    compiled_briefs: list[dict[str, Any]] = []

    if plan is None:
        return (
            {
                "plan_id": plan_id,
                "plan_status": None,
                "status": "invalid",
                "valid": False,
                "errors": errors,
                "observations": observations,
                "summary": {
                    "phase_count": 0,
                    "task_count": 0,
                    "error_count": len(errors),
                    "observation_count": 0,
                },
            },
            compiled_briefs,
        )

    plan_status = str(plan.get("status") or "")
    anchors = {"workspace_root": resolved_root}

    # 1. Source specification
    source_spec_id = str(plan.get("source_spec_id") or "")
    source_record: dict[str, Any] | None = None
    spec_data: dict[str, Any] | None = None
    spec_records: dict[str, str] = {}
    try:
        source_record = read_artifact(
            catalog_path, "specification", anchors, identity=source_spec_id, state="active",
        )
        spec_data = dict(source_record["data"])
        spec_records = source_records(spec_data, str(source_record.get("body") or ""))
    except (ArtifactError, FileNotFoundError, SystemExit, OSError) as error:
        errors.append({
            "code": "plan.source-spec-invalid",
            "plan_id": plan_id,
            "source_spec_id": source_spec_id,
            "message": f"Plan {plan_id} source specification {source_spec_id} is unavailable or invalid: {error}",
        })

    # 2. phase_index >= 1, unique, matching canonical phases
    raw_phase_index = [
        item for item in (plan.get("phase_index") or []) if isinstance(item, Mapping)
    ]
    declared_phase_ids = [str(item.get("id") or "") for item in raw_phase_index]
    if not declared_phase_ids:
        errors.append({
            "code": "plan.empty-phase-index",
            "plan_id": plan_id,
            "message": f"Plan {plan_id} must contain at least one phase before admission.",
        })
    if len(declared_phase_ids) != len(set(declared_phase_ids)):
        errors.append({
            "code": "plan.duplicate-phase-index",
            "plan_id": plan_id,
            "message": f"Plan {plan_id} phase_index contains duplicate phase IDs.",
        })
    if set(declared_phase_ids) != set(phases):
        errors.append({
            "code": "plan.phase-index-mismatch",
            "plan_id": plan_id,
            "declared_phase_ids": sorted(set(declared_phase_ids)),
            "canonical_phase_ids": sorted(phases),
            "message": f"Plan {plan_id} phase_index does not match canonical phases.",
        })

    # 3. task_index >= 1 per phase, unique, matching canonical tasks
    tasks_by_phase: dict[str, set[str]] = {pid: set() for pid in phases}
    for tid, tdata in tasks.items():
        t_phase = str(tdata.get("phase_id") or "")
        if t_phase not in phases:
            errors.append({
                "code": "task.phase-missing",
                "task_id": tid,
                "phase_id": t_phase,
                "message": f"Task {tid} references unknown canonical phase {t_phase}.",
            })
        else:
            tasks_by_phase[t_phase].add(tid)

    for pid in sorted(phases):
        pdata = phases[pid]
        raw_tindex = [item for item in (pdata.get("task_index") or []) if isinstance(item, Mapping)]
        declared_tids = [str(item.get("id") or "") for item in raw_tindex]
        if not declared_tids:
            errors.append({
                "code": "phase.empty-task-index",
                "phase_id": pid,
                "message": f"Phase {pid} must contain at least one task before admission.",
            })
        if len(declared_tids) != len(set(declared_tids)):
            errors.append({
                "code": "phase.duplicate-task-index",
                "phase_id": pid,
                "message": f"Phase {pid} task_index contains duplicate task IDs.",
            })
        if set(declared_tids) != tasks_by_phase.get(pid, set()):
            errors.append({
                "code": "phase.task-index-mismatch",
                "phase_id": pid,
                "declared_task_ids": sorted(set(declared_tids)),
                "canonical_task_ids": sorted(tasks_by_phase.get(pid, set())),
                "message": f"Phase {pid} task_index does not match canonical tasks.",
            })

    # 4. source_coverage references
    validation_strategy_ids = {
        str(item.get("id") or "")
        for item in (plan.get("validation_strategy") or [])
        if isinstance(item, Mapping) and item.get("id")
    }
    for coverage in (plan.get("source_coverage") or []):
        if not isinstance(coverage, Mapping):
            continue
        unknown_phases = sorted(set(map(str, coverage.get("phase_ids") or [])) - set(phases))
        unknown_tasks = sorted(set(map(str, coverage.get("task_ids") or [])) - set(tasks))
        unknown_vals = sorted(set(map(str, coverage.get("validation_ids") or [])) - validation_strategy_ids)
        if unknown_phases or unknown_tasks or unknown_vals:
            errors.append({
                "code": "plan.source-coverage-dangling",
                "source_id": str(coverage.get("source_id") or ""),
                "unknown_phases": unknown_phases,
                "unknown_tasks": unknown_tasks,
                "unknown_validation_ids": unknown_vals,
                "message": "source_coverage references unknown plan members or validation IDs.",
            })

    # 5. Phase DAG & Task DAG & cross-phase coherence
    phase_ancestors, phase_dep_errors = _phase_ancestor_map(phases)
    errors.extend(phase_dep_errors)
    task_ancestors, task_dep_errors = _task_ancestor_map(tasks)
    errors.extend(task_dep_errors)

    for tid in sorted(tasks):
        t_phase = str(tasks[tid].get("phase_id") or "")
        if t_phase not in phases:
            continue
        for dep_id in map(str, tasks[tid].get("depends_on") or []):
            if dep_id not in tasks:
                continue
            dep_phase = str(tasks[dep_id].get("phase_id") or "")
            if dep_phase == t_phase or dep_phase not in phases:
                continue
            if t_phase in phase_ancestors.get(dep_phase, set()):
                errors.append({
                    "code": "phase.cross-phase-dependency-inversion",
                    "task_id": tid,
                    "phase_id": t_phase,
                    "dependency_task_id": dep_id,
                    "dependency_phase_id": dep_phase,
                    "message": (
                        f"Cross-phase dependency inversion: task {tid} (phase {t_phase}) depends on "
                        f"{dep_id} (phase {dep_phase}), while {dep_phase} depends on {t_phase}."
                    ),
                })
            elif dep_phase not in phase_ancestors.get(t_phase, set()):
                errors.append({
                    "code": "phase.cross-phase-coherence",
                    "task_id": tid,
                    "phase_id": t_phase,
                    "dependency_task_id": dep_id,
                    "dependency_phase_id": dep_phase,
                    "message": (
                        f"Cross-phase dependency incoherent: task {tid} (phase {t_phase}) depends on "
                        f"{dep_id} (phase {dep_phase}), but {t_phase}.depends_on does not transitively include {dep_phase}."
                    ),
                })

    # 6. Write-scope overlap between unordered tasks
    sorted_tids = sorted(tasks)
    write_paths_by_task: dict[str, list[str]] = {}
    for tid in sorted_tids:
        try:
            write_paths_by_task[tid] = plans_mod._task_write_paths(tasks[tid])
        except OwnershipBlocker as error:
            write_paths_by_task[tid] = []
            errors.append({
                "code": "task.target-path-unsafe",
                "task_id": tid,
                "message": f"Task {tid} write scope is unsafe: {error.reason}",
            })
    for idx, left_id in enumerate(sorted_tids):
        for right_id in sorted_tids[idx + 1:]:
            if (
                right_id in task_ancestors.get(left_id, set())
                or left_id in task_ancestors.get(right_id, set())
            ):
                continue
            collisions = sorted({
                lp
                for lp in write_paths_by_task[left_id]
                for rp in write_paths_by_task[right_id]
                if plans_mod._paths_overlap(lp, rp)
            })
            if collisions:
                errors.append({
                    "code": "task.write-scope-overlap",
                    "task_ids": [left_id, right_id],
                    "paths": collisions,
                    "message": (
                        f"Unordered tasks {left_id} and {right_id} overlap write scope: {', '.join(collisions)}"
                    ),
                })

    # 7. Portable v4 project.yaml target_files prefix checks (zero device_bindings / CodeGraph reads)
    try:
        member_prefixes = _portable_v4_member_prefixes(resolved_root)
    except SystemExit as error:
        member_prefixes = []
        errors.append({
            "code": "workspace.metadata-invalid",
            "message": f"Portable .work-bundle/project.yaml is invalid: {error}",
        })
    if member_prefixes:
        for tid in sorted_tids:
            errors.extend(
                _check_portable_target_file_prefixes(resolved_root, tasks[tid], prefixes=member_prefixes)
            )

    # 8. Task process repositories, source links, source-local artifact checks, and static brief compilation
    try:
        catalog_repos = _catalog_repository_ids(resolved_root)
    except SystemExit:
        catalog_repos = None
    for tid in sorted_tids:
        tdata = tasks[tid]
        try:
            _validate_task_processes(tdata, repository_ids=catalog_repos)
        except SystemExit as error:
            errors.append({
                "code": "task.process-repository-unknown",
                "task_id": tid,
                "message": str(error),
            })
        if source_record is not None and (is_flow_spec(source_record["data"]) or "source_node_ids" in tdata):
            try:
                validate_source_links(source_record, tdata, require_nodes=True)
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.source-links-invalid",
                    "task_id": tid,
                    "message": str(error),
                })
        tpath = task_paths.get(tid)
        if tpath is not None:
            try:
                _assert_static_task_fields(tdata, tpath)
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.static-compilation-failed",
                    "task_id": tid,
                    "message": str(error),
                })
            try:
                _check_task_source_local_execution_artifacts(
                    resolved_root, tdata, tpath, allow_registry=False
                )
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.source-local-execution-artifact",
                    "task_id": tid,
                    "message": str(error),
                })
            try:
                brief = compile_task_authority(resolved_root, tpath)
                if collect_briefs:
                    compiled_briefs.append(brief)
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.static-compilation-failed",
                    "task_id": tid,
                    "message": str(error),
                })

    # 9. Primary implementation_flow inputs[].from cross-task edges (DEC-009 / DEC-014)
    flow_edges, flow_obs = _implementation_flow_composition_edges(spec_data, tasks)
    observations.extend(flow_obs)
    reported_missing_edges: set[tuple[str, str, str]] = set()
    for edge in flow_edges:
        producer_id = str(edge["producer_task_id"])
        consumer_id = str(edge["consumer_task_id"])
        token = str(edge["edge"])
        if producer_id not in task_ancestors.get(consumer_id, set()):
            reported_missing_edges.add((consumer_id, producer_id, token))
            errors.append({
                "code": "flow.missing-composition-dependency",
                "consumer_task_id": consumer_id,
                "producer_task_id": producer_id,
                "producer_node_id": edge["producer_node_id"],
                "output_id": edge["output_id"],
                "edge": token,
                "message": (
                    f"Task {consumer_id} consumes implementation_flow output {token} owned by "
                    f"{producer_id}, but {consumer_id}.depends_on does not transitively include {producer_id}."
                ),
            })

    # 10. Secondary canonical contract-token checks via review_identity.extract_interface_contract_tokens
    outline_contract_ids: set[str] = set()
    has_outline_v3_contracts = False
    if source_spec_id:
        try:
            association = specification_association(resolved_root, source_spec_id)
        except (ArtifactError, SystemExit):
            association = None
        if association is not None:
            outline_data = association["outline"]
            outline_contract_ids = {
                str(c["id"])
                for c in outline_data.get("contracts", [])
                if isinstance(c, Mapping) and isinstance(c.get("id"), str)
            }
            outline_sv = outline_data.get("schema_version")
            has_outline_v3_contracts = bool(
                type(outline_sv) is int and outline_sv >= 3 and outline_contract_ids
            )

    spec_is_flow = bool(spec_data is not None and is_flow_spec(spec_data))
    spec_node_outputs: set[str] = set()
    impl_nodes_by_id: dict[str, Mapping[str, Any]] = {}
    owners_by_impl_node: dict[str, list[str]] = {}
    if spec_is_flow and spec_data is not None:
        for node in flow_nodes(spec_data):
            if not isinstance(node, Mapping) or not isinstance(node.get("id"), str):
                continue
            for out in node.get("outputs", []):
                if isinstance(out, Mapping) and isinstance(out.get("id"), str) and out["id"]:
                    spec_node_outputs.add(f"{node['id']}:{out['id']}")
        impl_nodes_by_id = {
            str(node["id"]): node
            for node in spec_data.get("implementation_flow", {}).get("nodes", [])
            if isinstance(node, Mapping) and isinstance(node.get("id"), str)
        }
        for tid in sorted_tids:
            for nid in (tasks[tid].get("source_node_ids") or []):
                if isinstance(nid, str) and nid in impl_nodes_by_id:
                    owners_by_impl_node.setdefault(nid, []).append(tid)

    token_producers: dict[str, list[str]] = {}
    for tid in sorted_tids:
        iface = tasks[tid].get("interfaces") if isinstance(tasks[tid].get("interfaces"), Mapping) else None
        for token, _raw, _prose in _interface_field_tokens(iface, "produces"):
            bucket = token_producers.setdefault(token, [])
            if tid not in bucket:
                bucket.append(tid)

    for tid in sorted_tids:
        iface = tasks[tid].get("interfaces") if isinstance(tasks[tid].get("interfaces"), Mapping) else None
        # Validate produces tokens for unresolved node:output or unknown outline CTR-*
        for token, _raw, _prose in _interface_field_tokens(iface, "produces"):
            if ":" in token:
                if spec_is_flow and token not in spec_node_outputs:
                    errors.append({
                        "code": "contract.unresolved-node-output",
                        "task_id": tid,
                        "field": "produces",
                        "token": token,
                        "message": f"Task {tid} interfaces.produces cites unresolved node:output token {token}.",
                    })
            elif token.startswith("CTR-"):
                if has_outline_v3_contracts and token not in outline_contract_ids and token not in spec_records:
                    errors.append({
                        "code": "contract.unresolved-ctr",
                        "task_id": tid,
                        "field": "produces",
                        "token": token,
                        "message": f"Task {tid} interfaces.produces cites unresolved outline contract token {token}.",
                    })

        # Validate consumes tokens
        task_node_set = {str(n) for n in (tasks[tid].get("source_node_ids") or []) if isinstance(n, str)}
        for token, _raw, prose_embedded in _interface_field_tokens(iface, "consumes"):
            all_producers = token_producers.get(token, [])
            self_produced = tid in all_producers
            peer_producers = [] if self_produced else all_producers
            if ":" in token:
                if spec_is_flow:
                    if token not in spec_node_outputs:
                        errors.append({
                            "code": "contract.unresolved-node-output",
                            "task_id": tid,
                            "field": "consumes",
                            "token": token,
                            "message": f"Task {tid} interfaces.consumes cites unresolved node:output token {token}.",
                        })
                        continue
                else:
                    if token not in token_producers:
                        errors.append({
                            "code": "contract.unresolved-node-output",
                            "task_id": tid,
                            "field": "consumes",
                            "token": token,
                            "message": f"Task {tid} interfaces.consumes cites unresolved node:output token {token}.",
                        })
                        continue
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} which is produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
                elif spec_is_flow:
                    prod_node_id = token.split(":", 1)[0]
                    if prod_node_id in impl_nodes_by_id and prod_node_id not in task_node_set:
                        node_owners = [o for o in owners_by_impl_node.get(prod_node_id, []) if o != tid]
                        if len(node_owners) == 1:
                            prod_id = node_owners[0]
                            if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                                reported_missing_edges.add((tid, prod_id, token))
                                errors.append({
                                    "code": "contract.missing-producer-dependency",
                                    "consumer_task_id": tid,
                                    "producer_task_id": prod_id,
                                    "token": token,
                                    "message": (
                                        f"Task {tid} consumes {token} owned by {prod_id}, "
                                        f"but {tid}.depends_on does not transitively include {prod_id}."
                                    ),
                                })
            elif token.startswith("CTR-"):
                resolved_ctr = (
                    (token in outline_contract_ids)
                    or (token in spec_records)
                    or (not has_outline_v3_contracts and token in token_producers)
                )
                if not resolved_ctr:
                    errors.append({
                        "code": "contract.unresolved-ctr",
                        "task_id": tid,
                        "field": "consumes",
                        "token": token,
                        "message": f"Task {tid} interfaces.consumes cites unresolved contract token {token}.",
                    })
                    continue
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
            else:
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes intra-plan contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
                else:
                    observations.append({
                        "code": "contract.unmatched-advisory-token",
                        "task_id": tid,
                        "field": "consumes",
                        "token": token,
                        "prose_embedded": prose_embedded,
                        "message": (
                            f"Task {tid} interfaces.consumes cites {token} without an intra-plan producer; "
                            "reported as bounded observation only."
                        ),
                    })

    # 11. phase.barriers & plan.dependency_graph recognized refs vs unrecognized shapes
    bg_errors, bg_obs = _validate_barriers_and_dependency_graph(plan, phases, tasks)
    errors.extend(bg_errors)
    observations.extend(bg_obs)

    # 12. Uncovered implementation_flow action nodes and business_flow gaps (strictly advisory observations)
    if spec_is_flow and spec_data is not None:
        covered_nodes = {
            str(nid)
            for tdata in tasks.values()
            for nid in (tdata.get("source_node_ids") or [])
            if isinstance(nid, str)
        }
        parent_ids_with_children = {
            str(node["parent_id"])
            for node in impl_nodes_by_id.values()
            if isinstance(node.get("parent_id"), str) and node["parent_id"]
        }
        for nid in sorted(impl_nodes_by_id):
            node = impl_nodes_by_id[nid]
            if nid in covered_nodes:
                continue
            kind = node.get("kind")
            if kind == "group" or nid in parent_ids_with_children:
                continue
            observations.append({
                "code": "flow.uncovered-implementation-node",
                "node_id": nid,
                "title": str(node.get("title") or nid),
                "kind": str(kind or "action"),
                "message": f"implementation_flow node {nid} is not referenced by any task source_node_ids.",
            })
        covered_gap_ids = {
            str(gid)
            for nid in covered_nodes
            if nid in impl_nodes_by_id
            for gid in (impl_nodes_by_id[nid].get("gap_ids") or [])
            if isinstance(gid, str)
        }
        for gap in spec_data.get("business_flow", {}).get("gaps", []):
            if not isinstance(gap, Mapping) or not isinstance(gap.get("id"), str):
                continue
            gid = str(gap["id"])
            if gid not in covered_gap_ids:
                observations.append({
                    "code": "flow.uncovered-business-gap",
                    "gap_id": gid,
                    "kind": str(gap.get("kind") or ""),
                    "summary": str(gap.get("summary") or ""),
                    "message": f"business_flow gap {gid} is not covered by any task's implementation_flow nodes.",
                })

    valid = len(errors) == 0
    report = {
        "plan_id": plan_id,
        "plan_status": plan_status,
        "status": "valid" if valid else "invalid",
        "valid": valid,
        "errors": errors,
        "observations": observations,
        "summary": {
            "phase_count": len(phases),
            "task_count": len(tasks),
            "error_count": len(errors),
            "observation_count": len(observations),
        },
    }
    return report, compiled_briefs


def validate_plan(root: Path, plan_id: str) -> dict[str, Any]:
    """Run read-only deterministic static admission for an active draft or verified plan."""
    report, _compiled = _validate_plan_core(root, plan_id, state="active", collect_briefs=False)
    return report


def cmd_validate_plan(args: argparse.Namespace) -> None:
    report = validate_plan(_plans().resolve_workspace_root(args), str(args.plan_id))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if not report["valid"]:
        raise_safe_exit(1, "plan.invalid")
