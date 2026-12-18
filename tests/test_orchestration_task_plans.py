from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context  # noqa: F401
from artifact_store import CURRENT_CATALOG_PATH, read_artifact, transition_artifact, write_artifact
from dispatcher import build_parser


REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG = CURRENT_CATALOG_PATH
BODY = "Retain the actual plan."


def invoke(root: Path, *arguments: str) -> None:
    args = build_parser().parse_args(["--workspace-root", str(root), *arguments])
    args.func(args)


def payload(path: Path, *, outcome: object = None, body: str = BODY, **extra: object) -> Path:
    semantic: dict[str, object] = {
        "outcome": outcome,
        "goal": body,
        "methodology": {"method": "direct", "capabilities": ["source-editing"]},
        "scope": {"read": ["source/"], "write": ["source/example.ts"], "effects": ["Bounded edit"]},
        "steps": [{"id": "step-1", "summary": "Make the bounded change."}],
        "essential_checks": ["Read the retained record; stop after the scoped observation."],
    }
    semantic.update(extra)
    target = path.with_suffix(".yaml") if path.suffix == ".md" else path
    target.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    return target


def specification(root: Path, *, identity: str = "spec-known", state: str = "active",
                  project: str = "artifact-foundation") -> None:
    data = {
        "artifact_type": "specification", "schema_version": 3, "id": identity,
        "title": "Known scope", "project": project, "status": "verified",
        "date_created": "2026-10-01", "last_updated": "2026-10-01", "purpose": "Bounded scope",
        "component": "test", "version": "1", "source_knowledge": [], "related_handoffs": [],
        "tags": [], "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Known scope fixture.",
        "requirement_breakdown": ["Verify bounded task-plan scope"],
        "truth_basis": {
            "purpose": "Bounded scope", "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"], "expected_delta": ["Bounded task plan"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["source/"], "write": ["source/"], "effects": ["Fixture"]},
        "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Bounded scope"}],
        "business_flow": {
            "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
            "nodes": [{"id": "bf-1", "title": "Entry", "summary": "Entry", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-1", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-1"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
    }
    write_artifact(CATALOG, "specification", {"workspace_root": root}, data, state=state, body=None)


@pytest.mark.parametrize("linked", [False, True])
def test_native_linked_and_unbound_write_read_list_round_trip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], linked: bool,
) -> None:
    if linked:
        specification(tmp_path)
    source = payload(tmp_path / "input.yaml")
    options = ["--source-spec-id", "spec-known"] if linked else []
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Bounded work",
           "--content-file", str(source), *options)
    written = json.loads(capsys.readouterr().out)
    path = tmp_path / ".work-bundle/orchestration/plan/active/task-plan-one.task-plan.yaml"
    assert written["path"] == str(path)
    assert written["family"] == "task-plan"
    assert written["write_effect"] == "applied"
    assert written["index_effect"] == "rebuilt"
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    record = json.loads(capsys.readouterr().out)
    assert record["data"]["goal"] == BODY
    assert record["data"]["source_spec_id"] == ("spec-known" if linked else None)
    assert record["validated_bindings"] == ({"source_spec": "spec-known"} if linked else {})
    assert record["data"]["outcome"] is None
    assert record["data"]["project"] == "artifact-foundation"
    invoke(tmp_path, "list-task-plans")
    row = json.loads(capsys.readouterr().out)
    assert row["family"] == "task-plan"
    assert row["id"] == "task-plan-one"
    assert row["state"] == "active"
    assert row["status"] == "draft"


@pytest.mark.parametrize("identity,source_spec", [
    ("../escape", None), ("task-plan-bad", "spec-missing"), ("task-plan-bad", "../../escape"),
])
def test_invalid_identity_or_association_refuses_before_plan_writes(
    tmp_path: Path, identity: str, source_spec: str | None,
) -> None:
    source = payload(tmp_path / "input.md")
    options = ["--source-spec-id", source_spec] if source_spec else []
    with pytest.raises(SystemExit):
        invoke(tmp_path, "write-task-plan", "--id", identity, "--title", "Invalid",
               "--content-file", str(source), *options)
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()


def outcome(**changes: object) -> dict[str, object]:
    return {"summary": "The change stopped before deployment.", "validation_outcomes": [],
            "controller_assessment": "Stopped with the observed limitation.",
            "knowledge_disposition": "none: no reusable conclusion", **changes}


