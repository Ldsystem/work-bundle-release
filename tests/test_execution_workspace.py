from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))

from execution_workspace import (  # noqa: E402
    ExecutionWorkspaceError,
    cleanup_owned,
    doctor_stale,
    hydrate_workspace,
    mark_terminal,
    register_existing,
    prepare_worktree,
    state_path,
    workspace_status,
)
from instruction_audit import audit_instructions  # noqa: E402


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def seed_repository(root: Path) -> None:
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    (root / "README.md").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "seed"], check=True)


def prepare_fixture(tmp_path: Path, *, execution_id: str = "exec-1") -> tuple[Path, Path, dict[str, object]]:
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    seed_repository(source)
    result = prepare_worktree(
        source,
        workspace_id="workspace-1",
        execution_id=execution_id,
        repository_id="repo-1",
        branch=f"codex/{execution_id}",
        created_for="task-1",
        runtime_root=runtime,
    )
    return source, runtime, result


def test_project_template_declares_portable_v4_metadata_and_runtime_ignore() -> None:
    project_template = yaml.safe_load(
        (REPO_ROOT / "references/assets/template/project.yaml").read_text(encoding="utf-8")
    )
    ignore_template = (REPO_ROOT / "references/assets/template/.gitignore.template").read_text(encoding="utf-8")
    assert project_template["metadata_version"] == 4
    assert project_template["authority"] == "canonical"
    assert "control_plane" in project_template
    assert "workspace_binding" in project_template["source_repositories"][0]
    assert ".work-bundle/" in ignore_template


def test_hydration_classifies_regenerate_copy_and_credential_without_reading_secret(tmp_path: Path) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    (source / "config").mkdir(parents=True)
    target.mkdir()
    (source / "config/local.yaml").write_text("local: true\n", encoding="utf-8")
    secret = source / ".env.local"
    secret.write_text("SYNTHETIC_PRIVATE_VALUE\n", encoding="utf-8")
    profile = {
        "hydrate": [
            {"path": ".codegraph", "strategy": "regenerate"},
            {"path": "config/local.yaml", "strategy": "copy", "sensitivity": "non-secret"},
            {"path": ".env.local", "strategy": "credential-inject"},
        ]
    }

    report = hydrate_workspace(source, target, profile)

    assert [item["classification"] for item in report] == [
        "regenerate-required", "copied-non-secret", "credential-boundary-required"
    ]
    assert (target / "config/local.yaml").read_text(encoding="utf-8") == "local: true\n"
    assert not (target / ".env.local").exists()
    assert "SYNTHETIC_PRIVATE_VALUE" not in json.dumps(report)


@pytest.mark.parametrize(
    ("path", "sensitivity"),
    [(".env.local", "non-secret"), ("credentials/credentials.yaml", "non-secret"), ("config/local.yaml", "secret")],
)
def test_hydration_copy_fails_closed_for_secret_or_credential_paths(
    tmp_path: Path, path: str, sensitivity: str
) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    candidate = source / path
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("SYNTHETIC_PRIVATE_VALUE\n", encoding="utf-8")
    target.mkdir()
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_HYDRATION_SECRET_COPY_FORBIDDEN"):
        hydrate_workspace(
            source,
            target,
            {"hydrate": [{"path": path, "strategy": "copy", "sensitivity": sensitivity}]},
        )
    assert "SYNTHETIC_PRIVATE_VALUE" not in repr(sys.exc_info())


def test_symlink_readonly_requires_nonwritable_source_and_refuses_write_through(tmp_path: Path) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    shared = source / "shared.idx"
    shared.write_text("index\n", encoding="utf-8")
    profile = {
        "hydrate": [
            {
                "path": "shared.idx",
                "strategy": "symlink-readonly",
                "sensitivity": "non-secret",
                "concurrent_safe": True,
            }
        ]
    }

    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_SYMLINK_SOURCE_WRITABLE"):
        hydrate_workspace(source, target, profile)

    shared.chmod(0o444)
    report = hydrate_workspace(source, target, profile)
    linked = target / "shared.idx"
    assert report[0]["classification"] == "symlinked-readonly"
    assert linked.is_symlink()
    with pytest.raises(PermissionError):
        linked.write_text("mutation\n", encoding="utf-8")


def test_prepare_records_provenance_status_and_cleanup_owned(tmp_path: Path) -> None:
    _, runtime, prepared = prepare_fixture(tmp_path)
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    state = prepared["execution_workspace_state"]
    assert state["kind"] == "worktree"
    assert state["owner"] == "work-bundle"
    assert state["cleanup_policy"] == "after_integration"
    assert state["lifecycle_status"] == "active"
    assert git(workspace, "branch", "--show-current") == "codex/exec-1"

    status = workspace_status(runtime, "workspace-1", "exec-1", "repo-1")
    assert status["status"] == "active"
    assert status["git_identity"] == "matched"

    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_TERMINAL"):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert workspace.is_dir()


def test_prepare_does_not_copy_or_initialize_graph_and_observation_preserves_identity(tmp_path: Path) -> None:
    from execution_workspace import load_state, record_codegraph_observation
    source = tmp_path / 'source'
    seed_repository(source)
    (source / '.codegraph').mkdir()
    (source / '.codegraph/codegraph.db').write_text('source-local cache')
    runtime = tmp_path / 'runtime'
    prepared = prepare_worktree(source, workspace_id='workspace-1', execution_id='exec-1',
        repository_id='repo-1', branch='work/exec-1', created_for='task', runtime_root=runtime)
    target = Path(prepared['execution_workspace_state']['path'])
    assert not (target / '.codegraph').exists()
    before = load_state(runtime, 'workspace-1', 'exec-1', 'repo-1')
    record_codegraph_observation(runtime, 'workspace-1', 'exec-1', 'repo-1',
        observation={'root': str(target), 'operation': 'skipped', 'reason': 'no-index'})
    after = load_state(runtime, 'workspace-1', 'exec-1', 'repo-1')
    assert before['git_identity'] == after['git_identity']
    assert {key: value for key, value in after['execution_workspace_state'].items() if key != 'codegraph'} == before['execution_workspace_state']
    assert (source / '.codegraph/codegraph.db').read_text() == 'source-local cache'
    with pytest.raises(ExecutionWorkspaceError):
        record_codegraph_observation(runtime, 'workspace-1', 'exec-1', 'repo-1', observation={'root': str(source)})


