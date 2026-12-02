"""Deterministic pre-recorded staged scripts, attributed detached jobs, and Windows-portable SSH tunnels."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import base64
import ctypes
from datetime import datetime, timezone
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shlex
import signal
import subprocess
import time
from typing import Any, Callable, Sequence
from uuid import uuid4

sys.modules.setdefault("wb_remote_jobs_tunnels", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models as _models_init  # noqa: E402

models = _models_init.load_remote_module("models")
registry = models.load_remote_module("registry")
transport = models.load_remote_module("transport")
acl = models.load_remote_module("acl")


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _encode_ps_script(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _validate_id(value: str, kind: str) -> str:
    if (
        not value
        or any(ch in value for ch in ("/", "\\", "\x00", ".."))
        or not all(ch.isalnum() or ch in ("-", "_", ".") for ch in value)
    ):
        raise models.SshRemoteError(f"INVALID_{kind.upper()}_ID", f"Invalid {kind} id: {value!r}")
    return value


def _resolve_remote_cwd(remote_mirror_root: str, cwd_rel: str, os_family: str) -> str:
    if not cwd_rel or cwd_rel == ".":
        return remote_mirror_root
    if "\x00" in cwd_rel:
        raise models.SshRemoteError("INVALID_CWD", "cwd_rel contains NUL byte")
    norm = cwd_rel.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise models.SshRemoteError(
            "INVALID_CWD",
            f"cwd_rel must be relative to remote_mirror_root, got {cwd_rel!r}",
        )
    parts = [p for p in PurePosixPath(norm).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise models.SshRemoteError(
            "INVALID_CWD",
            f"cwd_rel cannot traverse above remote_mirror_root: {cwd_rel!r}",
        )
    if os_family == "windows":
        return str(PureWindowsPath(remote_mirror_root).joinpath(*parts))
    return str(PurePosixPath(remote_mirror_root).joinpath(*parts))


def _unwrap_result(result: Any) -> tuple[int, str, str]:
    if isinstance(result, dict):
        rc = int(result.get("returncode", 0))
        out = result.get("stdout", "")
        err = result.get("stderr", "")
    else:
        rc = int(getattr(result, "returncode", 0))
        out = getattr(result, "stdout", "")
        err = getattr(result, "stderr", "")
    if isinstance(out, bytes):
        out = out.decode("utf-8", errors="replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", errors="replace")
    return rc, out or "", err or ""


def _parse_kv_lines(stdout: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in stdout.splitlines():
        line = line.rstrip("\r")
        if "=" in line:
            k, v = line.split("=", 1)
            parsed[k.strip()] = v.strip()
    return parsed


def _machine_for_ledger_entry(record: dict[str, Any], config_root: Path | str | None = None) -> models.MachineSpec:
    machine_id = str(record["machine_id"])
    machines = registry.load_machines(config_root)
    if machine_id in machines:
        return machines[machine_id]
    os_family = str(record.get("os_family") or "linux")
    return models.MachineSpec(
        machine_id=machine_id,
        ssh_alias=str(record.get("ssh_alias") or machine_id),
        os_family=os_family,
        arch="amd64",
        default_shell="bash" if os_family == "linux" else "pwsh",
        default_mirror_root="/tmp" if os_family == "linux" else r"C:\Temp",
    )


def validate_external_script_acl(
    target: models.ResolvedTarget,
    script_path: str | Path,
    *,
    remote_pwd: str,
    script_args: Sequence[str] = (),
) -> tuple[Path, bytes]:
    """Validate an external script's content and invocation against the 3-factor ACL before sync or SSH."""
    if target.is_local or target.machine is None or not target.remote_mirror_root:
        raise models.SshRemoteError("REMOTE_MACHINE_REQUIRED", "Staged script execution requires a remote machine target")

    local_script = Path(script_path).expanduser().resolve()
    if not local_script.is_file():
        raise models.SshRemoteError("SCRIPT_NOT_FOUND", f"Script file does not exist: {local_script}")

    script_bytes = local_script.read_bytes()
    suffix = local_script.suffix.lower()

    if suffix in (".sh", ".bash", ".zsh", ".ps1", ".cmd", ".bat", ""):
        try:
            script_text = script_bytes.decode("utf-8")
        except UnicodeDecodeError:
            script_text = ""
        if script_text.strip():
            body_decision = acl.evaluate_command_safety(
                script_text,
                target_machine=target.machine.machine_id,
                remote_pwd=remote_pwd,
                remote_mirror_root=target.remote_mirror_root,
                os_family=target.machine.os_family,
            )
            if not body_decision.allowed:
                raise models.SshRemoteError(body_decision.code, body_decision.reason, body_decision.to_dict())

    invoke_decision = acl.evaluate_command_safety(
        f"{local_script.name} {' '.join(script_args)}".strip(),
        target_machine=target.machine.machine_id,
        remote_pwd=remote_pwd,
        remote_mirror_root=target.remote_mirror_root,
        os_family=target.machine.os_family,
    )
    if not invoke_decision.allowed:
        raise models.SshRemoteError(invoke_decision.code, invoke_decision.reason, invoke_decision.to_dict())
    return local_script, script_bytes


