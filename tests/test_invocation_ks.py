from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
NATIVE = f"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location('ks_test_wrapper', {str(ROOT / 'scripts/ks.py')!r})
wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrapper)
dispatcher = wrapper._load_dispatcher()
import core
wrapper._load_dispatcher = lambda: dispatcher
wrapper._ensure_managed_runtime = lambda: (True, None)
"""


def run_ks(tmp_path, argv, *, program="", enabled=True, cwd=None):
    config = tmp_path / "home/.work-bundle"
    config.mkdir(parents=True, exist_ok=True)
    (config / "bootstrap.yaml").write_text(yaml.safe_dump({
        "bootstrap_version": "v1", "authority": "canonical", "work_bundle_root": str(ROOT),
        "project_registry": "$work_bundle_config_root/registry/projects.yaml",
        "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
    }))
    environment = {**os.environ, "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home"),
                   "WB_CONFIG_ROOT": str(config), "WORK_BUNDLE_INVOCATION_LOG": "1" if enabled else "0"}
    result = subprocess.run([sys.executable, "-c", NATIVE + program + "\nraise SystemExit(wrapper.main())\n", *argv],
                            cwd=cwd or tmp_path, env=environment, text=True, capture_output=True)
    database = config / "usage/invocations.sqlite3"
    rows = []
    if database.exists():
        with sqlite3.connect(database) as connection:
            connection.row_factory = sqlite3.Row
            rows = [dict(row) for row in connection.execute("SELECT * FROM invocation ORDER BY id")]
    return result, rows


def assert_private(tmp_path, canary):
    for file in (tmp_path / "home/.work-bundle/usage").iterdir():
        assert canary.encode() not in file.read_bytes()


@pytest.mark.parametrize("argv,command,code", [
    ([], "__no_command__", 2), (["--help"], "__no_command__", 0),
    (["bogus-canary"], "__unknown__", 2), (["--unknown-canary"], "__unknown__", 2),
    (["--cwd", "/unaccepted-leading-selector"], "__unknown__", 2),
    (["query"], "query", 2), (["query", "--project"], "query", 2),
    (["resolve", "--unknown-canary"], "resolve", 2), (["query", "--help"], "query", 0),
])
def test_native_selection_and_original_output(tmp_path, argv, command, code):
    enabled, rows = run_ks(tmp_path, argv)
    disabled, _ = run_ks(tmp_path, argv, enabled=False)
    assert enabled.returncode == disabled.returncode == code
    assert (enabled.stdout, enabled.stderr) == (disabled.stdout, disabled.stderr)
    assert len(rows) == 1 and rows[0]["command"] == command
    if code == 0:
        assert rows[0]["failure_diagnostic_json"] is None
    else:
        diag = json.loads(rows[0]["failure_diagnostic_json"])
        assert diag["version"] == 1
        assert diag["code"] in {"CLI_COMMAND_REQUIRED", "CLI_UNKNOWN_COMMAND", "CLI_ARGUMENT_ERROR"}
        assert isinstance(diag["message"], str) and "ks.py guide" in diag["message"]
        assert "canary" not in rows[0]["failure_diagnostic_json"]
    assert_private(tmp_path, "canary")


def test_native_parameters_preserve_effective_values_and_redact_content(tmp_path):
    program = "dispatcher.cmd_query = lambda args: print('called once')\n"
    argv = ["query", "--project", "demo", "--query", "secret-canary", "--mode", "mode-canary",
            "--target", "execution", "--include-background", "--cwd", "path-canary"]
    result, rows = run_ks(tmp_path, argv, program=program)
    assert result.returncode == 0 and result.stdout == "called once\n", result.stderr
    parameters = json.loads(rows[0]["parameters_json"])
    assert parameters["values"] == {
        "project": "demo", "target": "execution", "query": "<redacted>", "mode": "<redacted>",
        "limit": 20, "include_background": True, "project_root": None, "knowledge_root": None,
        "cwd": "<redacted>", "workspace_root": None,
    }
    assert set(parameters["redacted"]) == {"query", "mode", "cwd"}
    assert rows[0]["workspace_root"] is None
    assert_private(tmp_path, "canary")


def test_new_native_route_and_alias_need_no_observer_vocabulary(tmp_path):
    program = """
