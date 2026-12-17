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


def test_build_task_brief_accepts_plan_and_task_id_and_rejects_bad_selectors(native, monkeypatch, tmp_path):
    wrapper, dispatcher, root = native
    # Missing selector -> exit 2 CLI_ARGUMENT_ERROR
    monkeypatch.setattr(sys, "argv", ["orch.py", "build-task-brief"])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code == 2
    diag = json.loads(recorded(root)[-1]["failure_diagnostic_json"])
    assert diag["code"] == "CLI_ARGUMENT_ERROR" and "orch.py guide build-task-brief" in diag["message"]

    # Conflicting --task and --plan-id -> exit 2 CLI_ARGUMENT_ERROR
    monkeypatch.setattr(sys, "argv", ["orch.py", "build-task-brief", "--task", "t.yaml", "--plan-id", "p1", "--task-id", "t1"])
    with pytest.raises(SystemExit) as caught2:
        wrapper.main()
    assert caught2.value.code == 2

    # --plan-id + --task-id resolves canonical task path via _resolve_task_selector_path
    import execution_context
    import review_identity
    ws = tmp_path / "ws"
    (ws / ".work-bundle").mkdir(parents=True)
    plan_file = ws / ".work-bundle/orchestration/plan/active/plan-demo/plan-demo.plan.yaml"
    task_file = ws / ".work-bundle/orchestration/plan/active/plan-demo/phase-1/task-1.task.yaml"
    task_file.parent.mkdir(parents=True)
    plan_file.write_text("id: plan-demo\n", encoding="utf-8")
    task_file.write_text("id: task-1\n", encoding="utf-8")
    monkeypatch.setattr(execution_context, "_find_plan", lambda _root, _pid: (plan_file, {"id": "plan-demo"}))
    monkeypatch.setattr(
        review_identity,
        "load_canonical_plan_tree",
        lambda _root, _pid, state="active": {"tasks": {"task-1": {"phase_id": "phase-1"}}},
    )
    policy = execution_context.family_policy(execution_context.load_catalog(execution_context.PLAN_CATALOG), "task")
    parsed = dispatcher.build_parser().parse_args(["build-task-brief", "--plan-id", "plan-demo", "--task-id", "task-1"])
    resolved = execution_context._resolve_task_selector_path(
        parsed, ws, ws / ".work-bundle/orchestration/plan", policy,
    )
    assert resolved.resolve() == task_file.resolve()


def test_artifact_error_records_safe_schema_diagnostic_without_canary_leak(native, monkeypatch, tmp_path):
    wrapper, _dispatcher, root = native
    import specs
    ws = tmp_path / "ws"
    (ws / ".work-bundle").mkdir(parents=True)
    monkeypatch.setattr(specs, "resolve_workspace_root", lambda _args: ws)
    bad_spec = tmp_path / "bad-spec.yaml"
    bad_spec.write_text(
        "secret_canary_field: super-secret-canary-value\n"
        "project: demo\n"
        "semantic_model_disposition:\n"
        "  disposition: not-needed\n"
        "  rationale: test\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "orch.py", "write-spec", "--workspace-root", str(ws),
            "--id", "spec-bad", "--title", "Bad Spec", "--purpose", "test",
            "--component", "test", "--status", "draft",
            "--content-file", str(bad_spec),
        ],
    )
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code != 0
    row = recorded(root)[-1]
    assert row["failure_diagnostic_json"] is not None
    diag = json.loads(row["failure_diagnostic_json"])
    assert diag["version"] == 1
    assert isinstance(diag["code"], str) and diag["code"].startswith("schema.")
    assert isinstance(diag["message"], str) and "specification:" in diag["message"]
    for path in (root / "usage").iterdir():
        assert b"canary" not in path.read_bytes()


