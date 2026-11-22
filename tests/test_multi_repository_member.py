"""Public lifecycle regression tests for adding members to a non-Git v4 root."""
import json
import os
from pathlib import Path
import subprocess

import pytest
import yaml

from test_control_plane_v4 import (
    add_workspace_member_args, config_root, git, init_one_member_v4, make_remote, run_wb,
)
from worktree import materialize_source


@pytest.fixture
def multi(tmp_path):
    config = config_root(tmp_path)
    remote, _, _ = make_remote(tmp_path, "source")
    workspace = tmp_path / "workspace"
    result = run_wb(config, "init-workspace", str(workspace), "--slug", "multi",
                    "--perspective-source", "bundled", "--perspective-id", "software-development",
                    "--repository", f"source-main={remote}", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    result = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    member_remote, _, _ = make_remote(tmp_path, "new-source")
    return config, workspace, member_remote


def propose(config, workspace, remote, **kwargs):
    result = run_wb(config, *add_workspace_member_args(workspace, remote, **kwargs), "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def apply(config, workspace, remote, proposal, **kwargs):
    return run_wb(config, *add_workspace_member_args(workspace, remote, **kwargs),
                  "--accepted-proposal-id", proposal["proposal_id"], "--apply")


def deferred_args(workspace, *, replay_key="replay-c02", default_branch="work"):
    return [
        "defer-workspace-member", str(workspace),
        "--repository-id", "execution-flow",
        "--name", "execution-flow",
        "--path", "execution-flow",
        "--default-branch", default_branch,
        "--replay-key", replay_key,
    ]


def attach_deferred_args(workspace, remote):
    return [
        "attach-deferred-remote", str(workspace),
        "--repository-id", "execution-flow",
        "--remote", str(remote),
    ]


def test_deferred_remote_apply_replay_and_attach_are_portable_and_idempotent(multi):
    config, workspace, remote = multi
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    member_path = workspace / "execution-flow"

    dry = run_wb(config, *deferred_args(workspace), "--dry-run")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    proposal = json.loads(dry.stdout)
    assert proposal["member"]["remote"] is None
    assert proposal["member"]["materialization"] == "deferred"
    assert proposal["member"]["device_binding"] is None
    assert not member_path.exists()

    applied = run_wb(
        config, *deferred_args(workspace), "--accepted-proposal-id", proposal["proposal_id"], "--apply"
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert not member_path.exists()
    portable = yaml.safe_load(metadata.read_text())
    deferred = portable["source_repositories"][-1]
    assert deferred["remote"]["canonical"] is None
    assert deferred["materialization"] == {"required": True, "state": "deferred"}
    assert deferred["deferred_remote"]["replay_key"] == "replay-c02"
    bindings = yaml.safe_load(registry.read_text())["device_bindings"]
    assert "execution-flow" not in next(iter(bindings.values()))["repositories"]
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    generic_attach = run_wb(config, "attach-workspace", str(workspace), "--materialize", "missing", "--apply")
    assert generic_attach.returncode == 0, generic_attach.stdout + generic_attach.stderr
    assert not member_path.exists()

    before = metadata.read_bytes(), registry.read_bytes()
    replay = run_wb(
        config, *deferred_args(workspace), "--accepted-proposal-id", proposal["proposal_id"], "--apply"
    )
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert json.loads(replay.stdout)["replay"] is True
    assert json.loads(replay.stdout)["changed_files"] == []
    assert before == (metadata.read_bytes(), registry.read_bytes())

    attach_dry = run_wb(config, *attach_deferred_args(workspace, remote), "--dry-run")
    assert attach_dry.returncode == 0, attach_dry.stdout + attach_dry.stderr
    attached = run_wb(
        config,
        *attach_deferred_args(workspace, remote),
        "--accepted-proposal-id", json.loads(attach_dry.stdout)["proposal_id"],
        "--apply",
    )
    assert attached.returncode == 0, attached.stdout + attached.stderr
    record = json.loads(attached.stdout)["member"]
    assert record["materialization"] == "attached"
    assert set(record["device_binding"]) == {
        "device_id", "checkout_path_token", "remote_fingerprint", "observed_revision", "observed_tree"
    }
    assert git(member_path, "branch", "--show-current") == "work"
    assert yaml.safe_load(metadata.read_text())["source_repositories"][-1]["materialization"]["state"] == "attached"


def test_deferred_remote_attach_rejects_stale_and_collision_without_mutation(multi):
    config, workspace, remote = multi
    proposal = json.loads(run_wb(config, *deferred_args(workspace), "--dry-run").stdout)
    applied = run_wb(
        config, *deferred_args(workspace), "--accepted-proposal-id", proposal["proposal_id"], "--apply"
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    attach = json.loads(run_wb(config, *attach_deferred_args(workspace, remote), "--dry-run").stdout)
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    metadata.write_text(metadata.read_text() + "owner_field: changed\n")
    before = metadata.read_bytes(), registry.read_bytes()
    stale = run_wb(
        config,
        *attach_deferred_args(workspace, remote),
        "--accepted-proposal-id", attach["proposal_id"],
        "--apply",
    )
    assert stale.returncode == 1
    assert json.loads(stale.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROPOSAL_STALE"
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert not (workspace / "execution-flow").exists()

    fresh = json.loads(run_wb(config, *attach_deferred_args(workspace, remote), "--dry-run").stdout)
    (workspace / "execution-flow").mkdir()
    before = metadata.read_bytes(), registry.read_bytes()
    collision = run_wb(
        config,
        *attach_deferred_args(workspace, remote),
        "--accepted-proposal-id", fresh["proposal_id"],
        "--apply",
    )
    assert collision.returncode == 1
    assert json.loads(collision.stdout)["failure_code"] == "WB_CONTROL_PLANE_MEMBER_COLLISION"
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert (workspace / "execution-flow").is_dir()


def test_deferred_remote_attach_interruption_rolls_back_and_retry_converges(multi, monkeypatch, capsys):
    import control_plane

    config, workspace, remote = multi
    proposal = json.loads(run_wb(config, *deferred_args(workspace), "--dry-run").stdout)
    applied = run_wb(
        config, *deferred_args(workspace), "--accepted-proposal-id", proposal["proposal_id"], "--apply"
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    attach = json.loads(run_wb(config, *attach_deferred_args(workspace, remote), "--dry-run").stdout)
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes()
    original_publish = control_plane._atomic_publish
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setattr(control_plane, "_atomic_publish", lambda payloads: (_ for _ in ()).throw(OSError("injected")))

    result = control_plane.cmd_attach_deferred_remote(
        attach_deferred_args(workspace, remote)[1:]
        + ["--accepted-proposal-id", attach["proposal_id"], "--apply"]
    )

    assert result == 1
    assert json.loads(capsys.readouterr().out)["failure_code"] == "WB_CONTROL_PLANE_TRANSACTION_FAILED"
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert not (workspace / "execution-flow").exists()

    monkeypatch.setattr(control_plane, "_atomic_publish", original_publish)
    retried = run_wb(
        config,
        *attach_deferred_args(workspace, remote),
        "--accepted-proposal-id", attach["proposal_id"],
        "--apply",
    )
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert json.loads(retried.stdout)["member"]["materialization"] == "attached"


def test_deferred_remote_composite_attach_rejects_external_git_common_dir(tmp_path):
    config, workspace, remote, _ = init_one_member_v4(tmp_path / "workspace")
    proposal = json.loads(
        run_wb(config, *deferred_args(workspace, default_branch="main-local"), "--dry-run").stdout
    )
    applied = run_wb(
        config,
        *deferred_args(workspace, default_branch="main-local"),
        "--accepted-proposal-id", proposal["proposal_id"],
        "--apply",
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr

    external = tmp_path / "external-owner"
    subprocess.run(["git", "clone", "-q", str(remote), str(external)], check=True)
    git(external, "branch", "main-local")
    member = workspace / "execution-flow"
    git(external, "worktree", "add", "-q", str(member), "main-local")
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes()

    attach = run_wb(config, *attach_deferred_args(workspace, remote), "--dry-run")

    assert attach.returncode == 1
    assert json.loads(attach.stdout)["failure_code"] == "WB_CONTROL_PLANE_BOUND_GIT_INVALID:execution-flow"
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert Path(git(member, "rev-parse", "--path-format=absolute", "--git-common-dir")).is_relative_to(external)


@pytest.mark.parametrize("adopt", [False, True])
def test_multi_member_add_preserves_mode_and_replays_without_root_git(multi, adopt):
    config, workspace, remote = multi
    member = workspace / "execution-flow"
    if adopt:
        materialize_source(workspace, member, 'execution-flow', str(remote), 'work')
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    original = metadata.read_text()
    # Extra top-level fields must not capture the appended repository block.
    original = original + "custom_owner_field: retained\n"
    metadata.write_text(original)
    before = metadata.read_bytes(), registry.read_bytes()
    proposal = propose(config, workspace, remote)
    assert proposal["proposal"]["target_mode"] == "multi-repository"
    assert proposal["proposal"]["exclude_patterns"] == []
    assert before == (metadata.read_bytes(), registry.read_bytes())
    result = apply(config, workspace, remote, proposal)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "mode: multi-repository" in metadata.read_text()
    assert "custom_owner_field: retained" in metadata.read_text()
    assert not (workspace / ".git").exists()
    assert git(member, "rev-parse", "HEAD") == git(remote, "rev-parse", "HEAD")
    portable = yaml.safe_load(metadata.read_text())
    assert len(portable["source_repositories"]) == 2
    assert portable["source_repositories"][1]["workspace_binding"] == {"type": "member", "name": "execution-flow"}
    binding = yaml.safe_load(registry.read_text())["device_bindings"][portable["workspace"]["id"]]
    assert binding["repositories"]["execution-flow"]["checkout_kind"] == "managed-worktree"
    before = metadata.read_bytes(), registry.read_bytes()
    replay = apply(config, workspace, remote, propose(config, workspace, remote))
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert json.loads(replay.stdout)["replay"] is True
    assert json.loads(replay.stdout)["changed_files"] == []
    assert before == (metadata.read_bytes(), registry.read_bytes())
    for command in ("doctor-workspace", "attach-workspace"):
        extra = ("--materialize", "none", "--apply") if command == "attach-workspace" else ()
        checked = run_wb(config, command, str(workspace), *extra)
        assert checked.returncode == 0, checked.stdout + checked.stderr
    assert not (workspace / ".git").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows chmod does not deny directory writes")
@pytest.mark.parametrize("adopt", [False, True])
def test_multi_member_failure_preserves_existing_and_removes_only_owned_checkout(multi, adopt):
    config, workspace, remote = multi
    member = workspace / "execution-flow"
    if adopt:
        materialize_source(workspace, member, 'execution-flow', str(remote), 'work')
    proposal = propose(config, workspace, remote)
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes()
    os.chmod(config / "registry", 0o555)
    try:
        result = apply(config, workspace, remote, proposal)
    finally:
        os.chmod(config / "registry", 0o755)
    assert result.returncode == 1
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_TRANSACTION_FAILED"
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert member.exists() is adopt
    assert (workspace / '.work-bundle/git/execution-flow.git').exists() is adopt
    assert not (workspace / ".git").exists()


def test_new_member_publication_refuses_ordinary_checkout_without_converting_it(multi):
    config, workspace, remote = multi
    member = workspace / 'execution-flow'
    subprocess.run(['git', 'clone', '-q', str(remote), str(member)], check=True)
    git(member, 'checkout', '-b', 'work')
    metadata, registry = workspace / '.work-bundle/project.yaml', config / 'registry/projects.yaml'
    before = metadata.read_bytes(), registry.read_bytes(), git(member, 'rev-parse', 'HEAD')
    result = run_wb(config, *add_workspace_member_args(workspace, remote), '--dry-run')
    assert result.returncode == 1
    assert json.loads(result.stdout)['failure_code'] == 'WB_MANAGED_SOURCE_CONVERSION_REQUIRED'
    assert (member / '.git').is_dir()
    assert before == (metadata.read_bytes(), registry.read_bytes(), git(member, 'rev-parse', 'HEAD'))
    assert not (workspace / '.work-bundle/git/execution-flow.git').exists()


def test_multi_member_rejects_stale_proposal_and_name_path_disagreement(multi):
    config, workspace, remote = multi
    proposal = propose(config, workspace, remote)
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.write_text(metadata.read_text() + "custom_field: changed\n")
    result = apply(config, workspace, remote, proposal)
    assert json.loads(result.stdout)["failure_code"] == "WB_CONTROL_PLANE_PROPOSAL_STALE"
    result = run_wb(config, *add_workspace_member_args(workspace, remote, path="different"), "--dry-run")
    assert result.returncode == 1
    assert not (workspace / "execution-flow").exists()


@pytest.mark.parametrize("unsafe", ["symlink", "external-git-store", "wrong-branch", "dirty"])
def test_multi_member_rejects_unsafe_existing_checkout_without_mutation(multi, tmp_path, unsafe):
    config, workspace, remote = multi
    member = workspace / "execution-flow"
    external = tmp_path / "external"
    if unsafe == "symlink":
        subprocess.run(["git", "clone", "-q", str(remote), str(external)], check=True)
        member.symlink_to(external, target_is_directory=True)
    elif unsafe == "external-git-store":
        subprocess.run(["git", "clone", "-q", str(remote), str(external)], check=True)
        git(external, "worktree", "add", "--detach", str(member), "HEAD")
        git(member, "checkout", "-b", "main-local")
    else:
        subprocess.run(["git", "clone", "-q", str(remote), str(member)], check=True)
        if unsafe == "wrong-branch":
            git(member, "checkout", "-b", "other")
        else:
            (member / "user.txt").write_text("preserve me")
    metadata = workspace / ".work-bundle/project.yaml"
    registry = config / "registry/projects.yaml"
    before = metadata.read_bytes(), registry.read_bytes()
    kwargs = {"default_branch": "main-local"} if unsafe == "external-git-store" else {}
    result = run_wb(config, *add_workspace_member_args(workspace, remote, **kwargs), "--dry-run")
    assert result.returncode == 1
    assert before == (metadata.read_bytes(), registry.read_bytes())
    assert member.exists()
    assert not (workspace / ".git").exists()


def test_multi_member_refuses_missing_required_existing_source(multi):
    config, workspace, remote = multi
    (workspace / "source-main").rename(workspace / "source-moved")
    result = run_wb(config, *add_workspace_member_args(workspace, remote), "--dry-run")
    assert result.returncode == 1
    assert "source-main" in result.stdout
    assert not (workspace / "execution-flow").exists()


@pytest.mark.parametrize("name", [".git", "script", "credentials", ".work-bundle", "../escape"])
def test_multi_member_rejects_reserved_or_escaping_paths(multi, name):
    config, workspace, remote = multi
    result = run_wb(config, *add_workspace_member_args(workspace, remote, name=name, path=name), "--dry-run")
    assert result.returncode == 1
    assert "MEMBER_PATH" in result.stdout
    assert not (workspace / ".git").exists()


@pytest.mark.parametrize("damage", ["missing", "kind", "path"])
def test_multi_member_replay_refuses_incomplete_binding(multi, damage):
    config, workspace, remote = multi
    result = apply(config, workspace, remote, propose(config, workspace, remote))
    assert result.returncode == 0, result.stdout + result.stderr
    registry = config / "registry/projects.yaml"
    data = yaml.safe_load(registry.read_text())
    binding = next(iter(data["device_bindings"].values()))["repositories"]
    if damage == "missing":
        del binding["execution-flow"]
    elif damage == "kind":
        binding["execution-flow"]["checkout_kind"] = "nested-member"
    else:
        binding["execution-flow"]["project_root"] = str(workspace / "source-main")
    registry.write_text(yaml.safe_dump(data, sort_keys=False))
    before = registry.read_bytes()
    dry = run_wb(config, *add_workspace_member_args(workspace, remote), "--dry-run")
    if dry.returncode == 0:
        result = apply(config, workspace, remote, json.loads(dry.stdout))
    else:
        result = dry
    assert result.returncode == 1
    assert before == registry.read_bytes()
    assert not (workspace / ".git").exists()


def test_multi_member_add_only_and_collisions(multi, tmp_path):
    config, workspace, remote = multi
    result = apply(config, workspace, remote, propose(config, workspace, remote))
    assert result.returncode == 0, result.stdout + result.stderr
    second, _, _ = make_remote(tmp_path, "second-source")
    args = {"repository_id": "second", "name": "second", "path": "second"}
    result = apply(config, workspace, second, propose(config, workspace, second, **args), **args)
    assert result.returncode == 0, result.stdout + result.stderr
    metadata = workspace / ".work-bundle/project.yaml"
    before = metadata.read_bytes()
    result = run_wb(config, *add_workspace_member_args(workspace, second), "--dry-run")
    assert result.returncode == 1
    assert before == metadata.read_bytes()
    assert len(yaml.safe_load(before)["source_repositories"]) == 3


def test_selected_policy_adoption_preserves_release_other_members_and_unknown_data(multi):
    config, workspace, remote = multi
    added = apply(config, workspace, remote, propose(config, workspace, remote))
    assert added.returncode == 0, added.stdout + added.stderr
    # Build an old readable member declaration on its release branch.
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    selected = document['source_repositories'][0]
    source = workspace / selected['workspace_binding']['name']
    git(source, 'checkout', 'main')
    selected['default_branch'] = 'main'
    selected.pop('branch_policy', None)
    selected['owner_extension'] = {'preserve': [1, 2]}
    document['owner_extension'] = {'portable': True}
    metadata.write_text(yaml.safe_dump(document, sort_keys=False))
    refresh = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'none', '--apply')
    assert refresh.returncode == 0, refresh.stdout + refresh.stderr
    release = git(source, 'rev-parse', 'main')
    git(source, 'worktree', 'add', '-b', 'isolated-descendant', str(workspace.parent / 'descendant'), 'main')
    git(source, 'config', 'custom.owner', 'keep')
    registry = config / 'registry/projects.yaml'
    before_registry = yaml.safe_load(registry.read_text())
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', selected['id'],
            '--working-branch', 'wb', '--release-branch', 'main', '--protected-pattern', 'team/release/*')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)['proposal_id']
    assert git(source, 'branch', '--show-current') == 'main'
    applied = run_wb(config, *args, '--accepted-proposal-id', proposal, '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    after = yaml.safe_load(metadata.read_text())
    assert after['owner_extension'] == document['owner_extension']
    assert after['source_repositories'][0]['owner_extension'] == selected['owner_extension']
    assert after['source_repositories'][1:] == document['source_repositories'][1:]
    assert after['source_repositories'][0]['default_branch'] == 'wb'
    assert after['source_repositories'][0]['branch_policy']['protected_patterns'] == ['team/release/*']
    assert git(source, 'branch', '--show-current') == 'wb'
    assert git(source, 'rev-parse', 'main') == git(source, 'rev-parse', 'HEAD') == release
    assert git(source, 'status', '--porcelain') == ''
    assert git(source, 'config', 'custom.owner') == 'keep'
    assert git(workspace.parent / 'descendant', 'branch', '--show-current') == 'isolated-descendant'
    after_registry = yaml.safe_load(registry.read_text())
    binding = next(iter(after_registry['device_bindings'].values()))
    assert binding['repositories'][selected['id']]['observed_branch'] == 'wb'
    assert before_registry['projects'] == after_registry['projects']
    previous_binding = next(iter(before_registry['device_bindings'].values()))
    assert binding['repositories']['execution-flow'] == previous_binding['repositories']['execution-flow']


def test_legacy_descriptive_policy_is_readable_but_adoption_preserves_provenance(multi):
    config, workspace, _ = multi
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    selected = document['source_repositories'][0]
    source = workspace / selected['workspace_binding']['name']
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', selected['id'],
            '--working-branch', 'new-working', '--release-branch', 'main')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)['proposal_id']
    selected['branch_policy'] = {
        'baseline_commit': 'a' * 40, 'baseline_tag': 'smart-brew-baseline-2026-10-12',
        'development_branch': 'dev/smart-brew', 'initial_base_branch': 'dev/dtm-rpg',
        'initial_base_commit': 'b' * 40, 'initial_base_workspace': 'DataWarehouse',
        'merge_back_to_initial_base': False, 'upstream': 'origin/dev/smart-brew',
    }
    metadata.write_text(yaml.safe_dump(document, sort_keys=False))
    registry = config / 'registry/projects.yaml'
    common = Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    def observation():
        return (metadata.read_bytes(), registry.read_bytes(), git(source, 'show-ref'),
                git(source, 'symbolic-ref', 'HEAD'), (common / 'config').read_bytes())
    before = observation()
    readable = run_wb(config, 'doctor-workspace', str(workspace))
    assert readable.returncode == 0, readable.stdout + readable.stderr
    for action in (('--dry-run',), ('--accepted-proposal-id', proposal, '--apply')):
        refused = run_wb(config, *args, *action)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert json.loads(refused.stdout)['failure_code'] == 'WB_CONTROL_PLANE_LEGACY_BRANCH_POLICY_PRESERVATION_REQUIRED'
        assert observation() == before


def test_policy_adoption_refuses_dirty_and_stale_without_effects(multi):
    config, workspace, _ = multi
    metadata = workspace / '.work-bundle/project.yaml'
    selected = yaml.safe_load(metadata.read_text())['source_repositories'][0]
    source = workspace / selected['workspace_binding']['name']
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', selected['id'], '--working-branch', 'wb')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)['proposal_id']
    old = git(source, 'symbolic-ref', 'HEAD'), metadata.read_bytes(), (config / 'registry/projects.yaml').read_bytes()
    (source / 'DIRTY').write_text('preserve')
    refused = run_wb(config, *args, '--accepted-proposal-id', proposal, '--apply')
    assert refused.returncode == 1
    assert 'CHECKOUT_DIRTY' in refused.stdout
    assert old == (git(source, 'symbolic-ref', 'HEAD'), metadata.read_bytes(), (config / 'registry/projects.yaml').read_bytes())
    (source / 'DIRTY').unlink()
    git(source, 'branch', 'wb', 'HEAD')
    stale = run_wb(config, *args, '--accepted-proposal-id', proposal, '--apply')
    assert stale.returncode == 1
    assert 'PROPOSAL_STALE' in stale.stdout
    assert old == (git(source, 'symbolic-ref', 'HEAD'), metadata.read_bytes(), (config / 'registry/projects.yaml').read_bytes())


def test_new_dispatch_routes_use_current_handler_protocol(monkeypatch):
    import importlib
    import sys

    work_bundle_scripts = Path(__file__).resolve().parents[1] / "scripts/work-bundle"
    module_names = ("core", "doctor", "dispatcher")
    previous = {name: sys.modules.get(name) for name in module_names}
    for name in module_names:
        sys.modules.pop(name, None)
    monkeypatch.syspath_prepend(str(work_bundle_scripts))
    try:
        dispatcher = importlib.import_module("dispatcher")
        calls = []
        monkeypatch.setattr(dispatcher, 'cmd_execution_workspace', lambda action, args: calls.append((action, args)) or 17)
        monkeypatch.setattr(dispatcher, 'cmd_set_repository_branch_policy', lambda args: calls.append(('policy', args)) or 19)
        routes = dispatcher.command_routes()
        assert routes['execution-workspace-integrate'](['payload']) == 17
        assert routes['set-repository-branch-policy'](['selected']) == 19
        assert calls == [('integrate', ['payload']), ('policy', ['selected'])]
    finally:
        for name in module_names:
            sys.modules.pop(name, None)
            if previous[name] is not None:
                sys.modules[name] = previous[name]


def test_policy_adoption_publication_failure_restores_checkout_and_metadata(multi, monkeypatch, capsys):
    import control_plane
    config, workspace, _ = multi
    metadata = workspace / '.work-bundle/project.yaml'
    selected = yaml.safe_load(metadata.read_text())['source_repositories'][0]
    source = workspace / selected['workspace_binding']['name']
    args = [str(workspace), '--repository-id', selected['id'], '--working-branch', 'rollback-work']
    monkeypatch.setenv('HOME', str(config.parent))
    monkeypatch.setenv('USERPROFILE', str(config.parent))
    assert control_plane.cmd_set_repository_branch_policy([*args, '--dry-run']) == 0
    proposal = json.loads(capsys.readouterr().out)['proposal_id']
    registry = config / 'registry/projects.yaml'
    common = Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    before = metadata.read_bytes(), registry.read_bytes(), git(source, 'show-ref'), git(source, 'symbolic-ref', 'HEAD'), (common / 'config').read_bytes()
    def fail_publish(_):
        assert git(source, 'branch', '--show-current') == 'rollback-work'
        raise OSError('publication failed')
    monkeypatch.setattr(control_plane, '_atomic_publish', fail_publish)
    assert control_plane.cmd_set_repository_branch_policy([*args, '--accepted-proposal-id', proposal, '--apply']) == 1
    assert json.loads(capsys.readouterr().out)['failure_code'] == 'WB_CONTROL_PLANE_TRANSACTION_FAILED'
    assert before == (metadata.read_bytes(), registry.read_bytes(), git(source, 'show-ref'), git(source, 'symbolic-ref', 'HEAD'), (common / 'config').read_bytes())
    assert git(source, 'status', '--porcelain') == ''


def test_member_declared_release_and_repository_additions_cannot_be_omitted(multi):
    config, workspace, remote = multi
    metadata = workspace / '.work-bundle/project.yaml'
    registry = config / 'registry/projects.yaml'
    before = metadata.read_bytes(), registry.read_bytes()
    for extras in (('--release-branch', 'work'), ('--protected-pattern', 'work')):
        result = run_wb(config, *add_workspace_member_args(workspace, remote), *extras, '--dry-run')
        assert result.returncode == 1
        assert json.loads(result.stdout)['failure_code'] == 'WB_WORKING_BRANCH_PROTECTED'
        assert before == (metadata.read_bytes(), registry.read_bytes())
        assert not (workspace / 'execution-flow').exists()


def _native_policy_writer(workspace, source, runtime, repository_id, workspace_id, state, *, isolated=False):
    """Persist a real native registration and store-validated ownership binding."""
    import importlib.util
    import sys
    import execution_workspace as ew

    target = source
    if isolated:
        registered = ew.prepare_worktree(source, workspace_id=workspace_id, execution_id='policy-writer',
            repository_id=repository_id, branch='work/policy-writer', created_for='task-policy-writer',
            runtime_root=runtime, cleanup_policy='manual', workspace_root=workspace)
        target = Path(registered['execution_workspace_state']['path'])
    else:
        registered = ew.register_existing(source, workspace_id=workspace_id, execution_id='policy-writer',
            repository_id=repository_id, created_for='task-policy-writer', owner='user',
            runtime_root=runtime, workspace_root=workspace)
    script = Path(ew.__file__).resolve().parents[1] / 'orchestration/execution_context.py'
    prior_path, prior_core = sys.path[:], sys.modules.get('core')
    try:
        sys.path.insert(0, str(script.parent))
        spec = importlib.util.spec_from_file_location('_policy_writer_execution_context', script)
        ec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ec)
        cp = ec._completion_provenance_module()
        store = workspace / '.work-bundle/runtime/completion-provenance'
        ownership = cp.execution_binding_ownership(store, binding_id='binding:plan-policy-writer:task-policy-writer',
            target_kind='isolated_worktree' if isolated else 'git_backed', owner='task-policy-writer')
        if state != 'active':
            owner = cp._load_failure_ownership(cp.ManagedProvenanceStore(store), ownership['binding_id'])
            owner = owner.record_failure('foreign-repair', 'selected writer retains current repair')
            if state == 'rereview':
                owner = owner.complete_repair('foreign-repair', 'foreign-review')
            ownership = owner.to_dict()
        binding = {
            'plan_id': 'plan-policy-writer', 'task_id': 'task-policy-writer', 'workspace_id': workspace_id,
            'execution_id': 'policy-writer', 'repository_id': repository_id, 'runtime_root': str(runtime),
            'control_root': str(workspace), 'execution_path': str(target), 'state_path': registered['state_path'],
            'git_identity': registered['git_identity'], 'mutating': True, 'ownership': ownership,
        }
        ec._persist_binding(binding, workspace)
        assert ec._load_task_binding_ownership(workspace, binding['plan_id'], binding['task_id']) == binding
        return target
    finally:
        sys.path[:] = prior_path
        if prior_core is None:
            sys.modules.pop('core', None)
        else:
            sys.modules['core'] = prior_core


@pytest.mark.parametrize('state', ['active', 'repair', 'rereview'])
@pytest.mark.parametrize('action', ['--dry-run', '--apply'])
def test_selected_policy_adoption_refuses_actual_native_writer(multi, tmp_path, state, action):
    config, workspace, _ = multi
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    repository = document['source_repositories'][0]
    source = workspace / repository['workspace_binding']['name']
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', repository['id'],
            '--working-branch', 'writer-safe-work')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal_id = json.loads(preview.stdout)['proposal_id']
    _native_policy_writer(workspace, source, tmp_path / 'writer-runtime', repository['id'],
                          document['workspace']['id'], state)
    registry = config / 'registry/projects.yaml'
    before = metadata.read_bytes(), registry.read_bytes(), git(source, 'symbolic-ref', 'HEAD'), git(source, 'show-ref'), git(source, 'status', '--porcelain')
    owner_files = {str(path): path.read_bytes() for path in (workspace / '.work-bundle/runtime').rglob('*') if path.is_file()}
    extra = ('--accepted-proposal-id', proposal_id) if action == '--apply' else ()
    refused = run_wb(config, *args, *extra, action)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert json.loads(refused.stdout)['failure_code'] == 'WB_EXECUTION_INTEGRATION_TARGET_OWNED'
    assert before == (metadata.read_bytes(), registry.read_bytes(), git(source, 'symbolic-ref', 'HEAD'), git(source, 'show-ref'), git(source, 'status', '--porcelain'))
    assert owner_files == {str(path): path.read_bytes() for path in (workspace / '.work-bundle/runtime').rglob('*') if path.is_file()}


def test_selected_policy_adoption_permits_native_isolated_source_origin(multi, tmp_path):
    config, workspace, _ = multi
    document = yaml.safe_load((workspace / '.work-bundle/project.yaml').read_text())
    repository = document['source_repositories'][0]
    source = workspace / repository['workspace_binding']['name']
    descendant = _native_policy_writer(workspace, source, tmp_path / 'writer-runtime', repository['id'],
                                       document['workspace']['id'], 'active', isolated=True)
    before = git(descendant, 'symbolic-ref', 'HEAD'), git(descendant, 'rev-parse', 'HEAD'), git(descendant, 'status', '--porcelain')
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', repository['id'],
            '--working-branch', 'isolated-safe-work')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    applied = run_wb(config, *args, '--accepted-proposal-id', json.loads(preview.stdout)['proposal_id'], '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert git(source, 'branch', '--show-current') == 'isolated-safe-work'
    assert before == (git(descendant, 'symbolic-ref', 'HEAD'), git(descendant, 'rev-parse', 'HEAD'), git(descendant, 'status', '--porcelain'))


@pytest.mark.parametrize('device_state', ['unregistered', 'pending'])
def test_legacy_unmaterialized_member_can_adopt_policy_then_attach(tmp_path, device_state):
    config = config_root(tmp_path)
    remote, _, release_head = make_remote(tmp_path, 'legacy-release')
    workspace = tmp_path / 'workspace'
    initialized = run_wb(config, 'init-workspace', str(workspace), '--slug', 'legacy',
                         '--repository', f'source={remote}', '--apply')
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    selected = document['source_repositories'][0]
    selected['default_branch'] = 'main'
    selected.pop('branch_policy')
    selected['owner_extension'] = {'preserve': [1, 2]}
    document['owner_extension'] = {'portable': True}
    document['source_repositories'].append({
        'id': 'other', 'role': 'source', 'remote': {'canonical': None, 'aliases': []},
        'default_branch': 'other-work', 'workspace_binding': {'type': 'member', 'name': 'other'},
        'materialization': {'required': True, 'state': 'deferred'}, 'operation_policy': 'inherit',
        'deferred_remote': {'proposal_id': 'drm-other', 'transaction_id': 'drt-other', 'replay_key': 'other'},
        'owner_extension': {'keep': True},
    })
    metadata.write_text(yaml.safe_dump(document, sort_keys=False))
    registry = config / 'registry/projects.yaml'
    registry_document = yaml.safe_load(registry.read_text())
    if device_state == 'unregistered':
        registry_document['device_bindings'].pop(document['workspace']['id'])
    registry_document['owner_extension'] = {'registry': True}
    registry_document['device_bindings']['foreign-workspace'] = {
        'slug': 'foreign', 'workspace_root': str(tmp_path / 'foreign'), 'repositories': {},
        'owner_extension': 'retain',
    }
    registry.write_text(yaml.safe_dump(registry_document, sort_keys=False))
    registry_before = registry.read_bytes()
    rejected = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'missing', '--apply')
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)['failure_code'] == 'WB_WORKING_BRANCH_PROTECTED'
    args = ('set-repository-branch-policy', str(workspace), '--repository-id', 'source',
            '--working-branch', 'wb', '--release-branch', 'main')
    preview = run_wb(config, *args, '--dry-run')
    assert preview.returncode == 0, preview.stdout + preview.stderr
    proposal = json.loads(preview.stdout)
    assert proposal['proposal']['checkout_state'] == 'unmaterialized'
    assert all(proposal['proposal'][key] is None for key in ('checkout', 'current_ref', 'target_head', 'git_dir', 'git_common_dir', 'git_config_digest'))
    assert not (workspace / 'source').exists()
    assert registry.read_bytes() == registry_before
    applied = run_wb(config, *args, '--accepted-proposal-id', proposal['proposal_id'], '--apply')
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert json.loads(applied.stdout)['changed_files'] == [str(metadata)]
    assert registry.read_bytes() == registry_before
    assert not (workspace / 'source').exists()
    assert not (workspace / '.work-bundle/git/source.git').exists()
    adopted = yaml.safe_load(metadata.read_text())
    assert adopted['owner_extension'] == document['owner_extension']
    assert adopted['source_repositories'][1:] == document['source_repositories'][1:]
    assert adopted['source_repositories'][0]['owner_extension'] == selected['owner_extension']
    assert adopted['source_repositories'][0]['default_branch'] == 'wb'
    assert adopted['source_repositories'][0]['branch_policy']['release_branch'] == 'main'
    attached = run_wb(config, 'attach-workspace', str(workspace), '--materialize', 'missing', '--apply')
    assert attached.returncode == 0, attached.stdout + attached.stderr
    source = workspace / 'source'
    assert git(source, 'branch', '--show-current') == 'wb'
    assert git(source, 'rev-parse', 'wb') == git(source, 'rev-parse', 'main') == git(remote, 'rev-parse', 'main') == release_head
    assert git(source, 'status', '--porcelain') == ''
    assert yaml.safe_load(metadata.read_text()) == adopted
    after_registry = yaml.safe_load(registry.read_text())
    assert after_registry['owner_extension'] == registry_document['owner_extension']
    assert after_registry['device_bindings']['foreign-workspace'] == registry_document['device_bindings']['foreign-workspace']
    local = after_registry['device_bindings'][document['workspace']['id']]['repositories']['source']
    assert local['observed_branch'] == 'wb' and local['observed_head'] == release_head
    assert not (workspace / 'other').exists()


