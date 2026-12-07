"""Flat 1-level kebab-case CLI dispatcher for WorkBundle SSH remote execution (surface: 'remote')."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any, Sequence

import yaml

sys.modules.setdefault("wb_remote_dispatcher", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _REMOTE_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models as _models_init  # noqa: E402

models = _models_init.load_remote_module("models")
registry = models.load_remote_module("registry")
transport = models.load_remote_module("transport")
acl = models.load_remote_module("acl")
sync_engine = models.load_remote_module("sync_engine")
jobs_tunnels = models.load_remote_module("jobs_tunnels")
lifecycle = models.load_remote_module("lifecycle")

from invocation_observation import (  # noqa: E402
    ObservedArgumentParser,
    report_failure,
    report_workspace,
)
import script_guide  # noqa: E402

_PS_SPECIAL_RE = re.compile(r"[\s'\"`$;|&<>(){}]")

_FALLBACK_CATEGORIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "machines",
        "Register, inspect, probe, and remove reusable SSH machines",
        ("machine-add", "machine-list", "machine-show", "machine-probe", "machine-remove"),
    ),
    (
        "repositories",
        "Mark portable repository remote_execution environments and manage device-local bindings",
        ("repo-mark", "repo-unmark", "repo-bind", "repo-unbind", "repo-list", "repo-show"),
    ),
    (
        "execution",
        "Sync local checkouts/worktrees unilaterally and run remote commands or scripts",
        ("sync", "exec", "run-script"),
    ),
    (
        "jobs-and-tunnels",
        "Manage detached remote jobs and Windows-portable SSH local port-forwarding tunnels",
        ("job-start", "job-list", "job-status", "job-logs", "job-stop", "tunnel-open", "tunnel-list", "tunnel-close"),
    ),
    (
        "lifecycle",
        "Clean mirrors, diagnose readiness, finalize resources, prune tombstones, migrate bindings, and inspect redacted status",
        ("mirror-clean", "doctor", "finalize", "prune", "migrate-bindings", "status", "guide"),
    ),
)


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _format_command_tokens(tokens: Sequence[str], os_family: str) -> str:
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    if os_family == "windows":
        formatted: list[str] = []
        for tok in tokens:
            if tok == "" or _PS_SPECIAL_RE.search(tok):
                formatted.append(_ps_quote(tok))
            else:
                formatted.append(tok)
        return " ".join(formatted)
    return shlex.join(tokens)


def _strip_double_dash(tokens: Sequence[str]) -> list[str]:
    items = list(tokens)
    if items and items[0] == "--":
        items = items[1:]
    return items


def _emit_json(payload: Any) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _emit_error(exc: models.SshRemoteError, *, as_json: bool) -> int:
    report_failure(code=exc.code, code_safe=True)
    err_dict = exc.to_dict()
    if as_json:
        _emit_json({"ok": False, "error": err_dict})
    else:
        sys.stderr.write(json.dumps({"error": err_dict}, ensure_ascii=False) + "\n")
    if exc.code.startswith("ACL_"):
        return 2
    return 1


def _resolve_ws_id_arg(
    workspace_id: str | None,
    workspace_root: str | None,
) -> tuple[str | None, Path | None]:
    ws_root = Path(workspace_root).expanduser().resolve() if workspace_root else None
    ws_id = workspace_id
    if ws_root is None and ws_id is None:
        ws_root = registry.find_workspace_root_upward()
    if ws_id is None and ws_root is not None and (ws_root / ".work-bundle" / "project.yaml").is_file():
        doc = registry.load_workspace_project(ws_root)
        raw_id = (doc.get("workspace") or {}).get("id")
        if isinstance(raw_id, str) and raw_id:
            ws_id = raw_id
    if ws_root is not None:
        report_workspace(ws_root)
    return ws_id, ws_root


def _resolve_cwd_rel(local_cwd: Path, checkout_root: Path) -> str:
    try:
        rel = local_cwd.resolve().relative_to(checkout_root.resolve())
    except ValueError as exc:
        raise models.SshRemoteError(
            "CWD_OUTSIDE_CHECKOUT",
            f"Local cwd '{local_cwd}' is outside local_checkout_root '{checkout_root}'",
            {"local_cwd": str(local_cwd), "local_checkout_root": str(checkout_root)},
        ) from exc
    rel_posix = rel.as_posix()
    return "" if rel_posix == "." else rel_posix


def _build_local_script_invocation(script_path: Path, script_args: Sequence[str]) -> list[str]:
    suffix = script_path.suffix.lower()
    if suffix == ".py":
        return [sys.executable, str(script_path), *script_args]
    if suffix in (".sh", ".bash", ".zsh"):
        interp = "bash" if suffix == ".bash" else ("zsh" if suffix == ".zsh" else "sh")
        return [interp, str(script_path), *script_args]
    if suffix == ".ps1":
        return ["pwsh", "-NoProfile", "-File", str(script_path), *script_args]
    if os.access(script_path, os.X_OK):
        return [str(script_path), *script_args]
    return ["sh", str(script_path), *script_args]


def _build_remote_script_invocation(remote_script: str, suffix: str, os_family: str, script_args: Sequence[str]) -> str:
    if os_family == "windows":
        q_script = _ps_quote(remote_script)
        q_args = " ".join(_ps_quote(a) for a in script_args)
        if suffix == ".ps1":
            return f"& {q_script} {q_args}".strip()
        if suffix == ".py":
            return f"python {q_script} {q_args}".strip()
        if suffix in (".bat", ".cmd"):
            return f"& cmd.exe /c {q_script} {q_args}".strip()
        return f"& {q_script} {q_args}".strip()

    q_script = shlex.quote(remote_script)
    q_args = " ".join(shlex.quote(a) for a in script_args)
    if suffix == ".py":
        return f"python3 {q_script} {q_args}".strip()
    if suffix == ".bash":
        return f"bash {q_script} {q_args}".strip()
    if suffix == ".sh":
        return f"sh {q_script} {q_args}".strip()
    if suffix == ".zsh":
        return f"zsh {q_script} {q_args}".strip()
    return f"sh {q_script} {q_args}".strip()


def _run_local_exec(
    tokens: Sequence[str],
    local_cwd: Path,
    *,
    timeout: int,
    as_json: bool,
    target: models.ResolvedTarget,
) -> int:
    if len(tokens) == 1:
        proc = subprocess.run(
            tokens[0],
            shell=True,
            cwd=str(local_cwd),
            capture_output=as_json,
            text=True,
            timeout=timeout,
            check=False,
        )
    else:
        proc = subprocess.run(
            list(tokens),
            cwd=str(local_cwd),
            capture_output=as_json,
            text=True,
            timeout=timeout,
            check=False,
        )
    if as_json:
        _emit_json(
            {
                "returncode": int(proc.returncode),
                "stdout": proc.stdout or "",
                "stderr": proc.stderr or "",
                "target_name": target.target_name,
                "machine_id": None,
                "remote_pwd": str(local_cwd),
                "is_local": True,
                "candidate_digest": None,
            }
        )
    return int(proc.returncode)


# ---------------------------------------------------------------------------
# Command Handlers
# ---------------------------------------------------------------------------


def _cmd_machine_add(args: argparse.Namespace) -> int:
    shell = args.shell or ("bash" if args.os == "linux" else "pwsh")
    spec = registry.register_machine(
        machine_id=args.machine_id,
        ssh_alias=args.alias,
        os_family=args.os,
        arch=args.arch,
        default_shell=shell,
        default_mirror_root=args.mirror_root,
        description=args.description,
        config_root=getattr(args, "config_root", None),
        overwrite=not args.no_overwrite,
    )
    if args.json:
        _emit_json(spec.to_dict())
    else:
        sys.stdout.write(f"Registered machine '{spec.machine_id}' ({spec.os_family}/{spec.arch}) -> {spec.ssh_alias}\n")
    return 0


def _cmd_machine_list(args: argparse.Namespace) -> int:
    machines = [m.to_dict() for m in registry.list_machines(getattr(args, "config_root", None))]
    if args.json:
        _emit_json({"machines": machines})
    else:
        if not machines:
            sys.stdout.write("No registered machines.\n")
        for m in machines:
            sys.stdout.write(
                f"{m['machine_id']}\t{m['os_family']}/{m['arch']}\t{m['ssh_alias']}\t{m['default_mirror_root']}\n"
            )
    return 0


def _cmd_machine_show(args: argparse.Namespace) -> int:
    machines = registry.load_machines(getattr(args, "config_root", None))
    if args.machine_id not in machines:
        raise models.SshRemoteError("MACHINE_NOT_FOUND", f"Machine '{args.machine_id}' is not registered", {"machine_id": args.machine_id})
    data = machines[args.machine_id].to_dict()
    if args.json:
        _emit_json(data)
    else:
        sys.stdout.write(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return 0


def _cmd_machine_probe(args: argparse.Namespace) -> int:
    spec = transport.probe_machine(
        args.machine_id,
        refresh=bool(args.refresh),
        config_root=getattr(args, "config_root", None),
    )
    data = spec.to_dict()
    if args.json:
        _emit_json(data)
    else:
        sys.stdout.write(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return 0


def _cmd_machine_remove(args: argparse.Namespace) -> int:
    registry.remove_machine(args.machine_id, config_root=getattr(args, "config_root", None))
    if args.json:
        _emit_json({"removed": args.machine_id})
    else:
        sys.stdout.write(f"Removed machine '{args.machine_id}'.\n")
    return 0


def _cmd_repo_mark(args: argparse.Namespace) -> int:
    ws_id, ws_root = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    if ws_root is None:
        raise models.SshRemoteError("WORKSPACE_NOT_FOUND", "Unable to locate workspace; pass --workspace-root")
    payload = None
    if args.payload_file:
        payload = models.load_yaml_unique(args.payload_file, error_code="INVALID_REMOTE_EXECUTION_MARKER")
    marker = registry.mark_repository(
        ws_root,
        args.repo,
        mode=args.mode,
        env=args.env,
        os_family=args.os,
        arch=args.arch,
        purpose=args.purpose,
        preferred_sync=args.preferred_sync,
        sync_excludes=args.exclude or None,
        set_default=bool(args.default),
        payload=payload,
    )
    if args.json:
        _emit_json({"workspace_id": ws_id, "repository_id": args.repo, **marker})
    else:
        sys.stdout.write(f"Marked repository '{args.repo}' ({marker['mode']}, default={marker['default_environment']})\n")
    return 0


def _cmd_repo_unmark(args: argparse.Namespace) -> int:
    ws_id, ws_root = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    if ws_root is None:
        raise models.SshRemoteError("WORKSPACE_NOT_FOUND", "Unable to locate workspace; pass --workspace-root")
    remaining = registry.unmark_repository(ws_root, args.repo, env=args.env)
    if args.json:
        _emit_json({"workspace_id": ws_id, "repository_id": args.repo, "remote_execution": remaining})
    else:
        sys.stdout.write(f"Updated remote_execution marker on '{args.repo}'.\n")
    return 0


def _cmd_repo_bind(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    ws_id, ws_root = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    if ws_id is None:
        raise models.SshRemoteError("WORKSPACE_NOT_FOUND", "Unable to resolve workspace_id; pass --workspace-root or --workspace-id")
    env_name = args.env
    if env_name is None and ws_root is not None and (ws_root / ".work-bundle" / "project.yaml").is_file():
        project_doc = registry.load_workspace_project(ws_root)
        repo_entry = registry._find_repo_entry(project_doc, args.repo)
        marker = repo_entry.get("remote_execution")
        if isinstance(marker, dict) and marker.get("default_environment"):
            env_name = str(marker["default_environment"])
    if not env_name:
        raise models.SshRemoteError("ENVIRONMENT_REQUIRED", "Specify --env or mark repository with a default_environment first")
    bound = registry.bind_repository(
        ws_id,
        args.repo,
        env_name,
        args.machine,
        workspace_root=ws_root,
        remote_mirror_root=args.mirror_root,
        preferred_sync=args.preferred_sync,
        sync_excludes=args.exclude or (),
        config_root=config_root,
    )
    if args.json:
        _emit_json(bound)
    else:
        sys.stdout.write(f"Bound {args.repo}.{env_name} -> machine '{args.machine}' ({bound['remote_mirror_root']})\n")
    return 0


def _cmd_repo_unbind(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    ws_id, _ = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    if ws_id is None:
        raise models.SshRemoteError("WORKSPACE_NOT_FOUND", "Unable to resolve workspace_id; pass --workspace-root or --workspace-id")
    removed = registry.unbind_repository(ws_id, args.repo, args.env, config_root=config_root)
    if args.json:
        _emit_json({"workspace_id": ws_id, "repository_id": args.repo, "environment": args.env, "removed": removed})
    else:
        sys.stdout.write(f"Unbound {args.repo}{'.' + args.env if args.env else ''} (removed={removed})\n")
    return 0


def _cmd_repo_list(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    ws_id, ws_root = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    listing = registry.list_repository_bindings(workspace_root=ws_root, workspace_id=ws_id, config_root=config_root)
    if args.json:
        _emit_json(listing)
    else:
        if not listing["repositories"]:
            sys.stdout.write("No repositories found.\n")
        for r in listing["repositories"]:
            mode = r["mode"] or "unmarked"
            envs = ", ".join(
                f"{e['environment']}={'*' if e['is_default'] else ''}{(e['binding'] or {}).get('machine_id', '<unbound>')}"
                for e in r["environments"]
            )
            sys.stdout.write(f"{r['repository_id']}\tmode={mode}\t{envs or '-'}\n")
    return 0


def _cmd_repo_show(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    _, ws_root = _resolve_ws_id_arg(args.workspace_id, args.workspace_root)
    target = registry.resolve_target(
        workspace_root=ws_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        config_root=config_root,
    )
    data = target.to_dict()
    if args.json:
        _emit_json(data)
    else:
        sys.stdout.write(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return 0


def _cmd_sync(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    local_cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd().resolve()
    _, target = sync_engine.resolve_local_sync_root(
        workspace_root=args.workspace_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        cwd=local_cwd,
        config_root=config_root,
    )
    if target.workspace_root is not None:
        report_workspace(target.workspace_root)
    res = sync_engine.sync_repository(target, force=bool(args.force), config_root=config_root)
    payload = {
        "target_name": target.target_name,
        "workspace_id": target.workspace_id,
        "repository_id": target.repository_id,
        "environment": target.environment,
        "execution_id": target.execution_id,
        "machine_id": target.machine.machine_id if target.machine else None,
        "remote_mirror_root": target.remote_mirror_root,
        **res,
    }
    if args.json:
        _emit_json(payload)
    else:
        sys.stdout.write(
            f"Synced '{target.target_name}' via {res['transport_used']} "
            f"(uploaded={res['uploaded_count']}, deleted={res['deleted_count']}, "
            f"unchanged={res['unchanged_count']}, excluded={res['excluded_count']}, "
            f"digest={res['candidate_digest'][:12]})\n"
        )
    return 0


def _resolve_effective_local_cwd(explicit_cwd: str | None, checkout_root: Path) -> Path:
    """Default local_cwd to checkout_root when implicit Path.cwd() lies outside checkout_root (e.g. v4 container root).

    Explicit --cwd is preserved verbatim so map_remote_cwd/_resolve_cwd_rel still fails closed with CWD_OUTSIDE_CHECKOUT.
    """
    resolved_checkout = checkout_root.resolve()
    if explicit_cwd is not None:
        return Path(explicit_cwd).expanduser().resolve()
    current = Path.cwd().resolve()
    if current == resolved_checkout or resolved_checkout in current.parents:
        return current
    return resolved_checkout


def _cmd_exec(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    cmd_tokens = _strip_double_dash(args.command)
    if not cmd_tokens:
        raise models.SshRemoteError("EMPTY_COMMAND", "exec requires a command after options or '--'")
    probe_cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd().resolve()
    _, target = sync_engine.resolve_local_sync_root(
        workspace_root=args.workspace_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        local=bool(args.local),
        cwd=probe_cwd,
        config_root=config_root,
    )
    if target.workspace_root is not None:
        report_workspace(target.workspace_root)
    local_cwd = _resolve_effective_local_cwd(args.cwd, Path(target.local_checkout_root))
    if target.is_local:
        return _run_local_exec(cmd_tokens, local_cwd, timeout=args.timeout, as_json=args.json, target=target)

    assert target.machine is not None and target.remote_mirror_root is not None
    remote_pwd = transport.map_remote_cwd(
        local_cwd,
        target.local_checkout_root,
        target.remote_mirror_root,
        target.machine.os_family,
    )
    command_str = _format_command_tokens(cmd_tokens, target.machine.os_family)
    decision = acl.evaluate_command_safety(
        command_str,
        target_machine=target.machine.machine_id,
        remote_pwd=remote_pwd,
        remote_mirror_root=target.remote_mirror_root,
        os_family=target.machine.os_family,
    )
    if not decision.allowed:
        raise models.SshRemoteError(decision.code, decision.reason, decision.to_dict())

    sync_info: dict[str, Any] | None = None
    if not args.no_sync:
        sync_info = sync_engine.sync_repository(target, force=bool(args.force), config_root=config_root)

    res = transport.run_remote_command(
        target.machine,
        remote_pwd,
        command_str,
        timeout=args.timeout,
        check_keychain=True,
        config_root=config_root,
        attribution=target.attribution(),
    )
    if args.json:
        _emit_json(
            {
                **res.to_dict(),
                "target_name": target.target_name,
                "machine_id": target.machine.machine_id,
                "remote_pwd": remote_pwd,
                "is_local": False,
                "candidate_digest": sync_info.get("candidate_digest") if sync_info else None,
                "acl": decision.to_dict(),
            }
        )
    else:
        if res.stdout:
            sys.stdout.write(res.stdout)
        if res.stderr:
            sys.stderr.write(res.stderr)
    return res.returncode


def _resolve_script_path(raw_script_arg: str, *, explicit_cwd: str | None, effective_cwd: Path, checkout_root: Path) -> Path:
    raw_script = Path(raw_script_arg).expanduser()
    if raw_script.is_absolute():
        candidate = raw_script.resolve()
        if candidate.is_file():
            return candidate
        raise models.SshRemoteError("SCRIPT_NOT_FOUND", f"Script file does not exist: {candidate}")

    search_roots: list[Path] = []
    if explicit_cwd is not None:
        search_roots.append(effective_cwd)
    search_roots.append(Path.cwd().resolve())
    search_roots.append(checkout_root.resolve())
    for base in search_roots:
        candidate = (base / raw_script).resolve()
        if candidate.is_file():
            return candidate
    raise models.SshRemoteError("SCRIPT_NOT_FOUND", f"Script file does not exist: {raw_script.resolve()}")


def _cmd_run_script(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    probe_cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd().resolve()
    _, target = sync_engine.resolve_local_sync_root(
        workspace_root=args.workspace_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        local=bool(args.local),
        cwd=probe_cwd,
        config_root=config_root,
    )
    if target.workspace_root is not None:
        report_workspace(target.workspace_root)
    checkout_root = Path(target.local_checkout_root).resolve()
    local_cwd = _resolve_effective_local_cwd(args.cwd, checkout_root)
    script_path = _resolve_script_path(
        args.script,
        explicit_cwd=args.cwd,
        effective_cwd=local_cwd,
        checkout_root=checkout_root,
    )

    script_args = _strip_double_dash(args.script_args)
    if target.is_local:
        inv = _build_local_script_invocation(script_path, script_args)
        return _run_local_exec(inv, local_cwd, timeout=args.timeout, as_json=args.json, target=target)

    assert target.machine is not None and target.remote_mirror_root is not None
    rel_posix: str | None = None
    try:
        rel_posix = script_path.relative_to(checkout_root).as_posix()
    except ValueError:
        rel_posix = None

    excludes = sync_engine._normalize_exclude_patterns(target.sync_excludes)
    in_synced_repo = rel_posix is not None and not sync_engine._is_excluded(rel_posix, excludes)

    remote_pwd = transport.map_remote_cwd(
        local_cwd,
        checkout_root,
        target.remote_mirror_root,
        target.machine.os_family,
    )

    sync_info: dict[str, Any] | None = None
    if in_synced_repo and rel_posix is not None:
        remote_script = models.join_remote_path(target.remote_mirror_root, rel_posix, target.machine.os_family)
        remote_cmd = _build_remote_script_invocation(remote_script, script_path.suffix.lower(), target.machine.os_family, script_args)
        decision = acl.evaluate_command_safety(
            remote_cmd,
            target_machine=target.machine.machine_id,
            remote_pwd=remote_pwd,
            remote_mirror_root=target.remote_mirror_root,
            os_family=target.machine.os_family,
        )
        if not decision.allowed:
            raise models.SshRemoteError(decision.code, decision.reason, decision.to_dict())
        if not args.no_sync:
            sync_info = sync_engine.sync_repository(target, force=bool(args.force), config_root=config_root)
        res = transport.run_remote_command(
            target.machine,
            remote_pwd,
            remote_cmd,
            timeout=args.timeout,
            check_keychain=True,
            config_root=config_root,
            attribution=target.attribution(),
        )
        script_mode = "synced"
        temp_id = None
    else:
        # Validate ACL strictly BEFORE sync or SSH!
        jobs_tunnels.validate_external_script_acl(
            target,
            script_path,
            remote_pwd=remote_pwd,
            script_args=script_args,
        )
        if not args.no_sync and checkout_root.is_dir():
            sync_info = sync_engine.sync_repository(target, force=bool(args.force), config_root=config_root)
        staged = jobs_tunnels.stage_external_script(
            target,
            script_path,
            remote_pwd=remote_pwd,
            script_args=script_args,
            timeout=args.timeout,
            check_keychain=True,
            config_root=config_root,
        )
        res = staged["result"]
        script_mode = "staged"
        temp_id = staged["temp_id"]

    if args.json:
        _emit_json(
            {
                **res.to_dict(),
                "script_mode": script_mode,
                "temp_id": temp_id,
                "target_name": target.target_name,
                "machine_id": target.machine.machine_id,
                "remote_pwd": remote_pwd,
                "is_local": False,
                "candidate_digest": sync_info.get("candidate_digest") if sync_info else None,
            }
        )
    else:
        if res.stdout:
            sys.stdout.write(res.stdout)
        if res.stderr:
            sys.stderr.write(res.stderr)
    return res.returncode


def _cmd_job_start(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    cmd_tokens = _strip_double_dash(args.command)
    if not cmd_tokens:
        raise models.SshRemoteError("INVALID_COMMAND", "job-start requires a command")
    probe_cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd().resolve()
    _, target = sync_engine.resolve_local_sync_root(
        workspace_root=args.workspace_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        cwd=probe_cwd,
        config_root=config_root,
    )
    if target.workspace_root is not None:
        report_workspace(target.workspace_root)
    assert target.machine is not None and target.remote_mirror_root is not None
    checkout_root = Path(target.local_checkout_root).resolve()
    local_cwd = _resolve_effective_local_cwd(args.cwd, checkout_root)
    cwd_rel = _resolve_cwd_rel(local_cwd, checkout_root)
    command_str = _format_command_tokens(cmd_tokens, target.machine.os_family)
    remote_pwd = models.join_remote_path(target.remote_mirror_root, cwd_rel, target.machine.os_family)
    decision = acl.evaluate_command_safety(
        command_str,
        target_machine=target.machine.machine_id,
        remote_pwd=remote_pwd,
        remote_mirror_root=target.remote_mirror_root,
        os_family=target.machine.os_family,
    )
    if not decision.allowed:
        raise models.SshRemoteError(decision.code, decision.reason, decision.to_dict())

    if not args.no_sync:
        sync_engine.sync_repository(target, force=bool(args.force), config_root=config_root)

    record = jobs_tunnels.start_job(target, command_str, cwd_rel=cwd_rel, config_root=config_root)
    if args.json:
        _emit_json(record)
    else:
        sys.stdout.write(f"Started job '{record['job_id']}' on {record['machine_id']} (pid={record['pid']})\n")
    return 0


def _cmd_job_list(args: argparse.Namespace) -> int:
    ws_id, _ = _resolve_ws_id_arg(args.workspace_id, args.workspace_root) if (args.workspace_id or args.workspace_root) else (None, None)
    jobs = jobs_tunnels.list_jobs(
        workspace_id=ws_id,
        repository_id=args.repo,
        execution_id=args.execution_id,
        machine_id=args.machine,
        config_root=getattr(args, "config_root", None),
    )
    if args.json:
        _emit_json({"jobs": jobs})
    else:
        if not jobs:
            sys.stdout.write("No tracked jobs.\n")
        for j in jobs:
            sys.stdout.write(f"{j['job_id']}\tstate={j['state']}\tmachine={j['machine_id']}\tpid={j['pid']}\n")
    return 0


def _cmd_job_status(args: argparse.Namespace) -> int:
    st = jobs_tunnels.job_status(args.job_id, config_root=getattr(args, "config_root", None))
    if args.json:
        _emit_json(st)
    else:
        sys.stdout.write(f"{st['job_id']}\tstate={st['state']}\tpid={st.get('pid')}\texit_code={st.get('exit_code')}\n")
    return 0


def _cmd_job_logs(args: argparse.Namespace) -> int:
    logs = jobs_tunnels.job_logs(args.job_id, lines=args.lines, config_root=getattr(args, "config_root", None))
    if args.json:
        _emit_json(logs)
    else:
        if logs.get("log"):
            sys.stdout.write(logs["log"])
            if not logs["log"].endswith("\n"):
                sys.stdout.write("\n")
    return 0


def _cmd_job_stop(args: argparse.Namespace) -> int:
    stopped = jobs_tunnels.stop_job(args.job_id, config_root=getattr(args, "config_root", None))
    if args.json:
        _emit_json(stopped)
    else:
        sys.stdout.write(f"Job '{stopped['job_id']}' state={stopped['state']}\n")
    return 0


def _cmd_tunnel_open(args: argparse.Namespace) -> int:
    config_root = getattr(args, "config_root", None)
    ws_id = args.workspace_id
    repo_id = args.repo
    env_name = args.env
    exec_id = args.execution_id

    if args.machine:
        machines = registry.load_machines(config_root)
        if args.machine not in machines:
            raise models.SshRemoteError("MACHINE_NOT_FOUND", f"Machine '{args.machine}' is not registered")
        machine = machines[args.machine]
        if ws_id is None and args.workspace_root:
            ws_id, _ = _resolve_ws_id_arg(None, args.workspace_root)
    else:
        resolved = registry.resolve_target(
            workspace_root=args.workspace_root,
            workspace_id=ws_id,
            repository_id=repo_id,
            environment=env_name,
            execution_id=exec_id,
            config_root=config_root,
        )
        assert resolved.machine is not None
        machine = resolved.machine
        ws_id = resolved.workspace_id
        repo_id = resolved.repository_id
        env_name = resolved.environment
        exec_id = resolved.execution_id

    rec = jobs_tunnels.open_tunnel(
        machine,
        local_port=args.local_port,
        remote_host=args.remote_host,
        remote_port=args.remote_port,
        bind_address=args.bind_address,
        workspace_id=ws_id,
        repository_id=repo_id,
        environment=env_name,
        execution_id=exec_id,
        config_root=config_root,
    )
    if args.json:
        _emit_json(rec)
    else:
        sys.stdout.write(
            f"Opened tunnel '{rec['tunnel_id']}' {rec['bind_address']}:{rec['local_port']} -> "
            f"{rec['machine_id']}:{rec['remote_host']}:{rec['remote_port']} (pid={rec['local_pid']})\n"
        )
    return 0


def _cmd_tunnel_list(args: argparse.Namespace) -> int:
    ws_id, _ = _resolve_ws_id_arg(args.workspace_id, args.workspace_root) if (args.workspace_id or args.workspace_root) else (None, None)
    tunnels = jobs_tunnels.list_tunnels(
        workspace_id=ws_id,
        repository_id=args.repo,
        execution_id=args.execution_id,
        machine_id=args.machine,
        config_root=getattr(args, "config_root", None),
    )
    if args.json:
        _emit_json({"tunnels": tunnels})
    else:
        if not tunnels:
            sys.stdout.write("No tracked tunnels.\n")
        for t in tunnels:
            sys.stdout.write(
                f"{t['tunnel_id']}\t{t['state']}\t{t['bind_address']}:{t['local_port']}->{t['machine_id']}:{t['remote_host']}:{t['remote_port']}\n"
            )
    return 0


def _cmd_tunnel_close(args: argparse.Namespace) -> int:
    closed = jobs_tunnels.close_tunnel(args.tunnel_id, config_root=getattr(args, "config_root", None))
    if args.json:
        _emit_json(closed)
    else:
        sys.stdout.write(f"Closed tunnel '{closed['tunnel_id']}' ({closed['state']})\n")
    return 0


def _cmd_mirror_clean(args: argparse.Namespace) -> int:
    res = lifecycle.clean_mirror(
        mirror_id=args.mirror_id,
        workspace_root=args.workspace_root,
        workspace_id=args.workspace_id,
        repository_id=args.repo,
        environment=args.env,
        execution_id=args.execution_id,
        machine_id=args.machine,
        config_root=getattr(args, "config_root", None),
    )
    if args.json:
        _emit_json(res)
    else:
        sys.stdout.write(f"mirror-clean status={res['status']} cleaned={len(res['cleaned_mirrors'])} pending={len(res['pending_cleanups_recorded'])}\n")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    res = lifecycle.run_doctor(
        config_root=getattr(args, "config_root", None),
        workspace_root=args.workspace_root,
        machine_id=args.machine,
        check_ssh=bool(args.check_ssh),
    )
    if args.json:
        _emit_json(res)
    else:
        sys.stdout.write(
            f"remote doctor: status={res['status']} machines={res['machine_count']} "
            f"pending_cleanups={res['pending_cleanup_count']} warnings={len(res['warnings'])} failures={len(res['failures'])}\n"
        )
    return 1 if res["status"] == "error" else 0


def _cmd_finalize(args: argparse.Namespace) -> int:
    ws_id = args.workspace_id
    if ws_id is None and args.workspace_root:
        ws_id, _ = _resolve_ws_id_arg(None, args.workspace_root)
    res = lifecycle.finalize_resources(
        config_root=getattr(args, "config_root", None),
        workspace_id=ws_id,
        repository_id=args.repo,
        execution_id=args.execution_id,
        machine_id=args.machine,
        all_resources=bool(args.all),
        stop_jobs=bool(args.stop_jobs),
        clean_mirrors=bool(args.clean_mirrors),
    )
    if args.json:
        _emit_json(res)
    else:
        sys.stdout.write(
            f"finalize status={res['status']} temps={len(res['cleaned_temp_files'])} "
            f"jobs={len(res['cleaned_jobs'])} running={len(res['still_running_jobs'])} "
            f"tunnels={len(res['closed_tunnels'])} mirrors={len(res['cleaned_mirrors'])} "
            f"pending={len(res['pending_cleanups_recorded'])}\n"
        )
    return 0


def _cmd_prune(args: argparse.Namespace) -> int:
    ws_id = args.workspace_id
    if ws_id is None and args.workspace_root:
        ws_id, _ = _resolve_ws_id_arg(None, args.workspace_root)
    res = lifecycle.prune_resources(
        config_root=getattr(args, "config_root", None),
        machine_id=args.machine,
        workspace_id=ws_id,
        drop_history=bool(args.drop_history),
    )
    if args.json:
        _emit_json(res)
    else:
        sys.stdout.write(
            f"prune status={res['status']} swept={len(res['swept_tombstones'])} remaining_pending={res['remaining_pending']}\n"
        )
    return 0


def _cmd_migrate_bindings(args: argparse.Namespace) -> int:
    res = registry.migrate_legacy_bindings(
        config_root=getattr(args, "config_root", None),
        dry_run=bool(args.dry_run),
    )
    if args.json:
        _emit_json(res)
    else:
        sys.stdout.write(
            f"migrate-bindings legacy={res['legacy_detected']} migrated={len(res['migrated'])} "
            f"unresolved={len(res['unresolved'])} written={res['written']}\n"
        )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    payload = lifecycle.build_status_payload(
        config_root=getattr(args, "config_root", None),
        scope=args.scope,
        workspace_id=args.workspace_id,
        workspace_root=args.workspace_root,
    )
    if args.json:
        _emit_json(payload)
    else:
        s = payload["summary"]
        sys.stdout.write(
            f"remote status ({payload['scope']}, {payload['data_freshness']}): "
            f"machines={s['machine_count']} bindings={s['binding_count']} mirrors={s['active_mirror_count']} "
            f"jobs_running={s['running_job_count']} tunnels={s['active_tunnel_count']} "
            f"pending_cleanups={s['pending_cleanup_count']}\n"
        )
    return 0


def _cmd_guide(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if "remote" in getattr(script_guide, "SURFACE_SCRIPTS", {}):
        return int(
            script_guide.run_guide(
                "remote",
                args.target,
                fmt=args.format,
                all_surfaces=bool(getattr(args, "all_surfaces", False)),
                active_parser=parser,
            )
        )
    # Fallback before script_guide.py registers the 4th 'remote' surface in Phase 2.
    target = args.target
    fmt = args.format
    cat_map = {slug: (desc, cmds) for slug, desc, cmds in _FALLBACK_CATEGORIES}
    all_cmds = {cmd for _, _, cmds in _FALLBACK_CATEGORIES for cmd in cmds}

    if target is None:
        data = {
            "surface": "remote",
            "script": "remote.py",
            "categories": [
                {"slug": slug, "summary": desc, "commands": list(cmds)}
                for slug, desc, cmds in _FALLBACK_CATEGORIES
            ],
        }
        if fmt == "json":
            _emit_json(data)
        else:
            sys.stdout.write("remote.py — WorkBundle SSH Remote Execution CLI\n")
            for slug, desc, cmds in _FALLBACK_CATEGORIES:
                sys.stdout.write(f"  {slug:<18}  {desc} ({', '.join(cmds)})\n")
        return 0

    if target in cat_map:
        desc, cmds = cat_map[target]
        data = {"surface": "remote", "category": target, "summary": desc, "commands": list(cmds)}
        if fmt == "json":
            _emit_json(data)
        else:
            sys.stdout.write(f"remote.py [{target}] — {desc}\n")
            for c in cmds:
                sys.stdout.write(f"  {c}\n")
        return 0

    if target in all_cmds:
        sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        sub_parser = sub_actions[0].choices.get(target) if sub_actions else None
        usage = sub_parser.format_usage().strip() if sub_parser else f"remote.py {target}"
        if fmt == "json":
            _emit_json({"surface": "remote", "command": target, "usage": usage})
        else:
            sys.stdout.write(f"{usage}\n")
        return 0

    report_failure(code="CLI_GUIDE_UNKNOWN_TARGET", message="Unknown guide target. Run 'remote.py guide'.", code_safe=True, message_safe=True)
    sys.stderr.write("remote.py guide: error: unknown category or command. Run 'remote.py guide'.\n")
    return 2


# ---------------------------------------------------------------------------
# Parser Construction
# ---------------------------------------------------------------------------


def build_parser() -> ObservedArgumentParser:
    """Build the flat 1-level kebab-case ObservedArgumentParser for scripts/remote.py."""
    epilog = (
        script_guide.render_help_epilog("remote")
        if "remote" in getattr(script_guide, "SURFACE_SCRIPTS", {})
        else "Run 'remote.py guide [category|command]' for categorized CLI usage."
    )

    common = ObservedArgumentParser(add_help=False)
    common.add_argument("--config-root", default=argparse.SUPPRESS, help="Override $WB_CONFIG_ROOT")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit structured JSON output")

    parser = ObservedArgumentParser(
        prog="remote.py",
        description="WorkBundle SSH remote execution CLI (machines, repo markers/bindings, delta sync, jobs, tunnels, lifecycle).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    parser.guide_surface = "remote"
    parser.add_argument("--config-root", default=None, help="Override $WB_CONFIG_ROOT")
    parser.add_argument("--json", action="store_true", default=False, help="Emit structured JSON output")

    sub = parser.add_subparsers(dest="command", required=True)

    def add_target_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--workspace-root", default=None, help="Path to WorkBundle workspace container root")
        p.add_argument("--workspace-id", default=None, observation_safe=True, help="Canonical workspace ID (wb-...)")
        p.add_argument("--repo", "--repository-id", dest="repo", default=None, observation_safe=True, help="Member repository ID")
        p.add_argument("--env", default=None, observation_safe=True, help="Named remote environment key")
        p.add_argument("--execution-id", default=None, observation_safe=True, help="Isolated execution worktree ID")
        p.add_argument("--machine", default=None, observation_safe=True, help="Explicit registered machine ID override")

    # Machine commands
    p_m_add = sub.add_parser("machine-add", parents=[common], help="Register or update an SSH machine")
    p_m_add.add_argument("machine_id", observation_safe=True)
    p_m_add.add_argument("--alias", required=True, observation_safe=True, help="SSH config host alias")
    p_m_add.add_argument("--os", required=True, choices=["linux", "windows"], help="Remote OS family")
    p_m_add.add_argument("--mirror-root", required=True, help="Default remote mirror base directory")
    p_m_add.add_argument("--arch", default="amd64", observation_safe=True, help="Machine architecture")
    p_m_add.add_argument("--shell", default=None, observation_safe=True, help="Default remote shell")
    p_m_add.add_argument("--description", default="", help="Optional machine description")
    p_m_add.add_argument("--no-overwrite", action="store_true", help="Fail if machine_id already exists")
    p_m_add.set_defaults(func=_cmd_machine_add)

    p_m_list = sub.add_parser("machine-list", parents=[common], help="List registered SSH machines")
    p_m_list.set_defaults(func=_cmd_machine_list)

    p_m_show = sub.add_parser("machine-show", parents=[common], help="Show one registered SSH machine")
    p_m_show.add_argument("machine_id", observation_safe=True)
    p_m_show.set_defaults(func=_cmd_machine_show)

    p_m_probe = sub.add_parser("machine-probe", parents=[common], help="Probe remote machine capabilities over SSH")
    p_m_probe.add_argument("machine_id", observation_safe=True)
    p_m_probe.add_argument("--refresh", action="store_true", help="Force fresh remote capability probe")
    p_m_probe.set_defaults(func=_cmd_machine_probe)

    p_m_rm = sub.add_parser("machine-remove", parents=[common], help="Remove a registered SSH machine")
    p_m_rm.add_argument("machine_id", observation_safe=True)
    p_m_rm.set_defaults(func=_cmd_machine_remove)

    # Repository marker & binding commands
    p_r_mark = sub.add_parser("repo-mark", parents=[common], help="Mark a repository's portable remote_execution block in project.yaml")
    p_r_mark.add_argument("--workspace-root", default=None)
    p_r_mark.add_argument("--workspace-id", default=None, observation_safe=True)
    p_r_mark.add_argument("--repo", "--repository-id", dest="repo", required=True, observation_safe=True)
    p_r_mark.add_argument("--mode", choices=["required", "preferred"], default=None)
    p_r_mark.add_argument("--env", default=None, observation_safe=True)
    p_r_mark.add_argument("--os", choices=["linux", "windows"], default=None)
    p_r_mark.add_argument("--arch", default=None, observation_safe=True)
    p_r_mark.add_argument("--purpose", default=None)
    p_r_mark.add_argument("--preferred-sync", choices=["auto", "tar", "rsync"], default=None)
    p_r_mark.add_argument("--exclude", action="append", default=[])
    p_r_mark.add_argument("--default", action="store_true", help="Set --env as default_environment")
    p_r_mark.add_argument("--payload-file", default=None, help="YAML/JSON file conforming to repository-remote-execution-v1")
    p_r_mark.set_defaults(func=_cmd_repo_mark)

    p_r_unmark = sub.add_parser("repo-unmark", parents=[common], help="Remove an environment or full remote_execution marker from project.yaml")
    p_r_unmark.add_argument("--workspace-root", default=None)
    p_r_unmark.add_argument("--workspace-id", default=None, observation_safe=True)
    p_r_unmark.add_argument("--repo", "--repository-id", dest="repo", required=True, observation_safe=True)
    p_r_unmark.add_argument("--env", default=None, observation_safe=True)
    p_r_unmark.set_defaults(func=_cmd_repo_unmark)

    p_r_bind = sub.add_parser("repo-bind", parents=[common], help="Bind (workspace_id, repo, env) to a local machine in bindings.yaml")
    p_r_bind.add_argument("--workspace-root", default=None)
    p_r_bind.add_argument("--workspace-id", default=None, observation_safe=True)
    p_r_bind.add_argument("--repo", "--repository-id", dest="repo", required=True, observation_safe=True)
    p_r_bind.add_argument("--env", default=None, observation_safe=True)
    p_r_bind.add_argument("--machine", required=True, observation_safe=True)
    p_r_bind.add_argument("--mirror-root", default=None)
    p_r_bind.add_argument("--preferred-sync", choices=["auto", "tar", "rsync"], default=None)
    p_r_bind.add_argument("--exclude", action="append", default=[])
    p_r_bind.set_defaults(func=_cmd_repo_bind)

    p_r_unbind = sub.add_parser("repo-unbind", parents=[common], help="Remove device-local binding(s) for a repository")
    p_r_unbind.add_argument("--workspace-root", default=None)
    p_r_unbind.add_argument("--workspace-id", default=None, observation_safe=True)
    p_r_unbind.add_argument("--repo", "--repository-id", dest="repo", required=True, observation_safe=True)
    p_r_unbind.add_argument("--env", default=None, observation_safe=True)
    p_r_unbind.set_defaults(func=_cmd_repo_unbind)

    p_r_list = sub.add_parser("repo-list", parents=[common], help="List workspace repositories with remote markers and local bindings")
    p_r_list.add_argument("--workspace-root", default=None)
    p_r_list.add_argument("--workspace-id", default=None, observation_safe=True)
    p_r_list.set_defaults(func=_cmd_repo_list)

    p_r_show = sub.add_parser("repo-show", parents=[common], help="Show resolved remote target for a repository environment")
    add_target_args(p_r_show)
    p_r_show.set_defaults(func=_cmd_repo_show)

    # Sync, exec, run-script
    p_sync = sub.add_parser("sync", parents=[common], help="Unilaterally sync checkout or isolated worktree to its remote mirror")
    add_target_args(p_sync)
    p_sync.add_argument("--cwd", default=None)
    p_sync.add_argument("--force", action="store_true", help="Overwrite unexpected remote mirror drift")
    p_sync.set_defaults(func=_cmd_sync)

    p_exec = sub.add_parser("exec", parents=[common], help="Execute a guarded command on the resolved remote environment or locally")
    add_target_args(p_exec)
    p_exec.add_argument("--local", action="store_true")
    p_exec.add_argument("--cwd", default=None)
    p_exec.add_argument("--no-sync", action="store_true")
    p_exec.add_argument("--force", action="store_true")
    p_exec.add_argument("--timeout", type=int, default=300)
    p_exec.add_argument("command", nargs=argparse.REMAINDER)
    p_exec.set_defaults(func=_cmd_exec)

    p_rs = sub.add_parser("run-script", parents=[common], help="Run a local script remotely (synced in-repo or pre-recorded staged external)")
    add_target_args(p_rs)
    p_rs.add_argument("--local", action="store_true")
    p_rs.add_argument("--cwd", default=None)
    p_rs.add_argument("--no-sync", action="store_true")
    p_rs.add_argument("--force", action="store_true")
    p_rs.add_argument("--timeout", type=int, default=300)
    p_rs.add_argument("script")
    p_rs.add_argument("script_args", nargs=argparse.REMAINDER)
    p_rs.set_defaults(func=_cmd_run_script)

    # Detached jobs
    p_j_start = sub.add_parser("job-start", parents=[common], help="Start an attributed detached remote job")
    add_target_args(p_j_start)
    p_j_start.add_argument("--cwd", default=None)
    p_j_start.add_argument("--no-sync", action="store_true")
    p_j_start.add_argument("--force", action="store_true")
    p_j_start.add_argument("command", nargs=argparse.REMAINDER)
    p_j_start.set_defaults(func=_cmd_job_start)

    p_j_list = sub.add_parser("job-list", parents=[common], help="List tracked detached remote jobs from local ledger")
    p_j_list.add_argument("--workspace-root", default=None)
    p_j_list.add_argument("--workspace-id", default=None, observation_safe=True)
    p_j_list.add_argument("--repo", "--repository-id", dest="repo", default=None, observation_safe=True)
    p_j_list.add_argument("--execution-id", default=None, observation_safe=True)
    p_j_list.add_argument("--machine", default=None, observation_safe=True)
    p_j_list.set_defaults(func=_cmd_job_list)

    p_j_status = sub.add_parser("job-status", parents=[common], help="Check detached remote job liveness truthfully")
    p_j_status.add_argument("job_id", observation_safe=True)
    p_j_status.set_defaults(func=_cmd_job_status)

    p_j_logs = sub.add_parser("job-logs", parents=[common], help="Fetch trailing log lines for a detached remote job")
    p_j_logs.add_argument("job_id", observation_safe=True)
    p_j_logs.add_argument("--lines", type=int, default=100)
    p_j_logs.set_defaults(func=_cmd_job_logs)

    p_j_stop = sub.add_parser("job-stop", parents=[common], help="Stop a detached remote job after PID+StartTime check")
    p_j_stop.add_argument("job_id", observation_safe=True)
    p_j_stop.set_defaults(func=_cmd_job_stop)

    # Tunnels
    p_t_open = sub.add_parser("tunnel-open", parents=[common], help="Open a Windows-portable SSH local port-forwarding tunnel")
    add_target_args(p_t_open)
    p_t_open.add_argument("--local-port", type=int, required=True)
    p_t_open.add_argument("--remote-port", type=int, required=True)
    p_t_open.add_argument("--remote-host", default="127.0.0.1")
    p_t_open.add_argument("--bind-address", default="127.0.0.1")
    p_t_open.set_defaults(func=_cmd_tunnel_open)

    p_t_list = sub.add_parser("tunnel-list", parents=[common], help="List tracked SSH tunnels")
    p_t_list.add_argument("--workspace-root", default=None)
    p_t_list.add_argument("--workspace-id", default=None, observation_safe=True)
    p_t_list.add_argument("--repo", "--repository-id", dest="repo", default=None, observation_safe=True)
    p_t_list.add_argument("--execution-id", default=None, observation_safe=True)
    p_t_list.add_argument("--machine", default=None, observation_safe=True)
    p_t_list.set_defaults(func=_cmd_tunnel_list)

    p_t_close = sub.add_parser("tunnel-close", parents=[common], help="Close a tracked SSH tunnel")
    p_t_close.add_argument("tunnel_id", observation_safe=True)
    p_t_close.set_defaults(func=_cmd_tunnel_close)

    # Lifecycle & status
    p_mc = sub.add_parser("mirror-clean", parents=[common], help="Clean one tracked or resolved remote mirror")
    add_target_args(p_mc)
    p_mc.add_argument("--mirror-id", default=None, observation_safe=True)
    p_mc.set_defaults(func=_cmd_mirror_clean)

    p_doc = sub.add_parser("doctor", parents=[common], help="Diagnose local SSH remote readiness, schemas, bindings, and ControlMaster")
    p_doc.add_argument("--workspace-root", default=None)
    p_doc.add_argument("--machine", default=None, observation_safe=True)
    p_doc.add_argument("--check-ssh", action="store_true", help="Actively probe registered machine SSH connectivity")
    p_doc.set_defaults(func=_cmd_doctor)

    p_fin = sub.add_parser("finalize", parents=[common], help="Finalize temp files, finished jobs, tunnels, execution mirrors, and sockets")
    p_fin.add_argument("--workspace-root", default=None)
    p_fin.add_argument("--workspace-id", default=None, observation_safe=True)
    p_fin.add_argument("--repo", "--repository-id", dest="repo", default=None, observation_safe=True)
    p_fin.add_argument("--execution-id", default=None, observation_safe=True)
    p_fin.add_argument("--machine", default=None, observation_safe=True)
    p_fin.add_argument("--all", action="store_true", help="Finalize across all recorded resources")
    p_fin.add_argument("--stop-jobs", action="store_true", help="Explicitly stop still-running detached jobs")
    p_fin.add_argument("--clean-mirrors", action="store_true", help="Also clean canonical bound mirrors (execution mirrors always clean)")
    p_fin.set_defaults(func=_cmd_finalize)

    p_prune = sub.add_parser("prune", parents=[common], help="Sweep offline pending-cleanup tombstones and reconcile stale sockets/tunnels")
    p_prune.add_argument("--workspace-root", default=None)
    p_prune.add_argument("--workspace-id", default=None, observation_safe=True)
    p_prune.add_argument("--machine", default=None, observation_safe=True)
    p_prune.add_argument("--drop-history", action="store_true", help="Remove closed/cleaned/swept historical ledger entries")
    p_prune.set_defaults(func=_cmd_prune)

    p_mig = sub.add_parser("migrate-bindings", parents=[common], help="Upgrade legacy workspace_root-keyed bindings.yaml to (workspace_id, repo, env)")
    p_mig.add_argument("--dry-run", action="store_true", help="Inspect migration plan without modifying bindings.yaml")
    p_mig.set_defaults(func=_cmd_migrate_bindings)

    p_stat = sub.add_parser("status", parents=[common], help="Emit strictly read-only, redacted remote-status-v1 summary (zero SSH, zero writes)")
    p_stat.add_argument("--scope", choices=["global", "workspace"], default="global")
    p_stat.add_argument("--workspace-id", default=None, observation_safe=True)
    p_stat.add_argument("--workspace-root", default=None)
    p_stat.set_defaults(func=_cmd_status)

    p_guide = sub.add_parser("guide", help="Browse categorized remote CLI commands and contract ASTs")
    if "remote" in getattr(script_guide, "SURFACE_SCRIPTS", {}):
        script_guide.add_guide_arguments(p_guide, "remote")
    else:
        p_guide.add_argument("target", nargs="?", observation_safe=True, help="Optional category slug or command name.")
        p_guide.add_argument("--format", choices=("compact", "json"), default="compact", help="Output format (default: compact).")
    p_guide.set_defaults(func=lambda a, p=parser: _cmd_guide(a, p))

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    as_json = bool(getattr(args, "json", False))
    try:
        return int(args.func(args))
    except models.SshRemoteError as exc:
        return _emit_error(exc, as_json=as_json)


if __name__ == "__main__":
    raise SystemExit(main())