def test_prepare_help_explains_conditional_branch_and_missing_branch_has_no_effect(tmp_path: Path) -> None:
    import execution_workspace as ew
    with pytest.raises(SystemExit) as help_exit:
        ew.cmd_execution_workspace('prepare', ['--help'])
    assert help_exit.value.code == 0
    # Actual parser refusal precedes hydration/worktree/record creation.
    source = tmp_path / 'source'
    seed_repository(source)
    runtime = tmp_path / 'runtime'
    assert ew.cmd_execution_workspace('prepare', ['--source-repository', str(source),
        '--workspace-root', str(tmp_path), '--workspace-id', 'w', '--execution-id', 'e',
        '--repository-id', 'r', '--created-for', 'task', '--runtime-root', str(runtime)]) == 1
    assert not runtime.exists()


def test_prepare_rejects_target_collision_without_mutation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    seed_repository(source)
    target = runtime / "workspace-1/exec-1/repo-1"
    target.mkdir(parents=True)
    (target / "user.txt").write_text("preserve\n", encoding="utf-8")
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_COLLISION"):
        prepare_worktree(
            source,
            workspace_id="workspace-1",
            execution_id="exec-1",
            repository_id="repo-1",
            branch="codex/exec-1",
            created_for="task-1",
            runtime_root=runtime,
        )
    assert (target / "user.txt").read_text(encoding="utf-8") == "preserve\n"


def test_failed_hydration_rolls_back_worktree_and_owned_branch(tmp_path: Path) -> None:
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    seed_repository(source)
    (source / ".env.local").write_text("SYNTHETIC_PRIVATE_VALUE\n", encoding="utf-8")
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_HYDRATION_SECRET_COPY_FORBIDDEN"):
        prepare_worktree(
            source,
            workspace_id="workspace-1",
            execution_id="exec-1",
            repository_id="repo-1",
            branch="codex/exec-1",
            created_for="task-1",
            runtime_root=runtime,
            profile={
                "hydrate": [
                    {"path": ".env.local", "strategy": "copy", "sensitivity": "non-secret"}
                ]
            },
        )
    assert not (runtime / "workspace-1/exec-1/repo-1").exists()
    branches = git(source, "branch", "--format=%(refname:short)").splitlines()
    assert "codex/exec-1" not in branches


def test_cleanup_owned_removes_explicit_non_secret_hydration(tmp_path: Path) -> None:
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    seed_repository(source)
    (source / "local.cfg").write_text("local=true\n", encoding="utf-8")
    prepared = prepare_worktree(
        source,
        workspace_id="workspace-1",
        execution_id="exec-1",
        repository_id="repo-1",
        branch="codex/exec-1",
        created_for="task-1",
        runtime_root=runtime,
        profile={
            "hydrate": [
                {"path": "local.cfg", "strategy": "copy", "sensitivity": "non-secret"}
            ]
        },
    )
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    assert (workspace / "local.cfg").is_file()
    mark_terminal(
        runtime,
        "workspace-1",
        "exec-1",
        "repo-1",
        lifecycle_status="integrated",
        evidence="integration:local-main",
    )
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_DIRTY"):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    (workspace / "local.cfg").unlink()
    assert cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")["status"] == "cleaned"
    assert not workspace.exists()


def test_cleanup_refuses_user_owned_and_identity_mismatch(tmp_path: Path) -> None:
    _, runtime, prepared = prepare_fixture(tmp_path)
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    record = state_path(runtime, "workspace-1", "exec-1", "repo-1")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["execution_workspace_state"]["owner"] = "user"
    record.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_OWNED"):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert workspace.is_dir()

    data["execution_workspace_state"]["owner"] = "work-bundle"
    record.write_text(json.dumps(data), encoding="utf-8")
    mark_terminal(
        runtime,
        "workspace-1",
        "exec-1",
        "repo-1",
        lifecycle_status="retired",
        evidence="decision:explicit-retirement",
    )
    data = json.loads(record.read_text(encoding="utf-8"))
    data["git_identity"]["git_common_dir"] = str(tmp_path / "wrong.git")
    record.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_GIT_IDENTITY_MISMATCH"):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert workspace.is_dir()


@pytest.mark.parametrize("retained_git", ["branch", "deleted-branch", "unavailable-commit"])
def test_selected_proven_orphan_retires_only_runtime_state(tmp_path: Path, retained_git: str) -> None:
    import execution_workspace as ew
    source, runtime, prepared = prepare_fixture(tmp_path)
    target = Path(prepared["execution_workspace_state"]["path"])
    record = Path(prepared["state_path"])
    sibling = runtime / "workspace-1/other/.state/repo-1.json"
    sibling.parent.mkdir(parents=True)
    sibling.write_text("unrelated retained runtime\n")
    git(source, "worktree", "remove", str(target))
    if retained_git != "branch":
        git(source, "branch", "-d", "codex/exec-1")
    if retained_git == "unavailable-commit":
        document = json.loads(record.read_text())
        document["git_identity"]["head"] = "f" * 40
        record.write_text(json.dumps(document))
    branches = git(source, "show-ref")
    args = ["--runtime-root", str(runtime), "--workspace-id", "workspace-1",
            "--execution-id", "exec-1", "--repository-id", "repo-1"]
    assert ew.cmd_execution_workspace("mark-terminal", [*args, "--status", "retired",
        "--evidence", "controller selected orphan retirement"]) == 0
    assert ew.cmd_execution_workspace("cleanup-owned", args) == 0
    assert not target.exists() and not record.exists()
    assert sibling.read_text() == "unrelated retained runtime\n"
    assert git(source, "show-ref") == branches


