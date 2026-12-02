from __future__ import annotations

import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import pytest
import yaml
import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
WORK_BUNDLE_SCRIPTS = REPO_ROOT / "scripts/work-bundle"
_previous_core = sys.modules.get("core")
_previous_core_file = getattr(_previous_core, "__file__", None) if _previous_core is not None else None
_loaded_core_path = Path(_previous_core_file) if isinstance(_previous_core_file, str) and _previous_core_file else None
_swapped_core = _previous_core is not None and (
    _loaded_core_path is None or WORK_BUNDLE_SCRIPTS not in _loaded_core_path.parents
)
if _swapped_core:
    sys.modules.pop("core", None)
_sys_path_prepended = False
if not sys.path or sys.path[0] != str(WORK_BUNDLE_SCRIPTS):
    sys.path.insert(0, str(WORK_BUNDLE_SCRIPTS))
    _sys_path_prepended = True
try:
    from workspace_resources import CREDENTIAL_TEMPLATE, SCRIPT_INDEX_TEMPLATE, _load_yaml
    from control_plane import ControlPlaneError, _protected_tracked_paths
    from project import project_failures
finally:
    if _sys_path_prepended:
        try:
            sys.path.remove(str(WORK_BUNDLE_SCRIPTS))
        except ValueError:
            pass
        if str(WORK_BUNDLE_SCRIPTS) not in sys.path:
            sys.path.append(str(WORK_BUNDLE_SCRIPTS))
    if _swapped_core:
        sys.modules["core"] = _previous_core


def test_strict_project_diagnostics_do_not_require_role_profiles() -> None:
    required = (
        "project_gitignore", "project_ignores_work_bundle", "project_ignores_agents",
        "agents_md", "work_bundle", "work_bundle_gitignore", "knowledge_root",
        "orchestration_root", "rules_root", "project_metadata_exists",
        "work_bundle_gitignore_required_entries", "orchestration_tree", "rule_index",
    )
    data = {key: True for key in required}

    assert project_failures(data, strict=True) == []