@pytest.mark.parametrize("parent_state", ["active", "archived"])
def test_linked_project_inherits_exact_parent_semantic_label_through_read_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], parent_state: str,
) -> None:
    specification(tmp_path, state=parent_state, project="dtm-rpg")
    parent = tmp_path / f".work-bundle/orchestration/spec/{parent_state}/spec-known.spec.yaml"
    parent_bytes = parent.read_bytes()
    source = payload(tmp_path / "input.yaml", outcome=outcome())
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-inherited", "--title", "Parent context",
           "--source-spec-id", "spec-known", "--status", "stopped", "--content-file", str(source))
    capsys.readouterr()
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-inherited")
    record = json.loads(capsys.readouterr().out)
    assert record["data"]["project"] == "dtm-rpg"
    assert record["validated_bindings"] == {"source_spec": "spec-known"}
    active = Path(record["path"])
    original = active.read_bytes()
    invoke(tmp_path, "archive-task-plan", "--id", "task-plan-inherited")
    archived = json.loads(capsys.readouterr().out)
    assert archived["state"] == "archived" and Path(archived["path"]).read_bytes() == original
    assert parent.read_bytes() == parent_bytes


def test_matching_project_label_in_another_workspace_is_not_a_parent_binding(tmp_path: Path) -> None:
    foreign = tmp_path / "other-workspace"
    specification(foreign, identity="spec-foreign", project="artifact-foundation")
    parent = foreign / ".work-bundle/orchestration/spec/active/spec-foreign.spec.yaml"
    original = parent.read_bytes()
    source = payload(tmp_path / "input.yaml")
    with pytest.raises(SystemExit):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-local", "--title", "No foreign binding",
               "--source-spec-id", "spec-foreign", "--content-file", str(source))
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()
    assert parent.read_bytes() == original


@pytest.mark.parametrize("status", ["completed", "stopped", "superseded"])
def test_same_identity_completion_retains_truthful_outcome_and_creation_metadata(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, status: str,
) -> None:
    import task_plans
    monkeypatch.setattr(task_plans, "now_date", lambda: "2026-10-01")
    source = payload(tmp_path / "input.yaml")
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Initial",
           "--content-file", str(source))
    capsys.readouterr()
    monkeypatch.setattr(task_plans, "now_date", lambda: "2026-10-26")
    observed = outcome(validation_outcomes=["Failed: declared target unavailable", "Not run: no deployment"],
                       advice=["Actual reviewer advice: describe the remaining limitation."])
    payload(source, outcome=observed, body=BODY + " Actual limitation: target unavailable.")
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Final disposition",
           "--status", status, "--content-file", str(source))
    capsys.readouterr()
    record = read_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                           identity="task-plan-one", state="active")
    assert record["data"]["date_created"] == "2026-10-01"
    assert record["data"]["last_updated"] == "2026-10-26"
    assert record["data"]["status"] == status
    assert record["data"]["outcome"] == observed
    assert "Actual limitation: target unavailable." in record["data"]["goal"]
    assert [p.name for p in (tmp_path / ".work-bundle/orchestration/plan/active").iterdir()] == ["task-plan-one.task-plan.yaml"]
    assert not (tmp_path / ".work-bundle/orchestration/result").exists()
    assert not (tmp_path / ".work-bundle/orchestration/review").exists()


@pytest.mark.parametrize("status,value", [
    ("completed", None), ("active", outcome()), ("stopped", {"summary": "Incomplete"}),
    ("completed", outcome(advice=[{"fabricated": "structured full review"}])),
    ("completed", outcome(accepted_result="must not import a full result")),
])
def test_closed_outcome_contract_refuses_before_writes(tmp_path: Path, status: str, value: object) -> None:
    source = payload(tmp_path / "input.md", outcome=value)
    with pytest.raises(SystemExit):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Invalid outcome",
               "--status", status, "--content-file", str(source))
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()


@pytest.mark.parametrize("extra", [{"id": "task-plan-injected"}, {"date_created": "1999-01-01"},
                                  {"source_spec_id": "spec-guessed"}, {"project": "another"}])
def test_semantic_payload_cannot_override_native_structure(tmp_path: Path, extra: dict[str, object]) -> None:
    source = payload(tmp_path / "input.md", **extra)
    with pytest.raises(SystemExit) as caught:
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Invalid",
               "--content-file", str(source))
    assert caught.value.diagnostic["code"] == "task-plan.structural-override"
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()


def test_explicit_ambiguous_specification_refuses_without_choosing_a_lifecycle(
    tmp_path: Path,
) -> None:
    specification(tmp_path)
    active = tmp_path / ".work-bundle/orchestration/spec/active/spec-known.spec.yaml"
    archived = tmp_path / ".work-bundle/orchestration/spec/archived/spec-known.spec.yaml"
    archived.parent.mkdir(parents=True)
    archived.write_bytes(active.read_bytes())
    source = payload(tmp_path / "input.yaml")
    with pytest.raises(SystemExit):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Ambiguous",
               "--source-spec-id", "spec-known", "--content-file", str(source))
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()