@pytest.mark.parametrize('damage', ['foreign-mapping', 'stale-observation', 'symlink'])
def test_unmaterialized_policy_adoption_refuses_unsafe_absence(tmp_path, damage):
    config = config_root(tmp_path)
    workspace = tmp_path / 'workspace'
    initialized = run_wb(config, 'init-workspace', str(workspace), '--slug', 'absent',
                         '--repository', 'source=https://example.test/source.git', '--apply')
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    registry = config / 'registry/projects.yaml'
    state = yaml.safe_load(registry.read_text())
    local = state['device_bindings'][document['workspace']['id']]['repositories']['source']
    if damage == 'foreign-mapping':
        local['project_root'] = str(tmp_path / 'foreign-checkout')
    elif damage == 'stale-observation':
        local.update(checkout_kind='managed-worktree', observed_branch='main', observed_head='f' * 40,
                     git_common_dir=str(workspace / '.work-bundle/git/source.git'))
    else:
        (workspace / 'source').symlink_to(tmp_path / 'absent-target', target_is_directory=True)
    registry.write_text(yaml.safe_dump(state, sort_keys=False))
    before = metadata.read_bytes(), registry.read_bytes()
    for action in ('--dry-run', '--apply'):
        extra = ('--accepted-proposal-id', 'unaccepted') if action == '--apply' else ()
        refused = run_wb(config, 'set-repository-branch-policy', str(workspace), '--repository-id', 'source',
                         '--working-branch', 'wb', *extra, action)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert json.loads(refused.stdout)['failure_code'] in {'WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH', 'WB_INFRASTRUCTURE_OBSERVATION_STALE', 'WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:source', 'WB_WORKSPACE_LAYOUT_NONCANONICAL'}
        assert before == (metadata.read_bytes(), registry.read_bytes())
        assert not (workspace / '.work-bundle/git/source.git').exists()
