"""Canonical lightweight retention through real native lifecycle entry points."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_orchestration_artifact_foundation import isolated_workspace_context  # noqa: F401
from test_orchestration_task_plans import BODY, invoke, outcome, payload, specification
from artifact_store import write_artifact
import documents
import outlines
from test_orchestration_outlines import outline, _lightweight_input


def create_plan(root: Path, capsys, *, identity="task-plan-one", status="completed", linked=True):
    source = payload(root / (identity + "-input.md"), outcome=outcome() if status in {"completed", "stopped", "superseded"} else None)
    options = ["--source-spec-id", "spec-known"] if linked else []
    invoke(root, "write-task-plan", "--id", identity, "--title", "Bounded work",
           "--status", status, "--content-file", str(source), *options)
    return json.loads(capsys.readouterr().out)


def test_id_archive_preserves_bytes_and_retries_without_runtime(tmp_path: Path, capsys):
    specification(tmp_path)
    created = create_plan(tmp_path, capsys)
    source = Path(created["path"])
    original = source.read_bytes()
    invoke(tmp_path, "archive-task-plan", "--id", "task-plan-one")
    archived = json.loads(capsys.readouterr().out)
    target = Path(archived["path"])
    assert archived["family"] == "task-plan" and archived["state"] == "archived"
    assert target.read_bytes() == original and not source.exists()
    assert not (tmp_path / ".work-bundle/runtime/dev-plans").exists()
    invoke(tmp_path, "archive-task-plan", "--id", "task-plan-one")
    retried = json.loads(capsys.readouterr().out)
    assert retried["state"] == "archived" and target.read_bytes() == original
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    record = json.loads(capsys.readouterr().out)
    assert record["data"]["status"] == "completed" and record["body"] == BODY
    index = tmp_path / ".work-bundle/orchestration/plan/task-plan-index.jsonl"
    index.unlink()
    invoke(tmp_path, "list-task-plans", "--state", "archived")
    assert json.loads(capsys.readouterr().out)["id"] == "task-plan-one"
    invoke(tmp_path, "related", "--family", "task-plan", "--id", "task-plan-one")
    graph = json.loads(capsys.readouterr().out)
    assert {row["family"] for row in graph["artifacts"]} == {"task-plan", "specification"}
    assert graph["relationships"] == [{"source": str(target),
                                       "target": str(tmp_path / ".work-bundle/orchestration/spec/active/spec-known.spec.md"),
                                       "field": "source_spec_id"}]


def test_pending_light_consumer_prevents_spec_archive_before_any_effect(tmp_path: Path, capsys):
    specification(tmp_path)
    create_plan(tmp_path, capsys, status="active")
    source = tmp_path / ".work-bundle/orchestration/spec/active/spec-known.spec.md"
    original = source.read_bytes()
    with pytest.raises(SystemExit):
        invoke(tmp_path, "set-spec-status", "--id", "spec-known", "--status", "archived")
    assert source.read_bytes() == original
    assert not (tmp_path / ".work-bundle/orchestration/spec/archived/spec-known.spec.md").exists()


@pytest.mark.parametrize("status", ["stopped", "superseded"])
def test_unbound_terminal_disposition_is_archived_truthfully(tmp_path, capsys, status):
    record = create_plan(tmp_path, capsys, status=status, linked=False)
    original = Path(record["path"]).read_bytes()
    invoke(tmp_path, "archive-task-plan", "--id", "task-plan-one")
    archived = json.loads(capsys.readouterr().out)
    assert Path(archived["path"]).read_bytes() == original
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    assert json.loads(capsys.readouterr().out)["data"]["status"] == status


@pytest.mark.parametrize("status", ["draft", "active"])
def test_nonterminal_archive_refuses_without_effects(tmp_path, capsys, status):
    record = create_plan(tmp_path, capsys, status=status, linked=False)
    source = Path(record["path"])
    original = source.read_bytes()
    with pytest.raises(SystemExit):
        invoke(tmp_path, "archive-task-plan", "--id", "task-plan-one")
    assert source.read_bytes() == original


def test_standalone_spec_archives_all_terminal_lights_before_itself(tmp_path, capsys, monkeypatch):
    import task_plans
    import specs
    specification(tmp_path)
    first = create_plan(tmp_path, capsys, identity="task-plan-one", status="stopped")
    second = create_plan(tmp_path, capsys, identity="task-plan-two", status="superseded")
    originals = {r["identity"]: Path(r["path"]).read_bytes() for r in (first, second)}
    transitioned = []
    native = specs.transition_artifact
    def move(*args, **kwargs):
        if args[1] == "specification":
            assert all((tmp_path / (".work-bundle/orchestration/plan/archived/" + identity + ".task-plan.md")).is_file()
                       for identity in originals)
        transitioned.append(args[1])
        return native(*args, **kwargs)
    monkeypatch.setattr(specs, "transition_artifact", move)
    invoke(tmp_path, "set-spec-status", "--id", "spec-known", "--status", "archived")
    capsys.readouterr()
    assert transitioned == ["specification"]
    for identity, content in originals.items():
        assert (tmp_path / (".work-bundle/orchestration/plan/archived/" + identity + ".task-plan.md")).read_bytes() == content
    assert (tmp_path / ".work-bundle/orchestration/spec/archived/spec-known.spec.md").is_file()
    # Retrying the old closure never reopens a plan or consults a product HEAD.
    invoke(tmp_path, "set-spec-status", "--id", "spec-known", "--status", "archived")


def test_complete_preflight_preserves_terminal_peer_when_another_consumer_is_pending(tmp_path, capsys):
    specification(tmp_path)
    terminal = create_plan(tmp_path, capsys, identity="task-plan-one", status="stopped")
    create_plan(tmp_path, capsys, identity="task-plan-two", status="active")
    before = Path(terminal["path"]).read_bytes()
    with pytest.raises(SystemExit):
        invoke(tmp_path, "set-spec-status", "--id", "spec-known", "--status", "archived")
    assert Path(terminal["path"]).read_bytes() == before


def light_group(root, *, closed=False):
    data = outline(schema_version=2, status="verified")
    data["project"] = "artifact-foundation"
    data["stages"][0].update(specification_id="spec-known", execution_path="lightweight",
                              disposition="accepted", closure=_lightweight_input()["closure"])
    if closed:
        data["completion"] = {"state": "completed", "summary": "Controller supplied group closure"}
    return write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": root},
                          data, state="active", body="# Group\n")


def test_group_retains_light_plan_until_exact_finalizer_and_keeps_inline_acceptance(tmp_path, capsys):
    specification(tmp_path)
    group = light_group(tmp_path)
    created = create_plan(tmp_path, capsys)
    before = Path(created["path"]).read_bytes()
    with pytest.raises(SystemExit):
        invoke(tmp_path, "archive-task-plan", "--id", "task-plan-one")
    graph = documents.canonical_graph(None, root=tmp_path)
    row = next(r for r in graph["artifacts"] if r["family"] == "task-plan")
    assert row["lifecycle_state"] == "settled-retained"
    assert row["grouping"]["closure"] == _lightweight_input()["closure"]
    light_group(tmp_path, closed=True)
    invoke(tmp_path, "finalize-outline", "--id", "outline-program")
    result = json.loads(capsys.readouterr().out)
    assert result["archived"] == 3
    archived = tmp_path / ".work-bundle/orchestration/plan/archived/task-plan-one.task-plan.md"
    assert archived.read_bytes() == before
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    read = json.loads(capsys.readouterr().out)
    assert read["navigation"]["grouping"]["closure"] == _lightweight_input()["closure"]
    assert read["data"]["outcome"] == outcome()
    assert not (tmp_path / ".work-bundle/orchestration/result").exists()
    assert not (tmp_path / ".work-bundle/orchestration/review").exists()
    invoke(tmp_path, "finalize-outline", "--id", "outline-program")
    assert json.loads(capsys.readouterr().out)["archived"] == 0


def test_closed_group_preflights_nonterminal_light_before_moving_any_member(tmp_path, capsys):
    specification(tmp_path)
    light_group(tmp_path, closed=True)
    create_plan(tmp_path, capsys, status="active")
    before = {p: p.read_bytes() for p in (tmp_path / ".work-bundle/orchestration").rglob("*") if p.is_file()}
    with pytest.raises(SystemExit):
        invoke(tmp_path, "finalize-outline", "--id", "outline-program")
    assert all(p.read_bytes() == content for p, content in before.items())
    assert not (tmp_path / ".work-bundle/orchestration/spec/archived").exists()


def test_missing_explicit_spec_remains_unresolved_without_fake_full_nodes(tmp_path, capsys):
    specification(tmp_path)
    create_plan(tmp_path, capsys)
    (tmp_path / ".work-bundle/orchestration/spec/active/spec-known.spec.md").unlink()
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    assert json.loads(capsys.readouterr().out)["navigation"]["relationship_state"] == "unresolved"
    invoke(tmp_path, "related", "--family", "task-plan", "--id", "task-plan-one")
    graph = json.loads(capsys.readouterr().out)
    assert [r["family"] for r in graph["artifacts"]] == ["task-plan"]
    assert graph["unresolved"][0]["target_id"] == "spec-known"


def test_group_partial_io_reports_applied_items_and_retry_preserves_history(tmp_path, capsys, monkeypatch):
    specification(tmp_path)
    light_group(tmp_path, closed=True)
    created = create_plan(tmp_path, capsys)
    original = Path(created["path"]).read_bytes()
    native = outlines.transition_artifact
    def fail_light(*args, **kwargs):
        if args[1] == "task-plan":
            raise OSError("fixture interruption")
        return native(*args, **kwargs)
    monkeypatch.setattr(outlines, "transition_artifact", fail_light)
    with pytest.raises(SystemExit) as failure:
        invoke(tmp_path, "finalize-outline", "--id", "outline-program")
    partial = json.loads(str(failure.value))
    assert partial["status"] == "partial"
    assert partial["completed_operations"][0]["family"] == "specification"
    assert partial["failed_operation"]["family"] == "task-plan"
    monkeypatch.setattr(outlines, "transition_artifact", native)
    invoke(tmp_path, "finalize-outline", "--id", "outline-program")
    assert json.loads(capsys.readouterr().out)["archived"] == 2
    assert (tmp_path / ".work-bundle/orchestration/plan/archived/task-plan-one.task-plan.md").read_bytes() == original


def test_task_plan_blocks_superseded_edits_archived_nonterminal_and_full_or_archived_outlines(
    tmp_path: Path, capsys,
) -> None:
    specification(tmp_path)
    create_plan(tmp_path, capsys, identity="task-plan-sup", status="superseded")
    source = payload(tmp_path / "sup-edit.md", outcome=outcome())
    with pytest.raises(SystemExit, match="Superseded task plan"):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-sup", "--title", "Edit superseded",
               "--status", "active", "--source-spec-id", "spec-known", "--content-file", str(source))

    # Full outline stage rejects lightweight task-plan binding.
    full_outline = outline(schema_version=2, status="verified")
    full_outline["project"] = "artifact-foundation"
    full_outline["stages"][0].update(specification_id="spec-known", execution_path="full", disposition="selected")
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": tmp_path},
                   full_outline, state="active", body="# Full Group\n")
    with pytest.raises(SystemExit, match="full outline stage"):
        create_plan(tmp_path, capsys, identity="task-plan-full-leak", status="draft")

    # Archived outline rejects new task-plan binding (even with terminal disposition).
    specification(tmp_path, identity="spec-arch-out")
    arch_outline = outline(schema_version=2, status="verified", id="outline-arch")
    arch_outline["project"] = "artifact-foundation"
    arch_outline["stages"][0].update(specification_id="spec-arch-out", execution_path="lightweight", disposition="omitted", reason="Closed")
    arch_outline["completion"] = {"state": "stopped", "summary": "Closed"}
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": tmp_path},
                   arch_outline, state="active", body="# Archived Group\n")
    invoke(tmp_path, "finalize-outline", "--id", "outline-arch")
    term_source = payload(tmp_path / "term-arch-out.md", outcome=outcome())
    with pytest.raises(SystemExit, match="archived outline"):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-arch-out", "--title", "Terminal",
               "--source-spec-id", "spec-arch-out", "--status", "stopped", "--content-file", str(term_source))

    # Non-terminal write against archived standalone spec is rejected.
    specification(tmp_path, identity="spec-arch", state="archived")
    nonterm = payload(tmp_path / "nonterm.md")
    with pytest.raises(SystemExit, match="archived specification"):
        invoke(tmp_path, "write-task-plan", "--id", "task-plan-arch-spec", "--title", "Non-terminal",
               "--source-spec-id", "spec-arch", "--status", "active", "--content-file", str(nonterm))