@pytest.mark.parametrize("damage", ["registered", "common", "branch", "path", "git-dir", "source", "symlink"])
def test_orphan_retirement_refuses_unproven_provenance(tmp_path: Path, damage: str) -> None:
    source, runtime, prepared = prepare_fixture(tmp_path)
    target = Path(prepared["execution_workspace_state"]["path"])
    record = Path(prepared["state_path"])
    if damage == "registered":
        shutil.rmtree(target)
    else:
        git(source, "worktree", "remove", str(target))
    document = json.loads(record.read_text())
    if damage == "common": document["git_identity"]["git_common_dir"] = str(tmp_path / "foreign.git")
    if damage == "branch": document["git_identity"]["branch_ref"] = "refs/heads/main"
    if damage == "path": document["execution_workspace_state"]["path"] = str(tmp_path / "foreign")
    if damage == "git-dir": document["git_identity"]["git_dir"] = str(source / ".git")
    if damage == "source": document["git_identity"]["source_repository"] = str(tmp_path / "missing-source")
    if damage == "symlink": target.symlink_to(tmp_path / "missing-target")
    record.write_text(json.dumps(document))
    before = record.read_bytes()
    with pytest.raises(ExecutionWorkspaceError):
        mark_terminal(runtime, "workspace-1", "exec-1", "repo-1",
            lifecycle_status="retired", evidence="selected retirement")
    assert record.read_bytes() == before


def test_missing_checkout_requires_explicit_retired_disposition(tmp_path: Path) -> None:
    source, runtime, prepared = prepare_fixture(tmp_path)
    git(source, "worktree", "remove", prepared["execution_workspace_state"]["path"])
    for status in ("integrated", "discarded"):
        with pytest.raises(ExecutionWorkspaceError):
            mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status=status, evidence="disposition")
    with pytest.raises(ExecutionWorkspaceError):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")


@pytest.mark.parametrize("change", ["registered-branch", "common", "symlink"])
def test_orphan_cleanup_repeats_provenance_and_registration_checks(tmp_path: Path, change: str) -> None:
    source, runtime, prepared = prepare_fixture(tmp_path)
    target = Path(prepared["execution_workspace_state"]["path"])
    record = Path(prepared["state_path"])
    git(source, "worktree", "remove", str(target))
    mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="retired", evidence="selected retirement")
    if change == "registered-branch":
        git(source, "worktree", "add", str(tmp_path / "other"), "codex/exec-1")
    elif change == "common":
        document = json.loads(record.read_text())
        document["git_identity"]["git_common_dir"] = str(tmp_path / "foreign.git")
        record.write_text(json.dumps(document))
    else:
        target.symlink_to(tmp_path / "missing-target")
    before = record.read_bytes()
    with pytest.raises(ExecutionWorkspaceError):
        cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert record.read_bytes() == before


@pytest.mark.parametrize("link", ["state-record", "runtime-parent"])
def test_orphan_retirement_refuses_linked_runtime_provenance(tmp_path: Path, link: str) -> None:
    source, runtime, prepared = prepare_fixture(tmp_path)
    target = Path(prepared["execution_workspace_state"]["path"])
    record = Path(prepared["state_path"])
    git(source, "worktree", "remove", str(target))
    before = record.read_bytes()
    if link == "state-record":
        actual = tmp_path / "retained-record.json"
        record.rename(actual)
        record.symlink_to(actual)
    else:
        actual = runtime / "workspace-1/retained-exec"
        record.parent.parent.rename(actual)
        record.parent.parent.symlink_to(actual, target_is_directory=True)
    with pytest.raises(ExecutionWorkspaceError):
        mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="retired", evidence="selected retirement")
    assert (actual if link == "state-record" else actual / ".state/repo-1.json").read_bytes() == before


def test_existing_workspace_provenance_is_statusable_but_never_cleanup_owned(tmp_path: Path) -> None:
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    seed_repository(source)
    git(source, "checkout", "-qb", "work/user")
    registered = register_existing(
        source,
        workspace_id="workspace-1",
        execution_id="exec-existing",
        repository_id="repo-1",
        created_for="task-1",
        owner="user",
        runtime_root=runtime,
    )
    assert registered["execution_workspace_state"]["kind"] == "existing"
    assert workspace_status(runtime, "workspace-1", "exec-existing", "repo-1")["status"] == "active"
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_OWNED"):
        cleanup_owned(runtime, "workspace-1", "exec-existing", "repo-1")
    assert source.is_dir()