def stage_external_script(
    target: models.ResolvedTarget,
    script_path: str | Path,
    *,
    remote_pwd: str,
    script_args: Sequence[str] = (),
    timeout: int = 300,
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Assign a deterministic remote temp path, record it in ledger BEFORE SSH, execute, and update state."""
    local_script, script_bytes = validate_external_script_acl(
        target,
        script_path,
        remote_pwd=remote_pwd,
        script_args=script_args,
    )
    assert target.machine is not None
    suffix = local_script.suffix.lower()

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    temp_id = f"tmp-{ts}-{uuid4().hex[:8]}"
    os_family = target.machine.os_family

    if os_family == "windows":
        ext = suffix if suffix in (".ps1", ".py", ".bat", ".cmd") else ".ps1"
        state_rel_path = f"staged/{temp_id}{ext}"
        rel_win = state_rel_path.replace("/", "\\")
        remote_path = f"%LOCALAPPDATA%\\work-bundle-remote\\{rel_win}"
    else:
        ext = suffix if re.match(r"^\.[A-Za-z0-9]+$", suffix) else ".sh"
        state_rel_path = f"staged/{temp_id}{ext}"
        remote_path = f"$HOME/.local/state/work-bundle-remote/{state_rel_path}"

    now = models.utc_now_rfc3339()

    # CRITICAL: Record deterministic remote temp path in resource-ledger.json BEFORE executing SSH!
    def _record_staged(ledger: dict[str, Any]) -> None:
        ledger["temp_files"][temp_id] = {
            "temp_id": temp_id,
            "workspace_id": target.workspace_id,
            "repository_id": target.repository_id,
            "environment": target.environment,
            "execution_id": target.execution_id,
            "machine_id": target.machine.machine_id,
            "kind": "staged-script",
            "state_rel_path": state_rel_path,
            "remote_path": remote_path,
            "size_bytes": len(script_bytes),
            "state": "staged",
            "created_at": now,
            "updated_at": now,
        }

    registry.mutate_ledger(_record_staged, config_root=config_root)

    b64 = base64.b64encode(script_bytes).decode("ascii")
    if os_family == "windows":
        rel_win = state_rel_path.replace("/", "\\")
        q_args = " ".join(_ps_quote(a) for a in script_args)
        runner_expr = "& $tmp" if ext == ".ps1" else ("python $tmp" if ext == ".py" else "& cmd.exe /c $tmp")
        if q_args:
            runner_expr = f"{runner_expr} {q_args}"
        remote_cmd = (
            f"$stateRoot = Join-Path $env:LOCALAPPDATA 'work-bundle-remote'; "
            f"$tmp = Join-Path $stateRoot {_ps_quote(rel_win)}; "
            "$tmpDir = Split-Path -Parent $tmp; "
            "New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null; "
            "try { "
            f"[IO.File]::WriteAllBytes($tmp, [Convert]::FromBase64String({_ps_quote(b64)})); "
            f"{runner_expr} "
            "} finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }"
        )
    else:
        q_args = " ".join(shlex.quote(a) for a in script_args)
        if ext == ".py":
            exec_line = f'python3 "$TMP_SCRIPT" {q_args}'.strip()
        elif ext == ".bash":
            exec_line = f'bash "$TMP_SCRIPT" {q_args}'.strip()
        elif ext == ".zsh":
            exec_line = f'zsh "$TMP_SCRIPT" {q_args}'.strip()
        elif ext == ".sh":
            exec_line = f'sh "$TMP_SCRIPT" {q_args}'.strip()
        else:
            exec_line = f'"$TMP_SCRIPT" {q_args}'.strip()

        decode_expr = (
            f'printf "%s" {shlex.quote(b64)} | '
            "(base64 -d 2>/dev/null || base64 --decode 2>/dev/null || "
            'python3 -c "import base64,sys;sys.stdout.buffer.write(base64.b64decode(sys.stdin.read()))")'
        )
        remote_cmd = (
            f'TMP_DIR="$HOME/.local/state/work-bundle-remote/staged"; '
            f'TMP_SCRIPT="$HOME/.local/state/work-bundle-remote/{state_rel_path}"; '
            'mkdir -p "$TMP_DIR"; '
            "trap 'rm -f \"$TMP_SCRIPT\"' EXIT; "
            f'{decode_expr} > "$TMP_SCRIPT" && chmod +x "$TMP_SCRIPT" && {exec_line}'
        )

    res = transport.run_remote_command(
        target.machine,
        remote_pwd,
        remote_cmd,
        timeout=timeout,
        check_keychain=check_keychain,
        config_root=config_root,
        attribution=target.attribution(),
        runner=runner,
    )

    # SSH completed cleanly (exit trap/finally ran on remote host) -> mark temp file cleaned in ledger.
    cleaned_at = models.utc_now_rfc3339()

    def _mark_cleaned(ledger: dict[str, Any]) -> None:
        if temp_id in ledger["temp_files"]:
            ledger["temp_files"][temp_id]["state"] = "cleaned"
            ledger["temp_files"][temp_id]["updated_at"] = cleaned_at

    registry.mutate_ledger(_mark_cleaned, config_root=config_root)

    return {
        "temp_id": temp_id,
        "state_rel_path": state_rel_path,
        "size_bytes": len(script_bytes),
        "result": res,
    }


def start_job(
    target: models.ResolvedTarget,
    command: str,
    *,
    cwd_rel: str = "",
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Evaluate 3-factor ACL and launch an attributed detached background job on the target."""
    if not command or not command.strip():
        raise models.SshRemoteError("INVALID_COMMAND", "Job command must not be empty")
    if target.is_local or target.machine is None or not target.remote_mirror_root:
        raise models.SshRemoteError(
            "REMOTE_MACHINE_REQUIRED",
            f"Detached job execution requires a remote target with machine and mirror root (got target={target.target_name!r})",
            {"target_name": target.target_name},
        )

    remote_pwd = _resolve_remote_cwd(target.remote_mirror_root, cwd_rel, target.machine.os_family)
    decision = acl.evaluate_command_safety(
        command,
        target_machine=target.machine.machine_id,
        remote_pwd=remote_pwd,
        remote_mirror_root=target.remote_mirror_root,
        os_family=target.machine.os_family,
    )
    if not decision.allowed:
        raise models.SshRemoteError(decision.code or "ACL_BLOCKED", decision.reason, decision.to_dict())

    job_id = f"job-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
    state_rel_dir = f"jobs/{job_id}"
    os_family = target.machine.os_family

    if os_family == "windows":
        shell_exe = target.machine.default_shell or "pwsh"
        if shell_exe not in ("pwsh", "powershell", "powershell.exe"):
            shell_exe = "pwsh"
        inner_ps = (
            "$ErrorActionPreference = 'Continue'\n"
            f"Set-Location -LiteralPath {_ps_quote(remote_pwd)}\n"
            "$jobDir = Join-Path $env:LOCALAPPDATA "
            + _ps_quote(f"work-bundle-remote\\jobs\\{job_id}")
            + "\n"
            "$logFile = Join-Path $jobDir 'output.log'\n"
            "$exitFile = Join-Path $jobDir 'exit_code'\n"
            "$rc = 0\n"
            "try {\n"
            f"  & {{ {command} }} *>> $logFile\n"
            "  if ($null -ne $LASTEXITCODE) { $rc = [int]$LASTEXITCODE }\n"
            "  elseif (-not $?) { $rc = 1 }\n"
            "} catch {\n"
            "  $_ | Out-String | Add-Content -LiteralPath $logFile\n"
            "  $rc = 1\n"
            "}\n"
            "Set-Content -LiteralPath $exitFile -Value $rc -NoNewline\n"
        )
        encoded_inner = _encode_ps_script(inner_ps)
        launch_cmd = (
            "$jobDir = Join-Path $env:LOCALAPPDATA "
            + _ps_quote(f"work-bundle-remote\\jobs\\{job_id}")
            + "; "
            "New-Item -ItemType Directory -Force -Path $jobDir | Out-Null; "
            "$logFile = Join-Path $jobDir 'output.log'; "
            "$exitFile = Join-Path $jobDir 'exit_code'; "
            f"$shellExe = {_ps_quote(shell_exe)}; "
            "if (-not (Get-Command $shellExe -ErrorAction SilentlyContinue)) { $shellExe = 'powershell.exe' }; "
            f"$p = Start-Process -FilePath $shellExe -ArgumentList @('-NoProfile','-NonInteractive','-WindowStyle','Hidden','-EncodedCommand',{_ps_quote(encoded_inner)}) -WorkingDirectory {_ps_quote(remote_pwd)} -PassThru; "
            "try { $st = $p.StartTime.ToUniversalTime().ToString('o') } catch { $st = '' }; "
            'Write-Output "JOB_PID=$($p.Id)"; '
            'Write-Output "JOB_START=$st"; '
            'Write-Output "JOB_DIR=$jobDir"; '
            'Write-Output "JOB_LOG=$logFile"; '
            'Write-Output "JOB_EXIT=$exitFile"'
        )
    else:
        q_job_dir = f'"$HOME/.local/state/work-bundle-remote/jobs/{job_id}"'
        q_cmd = shlex.quote(command)
        launch_cmd = (
            f"JOB_DIR={q_job_dir}; "
            'mkdir -p "$JOB_DIR"; '
            'LOG_FILE="$JOB_DIR/output.log"; '
            'EXIT_FILE="$JOB_DIR/exit_code"; '
            f"INNER_CMD={q_cmd}; "
            "if command -v setsid >/dev/null 2>&1; then "
            'nohup setsid sh -c \'( eval "$1" ); rc=$?; printf "%s\\n" "$rc" > "$2"\' _ "$INNER_CMD" "$EXIT_FILE" </dev/null >"$LOG_FILE" 2>&1 & '
            "else "
            'nohup sh -c \'( eval "$1" ); rc=$?; printf "%s\\n" "$rc" > "$2"\' _ "$INNER_CMD" "$EXIT_FILE" </dev/null >"$LOG_FILE" 2>&1 & '
            "fi; "
            "PID=$!; "
            'LSTART=$(LC_ALL=C ps -p "$PID" -o lstart= 2>/dev/null | sed \'s/^ *//;s/ *$//\'); '
            'printf "JOB_PID=%s\\nJOB_START=%s\\nJOB_DIR=%s\\nJOB_LOG=%s\\nJOB_EXIT=%s\\n" "$PID" "$LSTART" "$JOB_DIR" "$LOG_FILE" "$EXIT_FILE"'
        )

    res = transport.run_remote_command(
        target.machine,
        remote_pwd,
        launch_cmd,
        check_keychain=check_keychain,
        config_root=config_root,
        attribution=target.attribution(),
        runner=runner,
    )
    rc, out, err = _unwrap_result(res)
    if rc != 0:
        raise models.SshRemoteError(
            "JOB_START_FAILED",
            f"Failed to start detached job on {target.machine.machine_id}: {err.strip() or f'exit {rc}'}",
            {"machine_id": target.machine.machine_id, "returncode": rc},
        )

    kv = _parse_kv_lines(out)
    raw_pid = kv.get("JOB_PID", "")
    if not raw_pid.isdigit():
        raise models.SshRemoteError(
            "JOB_START_FAILED",
            f"Remote host did not return a valid JOB_PID: {out.strip()!r}",
            {"machine_id": target.machine.machine_id},
        )

    remote_log = kv.get("JOB_LOG", "")
    remote_dir = kv.get("JOB_DIR") or (
        str(PureWindowsPath(remote_log).parent)
        if os_family == "windows" and remote_log
        else (str(PurePosixPath(remote_log).parent) if remote_log else f"$HOME/.local/state/work-bundle-remote/{state_rel_dir}")
    )

    now = models.utc_now_rfc3339()
    record: dict[str, Any] = {
        "job_id": job_id,
        "workspace_id": target.workspace_id,
        "repository_id": target.repository_id,
        "environment": target.environment,
        "execution_id": target.execution_id,
        "machine_id": target.machine.machine_id,
        "os_family": os_family,
        "ssh_alias": target.machine.ssh_alias,
        "pid": int(raw_pid),
        "start_time": kv.get("JOB_START", ""),
        "state": "running",
        "alive": True,
        "exit_code": None,
        "log_bytes": 0,
        "remote_dir_path": remote_dir,
        "remote_log_path": remote_log,
        "remote_exit_path": kv.get("JOB_EXIT", ""),
        "state_rel_dir": state_rel_dir,
        "pid_reused": False,
        "created_at": now,
        "updated_at": now,
        "checked_at": now,
        "stopped_at": None,
    }

    def _store(ledger: dict[str, Any]) -> None:
        ledger["jobs"][job_id] = record

    registry.mutate_ledger(_store, config_root=config_root)
    return dict(record)


def list_jobs(
    *,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    config_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List locally tracked detached jobs from resource-ledger.json without SSH."""
    ledger = registry.load_ledger(config_root)
    out: list[dict[str, Any]] = []
    for job_id in sorted(ledger["jobs"]):
        rec = ledger["jobs"][job_id]
        if workspace_id is not None and rec.get("workspace_id") != workspace_id:
            continue
        if repository_id is not None and rec.get("repository_id") != repository_id:
            continue
        if execution_id is not None and rec.get("execution_id") != execution_id:
            continue
        if machine_id is not None and rec.get("machine_id") != machine_id:
            continue
        out.append(dict(rec))
    return out


def _get_job_record(job_id: str, config_root: Path | str | None = None) -> dict[str, Any]:
    _validate_id(job_id, "job")
    ledger = registry.load_ledger(config_root)
    rec = ledger["jobs"].get(job_id)
    if rec is None:
        raise models.SshRemoteError("JOB_NOT_FOUND", f"Job '{job_id}' does not exist", {"job_id": job_id})
    return dict(rec)


def job_status(
    job_id: str,
    *,
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Query detached job liveness truthfully across SSH failures and PID reuse."""
    record = _get_job_record(job_id, config_root)
    machine = _machine_for_ledger_entry(record, config_root)
    pid = int(record["pid"])
    stored_start = str(record.get("start_time", ""))
    exit_path = str(record.get("remote_exit_path", ""))
    log_path = str(record.get("remote_log_path", ""))

    if machine.os_family == "windows":
        cmd = (
            f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
            "if ($null -ne $p) { "
            "try { $st = $p.StartTime.ToUniversalTime().ToString('o') } catch { $st = '' }; "
            'Write-Output "ALIVE=1"; '
            'Write-Output "START=$st" '
            "} else { "
            'Write-Output "ALIVE=0" '
            "}; "
            f"$ef = {_ps_quote(exit_path)}; "
            "if ($ef -and (Test-Path -LiteralPath $ef -PathType Leaf)) { "
            "$ec = (Get-Content -LiteralPath $ef -Raw).Trim(); "
            'Write-Output "EXIT_CODE=$ec" '
            "}; "
            f"$lf = {_ps_quote(log_path)}; "
            "if ($lf -and (Test-Path -LiteralPath $lf -PathType Leaf)) { "
            "$lb = (Get-Item -LiteralPath $lf).Length; "
            'Write-Output "LOG_BYTES=$lb" '
            "}; exit 0"
        )
    else:
        q_exit = shlex.quote(exit_path)
        q_log = shlex.quote(log_path)
        cmd = (
            f"LSTART=$(LC_ALL=C ps -p {pid} -o lstart= 2>/dev/null | sed 's/^ *//;s/ *$//'); "
            'if [ -n "$LSTART" ]; then '
            'printf "ALIVE=1\\nSTART=%s\\n" "$LSTART"; '
            "else "
            'printf "ALIVE=0\\n"; '
            "fi; "
            f"if [ -n {q_exit} ] && [ -f {q_exit} ]; then "
            f'printf "EXIT_CODE=%s\\n" "$(tr -d \'[:space:]\' < {q_exit})"; '
            "fi; "
            f"if [ -n {q_log} ] && [ -f {q_log} ]; then "
            f'printf "LOG_BYTES=%s\\n" "$(wc -c < {q_log} | tr -d \'[:space:]\')"; '
            "fi; exit 0"
        )

    now = models.utc_now_rfc3339()
    attr = {
        "workspace_id": record.get("workspace_id"),
        "repository_id": record.get("repository_id"),
        "environment": record.get("environment"),
        "execution_id": record.get("execution_id"),
    }
    try:
        res = transport.run_remote_command(
            machine,
            None,
            cmd,
            check_keychain=check_keychain,
            config_root=config_root,
            attribution=attr,
            runner=runner,
        )
        rc, out, err = _unwrap_result(res)
    except (models.SshRemoteError, subprocess.SubprocessError, OSError) as exc:
        return {
            **record,
            "state": "unknown",
            "alive": None,
            "reason": str(exc),
            "checked_at": now,
        }

    if rc != 0:
        return {
            **record,
            "state": "unknown",
            "alive": None,
            "reason": err.strip() or f"SSH status probe exited with {rc}",
            "checked_at": now,
        }

    kv = _parse_kv_lines(out)
    alive_flag = kv.get("ALIVE") == "1"
    observed_start = kv.get("START", "")
    pid_reused = bool(alive_flag and stored_start and observed_start and observed_start != stored_start)
    if pid_reused:
        alive_flag = False

    raw_exit = kv.get("EXIT_CODE", "")
    exit_code: int | None = int(raw_exit) if raw_exit.lstrip("-").isdigit() else None
    raw_log_bytes = kv.get("LOG_BYTES", "")
    log_bytes = int(raw_log_bytes) if raw_log_bytes.isdigit() else int(record.get("log_bytes", 0))

    if alive_flag:
        state = "running"
    elif exit_code is not None:
        state = "completed" if exit_code == 0 else "failed"
    else:
        state = "stopped"

    updated = {
        **record,
        "state": state,
        "alive": alive_flag,
        "exit_code": exit_code,
        "log_bytes": log_bytes,
        "pid_reused": pid_reused,
        "updated_at": now,
        "checked_at": now,
    }

    def _save(ledger: dict[str, Any]) -> None:
        ledger["jobs"][job_id] = updated

    registry.mutate_ledger(_save, config_root=config_root)
    return dict(updated)


def job_logs(
    job_id: str,
    *,
    lines: int = 100,
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Fetch trailing log lines for a detached remote job."""
    if lines < 1:
        raise models.SshRemoteError("INVALID_LINES", f"lines must be >= 1, got {lines}")
    record = _get_job_record(job_id, config_root)
    machine = _machine_for_ledger_entry(record, config_root)
    log_path = str(record.get("remote_log_path", ""))
    if not log_path:
        raise models.SshRemoteError("JOB_LOG_MISSING", f"Job '{job_id}' has no recorded remote_log_path")

    if machine.os_family == "windows":
        cmd = (
            f"$lf = {_ps_quote(log_path)}; "
            f"if (Test-Path -LiteralPath $lf -PathType Leaf) {{ Get-Content -LiteralPath $lf -Tail {int(lines)} }}"
        )
    else:
        q_log = shlex.quote(log_path)
        cmd = f"if [ -f {q_log} ]; then tail -n {int(lines)} {q_log}; fi"

    res = transport.run_remote_command(
        machine,
        None,
        cmd,
        check_keychain=check_keychain,
        config_root=config_root,
        runner=runner,
    )
    rc, out, err = _unwrap_result(res)
    if rc != 0:
        raise models.SshRemoteError(
            "JOB_LOGS_FAILED",
            f"Failed to read logs for '{job_id}': {err.strip() or f'exit {rc}'}",
            {"job_id": job_id, "returncode": rc},
        )
    observed_bytes = max(int(record.get("log_bytes", 0)), len(out.encode("utf-8")))
    if observed_bytes != int(record.get("log_bytes", 0)):
        now = models.utc_now_rfc3339()

        def _upd(ledger: dict[str, Any]) -> None:
            if job_id in ledger["jobs"]:
                ledger["jobs"][job_id]["log_bytes"] = observed_bytes
                ledger["jobs"][job_id]["updated_at"] = now

        registry.mutate_ledger(_upd, config_root=config_root)

    return {
        "job_id": job_id,
        "machine_id": machine.machine_id,
        "lines": lines,
        "log": out,
        "log_bytes": observed_bytes,
    }


def stop_job(
    job_id: str,
    *,
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Stop a detached job after verifying PID + StartTime identity."""
    record = _get_job_record(job_id, config_root)
    machine = _machine_for_ledger_entry(record, config_root)
    pid = int(record["pid"])
    stored_start = str(record.get("start_time", ""))

    if machine.os_family == "windows":
        cmd = (
            f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
            "if ($null -eq $p) { Write-Output 'STOP_RESULT=NOT_RUNNING'; exit 0 }; "
            "try { $st = $p.StartTime.ToUniversalTime().ToString('o') } catch { $st = '' }; "
            f"$expected = {_ps_quote(stored_start)}; "
            "if ($expected -and $st -and ($st -ne $expected)) { Write-Output 'STOP_RESULT=PID_REUSED'; exit 0 }; "
            f"Stop-Process -Id {pid} -Force; "
            "Write-Output 'STOP_RESULT=STOPPED'; exit 0"
        )
    else:
        q_expected = shlex.quote(stored_start)
        cmd = (
            f"LSTART=$(LC_ALL=C ps -p {pid} -o lstart= 2>/dev/null | sed 's/^ *//;s/ *$//'); "
            'if [ -z "$LSTART" ]; then printf "STOP_RESULT=NOT_RUNNING\\n"; exit 0; fi; '
            f"EXPECTED={q_expected}; "
            'if [ -n "$EXPECTED" ] && [ "$LSTART" != "$EXPECTED" ]; then printf "STOP_RESULT=PID_REUSED\\n"; exit 0; fi; '
            f"kill -TERM -- -{pid} 2>/dev/null || kill -TERM {pid} 2>/dev/null || true; "
            "sleep 0.2; "
            f"if kill -0 {pid} 2>/dev/null; then kill -KILL -- -{pid} 2>/dev/null || kill -KILL {pid} 2>/dev/null || true; fi; "
            'printf "STOP_RESULT=STOPPED\\n"; exit 0'
        )

    now = models.utc_now_rfc3339()
    try:
        res = transport.run_remote_command(
            machine,
            None,
            cmd,
            check_keychain=check_keychain,
            config_root=config_root,
            runner=runner,
        )
        rc, out, err = _unwrap_result(res)
    except (models.SshRemoteError, subprocess.SubprocessError, OSError) as exc:
        return {
            **record,
            "state": "unknown",
            "alive": None,
            "reason": str(exc),
            "checked_at": now,
        }

    if rc != 0:
        return {
            **record,
            "state": "unknown",
            "alive": None,
            "reason": err.strip() or f"SSH stop probe exited with {rc}",
            "checked_at": now,
        }

    kv = _parse_kv_lines(out)
    stop_result = kv.get("STOP_RESULT", "STOPPED")
    updated = {
        **record,
        "state": "stopped",
        "alive": False,
        "stopped_at": now,
        "updated_at": now,
        "checked_at": now,
    }

    def _save(ledger: dict[str, Any]) -> None:
        ledger["jobs"][job_id] = updated

    registry.mutate_ledger(_save, config_root=config_root)
    return {**updated, "stop_result": stop_result}


def _validate_port(port: int, name: str) -> int:
    if not isinstance(port, int) or isinstance(port, bool) or port < 1 or port > 65535:
        raise models.SshRemoteError("INVALID_PORT", f"{name} must be 1..65535, got {port!r}")
    return port


def _validate_host_token(value: str, name: str) -> str:
    if not value or any(ch.isspace() or ch in ("\x00", ";", "&", "|") for ch in value):
        raise models.SshRemoteError("INVALID_HOST", f"{name} contains invalid characters: {value!r}")
    return value


def _is_windows_host() -> bool:
    return os.name == "nt" or sys.platform == "win32"


def _is_local_pid_alive(pid: int) -> bool:
    """Cross-platform local PID liveness check (POSIX kill(0) and Windows kernel32/tasklist)."""
    if pid <= 0:
        return False
    if _is_windows_host():
        try:
            kernel32 = getattr(ctypes, "windll", None)
            if kernel32 is not None:
                process_query_limited = 0x1000
                still_active = 259
                handle = kernel32.kernel32.OpenProcess(process_query_limited, False, int(pid))
                if not handle:
                    return False
                try:
                    exit_code = ctypes.c_ulong()
                    if kernel32.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                        return int(exit_code.value) == still_active
                finally:
                    kernel32.kernel32.CloseHandle(handle)
        except Exception:
            pass
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            return f'"{int(pid)}"' in (proc.stdout or "")
        except (OSError, subprocess.SubprocessError):
            return False

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_local_pid(pid: int) -> None:
    """Cross-platform termination of a local SSH tunnel PID (no POSIX-only SIGKILL crash on Windows)."""
    if pid <= 0 or not _is_local_pid_alive(pid):
        return
    if _is_windows_host():
        try:
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        return

    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        return
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and _is_local_pid_alive(pid):
        time.sleep(0.05)
    if _is_local_pid_alive(pid):
        kill_sig = getattr(signal, "SIGKILL", signal.SIGTERM)
        try:
            os.kill(pid, kill_sig)
        except (ProcessLookupError, OSError):
            pass


def open_tunnel(
    machine: models.MachineSpec,
    *,
    local_port: int,
    remote_port: int,
    remote_host: str = "127.0.0.1",
    bind_address: str = "127.0.0.1",
    workspace_id: str | None = None,
    repository_id: str | None = None,
    environment: str | None = None,
    execution_id: str | None = None,
    check_keychain: bool = True,
    config_root: Path | str | None = None,
    spawner: Callable[..., Any] | None = None,
    keychain_runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Open a non-interactive Windows-portable SSH local port-forwarding tunnel and record in ledger."""
    _validate_port(local_port, "local_port")
    _validate_port(remote_port, "remote_port")
    _validate_host_token(bind_address, "bind_address")
    _validate_host_token(remote_host, "remote_host")

    if check_keychain and sys.platform == "darwin":
        transport.ensure_macos_keychain_identities(machine.ssh_alias, runner=keychain_runner)

    base_args = list(transport.build_ssh_base_args(machine, control_master=False, config_root=config_root))
    if not any("ExitOnForwardFailure=yes" in a for a in base_args):
        base_args.extend(["-o", "ExitOnForwardFailure=yes"])
    forward_spec = f"{bind_address}:{local_port}:{remote_host}:{remote_port}"
    cmd = [*base_args, "-N", "-T", "-L", forward_spec, machine.ssh_alias]

    if spawner is not None:
        proc = spawner(cmd)
    else:
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if _is_windows_host():
            popen_kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
            )
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)

    poll_fn = getattr(proc, "poll", None)
    if callable(poll_fn) and poll_fn() is not None:
        stderr_data = b""
        if getattr(proc, "stderr", None) is not None:
            try:
                stderr_data = proc.stderr.read()
            except Exception:
                pass
        err_text = (
            stderr_data.decode("utf-8", errors="replace")
            if isinstance(stderr_data, bytes)
            else str(stderr_data)
        )
        raise models.SshRemoteError(
            "TUNNEL_FAILED",
            f"SSH tunnel exited immediately (code {proc.returncode}): {err_text.strip()}",
            {"returncode": proc.returncode, "machine_id": machine.machine_id},
        )

    tunnel_id = f"tun-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
    now = models.utc_now_rfc3339()
    record: dict[str, Any] = {
        "tunnel_id": tunnel_id,
        "workspace_id": workspace_id,
        "repository_id": repository_id,
        "environment": environment,
        "execution_id": execution_id,
        "machine_id": machine.machine_id,
        "ssh_alias": machine.ssh_alias,
        "bind_address": bind_address,
        "local_port": int(local_port),
        "remote_host": remote_host,
        "remote_port": int(remote_port),
        "local_pid": int(proc.pid),
        "state": "active",
        "opened_at": now,
        "updated_at": now,
        "closed_at": None,
    }

    def _store(ledger: dict[str, Any]) -> None:
        ledger["tunnels"][tunnel_id] = record

    registry.mutate_ledger(_store, config_root=config_root)
    return dict(record)


def list_tunnels(
    *,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    refresh_liveness: bool = True,
    config_root: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List tracked SSH tunnels from resource-ledger.json with optional local PID liveness refresh."""
    ledger = registry.load_ledger(config_root)
    changed = False
    now = models.utc_now_rfc3339()
    results: list[dict[str, Any]] = []

    for tunnel_id in sorted(ledger["tunnels"]):
        rec = dict(ledger["tunnels"][tunnel_id])
        if workspace_id is not None and rec.get("workspace_id") != workspace_id:
            continue
        if repository_id is not None and rec.get("repository_id") != repository_id:
            continue
        if execution_id is not None and rec.get("execution_id") != execution_id:
            continue
        if machine_id is not None and rec.get("machine_id") != machine_id:
            continue
        if refresh_liveness and rec.get("state") == "active":
            if not _is_local_pid_alive(int(rec.get("local_pid", 0))):
                rec["state"] = "exited"
                rec["updated_at"] = now
                changed = True
        results.append(rec)

    if changed:
        updates = {r["tunnel_id"]: r for r in results}

        def _sync(cur: dict[str, Any]) -> None:
            for tid, urec in updates.items():
                if tid in cur["tunnels"]:
                    cur["tunnels"][tid]["state"] = urec["state"]
                    cur["tunnels"][tid]["updated_at"] = urec["updated_at"]

        registry.mutate_ledger(_sync, config_root=config_root)

    return results


def close_tunnel(tunnel_id: str, *, config_root: Path | str | None = None) -> dict[str, Any]:
    """Terminate a tracked SSH port-forwarding tunnel by ID portably across POSIX and Windows."""
    _validate_id(tunnel_id, "tunnel")
    ledger = registry.load_ledger(config_root)
    rec = ledger["tunnels"].get(tunnel_id)
    if rec is None:
        raise models.SshRemoteError("TUNNEL_NOT_FOUND", f"Tunnel '{tunnel_id}' does not exist", {"tunnel_id": tunnel_id})

    pid = int(rec.get("local_pid", 0))
    _terminate_local_pid(pid)

    now = models.utc_now_rfc3339()
    updated = {
        **rec,
        "state": "closed",
        "closed_at": now,
        "updated_at": now,
    }

    def _save(cur: dict[str, Any]) -> None:
        cur["tunnels"][tunnel_id] = updated

    registry.mutate_ledger(_save, config_root=config_root)
    return dict(updated)