def test_validate_plan_ready_wave_and_scaffold_selectors_observed(native, monkeypatch):
    wrapper, dispatcher, root = native
    seen: list[tuple[str, object]] = []
    monkeypatch.setattr(dispatcher, "cmd_validate_plan", lambda args: seen.append(("validate-plan", args.plan_id)))
    monkeypatch.setattr(dispatcher, "cmd_ready_wave", lambda args: seen.append(("ready-wave", args.plan_id)))
    monkeypatch.setattr(
        dispatcher,
        "cmd_scaffold",
        lambda args: seen.append((
            "scaffold",
            (args.family, args.outline_id, args.stage_id, list(args.source_node_id)),
        )),
    )

    monkeypatch.setattr(sys, "argv", ["orch.py", "validate-plan", "--plan-id", "plan-demo"])
    assert wrapper.main() == 0
    monkeypatch.setattr(sys, "argv", ["orch.py", "ready-wave", "--plan-id", "plan-demo"])
    assert wrapper.main() == 0
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "orch.py", "scaffold", "--family", "specification-v4",
            "--outline-id", "outline-demo", "--stage-id", "stage-1",
        ],
    )
    assert wrapper.main() == 0
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "orch.py", "scaffold", "--family", "task-v6",
            "--plan-id", "plan-demo", "--phase-id", "phase-1", "--task-id", "task-1",
            "--source-node-id", "if-alpha", "--source-node-id", "if-beta",
        ],
    )
    assert wrapper.main() == 0

    assert seen == [
        ("validate-plan", "plan-demo"),
        ("ready-wave", "plan-demo"),
        ("scaffold", ("specification-v4", "outline-demo", "stage-1", [])),
        ("scaffold", ("task-v6", None, None, ["if-alpha", "if-beta"])),
    ]
    rows = recorded(root)
    assert [row["command"] for row in rows] == ["validate-plan", "ready-wave", "scaffold", "scaffold"]
    assert json.loads(rows[0]["parameters_json"])["values"]["plan_id"] == "plan-demo"
    assert json.loads(rows[1]["parameters_json"])["values"]["plan_id"] == "plan-demo"
    assert json.loads(rows[2]["parameters_json"])["values"]["outline_id"] == "outline-demo"
    assert json.loads(rows[2]["parameters_json"])["values"]["stage_id"] == "stage-1"
    assert json.loads(rows[3]["parameters_json"])["values"]["source_node_id"] == ["if-alpha", "if-beta"]

    # Missing required --plan-id exits 2 with CLI_ARGUMENT_ERROR and guide hint
    for cmd in ("validate-plan", "ready-wave"):
        monkeypatch.setattr(sys, "argv", ["orch.py", cmd])
        with pytest.raises(SystemExit) as caught:
            wrapper.main()
        assert caught.value.code == 2
        diag = json.loads(recorded(root)[-1]["failure_diagnostic_json"])
        assert diag["code"] == "CLI_ARGUMENT_ERROR"
        assert f"orch.py guide {cmd}" in diag["message"]


def test_safe_diagnostic_codes_attached_on_bare_exit_commands(native, monkeypatch, tmp_path):
    wrapper, _dispatcher, root = native
    import doctor
    import plans
    import review_runtime

    ws = tmp_path / "ws"
    (ws / ".work-bundle/orchestration/spec/active").mkdir(parents=True)
    (ws / ".work-bundle/orchestration/spec/active/spec-bad.spec.yaml").write_text("id: spec-bad\n", encoding="utf-8")
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: ws)
    monkeypatch.setattr(doctor, "resolve_workspace_root", lambda _args: ws)

    # 1. validate-plan on missing plan -> plan.invalid
    monkeypatch.setattr(sys, "argv", ["orch.py", "validate-plan", "--workspace-root", str(ws), "--plan-id", "plan-missing"])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code == 1
    assert json.loads(recorded(root)[-1]["failure_diagnostic_json"])["code"] == "plan.invalid"

    # 2. doctor on workspace with invalid active spec -> doctor.issues-found
    monkeypatch.setattr(sys, "argv", ["orch.py", "doctor", "--workspace-root", str(ws), "--json"])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code == 1
    assert json.loads(recorded(root)[-1]["failure_diagnostic_json"])["code"] == "doctor.issues-found"

    # 3. scaffold missing paired --stage-id -> scaffold.invalid
    monkeypatch.setattr(sys, "argv", ["orch.py", "scaffold", "--family", "specification-v4", "--outline-id", "outline-only"])
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code not in (None, 0)
    assert json.loads(recorded(root)[-1]["failure_diagnostic_json"])["code"] == "scaffold.invalid"

    # 4. build-implementation-review-candidate with invalid commit SHA -> candidate.invalid
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "orch.py", "build-implementation-review-candidate",
            "--source-root", str(tmp_path),
            "--kind", "commit",
            "--candidate-commit", "not-a-40-char-sha-canary",
        ],
    )
    with pytest.raises(SystemExit) as caught:
        wrapper.main()
    assert caught.value.code not in (None, 0)
    assert json.loads(recorded(root)[-1]["failure_diagnostic_json"])["code"] == "candidate.invalid"

    # 5. review_runtime write wrapper preserves specific stale/binding codes and falls back to review.invalid
    for exc_factory, expected_code in (
        (lambda _args: review_runtime.raise_safe_exit("secret-canary stale", "review.stale-identity"), "review.stale-identity"),
        (lambda _args: review_runtime.raise_safe_exit("secret-canary binding", "review.missing-binding"), "review.missing-binding"),
        (lambda _args: (_ for _ in ()).throw(SystemExit("secret-canary bare")), "review.invalid"),
    ):
        monkeypatch.setattr(review_runtime, "write_implementation_review", exc_factory)
        with pytest.raises(SystemExit) as caught:
            observation.invoke_observed(
                "orch",
                lambda: review_runtime.cmd_write_implementation_review(SimpleNamespace()),
            )
        assert caught.value.code not in (None, 0)
        assert json.loads(recorded(root)[-1]["failure_diagnostic_json"])["code"] == expected_code

    for row in recorded(root):
        assert "canary" not in (row["failure_diagnostic_json"] or "")
    for path in (root / "usage").iterdir():
        assert b"canary" not in path.read_bytes()
