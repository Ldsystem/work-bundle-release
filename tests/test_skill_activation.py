from __future__ import annotations

import json
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SKILL_COMMAND = ROOT / "bin" / "work-bundle-skill"
SKILL_ROOT = ROOT / "skills"


def run_skill(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--home", str(home), *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def skill_names() -> list[str]:
    return sorted(path.name for path in SKILL_ROOT.iterdir() if (path / "SKILL.md").is_file())


def load_skill_module():
    name = "work_bundle_skill_test_module"
    loader = importlib.machinery.SourceFileLoader(name, str(SKILL_COMMAND))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    return module


def test_list_and_validate_contract_is_preserved(tmp_path: Path) -> None:
    listed = run_skill(tmp_path, "list")
    validated = run_skill(tmp_path, "validate")

    assert listed.returncode == 0, listed.stderr
    assert validated.returncode == 0, validated.stderr
    assert json.loads(listed.stdout)["skills"] == skill_names()
    assert json.loads(validated.stdout)["ok"] is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink behavior")
def test_enable_and_disable_use_exactly_owned_posix_symlink(tmp_path: Path) -> None:
    name = skill_names()[0]
    destination = tmp_path / ".agents" / "skills" / name

    enabled = run_skill(tmp_path, "enable", "--name", name)
    repeated = run_skill(tmp_path, "enable", "--name", name)
    disabled = run_skill(tmp_path, "disable", "--name", name)

    assert enabled.returncode == 0, enabled.stderr
    assert "create symlink" in json.loads(enabled.stdout)["action"]
    assert "already exists" in json.loads(repeated.stdout)["action"]
    assert "remove symlink" in json.loads(disabled.stdout)["action"]
    assert not destination.exists() and not destination.is_symlink()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink behavior")
def test_unowned_symlink_is_rejected_even_with_force(tmp_path: Path) -> None:
    name = skill_names()[0]
    destination = tmp_path / ".agents" / "skills" / name
    destination.parent.mkdir(parents=True)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    destination.symlink_to(unrelated, target_is_directory=True)

    result = run_skill(tmp_path, "enable", "--name", name, "--force")

    assert result.returncode == 1
    assert "unmanaged symlink" in result.stderr
    assert destination.resolve() == unrelated.resolve()


def test_enable_all_validates_every_destination_before_mutation(tmp_path: Path) -> None:
    names = skill_names()
    first = tmp_path / ".agents" / "skills" / names[0]
    blocked = tmp_path / ".agents" / "skills" / names[1]
    blocked.mkdir(parents=True)

    result = run_skill(tmp_path, "enable-all")

    assert result.returncode == 1
    assert "non-link path" in result.stderr
    assert not first.exists() and not first.is_symlink()
    assert blocked.is_dir()


def test_enable_all_dry_run_is_non_mutating(tmp_path: Path) -> None:
    result = run_skill(tmp_path, "enable-all", "--dry-run")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["count"] == len(skill_names())
    assert not (tmp_path / ".agents").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink fixture")
def test_disable_all_validates_every_destination_before_mutation(tmp_path: Path) -> None:
    names = skill_names()
    first = tmp_path / ".agents" / "skills" / names[0]
    first.parent.mkdir(parents=True)
    first.symlink_to(SKILL_ROOT / names[0], target_is_directory=True)
    blocked = tmp_path / ".agents" / "skills" / names[1]
    blocked.mkdir()

    result = run_skill(tmp_path, "disable-all")

    assert result.returncode == 1
    assert "non-link path" in result.stderr
    assert first.is_symlink()
    assert blocked.is_dir()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink fixture")
def test_skill_root_beneath_symlink_parent_is_rejected(tmp_path: Path) -> None:
    name = skill_names()[0]
    external = tmp_path / "external"
    external.mkdir()
    (tmp_path / ".agents").symlink_to(external, target_is_directory=True)

    result = run_skill(tmp_path, "enable", "--name", name)

    assert result.returncode == 1
    assert "link-like parent" in result.stderr
    assert not (external / "skills" / name).exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink fixture")
def test_skill_home_rejects_raw_parent_traversal_before_normalization(tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "external", target_is_directory=True)
    raw_home = linked / ".." / "home"

    result = run_skill(raw_home, "enable", "--name", skill_names()[0])

    assert result.returncode == 1
    assert "parent traversal" in result.stderr
    assert not (tmp_path / "home" / ".agents").exists()


def test_projected_windows_skill_home_rejects_raw_parent_traversal(tmp_path: Path) -> None:
    module = load_skill_module()
    raw_home = tmp_path / "junction" / ".." / "home"

    with pytest.raises(FileExistsError, match="parent traversal"):
        module.plan_enable(skill_names()[0], home=str(raw_home), force=False)


def test_projected_junction_or_reparse_skill_parent_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load_skill_module()
    monkeypatch.setattr(module, "contains_link_like_component", lambda path, *, anchor: True)

    with pytest.raises(FileExistsError, match="link-like parent"):
        module.plan_enable(skill_names()[0], home=str(tmp_path), force=False)


@pytest.mark.parametrize("kind_name", ["JUNCTION", "REPARSE"])
def test_unowned_windows_link_like_destinations_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind_name: str
) -> None:
    module = load_skill_module()
    name = skill_names()[0]
    destination = module.link_path(name, str(tmp_path))
    kind = getattr(module.PathKind, kind_name)
    original_classifier = module.classify_path
    monkeypatch.setattr(module, "classify_path", lambda path: kind if path == destination else original_classifier(path))
    monkeypatch.setattr(module, "_resolved_target", lambda path: tmp_path / "unrelated")

    with pytest.raises(FileExistsError, match="unmanaged"):
        module.plan_enable(name, home=str(tmp_path), force=True)


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction behavior")
def test_native_windows_enable_and_disable_use_directory_junction(tmp_path: Path) -> None:
    name = skill_names()[0]
    destination = tmp_path / ".agents" / "skills" / name

    enabled = run_skill(tmp_path, "enable", "--name", name)

    assert enabled.returncode == 0, enabled.stderr
    assert destination.is_junction()
    assert destination.resolve() == (SKILL_ROOT / name).resolve()
    assert "create junction" in json.loads(enabled.stdout)["action"]

    disabled = run_skill(tmp_path, "disable", "--name", name)
    assert disabled.returncode == 0, disabled.stderr
    assert not destination.exists()


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction behavior")
def test_native_windows_junction_parent_is_rejected(tmp_path: Path) -> None:
    external = tmp_path / "external"
    external.mkdir()
    junction = tmp_path / ".agents"
    created = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(external)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert created.returncode == 0, created.stdout + created.stderr

    result = run_skill(tmp_path, "enable", "--name", skill_names()[0])

    assert result.returncode == 1
    assert "link-like parent" in result.stderr


