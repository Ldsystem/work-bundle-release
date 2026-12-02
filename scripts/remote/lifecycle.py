"""Lifecycle operations: doctor, finalize, prune, mirror-clean, detach cleanup, and redacted status --json."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

from pathlib import Path, PurePosixPath, PureWindowsPath
import shlex
import shutil
from typing import Any, Callable, Mapping
from uuid import uuid4

sys.modules.setdefault("wb_remote_lifecycle", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models as _models_init  # noqa: E402

models = _models_init.load_remote_module("models")
registry = models.load_remote_module("registry")
transport = models.load_remote_module("transport")
jobs_tunnels = models.load_remote_module("jobs_tunnels")
acl = models.load_remote_module("acl")


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _is_safe_remote_delete_path(remote_path: str, os_family: str) -> bool:
    """Refuse deleting system/root/home roots during remote cleanup."""
    raw = (remote_path or "").strip()
    if not raw:
        return False
    # Explicitly allow our own deterministic remote state subdir templates!
    if raw.startswith("$HOME/.local/state/work-bundle-remote/") or raw.startswith("%LOCALAPPDATA%\\work-bundle-remote\\"):
        return ".." not in raw.replace("\\", "/").split("/")
    if acl._is_system_or_root_path(raw, os_family):
        return False
    if os_family == "linux":
        parts = PurePosixPath(raw).parts
        return len(parts) >= 3
    parts_w = PureWindowsPath(raw).parts
    return len(parts_w) >= 3


def _build_remote_delete_command(remote_path: str, os_family: str, *, is_dir: bool) -> str:
    if os_family == "windows":
        if remote_path.startswith("%LOCALAPPDATA%\\"):
            rel = remote_path[len("%LOCALAPPDATA%\\") :]
            path_expr = f"(Join-Path $env:LOCALAPPDATA {_ps_quote(rel)})"
        else:
            path_expr = _ps_quote(remote_path)
        rec = " -Recurse" if is_dir else ""
        return f"$p = {path_expr}; if (Test-Path -LiteralPath $p) {{ Remove-Item -LiteralPath $p{rec} -Force }}"

    if remote_path.startswith("$HOME/"):
        rel = remote_path[len("$HOME/") :]
        q_target = f'"$HOME"/{shlex.quote(rel)}'
    else:
        q_target = shlex.quote(remote_path)
    return f"rm -rf -- {q_target}" if is_dir else f"rm -f -- {q_target}"


def _attempt_remote_delete(
    machine: models.MachineSpec,
    remote_path: str,
    *,
    is_dir: bool,
    config_root: Path | str | None,
    attribution: Mapping[str, str | None] | None,
    runner: Callable[..., Any] | None,
) -> tuple[bool, str | None]:
    if not _is_safe_remote_delete_path(remote_path, machine.os_family):
        return False, "REFUSED_UNSAFE_DELETE_PATH"
    cmd = _build_remote_delete_command(remote_path, machine.os_family, is_dir=is_dir)
    try:
        res = transport.run_remote_command(
            machine,
            None,
            cmd,
            timeout=60,
            check_keychain=True,
            config_root=config_root,
            attribution=attribution,
            runner=runner,
        )
    except models.SshRemoteError as exc:
        return False, exc.code
    if res.returncode != 0:
        return False, f"EXIT_{res.returncode}"
    return True, None


def _matches_scope(
    entry: Mapping[str, Any],
    *,
    workspace_id: str | None,
    repository_id: str | None,
    execution_id: str | None,
    machine_id: str | None,
    all_resources: bool,
) -> bool:
    if all_resources:
        return True
    if workspace_id is not None and entry.get("workspace_id") != workspace_id:
        return False
    if repository_id is not None and entry.get("repository_id") != repository_id:
        return False
    if execution_id is not None and entry.get("execution_id") != execution_id:
        return False
    if machine_id is not None and entry.get("machine_id") != machine_id:
        return False
    return True


def _add_tombstone(
    ledger: dict[str, Any],
    *,
    resource_kind: str,
    resource_id: str,
    entry: Mapping[str, Any],
    remote_path: str,
    state_rel_path: str | None,
    reason: str,
) -> str:
    now = models.utc_now_rfc3339()
    # Reuse existing pending tombstone for the same (resource_kind, resource_id) if present.
    for tid, existing in ledger["pending_cleanups"].items():
        if (
            existing.get("resource_kind") == resource_kind
            and existing.get("resource_id") == resource_id
            and existing.get("state") == "pending"
        ):
            existing["attempts"] = int(existing.get("attempts", 0)) + 1
            existing["last_attempt_at"] = now
            existing["reason"] = reason
            return tid

    tombstone_id = f"tomb-{uuid4().hex[:12]}"
    safe_rel = models.sanitize_relative_slug(state_rel_path) if state_rel_path else None
    ledger["pending_cleanups"][tombstone_id] = {
        "tombstone_id": tombstone_id,
        "resource_kind": resource_kind,
        "resource_id": resource_id,
        "workspace_id": entry.get("workspace_id"),
        "repository_id": entry.get("repository_id"),
        "environment": entry.get("environment"),
        "execution_id": entry.get("execution_id"),
        "machine_id": str(entry.get("machine_id") or "unknown"),
        "remote_path": remote_path,
        "state_rel_path": safe_rel,
        "reason": reason,
        "attempts": 1,
        "state": "pending",
        "created_at": now,
        "last_attempt_at": now,
    }
    return tombstone_id


def _remove_sync_state_file(sync_state_file: str | None, config_root: Path | str | None) -> None:
    if not sync_state_file or "/" in sync_state_file or "\\" in sync_state_file or ".." in sync_state_file:
        return
    path = models.resolve_remote_state_dir(config_root) / "sync-state" / sync_state_file
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def finalize_resources(
    *,
    config_root: Path | str | None = None,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    all_resources: bool = False,
    stop_jobs: bool = False,
    clean_mirrors: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Finalize tracked temp files, jobs, tunnels, mirrors, and ControlMaster connections with offline tombstones."""
    if not all_resources and not any([workspace_id, repository_id, execution_id, machine_id]):
        raise models.SshRemoteError(
            "FINALIZE_SCOPE_REQUIRED",
            "finalize requires at least one scope selector (--workspace-id, --repository-id, --execution-id, --machine, or --all)",
        )

    machines = registry.load_machines(config_root)
    ledger = registry.load_ledger(config_root)
    now = models.utc_now_rfc3339()

    cleaned_temp_files: list[str] = []
    cleaned_jobs: list[str] = []
    stopped_jobs: list[str] = []
    still_running_jobs: list[str] = []
    closed_tunnels: list[str] = []
    cleaned_mirrors: list[str] = []
    closed_connections: list[str] = []
    pending_recorded: list[str] = []
    errors: list[dict[str, Any]] = []

    def _machine_for(entry: Mapping[str, Any]) -> models.MachineSpec | None:
        mid = str(entry.get("machine_id") or "")
        if mid in machines:
            return machines[mid]
        if entry.get("ssh_alias"):
            os_fam = str(entry.get("os_family") or "linux")
            return models.MachineSpec(
                machine_id=mid or "unknown",
                ssh_alias=str(entry["ssh_alias"]),
                os_family=os_fam,
                arch="amd64",
                default_shell="bash" if os_fam == "linux" else "pwsh",
                default_mirror_root="/tmp" if os_fam == "linux" else r"C:\Temp",
            )
        return None

    # 1. Tracked staged temp files
    temp_updates: dict[str, str] = {}
    new_tombstones: list[dict[str, Any]] = []

    for temp_id, entry in sorted(ledger["temp_files"].items()):
        if entry.get("state") != "staged":
            continue
        if not _matches_scope(
            entry,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            machine_id=machine_id,
            all_resources=all_resources,
        ):
            continue
        machine = _machine_for(entry)
        attr = {k: entry.get(k) for k in ("workspace_id", "repository_id", "environment", "execution_id")}
        if machine is None:
            temp_updates[temp_id] = "pending-cleanup"
            new_tombstones.append(
                {
                    "resource_kind": "temp_file",
                    "resource_id": temp_id,
                    "entry": entry,
                    "remote_path": str(entry["remote_path"]),
                    "state_rel_path": entry.get("state_rel_path"),
                    "reason": "MACHINE_NOT_FOUND",
                }
            )
            continue
        ok, err_code = _attempt_remote_delete(
            machine,
            str(entry["remote_path"]),
            is_dir=False,
            config_root=config_root,
            attribution=attr,
            runner=runner,
        )
        if ok:
            temp_updates[temp_id] = "cleaned"
            cleaned_temp_files.append(temp_id)
        else:
            temp_updates[temp_id] = "pending-cleanup"
            new_tombstones.append(
                {
                    "resource_kind": "temp_file",
                    "resource_id": temp_id,
                    "entry": entry,
                    "remote_path": str(entry["remote_path"]),
                    "state_rel_path": entry.get("state_rel_path"),
                    "reason": err_code or "OFFLINE",
                }
            )

    # 2. Detached jobs
    job_updates: dict[str, str] = {}
    running_machines: set[str] = set()
    for job_id, entry in sorted(ledger["jobs"].items()):
        state = str(entry.get("state") or "")
        if state in ("cleaned", "pending-cleanup"):
            continue
        if not _matches_scope(
            entry,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            machine_id=machine_id,
            all_resources=all_resources,
        ):
            if state == "running":
                running_machines.add(str(entry.get("machine_id") or ""))
            continue

        if state in ("running", "unknown"):
            if not stop_jobs:
                still_running_jobs.append(job_id)
                running_machines.add(str(entry.get("machine_id") or ""))
                continue
            stop_res = jobs_tunnels.stop_job(job_id, config_root=config_root, runner=runner)
            if stop_res.get("state") == "stopped":
                stopped_jobs.append(job_id)
                state = "stopped"
            else:
                still_running_jobs.append(job_id)
                running_machines.add(str(entry.get("machine_id") or ""))
                errors.append({"resource_id": job_id, "code": "JOB_STOP_UNKNOWN"})
                continue

        if state in ("completed", "failed", "stopped"):
            machine = _machine_for(entry)
            remote_dir = str(entry.get("remote_dir_path") or "")
            attr = {k: entry.get(k) for k in ("workspace_id", "repository_id", "environment", "execution_id")}
            if machine is not None and remote_dir:
                ok, err_code = _attempt_remote_delete(
                    machine,
                    remote_dir,
                    is_dir=True,
                    config_root=config_root,
                    attribution=attr,
                    runner=runner,
                )
                if ok:
                    job_updates[job_id] = "cleaned"
                    cleaned_jobs.append(job_id)
                else:
                    job_updates[job_id] = "pending-cleanup"
                    new_tombstones.append(
                        {
                            "resource_kind": "job_dir",
                            "resource_id": job_id,
                            "entry": entry,
                            "remote_path": remote_dir,
                            "state_rel_path": entry.get("state_rel_dir"),
                            "reason": err_code or "OFFLINE",
                        }
                    )
            else:
                job_updates[job_id] = "cleaned"
                cleaned_jobs.append(job_id)

    # 3. Tracked SSH tunnels
    for tunnel_id, entry in sorted(ledger["tunnels"].items()):
        if entry.get("state") != "active":
            continue
        if not _matches_scope(
            entry,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            machine_id=machine_id,
            all_resources=all_resources,
        ):
            continue
        jobs_tunnels.close_tunnel(tunnel_id, config_root=config_root)
        closed_tunnels.append(tunnel_id)

    # 4. Mirrors (always clean owned execution mirrors; clean bound mirrors only when --clean-mirrors)
    mirror_updates: dict[str, str] = {}
    for mirror_id, entry in sorted(ledger["mirrors"].items()):
        if entry.get("state") != "active":
            continue
        if not _matches_scope(
            entry,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            machine_id=machine_id,
            all_resources=all_resources,
        ):
            continue
        is_exec = bool(entry.get("is_execution_mirror"))
        if not is_exec and not clean_mirrors:
            continue

        _remove_sync_state_file(entry.get("sync_state_file"), config_root)
        if entry.get("transport_used") == "local" or entry.get("machine_id") == "local":
            mirror_updates[mirror_id] = "cleaned"
            cleaned_mirrors.append(mirror_id)
            continue

        machine = _machine_for(entry)
        remote_mirror = str(entry.get("remote_mirror_root") or "")
        attr = {k: entry.get(k) for k in ("workspace_id", "repository_id", "environment", "execution_id")}
        if machine is None:
            mirror_updates[mirror_id] = "pending-cleanup"
            new_tombstones.append(
                {
                    "resource_kind": "mirror",
                    "resource_id": mirror_id,
                    "entry": entry,
                    "remote_path": remote_mirror,
                    "state_rel_path": entry.get("mirror_slug"),
                    "reason": "MACHINE_NOT_FOUND",
                }
            )
            continue
        ok, err_code = _attempt_remote_delete(
            machine,
            remote_mirror,
            is_dir=True,
            config_root=config_root,
            attribution=attr,
            runner=runner,
        )
        if ok:
            mirror_updates[mirror_id] = "cleaned"
            cleaned_mirrors.append(mirror_id)
        else:
            mirror_updates[mirror_id] = "pending-cleanup"
            new_tombstones.append(
                {
                    "resource_kind": "mirror",
                    "resource_id": mirror_id,
                    "entry": entry,
                    "remote_path": remote_mirror,
                    "state_rel_path": entry.get("mirror_slug"),
                    "reason": err_code or "OFFLINE",
                }
            )

    # 5. Unused ControlMaster connections
    conn_updates: dict[str, str] = {}
    for conn_id, entry in sorted(ledger["connections"].items()):
        if entry.get("state") != "active":
            continue
        if not _matches_scope(
            entry,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            machine_id=machine_id,
            all_resources=all_resources,
        ):
            continue
        if str(entry.get("machine_id") or "") in running_machines:
            continue
        transport.close_control_master(
            str(entry["ssh_alias"]),
            str(entry["control_path"]),
            runner=runner,
        )
        conn_updates[conn_id] = "closed"
        closed_connections.append(conn_id)

    # Persist all ledger updates and tombstones atomically
    def _commit(cur: dict[str, Any]) -> None:
        for tid, st in temp_updates.items():
            if tid in cur["temp_files"]:
                cur["temp_files"][tid]["state"] = st
                cur["temp_files"][tid]["updated_at"] = now
        for jid, st in job_updates.items():
            if jid in cur["jobs"]:
                cur["jobs"][jid]["state"] = st
                cur["jobs"][jid]["updated_at"] = now
        for mid, st in mirror_updates.items():
            if mid in cur["mirrors"]:
                cur["mirrors"][mid]["state"] = st
                cur["mirrors"][mid]["updated_at"] = now
        for cid, st in conn_updates.items():
            if cid in cur["connections"]:
                cur["connections"][cid]["state"] = st
                cur["connections"][cid]["updated_at"] = now
        for tomb in new_tombstones:
            tomb_id = _add_tombstone(
                cur,
                resource_kind=tomb["resource_kind"],
                resource_id=tomb["resource_id"],
                entry=tomb["entry"],
                remote_path=tomb["remote_path"],
                state_rel_path=tomb["state_rel_path"],
                reason=tomb["reason"],
            )
            pending_recorded.append(tomb_id)

    registry.mutate_ledger(_commit, config_root=config_root)

    status = "partial_offline" if pending_recorded else ("running_jobs_present" if still_running_jobs else "ok")
    return {
        "status": status,
        "scope": {
            "workspace_id": workspace_id,
            "repository_id": repository_id,
            "execution_id": execution_id,
            "machine_id": machine_id,
            "all": all_resources,
        },
        "cleaned_temp_files": cleaned_temp_files,
        "cleaned_jobs": cleaned_jobs,
        "stopped_jobs": stopped_jobs,
        "still_running_jobs": still_running_jobs,
        "closed_tunnels": closed_tunnels,
        "cleaned_mirrors": cleaned_mirrors,
        "closed_connections": closed_connections,
        "pending_cleanups_recorded": pending_recorded,
        "errors": errors,
    }


