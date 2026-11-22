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
from platform_runtime import contains_link_like_component
from review_identity import task_authority_identity_is_current

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "references/assets/orchestration/contract/artifact-family-catalog-v15.yaml"


def _nullable_id(value: Any) -> str | None:
    return value if isinstance(value, str) and ID_RE.fullmatch(value) else None


def _blocking_open_questions(spec_data: dict[str, Any]) -> int:
    ctx = spec_data.get("context")
    questions = ctx.get("questions") if isinstance(ctx, dict) else spec_data.get("open_questions")
    if not isinstance(questions, list):
        return 0
    count = 0
    for item in questions:
        if isinstance(item, dict):
            resolved = item.get("resolved") is True or bool(item.get("resolution"))
            blocking = item.get("blocking", True) is not False
            if not resolved and blocking:
                count += 1
        elif isinstance(item, str) and item.strip():
            count += 1
    return count


def _latest_by(items: list[dict[str, Any]], key_fn) -> dict[Any, dict[str, Any]]:
    chosen: dict[Any, tuple[tuple[str, str], dict[str, Any]]] = {}
    for row in items:
        k = key_fn(row)
        prev = chosen.get(k)
        stamp = (
            str(row["data"].get("accepted_at") or row["data"].get("last_updated") or row["data"].get("date_created") or ""),
            row["path"],
        )
        if prev is None or stamp > prev[0]:
            chosen[k] = (stamp, row)
    return {k: v[1] for k, v in chosen.items()}