def test_copy_mode_with_explicit_skills_root_supports_idempotent_force_and_disable(tmp_path: Path) -> None:
    name = skill_names()[0]
    skills_root = tmp_path / "antigravity" / "skills"
    destination = skills_root / name

    first = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "enable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, first.stderr
    assert "create copy" in json.loads(first.stdout)["action"]
    assert destination.is_dir() and not destination.is_symlink()
    assert (destination / "SKILL.md").read_text(encoding="utf-8") == (SKILL_ROOT / name / "SKILL.md").read_text(encoding="utf-8")

    repeated = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "enable", "--name", name, "--skills-root", str(skills_root), "--mode", "copy"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert repeated.returncode == 0, repeated.stderr
    assert "copy already exists" in json.loads(repeated.stdout)["action"]

    (destination / "SKILL.md").write_text("---\nname: " + name + "\ndescription: modified\n---\n", encoding="utf-8")
    conflict = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "enable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert conflict.returncode == 1
    assert "modified or unmanaged directory" in conflict.stderr

    forced = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "enable", "--name", name, "--force"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert forced.returncode == 0, forced.stderr
    assert "replace copy" in json.loads(forced.stdout)["action"]
    assert (destination / "SKILL.md").read_text(encoding="utf-8") == (SKILL_ROOT / name / "SKILL.md").read_text(encoding="utf-8")

    disabled = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "disable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert disabled.returncode == 0, disabled.stderr
    assert "remove copy" in json.loads(disabled.stdout)["action"]
    assert not destination.exists()


