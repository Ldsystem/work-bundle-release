"""Unit tests for WorkBundle remote contracts, models, registry, and transport."""

from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import jsonschema
import pytest
import yaml

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_SCRIPTS_DIR = REPO_ROOT / "scripts" / "remote"
INFRA_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "infrastructure" / "contract"
REMOTE_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "remote" / "contract"


def _load_remote_mod(name: str):
    canonical = f"wb_remote_{name}"
    if canonical in sys.modules:
        return sys.modules[canonical]
    path = REMOTE_SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(canonical, path)
    assert spec is not None and spec.loader is not None, f"Missing module {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[canonical] = module
    spec.loader.exec_module(module)
    return module


def _make_linux_machine(models: Any, machine_id: str = "linux-dev") -> Any:
    return models.MachineSpec(
        machine_id=machine_id,
        ssh_alias="dev-ubuntu",
        os_family="linux",
        arch="amd64",
        default_shell="bash",
        default_mirror_root="/home/dev/mirrors",
        description="Ubuntu build host",
    )


def _make_windows_machine(models: Any, machine_id: str = "win-dev") -> Any:
    return models.MachineSpec(
        machine_id=machine_id,
        ssh_alias="dev-win",
        os_family="windows",
        arch="amd64",
        default_shell="pwsh",
        default_mirror_root=r"C:\mirrors",
        description="Windows OpenSSH host",
    )


