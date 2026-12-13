#!/usr/bin/env python3
"""Advisory ready-wave scheduling for canonical active plans."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

from artifact_store import (
    _scan_candidates,
    family_policy,
    load_catalog,
)
from plan_validation import (
    _is_typed_phase_barriers,
    _phase_ancestor_map,
    _read_active_plan_tree_readonly,
)
from task_ownership import (
    OwnershipBlocker,
    TaskCandidate,
    ready_wave_observations,
)


def _plans():
    import plans

    return plans


def _active_accepted_task_ids(root: Path, plan_id: str, valid_task_ids: set[str]) -> set[str]:
    """Read canonical active accepted-task-result records for plan_id strictly read-only."""
    catalog_path = _plans().CATALOG_PATH
    anchors = {"workspace_root": root}
    catalog = load_catalog(catalog_path)
    policy = family_policy(catalog, "accepted-task-result")
    accepted: set[str] = set()
    for obs in _scan_candidates(catalog_path, policy, anchors, ["active"]):
        if "diagnostic" in obs:
            continue
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        tid = str(data.get("task_id") or "")
        if tid not in valid_task_ids:
            continue
        if data.get("unresolved_material_defects"):
            continue
        accepted.add(tid)
    return accepted


def compute_ready_wave(root: Path, plan_id: str) -> dict[str, Any]:
    """Compute advisory ready-wave scheduling observations via task_ownership.ready_wave_observations."""
    plans_mod = _plans()
    resolved_root = root.expanduser().resolve()
    plan, _plan_path, phases, tasks, _task_paths, read_errors = _read_active_plan_tree_readonly(resolved_root, plan_id)
    if plan is None:
        raise SystemExit(read_errors[0]["message"] if read_errors else f"Active canonical root plan not found: {plan_id}")

    observations: list[dict[str, Any]] = []
    if read_errors:
        for err in read_errors:
            observations.append({
                "code": "ready_wave.plan_read_diagnostic",
                "message": err["message"],
            })
    plan_status = str(plan.get("status") or "")
    if plan_status != "verified":
        observations.append({
            "code": "ready_wave.draft_plan",
            "plan_status": plan_status,
            "message": f"Plan {plan_id} status is {plan_status}; qualify to verified before live execution.",
        })

    phase_ancestors, phase_dep_errors = _phase_ancestor_map(phases)
    for err in phase_dep_errors:
        observations.append({"code": "ready_wave.phase_dependency_diagnostic", "message": err["message"]})

    phase_order = {
        pid: (int(pdata.get("order") or 0), pid) for pid, pdata in phases.items()
    }
    ordered_task_ids = sorted(
        tasks,
        key=lambda tid: (
            phase_order.get(str(tasks[tid].get("phase_id") or ""), (999999, "")),
            int(tasks[tid].get("order") or 0),
            tid,
        ),
    )
    tasks_by_phase: dict[str, list[str]] = {}
    task_phases: dict[str, str] = {}
    for tid in ordered_task_ids:
        pid = str(tasks[tid].get("phase_id") or "")
        task_phases[tid] = pid
        tasks_by_phase.setdefault(pid, []).append(tid)

    # Extract barrier participant requirements for convergence_owner / releases_tasks (plus legacy synonyms for sv < 3)
    barrier_info: dict[str, tuple[str, str, list[str]]] = {}
    for pid in sorted(phases):
        phase = phases[pid]
        raw_barriers = phase.get("barriers")
        if not isinstance(raw_barriers, list):
            continue
        typed_barriers = _is_typed_phase_barriers(phase)
        participant_keys = ("participants",) if typed_barriers else ("participants", "barrier_participants", "task_ids", "tasks")
        phase_dep_keys = ("after_phases",) if typed_barriers else ("after_phases", "requires_phases")
        owner_keys = ("convergence_owner",) if typed_barriers else ("convergence_owner", "owner_task_id", "task_id")
        release_keys = ("releases_tasks",) if typed_barriers else ("blocked_tasks", "releases_tasks")
        for idx, barrier in enumerate(raw_barriers):
            if not isinstance(barrier, Mapping):
                continue
            barrier_id = str(barrier.get("id") or f"{pid}:barrier-{idx}")
            contract = (
                str(barrier.get("common_contract") or barrier_id)
                if typed_barriers
                else str(barrier.get("common_contract") or barrier.get("contract") or barrier_id)
            )
            participants: list[str] = []
            for pkey in participant_keys:
                vals = barrier.get(pkey)
                if isinstance(vals, list):
                    for tid in vals:
                        if isinstance(tid, str) and tid in tasks and tid not in participants:
                            participants.append(tid)
            for pkey in phase_dep_keys:
                vals = barrier.get(pkey)
                if isinstance(vals, list):
                    for dep_pid in vals:
                        if isinstance(dep_pid, str):
                            for tid in tasks_by_phase.get(dep_pid, ()):
                                if tid not in participants:
                                    participants.append(tid)
            if not participants:
                continue
            targets: list[str] = []
            for tkey in owner_keys:
                val = barrier.get(tkey)
                if isinstance(val, str) and val in tasks and val not in targets:
                    targets.append(val)
            for tkey in release_keys:
                vals = barrier.get(tkey)
                if isinstance(vals, list):
                    for tid in vals:
                        if isinstance(tid, str) and tid in tasks and tid not in targets:
                            targets.append(tid)
            for target_tid in targets:
                effective_participants = [p for p in participants if p != target_tid]
                if not effective_participants:
                    continue
                if target_tid in barrier_info:
                    prev_contract, prev_barrier, prev_parts = barrier_info[target_tid]
                    merged = list(dict.fromkeys([*prev_parts, *effective_participants]))
                    barrier_info[target_tid] = (prev_contract, prev_barrier, merged)
                else:
                    barrier_info[target_tid] = (contract, barrier_id, effective_participants)

    # Check live unreleased execution bindings to detect real shared-checkout conflicts
    active_workspace_by_task: dict[str, str] = {}
    for binding in plans_mod._iter_task_bindings(resolved_root):
        if binding.get("plan_id") != plan_id:
            continue
        ownership = binding.get("ownership")
        if isinstance(ownership, Mapping) and ownership.get("state") == "released":
            continue
        btid = str(binding.get("task_id") or "")
        epath = str(binding.get("execution_path") or "").strip()
        if btid and epath:
            active_workspace_by_task[btid] = str(Path(epath).expanduser().resolve())

    accepted = _active_accepted_task_ids(resolved_root, plan_id, set(tasks))
    candidates: list[TaskCandidate] = []
    explicit_deps: dict[str, list[str]] = {}
    phase_dep_lists: dict[str, list[str]] = {
        pid: sorted(anc) for pid, anc in phase_ancestors.items()
    }
    valid_task_set = set(ordered_task_ids)

    for tid in ordered_task_ids:
        tdata = tasks[tid]
        own_phase = task_phases[tid]
        direct = [str(d) for d in (tdata.get("depends_on") or []) if str(d) in valid_task_set and str(d) != tid]
        explicit_deps[tid] = direct
        phase_inherited = [
            pt
            for dep_pid in sorted(phase_ancestors.get(own_phase, set()))
            for pt in tasks_by_phase.get(dep_pid, ())
            if pt != tid
        ]
        b_contract: str | None = None
        b_id: str | None = None
        b_parts: tuple[str, ...] = ()
        if tid in barrier_info:
            b_contract, b_id, parts_list = barrier_info[tid]
            b_parts = tuple(parts_list)
        effective_deps = tuple(dict.fromkeys([*direct, *phase_inherited, *b_parts]))
        try:
            write_scope = tuple(plans_mod._task_write_paths(tdata))
        except OwnershipBlocker:
            write_scope = ()
        if not write_scope:
            observations.append({
                "code": "ready_wave.empty_write_scope",
                "task_id": tid,
                "message": f"Task {tid} has no valid write scope and is excluded from wave scheduling.",
            })
            continue
        exec_ws = active_workspace_by_task.get(tid, f"isolated:{tid}")
        candidates.append(
            TaskCandidate(
                task_id=tid,
                dependencies=effective_deps,
                write_scope=write_scope,
                execution_workspace=exec_ws,
                common_contract=b_contract,
                barrier=b_id,
                barrier_participants=b_parts,
            )
        )

    wave_obs = ready_wave_observations(
        candidates,
        completed=accepted,
        accepted_handoffs=accepted,
        explicit_dependencies=explicit_deps,
        phase_dependencies=phase_dep_lists,
        task_phases=task_phases,
    )
    ready_task_ids: list[str] = list(wave_obs["ready_task_ids"])
    ready_tasks = [
        {
            "task_id": tid,
            "phase_id": task_phases[tid],
            "order": int(tasks[tid].get("order") or 0),
            "write_scope": plans_mod._task_write_paths(tasks[tid]),
            "repository_ids": list(tasks[tid].get("repository_ids") or []),
        }
        for tid in ready_task_ids
    ]
    return {
        "advisory": True,
        "plan_id": plan_id,
        "plan_status": plan_status,
        "ready_tasks": ready_tasks,
        "ready_task_ids": ready_task_ids,
        "accepted_tasks": list(wave_obs["accepted_tasks"]),
        "blocked_tasks": list(wave_obs["blocked_tasks"]),
        "write_scope_conflicts": list(wave_obs["write_scope_conflicts"]),
        "observations": observations,
    }


def cmd_ready_wave(args: argparse.Namespace) -> None:
    report = compute_ready_wave(_plans().resolve_workspace_root(args), str(args.plan_id))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