def _scan_family(
    ctx: ReadContext,
    catalog: dict[str, Any],
    family: str,
    states: tuple[str, ...],
    diagnostics: list[dict[str, Any]],
    *,
    plan_id: str | None = None,
) -> list[dict[str, Any]]:
    policy = store.family_policy(catalog, family)
    rows: list[dict[str, Any]] = []
    for variant in store.family_variants(policy):
        template = str(variant["locator"]["template"])
        for state in states:
            if state not in variant["lifecycle"]["states"]:
                continue
            values = {"state": state, "id": "*", "plan": plan_id or "*", "phase": "*", "task": "*", "source_spec": "*"}
            pattern = re.sub(r"\{([^}]+)\}", lambda m: str(values.get(m[1], "*")), template)
            for path in sorted(ctx.root.glob(pattern)):
                try:
                    raw = ctx.read(path, ctx.root)
                    if variant["representation"] == "yaml":
                        data = yaml.safe_load(raw)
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
            out.append({
                "task_id": task_id,
                "execution_id": execution_id,
                "repository_id": repository_id,
                "ownership_state": ownership_state,
                "current_owner": current_owner,
                "checkout_presence": checkout_presence,
                "lifecycle_status": lifecycle_status,
            })
        except (OSError, ValueError, TypeError, KeyError, CompletionProvenanceError):
            diagnostics.append({"code": "WB_PLAN_STATUS_BINDING_INVALID", "plan_id": plan_id, "path": rel_path})
    return out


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
    catalog = store.load_catalog(CATALOG)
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

    specs = _scan_family(ctx, catalog, "specification", ("active", "archived"), diagnostics)
    specs_by_id = {row["id"]: row for row in specs}
    plans = _scan_family(ctx, catalog, "root-plan", states, diagnostics, plan_id=plan_id)
    if plan_id:
        plans = [p for p in plans if p["id"] == plan_id]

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

        phases = _scan_family(ctx, catalog, "phase", (plan["state"],), diagnostics, plan_id=pid)
        phases = [ph for ph in phases if ph["data"].get("plan_id") == pid]
        tasks = _scan_family(ctx, catalog, "task", (plan["state"],), diagnostics, plan_id=pid)
        tasks = [t for t in tasks if t["data"].get("plan_id") == pid]
        results = _scan_family(ctx, catalog, "executor-result", ("active", "reviewed", "archived"), diagnostics, plan_id=pid)
        reviews = _scan_family(ctx, catalog, "implementation-review", ("active", "archived"), diagnostics, plan_id=pid)
        accepted = _scan_family(ctx, catalog, "accepted-task-result", ("active", "archived"), diagnostics, plan_id=pid)
        finals = _scan_family(ctx, catalog, "final-workflow-review", ("active", "archived"), diagnostics, plan_id=pid)
        bindings = _read_plan_bindings(ctx, wid, pid, provenance_bindings, diagnostics)

        bindings_by_task: dict[str, dict[str, Any]] = {}
        for b in bindings:
            bindings_by_task.setdefault(b["task_id"], b)
        results_by_task = _latest_by([r for r in results if r["data"].get("plan_id") == pid], lambda r: r["data"].get("task_id"))
        reviews_by_task = _latest_by(
            [r for r in reviews if r["data"].get("plan_id") == pid and r["data"].get("task_id")],
            lambda r: r["data"].get("task_id"),
        )
        accepted_by_task = _latest_by([r for r in accepted if r["data"].get("plan_id") == pid], lambda r: r["data"].get("task_id"))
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
        counts = {"total": len(ordered_tasks), "planned": 0, "in_progress": 0, "completed": 0, "blocked": 0, "accepted": 0}
        first_by_bucket: dict[str, tuple[str | None, str]] = {}
        plan_accepted_refs = [
            {"id": row["id"], "task_id": row["data"]["task_id"], "sha256": row["digest"]}
            for row in accepted_by_task.values()
            if isinstance(row.get("data"), dict) and row["data"].get("task_id")
        ]
        orch_dir = root / ".work-bundle/orchestration"
        authority_paths_safe = (
            spec is not None
            and not contains_link_like_component(orch_dir, anchor=root)
            and not any(
                d.get("code") == "WB_PLAN_STATUS_ARTIFACT_INVALID"
                and (
                    d.get("plan_id") == pid
                    or (isinstance(d.get("path"), str) and f"/{spec_id}." in d["path"])
                )
                for d in diagnostics
            )
            and not any(
                contains_link_like_component(root / row["path"], anchor=root)
                or not (root / row["path"]).is_file()
                or (root / row["path"]).is_symlink()
                for row in (plan, spec, *phases, *tasks, *(r for r in accepted if r["data"].get("plan_id") == pid))
            )
        )
        diverged = False
        authority_unavailable = False

        for task_row in ordered_tasks:
            tid = task_row["id"]
            ph_id = _nullable_id(task_row["data"].get("phase_id"))
            acc = accepted_by_task.get(tid)
            res = results_by_task.get(tid)
            rev = reviews_by_task.get(tid)
            bind = bindings_by_task.get(tid)

            if acc is not None:
                counts["accepted"] += 1
                auth = acc["data"].get("authority_identity")
                if isinstance(auth, dict) and isinstance(auth.get("sha256"), str) and auth.get("id") == tid:
                    if not authority_paths_safe:
                        diagnostics.append({
                            "code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE",
                            "plan_id": pid,
                            "path": acc["path"],
                        })
                        authority_unavailable = True
                    else:
                        try:
                            current_ok = task_authority_identity_is_current(
                                root,
                                pid,
                                tid,
                                auth,
                                state=plan["state"],
                                finalization=(plan["state"] == "archived"),
                                accepted_results=plan_accepted_refs if plan["state"] == "archived" else None,
                            )
                        except (SystemExit, OSError, ValueError, TypeError, KeyError):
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
            if res_state == "blocked" or rev_verdict in {"repair", "blocked"}:
                counts["blocked"] += 1
                first_by_bucket.setdefault("blocked", (ph_id, tid))
            elif res_state in {"completed", "implemented"}:
                counts["completed"] += 1
                first_by_bucket.setdefault("completed", (ph_id, tid))
            elif own_state in {"active", "repair_owned", "rereview_owned", "releasable"} or res_state == "partial":
                counts["in_progress"] += 1
                first_by_bucket.setdefault("in_progress", (ph_id, tid))
            else:
                counts["planned"] += 1
                if plan_status == "verified":
                    first_by_bucket.setdefault("planned", (ph_id, tid))

        amendment_divergence: bool | None = (
            True if diverged else (None if (not accepted_by_task or authority_unavailable) else False)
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
