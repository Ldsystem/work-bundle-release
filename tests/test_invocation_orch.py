from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import invocation_observation as observation


ROOT = Path(__file__).resolve().parents[1]


def load_wrapper():
    spec = importlib.util.spec_from_file_location("invocation_orch_wrapper", ROOT / "scripts/orch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("selector", [["--workspace-root", "/synthetic/workspace"], ["--workspace-root=/synthetic/workspace"]])
def test_native_leading_workspace_selector_keeps_selected_command(tmp_path, monkeypatch, selector):
    wrapper = load_wrapper()
    dispatcher = wrapper._load_dispatcher()
    called = []
    monkeypatch.setattr(dispatcher, "cmd_state", lambda args: called.append(args.workspace_root))
    monkeypatch.setattr(wrapper, "_load_dispatcher", lambda: dispatcher)
    monkeypatch.setattr(wrapper, "_ensure_managed_runtime", lambda: (True, None))
    monkeypatch.setattr(sys, "argv", ["orch.py", *selector, "state"])
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "1")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path))
    assert wrapper.main() == 0
    assert called == ["/synthetic/workspace"]
    with sqlite3.connect(tmp_path / "usage/invocations.sqlite3") as connection:
        assert connection.execute("SELECT command FROM invocation").fetchall() == [("state",)]


@pytest.fixture
def native(tmp_path, monkeypatch):
    wrapper = load_wrapper()
    dispatcher = wrapper._load_dispatcher()
    monkeypatch.setattr(wrapper, "_load_dispatcher", lambda: dispatcher)
    monkeypatch.setattr(wrapper, "_ensure_managed_runtime", lambda: (True, None))
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "1")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path))
    return wrapper, dispatcher, tmp_path


def recorded(root):
    with sqlite3.connect(root / "usage/invocations.sqlite3") as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT * FROM invocation ORDER BY id")]


@pytest.mark.parametrize("argv,command,code", [
    ([], "__no_command__", 2), (["--help"], "__no_command__", 0),
    (["bogus-canary"], "__unknown__", 2), (["--workspace-root"], "__unknown__", 2),
    (["related"], "related", 2), (["related", "--id"], "related", 2),
    (["related", "--id", "safe-id", "--unknown-canary"], "related", 2),
    (["--workspace-root", "/target"], "__no_command__", 2),
])
def test_native_selection_errors_and_output_are_unchanged(native, monkeypatch, capsys, argv, command, code):
    wrapper, _, root = native
    monkeypatch.setattr(sys, "argv", ["orch.py", *argv])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    enabled_output = capsys.readouterr()
    assert caught.value.code == code
    row = recorded(root)[0]
    assert row["command"] == command
    if code == 0:
        assert row["failure_diagnostic_json"] is None
    else:
        diag = json.loads(row["failure_diagnostic_json"])
        assert diag["version"] == 1
        assert diag["code"] in {"CLI_COMMAND_REQUIRED", "CLI_UNKNOWN_COMMAND", "CLI_ARGUMENT_ERROR"}
        assert isinstance(diag["message"], str) and "orch.py guide" in diag["message"]
        assert "canary" not in row["failure_diagnostic_json"]
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "0")
    with pytest.raises(SystemExit) as disabled:
        wrapper.main()
    assert disabled.value.code == code and capsys.readouterr() == enabled_output
    for path in (root / "usage").iterdir():
        assert b"canary" not in path.read_bytes()


def test_native_new_route_alias_and_effective_parameters_need_no_observer_catalog(native, monkeypatch):
    wrapper, dispatcher, root = native
    parser = dispatcher.build_parser()
    subparsers = next(action for action in parser._actions if hasattr(action, "add_parser"))
    new = subparsers.add_parser("new-route", aliases=["new-alias"])
    new.add_argument("--id", observation_safe=True)
    new.add_argument("--note")
    new.add_argument("--mode", choices=["fast", "slow"], default="fast")
    calls = []
    new.set_defaults(func=lambda args: calls.append(args))
    monkeypatch.setattr(dispatcher, "build_parser", lambda: parser)
    monkeypatch.setattr(sys, "argv", ["orch.py", "new-alias", "--id", "item-42", "--note", "hidden-canary"])
    assert wrapper.main() == 0
    assert len(calls) == 1 and calls[0].command == "new-alias"
    row = recorded(root)[0]
    assert row["command"] == "new-alias"
    parameters = json.loads(row["parameters_json"])
    assert parameters["values"]["id"] == "item-42"
    assert parameters["values"]["mode"] == "fast"
    assert parameters["values"]["note"] == "<redacted>"
    assert "func" not in parameters["values"]


