"""SSH transport, uniform non-interactive macOS Keychain recovery, and tracked ControlMaster sockets."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import base64
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import shlex
import subprocess
from typing import Any, Callable, Mapping

sys.modules.setdefault("wb_remote_transport", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models as _models_init  # noqa: E402

models = _models_init.load_remote_module("models")
registry = models.load_remote_module("registry")

Runner = Callable[..., subprocess.CompletedProcess[Any]]

_LINUX_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_WINDOWS_POWERSHELLS = frozenset({"pwsh", "pwsh.exe", "powershell", "powershell.exe"})

# OpenSSH %C expands to 40 hex chars and muxserver_listen appends a 17-char temporary suffix.
_OPENSSH_PERCENT_C_LEN = 40
_OPENSSH_MUX_TEMP_SUFFIX_LEN = 17
_DARWIN_SUN_LEN = 104
_POSIX_SUN_LEN = 108


@dataclass(frozen=True)
class RemoteCommandResult:
    """Result of executing a remote SSH command with literal exit code and output."""

    returncode: int
    stdout: str
    stderr: str
    args: tuple[str, ...]
    ssh_alias: str
    remote_cwd: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "args": list(self.args),
            "ssh_alias": self.ssh_alias,
            "remote_cwd": self.remote_cwd,
        }


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass


def control_master_path(
    *,
    config_root: str | Path | None = None,
    ensure_dir: bool = True,
) -> tuple[str | None, bool]:
    """Return (ControlPath, uses_short_fallback) respecting macOS 104-byte SUN_LEN and win32 skip."""
    if sys.platform == "win32":
        return None, False

    preferred_dir = models.resolve_remote_state_dir(config_root) / "control-sockets"
    sun_limit = _DARWIN_SUN_LEN if sys.platform == "darwin" else _POSIX_SUN_LEN
    expanded_len = len(str(preferred_dir).encode("utf-8")) + 1 + _OPENSSH_PERCENT_C_LEN + _OPENSSH_MUX_TEMP_SUFFIX_LEN
    if expanded_len < sun_limit:
        if ensure_dir:
            _ensure_private_dir(preferred_dir)
        return f"{preferred_dir}/%C", False

    cfg_hash = hashlib.sha256(str(models.resolve_config_root(config_root)).encode("utf-8")).hexdigest()[:8]
    fallback_dir = Path("/tmp") / f"wb-cm-{cfg_hash}"
    if ensure_dir:
        _ensure_private_dir(fallback_dir)
    return f"{fallback_dir}/%C", True


def build_ssh_base_args(
    machine: models.MachineSpec,
    *,
    control_master: bool = True,
    control_path: str | Path | None = None,
    config_root: str | Path | None = None,
    ensure_socket_dir: bool = True,
) -> list[str]:
    """Build non-interactive, host-key-strict SSH base arguments (without trailing ssh_alias)."""
    if machine.ssh_alias.startswith("-"):
        raise models.SshRemoteError(
            "INVALID_SSH_ALIAS",
            f"ssh_alias must not start with '-': {machine.ssh_alias!r}",
            {"ssh_alias": machine.ssh_alias},
        )
    args = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ConnectTimeout=10",
    ]
    if control_master and sys.platform != "win32":
        if control_path is not None:
            resolved_cm_path: str | None = str(control_path)
        else:
            resolved_cm_path, _ = control_master_path(config_root=config_root, ensure_dir=ensure_socket_dir)
        if resolved_cm_path:
            args.extend(
                [
                    "-o",
                    "ControlMaster=auto",
                    "-o",
                    "ControlPersist=120",
                    "-o",
                    f"ControlPath={resolved_cm_path}",
                ]
            )
    return args


def _parse_identity_files(ssh_g_stdout: str) -> list[Path]:
    paths: list[Path] = []
    seen: set[str] = set()
    for line in ssh_g_stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "identityfile":
            expanded = str(Path(parts[1]).expanduser())
            if expanded not in seen:
                seen.add(expanded)
                paths.append(Path(expanded))
    return paths


def _key_matches_agent(key_path: Path, agent_output: str, run: Runner) -> bool:
    key_str = str(key_path)
    if key_str in agent_output or key_path.name in agent_output:
        return True
    try:
        fp_proc = run(
            ["ssh-keygen", "-lf", key_str],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if fp_proc.returncode == 0 and fp_proc.stdout:
            tokens = fp_proc.stdout.strip().split()
            if len(tokens) >= 2 and tokens[1] in agent_output:
                return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def ensure_macos_keychain_identities(
    ssh_alias: str,
    *,
    runner: Runner | None = None,
    require_agent_on_non_darwin: bool = False,
) -> dict[str, Any]:
    """Ensure configured SSH public-key identity is loaded non-interactively via agent/Keychain."""
    if not ssh_alias or ssh_alias.startswith("-") or any(c.isspace() for c in ssh_alias):
        raise models.SshRemoteError("INVALID_SSH_ALIAS", f"Invalid ssh_alias: {ssh_alias!r}", {"ssh_alias": ssh_alias})

    if sys.platform != "darwin" and not require_agent_on_non_darwin:
        return {
            "status": "skipped",
            "platform": sys.platform,
            "ssh_alias": ssh_alias,
            "loaded": None,
        }

    run = runner or subprocess.run
    try:
        cfg_proc = run(
            ["ssh", "-G", ssh_alias],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except OSError as exc:
        raise models.SshRemoteError(
            "SSH_BINARY_NOT_FOUND",
            f"Failed to execute ssh -G: {exc}",
            {"ssh_alias": ssh_alias},
        ) from exc

    configured_keys = _parse_identity_files(cfg_proc.stdout or "") if cfg_proc.returncode == 0 else []
    existing_keys = [k for k in configured_keys if k.is_file()]

    try:
        agent_proc = run(
            ["ssh-add", "-l"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except OSError as exc:
        raise models.SshRemoteError(
            "SSH_AGENT_ERROR",
            f"Failed to execute ssh-add -l: {exc}",
            {"ssh_alias": ssh_alias},
        ) from exc

    agent_out = agent_proc.stdout or ""
    if agent_proc.returncode == 0 and agent_out.strip() and "no identities" not in agent_out.lower():
        if not existing_keys or any(_key_matches_agent(k, agent_out, run) for k in existing_keys):
            return {
                "status": "ready",
                "ssh_alias": ssh_alias,
                "loaded": True,
                "identity_files": [str(k) for k in (existing_keys or configured_keys)],
            }

    candidate_keys = existing_keys or configured_keys
    if sys.platform == "darwin":
        if candidate_keys:
            for key in candidate_keys:
                load_proc = run(
                    ["ssh-add", "--apple-load-keychain", str(key)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if load_proc.returncode == 0:
                    return {
                        "status": "loaded",
                        "ssh_alias": ssh_alias,
                        "loaded": True,
                        "identity_files": [str(key)],
                    }
            primary_key = str(candidate_keys[0])
            raise models.SshRemoteError(
                "KEYCHAIN_PASSPHRASE_REQUIRED",
                (
                    f"SSH identity '{primary_key}' for alias '{ssh_alias}' is not loaded in ssh-agent and "
                    f"could not be loaded non-interactively from Apple Keychain. "
                    f"Run interactively: ssh-add --apple-use-keychain {primary_key}"
                ),
                {
                    "ssh_alias": ssh_alias,
                    "identity_file": primary_key,
                    "interactive_command": f"ssh-add --apple-use-keychain {primary_key}",
                },
            )

        bulk_proc = run(
            ["ssh-add", "--apple-load-keychain"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if bulk_proc.returncode == 0:
            return {
                "status": "loaded",
                "ssh_alias": ssh_alias,
                "loaded": True,
                "identity_files": [],
            }
        raise models.SshRemoteError(
            "KEYCHAIN_PASSPHRASE_REQUIRED",
            (
                f"No SSH identity for alias '{ssh_alias}' could be loaded non-interactively from Apple Keychain. "
                "Run interactively: ssh-add --apple-use-keychain <private-key-path>"
            ),
            {"ssh_alias": ssh_alias, "interactive_command": "ssh-add --apple-use-keychain <private-key-path>"},
        )

    raise models.SshRemoteError(
        "SSH_IDENTITY_NOT_LOADED",
        f"No matching SSH public-key identity is loaded in ssh-agent for alias '{ssh_alias}'",
        {
            "ssh_alias": ssh_alias,
            "identity_files": [str(k) for k in candidate_keys],
            "ssh_add_stderr": (agent_proc.stderr or "").strip(),
        },
    )


ensure_keychain_identity = ensure_macos_keychain_identities


def check_control_master(
    ssh_alias: str,
    control_path: str,
    *,
    runner: Runner | None = None,
) -> bool:
    """Check whether an SSH ControlMaster socket is live via ssh -O check."""
    if sys.platform == "win32" or not control_path:
        return False
    run = runner or subprocess.run
    try:
        proc = run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"ControlPath={control_path}",
                "-O",
                "check",
                ssh_alias,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def close_control_master(
    ssh_alias: str,
    control_path: str,
    *,
    runner: Runner | None = None,
) -> bool:
    """Gracefully terminate an SSH ControlMaster connection via ssh -O exit."""
    if sys.platform == "win32" or not control_path:
        return True
    run = runner or subprocess.run
    try:
        proc = run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"ControlPath={control_path}",
                "-O",
                "exit",
                ssh_alias,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        stderr = (proc.stderr or "").lower()
        return proc.returncode == 0 or "no such file" in stderr or "not running" in stderr
    except (OSError, subprocess.SubprocessError):
        return False


def record_control_master_connection(
    machine: models.MachineSpec,
    control_path: str,
    *,
    uses_short_fallback: bool = False,
    state: str = "active",
    config_root: str | Path | None = None,
    attribution: Mapping[str, str | None] | None = None,
) -> str:
    """Persist or update a ControlMaster connection entry in resource-ledger.json."""
    cfg = models.resolve_config_root(config_root)
    conn_id = models.compute_conn_id(cfg, machine.machine_id, machine.ssh_alias, control_path)
    attr = dict(attribution or {})
    now = models.utc_now_rfc3339()

    def _update(ledger: dict[str, Any]) -> str:
        existing = ledger["connections"].get(conn_id) or {}
        ledger["connections"][conn_id] = {
            "conn_id": conn_id,
            "workspace_id": attr.get("workspace_id") if attr.get("workspace_id") is not None else existing.get("workspace_id"),
            "repository_id": attr.get("repository_id") if attr.get("repository_id") is not None else existing.get("repository_id"),
            "environment": attr.get("environment") if attr.get("environment") is not None else existing.get("environment"),
            "execution_id": attr.get("execution_id") if attr.get("execution_id") is not None else existing.get("execution_id"),
            "machine_id": machine.machine_id,
            "ssh_alias": machine.ssh_alias,
            "control_path": control_path,
            "uses_short_fallback": bool(uses_short_fallback),
            "state": state,
            "created_at": existing.get("created_at") or now,
            "last_used_at": now,
            "updated_at": now,
        }
        return conn_id

    return registry.mutate_ledger(_update, config_root=cfg)


def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_remote_shell_command(
    os_family: str,
    shell: str | None,
    remote_cwd: str | None,
    command: str,
) -> str:
    """Build a shell-safe remote command string for Linux POSIX shells or Windows PowerShell."""
    if not isinstance(command, str) or not command.strip():
        raise models.SshRemoteError("EMPTY_COMMAND", "Remote command must be a non-empty string")

    if os_family == "windows":
        chosen = (shell or "pwsh").strip()
        chosen_lower = chosen.lower()
        if chosen_lower not in _WINDOWS_POWERSHELLS:
            raise models.SshRemoteError(
                "UNSUPPORTED_SHELL",
                f"Windows remote shell must be pwsh or powershell.exe, got {shell!r}",
                {"os_family": os_family, "shell": shell},
            )
        exe = (
            "powershell.exe"
            if chosen_lower.startswith("powershell")
            else ("pwsh.exe" if chosen_lower == "pwsh.exe" else "pwsh")
        )
        lines = ["$global:LASTEXITCODE = $null"]
        if remote_cwd:
            quoted_cwd = _ps_single_quote(str(remote_cwd))
            lines.append(
                f"if (-not (Test-Path -LiteralPath {quoted_cwd})) "
                f"{{ [Console]::Error.WriteLine('Remote directory not found: ' + {quoted_cwd}); exit 2 }}"
            )
            lines.append(f"Set-Location -LiteralPath {quoted_cwd}")
        lines.append(command)
        lines.append("if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE } elseif (-not $?) { exit 1 }")
        script = "\n".join(lines)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return f"{exe} -NoProfile -NonInteractive -EncodedCommand {encoded}"

    if os_family == "linux":
        chosen = (shell or "sh").strip()
        base_name = Path(chosen).name
        if base_name not in _LINUX_SHELLS:
            raise models.SshRemoteError(
                "UNSUPPORTED_SHELL",
                f"Linux remote shell must be one of {sorted(_LINUX_SHELLS)}, got {shell!r}",
                {"os_family": os_family, "shell": shell},
            )
        inner = f"cd -- {shlex.quote(str(remote_cwd))} || exit 2\n{command}" if remote_cwd else command
        return f"{chosen} -lc {shlex.quote(inner)}"

    raise models.SshRemoteError("INVALID_OS_FAMILY", f"Unsupported os_family: {os_family!r}", {"os_family": os_family})


def _classify_ssh_255(ssh_alias: str, stderr: str) -> models.SshRemoteError:
    lower = stderr.lower()
    if "host key verification failed" in lower or "remote host identification has changed" in lower:
        return models.SshRemoteError(
            "SSH_HOST_KEY_ERROR",
            f"SSH host key verification failed for alias '{ssh_alias}'. Verify known_hosts before retrying.",
            {"ssh_alias": ssh_alias, "stderr": stderr.strip()},
        )
    if "permission denied" in lower or "no more authentication methods" in lower or "publickey" in lower:
        return models.SshRemoteError(
            "SSH_AUTH_FAILED",
            f"SSH public-key authentication failed for alias '{ssh_alias}'. Ensure key is loaded via ssh-add.",
            {"ssh_alias": ssh_alias, "stderr": stderr.strip()},
        )
    if any(
        tok in lower
        for tok in ("connection refused", "timed out", "could not resolve", "no route to host", "connection closed")
    ):
        return models.SshRemoteError(
            "SSH_CONNECTION_FAILED",
            f"Could not connect to SSH alias '{ssh_alias}': {stderr.strip() or 'connection failed'}",
            {"ssh_alias": ssh_alias, "stderr": stderr.strip()},
        )
    return models.SshRemoteError(
        "SSH_TRANSPORT_FAILED",
        f"SSH transport failed (exit 255) for alias '{ssh_alias}': {stderr.strip() or 'unknown error'}",
        {"ssh_alias": ssh_alias, "stderr": stderr.strip()},
    )


def run_remote_command(
    machine: models.MachineSpec,
    remote_cwd: str | None,
    command: str,
    *,
    timeout: int = 300,
    stdin_data: str | bytes | None = None,
    check_keychain: bool = True,
    control_master: bool = True,
    control_path: str | Path | None = None,
    config_root: str | Path | None = None,
    attribution: Mapping[str, str | None] | None = None,
    track_connection: bool = True,
    runner: Runner | None = None,
) -> RemoteCommandResult:
    """Execute a command non-interactively over SSH with uniform macOS Keychain recovery and ControlMaster tracking."""
    run = runner or subprocess.run
    if check_keychain and sys.platform == "darwin":
        ensure_macos_keychain_identities(machine.ssh_alias, runner=run)

    resolved_cm_path: str | None = None
    uses_fallback = False
    if control_master and sys.platform != "win32":
        if control_path is not None:
            resolved_cm_path = str(control_path)
        else:
            resolved_cm_path, uses_fallback = control_master_path(config_root=config_root, ensure_dir=True)

    remote_cmd = build_remote_shell_command(machine.os_family, machine.default_shell, remote_cwd, command)
    ssh_cmd = [
        *build_ssh_base_args(
            machine,
            control_master=control_master,
            control_path=resolved_cm_path,
            config_root=config_root,
            ensure_socket_dir=False,
        ),
        "-T",
        machine.ssh_alias,
        remote_cmd,
    ]

    kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": timeout,
    }
    if stdin_data is None:
        kwargs["stdin"] = subprocess.DEVNULL
        kwargs["text"] = True
    elif isinstance(stdin_data, bytes):
        kwargs["input"] = stdin_data
        kwargs["text"] = False
    else:
        kwargs["input"] = str(stdin_data)
        kwargs["text"] = True

    try:
        proc = run(ssh_cmd, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise models.SshRemoteError(
            "SSH_TIMEOUT",
            f"SSH command timed out after {timeout}s on '{machine.machine_id}' (remote process state unknown)",
            {
                "machine_id": machine.machine_id,
                "ssh_alias": machine.ssh_alias,
                "timeout": timeout,
                "remote_cwd": remote_cwd,
            },
        ) from exc
    except OSError as exc:
        raise models.SshRemoteError(
            "SSH_BINARY_NOT_FOUND",
            f"Failed to invoke ssh for '{machine.ssh_alias}': {exc}",
            {"machine_id": machine.machine_id, "ssh_alias": machine.ssh_alias},
        ) from exc

    raw_out = proc.stdout if proc.stdout is not None else ""
    raw_err = proc.stderr if proc.stderr is not None else ""
    stdout = raw_out.decode("utf-8", errors="replace") if isinstance(raw_out, bytes) else str(raw_out)
    stderr = raw_err.decode("utf-8", errors="replace") if isinstance(raw_err, bytes) else str(raw_err)

    if proc.returncode == 255:
        raise _classify_ssh_255(machine.ssh_alias, stderr)

    if track_connection and resolved_cm_path is not None:
        try:
            record_control_master_connection(
                machine,
                resolved_cm_path,
                uses_short_fallback=uses_fallback,
                state="active",
                config_root=config_root,
                attribution=attribution,
            )
        except models.SshRemoteError:
            pass

    return RemoteCommandResult(
        returncode=int(proc.returncode),
        stdout=stdout,
        stderr=stderr,
        args=tuple(ssh_cmd),
        ssh_alias=machine.ssh_alias,
        remote_cwd=remote_cwd,
    )


def map_remote_cwd(
    local_cwd: str | Path,
    local_checkout_root: str | Path,
    remote_mirror_root: str | Path,
    os_family: str,
) -> str:
    """Map a local working directory under local_checkout_root into remote_mirror_root."""
    local_p = Path(local_cwd).expanduser().resolve()
    checkout_p = Path(local_checkout_root).expanduser().resolve()
    try:
        rel = local_p.relative_to(checkout_p)
    except ValueError as exc:
        raise models.SshRemoteError(
            "CWD_OUTSIDE_CHECKOUT",
            f"Local cwd '{local_p}' is outside local_checkout_root '{checkout_p}'",
            {"local_cwd": str(local_p), "local_checkout_root": str(checkout_p)},
        ) from exc

    if os_family == "linux":
        base_posix = PurePosixPath(str(remote_mirror_root))
        return str(base_posix.joinpath(*rel.parts)) if rel.parts else str(base_posix)
    if os_family == "windows":
        base_win = PureWindowsPath(str(remote_mirror_root))
        return str(base_win.joinpath(*rel.parts)) if rel.parts else str(base_win)
    raise models.SshRemoteError("INVALID_OS_FAMILY", f"Unsupported os_family: {os_family!r}", {"os_family": os_family})


def _parse_probe_output(stdout: str, os_family: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        raise models.SshRemoteError("PROBE_FAILED", "Remote capability probe produced empty output")
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
    kv: dict[str, Any] = {"os_family": os_family}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip()
            if key.startswith("has_"):
                kv[key] = val in ("1", "true", "True", "yes")
            else:
                kv[key] = val
    if len(kv) <= 1:
        raise models.SshRemoteError("PROBE_FAILED", f"Could not parse remote capability probe output: {text[:200]}")
    return kv


def probe_machine(
    machine_id: str,
    *,
    refresh: bool = False,
    config_root: str | Path | None = None,
    check_keychain: bool = True,
    runner: Runner | None = None,
) -> models.MachineSpec:
    """Probe remote OS/shell/tool capabilities and cache them in machines.yaml."""
    machines = registry.load_machines(config_root)
    if machine_id not in machines:
        raise models.SshRemoteError(
            "MACHINE_NOT_FOUND",
            f"Machine '{machine_id}' is not registered",
            {"machine_id": machine_id},
        )
    machine = machines[machine_id]
    if not refresh and machine.probe:
        return machine

    if machine.os_family == "linux":
        probe_cmd = (
            "python3 -c 'import json, os, platform, shutil; "
            'print(json.dumps({"os_family": "linux", "system": platform.system(), '
            '"arch": platform.machine(), "has_tar": bool(shutil.which("tar")), '
            '"has_rsync": bool(shutil.which("rsync")), "has_git": bool(shutil.which("git")), '
            '"has_python3": True, "shells": [s for s in ("bash", "zsh", "sh") if shutil.which(s)], '
            '"home_dir": os.path.expanduser("~")}))\' 2>/dev/null || '
            "printf 'os_family=linux\\nsystem=%s\\narch=%s\\nhas_tar=%s\\nhas_rsync=%s\\nhas_git=%s\\nhome_dir=%s\\n' "
            '"$(uname -s)" "$(uname -m)" '
            '"$(command -v tar >/dev/null 2>&1 && echo 1 || echo 0)" '
            '"$(command -v rsync >/dev/null 2>&1 && echo 1 || echo 0)" '
            '"$(command -v git >/dev/null 2>&1 && echo 1 || echo 0)" "$HOME"'
        )
        res = run_remote_command(
            machine,
            None,
            probe_cmd,
            timeout=30,
            check_keychain=check_keychain,
            config_root=config_root,
            runner=runner,
        )
    else:
        probe_cmd = (
            "$info = [ordered]@{ "
            "os_family = 'windows'; "
            "arch = $env:PROCESSOR_ARCHITECTURE; "
            "has_pwsh = [bool](Get-Command pwsh -ErrorAction SilentlyContinue); "
            "has_powershell = [bool](Get-Command powershell.exe -ErrorAction SilentlyContinue); "
            "has_tar = [bool](Get-Command tar.exe -ErrorAction SilentlyContinue); "
            "has_rsync = [bool](Get-Command rsync -ErrorAction SilentlyContinue); "
            "has_git = [bool](Get-Command git -ErrorAction SilentlyContinue); "
            "home_dir = $HOME }; "
            "$info | ConvertTo-Json -Compress"
        )
        res = run_remote_command(
            machine,
            None,
            probe_cmd,
            timeout=30,
            check_keychain=check_keychain,
            config_root=config_root,
            runner=runner,
        )
        if res.returncode != 0 and machine.default_shell.lower().startswith("pwsh"):
            fallback_machine = replace(machine, default_shell="powershell.exe")
            fallback_res = run_remote_command(
                fallback_machine,
                None,
                probe_cmd,
                timeout=30,
                check_keychain=check_keychain,
                config_root=config_root,
                runner=runner,
            )
            if fallback_res.returncode == 0:
                res = fallback_res

    if res.returncode != 0:
        raise models.SshRemoteError(
            "PROBE_FAILED",
            f"Capability probe failed on '{machine_id}' (exit {res.returncode}): {res.stderr.strip()}",
            {"machine_id": machine_id, "returncode": res.returncode, "stderr": res.stderr.strip()},
        )

    probe_data = _parse_probe_output(res.stdout, machine.os_family)
    probe_data["probed_at"] = models.utc_now_rfc3339()
    updated = replace(machine, probe=probe_data)
    return registry.register_machine(updated, config_root=config_root, overwrite=True)


class SshTransport:
    """Bound transport facade encapsulating SSH args, macOS Keychain recovery, and ControlMaster lifecycle."""

    def __init__(self, *, config_root: str | Path | None = None, runner: Runner | None = None) -> None:
        self.config_root = models.resolve_config_root(config_root)
        self.runner = runner

    def control_master_path(self, *, ensure_dir: bool = True) -> tuple[str | None, bool]:
        return control_master_path(config_root=self.config_root, ensure_dir=ensure_dir)

    def build_base_args(self, machine: models.MachineSpec, *, control_master: bool = True) -> list[str]:
        return build_ssh_base_args(machine, control_master=control_master, config_root=self.config_root)

    def ensure_keychain(self, ssh_alias: str, *, runner: Runner | None = None) -> dict[str, Any]:
        return ensure_macos_keychain_identities(ssh_alias, runner=runner or self.runner)

    def run_command(
        self,
        machine: models.MachineSpec,
        remote_cwd: str | None,
        command: str,
        **kwargs: Any,
    ) -> RemoteCommandResult:
        kwargs.setdefault("config_root", self.config_root)
        kwargs.setdefault("runner", self.runner)
        return run_remote_command(machine, remote_cwd, command, **kwargs)

    def probe_machine(self, machine_id: str, *, refresh: bool = False, runner: Runner | None = None) -> models.MachineSpec:
        return probe_machine(machine_id, refresh=refresh, config_root=self.config_root, runner=runner or self.runner)

    def check_control_master(self, ssh_alias: str, control_path: str, *, runner: Runner | None = None) -> bool:
        return check_control_master(ssh_alias, control_path, runner=runner or self.runner)

    def close_control_master(self, ssh_alias: str, control_path: str, *, runner: Runner | None = None) -> bool:
        return close_control_master(ssh_alias, control_path, runner=runner or self.runner)