parser = dispatcher.build_parser()
sub = next(action for action in parser._actions if hasattr(action, 'add_parser'))
route = sub.add_parser('new-route', aliases=['new-alias'])
route.add_argument('--count', type=int, default=3)
route.add_argument('--note')
route.set_defaults(func=lambda args: print(args.command))
dispatcher.build_parser = lambda: parser
"""
    result, rows = run_ks(tmp_path, ["new-alias", "--note", "alias-canary"], program=program)
    assert result.returncode == 0 and result.stdout == "new-alias\n"
    assert rows[0]["command"] == "new-alias"
    assert json.loads(rows[0]["parameters_json"])["values"] == {"count": 3, "note": "<redacted>"}
    assert_private(tmp_path, "alias-canary")


def workspace_fixture(tmp_path):
    workspace = tmp_path / "workspace"
    member = workspace / "member"
    deep = member / "nested"
    deep.mkdir(parents=True)
    metadata = workspace / ".work-bundle/project.yaml"
    metadata.parent.mkdir()
    metadata.write_text(yaml.safe_dump({
        "metadata_version": 4, "authority": "canonical",
        "workspace": {"id": "wb-ks-fixture", "slug": "demo", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [{"id": "member", "role": "source", "locator": {"type": "manual", "value": "fixture"},
                                 "default_branch": "main", "workspace_binding": {"type": "member", "name": "member"},
                                 "materialization": {"required": True}, "operation_policy": "inherit"}],
    }))
    registry = tmp_path / "home/.work-bundle/registry/projects.yaml"
    registry.parent.mkdir(parents=True)
    registry.write_text(yaml.safe_dump({
        "registry_schema_version": 1, "projects": [{"slug": "demo", "aliases": []}],
        "device_bindings": {"wb-ks-fixture": {
            "slug": "demo", "workspace_root": str(workspace), "control_plane_path": str(metadata.parent),
            "control_plane_remote": "", "observed_control_plane_head": "",
            "repositories": {"member": {"project_root": str(member), "checkout_kind": "manual", "observed_branch": "",
                                         "observed_head": "", "observed_at": "2026-10-09T00:00:00Z", "git_common_dir": ""}},
        }},
    }))
    return workspace, member, deep


@pytest.mark.parametrize("selector", ["cwd", "project-root", "process-cwd"])
def test_native_context_owner_resolves_workspace_once(tmp_path, selector):
    workspace, member, deep = workspace_fixture(tmp_path)
    program = """
original = core._infrastructure.resolve_workspace_context
calls = []
def resolve(**selectors):
    calls.append(selectors)
    return original(**selectors)
core._infrastructure.resolve_workspace_context = resolve
def handler(args):
    print(core.project_dir(args.project, args))
    assert len(calls) == 1
dispatcher.cmd_query = handler
"""
    argv = ["query", "--project", "demo", "--query", "context-canary"]
    if selector != "process-cwd":
        argv += [f"--{selector}", str(deep if selector == "cwd" else member)]
    result, rows = run_ks(tmp_path, argv, program=program, cwd=deep if selector == "process-cwd" else tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(workspace / ".work-bundle/knowledge")
    assert rows[0]["workspace_root"] == str(workspace)
    assert rows[0]["command"] == "query"
    assert_private(tmp_path, "context-canary")


def test_native_resolve_uses_existing_anchor_context(tmp_path):
    workspace, _, deep = workspace_fixture(tmp_path)
    program = """
original = core._infrastructure.resolve_anchor_context
calls = []
def resolve(**selectors):
    calls.append(selectors)
    assert len(calls) == 1
    return original(**selectors)
