"""Bounded, non-mutating plan and task execution status projection."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import yaml

import artifact_store as store
from completion_provenance import CompletionProvenanceError, ID_RE, validate_ownership_shape
from core import _infrastructure as infra
from core import resolve_workspace_root
from execution_inventory import ReadContext, _text
from invocation_observation import report_workspace
from platform_runtime import atomic_replace_bytes, contains_link_like_component
from review_identity import (
    _canonical_specification_record,
    load_canonical_plan_tree,
    plan_tree_identity_is_current,
    task_authority_identity_is_current,
)

ROOT = Path(__file__).resolve().parents[2]
CATALOG = store.CURRENT_CATALOG_PATH
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
TASK_PROGRESS_FILENAME = "task-progress.json"
TASK_PROGRESS_STATES = frozenset({"planned", "in_progress", "completed", "blocked"})
TASK_PROGRESS_SOURCES = frozenset({"build-task-brief", "write-executor-result", "set-task-progress"})
_UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")


def _normalize_progress_state(value: str) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_")
    if normalized not in TASK_PROGRESS_STATES:
        raise ValueError(
            "WB_TASK_PROGRESS_INVALID_STATE: expected one of planned, in-progress, completed, blocked"
        )
    return normalized


def _clean_optional_text(value: Any, *, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        return None
    return cleaned[:max_len]


def _task_progress_path(root: Path, plan_id: str, task_id: str) -> Path:
    return root / ".work-bundle/runtime/execution" / plan_id / task_id / TASK_PROGRESS_FILENAME


def _workspace_id_for_root(root: Path) -> str:
    ctx = ReadContext(root)
    portable = infra.validate_infrastructure_document(
        infra.parse_yaml_mapping(ctx.read(root / ".work-bundle/project.yaml", root).decode("utf-8"), source="project.yaml"),
        family="workspace-project-metadata",
        toolkit_root=ROOT,
    )
    return str(portable["workspace"]["id"])


def record_task_progress(
    workspace_root: Path,
    *,
    plan_id: str,
    task_id: str,
    state: str,
    source: str = "set-task-progress",
    owner: str | None = None,
    note: str | None = None,
    preserve_owner: bool = False,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Write one advisory runtime task-progress record without touching canonical task files."""
    if not _nullable_id(plan_id):
        raise ValueError("WB_TASK_PROGRESS_INVALID_PLAN_ID")
    if not _nullable_id(task_id):
        raise ValueError("WB_TASK_PROGRESS_INVALID_TASK_ID")
    normalized_state = _normalize_progress_state(state)
    if source not in TASK_PROGRESS_SOURCES:
        raise ValueError("WB_TASK_PROGRESS_INVALID_SOURCE")
    raw_root = Path(workspace_root).expanduser().absolute()
    if raw_root.is_symlink() or (raw_root / ".work-bundle").is_symlink():
        raise ValueError("WB_TASK_PROGRESS_WORKSPACE_INVALID")
    root = raw_root.resolve()
    wid = workspace_id or _workspace_id_for_root(root)
    target = _task_progress_path(root, plan_id, task_id)
    if contains_link_like_component(target, anchor=root):
        raise ValueError("WB_TASK_PROGRESS_PATH_UNSAFE")

    existing_owner: str | None = None
    if preserve_owner and owner is None and target.is_file() and not target.is_symlink():
        try:
            existing = json.loads(target.read_bytes())
            if (
                isinstance(existing, dict)
                and existing.get("workspace_id") == wid
                and existing.get("plan_id") == plan_id
                and existing.get("task_id") == task_id
            ):
                existing_owner = _clean_optional_text(existing.get("owner"), max_len=128)
        except (OSError, ValueError, TypeError):
            existing_owner = None

    clean_owner = _clean_optional_text(owner, max_len=128) if owner is not None else existing_owner
    clean_note = _clean_optional_text(note, max_len=240) if note is not None else None
    updated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    payload: dict[str, Any] = {
        "schema_version": 1,
        "workspace_id": wid,
        "plan_id": plan_id,
        "task_id": task_id,
        "state": normalized_state,
        "source": source,
        "updated_at": updated_at,
    }
    if clean_owner is not None:
        payload["owner"] = clean_owner
    if clean_note is not None:
        payload["note"] = clean_note

    target.parent.mkdir(parents=True, exist_ok=True)
    if contains_link_like_component(target, anchor=root):
        raise ValueError("WB_TASK_PROGRESS_PATH_UNSAFE")
    atomic_replace_bytes(target, (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    return {
        **payload,
        "path": target.relative_to(root).as_posix(),
    }


def clear_task_progress(workspace_root: Path, *, plan_id: str, task_id: str) -> bool:
    """Remove advisory runtime task-progress record when canonical terminal acceptance takes over."""
    if not _nullable_id(plan_id) or not _nullable_id(task_id):
        return False
    raw_root = Path(workspace_root).expanduser().absolute()
    if raw_root.is_symlink() or (raw_root / ".work-bundle").is_symlink():
        return False
    root = raw_root.resolve()
    target = _task_progress_path(root, plan_id, task_id)
    if not target.exists() or target.is_symlink() or contains_link_like_component(target, anchor=root):
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def best_effort_sync_task_progress(
    workspace_root: Path,
    *,
    plan_id: str,
    task_id: str,
    state: str,
    source: str,
    owner: str | None = None,
    note: str | None = None,
    preserve_owner: bool = True,
) -> None:
    """Best-effort advisory progress update; never blocks or fails canonical orchestration writers."""
    try:
        record_task_progress(
            workspace_root,
            plan_id=plan_id,
            task_id=task_id,
            state=state,
            source=source,
            owner=owner,
            note=note,
            preserve_owner=preserve_owner,
        )
    except (OSError, ValueError, TypeError, infra.InfrastructureError):
        return


def best_effort_clear_task_progress(workspace_root: Path, *, plan_id: str, task_id: str) -> None:
    """Best-effort cleanup of advisory runtime progress; never fails canonical writers."""
    try:
        clear_task_progress(workspace_root, plan_id=plan_id, task_id=task_id)
    except OSError:
        return


def _nullable_id(value: Any) -> str | None:
    return value if isinstance(value, str) and ID_RE.fullmatch(value) else None


def _iter_spec_questions(spec_data: dict[str, Any]) -> list[Any]:
    collected: list[Any] = []
    ctx = spec_data.get("context")
    if isinstance(ctx, dict):
        ctx_questions = ctx.get("questions")
        if isinstance(ctx_questions, list):
            collected.extend(ctx_questions)
    open_questions = spec_data.get("open_questions")
    if isinstance(open_questions, list):
        collected.extend(open_questions)
    for view in ("business_flow", "implementation_flow"):
        flow = spec_data.get(view)
        if not isinstance(flow, dict):
            continue
        nodes = flow.get("nodes")
        if not isinstance(nodes, list):
            continue
        for node in nodes:
            if not isinstance(node, dict):
                continue
            node_ctx = node.get("context")
            if not isinstance(node_ctx, dict):
                continue
            node_questions = node_ctx.get("questions")
            if isinstance(node_questions, list):
                collected.extend(node_questions)
    return collected


def _blocking_open_questions(spec_data: dict[str, Any]) -> int:
    questions = _iter_spec_questions(spec_data)
    if not questions:
        return 0
    seen_ids: set[str] = set()
    count = 0
    for item in questions:
        if isinstance(item, dict):
            raw_id = item.get("id")
            if isinstance(raw_id, str) and raw_id.strip():
                qid = raw_id.strip().upper()
                if qid in seen_ids:
                    continue
                seen_ids.add(qid)
            status_val = item.get("status")
            status = status_val.strip().lower() if isinstance(status_val, str) else ""
            res_val = item.get("resolution")
            has_resolution = bool(res_val.strip()) if isinstance(res_val, str) else bool(res_val)
            resolved = (
                item.get("resolved") is True
                or has_resolution
                or status in ("resolved", "answered", "closed")
            )
            blocking = item.get("blocking", True) is not False
            if not resolved and blocking:
                count += 1
        elif isinstance(item, str) and item.strip():
            count += 1
    return count


def _latest_by(
    items: list[dict[str, Any]],
    key_fn,
    *,
    prefer_active: bool = False,
) -> dict[Any, dict[str, Any]]:
    chosen: dict[Any, tuple[tuple[int, str, str], dict[str, Any]]] = {}
    for row in items:
        k = key_fn(row)
        if not isinstance(k, str) or not k:
            continue
        prev = chosen.get(k)
        stamp = (
            1 if (prefer_active and row.get("state") == "active") else 0,
            str(row["data"].get("accepted_at") or row["data"].get("last_updated") or row["data"].get("date_created") or ""),
            row["path"],
        )
        if prev is None or stamp > prev[0]:
            chosen[k] = (stamp, row)
    return {k: v[1] for k, v in chosen.items()}


def _is_canonical_accepted_row(
    row: dict[str, Any],
    pid: str,
    task_ids: set[str],
    *,
    allowed_states: tuple[str, ...],
) -> bool:
    if row.get("state") not in allowed_states:
        return False
    data = row.get("data")
    if not isinstance(data, dict) or data.get("plan_id") != pid:
        return False
    tid = _nullable_id(data.get("task_id"))
    rid = _nullable_id(row.get("id"))
    if tid is None or rid is None or tid not in task_ids:
        return False
    return row.get("path") == (
        f".work-bundle/orchestration/result/accepted/{row['state']}/{pid}/{tid}/{rid}.accepted-task-result.yaml"
    )


def _scan_family(
    ctx: ReadContext,
    catalog: dict[str, Any],
    family: str,
    states: tuple[str, ...],
    diagnostics: list[dict[str, Any]],
    *,
    plan_id: str | None = None,
    only_ids: set[str] | frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    policy = store.family_policy(catalog, family)
    rows: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    id_targets = sorted(only_ids) if only_ids is not None else ["*"]
    for variant in store.family_variants(policy):
        template = str(variant["locator"]["template"])
        for state in states:
            if state not in variant["lifecycle"]["states"]:
                continue
            for item_id in id_targets:
                values = {"state": state, "id": item_id, "plan": plan_id or "*", "phase": "*", "task": "*", "source_spec": "*"}
                pattern = re.sub(r"\{([^}]+)\}", lambda m: str(values.get(m[1], "*")), template)
                for path in sorted(ctx.root.glob(pattern)):
                    rel_path = path.relative_to(ctx.root).as_posix() if path.is_relative_to(ctx.root) else str(path)
                    if rel_path in seen_paths:
                        continue
                    seen_paths.add(rel_path)
                    try:
                        raw = ctx.read(path, ctx.root)
                        if variant["representation"] == "yaml":
                            data = yaml.load(raw, Loader=_YAML_LOADER)
                        else:
                            data, _ = store.parse_markdown_artifact(raw.decode("utf-8"))
                        if not isinstance(data, dict) or not _nullable_id(data.get("id")):
                            continue
                        rows.append({
                            "id": str(data["id"]),
                            "state": state,
                            "path": path.relative_to(ctx.root).as_posix(),
                            "digest": hashlib.sha256(raw).hexdigest(),
                            "data": data,
                        })
                    except (OSError, ValueError, TypeError, yaml.YAMLError, SystemExit):
                        diagnostics.append({
                            "code": "WB_PLAN_STATUS_ARTIFACT_INVALID",
                            "plan_id": plan_id,
                            "path": path.relative_to(ctx.root).as_posix() if path.is_relative_to(ctx.root) else None,
                        })
    return rows


def _extract_ownership(
    raw_ownership: Any,
    provenance_bindings: dict[str, Any] | None,
) -> tuple[str, str | None]:
    ownership_state = "unknown"
    current_owner: str | None = None
    candidate: dict[str, Any] | None = None
    if isinstance(raw_ownership, dict):
        try:
            validated = validate_ownership_shape(raw_ownership)
            candidate = validated
            if isinstance(provenance_bindings, dict):
                prov_own = provenance_bindings.get(validated["binding_id"])
                if isinstance(prov_own, dict):
                    candidate = validate_ownership_shape(prov_own)
        except CompletionProvenanceError:
            candidate = None
    if candidate is not None:
        ownership_state = str(candidate.get("state") or "unknown")
        owner_val = candidate.get("current_owner")
        current_owner = str(owner_val) if _text(owner_val) else None
    return ownership_state, current_owner


def _read_plan_bindings(
    ctx: ReadContext,
    wid: str,
    plan_id: str,
    provenance_bindings: dict[str, Any] | None,
    diagnostics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    exec_dir = ctx.root / ".work-bundle/runtime/execution" / plan_id
    if not exec_dir.exists() or contains_link_like_component(exec_dir, anchor=ctx.root):
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(exec_dir.glob("*/execution-binding.json")):
        rel_path = path.relative_to(ctx.root).as_posix()
        try:
            data = json.loads(ctx.read(path, ctx.root))
            if (
                not isinstance(data, dict)
                or data.get("workspace_id") != wid
                or data.get("plan_id") != plan_id
            ):
                continue
            task_id = _nullable_id(data.get("task_id"))
            execution_id = _nullable_id(data.get("execution_id"))
            repository_id = _nullable_id(data.get("repository_id"))
            if not task_id or not execution_id or not repository_id:
                raise ValueError("invalid binding id")
            if path != exec_dir / task_id / "execution-binding.json":
                raise ValueError("binding path task mismatch")
            ownership_state, current_owner = _extract_ownership(data.get("ownership"), provenance_bindings)
            checkout_presence = "unknown"
            exec_path_raw = data.get("execution_path")
            if isinstance(exec_path_raw, str) and Path(exec_path_raw).is_absolute():
                ep = Path(exec_path_raw)
                if not contains_link_like_component(ep, anchor=Path(ep.anchor)):
                    checkout_presence = "present" if ep.is_dir() else "missing"
            lifecycle_status = "unknown"
            state_path_raw = data.get("state_path")
            if isinstance(state_path_raw, str) and Path(state_path_raw).is_absolute():
                sp = Path(state_path_raw)
                runtime_raw = data.get("runtime_root")
                if isinstance(runtime_raw, str) and Path(runtime_raw).is_absolute():
                    rr = Path(runtime_raw)
                    if sp.is_relative_to(rr) and not contains_link_like_component(sp, anchor=rr) and sp.is_file():
                        state_doc = json.loads(ctx.read(sp, rr))
                        st = state_doc.get("execution_workspace_state", {}).get("lifecycle_status")
                        if st in {"active", "integrated", "discarded", "retired"}:
                            lifecycle_status = st
            entry: dict[str, Any] = {
                "task_id": task_id,
                "execution_id": execution_id,
                "repository_id": repository_id,
                "ownership_state": ownership_state,
                "current_owner": current_owner,
                "checkout_presence": checkout_presence,
                "lifecycle_status": lifecycle_status,
            }
            if "phase_id" in data:
                raw_phase_id = data.get("phase_id")
                if raw_phase_id is None:
                    entry["phase_id"] = None
                else:
                    phase_id = _nullable_id(raw_phase_id)
                    if not phase_id:
                        raise ValueError("invalid binding phase_id")
                    entry["phase_id"] = phase_id
            out.append(entry)
        except (OSError, ValueError, TypeError, KeyError, CompletionProvenanceError):
            diagnostics.append({"code": "WB_PLAN_STATUS_BINDING_INVALID", "plan_id": plan_id, "path": rel_path})
    return out


def _read_plan_task_progress(
    ctx: ReadContext,
    wid: str,
    plan_id: str,
    diagnostics: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    exec_dir = ctx.root / ".work-bundle/runtime/execution" / plan_id
    if not exec_dir.exists() or contains_link_like_component(exec_dir, anchor=ctx.root):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(exec_dir.glob(f"*/{TASK_PROGRESS_FILENAME}")):
        rel_path = path.relative_to(ctx.root).as_posix()
        try:
            data = json.loads(ctx.read(path, ctx.root))
            if (
                not isinstance(data, dict)
                or data.get("schema_version") != 1
                or data.get("workspace_id") != wid
                or data.get("plan_id") != plan_id
            ):
                raise ValueError("invalid progress envelope")
            task_id = _nullable_id(data.get("task_id"))
            if not task_id or path != exec_dir / task_id / TASK_PROGRESS_FILENAME:
                raise ValueError("progress path task mismatch")
            state = data.get("state")
            if state not in TASK_PROGRESS_STATES:
                raise ValueError("invalid progress state")
            updated_at = data.get("updated_at")
            if not isinstance(updated_at, str) or not _UTC_ISO_RE.fullmatch(updated_at):
                raise ValueError("invalid progress timestamp")
            entry: dict[str, Any] = {
                "task_id": task_id,
                "state": state,
                "updated_at": updated_at,
            }
            owner = _clean_optional_text(data.get("owner"), max_len=128)
            if owner is not None:
                entry["owner"] = owner
            note = _clean_optional_text(data.get("note"), max_len=240)
            if note is not None:
                entry["note"] = note
            out[task_id] = entry
        except (OSError, ValueError, TypeError, KeyError):
            diagnostics.append({"code": "WB_PLAN_STATUS_PROGRESS_INVALID", "plan_id": plan_id, "path": rel_path})
    return out


def _review_target_sha256(review_data: dict[str, Any]) -> Any:
    target = review_data.get("target")
    if isinstance(target, dict) and target.get("sha256") is not None:
        return target.get("sha256")
    return review_data.get("target_sha256")


def _collect_outline_settled_plan_ids(ctx: ReadContext, catalog: dict[str, Any]) -> set[str]:
    settled: set[str] = set()
    outlines = _scan_family(ctx, catalog, "outline-specification", ("active", "archived"), [])
    for row in outlines:
        rid = row["id"]
        state = row["state"]
        if row.get("path") not in {
            f".work-bundle/orchestration/outline/{state}/{rid}.outline.yaml",
            f".work-bundle/orchestration/outline/{state}/{rid}.outline.md",
        }:
            continue
        stages = row["data"].get("stages")
        if not isinstance(stages, list):
            continue
        for stage in stages:
            if not isinstance(stage, dict) or stage.get("disposition") not in {"accepted", "omitted"}:
                continue
            closure = stage.get("closure")
            if isinstance(closure, dict):
                closed_pid = _nullable_id(closure.get("plan_id"))
                if closed_pid is not None:
                    settled.add(closed_pid)
    return settled


def _is_integrated_converged(
    root: Path,
    pid: str,
    spec_id: str,
    plan_state: str,
    plan_finals: list[dict[str, Any]],
    plan_reviews: list[dict[str, Any]],
    accepted_by_task: dict[str, dict[str, Any]],
    task_ids: set[str],
    cached_plan_tree: dict[str, Any],
    cached_spec_record: dict[str, Any],
) -> bool:
    if not task_ids or len(accepted_by_task) != len(task_ids):
        return False
    active_reviews_by_id = {
        r["id"]: r
        for r in plan_reviews
        if r.get("state") == "active"
        and r.get("path") == f".work-bundle/orchestration/review/implementation/active/{pid}/{r['id']}.implementation-review.yaml"
    }
    for final in plan_finals:
        if final.get("state") != "active":
            continue
        if final.get("path") != f".work-bundle/orchestration/review/final/active/{pid}/{final['id']}.final-workflow-review.yaml":
            continue
        fdata = final["data"]
        if fdata.get("verdict") != "accept" or fdata.get("specification_id") != spec_id:
            continue
        plan_identity = fdata.get("plan_identity")
        candidate = fdata.get("candidate_identity")
        candidate_sha = candidate.get("sha256") if isinstance(candidate, dict) else None
        if not isinstance(plan_identity, dict) or not isinstance(candidate_sha, str) or not candidate_sha:
            continue
        raw_accepted = fdata.get("accepted_results")
        if not isinstance(raw_accepted, list) or len(raw_accepted) != len(task_ids):
            continue
        seen_tasks: set[str] = set()
        accepted_match = True
        for ref in raw_accepted:
            if not isinstance(ref, dict):
                accepted_match = False
                break
            tid = _nullable_id(ref.get("task_id"))
            rid = _nullable_id(ref.get("id"))
            sha = ref.get("sha256")
            if tid is None or rid is None or not isinstance(sha, str) or tid in seen_tasks:
                accepted_match = False
                break
            acc = accepted_by_task.get(tid)
            if acc is None or acc["id"] != rid or acc["digest"] != sha:
                accepted_match = False
                break
            seen_tasks.add(tid)
        if not accepted_match or seen_tasks != task_ids:
            continue
        raw_reviews = fdata.get("accepted_reviews")
        if not isinstance(raw_reviews, list) or not raw_reviews:
            continue
        try:
            if not plan_tree_identity_is_current(
                root,
                pid,
                plan_identity,
                state=plan_state,
                plan_tree=cached_plan_tree,
                specification_record=cached_spec_record,
            ):
                continue
        except (SystemExit, OSError, ValueError, TypeError, KeyError):
            continue
        integrated_count = 0
        reviews_valid = True
        for ref in raw_reviews:
            if not isinstance(ref, dict):
                reviews_valid = False
                break
            rid = _nullable_id(ref.get("id"))
            rsha = ref.get("sha256")
            rev = active_reviews_by_id.get(rid) if rid is not None else None
            if rev is None or not isinstance(rsha, str) or rev["digest"] != rsha:
                reviews_valid = False
                break
            rdata = rev["data"]
            if rdata.get("scope") != "integrated":
                continue
            rev_auth = rdata.get("authority_identity")
            try:
                rev_current = (
                    rdata.get("task_id") is None
                    and rdata.get("specification_id") == spec_id
                    and _review_target_sha256(rdata) == candidate_sha
                    and isinstance(rev_auth, dict)
                    and plan_tree_identity_is_current(
                        root,
                        pid,
                        rev_auth,
                        state=plan_state,
                        plan_tree=cached_plan_tree,
                        specification_record=cached_spec_record,
                    )
                )
            except (SystemExit, OSError, ValueError, TypeError, KeyError):
                rev_current = False
            if not rev_current:
                reviews_valid = False
                break
            integrated_count += 1
        if reviews_valid and integrated_count > 0:
            return True
    return False


def collect_plan_execution_status(
    workspace_root: Path,
    *,
    plan_id: str | None = None,
    state_filter: str | None = None,
) -> dict[str, Any]:
    if plan_id is not None and not _nullable_id(plan_id):
        raise ValueError("WB_PLAN_STATUS_INVALID_PLAN_ID")
    if state_filter is not None and state_filter not in {"active", "archived"}:
        raise ValueError("WB_PLAN_STATUS_INVALID_STATE")
    root = Path(workspace_root).expanduser().absolute()
    if root.is_symlink() or (root / ".work-bundle").is_symlink():
        raise ValueError("WB_PLAN_STATUS_WORKSPACE_INVALID")
    root = root.resolve()
    ctx = ReadContext(root)
    portable = infra.validate_infrastructure_document(
        infra.parse_yaml_mapping(ctx.read(root / ".work-bundle/project.yaml", root).decode("utf-8"), source="project.yaml"),
        family="workspace-project-metadata",
        toolkit_root=ROOT,
    )
    wid = str(portable["workspace"]["id"])
    catalog = store._load_catalog_readonly(CATALOG)
    diagnostics: list[dict[str, Any]] = []
    states: tuple[str, ...] = (state_filter,) if state_filter in {"active", "archived"} else ("active", "archived")

    provenance_snapshot = ctx.provenance()
    provenance_bindings = (
        provenance_snapshot.get("bindings")
        if isinstance(provenance_snapshot, dict) and isinstance(provenance_snapshot.get("bindings"), dict)
        else None
    )
    if ctx.diagnostics:
        diagnostics.append({
            "code": "WB_PLAN_STATUS_PROVENANCE_UNAVAILABLE",
            "path": ".work-bundle/runtime/completion-provenance/completion-provenance-v1.json",
        })

    plans = _scan_family(ctx, catalog, "root-plan", states, diagnostics, plan_id=plan_id)
    if plan_id:
        plans = [p for p in plans if p["id"] == plan_id]
    spec_diag_start = len(diagnostics)
    if plan_id is not None or state_filter is not None:
        needed_spec_ids = {
            sid
            for p in plans
            if (sid := _nullable_id(p["data"].get("source_spec_id"))) is not None
        }
        specs = (
            _scan_family(ctx, catalog, "specification", ("active", "archived"), diagnostics, only_ids=needed_spec_ids)
            if needed_spec_ids
            else []
        )
    else:
        specs = _scan_family(ctx, catalog, "specification", ("active", "archived"), diagnostics)
    spec_invalid_paths = {
        str(d.get("path"))
        for d in diagnostics[spec_diag_start:]
        if d.get("code") == "WB_PLAN_STATUS_ARTIFACT_INVALID" and isinstance(d.get("path"), str)
    }
    specs_by_id = {row["id"]: row for row in specs}

    outline_settled_plan_ids: set[str] | None = None
    plan_entries: list[dict[str, Any]] = []
    for plan in sorted(plans, key=lambda r: (0 if r["state"] == "active" else 1, r["id"])):
        pid = plan["id"]
        pdata = plan["data"]
        spec_id = _nullable_id(pdata.get("source_spec_id")) or "unknown"
        spec = specs_by_id.get(spec_id)
        spec_status = (
            str(spec["data"].get("status"))
            if spec and spec["data"].get("status") in {"draft", "verified", "superseded"}
            else "missing"
        )
        spec_state = str(spec["state"]) if spec else "missing"
        plan_status = str(pdata.get("status")) if pdata.get("status") in {"draft", "verified", "superseded"} else "draft"
        blocking_q = _blocking_open_questions(spec["data"]) if spec else 0

        auth_diag_start = len(diagnostics)
        phases = _scan_family(ctx, catalog, "phase", (plan["state"],), diagnostics, plan_id=pid)
        phases = [ph for ph in phases if ph["data"].get("plan_id") == pid]
        tasks = _scan_family(ctx, catalog, "task", (plan["state"],), diagnostics, plan_id=pid)
        tasks = [t for t in tasks if t["data"].get("plan_id") == pid]
        accepted = _scan_family(ctx, catalog, "accepted-task-result", ("active", "archived"), diagnostics, plan_id=pid)
        plan_authority_invalid = any(
            d.get("code") == "WB_PLAN_STATUS_ARTIFACT_INVALID"
            for d in diagnostics[auth_diag_start:]
        )

        final_diag_start = len(diagnostics)
        finals = _scan_family(ctx, catalog, "final-workflow-review", ("active", "archived"), diagnostics, plan_id=pid)
        if plan["state"] == "archived" and any(
            d.get("code") == "WB_PLAN_STATUS_ARTIFACT_INVALID"
            for d in diagnostics[final_diag_start:]
        ):
            plan_authority_invalid = True

        results = _scan_family(ctx, catalog, "executor-result", ("active", "reviewed", "archived"), diagnostics, plan_id=pid)
        reviews = _scan_family(ctx, catalog, "implementation-review", ("active", "archived"), diagnostics, plan_id=pid)
        bindings = _read_plan_bindings(ctx, wid, pid, provenance_bindings, diagnostics)
        is_archived_plan = plan["state"] == "archived"
        progress_by_task = {} if is_archived_plan else _read_plan_task_progress(ctx, wid, pid, diagnostics)

        bindings_by_task: dict[str, dict[str, Any]] = {}
        for b in bindings:
            bindings_by_task.setdefault(b["task_id"], b)
        results_by_task = _latest_by([r for r in results if r["data"].get("plan_id") == pid], lambda r: r["data"].get("task_id"))
        reviews_by_task = _latest_by(
            [r for r in reviews if r["data"].get("plan_id") == pid and r["data"].get("task_id")],
            lambda r: r["data"].get("task_id"),
            prefer_active=True,
        )
        plan_finals = [f for f in finals if f["data"].get("plan_id") == pid]
        plan_reviews = [r for r in reviews if r["data"].get("plan_id") == pid]

        phase_order = {
            str(item.get("id")): int(item.get("order", idx))
            for idx, item in enumerate(pdata.get("phase_index") or [], 1)
            if isinstance(item, dict)
        }
        ordered_phases = sorted(phases, key=lambda ph: (phase_order.get(ph["id"], int(ph["data"].get("order", 0))), ph["id"]))
        phase_task_orders = {
            ph["id"]: {
                str(item.get("id")): int(item.get("order", idx))
                for idx, item in enumerate(ph["data"].get("task_index") or [], 1)
                if isinstance(item, dict)
            }
            for ph in ordered_phases
        }

        def task_sort_key(task_row: dict[str, Any]) -> tuple[int, int, str]:
            ph_id = str(task_row["data"].get("phase_id") or "")
            p_ord = phase_order.get(ph_id, 9999)
            t_ord = phase_task_orders.get(ph_id, {}).get(task_row["id"], int(task_row["data"].get("order", 9999)))
            return (p_ord, t_ord, task_row["id"])

        ordered_tasks = sorted(tasks, key=task_sort_key)
        task_ids = {t["id"] for t in ordered_tasks}
        counts = {"total": len(ordered_tasks), "planned": 0, "in_progress": 0, "completed": 0, "blocked": 0, "accepted": 0}
        task_states: dict[str, dict[str, Any]] = {}
        first_by_bucket: dict[str, tuple[str | None, str]] = {}

        allowed_accepted_states = ("active", "archived") if is_archived_plan else ("active",)
        plan_accepted = [
            r for r in accepted
            if _is_canonical_accepted_row(r, pid, task_ids, allowed_states=allowed_accepted_states)
        ]

        accepted_by_task: dict[str, dict[str, Any]] = {}
        diverged = False
        authority_unavailable = False

        if is_archived_plan:
            selected_final = max(
                plan_finals,
                key=lambda row: (
                    1 if row["data"].get("verdict") == "accept" else 0,
                    1 if row.get("state") == "archived" else 0,
                    str(row["data"].get("last_updated") or row["data"].get("date_created") or ""),
                    row["path"],
                ),
                default=None,
            )
            raw_refs = selected_final["data"].get("accepted_results") if selected_final is not None else None
            if isinstance(raw_refs, list) and raw_refs:
                seen_final_tasks: set[str] = set()
                for ref in raw_refs:
                    if not isinstance(ref, dict):
                        authority_unavailable = True
                        continue
                    tid = _nullable_id(ref.get("task_id"))
                    rid = _nullable_id(ref.get("id"))
                    sha = ref.get("sha256")
                    if not tid or not rid or not isinstance(sha, str) or tid not in task_ids or tid in seen_final_tasks:
                        authority_unavailable = True
                        continue
                    seen_final_tasks.add(tid)
                    matches = [
                        r for r in plan_accepted
                        if r["id"] == rid and r["data"].get("task_id") == tid and r["digest"] == sha
                    ]
                    if not matches:
                        matches = [
                            r for r in plan_accepted
                            if r["id"] == rid and r["data"].get("task_id") == tid
                        ]
                    if matches:
                        accepted_by_task[tid] = max(
                            matches,
                            key=lambda r: (1 if r.get("state") == "active" else 0, r["path"]),
                        )
                    else:
                        diagnostics.append({
                            "code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE",
                            "plan_id": pid,
                            "path": selected_final["path"],
                        })
                        authority_unavailable = True
            else:
                accepted_by_task = _latest_by(plan_accepted, lambda r: r["data"].get("task_id"), prefer_active=True)

            active_plan_dir = root / ".work-bundle/orchestration/plan/active" / pid
            if active_plan_dir.exists() or active_plan_dir.is_symlink():
                if contains_link_like_component(active_plan_dir, anchor=root) or not active_plan_dir.is_dir():
                    plan_authority_invalid = True
                else:
                    for probe_path in sorted(
                        [*active_plan_dir.glob("*.phase.yaml"), *active_plan_dir.glob("*/*.task.yaml")]
                    ):
                        try:
                            if (
                                contains_link_like_component(probe_path, anchor=root)
                                or probe_path.is_symlink()
                                or not probe_path.is_file()
                            ):
                                plan_authority_invalid = True
                                break
                            ctx.read(probe_path, ctx.root)
                        except (OSError, ValueError, TypeError, SystemExit):
                            plan_authority_invalid = True
                            break
        else:
            accepted_by_task = _latest_by(plan_accepted, lambda r: r["data"].get("task_id"), prefer_active=True)

        spec_authority_invalid = any(f"/{spec_id}." in p for p in spec_invalid_paths)
        orch_dir = root / ".work-bundle/orchestration"
        authority_paths_safe = (
            spec is not None
            and not contains_link_like_component(orch_dir, anchor=root)
            and not spec_authority_invalid
            and not plan_authority_invalid
            and not any(
                contains_link_like_component(root / row["path"], anchor=root)
                or not (root / row["path"]).is_file()
                or (root / row["path"]).is_symlink()
                for row in (plan, spec, *phases, *tasks, *accepted_by_task.values())
            )
        )

        is_outline_settled = False
        if not is_archived_plan and accepted_by_task and authority_paths_safe:
            if outline_settled_plan_ids is None:
                outline_settled_plan_ids = _collect_outline_settled_plan_ids(ctx, catalog)
            is_outline_settled = pid in outline_settled_plan_ids
        skip_live_authority = is_archived_plan or is_outline_settled

        cached_plan_tree: dict[str, Any] | None = None
        cached_spec_record: dict[str, Any] | None = None
        authority_load_failed = False

        for task_row in ordered_tasks:
            tid = task_row["id"]
            ph_id = _nullable_id(task_row["data"].get("phase_id"))
            acc = accepted_by_task.get(tid)
            res = results_by_task.get(tid)
            rev = reviews_by_task.get(tid)
            bind = bindings_by_task.get(tid)

            if acc is not None:
                counts["accepted"] += 1
                task_states[tid] = {"state": "accepted", "basis": "accepted-result"}
                auth = acc["data"].get("authority_identity")
                if isinstance(auth, dict) and isinstance(auth.get("sha256"), str) and auth.get("id") == tid:
                    if not authority_paths_safe or authority_load_failed:
                        diagnostics.append({
                            "code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE",
                            "plan_id": pid,
                            "path": acc["path"],
                        })
                        authority_unavailable = True
                    elif not skip_live_authority:
                        try:
                            if cached_plan_tree is None:
                                cached_plan_tree = load_canonical_plan_tree(
                                    root,
                                    pid,
                                    state=plan["state"],
                                    finalization=False,
                                )
                            if cached_spec_record is None:
                                cached_spec_record = _canonical_specification_record(root, spec_id)
                            current_ok = task_authority_identity_is_current(
                                root,
                                pid,
                                tid,
                                auth,
                                state=plan["state"],
                                finalization=False,
                                accepted_results=None,
                                plan_tree=cached_plan_tree,
                                specification_record=cached_spec_record,
                            )
                        except (SystemExit, OSError, ValueError, TypeError, KeyError):
                            if cached_plan_tree is None or cached_spec_record is None:
                                authority_load_failed = True
                            diagnostics.append({
                                "code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE",
                                "plan_id": pid,
                                "path": acc["path"],
                            })
                            authority_unavailable = True
                        else:
                            if not current_ok:
                                diverged = True
                continue
            res_state = str(res["data"].get("result_state") or "") if res else ""
            rev_verdict = str(rev["data"].get("verdict") or "") if rev else ""
            own_state = str(bind["ownership_state"]) if bind else ""
            prog = progress_by_task.get(tid)
            prog_state = str(prog["state"]) if prog else ""
            if res_state == "blocked" or rev_verdict in {"repair", "blocked"}:
                bucket = "blocked"
                basis = "implementation-review" if rev_verdict in {"repair", "blocked"} else "executor-result"
            elif res_state in {"completed", "implemented"}:
                bucket = "completed"
                basis = "executor-result"
            elif prog_state in {"blocked", "completed", "in_progress"}:
                bucket = prog_state
                basis = "runtime-progress"
            elif own_state in {"active", "repair_owned", "rereview_owned", "releasable"} or res_state == "partial":
                bucket = "in_progress"
                basis = (
                    "execution-binding"
                    if own_state in {"active", "repair_owned", "rereview_owned", "releasable"}
                    else "executor-result"
                )
            else:
                bucket = "planned"
                basis = "declared"

            counts[bucket] += 1
            if bucket != "planned" or plan_status == "verified":
                first_by_bucket.setdefault(bucket, (ph_id, tid))

            state_entry: dict[str, Any] = {"state": bucket, "basis": basis}
            if prog is not None:
                state_entry["updated_at"] = prog["updated_at"]
                if prog.get("owner"):
                    state_entry["owner"] = prog["owner"]
                if prog.get("note"):
                    state_entry["note"] = prog["note"]
            if "owner" not in state_entry and bind is not None:
                bind_owner = _clean_optional_text(bind.get("current_owner"), max_len=128)
                if bind_owner is not None:
                    state_entry["owner"] = bind_owner
            task_states[tid] = state_entry

        if (
            diverged
            and not skip_live_authority
            and authority_paths_safe
            and not authority_unavailable
            and cached_plan_tree is not None
            and cached_spec_record is not None
            and _is_integrated_converged(
                root,
                pid,
                spec_id,
                plan["state"],
                plan_finals,
                plan_reviews,
                accepted_by_task,
                task_ids,
                cached_plan_tree,
                cached_spec_record,
            )
        ):
            diverged = False

        amendment_divergence: bool | None = (
            True if diverged else (None if (counts["accepted"] == 0 or authority_unavailable) else False)
        )

        active_phase_id: str | None = None
        active_task_id: str | None = None
        for bucket in ("blocked", "in_progress", "completed", "planned"):
            if bucket in first_by_bucket:
                active_phase_id, active_task_id = first_by_bucket[bucket]
                break

        has_active_review = any(
            r["data"].get("scope") == "integrated"
            or not r["data"].get("task_id")
            or r["data"].get("task_id") not in accepted_by_task
            for r in plan_reviews
        )
        has_live_binding = any(
            b["ownership_state"] in {"active", "repair_owned", "rereview_owned", "releasable"}
            or b["lifecycle_status"] == "active"
            for b in bindings
        )

        if plan["state"] == "archived":
            lifecycle_stage = "archived"
        elif any(f["data"].get("verdict") == "accept" for f in plan_finals) or (
            counts["total"] > 0 and counts["accepted"] == counts["total"]
        ):
            lifecycle_stage = "accepted"
        elif blocking_q > 0 or counts["blocked"] > 0:
            lifecycle_stage = "blocked"
        elif has_active_review or (counts["completed"] > 0 and (counts["completed"] + counts["accepted"] == counts["total"])):
            lifecycle_stage = "reviewing"
        elif counts["in_progress"] > 0 or counts["completed"] > 0 or counts["accepted"] > 0 or has_live_binding:
            lifecycle_stage = "executing"
        elif plan_status == "verified" and spec_status == "verified":
            lifecycle_stage = "settled"
        else:
            lifecycle_stage = "drafting"

        plan_entries.append({
            "plan_id": pid,
            "state": plan["state"],
            "plan_status": plan_status,
            "source_spec_id": spec_id,
            "spec_status": spec_status,
            "spec_state": spec_state,
            "lifecycle_stage": lifecycle_stage,
            "blocking_open_questions": blocking_q,
            "stage_counts": counts,
            "active_phase_id": active_phase_id,
            "active_task_id": active_task_id,
            "bindings": bindings,
            "task_states": task_states,
            "amendment_divergence": amendment_divergence,
        })

    clean_diags = [{k: v for k, v in d.items() if v is not None} for d in diagnostics[:128]]
    return {
        "schema_version": 1,
        "workspace_id": wid,
        "observed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "plans": plan_entries,
        "diagnostics": clean_diags,
    }


def cmd_plan_execution_status(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    try:
        result = collect_plan_execution_status(
            root,
            plan_id=getattr(args, "plan_id", None),
            state_filter=getattr(args, "state", None),
        )
    except (ValueError, infra.InfrastructureError) as exc:
        raise SystemExit(str(exc)) from None
    report_workspace(root)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def cmd_set_task_progress(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    plan_id = str(getattr(args, "plan_id", "") or "")
    task_id = str(getattr(args, "task_id", "") or "")
    if not _nullable_id(plan_id):
        raise SystemExit("WB_TASK_PROGRESS_INVALID_PLAN_ID")
    if not _nullable_id(task_id):
        raise SystemExit("WB_TASK_PROGRESS_INVALID_TASK_ID")
    tree = load_canonical_plan_tree(root, plan_id, state="active")
    if task_id not in tree["tasks"]:
        raise SystemExit(f"WB_TASK_PROGRESS_TASK_NOT_FOUND: active task '{task_id}' not found in plan '{plan_id}'")
    owner = getattr(args, "owner", None)
    note = getattr(args, "note", None)
    try:
        result = record_task_progress(
            root,
            plan_id=plan_id,
            task_id=task_id,
            state=str(args.state),
            source="set-task-progress",
            owner=owner,
            note=note,
            preserve_owner=(owner is None),
        )
    except (ValueError, infra.InfrastructureError) as exc:
        raise SystemExit(str(exc)) from None
    report_workspace(root)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
