"""CLI, lifecycle (doctor/finalize/prune/status), redaction, and wrapper tests for scripts/remote.py."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jsonschema
import pytest
import yaml

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_SCRIPTS_DIR = REPO_ROOT / "scripts" / "remote"
REMOTE_WRAPPER = REPO_ROOT / "scripts" / "remote.py"
REMOTE_STATUS_SCHEMA = REPO_ROOT / "references" / "assets" / "remote" / "contract" / "remote-status-v1.schema.json"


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


def _load_wrapper():
    spec = importlib.util.spec_from_file_location("runtime_wrapper_remote_test", REMOTE_WRAPPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _create_workspace(tmp_path: Path, cfg: Path, *, ws_id: str = "wb-cliws01", slug: str = "cli-ws") -> tuple[Path, Path]:
    ws = tmp_path / slug
    (ws / ".work-bundle").mkdir(parents=True)
    member = ws / "service-api"
    member.mkdir()
    (member / "app.py").write_text("print('ok')\n", encoding="utf-8")

    project_doc = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": ws_id, "slug": slug, "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.com/cp"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "service-api",
                "role": "source",
                "default_branch": "main",
                "remote": {"canonical": "ssh://git@example.com/org/service-api", "aliases": []},
                "workspace_binding": {"type": "member", "name": "service-api"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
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
    reg_path = cfg / "registry" / "projects.yaml"
    if reg_path.is_file():
        reg_doc = yaml.safe_load(reg_path.read_text(encoding="utf-8"))
    else:
        reg_doc = {"registry_schema_version": 1, "projects": [], "device_bindings": {}}
    reg_doc["projects"].append({"slug": slug, "workspace_id": ws_id})
    reg_doc["device_bindings"][ws_id] = {
        "slug": slug,
        "workspace_root": str(ws.resolve()),
        "repositories": {
            "service-api": {
                "project_root": str(member.resolve()),
                "checkout_kind": "manual",
                "observed_at": "2026-12-02T00:00:00Z",
            }
        },
    }
    reg_path.write_text(yaml.safe_dump(reg_doc), encoding="utf-8")
    return ws.resolve(), member.resolve()


def _run_dispatcher(argv: list[str], *, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, cwd: Path | None = None) -> tuple[int, str, str]:
    dispatcher = _load_remote_mod("dispatcher")
    if cwd is not None:
        monkeypatch.chdir(cwd)
    rc = dispatcher.main(argv)
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_public_wrapper_pinned_uv_metadata_and_windows_safe_reexec(monkeypatch: pytest.MonkeyPatch) -> None:
    text = REMOTE_WRAPPER.read_text(encoding="utf-8")
    assert '# requires-python = ">=3.13"' in text
    assert '"pyyaml==6.0.3"' in text
    assert '"jsonschema==4.25.1"' in text
    assert "sys.dont_write_bytecode = True" in text

    wrapper = _load_wrapper()
    assert wrapper.RUNTIME_DEPENDENCIES == (("yaml", "pyyaml"), ("jsonschema", "jsonschema"))

    # Missing uv returns typed actionable error
    monkeypatch.setattr(wrapper, "_missing_runtime_dependencies", lambda: ["yaml", "jsonschema"])
    monkeypatch.setattr(wrapper.shutil, "which", lambda _name: None)
    ready, failure = wrapper._ensure_managed_runtime(argv=["remote.py", "doctor"], environ={})
    assert ready is False
    assert failure is not None and failure.startswith("WB_RUNTIME_DEPENDENCY_UNAVAILABLE:")
    assert "install uv" in failure

    # Recursion guard
    ready2, failure2 = wrapper._ensure_managed_runtime(
        argv=["remote.py", "doctor"], environ={wrapper.UV_REEXEC_ENV: "1"}
    )
    assert ready2 is False and failure2 is not None and "uv could not hydrate" in failure2

    # Windows-safe subprocess.run path on os.name == "nt"
    monkeypatch.setattr(wrapper.shutil, "which", lambda _name: "C:\\uv\\uv.exe")
    monkeypatch.setattr(wrapper.os, "name", "nt")
    ran: dict[str, Any] = {}

    def fake_subproc_run(cmd, env=None, check=False):
        ran["cmd"] = cmd
        ran["env"] = env
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(wrapper.subprocess, "run", fake_subproc_run)
    with pytest.raises(SystemExit) as exit_info:
        wrapper._ensure_managed_runtime(argv=["remote.py", "status", "--json"], environ={"KEEP": "1"})
    assert exit_info.value.code == 0
    assert ran["cmd"][:2] == ["C:\\uv\\uv.exe", "run"]
    assert ran["env"][wrapper.UV_REEXEC_ENV] == "1"


def test_flat_1_level_kebab_commands_and_invocation_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dispatcher = _load_remote_mod("dispatcher")
    parser = dispatcher.build_parser()
    subparsers = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)]
    assert len(subparsers) == 1
    commands = set(subparsers[0].choices.keys())
    expected = {
        "machine-add",
        "machine-list",
        "machine-show",
        "machine-probe",
        "machine-remove",
        "repo-mark",
        "repo-unmark",
        "repo-bind",
        "repo-unbind",
        "repo-list",
        "repo-show",
        "sync",
        "exec",
        "run-script",
        "job-start",
        "job-list",
        "job-status",
        "job-logs",
        "job-stop",
        "tunnel-open",
        "tunnel-list",
        "tunnel-close",
        "mirror-clean",
        "doctor",
        "finalize",
        "prune",
        "migrate-bindings",
        "status",
        "guide",
    }
    assert expected <= commands

    # End-to-end invocation observation with surface='remote' AND WORK_BUNDLE_INVOCATION_LOG=0 opt-out
    cfg_enabled = tmp_path / "obs-on"
    env_on = {
        **os.environ,
        "WB_CONFIG_ROOT": str(cfg_enabled),
        "WORK_BUNDLE_INVOCATION_LOG": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    proc_on = subprocess.run(
        [sys.executable, str(REMOTE_WRAPPER), "status", "--scope", "global", "--json"],
        capture_output=True,
        text=True,
        env=env_on,
        check=False,
    )
    assert proc_on.returncode == 0
    db_path = cfg_enabled / "usage" / "invocations.sqlite3"
    assert db_path.is_file()
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT surface, command, state, exit_code FROM invocation").fetchall()
    assert rows == [("remote", "status", "completed", 0)]

    # With WORK_BUNDLE_INVOCATION_LOG=0, NO sqlite file and NO ssh-remote dir created!
    cfg_off = tmp_path / "obs-off"
    env_off = {
        **os.environ,
        "WB_CONFIG_ROOT": str(cfg_off),
        "WORK_BUNDLE_INVOCATION_LOG": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    proc_off = subprocess.run(
        [sys.executable, str(REMOTE_WRAPPER), "status", "--scope", "global", "--json"],
        capture_output=True,
        text=True,
        env=env_off,
        check=False,
    )
    assert proc_off.returncode == 0
    assert not cfg_off.exists()  # Strictly read-only, zero writes!
    status_payload = json.loads(proc_off.stdout)
    assert status_payload["state_present"] is False
    assert status_payload["data_freshness"] == "last_recorded_local_state"
    schema = json.loads(REMOTE_STATUS_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(status_payload)


def test_status_json_airtight_redaction_and_workspace_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    lifecycle = _load_remote_mod("lifecycle")

    cfg = tmp_path / "SECRET_CFG_HOME_CANARY"
    ws_a, _ = _create_workspace(tmp_path, cfg, ws_id="wb-wsalpha", slug="SECRET_WS_A_PATH")
    ws_b, _ = _create_workspace(tmp_path, cfg, ws_id="wb-wsbeta", slug="SECRET_WS_B_PATH")

    # Register machine with sensitive home paths and raw probe overflow
    registry.register_machine(
        models.MachineSpec(
            machine_id="lin-box",
            ssh_alias="ubuntu-dev",
            os_family="linux",
            arch="amd64",
            default_shell="bash",
            default_mirror_root="/home/REMOTE_USER_CANARY/mirrors",
            probe={
                "has_tar": True,
                "has_rsync": True,
                "has_git": True,
                "has_python3": True,
                "home_dir": "/home/REMOTE_USER_CANARY",
                "raw_overflow_secret": "PROBE_OVERFLOW_CANARY",
                "probed_at": "2026-12-02T07:00:00Z",
            },
        ),
        config_root=cfg,
    )
    registry.bind_repository(
        "wb-wsalpha",
        "service-api",
        "linux",
        "lin-box",
        workspace_root=ws_a,
        remote_mirror_root="/home/REMOTE_USER_CANARY/mirrors/ws-a/service-api",
        config_root=cfg,
    )
    registry.bind_repository(
        "wb-wsbeta",
        "service-api",
        "linux",
        "lin-box",
        workspace_root=ws_b,
        remote_mirror_root="/home/REMOTE_USER_CANARY/mirrors/ws-b/service-api",
        config_root=cfg,
    )

    now = models.utc_now_rfc3339()

    def seed_ledger(ledger: dict[str, Any]) -> None:
        ledger["mirrors"]["mir-a"] = {
            "mirror_id": "mir-a",
            "workspace_id": "wb-wsalpha",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": None,
            "machine_id": "lin-box",
            "mirror_slug": "service-api/linux",
            "remote_mirror_root": "/home/REMOTE_USER_CANARY/mirrors/ws-a/service-api",
            "local_checkout_root": str(ws_a / "service-api"),
            "sync_state_file": "mir-a.json",
            "is_execution_mirror": False,
            "transport_used": "tar",
            "candidate_digest": "a" * 64,
            "file_count": 12,
            "total_bytes": 4096,
            "state": "active",
            "created_at": now,
            "last_synced_at": now,
            "updated_at": now,
        }
        ledger["mirrors"]["mir-b"] = {
            **ledger["mirrors"]["mir-a"],
            "mirror_id": "mir-b",
            "workspace_id": "wb-wsbeta",
            "remote_mirror_root": "/home/REMOTE_USER_CANARY/mirrors/ws-b/service-api",
            "local_checkout_root": str(ws_b / "service-api"),
        }
        ledger["temp_files"]["tmp-a"] = {
            "temp_id": "tmp-a",
            "workspace_id": "wb-wsalpha",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": None,
            "machine_id": "lin-box",
            "kind": "staged-script",
            "state_rel_path": "staged/tmp-a.sh",
            "remote_path": "/home/REMOTE_USER_CANARY/.local/state/work-bundle-remote/staged/tmp-a.sh",
            "size_bytes": 256,
            "state": "staged",
            "created_at": now,
            "updated_at": now,
        }
        ledger["jobs"]["job-a"] = {
            "job_id": "job-a",
            "workspace_id": "wb-wsalpha",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": None,
            "machine_id": "lin-box",
            "os_family": "linux",
            "ssh_alias": "ubuntu-dev",
            "pid": 1111,
            "start_time": "Tue Dec 2 08:00:00 2026",
            "state": "running",
            "alive": True,
            "exit_code": None,
            "log_bytes": 512,
            "remote_dir_path": "/home/REMOTE_USER_CANARY/.local/state/work-bundle-remote/jobs/job-a",
            "remote_log_path": "/home/REMOTE_USER_CANARY/.local/state/work-bundle-remote/jobs/job-a/output.log",
            "remote_exit_path": "/home/REMOTE_USER_CANARY/.local/state/work-bundle-remote/jobs/job-a/exit_code",
            "state_rel_dir": "jobs/job-a",
            "pid_reused": False,
            "created_at": now,
            "updated_at": now,
            "checked_at": now,
            "stopped_at": None,
        }
        ledger["connections"]["cm-0123456789abcdef"] = {
            "conn_id": "cm-0123456789abcdef",
            "workspace_id": "wb-wsalpha",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": None,
            "machine_id": "lin-box",
            "ssh_alias": "ubuntu-dev",
            "control_path": f"{cfg}/ssh-remote/control-sockets/%C",
            "uses_short_fallback": False,
            "state": "active",
            "created_at": now,
            "last_used_at": now,
            "updated_at": now,
        }

    registry.mutate_ledger(seed_ledger, config_root=cfg)

    # Guard against any SSH or subprocess invocation during status --json!
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("status must NEVER run subprocess/SSH"))

    # Workspace-scoped status via --workspace-root must isolate to wb-wsalpha AND leak ZERO paths/secrets!
    payload = lifecycle.build_status_payload(config_root=cfg, scope="workspace", workspace_root=ws_a)
    schema = json.loads(REMOTE_STATUS_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(payload)

    dumped = json.dumps(payload)
    for forbidden in (
        "SECRET_CFG_HOME_CANARY",
        "SECRET_WS_A_PATH",
        "SECRET_WS_B_PATH",
        "REMOTE_USER_CANARY",
        "PROBE_OVERFLOW_CANARY",
        "wb-wsbeta",
        "control-sockets",
        "output.log",
    ):
        assert forbidden not in dumped, f"Leaked forbidden canary {forbidden!r} in status output"

    assert payload["workspace_id"] == "wb-wsalpha"
    assert len(payload["mirrors"]) == 1
    assert len(payload["repositories"]) == 1
    assert payload["repositories"][0]["file_count"] == 12
    assert payload["repositories"][0]["temp_bytes"] == 256
    assert payload["repositories"][0]["log_bytes"] == 512
    assert payload["temp_files"][0]["state_rel_path"] == "staged/tmp-a.sh"
    assert payload["temp_files"][0]["basename"] == "tmp-a.sh"
    assert payload["connections"][0]["conn_id"] == "cm-0123456789abcdef"

    # Global status sees both workspaces without leaking paths
    global_payload = lifecycle.build_status_payload(config_root=cfg, scope="global")
    jsonschema.Draft202012Validator(schema).validate(global_payload)
    assert global_payload["summary"]["binding_count"] == 2
    assert global_payload["summary"]["active_mirror_count"] == 2
    assert "REMOTE_USER_CANARY" not in json.dumps(global_payload)


def test_finalize_safe_defaults_opt_ins_offline_tombstones_and_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    lifecycle = _load_remote_mod("lifecycle")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    ws, _ = _create_workspace(tmp_path, cfg, ws_id="wb-finws01", slug="fin-ws")

    registry.register_machine(
        models.MachineSpec(
            machine_id="lin-box",
            ssh_alias="ubuntu-dev",
            os_family="linux",
            arch="amd64",
            default_shell="bash",
            default_mirror_root="/home/dev/mirrors",
        ),
        config_root=cfg,
    )

    sync_state_dir = cfg / "ssh-remote" / "sync-state"
    sync_state_dir.mkdir(parents=True)
    (sync_state_dir / "exec-mir.json").write_text("{}\n", encoding="utf-8")
    (sync_state_dir / "bound-mir.json").write_text("{}\n", encoding="utf-8")
    now = models.utc_now_rfc3339()

    def seed(ledger: dict[str, Any]) -> None:
        ledger["mirrors"]["mir-exec"] = {
            "mirror_id": "mir-exec",
            "workspace_id": "wb-finws01",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": "exec-5",
            "machine_id": "lin-box",
            "mirror_slug": "service-api/linux/exec/exec-5",
            "remote_mirror_root": "/home/dev/mirrors/fin-ws/service-api/linux__exec__exec-5",
            "local_checkout_root": str(cfg / "worktrees" / "wb-finws01" / "exec-5" / "service-api"),
            "sync_state_file": "exec-mir.json",
            "is_execution_mirror": True,
            "transport_used": "tar",
            "candidate_digest": "b" * 64,
            "file_count": 3,
            "total_bytes": 100,
            "state": "active",
            "created_at": now,
            "last_synced_at": now,
            "updated_at": now,
        }
        ledger["mirrors"]["mir-bound"] = {
            "mirror_id": "mir-bound",
            "workspace_id": "wb-finws01",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": None,
            "machine_id": "lin-box",
            "mirror_slug": "service-api/linux",
            "remote_mirror_root": "/home/dev/mirrors/fin-ws/service-api/linux",
            "local_checkout_root": str(ws / "service-api"),
            "sync_state_file": "bound-mir.json",
            "is_execution_mirror": False,
            "transport_used": "tar",
            "candidate_digest": "c" * 64,
            "file_count": 3,
            "total_bytes": 100,
            "state": "active",
            "created_at": now,
            "last_synced_at": now,
            "updated_at": now,
        }
        ledger["temp_files"]["tmp-1"] = {
            "temp_id": "tmp-1",
            "workspace_id": "wb-finws01",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": "exec-5",
            "machine_id": "lin-box",
            "kind": "staged-script",
            "state_rel_path": "staged/tmp-1.sh",
            "remote_path": "$HOME/.local/state/work-bundle-remote/staged/tmp-1.sh",
            "size_bytes": 64,
            "state": "staged",
            "created_at": now,
            "updated_at": now,
        }
        ledger["jobs"]["job-running"] = {
            "job_id": "job-running",
            "workspace_id": "wb-finws01",
            "repository_id": "service-api",
            "environment": "linux",
            "execution_id": "exec-5",
            "machine_id": "lin-box",
            "os_family": "linux",
            "ssh_alias": "ubuntu-dev",
            "pid": 8001,
            "start_time": "Tue Dec 2 08:00:00 2026",
            "state": "running",
            "alive": True,
            "exit_code": None,
            "log_bytes": 100,
            "remote_dir_path": "/home/dev/.local/state/work-bundle-remote/jobs/job-running",
            "remote_log_path": "/home/dev/.local/state/work-bundle-remote/jobs/job-running/output.log",
            "remote_exit_path": "/home/dev/.local/state/work-bundle-remote/jobs/job-running/exit_code",
            "state_rel_dir": "jobs/job-running",
            "pid_reused": False,
            "created_at": now,
            "updated_at": now,
            "checked_at": now,
            "stopped_at": None,
        }
        ledger["jobs"]["job-done"] = {
            **ledger["jobs"]["job-running"],
            "job_id": "job-done",
            "pid": 8002,
            "state": "completed",
            "alive": False,
            "exit_code": 0,
            "remote_dir_path": "/home/dev/.local/state/work-bundle-remote/jobs/job-done",
            "state_rel_dir": "jobs/job-done",
        }

    registry.mutate_ledger(seed, config_root=cfg)

    # 1. Offline host during finalize records pending-cleanup tombstones and NEVER stops running jobs without --stop-jobs
    def offline_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 255, stdout="", stderr="Connection timed out")

    fin_offline = lifecycle.finalize_resources(
        config_root=cfg,
        workspace_id="wb-finws01",
        stop_jobs=False,
        clean_mirrors=False,
        runner=offline_runner,
    )
    assert fin_offline["status"] == "partial_offline"
    assert fin_offline["still_running_jobs"] == ["job-running"]
    assert len(fin_offline["pending_cleanups_recorded"]) == 3  # tmp-1, job-done dir, mir-exec (NOT mir-bound!)
    assert not (sync_state_dir / "exec-mir.json").exists()
    assert (sync_state_dir / "bound-mir.json").exists()  # bound mirror preserved without --clean-mirrors!

    ledger_mid = registry.load_ledger(config_root=cfg)
    assert ledger_mid["mirrors"]["mir-bound"]["state"] == "active"
    assert ledger_mid["mirrors"]["mir-exec"]["state"] == "pending-cleanup"
    assert ledger_mid["temp_files"]["tmp-1"]["state"] == "pending-cleanup"
    assert ledger_mid["jobs"]["job-done"]["state"] == "pending-cleanup"
    assert ledger_mid["jobs"]["job-running"]["state"] == "running"

    # 2. Once host is reachable again, prune sweeps all pending-cleanup tombstones cleanly!
    def online_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="STOP_RESULT=STOPPED\n", stderr="")

    pruned = lifecycle.prune_resources(config_root=cfg, workspace_id="wb-finws01", runner=online_runner)
    assert len(pruned["swept_tombstones"]) == 3
    assert pruned["remaining_pending"] == 0

    ledger_after_prune = registry.load_ledger(config_root=cfg)
    assert ledger_after_prune["mirrors"]["mir-exec"]["state"] == "cleaned"
    assert ledger_after_prune["temp_files"]["tmp-1"]["state"] == "cleaned"
    assert ledger_after_prune["jobs"]["job-done"]["state"] == "cleaned"

    # 3. Explicit --stop-jobs and --clean-mirrors cleans running job and bound mirror
    fin_full = lifecycle.finalize_resources(
        config_root=cfg,
        workspace_id="wb-finws01",
        stop_jobs=True,
        clean_mirrors=True,
        runner=online_runner,
    )
    assert fin_full["status"] == "ok"
    assert "job-running" in fin_full["stopped_jobs"]
    assert "mir-bound" in fin_full["cleaned_mirrors"]
    assert not (sync_state_dir / "bound-mir.json").exists()


def test_cli_end_to_end_machine_repo_exec_doctor_guide_and_standalone_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    transport = _load_remote_mod("transport")
    sync_engine = _load_remote_mod("sync_engine")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    ws, member = _create_workspace(tmp_path, cfg, ws_id="wb-e2e001", slug="e2e-ws")

    # machine-add / list / show
    rc, out, _ = _run_dispatcher(
        [
            "--config-root", str(cfg), "--json",
            "machine-add", "dev-lin",
            "--alias", "lin-ssh",
            "--os", "linux",
            "--mirror-root", "/srv/mirrors",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["machine_id"] == "dev-lin"

    # repo-mark / repo-bind / repo-list / repo-show
    rc, out, _ = _run_dispatcher(
        [
            "--config-root", str(cfg), "--json",
            "repo-mark",
            "--workspace-root", str(ws),
            "--repo", "service-api",
            "--mode", "preferred",
            "--env", "linux",
            "--os", "linux",
            "--purpose", "Linux tests",
            "--default",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["default_environment"] == "linux"

    rc, out, _ = _run_dispatcher(
        [
            "--config-root", str(cfg), "--json",
            "repo-bind",
            "--workspace-root", str(ws),
            "--repo", "service-api",
            "--env", "linux",
            "--machine", "dev-lin",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["machine_id"] == "dev-lin"

    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "repo-list", "--workspace-root", str(ws)],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["repositories"][0]["marked"] is True

    # doctor offline
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "doctor", "--workspace-root", str(ws)],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["status"] in ("ok", "warn")

    # guide works cleanly (even before Phase 2 registers surface 'remote' in script_guide.py)
    rc, out, _ = _run_dispatcher(["guide"], capsys=capsys, monkeypatch=monkeypatch)
    assert rc == 0 and "remote" in out.lower()

    # ACL blocks wrapped dangerous command before sync/SSH with exit code 2
    monkeypatch.setattr(sync_engine, "sync_repository", lambda *a, **kw: pytest.fail("sync must not run on ACL block"))
    monkeypatch.setattr(transport, "run_remote_command", lambda *a, **kw: pytest.fail("SSH must not run on ACL block"))
    rc, _, err = _run_dispatcher(
        ["--config-root", str(cfg), "exec", "--workspace-root", str(ws), "--repo", "service-api", "--", "sh", "-c", "rm -rf /"],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=member,
    )
    assert rc == 2 and json.loads(err)["error"]["code"] == "ACL_DANGEROUS_DELETE"

    # Explicit --machine fallback works in standalone non-WorkBundle Git checkout
    standalone = tmp_path / "standalone-repo"
    standalone.mkdir()
    (standalone / "hello.py").write_text("print('standalone')\n", encoding="utf-8")
    monkeypatch.setattr(
        transport,
        "run_remote_command",
        lambda machine, remote_cwd, command, **kw: transport.RemoteCommandResult(
            returncode=0,
            stdout="standalone-ok\n",
            stderr="",
            args=("ssh", machine.ssh_alias),
            ssh_alias=machine.ssh_alias,
            remote_cwd=remote_cwd,
        ),
    )
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "exec", "--machine", "dev-lin", "--no-sync", "--", "pytest", "-q"],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=standalone,
    )
    assert rc == 0
    payload = json.loads(out)
    assert payload["machine_id"] == "dev-lin"
    assert payload["stdout"] == "standalone-ok\n"


def test_cli_full_commands_zero_write_status_and_no_pycache_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    transport = _load_remote_mod("transport")
    sync_engine = _load_remote_mod("sync_engine")
    lifecycle = _load_remote_mod("lifecycle")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    ws, member = _create_workspace(tmp_path, cfg, ws_id="wb-fullcli01", slug="full-ws")

    # machine-add + repo-mark via --payload-file
    _run_dispatcher(
        ["--config-root", str(cfg), "machine-add", "m1", "--alias", "m1-ssh", "--os", "linux", "--mirror-root", "/srv/m"],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    payload_file = tmp_path / "marker.yaml"
    payload_file.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "mode": "required",
                "default_environment": "linux",
                "environments": {"linux": {"os_family": "linux", "arch": "amd64", "purpose": "CI parity"}},
            }
        ),
        encoding="utf-8",
    )
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "repo-mark", "--workspace-root", str(ws), "--repo", "service-api", "--payload-file", str(payload_file)],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["mode"] == "required"

    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "repo-bind", "--workspace-root", str(ws), "--repo", "service-api", "--machine", "m1"],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["environment"] == "linux"

    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "repo-show", "--workspace-root", str(ws), "--repo", "service-api"],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0 and json.loads(out)["machine"]["machine_id"] == "m1"

    # Dangerous external script via run-script MUST be blocked BEFORE sync OR SSH!
    bad_ext = tmp_path / "danger.sh"
    bad_ext.write_text("#!/bin/sh\nrm -rf /etc\n", encoding="utf-8")
    monkeypatch.setattr(sync_engine, "sync_repository", lambda *a, **kw: pytest.fail("sync must not run on ACL block"))
    monkeypatch.setattr(transport, "run_remote_command", lambda *a, **kw: pytest.fail("SSH must not run on ACL block"))
    rc, _, err = _run_dispatcher(
        ["--config-root", str(cfg), "run-script", "--workspace-root", str(ws), "--repo", "service-api", str(bad_ext)],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=member,
    )
    assert rc == 2 and json.loads(err)["error"]["code"] == "ACL_DANGEROUS_DELETE"

    # Safe external script stages and runs via run-script
    good_ext = tmp_path / "safe.sh"
    good_ext.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setattr(
        transport,
        "run_remote_command",
        lambda machine, remote_cwd, command, **kw: transport.RemoteCommandResult(
            returncode=0,
            stdout="staged-ok\n",
            stderr="",
            args=("ssh", machine.ssh_alias),
            ssh_alias=machine.ssh_alias,
            remote_cwd=remote_cwd,
        ),
    )
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "run-script", "--no-sync", "--workspace-root", str(ws), "--repo", "service-api", str(good_ext)],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=member,
    )
    assert rc == 0
    rs_payload = json.loads(out)
    assert rs_payload["script_mode"] == "staged" and rs_payload["temp_id"].startswith("tmp-")

    # status --json must perform ZERO file writes or creations when ssh-remote already exists!
    before_files = {p: p.stat().st_mtime_ns for p in sorted(cfg.rglob("*"))}
    rc, out, _ = _run_dispatcher(
        ["status", "--config-root", str(cfg), "--scope", "workspace", "--workspace-id", "wb-fullcli01", "--json"],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    assert rc == 0
    after_files = {p: p.stat().st_mtime_ns for p in sorted(cfg.rglob("*"))}
    assert before_files == after_files

    # guide category, command, and json output
    rc, out, _ = _run_dispatcher(["guide", "lifecycle", "--format", "json"], capsys=capsys, monkeypatch=monkeypatch)
    assert rc == 0
    guide_commands = [
        entry["command"] if isinstance(entry, dict) else entry
        for entry in json.loads(out)["commands"]
    ]
    assert "finalize" in guide_commands
    rc, out, _ = _run_dispatcher(["guide", "finalize"], capsys=capsys, monkeypatch=monkeypatch)
    assert rc == 0 and "finalize" in out

    # Detach workspace local cleanup removes bindings offline without SSH
    detach_res = lifecycle.cleanup_workspace_local_state("wb-fullcli01", keep_bindings=False, config_root=cfg)
    assert detach_res["removed_bindings"] is True
    assert "wb-fullcli01" not in registry.load_bindings_doc(cfg)["workspaces"]

    # Subprocess execution of scripts/remote.py without PYTHONDONTWRITEBYTECODE creates zero __pycache__
    env_clean = {**os.environ, "WB_CONFIG_ROOT": str(tmp_path / "sub-cfg"), "WORK_BUNDLE_INVOCATION_LOG": "0"}
    env_clean.pop("PYTHONDONTWRITEBYTECODE", None)
    proc = subprocess.run(
        [sys.executable, str(REMOTE_WRAPPER), "--help"],
        capture_output=True,
        text=True,
        env=env_clean,
        check=False,
    )
    assert proc.returncode == 0
    assert "machine-add" in proc.stdout
    assert list(REMOTE_SCRIPTS_DIR.rglob("__pycache__")) == []


def test_clean_mirror_no_deadlock_with_control_master_online_and_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: clean_mirror must execute SSH outside mutate_ledger lock so ControlMaster recording never deadlocks."""
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    lifecycle = _load_remote_mod("lifecycle")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    registry.register_machine(
        models.MachineSpec(
            machine_id="lin-box",
            ssh_alias="ubuntu-dev",
            os_family="linux",
            arch="amd64",
            default_shell="bash",
            default_mirror_root="/home/dev/mirrors",
        ),
        config_root=cfg,
    )

    sync_state_dir = cfg / "ssh-remote" / "sync-state"
    sync_state_dir.mkdir(parents=True)
    (sync_state_dir / "mir-online.json").write_text("{}\n", encoding="utf-8")
    (sync_state_dir / "mir-offline.json").write_text("{}\n", encoding="utf-8")
    now = models.utc_now_rfc3339()

    def seed(ledger: dict[str, Any]) -> None:
        for mid, sf in (("mir-online", "mir-online.json"), ("mir-offline", "mir-offline.json")):
            ledger["mirrors"][mid] = {
                "mirror_id": mid,
                "workspace_id": "wb-cmws01",
                "repository_id": "service-api",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "lin-box",
                "mirror_slug": f"service-api/{mid}",
                "remote_mirror_root": f"/home/dev/mirrors/cm-ws/{mid}",
                "local_checkout_root": str(tmp_path / mid),
                "sync_state_file": sf,
                "is_execution_mirror": False,
                "transport_used": "tar",
                "candidate_digest": "d" * 64,
                "file_count": 2,
                "total_bytes": 50,
                "state": "active",
                "created_at": now,
                "last_synced_at": now,
                "updated_at": now,
            }

    registry.mutate_ledger(seed, config_root=cfg)

    # Online clean_mirror with default ControlMaster enabled (exercises record_control_master_connection -> mutate_ledger)
    res_on = lifecycle.clean_mirror(
        mirror_id="mir-online",
        config_root=cfg,
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )
    assert res_on["status"] == "ok"
    assert res_on["cleaned_mirrors"] == ["mir-online"]
    assert not (sync_state_dir / "mir-online.json").exists()
    ledger_on = registry.load_ledger(config_root=cfg)
    assert ledger_on["mirrors"]["mir-online"]["state"] == "cleaned"
    assert len(ledger_on["connections"]) == 1

    # Offline clean_mirror records pending-cleanup tombstone cleanly without deadlock
    res_off = lifecycle.clean_mirror(
        mirror_id="mir-offline",
        config_root=cfg,
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 255, stdout="", stderr="Connection timed out"),
    )
    assert res_off["status"] == "partial_offline"
    assert len(res_off["pending_cleanups_recorded"]) == 1
    assert not (sync_state_dir / "mir-offline.json").exists()
    ledger_off = registry.load_ledger(config_root=cfg)
    assert ledger_off["mirrors"]["mir-offline"]["state"] == "pending-cleanup"