def _create_v4_workspace(
    tmp_path: Path,
    *,
    workspace_id: str = "wb-testworkspace01",
    slug: str = "demo-ws",
    repos: list[dict[str, Any]] | None = None,
    config_root: Path | None = None,
) -> tuple[Path, dict[str, Path]]:
    ws = tmp_path / slug
    (ws / ".work-bundle").mkdir(parents=True, exist_ok=True)
    repo_specs = repos or [
        {"id": "app-core", "name": "app-core"},
        {"id": "web-ui", "name": "web-ui"},
    ]
    source_repos: list[dict[str, Any]] = []
    repo_roots: dict[str, Path] = {}
    device_repos: dict[str, dict[str, Any]] = {}
    for spec in repo_specs:
        rid = spec["id"]
        member_name = spec.get("name", rid)
        r_root = ws / member_name
        r_root.mkdir(parents=True, exist_ok=True)
        repo_roots[rid] = r_root.resolve()
        entry: dict[str, Any] = {
            "id": rid,
            "role": "source",
            "default_branch": "main",
            "remote": {"canonical": f"ssh://git@example.com/org/{rid}", "aliases": []},
            "workspace_binding": {"type": "member", "name": member_name},
            "materialization": {"required": True},
            "operation_policy": "inherit",
        }
        if "remote_execution" in spec:
            entry["remote_execution"] = spec["remote_execution"]
        source_repos.append(entry)
        device_repos[rid] = {
            "project_root": str(r_root.resolve()),
            "checkout_kind": "manual",
            "observed_at": "2026-12-02T00:00:00Z",
        }

    project_doc = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": workspace_id, "slug": slug, "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.com/org/control-plane"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": source_repos,
    }
    (ws / ".work-bundle" / "project.yaml").write_text(yaml.safe_dump(project_doc, sort_keys=True), encoding="utf-8")

    if config_root is not None:
        config_root.mkdir(parents=True, exist_ok=True)
        (config_root / "registry").mkdir(parents=True, exist_ok=True)
        (config_root / "bootstrap.yaml").write_text(
            yaml.safe_dump(
                {
                    "bootstrap_version": "v1",
                    "authority": "canonical",
                    "work_bundle_root": str(REPO_ROOT),
                    "project_registry": "$work_bundle_config_root/registry/projects.yaml",
                    "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        (config_root / "registry" / "projects.yaml").write_text(
            yaml.safe_dump(
                {
                    "registry_schema_version": 1,
                    "projects": [{"slug": slug, "workspace_id": workspace_id}],
                    "device_bindings": {
                        workspace_id: {
                            "slug": slug,
                            "workspace_root": str(ws.resolve()),
                            "repositories": device_repos,
                        }
                    },
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )

    return ws.resolve(), repo_roots


def test_all_six_json_schemas_are_valid_draft_2020_12_and_closed() -> None:
    schema_paths = [
        INFRA_CONTRACT_DIR / "repository-remote-execution-v1.schema.json",
        REMOTE_CONTRACT_DIR / "acl-v1.schema.json",
        REMOTE_CONTRACT_DIR / "machines-v1.schema.json",
        REMOTE_CONTRACT_DIR / "bindings-v1.schema.json",
        REMOTE_CONTRACT_DIR / "resource-ledger-v1.schema.json",
        REMOTE_CONTRACT_DIR / "remote-status-v1.schema.json",
    ]
    for path in schema_paths:
        assert path.is_file(), f"Missing required schema: {path}"
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema.get("additionalProperties") is False

    assert (REMOTE_CONTRACT_DIR / "contracts.md").is_file()


def test_repository_remote_execution_schema_and_portable_guards() -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")

    valid_marker = {
        "schema_version": 1,
        "mode": "preferred",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {
                "os_family": "linux",
                "arch": "amd64",
                "purpose": "Linux container integration tests",
                "preferred_sync": "auto",
                "sync_excludes": ["*.log", "tmp-cache/"],
            },
            "win_x64": {
                "os_family": "windows",
                "arch": "amd64",
                "purpose": "Windows desktop tests",
                "preferred_sync": "tar",
            },
        },
    }
    validated = registry.validate_repository_remote_execution(valid_marker)
    assert validated["default_environment"] == "linux-amd64"

    # Bad schema cases
    bad_markers: list[dict[str, Any]] = [
        {**valid_marker, "mode": "optional"},
        {**valid_marker, "hostname": "dev.internal"},
        {**valid_marker, "environments": {}},
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "bad.dot",
            "environments": {"bad.dot": {"os_family": "linux"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "Upper",
            "environments": {"Upper": {"os_family": "linux"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "missing-env",
            "environments": {"linux": {"os_family": "linux"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "linux",
            "environments": {"linux": {"os_family": "linux", "ssh_alias": "my-box"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "linux",
            "environments": {"linux": {"os_family": "linux", "purpose": "connect 192.168.1.55"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "linux",
            "environments": {"linux": {"os_family": "linux", "purpose": "alice@build-host"}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "linux",
            "environments": {"linux": {"os_family": "linux", "sync_excludes": ["/etc/passwd"]}},
        },
        {
            "schema_version": 1,
            "mode": "required",
            "default_environment": "linux",
            "environments": {"linux": {"os_family": "linux", "sync_excludes": ["../escape"]}},
        },
    ]
    for bad in bad_markers:
        with pytest.raises(models.SshRemoteError) as exc_info:
            registry.validate_repository_remote_execution(bad)
        assert exc_info.value.code == "INVALID_REMOTE_EXECUTION_MARKER"


def test_remote_status_schema_rejects_unredacted_paths_and_commands() -> None:
    status_schema = json.loads((REMOTE_CONTRACT_DIR / "remote-status-v1.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(status_schema)

    base_valid = {
        "schema_version": 1,
        "scope": "workspace",
        "workspace_id": "wb-abc123",
        "state_present": True,
        "data_freshness": "last_recorded_local_state",
        "observed_at": "2026-12-02T08:00:00Z",
        "summary": {
            "machine_count": 1,
            "binding_count": 1,
            "active_mirror_count": 1,
            "execution_mirror_count": 0,
            "total_mirror_bytes": 1024,
            "total_mirror_files": 4,
            "active_temp_file_count": 1,
            "total_temp_bytes": 128,
            "running_job_count": 1,
            "total_job_count": 1,
            "total_job_log_bytes": 512,
            "active_tunnel_count": 1,
            "active_connection_count": 1,
            "pending_cleanup_count": 0,
        },
        "machines": [
            {
                "machine_id": "linux-dev",
                "ssh_alias": "dev-ubuntu",
                "os_family": "linux",
                "arch": "amd64",
                "default_shell": "bash",
                "description": "",
                "probed": True,
                "probed_at": "2026-12-02T07:59:00Z",
                "capabilities": {
                    "has_tar": True,
                    "has_rsync": True,
                    "has_git": True,
                    "has_python3": True,
                    "has_pwsh": None,
                    "has_powershell": None,
                },
                "active_job_count": 1,
                "active_tunnel_count": 1,
                "active_connection_count": 1,
                "pending_cleanup_count": 0,
            }
        ],
        "bindings": [
            {
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "machine_id": "linux-dev",
                "mirror_slug": "app-core/linux",
                "preferred_sync": "auto",
                "updated_at": "2026-12-02T07:59:00Z",
            }
        ],
        "repositories": [
            {
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environments": [
                    {
                        "environment": "linux",
                        "machine_id": "linux-dev",
                        "mirror_slug": "app-core/linux",
                        "preferred_sync": "auto",
                    }
                ],
                "mirror_slug": "app-core/linux",
                "file_count": 4,
                "total_bytes": 1024,
                "temp_bytes": 128,
                "log_bytes": 512,
                "last_synced_at": "2026-12-02T07:59:30Z",
                "candidate_digest": "a" * 64,
                "active_execution_mirrors": 0,
                "running_jobs": 1,
                "active_tunnels": 1,
                "pending_cleanup_count": 0,
            }
        ],
        "mirrors": [
            {
                "mirror_id": "mir-123",
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "linux-dev",
                "mirror_slug": "app-core/linux",
                "is_execution_mirror": False,
                "transport_used": "tar",
                "candidate_digest": "a" * 64,
                "file_count": 4,
                "total_bytes": 1024,
                "state": "active",
                "last_synced_at": "2026-12-02T07:59:30Z",
                "updated_at": "2026-12-02T07:59:30Z",
            }
        ],
        "temp_files": [
            {
                "temp_id": "tmp-123",
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "linux-dev",
                "kind": "staged-script",
                "state_rel_path": "staged/tmp-123.sh",
                "basename": "tmp-123.sh",
                "size_bytes": 128,
                "state": "staged",
                "created_at": "2026-12-02T07:59:40Z",
                "updated_at": "2026-12-02T07:59:40Z",
            }
        ],
        "jobs": [
            {
                "job_id": "job-123",
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "linux-dev",
                "os_family": "linux",
                "state": "running",
                "pid": 1234,
                "exit_code": None,
                "log_bytes": 512,
                "created_at": "2026-12-02T07:59:45Z",
                "updated_at": "2026-12-02T07:59:45Z",
                "checked_at": None,
                "stopped_at": None,
            }
        ],
        "tunnels": [
            {
                "tunnel_id": "tun-123",
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "linux-dev",
                "bind_address": "127.0.0.1",
                "local_port": 18080,
                "remote_host": "127.0.0.1",
                "remote_port": 8080,
                "local_pid": 4321,
                "state": "active",
                "opened_at": "2026-12-02T07:59:50Z",
                "updated_at": "2026-12-02T07:59:50Z",
                "closed_at": None,
            }
        ],
        "connections": [
            {
                "conn_id": "cm-0123456789abcdef",
                "workspace_id": "wb-abc123",
                "repository_id": "app-core",
                "environment": "linux",
                "execution_id": None,
                "machine_id": "linux-dev",
                "ssh_alias": "dev-ubuntu",
                "state": "active",
                "created_at": "2026-12-02T07:59:00Z",
                "last_used_at": "2026-12-02T07:59:55Z",
                "updated_at": "2026-12-02T07:59:55Z",
            }
        ],
        "pending_cleanups": [],
    }
    validator.validate(base_valid)

    # Extra secret/path fields must fail closed
    bad_machine = json.loads(json.dumps(base_valid))
    bad_machine["machines"][0]["default_mirror_root"] = "/home/alice/mirrors"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_machine)

    bad_conn = json.loads(json.dumps(base_valid))
    bad_conn["connections"][0]["control_path"] = "/Users/alice/.work-bundle/ssh-remote/control-sockets/%C"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_conn)

    bad_conn_id = json.loads(json.dumps(base_valid))
    bad_conn_id["connections"][0]["conn_id"] = "/tmp/raw-socket"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_conn_id)

    bad_job = json.loads(json.dumps(base_valid))
    bad_job["jobs"][0]["command"] = "curl -H 'Authorization: Bearer secret'"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_job)

    bad_temp = json.loads(json.dumps(base_valid))
    bad_temp["temp_files"][0]["state_rel_path"] = "/home/alice/.local/state/x.sh"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad_temp)


def test_models_unique_key_loader_and_platform_runtime_atomic_locked_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")

    # Config root resolution
    cfg = tmp_path / "wb-cfg"
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    assert models.resolve_config_root() == cfg.resolve()
    assert models.resolve_remote_state_dir() == cfg.resolve() / "ssh-remote"

    explicit = tmp_path / "explicit-cfg"
    assert models.resolve_remote_state_dir(explicit) == explicit.resolve() / "ssh-remote"

    # Duplicate key YAML rejected by _UniqueKeyLoader
    dup_yaml = tmp_path / "dup.yaml"
    dup_yaml.write_text("schema_version: 1\nschema_version: 2\n", encoding="utf-8")
    with pytest.raises(models.SshRemoteError) as exc_info:
        models.load_yaml_unique(dup_yaml)
    assert exc_info.value.code == "YAML_PARSE_ERROR"
    assert "duplicate" in exc_info.value.message.lower()

    # Atomic write uses platform_runtime lock and atomic_replace_bytes
    calls: list[str] = []
    orig_lock = models._platform_runtime.blocking_file_lock
    orig_replace = models._platform_runtime.atomic_replace_bytes

    def traced_lock(target, *, shared=False):
        calls.append(f"lock:{shared}")
        return orig_lock(target, shared=shared)

    def traced_replace(path, content, *, mode=None):
        calls.append("atomic_replace")
        return orig_replace(path, content, mode=mode)

    monkeypatch.setattr(models._platform_runtime, "blocking_file_lock", traced_lock)
    monkeypatch.setattr(models._platform_runtime, "atomic_replace_bytes", traced_replace)

    out_yaml = tmp_path / "state" / "sample.yaml"
    models.atomic_write_yaml(out_yaml, {"schema_version": 1, "items": ["a", "b"]})
    assert "lock:False" in calls
    assert "atomic_replace" in calls
    assert models.load_yaml_unique(out_yaml) == {"schema_version": 1, "items": ["a", "b"]}


def test_registry_crud_repo_markers_bindings_and_legacy_migration(tmp_path: Path) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")

    cfg = tmp_path / "cfg"
    ws, repo_roots = _create_v4_workspace(tmp_path, config_root=cfg)
    reg = registry.RemoteRegistry(config_root=cfg)

    # Machine CRUD
    reg.register_machine(_make_linux_machine(models, "ubuntu-box"))
    reg.register_machine(_make_windows_machine(models, "win-box"))
    assert [m.machine_id for m in reg.list_machines()] == ["ubuntu-box", "win-box"]

    with pytest.raises(models.SshRemoteError) as dup_exc:
        reg.register_machine(_make_linux_machine(models, "ubuntu-box"), overwrite=False)
    assert dup_exc.value.code == "MACHINE_EXISTS"

    # Mark repository in .work-bundle/project.yaml (preserving existing fields)
    marked = reg.mark_repository(
        ws,
        "app-core",
        mode="required",
        env="linux-amd64",
        os_family="linux",
        arch="amd64",
        purpose="Linux build & pytest",
        preferred_sync="auto",
        sync_excludes=["*.tmp"],
        set_default=True,
    )
    assert marked["mode"] == "required"
    assert marked["default_environment"] == "linux-amd64"

    # Add second environment to same repo
    marked2 = reg.mark_repository(
        ws,
        "app-core",
        mode="required",
        env="win-x64",
        os_family="windows",
        arch="amd64",
        purpose="Windows verification",
    )
    assert set(marked2["environments"].keys()) == {"linux-amd64", "win-x64"}
    assert marked2["default_environment"] == "linux-amd64"

    # Verify project.yaml has zero hostnames/aliases/paths and zero .work-bundle/.project.yaml.lock pollution
    project_text = (ws / ".work-bundle" / "project.yaml").read_text(encoding="utf-8")
    assert "dev-ubuntu" not in project_text
    assert "/home/dev/mirrors" not in project_text
    assert not (ws / ".work-bundle" / ".project.yaml.lock").exists()
    assert (ws / ".work-bundle" / "runtime" / "locks" / "project-metadata.lock").is_file()

    # OS mismatch prevented at bind time
    with pytest.raises(models.SshRemoteError) as os_exc:
        reg.bind_repository("wb-testworkspace01", "app-core", "win-x64", "ubuntu-box", workspace_root=ws)
    assert os_exc.value.code == "OS_MISMATCH"

    # Bind (workspace_id, repository_id, env) -> machine_id
    bound = reg.bind_repository(
        "wb-testworkspace01",
        "app-core",
        "linux-amd64",
        "ubuntu-box",
        workspace_root=ws,
        sync_excludes=["local-cache/"],
    )
    assert bound["workspace_id"] == "wb-testworkspace01"
    assert bound["repository_id"] == "app-core"
    assert bound["environment"] == "linux-amd64"
    assert bound["machine_id"] == "ubuntu-box"

    # Validate bindings.yaml strictly against bindings-v1.schema.json
    bindings_doc = models.load_yaml_unique(cfg / "ssh-remote" / "bindings.yaml")
    models.validate_against_schema(bindings_doc, "bindings-v1.schema.json")
    assert "wb-testworkspace01" in bindings_doc["workspaces"]

    # Resolve target uses canonical member project_root and merged excludes
    resolved = reg.resolve_target(workspace_root=ws, repository_id="app-core")
    assert resolved.workspace_id == "wb-testworkspace01"
    assert resolved.repository_id == "app-core"
    assert resolved.environment == "linux-amd64"
    assert resolved.machine is not None and resolved.machine.machine_id == "ubuntu-box"
    assert resolved.local_checkout_root == repo_roots["app-core"]
    assert resolved.sync_excludes == ("*.tmp", "local-cache/")

    # Explicit --machine override works for unbound win-x64 env
    direct = reg.resolve_target(workspace_root=ws, repository_id="app-core", environment="win-x64", machine_id="win-box")
    assert direct.machine is not None and direct.machine.machine_id == "win-box"
    assert direct.local_checkout_root == repo_roots["app-core"]

    # Unbind and unmark
    assert reg.unbind_repository("wb-testworkspace01", "app-core", "linux-amd64") is True
    unmarked = reg.unmark_repository(ws, "app-core", env="linux-amd64")
    assert unmarked is not None
    assert unmarked["default_environment"] == "win-x64"
    assert reg.unmark_repository(ws, "app-core") is None
    assert not (ws / ".work-bundle" / ".project.yaml.lock").exists()

    # Legacy workspace_root-keyed bindings.yaml migration
    legacy_bindings = {
        "schema_version": 1,
        "workspaces": {
            str(ws): {
                "workspace_root": str(ws),
                "default_target": "linux-build",
                "targets": {
                    "linux-build": {
                        "machine_id": "ubuntu-box",
                        "local_checkout_root": str(repo_roots["app-core"]),
                        "remote_mirror_root": "/home/dev/mirrors/app-core",
                        "preferred_sync": "auto",
                        "sync_excludes": ["*.log"],
                    }
                },
            },
            "/nonexistent/legacy/workspace": {
                "workspace_root": "/nonexistent/legacy/workspace",
                "targets": {
                    "orphan": {
                        "machine_id": "ubuntu-box",
                        "local_checkout_root": "/nonexistent/legacy/workspace",
                        "remote_mirror_root": "/home/dev/mirrors/orphan",
                    }
                },
            },
        },
    }
    models.atomic_write_yaml(cfg / "ssh-remote" / "bindings.yaml", legacy_bindings)

    dry = registry.migrate_legacy_bindings(config_root=cfg, dry_run=True)
    assert dry["legacy_detected"] is True
    assert len(dry["migrated"]) == 1
    assert len(dry["unresolved"]) == 1
    assert dry["written"] is False

    applied = registry.migrate_legacy_bindings(config_root=cfg, dry_run=False)
    assert applied["written"] is True
    assert applied["migrated"][0]["workspace_id"] == "wb-testworkspace01"
    assert applied["migrated"][0]["repository_id"] == "app-core"
    assert applied["migrated"][0]["environment"] == "linux-build"

    migrated_doc = models.load_yaml_unique(cfg / "ssh-remote" / "bindings.yaml")
    models.validate_against_schema(migrated_doc, "bindings-v1.schema.json")
    assert migrated_doc["workspaces"]["wb-testworkspace01"]["repositories"]["app-core"]["environments"]["linux-build"]["machine_id"] == "ubuntu-box"


def test_transport_control_master_sun_len_win32_and_check_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    transport = _load_remote_mod("transport")
    linux_m = _make_linux_machine(models)

    # Short config_root uses $WB_CONFIG_ROOT/ssh-remote/control-sockets/%C directly
    monkeypatch.setattr(sys, "platform", "darwin")
    short_cfg = Path("/tmp/wb1")
    cm_short, fallback_short = transport.control_master_path(config_root=short_cfg, ensure_dir=False)
    assert cm_short == str(short_cfg.resolve() / "ssh-remote" / "control-sockets" / "%C")
    assert fallback_short is False

    # Long config_root exceeding macOS 104-byte SUN_LEN falls back to bounded short path
    long_cfg = tmp_path / ("x" * 70) / "cfg"
    cm_long, fallback_long = transport.control_master_path(config_root=long_cfg, ensure_dir=False)
    assert cm_long is not None
    assert fallback_long is True
    # Expanded %C (40 chars) + OpenSSH mux temp suffix (17 chars) must stay under 104 bytes
    expanded_bytes = len(cm_long.replace("%C", "0" * 40).encode("utf-8")) + 17
    assert expanded_bytes < 104

    # Graceful win32 skip
    monkeypatch.setattr(sys, "platform", "win32")
    cm_win, fallback_win = transport.control_master_path(config_root=short_cfg, ensure_dir=False)
    assert cm_win is None and fallback_win is False
    win_args = transport.build_ssh_base_args(linux_m, control_master=True, config_root=short_cfg)
    assert "BatchMode=yes" in win_args
    assert "StrictHostKeyChecking=yes" in win_args
    assert "ForwardAgent=no" in win_args
    assert not any("ControlMaster" in a or "ControlPath" in a for a in win_args)

    # ssh -O check and ssh -O exit
    monkeypatch.setattr(sys, "platform", "darwin")
    seen: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    assert transport.check_control_master("dev-ubuntu", "/tmp/wb-cm-test/%C", runner=fake_runner) is True
    assert transport.close_control_master("dev-ubuntu", "/tmp/wb-cm-test/%C", runner=fake_runner) is True
    assert any("-O" in c and "check" in c for c in seen)
    assert any("-O" in c and "exit" in c for c in seen)


def test_transport_uniform_macos_keychain_default_enabled_and_ledger_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    transport = _load_remote_mod("transport")

    cfg = tmp_path / "cfg"
    key_file = tmp_path / "id_ed25519"
    key_file.write_text("dummy-key-placeholder", encoding="utf-8")
    linux_m = _make_linux_machine(models)

    monkeypatch.setattr(sys, "platform", "darwin")
    calls: list[list[str]] = []

    def runner_loads_keychain_then_exec(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["ssh", "-G"]:
            assert kwargs.get("stdin") is subprocess.DEVNULL
            return subprocess.CompletedProcess(cmd, 0, stdout=f"identityfile {key_file}\n", stderr="")
        if cmd == ["ssh-add", "-l"]:
            assert kwargs.get("stdin") is subprocess.DEVNULL
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="The agent has no identities.")
        if cmd == ["ssh-add", "--apple-load-keychain", str(key_file)]:
            assert kwargs.get("stdin") is subprocess.DEVNULL
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        assert "BatchMode=yes" in cmd
        assert "StrictHostKeyChecking=yes" in cmd
        assert "ForwardAgent=no" in cmd
        return subprocess.CompletedProcess(cmd, 7, stdout="hello\n", stderr="warn\n")

    # Notice check_keychain is NOT passed -> MUST default to True!
    res = transport.run_remote_command(
        linux_m,
        "/home/dev/mirrors/app",
        "pytest -q",
        config_root=cfg,
        attribution={"workspace_id": "wb-ws1", "repository_id": "app", "environment": "linux"},
        runner=runner_loads_keychain_then_exec,
    )
    assert res.returncode == 7
    assert ["ssh-add", "--apple-load-keychain", str(key_file)] in calls

    # ControlMaster connection recorded in resource-ledger.json with opaque conn_id
    ledger = registry.load_ledger(config_root=cfg)
    assert len(ledger["connections"]) == 1
    conn_id, conn = next(iter(ledger["connections"].items()))
    assert conn_id.startswith("cm-") and len(conn_id) == 19
    assert conn["machine_id"] == "linux-dev"
    assert conn["workspace_id"] == "wb-ws1"
    assert conn["state"] == "active"

    # Keychain failure returns actionable non-interactive error (never AskPass/prompt)
    def runner_keychain_fail(cmd, **kwargs):
        if cmd[:2] == ["ssh", "-G"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"identityfile {key_file}\n", stderr="")
        if cmd == ["ssh-add", "-l"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no identities")
        if cmd[:2] == ["ssh-add", "--apple-load-keychain"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="passphrase required")
        raise AssertionError(f"SSH must not run after Keychain failure: {cmd}")

    with pytest.raises(models.SshRemoteError) as kc_exc:
        transport.run_remote_command(linux_m, None, "echo hi", config_root=cfg, runner=runner_keychain_fail)
    assert kc_exc.value.code == "KEYCHAIN_PASSPHRASE_REQUIRED"
    assert "ssh-add --apple-use-keychain" in kc_exc.value.message


def test_transport_shell_commands_probe_and_cwd_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = _load_remote_mod("models")
    registry = _load_remote_mod("registry")
    transport = _load_remote_mod("transport")

    monkeypatch.setattr(sys, "platform", "linux")

    lin_cmd = transport.build_remote_shell_command("linux", "bash", "/home/dev/repo with space", "pytest -q")
    assert lin_cmd.startswith("bash -lc ")
    assert "/home/dev/repo with space" in lin_cmd

    win_cmd = transport.build_remote_shell_command("windows", "pwsh", r"C:\mirrors\my repo", "pytest -q")
    assert win_cmd.startswith("pwsh -NoProfile -NonInteractive -EncodedCommand ")
    decoded = base64.b64decode(win_cmd.split()[-1]).decode("utf-16-le")
    assert "Set-Location -LiteralPath 'C:\\mirrors\\my repo'" in decoded
    assert "pytest -q" in decoded

    # CWD mapping
    checkout = tmp_path / "repo"
    sub = checkout / "src" / "pkg"
    sub.mkdir(parents=True)
    assert PurePosixPath(transport.map_remote_cwd(sub, checkout, "/home/dev/mirrors/repo", "linux")) == PurePosixPath(
        "/home/dev/mirrors/repo/src/pkg"
    )
    assert PureWindowsPath(transport.map_remote_cwd(sub, checkout, "C:/mirrors/repo", "windows")) == PureWindowsPath(
        r"C:\mirrors\repo\src\pkg"
    )
    with pytest.raises(models.SshRemoteError) as out_exc:
        transport.map_remote_cwd(tmp_path, checkout, "/home/dev/mirrors/repo", "linux")
    assert out_exc.value.code == "CWD_OUTSIDE_CHECKOUT"

    # Probe machine with Windows pwsh -> powershell.exe fallback
    cfg = tmp_path / "cfg"
    registry.register_machine(_make_windows_machine(models, "win1"), config_root=cfg)
    seen_shells: list[str] = []

    def win_probe_runner(cmd, **kwargs):
        exe = cmd[-1].split()[0]
        seen_shells.append(exe)
        if exe == "pwsh":
            return subprocess.CompletedProcess(cmd, 9009, stdout="", stderr="'pwsh' is not recognized")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "os_family": "windows",
                    "arch": "AMD64",
                    "has_pwsh": False,
                    "has_powershell": True,
                    "has_tar": True,
                    "has_rsync": False,
                    "has_git": True,
                    "home_dir": r"C:\Users\dev",
                }
            ),
            stderr="",
        )

    probed = transport.probe_machine("win1", config_root=cfg, runner=win_probe_runner)
    assert seen_shells == ["pwsh", "powershell.exe"]
    assert probed.probe["has_powershell"] is True
    assert probed.probe["has_tar"] is True

    # Classify exit 255 errors
    linux_m = _make_linux_machine(models)
    for stderr_msg, expected_code in [
        ("Host key verification failed.", "SSH_HOST_KEY_ERROR"),
        ("Permission denied (publickey).", "SSH_AUTH_FAILED"),
        ("ssh: connect to host example port 22: Connection refused", "SSH_CONNECTION_FAILED"),
    ]:
        with pytest.raises(models.SshRemoteError) as err_exc:
            transport.run_remote_command(
                linux_m,
                None,
                "echo hi",
                config_root=cfg,
                runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 255, stdout="", stderr=stderr_msg),
            )
        assert err_exc.value.code == expected_code

    # SshTransport class wrapper works identically
    tr = transport.SshTransport(config_root=cfg)
    res = tr.run_command(
        linux_m,
        None,
        "echo ok",
        runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr=""),
    )
    assert res.returncode == 0 and res.stdout == "ok\n"