core._infrastructure.resolve_anchor_context = resolve
"""
    result, rows = run_ks(tmp_path, ["resolve", "--cwd", str(deep)], program=program)
    assert result.returncode == 0 and result.stdout.strip() == workspace.name, result.stderr
    assert rows[0]["workspace_root"] == str(workspace)


@pytest.mark.parametrize("inside_workspace", [True, False])
def test_global_list_projects_reports_available_cwd_workspace(tmp_path, inside_workspace):
    workspace, _, deep = workspace_fixture(tmp_path)
    cwd = deep if inside_workspace else tmp_path
    enabled, rows = run_ks(tmp_path, ["list-projects"], cwd=cwd)
    disabled, _ = run_ks(tmp_path, ["list-projects"], cwd=cwd, enabled=False)
    assert enabled.returncode == disabled.returncode == 0, enabled.stderr
    assert (enabled.stdout, enabled.stderr) == (disabled.stdout, disabled.stderr)
    assert json.loads(enabled.stdout)["slug"] == "demo"
    assert len(rows) == 1 and rows[0]["command"] == "list-projects"
    assert rows[0]["workspace_root"] == (str(workspace) if inside_workspace else None)


def test_disabled_global_command_skips_observation_locator(tmp_path):
    _, _, deep = workspace_fixture(tmp_path)
    program = """
calls = []
original_locator = core._infrastructure.find_workspace_root
def locate(start):
    calls.append(start)
    return original_locator(start)
core._infrastructure.find_workspace_root = locate
original_main = wrapper.main
def checked_main():
    result = original_main()
    assert not calls
    return result
wrapper.main = checked_main
"""
    result, rows = run_ks(tmp_path, ["list-projects"], cwd=deep, program=program, enabled=False)
    assert result.returncode == 0 and json.loads(result.stdout)["slug"] == "demo", result.stderr
    assert rows == [] and not (tmp_path / "home/.work-bundle/usage").exists()


def test_standalone_knowledge_root_does_not_infer_cwd_workspace(tmp_path):
    _, _, deep = workspace_fixture(tmp_path)
    standalone = tmp_path / "standalone-canary"
    program = """
core._infrastructure.resolve_workspace_context = lambda **_: (_ for _ in ()).throw(AssertionError('extra resolution'))
dispatcher.cmd_query = lambda args: print(core.project_dir(args.project, args))
"""
    argv = ["query", "--project", "demo", "--query", "private-canary", "--knowledge-root", str(standalone)]
    result, rows = run_ks(tmp_path, argv, program=program, cwd=deep)
    assert result.returncode == 0 and result.stdout.strip() == str(standalone), result.stderr
    assert rows[0]["workspace_root"] is None
    assert_private(tmp_path, "canary")


@pytest.mark.parametrize("command", ["resolve", "query"])
def test_failed_native_context_records_only_existing_safe_code(tmp_path, command):
    _, _, deep = workspace_fixture(tmp_path)
    missing = tmp_path / "missing-canary"
    argv = [command, "--project-root", str(missing)]
    program = ""
    if command == "query":
        argv += ["--project", "demo", "--query", "query-canary"]
        program = "dispatcher.cmd_query = lambda args: core.project_dir(args.project, args)\n"
    result, rows = run_ks(tmp_path, argv, program=program, cwd=deep)
    disabled, _ = run_ks(tmp_path, argv, program=program, cwd=deep, enabled=False)
    assert result.returncode == disabled.returncode == 1
    assert (result.stdout, result.stderr) == (disabled.stdout, disabled.stderr)
    assert rows[0]["workspace_root"] is None
    assert json.loads(rows[0]["failure_diagnostic_json"]) == {
        "version": 1, "code": "WB_INFRASTRUCTURE_WORKSPACE_NOT_FOUND", "message": None,
    }
    assert_private(tmp_path, "canary")


def test_unclassified_failure_text_is_not_retained(tmp_path):
    program = "dispatcher.cmd_query = lambda args: core.project_dir(args.project, args)\n"
    result, rows = run_ks(tmp_path, ["query", "--project", "INVALID", "--query", "query-canary"], program=program)
    assert result.returncode == 1 and "Invalid project slug: INVALID" in result.stderr
    assert rows[0]["failure_diagnostic_json"] is None
    # project is explicitly approved as an operational ID; arbitrary error text is not.
    assert b"Invalid project slug" not in (tmp_path / "home/.work-bundle/usage/invocations.sqlite3").read_bytes()
    assert_private(tmp_path, "query-canary")


def test_disabled_and_broken_store_preserve_single_native_dispatch(tmp_path):
    program = "dispatcher.cmd_query = lambda args: print('single dispatch')\n"
    argv = ["query", "--project", "demo", "--query", "secret-canary"]
    disabled, rows = run_ks(tmp_path, argv, program=program, enabled=False)
    assert disabled.returncode == 0 and disabled.stdout == "single dispatch\n" and rows == []
    usage = tmp_path / "home/.work-bundle/usage"
    assert not usage.exists()
    usage.write_text("blocked store")
    enabled, rows = run_ks(tmp_path, argv, program=program)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert rows == []


@pytest.mark.parametrize("selector", ["workspace-root", "project-root", "cwd", "process-cwd"])
def test_optional_project_infers_workspace_slug_once(tmp_path, selector):
    workspace, member, deep = workspace_fixture(tmp_path)
    program = """
