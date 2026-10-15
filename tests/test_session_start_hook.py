from __future__ import annotations

import json
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / "bin" / "work-bundle-session-start.py"


def load_work_bundle_project_module():
    module_path = REPO_ROOT / "scripts/work-bundle/project.py"
    module_dir = str(module_path.parent)
    old_core = sys.modules.pop("core", None)
    sys.path.insert(0, module_dir)
    try:
        spec = importlib.util.spec_from_file_location("session_start_project", module_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if sys.path and sys.path[0] == module_dir:
            sys.path.pop(0)
        if old_core is not None:
            sys.modules["core"] = old_core


def git(path: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def bootstrap_config(tmp_path: Path) -> Path:
    config = tmp_path / "config"
    (config / "registry").mkdir(parents=True)
    (config / "bootstrap.yaml").write_text(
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
    (config / "registry/projects.yaml").write_text("projects: []\n", encoding="utf-8")
    return config


def run_wb(config_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(config_root.parent)
    env["USERPROFILE"] = str(config_root.parent)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/wb.py"), *args],
        cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True,
    )


def _init_project(tmp_path: Path) -> tuple[Path, Path]:
    generated_config = bootstrap_config(tmp_path)
    config_root = tmp_path / ".work-bundle"
    generated_config.rename(config_root)
    project = tmp_path / "project"
    project.mkdir()
    source = tmp_path / "source-seed"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "config", "user.email", "test@example.com")
    git(source, "config", "user.name", "Test")
    remote = tmp_path / "project.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(remote)], check=True)
    source.joinpath("README.md").write_text("demo\n", encoding="utf-8")
    git(source, "add", "README.md")
    git(source, "commit", "-q", "-m", "initial")
    git(source, "remote", "add", "origin", str(remote))
    git(source, "push", "-q", "-u", "origin", "main")
    init = run_wb(
        config_root,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(project),
        "--mode",
        "multi-repository",
        "--slug",
        "demo",
        "--repository",
        f"source={remote}",
        "--apply",
    )
    assert init.returncode == 0, init.stdout + init.stderr
    attach = run_wb(config_root, "attach-workspace", str(project), "--materialize", "missing", "--apply")
    assert attach.returncode == 0, attach.stdout + attach.stderr
    return config_root, project


def _run_hook(config_root: Path, stdin: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(config_root.parent)
    env["USERPROFILE"] = str(config_root.parent)
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin,
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def run_preflight(config_root: Path, project: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(config_root.parent)
    env["USERPROFILE"] = str(config_root.parent)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/orch.py"), "repository-preflight",
         "--project-root", str(project / "source")],
        cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True,
    )


def test_doctor_observes_actual_managed_content_and_repairs_freshness(tmp_path: Path) -> None:
    config, project = _init_project(tmp_path)
    agents = project / "AGENTS.md"
    current = agents.read_text(encoding="utf-8")
    agents.write_text("user prefix\n" + current.replace("# WorkBundle managed workspace", "# stale awareness") + "\nuser suffix\n", encoding="utf-8")
    before = agents.read_bytes()
    metadata = project / ".work-bundle/project.yaml"
    metadata_before = metadata.read_bytes()

    observed = run_wb(config, "doctor-project", str(project / "source"))
    data = json.loads(observed.stdout)
    assert observed.returncode == 1, observed.stdout + observed.stderr
    assert data["agents_sync"]["agents_status"] == "updated"
    assert agents.read_bytes() == before
    assert metadata.read_bytes() == metadata_before

    repaired = run_wb(config, "doctor-project", str(project / "source"), "--repair")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    rendered = agents.read_text(encoding="utf-8")
    assert rendered == current
    assert str(agents) in json.loads(repaired.stdout)["changed_files"]
    assert not (project / "source/AGENTS.md").exists()
    assert run_wb(config, "doctor-workspace", str(project)).returncode == 0


def test_preflight_refreshes_workspace_awareness_without_baseline_changes(tmp_path: Path) -> None:
    config, project = _init_project(tmp_path)
    agents = project / "AGENTS.md"
    current = agents.read_text(encoding="utf-8")
    agents.write_text("user prefix\n" + current.replace("# WorkBundle managed workspace", "# stale awareness"), encoding="utf-8")
    registry = config / "registry/projects.yaml"
    registry_before = registry.read_bytes()

    result = run_preflight(config, project)
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)["repository_preflight"]
    assert data["agents_sync"]["agents_status"] == "updated"
    assert agents.read_text(encoding="utf-8") == current
    assert registry.read_bytes() == registry_before
    assert not (project / "source/AGENTS.md").exists()
    before = (agents.read_bytes(), (project / ".work-bundle/project.yaml").read_bytes())
    repeated = run_preflight(config, project)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert json.loads(repeated.stdout)["repository_preflight"]["agents_sync"]["changed_files"] == []
    assert before == (agents.read_bytes(), (project / ".work-bundle/project.yaml").read_bytes())


def test_doctor_keeps_current_awareness_valid_when_only_sync_metadata_is_stale(tmp_path: Path) -> None:
    config, project = _init_project(tmp_path)
    agents = project / "AGENTS.md"
    metadata = project / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    document["agents_sync"]["status"] = "stale"
    metadata.write_text(yaml.safe_dump(document), encoding="utf-8")
    before = (agents.read_bytes(), metadata.read_bytes())
    observed = run_wb(config, "doctor-workspace", str(project))
    assert observed.returncode == 0, observed.stdout + observed.stderr
    data = json.loads(observed.stdout)["agents_sync"]
    assert data["agents_status"] == "unchanged"
    assert data["changed_files"] == [str(metadata)]
    assert (agents.read_bytes(), metadata.read_bytes()) == before
    refreshed = run_preflight(config, project)
    assert refreshed.returncode == 0, refreshed.stdout + refreshed.stderr
    assert json.loads(refreshed.stdout)["repository_preflight"]["agents_sync"]["changed_files"] == [str(metadata)]
    assert agents.read_bytes() == before[0]


@pytest.mark.parametrize("surface", ["session-start", "doctor-workspace", "preflight"])
def test_awareness_sync_refuses_linked_destination_before_writes(tmp_path: Path, surface: str) -> None:
    config, project = _init_project(tmp_path)
    agents = project / "AGENTS.md"
    outside = tmp_path / "outside.md"
    outside.write_text("unowned\n", encoding="utf-8")
    agents.unlink()
    try:
        agents.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    metadata = project / ".work-bundle/project.yaml"
    metadata_before = metadata.read_bytes()
    if surface == "preflight":
        result = run_preflight(config, project)
    elif surface == "session-start":
        result = run_wb(config, surface, "--project-root", str(project), "--json")
    else:
        result = run_wb(config, surface, str(project), "--repair")
    assert "WB_AGENTS_SYNC_PATH_UNSAFE" in result.stdout + result.stderr
    assert outside.read_text(encoding="utf-8") == "unowned\n"
    assert metadata.read_bytes() == metadata_before


def test_session_start_initialized_project_is_idempotent(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)

    first = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert first.returncode == 0, first.stdout + first.stderr
    first_data = json.loads(first.stdout)
    assert first_data["command"] == "session-start"
    assert first_data["status"] == "passed", json.dumps(first_data, indent=2)
    assert first_data["registry_status"] == "registered"
    assert first_data["agents_status"] == "unchanged"
    assert first_data["changed_files"] == []

    before_agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    before_metadata = (project / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    second = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert second.returncode == 0, second.stdout + second.stderr
    second_data = json.loads(second.stdout)
    assert second_data["agents_status"] == "unchanged"
    assert second_data["changed_files"] == []
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == before_agents
    assert (project / ".work-bundle/project.yaml").read_text(encoding="utf-8") == before_metadata


def test_session_start_uninitialized_project_skips_without_agents_write(tmp_path: Path) -> None:
    generated_config = bootstrap_config(tmp_path)
    config_root = tmp_path / ".work-bundle"
    generated_config.rename(config_root)
    project = tmp_path / "uninitialized"
    project.mkdir()

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "skipped"
    assert data["project_metadata_status"] == "missing"
    assert data["agents_status"] == "skipped"
    assert data["changed_files"] == []
    assert "wb-initialize-project migrate" in " ".join(data["warnings"])
    assert not (project / "AGENTS.md").exists()


def test_session_start_missing_bootstrap_skips_without_agents_write(tmp_path: Path) -> None:
    config_root = tmp_path / "config"
    config_root.mkdir()
    project = tmp_path / "project"
    project.mkdir()

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "skipped"
    assert data["agents_status"] == "skipped"
    assert data["changed_files"] == []
    assert "bootstrap missing" in " ".join(data["warnings"])
    assert not (project / "AGENTS.md").exists()


def test_session_start_missing_registry_skips_and_preserves_agents(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    registry = config_root / "registry" / "projects.yaml"
    registry.unlink()
    agents_before = (project / "AGENTS.md").read_text(encoding="utf-8")

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "skipped"
    assert data["registry_status"] == "missing"
    assert data["changed_files"] == []
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == agents_before


def test_session_start_unregistered_project_skips_and_preserves_agents(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    (config_root / "registry" / "projects.yaml").write_text("projects: []\n", encoding="utf-8")
    agents_before = (project / "AGENTS.md").read_text(encoding="utf-8")

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "skipped"
    assert data["registry_status"] == "not-registered"
    assert data["changed_files"] == []
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == agents_before


def test_session_start_refreshes_workspace_file_from_template(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    agents_path = project / "AGENTS.md"
    agents_path.write_text("# Project Agents\nkeep this\n", encoding="utf-8")

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    text = agents_path.read_text(encoding="utf-8")
    assert data["status"] == "issues-found"
    assert data["agents_status"] == "updated"
    assert str(agents_path) in data["changed_files"]
    assert text == (REPO_ROOT / "references/assets/template/AGENTS.md").read_text(encoding="utf-8")
    assert data["project_agents_checksum"].startswith("sha256:")


def test_session_start_replaces_workspace_file_and_preserves_member_instructions(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    agents_path = project / "AGENTS.md"
    member_agents = project / "source/AGENTS.md"
    member_agents.write_text("# Source contributor instructions\n", encoding="utf-8")
    before = "# User instructions\n\nKeep these exact spaces:  \n\n"
    after = "\n## More user instructions\nPreserve this text.\n\n"
    agents_path.write_text(
        before
        + "# ========================\n# Work Bundle RULE START\n# ========================\n"
        + "old managed content\n"
        + "# ========================\n# Work Bundle RULE END\n# ========================\n"
        + after,
        encoding="utf-8",
    )

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    rendered = agents_path.read_text(encoding="utf-8")
    template = (REPO_ROOT / "references/assets/template/AGENTS.md").read_text(encoding="utf-8")
    contributor = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert rendered == template
    assert contributor not in rendered
    assert member_agents.read_text(encoding="utf-8") == "# Source contributor instructions\n"


def test_session_start_repairs_stale_metadata_without_rewriting_agents(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    agents_path = project / "AGENTS.md"
    metadata_path = project / ".work-bundle/project.yaml"
    agents_before = agents_path.read_text(encoding="utf-8")
    metadata_path.write_text(
        metadata_path.read_text(encoding="utf-8").replace('status: current', 'status: stale'),
        encoding="utf-8",
    )
    metadata_path.write_text(
        metadata_path.read_text(encoding="utf-8").replace('template_checksum_sha256: "', 'template_checksum_sha256: "stale-'),
        encoding="utf-8",
    )

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["agents_status"] == "unchanged"
    assert data["changed_files"] == [str(metadata_path)]
    assert agents_path.read_text(encoding="utf-8") == agents_before
    assert data["project_agents_checksum"].startswith("sha256:")


def test_session_start_accepts_equivalent_flow_style_agents_sync_without_rewrite(
    tmp_path: Path,
) -> None:
    config_root, project = _init_project(tmp_path)
    metadata_path = project / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
    agents_sync = document.pop("agents_sync")
    rendered = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).rstrip() + "\n"
    rendered += "agents_sync: " + json.dumps(agents_sync, separators=(",", ":")) + "\n"
    metadata_path.write_text(rendered, encoding="utf-8")
    before = metadata_path.read_bytes()

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "passed"
    assert data["agents_status"] == "unchanged"
    assert data["changed_files"] == []
    assert metadata_path.read_bytes() == before


def test_agents_sync_owner_rejects_invalid_v4_before_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_root, project = _init_project(tmp_path)
    agents_path = project / "AGENTS.md"
    metadata_path = project / ".work-bundle/project.yaml"
    agents_path.write_text("# User agents content\n", encoding="utf-8")
    metadata_path.write_text(
        metadata_path.read_text(encoding="utf-8").replace("authority: canonical\n", ""),
        encoding="utf-8",
    )
    agents_before = agents_path.read_bytes()
    metadata_before = metadata_path.read_bytes()
    monkeypatch.setenv("HOME", str(config_root.parent))
    monkeypatch.setenv("USERPROFILE", str(config_root.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    project_module = load_work_bundle_project_module()

    with pytest.raises(project_module.InfrastructureError) as caught:
        project_module.sync_project_agents(project)

    assert caught.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert agents_path.read_bytes() == agents_before
    assert metadata_path.read_bytes() == metadata_before




def test_agents_sync_restores_awareness_if_metadata_publication_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, project = _init_project(tmp_path)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    project_module = load_work_bundle_project_module()
    import infrastructure
    agents = project / "AGENTS.md"
    metadata = project / ".work-bundle/project.yaml"
    agents.write_bytes(b"stale workspace awareness\n")
    document = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    document["agents_sync"]["status"] = "stale"
    metadata.write_text(yaml.safe_dump(document), encoding="utf-8")
    before = (agents.read_bytes(), metadata.read_bytes())

    def refuse_metadata(*_args, **_kwargs):
        raise infrastructure.InfrastructureError("WB_INFRASTRUCTURE_ATOMIC_WRITE_FAILED", "synthetic write failure")

    monkeypatch.setattr(infrastructure, "atomic_write_text", refuse_metadata)
    with pytest.raises(infrastructure.InfrastructureError, match="synthetic write failure"):
        project_module.sync_project_agents(project)
    assert (agents.read_bytes(), metadata.read_bytes()) == before


def test_session_start_skips_invalid_project_metadata_with_migration_warning(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    metadata_path = project / ".work-bundle/project.yaml"
    metadata_path.write_text("metadata_version: 1\n", encoding="utf-8")
    agents_before = (project / "AGENTS.md").read_text(encoding="utf-8")

    result = run_wb(config_root, "session-start", "--project-root", str(project), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "skipped"
    assert data["changed_files"] == []
    assert "project metadata version unsupported" in " ".join(data["warnings"])
    assert "wb-initialize-project migrate" in " ".join(data["warnings"])
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == agents_before


def test_hook_uses_json_cwd_and_empty_stdin_cwd(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    json_result = _run_hook(config_root, json.dumps({"cwd": str(project)}), cwd=tmp_path)
    assert json_result.returncode == 0, json_result.stdout + json_result.stderr
    assert json.loads(json_result.stdout)["project_root"] == str(project)

    empty_result = _run_hook(config_root, "", cwd=project)
    assert empty_result.returncode == 0, empty_result.stdout + empty_result.stderr
    data = json.loads(empty_result.stdout)
    assert data["project_root"] == str(project)
    assert data["agents_status"] == "unchanged"


def test_hook_tolerates_malformed_stdin(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    result = _run_hook(config_root, "{not-json", cwd=project)
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["project_root"] == str(project)
    assert "malformed hook JSON stdin" in " ".join(data["warnings"])


def test_hook_started_in_deep_child_syncs_only_workspace_agents(tmp_path: Path) -> None:
    config_root, project = _init_project(tmp_path)
    deep = project / "source" / "src" / "feature"
    deep.mkdir(parents=True)

    result = _run_hook(config_root, json.dumps({"cwd": str(deep)}), cwd=deep)

    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    assert data["project_root"] == str(project)
    assert data["agents_status"] == "unchanged"
    assert not (project / "source" / "AGENTS.md").exists()
    assert not (deep / "AGENTS.md").exists()