def test_doctor_stale_reports_and_cleans_only_with_explicit_permission(tmp_path: Path) -> None:
    _, runtime, prepared = prepare_fixture(tmp_path)
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    record = state_path(runtime, "workspace-1", "exec-1", "repo-1")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["execution_workspace_state"]["created_at"] = (
        datetime.now(timezone.utc) - timedelta(days=10)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    record.write_text(json.dumps(data), encoding="utf-8")

    report = doctor_stale(runtime, max_age_hours=24, cleanup=False)
    assert report["stale_count"] == 1
    assert report["cleaned_count"] == 0
    assert workspace.is_dir()

    non_terminal = doctor_stale(runtime, max_age_hours=24, cleanup=True)
    assert non_terminal["cleaned_count"] == 0
    assert non_terminal["stale"][0]["lifecycle_status"] == "active"
    assert non_terminal["stale"][0]["cleanup_failure_code"] == "WB_EXECUTION_WORKSPACE_NOT_TERMINAL"
    assert workspace.is_dir()


def test_terminal_stale_workspace_can_be_cleaned_after_durable_disposition(tmp_path: Path) -> None:
    _, runtime, prepared = prepare_fixture(tmp_path)
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    record = state_path(runtime, "workspace-1", "exec-1", "repo-1")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["execution_workspace_state"]["created_at"] = (
        datetime.now(timezone.utc) - timedelta(days=10)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    record.write_text(json.dumps(data), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/wb.py"),
            "execution-workspace-mark-terminal",
            "--runtime-root",
            str(runtime),
            "--workspace-id",
            "workspace-1",
            "--execution-id",
            "exec-1",
            "--repository-id",
            "repo-1",
            "--status",
            "integrated",
            "--evidence",
            "integration:local-main",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    terminal = json.loads(result.stdout)
    assert terminal["execution_workspace_state"]["terminal_evidence"] == "integration:local-main"

    cleaned = doctor_stale(runtime, max_age_hours=24, cleanup=True)

    assert cleaned["cleaned_count"] == 1
    assert not workspace.exists()


def test_doctor_stale_never_force_cleans_dirty_owned_workspace(tmp_path: Path) -> None:
    _, runtime, prepared = prepare_fixture(tmp_path)
    workspace = Path(str(prepared["execution_workspace_state"]["path"]))
    (workspace / "README.md").write_text("uncommitted task work\n", encoding="utf-8")
    record = state_path(runtime, "workspace-1", "exec-1", "repo-1")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["execution_workspace_state"]["created_at"] = (
        datetime.now(timezone.utc) - timedelta(days=10)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    record.write_text(json.dumps(data), encoding="utf-8")
    mark_terminal(
        runtime,
        "workspace-1",
        "exec-1",
        "repo-1",
        lifecycle_status="discarded",
        evidence="decision:explicit-discard",
    )

    report = doctor_stale(runtime, max_age_hours=24, cleanup=True)

    assert report["cleaned_count"] == 0
    assert report["stale"][0]["cleanup_failure_code"] == "WB_EXECUTION_WORKSPACE_DIRTY"
    assert workspace.is_dir()
    assert (workspace / "README.md").read_text(encoding="utf-8") == "uncommitted task work\n"


def test_instruction_audit_reports_only_deterministic_metrics(tmp_path: Path) -> None:
    (tmp_path / "skills/one").mkdir(parents=True)
    (tmp_path / "skills/two").mkdir(parents=True)
    (tmp_path / "rules").mkdir()
    block = "## Rule Loading (mandatory)\n\nLoad the central index first.\n"
    skill = "---\nname: one\ndescription: Short description here.\n---\n\n# One\n\n" + block
    (tmp_path / "skills/one/SKILL.md").write_text(skill, encoding="utf-8")
    (tmp_path / "skills/two/SKILL.md").write_text(skill.replace("name: one", "name: two"), encoding="utf-8")
    (tmp_path / "rules/always.md").write_text(
        "---\nid: always\nload: always\n---\n\n# Always\n\nthree word body\n", encoding="utf-8"
    )
    (tmp_path / "rules/conditional.md").write_text(
        "---\nid: conditional\nload: conditional\n---\n\n# Conditional\n", encoding="utf-8"
    )

    report = audit_instructions(tmp_path, soft_threshold_words=8)

    assert report["status"] == "reported"
    assert report["always_loaded_rules"]["files"] == ["rules/always.md"]
    assert report["always_loaded_rules"]["total_words"] > 0
    assert report["repeated_rule_loading_blocks"][0]["occurrences"] == 2
    assert report["soft_threshold_files"]
    first_skill = next(item for item in report["files"] if item["path"] == "skills/one/SKILL.md")
    assert first_skill["description_length"] == {"characters": 23, "words": 3}
    assert "semantic" not in json.dumps(report).lower()


def test_dispatcher_exposes_instruction_audit(tmp_path: Path) -> None:
    (tmp_path / "skills/example").mkdir(parents=True)
    (tmp_path / "rules").mkdir()
    (tmp_path / "skills/example/SKILL.md").write_text("---\nname: example\ndescription: Example.\n---\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/wb.py"),
            "instruction-audit",
            "--root",
            str(tmp_path),
            "--soft-threshold-words",
            "5",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["soft_threshold_words"] == 5


def test_dispatcher_exposes_execution_workspace_doctor(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts/wb.py"),
            "execution-workspace-doctor-stale",
            "--runtime-root",
            str(tmp_path / "runtime"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["command"] == "execution-workspace-doctor-stale"
    assert report["stale_count"] == 0
    assert report["cleanup_permitted"] is False


def test_prepare_protected_execution_refuses_before_runtime_or_branch(tmp_path: Path) -> None:
    source = tmp_path / 'source'
    seed_repository(source)
    runtime = tmp_path / 'runtime'
    with pytest.raises(ExecutionWorkspaceError, match='WB_WORKING_BRANCH_PROTECTED'):
        prepare_worktree(source, workspace_id='w', execution_id='e', repository_id='r',
                         branch='release/v1', created_for='task', runtime_root=runtime)
    assert not runtime.exists()
    assert git(source, 'branch', '--list', 'release/v1') == ''


def working_integration(tmp_path, monkeypatch):
    import execution_workspace as ew
    source, runtime, prepared = prepare_fixture(tmp_path)
    git(source, 'checkout', '-qb', 'working')
    execution = Path(prepared['execution_workspace_state']['path'])
    (execution / 'feature.txt').write_text('accepted implementation\n')
    git(execution, 'add', 'feature.txt')
    git(execution, 'commit', '-qm', 'implementation')
    repository = {'id': 'repo-1', 'default_branch': 'working', 'operation_policy': 'inherit',
                  'branch_policy': {'schema_version': 1, 'release_branch': 'main', 'protected_patterns': []}}
    from test_orchestration_repository_preflight import write_v4_registry
    registry_path = tmp_path / 'registry.yaml'
    write_v4_registry(registry_path, tmp_path, source, workspace_id='workspace-1',
                      observed_branch='working', observed_head=git(source, 'rev-parse', 'HEAD'))
    registry_path.write_text(registry_path.read_text().replace('repo-main:', 'repo-1:'))
    import infrastructure
    monkeypatch.setattr(infrastructure, 'resolve_project_registry_path', lambda **kwargs: registry_path)
    monkeypatch.setattr(ew, '_selected_repository', lambda *args, **kwargs:
        (repository, infrastructure.load_infrastructure_document(registry_path, family='project-registry')['device_bindings']['workspace-1']['repositories']['repo-1']))
    kwargs = dict(workspace_root=tmp_path, source_repository=source, target_repository=source,
                  expected_source_head=git(execution, 'rev-parse', 'HEAD'),
                  expected_target_head=git(source, 'rev-parse', 'HEAD'))
    return ew, source, execution, runtime, kwargs, repository


def test_integrate_committed_source_retry_and_exact_branch_cleanup(tmp_path, monkeypatch):
    ew, source, execution, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    result = ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert result['status'] == 'integrated'
    assert git(source, 'merge-base', '--is-ancestor', kwargs['expected_source_head'], 'HEAD') == ''
    assert (source / 'feature.txt').read_text() == 'accepted implementation\n'
    assert ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)['status'] == 'already-integrated'
    mark_terminal(runtime, 'workspace-1', 'exec-1', 'repo-1', lifecycle_status='integrated', evidence='accepted')
    cleaned = cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')
    assert cleaned['branch_removed'] == 'codex/exec-1'
    assert not execution.exists()
    assert git(source, 'branch', '--list', 'codex/exec-1') == ''
    assert cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')['status'] == 'already-cleaned'
    assert git(source, 'branch', '--show-current') == 'working'


@pytest.mark.parametrize(('damage', 'code'), [
    ('source-dirty', 'WB_EXECUTION_WORKSPACE_DIRTY'), ('target-dirty', 'WB_EXECUTION_WORKSPACE_DIRTY'),
    ('source-tip', 'WB_EXECUTION_SOURCE_TIP_CHANGED'), ('target-tip', 'WB_EXECUTION_TARGET_TIP_CHANGED'),
    ('protected-target', 'WB_WORKING_BRANCH_PROTECTED'), ('policy', 'WB_EXECUTION_OPERATION_POLICY_UNRESOLVED'),
    ('wrong-target', 'WB_EXECUTION_INTEGRATION_TARGET_MISMATCH'), ('foreign-origin', 'WB_EXECUTION_GIT_IDENTITY_MISMATCH'),
])
def test_integration_refuses_unsafe_current_facts_without_ref_or_index_effect(tmp_path, monkeypatch, damage, code):
    ew, source, execution, runtime, kwargs, repository = working_integration(tmp_path, monkeypatch)
    if damage.endswith('dirty'):
        ((execution if damage == 'source-dirty' else source) / 'private.txt').write_text('retain\n')
    elif damage in {'source-tip', 'target-tip'}:
        root = execution if damage == 'source-tip' else source
        git(root, 'commit', '--allow-empty', '-qm', 'concurrent advance')
    elif damage == 'protected-target':
        repository['default_branch'] = 'main'
    elif damage == 'policy':
        repository['operation_policy'] = 'site-specific'
    elif damage == 'wrong-target':
        kwargs['target_repository'] = execution
    else:
        kwargs['source_repository'] = execution
    before = git(source, 'show-ref')
    source_status, target_status = git(execution, 'status', '--porcelain'), git(source, 'status', '--porcelain')
    with pytest.raises(ExecutionWorkspaceError, match=code):
        ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert git(source, 'show-ref') == before
    assert git(execution, 'status', '--porcelain') == source_status
    assert git(source, 'status', '--porcelain') == target_status
    assert 'working_integration' not in json.loads(state_path(runtime, 'workspace-1', 'exec-1', 'repo-1').read_text())['execution_workspace_state']


def sync_native_target_observation(source):
    import infrastructure
    path = infrastructure.resolve_project_registry_path()
    document = yaml.safe_load(path.read_text())
    document['device_bindings']['workspace-1']['repositories']['repo-1']['observed_head'] = git(source, 'rev-parse', 'HEAD')
    path.write_text(yaml.safe_dump(document))


def test_conflict_preflight_preserves_checkout_and_divergent_success_preserves_both_parents(tmp_path, monkeypatch):
    ew, source, execution, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    (source / 'feature.txt').write_text('different target work\n')
    git(source, 'add', 'feature.txt')
    git(source, 'commit', '-qm', 'target work')
    kwargs['expected_target_head'] = git(source, 'rev-parse', 'HEAD')
    sync_native_target_observation(source)
    with pytest.raises(ExecutionWorkspaceError, match='WB_EXECUTION_MERGE_PREFLIGHT_FAILED'):
        ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert git(source, 'rev-parse', 'HEAD') == kwargs['expected_target_head']
    assert git(source, 'status', '--porcelain') == ''
    assert not Path(git(source, 'rev-parse', '--git-path', 'MERGE_HEAD')).exists()
    # A distinct target file makes the actual Git merge independently resolvable.
    git(source, 'mv', 'feature.txt', 'target.txt')
    git(source, 'commit', '-qm', 'separate target work')
    kwargs['expected_target_head'] = git(source, 'rev-parse', 'HEAD')
    sync_native_target_observation(source)
    result = ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert result['status'] == 'integrated'
    assert git(source, 'rev-list', '--parents', '-n', '1', 'HEAD').split()[1:] == [kwargs['expected_target_head'], kwargs['expected_source_head']]
    assert (source / 'feature.txt').is_file() and (source / 'target.txt').is_file()


def test_native_integrate_command_and_provenance_failure_report_actual_merge(tmp_path, monkeypatch, capsys):
    ew, source, _, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    args = ['--runtime-root', str(runtime), '--workspace-id', 'workspace-1', '--execution-id', 'exec-1',
            '--repository-id', 'repo-1']
    args += [arg for key, value in kwargs.items() for arg in ('--' + key.replace('_', '-'), str(value))]
    write = ew._write_state
    monkeypatch.setattr(ew, '_write_state', lambda *args: (_ for _ in ()).throw(OSError('injected state write failure')))
    assert ew.cmd_execution_workspace('integrate', args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'partial'
    assert result['completed_operations'] == ['working-merge']
    assert git(source, 'rev-parse', 'HEAD') == kwargs['expected_source_head']
    monkeypatch.setattr(ew, '_write_state', write)
    # Retry explicitly observes the new target tip after that partial effect.
    kwargs['expected_target_head'] = git(source, 'rev-parse', 'HEAD')
    sync_native_target_observation(source)
    assert ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)['status'] == 'already-integrated'


@pytest.mark.parametrize(('damage', 'code'), [
    ('tip', 'WB_EXECUTION_SOURCE_TIP_CHANGED'), ('untracked', 'WB_EXECUTION_WORKSPACE_DIRTY'),
    ('target', 'WB_EXECUTION_BRANCH_NOT_INTEGRATED'),
    ('other-checkout', 'WB_EXECUTION_BRANCH_CHECKED_OUT'),
])
def test_cleanup_preserves_changed_private_or_unintegrated_resources(tmp_path, monkeypatch, damage, code):
    ew, source, execution, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    mark_terminal(runtime, 'workspace-1', 'exec-1', 'repo-1', lifecycle_status='integrated', evidence='accepted')
    if damage == 'tip':
        git(execution, 'commit', '--allow-empty', '-qm', 'unaccepted advance')
    elif damage == 'untracked':
        (execution / 'private.txt').write_text('preserve private content\n')
    elif damage == 'target':
        git(source, 'update-ref', 'refs/heads/working', kwargs['expected_target_head'])
    else:
        git(source, 'worktree', 'add', '--force', str(tmp_path / 'other'), 'codex/exec-1')
    before = git(source, 'show-ref')
    with pytest.raises(ExecutionWorkspaceError, match=code):
        cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')
    assert execution.is_dir()
    assert git(source, 'show-ref') == before


def test_cleanup_partial_branch_failure_can_retry_exact_resource(tmp_path, monkeypatch):
    ew, source, execution, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    mark_terminal(runtime, 'workspace-1', 'exec-1', 'repo-1', lifecycle_status='integrated', evidence='accepted')
    original = ew._git
    def fail_delete(*args, **kwargs):
        if 'update-ref' in args:
            raise ExecutionWorkspaceError('injected-delete-failure')
        return original(*args, **kwargs)
    monkeypatch.setattr(ew, '_git', fail_delete)
    with pytest.raises(ExecutionWorkspaceError, match='WB_EXECUTION_CLEANUP_PARTIAL_EFFECT') as caught:
        cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')
    assert caught.value.result['completed_operations'] == ['worktree-remove']
    assert not execution.exists()
    assert git(source, 'branch', '--list', 'codex/exec-1')
    monkeypatch.setattr(ew, '_git', original)
    assert cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')['status'] == 'cleaned'
    assert git(source, 'branch', '--list', 'codex/exec-1') == ''


def test_selected_observation_preserves_unrelated_data_and_registry_failure_is_retryable(tmp_path, monkeypatch):
    ew, source, _, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    import infrastructure
    path = infrastructure.resolve_project_registry_path()
    document = yaml.safe_load(path.read_text())
    document['unrelated_extension'] = {'preserve': [1, 2, 3]}
    document['device_bindings']['workspace-1']['repositories']['repo-1']['unknown_extension'] = {'keep': True}
    document['device_bindings']['foreign'] = {'slug': 'foreign', 'workspace_root': str(tmp_path / 'foreign'),
                                             'repositories': {}, 'unknown_extension': 'retain'}
    path.write_text(yaml.safe_dump(document))
    publish = infrastructure.atomic_publish
    monkeypatch.setattr(infrastructure, 'atomic_publish', lambda *args, **kwargs:
                        (_ for _ in ()).throw(infrastructure.InfrastructureError('injected-publication-failure', 'fixture')))
    with pytest.raises(ExecutionWorkspaceError, match='WB_EXECUTION_INTEGRATION_PARTIAL_EFFECT') as caught:
        ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert caught.value.result['failed_operation'] == 'selected-device-observation'
    assert caught.value.result['completed_operations'] == ['working-merge', 'integration-provenance']
    assert yaml.safe_load(path.read_text()) == document
    assert git(source, 'rev-parse', 'HEAD') == kwargs['expected_source_head']
    monkeypatch.setattr(infrastructure, 'atomic_publish', publish)
    result = ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert result['status'] == 'already-integrated'
    after = yaml.safe_load(path.read_text())
    expected_local = dict(document['device_bindings']['workspace-1']['repositories']['repo-1'])
    actual_local = after['device_bindings']['workspace-1']['repositories']['repo-1']
    assert actual_local['observed_head'] == kwargs['expected_source_head']
    actual_local['observed_head'] = expected_local['observed_head']
    actual_local['observed_at'] = expected_local['observed_at']
    assert after == document


def test_selected_observation_drift_refuses_before_merge(tmp_path, monkeypatch):
    ew, source, _, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    import infrastructure
    path = infrastructure.resolve_project_registry_path()
    document = yaml.safe_load(path.read_text())
    document['device_bindings']['workspace-1']['repositories']['repo-1']['observed_head'] = 'f' * 40
    path.write_text(yaml.safe_dump(document))
    before = git(source, 'show-ref')
    with pytest.raises(ExecutionWorkspaceError, match='WB_EXECUTION_DEVICE_OBSERVATION_CHANGED'):
        ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert git(source, 'show-ref') == before
    assert yaml.safe_load(path.read_text()) == document


def test_owned_cleanup_removes_normal_ignored_test_cache_without_force_or_classifier(tmp_path, monkeypatch):
    ew, source, execution, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    mark_terminal(runtime, 'workspace-1', 'exec-1', 'repo-1', lifecycle_status='integrated', evidence='accepted')
    cache = execution / '.pytest_cache'
    cache.mkdir()
    (cache / 'result.json').write_text('disposable fixture cache\n')
    exclude = Path(git(execution, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude'))
    exclude.write_text(exclude.read_text() + '\n.pytest_cache/\n')
    assert git(execution, 'status', '--porcelain') == ''
    assert cleanup_owned(runtime, 'workspace-1', 'exec-1', 'repo-1')['status'] == 'cleaned'
    assert not execution.exists()
    assert git(source, 'branch', '--list', 'codex/exec-1') == ''


def test_native_integration_preserves_relative_common_dir_observation(tmp_path, monkeypatch):
    ew, source, _, runtime, kwargs, _ = working_integration(tmp_path, monkeypatch)
    import infrastructure
    path = infrastructure.resolve_project_registry_path()
    document = yaml.safe_load(path.read_text())
    document['device_bindings']['workspace-1']['repositories']['repo-1']['git_common_dir'] = '.git'
    path.write_text(yaml.safe_dump(document))
    result = ew.integrate_working(runtime, 'workspace-1', 'exec-1', 'repo-1', **kwargs)
    assert result['status'] == 'integrated'
    assert yaml.safe_load(path.read_text())['device_bindings']['workspace-1']['repositories']['repo-1']['git_common_dir'] == '.git'
    assert git(source, 'rev-parse', 'HEAD') == kwargs['expected_source_head']


def test_shared_execution_id_across_repositories_does_not_leak_owners(tmp_path, monkeypatch):
    import sys
    orch_dir = str(Path(__file__).resolve().parents[1] / "scripts/orchestration")
    if orch_dir not in sys.path:
        sys.path.append(orch_dir)
    from completion_provenance import ManagedProvenanceStore, FailureOwnershipV1, release_completion_binding
    import execution_context as ec

    ew, source1, execution1, runtime, kwargs1, repo1 = working_integration(tmp_path, monkeypatch)
    source2 = tmp_path / "source-2"
    seed_repository(source2)
    git(source2, "checkout", "-qb", "working")
    repo2 = {**repo1, "id": "repo-2"}
    prep2 = prepare_worktree(
        source2, workspace_id="workspace-1", execution_id="exec-1",
        repository_id="repo-2", branch="codex/exec-1", created_for="task-r2", runtime_root=runtime,
    )
    execution2 = Path(prep2["execution_workspace_state"]["path"])
    (tmp_path / ".work-bundle").mkdir(exist_ok=True)
    (tmp_path / ".work-bundle/project.yaml").write_text(
        yaml.safe_dump({"schema_version": 4, "workspace": {"id": "workspace-1"}}), encoding="utf-8",
    )
    store = ManagedProvenanceStore(tmp_path / ".work-bundle/runtime/completion-provenance")
    id1 = "binding:plan-multi:task-r1:exec-1"
    id2 = "binding:plan-multi:task-r2:exec-1"
    own1 = FailureOwnershipV1.create(store, id1, "isolated_worktree", "task-r1").to_dict()
    own2 = FailureOwnershipV1.create(store, id2, "isolated_worktree", "task-r2").record_failure("foreign-r2", "busy").to_dict()
    doc1 = ew.load_state(runtime, "workspace-1", "exec-1", "repo-1")
    doc2 = ew.load_state(runtime, "workspace-1", "exec-1", "repo-2")
    ec._persist_binding({
        "plan_id": "plan-multi", "task_id": "task-r1", "control_root": str(tmp_path),
        "workspace_id": "workspace-1", "execution_id": "exec-1", "repository_id": "repo-1",
        "runtime_root": str(runtime), "execution_path": str(execution1.resolve()),
        "state_path": doc1["state_path"], "git_identity": doc1["git_identity"],
        "write_scope": ["repo-1/feature.txt"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": own1,
    }, tmp_path)
    ec._persist_binding({
        "plan_id": "plan-multi", "task_id": "task-r2", "control_root": str(tmp_path),
        "workspace_id": "workspace-1", "execution_id": "exec-1", "repository_id": "repo-2",
        "runtime_root": str(runtime), "execution_path": str(execution2.resolve()),
        "state_path": doc2["state_path"], "git_identity": doc2["git_identity"],
        "write_scope": ["repo-2/other.txt"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": own2,
    }, tmp_path)

    rel1 = release_completion_binding(store, id1, owner="task-r1").to_dict()
    ec._persist_binding({**ec._read_binding_file(ec._binding_path(tmp_path, "plan-multi", "task-r1")), "ownership": rel1}, tmp_path)

    ew.integrate_working(runtime, "workspace-1", "exec-1", "repo-1", **kwargs1)
    mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="integrated", evidence="r1 done")
    cleaned = cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert cleaned["status"] == "cleaned"
    assert cleaned["branch_removed"] == "codex/exec-1"
    assert not execution1.exists()
    assert execution2.is_dir()


def test_integrate_working_guards_ancestry_and_removed_intermediate_parent(tmp_path: Path, monkeypatch) -> None:
    # Discarded, retired, and non-ancestor integrated worktrees remain rejected with WB_EXECUTION_WORKSPACE_NOT_ACTIVE.
    for status in ("discarded", "retired", "integrated"):
        case_dir = tmp_path / status
        case_dir.mkdir(parents=True, exist_ok=True)
        ew, source, execution, runtime, kwargs, _ = working_integration(case_dir, monkeypatch)
        if status == "integrated":
            # Make execution branch head diverge so it is NOT an ancestor of target HEAD.
            (execution / "extra.txt").write_text("unmerged work\n")
            git(execution, "add", "extra.txt")
            git(execution, "commit", "-qm", "unmerged")
            kwargs["expected_source_head"] = git(execution, "rev-parse", "HEAD")
        mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status=status, evidence=f"test {status}")
        with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_ACTIVE"):
            ew.integrate_working(runtime, "workspace-1", "exec-1", "repo-1", **kwargs)
        assert not git(source, "log", "-n1", "--format=%s").startswith("Merge")

    # Removed intermediate parent worktree integrates cleanly when same git_common_dir target matches.
    conv_dir = tmp_path / "removed-parent"
    conv_dir.mkdir(parents=True, exist_ok=True)
    ew, source, parent_exec, runtime, _kwargs_parent, _ = working_integration(conv_dir, monkeypatch)
    child_prep = prepare_worktree(
        parent_exec,
        workspace_id="workspace-1",
        execution_id="child-1",
        repository_id="repo-1",
        branch="codex/child-1",
        created_for="task-child",
        runtime_root=runtime,
    )
    child_exec = Path(child_prep["execution_workspace_state"]["path"])
    (child_exec / "child.txt").write_text("child work\n")
    git(child_exec, "add", "child.txt")
    git(child_exec, "commit", "-qm", "child work")
    child_head = git(child_exec, "rev-parse", "HEAD")
    # Remove intermediate parent worktree before child integrates.
    git(source, "worktree", "remove", "--force", str(parent_exec))
    assert not parent_exec.exists()
    assert ew.workspace_status(runtime, "workspace-1", "child-1", "repo-1")["status"] == "active"

    res = ew.integrate_working(
        runtime, "workspace-1", "child-1", "repo-1",
        workspace_root=conv_dir,
        source_repository=parent_exec,
        target_repository=source,
        expected_source_head=child_head,
        expected_target_head=git(source, "rev-parse", "HEAD"),
    )
    assert res["status"] == "integrated"
    assert (source / "child.txt").read_text() == "child work\n"


def test_explicit_cleanup_and_branch_switch_resilient_tombstone(tmp_path: Path, monkeypatch) -> None:
    import time

    # Manual policy blocks automatic doctor_stale cleanup, but explicit cleanup_owned removes integrated worktree + branch.
    man_dir = tmp_path / "manual"
    man_dir.mkdir(parents=True, exist_ok=True)
    ew, source, execution, runtime, kwargs, _ = working_integration(man_dir, monkeypatch)
    state_file = state_path(runtime, "workspace-1", "exec-1", "repo-1")
    doc = json.loads(state_file.read_text())
    doc["execution_workspace_state"]["cleanup_policy"] = "manual"
    state_file.write_text(json.dumps(doc))
    ew.integrate_working(runtime, "workspace-1", "exec-1", "repo-1", **kwargs)
    mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="integrated", evidence="accepted")
    report = doctor_stale(runtime, max_age_hours=0, cleanup=True)
    assert report["cleaned_count"] == 0
    assert execution.is_dir()
    cleaned_manual = cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert cleaned_manual["status"] == "cleaned"
    assert not execution.exists()
    assert git(source, "branch", "--list", "codex/exec-1") == ""

    # cleanup_complete=true tombstones stay clean across target branch switches and are skipped by doctor_stale.
    tomb_dir = tmp_path / "tombstone"
    tomb_dir.mkdir(parents=True, exist_ok=True)
    ew, source, execution, runtime, kwargs, _ = working_integration(tomb_dir, monkeypatch)
    ew.integrate_working(runtime, "workspace-1", "exec-1", "repo-1", **kwargs)
    mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="integrated", evidence="accepted")
    assert cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")["status"] == "cleaned"
    git(source, "checkout", "-q", "main")
    time.sleep(0.01)
    assert doctor_stale(runtime, max_age_hours=0)["stale_count"] == 0
    assert doctor_stale(runtime, max_age_hours=0, cleanup=True)["stale_count"] == 0
    assert ew.workspace_status(runtime, "workspace-1", "exec-1", "repo-1")["status"] == "cleaned"
    assert cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")["status"] == "already-cleaned"
    assert ew.load_state(runtime, "workspace-1", "exec-1", "repo-1")["execution_workspace_state"]["cleanup_complete"] is True


def test_mark_terminal_retires_existing_registrations_safely(tmp_path: Path, monkeypatch) -> None:
    import sys
    orch_dir = str(Path(__file__).resolve().parents[1] / "scripts/orchestration")
    if orch_dir not in sys.path:
        sys.path.append(orch_dir)
    from completion_provenance import ManagedProvenanceStore, FailureOwnershipV1, release_completion_binding
    import execution_context as ec

    # State 1: present on original nonprotected branch with bound task -> enforces released owner & refuses integrated/discarded.
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    source = root / "repo-ext"
    seed_repository(source)
    git(source, "checkout", "-qb", "working")
    (source / "local-untracked.txt").write_text("user checkout note\n")
    (root / ".work-bundle").mkdir(parents=True)
    (root / ".work-bundle/project.yaml").write_text(
        yaml.safe_dump({
            "metadata_version": 4,
            "authority": "canonical",
            "workspace": {"id": "wb-ext-1", "slug": "ws", "mode": "multi-repository"},
            "control_plane": {
                "schema_version": 1,
                "repository": {"remote": "https://example.invalid/cp.git"},
                "sync_policy": {"mode": "manual"},
            },
            "source_repositories": [{
                "id": "repo-ext",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/repo-ext.git", "aliases": []},
                "default_branch": "working",
                "workspace_binding": {"type": "member", "name": "repo-ext"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }],
        }),
        encoding="utf-8",
    )
    runtime = tmp_path / "runtime"
    reg = register_existing(
        source, workspace_id="wb-ext-1", execution_id="ext-1", repository_id="repo-ext",
        created_for="task-ext", owner="user", runtime_root=runtime, workspace_root=root,
    )
    store = ManagedProvenanceStore(root / ".work-bundle/runtime/completion-provenance")
    bid = "binding:plan-ext:task-ext:ext-1"
    own = FailureOwnershipV1.create(store, bid, "git_backed", "task-ext").to_dict()
    ec._persist_binding({
        "plan_id": "plan-ext", "task_id": "task-ext", "control_root": str(root),
        "workspace_id": "wb-ext-1", "execution_id": "ext-1", "repository_id": "repo-ext",
        "runtime_root": str(runtime), "execution_path": str(source.resolve()),
        "state_path": reg["state_path"], "git_identity": reg["git_identity"],
        "write_scope": ["repo-ext/README.md"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": own,
    }, root)
    for bad_status in ("integrated", "discarded"):
        with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_OWNED"):
            mark_terminal(runtime, "wb-ext-1", "ext-1", "repo-ext", lifecycle_status=bad_status, evidence="nope")
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_BINDING_RETAINED"):
        mark_terminal(runtime, "wb-ext-1", "ext-1", "repo-ext", lifecycle_status="retired", evidence="still bound")
    release_completion_binding(store, bid, owner="task-ext")

    res1 = mark_terminal(runtime, "wb-ext-1", "ext-1", "repo-ext", lifecycle_status="retired", evidence="done existing")
    assert res1["execution_workspace_state"]["lifecycle_status"] == "retired"
    assert (source / "local-untracked.txt").read_text() == "user checkout note\n"
    with pytest.raises(ExecutionWorkspaceError, match="WB_EXECUTION_WORKSPACE_NOT_OWNED"):
        cleanup_owned(runtime, "wb-ext-1", "ext-1", "repo-ext")

    # State 2: present after external branch switch -> retires cleanly without disturbing checkout.
    git(source, "checkout", "-qb", "user-later-branch")
    state_doc = json.loads(Path(reg["state_path"]).read_text())
    state_doc["execution_workspace_state"]["lifecycle_status"] = "active"
    state_doc["execution_workspace_state"]["terminal_evidence"] = None
    state_doc["execution_workspace_state"]["terminal_recorded_at"] = None
    Path(reg["state_path"]).write_text(json.dumps(state_doc))
    res2 = mark_terminal(runtime, "wb-ext-1", "ext-1", "repo-ext", lifecycle_status="retired", evidence="branch switched")
    assert res2["execution_workspace_state"]["lifecycle_status"] == "retired"
    assert git(source, "branch", "--show-current") == "user-later-branch"

    # State 3: already missing linked harness checkout -> retires cleanly after git worktree remove.
    ext_wt = tmp_path / "harness-wt"
    git(source, "worktree", "add", "-b", "work/harness", str(ext_wt), "HEAD")
    register_existing(
        ext_wt, workspace_id="wb-ext-1", execution_id="ext-missing", repository_id="repo-ext",
        created_for="task-ext2", owner="harness", runtime_root=runtime, workspace_root=root,
    )
    git(source, "worktree", "remove", str(ext_wt))
    res3 = mark_terminal(runtime, "wb-ext-1", "ext-missing", "repo-ext", lifecycle_status="retired", evidence="removed")
    assert res3["execution_workspace_state"]["lifecycle_status"] == "retired"


def test_cleanup_owned_skips_remote_finalization_without_creating_remote_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "isolated-config"
    cfg.mkdir()
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    _, runtime, prepared = prepare_fixture(tmp_path)
    mark_terminal(runtime, "workspace-1", "exec-1", "repo-1", lifecycle_status="discarded", evidence="done")
    cleaned = cleanup_owned(runtime, "workspace-1", "exec-1", "repo-1")
    assert cleaned["status"] == "cleaned"
    assert cleaned["remote_finalization"]["status"] == "skipped"
    assert not (cfg / "ssh-remote").exists()