def prune_resources(
    *,
    config_root: Path | str | None = None,
    machine_id: str | None = None,
    workspace_id: str | None = None,
    drop_history: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Sweep offline pending-cleanup tombstones once hosts are reachable and reconcile local state."""
    machines = registry.load_machines(config_root)
    ledger = registry.load_ledger(config_root)
    now = models.utc_now_rfc3339()

    swept: list[str] = []
    still_pending: list[str] = []
    stale_connections: list[str] = []
    exited_tunnels: list[str] = []

    tombstone_results: dict[str, tuple[bool, str | None]] = {}
    for tomb_id, tomb in sorted(ledger["pending_cleanups"].items()):
        if tomb.get("state") != "pending":
            continue
        if machine_id is not None and tomb.get("machine_id") != machine_id:
            continue
        if workspace_id is not None and tomb.get("workspace_id") != workspace_id:
            continue
        mid = str(tomb.get("machine_id") or "")
        machine = machines.get(mid)
        if machine is None:
            tombstone_results[tomb_id] = (False, "MACHINE_NOT_FOUND")
            still_pending.append(tomb_id)
            continue
        is_dir = tomb.get("resource_kind") in ("mirror", "job_dir")
        attr = {k: tomb.get(k) for k in ("workspace_id", "repository_id", "environment", "execution_id")}
        ok, err_code = _attempt_remote_delete(
            machine,
            str(tomb["remote_path"]),
            is_dir=is_dir,
            config_root=config_root,
            attribution=attr,
            runner=runner,
        )
        tombstone_results[tomb_id] = (ok, err_code)
        if ok:
            swept.append(tomb_id)
        else:
            still_pending.append(tomb_id)

    # Reconcile local tunnels
    for tid, tun in sorted(ledger["tunnels"].items()):
        if tun.get("state") == "active" and not jobs_tunnels._is_local_pid_alive(int(tun.get("local_pid", 0))):
            exited_tunnels.append(tid)

    # Reconcile ControlMaster connections via ssh -O check
    for cid, conn in sorted(ledger["connections"].items()):
        if conn.get("state") != "active":
            continue
        if machine_id is not None and conn.get("machine_id") != machine_id:
            continue
        if workspace_id is not None and conn.get("workspace_id") != workspace_id:
            continue
        if not transport.check_control_master(str(conn["ssh_alias"]), str(conn["control_path"]), runner=runner):
            stale_connections.append(cid)

    dropped_count = 0

    def _commit(cur: dict[str, Any]) -> None:
        nonlocal dropped_count
        for tomb_id, (ok, err_code) in tombstone_results.items():
            tomb = cur["pending_cleanups"].get(tomb_id)
            if tomb is None:
                continue
            tomb["attempts"] = int(tomb.get("attempts", 0)) + 1
            tomb["last_attempt_at"] = now
            if ok:
                tomb["state"] = "swept"
                rkind = tomb.get("resource_kind")
                rid = str(tomb.get("resource_id") or "")
                coll = {"mirror": "mirrors", "temp_file": "temp_files", "job_dir": "jobs"}.get(rkind)
                if coll and rid in cur[coll]:
                    cur[coll][rid]["state"] = "cleaned"
                    cur[coll][rid]["updated_at"] = now
            elif err_code:
                tomb["reason"] = err_code

        for tid in exited_tunnels:
            if tid in cur["tunnels"]:
                cur["tunnels"][tid]["state"] = "exited"
                cur["tunnels"][tid]["updated_at"] = now
        for cid in stale_connections:
            if cid in cur["connections"]:
                cur["connections"][cid]["state"] = "stale"
                cur["connections"][cid]["updated_at"] = now

        if drop_history:
            for coll, terminal_states in (
                ("mirrors", {"cleaned"}),
                ("temp_files", {"cleaned"}),
                ("jobs", {"cleaned"}),
                ("tunnels", {"closed", "exited"}),
                ("connections", {"closed", "stale"}),
                ("pending_cleanups", {"swept"}),
            ):
                for key in list(cur[coll].keys()):
                    if cur[coll][key].get("state") in terminal_states:
                        del cur[coll][key]
                        dropped_count += 1

    registry.mutate_ledger(_commit, config_root=config_root)

    remaining = sum(
        1 for t in registry.load_ledger(config_root)["pending_cleanups"].values() if t.get("state") == "pending"
    )
    return {
        "status": "ok" if not still_pending else "partial_offline",
        "swept_tombstones": swept,
        "still_pending_tombstones": still_pending,
        "remaining_pending": remaining,
        "exited_tunnels": exited_tunnels,
        "stale_connections": stale_connections,
        "dropped_history_records": dropped_count,
    }


def clean_mirror(
    *,
    mirror_id: str | None = None,
    workspace_root: Path | str | None = None,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    environment: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Clean one tracked remote mirror (or resolved repo/env mirror) with offline tombstone fallback."""
    ledger = registry.load_ledger(config_root)
    target_mirror_ids: list[str] = []
    if mirror_id is not None:
        if mirror_id not in ledger["mirrors"]:
            raise models.SshRemoteError("MIRROR_NOT_FOUND", f"Mirror '{mirror_id}' not found in ledger", {"mirror_id": mirror_id})
        target_mirror_ids = [mirror_id]
    else:
        resolved = registry.resolve_target(
            workspace_root=workspace_root,
            workspace_id=workspace_id,
            repository_id=repository_id,
            environment=environment,
            execution_id=execution_id,
            machine_id=machine_id,
            config_root=config_root,
        )
        for mid, m in ledger["mirrors"].items():
            if m.get("remote_mirror_root") == resolved.remote_mirror_root and m.get("machine_id") == (
                resolved.machine.machine_id if resolved.machine else "local"
            ):
                target_mirror_ids.append(mid)
        if not target_mirror_ids and resolved.machine is not None and resolved.remote_mirror_root:
            ok, err_code = _attempt_remote_delete(
                resolved.machine,
                resolved.remote_mirror_root,
                is_dir=True,
                config_root=config_root,
                attribution=resolved.attribution(),
                runner=runner,
            )
            if not ok:
                raise models.SshRemoteError(
                    "MIRROR_CLEAN_FAILED",
                    f"Failed to clean remote mirror on {resolved.machine.machine_id}: {err_code}",
                )
            return {"status": "ok", "cleaned_mirrors": [resolved.mirror_slug], "pending_cleanups_recorded": []}

    machines = registry.load_machines(config_root)
    cleaned: list[str] = []
    pending: list[str] = []
    now = models.utc_now_rfc3339()

    # Perform local sync-state removal and SSH remote deletion BEFORE locking resource-ledger.json
    # so ControlMaster ledger recording inside transport.run_remote_command() cannot self-deadlock.
    mirror_outcomes: list[tuple[str, dict[str, Any], bool, str | None]] = []
    for mid in target_mirror_ids:
        entry = ledger["mirrors"].get(mid)
        if entry is None:
            continue
        _remove_sync_state_file(entry.get("sync_state_file"), config_root)
        if entry.get("transport_used") == "local" or entry.get("machine_id") == "local":
            mirror_outcomes.append((mid, entry, True, None))
            continue
        machine = machines.get(str(entry.get("machine_id") or ""))
        attr = {k: entry.get(k) for k in ("workspace_id", "repository_id", "environment", "execution_id")}
        if machine is None:
            mirror_outcomes.append((mid, entry, False, "MACHINE_NOT_FOUND"))
            continue
        ok, err_code = _attempt_remote_delete(
            machine,
            str(entry["remote_mirror_root"]),
            is_dir=True,
            config_root=config_root,
            attribution=attr,
            runner=runner,
        )
        mirror_outcomes.append((mid, entry, ok, err_code))

    def _commit(cur: dict[str, Any]) -> None:
        for mid, orig_entry, ok, err_code in mirror_outcomes:
            entry = cur["mirrors"].get(mid)
            if entry is None:
                continue
            if ok:
                entry["state"] = "cleaned"
                entry["updated_at"] = now
                cleaned.append(mid)
            else:
                entry["state"] = "pending-cleanup"
                entry["updated_at"] = now
                tid = _add_tombstone(
                    cur,
                    resource_kind="mirror",
                    resource_id=mid,
                    entry=orig_entry,
                    remote_path=str(orig_entry["remote_mirror_root"]),
                    state_rel_path=orig_entry.get("mirror_slug"),
                    reason=err_code or "OFFLINE",
                )
                pending.append(tid)

    registry.mutate_ledger(_commit, config_root=config_root)
    return {
        "status": "partial_offline" if pending else "ok",
        "cleaned_mirrors": cleaned,
        "pending_cleanups_recorded": pending,
    }


def cleanup_workspace_local_state(
    workspace_id: str,
    *,
    keep_bindings: bool = False,
    config_root: Path | str | None = None,
) -> dict[str, Any]:
    """Offline-safe local state cleanup for wb.py detach-workspace (zero SSH required)."""
    removed_bindings = False if keep_bindings else registry.remove_workspace_bindings(workspace_id, config_root=config_root)
    removed_sync_states: list[str] = []
    closed_tunnels: list[str] = []
    state_dir = models.resolve_remote_state_dir(config_root)
    if not state_dir.is_dir():
        return {
            "workspace_id": workspace_id,
            "removed_bindings": removed_bindings,
            "removed_sync_states": removed_sync_states,
            "closed_tunnels": closed_tunnels,
        }

    ledger = registry.load_ledger(config_root)
    for tid, tun in sorted(ledger["tunnels"].items()):
        if tun.get("workspace_id") == workspace_id and tun.get("state") == "active":
            jobs_tunnels.close_tunnel(tid, config_root=config_root)
            closed_tunnels.append(tid)

    now = models.utc_now_rfc3339()

    def _clean_local(cur: dict[str, Any]) -> None:
        for mid, mirror in list(cur["mirrors"].items()):
            if mirror.get("workspace_id") != workspace_id:
                continue
            sf = mirror.get("sync_state_file")
            if sf:
                _remove_sync_state_file(sf, config_root)
                removed_sync_states.append(sf)
            mirror["state"] = "cleaned"
            mirror["updated_at"] = now

    registry.mutate_ledger(_clean_local, config_root=config_root)
    return {
        "workspace_id": workspace_id,
        "removed_bindings": removed_bindings,
        "removed_sync_states": removed_sync_states,
        "closed_tunnels": closed_tunnels,
    }


def run_doctor(
    *,
    config_root: Path | str | None = None,
    workspace_root: Path | str | None = None,
    machine_id: str | None = None,
    check_ssh: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Diagnose local SSH remote infrastructure, schemas, bindings, ControlMaster, and workspace readiness."""
    cfg = models.resolve_config_root(config_root)
    state_dir = models.resolve_remote_state_dir(cfg)
    warnings: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    tools = {name: bool(shutil.which(name)) for name in ("ssh", "ssh-add", "ssh-keygen", "tar", "rsync")}
    if not tools["ssh"]:
        failures.append({"code": "SSH_BINARY_MISSING", "message": "OpenSSH client 'ssh' not found on PATH"})

    cm_path, cm_fallback = transport.control_master_path(config_root=cfg, ensure_dir=False)
    control_master_info = {
        "supported": sys.platform != "win32",
        "uses_short_fallback": cm_fallback,
        "platform": sys.platform,
    }

    machines: dict[str, models.MachineSpec] = {}
    try:
        machines = registry.load_machines(cfg)
    except models.SshRemoteError as exc:
        failures.append({"code": exc.code, "message": exc.message})

    legacy_bindings = False
    bindings_doc: dict[str, Any] = {"schema_version": 1, "workspaces": {}}
    try:
        bindings_doc = registry.load_bindings_doc(cfg, allow_legacy=True)
        legacy_bindings = registry.is_legacy_bindings_doc(bindings_doc)
        if legacy_bindings:
            warnings.append(
                {
                    "code": "LEGACY_BINDINGS_DETECTED",
                    "message": "bindings.yaml uses legacy workspace_root keys; run 'remote.py migrate-bindings'",
                }
            )
    except models.SshRemoteError as exc:
        failures.append({"code": exc.code, "message": exc.message})

    ledger = registry.empty_ledger()
    try:
        ledger = registry.load_ledger(cfg)
    except models.SshRemoteError as exc:
        failures.append({"code": exc.code, "message": exc.message})

    pending_count = sum(1 for t in ledger["pending_cleanups"].values() if t.get("state") == "pending")
    if pending_count:
        warnings.append(
            {
                "code": "PENDING_CLEANUPS_PRESENT",
                "message": f"{pending_count} pending-cleanup tombstone(s) await 'remote.py prune'",
            }
        )
    staged_temps = sum(1 for t in ledger["temp_files"].values() if t.get("state") == "staged")
    if staged_temps:
        warnings.append(
            {
                "code": "STAGED_TEMP_FILES_PRESENT",
                "message": f"{staged_temps} tracked remote temp file(s) remain staged; run 'remote.py finalize'",
            }
        )

    workspace_readiness: dict[str, Any] | None = None
    ws_root = Path(workspace_root).expanduser().resolve() if workspace_root else registry.find_workspace_root_upward()
    if ws_root is not None and (ws_root / ".work-bundle" / "project.yaml").is_file():
        try:
            listing = registry.list_repository_bindings(workspace_root=ws_root, config_root=cfg)
            unbound_required: list[dict[str, str]] = []
            for repo in listing["repositories"]:
                if repo.get("mode") == "required":
                    for env_row in repo.get("environments") or []:
                        if not env_row.get("binding") or not env_row.get("machine_registered"):
                            unbound_required.append(
                                {
                                    "repository_id": repo["repository_id"],
                                    "environment": env_row["environment"],
                                }
                            )
            if unbound_required:
                warnings.append(
                    {
                        "code": "REQUIRED_ENVIRONMENT_UNBOUND",
                        "message": "One or more required repository remote environments are unbound on this device",
                        "unbound": unbound_required,
                    }
                )
            workspace_readiness = {
                "workspace_id": listing["workspace_id"],
                "repository_count": len(listing["repositories"]),
                "unbound_required": unbound_required,
            }
        except models.SshRemoteError as exc:
            failures.append({"code": exc.code, "message": exc.message})

    ssh_checks: list[dict[str, Any]] = []
    if check_ssh:
        targets = [machines[machine_id]] if (machine_id and machine_id in machines) else list(machines.values())
        if machine_id and machine_id not in machines:
            failures.append({"code": "MACHINE_NOT_FOUND", "message": f"Machine '{machine_id}' is not registered"})
        for m in targets:
            try:
                res = transport.run_remote_command(
                    m,
                    None,
                    "echo ok" if m.os_family == "linux" else "Write-Output ok",
                    timeout=15,
                    check_keychain=True,
                    config_root=cfg,
                    runner=runner,
                )
                ssh_checks.append({"machine_id": m.machine_id, "reachable": res.returncode == 0})
            except models.SshRemoteError as exc:
                ssh_checks.append({"machine_id": m.machine_id, "reachable": False, "error_code": exc.code})
                warnings.append({"code": exc.code, "message": f"Machine '{m.machine_id}' check failed: {exc.message}"})

    status = "error" if failures else ("warn" if warnings else "ok")
    return {
        "status": status,
        "state_present": state_dir.is_dir(),
        "tools": tools,
        "control_master": control_master_info,
        "machine_count": len(machines),
        "legacy_bindings_detected": legacy_bindings,
        "pending_cleanup_count": pending_count,
        "staged_temp_file_count": staged_temps,
        "workspace_readiness": workspace_readiness,
        "ssh_checks": ssh_checks,
        "warnings": warnings,
        "failures": failures,
    }


def _screen_capabilities(probe: Mapping[str, Any] | None) -> dict[str, bool | None]:
    p = probe if isinstance(probe, Mapping) else {}
    out: dict[str, bool | None] = {}
    for key in ("has_tar", "has_rsync", "has_git", "has_python3", "has_pwsh", "has_powershell"):
        val = p.get(key)
        out[key] = bool(val) if isinstance(val, bool) else None
    return out


def _safe_basename(state_rel_path: str) -> str:
    cleaned = models.sanitize_relative_slug(state_rel_path, fallback="artifact")
    return cleaned.rsplit("/", 1)[-1]


def build_status_payload(
    *,
    config_root: Path | str | None = None,
    scope: str = "global",
    workspace_id: str | None = None,
    workspace_root: Path | str | None = None,
) -> dict[str, Any]:
    """Build strictly read-only, offline, airtight closed-allowlist remote-status-v1 JSON."""
    if scope not in ("global", "workspace"):
        raise models.SshRemoteError("INVALID_SCOPE", f"scope must be 'global' or 'workspace', got {scope!r}")

    resolved_ws_id: str | None = workspace_id
    if scope == "workspace":
        if resolved_ws_id is None and workspace_root is not None:
            project_path = Path(workspace_root).expanduser().resolve() / ".work-bundle" / "project.yaml"
            if project_path.is_file():
                doc = models.load_yaml_unique(project_path)
                raw_id = (doc.get("workspace") or {}).get("id")
                if isinstance(raw_id, str) and raw_id:
                    resolved_ws_id = raw_id
        if not resolved_ws_id:
            raise models.SshRemoteError(
                "WORKSPACE_ID_REQUIRED",
                "status --scope workspace requires --workspace-id or a valid --workspace-root",
            )
        models.validate_workspace_id(resolved_ws_id)
    else:
        resolved_ws_id = None

    cfg = models.resolve_config_root(config_root)
    state_dir = models.resolve_remote_state_dir(cfg)
    now = models.utc_now_rfc3339()

    if not state_dir.is_dir():
        empty_payload: dict[str, Any] = {
            "schema_version": 1,
            "scope": scope,
            "workspace_id": resolved_ws_id,
            "state_present": False,
            "data_freshness": "last_recorded_local_state",
            "observed_at": now,
            "summary": {
                "machine_count": 0,
                "binding_count": 0,
                "active_mirror_count": 0,
                "execution_mirror_count": 0,
                "total_mirror_bytes": 0,
                "total_mirror_files": 0,
                "active_temp_file_count": 0,
                "total_temp_bytes": 0,
                "running_job_count": 0,
                "total_job_count": 0,
                "total_job_log_bytes": 0,
                "active_tunnel_count": 0,
                "active_connection_count": 0,
                "pending_cleanup_count": 0,
            },
            "machines": [],
            "bindings": [],
            "repositories": [],
            "mirrors": [],
            "temp_files": [],
            "jobs": [],
            "tunnels": [],
            "connections": [],
            "pending_cleanups": [],
        }
        models.validate_against_schema(empty_payload, "remote-status-v1.schema.json", error_code="INVALID_STATUS_OUTPUT")
        return empty_payload

    # Strictly read-only loads; never write or create files!
    machines_map = registry.load_machines(cfg)
    bindings_raw = registry.load_bindings_doc(cfg, allow_legacy=True)
    bindings_workspaces = (
        {}
        if registry.is_legacy_bindings_doc(bindings_raw)
        else (bindings_raw.get("workspaces") or {})
    )
    ledger = registry.load_ledger(cfg)

    def _in_scope(ws: str | None) -> bool:
        return True if scope == "global" else (ws == resolved_ws_id)

    # 1. Bindings (strictly redacted: mirror_slug only, zero remote_mirror_root/local_checkout_root)
    bindings_out: list[dict[str, Any]] = []
    referenced_machines: set[str] = set()
    for ws_id_key in sorted(bindings_workspaces):
        if not _in_scope(ws_id_key):
            continue
        repos_b = (bindings_workspaces[ws_id_key] or {}).get("repositories") or {}
        for repo_id_key in sorted(repos_b):
            envs_b = (repos_b[repo_id_key] or {}).get("environments") or {}
            for env_key in sorted(envs_b):
                b_entry = envs_b[env_key] or {}
                mid = str(b_entry.get("machine_id") or "")
                referenced_machines.add(mid)
                bindings_out.append(
                    {
                        "workspace_id": ws_id_key,
                        "repository_id": repo_id_key,
                        "environment": env_key,
                        "machine_id": mid,
                        "mirror_slug": models.compute_mirror_slug(repository_id=repo_id_key, environment=env_key),
                        "preferred_sync": str(b_entry.get("preferred_sync") or "auto"),
                        "updated_at": str(b_entry["updated_at"]) if b_entry.get("updated_at") else None,
                    }
                )

    # 2. Mirrors
    mirrors_out: list[dict[str, Any]] = []
    for mid in sorted(ledger["mirrors"]):
        m = ledger["mirrors"][mid]
        if not _in_scope(m.get("workspace_id")):
            continue
        referenced_machines.add(str(m["machine_id"]))
        mirrors_out.append(
            {
                "mirror_id": str(m["mirror_id"]),
                "workspace_id": m.get("workspace_id"),
                "repository_id": m.get("repository_id"),
                "environment": m.get("environment"),
                "execution_id": m.get("execution_id"),
                "machine_id": str(m["machine_id"]),
                "mirror_slug": models.sanitize_relative_slug(m.get("mirror_slug"), fallback="mirror"),
                "is_execution_mirror": bool(m.get("is_execution_mirror")),
                "transport_used": m.get("transport_used"),
                "candidate_digest": m.get("candidate_digest"),
                "file_count": int(m.get("file_count", 0)),
                "total_bytes": int(m.get("total_bytes", 0)),
                "state": str(m["state"]),
                "last_synced_at": m.get("last_synced_at"),
                "updated_at": str(m["updated_at"]),
            }
        )

    # 3. Temp files (state_rel_path + basename only, ZERO remote_path!)
    temp_files_out: list[dict[str, Any]] = []
    for tid in sorted(ledger["temp_files"]):
        t = ledger["temp_files"][tid]
        if not _in_scope(t.get("workspace_id")):
            continue
        referenced_machines.add(str(t["machine_id"]))
        rel_p = models.sanitize_relative_slug(t.get("state_rel_path"), fallback="staged/artifact")
        temp_files_out.append(
            {
                "temp_id": str(t["temp_id"]),
                "workspace_id": t.get("workspace_id"),
                "repository_id": t.get("repository_id"),
                "environment": t.get("environment"),
                "execution_id": t.get("execution_id"),
                "machine_id": str(t["machine_id"]),
                "kind": str(t["kind"]),
                "state_rel_path": rel_p,
                "basename": _safe_basename(rel_p),
                "size_bytes": int(t.get("size_bytes", 0)),
                "state": str(t["state"]),
                "created_at": str(t["created_at"]),
                "updated_at": str(t["updated_at"]),
            }
        )

    # 4. Jobs (ZERO command args, ZERO remote_dir_path/remote_log_path/log tails!)
    jobs_out: list[dict[str, Any]] = []
    for jid in sorted(ledger["jobs"]):
        j = ledger["jobs"][jid]
        if not _in_scope(j.get("workspace_id")):
            continue
        referenced_machines.add(str(j["machine_id"]))
        jobs_out.append(
            {
                "job_id": str(j["job_id"]),
                "workspace_id": j.get("workspace_id"),
                "repository_id": j.get("repository_id"),
                "environment": j.get("environment"),
                "execution_id": j.get("execution_id"),
                "machine_id": str(j["machine_id"]),
                "os_family": str(j["os_family"]),
                "state": str(j["state"]),
                "pid": int(j.get("pid", 0)),
                "exit_code": j.get("exit_code"),
                "log_bytes": int(j.get("log_bytes", 0)),
                "created_at": str(j["created_at"]),
                "updated_at": str(j["updated_at"]),
                "checked_at": j.get("checked_at"),
                "stopped_at": j.get("stopped_at"),
            }
        )

    # 5. Tunnels
    tunnels_out: list[dict[str, Any]] = []
    for tid in sorted(ledger["tunnels"]):
        tu = ledger["tunnels"][tid]
        if not _in_scope(tu.get("workspace_id")):
            continue
        referenced_machines.add(str(tu["machine_id"]))
        tunnels_out.append(
            {
                "tunnel_id": str(tu["tunnel_id"]),
                "workspace_id": tu.get("workspace_id"),
                "repository_id": tu.get("repository_id"),
                "environment": tu.get("environment"),
                "execution_id": tu.get("execution_id"),
                "machine_id": str(tu["machine_id"]),
                "bind_address": str(tu["bind_address"]),
                "local_port": int(tu["local_port"]),
                "remote_host": str(tu["remote_host"]),
                "remote_port": int(tu["remote_port"]),
                "local_pid": int(tu.get("local_pid", 0)),
                "state": str(tu["state"]),
                "opened_at": str(tu["opened_at"]),
                "updated_at": str(tu["updated_at"]),
                "closed_at": tu.get("closed_at"),
            }
        )

    # 6. Connections (opaque conn_id ONLY, ZERO control_path!)
    connections_out: list[dict[str, Any]] = []
    for cid in sorted(ledger["connections"]):
        c = ledger["connections"][cid]
        if not _in_scope(c.get("workspace_id")):
            continue
        referenced_machines.add(str(c["machine_id"]))
        connections_out.append(
            {
                "conn_id": str(c["conn_id"]),
                "workspace_id": c.get("workspace_id"),
                "repository_id": c.get("repository_id"),
                "environment": c.get("environment"),
                "execution_id": c.get("execution_id"),
                "machine_id": str(c["machine_id"]),
                "ssh_alias": str(c["ssh_alias"]),
                "state": str(c["state"]),
                "created_at": str(c["created_at"]),
                "last_used_at": str(c["last_used_at"]),
                "updated_at": str(c["updated_at"]),
            }
        )

    # 7. Pending cleanups (state_rel_path ONLY, ZERO remote_path or raw error message!)
    pending_out: list[dict[str, Any]] = []
    for p_id in sorted(ledger["pending_cleanups"]):
        pc = ledger["pending_cleanups"][p_id]
        if not _in_scope(pc.get("workspace_id")):
            continue
        referenced_machines.add(str(pc["machine_id"]))
        raw_rel = pc.get("state_rel_path")
        pending_out.append(
            {
                "tombstone_id": str(pc["tombstone_id"]),
                "resource_kind": str(pc["resource_kind"]),
                "resource_id": str(pc["resource_id"]),
                "workspace_id": pc.get("workspace_id"),
                "repository_id": pc.get("repository_id"),
                "environment": pc.get("environment"),
                "execution_id": pc.get("execution_id"),
                "machine_id": str(pc["machine_id"]),
                "state_rel_path": models.sanitize_relative_slug(raw_rel) if raw_rel else None,
                "attempts": int(pc.get("attempts", 0)),
                "state": str(pc["state"]),
                "created_at": str(pc["created_at"]),
                "last_attempt_at": pc.get("last_attempt_at"),
            }
        )

    # 8. Screened machines (counts strictly computed over in-scope resources; ZERO default_mirror_root / home_dir!)
    machines_out: list[dict[str, Any]] = []
    for mid in sorted(machines_map):
        if scope == "workspace" and mid not in referenced_machines:
            continue
        spec = machines_map[mid]
        probe = spec.probe if isinstance(spec.probe, Mapping) else {}
        probed_at = str(probe["probed_at"]) if probe.get("probed_at") else None
        machines_out.append(
            {
                "machine_id": spec.machine_id,
                "ssh_alias": spec.ssh_alias,
                "os_family": spec.os_family,
                "arch": spec.arch,
                "default_shell": spec.default_shell,
                "description": spec.description,
                "probed": bool(probe),
                "probed_at": probed_at,
                "capabilities": _screen_capabilities(probe),
                "active_job_count": sum(1 for j in jobs_out if j["machine_id"] == mid and j["state"] == "running"),
                "active_tunnel_count": sum(1 for tu in tunnels_out if tu["machine_id"] == mid and tu["state"] == "active"),
                "active_connection_count": sum(1 for c in connections_out if c["machine_id"] == mid and c["state"] == "active"),
                "pending_cleanup_count": sum(1 for p in pending_out if p["machine_id"] == mid and p["state"] == "pending"),
            }
        )

    # 9. Aggregated per-repository resource consumption
    repo_keys: set[tuple[str, str]] = set()
    for coll in (bindings_out, mirrors_out, temp_files_out, jobs_out, tunnels_out, pending_out):
        for item in coll:
            ws_v = item.get("workspace_id")
            rp_v = item.get("repository_id")
            if isinstance(ws_v, str) and ws_v and isinstance(rp_v, str) and rp_v:
                repo_keys.add((ws_v, rp_v))

    repositories_out: list[dict[str, Any]] = []
    for ws_k, repo_k in sorted(repo_keys):
        r_bindings = [b for b in bindings_out if b["workspace_id"] == ws_k and b["repository_id"] == repo_k]
        r_mirrors = [m for m in mirrors_out if m["workspace_id"] == ws_k and m["repository_id"] == repo_k and m["state"] == "active"]
        r_temps = [t for t in temp_files_out if t["workspace_id"] == ws_k and t["repository_id"] == repo_k and t["state"] != "cleaned"]
        r_jobs = [j for j in jobs_out if j["workspace_id"] == ws_k and j["repository_id"] == repo_k]
        r_tunnels = [tu for tu in tunnels_out if tu["workspace_id"] == ws_k and tu["repository_id"] == repo_k and tu["state"] == "active"]
        r_pending = [p for p in pending_out if p["workspace_id"] == ws_k and p["repository_id"] == repo_k and p["state"] == "pending"]

        latest_synced = max((m["last_synced_at"] for m in r_mirrors if m.get("last_synced_at")), default=None)
        latest_mirror = next((m for m in r_mirrors if m.get("last_synced_at") == latest_synced), r_mirrors[0] if r_mirrors else None)

        repositories_out.append(
            {
                "workspace_id": ws_k,
                "repository_id": repo_k,
                "environments": [
                    {
                        "environment": b["environment"],
                        "machine_id": b["machine_id"],
                        "mirror_slug": b["mirror_slug"],
                        "preferred_sync": b["preferred_sync"],
                    }
                    for b in r_bindings
                ],
                "mirror_slug": latest_mirror["mirror_slug"] if latest_mirror else (r_bindings[0]["mirror_slug"] if r_bindings else None),
                "file_count": sum(m["file_count"] for m in r_mirrors),
                "total_bytes": sum(m["total_bytes"] for m in r_mirrors),
                "temp_bytes": sum(t["size_bytes"] for t in r_temps),
                "log_bytes": sum(j["log_bytes"] for j in r_jobs),
                "last_synced_at": latest_synced,
                "candidate_digest": latest_mirror["candidate_digest"] if latest_mirror else None,
                "active_execution_mirrors": sum(1 for m in r_mirrors if m["is_execution_mirror"]),
                "running_jobs": sum(1 for j in r_jobs if j["state"] == "running"),
                "active_tunnels": len(r_tunnels),
                "pending_cleanup_count": len(r_pending),
            }
        )

    active_mirrors = [m for m in mirrors_out if m["state"] == "active"]
    active_temps = [t for t in temp_files_out if t["state"] != "cleaned"]
    payload: dict[str, Any] = {
        "schema_version": 1,
        "scope": scope,
        "workspace_id": resolved_ws_id,
        "state_present": True,
        "data_freshness": "last_recorded_local_state",
        "observed_at": now,
        "summary": {
            "machine_count": len(machines_out),
            "binding_count": len(bindings_out),
            "active_mirror_count": len(active_mirrors),
            "execution_mirror_count": sum(1 for m in active_mirrors if m["is_execution_mirror"]),
            "total_mirror_bytes": sum(m["total_bytes"] for m in active_mirrors),
            "total_mirror_files": sum(m["file_count"] for m in active_mirrors),
            "active_temp_file_count": len(active_temps),
            "total_temp_bytes": sum(t["size_bytes"] for t in active_temps),
            "running_job_count": sum(1 for j in jobs_out if j["state"] == "running"),
            "total_job_count": len(jobs_out),
            "total_job_log_bytes": sum(j["log_bytes"] for j in jobs_out),
            "active_tunnel_count": sum(1 for tu in tunnels_out if tu["state"] == "active"),
            "active_connection_count": sum(1 for c in connections_out if c["state"] == "active"),
            "pending_cleanup_count": sum(1 for p in pending_out if p["state"] == "pending"),
        },
        "machines": machines_out,
        "bindings": bindings_out,
        "repositories": repositories_out,
        "mirrors": mirrors_out,
        "temp_files": temp_files_out,
        "jobs": jobs_out,
        "tunnels": tunnels_out,
        "connections": connections_out,
        "pending_cleanups": pending_out,
    }
    models.validate_against_schema(payload, "remote-status-v1.schema.json", error_code="INVALID_STATUS_OUTPUT")
    return payload
