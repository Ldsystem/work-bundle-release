from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "wb_branch_policy_test", REPO_ROOT / "scripts/work-bundle/branch_policy.py"
)
assert spec is not None and spec.loader is not None
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


@pytest.mark.parametrize("branch,reason", [
    ("main", "main"), ("master", "master"), ("trunk", "trunk"),
    ("release", "release"), ("releases", "releases"), ("stable", "stable"),
    ("support", "support"), ("maintenance", "maintenance"),
    ("production", "production"), ("prod", "prod"), ("staging", "staging"),
    ("gh-pages", "gh-pages"),
    ("release/v1/patch", "release/**"), ("releases/v2/patch", "releases/**"),
    ("stable/v1/patch", "stable/**"), ("support/v1/patch", "support/**"),
    ("maintenance/v1/patch", "maintenance/**"), ("production/eu/live", "production/**"),
    ("prod/eu/live", "prod/**"), ("staging/eu/live", "staging/**"),
    ("release-1.2", "release-*"), ("releases-2026", "releases-*"),
])
def test_conventional_protection_and_mutation_guard(branch: str, reason: str) -> None:
    assert policy.protected_branch_match(branch, release_branch="publish") == reason
    with pytest.raises(policy.BranchPolicyError) as protected:
        policy.require_nonprotected_working_branch(branch, release_branch="publish")
    assert protected.value.code == "WB_WORKING_BRANCH_PROTECTED"
    assert protected.value.details == {"branch": branch, "matched_pattern": reason}


@pytest.mark.parametrize("branch", [
    "wb", "wb-main", "feature/main", "maintenance-tool", "prerelease/v1",
    "releasecandidate", "productionize", "staging-area", "MAIN", "supporting",
])
def test_full_name_case_sensitive_matching_admits_near_names(branch: str) -> None:
    assert policy.protected_branch_match(branch, release_branch="publish") is None
    assert policy.require_nonprotected_working_branch(branch, release_branch="publish") == branch


def test_normalization_declared_target_custom_globs_and_reason_order() -> None:
    assert policy.protected_branch_match(" refs/heads/main ", release_branch="main") == "main"
    assert policy.protected_branch_match(" refs/heads/publish ", release_branch=" refs/heads/publish ") == "publish"
    assert policy.protected_branch_match("publish-next", release_branch="publish") is None
    assert policy.protected_branch_match(
        "deploy/eu/live", release_branch="publish", protected_patterns=[" refs/heads/deploy/* ", "*"]
    ) == "deploy/*"
    assert policy.protected_branch_match(
        "qa-2", release_branch="publish", protected_patterns=["qa-[12]", "qa-?"]
    ) == "qa-[12]"
    assert policy.require_nonprotected_working_branch(
        " refs/heads/wb ", release_branch="main"
    ) == "wb"


@pytest.mark.parametrize("branch,patterns,reason", [
    (" refs/heads/publish ", (), "publish"),
    ("deploy/eu/live", ("deploy/**",), "deploy/**"),
])
def test_guard_rejects_declared_release_and_repository_additions(branch: str, patterns: tuple, reason: str) -> None:
    with pytest.raises(policy.BranchPolicyError) as protected:
        policy.require_nonprotected_working_branch(
            branch, release_branch="publish", protected_patterns=patterns
        )
    assert protected.value.code == "WB_WORKING_BRANCH_PROTECTED"
    assert protected.value.details == {
        "branch": branch.strip().removeprefix("refs/heads/"), "matched_pattern": reason
    }


@pytest.mark.parametrize("branch", ["", "bad name", "bad..name", "foo.lock", "a//b", "-work", "a@{b", "a\x00b", "@{-1}"])
def test_git_ref_invalid_names_fail_before_policy_matching(branch: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_match(*args, **kwargs):
        pytest.fail("invalid ref reached protection matching")

    monkeypatch.setattr(policy, "protected_branch_match", unexpected_match)
    with pytest.raises(policy.BranchPolicyError) as invalid:
        policy.require_nonprotected_working_branch(branch, release_branch="main")
    assert invalid.value.code == "WB_BRANCH_NAME_INVALID"
    assert invalid.value.details["branch"] == branch


def test_guard_uses_git_branch_validation_without_changing_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", "-b", "base", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "untracked.txt").write_text("preserve")
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    actual_run = subprocess.run
    calls = []

    def observe_run(argv, **kwargs):
        calls.append(argv)
        return actual_run(argv, **kwargs)

    monkeypatch.setattr(policy.subprocess, "run", observe_run)
    assert policy.require_nonprotected_working_branch("wb", release_branch="main") == "wb"
    with pytest.raises(policy.BranchPolicyError):
        policy.require_nonprotected_working_branch("release/v1", release_branch="main")
    assert calls == [["git", "check-ref-format", "--branch", "wb"],
                     ["git", "check-ref-format", "--branch", "release/v1"]]
    assert {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("workspace,repository,expected", [
    ("work-bundle-workspace", "work-bundle-main", "wbw-wbm"),
    ("Example", "Source", "exa-sou"),
    ("main", "main", "mai-mai"),
    ("!!!", "???", "ws-repo"),
])
def test_deterministic_abbreviation_is_a_valid_candidate(workspace: str, repository: str, expected: str) -> None:
    candidate = policy.working_branch_candidate(workspace, repository)
    assert candidate == expected == policy.working_branch_candidate(workspace, repository)
    assert policy.require_nonprotected_working_branch(candidate, release_branch="main") == candidate


@pytest.mark.parametrize("repository,remote,release", [
    ({"default_branch": "main"}, None, "main"),
    ({"default_branch": "master"}, None, "master"),
    ({"default_branch": "wb"}, None, "main"),
    ({"default_branch": "master"}, "upstream", "upstream"),
    ({"default_branch": "wb", "branch_policy": {
        "schema_version": 1, "release_branch": "publish", "protected_patterns": ["deploy/**"]
    }}, "upstream", "publish"),
])
def test_read_only_resolution_retains_existing_working_choice_and_release_precedence(repository: dict, remote: str | None, release: str) -> None:
    result = policy.resolve_branch_policy(repository, remote_default_branch=remote)
    assert result == {"working_branch": repository["default_branch"], "release_branch": release,
                      "protected_patterns": repository.get("branch_policy", {}).get("protected_patterns", [])}
    result["protected_patterns"].append("new")
    assert "new" not in repository.get("branch_policy", {}).get("protected_patterns", [])


@pytest.mark.parametrize("remote,expected_release", [(None, "main"), ("upstream", "upstream")])
def test_resolution_does_not_consume_nonversioned_descriptive_policy(remote, expected_release) -> None:
    legacy = {"baseline_commit": "a" * 40, "development_branch": "historical-work",
              "release_branch": "historical-release", "protected_patterns": ["*"]}
    repository = {"default_branch": "wb", "branch_policy": legacy}
    assert policy.resolve_branch_policy(repository, remote_default_branch=remote) == {
        "working_branch": "wb", "release_branch": expected_release, "protected_patterns": [],
    }
    assert repository["branch_policy"] is legacy
    assert legacy["protected_patterns"] == ["*"]
