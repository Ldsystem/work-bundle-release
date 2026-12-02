"""Unit and component tests for scripts/remote/sync_engine.py and jobs_tunnels.py."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_SCRIPTS_DIR = REPO_ROOT / "scripts" / "remote"


def _load_remote_mod(name: str):
    canonical = f"wb_remote_{name}"
    if canonical in sys.modules:
        return sys.modules[canonical]
    path = REMOTE_SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(canonical, path)
    assert spec is not None and spec.loader is not None, f"Missing module {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[canonical] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(canonical, None)
        raise
    return module


def _linux_machine(models: Any, probe: dict[str, Any] | None = None) -> Any:
    return models.MachineSpec(
        machine_id="dev-linux",
        ssh_alias="linux-box",
        os_family="linux",
        arch="amd64",
        default_shell="bash",
        default_mirror_root="/home/dev/mirrors",
        probe=probe or {},
    )


def _windows_machine(models: Any, probe: dict[str, Any] | None = None) -> Any:
    return models.MachineSpec(
        machine_id="dev-win",
        ssh_alias="win-box",
        os_family="windows",
        arch="amd64",
        default_shell="pwsh",
        default_mirror_root=r"C:\Users\dev\mirrors",
        probe=probe or {},
    )


def _decode_ssh_inner_command(ssh_cmd: list[str], os_family: str) -> str:
    remote_shell_cmd = ssh_cmd[-1]
    if os_family == "windows":
        marker = "-EncodedCommand "
        assert marker in remote_shell_cmd
        b64 = remote_shell_cmd.split(marker, 1)[1].strip()
        return base64.b64decode(b64).decode("utf-16-le")
    parts = shlex.split(remote_shell_cmd)
    assert len(parts) >= 3 and parts[1] == "-lc"
    return parts[2]


class _FakeMirrorRunner:
    """Simulated SSH runner backed by a real local directory acting as remote mirror."""

    def __init__(self, mirror_dir: Path, sync_engine: Any, os_family: str = "linux") -> None:
        self.mirror_dir = mirror_dir
        self.sync_engine = sync_engine
        self.os_family = os_family
        self.commands: list[tuple[list[str], str, bytes | None]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        inner = _decode_ssh_inner_command(cmd, self.os_family)
        stdin_bytes = kwargs.get("input")
        if isinstance(stdin_bytes, str):
            stdin_bytes = stdin_bytes.encode("utf-8")
        self.commands.append((cmd, inner, stdin_bytes))

        if self.sync_engine._MIRROR_ABSENT_MARKER in inner:
            if not self.mirror_dir.is_dir():
                out = self.sync_engine._MIRROR_ABSENT_MARKER + "\n"
            else:
                lines: list[str] = []
                for p in sorted(self.mirror_dir.rglob("*")):
                    if p.is_file() and not p.is_symlink():
                        rel = p.relative_to(self.mirror_dir).as_posix()
                        sha = self.sync_engine._sha256_file(p)
                        lines.append(f"{sha}\t{rel}")
                out = "\n".join(lines) + ("\n" if lines else "")
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        if "tar -xf -" in inner or "tar.exe -xf -" in inner:
            self.mirror_dir.mkdir(parents=True, exist_ok=True)
            assert stdin_bytes is not None
            with tarfile.open(fileobj=io.BytesIO(stdin_bytes), mode="r:*") as tf:
                tf.extractall(self.mirror_dir, filter="data")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if "mkdir -p" in inner or "New-Item -ItemType Directory" in inner:
            self.mirror_dir.mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if "rm -f --" in inner:
            tail = inner.split("rm -f --", 1)[1].strip()
            for rel in shlex.split(tail):
                target = self.mirror_dir / rel
                if target.is_file():
                    target.unlink()
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if "Remove-Item -LiteralPath" in inner:
            start = inner.index("@(") + 2
            end = inner.index(")", start)
            raw_items = inner[start:end].split(",")
            for raw in raw_items:
                rel = raw.strip().strip("'").replace("\\", "/")
                target = self.mirror_dir / rel
                if target.is_file():
                    target.unlink()
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        raise AssertionError(f"Unexpected remote command: {inner}")


def _setup_v4_workspace_with_worktree(tmp_path: Path, cfg: Path) -> tuple[Path, Path, Path]:
    ws = tmp_path / "demo-ws"
    (ws / ".work-bundle").mkdir(parents=True)
    member = ws / "app-core"
    member.mkdir()
    (member / "src.py").write_text("print('canonical')\n", encoding="utf-8")
    (ws / "credentials").mkdir()
    (ws / "credentials" / "credentials.yaml").write_text("secret: CANARY_DO_NOT_SYNC\n", encoding="utf-8")

    ws_id = "wb-syncws001"
    project_doc = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": ws_id, "slug": "demo-ws", "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.com/cp"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "app-core",
                "role": "source",
                "default_branch": "main",
                "remote": {"canonical": "ssh://git@example.com/org/app-core", "aliases": []},
                "workspace_binding": {"type": "member", "name": "app-core"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
                "remote_execution": {
                    "schema_version": 1,
                    "mode": "required",
                    "default_environment": "linux",
                    "environments": {"linux": {"os_family": "linux", "arch": "amd64"}},
                },
            }
        ],
    }
    (ws / ".work-bundle" / "project.yaml").write_text(yaml.safe_dump(project_doc), encoding="utf-8")

    (cfg / "registry").mkdir(parents=True, exist_ok=True)
    (cfg / "bootstrap.yaml").write_text(
        yaml.safe_dump(
            {
                "bootstrap_version": "v1",
                "authority": "canonical",
                "work_bundle_root": str(REPO_ROOT),
                "project_registry": "$work_bundle_config_root/registry/projects.yaml",
                "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
            }
        ),
        encoding="utf-8",
    )
    (cfg / "registry" / "projects.yaml").write_text(
        yaml.safe_dump(
            {
                "registry_schema_version": 1,
                "projects": [{"slug": "demo-ws", "workspace_id": ws_id}],
                "device_bindings": {
                    ws_id: {
                        "slug": "demo-ws",
                        "workspace_root": str(ws.resolve()),
                        "repositories": {
                            "app-core": {
                                "project_root": str(member.resolve()),
                                "checkout_kind": "manual",
                                "observed_at": "2026-12-02T00:00:00Z",
                            }
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    worktree = cfg / "worktrees" / ws_id / "exec-42" / "app-core"
    worktree.mkdir(parents=True)
    (worktree / "src.py").write_text("print('worktree-isolated')\n", encoding="utf-8")
    return ws.resolve(), member.resolve(), worktree.resolve()


def test_hardened_secret_exclusions_at_all_sync_roots(tmp_path: Path) -> None:
    sync_engine = _load_remote_mod("sync_engine")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("print('safe')\n", encoding="utf-8")

    # Secret canaries across every hardened pattern
    (repo / "credentials").mkdir()
    (repo / "credentials" / "credentials.yaml").write_text("secret: 1\n", encoding="utf-8")
    (repo / "sub" / "credentials").mkdir(parents=True)
    (repo / "sub" / "credentials" / "other.txt").write_text("secret: 2\n", encoding="utf-8")
    (repo / "credentials.yaml").write_text("secret: 3\n", encoding="utf-8")
    (repo / "api.secret").write_text("secret: 4\n", encoding="utf-8")
    (repo / "bundle.p12").write_bytes(b"p12")
    (repo / "cert.pfx").write_bytes(b"pfx")
    (repo / ".env").write_text("A=1\n", encoding="utf-8")
    (repo / ".env.local").write_text("B=2\n", encoding="utf-8")
    (repo / ".envrc").write_text("C=3\n", encoding="utf-8")
    (repo / "id_ed25519").write_text("KEY\n", encoding="utf-8")
    (repo / "id_rsa").write_text("KEY\n", encoding="utf-8")
    (repo / "server.key").write_text("KEY\n", encoding="utf-8")
    (repo / "ca.pem").write_text("PEM\n", encoding="utf-8")

    manifest = sync_engine.collect_manifest(repo)
    assert list(manifest.keys()) == ["src/main.py"]
    digest1 = sync_engine.compute_candidate_digest(manifest)
    digest2 = sync_engine.compute_candidate_digest(manifest)
    assert digest1 == digest2 and len(digest1) == 64


def test_v4_member_and_isolated_execution_worktree_sync_and_ledger_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    sync_engine = _load_remote_mod("sync_engine")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    ws, member, worktree = _setup_v4_workspace_with_worktree(tmp_path, cfg)

    mirror_base = tmp_path / "remote_mirrors"
    machine = models.MachineSpec(
        machine_id="dev-linux",
        ssh_alias="linux-box",
        os_family="linux",
        arch="amd64",
        default_shell="bash",
        default_mirror_root=str(mirror_base),
    )
    registry.register_machine(machine, config_root=cfg)
    bound = registry.bind_repository("wb-syncws001", "app-core", "linux", "dev-linux", workspace_root=ws, config_root=cfg)

    # Canonical member sync root resolution
    canonical_root, canonical_target = sync_engine.resolve_local_sync_root(
        workspace_root=ws, repository_id="app-core", config_root=cfg
    )
    assert canonical_root == member
    assert canonical_target.is_execution_mirror is False
    assert canonical_target.remote_mirror_root == bound["remote_mirror_root"]

    # Active isolated execution worktree resolves automatically from cwd with isolated remote mirror!
    wt_root, wt_target = sync_engine.resolve_local_sync_root(cwd=worktree, config_root=cfg)
    assert wt_root == worktree
    assert wt_target.workspace_id == "wb-syncws001"
    assert wt_target.repository_id == "app-core"
    assert wt_target.execution_id == "exec-42"
    assert wt_target.is_execution_mirror is True
    assert wt_target.remote_mirror_root != canonical_target.remote_mirror_root
    assert "__exec__exec-42" in (wt_target.remote_mirror_root or "")

    # Sync both mirrors independently and verify ledger attribution
    canonical_mirror_path = Path(canonical_target.remote_mirror_root or "")
    wt_mirror_path = Path(wt_target.remote_mirror_root or "")
    r_canon = sync_engine.sync_repository(
        canonical_target, runner=_FakeMirrorRunner(canonical_mirror_path, sync_engine), config_root=cfg
    )
    r_wt = sync_engine.sync_repository(
        wt_target, runner=_FakeMirrorRunner(wt_mirror_path, sync_engine), config_root=cfg
    )
    assert r_canon["candidate_digest"] != r_wt["candidate_digest"]
    assert (canonical_mirror_path / "src.py").read_text(encoding="utf-8") == "print('canonical')\n"
    assert (wt_mirror_path / "src.py").read_text(encoding="utf-8") == "print('worktree-isolated')\n"
    assert not (canonical_mirror_path / "credentials").exists()

    ledger = registry.load_ledger(config_root=cfg)
    assert len(ledger["mirrors"]) == 2
    mirrors = list(ledger["mirrors"].values())
    exec_mirrors = [m for m in mirrors if m["is_execution_mirror"]]
    assert len(exec_mirrors) == 1
    assert exec_mirrors[0]["workspace_id"] == "wb-syncws001"
    assert exec_mirrors[0]["repository_id"] == "app-core"
    assert exec_mirrors[0]["execution_id"] == "exec-42"
    assert exec_mirrors[0]["file_count"] == 1
    assert exec_mirrors[0]["total_bytes"] == len("print('worktree-isolated')\n")


def test_sync_rsync_invokes_uniform_macos_keychain_and_records_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    transport = _load_remote_mod("transport")
    sync_engine = _load_remote_mod("sync_engine")

    cfg = tmp_path / "cfg"
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    monkeypatch.setattr(sys, "platform", "darwin")

    checkout = tmp_path / "repo"
    checkout.mkdir()
    (checkout / "a.py").write_text("x = 1\n", encoding="utf-8")

    keychain_calls: list[str] = []
    monkeypatch.setattr(
        transport,
        "ensure_macos_keychain_identities",
        lambda alias, **kw: (keychain_calls.append(alias), {"status": "ready"})[1],
    )

    rsync_cmds: list[list[str]] = []

    def runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if cmd[0] == "rsync":
            rsync_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=sync_engine._MIRROR_ABSENT_MARKER + "\n", stderr="")

    target = models.ResolvedTarget(
        target_name="app.linux",
        machine=_linux_machine(models, probe={"has_rsync": True}),
        local_checkout_root=checkout,
        remote_mirror_root="/home/dev/mirrors/app",
        preferred_sync="rsync",
        workspace_id="wb-ws1",
        repository_id="app",
        environment="linux",
    )
    res = sync_engine.sync_repository(target, runner=runner, config_root=cfg)
    assert res["transport_used"] == "rsync"
    assert len(rsync_cmds) == 1
    assert len(keychain_calls) >= 2  # once for remote probe + once for rsync!
    assert "--exclude" in rsync_cmds[0]
    assert "credentials" in rsync_cmds[0]
    ledger = registry.load_ledger(config_root=cfg)
    assert len(ledger["connections"]) == 1


def test_stage_external_script_records_deterministic_path_before_ssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    jobs_tunnels = _load_remote_mod("jobs_tunnels")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    checkout = tmp_path / "repo"
    checkout.mkdir()
    script_file = tmp_path / "external_check.sh"
    script_file.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")

    target = models.ResolvedTarget(
        target_name="app.linux",
        machine=_linux_machine(models),
        local_checkout_root=checkout,
        remote_mirror_root="/home/dev/mirrors/app",
        workspace_id="wb-ws1",
        repository_id="app",
        environment="linux",
        execution_id="exec-9",
    )

    observed_before_ssh: dict[str, Any] = {}

    def failing_ssh_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        # Verify the staged temp file is ALREADY persisted in resource-ledger.json BEFORE SSH finishes!
        ledger_now = registry.load_ledger(config_root=cfg)
        observed_before_ssh["temp_files"] = dict(ledger_now["temp_files"])
        inner = _decode_ssh_inner_command(cmd, "linux")
        assert "mktemp" not in inner  # Must use deterministic client-assigned path, not remote mktemp!
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)

    with pytest.raises(models.SshRemoteError) as exc_info:
        jobs_tunnels.stage_external_script(
            target,
            script_file,
            remote_pwd="/home/dev/mirrors/app",
            script_args=["--verbose"],
            config_root=cfg,
            runner=failing_ssh_runner,
        )
    assert exc_info.value.code == "SSH_TIMEOUT"
    assert len(observed_before_ssh["temp_files"]) == 1
    entry = next(iter(observed_before_ssh["temp_files"].values()))
    assert entry["state"] == "staged"
    assert entry["kind"] == "staged-script"
    assert entry["workspace_id"] == "wb-ws1"
    assert entry["repository_id"] == "app"
    assert entry["execution_id"] == "exec-9"
    assert entry["state_rel_path"].startswith("staged/")
    assert entry["size_bytes"] == len(script_file.read_bytes())

    # On successful run, ledger marks the staged temp file cleaned
    def ok_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        inner = _decode_ssh_inner_command(cmd, "linux")
        assert "mktemp" not in inner
        return subprocess.CompletedProcess(cmd, 0, stdout="ran-ok\n", stderr="")

    res = jobs_tunnels.stage_external_script(
        target,
        script_file,
        remote_pwd="/home/dev/mirrors/app",
        config_root=cfg,
        runner=ok_runner,
    )
    assert res["result"].returncode == 0
    ledger_after = registry.load_ledger(config_root=cfg)
    assert ledger_after["temp_files"][res["temp_id"]]["state"] == "cleaned"


def test_detached_jobs_attribution_log_bytes_and_unknown_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    jobs_tunnels = _load_remote_mod("jobs_tunnels")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    checkout = tmp_path / "repo"
    checkout.mkdir()

    target = models.ResolvedTarget(
        target_name="app.linux",
        machine=_linux_machine(models),
        local_checkout_root=checkout,
        remote_mirror_root="/home/dev/mirrors/app",
        workspace_id="wb-ws1",
        repository_id="app",
        environment="linux",
        execution_id="exec-7",
    )

    # ACL blocks before SSH
    with pytest.raises(models.SshRemoteError) as acl_exc:
        jobs_tunnels.start_job(target, "rm -rf /", config_root=cfg, runner=lambda *a, **kw: pytest.fail("must not run"))
    assert acl_exc.value.code == "ACL_DANGEROUS_DELETE"

    responses = [
        subprocess.CompletedProcess(
            ["ssh"],
            0,
            stdout=(
                "JOB_PID=4321\n"
                "JOB_START=Tue Dec  1 08:00:00 2026\n"
                "JOB_DIR=/home/dev/.local/state/work-bundle-remote/jobs/j1\n"
                "JOB_LOG=/home/dev/.local/state/work-bundle-remote/jobs/j1/output.log\n"
                "JOB_EXIT=/home/dev/.local/state/work-bundle-remote/jobs/j1/exit_code\n"
            ),
            stderr="",
        ),
        subprocess.CompletedProcess(
            ["ssh"],
            0,
            stdout="ALIVE=1\nSTART=Tue Dec  1 08:00:00 2026\nLOG_BYTES=2048\n",
            stderr="",
        ),
        subprocess.CompletedProcess(["ssh"], 255, stdout="", stderr="Connection timed out"),
        subprocess.CompletedProcess(["ssh"], 0, stdout="line1\nline2\n", stderr=""),
        subprocess.CompletedProcess(["ssh"], 0, stdout="STOP_RESULT=STOPPED\n", stderr=""),
    ]

    def runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        return responses.pop(0)

    job = jobs_tunnels.start_job(target, "pytest -q --token=SECRET_CANARY", config_root=cfg, runner=runner)
    assert job["workspace_id"] == "wb-ws1"
    assert job["repository_id"] == "app"
    assert job["execution_id"] == "exec-7"
    assert job["pid"] == 4321

    # Ledger must NOT persist raw command secrets!
    ledger_raw = (cfg / "ssh-remote" / "resource-ledger.json").read_text(encoding="utf-8")
    assert "SECRET_CANARY" not in ledger_raw

    st = jobs_tunnels.job_status(job["job_id"], config_root=cfg, runner=runner)
    assert st["state"] == "running"
    assert st["log_bytes"] == 2048

    st_drop = jobs_tunnels.job_status(job["job_id"], config_root=cfg, runner=runner)
    assert st_drop["state"] == "unknown"
    assert st_drop["alive"] is None

    logs = jobs_tunnels.job_logs(job["job_id"], lines=20, config_root=cfg, runner=runner)
    assert logs["log"] == "line1\nline2\n"

    stopped = jobs_tunnels.stop_job(job["job_id"], config_root=cfg, runner=runner)
    assert stopped["state"] == "stopped"


def test_windows_portable_tunnel_spawn_liveness_and_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    transport = _load_remote_mod("transport")
    jobs_tunnels = _load_remote_mod("jobs_tunnels")

    cfg = tmp_path / "cfg"
    machine = _linux_machine(models)

    # Verify Windows spawn omits POSIX-only start_new_session and close uses taskkill (never SIGKILL)
    popen_kwargs_seen: list[dict[str, Any]] = []
    taskkill_cmds: list[list[str]] = []

    class _FakeWinProc:
        pid = 54321
        returncode = None

        @staticmethod
        def poll():
            return None

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    monkeypatch.setattr(subprocess, "DETACHED_PROCESS", 0x00000008, raising=False)

    def fake_popen(cmd, **kwargs):
        popen_kwargs_seen.append(dict(kwargs))
        return _FakeWinProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(jobs_tunnels, "_is_local_pid_alive", lambda pid: pid == 54321)

    def fake_run(cmd, **kwargs):
        taskkill_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    # Remove SIGKILL to prove Windows close never touches signal.SIGKILL!
    if hasattr(signal, "SIGKILL"):
        monkeypatch.delattr(signal, "SIGKILL")

    tun = jobs_tunnels.open_tunnel(
        machine,
        local_port=18080,
        remote_port=8080,
        workspace_id="wb-ws1",
        repository_id="app",
        environment="linux",
        execution_id="exec-1",
        config_root=cfg,
    )
    assert "start_new_session" not in popen_kwargs_seen[0]
    assert popen_kwargs_seen[0]["creationflags"] == (0x00000200 | 0x00000008)
    assert popen_kwargs_seen[0]["stdin"] is subprocess.DEVNULL
    assert popen_kwargs_seen[0]["stdout"] is subprocess.DEVNULL
    assert popen_kwargs_seen[0]["stderr"] is subprocess.DEVNULL
    assert tun["workspace_id"] == "wb-ws1"
    assert tun["local_pid"] == 54321

    closed = jobs_tunnels.close_tunnel(tun["tunnel_id"], config_root=cfg)
    assert closed["state"] == "closed"
    assert any(cmd[0] == "taskkill" and "54321" in cmd for cmd in taskkill_cmds)

    # Also verify macOS Keychain check runs before tunnel spawn on darwin
    monkeypatch.setattr(sys, "platform", "darwin")
    kc_seen: list[str] = []
    monkeypatch.setattr(
        transport,
        "ensure_macos_keychain_identities",
        lambda alias, **kw: (kc_seen.append(alias), {"status": "ready"})[1],
    )
    tun2 = jobs_tunnels.open_tunnel(
        machine,
        local_port=18081,
        remote_port=8081,
        config_root=cfg,
        spawner=lambda _cmd: _FakeWinProc(),
    )
    assert kc_seen == ["linux-box"]
    ledger = registry.load_ledger(config_root=cfg)
    assert tun2["tunnel_id"] in ledger["tunnels"]


def test_sync_drift_force_windows_tar_exe_and_windows_staged_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    sync_engine = _load_remote_mod("sync_engine")
    jobs_tunnels = _load_remote_mod("jobs_tunnels")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "hello.txt").write_text("v1\n", encoding="utf-8")
    (checkout / "old.txt").write_text("bye\n", encoding="utf-8")

    # Windows tar.exe delta upload, deletion, drift detection, and --force repair
    win_mirror = tmp_path / "win_mirror"
    win_target = models.ResolvedTarget(
        target_name="app.win",
        machine=_windows_machine(models),
        local_checkout_root=checkout,
        remote_mirror_root=str(win_mirror),
        workspace_id="wb-winws01",
        repository_id="app",
        environment="win",
    )
    win_runner = _FakeMirrorRunner(win_mirror, sync_engine, os_family="windows")
    r1 = sync_engine.sync_repository(win_target, runner=win_runner, config_root=cfg)
    assert r1["transport_used"] == "tar"
    assert any("tar.exe -xf -" in inner for _, inner, _ in win_runner.commands)

    (checkout / "old.txt").unlink()
    r2 = sync_engine.sync_repository(win_target, runner=win_runner, config_root=cfg)
    assert r2["deleted_count"] == 1
    assert not (win_mirror / "old.txt").exists()

    # Drift detection fails without force and repairs with force=True
    (win_mirror / "hello.txt").write_text("remote-drifted\n", encoding="utf-8")
    with pytest.raises(models.SshRemoteError) as drift_exc:
        sync_engine.sync_repository(win_target, runner=win_runner, config_root=cfg)
    assert drift_exc.value.code == "REMOTE_DRIFT_DETECTED"

    r3 = sync_engine.sync_repository(win_target, force=True, runner=win_runner, config_root=cfg)
    assert r3["uploaded_count"] == 1
    assert (win_mirror / "hello.txt").read_text(encoding="utf-8") == "v1\n"

    # Explicit rsync on Windows fails cleanly
    bad_win_rsync = models.ResolvedTarget(
        target_name="app.win",
        machine=_windows_machine(models, probe={"has_rsync": False}),
        local_checkout_root=checkout,
        remote_mirror_root=str(win_mirror),
        preferred_sync="rsync",
    )
    with pytest.raises(models.SshRemoteError) as rsync_exc:
        sync_engine.sync_repository(bad_win_rsync, runner=win_runner, config_root=cfg)
    assert rsync_exc.value.code == "RSYNC_UNAVAILABLE"

    # Windows stage_external_script uses deterministic path (NO NewGuid) recorded BEFORE SSH
    ps_script = tmp_path / "check.ps1"
    ps_script.write_text("Write-Output 'win-ok'\n", encoding="utf-8")
    recorded_before: list[str] = []

    def win_stage_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        inner = _decode_ssh_inner_command(cmd, "windows")
        assert "NewGuid" not in inner
        assert "work-bundle-remote" in inner
        recorded_before.extend(registry.load_ledger(config_root=cfg)["temp_files"].keys())
        return subprocess.CompletedProcess(cmd, 0, stdout="win-ok\n", stderr="")

    staged = jobs_tunnels.stage_external_script(
        win_target,
        ps_script,
        remote_pwd=str(win_mirror),
        config_root=cfg,
        runner=win_stage_runner,
    )
    assert staged["temp_id"] in recorded_before
    assert registry.load_ledger(config_root=cfg)["temp_files"][staged["temp_id"]]["state"] == "cleaned"
