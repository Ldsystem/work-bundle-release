from __future__ import annotations

import argparse
from pathlib import Path
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
sys.path.insert(0, str(ORCHESTRATION))

from doctor import cmd_doctor  # noqa: E402
import doctor  # noqa: E402
import dispatcher  # noqa: E402


CURRENT_STAGE5_COMMANDS = {
    "write-executor-result",
    "list-executor-results",
    "transition-executor-result",
    "index-executor-results",
    "build-implementation-review-candidate",
    "write-implementation-review",
    "list-implementation-reviews",
    "write-accepted-task-result",
    "list-accepted-task-results",
    "write-final-workflow-review",
    "list-final-workflow-reviews",
    "finalize-reviewed-plan",
}


def read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def native_commands(parser: argparse.ArgumentParser) -> set[str]:
    return {
        command for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for command in action.choices
    }


def test_candidate_cli_names_commit_and_worktree_inputs_truthfully(capsys: pytest.CaptureFixture[str]) -> None:
    parser = dispatcher.build_parser()
    route = ["build-implementation-review-candidate", "--source-root", "/repository", "--kind", "commit"]
    args = parser.parse_args(route + ["--candidate-commit", "a" * 40])
    assert args.candidate_commit == "a" * 40
    assert args.base_commit is None
    worktree = parser.parse_args([
        "build-implementation-review-candidate", "--source-root", "/repository",
        "--kind", "worktree", "--base-commit", "b" * 40,
    ])
    assert worktree.base_commit == "b" * 40
    assert worktree.candidate_commit is None
    with pytest.raises(SystemExit):
        parser.parse_args(route + ["--candidate-commit", "a" * 40, "--base-commit", "b" * 40])
    with pytest.raises(SystemExit) as captured:
        parser.parse_args(["build-implementation-review-candidate", "--help"])
    assert captured.value.code == 0
    help_text = capsys.readouterr().out
    assert "reviewed commit" in help_text
    assert "worktree baseline" in help_text


@pytest.mark.parametrize("command, prefix", [
    ("write-executor-result", "result-"), ("write-implementation-review", "review-"),
    ("write-accepted-task-result", "accepted-"), ("write-final-workflow-review", "final-"),
])
def test_result_review_id_help_matches_accepted_catalog_shapes(command: str, prefix: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as captured:
        dispatcher.build_parser().parse_args([command, "--help"])
    assert captured.value.code == 0
    assert prefix + "[a-z0-9][a-z0-9-]*" in capsys.readouterr().out
    for document in ("scripts/orchestration/README.md", "references/assets/orchestration/workflow.md"):
        assert prefix + "[a-z0-9][a-z0-9-]*" in read(document)


def test_dispatcher_registers_review_commands() -> None:
    parser = dispatcher.build_parser()
    assert CURRENT_STAGE5_COMMANDS <= native_commands(parser)
    help_text = parser.format_help()
    for command in CURRENT_STAGE5_COMMANDS:
        assert command in help_text


def test_scaffold_registration_and_documented_scope_match_public_parser() -> None:
    import scaffolds
    parser = dispatcher.build_parser()
    assert "scaffold" in native_commands(parser)
    for family in scaffolds.SUPPORTED_FAMILIES:
        args = parser.parse_args(["scaffold", "--family", family])
        assert args.family == family
        for document in ("scripts/orchestration/README.md", "references/assets/orchestration/workflow.md"):
            assert family in read(document)


def test_doctor_validates_current_catalog_and_commands(capsys: pytest.CaptureFixture[str]) -> None:
    cmd_doctor(argparse.Namespace())
    assert capsys.readouterr().out.strip() == "ok"


def test_doctor_reports_invalid_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    catalog = tmp_path / "catalog.yaml"
    catalog.write_text("artifact_families: wrong\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "CATALOG", catalog)
    with pytest.raises(SystemExit) as error:
        cmd_doctor(argparse.Namespace())
    assert error.value.code == 1
    assert "invalid current artifact-family catalog:" in capsys.readouterr().out


def test_doctor_reports_missing_registered_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    parser = dispatcher.build_parser()
    routes = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    routes.choices.pop("write-executor-result")
    monkeypatch.setattr(dispatcher, "build_parser", lambda: parser)
    with pytest.raises(SystemExit) as error:
        cmd_doctor(argparse.Namespace())
    assert error.value.code == 1
    assert "missing current orchestration commands: write-executor-result" in capsys.readouterr().out


def test_doctor_validates_complete_command_surface_and_plan_semantic_families(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import script_guide

    assert doctor.CURRENT_COMMANDS == set(script_guide.canonical_command_names("orch"))
    assert {"transition-implementation-review", "transition-accepted-task-result"} <= doctor.CURRENT_COMMANDS

    orig_fp = doctor.family_policy

    def mutated_policy(cat, fam):
        policy = orig_fp(cat, fam)
        if fam == "semantic-model":
            return {**policy, "lifecycle": {**policy["lifecycle"], "authority": "location"}}
        return policy

    monkeypatch.setattr(doctor, "family_policy", mutated_policy)

    with pytest.raises(SystemExit) as error:
        cmd_doctor(argparse.Namespace())
    assert error.value.code == 1
    assert "semantic-model family policy is not yaml/current owned" in capsys.readouterr().out
