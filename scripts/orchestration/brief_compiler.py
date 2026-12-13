#!/usr/bin/env python3
"""Compiled task brief v2 projection, outline/dependency slicing, and forbidden-scope compilation."""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

from artifact_inputs import _as_list, _read_structured
from artifact_store import (
    ArtifactError,
    atomic_write_bytes,
    canonical_artifact_path,
    family_policy,
    load_catalog,
    read_yaml_mapping,
)
from task_ownership import OwnershipBlocker, canonical_relative_path


_FORBIDDEN_PROSE_CHARS_RE = re.compile(r'[\s,:;()"\']|://')


def _ec():
    import execution_context
    return execution_context


def _resolve_outline_projection(root: Path, spec_ids: Iterable[str]) -> dict[str, Any] | None:
    from outlines import project_stage_outline, specification_association

    for spec_id in dict.fromkeys(str(sid) for sid in spec_ids if isinstance(sid, str) and sid):
        association = specification_association(root, spec_id)
        if association is not None:
            return project_stage_outline(association["outline"], association["stage"])
    return None


def _compile_outline_context(projection: Mapping[str, Any]) -> dict[str, Any]:
    """Project validated stage outline facts into compiled-task-brief-v2 outlineContext shape."""
    ec = _ec()
    context: dict[str, Any] = {
        "outline_id": str(projection["outline_id"]),
        "stage_id": str(projection["stage_id"]),
    }
    stage_title = ec._nonempty_text(projection.get("stage_title"))
    if stage_title is not None:
        context["stage_title"] = stage_title
    intended_outcome = ec._nonempty_text(projection.get("intended_outcome"))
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
        if isinstance(item, Mapping) and ec._nonempty_text(item.get("id")) and ec._nonempty_text(item.get("statement"))
    ]
    if outcomes:
        context["outcomes"] = outcomes
    boundaries = [
        {"id": str(item["id"]), "statement": str(item["statement"])}
        for item in _as_list(projection.get("boundaries"))
        if isinstance(item, Mapping) and ec._nonempty_text(item.get("id")) and ec._nonempty_text(item.get("statement"))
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
        cid = ec._nonempty_text(contract.get("id"))
        kind = ec._nonempty_text(contract.get("kind"))
        owner_stage = ec._nonempty_text(contract.get("owner_stage_id"))
        statement = ec._nonempty_text(contract.get("statement"))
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
        producer_mod = ec._nonempty_text(contract.get("producer_module_id"))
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
        mid = ec._nonempty_text(mod.get("id"))
        responsibility = ec._nonempty_text(mod.get("responsibility"))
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
        mod_title = ec._nonempty_text(mod.get("title"))
        if mod_title is not None:
            mod_row["title"] = mod_title
        mod_repo = ec._nonempty_text(mod.get("repository_id"))
        if mod_repo is not None:
            mod_row["repository_id"] = mod_repo
        modules.append(mod_row)
    if modules:
        context["modules"] = modules

    flows: list[dict[str, Any]] = []
    for flow in _as_list(projection.get("business_flows")):
        if not isinstance(flow, Mapping):
            continue
        fid = ec._nonempty_text(flow.get("id"))
        fkind = ec._nonempty_text(flow.get("kind"))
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
        ftitle = ec._nonempty_text(flow.get("title"))
        if ftitle is not None:
            flow_row["title"] = ftitle
        fsummary = ec._nonempty_text(flow.get("summary"))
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
    ec = _ec()
    if not depends_on:
        return []
    catalog = load_catalog(ec.PLAN_CATALOG)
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
                ec.read_artifact(
                    ec.PLAN_CATALOG, "accepted-task-result", anchors,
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
        exec_id = ec._nonempty_text(exec_ref.get("id"))
        expected_sha = ec._nonempty_text(exec_ref.get("sha256"))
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
                exec_record = ec.read_artifact(
                    ec.PLAN_CATALOG, "executor-result", anchors,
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
            summary = ec._nonempty_text(exec_data.get("summary"))
            for change in _as_list(exec_data.get("changes")):
                if not isinstance(change, Mapping):
                    continue
                c_path = ec._nonempty_text(change.get("path"))
                c_summary = ec._nonempty_text(change.get("summary"))
                if c_path and c_summary:
                    changes.append({"path": c_path, "summary": c_summary})
            break

        product_identity = data.get("product_identity")
        nested_product_sha = (
            product_identity.get("sha256")
            if isinstance(product_identity, Mapping) and isinstance(product_identity.get("sha256"), str)
            else None
        )
        resolved_product_sha = nested_product_sha or data.get("product_sha256")
        if not isinstance(resolved_product_sha, str) or not resolved_product_sha:
            continue
        entry: dict[str, Any] = {
            "task_id": dep_id,
            "accepted_result_id": str(data["id"]),
            "accepted_result_sha256": str(record["digest"]),
            "product_sha256": str(resolved_product_sha),
            "executor_result": {"id": exec_id, "sha256": expected_sha},
            "summary": summary,
            "changes": changes,
        }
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
            oid = ec._nonempty_text(outcome.get("id"))
            ores = ec._nonempty_text(outcome.get("result"))
            osum = ec._nonempty_text(outcome.get("summary"))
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
    ec = _ec()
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
        pid = ec._nonempty_text(pdata.get("id"))
        if pid:
            phase_deps[pid] = {str(dep) for dep in _as_list(pdata.get("depends_on")) if isinstance(dep, str) and dep}
    for task_file in sorted(plan_dir.glob("*/*.task.yaml")):
        if not task_file.is_file() or task_file.is_symlink():
            continue
        try:
            tdata = read_yaml_mapping(task_file)
        except (OSError, SystemExit):
            continue
        tid = ec._nonempty_text(tdata.get("id"))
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
    ec = _ec()
    members = ec._portable_workspace_members(root)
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
            mod_repo = ec._nonempty_text(mod.get("repository_id"))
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
    ec = _ec()
    root, task_path, task, phase, records, source_paths = ec._task_context(
        args, task_override=task_override
    )
    task_id = ec._artifact_id(task, "id", task_path)
    plan_id = ec._artifact_id(task, "plan_id", task_path)
    phase_id = ec._artifact_id(task, "phase_id", task_path)
    task_root = root / ".work-bundle/orchestration/plan"
    plan_state = task_path.resolve().relative_to(task_root.resolve()).parts[0]
    source_ids = list(dict.fromkeys(str(item) for item in _as_list(task.get("source_ids"))))
    if not source_ids:
        raise SystemExit(f"Task has no source_ids: {task_path}")
    for identifier in source_ids:
        ec._assert_not_excellence_proposal_id(identifier, "compiled briefs")
        if not ec.SOURCE_ID_RE.fullmatch(identifier) or identifier not in records:
            sources = ", ".join(path.as_posix() for path in source_paths)
            raise SystemExit(f"Unresolved source ID {identifier}; searched: {sources}")

    files = task.get("files") if isinstance(task.get("files"), dict) else {}
    read_files = ec._task_scope_paths(
        _as_list(files.get("read")) or _as_list(task.get("source_files")), root, "read scope"
    )
    write_files = ec._task_scope_paths(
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
        spec_id = ec._nonempty_text(source.get("id"))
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
    ec._validate_portable_remote_external_targets(root, _as_list(interfaces.get("external_targets")))

    validation_value = ec._compile_task_validation(task)
    executor_profile = ec._compile_executor_profile(task, task_path)
    evidence_applicability = ec.task_evidence_applicability(task)

    resolved_goal = ec._nonempty_text(task.get("name")) or task_id
    truth_basis = ec._compile_truth_basis(task, records, source_paths)
    obligations = ec._compile_obligations(
        source_ids, records, truth_basis, source_kinds, source_origins
    )
    decisions = [decisions_by_id[dec_id] for dec_id in sorted(decisions_by_id)]
    validation = [
        {
            key: (
                ec._compile_validation_references(value, records)
                if key == "proves"
                else value
            )
            for key, value in item.items()
        }
        for item in validation_value
    ]
    evidence_capability = ec._compile_evidence_capability(task, task_id, source_ids, validation)
    acceptance_review = task.get("acceptance_review")
    if acceptance_review in (None, {}):
        review_required = True
    elif not isinstance(acceptance_review, dict):
        raise SystemExit(f"Task acceptance_review must be a mapping: {task_path}")
    else:
        review_required = acceptance_review.get("required", True)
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
            "consumes": ec._retain_source_references(_as_list(interfaces.get("consumes")), records),
            "produces": ec._retain_source_references(_as_list(interfaces.get("produces")), records),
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
        clean_record = ec._strip_source_id_prefix(identifier, records[identifier])
        if not ec._contains_resolved_source_record(brief, clean_record):
            raise SystemExit(
                f"Source ID {identifier} from {', '.join(path.as_posix() for path in source_paths)} "
                "is not allocated to a resolved task-brief field"
            )
    ec._assert_no_credential_values(brief, "task brief")
    ec._validate_compiled_task_brief_v2(brief)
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


def static_task_brief(root: Path, task_path: Path) -> dict[str, Any]:
    """Compile one task's static authority without runtime bindings or dependency results."""
    ec = _ec()
    task, _ = _read_structured(task_path)
    ec._assert_static_task_fields(task, task_path)
    ec._check_task_source_local_execution_artifacts(root, task, task_path, allow_registry=True)
    return ec.compile_task_authority(root, task_path)


def build_task_brief(args: argparse.Namespace) -> Path:
    ec = _ec()
    target, brief = _compile_task_brief(args)
    ec._apply_local_remote_execution_preflight(args, brief["task_brief"])
    ec._assert_no_credential_values(brief, "task brief")
    ec._maybe_bind_execution_from_args(args, brief["task_brief"])
    ec._assert_no_credential_values(brief, "task brief")
    ec._validate_compiled_task_brief_v2(brief)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, ("\n".join(ec._dump_yaml(brief)) + "\n").encode("utf-8"))
    from execution_status import best_effort_sync_task_progress
    control_root = Path(str((brief["task_brief"].get("workspace") or {}).get("root") or ec.resolve_workspace_root(args)))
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
    ec = _ec()
    target = ec.build_task_brief(args)
    print(target.relative_to(ec.resolve_workspace_root(args)).as_posix())