def run_wb(config_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(config_root.parent)
    env["USERPROFILE"] = str(config_root.parent)
    env.pop("WB_CONFIG_ROOT", None)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/wb.py"), *args],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def run_orch(config_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(config_root.parent)
    env["USERPROFILE"] = str(config_root.parent)
    env.pop("WB_CONFIG_ROOT", None)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/orch.py"), *args],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def assert_mode_if_supported(path: Path, expected: int) -> None:
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == expected


def remove_readonly_tree(path: Path) -> None:
    def onerror(function, target, _exc_info):
        os.chmod(target, 0o777)
        function(target)

    shutil.rmtree(path, onerror=onerror)


def config_root(tmp_path: Path) -> Path:
    root = tmp_path / ".work-bundle"
    (root / "registry").mkdir(parents=True)
    (root / "bootstrap.yaml").write_text(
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
    (root / "registry/projects.yaml").write_text("bindings: []\n", encoding="utf-8")
    return root


_REMOTE_TEMPLATE_ROOT: Path | None = None
_REMOTE_TEMPLATE_CACHE: dict[str, tuple[Path, Path, str]] = {}


def _remote_template(name: str) -> tuple[Path, Path, str]:
    global _REMOTE_TEMPLATE_ROOT
    cached = _REMOTE_TEMPLATE_CACHE.get(name)
    if cached is not None:
        return cached
    if _REMOTE_TEMPLATE_ROOT is None:
        _REMOTE_TEMPLATE_ROOT = Path(tempfile.mkdtemp(prefix="wb-test-remote-tpl-"))
        atexit.register(shutil.rmtree, _REMOTE_TEMPLATE_ROOT, ignore_errors=True)
    slot = _REMOTE_TEMPLATE_ROOT / f"tpl-{len(_REMOTE_TEMPLATE_CACHE)}"
    slot.mkdir(parents=True, exist_ok=True)
    tpl_remote = slot / f"{name}.git"
    tpl_checkout = slot / name
    subprocess.run(["git", "init", "--bare", "-q", str(tpl_remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(tpl_checkout)], check=True)
    git(tpl_checkout, "config", "user.email", "test@example.com")
    git(tpl_checkout, "config", "user.name", "Test")
    (tpl_checkout / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    git(tpl_checkout, "add", "README.md")
    git(tpl_checkout, "commit", "-q", "-m", "init")
    git(tpl_checkout, "remote", "add", "origin", str(tpl_remote))
    git(tpl_checkout, "push", "-q", "-u", "origin", "main")
    subprocess.run(["git", "-C", str(tpl_remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
    head = git(tpl_checkout, "rev-parse", "HEAD")
    _REMOTE_TEMPLATE_CACHE[name] = (tpl_remote, tpl_checkout, head)
    return _REMOTE_TEMPLATE_CACHE[name]


def make_remote(tmp_path: Path, name: str) -> tuple[Path, Path, str]:
    tpl_remote, tpl_checkout, head = _remote_template(name)
    remote = tmp_path / f"{name}.git"
    checkout = tmp_path / name
    remote.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(tpl_remote, remote)
    shutil.copytree(tpl_checkout, checkout)
    cfg = checkout / ".git/config"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(str(tpl_remote), str(remote)), encoding="utf-8")
    return remote, checkout, head


def make_v3_workspace(tmp_path: Path) -> tuple[Path, Path, str]:
    remote, checkout, head = make_remote(tmp_path, "source")
    workspace = tmp_path / "workspace-a"
    control = workspace / ".work-bundle"
    (control / "knowledge/notes").mkdir(parents=True)
    (control / "orchestration/spec/active").mkdir(parents=True)
    (control / "knowledge/notes/decision.md").write_text("portable decision\n", encoding="utf-8")
    checkout.rename(workspace / "source-main")
    checkout = workspace / "source-main"
    (control / "project.yaml").write_text(
        "\n".join(
            [
                "metadata_version: 3",
                "authority: canonical",
                f"workspace_root: {workspace}",
                "workspace_mode: multi-repository",
                f"project_root: {checkout}",
                "prefer_subagent: false",
                "custom_portable:",
                "  retained: yes",
                "source_repositories:",
                "  - id: source-main",
                f"    project_root: {checkout}",
                "    origin_id: source-main",
                "    checkout_kind: local-project",
                f"    git_control_root: {checkout / '.git'}",
                "    git_control_scope: project",
                "    worktree_name: source-main",
                "    git_repository: true",
                "    expected_branch: main",
                "    base_ref: HEAD",
                f"    observed_head: {head}",
                "    observation_time: 2026-08-13T00:00:00Z",
                "    baseline_status: current",
                "    lifecycle_status: active",
                "    operation_policy: inherit",
                f"    remote: {remote}",
                "    codegraph:",
                "      supported: false",
                "      status: not-indexed",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return workspace, remote, head


def contain_v3_checkout(workspace: Path) -> Path:
    metadata = workspace / ".work-bundle/project.yaml"
    original = metadata.read_text(encoding="utf-8")
    document = yaml.safe_load(original)
    old_checkout = Path(str(document["project_root"]))
    checkout = workspace / "source-main"
    if old_checkout == checkout:
        return checkout
    old_checkout.rename(checkout)
    replacements = {
        f"project_root: {old_checkout}": f"project_root: {checkout}",
        f"git_control_root: {old_checkout / '.git'}": f"git_control_root: {checkout / '.git'}",
    }
    lines = []
    for line in original.splitlines():
        stripped = line.strip()
        replacement = replacements.get(stripped)
        lines.append(f"{line[: len(line) - len(line.lstrip())]}{replacement}" if replacement else line)
    metadata.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return checkout


def adopt_fixture_working_branch(config: Path, workspace: Path) -> None:
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', 'source-main',
            '--working-branch', 'fixture-work', '--release-branch', 'main')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    applied = run_wb(config, *args, '--accepted-proposal-id', json.loads(preview.stdout)['proposal_id'], '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr


def place_fixture_checkout(workspace: Path, checkout: Path) -> Path:
    member = workspace / "source-main"
    if member.exists() and member != checkout:
        member.rename(checkout.parent / "previous-source")
    return checkout.rename(member)


def make_v3_single_workspace(tmp_path: Path, *, tracked_agents: bool = False, tracked_script: bool = True) -> tuple[Path, Path, str]:
    remote = tmp_path / "single-source.git"
    workspace = tmp_path / "single-workspace"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(workspace)], check=True)
    git(workspace, "config", "user.email", "test@example.com")
    git(workspace, "config", "user.name", "Test")
    (workspace / "README.md").write_text("# same-root source\n", encoding="utf-8")
    (workspace / "script").mkdir()
    (workspace / "script/index.yaml").write_text(SCRIPT_INDEX_TEMPLATE, encoding="utf-8")
    (workspace / ".gitignore").write_text(".work-bundle/\nAGENTS.md\n" + ("script/\ncredentials/\n" if not tracked_script else ""), encoding="utf-8")
    source_paths = ["README.md", ".gitignore", *(["script/index.yaml"] if tracked_script else [])]
    if tracked_agents:
        (workspace / "AGENTS.md").write_text("user-owned agent guidance\n", encoding="utf-8")
        source_paths.append("AGENTS.md")
        git(workspace, "add", "-f", *source_paths)
    else:
        git(workspace, "add", *source_paths)
    git(workspace, "commit", "-q", "-m", "init")
    git(workspace, "remote", "add", "origin", str(remote))
    git(workspace, "push", "-q", "-u", "origin", "main")
    subprocess.run(["git", "-C", str(remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
    head = git(workspace, "rev-parse", "HEAD")
    control = workspace / ".work-bundle"
    (control / "knowledge/notes").mkdir(parents=True)
    (control / "orchestration/spec/active").mkdir(parents=True)
    (control / "knowledge/notes/decision.md").write_text("portable decision\n", encoding="utf-8")
    (control / "project.yaml").write_text(
        "\n".join(
            [
                "metadata_version: 3",
                "authority: canonical",
                f"workspace_root: {workspace}",
                "workspace_mode: single-repository",
                f"project_root: {workspace}",
                "prefer_subagent: false",
                "source_repositories:",
                "  - id: source-main",
                f"    project_root: {workspace}",
                "    origin_id: source-main",
                "    checkout_kind: local-project",
                f"    git_control_root: {workspace / '.git'}",
                "    git_control_scope: project",
                "    worktree_name: source-main",
                "    git_repository: true",
                "    expected_branch: main",
                "    base_ref: HEAD",
                f"    observed_head: {head}",
                "    observation_time: 2026-08-13T00:00:00Z",
                "    baseline_status: current",
                "    lifecycle_status: active",
                "    operation_policy: inherit",
                f"    remote: {remote}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return workspace, remote, head


def migrate(config: Path, workspace: Path) -> dict[str, object]:
    proposed = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    proposal = json.loads(proposed.stdout)
    applied = run_wb(
        config,
        "migrate-control-plane",
        str(workspace),
        "--apply",
        "--accepted-proposal-id",
        str(proposal["migration"]["proposal_id"]),
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    return json.loads(applied.stdout)


def test_control_plane_migration_preserves_optional_sprint_settings(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    path = workspace / '.work-bundle/project.yaml'
    with path.open('a', encoding='utf-8') as stream:
        stream.write('sprint:\n  schema_version: 1\n  enabled: false\n')
    migrate(config, workspace)
    assert yaml.safe_load(path.read_text())['sprint'] == {'schema_version': 1, 'enabled': False}
    # The additive block does not change the outer metadata version.
    assert yaml.safe_load(path.read_text())['metadata_version'] == 4


def test_native_sprint_settings_update_selected_scope_without_history(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    created = run_wb(config, 'init-workspace', str(workspace), '--slug', 'sprint-policy',
                     '--repository', 'source', '--apply')
    assert created.returncode == 0, created.stdout + created.stderr
    metadata = workspace / '.work-bundle/project.yaml'
    original = metadata.read_text()
    chosen = run_wb(config, 'set-sprint-enabled', '--scope', 'workspace', '--enabled', 'false',
                    '--workspace-root', str(workspace))
    assert chosen.returncode == 0, chosen.stdout + chosen.stderr
    assert metadata.read_text().startswith(original)
    assert yaml.safe_load(metadata.read_text())['sprint'] == {'schema_version': 1, 'enabled': False}
    assert 'sprint' not in yaml.safe_load((config / 'bootstrap.yaml').read_text())
    before = metadata.read_bytes()
    global_change = run_wb(config, 'set-sprint-enabled', '--scope', 'global', '--enabled', 'true')
    assert global_change.returncode == 0, global_change.stdout + global_change.stderr
    assert metadata.read_bytes() == before
    policy = run_orch(config, 'sprint-policy', '--workspace-root', str(workspace))
    assert policy.returncode == 0, policy.stdout + policy.stderr
    assert json.loads(policy.stdout)['enabled'] is False
    assert not (workspace / '.work-bundle/runtime/sprint/history.sqlite3').exists()
    metadata.write_text(metadata.read_text().replace('schema_version: 1, enabled: false', 'schema_version: 99, enabled: false'))
    before_invalid = metadata.read_bytes()
    refused = run_wb(config, 'set-sprint-enabled', '--scope', 'workspace', '--enabled', 'true',
                     '--workspace-root', str(workspace))
    assert refused.returncode == 1 and 'Traceback' not in refused.stderr
    assert json.loads(refused.stdout)['failure_code'] == 'WB_INFRASTRUCTURE_SCHEMA_INVALID'
    assert metadata.read_bytes() == before_invalid


def test_local_source_is_a_managed_unborn_member(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    result = run_wb(config, 'init-workspace', str(workspace), '--slug', 'managed', '--repository', 'source', '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    member = workspace / 'source'
    assert (member / '.git').is_file()
    assert Path(git(member, 'rev-parse', '--path-format=absolute', '--git-common-dir')) == workspace / '.work-bundle/git/source.git'
    assert git(member, 'status', '--porcelain') == ''
    assert git(member, 'remote') == ''
    attached = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'none', '--apply')
    assert attached.returncode == 0, attached.stdout + attached.stderr


def test_managed_conversion_refuses_linked_config_without_effects(tmp_path: Path) -> None:
    from control_plane import _conversion_git_facts

    _, member, _ = make_remote(tmp_path, 'source')
    config = member / '.git/config'
    external = tmp_path / 'external-config'
    before = config.read_bytes()
    config.rename(external)
    try:
        config.symlink_to(external)
    except OSError:
        external.rename(config)
        pytest.skip('Host does not permit symlink creation')
    with pytest.raises(ControlPlaneError) as observed:
        _conversion_git_facts(member.resolve())
    assert observed.value.code == 'WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED'
    assert config.is_symlink()
    assert external.read_bytes() == before
    assert not (tmp_path / '.work-bundle/git').exists()


@pytest.mark.parametrize('configuration', ['worktree-config', 'external-objects'])
def test_managed_conversion_refuses_unsupported_git_storage_before_effects(tmp_path: Path, configuration: str) -> None:
    from control_plane import _conversion_git_facts

    _, member, _ = make_remote(tmp_path, 'source')
    if configuration == 'worktree-config':
        git(member, 'config', 'extensions.worktreeConfig', 'true')
        git(member, 'config', '--worktree', 'test.retained', 'value')
        protected = member / '.git/config.worktree'
    else:
        objects = member / '.git/objects'
        protected = tmp_path / 'external-objects'
        objects.rename(protected)
        try:
            objects.symlink_to(protected, target_is_directory=True)
        except OSError:
            protected.rename(objects)
            pytest.skip('Host does not permit symlink creation')
    before = git(member, 'rev-parse', 'HEAD'), (member / '.git/config').read_bytes()
    with pytest.raises(ControlPlaneError) as observed:
        _conversion_git_facts(member.resolve())
    assert observed.value.code == 'WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED'
    assert before == (git(member, 'rev-parse', 'HEAD'), (member / '.git/config').read_bytes())
    assert protected.exists()
    assert not (tmp_path / '.work-bundle/git').exists()


def test_managed_conversion_refuses_selected_members_active_execution(tmp_path: Path, monkeypatch) -> None:
    from control_plane import _conversion_execution_facts
    from execution_workspace import register_existing

    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    _, member, head = make_remote(workspace, 'source')
    git(member, 'checkout', '-qb', 'fixture-work')
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    runtime = tmp_path / 'execution'
    registered = register_existing(member, workspace_id='ws-selected', execution_id='current',
                                   repository_id='source', created_for='current work', owner='user', runtime_root=runtime)
    state = Path(registered['state_path'])
    before = state.read_bytes(), (member / '.git/config').read_bytes()
    with pytest.raises(ControlPlaneError) as observed:
        _conversion_execution_facts(workspace, 'ws-selected', [runtime], source_roots=[member])
    assert observed.value.code == 'WB_CONTROL_PLANE_ACTIVE_EXECUTION_BINDING'
    assert before == (state.read_bytes(), (member / '.git/config').read_bytes())
    assert git(member, 'rev-parse', 'HEAD') == head


def test_explicit_managed_conversion_preserves_dirty_checkout(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    result = run_wb(config, 'init-workspace', str(workspace), '--slug', 'convert', '--optional-repository', 'source=ssh://git@example.test/source.git', '--apply')
    assert result.returncode == 0, result.stdout + result.stderr
    member = workspace / 'source'
    member.mkdir()
    declared = yaml.safe_load((workspace / '.work-bundle/project.yaml').read_text())['source_repositories'][0]['default_branch']
    git(member, 'init', '-q', '-b', declared)
    git(member, 'config', 'user.name', 'Test')
    git(member, 'config', 'user.email', 'test@example.invalid')
    git(member, 'remote', 'add', 'origin', 'ssh://git@example.test/source.git')
    (member / 'file').write_text('base')
    git(member, 'add', 'file')
    git(member, 'commit', '-qm', 'base')
    (member / 'file').write_text('staged')
    git(member, 'add', 'file')
    (member / 'file').write_text('working')
    (member / 'untracked').write_text('keep')
    before = (git(member, 'rev-parse', 'HEAD'), git(member, 'diff', '--cached'), git(member, 'diff'), git(member, 'status', '--porcelain'))
    read_only = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'none', '--apply')
    assert read_only.returncode == 0, read_only.stdout + read_only.stderr
    diagnosis = run_wb(config, 'doctor-workspace', str(workspace))
    assert diagnosis.returncode == 0, diagnosis.stdout + diagnosis.stderr
    assert json.loads(diagnosis.stdout)['source_layout']['status'] == 'conversion-required'
    assert (member / '.git').is_dir()
    proposed = run_wb(config, 'migrate-control-plane', str(workspace), '--managed-source', 'source', '--dry-run')
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    assert (member / '.git').is_dir()
    proposal = json.loads(proposed.stdout)
    applied = run_wb(config, 'migrate-control-plane', str(workspace), '--managed-source', 'source', '--accepted-proposal-id', proposal['migration']['proposal_id'], '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert (member / '.git').is_file()
    assert before == (git(member, 'rev-parse', 'HEAD'), git(member, 'diff', '--cached'), git(member, 'diff'), git(member, 'status', '--porcelain'))
    assert (member / 'untracked').read_text() == 'keep'


def test_migrate_control_plane_routes_current_and_unsupported_before_legacy_proposal(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / "current-workspace"
    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--mode",
        "multi-repository",
        "--slug",
        "current",
        "--optional-repository",
        "source=ssh://git@example.test/source.git",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    for action in ("--dry-run", "--apply"):
        current = run_wb(config, "migrate-control-plane", str(workspace), action)
        assert current.returncode == 0, current.stdout + current.stderr
        payload = json.loads(current.stdout)
        assert payload["migration"] == {"from_version": 4, "to_version": 4, "disposition": "current"}
        assert payload["changed_files"] == []

    unsupported = tmp_path / "unsupported"
    unsupported.joinpath(".work-bundle").mkdir(parents=True)
    unsupported.joinpath(".work-bundle/project.yaml").write_text(
        "metadata_version: 99\nlegacy_shape: deliberately-incomplete\n", encoding="utf-8"
    )
    rejected = run_wb(config, "migrate-control-plane", str(unsupported), "--dry-run")
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["failure_code"] == "WB_CONTROL_PLANE_MIGRATION_SOURCE_UNSUPPORTED"


def portable_multi_workspace(
    tmp_path: Path, repositories: list[tuple[str, Path]]
) -> tuple[Path, bytes]:
    source_config = config_root(tmp_path / "source-config")
    source_workspace = tmp_path / "source-workspace"
    args: list[str] = [
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(source_workspace),
        "--mode",
        "multi-repository",
        "--slug",
        "portable-multi",
    ]
    for repository_id, remote in repositories:
        args.extend(["--repository", f"{repository_id}={remote}"])
    args.append("--apply")
    initialized = run_wb(source_config, *args)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    workspace = tmp_path / "attached-workspace"
    shutil.copytree(source_workspace / ".work-bundle", workspace / ".work-bundle")
    marker = workspace / ".work-bundle/knowledge/notes/control-marker.md"
    marker.write_text("control plane preserved\n", encoding="utf-8")
    return workspace, (workspace / ".work-bundle/project.yaml").read_bytes()


def test_v3_to_v4_migration_is_deterministic_and_splits_local_state(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, remote, _ = make_v3_workspace(tmp_path)

    first = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    second = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert first.returncode == second.returncode == 0
    first_data = json.loads(first.stdout)
    assert first_data["migration"]["proposal_id"] == json.loads(second.stdout)["migration"]["proposal_id"]
    assert first_data["proposal"]["topology"] == "multi-repository"
    assert "workspace_root" in first_data["proposal"]["local_fields_to_move"]
    assert first_data["proposal"]["repositories"][0]["id"] == "source-main"
    assert "runtime/" in first_data["proposal"]["local_only_paths"]
    portable_paths = first_data["proposal"]["portable_paths"]
    assert "orchestration/handoff/" not in portable_paths
    for current in (
        "orchestration/result/executor/",
        "orchestration/result/accepted/",
        "orchestration/review/implementation/",
        "orchestration/review/final/",
    ):
        assert current in portable_paths

    applied = run_wb(
        config,
        "migrate-control-plane",
        str(workspace),
        "--apply",
        "--accepted-proposal-id",
        first_data["migration"]["proposal_id"],
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    metadata = (workspace / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    assert "metadata_version: 4" in metadata
    assert "workspace:\n  id: wb-" in metadata
    metadata_document = yaml.safe_load(metadata)
    assert metadata_document["source_repositories"][0]["remote"]["canonical"] == str(remote)
    assert "custom_portable:" in metadata
    for forbidden in ("workspace_root:", "project_root:", "observed_head:", "observation_time:", "git_control_root:", "prefer_subagent:"):
        assert forbidden not in metadata
    registry = (config / "registry/projects.yaml").read_text(encoding="utf-8")
    assert str(workspace) in registry
    assert "source-main:" in registry
    assert "observed_head:" in registry
    assert (workspace / ".work-bundle/.gitignore").is_file()


def test_v3_migration_traces_local_origin_chain_to_network_remote(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, network_remote, _ = make_v3_workspace(tmp_path)
    checkout = workspace / "source-main"
    local_origin = tmp_path / "local-origin"
    subprocess.run(["git", "clone", "-q", "--", str(network_remote), str(local_origin)], check=True)
    git(local_origin, "remote", "set-url", "origin", "ssh://git@example.test/team/source.git")
    git(checkout, "remote", "set-url", "origin", str(local_origin))
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(
        "\n".join(
            line for line in metadata.read_text(encoding="utf-8").splitlines()
            if not line.strip().startswith("remote:")
        ) + "\n",
        encoding="utf-8",
    )

    proposed = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    data = json.loads(proposed.stdout)
    assert data["proposal"]["repositories"] == [
        {"id": "source-main", "canonical_remote": "ssh://git@example.test/team/source"}
    ]


def test_v3_migration_records_live_checkout_observations_in_local_binding(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, old_head = make_v3_workspace(tmp_path)
    checkout = workspace / "source-main"
    (checkout / "later.txt").write_text("later\n", encoding="utf-8")
    git(checkout, "add", "later.txt")
    git(checkout, "commit", "-q", "-m", "later")
    live_head = git(checkout, "rev-parse", "HEAD")
    assert live_head != old_head

    migrate(config, workspace)
    registry = (config / "registry/projects.yaml").read_text(encoding="utf-8")
    assert f"observed_head: {live_head}" in registry
    assert f"observed_head: {old_head}" not in registry
    assert "observed_branch: main" in registry


def test_migration_uses_registry_remote_when_live_origin_chain_ends_locally(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(
        "\n".join(
            line for line in metadata.read_text(encoding="utf-8").splitlines()
            if not line.strip().startswith("remote:")
        ) + "\n",
        encoding="utf-8",
    )
    custom_registry = config / "custom" / "project-locators.yaml"
    custom_registry.parent.mkdir(parents=True)
    bootstrap = config / "bootstrap.yaml"
    bootstrap.write_text(
        bootstrap.read_text(encoding="utf-8").replace(
            'project_registry: "$work_bundle_config_root/registry/projects.yaml"',
            'project_registry: "$work_bundle_config_root/custom/project-locators.yaml"',
        ),
        encoding="utf-8",
    )
    custom_registry.write_text(
        "\n".join([
            "projects:",
            "  - slug: unrelated-workspace",
            "    work_bundle_root: /Volumes/ext/project/DTM&RPG/.work-bundle",
            "    repository_origins: []",
            "  - slug: workspace-a",
            f"    work_bundle_root: {workspace / '.work-bundle'}",
            "    repository_origins:",
            "      - id: source-main",
            "        origin_path: /device-local/source",
            "        remote: ssh://git@example.test/team/source.git",
            "        git_repository: true",
            "",
        ]),
        encoding="utf-8",
    )

    proposed = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    assert json.loads(proposed.stdout)["proposal"]["repositories"][0]["canonical_remote"] == "ssh://git@example.test/team/source"


def test_maintained_yaml_parser_is_safe_and_accepts_normal_scalars() -> None:
    assert _load_yaml("value: /Volumes/ext/DTM&RPG\n") == {"value": "/Volumes/ext/DTM&RPG"}
    assert _load_yaml("value: {nested: true}\n") == {"value": {"nested": True}}
    with pytest.raises(yaml.YAMLError):
        _load_yaml("value: !custom unsafe\n")


def test_migration_preserves_existing_control_plane_gitignore_content(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    gitignore = workspace / ".work-bundle/.gitignore"
    original = "# user policy\n.idea/\n!.env.example\n"
    gitignore.write_text(original, encoding="utf-8")

    proposal = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    proposal_id = json.loads(proposal.stdout)["migration"]["proposal_id"]
    applied = run_wb(
        config,
        "migrate-control-plane",
        str(workspace),
        "--accepted-proposal-id",
        proposal_id,
        "--apply",
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    migrated = gitignore.read_text(encoding="utf-8")
    assert migrated.endswith(original)
    assert ".idea/" in migrated
    assert "!.env.example" in migrated
    for required in ("git/", "runtime/", "orchestration/execution-state/", "*.secret"):
        assert required in migrated


def test_migration_preserves_metadata_live_conflict_code_when_registry_also_disagrees(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    checkout = workspace / "source-main"
    git(checkout, "remote", "set-url", "origin", "ssh://git@example.test/live/source.git")
    (config / "registry/projects.yaml").write_text(
        "\n".join([
            "projects:",
            "  - slug: workspace-a",
            f"    work_bundle_root: {workspace / '.work-bundle'}",
            "    repository_origins:",
            "      - id: source-main",
            "        remote: ssh://git@example.test/registry/source.git",
            "        git_repository: true",
            "",
        ]),
        encoding="utf-8",
    )

    blocked = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"


def test_migration_explicit_remote_override_is_deterministic_and_resolves_conflict(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    override = "source-main=ssh://git@example.test/team/authoritative.git"

    first = run_wb(config, "migrate-control-plane", str(workspace), "--repository-remote", override, "--dry-run")
    second = run_wb(config, "migrate-control-plane", str(workspace), "--repository-remote", override, "--dry-run")
    assert first.returncode == second.returncode == 0, first.stdout + first.stderr
    first_data = json.loads(first.stdout)
    assert first_data["migration"]["proposal_id"] == json.loads(second.stdout)["migration"]["proposal_id"]
    assert first_data["proposal"]["repositories"][0]["canonical_remote"] == "ssh://git@example.test/team/authoritative"


def test_migration_blocks_registry_and_live_network_remote_conflict_without_override(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    checkout = workspace / "source-main"
    git(checkout, "remote", "set-url", "origin", "ssh://git@example.test/live/source.git")
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(
        "\n".join(
            line for line in metadata.read_text(encoding="utf-8").splitlines()
            if not line.strip().startswith("remote:")
        ) + "\n",
        encoding="utf-8",
    )
    (config / "registry/projects.yaml").write_text(
        "\n".join([
            "projects:",
            "  - slug: workspace-a",
            f"    work_bundle_root: {workspace / '.work-bundle'}",
            "    source_repositories:",
            "      - id: source-main",
            "        remote: ssh://git@example.test/registry/source.git",
            "        git_repository: true",
            "",
        ]),
        encoding="utf-8",
    )

    blocked = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_CANONICAL_REMOTE_CONFLICT"


def test_attach_and_doctor_resolve_local_source_origin_chain(tmp_path: Path) -> None:
    config_a = config_root(tmp_path / "device-a")
    workspace, network_remote, _ = make_v3_workspace(tmp_path / "fixture")
    checkout = contain_v3_checkout(workspace)
    local_origin = tmp_path / "local-origin"
    subprocess.run(["git", "clone", "-q", "--", str(network_remote), str(local_origin)], check=True)
    git(local_origin, "remote", "set-url", "origin", "ssh://git@example.test/team/source.git")
    git(checkout, "remote", "set-url", "origin", str(local_origin))
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(
        "\n".join(
            line for line in metadata.read_text(encoding="utf-8").splitlines()
            if not line.strip().startswith("remote:")
        ) + "\n",
        encoding="utf-8",
    )
    migrate(config_a, workspace)

    config_b = config_root(tmp_path / "device-b")
    attached = run_wb(
        config_b,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--repository-path",
        f"source-main={checkout}",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    doctor = run_wb(config_b, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    assert json.loads(doctor.stdout)["local_binding"]["status"] == "passed"


def test_legacy_project_commands_accept_v4_and_doctor_repair_preserves_portable_metadata(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    migrate(config, workspace)
    checkout = workspace / "source-main"
    contained_checkout = workspace / "source-main"
    checkout.rename(contained_checkout)
    checkout = contained_checkout
    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--repository-path",
        f"source-main={checkout}",
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    portable_before = (workspace / ".work-bundle/project.yaml").read_bytes()

    shown = run_wb(config, "show-project", "--workspace-root", str(workspace))
    validated = run_wb(config, "validate-project", str(workspace), "--dry-run")
    repaired = run_wb(config, "doctor-project", str(workspace), "--repair", "--force")
    assert shown.returncode == validated.returncode == repaired.returncode == 0
    assert json.loads(shown.stdout)["status"] == "passed"
    assert json.loads(validated.stdout)["status"] == "passed"
    assert json.loads(repaired.stdout)["status"] == "passed"
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == portable_before


def test_migration_rejects_stale_proposal(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    proposal = json.loads(run_wb(config, "migrate-control-plane", str(workspace), "--dry-run").stdout)
    with (workspace / ".work-bundle/project.yaml").open("a", encoding="utf-8") as stream:
        stream.write("changed_after_proposal: true\n")
    stale = run_wb(
        config,
        "migrate-control-plane",
        str(workspace),
        "--apply",
        "--accepted-proposal-id",
        proposal["migration"]["proposal_id"],
    )
    assert stale.returncode == 1
    assert json.loads(stale.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROPOSAL_STALE"



def test_single_conversion_requires_explicit_ownership_before_proposal(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_single_workspace(tmp_path, tracked_script=False)
    before = (workspace / ".work-bundle/project.yaml").read_bytes()
    proposed = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposed.returncode == 1, proposed.stdout + proposed.stderr
    document = json.loads(proposed.stdout)
    assert document["failure_code"] == "WB_CONTROL_PLANE_OWNERSHIP_UNRESOLVED"
    assert document["unclassified_entries"] == [".git", ".gitignore", "README.md", "script"]
    assert "proposal_id" not in document.get("migration", {})
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == before


def single_conversion_fixture(tmp_path: Path, version: int = 3) -> tuple[Path, Path, list[str]]:
    config = config_root(tmp_path)
    workspace, remote, _ = make_v3_single_workspace(tmp_path, tracked_agents=True, tracked_script=False)
    metadata = workspace / ".work-bundle/project.yaml"
    if version == 4:
        from control_plane import _render_v4
        # Native setup uses the process home, just like run_wb's child process.
        with pytest.MonkeyPatch.context() as environment:
            environment.setenv("HOME", str(config.parent))
            environment.setenv("USERPROFILE", str(config.parent))
            metadata.write_text(_render_v4(workspace.resolve(), metadata.read_text())[0], encoding="utf-8")
    elif version == 2:
        metadata.write_text(f"metadata_version: 2\nauthority: canonical\nproject_root: {workspace}\ncustom_user_field: keep-me\n", encoding="utf-8")
        registry = {"projects": [{"slug": workspace.name, "name": workspace.name, "work_bundle_root": str(workspace / ".work-bundle"), "repository_origins": [{"id": "source-main", "path": str(workspace), "remote": str(remote), "git_repository": True}]}], "device_bindings": {}}
        (config / "registry/projects.yaml").write_text(yaml.safe_dump(registry), encoding="utf-8")
    control = workspace / ".work-bundle"
    subprocess.run(["git", "init", "-q", "-b", "main", str(control)], check=True)
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "add", "project.yaml", "knowledge/notes/decision.md")
    git(control, "commit", "-q", "-m", "independent control plane")
    git(workspace, "branch", "preserved-branch")
    git(workspace, "tag", "preserved-tag")
    (workspace / "README.md").write_text("staged source change\n")
    git(workspace, "add", "README.md")
    (workspace / "README.md").write_text("unstaged source change\n")
    (workspace / "untracked.txt").write_text("untracked source work\n")
    (workspace / "executable").write_text("executable source work\n")
    (workspace / "executable").chmod(0o755)
    (workspace / "readme-link").symlink_to("README.md")
    (workspace / "credentials").mkdir(mode=0o700)
    # This protected synthetic file is never opened by the converter.
    (workspace / "credentials/credentials.yaml").touch(mode=0o600)
    args = ["--member-name", "source-main", "--retained-entry", "script"]
    for name in [".git", ".gitignore", "README.md", "AGENTS.md", "untracked.txt", "executable", "readme-link"]:
        args.extend(["--source-owned-entry", name])
    return config, workspace, args


def source_preservation_facts(root: Path) -> dict[str, object]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    def observe(*args: str) -> bytes:
        return subprocess.run(["git", "-C", str(root), *args], env=env, check=True, capture_output=True).stdout
    return {
        "head": observe("rev-parse", "HEAD"),
        "refs": observe("show-ref"),
        "remotes": observe("remote", "-v"),
        "index_entries": observe("ls-files", "--stage", "-z"),
        "status": observe("status", "--porcelain=v1", "--untracked-files=all"),
        "staged": observe("diff", "--cached", "--binary"),
        "unstaged": observe("diff", "--binary"),
        "agents": (root / "AGENTS.md").read_bytes(),
        "untracked": (root / "untracked.txt").read_bytes(),
        "mode": (root / "executable").stat().st_mode,
        "link": (root / "readme-link").readlink(),
    }


@pytest.mark.parametrize("version", [2, 3, 4])
def test_single_conversion_preserves_dirty_git_and_independent_control_plane(tmp_path: Path, version: int) -> None:
    config, workspace, args = single_conversion_fixture(tmp_path, version)
    before_source = source_preservation_facts(workspace)
    control = workspace / ".work-bundle"
    before_control = {"head": git(control, "rev-parse", "HEAD"), "index": (control / ".git/index").read_bytes(), "record": (control / "knowledge/notes/decision.md").read_bytes()}
    metadata_before = yaml.safe_load((control / "project.yaml").read_text())
    first = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert first.returncode == 0, first.stdout + first.stderr
    proposal = json.loads(first.stdout)
    assert proposal["proposal"]["source_root"] == str(workspace.resolve())
    assert proposal["proposal"]["member_root"] == str(workspace.resolve() / "source-main")
    assert source_preservation_facts(workspace) == before_source
    applied = run_wb(config, "migrate-control-plane", str(workspace), *args, "--apply", "--accepted-proposal-id", proposal["migration"]["proposal_id"])
    assert applied.returncode == 0, applied.stdout + applied.stderr
    member = workspace / "source-main"
    assert source_preservation_facts(member) == before_source
    assert not (workspace / ".git").exists()
    assert git(control, "rev-parse", "HEAD") == before_control["head"]
    assert (control / ".git/index").read_bytes() == before_control["index"]
    assert (control / "knowledge/notes/decision.md").read_bytes() == before_control["record"]
    current = yaml.safe_load((control / "project.yaml").read_text())
    assert current["workspace"]["mode"] == "multi-repository"
    if version == 4:
        assert current["workspace"]["id"] == metadata_before["workspace"]["id"]
    assert current["source_repositories"][0]["workspace_binding"] == {"type": "member", "name": "source-main"}
    registry = yaml.safe_load((config / "registry/projects.yaml").read_text())
    binding = registry["device_bindings"][current["workspace"]["id"]]
    assert binding["repositories"]["source-main"]["project_root"] == str(member.resolve())
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    assert json.loads(doctor.stdout)["execution_readiness"]["status"] == "not-ready"  # preserved dirty source
    repeat = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert json.loads(repeat.stdout)["migration"]["disposition"] == "current"


@pytest.mark.parametrize("version", [2, 3, 4])
def test_single_conversion_preserves_manual_source_without_creating_git(tmp_path: Path, version: int) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / "manual-single"
    control = workspace / ".work-bundle"
    control.mkdir(parents=True)
    if os.name != "nt":
        workspace.chmod(0o700)
    (workspace / "README.md").write_text("manual source work\n")
    (workspace / "AGENTS.md").write_text("manual contributor guidance\n")
    source_before = (workspace / "README.md").read_bytes(), (workspace / "AGENTS.md").read_bytes()
    source = {"id": "manual-source", "project_root": str(workspace), "origin_id": "manual-source", "git_repository": False, "remote": ""}
    if version == 2:
        document = {"metadata_version": 2, "authority": "canonical", "project_root": str(workspace)}
        repository_id = workspace.name
    elif version == 3:
        document = {"metadata_version": 3, "authority": "canonical", "workspace_mode": "single-repository", "project_root": str(workspace), "source_repositories": [source]}
        repository_id = "manual-source"
    else:
        document = {"metadata_version": 4, "authority": "canonical", "workspace": {"id": "wb-manual", "slug": "manual", "mode": "single-repository"}, "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}}, "source_repositories": [{"id": "manual-source", "role": "source", "locator": {"type": "manual", "value": "manual-source"}, "default_branch": "manual", "workspace_binding": {"type": "root"}, "materialization": {"required": True}, "operation_policy": "inherit"}]}
        repository_id = "manual-source"
    metadata = control / "project.yaml"
    metadata.write_text(yaml.safe_dump(document))
    subprocess.run(["git", "init", "-q", "-b", "main", str(control)], check=True)
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "add", "project.yaml")
    git(control, "commit", "-q", "-m", "independent manual control plane")
    head_before, index_before = git(control, "rev-parse", "HEAD"), (control / ".git/index").read_bytes()
    args = ["--source-owned-entry", "README.md", "--source-owned-entry", "AGENTS.md"]
    proposed = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    proposal_id = json.loads(proposed.stdout)["migration"]["proposal_id"]
    applied = run_wb(config, "migrate-control-plane", str(workspace), *args, "--apply", "--accepted-proposal-id", proposal_id)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    member = workspace / repository_id
    assert_mode_if_supported(member, 0o700)
    assert ((member / "README.md").read_bytes(), (member / "AGENTS.md").read_bytes()) == source_before
    assert not (member / ".git").exists()
    assert not (workspace / ".git").exists()
    assert git(control, "rev-parse", "HEAD") == head_before
    assert (control / ".git/index").read_bytes() == index_before
    current = yaml.safe_load(metadata.read_text())
    if version == 4:
        assert current["workspace"]["id"] == "wb-manual"
    binding = yaml.safe_load((config / "registry/projects.yaml").read_text())["device_bindings"][current["workspace"]["id"]]["repositories"][repository_id]
    assert binding["checkout_kind"] == "manual"
    assert not binding["observed_head"] and not binding["git_common_dir"]
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr


@pytest.mark.parametrize("condition", ["tracked-resource", "lock", "collision", "linked-git", "protected-link"])
def test_single_conversion_refuses_unsafe_inputs_without_effects(tmp_path: Path, condition: str) -> None:
    config, workspace, args = single_conversion_fixture(tmp_path)
    expected = {
        "tracked-resource": "WB_CONTROL_PLANE_RETAINED_RESOURCE_TRACKED",
        "lock": "WB_CONTROL_PLANE_RESOURCE_LOCKED",
        "collision": "WB_CONTROL_PLANE_MEMBER_COLLISION",
        "linked-git": "WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED",
        "protected-link": "WB_CONTROL_PLANE_PATH_LINKED",
    }[condition]
    if condition == "tracked-resource":
        git(workspace, "add", "-f", "script/index.yaml")
    elif condition == "lock":
        (workspace / ".git/index.lock").touch()
    elif condition == "collision":
        (workspace / "source-main").mkdir()
    elif condition == "linked-git":
        (workspace / ".git").rename(workspace / "git-directory")
        (workspace / ".git").symlink_to("git-directory")
    else:
        (workspace / "credentials/credentials.yaml").unlink()
        (workspace / "credentials/credentials.yaml").symlink_to(tmp_path / "outside-protected")
    before = (workspace / ".work-bundle/project.yaml").read_bytes(), (config / "registry/projects.yaml").read_bytes()
    source = source_preservation_facts(workspace)
    for action in ("--dry-run", "--apply"):
        result = run_wb(config, "migrate-control-plane", str(workspace), *args, action, "--accepted-proposal-id", "unaccepted")
        assert result.returncode == 1, result.stdout + result.stderr
        document = json.loads(result.stdout)
        assert document["failure_code"] == expected
        assert document["changed_files"] == []
        if condition == "tracked-resource":
            assert document["conflicting_paths"] == ["script/index.yaml"]
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == before[0]
    assert (config / "registry/projects.yaml").read_bytes() == before[1]
    assert source_preservation_facts(workspace) == source


def test_single_conversion_stale_source_proposal_refuses_before_movement(tmp_path: Path) -> None:
    config, workspace, args = single_conversion_fixture(tmp_path, 4)
    proposed = json.loads(run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run").stdout)
    (workspace / "new-unclassified.txt").touch()
    args.extend(["--source-owned-entry", "new-unclassified.txt"])
    result = run_wb(config, "migrate-control-plane", str(workspace), *args, "--apply", "--accepted-proposal-id", proposed["migration"]["proposal_id"])
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROPOSAL_STALE"
    assert (workspace / ".git").is_dir()
    assert not (workspace / "source-main").exists()


def test_single_conversion_proposal_ignores_index_cache_but_binds_staging(tmp_path: Path) -> None:
    config, workspace, args = single_conversion_fixture(tmp_path, 4)
    (workspace / ".gitignore").touch()
    first = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert first.returncode == 0, first.stdout + first.stderr
    proposal_id = json.loads(first.stdout)["migration"]["proposal_id"]
    index_entries = git(workspace, "ls-files", "--stage", "-z")
    git(workspace, "status", "--porcelain=v1")  # refreshes only the cache of unchanged entries
    second = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert second.returncode == 0, second.stdout + second.stderr
    assert git(workspace, "ls-files", "--stage", "-z") == index_entries
    assert json.loads(second.stdout)["migration"]["proposal_id"] == proposal_id
    git(workspace, "add", "README.md")
    assert git(workspace, "ls-files", "--stage", "-z") != index_entries
    stale = run_wb(config, "migrate-control-plane", str(workspace), *args, "--apply", "--accepted-proposal-id", proposal_id)
    assert json.loads(stale.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROPOSAL_STALE"
    assert not (workspace / "source-main").exists()


def test_single_conversion_inverts_interrupted_moves_and_can_retry(tmp_path: Path, monkeypatch) -> None:
    from control_plane import _single_conversion_proposal, _apply_single_conversion
    config, workspace, args = single_conversion_fixture(tmp_path)
    workspace = workspace.resolve()
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    before = source_preservation_facts(workspace)
    proposal = _single_conversion_proposal(workspace, (workspace / ".work-bundle/project.yaml").read_text(), source_owned=args[5::2], retained_entries=["script"], member_name="source-main")
    original = Path.rename
    def interrupt(path: Path, destination: Path):
        if path == workspace / "README.md":
            raise KeyboardInterrupt()
        return original(path, destination)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupt)
        with pytest.raises(ControlPlaneError) as observed:
            _apply_single_conversion(workspace, proposal)
        assert observed.value.code == "WB_CONTROL_PLANE_CONVERSION_FAILED"
        assert observed.value.details["partial_moves"] == []
    assert source_preservation_facts(workspace) == before
    assert not (workspace / "source-main").exists()
    result = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    fresh = json.loads(result.stdout)["migration"]["proposal_id"]
    result = run_wb(config, "migrate-control-plane", str(workspace), *args, "--apply", "--accepted-proposal-id", fresh)
    assert result.returncode == 0, result.stdout + result.stderr
    assert source_preservation_facts(workspace / "source-main") == before


def test_single_conversion_interrupt_after_metadata_publication_rolls_back(tmp_path: Path, monkeypatch) -> None:
    import control_plane
    config, workspace, args = single_conversion_fixture(tmp_path)
    workspace = workspace.resolve()
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    metadata, registry = workspace / ".work-bundle/project.yaml", config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes(), source_preservation_facts(workspace)
    proposal = control_plane._single_conversion_proposal(workspace, metadata.read_text(), source_owned=args[5::2], retained_entries=["script"])
    original = control_plane._atomic_write
    def interrupted(path: Path, text: str):
        if path == registry:
            assert yaml.safe_load(metadata.read_text())["workspace"]["mode"] == "multi-repository"
            raise KeyboardInterrupt()
        return original(path, text)
    with monkeypatch.context() as patch:
        patch.setattr(control_plane, "_atomic_write", interrupted)
        with pytest.raises(ControlPlaneError) as observed:
            control_plane._apply_single_conversion(workspace, proposal)
        assert observed.value.code == "WB_CONTROL_PLANE_CONVERSION_FAILED"
        assert observed.value.details["partial_moves"] == []
    assert metadata.read_bytes() == before[0]
    assert registry.read_bytes() == before[1]
    assert source_preservation_facts(workspace) == before[2]
    assert not (workspace / "source-main").exists()


def test_single_conversion_reports_exact_failed_inverse_and_refuses_retry_collision(tmp_path: Path, monkeypatch) -> None:
    import control_plane
    config, workspace, args = single_conversion_fixture(tmp_path)
    workspace = workspace.resolve()
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    metadata, registry = workspace / ".work-bundle/project.yaml", config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes()
    proposal = control_plane._single_conversion_proposal(workspace, metadata.read_text(), source_owned=args[5::2], retained_entries=["script"])
    original = Path.rename
    member = workspace / "source-main"
    def fail_move_and_inverse(path: Path, destination: Path):
        if path in {workspace / "README.md", member / ".gitignore"}:
            raise OSError("injected owned move failure")
        return original(path, destination)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_move_and_inverse)
        with pytest.raises(ControlPlaneError) as observed:
            control_plane._apply_single_conversion(workspace, proposal)
        assert observed.value.code == "WB_CONTROL_PLANE_CONVERSION_PARTIAL"
        assert observed.value.details["partial_moves"] == [{"from": str(workspace / ".gitignore"), "to": str(member / ".gitignore")}]
        assert observed.value.details["changed_files"] == [str(member / ".gitignore")]
    assert (member / ".gitignore").is_file()
    assert (workspace / ".git").is_dir()
    assert metadata.read_bytes() == before[0]
    assert registry.read_bytes() == before[1]
    retry = run_wb(config, "migrate-control-plane", str(workspace), *args, "--dry-run")
    assert json.loads(retry.stdout)["failure_code"] == "WB_CONTROL_PLANE_MEMBER_COLLISION"


def test_single_conversion_refuses_explicit_custom_active_execution_binding(tmp_path: Path, monkeypatch) -> None:
    from execution_workspace import register_existing
    config, workspace, args = single_conversion_fixture(tmp_path, 4)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_CONFIG_ROOT", str(config))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    workspace_id = yaml.safe_load((workspace / ".work-bundle/project.yaml").read_text())["workspace"]["id"]
    runtime = tmp_path / "custom-execution-root"
    git(workspace, "checkout", "-qb", "fixture-work")
    metadata = workspace / ".work-bundle/project.yaml"
    historical_metadata = metadata.read_bytes()
    # Establish an existing resource before exposing historical layout metadata;
    # new execution on that noncanonical layout is correctly refused today.
    metadata.unlink()
    try:
        register_existing(workspace, workspace_id=workspace_id, execution_id="active", repository_id="source-main", created_for="synthetic active work", owner="user", runtime_root=runtime)
    finally:
        metadata.write_bytes(historical_metadata)
    before = source_preservation_facts(workspace)
    result = run_wb(config, "migrate-control-plane", str(workspace), *args, "--execution-runtime-root", str(runtime), "--dry-run")
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_ACTIVE_EXECUTION_BINDING"
    assert source_preservation_facts(workspace) == before
    assert metadata.read_bytes() == historical_metadata
    assert not (workspace / "source-main").exists()


@pytest.mark.parametrize("mode", ["single-repository", "composite"])
def test_doctor_projects_actual_layout_facts_and_scoped_guidance(tmp_path: Path, mode: str) -> None:
    config, workspace, _ = single_conversion_fixture(tmp_path, 4)
    metadata = workspace / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text())
    if mode == "composite":
        document["workspace"]["mode"] = mode
        other = dict(document["source_repositories"][0])
        other.update({"id": "other", "workspace_binding": {"type": "member", "name": "other", "path": "other"}})
        document["source_repositories"].append(other)
        metadata.write_text(yaml.safe_dump(document))
    before = metadata.read_bytes(), (config / "registry/projects.yaml").read_bytes()
    for command in ("doctor-workspace", "doctor-project"):
        result = run_wb(config, command, str(workspace), "--repair")
        assert result.returncode == 1
        diagnostic = json.loads(result.stdout)["diagnostics"][0]
        assert diagnostic["reason"]
        assert diagnostic["declared_mode"] == mode
        root = diagnostic["roots"][0]
        assert set(root) == {"repository_id", "declared_root", "actual_root"}
        assert root["repository_id"] == "source-main"
        assert root["declared_root"] == str(workspace.resolve())
        assert Path(root["actual_root"]).resolve() == workspace.resolve()
        assert diagnostic["required_command"] == ("migrate-control-plane" if mode == "single-repository" else None)
    assert metadata.read_bytes() == before[0]
    assert (config / "registry/projects.yaml").read_bytes() == before[1]


def test_single_repository_migration_refuses_tracked_retained_script_and_preserves_agents(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_single_workspace(tmp_path, tracked_agents=True)
    agents_before = (workspace / "AGENTS.md").read_bytes()
    index_before = (workspace / ".git/index").read_bytes()
    metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()

    for action in ("--dry-run", "--apply"):
        result = run_wb(config, "migrate-control-plane", str(workspace), "--retained-entry", "script", action)
        assert result.returncode == 1, result.stdout + result.stderr
        assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_RETAINED_RESOURCE_TRACKED"
        assert json.loads(result.stdout)["conflicting_paths"] == ["script/index.yaml"]
    assert (workspace / "AGENTS.md").read_bytes() == agents_before
    assert (workspace / ".git/index").read_bytes() == index_before
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == metadata_before


def test_one_member_init_creates_workspace_resources(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    remote, _, _ = make_remote(tmp_path / "source-fixture", "source")

    workspace = tmp_path / "workspace"
    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--mode",
        "multi-repository",
        "--slug",
        "single-demo",
        "--repository",
        f"source-main={remote}",
        "--apply",
    )

    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert (workspace / "script/index.yaml").read_text(encoding="utf-8") == SCRIPT_INDEX_TEMPLATE
    credential_file = workspace / "credentials/credentials.yaml"
    assert credential_file.read_text(encoding="utf-8") == CREDENTIAL_TEMPLATE
    assert_mode_if_supported(credential_file.parent, 0o700)
    assert_mode_if_supported(credential_file, 0o600)
    orchestration = workspace / ".work-bundle/orchestration"
    for current in (
        "spec/active",
        "spec/archived",
        "plan/active",
        "plan/archived",
        "result/executor/active",
        "result/executor/reviewed",
        "result/executor/superseded",
        "result/executor/archived",
        "result/accepted/active",
        "result/accepted/superseded",
        "result/accepted/archived",
        "review/implementation/active",
        "review/implementation/superseded",
        "review/implementation/archived",
        "review/final/active",
        "review/final/archived",
    ):
        assert (orchestration / current).is_dir()


def test_one_member_init_preserves_workspace_resources(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    remote, source, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    script_index = workspace / "script/index.yaml"
    credential_file = workspace / "credentials/credentials.yaml"
    script_index.parent.mkdir(parents=True)
    script_index.write_text(SCRIPT_INDEX_TEMPLATE + "# preserve-script\n", encoding="utf-8")
    credential_file.parent.mkdir(parents=True)
    credential_file.write_text(CREDENTIAL_TEMPLATE + "# preserve-credential\n", encoding="utf-8")
    script_before = script_index.read_bytes()
    credential_before = credential_file.read_bytes()
    exclude = source / ".git/info/exclude"
    exclude.write_text("# preserve-existing-exclude\n", encoding="utf-8")

    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--mode",
        "multi-repository",
        "--slug",
        "single-demo",
        "--repository",
        f"source-main={remote}",
        "--apply",
    )

    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert script_index.read_bytes() == script_before
    assert credential_file.read_bytes() == credential_before
    assert_mode_if_supported(credential_file.parent, 0o700)
    assert_mode_if_supported(credential_file, 0o600)
    exclude_text = exclude.read_text(encoding="utf-8")
    assert "# preserve-existing-exclude" in exclude_text
    assert exclude_text == "# preserve-existing-exclude\n"
    metadata = (workspace / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    assert "workspace_root:" not in metadata
    assert "project_root:" not in metadata
    assert "git_control_root:" not in metadata
    assert not (workspace / ".git").exists()
    new_utility = workspace / "script/new-utility.py"
    new_utility.write_text("print('visible')\n", encoding="utf-8")
    assert git(source, "status", "--porcelain=v1", "--untracked-files=all") == ""


def test_one_member_attach_creates_resources_without_topology_drift(tmp_path: Path) -> None:
    config_a, workspace, _, _ = init_one_member_v4(tmp_path / "fixture")
    (workspace / "script/index.yaml").unlink()
    (workspace / "credentials/credentials.yaml").unlink()
    script_index = workspace / "script/index.yaml"
    credential_file = workspace / "credentials/credentials.yaml"
    assert not script_index.exists()
    assert not credential_file.exists()

    config_b = config_root(tmp_path / "config-b")
    attached = run_wb(config_b, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    assert script_index.read_text(encoding="utf-8") == SCRIPT_INDEX_TEMPLATE
    assert credential_file.read_text(encoding="utf-8") == CREDENTIAL_TEMPLATE
    assert_mode_if_supported(credential_file.parent, 0o700)
    assert_mode_if_supported(credential_file, 0o600)
    assert not (workspace / ".git").exists()
    doctor = run_wb(config_b, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    assert json.loads(doctor.stdout)["portable"]["failures"] == []


def test_one_member_fresh_attach_materializes_source_into_workspace_root(tmp_path: Path) -> None:
    config_a, workspace_a, source_remote, _ = init_one_member_v4(tmp_path / "source-fixture")
    control_remote = tmp_path / "control-plane.git"
    subprocess.run(["git", "init", "--bare", "-q", str(control_remote)], check=True)
    published = run_wb(
        config_a,
        "publish-control-plane",
        str(workspace_a),
        "--remote",
        str(control_remote),
        "--apply",
    )
    assert published.returncode == 0, published.stdout + published.stderr
    subprocess.run(["git", "-C", str(control_remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)

    workspace_b = tmp_path / "device-b/workspace"
    workspace_b.mkdir(parents=True)
    subprocess.run(
        ["git", "clone", "-q", "--", str(control_remote), str(workspace_b / ".work-bundle")],
        check=True,
    )
    control_head = git(workspace_b / ".work-bundle", "rev-parse", "HEAD")
    config_b = config_root(tmp_path / "device-b-config")
    attached = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    data = json.loads(attached.stdout)
    assert data["execution_ready"] is True
    assert data["repositories"][0]["state"] == "materialized-managed"
    assert (workspace_b / "source-main/README.md").is_file()
    assert not (workspace_b / ".git").exists()
    assert git(workspace_b / "source-main", "remote", "get-url", "origin") == str(source_remote)
    assert git(workspace_b / "source-main", "status", "--porcelain=v1", "--untracked-files=all") == ""
    assert git(workspace_b / ".work-bundle", "rev-parse", "HEAD") == control_head
    registry = (config_b / "registry/projects.yaml").read_text(encoding="utf-8")
    assert f"project_root: {workspace_b}" in registry
    preflight = run_orch(config_b, "repository-preflight", "--project-root", str(workspace_b / "source-main"))
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    repositories = json.loads(preflight.stdout)["repository_preflight"]["repositories"]
    assert [row["path"] for row in repositories] == [str((workspace_b / "source-main").resolve())]
    control_change = workspace_b / ".work-bundle/knowledge/notes/device-b.md"
    control_change.parent.mkdir(parents=True, exist_ok=True)
    control_change.write_text("control-only change\n", encoding="utf-8")
    assert git(workspace_b / "source-main", "status", "--porcelain=v1", "--untracked-files=all") == ""
    control_status = git(workspace_b / ".work-bundle", "status", "--porcelain=v1", "--untracked-files=all")
    assert "knowledge/notes/device-b.md" in control_status
    (workspace_b / "source-main/README.md").write_text("# source-only change\n", encoding="utf-8")
    assert git(workspace_b / ".work-bundle", "status", "--porcelain=v1", "--untracked-files=all") == control_status


def test_one_member_attach_adopts_compatible_existing_root_and_rejects_conflict(tmp_path: Path) -> None:
    config_a, workspace, _, _ = init_one_member_v4(tmp_path / "fixture")
    portable_before = (workspace / ".work-bundle/project.yaml").read_bytes()
    config_b = config_root(tmp_path / "device-b")

    adopted = run_wb(config_b, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    assert json.loads(adopted.stdout)["repositories"][0]["state"] == "compatible-existing"
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == portable_before
    assert f"project_root: {workspace}" in (config_b / "registry/projects.yaml").read_text(encoding="utf-8")

    original_remote = git(workspace / "source-main", "remote", "get-url", "origin")
    conflicting_remote = tmp_path / "conflicting.git"
    subprocess.run(["git", "init", "--bare", "-q", str(conflicting_remote)], check=True)
    git(workspace / "source-main", "remote", "set-url", "origin", str(conflicting_remote))
    config_c = config_root(tmp_path / "device-c")
    rejected = run_wb(config_c, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"
    assert git(workspace / "source-main", "remote", "get-url", "origin") == str(conflicting_remote)
    assert original_remote != str(conflicting_remote)


def test_one_member_failed_clone_preserves_control_and_user_content(tmp_path: Path) -> None:
    config_a, workspace_a, _, _ = init_one_member_v4(tmp_path / "source-fixture")
    control_remote = tmp_path / "control-plane.git"
    subprocess.run(["git", "init", "--bare", "-q", str(control_remote)], check=True)
    published = run_wb(config_a, "publish-control-plane", str(workspace_a), "--remote", str(control_remote), "--apply")
    assert published.returncode == 0, published.stdout + published.stderr
    subprocess.run(["git", "-C", str(control_remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)

    workspace_b = tmp_path / "device-b/workspace"
    workspace_b.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", "--", str(control_remote), str(workspace_b / ".work-bundle")], check=True)
    metadata = workspace_b / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    document["source_repositories"][0]["remote"]["canonical"] = str(tmp_path / "missing-source.git")
    metadata.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    marker = workspace_b / ".work-bundle/knowledge/notes/marker.md"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("preserve me\n", encoding="utf-8")
    config_b = config_root(tmp_path / "device-b-config")

    attached = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert attached.returncode == 1
    assert json.loads(attached.stdout)["failure_code"] == "WB_CONTROL_PLANE_MATERIALIZATION_FAILED"
    assert not (workspace_b / "source-main/.git").exists()
    assert marker.read_text(encoding="utf-8") == "preserve me\n"
    assert not (workspace_b / "source-main/README.md").exists()
    assert "device_bindings:" not in (config_b / "registry/projects.yaml").read_text(encoding="utf-8")


def test_one_member_fresh_attach_dry_run_reports_absent_without_remote_conflict(tmp_path: Path) -> None:
    config_a, workspace_a, _, _ = init_one_member_v4(tmp_path / "source-fixture")
    workspace_b = tmp_path / "device-b/workspace"
    (workspace_b / ".work-bundle").mkdir(parents=True)
    (workspace_b / ".work-bundle/project.yaml").write_bytes(
        (workspace_a / ".work-bundle/project.yaml").read_bytes()
    )
    shutil.copytree(workspace_a / ".work-bundle/perspective", workspace_b / ".work-bundle/perspective")
    config_b = config_root(tmp_path / "device-b-config")

    proposed = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--dry-run")
    assert proposed.returncode == 0, proposed.stdout + proposed.stderr
    data = json.loads(proposed.stdout)
    assert data["portable_status"] == "passed"
    assert data["repositories"][0]["state"] == "absent"
    assert data["execution_ready"] is False
    assert not (workspace_b / "source-main/.git").exists()


def test_one_member_post_checkout_failure_rolls_back_entire_root_materialization(tmp_path: Path) -> None:
    config_a, workspace_a, _, _ = init_one_member_v4(tmp_path / "source-fixture")
    workspace_b = tmp_path / "device-b/workspace"
    control_b = workspace_b / ".work-bundle"
    control_b.mkdir(parents=True)
    (control_b / "project.yaml").write_bytes((workspace_a / ".work-bundle/project.yaml").read_bytes())
    shutil.copytree(workspace_a / ".work-bundle/perspective", control_b / "perspective")
    marker = control_b / "knowledge/notes/marker.md"
    marker.parent.mkdir(parents=True)
    marker.write_text("preserve me\n", encoding="utf-8")
    config_b = config_root(tmp_path / "device-b-config")
    bootstrap = config_b / "bootstrap.yaml"
    bootstrap.write_text(
        bootstrap.read_text(encoding="utf-8").replace(str(REPO_ROOT), str(tmp_path / "missing-toolkit")),
        encoding="utf-8",
    )

    attached = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert attached.returncode == 1
    assert json.loads(attached.stdout)["failure_code"] == "WB_CONTROL_PLANE_AGENTS_REFERENCE_MISSING"
    assert not (workspace_b / "source-main/.git").exists()
    assert not (workspace_b / "source-main/README.md").exists()
    assert marker.read_text(encoding="utf-8") == "preserve me\n"
    assert "device_bindings:" not in (config_b / "registry/projects.yaml").read_text(encoding="utf-8")


def test_single_repository_migration_rejects_source_owned_control_plane(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_single_workspace(tmp_path)
    git(workspace, "add", "-f", ".work-bundle/project.yaml")
    git(workspace, "commit", "-q", "-m", "incorrectly track control plane")

    blocked = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_SOURCE_TRACKS_CONTROL_PLANE"


def test_attach_reconstructs_distinct_device_binding_without_portable_diff(tmp_path: Path) -> None:
    config_a = config_root(tmp_path / "device-a")
    workspace_a, _, _ = make_v3_workspace(tmp_path / "origin-fixture")
    migrate(config_a, workspace_a)
    adopt_fixture_working_branch(config_a, workspace_a)
    portable = (workspace_a / ".work-bundle/project.yaml").read_bytes()

    workspace_b = tmp_path / "device-b/workspace-renamed"
    control_b = workspace_b / ".work-bundle"
    control_b.mkdir(parents=True)
    (control_b / "project.yaml").write_bytes(portable)
    (control_b / "knowledge").mkdir()
    config_b = config_root(tmp_path / "device-b-config")
    attached = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    data = json.loads(attached.stdout)
    assert data["portable_status"] == "passed"
    assert data["execution_ready"] is True
    assert data["repositories"][0]["state"] == "materialized-managed"
    assert (control_b / "project.yaml").read_bytes() == portable
    assert str(workspace_b) in (config_b / "registry/projects.yaml").read_text(encoding="utf-8")
    assert (workspace_b / "script/index.yaml").is_file()
    credential = workspace_b / "credentials/credentials.yaml"
    assert credential.is_file()
    assert_mode_if_supported(credential, 0o600)
    agents = (workspace_b / "AGENTS.md").read_text(encoding="utf-8")
    assert agents == (REPO_ROOT / "references/assets/template/AGENTS.md").read_text(encoding="utf-8")


def test_attach_adopts_only_matching_remote_and_detach_is_local_only(tmp_path: Path) -> None:
    config_a = config_root(tmp_path / "device-a")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config_a, workspace)
    portable_before = (workspace / ".work-bundle/project.yaml").read_bytes()
    config_b = config_root(tmp_path / "device-b")

    _, compatible, _ = make_remote(tmp_path / "matching", "compatible")
    git(compatible, "remote", "set-url", "origin", str(remote))
    contained_compatible = workspace / "source-main"
    place_fixture_checkout(workspace, compatible)
    compatible = contained_compatible
    attached = run_wb(
        config_b,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--repository-path",
        f"source-main={compatible}",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    assert json.loads(attached.stdout)["repositories"][0]["state"] == "compatible-existing"

    _, conflict, _ = make_remote(tmp_path / "conflict", "wrong")
    git(compatible, "remote", "set-url", "origin", str(conflict.parent / "wrong.git"))
    rejected = run_wb(
        config_b,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--repository-path",
        f"source-main={compatible}",
        "--apply",
    )
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"

    detached = run_wb(config_b, "detach-workspace", str(workspace), "--apply")
    assert detached.returncode == 0
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == portable_before
    assert str(workspace) not in (config_b / "registry/projects.yaml").read_text(encoding="utf-8")


def test_doctor_reports_portable_local_and_readiness_layers(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, _ = make_v3_workspace(tmp_path)
    contain_v3_checkout(workspace)
    migrate(config, workspace)
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    data = json.loads(doctor.stdout)
    assert data["portable"]["status"] == "passed"
    assert data["local_binding"]["status"] == "passed"
    assert data["execution_readiness"]["status"] in {"passed", "not-ready"}


def test_orchestration_preflight_resolves_v4_local_binding(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    _, checkout, _ = make_remote(tmp_path / "attached", "checkout")
    git(checkout, "remote", "set-url", "origin", str(remote))
    contained_checkout = workspace / "source-main"
    place_fixture_checkout(workspace, checkout)
    checkout = contained_checkout
    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--repository-path",
        f"source-main={checkout}",
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr

    preflight = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    repositories = json.loads(preflight.stdout)["repository_preflight"]["repositories"]
    assert [row["path"] for row in repositories] == [str(checkout.resolve())]
    assert repositories[0]["metadata"]["repository_id"] == "source-main"


def test_v4_attach_doctor_and_preflight_share_bootstrap_resolved_registry(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    custom_registry = config / "custom/device-bindings.yaml"
    custom_registry.parent.mkdir(parents=True)
    custom_registry.write_text("projects: []\n", encoding="utf-8")
    bootstrap = config / "bootstrap.yaml"
    bootstrap.write_text(
        bootstrap.read_text(encoding="utf-8").replace(
            'project_registry: "$work_bundle_config_root/registry/projects.yaml"',
            'project_registry: "$work_bundle_config_root/custom/device-bindings.yaml"',
        ),
        encoding="utf-8",
    )
    default_registry = config / "registry/projects.yaml"
    default_before = default_registry.read_bytes()
    remote, _, _ = make_remote(tmp_path / "source-fixture", "source-main")
    workspace = tmp_path / "workspace"

    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--mode",
        "multi-repository",
        "--slug",
        "custom-registry",
        "--repository",
        f"source-main={remote}",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    attached = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    preflight = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr

    registry_text = custom_registry.read_text(encoding="utf-8")
    workspace_id = json.loads(initialized.stdout)["workspace_id"]
    assert workspace_id in registry_text
    assert str((workspace / "source-main").resolve()) in registry_text
    assert default_registry.read_bytes() == default_before
    repositories = json.loads(preflight.stdout)["repository_preflight"]["repositories"]
    assert [row["path"] for row in repositories] == [str((workspace / "source-main").resolve())]
    assert repositories[0]["metadata"]["baseline_status"] == "local-observation"


def test_multi_attach_remote_conflict_rolls_back_only_created_members(tmp_path: Path) -> None:
    remote_a, _, _ = make_remote(tmp_path / "remote-a", "repo-a")
    remote_b, _, _ = make_remote(tmp_path / "remote-b", "repo-b")
    workspace, metadata_before = portable_multi_workspace(
        tmp_path / "portable", [("repo-a", remote_a), ("repo-b", remote_b)]
    )
    config = config_root(tmp_path / "device-config")
    wrong_remote, _, _ = make_remote(tmp_path / "existing", "existing-b")
    existing = workspace / "repo-b"
    subprocess.run(["git", "clone", str(wrong_remote), str(existing)], check=True, capture_output=True)
    existing_head = git(existing, "rev-parse", "HEAD")

    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "missing",
        "--apply",
    )

    assert attached.returncode == 1
    assert json.loads(attached.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"
    assert not (workspace / "repo-a").exists()
    assert existing.is_dir()
    assert git(existing, "rev-parse", "HEAD") == existing_head
    assert git(existing, "remote", "get-url", "origin") == str(wrong_remote)
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == metadata_before
    assert (workspace / ".work-bundle/knowledge/notes/control-marker.md").read_text(encoding="utf-8") == "control plane preserved\n"
    assert "device_bindings:" not in (config / "registry/projects.yaml").read_text(encoding="utf-8")




def test_multi_attach_registry_publication_failure_rolls_back_created_members(tmp_path: Path) -> None:
    remote_a, _, _ = make_remote(tmp_path / "remote-a", "repo-a")
    remote_b, _, _ = make_remote(tmp_path / "remote-b", "repo-b")
    workspace, metadata_before = portable_multi_workspace(
        tmp_path / "portable", [("repo-a", remote_a), ("repo-b", remote_b)]
    )
    config = config_root(tmp_path / "device-config")
    blocked_parent = config / "blocked-registry"
    blocked_parent.write_text("not a directory\n", encoding="utf-8")
    bootstrap = config / "bootstrap.yaml"
    bootstrap.write_text(
        bootstrap.read_text(encoding="utf-8").replace(
            'project_registry: "$work_bundle_config_root/registry/projects.yaml"',
            'project_registry: "$work_bundle_config_root/blocked-registry/projects.yaml"',
        ),
        encoding="utf-8",
    )
    default_registry = config / "registry/projects.yaml"
    default_before = default_registry.read_bytes()

    attached = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")

    assert attached.returncode == 1
    assert json.loads(attached.stdout)["failure_code"] == "WB_CONTROL_PLANE_TRANSACTION_FAILED"
    assert not (workspace / "repo-a").exists()
    assert not (workspace / "repo-b").exists()
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == metadata_before
    assert (workspace / ".work-bundle/knowledge/notes/control-marker.md").is_file()
    assert default_registry.read_bytes() == default_before


def test_doctor_repair_preserves_existing_and_unknown_local_binding_fields(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    _, checkout, _ = make_remote(tmp_path / "attached", "checkout")
    git(checkout, "remote", "set-url", "origin", str(remote))
    contained_checkout = workspace / "source-main"
    place_fixture_checkout(workspace, checkout)
    checkout = contained_checkout
    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--repository-path",
        f"source-main={checkout}",
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    registry = config / "registry/projects.yaml"
    registry_text = registry.read_text(encoding="utf-8")
    registry_text = registry_text.replace("    repositories:\n", "    device_label: keep-me\n    repositories:\n")
    registry_text = registry_text.replace("    repositories:\n", "    custom_nested:\n      values: [one, two]\n    repositories:\n")
    registry_text = registry_text.replace(
        "        git_common_dir:", "        custom_observation: keep-repo\n        git_common_dir:"
    )
    registry.write_text(registry_text, encoding="utf-8")

    repaired = run_wb(config, "doctor-workspace", str(workspace), "--repair")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    after = registry.read_text(encoding="utf-8")
    assert "device_label: keep-me" in after
    assert "custom_nested:" in after
    assert "values:" in after
    assert "custom_observation: keep-repo" in after
    assert str(checkout.resolve()) in after


def test_doctor_workspace_repair_does_not_create_script_index(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, _, _ = make_v3_workspace(tmp_path / "fixture")
    contain_v3_checkout(workspace)
    migrate(config, workspace)
    script_index = workspace / "script/index.yaml"
    script_index.unlink(missing_ok=True)

    repaired = run_wb(config, "doctor-workspace", str(workspace), "--repair")

    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert not script_index.exists()
    assert (workspace / "credentials/credentials.yaml").is_file()


def test_attach_rejects_second_active_materialization_on_same_device(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace_a, _, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace_a)
    workspace_b = tmp_path / "second/workspace"
    (workspace_b / ".work-bundle").mkdir(parents=True)
    (workspace_b / ".work-bundle/project.yaml").write_bytes(
        (workspace_a / ".work-bundle/project.yaml").read_bytes()
    )
    blocked = run_wb(config, "attach-workspace", str(workspace_b), "--materialize", "none", "--apply")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_DUPLICATE_MATERIALIZATION"


def test_init_and_publish_control_plane_lifecycle(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    control_remote = tmp_path / "control-plane.git"
    subprocess.run(["git", "init", "--bare", "-q", str(control_remote)], check=True)
    workspace = tmp_path / "portable-workspace"

    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "portable-demo",
        "--repository",
        f"source-main={source_remote}",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert "metadata_version: 4" in (workspace / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    assert not (workspace / ".git").exists()

    published = run_wb(
        config,
        "publish-control-plane",
        str(workspace),
        "--remote",
        str(control_remote),
        "--apply",
    )
    assert published.returncode == 0, published.stdout + published.stderr
    assert (workspace / ".work-bundle/.git").is_dir()
    assert git(workspace / ".work-bundle", "remote", "get-url", "origin") == str(control_remote)
    assert git(workspace / ".work-bundle", "status", "--short") == ""
    assert git(workspace / ".work-bundle", "rev-parse", "HEAD")


def test_migration_rejects_tracked_protected_control_plane_paths(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, _, _ = make_v3_workspace(tmp_path / "fixture")
    git(workspace / "source-main", "status", "--short")
    subprocess.run(["git", "init", "-q", "-b", "main", str(workspace)], check=True)
    git(workspace, "config", "user.email", "test@example.com")
    git(workspace, "config", "user.name", "Test")
    runtime_file = workspace / ".work-bundle/runtime/should-not-track.txt"
    runtime_file.parent.mkdir(parents=True)
    runtime_file.write_text("local\n", encoding="utf-8")
    git(workspace, "add", "-f", ".work-bundle/runtime/should-not-track.txt")
    git(workspace, "commit", "-q", "-m", "track protected path")
    blocked = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED"


@pytest.mark.parametrize("control_is_root", [True, False])
def test_protected_tracking_distinguishes_retained_history_from_live_state(
    tmp_path: Path, control_is_root: bool
) -> None:
    workspace = tmp_path / "workspace"
    control = workspace / ".work-bundle"
    control.mkdir(parents=True)
    top = control if control_is_root else workspace
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    retained = [
        "orchestration/execution-state/archived/baseline.json",
        "orchestration/execution-state/archived/note.md",
    ]
    protected = [
        "orchestration/execution-state/live.json",
        "orchestration/execution-state/active/baseline.json",
        "orchestration/execution-state/archived-copy/baseline.json",
        "orchestration/execution-state/archived/unsafe.secret",
        "orchestration/execution-state/archived/unsafe.key",
        "orchestration/execution-state/archived/unsafe.pem",
        "orchestration/execution-state/archived/unsafe.log",
        "orchestration/execution-state/archived/.env",
        "runtime/archived/baseline.json",
        "git/archived/state.json",
        "credentials/archived/synthetic.yaml",
    ]
    for relative in retained + protected:
        target = control / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"synthetic fixture\n")
        git(top, "add", "-f", str(target))
    assert _protected_tracked_paths(workspace) == sorted(protected)
    assert all((control / relative).read_bytes() == b"synthetic fixture\n" for relative in retained)


def test_attach_refreshes_observation_while_preserving_tracked_archived_history(tmp_path: Path) -> None:
    remote, _, _ = make_remote(tmp_path / "remote", "source")
    workspace, portable = portable_multi_workspace(tmp_path / "fixture", [("source-main", remote)])
    config = config_root(tmp_path / "attached-config")
    control = workspace / ".work-bundle"
    subprocess.run(["git", "init", "-q", "-b", "main", str(control)], check=True)
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    relative = "orchestration/execution-state/archived/baseline.json"
    retained = control / relative
    retained.parent.mkdir(parents=True, exist_ok=True)
    retained.write_bytes(b'{"historical":true}\n')
    before = retained.read_bytes()
    git(control, "add", "-f", relative)
    git(control, "commit", "-q", "-m", "retain historical baseline")
    control_head = git(control, "rev-parse", "HEAD")
    attached = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    source = workspace / "source-main"
    git(source, "config", "user.email", "test@example.com")
    git(source, "config", "user.name", "Test")
    (source / "README.md").write_text("new accepted source\n", encoding="utf-8")
    git(source, "add", "README.md")
    git(source, "commit", "-q", "-m", "accepted source change")
    head = git(source, "rev-parse", "HEAD")
    registry = config / "registry/projects.yaml"
    registry_before = registry.read_bytes()
    preview = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--dry-run")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert registry.read_bytes() == registry_before
    refreshed = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert refreshed.returncode == 0, refreshed.stdout + refreshed.stderr
    workspace_id = yaml.safe_load(portable)["workspace"]["id"]
    observed = yaml.safe_load(registry.read_text(encoding="utf-8"))["device_bindings"][workspace_id]
    assert observed["repositories"]["source-main"]["observed_head"] == head
    assert retained.read_bytes() == before
    assert git(control, "rev-parse", "HEAD") == control_head
    assert git(control, "ls-files", relative) == relative
    assert (control / "project.yaml").read_bytes() == portable


def test_orchestration_blocks_when_current_local_head_outgrows_device_observation(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    _, checkout, _ = make_remote(tmp_path / "attached", "checkout")
    git(checkout, "remote", "set-url", "origin", str(remote))
    contained_checkout = workspace / "source-main"
    place_fixture_checkout(workspace, checkout)
    checkout = contained_checkout
    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--repository-path",
        f"source-main={checkout}",
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0
    registry = config / "registry/projects.yaml"
    before = registry.read_text(encoding="utf-8")
    (checkout / "later.txt").write_text("later\n", encoding="utf-8")
    git(checkout, "add", "later.txt")
    git(checkout, "commit", "-q", "-m", "later local commit")
    preflight = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    payload = json.loads(preflight.stdout)["repository_preflight"]
    row = payload["repositories"][0]
    assert payload["status"] == "blocked"
    assert row["status"] == "stale-observation"
    assert row["failure_code"] == "WB_REPOSITORY_OBSERVATION_STALE"
    assert row["metadata"]["commit_status"] == "stale"
    assert row["metadata"]["observation_head_status"] == "stale"
    assert registry.read_text(encoding="utf-8") == before


def test_attach_materializes_missing_repository_idempotently_without_portable_mutation(tmp_path: Path) -> None:
    config_a = config_root(tmp_path / "config-a")
    workspace_a, _, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config_a, workspace_a)
    adopt_fixture_working_branch(config_a, workspace_a)
    portable = (workspace_a / ".work-bundle/project.yaml").read_bytes()
    workspace_b = tmp_path / "device-b/workspace"
    (workspace_b / ".work-bundle").mkdir(parents=True)
    (workspace_b / ".work-bundle/project.yaml").write_bytes(portable)
    config_b = config_root(tmp_path / "config-b")
    first = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert first.returncode == 0, first.stdout + first.stderr
    assert json.loads(first.stdout)["repositories"][0]["state"] == "materialized-managed"
    second = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert second.returncode == 0, second.stdout + second.stderr
    assert (workspace_b / ".work-bundle/project.yaml").read_bytes() == portable


def test_optional_remote_only_repository_is_portable_valid_and_ready(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    remote, _, _ = make_remote(tmp_path / "source-fixture", "optional")
    workspace = tmp_path / "workspace"
    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "optional-demo",
        "--optional-repository",
        f"optional-main={remote}",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    attached = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    data = json.loads(attached.stdout)
    assert data["repositories"][0] == {"id": "optional-main", "required": False, "state": "absent"}
    assert data["execution_ready"] is True


def test_attach_rejects_conflicting_control_plane_origin(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    expected_control = tmp_path / "expected-control.git"
    wrong_control = tmp_path / "wrong-control.git"
    subprocess.run(["git", "init", "--bare", "-q", str(expected_control)], check=True)
    subprocess.run(["git", "init", "--bare", "-q", str(wrong_control)], check=True)
    workspace = tmp_path / "workspace"
    assert run_wb(config, "init-workspace", str(workspace), "--perspective-source", "bundled", "--perspective-id", "software-development", "--slug", "demo", "--repository", f"source-main={source_remote}", "--apply").returncode == 0
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(metadata.read_text(encoding="utf-8").replace('    remote: ""', f"    remote: {expected_control}"), encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(workspace / ".work-bundle")], check=True)
    git(workspace / ".work-bundle", "remote", "add", "origin", str(wrong_control))
    blocked = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_ORIGIN_CONFLICT"


def test_doctor_reports_deleted_bound_checkout_not_ready(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    _, checkout, _ = make_remote(tmp_path / "attached", "checkout")
    git(checkout, "remote", "set-url", "origin", str(remote))
    contained_checkout = workspace / "source-main"
    place_fixture_checkout(workspace, checkout)
    checkout = contained_checkout
    assert run_wb(config, "attach-workspace", str(workspace), "--repository-path", f"source-main={checkout}", "--materialize", "none", "--apply").returncode == 0
    checkout.rename(checkout.with_name("checkout-moved"))
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    data = json.loads(doctor.stdout)
    assert doctor.returncode == 1
    assert "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:source-main" in data["local_binding"]["failures"]
    assert data["execution_readiness"]["status"] == "not-ready"


def test_migration_rejects_metadata_checkout_remote_mismatch(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, _, _ = make_v3_workspace(tmp_path / "fixture")
    wrong_remote = tmp_path / "wrong.git"
    subprocess.run(["git", "init", "--bare", "-q", str(wrong_remote)], check=True)
    metadata = workspace / ".work-bundle/project.yaml"
    text = metadata.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^    remote: .+$", lambda _match: f"    remote: {wrong_remote}", text)
    metadata.write_text(text, encoding="utf-8")
    blocked = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"


def test_credential_bearing_remote_is_rejected_without_echo(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace = tmp_path / "workspace"
    secret_remote = "https://user:super-secret@example.com/repo.git"
    result = run_wb(config, "init-workspace", str(workspace), "--perspective-source", "bundled", "--perspective-id", "software-development", "--slug", "demo", "--repository", f"source-main={secret_remote}", "--dry-run")
    assert result.returncode == 1
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CREDENTIALS_FORBIDDEN"
    assert "super-secret" not in result.stdout + result.stderr


def test_v4_schema_rejects_duplicate_repository_ids_and_invalid_mode(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    assert run_wb(config, "init-workspace", str(workspace), "--perspective-source", "bundled", "--perspective-id", "software-development", "--slug", "demo", "--repository", f"source-main={remote}", "--apply").returncode == 0
    metadata = workspace / ".work-bundle/project.yaml"
    text = metadata.read_text(encoding="utf-8")
    duplicate = text[text.index("  - id: source-main"):text.index("agents_sync:")]
    metadata.write_text(text.replace("  mode: multi-repository", "  mode: invalid").replace("agents_sync:", duplicate + "agents_sync:", 1), encoding="utf-8")
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    failures = json.loads(doctor.stdout)["portable"]["failures"]
    assert failures == ["WB_INFRASTRUCTURE_SCHEMA_INVALID"]


def test_non_git_v3_member_migrates_with_manual_locator(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace = tmp_path / "workspace"
    local = workspace / "manual-main"
    local.mkdir(parents=True)
    control = workspace / ".work-bundle"
    control.mkdir(parents=True)
    (control / "project.yaml").write_text(
        "\n".join([
            "metadata_version: 3", f"workspace_root: {workspace}", "workspace_mode: multi-repository",
            f"project_root: {local}", "source_repositories:", "  - id: manual-main",
            f"    project_root: {local}", "    origin_id: manual-main", "    git_repository: false",
            '    remote: ""', "    checkout_kind: local-project", "",
        ]), encoding="utf-8"
    )
    proposal = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    proposal_id = json.loads(proposal.stdout)["migration"]["proposal_id"]
    applied = run_wb(config, "migrate-control-plane", str(workspace), "--apply", "--accepted-proposal-id", proposal_id)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    metadata = (control / "project.yaml").read_text(encoding="utf-8")
    assert "locator:\n      type: manual" in metadata
    assert run_wb(config, "doctor-workspace", str(workspace)).returncode == 0


def test_manual_git_member_attach_and_doctor_repair_publish_observations(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace = tmp_path / "workspace"
    local = workspace / "manual-main"
    local.mkdir(parents=True)
    control = workspace / ".work-bundle"
    control.mkdir(parents=True)
    (control / "project.yaml").write_text(
        "\n".join([
            "metadata_version: 3", f"workspace_root: {workspace}", "workspace_mode: multi-repository",
            f"project_root: {local}", "source_repositories:", "  - id: manual-main",
            f"    project_root: {local}", "    origin_id: manual-main", "    git_repository: false",
            '    remote: ""', "    checkout_kind: local-project", "",
        ]), encoding="utf-8"
    )
    proposal = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert proposal.returncode == 0, proposal.stdout + proposal.stderr
    proposal_id = json.loads(proposal.stdout)["migration"]["proposal_id"]
    applied = run_wb(
        config,
        "migrate-control-plane",
        str(workspace),
        "--apply",
        "--accepted-proposal-id",
        proposal_id,
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    portable = yaml.safe_load((control / "project.yaml").read_text(encoding="utf-8"))
    workspace_id = portable["workspace"]["id"]
    default_branch = portable["source_repositories"][0]["default_branch"]

    subprocess.run(["git", "init", "-q", "-b", default_branch, str(local)], check=True)
    git(local, "config", "user.email", "test@example.com")
    git(local, "config", "user.name", "Test")
    (local / "README.md").write_text("# manual Git member\n", encoding="utf-8")
    git(local, "add", "README.md")
    git(local, "commit", "-q", "-m", "init")
    head = git(local, "rev-parse", "HEAD")

    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--repository-path",
        f"manual-main={local}",
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    registry = yaml.safe_load((config / "registry/projects.yaml").read_text(encoding="utf-8"))
    observation = registry["device_bindings"][workspace_id]["repositories"]["manual-main"]
    assert observation["checkout_kind"] == "manual"
    assert observation["observed_branch"] == default_branch
    assert observation["observed_head"] == head
    assert observation["git_common_dir"]

    preflight = run_orch(
        config,
        "--workspace-root",
        str(workspace),
        "repository-preflight",
        "--repository",
        str(local),
    )
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    row = json.loads(preflight.stdout)["repository_preflight"]["repositories"][0]
    assert row["status"] == "clean"

    observation["git_common_dir"] = ""
    (config / "registry/projects.yaml").write_text(
        yaml.safe_dump(registry, sort_keys=False), encoding="utf-8"
    )
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    doctor_data = json.loads(doctor.stdout)
    assert doctor_data["execution_readiness"]["status"] == "not-ready"
    assert "WB_REPOSITORY_OBSERVATION_MISSING:manual-main" in doctor_data["execution_readiness"]["execution_readiness_failures"]

    observation["git_common_dir"] = "/stale/git/common-dir"
    (config / "registry/projects.yaml").write_text(
        yaml.safe_dump(registry, sort_keys=False), encoding="utf-8"
    )
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    doctor_data = json.loads(doctor.stdout)
    assert doctor_data["execution_readiness"]["status"] == "not-ready"
    assert "WB_REPOSITORY_OBSERVATION_STALE:manual-main" in doctor_data["execution_readiness"]["execution_readiness_failures"]

    repaired = run_wb(config, "doctor-workspace", str(workspace), "--repair")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    repaired_registry = yaml.safe_load((config / "registry/projects.yaml").read_text(encoding="utf-8"))
    repaired_observation = repaired_registry["device_bindings"][workspace_id]["repositories"]["manual-main"]
    assert repaired_observation["observed_branch"] == default_branch
    assert repaired_observation["observed_head"] == head
    assert repaired_observation["git_common_dir"]


def test_existing_checkout_credential_remote_is_rejected_without_echo(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    checkout = workspace / "source-main"
    secret = "https://user:existing-secret@example.com/repo.git"
    git(checkout, "remote", "set-url", "origin", secret)
    result = run_wb(config, "attach-workspace", str(workspace), "--repository-path", f"source-main={checkout}", "--materialize", "none", "--apply")
    assert result.returncode == 1
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CREDENTIALS_FORBIDDEN"
    assert "existing-secret" not in result.stdout + result.stderr


def test_publish_failure_restores_metadata_and_writes_recovery_evidence(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    assert run_wb(config, "init-workspace", str(workspace), "--perspective-source", "bundled", "--perspective-id", "software-development", "--slug", "demo", "--repository", f"source-main={source_remote}", "--apply").returncode == 0
    metadata = workspace / ".work-bundle/project.yaml"
    before = metadata.read_bytes()
    missing_remote = tmp_path / "missing-control.git"
    failed = run_wb(config, "publish-control-plane", str(workspace), "--remote", str(missing_remote), "--apply")
    assert failed.returncode == 1
    data = json.loads(failed.stdout)
    assert data["failure_code"] == "WB_CONTROL_PLANE_REMOTE_UNREACHABLE"
    assert metadata.read_bytes() == before
    assert not (workspace / ".work-bundle/.git").exists()
    assert Path(data["transaction_evidence"]).is_file()


def test_publish_push_failure_restores_exact_existing_control_plane_git_state(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "demo",
        "--repository",
        f"source-main={source_remote}",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    control = workspace / ".work-bundle"
    old_remote = tmp_path / "old-control.git"
    rejecting_remote = tmp_path / "rejecting-control.git"
    subprocess.run(["git", "init", "--bare", "-q", str(old_remote)], check=True)
    subprocess.run(["git", "init", "--bare", "-q", str(rejecting_remote)], check=True)
    hook = rejecting_remote / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    git(control, "init", "-q", "-b", "main")
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "remote", "add", "origin", str(old_remote))
    git(control, "add", ".")
    git(control, "commit", "-q", "-m", "baseline")
    head_before = git(control, "rev-parse", "HEAD")
    metadata = control / "project.yaml"
    metadata_before = metadata.read_bytes()
    origin_before = git(control, "remote", "get-url", "origin")
    status_before = git(control, "status", "--porcelain=v1", "--untracked-files=all")
    staged_before = git(control, "diff", "--cached", "--name-status")

    failed = run_wb(
        config,
        "publish-control-plane",
        str(workspace),
        "--remote",
        str(rejecting_remote),
        "--apply",
    )

    assert failed.returncode == 1
    data = json.loads(failed.stdout)
    assert data["failure_code"] == "WB_CONTROL_PLANE_GIT_OPERATION_FAILED"
    assert git(control, "rev-parse", "HEAD") == head_before
    assert metadata.read_bytes() == metadata_before
    assert git(control, "remote", "get-url", "origin") == origin_before
    assert git(control, "status", "--porcelain=v1", "--untracked-files=all") == status_before == ""
    assert git(control, "diff", "--cached", "--name-status") == staged_before == ""
    evidence = Path(data["transaction_evidence"])
    assert evidence.is_file()
    evidence_data = json.loads(evidence.read_text(encoding="utf-8"))
    assert evidence_data["state"] == "rolled-back"
    assert evidence_data["recovery_required"] is False


def test_publish_existing_dirty_control_plane_fails_closed_without_mutation(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    assert run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "demo",
        "--repository",
        f"source-main={source_remote}",
        "--apply",
    ).returncode == 0
    control = workspace / ".work-bundle"
    remote = tmp_path / "control.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    git(control, "init", "-q", "-b", "main")
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "add", ".")
    git(control, "commit", "-q", "-m", "baseline")
    dirty = control / "knowledge/notes/dirty.md"
    dirty.write_text("user change\n", encoding="utf-8")
    head_before = git(control, "rev-parse", "HEAD")
    metadata_before = (control / "project.yaml").read_bytes()
    status_before = git(control, "status", "--porcelain=v1", "--untracked-files=all")

    failed = run_wb(
        config,
        "publish-control-plane",
        str(workspace),
        "--remote",
        str(remote),
        "--apply",
    )

    assert failed.returncode == 1
    data = json.loads(failed.stdout)
    assert data["failure_code"] == "WB_CONTROL_PLANE_PUBLISH_RECOVERY_REQUIRED"
    assert git(control, "rev-parse", "HEAD") == head_before
    assert (control / "project.yaml").read_bytes() == metadata_before
    assert git(control, "status", "--porcelain=v1", "--untracked-files=all") == status_before
    assert dirty.read_text(encoding="utf-8") == "user change\n"
    evidence = json.loads(Path(data["transaction_evidence"]).read_text(encoding="utf-8"))
    assert evidence["state"] == "recovery-required"
    assert evidence["recovery_required"] is True


def test_publish_rejects_nested_gitlink_before_staging(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    assert run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "demo",
        "--repository",
        f"source-main={source_remote}",
        "--apply",
    ).returncode == 0
    control = workspace / ".work-bundle"
    nested = control / "knowledge/notes/nested-repository"
    nested.mkdir(parents=True)
    git(nested, "init", "-q", "-b", "main")
    git(nested, "config", "user.email", "test@example.com")
    git(nested, "config", "user.name", "Test")
    (nested / "README.md").write_text("nested\n", encoding="utf-8")
    git(nested, "add", "README.md")
    git(nested, "commit", "-q", "-m", "nested")
    remote = tmp_path / "control.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)

    failed = run_wb(
        config,
        "publish-control-plane",
        str(workspace),
        "--remote",
        str(remote),
        "--apply",
    )

    assert failed.returncode == 1
    data = json.loads(failed.stdout)
    assert data["failure_code"] == "WB_CONTROL_PLANE_GITLINK_FORBIDDEN"
    assert data["gitlink_paths"] == ["knowledge/notes/nested-repository"]
    assert not (control / ".git").exists()
    assert (nested / ".git").is_dir()


def test_publish_failed_git_snapshot_fails_closed_without_mutation(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    source_remote, _, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    assert run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--slug",
        "demo",
        "--repository",
        f"source-main={source_remote}",
        "--apply",
    ).returncode == 0
    control = workspace / ".work-bundle"
    remote = tmp_path / "control.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    git(control, "init", "-q", "-b", "main")
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "add", ".")
    git(control, "commit", "-q", "-m", "baseline")
    head_before = git(control, "rev-parse", "HEAD")
    metadata_before = (control / "project.yaml").read_bytes()
    index = control / ".git/index"
    index.write_bytes(b"not-a-git-index\n")
    index_before = index.read_bytes()

    failed = run_wb(
        config,
        "publish-control-plane",
        str(workspace),
        "--remote",
        str(remote),
        "--apply",
    )

    assert failed.returncode == 1
    data = json.loads(failed.stdout)
    assert data["failure_code"] == "WB_CONTROL_PLANE_PUBLISH_RECOVERY_REQUIRED"
    assert git(control, "rev-parse", "HEAD") == head_before
    assert (control / "project.yaml").read_bytes() == metadata_before
    assert index.read_bytes() == index_before
    evidence = json.loads(Path(data["transaction_evidence"]).read_text(encoding="utf-8"))
    assert "status_snapshot_failed" in evidence["snapshot_failures"]
    assert "index_snapshot_failed" in evidence["snapshot_failures"]
    assert evidence["recovery_required"] is True


def test_attach_and_doctor_report_wrong_branch_and_dirty_checkout_not_ready(tmp_path: Path) -> None:
    config = config_root(tmp_path / "config-root")
    workspace, remote, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config, workspace)
    _, checkout, _ = make_remote(tmp_path / "attached", "checkout")
    git(checkout, "remote", "set-url", "origin", str(remote))
    contained_checkout = workspace / "source-main"
    place_fixture_checkout(workspace, checkout)
    checkout = contained_checkout
    git(checkout, "checkout", "-q", "-b", "wrong")
    (checkout / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    attached = run_wb(config, "attach-workspace", str(workspace), "--repository-path", f"source-main={checkout}", "--materialize", "none", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    attach_data = json.loads(attached.stdout)
    assert attach_data["execution_ready"] is False
    assert "WB_CONTROL_PLANE_BRANCH_MISMATCH:source-main" in attach_data["execution_readiness_failures"]
    assert "WB_CONTROL_PLANE_CHECKOUT_DIRTY:source-main" in attach_data["execution_readiness_failures"]
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    doctor_data = json.loads(doctor.stdout)
    assert doctor_data["execution_readiness"]["status"] == "not-ready"


def test_attach_refreshes_whole_workspace_awareness(tmp_path: Path) -> None:
    config_a = config_root(tmp_path / "config-a")
    workspace_a, _, _ = make_v3_workspace(tmp_path / "fixture")
    migrate(config_a, workspace_a)
    adopt_fixture_working_branch(config_a, workspace_a)
    workspace_b = tmp_path / "device-b/workspace"
    (workspace_b / ".work-bundle").mkdir(parents=True)
    (workspace_b / ".work-bundle/project.yaml").write_bytes((workspace_a / ".work-bundle/project.yaml").read_bytes())
    template = (REPO_ROOT / "references/assets/template/AGENTS.md").read_text(encoding="utf-8")
    block = f"# ========================\n# Work Bundle RULE START\n# ========================\n{template}# ========================\n# Work Bundle RULE END\n# ========================\n"
    (workspace_b / "AGENTS.md").write_text("user-before\n" + block + "user-middle\n" + block + "user-after\n", encoding="utf-8")
    config_b = config_root(tmp_path / "config-b")
    attached = run_wb(config_b, "attach-workspace", str(workspace_b), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    agents = (workspace_b / "AGENTS.md").read_text(encoding="utf-8")
    assert agents == template


def init_one_member_v4(
    tmp_path: Path, *, slug: str = "single-demo", attach: bool = True
) -> tuple[Path, Path, Path, str]:
    config = config_root(tmp_path / "config-root")
    remote, checkout, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    initialized = run_wb(
        config,
        "init-workspace",
        "--perspective-source", "bundled", "--perspective-id", "software-development",
        str(workspace),
        "--mode",
        "multi-repository",
        "--slug",
        slug,
        "--repository",
        f"source-main={remote}",
        "--apply",
    )
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    workspace_id = json.loads(initialized.stdout)["workspace_id"]
    checkout.rename(workspace / "source-main")
    declared = yaml.safe_load((workspace / '.work-bundle/project.yaml').read_text())['source_repositories'][0]['default_branch']
    git(workspace / 'source-main', 'checkout', '-b', declared)
    if attach:
        attached = run_wb(
            config,
            "attach-workspace",
            str(workspace),
            "--materialize",
            "none",
            "--apply",
        )
        assert attached.returncode == 0, attached.stdout + attached.stderr
    return config, workspace, remote, workspace_id


def historical_root_v4(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    config, workspace, remote, workspace_id = init_one_member_v4(tmp_path)
    metadata = workspace / ".work-bundle/project.yaml"
    text = metadata.read_text(encoding="utf-8")
    text = text.replace("mode: multi-repository", "mode: single-repository")
    text = text.replace("type: member\n      name: source-main", "type: root")
    metadata.write_text(text, encoding="utf-8")
    return config, workspace, remote, workspace_id


@pytest.mark.parametrize("operation", ["init", "attach", "doctor-workspace", "doctor-project", "add", "defer"])
def test_current_operations_refuse_retired_root_before_writes(tmp_path: Path, operation: str) -> None:
    config, workspace, remote, _ = historical_root_v4(tmp_path)
    registry = config / "registry/projects.yaml"
    metadata = workspace / ".work-bundle/project.yaml"
    marker = workspace / "user-owned.txt"
    marker.write_text("preserve user content\n", encoding="utf-8")
    before = metadata.read_bytes(), registry.read_bytes(), marker.read_bytes()
    if operation == "init":
        metadata.unlink()
        args = ["init-workspace", str(workspace), "--mode", "single-repository", "--slug", "retired", "--repository", f"source={remote}", "--apply"]
    elif operation == "attach":
        args = ["attach-workspace", str(workspace), "--materialize", "all", "--apply"]
    elif operation == "add":
        args = [*add_workspace_member_args(workspace, remote), "--accepted-proposal-id", "unaccepted", "--apply"]
    elif operation == "defer":
        args = ["defer-workspace-member", str(workspace), "--repository-id", "extra", "--name", "extra", "--path", "extra", "--default-branch", "main", "--replay-key", "refusal", "--accepted-proposal-id", "unaccepted", "--apply"]
    else:
        args = [operation, str(workspace), "--repair"]
    refused = run_wb(config, *args)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    payload = json.loads(refused.stdout)
    assert payload.get("failure_code") == "WB_WORKSPACE_LAYOUT_NONCANONICAL" or payload.get("portable", {}).get("failures") == ["WB_WORKSPACE_LAYOUT_NONCANONICAL"]
    assert registry.read_bytes() == before[1]
    assert marker.read_bytes() == before[2]
    if operation == "init":
        assert not metadata.exists()
    else:
        assert metadata.read_bytes() == before[0]
    assert not (workspace / "extra").exists()
    assert not (workspace / "execution-flow").exists()


@pytest.mark.parametrize("command", ["init-workspace", "attach-workspace", "doctor-workspace", "doctor-project"])
def test_native_current_commands_refuse_linked_container_before_normalization(tmp_path: Path, command: str) -> None:
    config, workspace, remote, _ = init_one_member_v4(tmp_path)
    alias = tmp_path / "workspace-link"
    alias.symlink_to(workspace, target_is_directory=True)
    registry = config / "registry/projects.yaml"
    metadata = workspace / ".work-bundle/project.yaml"
    before = metadata.read_bytes(), registry.read_bytes()
    if command == "init-workspace":
        args = [command, str(alias), "--slug", "linked", "--repository", f"source={remote}", "--apply"]
    elif command == "attach-workspace":
        args = [command, str(alias), "--materialize", "missing", "--apply"]
    else:
        args = [command, str(alias), "--repair"]
    refused = run_wb(config, *args)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert json.loads(refused.stdout)["failure_code"] == "WB_WORKSPACE_LAYOUT_NONCANONICAL"
    assert before == (metadata.read_bytes(), registry.read_bytes())


def set_single_v4_declared_remotes(
    workspace: Path, *, canonical: str, aliases: list[str]
) -> None:
    metadata = workspace / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    document["source_repositories"][0]["remote"] = {
        "canonical": canonical,
        "aliases": aliases,
    }
    metadata.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_attach_and_doctor_accept_normalized_declared_remote_alias(tmp_path: Path) -> None:
    config, workspace, _, _ = init_one_member_v4(tmp_path, attach=False)
    canonical = "git@example.test:team/source.git"
    alias = "https://example.test/team/source.git"
    set_single_v4_declared_remotes(workspace, canonical=canonical, aliases=[alias])
    git(workspace / "source-main", "remote", "set-url", "origin", "ssh://git@example.test/team/source")
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    metadata_before = metadata.read_bytes()
    registry_before = registry.read_bytes()

    dry_run = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--dry-run",
    )
    assert dry_run.returncode == 0, dry_run.stdout + dry_run.stderr
    assert metadata.read_bytes() == metadata_before
    assert registry.read_bytes() == registry_before

    git(workspace / "source-main", "remote", "set-url", "origin", alias[:-4])

    attached = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    assert metadata.read_bytes() == metadata_before
    assert git(workspace / "source-main", "remote", "get-url", "origin") == alias[:-4]

    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    doctor_payload = json.loads(doctor.stdout)
    assert doctor_payload["execution_readiness"]["status"] == "passed", {
        "doctor": doctor_payload,
        "git_status": git(workspace / "source-main", "status", "--short"),
    }


def test_attach_rejects_undeclared_remote_before_mutation_with_aliases(tmp_path: Path) -> None:
    config, workspace, _, _ = init_one_member_v4(tmp_path, attach=False)
    set_single_v4_declared_remotes(
        workspace,
        canonical="git@example.test:team/source.git",
        aliases=["https://example.test/team/source.git"],
    )
    git(workspace / "source-main", "remote", "set-url", "origin", "https://example.test/other/source.git")
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    metadata_before = metadata.read_bytes()
    registry_before = registry.read_bytes()

    rejected = run_wb(
        config,
        "attach-workspace",
        str(workspace),
        "--materialize",
        "none",
        "--apply",
    )

    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["failure_code"] == "WB_CONTROL_PLANE_REMOTE_CONFLICT"
    assert metadata.read_bytes() == metadata_before
    assert registry.read_bytes() == registry_before


@pytest.mark.parametrize("name", [None, "single-demo"])
def test_register_project_uses_portable_identity_without_rewriting_registry(tmp_path: Path, name: str | None) -> None:
    config, workspace, _, workspace_id = init_one_member_v4(tmp_path, attach=False)
    registry = config / "registry/projects.yaml"
    before = registry.read_bytes()
    metadata = workspace / ".work-bundle/project.yaml"
    metadata_before = metadata.read_bytes()

    registered = run_wb(config, "register-project", str(workspace), *(["--name", name] if name else []))

    assert registered.returncode == 0, registered.stdout + registered.stderr
    result = json.loads(registered.stdout)
    assert result["status"] == "skipped"
    assert result["changed_files"] == []
    assert result["registry_entry"]["workspace_id"] == workspace_id
    assert result["registry_entry"]["slug"] == "single-demo"
    assert result["registry_entry"]["workspace_root"] == str(workspace)
    assert registry.read_bytes() == before
    assert metadata.read_bytes() == metadata_before


def test_register_project_rejects_name_rebinding_before_writes(tmp_path: Path) -> None:
    config, workspace, _, _ = init_one_member_v4(tmp_path, attach=False)
    registry = config / "registry/projects.yaml"
    before = registry.read_bytes()
    registered = run_wb(config, "register-project", str(workspace), "--name", "renamed-demo")
    assert registered.returncode == 1
    assert json.loads(registered.stdout)["failure_code"] == "WB_INFRASTRUCTURE_ANCHOR_CONFLICT"
    assert registry.read_bytes() == before


def test_register_project_rejects_malformed_v4_before_registry_mutation(tmp_path: Path) -> None:
    config, workspace, _, _ = init_one_member_v4(tmp_path, attach=False)
    registry = config / "registry/projects.yaml"
    registry_before = registry.read_bytes()
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(
        metadata.read_text(encoding="utf-8").replace("authority: canonical\n", ""),
        encoding="utf-8",
    )

    registered = run_wb(config, "register-project", str(workspace), "--name", "must-not-write")

    assert registered.returncode == 1, registered.stdout + registered.stderr
    assert json.loads(registered.stdout)["failure_code"] == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert registry.read_bytes() == registry_before


def add_workspace_member_args(
    workspace: Path,
    remote: Path | str,
    *,
    repository_id: str = "execution-flow",
    name: str = "execution-flow",
    path: str = "execution-flow",
    default_branch: str = "work",
) -> list[str]:
    return [
        "add-workspace-member",
        str(workspace),
        "--repository-id",
        repository_id,
        "--remote",
        str(remote),
        "--name",
        name,
        "--path",
        path,
        "--default-branch",
        default_branch,
    ]


def write_composite_metadata(workspace: Path, *, include_root: bool = True, member_name: str = "execution-flow", member_path: str = "execution-flow") -> None:
    metadata = workspace / ".work-bundle/project.yaml"
    text = metadata.read_text(encoding="utf-8")
    text = text.replace("  mode: single-repository", "  mode: composite")
    if not include_root:
        text = text.replace("      type: root", "      type: member\n      name: relocated-root")
    member = "\n".join(
        [
            "  - id: execution-flow",
            "    role: source",
            "    remote:",
            '      canonical: "https://example.com/execution-flow"',
            "      aliases: []",
            "    default_branch: main",
            "    workspace_binding:",
            "      type: member",
            *([f"      name: {member_name}"] if member_name else []),
            *([f"      path: {member_path}"] if member_path else []),
            "    materialization:",
            "      required: true",
            "    operation_policy: inherit",
            "",
        ]
    )
    text = text.replace("agents_sync:", member + "agents_sync:", 1)
    metadata.write_text(text, encoding="utf-8")


def set_member_declared_remotes(
    workspace: Path, repository_id: str, *, canonical: str, aliases: list[str]
) -> None:
    metadata = workspace / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    repository = next(
        item for item in document["source_repositories"] if item["id"] == repository_id
    )
    repository["remote"] = {"canonical": canonical, "aliases": aliases}
    metadata.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize("version", [3, 4])
def test_single_conversion_terminal_state_uses_live_provenance(tmp_path: Path, monkeypatch, version: int) -> None:
    import control_plane
    orch_dir = str(REPO_ROOT / "scripts/orchestration")
    if orch_dir not in sys.path:
        sys.path.append(orch_dir)
    from completion_provenance import ManagedProvenanceStore, FailureOwnershipV1, release_completion_binding
    from execution_workspace import prepare_worktree, mark_terminal, state_path

    config, workspace, args = single_conversion_fixture(tmp_path, version)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_CONFIG_ROOT", str(config))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    metadata = workspace / ".work-bundle/project.yaml"
    doc = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    if version == 4:
        workspace_id = doc["workspace"]["id"]
    else:
        rendered_v4 = yaml.safe_load(control_plane._render_v4(workspace.resolve(), metadata.read_text(encoding="utf-8"))[0])
        workspace_id = rendered_v4["workspace"]["id"]
    git(workspace, "checkout", "-qb", "fixture-work")
    runtime = tmp_path / "custom-execution-root"
    historical_metadata = metadata.read_bytes()
    metadata.unlink()
    try:
        prep = prepare_worktree(
            workspace, workspace_id=workspace_id, execution_id="term-conv", repository_id="source-main",
            branch="work/term-conv", created_for="task-conv", runtime_root=runtime,
        )
        worktree_path = Path(prep["execution_workspace_state"]["path"])
        git(workspace, "worktree", "remove", str(worktree_path))
        git(workspace, "checkout", "main")
        store = ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance")
        scoped_id = "binding:plan-conv:task-conv:term-conv"
        active = FailureOwnershipV1.create(store, scoped_id, "isolated_worktree", "task-conv").to_dict()
        released = release_completion_binding(store, scoped_id, owner="task-conv").to_dict()
        mark_terminal(runtime, workspace_id, "term-conv", "source-main", lifecycle_status="retired", evidence="orphan")
    finally:
        metadata.write_bytes(historical_metadata)
    record = state_path(runtime, workspace_id, "term-conv", "source-main")
    assert record.is_file()

    # Seed legacy cached active snapshot in .state/*.json while live store is released (CON-002).
    state_doc = json.loads(record.read_text(encoding="utf-8"))
    state_doc["execution_workspace_state"]["completion_binding_ownership"] = active
    record.write_text(json.dumps(state_doc), encoding="utf-8")

    ok = run_wb(config, "migrate-control-plane", str(workspace), *args, "--execution-runtime-root", str(runtime), "--dry-run")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    proposal = json.loads(ok.stdout)
    assert proposal["migration"]["proposal_id"]
    assert proposal["proposal"]["source_root"] == str(workspace.resolve())

    # Stale cached released snapshot in .state/*.json must not bypass a live repair_owned binding.
    with store.locked():
        s = store._read_unlocked()
        s["bindings"][scoped_id] = {**released, "state": "repair_owned", "current_owner": "foreign", "repair_owner": "foreign", "releasable": False}
        store._write_unlocked(s)
    state_doc["execution_workspace_state"]["completion_binding_ownership"] = released
    record.write_text(json.dumps(state_doc), encoding="utf-8")
    blocked = run_wb(config, "migrate-control-plane", str(workspace), *args, "--execution-runtime-root", str(runtime), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_EXECUTION_BINDING_RETAINED"


def test_single_conversion_unblocked_after_mark_terminal_retires_existing(tmp_path: Path, monkeypatch) -> None:
    from execution_workspace import cmd_execution_workspace, register_existing

    config, workspace, args = single_conversion_fixture(tmp_path, 4)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_CONFIG_ROOT", str(config))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(REPO_ROOT))
    metadata = workspace / ".work-bundle/project.yaml"
    workspace_id = yaml.safe_load(metadata.read_text(encoding="utf-8"))["workspace"]["id"]
    git(workspace, "checkout", "-qb", "fixture-work")
    runtime = tmp_path / "existing-runtime"
    historical_metadata = metadata.read_bytes()
    metadata.unlink()
    try:
        register_existing(
            workspace, workspace_id=workspace_id, execution_id="ext-active", repository_id="source-main",
            created_for="task-ext", owner="user", runtime_root=runtime,
        )
    finally:
        metadata.write_bytes(historical_metadata)
    blocked = run_wb(config, "migrate-control-plane", str(workspace), *args, "--execution-runtime-root", str(runtime), "--dry-run")
    assert blocked.returncode == 1
    assert json.loads(blocked.stdout)["failure_code"] == "WB_CONTROL_PLANE_ACTIVE_EXECUTION_BINDING"

    rc = cmd_execution_workspace("mark-terminal", [
        "--runtime-root", str(runtime), "--workspace-id", workspace_id,
        "--execution-id", "ext-active", "--repository-id", "source-main",
        "--status", "retired", "--evidence", "retired external registration before conversion",
    ])
    assert rc == 0
    ok = run_wb(config, "migrate-control-plane", str(workspace), *args, "--execution-runtime-root", str(runtime), "--dry-run")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert json.loads(ok.stdout)["migration"]["proposal_id"]


class DirectMemberLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_v4_composite_schema_accepts_root_plus_named_members(self) -> None:
        config, workspace, _, _ = historical_root_v4(self.tmp_path)
        write_composite_metadata(workspace)
        from infrastructure import load_workspace_metadata
        load_workspace_metadata(workspace, historical=True)
        before = (workspace / ".work-bundle/project.yaml").read_bytes()
        doctor = run_wb(config, "doctor-workspace", str(workspace), "--repair")
        self.assertEqual(doctor.returncode, 1)
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), before)
        failures = json.loads(doctor.stdout)["portable"]["failures"]
        self.assertEqual(failures, ["WB_WORKSPACE_LAYOUT_NONCANONICAL"])
        self.assertNotIn("WB_CONTROL_PLANE_WORKSPACE_MODE_INVALID", failures)
        self.assertNotIn("WB_CONTROL_PLANE_ROOT_BINDING_MODE_INVALID:source-main", failures)
        self.assertNotIn("WB_CONTROL_PLANE_MEMBER_BINDING_INVALID:execution-flow", failures)

    def test_v4_composite_schema_requires_exactly_one_named_root(self) -> None:
        config, workspace, _, _ = historical_root_v4(self.tmp_path)
        write_composite_metadata(workspace, include_root=False)
        doctor = run_wb(config, "doctor-workspace", str(workspace))
        failures = json.loads(doctor.stdout)["portable"]["failures"]
        self.assertEqual(failures, ["WB_INFRASTRUCTURE_SCHEMA_INVALID"])

    def test_v4_composite_schema_requires_at_least_one_named_member(self) -> None:
        config, workspace, _, _ = historical_root_v4(self.tmp_path)
        metadata = workspace / ".work-bundle/project.yaml"
        metadata.write_text(
            metadata.read_text(encoding="utf-8").replace(
                "  mode: single-repository", "  mode: composite"
            ),
            encoding="utf-8",
        )

        doctor = run_wb(config, "doctor-workspace", str(workspace))
        failures = json.loads(doctor.stdout)["portable"]["failures"]

        self.assertIn("WB_WORKSPACE_LAYOUT_NONCANONICAL", failures)

    def test_v4_composite_schema_rejects_duplicate_member_paths(self) -> None:
        config, workspace, _, _ = historical_root_v4(self.tmp_path)
        write_composite_metadata(workspace)
        metadata = workspace / ".work-bundle/project.yaml"
        extra = "\n".join(
            [
                "  - id: other-flow",
                "    role: source",
                "    remote:",
                '      canonical: "https://example.com/other-flow"',
                "      aliases: []",
                "    default_branch: main",
                "    workspace_binding:",
                "      type: member",
                "      name: other-flow",
                "      path: execution-flow",
                "    materialization:",
                "      required: true",
                "    operation_policy: inherit",
                "",
            ]
        )
        metadata.write_text(
            metadata.read_text(encoding="utf-8").replace("agents_sync:", extra + "agents_sync:", 1),
            encoding="utf-8",
        )
        doctor = run_wb(config, "doctor-workspace", str(workspace))
        failures = json.loads(doctor.stdout)["portable"]["failures"]
        self.assertIn("WB_WORKSPACE_LAYOUT_NONCANONICAL", failures)

    def test_v4_existing_modes_still_reject_crossed_bindings(self) -> None:
        config, workspace, _, _ = historical_root_v4(self.tmp_path)
        metadata = workspace / ".work-bundle/project.yaml"
        text = metadata.read_text(encoding="utf-8")
        metadata.write_text(
            text.replace("agents_sync:", "\n".join([
                "  - id: extra-member",
                "    role: source",
                "    remote:",
                '      canonical: "https://example.com/extra"',
                "      aliases: []",
                "    default_branch: main",
                "    workspace_binding:",
                "      type: member",
                "      name: extra-member",
                "    materialization:",
                "      required: true",
                "    operation_policy: inherit",
                "agents_sync:",
            ]), 1),
            encoding="utf-8",
        )
        doctor = run_wb(config, "doctor-workspace", str(workspace))
        failures = json.loads(doctor.stdout)["portable"]["failures"]
        self.assertEqual(failures, ["WB_INFRASTRUCTURE_SCHEMA_INVALID"])

    def test_add_workspace_member_dry_run_emits_digest_bound_proposal_without_writes(self) -> None:
        config, workspace, _, workspace_id = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()
        digest = hashlib.sha256(metadata_before).hexdigest()

        proposed = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(proposed.returncode, 0, proposed.stdout + proposed.stderr)
        self.assertNotIn("unknown command", proposed.stderr)
        data = json.loads(proposed.stdout)
        proposal = data["proposal"]
        self.assertEqual(data["status"], "passed")
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["changed_files"], [])
        self.assertTrue(data["proposal_id"])
        self.assertEqual(proposal["current_mode"], "multi-repository")
        self.assertEqual(proposal["target_mode"], "multi-repository")
        self.assertEqual(proposal["root"]["workspace_id"], workspace_id)
        self.assertEqual(proposal["root"]["repository_id"], "")
        self.assertEqual(proposal["member"]["repository_id"], "execution-flow")
        self.assertEqual(proposal["member"]["name"], "execution-flow")
        self.assertEqual(proposal["member"]["path"], "execution-flow")
        self.assertEqual(proposal["member"]["remote"], str(member_remote.resolve()))
        self.assertEqual(proposal["member"]["default_branch"], "work")
        self.assertEqual(proposal["exclude_patterns"], [])
        self.assertEqual(proposal["device_binding_delta"]["checkout_kind"], "managed-worktree")
        self.assertEqual(
            Path(str(proposal["device_binding_delta"]["project_root"])).resolve(),
            (workspace / "execution-flow").resolve(),
        )
        self.assertEqual(proposal["metadata_digest"], digest)
        self.assertEqual(metadata.read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertFalse((workspace / "execution-flow").exists())

    def test_add_workspace_member_apply_rejects_digest_drift(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        proposed = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(proposed.returncode, 0, proposed.stdout + proposed.stderr)
        proposal_id = json.loads(proposed.stdout)["proposal_id"]
        metadata = workspace / ".work-bundle/project.yaml"
        metadata.write_text(metadata.read_text(encoding="utf-8").replace("slug: single-demo", "slug: drifted"), encoding="utf-8")

        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            proposal_id,
            "--apply",
        )
        self.assertEqual(applied.returncode, 1)
        data = json.loads(applied.stdout)
        self.assertEqual(data["failure_code"], "WB_CONTROL_PLANE_PROPOSAL_STALE")
        self.assertIn("  mode: multi-repository", metadata.read_text(encoding="utf-8"))
        self.assertFalse((workspace / "execution-flow").exists())

    def test_add_workspace_member_first_apply_preserves_container_and_publishes_recoverably(self) -> None:
        config, workspace, source_remote, workspace_id = init_one_member_v4(self.tmp_path)
        member_remote, _, member_head = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        root_readme = (workspace / "source-main/README.md").read_bytes()
        proposed = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(proposed.returncode, 0, proposed.stdout + proposed.stderr)
        proposal_id = json.loads(proposed.stdout)["proposal_id"]

        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            proposal_id,
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        data = json.loads(applied.stdout)
        self.assertEqual(data["status"], "passed")
        self.assertIsNot(data.get("replay"), True)
        metadata = (workspace / ".work-bundle/project.yaml").read_text(encoding="utf-8")
        self.assertIn("  mode: multi-repository", metadata)
        self.assertIn(workspace_id, metadata)
        repositories = yaml.safe_load(metadata)["source_repositories"]
        self.assertEqual([item["id"] for item in repositories], ["source-main", "execution-flow"])
        self.assertEqual(repositories[0]["workspace_binding"], {"type": "member", "name": "source-main"})
        self.assertEqual(
            repositories[1]["workspace_binding"],
            {"type": "member", "name": "execution-flow"},
        )
        self.assertNotIn("workspace_root:", metadata)
        self.assertNotIn("project_root:", metadata)
        self.assertTrue((workspace / "execution-flow/README.md").is_file())
        self.assertEqual(git(workspace / "execution-flow", "rev-parse", "HEAD"), member_head)
        self.assertEqual(
            Path(git(workspace / "execution-flow", "remote", "get-url", "origin")).resolve(),
            member_remote.resolve(),
        )
        self.assertFalse((workspace / ".git").exists())
        self.assertEqual(git(workspace / "source-main", "ls-files", "--", "execution-flow"), "")
        self.assertEqual((workspace / "source-main/README.md").read_bytes(), root_readme)
        self.assertEqual(git(workspace / "source-main", "remote", "get-url", "origin"), str(source_remote))
        registry = (config / "registry/projects.yaml").read_text(encoding="utf-8")
        self.assertIn(str((workspace / "execution-flow").resolve()), registry)
        self.assertIn("checkout_kind: managed-worktree", registry)
        self.assertEqual(git(member_remote, "rev-parse", "HEAD"), member_head)

    def test_add_workspace_member_later_apply_is_add_only(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        first_remote, _, _ = make_remote(self.tmp_path / "member-a", "execution-flow")
        second_remote, _, _ = make_remote(self.tmp_path / "member-b", "second-flow")
        first = json.loads(run_wb(config, *add_workspace_member_args(workspace, first_remote), "--dry-run").stdout)
        self.assertEqual(
            run_wb(
                config,
                *add_workspace_member_args(workspace, first_remote),
                "--accepted-proposal-id",
                first["proposal_id"],
                "--apply",
            ).returncode,
            0,
        )
        second = json.loads(
            run_wb(
                config,
                *add_workspace_member_args(
                    workspace,
                    second_remote,
                    repository_id="second-flow",
                    name="second-flow",
                    path="second-flow",
                ),
                "--dry-run",
            ).stdout
        )
        self.assertEqual(second["proposal"]["current_mode"], "multi-repository")
        self.assertEqual(second["proposal"]["target_mode"], "multi-repository")
        applied = run_wb(
            config,
            *add_workspace_member_args(
                workspace,
                second_remote,
                repository_id="second-flow",
                name="second-flow",
                path="second-flow",
            ),
            "--accepted-proposal-id",
            second["proposal_id"],
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        metadata = (workspace / ".work-bundle/project.yaml").read_text(encoding="utf-8")
        repository_ids = [item["id"] for item in yaml.safe_load(metadata)["source_repositories"]]
        self.assertEqual(repository_ids.count("source-main"), 1)
        self.assertEqual(repository_ids.count("execution-flow"), 1)
        self.assertEqual(repository_ids.count("second-flow"), 1)
        self.assertIn("  mode: multi-repository", metadata)
        self.assertTrue((workspace / "execution-flow/README.md").is_file())
        self.assertTrue((workspace / "second-flow/README.md").is_file())

    def test_add_workspace_member_matching_replay_is_idempotent(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        first = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        self.assertEqual(
            run_wb(
                config,
                *add_workspace_member_args(workspace, member_remote),
                "--accepted-proposal-id",
                first["proposal_id"],
                "--apply",
            ).returncode,
            0,
        )
        metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        replay_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        replayed = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            replay_proposal["proposal_id"],
            "--apply",
        )
        self.assertEqual(replayed.returncode, 0, replayed.stdout + replayed.stderr)
        data = json.loads(replayed.stdout)
        self.assertEqual(data["status"], "passed")
        self.assertTrue(data["replay"])
        self.assertEqual(data["changed_files"], [])
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)

    def test_add_workspace_member_replay_uses_declared_remote_set_for_checkout_identity(self) -> None:
        for case, canonical_is_checkout in (
            ("canonical-request-alias-checkout", False),
            ("alias-request-canonical-checkout", True),
        ):
            with self.subTest(case=case):
                config, workspace, _, _ = init_one_member_v4(self.tmp_path / case)
                member_remote, _, _ = make_remote(
                    self.tmp_path / f"{case}-member", "execution-flow"
                )
                self._apply_first_member(config, workspace, member_remote)
                url_remote = f"https://example.test/team/{case}.git"
                canonical = str(member_remote) if canonical_is_checkout else url_remote
                alias = url_remote if canonical_is_checkout else str(member_remote)
                requested = alias if canonical_is_checkout else canonical
                set_member_declared_remotes(
                    workspace,
                    "execution-flow",
                    canonical=canonical,
                    aliases=[alias],
                )
                metadata = workspace / ".work-bundle/project.yaml"
                registry = config / "registry/projects.yaml"
                before = metadata.read_bytes(), registry.read_bytes()

                proposed = run_wb(
                    config,
                    *add_workspace_member_args(workspace, requested),
                    "--dry-run",
                )
                self.assertEqual(proposed.returncode, 0, proposed.stdout + proposed.stderr)
                replayed = run_wb(
                    config,
                    *add_workspace_member_args(workspace, requested),
                    "--accepted-proposal-id",
                    json.loads(proposed.stdout)["proposal_id"],
                    "--apply",
                )

                self.assertEqual(replayed.returncode, 0, replayed.stdout + replayed.stderr)
                self.assertTrue(json.loads(replayed.stdout)["replay"])
                self.assertEqual(before, (metadata.read_bytes(), registry.read_bytes()))

    def test_add_workspace_member_replay_rejects_undeclared_checkout_origin_before_mutation(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path / "undeclared-origin")
        member_remote, _, _ = make_remote(
            self.tmp_path / "undeclared-origin-member", "execution-flow"
        )
        self._apply_first_member(config, workspace, member_remote)
        canonical = "https://example.test/team/execution-flow.git"
        set_member_declared_remotes(
            workspace,
            "execution-flow",
            canonical=canonical,
            aliases=[str(member_remote)],
        )
        member_path = workspace / "execution-flow"
        git(member_path, "remote", "set-url", "origin", "https://other.test/team/execution-flow.git")
        metadata = workspace / ".work-bundle/project.yaml"
        registry = config / "registry/projects.yaml"
        before = metadata.read_bytes(), registry.read_bytes()

        rejected = run_wb(
            config,
            *add_workspace_member_args(workspace, canonical),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )

        self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
        self.assertEqual(
            json.loads(rejected.stdout)["failure_code"],
            "WB_CONTROL_PLANE_MEMBER_COLLISION",
        )
        self.assertEqual(before, (metadata.read_bytes(), registry.read_bytes()))

    def test_attached_deferred_replay_accepts_declared_alias_without_metadata_change(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path / "deferred-alias")
        member_remote, _, _ = make_remote(
            self.tmp_path / "deferred-alias-member", "execution-flow"
        )
        deferred_args = [
            "defer-workspace-member",
            str(workspace),
            "--repository-id",
            "execution-flow",
            "--name",
            "execution-flow",
            "--path",
            "execution-flow",
            "--default-branch",
            "work",
            "--replay-key",
            "replay-alias",
        ]
        deferred = run_wb(config, *deferred_args, "--dry-run")
        self.assertEqual(deferred.returncode, 0, deferred.stdout + deferred.stderr)
        applied = run_wb(
            config,
            *deferred_args,
            "--accepted-proposal-id",
            json.loads(deferred.stdout)["proposal_id"],
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        attach_args = [
            "attach-deferred-remote",
            str(workspace),
            "--repository-id",
            "execution-flow",
            "--remote",
            str(member_remote),
        ]
        attach = run_wb(config, *attach_args, "--dry-run")
        self.assertEqual(attach.returncode, 0, attach.stdout + attach.stderr)
        attached = run_wb(
            config,
            *attach_args,
            "--accepted-proposal-id",
            json.loads(attach.stdout)["proposal_id"],
            "--apply",
        )
        self.assertEqual(attached.returncode, 0, attached.stdout + attached.stderr)

        alias = "https://example.test/team/execution-flow.git"
        set_member_declared_remotes(
            workspace,
            "execution-flow",
            canonical=str(member_remote),
            aliases=[alias],
        )
        metadata = workspace / ".work-bundle/project.yaml"
        registry = config / "registry/projects.yaml"
        before = metadata.read_bytes(), registry.read_bytes()
        replay_args = [*attach_args[:-1], alias]
        replay = run_wb(config, *replay_args, "--dry-run")
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        replayed = run_wb(
            config,
            *replay_args,
            "--accepted-proposal-id",
            json.loads(replay.stdout)["proposal_id"],
            "--apply",
        )

        self.assertEqual(replayed.returncode, 0, replayed.stdout + replayed.stderr)
        self.assertTrue(json.loads(replayed.stdout)["replay"])
        self.assertEqual(before, (metadata.read_bytes(), registry.read_bytes()))

    def test_add_workspace_member_different_remote_or_path_collides(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        other_remote, _, _ = make_remote(self.tmp_path / "other-fixture", "other-flow")
        first = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        self.assertEqual(
            run_wb(
                config,
                *add_workspace_member_args(workspace, member_remote),
                "--accepted-proposal-id",
                first["proposal_id"],
                "--apply",
            ).returncode,
            0,
        )
        remote_collision = run_wb(config, *add_workspace_member_args(workspace, other_remote), "--dry-run")
        self.assertEqual(remote_collision.returncode, 1)
        self.assertEqual(json.loads(remote_collision.stdout)["failure_code"], "WB_CONTROL_PLANE_MEMBER_COLLISION")
        path_collision = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote, path="other-flow", name="other-flow"),
            "--dry-run",
        )
        self.assertEqual(path_collision.returncode, 1)
        self.assertEqual(json.loads(path_collision.stdout)["failure_code"], "WB_CONTROL_PLANE_MEMBER_COLLISION")

    @unittest.skipIf(os.name == "nt", "Windows chmod does not deny directory writes")
    def test_add_workspace_member_rollback_restores_owned_state_only(self) -> None:
        config, workspace, source_remote, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, member_head = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        user_exclude = workspace / "source-main/.git/info/exclude"
        user_exclude.write_text(user_exclude.read_text(encoding="utf-8") + "# keep-user-exclude\n", encoding="utf-8")
        metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = user_exclude.read_bytes()
        proposed = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        os.chmod(config / "registry", 0o555)
        try:
            applied = run_wb(
                config,
                *add_workspace_member_args(workspace, member_remote),
                "--accepted-proposal-id",
                proposed["proposal_id"],
                "--apply",
            )
        finally:
            os.chmod(config / "registry", 0o755)
        self.assertEqual(applied.returncode, 1)
        self.assertEqual(json.loads(applied.stdout)["failure_code"], "WB_CONTROL_PLANE_TRANSACTION_FAILED")
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual(user_exclude.read_bytes(), exclude_before)
        self.assertFalse((workspace / "execution-flow").exists())
        self.assertEqual(git(workspace / "source-main", "remote", "get-url", "origin"), str(source_remote))
        self.assertEqual(git(member_remote, "rev-parse", "HEAD"), member_head)

    def test_add_workspace_member_rejects_invalid_paths_and_source_container(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        for invalid in ("foo/bar", "../escape", ".work-bundle", "."):
            result = run_wb(config, *add_workspace_member_args(workspace, member_remote, path=invalid), "--dry-run")
            self.assertEqual(result.returncode, 1, invalid)
            code = json.loads(result.stdout)["failure_code"]
            self.assertIn(
                code,
                {
                    "WB_CONTROL_PLANE_MEMBER_PATH_INVALID",
                    "WB_CONTROL_PLANE_MEMBER_PATH_OVERLAPS_CONTROL_PLANE",
                },
            )
        tracked = workspace / "tracked-member"
        tracked.mkdir()
        (tracked / "README.md").write_text("owned by root\n", encoding="utf-8")
        git(workspace, "init", "-q", "-b", "main")
        git(workspace, "add", "tracked-member/README.md")
        git(workspace, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "track nested path")
        tracked_result = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote, path="tracked-member", name="tracked-member"),
            "--dry-run",
        )
        self.assertEqual(tracked_result.returncode, 1)
        self.assertEqual(json.loads(tracked_result.stdout)["failure_code"], "WB_WORKSPACE_LAYOUT_NONCANONICAL")

    def test_add_workspace_member_rejects_credential_remote_without_echo(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        secret_remote = "https://user:super-secret@example.com/execution-flow.git"
        result = run_wb(config, *add_workspace_member_args(workspace, secret_remote), "--dry-run")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["failure_code"], "WB_CONTROL_PLANE_REMOTE_CREDENTIALS_FORBIDDEN")
        self.assertNotIn("super-secret", result.stdout + result.stderr)

    def test_attach_and_doctor_keep_sources_independent_and_refuse_root_git(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        self._apply_first_member(config, workspace, member_remote)
        metadata = workspace / ".work-bundle/project.yaml"
        registry = config / "registry/projects.yaml"
        before = metadata.read_bytes(), registry.read_bytes()
        source = workspace / "source-main"
        self.assertEqual(git(source, "ls-files", "--", "execution-flow"), "")
        self.assertFalse((workspace / ".git").exists())
        repaired = run_wb(config, "doctor-workspace", str(workspace), "--repair")
        self.assertEqual(repaired.returncode, 0, repaired.stdout + repaired.stderr)
        self.assertEqual(metadata.read_bytes(), before[0])
        before = metadata.read_bytes(), registry.read_bytes()
        git(workspace, "init", "-q", "-b", "main")
        for command in ("doctor-workspace", "doctor-project"):
            refused = run_wb(config, command, str(workspace), "--repair")
            self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        self.assertEqual(before, (metadata.read_bytes(), registry.read_bytes()))
        self.assertEqual(git(source, "status", "--porcelain=v1"), "")

    def test_add_workspace_member_rejects_unmaterialized_required_multi_source(self) -> None:
        config = config_root(self.tmp_path / "config-root")
        remote, _, _ = make_remote(self.tmp_path / "source-fixture", "source")
        workspace = self.tmp_path / "multi"
        initialized = run_wb(
            config,
            "init-workspace",
            "--perspective-source", "bundled", "--perspective-id", "software-development",
            str(workspace),
            "--mode",
            "multi-repository",
            "--slug",
            "multi-demo",
            "--repository",
            f"source-main={remote}",
            "--apply",
        )
        self.assertEqual(initialized.returncode, 0, initialized.stdout + initialized.stderr)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        result = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["failure_code"], "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:source-main")

    def test_add_workspace_member_preflight_rejects_absent_binding_and_non_git_root(self) -> None:
        config, workspace, _, workspace_id = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        registry = config / "registry/projects.yaml"
        registry.write_text("projects: []\nbindings: []\n", encoding="utf-8")
        remove_readonly_tree(workspace / "source-main/.git")
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        registry_before = registry.read_bytes()

        dry = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(dry.returncode, 1, dry.stdout + dry.stderr)
        dry_payload = json.loads(dry.stdout)
        self.assertEqual(dry_payload["failure_code"], "WB_CONTROL_PLANE_BINDING_MISSING")
        self.assertNotIn("super-secret", dry.stdout + dry.stderr)

        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(applied.returncode, 1, applied.stdout + applied.stderr)
        applied_payload = json.loads(applied.stdout)
        self.assertEqual(applied_payload["failure_code"], "WB_CONTROL_PLANE_BINDING_MISSING")
        self.assertNotIn("super-secret", applied.stdout + applied.stderr)
        self.assertEqual(metadata.read_bytes(), metadata_before)
        self.assertEqual(registry.read_bytes(), registry_before)
        self.assertNotIn(workspace_id, registry.read_text(encoding="utf-8"))
        self.assertFalse((workspace / "source-main/.git/info/exclude").exists())
        self.assertFalse((workspace / "execution-flow").exists())

    def test_add_workspace_member_preflight_rejects_mismatched_or_incomplete_root_binding(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        registry = config / "registry/projects.yaml"
        original = registry.read_text(encoding="utf-8")
        bound_root = workspace.resolve()
        self.assertIn(f"workspace_root: {bound_root}", original)
        registry.write_text(
            original.replace(f"workspace_root: {bound_root}", f"workspace_root: {bound_root}-elsewhere"),
            encoding="utf-8",
        )
        mismatched = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(mismatched.returncode, 1, mismatched.stdout + mismatched.stderr)
        self.assertEqual(json.loads(mismatched.stdout)["failure_code"], "WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH")

        incomplete = init_one_member_v4(self.tmp_path / "incomplete", slug="incomplete-demo", attach=False)
        incomplete_config, incomplete_workspace, _, incomplete_workspace_id = incomplete
        incomplete_registry = incomplete_config / "registry/projects.yaml"
        incomplete_document = yaml.safe_load(incomplete_registry.read_text(encoding="utf-8"))
        incomplete_document["device_bindings"][incomplete_workspace_id]["repositories"].pop("source-main")
        incomplete_registry.write_text(
            yaml.safe_dump(incomplete_document, sort_keys=False), encoding="utf-8"
        )
        missing_root = run_wb(
            incomplete_config,
            *add_workspace_member_args(incomplete_workspace, member_remote),
            "--dry-run",
        )
        self.assertEqual(missing_root.returncode, 1, missing_root.stdout + missing_root.stderr)
        self.assertEqual(
            json.loads(missing_root.stdout)["failure_code"],
            "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:source-main",
        )

        invalid_config, invalid_workspace, _, _ = init_one_member_v4(self.tmp_path / "invalid-git", slug="invalid-git")
        remove_readonly_tree(invalid_workspace / "source-main/.git")
        invalid = run_wb(
            invalid_config,
            *add_workspace_member_args(invalid_workspace, member_remote),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(invalid.returncode, 1, invalid.stdout + invalid.stderr)
        self.assertEqual(
            json.loads(invalid.stdout)["failure_code"],
            "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:source-main",
        )
        self.assertFalse((invalid_workspace / "source-main/.git/info/exclude").exists())
        self.assertFalse((invalid_workspace / "execution-flow").exists())

    def test_add_workspace_member_rejects_existing_wrong_branch_without_mutation(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        member_path = workspace / "execution-flow"
        subprocess.run(["git", "clone", "-q", str(member_remote), str(member_path)], check=True)
        git(member_path, "checkout", "-q", "-b", "other")
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()

        dry = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(dry.returncode, 1, dry.stdout + dry.stderr)
        self.assertEqual(json.loads(dry.stdout)["failure_code"], "WB_CONTROL_PLANE_BRANCH_MISMATCH:execution-flow")
        self.assertEqual(git(member_path, "branch", "--show-current"), "other")

        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(applied.returncode, 1, applied.stdout + applied.stderr)
        self.assertEqual(json.loads(applied.stdout)["failure_code"], "WB_CONTROL_PLANE_BRANCH_MISMATCH:execution-flow")
        self.assertEqual(git(member_path, "branch", "--show-current"), "other")
        self.assertEqual(metadata.read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertIn("  mode: multi-repository", metadata.read_text(encoding="utf-8"))

    def test_add_workspace_member_verifies_branch_after_owned_clone(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        proposed = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote, default_branch="develop"),
            "--dry-run",
        )
        self.assertEqual(proposed.returncode, 0, proposed.stdout + proposed.stderr)
        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote, default_branch="develop"),
            "--accepted-proposal-id",
            json.loads(proposed.stdout)["proposal_id"],
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        member = workspace / 'execution-flow'
        self.assertEqual(git(member, 'branch', '--show-current'), 'develop')
        self.assertEqual(git(member, 'rev-parse', 'main'), git(member_remote, 'rev-parse', 'main'))
        self.assertEqual(git(member, 'rev-parse', 'develop'), git(member, 'rev-parse', 'main'))
        self.assertNotEqual(metadata.read_bytes(), metadata_before)

    def _apply_first_member(self, config: Path, workspace: Path, member_remote: Path) -> None:
        proposed = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        applied = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            proposed["proposal_id"],
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)

    def test_add_workspace_member_preflight_rejects_source_remote_or_branch_drift(self) -> None:
        config, workspace, source_remote, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        other_remote, _, _ = make_remote(self.tmp_path / "other-root", "other-root")
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()

        git(workspace / "source-main", "remote", "set-url", "origin", str(other_remote))
        remote_dry = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(remote_dry.returncode, 1, remote_dry.stdout + remote_dry.stderr)
        self.assertEqual(json.loads(remote_dry.stdout)["failure_code"], "WB_CONTROL_PLANE_MEMBER_COLLISION")
        remote_apply = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(remote_apply.returncode, 1, remote_apply.stdout + remote_apply.stderr)
        self.assertEqual(json.loads(remote_apply.stdout)["failure_code"], "WB_CONTROL_PLANE_MEMBER_COLLISION")
        git(workspace / "source-main", "remote", "set-url", "origin", str(source_remote))

        git(workspace / "source-main", "checkout", "-q", "-b", "drifted")
        branch_dry = run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run")
        self.assertEqual(branch_dry.returncode, 1, branch_dry.stdout + branch_dry.stderr)
        self.assertEqual(json.loads(branch_dry.stdout)["failure_code"], "WB_CONTROL_PLANE_BRANCH_MISMATCH:source-main")
        branch_apply = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(branch_apply.returncode, 1, branch_apply.stdout + branch_apply.stderr)
        self.assertEqual(json.loads(branch_apply.stdout)["failure_code"], "WB_CONTROL_PLANE_BRANCH_MISMATCH:source-main")
        self.assertEqual(git(workspace / "source-main", "branch", "--show-current"), "drifted")
        self.assertEqual(metadata.read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertFalse((workspace / "execution-flow").exists())
        self.assertIn("  mode: multi-repository", metadata.read_text(encoding="utf-8"))

    def test_add_workspace_member_dry_run_rejects_invalid_target_proposal(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        metadata = workspace / ".work-bundle/project.yaml"
        metadata_before = metadata.read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()

        empty_branch = run_wb(
            config,
            *add_workspace_member_args(workspace, "https://example.com/execution-flow", default_branch=""),
            "--dry-run",
        )
        self.assertEqual(empty_branch.returncode, 1, empty_branch.stdout + empty_branch.stderr)
        empty_branch_payload = json.loads(empty_branch.stdout)
        self.assertEqual(empty_branch_payload["failure_code"], "WB_CONTROL_PLANE_DEFAULT_BRANCH_MISSING:execution-flow")
        self.assertNotIn("proposal_id", empty_branch_payload)
        self.assertNotIn("proposal", empty_branch_payload)

        empty_branch_apply = run_wb(
            config,
            *add_workspace_member_args(workspace, "https://example.com/execution-flow", default_branch=""),
            "--accepted-proposal-id",
            "awm-unaccepted",
            "--apply",
        )
        self.assertEqual(empty_branch_apply.returncode, 1, empty_branch_apply.stdout + empty_branch_apply.stderr)
        self.assertEqual(
            json.loads(empty_branch_apply.stdout)["failure_code"],
            "WB_CONTROL_PLANE_DEFAULT_BRANCH_MISSING:execution-flow",
        )
        self.assertEqual(metadata.read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertFalse((workspace / "execution-flow").exists())
        self.assertIn("  mode: multi-repository", metadata.read_text(encoding="utf-8"))

    def test_add_workspace_member_replay_rejects_missing_member_checkout(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        self._apply_first_member(config, workspace, member_remote)
        remove_readonly_tree(workspace / "execution-flow")
        metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()

        replay_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        self.assertEqual(replay_proposal["failure_code"], "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:execution-flow")
        replayed = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            replay_proposal.get("proposal_id", "unaccepted"),
            "--apply",
        )
        self.assertEqual(replayed.returncode, 1, replayed.stdout + replayed.stderr)
        payload = json.loads(replayed.stdout)
        self.assertEqual(payload["failure_code"], "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:execution-flow")
        self.assertIsNot(payload.get("replay"), True)
        self.assertEqual(payload["changed_files"], [])
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertFalse((workspace / "execution-flow").exists())

    def test_add_workspace_member_replay_rejects_missing_or_mismatched_member_device_binding(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        self._apply_first_member(config, workspace, member_remote)
        registry = config / "registry/projects.yaml"
        original_registry = registry.read_text(encoding="utf-8")
        metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
        exclude_before = (workspace / "source-main/.git/info/exclude").read_bytes()
        member_head = git(workspace / "execution-flow", "rev-parse", "HEAD")

        registry.write_text(re.sub(r"      execution-flow:\n(?:        .*\n)+", "", original_registry), encoding="utf-8")
        missing_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        self.assertEqual(missing_proposal["failure_code"], "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:execution-flow")
        missing = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            missing_proposal.get("proposal_id", "unaccepted"),
            "--apply",
        )
        self.assertEqual(missing.returncode, 1, missing.stdout + missing.stderr)
        missing_payload = json.loads(missing.stdout)
        self.assertEqual(missing_payload["failure_code"], "WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:execution-flow")
        self.assertIsNot(missing_payload.get("replay"), True)
        self.assertEqual(missing_payload["changed_files"], [])

        mismatched_kind = original_registry.replace(
            "        checkout_kind: managed-worktree\n",
            "        checkout_kind: workspace-root\n",
            1,
        )
        registry.write_text(mismatched_kind, encoding="utf-8")
        kind_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        kind = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            kind_proposal["proposal_id"],
            "--apply",
        )
        self.assertEqual(kind.returncode, 1, kind.stdout + kind.stderr)
        kind_payload = json.loads(kind.stdout)
        self.assertEqual(kind_payload["failure_code"], "WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:execution-flow")
        self.assertIsNot(kind_payload.get("replay"), True)

        member_path = str((workspace / "execution-flow").resolve())
        mismatched_path = original_registry.replace(
            f"        project_root: {member_path}\n",
            f"        project_root: {member_path}-stale\n",
            1,
        )
        registry.write_text(mismatched_path, encoding="utf-8")
        path_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        self.assertEqual(path_proposal["failure_code"], "WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:execution-flow")
        path = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            path_proposal.get("proposal_id", "unaccepted"),
            "--apply",
        )
        self.assertEqual(path.returncode, 1, path.stdout + path.stderr)
        path_payload = json.loads(path.stdout)
        self.assertEqual(path_payload["failure_code"], "WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:execution-flow")
        self.assertIsNot(path_payload.get("replay"), True)
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), metadata_before)
        self.assertEqual((workspace / "source-main/.git/info/exclude").read_bytes(), exclude_before)
        self.assertEqual(git(workspace / "execution-flow", "rev-parse", "HEAD"), member_head)
        self.assertTrue((workspace / "execution-flow/README.md").is_file())

    def test_direct_member_replay_does_not_require_root_source_excludes(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        member_remote, _, _ = make_remote(self.tmp_path / "member-fixture", "execution-flow")
        self._apply_first_member(config, workspace, member_remote)
        exclude = workspace / "source-main/.git/info/exclude"
        kept = "\n".join(line for line in exclude.read_text(encoding="utf-8").splitlines() if "execution-flow" not in line)
        exclude.write_text(kept + "\n", encoding="utf-8")
        metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
        registry_before = (config / "registry/projects.yaml").read_bytes()
        exclude_before = exclude.read_bytes()

        replay_proposal = json.loads(run_wb(config, *add_workspace_member_args(workspace, member_remote), "--dry-run").stdout)
        replayed = run_wb(
            config,
            *add_workspace_member_args(workspace, member_remote),
            "--accepted-proposal-id",
            replay_proposal["proposal_id"],
            "--apply",
        )
        self.assertEqual(replayed.returncode, 0, replayed.stdout + replayed.stderr)
        payload = json.loads(replayed.stdout)
        self.assertTrue(payload["replay"])
        self.assertEqual(payload["changed_files"], [])
        self.assertEqual((workspace / ".work-bundle/project.yaml").read_bytes(), metadata_before)
        self.assertEqual((config / "registry/projects.yaml").read_bytes(), registry_before)
        self.assertEqual(exclude.read_bytes(), exclude_before)
        self.assertTrue((workspace / "execution-flow/README.md").is_file())

    def test_control_plane_rewrites_preserve_remote_execution_marker(self) -> None:
        config, workspace, _, _ = init_one_member_v4(self.tmp_path)
        metadata_path = workspace / ".work-bundle/project.yaml"
        doc = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        marker = {
            "schema_version": 1,
            "mode": "preferred",
            "default_environment": "linux-amd64",
            "environments": {"linux-amd64": {"os_family": "linux", "arch": "amd64"}},
        }
        doc["source_repositories"][0]["remote_execution"] = marker
        metadata_path.write_text(yaml.safe_dump(doc, sort_keys=True), encoding="utf-8")

        member_remote, _, _ = make_remote(self.tmp_path / "member-preserve", "execution-flow")
        self._apply_first_member(config, workspace, member_remote)
        after_add = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        source_main = next(r for r in after_add["source_repositories"] if r["id"] == "source-main")
        self.assertEqual(source_main.get("remote_execution"), marker)

        policy_dry = run_wb(
            config,
            "set-repository-branch-policy",
            str(workspace),
            "--repository-id",
            "source-main",
            "--working-branch",
            "dev",
            "--release-branch",
            "main",
            "--dry-run",
        )
        self.assertEqual(policy_dry.returncode, 0, policy_dry.stdout + policy_dry.stderr)
        proposal_id = json.loads(policy_dry.stdout)["proposal_id"]
        policy_apply = run_wb(
            config,
            "set-repository-branch-policy",
            str(workspace),
            "--repository-id",
            "source-main",
            "--working-branch",
            "dev",
            "--release-branch",
            "main",
            "--accepted-proposal-id",
            proposal_id,
            "--apply",
        )
        self.assertEqual(policy_apply.returncode, 0, policy_apply.stdout + policy_apply.stderr)
        after_policy = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        source_main_after = next(r for r in after_policy["source_repositories"] if r["id"] == "source-main")
        self.assertEqual(source_main_after.get("remote_execution"), marker)