def test_copy_mode_disable_refuses_modified_or_user_augmented_directory(tmp_path: Path) -> None:
    name = skill_names()[0]
    skills_root = tmp_path / "antigravity" / "skills"
    destination = skills_root / name

    enabled = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "enable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert enabled.returncode == 0, enabled.stderr

    # User-added file inside the copied skill directory must prevent deletion.
    user_note = destination / "user-notes.md"
    user_note.write_text("keep me", encoding="utf-8")

    refused_extra = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "disable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert refused_extra.returncode == 1
    assert "modified or unverified" in refused_extra.stderr
    assert user_note.read_text(encoding="utf-8") == "keep me"

    # Remove the extra file, add an empty user directory — must still refuse deletion.
    user_note.unlink()
    empty_dir = destination / "user-empty-dir"
    empty_dir.mkdir()

    refused_dir = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "disable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert refused_dir.returncode == 1
    assert "modified or unverified" in refused_dir.stderr
    assert empty_dir.is_dir()

    # Restore exact canonical contents, then modify SKILL.md body while keeping frontmatter name.
    empty_dir.rmdir()
    original_skill = (destination / "SKILL.md").read_text(encoding="utf-8")
    (destination / "SKILL.md").write_text(original_skill + "\nLocal user customization.\n", encoding="utf-8")

    refused_modified = subprocess.run(
        [sys.executable, str(SKILL_COMMAND), "--skills-root", str(skills_root), "--mode", "copy", "disable", "--name", name],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert refused_modified.returncode == 1
    assert "modified or unverified" in refused_modified.stderr
    assert (destination / "SKILL.md").is_file()


def test_source_destination_overlap_is_rejected_in_enable_and_disable() -> None:
    name = skill_names()[0]
    for mode in ("copy", "link"):
        for subcommand in ("enable", "disable"):
            result = subprocess.run(
                [
                    sys.executable,
                    str(SKILL_COMMAND),
                    "--skills-root",
                    str(SKILL_ROOT),
                    "--mode",
                    mode,
                    "--dry-run",
                    subcommand,
                    "--name",
                    name,
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 1, f"Expected overlap rejection for {mode} {subcommand}"
            assert "overlapping toolkit skill source" in result.stderr
            assert (SKILL_ROOT / name / "SKILL.md").is_file()


def test_builtin_ssh_remote_dev_skill_is_discovered_validated_and_activatable(tmp_path: Path) -> None:
    listed = run_skill(tmp_path, "list")
    assert listed.returncode == 0, listed.stderr
    assert "ssh-remote-dev" in json.loads(listed.stdout)["skills"]

    validated = run_skill(tmp_path, "validate", "--name", "ssh-remote-dev")
    assert validated.returncode == 0, validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["ok"] is True
    assert payload["issues"] == []

    skill_text = (SKILL_ROOT / "ssh-remote-dev" / "SKILL.md").read_text(encoding="utf-8")
    assert "scripts/remote.py guide" in skill_text
    assert "references/assets/remote/contract/contracts.md" in skill_text
    for forbidden in (
        "operation-prerequisites-and-recovery",
        "restriction-value",
        "personal-agent-practices",
        "work-bundle-gui",
        "remote-targets.yaml",
    ):
        assert forbidden not in skill_text

    skills_root = tmp_path / "client" / "skills"
    enabled = subprocess.run(
        [
            sys.executable,
            str(SKILL_COMMAND),
            "--skills-root",
            str(skills_root),
            "--mode",
            "copy",
            "enable",
            "--name",
            "ssh-remote-dev",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert enabled.returncode == 0, enabled.stderr
    copied = skills_root / "ssh-remote-dev" / "SKILL.md"
    assert copied.is_file()
    assert copied.read_text(encoding="utf-8") == skill_text

    disabled = subprocess.run(
        [
            sys.executable,
            str(SKILL_COMMAND),
            "--skills-root",
            str(skills_root),
            "--mode",
            "copy",
            "disable",
            "--name",
            "ssh-remote-dev",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert disabled.returncode == 0, disabled.stderr
    assert not (skills_root / "ssh-remote-dev").exists()


def test_orch_design_architecture_skill_listed_validated_and_copy_installed(tmp_path: Path) -> None:
    listed = run_skill(tmp_path, "list")
    assert listed.returncode == 0, listed.stderr
    assert "orch-design-architecture" in json.loads(listed.stdout)["skills"]

    validated = run_skill(tmp_path, "validate", "--name", "orch-design-architecture")
    assert validated.returncode == 0, validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["ok"] is True
    assert payload["issues"] == []

    skill_text = (SKILL_ROOT / "orch-design-architecture" / "SKILL.md").read_text(encoding="utf-8")
    guide_text = (
        SKILL_ROOT / "orch-design-architecture" / "references" / "outline-and-contract-guide.md"
    ).read_text(encoding="utf-8")
    assert len(skill_text.split()) <= 600
    assert "orch.py guide" in skill_text
    assert "outline-specification-v3.md" in skill_text
    assert "orch-open-questions" in skill_text
    assert "tendency" in skill_text
    for forbidden in (
        "personal-agent-practices",
        "pstack-",
        "human-oriented-expression",
        "architect-branch-composition",
        "transitional-compromise",
        "convenience-tradeoff",
    ):
        assert forbidden not in skill_text
        assert forbidden not in guide_text

    skills_root = tmp_path / "client" / "skills"
    enabled = subprocess.run(
        [
            sys.executable,
            str(SKILL_COMMAND),
            "--skills-root",
            str(skills_root),
            "--mode",
            "copy",
            "enable",
            "--name",
            "orch-design-architecture",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert enabled.returncode == 0, enabled.stderr
    copied_skill = skills_root / "orch-design-architecture" / "SKILL.md"
    copied_guide = skills_root / "orch-design-architecture" / "references" / "outline-and-contract-guide.md"
    assert copied_skill.is_file() and copied_skill.read_text(encoding="utf-8") == skill_text
    assert copied_guide.is_file() and copied_guide.read_text(encoding="utf-8") == guide_text

    disabled = subprocess.run(
        [
            sys.executable,
            str(SKILL_COMMAND),
            "--skills-root",
            str(skills_root),
            "--mode",
            "copy",
            "disable",
            "--name",
            "orch-design-architecture",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert disabled.returncode == 0, disabled.stderr
    assert not (skills_root / "orch-design-architecture").exists()


def test_orch_create_specification_option_tendency_pointer_and_budget(tmp_path: Path) -> None:
    validated = run_skill(tmp_path, "validate", "--name", "orch-create-specification")
    assert validated.returncode == 0, validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["ok"] is True
    assert payload["issues"] == []

    skill_text = (SKILL_ROOT / "orch-create-specification" / "SKILL.md").read_text(encoding="utf-8")
    assert len(skill_text.split()) <= 900
    assert "orch-open-questions" in skill_text
    assert "tendency" in skill_text
    assert "orch.py guide write-spec" in skill_text
    for forbidden in (
        "transitional-compromise",
        "convenience-tradeoff",
    ):
        assert forbidden not in skill_text
