"""Isolated behavioral regressions for wb.py --config-root isolation and detach-workspace."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
WB_SCRIPT = SCRIPTS_DIR / "wb.py"
WORK_BUNDLE_DIR = SCRIPTS_DIR / "work-bundle"

EXPECTED_UNSUPPORTED_ENV_CODE = "WB_INFRASTRUCTURE_CONFIG_ROOT_ENV_UNSUPPORTED"


def _init_config_root(
    base: Path,
    *,
    name: str = "cfg",
    bindings: dict[str, dict[str, Any]] | None = None,
    projects: list[dict[str, Any]] | None = None,
) -> Path:
    root = base / name
    (root / "registry").mkdir(parents=True, exist_ok=True)
    bootstrap = {
        "bootstrap_version": "v1",
        "authority": "canonical",
        "work_bundle_root": str(REPO_ROOT),
        "project_registry": "$work_bundle_config_root/registry/projects.yaml",
        "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
    }
    (root / "bootstrap.yaml").write_text(
        yaml.safe_dump(bootstrap, sort_keys=False),
        encoding="utf-8",
    )
    registry_doc = {
        "registry_schema_version": 1,
        "projects": list(projects or []),
        "device_bindings": dict(bindings or {}),
    }
    (root / "registry" / "projects.yaml").write_text(
        yaml.safe_dump(registry_doc, sort_keys=False),
        encoding="utf-8",
    )
    return root


def _binding_entry(slug: str, workspace_root: Path | str) -> dict[str, Any]:
    return {
        "slug": slug,
        "workspace_root": str(workspace_root),
        "repositories": {},
    }


def _read_registry(cfg: Path) -> dict[str, Any]:
    return yaml.safe_load((cfg / "registry" / "projects.yaml").read_text(encoding="utf-8"))


def _write_project_metadata(workspace_root: Path, content: str) -> Path:
    metadata = workspace_root / ".work-bundle" / "project.yaml"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text(content, encoding="utf-8")
    return metadata


def _run_wb(
    home_dir: Path,
    *args: str,
    env_overrides: dict[str, str | None] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    home_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    env["WORK_BUNDLE_INVOCATION_LOG"] = "0"
    env.pop("WB_CONFIG_ROOT", None)
    env.pop("WORK_BUNDLE_CONFIG_ROOT", None)
    env.pop("WB_WORK_BUNDLE_ROOT", None)
    if env_overrides:
        for key, value in env_overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    return subprocess.run(
        [sys.executable, str(WB_SCRIPT), *args],
        cwd=cwd or REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _load_json_no_traceback(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    assert "Traceback" not in proc.stdout
    assert "Traceback" not in proc.stderr
    return json.loads(proc.stdout)


def _load_work_bundle_modules(monkeypatch: pytest.MonkeyPatch):
    saved_modules = {
        name: mod
        for name, mod in sys.modules.items()
        if getattr(mod, "__file__", None)
        and (
            Path(str(mod.__file__)).resolve().is_relative_to(SCRIPTS_DIR.resolve())
        )
    }
    for name in list(saved_modules):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    monkeypatch.syspath_prepend(str(WORK_BUNDLE_DIR))

    def _restore() -> None:
        for name in list(sys.modules):
            mod = sys.modules.get(name)
            mod_file = getattr(mod, "__file__", None)
            if mod_file and Path(str(mod_file)).resolve().is_relative_to(SCRIPTS_DIR.resolve()):
                sys.modules.pop(name, None)
        sys.modules.update(saved_modules)

    spec = importlib.util.spec_from_file_location("_test_wb_dispatcher", WORK_BUNDLE_DIR / "dispatcher.py")
    assert spec is not None and spec.loader is not None
    dispatcher = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = dispatcher
    spec.loader.exec_module(dispatcher)
    return dispatcher, sys.modules["core"], sys.modules["infrastructure"], _restore


def _legacy_rule_markdown(rule_id: str) -> str:
    return "\n".join(
        [
            "---",
            f"id: {rule_id}",
            "applies_when:",
            "  - an agent runs an isolated test command",
            "enforcement: must",
            "load: conditional",
            "requires: []",
            "---",
            "",
            f"# {rule_id}",
            "",
            "## Purpose",
            "",
            "Exercise legacy rule migration command output.",
            "",
            "## Must",
            "",
            "- Keep test state isolated.",
            "",
            "## Must Not",
            "",
            "- Touch global state.",
            "",
        ]
    )


def test_config_root_pre_and_post_subcommand_and_precedence(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home_cfg = home / ".work-bundle"
    env_cfg = tmp_path / "env-cfg"
    cli_pre = tmp_path / "cli-pre"
    cli_post = tmp_path / "cli-post"
    cli_eq_pre = tmp_path / "cli-eq-pre"
    cli_eq_post = tmp_path / "cli-eq-post"

    # --config-root beats WB_CONFIG_ROOT and HOME (both pre and post, space and = forms).
    for argv, expected in (
        (["--config-root", str(cli_pre), "defect-ensure-store"], cli_pre),
        (["defect-ensure-store", "--config-root", str(cli_post)], cli_post),
        ([f"--config-root={cli_eq_pre}", "defect-ensure-store"], cli_eq_pre),
        (["defect-ensure-store", f"--config-root={cli_eq_post}"], cli_eq_post),
    ):
        res = _run_wb(home, *argv, env_overrides={"WB_CONFIG_ROOT": str(env_cfg)})
        assert res.returncode == 0, res.stdout + res.stderr
        assert (expected / "defect").is_dir()
        assert not (env_cfg / "defect").exists()
        assert not (home_cfg / "defect").exists()

    # WB_CONFIG_ROOT beats HOME when --config-root is absent.
    res_env = _run_wb(home, "defect-ensure-store", env_overrides={"WB_CONFIG_ROOT": str(env_cfg)})
    assert res_env.returncode == 0, res_env.stdout + res_env.stderr
    assert (env_cfg / "defect").is_dir()
    assert not (home_cfg / "defect").exists()

    # HOME/.work-bundle is used when neither --config-root nor WB_CONFIG_ROOT is set.
    res_home = _run_wb(home, "defect-ensure-store")
    assert res_home.returncode == 0, res_home.stdout + res_home.stderr
    assert (home_cfg / "defect").is_dir()


@pytest.mark.parametrize(
    "argv_kind,expected_phrase",
    [
        ("pre-post-conflict", "conflicting"),
        ("pre-pre-conflict", "conflicting"),
        ("post-post-conflict", "conflicting"),
        ("five-module-conflict", "conflicting"),
        ("empty-pre", "non-empty"),
        ("whitespace-post", "non-empty"),
        ("missing-pre", "expected one argument"),
        ("missing-post", "expected one argument"),
        ("missing-before-double-dash", "expected one argument"),
        ("missing-before-flag", "expected one argument"),
    ],
)
def test_config_root_invalid_and_conflicting_refused(tmp_path: Path, argv_kind: str, expected_phrase: str) -> None:
    home = tmp_path / "home"
    cfg_a = tmp_path / "cfg-a"
    cfg_b = tmp_path / "cfg-b"
    cases = {
        "pre-post-conflict": ["--config-root", str(cfg_a), "defect-ensure-store", "--config-root", str(cfg_b)],
        "pre-pre-conflict": ["--config-root", str(cfg_a), "--config-root", str(cfg_b), "defect-ensure-store"],
        "post-post-conflict": ["defect-ensure-store", "--config-root", str(cfg_a), f"--config-root={cfg_b}"],
        "five-module-conflict": ["--config-root", str(cfg_a), "create-rules", "--scope", "global", "--config-root", str(cfg_b)],
        "empty-pre": ["--config-root=", "defect-ensure-store"],
        "whitespace-post": ["defect-ensure-store", "--config-root", "   "],
        "missing-pre": ["--config-root"],
        "missing-post": ["defect-ensure-store", "--config-root"],
        "missing-before-double-dash": ["defect-ensure-store", "--config-root", "--"],
        "missing-before-flag": ["detach-workspace", "--config-root", "--apply"],
    }
    res = _run_wb(home, *cases[argv_kind])
    assert res.returncode == 2, res.stdout + res.stderr
    assert "Traceback" not in res.stderr
    assert "--config-root" in res.stderr
    assert expected_phrase in res.stderr, res.stderr
    assert "unrecognized arguments" not in res.stderr, res.stderr
    assert not (cfg_a / "defect").exists()
    assert not (cfg_b / "defect").exists()
    assert not (home / ".work-bundle" / "defect").exists()


def test_config_root_identical_repeats_allowed_and_double_dash_stops_scan(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg_a = tmp_path / "cfg-a"
    cfg_a_alt = cfg_a / "nested" / ".."
    cfg_b = tmp_path / "cfg-b"

    same = _run_wb(
        home,
        "--config-root",
        str(cfg_a),
        "defect-ensure-store",
        f"--config-root={cfg_a_alt}",
    )
    assert same.returncode == 0, same.stdout + same.stderr
    assert (cfg_a / "defect").is_dir()

    # Tokens after -- must not be scanned as wb.py --config-root (no conflict with cfg_a).
    after_dd = _run_wb(
        home,
        "--config-root",
        str(cfg_a),
        "guide",
        "--",
        "--config-root",
        str(cfg_b),
    )
    assert after_dd.returncode == 2
    assert "conflicting" not in after_dd.stderr
    assert "unknown category or command" in after_dd.stderr

    # A top-level '--' before the subcommand also stops dispatcher --config-root scanning.
    before_cmd_dd = _run_wb(
        home,
        "--config-root",
        str(cfg_a),
        "--",
        "guide",
        "--config-root",
        str(cfg_b),
    )
    assert before_cmd_dd.returncode == 0, before_cmd_dd.stdout + before_cmd_dd.stderr


def test_config_root_scoped_env_restored_in_process_and_safe_failure_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dispatcher, core, infrastructure, restore = _load_work_bundle_modules(monkeypatch)
    try:
        assert EXPECTED_UNSUPPORTED_ENV_CODE in core._SAFE_FAILURE_CODES

        cli_cfg = (tmp_path / "cli-cfg").resolve()
        orig_cfg = str((tmp_path / "orig-cfg").resolve())
        observed: list[tuple[str | None, Path, list[str]]] = []

        def _stub_route(args: list[str]) -> int:
            observed.append((os.environ.get("WB_CONFIG_ROOT"), infrastructure.resolve_config_root(), list(args)))
            return 0

        def _failing_route(args: list[str]) -> int:
            raise infrastructure.InfrastructureError("WB_INFRASTRUCTURE_READ_FAILED", "boom", details={"k": "v"})

        routes = dispatcher.command_routes()
        routes["stub-ok"] = _stub_route
        routes["stub-fail"] = _failing_route
        monkeypatch.setattr(dispatcher, "command_routes", lambda: routes)
        monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "0")
        monkeypatch.delenv("WORK_BUNDLE_CONFIG_ROOT", raising=False)

        # Existing WB_CONFIG_ROOT is overridden during dispatch and restored after.
        monkeypatch.setenv("WB_CONFIG_ROOT", orig_cfg)
        rc = dispatcher.main(["stub-ok", "--config-root", str(cli_cfg), "--", "--config-root", "/ignored"])
        assert rc == 0
        assert observed[-1] == (str(cli_cfg), cli_cfg, ["--", "--config-root", "/ignored"])
        assert os.environ.get("WB_CONFIG_ROOT") == orig_cfg

        # Absent WB_CONFIG_ROOT stays absent after an InfrastructureError and emits structured JSON.
        monkeypatch.delenv("WB_CONFIG_ROOT", raising=False)
        rc_fail = dispatcher.main(["--config-root", str(cli_cfg), "stub-fail"])
        assert rc_fail == 1
        assert "WB_CONFIG_ROOT" not in os.environ
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "blocked"
        assert payload["failure_code"] == "WB_INFRASTRUCTURE_READ_FAILED"
        assert payload["details"] == {"k": "v"}
    finally:
        restore()


@pytest.mark.parametrize("position", ["pre", "post"])
def test_config_root_compatible_with_all_five_existing_modules(tmp_path: Path, position: str) -> None:
    home = tmp_path / "home"
    env_cfg = _init_config_root(tmp_path, name=f"env-{position}")
    cli_cfg = _init_config_root(tmp_path, name=f"cli-{position}")
    env_bootstrap_before = (env_cfg / "bootstrap.yaml").read_text(encoding="utf-8")

    # Seed a legacy global rule in cli_cfg to prove rules.py:117 retains parsed.config_root.
    (cli_cfg / "rules").mkdir(parents=True, exist_ok=True)
    (cli_cfg / "rules" / "legacy-check.md").write_text(_legacy_rule_markdown("legacy-check"), encoding="utf-8")

    def _argv(cmd: str, *rest: str) -> list[str]:
        if position == "pre":
            return ["--config-root", str(cli_cfg), cmd, *rest]
        return [cmd, *rest, "--config-root", str(cli_cfg)]

    env = {"WB_CONFIG_ROOT": str(env_cfg)}

    # 1. rules.py
    rules_res = _run_wb(home, *_argv("create-rules", "--scope", "global"), env_overrides=env)
    assert rules_res.returncode == 1, rules_res.stdout + rules_res.stderr
    rules_data = _load_json_no_traceback(rules_res)
    assert rules_data["failure_code"] == "WB_RULES_LEGACY_MIGRATION_REQUIRED"
    assert rules_data["migration_command"] == f"wb.py migrate-rules --scope global --config-root {cli_cfg.resolve()} --apply"

    # 2. perspectives.py
    persp_res = _run_wb(home, *_argv("perspective-list", "--source", "override"), env_overrides=env)
    assert persp_res.returncode == 0, persp_res.stdout + persp_res.stderr
    persp_data = _load_json_no_traceback(persp_res)
    assert "catalogs" in persp_data

    # 3. bootstrap_config.py
    boot_res = _run_wb(home, *_argv("migrate-work-bundle-config", "--dry-run"), env_overrides=env)
    assert boot_res.returncode == 0, boot_res.stdout + boot_res.stderr
    boot_data = _load_json_no_traceback(boot_res)
    assert boot_data["work_bundle_config_root"] == str(cli_cfg.resolve())

    # 4. sprint_policy.py
    sprint_res = _run_wb(home, *_argv("set-sprint-enabled", "--scope", "global", "--enabled", "false"), env_overrides=env)
    assert sprint_res.returncode == 0, sprint_res.stdout + sprint_res.stderr
    assert yaml.safe_load((cli_cfg / "bootstrap.yaml").read_text(encoding="utf-8"))["sprint"]["enabled"] is False

    # 5. knowledge_policy.py
    know_res = _run_wb(home, *_argv("set-knowledge-language", "--scope", "global", "--language", "en"), env_overrides=env)
    assert know_res.returncode == 0, know_res.stdout + know_res.stderr
    assert yaml.safe_load((cli_cfg / "bootstrap.yaml").read_text(encoding="utf-8"))["knowledge"]["language"] == "en"

    # env_cfg was never mutated by any of the 5 commands.
    assert (env_cfg / "bootstrap.yaml").read_text(encoding="utf-8") == env_bootstrap_before


def test_work_bundle_config_root_guard_and_whitespace(tmp_path: Path) -> None:
    home = tmp_path / "home"
    bad_cfg = tmp_path / "bad-cfg"
    good_cfg = tmp_path / "good-cfg"
    good_cli = tmp_path / "good-cli"

    # Non-empty WORK_BUNDLE_CONFIG_ROOT without WB_CONFIG_ROOT or --config-root fails closed.
    blocked = _run_wb(home, "defect-ensure-store", env_overrides={"WORK_BUNDLE_CONFIG_ROOT": str(bad_cfg)})
    assert blocked.returncode == 1
    payload = _load_json_no_traceback(blocked)
    assert payload["failure_code"] == EXPECTED_UNSUPPORTED_ENV_CODE
    assert "WB_CONFIG_ROOT" in payload["message"]
    assert "--config-root" in payload["message"]
    assert not (bad_cfg / "defect").exists()
    assert not (home / ".work-bundle" / "defect").exists()

    # Whitespace-only WB_CONFIG_ROOT does not suppress the guard.
    blocked_ws = _run_wb(
        home,
        "defect-ensure-store",
        env_overrides={"WORK_BUNDLE_CONFIG_ROOT": str(bad_cfg), "WB_CONFIG_ROOT": "   \t "},
    )
    assert blocked_ws.returncode == 1
    assert _load_json_no_traceback(blocked_ws)["failure_code"] == EXPECTED_UNSUPPORTED_ENV_CODE

    # Empty or whitespace-only WORK_BUNDLE_CONFIG_ROOT is ignored (falls back to HOME).
    for blank in ("", "   \t\n "):
        ok_blank = _run_wb(home, "defect-ensure-store", env_overrides={"WORK_BUNDLE_CONFIG_ROOT": blank})
        assert ok_blank.returncode == 0, ok_blank.stdout + ok_blank.stderr
    assert (home / ".work-bundle" / "defect").is_dir()

    # Valid WB_CONFIG_ROOT succeeds and ignores WORK_BUNDLE_CONFIG_ROOT.
    ok_env = _run_wb(
        home,
        "defect-ensure-store",
        env_overrides={"WORK_BUNDLE_CONFIG_ROOT": str(bad_cfg), "WB_CONFIG_ROOT": str(good_cfg)},
    )
    assert ok_env.returncode == 0, ok_env.stdout + ok_env.stderr
    assert (good_cfg / "defect").is_dir()
    assert not (bad_cfg / "defect").exists()

    # Explicit --config-root succeeds (pre and post) and ignores WORK_BUNDLE_CONFIG_ROOT.
    for argv in (
        ["--config-root", str(good_cli), "defect-ensure-store"],
        ["defect-ensure-store", "--config-root", str(good_cli)],
    ):
        ok_cli = _run_wb(home, *argv, env_overrides={"WORK_BUNDLE_CONFIG_ROOT": str(bad_cfg)})
        assert ok_cli.returncode == 0, ok_cli.stdout + ok_cli.stderr
    assert (good_cli / "defect").is_dir()
    assert not (bad_cfg / "defect").exists()


def test_detach_requires_workspace_root_or_workspace_id(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg = _init_config_root(tmp_path)

    missing = _run_wb(home, "--config-root", str(cfg), "detach-workspace", "--apply")
    assert missing.returncode == 2
    assert "workspace_root" in missing.stderr and "--workspace-id" in missing.stderr

    blank_id = _run_wb(home, "--config-root", str(cfg), "detach-workspace", "--workspace-id", "   ", "--apply")
    assert blank_id.returncode == 2


def test_detach_orphan_by_id_unique_root_and_matching_pair(tmp_path: Path) -> None:
    home = tmp_path / "home"
    deleted_ws = tmp_path / "deleted-demo-ws"
    empty_dir_ws = tmp_path / "empty-dir-ws"
    empty_dir_ws.mkdir()
    pair_ws = tmp_path / "deleted-pair-ws"
    keep_ws = tmp_path / "keep-ws"

    cfg = _init_config_root(
        tmp_path,
        bindings={
            "wb-orphan-id": _binding_entry("demo-ws", deleted_ws),
            "wb-orphan-root": _binding_entry("empty-ws", empty_dir_ws),
            "wb-orphan-pair": _binding_entry("pair-ws", pair_ws),
            "wb-keep": _binding_entry("keep-ws", keep_ws),
        },
    )

    # 1. Orphan detach by --workspace-id alone (deleted workspace_root).
    res_id = _run_wb(home, "detach-workspace", "--config-root", str(cfg), "--workspace-id", "wb-orphan-id", "--apply")
    assert res_id.returncode == 0, res_id.stdout + res_id.stderr
    data_id = _load_json_no_traceback(res_id)
    assert data_id["workspace_id"] == "wb-orphan-id"
    assert data_id["binding_removed"] is True

    # 2. Orphan detach by unique workspace_root match (dir exists, project.yaml absent).
    res_root = _run_wb(home, "--config-root", str(cfg), "detach-workspace", str(empty_dir_ws), "--apply")
    assert res_root.returncode == 0, res_root.stdout + res_root.stderr
    data_root = _load_json_no_traceback(res_root)
    assert data_root["workspace_id"] == "wb-orphan-root"
    assert data_root["binding_removed"] is True

    # 3. Orphan detach with both matching workspace_root and --workspace-id.
    res_pair = _run_wb(home, "--config-root", str(cfg), "detach-workspace", str(pair_ws), "--workspace-id", "wb-orphan-pair", "--apply")
    assert res_pair.returncode == 0, res_pair.stdout + res_pair.stderr
    assert _load_json_no_traceback(res_pair)["binding_removed"] is True

    remaining = _read_registry(cfg)["device_bindings"]
    assert list(remaining.keys()) == ["wb-keep"]
    assert remaining["wb-keep"] == _binding_entry("keep-ws", keep_ws)


def test_detach_orphan_missing_and_ambiguous_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    dup_ws = tmp_path / "dup-ws"
    unknown_ws = tmp_path / "unknown-ws"
    cfg = _init_config_root(
        tmp_path,
        bindings={
            "wb-dup-1": _binding_entry("dup-one", dup_ws),
            "wb-dup-2": _binding_entry("dup-two", dup_ws),
        },
    )
    before = _read_registry(cfg)

    for argv, expected_code in (
        (["detach-workspace", "--workspace-id", "wb-missing", "--apply"], "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING"),
        (["detach-workspace", str(unknown_ws), "--apply"], "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING"),
        (["detach-workspace", str(unknown_ws), "--workspace-id", "wb-missing", "--apply"], "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING"),
        (["detach-workspace", str(dup_ws), "--apply"], "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY"),
    ):
        res = _run_wb(home, "--config-root", str(cfg), *argv)
        assert res.returncode == 1, res.stdout + res.stderr
        assert _load_json_no_traceback(res)["failure_code"] == expected_code
        assert _read_registry(cfg) == before

    # Explicit --workspace-id disambiguates duplicate workspace_root cleanly.
    disambig = _run_wb(home, "--config-root", str(cfg), "detach-workspace", str(dup_ws), "--workspace-id", "wb-dup-1", "--apply")
    assert disambig.returncode == 0, disambig.stdout + disambig.stderr
    assert list(_read_registry(cfg)["device_bindings"].keys()) == ["wb-dup-2"]


def test_detach_contradictory_selectors_and_metadata_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_present = tmp_path / "ws-present"
    ws_reused = tmp_path / "ws-reused"
    ws_copy = tmp_path / "ws-copy"

    _write_project_metadata(ws_present, "workspace:\n  id: wb-present\n  slug: present\n")
    _write_project_metadata(ws_reused, "workspace:\n  id: wb-new-owner\n  slug: reused\n")
    _write_project_metadata(ws_copy, "workspace:\n  id: wb-present\n  slug: present\n")

    cfg = _init_config_root(
        tmp_path,
        bindings={
            "wb-a": _binding_entry("a", ws_a),
            "wb-b": _binding_entry("b", ws_b),
            "wb-present": _binding_entry("present", ws_present),
            "wb-reused": _binding_entry("reused", ws_reused),
        },
    )
    before = _read_registry(cfg)

    for argv in (
        # Both supplied, absent project.yaml, binding root disagrees with workspace_root.
        ["detach-workspace", str(ws_a), "--workspace-id", "wb-b", "--apply"],
        # Both supplied, present project.yaml ID disagrees with --workspace-id.
        ["detach-workspace", str(ws_present), "--workspace-id", "wb-b", "--apply"],
        # workspace_root omitted, recorded binding's workspace_root still has project.yaml with a different ID.
        ["detach-workspace", "--workspace-id", "wb-reused", "--apply"],
        # Present project.yaml copied to a different root whose binding points elsewhere.
        ["detach-workspace", str(ws_copy), "--apply"],
    ):
        res = _run_wb(home, "--config-root", str(cfg), *argv)
        assert res.returncode == 1, res.stdout + res.stderr
        assert _load_json_no_traceback(res)["failure_code"] == "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY"
        assert _read_registry(cfg) == before

    # workspace_root omitted, present project.yaml ID agrees with --workspace-id -> succeeds and keeps project.yaml.
    ok = _run_wb(home, "--config-root", str(cfg), "detach-workspace", "--workspace-id", "wb-present", "--apply")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert _load_json_no_traceback(ok)["binding_removed"] is True
    assert "wb-present" not in _read_registry(cfg)["device_bindings"]
    assert (ws_present / ".work-bundle" / "project.yaml").is_file()


def test_detach_corrupt_unreadable_and_symlink_project_yaml_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ws_yaml = tmp_path / "ws-yaml"
    ws_list = tmp_path / "ws-list"
    ws_empty = tmp_path / "ws-empty"
    ws_link = tmp_path / "ws-link"
    ws_unreadable = tmp_path / "ws-unreadable"

    _write_project_metadata(ws_yaml, "workspace: [unclosed\n")
    _write_project_metadata(ws_list, "- not-a-mapping\n")
    _write_project_metadata(ws_empty, "")
    link_path = ws_link / ".work-bundle" / "project.yaml"
    link_path.parent.mkdir(parents=True)
    link_path.symlink_to(tmp_path / "does-not-exist.yaml")
    unreadable_path = _write_project_metadata(ws_unreadable, "workspace:\n  id: wb-unreadable\n")

    cfg = _init_config_root(
        tmp_path,
        bindings={
            "wb-yaml": _binding_entry("yaml", ws_yaml),
            "wb-list": _binding_entry("list", ws_list),
            "wb-empty": _binding_entry("empty", ws_empty),
            "wb-link": _binding_entry("link", ws_link),
            "wb-unreadable": _binding_entry("unreadable", ws_unreadable),
        },
    )
    before = _read_registry(cfg)

    for argv, expected_code in (
        (["detach-workspace", str(ws_yaml), "--apply"], "WB_INFRASTRUCTURE_YAML_INVALID"),
        (["detach-workspace", "--workspace-id", "wb-yaml", "--apply"], "WB_INFRASTRUCTURE_YAML_INVALID"),
        (["detach-workspace", str(ws_yaml), "--workspace-id", "wb-yaml", "--apply"], "WB_INFRASTRUCTURE_YAML_INVALID"),
        (["detach-workspace", str(ws_list), "--apply"], "WB_INFRASTRUCTURE_MAPPING_REQUIRED"),
        (["detach-workspace", str(ws_empty), "--apply"], "WB_INFRASTRUCTURE_MAPPING_REQUIRED"),
        (["detach-workspace", str(ws_link), "--apply"], "WB_INFRASTRUCTURE_READ_FAILED"),
        (["detach-workspace", "--workspace-id", "wb-link", "--apply"], "WB_INFRASTRUCTURE_READ_FAILED"),
    ):
        res = _run_wb(home, "--config-root", str(cfg), *argv)
        assert res.returncode == 1, res.stdout + res.stderr
        assert _load_json_no_traceback(res)["failure_code"] == expected_code
        assert _read_registry(cfg) == before

    if os.name != "nt" and os.geteuid() != 0:
        unreadable_path.chmod(0o000)
        try:
            for argv in (
                ["detach-workspace", str(ws_unreadable), "--apply"],
                ["detach-workspace", "--workspace-id", "wb-unreadable", "--apply"],
            ):
                res = _run_wb(home, "--config-root", str(cfg), *argv)
                assert res.returncode == 1, res.stdout + res.stderr
                assert _load_json_no_traceback(res)["failure_code"] == "WB_INFRASTRUCTURE_READ_FAILED"
                assert _read_registry(cfg) == before
        finally:
            unreadable_path.chmod(0o644)


def test_guide_help_and_runtime_rule_parity(tmp_path: Path) -> None:
    home = tmp_path / "home"

    guide_detach = _run_wb(home, "guide", "detach-workspace", "--format", "json")
    assert guide_detach.returncode == 0, guide_detach.stdout + guide_detach.stderr
    ast = _load_json_no_traceback(guide_detach)
    assert "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY" in ast["error_codes"]
    args_by_name = {item["name"]: item for item in ast["cli_args"]}
    assert args_by_name["workspace_root"]["required"] is False
    assert args_by_name["workspace_id"]["required"] is False
    assert "--workspace-id" in args_by_name["workspace_id"]["flags"]

    help_res = _run_wb(home, "--help")
    assert help_res.returncode == 0, help_res.stderr
    for token in ("--config-root", "WB_CONFIG_ROOT", "WORK_BUNDLE_CONFIG_ROOT"):
        assert token in help_res.stdout

    guide_l0 = _run_wb(home, "guide")
    assert guide_l0.returncode == 0, guide_l0.stderr
    for token in ("--config-root", "WB_CONFIG_ROOT", "WORK_BUNDLE_CONFIG_ROOT"):
        assert token in guide_l0.stdout

    rule_text = (REPO_ROOT / "rules" / "work-bundle" / "wb-script-runtime.md").read_text(encoding="utf-8")
    _, frontmatter, body = rule_text.split("---", 2)
    assert "id: wb-script-runtime" in frontmatter
    assert "WB_CONFIG_ROOT" in body and "--config-root" in body and "WORK_BUNDLE_CONFIG_ROOT" in body

    val_rules = _run_wb(home, "validate-rules", str(REPO_ROOT / "rules"))
    assert val_rules.returncode == 0, val_rules.stdout + val_rules.stderr
    assert _load_json_no_traceback(val_rules)["status"] == "passed"