def test_stale_index_is_reported_separately_from_applied_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    invalid = tmp_path / ".work-bundle/orchestration/plan/active/task-plan-invalid.task-plan.md"
    invalid.parent.mkdir(parents=True)
    invalid.write_text("---\nid: task-plan-invalid\n---\nRetained malformed sibling\n")
    before = invalid.read_bytes()
    source = payload(tmp_path / "input.md")
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Valid target",
           "--content-file", str(source))
    result = json.loads(capsys.readouterr().out)
    assert result["write_effect"] == "applied"
    assert result["index_effect"] == "stale"
    assert result["index_diagnostics"]
    assert invalid.read_bytes() == before
    invoke(tmp_path, "list-task-plans")
    captured = capsys.readouterr()
    assert json.loads(captured.out)["id"] == "task-plan-one"
    assert json.loads(captured.err)["index_effect"] == "stale"


def test_terminal_plan_survives_native_store_archive_git_recovery_and_index_removal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    specification(tmp_path)
    source = payload(tmp_path / "input.yaml", outcome=outcome())
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-recover", "--title", "Recovery",
           "--source-spec-id", "spec-known", "--status", "stopped", "--content-file", str(source))
    capsys.readouterr()
    active = tmp_path / ".work-bundle/orchestration/plan/active/task-plan-recover.task-plan.yaml"
    original = active.read_bytes()
    transition_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path}, identity="task-plan-recover",
                        current_state="active", target_state="archived", bindings={"source_spec": "spec-known"})
    archived = tmp_path / ".work-bundle/orchestration/plan/archived/task-plan-recover.task-plan.yaml"
    assert archived.read_bytes() == original
    control = tmp_path / ".work-bundle"
    (control / ".gitignore").write_text("runtime/\n")
    subprocess.run(["git", "init", "-q", str(control)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(control), "config", "core.autocrlf", "false"], check=True)
    relative = archived.relative_to(control).as_posix()
    assert subprocess.run(["git", "-C", str(control), "check-ignore", relative], capture_output=True).returncode == 1
    subprocess.run(["git", "-C", str(control), "add", relative], check=True)
    subprocess.run(["git", "-C", str(control), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                    "commit", "-qm", "Retain compact plan"], check=True, capture_output=True)
    archived.unlink()
    subprocess.run(["git", "-C", str(control), "restore", "--", relative], check=True)
    index = control / "orchestration/plan/task-plan-index.jsonl"
    index.unlink(missing_ok=True)
    runtime_dir = control / "runtime"
    if runtime_dir.exists():
        assert subprocess.run(["git", "-C", str(control), "ls-files", "runtime"], text=True, capture_output=True, check=True).stdout.strip() == ""
        assert {p.name for p in runtime_dir.rglob("*") if p.is_file()} <= {"orchestration-scan-cache-v1.sqlite3"}
        shutil.rmtree(runtime_dir)
    assert not runtime_dir.exists()
    invoke(tmp_path, "list-task-plans", "--state", "archived")
    row = json.loads(capsys.readouterr().out)
    assert row["id"] == "task-plan-recover"
    assert row["source_spec_id"] == "spec-known"
    assert index.is_file()
    completed = subprocess.run([sys.executable, str(REPO_ROOT / "scripts/orch.py"), "--workspace-root", str(tmp_path),
                                "read-task-plan", "--id", "task-plan-recover"],
                               text=True, capture_output=True, check=True)
    record = json.loads(completed.stdout)
    assert record["state"] == "archived"
    assert record["data"]["goal"] == BODY
    assert record["data"]["outcome"] == outcome()
    assert archived.read_bytes() == original
    with pytest.raises(SystemExit):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-recover", "--title", "Collision",
               "--content-file", str(source), "--source-spec-id", "spec-known", "--status", "stopped")
    assert archived.read_bytes() == original


def test_task_plan_scaffold_needs_no_full_tree_and_has_no_effects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    invoke(tmp_path, "scaffold", "--family", "task-plan-v4", "--id", "task-plan-new")
    scaffold = json.loads(capsys.readouterr().out)
    assert scaffold["writer_command"] == "write-task-plan"
    assert scaffold["semantic_format"] == "yaml"
    assert scaffold["semantic_input"]["outcome"] is None
    assert {"goal", "methodology", "scope", "steps", "essential_checks"} <= set(scaffold["semantic_input"])
    assert "plan_id" not in scaffold["invocation_inputs"]
    assert scaffold["resolved_context"] == {}
    assert not (tmp_path / ".work-bundle/orchestration/plan").exists()
