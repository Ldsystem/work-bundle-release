"""End-to-end core integration regressions for SSH remote execution wiring (Task 3)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import jsonschema
import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
WB_SCRIPTS_DIR = SCRIPTS_DIR / "work-bundle"
ORCH_SCRIPTS_DIR = SCRIPTS_DIR / "orchestration"
REMOTE_SCRIPTS_DIR = SCRIPTS_DIR / "remote"


def _load_module(name: str, path: Path, extra_paths: tuple[Path, ...] = ()):
    added: list[str] = []
    for p in extra_paths:
        s = str(p)
        if s not in sys.path:
            sys.path.insert(0, s)
            added.append(s)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        for s in added:
            if s in sys.path:
                sys.path.remove(s)


def _git(path: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_git_repo(path: Path, *, branch: str = "main", remote: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", branch)
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("fixture\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-qm", "initial")
    if remote:
        _git(path, "remote", "add", "origin", remote)
    return path


def _make_config_root(tmp_path: Path, name: str = "config") -> Path:
    cfg = tmp_path / name
    (cfg / "registry").mkdir(parents=True, exist_ok=True)
    (cfg / "bootstrap.yaml").write_text(
        "\n".join(
            [
                "bootstrap_version: v1",
                "authority: canonical",
                f"work_bundle_root: {REPO_ROOT}",
                'project_registry: "$work_bundle_config_root/registry/projects.yaml"',
                'skill_registry: "$work_bundle_config_root/registry/skill-registry.yaml"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (cfg / "registry" / "projects.yaml").write_text(
        "registry_schema_version: 1\nprojects: []\ndevice_bindings: {}\n",
        encoding="utf-8",
    )
    return cfg


def _run_script(
    script_name: str,
    argv: list[str],
    *,
    config_root: Path,
    home_dir: Path | None = None,
    cwd: Path | None = None,
    set_wb_config_root: bool = True,
) -> subprocess.CompletedProcess[str]:
    home = home_dir or config_root.parent
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["WB_WORK_BUNDLE_ROOT"] = str(REPO_ROOT)
    env["WORK_BUNDLE_INVOCATION_LOG"] = "0"
    if set_wb_config_root:
        env["WB_CONFIG_ROOT"] = str(config_root)
    else:
        env.pop("WB_CONFIG_ROOT", None)
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), *argv],
        cwd=cwd or REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _make_v4_workspace(
    tmp_path: Path,
    *,
    workspace_id: str = "wb-remoteint01",
    slug: str = "remoteint",
    repos: list[dict[str, object]],
    config_root: Path | None = None,
) -> tuple[Path, Path, dict[str, Path]]:
    cfg = config_root or _make_config_root(tmp_path)
    ws = tmp_path / "workspace"
    (ws / ".work-bundle").mkdir(parents=True, exist_ok=True)
    template = (REPO_ROOT / "references/assets/template/AGENTS.md").read_text(encoding="utf-8")
    (ws / "AGENTS.md").write_text(template, encoding="utf-8")

    import hashlib

    checksum = hashlib.sha256(
        (template.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n").encode("utf-8")
    ).hexdigest()

    repo_paths: dict[str, Path] = {}
    source_repos: list[dict[str, object]] = []
    local_bindings: dict[str, dict[str, object]] = {}

    for spec in repos:
        rid = str(spec["id"])
        branch = str(spec.get("default_branch", "main"))
        remote_url = str(spec.get("remote", f"https://example.invalid/{rid}.git"))
        member_dir = _init_git_repo(ws / rid, branch=branch, remote=remote_url)
        repo_paths[rid] = member_dir
        entry: dict[str, object] = {
            "id": rid,
            "role": "source",
            "remote": {"canonical": remote_url, "aliases": []},
            "default_branch": branch,
            "workspace_binding": {"type": "member", "name": rid},
            "materialization": {"required": True},
            "operation_policy": "inherit",
        }
        if "remote_execution" in spec:
            entry["remote_execution"] = spec["remote_execution"]
        if "branch_policy" in spec:
            entry["branch_policy"] = spec["branch_policy"]
        source_repos.append(entry)

        local_bindings[rid] = {
            "project_root": str(member_dir.resolve()),
            "checkout_kind": "managed-worktree",
            "observed_branch": branch,
            "observed_head": _git(member_dir, "rev-parse", "HEAD"),
            "observed_at": "2026-12-02T00:00:00Z",
            "git_common_dir": _git(member_dir, "rev-parse", "--path-format=absolute", "--git-common-dir"),
        }

    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": workspace_id, "slug": slug, "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": ""},
            "sync_policy": {"mode": "manual"},
        },
        "agents_sync": {
            "managed_section": "workspace-agents",
            "template_path": "references/assets/template/AGENTS.md",
            "template_checksum_sha256": checksum,
            "status": "current",
            "last_synced_at": "2026-12-02T00:00:00Z",
        },
        "source_repositories": source_repos,
    }
    (ws / ".work-bundle/project.yaml").write_text(
        yaml.safe_dump(metadata, sort_keys=True),
        encoding="utf-8",
    )

    registry_path = cfg / "registry/projects.yaml"
    registry_doc = {
        "registry_schema_version": 1,
        "projects": [
            {
                "slug": slug,
                "name": slug,
                "workspace_root": str(ws.resolve()),
                "work_bundle_root": str((ws / ".work-bundle").resolve()),
                "knowledge_root": str((ws / ".work-bundle/knowledge").resolve()),
                "aliases": [],
                "status": "active",
            }
        ],
        "device_bindings": {
            workspace_id: {
                "slug": slug,
                "workspace_root": str(ws.resolve()),
                "control_plane_path": str((ws / ".work-bundle").resolve()),
                "control_plane_remote": "",
                "observed_control_plane_head": "",
                "repositories": local_bindings,
            }
        },
    }
    registry_path.write_text(yaml.safe_dump(registry_doc, sort_keys=True), encoding="utf-8")
    return cfg, ws, repo_paths


def _register_and_bind(
    cfg: Path,
    ws: Path,
    *,
    machine_id: str,
    os_family: str,
    ssh_alias: str,
    mirror_root: str,
    repo_id: str | None = None,
    env_name: str | None = None,
) -> None:
    add = _run_script(
        "remote.py",
        [
            "machine-add",
            machine_id,
            "--alias",
            ssh_alias,
            "--os",
            os_family,
            "--mirror-root",
            mirror_root,
            "--json",
        ],
        config_root=cfg,
    )
    assert add.returncode == 0, add.stdout + add.stderr
    if repo_id and env_name:
        bind = _run_script(
            "remote.py",
            [
                "repo-bind",
                "--workspace-root",
                str(ws),
                "--repo",
                repo_id,
                "--env",
                env_name,
                "--machine",
                machine_id,
                "--json",
            ],
            config_root=cfg,
        )
        assert bind.returncode == 0, bind.stdout + bind.stderr


# ---------------------------------------------------------------------------
# 1. Infrastructure validation, redaction, and $WB_CONFIG_ROOT alignment
# ---------------------------------------------------------------------------


def test_infrastructure_validates_and_redacts_remote_execution_and_honors_config_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    infra = _load_module("wb_infra_remote_int", WB_SCRIPTS_DIR / "infrastructure.py", (SCRIPTS_DIR,))
    catalog = infra.load_schema_catalog(toolkit_root=REPO_ROOT)
    assert "repository-remote-execution" in catalog["families"]

    # $WB_CONFIG_ROOT precedence over HOME
    home_dir = tmp_path / "home"
    env_cfg = tmp_path / "env-config"
    explicit_cfg = tmp_path / "explicit-config"
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.setenv("WB_CONFIG_ROOT", str(env_cfg))
    assert infra.resolve_config_root() == env_cfg.resolve()
    assert infra.resolve_config_root(explicit_cfg) == explicit_cfg.resolve()
    monkeypatch.setenv("WB_CONFIG_ROOT", "   ")
    assert infra.resolve_config_root() == (home_dir / ".work-bundle").resolve()

    # Valid marker passes
    valid_marker = {
        "schema_version": 1,
        "mode": "required",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {"os_family": "linux", "arch": "amd64", "purpose": "Linux CI builds"},
        },
    }
    assert infra.validate_infrastructure_document(
        valid_marker, family="repository-remote-execution", toolkit_root=REPO_ROOT
    ) == valid_marker

    # Invalid extra key with secret canary is REDACTED (canary never appears in exception!)
    canary = "secret-host-198.51.100.42.internal"
    bad_extra = {**valid_marker, "hostname": canary}
    with pytest.raises(infra.InfrastructureError) as exc_info:
        infra.validate_infrastructure_document(
            bad_extra, family="repository-remote-execution", toolkit_root=REPO_ROOT
        )
    assert exc_info.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert exc_info.value.details["family"] == "repository-remote-execution"
    assert canary not in str(exc_info.value)
    assert canary not in json.dumps(exc_info.value.details)

    # default_environment referencing undeclared key fails with redacted error
    bad_default = {**valid_marker, "default_environment": "win-x64"}
    with pytest.raises(infra.InfrastructureError) as exc_default:
        infra.validate_infrastructure_document(
            bad_default, family="repository-remote-execution", toolkit_root=REPO_ROOT
        )
    assert exc_default.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert exc_default.value.details["family"] == "repository-remote-execution"

    # IP address in purpose fails with redacted error
    bad_ip = {
        "schema_version": 1,
        "mode": "preferred",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {"os_family": "linux", "purpose": f"Connect to {canary}"},
        },
    }
    with pytest.raises(infra.InfrastructureError) as exc_ip:
        infra.validate_infrastructure_document(
            bad_ip, family="repository-remote-execution", toolkit_root=REPO_ROOT
        )
    assert exc_ip.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert canary not in str(exc_ip.value)


# ---------------------------------------------------------------------------
# 2. wb.py show-project / doctor-workspace / validate-project / detach-workspace
# ---------------------------------------------------------------------------


def test_wb_show_and_doctor_workspace_surface_remote_markers_and_readiness_exit_codes(
    tmp_path: Path,
) -> None:
    required_marker = {
        "schema_version": 1,
        "mode": "required",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {"os_family": "linux", "arch": "amd64", "purpose": "Linux tests"},
        },
    }
    preferred_marker = {
        "schema_version": 1,
        "mode": "preferred",
        "default_environment": "win-x64",
        "environments": {
            "win-x64": {"os_family": "windows", "arch": "x64", "purpose": "Windows build"},
        },
    }
    cfg, ws, _ = _make_v4_workspace(
        tmp_path,
        repos=[
            {"id": "repo-req", "remote_execution": required_marker},
            {"id": "repo-pref", "remote_execution": preferred_marker},
        ],
    )

    # 1. Required unbound -> exit 0, status="passed", execution_readiness.status="not-ready"
    for cmd_name, argv in (
        ("doctor-workspace", ["doctor-workspace", str(ws)]),
        ("show-project", ["show-project", "--workspace-root", str(ws)]),
        ("validate-project", ["validate-project", str(ws), "--dry-run"]),
    ):
        res = _run_script("wb.py", argv, config_root=cfg)
        assert res.returncode == 0, f"{cmd_name} failed: {res.stdout}\n{res.stderr}"
        payload = json.loads(res.stdout)
        assert payload["status"] == "passed"
        assert payload["portable"]["status"] == "passed"
        assert payload["execution_readiness"]["status"] == "not-ready"
        assert any(
            "repo-req" in item and "linux-amd64" in item
            for item in payload["execution_readiness"]["execution_readiness_failures"]
        )
        # Preferred unbound must NOT appear as an execution_readiness failure
        assert not any(
            "repo-pref" in item
            for item in payload["execution_readiness"]["execution_readiness_failures"]
        )
        assert "remote_execution" in payload
        repos_map = {r["repository_id"]: r for r in payload["remote_execution"]["repositories"]}
        assert repos_map["repo-req"]["mode"] == "required"
        assert repos_map["repo-req"]["environments"]["linux-amd64"]["bound"] is False
        assert repos_map["repo-pref"]["mode"] == "preferred"

    # 2. Bind required env -> execution_readiness becomes "passed", zero raw mirror paths exposed
    _register_and_bind(
        cfg,
        ws,
        machine_id="linux-box",
        os_family="linux",
        ssh_alias="linux-box-alias",
        mirror_root="/home/secretuser/mirrors",
        repo_id="repo-req",
        env_name="linux-amd64",
    )
    res_bound = _run_script("wb.py", ["doctor-workspace", str(ws)], config_root=cfg)
    assert res_bound.returncode == 0, res_bound.stdout + res_bound.stderr
    payload_bound = json.loads(res_bound.stdout)
    assert payload_bound["execution_readiness"]["status"] == "passed"
    assert payload_bound["execution_readiness"]["execution_readiness_failures"] == []
    repos_bound = {r["repository_id"]: r for r in payload_bound["remote_execution"]["repositories"]}
    assert repos_bound["repo-req"]["environments"]["linux-amd64"]["bound"] is True
    assert repos_bound["repo-req"]["environments"]["linux-amd64"]["machine_id"] == "linux-box"
    assert "/home/secretuser/mirrors" not in res_bound.stdout

    # 3. Structurally invalid remote_execution -> portable_failures + exit 1 + redacted canary
    project_path = ws / ".work-bundle/project.yaml"
    doc = yaml.safe_load(project_path.read_text(encoding="utf-8"))
    doc["source_repositories"][0]["remote_execution"]["hostname"] = "canary-secret-host.local"
    project_path.write_text(yaml.safe_dump(doc, sort_keys=True), encoding="utf-8")

    res_invalid = _run_script("wb.py", ["doctor-workspace", str(ws)], config_root=cfg)
    assert res_invalid.returncode == 1
    payload_invalid = json.loads(res_invalid.stdout)
    assert payload_invalid["portable"]["status"] == "issues-found"
    assert "WB_INFRASTRUCTURE_SCHEMA_INVALID" in payload_invalid["portable"]["failures"]
    assert "canary-secret-host.local" not in res_invalid.stdout


def test_wb_detach_workspace_cleans_remote_state_and_honors_keep_remote_bindings(
    tmp_path: Path,
) -> None:
    marker = {
        "schema_version": 1,
        "mode": "preferred",
        "default_environment": "linux-amd64",
        "environments": {"linux-amd64": {"os_family": "linux"}},
    }
    cfg, ws, _ = _make_v4_workspace(
        tmp_path,
        workspace_id="wb-detach01",
        repos=[{"id": "repo-a", "remote_execution": marker}],
    )
    _register_and_bind(
        cfg,
        ws,
        machine_id="linux-box",
        os_family="linux",
        ssh_alias="linux-box",
        mirror_root="/srv/mirrors",
        repo_id="repo-a",
        env_name="linux-amd64",
    )
    # Seed a sync-state file + mirror record in resource-ledger.json
    sync_state_dir = cfg / "ssh-remote" / "sync-state"
    sync_state_dir.mkdir(parents=True, exist_ok=True)
    sync_file = sync_state_dir / "repo-a.json"
    sync_file.write_text('{"digest": "abc"}\n', encoding="utf-8")
    ledger_path = cfg / "ssh-remote" / "resource-ledger.json"
    ledger_doc = {
        "schema_version": 1,
        "updated_at": "2026-12-02T00:00:00Z",
        "mirrors": {
            "mir-1": {
                "mirror_id": "mir-1",
                "workspace_id": "wb-detach01",
                "repository_id": "repo-a",
                "environment": "linux-amd64",
                "execution_id": None,
                "machine_id": "linux-box",
                "mirror_slug": "repo-a/linux-amd64",
                "remote_mirror_root": "/srv/mirrors/remoteint/repo-a/linux-amd64",
                "local_checkout_root": str(ws / "repo-a"),
                "is_execution_mirror": False,
                "sync_state_file": "repo-a.json",
                "transport_used": "tar",
                "candidate_digest": "a" * 64,
                "file_count": 3,
                "total_bytes": 120,
                "state": "active",
                "last_synced_at": "2026-12-02T00:00:00Z",
                "created_at": "2026-12-02T00:00:00Z",
                "updated_at": "2026-12-02T00:00:00Z",
            }
        },
        "temp_files": {},
        "jobs": {},
        "tunnels": {},
        "connections": {},
        "pending_cleanups": {},
    }
    ledger_path.write_text(json.dumps(ledger_doc), encoding="utf-8")

    # 1. With --keep-remote-bindings: bindings.yaml preserves wb-detach01
    res_keep = _run_script(
        "wb.py",
        ["detach-workspace", str(ws), "--apply", "--keep-remote-bindings"],
        config_root=cfg,
    )
    assert res_keep.returncode == 0, res_keep.stdout + res_keep.stderr
    out_keep = json.loads(res_keep.stdout)
    assert out_keep["keep_remote_bindings"] is True
    bindings_after_keep = yaml.safe_load((cfg / "ssh-remote/bindings.yaml").read_text(encoding="utf-8"))
    assert "wb-detach01" in bindings_after_keep["workspaces"]

    # 2. Without --keep-remote-bindings: removes wb-detach01 bindings AND sync-state
    res_clean = _run_script(
        "wb.py",
        ["detach-workspace", str(ws), "--apply"],
        config_root=cfg,
    )
    assert res_clean.returncode == 0, res_clean.stdout + res_clean.stderr
    out_clean = json.loads(res_clean.stdout)
    assert out_clean["remote_cleanup"]["removed_bindings"] is True
    bindings_after = yaml.safe_load((cfg / "ssh-remote/bindings.yaml").read_text(encoding="utf-8"))
    assert "wb-detach01" not in bindings_after["workspaces"]
    assert not sync_file.exists()


# ---------------------------------------------------------------------------
# 3. wb.py execution-workspace-cleanup-owned online & offline remote finalization
# ---------------------------------------------------------------------------


def test_execution_workspace_cleanup_owned_finalizes_remote_online_and_offline_tombstones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ew = _load_module("wb_ew_remote_int", WB_SCRIPTS_DIR / "execution_workspace.py", (WB_SCRIPTS_DIR, SCRIPTS_DIR))
    cfg = _make_config_root(tmp_path)
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    monkeypatch.setenv("HOME", str(tmp_path))

    # Register a machine so finalize_resources attempts SSH cleanup
    _register_and_bind(
        cfg,
        tmp_path,
        machine_id="linux-box",
        os_family="linux",
        ssh_alias="linux-box-offline",
        mirror_root="/srv/mirrors",
    )

    for mode in ("online", "offline"):
        sub = tmp_path / mode
        source = _init_git_repo(sub / "source")
        runtime = sub / "runtime"
        ws_id = f"wb-ew{mode}01"
        exec_id = f"exec-{mode}"
        repo_id = "repo-main"

        prepared = ew.prepare_worktree(
            source,
            workspace_id=ws_id,
            execution_id=exec_id,
            repository_id=repo_id,
            branch=f"work/{exec_id}",
            created_for="task-remote",
            runtime_root=runtime,
        )
        wt_path = Path(str(prepared["execution_workspace_state"]["path"]))
        assert wt_path.is_dir()

        # Record an execution mirror + staged temp file in the local resource ledger
        sync_dir = cfg / "ssh-remote" / "sync-state"
        sync_dir.mkdir(parents=True, exist_ok=True)
        sf_name = f"sync-{mode}.json"
        (sync_dir / sf_name).write_text("{}", encoding="utf-8")
        ledger_path = cfg / "ssh-remote" / "resource-ledger.json"
        ledger = {
            "schema_version": 1,
            "updated_at": "2026-12-02T00:00:00Z",
            "mirrors": {
                f"mir-{mode}": {
                    "mirror_id": f"mir-{mode}",
                    "workspace_id": ws_id,
                    "repository_id": repo_id,
                    "environment": "linux-amd64",
                    "execution_id": exec_id,
                    "machine_id": "linux-box",
                    "mirror_slug": f"{repo_id}/linux-amd64/exec/{exec_id}",
                    "remote_mirror_root": f"/srv/mirrors/ws/{repo_id}/linux-amd64__exec__{exec_id}",
                    "local_checkout_root": str(wt_path),
                    "is_execution_mirror": True,
                    "sync_state_file": sf_name,
                    "transport_used": "tar",
                    "candidate_digest": "b" * 64,
                    "file_count": 2,
                    "total_bytes": 64,
                    "state": "active",
                    "last_synced_at": "2026-12-02T00:00:00Z",
                    "created_at": "2026-12-02T00:00:00Z",
                    "updated_at": "2026-12-02T00:00:00Z",
                }
            },
            "temp_files": {
                f"tmp-{mode}": {
                    "temp_id": f"tmp-{mode}",
                    "workspace_id": ws_id,
                    "repository_id": repo_id,
                    "environment": "linux-amd64",
                    "execution_id": exec_id,
                    "machine_id": "linux-box",
                    "kind": "staged-script",
                    "state_rel_path": f"staged/{mode}.sh",
                    "remote_path": f"$HOME/.local/state/work-bundle-remote/staged/{mode}.sh",
                    "size_bytes": 42,
                    "state": "staged",
                    "created_at": "2026-12-02T00:00:00Z",
                    "updated_at": "2026-12-02T00:00:00Z",
                }
            },
            "jobs": {},
            "tunnels": {},
            "connections": {},
            "pending_cleanups": {},
        }
        ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

        ew.mark_terminal(
            runtime,
            ws_id,
            exec_id,
            repo_id,
            lifecycle_status="discarded",
            evidence="cleanup-test",
        )

        def _fake_runner(cmd, **_kwargs):
            if mode == "online":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 255, stdout="", stderr="Connection timed out")

        cleaned = ew.cleanup_owned(
            runtime,
            ws_id,
            exec_id,
            repo_id,
            remote_runner=_fake_runner,
        )
        # Local worktree cleanup MUST succeed in BOTH online and offline modes!
        assert cleaned["status"] == "cleaned"
        assert not wt_path.exists()
        assert not (sync_dir / sf_name).exists()

        rf = cleaned["remote_finalization"]
        updated_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        if mode == "online":
            assert rf["status"] == "ok"
            assert f"mir-{mode}" in rf["cleaned_mirrors"]
            assert f"tmp-{mode}" in rf["cleaned_temp_files"]
            assert updated_ledger["mirrors"][f"mir-{mode}"]["state"] == "cleaned"
            assert updated_ledger["temp_files"][f"tmp-{mode}"]["state"] == "cleaned"
            assert updated_ledger["pending_cleanups"] == {}
        else:
            assert rf["status"] == "partial_offline"
            assert len(rf["pending_cleanups_recorded"]) == 2
            assert updated_ledger["mirrors"][f"mir-{mode}"]["state"] == "pending-cleanup"
            assert updated_ledger["temp_files"][f"tmp-{mode}"]["state"] == "pending-cleanup"
            assert len(updated_ledger["pending_cleanups"]) == 2


# ---------------------------------------------------------------------------
# 4. orch.py repository_preflight preservation + split portable-vs-local brief
# ---------------------------------------------------------------------------


def _seed_orch_plan_fixture(
    workspace: Path,
    *,
    repo_id: str,
    external_targets: list[dict[str, object]],
    validation: list[dict[str, object]],
) -> tuple[Path, Path]:
    """Create a minimal canonical verified spec + draft plan/phase/task tree."""
    orch_root = workspace / ".work-bundle/orchestration"
    for rel in (
        "spec/active",
        "plan/active/plan-remote/phase-remote",
    ):
        (orch_root / rel).mkdir(parents=True, exist_ok=True)

    spec_path = orch_root / "spec/active/spec-remote.spec.yaml"
    spec_doc = {
        "artifact_type": "specification",
        "schema_version": 2,
        "id": "spec-remote",
        "title": "Remote validation fixture",
        "project": "remoteint",
        "component": repo_id,
        "status": "verified",
        "version": "1",
        "date_created": "2026-12-02",
        "last_updated": "2026-12-02",
        "initial_user_purpose": "Verify split remote brief compilation.",
        "purpose": "Verify split remote brief compilation.",
        "repository_ids": [repo_id],
        "truth_basis": {
            "purpose": "Verify split remote brief compilation.",
            "as_is_evidence": ["Direct fixture evidence."],
            "decision_authority": ["none-relevant"],
            "expected_delta": ["Split portable declaration from local binding preflight."],
            "conflict_status": "clear",
        },
        "obligations": [
            {"id": "REQ-1", "kind": "requirement", "text": "Verify split remote compilation."}
        ],
        "requirement_breakdown": ["Verify split remote compilation."],
        "business_flow": {
            "source_basis": {
                "kind": "authored",
                "availability": "available",
                "repository_ids": [repo_id],
                "summary": "Fixture",
            },
            "nodes": [
                {
                    "id": "bf-1",
                    "kind": "behavior",
                    "title": "Remote check",
                    "summary": "Remote check",
                    "repository_ids": [repo_id],
                    "obligation_ids": ["REQ-1"],
                }
            ],
            "relations": [],
            "observations": [],
            "gaps": [],
        },
        "implementation_flow": {
            "nodes": [
                {
                    "id": "if-1",
                    "kind": "component",
                    "title": "Remote impl",
                    "summary": "Remote impl",
                    "repository_ids": [repo_id],
                    "business_target_ids": ["bf-1"],
                    "obligation_ids": ["REQ-1"],
                }
            ],
            "relations": [],
        },
        "scope": {"read": [f"{repo_id}/"], "write": [f"{repo_id}/"], "forbidden": [], "non_goals": [], "effects": []},
        "context": {"decisions": [], "questions": [], "knowledge": []},
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
        "execution_workspace": {"isolation": "required", "profile": "default", "cleanup": "after_integration"},
        "source_knowledge": [],
        "related_handoffs": [],
        "tags": ["remote"],
    }
    spec_path.write_text(yaml.safe_dump(spec_doc, sort_keys=True), encoding="utf-8")

    plan_path = orch_root / "plan/active/plan-remote.plan.yaml"
    plan_doc = {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-remote",
        "goal": "Remote fixture plan",
        "purpose": "Verify split remote brief compilation.",
        "component": repo_id,
        "version": "1.0",
        "source_spec_id": "spec-remote",
        "status": "draft",
        "date_created": "2026-12-02",
        "last_updated": "2026-12-02",
        "authority": {"decision_authority": ["none-relevant"]},
        "strategy": {"summary": "Single-task fixture"},
        "dependency_graph": {"edges": []},
        "risks": [],
        "source_coverage": [
            {
                "source_id": "REQ-1",
                "obligation_kind": "requirement",
                "phase_ids": ["phase-remote"],
                "task_ids": ["task-remote"],
                "validation_ids": ["VAL-1"],
            }
        ],
        "validation_strategy": [{"id": "VAL-1", "kind": validation[0]["kind"]}],
        "phase_index": [{"id": "phase-remote", "order": 1}],
        "completion_criteria": ["Task compiles cleanly."],
        "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"result": "converged"},
        "execution_workspace": {"isolation": "required", "profile": "default", "cleanup": "after_integration"},
    }
    plan_path.write_text(yaml.safe_dump(plan_doc, sort_keys=True), encoding="utf-8")

    phase_path = orch_root / "plan/active/plan-remote/phase-remote.phase.yaml"
    phase_doc = {
        "artifact_type": "phase",
        "schema_version": 1,
        "id": "phase-remote",
        "plan_id": "plan-remote",
        "name": "Phase remote",
        "status": "planned",
        "order": 1,
        "date_created": "2026-12-02",
        "last_updated": "2026-12-02",
        "depends_on": [],
        "source_ids": ["REQ-1"],
        "barriers": [],
        "task_index": [{"id": "task-remote", "order": 1}],
        "validation": [{"id": "VAL-1", "kind": validation[0]["kind"]}],
        "completion_criteria": ["Task done."],
        "allocated_rules": [],
        "allocated_skills": [],
    }
    phase_path.write_text(yaml.safe_dump(phase_doc, sort_keys=True), encoding="utf-8")

    task_path = orch_root / "plan/active/plan-remote/phase-remote/task-remote.task.yaml"
    task_doc = {
        "artifact_type": "task",
        "schema_version": 4,
        "id": "task-remote",
        "plan_id": "plan-remote",
        "phase_id": "phase-remote",
        "name": "Remote fixture task",
        "status": "planned",
        "order": 1,
        "task_type": "implementation",
        "date_created": "2026-12-02",
        "last_updated": "2026-12-02",
        "repository_ids": [repo_id],
        "depends_on": [],
        "source_ids": ["REQ-1"],
        "source_node_ids": ["bf-1", "if-1"],
        "source_obligations": [{"source_id": "REQ-1", "semantic": "Verify split remote compilation."}],
        "truth_basis": {
            "purpose": "Verify split remote compilation.",
            "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"],
            "expected_delta": ["Split compilation"],
            "conflict_status": "clear",
        },
        "source_files": [f"{repo_id}/README.md"],
        "target_files": [f"{repo_id}/README.md"],
        "target_symbols": ["README"],
        "interfaces": {"consumes": [], "produces": ["REQ-1"], "external_targets": external_targets},
        "steps": ["Execute check."],
        "validation": validation,
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct oracle",
            "invariants": [
                {
                    "id": "INV-1",
                    "invariant": "Remote compilation invariant",
                    "boundary": "integration",
                    "oracle": "VAL-1",
                    "evidence_ids": ["VAL-1"],
                    "source_ids": ["REQ-1"],
                    "task_id": "task-remote",
                    "capability_reason": "Direct oracle",
                    "freshness": "current_task_batch",
                    "closure_result": "pending",
                }
            ],
        },
        "completion_criteria": ["Check passes."],
        "methodology": {"primary": "direct", "required_skills": []},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": False},
        "allocated_rules": [],
        "allocated_skills": [],
        "handoff_contract": "executor-result-v2",
    }
    task_path.write_text(yaml.safe_dump(task_doc, sort_keys=True), encoding="utf-8")
    return plan_path, task_path


def _process_val(repo_id: str) -> list[dict[str, object]]:
    return [
        {
            "id": "VAL-1",
            "kind": "process",
            "capability_reason": "Run unit test",
            "expected": "passed",
            "invariant_ids": ["INV-1"],
            "proves": ["REQ-1"],
            "process": {
                "repository_id": repo_id,
                "working_directory": ".",
                "argv": ["python3", "-c", "print('ok')"],
                "timeout_seconds": 30,
            },
        }
    ]


def _inspection_val() -> list[dict[str, object]]:
    return [
        {
            "id": "VAL-1",
            "kind": "inspection",
            "mechanism": "Inspect README.md contents",
            "capability_reason": "Prose inspection",
            "expected": "matches",
            "invariant_ids": ["INV-1"],
            "proves": ["REQ-1"],
        }
    ]


def test_orch_split_portable_declaration_vs_local_binding_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if str(ORCH_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(ORCH_SCRIPTS_DIR))
    import execution_context as ec

    required_marker = {
        "schema_version": 1,
        "mode": "required",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {"os_family": "linux", "arch": "amd64"},
            "win-x64": {"os_family": "windows", "arch": "x64"},
        },
    }
    preferred_marker = {
        "schema_version": 1,
        "mode": "preferred",
        "default_environment": "linux-amd64",
        "environments": {"linux-amd64": {"os_family": "linux"}},
    }
    cfg, ws, _ = _make_v4_workspace(
        tmp_path,
        workspace_id="wb-split01",
        repos=[
            {"id": "repo-req", "remote_execution": required_marker},
            {"id": "repo-pref", "remote_execution": preferred_marker},
            {"id": "repo-plain"},
        ],
    )
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    monkeypatch.setenv("HOME", str(tmp_path))

    # Case A: Valid explicit remote target on UNBOUND host -> static admission & compile_task_candidate MUST PASS!
    plan_path, task_path = _seed_orch_plan_fixture(
        ws,
        repo_id="repo-req",
        external_targets=[
            {
                "target_id": "remote.repo-req.linux-amd64",
                "permitted_actions": ["run"],
                "purpose": "Run Linux validation",
            }
        ],
        validation=_process_val("repo-req"),
    )
    admitted = ec.static_plan_task_admission(ws, plan_path)
    assert len(admitted) == 1
    assert "remote_execution" not in admitted[0]  # no local binding leakage in static brief

    # ...but build_task_brief MUST FAIL FAST on unbound explicit target!
    brief_args = argparse.Namespace(
        workspace_root=str(ws), task=str(task_path), handoff=None, base=None, head=None
    )
    with pytest.raises(SystemExit, match="WB_REMOTE_EXECUTION_BINDING_MISSING"):
        ec.build_task_brief(brief_args)

    # Case B: Undeclared environment or unmarked repo in external_targets -> FAILS in static admission (portable)!
    for bad_target in (
        "remote.repo-req.macos-arm64",
        "remote.repo-plain.linux-amd64",
        "remote.repo-missing.linux-amd64",
        "remote.malformed",
    ):
        plan_bad, task_bad = _seed_orch_plan_fixture(
            ws,
            repo_id="repo-req",
            external_targets=[
                {"target_id": bad_target, "permitted_actions": ["run"], "purpose": "Invalid target"}
            ],
            validation=_process_val("repo-req"),
        )
        with pytest.raises(SystemExit):
            ec.static_plan_task_admission(ws, plan_bad)

    # Case C: Implicit mode='required' + kind='process' with NO explicit external_targets ->
    # static admission passes on unbound host, build_task_brief fails fast on unbound default_environment!
    plan_imp, task_imp = _seed_orch_plan_fixture(
        ws, repo_id="repo-req", external_targets=[], validation=_process_val("repo-req")
    )
    assert len(ec.static_plan_task_admission(ws, plan_imp)) == 1
    with pytest.raises(SystemExit, match="WB_REMOTE_EXECUTION_BINDING_MISSING"):
        ec.build_task_brief(
            argparse.Namespace(workspace_root=str(ws), task=str(task_imp), handoff=None, base=None, head=None)
        )

    # Case D: Inspection-only task on mode='required' repo with unbound host -> build_task_brief PASSES!
    _plan_insp, task_insp = _seed_orch_plan_fixture(
        ws, repo_id="repo-req", external_targets=[], validation=_inspection_val()
    )
    built_insp = ec.build_task_brief(
        argparse.Namespace(workspace_root=str(ws), task=str(task_insp), handoff=None, base=None, head=None)
    )
    assert built_insp.is_file()

    # Case E: Local-only process task on mode='preferred' repo with unbound host -> build_task_brief PASSES!
    _plan_pref, task_pref = _seed_orch_plan_fixture(
        ws, repo_id="repo-pref", external_targets=[], validation=_process_val("repo-pref")
    )
    built_pref = ec.build_task_brief(
        argparse.Namespace(workspace_root=str(ws), task=str(task_pref), handoff=None, base=None, head=None)
    )
    pref_doc = yaml.safe_load(built_pref.read_text(encoding="utf-8"))
    assert pref_doc["task_brief"]["remote_execution"]["repositories"]["repo-pref"]["mode"] == "preferred"
    assert pref_doc["task_brief"]["remote_execution"]["repositories"]["repo-pref"]["environments"]["linux-amd64"]["bound"] is False

    # Case F: Bind ONLY win-x64 on repo-req (default linux-amd64 stays unbound), explicitly select remote.repo-req.win-x64 ->
    # build_task_brief PASSES and projects non-secret remote_execution context!
    _register_and_bind(
        cfg,
        ws,
        machine_id="win-box",
        os_family="windows",
        ssh_alias="win-secret-alias",
        mirror_root=r"C:\Users\secretuser\mirrors",
        repo_id="repo-req",
        env_name="win-x64",
    )
    _plan_win, task_win = _seed_orch_plan_fixture(
        ws,
        repo_id="repo-req",
        external_targets=[
            {"target_id": "remote.repo-req.win-x64", "permitted_actions": ["run"], "purpose": "Windows test"}
        ],
        validation=_process_val("repo-req"),
    )
    built_win = ec.build_task_brief(
        argparse.Namespace(workspace_root=str(ws), task=str(task_win), handoff=None, base=None, head=None)
    )
    brief_text = built_win.read_text(encoding="utf-8")
    brief_envelope = yaml.safe_load(brief_text)
    assert list(brief_envelope.keys()) == ["task_brief"]
    assert not any("metrics" in p.name for p in built_win.parent.iterdir())
    brief_v2_schema = json.loads(
        (REPO_ROOT / "references/assets/orchestration/contract/compiled-task-brief-v2.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.Draft202012Validator(brief_v2_schema).validate(brief_envelope)
    brief_doc = brief_envelope["task_brief"]
    assert brief_doc["schema_version"] == 2
    assert brief_doc["phase_id"] == "phase-remote"
    re_ctx = brief_doc["remote_execution"]
    assert len(re_ctx["selected_targets"]) == 1
    assert re_ctx["selected_targets"][0]["target_id"] == "remote.repo-req.win-x64"
    assert re_ctx["selected_targets"][0]["machine_id"] == "win-box"
    assert re_ctx["selected_targets"][0]["os_family"] == "windows"
    # Airtight non-secret projection: zero remote mirror root, zero ssh_alias, zero local paths
    assert r"C:\Users\secretuser" not in brief_text
    assert "win-secret-alias" not in brief_text
    # On-demand compiled_context_metrics delegates to stage_events without sidecar files.
    win_metrics = ec.compiled_context_metrics(built_win)
    assert set(win_metrics) == {
        "task_brief_bytes",
        "semantic_authority_bytes",
        "allocated_rule_bytes",
        "allocated_skill_bytes",
        "capability_projection_bytes",
        "evidence_projection_bytes",
        "omitted_by_reference_bytes",
        "expansion_reason",
    }
    assert win_metrics["capability_projection_bytes"] == 0
    assert win_metrics["task_brief_bytes"] == len(built_win.read_bytes())
    assert not any("metrics" in p.name for p in built_win.parent.iterdir())

    # Case G: Multi-platform selection (both linux-amd64 and win-x64 bound) -> projects both targets
    _register_and_bind(
        cfg,
        ws,
        machine_id="linux-box",
        os_family="linux",
        ssh_alias="linux-secret-alias",
        mirror_root="/home/secretuser/mirrors",
        repo_id="repo-req",
        env_name="linux-amd64",
    )
    _plan_multi, task_multi = _seed_orch_plan_fixture(
        ws,
        repo_id="repo-req",
        external_targets=[
            {"target_id": "remote.repo-req.linux-amd64", "permitted_actions": ["run"], "purpose": "Linux test"},
            {"target_id": "remote.repo-req.win-x64", "permitted_actions": ["run"], "purpose": "Windows test"},
        ],
        validation=_process_val("repo-req"),
    )
    built_multi = ec.build_task_brief(
        argparse.Namespace(workspace_root=str(ws), task=str(task_multi), handoff=None, base=None, head=None)
    )
    multi_text = built_multi.read_text(encoding="utf-8")
    multi_ctx = yaml.safe_load(multi_text)["task_brief"]["remote_execution"]
    assert [t["target_id"] for t in multi_ctx["selected_targets"]] == [
        "remote.repo-req.linux-amd64",
        "remote.repo-req.win-x64",
    ]
    assert "/home/secretuser/mirrors" not in multi_text
    assert "linux-secret-alias" not in multi_text


def test_script_guide_exposes_remote_4th_surface_and_infra_contract_binding(tmp_path: Path) -> None:
    cfg = _make_config_root(tmp_path)
    res_all = _run_script("wb.py", ["guide", "--all", "--format", "json"], config_root=cfg)
    assert res_all.returncode == 0, res_all.stdout + res_all.stderr
    data_all = json.loads(res_all.stdout)
    assert [s["surface"] for s in data_all["surfaces"]] == ["wb", "orch", "ks", "remote"]

    res_mark = _run_script("remote.py", ["guide", "repo-mark", "--format", "json"], config_root=cfg)
    assert res_mark.returncode == 0, res_mark.stdout + res_mark.stderr
    mark_ast = json.loads(res_mark.stdout)
    assert mark_ast["surface"] == "remote"
    assert mark_ast["command"] == "repo-mark"
    assert mark_ast["payload_contract"]["family"] == "repository-remote-execution"
    assert {"schema_version", "mode", "default_environment", "environments"} <= set(
        mark_ast["payload_contract"]["caller_fields"].keys()
    )