def test_container_root_and_execution_id_cwd_defaulting_and_explicit_cwd_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: exec/run-script/job-start from workspace_root or outside worktree default cwd to checkout_root, while explicit outside --cwd still fails closed."""
    transport = _load_remote_mod("transport")
    sync_engine = _load_remote_mod("sync_engine")

    monkeypatch.setattr(sys, "platform", "linux")
    cfg = tmp_path / "cfg"
    ws, member = _create_workspace(tmp_path, cfg, ws_id="wb-cwdws01", slug="cwd-ws")
    (member / "scripts").mkdir()
    repo_script = member / "scripts" / "hello.py"
    repo_script.write_text("print('repo-script-ok')\n", encoding="utf-8")

    # Isolated execution worktree
    worktree = cfg / "worktrees" / "wb-cwdws01" / "exec-77" / "service-api"
    (worktree / "scripts").mkdir(parents=True)
    (worktree / "scripts" / "hello.py").write_text("print('wt-script-ok')\n", encoding="utf-8")

    _run_dispatcher(
        ["--config-root", str(cfg), "machine-add", "m1", "--alias", "m1-ssh", "--os", "linux", "--mirror-root", "/srv/m"],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    _run_dispatcher(
        [
            "--config-root", str(cfg), "repo-mark", "--workspace-root", str(ws),
            "--repo", "service-api", "--mode", "preferred", "--env", "linux", "--os", "linux", "--default",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    _run_dispatcher(
        [
            "--config-root", str(cfg), "repo-bind", "--workspace-root", str(ws),
            "--repo", "service-api", "--env", "linux", "--machine", "m1",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
    )
    capsys.readouterr()

    seen_calls: list[tuple[str | None, str]] = []

    def fake_remote(machine, remote_cwd, command, **kw):
        seen_calls.append((remote_cwd, command))
        if "JOB_PID=" in command:
            return transport.RemoteCommandResult(
                returncode=0,
                stdout="JOB_PID=5150\nJOB_START=Tue Dec 2 08:00:00 2026\nJOB_DIR=/home/dev/.local/state/work-bundle-remote/jobs/j\nJOB_LOG=/home/dev/.local/state/work-bundle-remote/jobs/j/output.log\nJOB_EXIT=/home/dev/.local/state/work-bundle-remote/jobs/j/exit_code\n",
                stderr="",
                args=("ssh", machine.ssh_alias),
                ssh_alias=machine.ssh_alias,
                remote_cwd=remote_cwd,
            )
        return transport.RemoteCommandResult(
            returncode=0,
            stdout="ok\n",
            stderr="",
            args=("ssh", machine.ssh_alias),
            ssh_alias=machine.ssh_alias,
            remote_cwd=remote_cwd,
        )

    monkeypatch.setattr(transport, "run_remote_command", fake_remote)
    monkeypatch.setattr(
        sync_engine,
        "sync_repository",
        lambda target, **kw: {"candidate_digest": "e" * 64, "transport_used": "tar", "uploaded_count": 0, "deleted_count": 0, "unchanged_count": 1, "excluded_count": 0, "file_count": 1, "total_bytes": 10},
    )

    # 1. exec from nonsource v4 workspace_root with --repo and NO --cwd -> maps to remote_mirror_root!
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "exec", "--repo", "service-api", "--no-sync", "--", "echo", "hi"],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=ws,
    )
    assert rc == 0
    assert json.loads(out)["remote_pwd"] == "/srv/m/cwd-ws/service-api/linux"

    # 2. exec --local from workspace_root with --repo and NO --cwd -> runs inside member checkout root!
    rc, out, _ = _run_dispatcher(
        [
            "--config-root", str(cfg), "--json", "exec", "--local", "--repo", "service-api", "--",
            sys.executable, "-c", "import os; print(os.path.realpath(os.getcwd()))",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=ws,
    )
    assert rc == 0
    assert Path(json.loads(out)["stdout"].strip()).resolve() == member

    # 3. run-script from workspace_root with repo-relative path 'scripts/hello.py' and NO --cwd -> synced mode!
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "run-script", "--repo", "service-api", "--no-sync", "scripts/hello.py"],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=ws,
    )
    assert rc == 0
    rs_data = json.loads(out)
    assert rs_data["script_mode"] == "synced"
    assert rs_data["remote_pwd"] == "/srv/m/cwd-ws/service-api/linux"
    assert "/srv/m/cwd-ws/service-api/linux/scripts/hello.py" in seen_calls[-1][1]

    # 4. job-start from workspace_root with --repo and NO --cwd -> succeeds at mirror root!
    rc, out, _ = _run_dispatcher(
        ["--config-root", str(cfg), "--json", "job-start", "--repo", "service-api", "--no-sync", "--", "sleep", "1"],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=ws,
    )
    assert rc == 0 and json.loads(out)["pid"] == 5150

    # 5. exec with --execution-id from OUTSIDE the worktree (at workspace_root) and NO --cwd -> isolated exec mirror!
    rc, out, _ = _run_dispatcher(
        [
            "--config-root", str(cfg), "--json", "exec",
            "--repo", "service-api", "--execution-id", "exec-77", "--no-sync", "--", "echo", "wt",
        ],
        capsys=capsys,
        monkeypatch=monkeypatch,
        cwd=ws,
    )
    assert rc == 0
    assert json.loads(out)["remote_pwd"] == "/srv/m/cwd-ws/service-api/linux__exec__exec-77"

    # 6. Explicit --cwd outside checkout MUST still fail closed with CWD_OUTSIDE_CHECKOUT!
    for bad_argv in (
        ["--config-root", str(cfg), "exec", "--workspace-root", str(ws), "--repo", "service-api", "--cwd", str(ws), "--no-sync", "--", "echo", "hi"],
        ["--config-root", str(cfg), "run-script", "--workspace-root", str(ws), "--repo", "service-api", "--cwd", str(ws), "--no-sync", str(repo_script)],
        ["--config-root", str(cfg), "job-start", "--workspace-root", str(ws), "--repo", "service-api", "--cwd", str(ws), "--no-sync", "--", "sleep", "1"],
    ):
        rc, _, err = _run_dispatcher(bad_argv, capsys=capsys, monkeypatch=monkeypatch, cwd=ws)
        assert rc == 1
        assert json.loads(err)["error"]["code"] == "CWD_OUTSIDE_CHECKOUT"