@pytest.mark.parametrize("selectors", [
    ["--project-root", "/selected/member"], ["--project-root=/selected/member"],
    ["state", "--workspace-root", "/selected/workspace"],
])
def test_effective_context_is_reported_by_owner_once(native, monkeypatch, selectors):
    wrapper, dispatcher, root = native
    import core
    calls = []
    context = SimpleNamespace(workspace_root=Path("/effective/workspace"), project_root=Path("/effective/member"))
    def resolve(**kwargs):
        calls.append(kwargs)
        return context
    monkeypatch.setattr(core._infrastructure, "resolve_anchor_context", resolve)
    monkeypatch.setattr(dispatcher, "cmd_state", lambda args: core.resolve_workspace_root(args))
    argv = selectors if selectors[0] == "state" else [*selectors, "state"]
    monkeypatch.setattr(sys, "argv", ["orch.py", *argv])
    assert wrapper.main() == 0
    assert len(calls) == 1
    row = recorded(root)[0]
    assert row["workspace_root"] == str(context.workspace_root)
    assert row["command"] == "state"


def test_failed_explicit_context_clears_cwd_and_records_existing_safe_code(native, monkeypatch):
    wrapper, dispatcher, root = native
    import core
    def fail(**kwargs):
        raise core._infrastructure.InfrastructureError("WB_INFRASTRUCTURE_ANCHOR_CONFLICT", "unsafe-canary-path")
    monkeypatch.setattr(core._infrastructure, "resolve_anchor_context", fail)
    monkeypatch.setattr(core._infrastructure, "find_workspace_root", lambda _: Path("/unrelated/cwd"))
    monkeypatch.setattr(dispatcher, "cmd_state", lambda args: core.resolve_workspace_root(args))
    monkeypatch.setattr(sys, "argv", ["orch.py", "state", "--workspace-root", "/invalid"])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code == "WB_INFRASTRUCTURE_ANCHOR_CONFLICT"
    row = recorded(root)[0]
    assert row["workspace_root"] is None
    assert json.loads(row["failure_diagnostic_json"]) == {
        "version": 1, "code": "WB_INFRASTRUCTURE_ANCHOR_CONFLICT", "message": None,
    }
    for path in (root / "usage").iterdir():
        assert b"unsafe-canary-path" not in path.read_bytes()


def test_cwd_lightweight_discovery_and_disabled_context_work(native, monkeypatch):
    wrapper, dispatcher, root = native
    workspace = root / "workspace"
    (workspace / ".work-bundle").mkdir(parents=True)
    (workspace / ".work-bundle/project.yaml").write_text("not read by the locator")
    member = workspace / "member/nested"
    member.mkdir(parents=True)
    monkeypatch.chdir(member)
    monkeypatch.setattr(dispatcher, "cmd_state", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["orch.py", "state"])
    assert wrapper.main() == 0
    assert recorded(root)[0]["workspace_root"] == str(workspace)
    monkeypatch.chdir(root)
    assert wrapper.main() == 0
    assert recorded(root)[1]["workspace_root"] is None
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "0")
    monkeypatch.setattr(dispatcher._infrastructure, "find_workspace_root", lambda _: pytest.fail("disabled context discovery"))
    assert wrapper.main() == 0


def test_root_global_values_merge_without_losing_child_truncation(native, monkeypatch):
    wrapper, dispatcher, root = native
    parser = dispatcher.build_parser()
    subparsers = next(action for action in parser._actions if hasattr(action, "add_parser"))
    new = subparsers.add_parser("large")
    new.add_argument("--id", observation_safe=True)
    new.set_defaults(func=lambda _: None)
    monkeypatch.setattr(dispatcher, "build_parser", lambda: parser)
    monkeypatch.setattr(sys, "argv", ["orch.py", "--workspace-root", "/unverified-selector", "large", "--id", "汉" * 7000])
    assert wrapper.main() == 0
    row = recorded(root)[0]
    assert row["workspace_root"] is None
    parameters = json.loads(row["parameters_json"])
    assert parameters["truncated"]
    assert parameters["values"]["workspace_root"] == "<redacted>"
    assert len(row["parameters_json"].encode()) <= 16384
