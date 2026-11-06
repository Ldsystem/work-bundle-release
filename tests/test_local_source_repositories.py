from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest
import yaml

from test_control_plane_v4 import config_root, git, make_v3_workspace, run_orch, run_wb
import control_plane
from infrastructure import InfrastructureError, git_head_observation, resolve_anchor_context


def initialize(tmp_path: Path) -> tuple[Path, Path]:
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    result = run_wb(config, "init-workspace", str(workspace), "--slug", "local", "--repository", "source", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    return config, workspace


def assert_empty_source(source: Path, branch: str = "loc-sou") -> None:
    assert (source / ".git").is_file()
    store = source.parent / '.work-bundle/git' / f'{source.name}.git'
    assert Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir')) == store
    assert git(store, 'rev-parse', '--is-bare-repository') == 'true'
    assert git(source, "branch", "--show-current") == branch
    assert git(source, "remote") == ""
    assert git(source, "status", "--porcelain=v1") == ""
    assert git(source, "ls-files") == ""
    assert git_head_observation(source) == ""


def test_init_local_source_and_exact_unborn_observation(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    args = ("init-workspace", str(workspace), "--slug", "local", "--repository", "source")
    preview = run_wb(config, *args, "--dry-run")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert not workspace.exists()
    result = run_wb(config, *args, "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert str(workspace / "source") in json.loads(result.stdout)["changed_files"]
    assert_empty_source(workspace / "source")
    metadata = yaml.safe_load((workspace / ".work-bundle/project.yaml").read_text())
    repository = metadata["source_repositories"][0]
    assert not repository["remote"]["canonical"]
    assert repository["locator"] == {"type": "manual", "value": "source"}
    assert resolve_anchor_context(project_root=workspace / "source", config_root=config).project_root == workspace / "source"
    for command in (
        run_wb(config, "doctor-workspace", str(workspace)),
        run_orch(config, "repository-preflight", "--workspace-root", str(workspace)),
    ):
        assert command.returncode == 0, command.stdout + command.stderr

    source = workspace / "source"
    git(source, "config", "user.name", "Test")
    git(source, "config", "user.email", "test@example.com")
    (source / "feature.txt").write_text("implemented\n")
    git(source, "add", "feature.txt")
    git(source, "commit", "-qm", "Implement feature")
    with pytest.raises(InfrastructureError) as stale_context:
        resolve_anchor_context(project_root=source, config_root=config)
    assert stale_context.value.code == "WB_INFRASTRUCTURE_OBSERVATION_STALE"
    stale = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    assert '"status": "blocked"' in stale.stdout
    assert "WB_REPOSITORY_OBSERVATION_STALE" in stale.stdout
    refresh = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert refresh.returncode == 0, refresh.stdout + refresh.stderr
    assert resolve_anchor_context(project_root=source, config_root=config).project_root == source
    current = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    assert current.returncode == 0, current.stdout + current.stderr


def test_unborn_capability_does_not_depend_on_caller_repository(tmp_path, monkeypatch):
    from worktree import native_unborn_supported
    outside = tmp_path / 'outside'
    outside.mkdir()
    monkeypatch.chdir(outside)
    assert native_unborn_supported()
    assert list(outside.iterdir()) == []


def test_selected_observation_refresh_preserves_unavailable_sibling(tmp_path):
    config, workspace = initialize(tmp_path)
    args = ('add-workspace-member', str(workspace), '--repository-id', 'other',
            '--name', 'other', '--path', 'other', '--default-branch', 'work')
    proposal = json.loads(run_wb(config, *args, '--dry-run').stdout)['proposal_id']
    added = run_wb(config, *args, '--accepted-proposal-id', proposal, '--apply')
    assert added.returncode == 0, added.stdout + added.stderr
    (workspace / 'other').rename(tmp_path / 'unavailable-other')
    source = workspace / 'source'
    git(source, 'config', 'user.name', 'Test')
    git(source, 'config', 'user.email', 'test@example.com')
    (source / 'feature.txt').write_text('accepted change\n')
    git(source, 'add', 'feature.txt')
    git(source, 'commit', '-qm', 'Implement feature')
    path = config / 'registry/projects.yaml'
    before = path.read_bytes()
    metadata = (workspace / '.work-bundle/project.yaml').read_bytes()
    observed = yaml.safe_load(before)
    selected = next(iter(observed['device_bindings'].values()))['repositories']
    preview = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'none',
                     '--repository-id', 'source', '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    assert path.read_bytes() == before
    applied = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'none',
                     '--repository-id', 'source', '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    after = yaml.safe_load(path.read_text())
    actual = next(iter(after['device_bindings'].values()))['repositories']
    assert actual['source']['observed_head'] == git(source, 'rev-parse', 'HEAD')
    assert actual['other'] == selected['other']
    assert (workspace / '.work-bundle/project.yaml').read_bytes() == metadata
    assert resolve_anchor_context(project_root=source, config_root=config).project_root == source
    current = path.read_bytes()
    repeated = run_wb(config, 'attach-workspace', str(workspace), '--repository-id', 'source', '--apply')
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert path.read_bytes() == current


@pytest.mark.parametrize('damage', ['branch', 'common-directory'])
def test_selected_observation_refresh_refuses_identity_drift(tmp_path, damage):
    config, workspace = initialize(tmp_path)
    path = config / 'registry/projects.yaml'
    if damage == 'branch':
        git(workspace / 'source', 'branch', '-m', 'unexpected')
    else:
        data = yaml.safe_load(path.read_text())
        local = next(iter(data['device_bindings'].values()))['repositories']['source']
        local['git_common_dir'] = str(workspace / '.work-bundle/git/wrong.git')
        path.write_text(yaml.safe_dump(data))
    before = path.read_bytes()
    result = run_wb(config, 'attach-workspace', str(workspace), '--repository-id', 'source', '--apply')
    assert result.returncode == 1
    assert 'WB_INFRASTRUCTURE_OBSERVATION_STALE' in result.stdout
    assert path.read_bytes() == before


def test_add_local_source_replay_preserves_unregistered_origin(tmp_path: Path) -> None:
    config, workspace = initialize(tmp_path)
    args = ("add-workspace-member", str(workspace), "--repository-id", "extra", "--name", "extra", "--path", "extra", "--default-branch", "work")
    preview = run_wb(config, *args, "--dry-run")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)["proposal_id"]
    applied = run_wb(config, *args, "--accepted-proposal-id", proposal, "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert_empty_source(workspace / "extra", "work")
    git(workspace / "extra", "remote", "add", "origin", "https://example.com/user-owned.git")
    metadata_before = (workspace / ".work-bundle/project.yaml").read_bytes()
    registry_before = (config / "registry/projects.yaml").read_bytes()
    replay_preview = run_wb(config, *args, "--dry-run")
    assert replay_preview.returncode == 0, replay_preview.stdout + replay_preview.stderr
    replay_proposal = json.loads(replay_preview.stdout)["proposal_id"]
    replay = run_wb(config, *args, "--accepted-proposal-id", replay_proposal, "--apply")
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == metadata_before
    assert (config / "registry/projects.yaml").read_bytes() == registry_before
    assert git(workspace / "extra", "remote", "get-url", "origin") == "https://example.com/user-owned.git"
    conflict = run_wb(config, *args, "--remote", "https://example.com/other.git", "--dry-run")
    assert conflict.returncode != 0


def test_attach_can_materialize_missing_local_source(tmp_path: Path) -> None:
    config, workspace = initialize(tmp_path)
    source, preserved = workspace / 'source', tmp_path / 'preserved-source'
    git(workspace / '.work-bundle/git/source.git', 'worktree', 'move', str(source), str(preserved))
    preserved_store = tmp_path / 'preserved-source.git'
    (workspace / '.work-bundle/git/source.git').rename(preserved_store)
    git(preserved_store, 'worktree', 'repair', str(preserved))
    result = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert_empty_source(workspace / "source")
    assert Path(git(preserved, 'rev-parse', '--path-format=absolute', '--git-common-dir')) == preserved_store
    assert git_head_observation(preserved) == ''


def test_missing_member_does_not_overwrite_a_retained_source_store(tmp_path: Path) -> None:
    config, workspace = initialize(tmp_path)
    preserved = tmp_path / 'preserved-source'
    (workspace / 'source').rename(preserved)
    store = workspace / '.work-bundle/git/source.git'
    before = (store / 'config').read_bytes(), (preserved / '.git').read_bytes()
    result = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'missing', '--apply')
    assert result.returncode != 0
    assert 'WB_MANAGED_SOURCE_COLLISION' in result.stdout
    assert before == ((store / 'config').read_bytes(), (preserved / '.git').read_bytes())
    assert not (workspace / 'source').exists()


@pytest.mark.parametrize("action", ["--dry-run", "--apply"])
def test_init_preflights_all_local_targets_before_writing(tmp_path: Path, action: str) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    (workspace / "second").mkdir(parents=True)
    marker = workspace / "second/keep.txt"
    marker.write_text("keep")
    registry_before = (config / "registry/projects.yaml").read_bytes()
    result = run_wb(config, "init-workspace", str(workspace), "--slug", "local", "--repository", "first", "--repository", "second", action)
    assert result.returncode != 0
    assert "WB_CONTROL_PLANE_MATERIALIZATION_PATH_EXISTS" in result.stdout
    assert not (workspace / "first").exists()
    assert not (workspace / ".work-bundle").exists()
    assert marker.read_text() == "keep"
    assert (config / "registry/projects.yaml").read_bytes() == registry_before


def test_init_publication_failure_rolls_back_only_created_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = config_root(tmp_path)
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    marker = workspace / "keep.txt"
    marker.write_text("keep")
    registry_before = (config / "registry/projects.yaml").read_bytes()

    def fail_publish(_payloads):
        assert_empty_source(workspace / "source")
        raise OSError("simulated publication failure")

    monkeypatch.setattr(control_plane, "_atomic_publish", fail_publish)
    with pytest.raises(OSError, match="simulated"):
        control_plane.cmd_init_workspace([str(workspace), "--slug", "local", "--repository", "source", "--apply"])
    assert not (workspace / "source").exists()
    assert not (workspace / '.work-bundle/git/source.git').exists()
    assert marker.read_text() == "keep"
    assert (config / "registry/projects.yaml").read_bytes() == registry_before


def test_invalid_git_head_is_not_an_unborn_observation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    subprocess.run(["git", "init", "-q", "--initial-branch", "main", str(source)], check=True)
    (source / ".git/refs/heads/main").write_text("invalid object\n")
    assert git_head_observation(source) is None


def test_missing_git_source_is_not_admitted_as_remote_less(tmp_path: Path) -> None:
    with pytest.raises(control_plane.ControlPlaneError, match="WB_CONTROL_PLANE_BOUND_GIT_INVALID"):
        control_plane._canonical_migration_remote("source", tmp_path / "absent", "", "", "")


def test_missing_head_observation_is_not_a_verified_unborn_head(tmp_path: Path) -> None:
    config, workspace = initialize(tmp_path)
    registry = config / "registry/projects.yaml"
    document = yaml.safe_load(registry.read_text())
    binding = next(iter(document["device_bindings"].values()))
    del binding["repositories"]["source"]["observed_head"]
    registry.write_text(yaml.safe_dump(document, sort_keys=False))
    result = run_orch(config, "repository-preflight", "--workspace-root", str(workspace))
    assert result.returncode != 0
    assert "WB_INFRASTRUCTURE_SCHEMA_INVALID" in result.stderr


def test_manual_directory_with_dangling_git_link_does_not_bypass_validation(tmp_path: Path) -> None:
    config, workspace = initialize(tmp_path)
    source = workspace / "source"
    (source / ".git").rename(tmp_path / "preserved-git")
    try:
        (source / ".git").symlink_to(tmp_path / "missing-git", target_is_directory=True)
    except OSError:
        pytest.skip("Symbolic links are unavailable")
    registry = config / "registry/projects.yaml"
    document = yaml.safe_load(registry.read_text())
    binding = next(iter(document["device_bindings"].values()))
    binding["repositories"]["source"].update(observed_branch="", observed_head="", git_common_dir="")
    registry.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(InfrastructureError):
        resolve_anchor_context(project_root=source, config_root=config)


@pytest.mark.parametrize("declaration", ["../escape", ".work-bundle", "source/source", "source\\source"])
def test_init_refuses_unsafe_local_member_before_effects(tmp_path: Path, declaration: str) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    result = run_wb(config, "init-workspace", str(workspace), "--slug", "local", "--repository", declaration, "--apply")
    assert result.returncode != 0, result.stdout + result.stderr
    assert not workspace.exists()


def test_explicit_metadata_migration_preserves_remote_less_source(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace, _, head = make_v3_workspace(tmp_path)
    source = workspace / "source-main"
    git(source, "remote", "remove", "origin")
    metadata = workspace / ".work-bundle/project.yaml"
    document = yaml.safe_load(metadata.read_text())
    document["source_repositories"][0]["remote"] = ""
    metadata.write_text(yaml.safe_dump(document, sort_keys=False))
    preview = run_wb(config, "migrate-control-plane", str(workspace), "--dry-run")
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)["migration"]["proposal_id"]
    result = run_wb(config, "migrate-control-plane", str(workspace), "--accepted-proposal-id", proposal, "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(source, "remote") == ""
    assert git(source, "rev-parse", "HEAD") == head
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr


def test_new_registration_separates_working_and_release_roles(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    args = ('init-workspace', str(workspace), '--slug', 'local', '--repository', 'source',
            '--working-branch', 'source=wb', '--release-branch', 'source=master',
            '--protected-pattern', 'source=team/release/*')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    applied = run_wb(config, *args, '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    repository = yaml.safe_load((workspace / '.work-bundle/project.yaml').read_text())['source_repositories'][0]
    assert repository['default_branch'] == 'wb'
    assert repository['branch_policy'] == {'schema_version': 1, 'release_branch': 'master', 'protected_patterns': ['team/release/*']}
    source = workspace / 'source'
    assert git(source, 'symbolic-ref', 'HEAD') == 'refs/heads/wb'
    assert git_head_observation(source) == ''
    assert git(source, 'ls-files') == git(source, 'remote') == ''


@pytest.mark.parametrize('branch', ['main', 'release/v1', 'team/release/v1'])
def test_new_registration_protected_branch_refusal_is_inert(tmp_path: Path, branch: str) -> None:
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    registry = (config / 'registry/projects.yaml').read_bytes()
    for action in ('--dry-run', '--apply'):
        result = run_wb(config, 'init-workspace', str(workspace), '--slug', 'local', '--repository', 'source',
                        '--working-branch', f'source={branch}', '--protected-pattern', 'source=team/release/*', action)
        assert result.returncode == 1, result.stdout + result.stderr
        assert json.loads(result.stdout)['failure_code'] == 'WB_WORKING_BRANCH_PROTECTED'
        assert not workspace.exists()
        assert (config / 'registry/projects.yaml').read_bytes() == registry


def test_native_unborn_capability_refuses_preview_and_apply_before_effects(tmp_path: Path, monkeypatch, capsys) -> None:
    import worktree
    config = config_root(tmp_path)
    monkeypatch.setenv('HOME', str(config.parent))
    monkeypatch.setenv('USERPROFILE', str(config.parent))
    monkeypatch.setattr(worktree, 'native_unborn_supported', lambda: False)
    workspace = tmp_path / 'workspace'
    before = (config / 'registry/projects.yaml').read_bytes()
    for action in ('--dry-run', '--apply'):
        assert control_plane.cmd_init_workspace([str(workspace), '--slug', 'local', '--repository', 'source', action]) == 1
        assert json.loads(capsys.readouterr().out)['failure_code'] == 'WB_MANAGED_SOURCE_UNBORN_UNSUPPORTED'
        assert not workspace.exists()
        assert (config / 'registry/projects.yaml').read_bytes() == before


def test_supplied_remote_facts_are_distinct_from_unknown_evidence(tmp_path: Path) -> None:
    config = config_root(tmp_path)
    for supplied in (False, True):
        workspace = tmp_path / ('known' if supplied else 'unknown')
        args = ['init-workspace', str(workspace), '--slug', 'evidence', '--repository', 'source=https://example.test/source.git']
        if supplied:
            args += ['--remote-default-branch', 'source=trunk', '--remote-protected-pattern', 'source=team/*']
        preview = run_wb(config, *args, '--dry-run')
        assert preview.returncode == 0, preview.stdout + preview.stderr
        evidence = json.loads(preview.stdout)['branch_evidence']['source']
        assert evidence['default_evidence'] == ('supplied' if supplied else 'unknown')
        assert evidence['protection_evidence'] == ('supplied-additions' if supplied else 'unknown')
        applied = run_wb(config, *args, '--apply')
        assert applied.returncode == 0, applied.stdout + applied.stderr
        selected = yaml.safe_load((workspace / '.work-bundle/project.yaml').read_text())['source_repositories'][0]
        assert selected['branch_policy']['release_branch'] == ('trunk' if supplied else 'main')
        assert selected['branch_policy']['protected_patterns'] == (['team/*'] if supplied else [])
        assert not (workspace / 'source').exists()