original = core._infrastructure.resolve_workspace_context
calls = []
def resolve(**selectors):
    calls.append(selectors)
    return original(**selectors)
core._infrastructure.resolve_workspace_context = resolve
def handler(args):
    slug, root = core.resolve_project_and_dir(args)
    print(f'{slug}|{root}')
    assert len(calls) == 1
dispatcher.cmd_query = handler
"""
    argv = ["query", "--query", "inferred-canary"]
    if selector == "workspace-root":
        argv += ["--workspace-root", str(workspace)]
    elif selector == "project-root":
        argv += ["--project-root", str(member)]
    elif selector == "cwd":
        argv += ["--cwd", str(deep)]
    result, rows = run_ks(tmp_path, argv, program=program, cwd=deep if selector == "process-cwd" else tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"demo|{workspace / '.work-bundle/knowledge'}"
    assert rows[0]["workspace_root"] == str(workspace)
    assert_private(tmp_path, "inferred-canary")


def test_ks_mutation_and_perspective_failures_record_safe_closed_codes(tmp_path):
    workspace, _, _ = workspace_fixture(tmp_path)
    knowledge = workspace / ".work-bundle/knowledge"
    knowledge.mkdir(parents=True)
    bad_req = tmp_path / "bad-request.yaml"
    bad_req.write_text(yaml.safe_dump({"effect": "bogus-secret-canary", "kind": "note"}))
    result, rows = run_ks(
        tmp_path,
        ["write-note", "--workspace-root", str(workspace), "--request-file", str(bad_req)],
    )
    assert result.returncode == 2
    assert json.loads(rows[0]["failure_diagnostic_json"]) == {
        "version": 1, "code": "KS_INVALID_REQUEST", "message": None,
    }
    assert_private(tmp_path, "bogus-secret-canary")

    # PerspectiveCatalogError raised by dispatcher also records its closed WB_PERSPECTIVE_* code safely
    persp_program = """
def fail_perspective(_args):
    raise dispatcher.PerspectiveCatalogError('WB_PERSPECTIVE_INVALID_LEAF', 'bad-secret-canary-leaf')
dispatcher.cmd_write_note = fail_perspective
"""
    result2, rows2 = run_ks(
        tmp_path,
        ["write-note", "--workspace-root", str(workspace), "--request-file", str(bad_req)],
        program=persp_program,
    )
    assert result2.returncode == 2
    assert json.loads(rows2[-1]["failure_diagnostic_json"]) == {
        "version": 1, "code": "WB_PERSPECTIVE_INVALID_LEAF", "message": None,
    }
    assert_private(tmp_path, "bad-secret-canary-leaf")
