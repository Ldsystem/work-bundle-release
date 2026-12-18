from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def installer():
    name = "perspective_distribution_installer"
    spec = importlib.util.spec_from_file_location(name, ROOT / "bin/install.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def registry(tmp_path):
    root = tmp_path / "registry-source"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Fixture")
    catalog = root / "catalogs/software-development/catalog.yaml"
    catalog.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "references/assets/keep-summarizing/perspective/software-development.yaml", catalog)
    (root / "index.yaml").write_text(
        "schema_version: 1\ndefault_catalog: software-development\ncatalogs:\n"
        "  - id: software-development\n    name: Software Development\n"
        "    description: Software knowledge.\n    version: '1'\n"
        "    path: catalogs/software-development/catalog.yaml\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "Catalog fixture")
    return root


def plan(module, tmp_path, monkeypatch, registry, *flags):
    home = tmp_path / "home"
    monkeypatch.setattr(module.Path, "home", lambda: home)
    monkeypatch.setattr(module, "PERSPECTIVE_REGISTRY_REMOTE", str(registry))
    monkeypatch.setattr(module, "_run_skill_preview", lambda *a, **k: module.SkillEffect((), ()))
    result = module.build_effect_plan(module.build_parser().parse_args(list(flags)))
    return result, home / ".work-bundle/perspective/registry"


def apply(module, effects):
    summary = module.Summary()
    # This suite isolates distribution from the separately tested skill installer.
    effects = module.EffectPlan(tuple(effect for effect in effects.effects if not isinstance(effect, module.SkillEffect)), effects.notices)
    module.apply_effect_plan(effects, dry_run=False, summary=summary)
    return summary


def test_clone_validated_registry_and_reuse_without_network(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    assert not destination.exists()
    apply(module, effects)
    assert (destination / "index.yaml").read_bytes() == (registry / "index.yaml").read_bytes()
    assert (destination / "catalogs/software-development/catalog.yaml").read_bytes() == (
        ROOT / "references/assets/keep-summarizing/perspective/software-development.yaml").read_bytes()
    git(destination, "config", "user.email", "fixture@example.invalid")
    (destination / "local.txt").write_text("preserve")
    original = module._registry_git
    calls = []
    monkeypatch.setattr(module, "_registry_git", lambda *a, **k: (calls.append(a), original(*a, **k))[1])
    effects, _ = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    assert (destination / "local.txt").read_text() == "preserve"
    assert not any("clone" in call or "fetch" in call for call in calls)


def test_refresh_is_explicit_fast_forward_and_dirty_checkout_is_preserved(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    old = git(destination, "rev-parse", "HEAD")
    (registry / "README.md").write_text("new release\n")
    git(registry, "add", "README.md")
    git(registry, "commit", "-m", "New release")
    effects, _ = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    assert git(destination, "rev-parse", "HEAD") == old
    (destination / "local.txt").write_text("keep")
    with pytest.raises(module.InstallError, match="dirty"):
        plan(module, tmp_path, monkeypatch, registry, "--refresh-perspectives")
    assert git(destination, "rev-parse", "HEAD") == old
    (destination / "local.txt").unlink()
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--refresh-perspectives")
    apply(module, effects)
    assert git(destination, "rev-parse", "HEAD") == git(registry, "rev-parse", "HEAD")


def test_invalid_remote_catalog_is_not_promoted_or_substituted(tmp_path, monkeypatch, registry, capsys):
    module = installer()
    (registry / "index.yaml").write_text("schema_version: 99\n")
    git(registry, "add", ".")
    git(registry, "commit", "-m", "Invalid candidate")
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    assert not destination.exists()
    assert "registry unavailable" in capsys.readouterr().out
    assert not list(destination.parent.glob(".registry-*"))
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--perspectives", "registry")
    with pytest.raises(module.InstallError, match="registry unavailable"):
        apply(module, effects)


@pytest.mark.parametrize("failure", ["offline", "timeout", "auth"])
def test_bounded_network_failure_is_safe_and_default_install_remains_offline_capable(tmp_path, monkeypatch, registry, failure, capsys):
    module = installer()
    original = module._registry_git
    def fail(*args, **kwargs):
        if "clone" in args:
            if failure == "timeout":
                raise subprocess.TimeoutExpired("git", 30)
            raise module.InstallError("Git operation failed")
        return original(*args, **kwargs)
    monkeypatch.setattr(module, "_registry_git", fail)
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    summary = apply(module, effects)
    assert not destination.exists()
    assert not summary.failed
    output = capsys.readouterr().out
    assert "registry unavailable" in output and "bundled" in output


def test_dry_run_and_explicit_bundled_source_do_not_clone(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    monkeypatch.setattr(module, "_registry_git", lambda *a, **k: pytest.fail("dry run must not invoke git"))
    module.apply_effect_plan(effects, dry_run=True, summary=module.Summary())
    assert not destination.exists()
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--perspectives", "bundled")
    apply(module, effects)
    assert not destination.exists()


def test_missing_parser_preserves_plain_python_install_but_refuses_explicit_registry(tmp_path, monkeypatch, registry):
    module = installer()
    monkeypatch.setattr(module, "_perspective_api", lambda: (_ for _ in ()).throw(ModuleNotFoundError("yaml")))
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    assert not destination.exists()
    with pytest.raises(module.InstallError, match="validation dependencies"):
        plan(module, tmp_path, monkeypatch, registry, "--perspectives", "registry")


def test_custom_locators_and_override_bytes_are_preserved(tmp_path, monkeypatch, registry):
    module = installer()
    home = tmp_path / "home"
    config = home / ".work-bundle"
    config.mkdir(parents=True)
    bootstrap = module._bootstrap_content((ROOT / "references/assets/template/bootstrap.yaml").read_bytes())
    bootstrap = bootstrap.replace(b"/perspective/registry", b"/catalog-source").replace(b"/perspective/override", b"/catalog-overrides")
    (config / "bootstrap.yaml").write_bytes(bootstrap)
    override = config / "catalog-overrides/custom/catalog.yaml"
    override.parent.mkdir(parents=True)
    override.write_text("user data")
    effects, _ = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    assert (config / "catalog-source/index.yaml").is_file()
    assert (config / "bootstrap.yaml").read_bytes() == bootstrap
    assert override.read_text() == "user data"
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--force")
    apply(module, effects)
    api = module._perspective_api()
    paths = api.resolve_discovery_paths(config_root=config, toolkit_root=ROOT)
    assert paths["perspective_registry"] == config / "catalog-source"
    assert paths["perspective_overrides"] == config / "catalog-overrides"
    assert override.read_text() == "user data"


def test_registry_path_escape_or_link_is_rejected_before_install_writes(tmp_path, monkeypatch, registry):
    module = installer()
    home = tmp_path / "home"
    config = home / ".work-bundle"
    config.mkdir(parents=True)
    bootstrap = module._bootstrap_content((ROOT / "references/assets/template/bootstrap.yaml").read_bytes())
    bootstrap = bootstrap.replace(b"$work_bundle_config_root/perspective/registry", str(tmp_path / "escape").encode())
    (config / "bootstrap.yaml").write_bytes(bootstrap)
    with pytest.raises(module.InstallError):
        plan(module, tmp_path, monkeypatch, registry)
    assert not (config / "registry").exists()


def test_git_execution_is_noninteractive_bounded_and_does_not_echo_errors(monkeypatch):
    module = installer()
    calls = []
    def failure(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 128, "", "CANARY_TOKEN from remote")
    monkeypatch.setattr(module.subprocess, "run", failure)
    with pytest.raises(module.InstallError) as error:
        module._registry_git("clone", "--", "https://example.invalid/private", "destination")
    assert "CANARY_TOKEN" not in str(error.value)
    command, kwargs = calls[0]
    assert kwargs["timeout"] == 30
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert kwargs["env"]["GCM_INTERACTIVE"] == "Never"
    assert "protocol.ext.allow=never" in command


def test_invalid_refresh_does_not_change_existing_catalog_or_head(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    old = git(destination, "rev-parse", "HEAD")
    content = (destination / "index.yaml").read_bytes()
    (registry / "index.yaml").write_text("schema_version: 99\n")
    git(registry, "add", ".")
    git(registry, "commit", "-m", "Invalid later release")
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--refresh-perspectives")
    with pytest.raises(module.InstallError, match="registry unavailable"):
        apply(module, effects)
    assert git(destination, "rev-parse", "HEAD") == old
    assert (destination / "index.yaml").read_bytes() == content


def test_unconfigured_remote_defaults_to_bundled_and_accepts_explicit_remote(tmp_path, monkeypatch, registry):
    module = installer()
    home = tmp_path / "home"
    monkeypatch.setattr(module.Path, "home", lambda: home)
    monkeypatch.delenv("WB_PERSPECTIVE_REGISTRY_REMOTE", raising=False)
    monkeypatch.setattr(module, "_run_skill_preview", lambda *a, **k: module.SkillEffect((), ()))

    assert module.PERSPECTIVE_REGISTRY_REMOTE == ""
    effects = module.build_effect_plan(module.build_parser().parse_args([]))
    assert not any(isinstance(effect, module.PerspectiveRegistryEffect) for effect in effects.effects)
    assert any("no registry remote configured" in notice for notice in effects.notices)

    with pytest.raises(module.InstallError, match="not configured"):
        module.build_effect_plan(module.build_parser().parse_args(["--perspectives", "registry"]))

    explicit = module.build_effect_plan(
        module.build_parser().parse_args(["--perspective-registry-remote", str(registry)])
    )
    apply(module, explicit)
    assert (home / ".work-bundle/perspective/registry/index.yaml").is_file()


def test_existing_other_origin_is_not_repurposed(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    old = git(destination, "rev-parse", "HEAD")
    git(destination, "remote", "set-url", "origin", "https://example.invalid/other")
    effects, _ = plan(module, tmp_path, monkeypatch, registry)
    assert not any(isinstance(effect, module.PerspectiveRegistryEffect) for effect in effects.effects)
    assert any("checkout preserved" in notice for notice in effects.notices)
    with pytest.raises(module.InstallError, match="origin differs"):
        plan(module, tmp_path, monkeypatch, registry, "--perspectives", "registry")
    assert git(destination, "rev-parse", "HEAD") == old


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlink fixture")
def test_registry_symlink_destination_is_not_followed(tmp_path, monkeypatch, registry):
    module = installer()
    home = tmp_path / "home"
    destination = home / ".work-bundle/perspective/registry"
    destination.parent.mkdir(parents=True)
    destination.symlink_to(registry, target_is_directory=True)
    with pytest.raises(module.InstallError):
        plan(module, tmp_path, monkeypatch, registry)
    assert destination.is_symlink()
    assert not (home / ".work-bundle/registry").exists()


def test_refresh_refuses_local_commits_instead_of_resetting_them(tmp_path, monkeypatch, registry):
    module = installer()
    effects, destination = plan(module, tmp_path, monkeypatch, registry)
    apply(module, effects)
    git(destination, "config", "user.name", "Fixture")
    git(destination, "config", "user.email", "fixture@example.invalid")
    (destination / "local.md").write_text("local commit")
    git(destination, "add", ".")
    git(destination, "commit", "-m", "Local catalog work")
    old = git(destination, "rev-parse", "HEAD")
    effects, _ = plan(module, tmp_path, monkeypatch, registry, "--refresh-perspectives")
    with pytest.raises(module.InstallError, match="registry unavailable"):
        apply(module, effects)
    assert git(destination, "rev-parse", "HEAD") == old
    assert (destination / "local.md").read_text() == "local commit"
