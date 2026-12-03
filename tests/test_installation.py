from __future__ import annotations

import json
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "bin" / "install.py"


def run_install(home: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    # Distribution behavior has local Git fixtures in test_perspective_distribution.py.
    offline = ["--perspectives", "bundled"]
    return subprocess.run(
        [sys.executable, str(INSTALLER), *offline, *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def load_installer_module():
    name = "work_bundle_installer_test_module"
    spec = importlib.util.spec_from_file_location(name, INSTALLER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_default_install_from_source_archive_uses_only_python_and_is_idempotent(tmp_path: Path) -> None:
    isolated_root = tmp_path / "archive # copy"
    for relative in [
        "bin/install.py",
        "bin/work-bundle-skill",
        "scripts/platform_runtime.py",
        "references/assets/template/bootstrap.yaml",
        "references/assets/template/projects.yaml",
        "references/assets/template/skill-registry.yaml",
    ]:
        source = REPO_ROOT / relative
        destination = isolated_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    skill = isolated_root / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: sample\ndescription: Sample skill.\n---\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)

    first = subprocess.run(
        [sys.executable, str(isolated_root / "bin" / "install.py")],
        cwd=isolated_root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    second = subprocess.run(
        [sys.executable, str(isolated_root / "bin" / "install.py")],
        cwd=isolated_root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    import yaml

    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr
    bootstrap_line = (home / ".work-bundle" / "bootstrap.yaml").read_text(encoding="utf-8").splitlines()[2]
    assert json.loads(bootstrap_line.split(":", 1)[1].strip()) == str(isolated_root)
    projects_registry = yaml.safe_load((home / ".work-bundle" / "registry" / "projects.yaml").read_text(encoding="utf-8"))
    assert projects_registry["registry_schema_version"] == 1
    assert projects_registry["projects"] == []
    assert projects_registry["device_bindings"] == {}
    assert (home / ".agents" / "skills" / "sample").resolve() == skill.parent.resolve()
    assert "created:" in first.stdout
    assert "skipped:" in second.stdout


def test_unknown_argument_returns_two_without_mutation(tmp_path: Path) -> None:
    home = tmp_path / "home"

    result = run_install(home, "--unknown")

    assert result.returncode == 2
    assert not home.exists()


def test_skill_collision_fails_before_default_install_writes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    first_skill = sorted(path.name for path in (REPO_ROOT / "skills").iterdir() if (path / "SKILL.md").is_file())[0]
    (home / ".agents" / "skills" / first_skill).mkdir(parents=True)

    result = run_install(home)

    assert result.returncode == 1
    assert "skill activation preflight failed" in result.stderr
    assert not (home / ".work-bundle").exists()


def test_skill_parent_file_fails_before_default_install_writes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".agents").write_text("obstruction\n", encoding="utf-8")

    result = run_install(home)

    assert result.returncode == 1
    assert "non-directory parent" in result.stderr
    assert not (home / ".work-bundle").exists()


def test_late_io_failure_reports_exact_partial_effects(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    installer = load_installer_module()
    directory = tmp_path / "output"
    first = directory / "first.txt"
    blocked = directory / "blocked.txt"
    plan = installer.EffectPlan(
        (
            installer.DirectoryEffect(directory, "created"),
            installer.FileEffect(first, b"first", "created"),
            installer.FileEffect(blocked, b"blocked", "created"),
        )
    )
    real_replace = installer.atomic_replace_bytes

    def fail_second(path: Path, content: bytes) -> None:
        if path == blocked:
            raise OSError(5, "simulated failure", str(path))
        real_replace(path, content)

    monkeypatch.setattr(installer, "build_effect_plan", lambda args: plan)
    monkeypatch.setattr(installer, "atomic_replace_bytes", fail_second)

    assert installer.main([]) == 1
    output = capsys.readouterr()
    assert first.read_bytes() == b"first"
    assert not blocked.exists()
    assert str(first) in output.out
    assert str(blocked) in output.out
    assert "partial effects" in output.err


def test_destination_rejects_link_like_parent(tmp_path: Path, monkeypatch) -> None:
    installer = load_installer_module()
    target = tmp_path / "junction-parent" / "output.json"
    monkeypatch.setattr(
        installer,
        "contains_link_like_component",
        lambda path, *, anchor: path == target.parent,
    )

    with pytest.raises(installer.InstallError, match="link-like parent"):
        installer._validate_destination(target, allow_file=True)


def test_destination_rejects_raw_parent_traversal(tmp_path: Path) -> None:
    installer = load_installer_module()
    raw_target = tmp_path / "junction" / ".." / "output.json"

    with pytest.raises(installer.InstallError, match="parent traversal"):
        installer._validate_destination(raw_target, allow_file=True)


def test_install_supports_explicit_skills_root_in_copy_mode(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    antigravity_skills = tmp_path / "gemini-config" / "skills"

    first = run_install(home, "--skills-root", str(antigravity_skills), "--skill-mode", "copy")
    assert first.returncode == 0, first.stdout + first.stderr
    assert not (home / ".agents").exists()

    first_skill = sorted(path.name for path in (REPO_ROOT / "skills").iterdir() if (path / "SKILL.md").is_file())[0]
    copied = antigravity_skills / first_skill / "SKILL.md"
    assert copied.is_file() and not (antigravity_skills / first_skill).is_symlink()

    second = run_install(home, "--skills-root", str(antigravity_skills), "--skill-mode", "copy")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "skipped:" in second.stdout

    copied.write_text("---\nname: " + first_skill + "\ndescription: stale\n---\n", encoding="utf-8")
    conflict = run_install(home, "--skills-root", str(antigravity_skills), "--skill-mode", "copy")
    assert conflict.returncode == 1
    assert "skill activation preflight failed" in conflict.stderr

    forced = run_install(home, "--force", "--skills-root", str(antigravity_skills), "--skill-mode", "copy")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert copied.read_text(encoding="utf-8") == (REPO_ROOT / "skills" / first_skill / "SKILL.md").read_text(encoding="utf-8")


def test_install_discovers_and_installs_builtin_ssh_remote_dev_skill(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    skills_root = tmp_path / "installed-skills"

    installed = run_install(home, "--skills-root", str(skills_root), "--skill-mode", "copy")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    copied = skills_root / "ssh-remote-dev" / "SKILL.md"
    assert copied.is_file() and not (skills_root / "ssh-remote-dev").is_symlink()
    assert copied.read_text(encoding="utf-8") == (REPO_ROOT / "skills" / "ssh-remote-dev" / "SKILL.md").read_text(
        encoding="utf-8"
    )

    template_agents = (REPO_ROOT / "references" / "assets" / "template" / "AGENTS.md").read_text(encoding="utf-8")
    assert "`remote.py`" in template_agents


def test_install_discovers_and_installs_builtin_orch_design_architecture_skill(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    skills_root = tmp_path / "installed-skills"

    installed = run_install(home, "--skills-root", str(skills_root), "--skill-mode", "copy")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    copied_skill = skills_root / "orch-design-architecture" / "SKILL.md"
    copied_guide = skills_root / "orch-design-architecture" / "references" / "outline-and-contract-guide.md"
    assert copied_skill.is_file() and not (skills_root / "orch-design-architecture").is_symlink()
    assert copied_skill.read_text(encoding="utf-8") == (
        REPO_ROOT / "skills" / "orch-design-architecture" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert copied_guide.is_file() and copied_guide.read_text(encoding="utf-8") == (
        REPO_ROOT / "skills" / "orch-design-architecture" / "references" / "outline-and-contract-guide.md"
    ).read_text(encoding="utf-8")
