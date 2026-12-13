"""Exact canonical navigation and retained settlement, independent of indexes."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_stage5_current_path import LEGACY_CATALOG_V12, workspace, _args, _write_finalization_case
from test_orchestration_stage_lifecycle import _group, _settle, _close
from artifact_store import canonical_artifact_path, family_policy, load_catalog, write_artifact
import documents
import outlines
import plans


@pytest.fixture(autouse=True)
def navigation_workspace(workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr(documents, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(documents, "orchestration_root", lambda _args: workspace / ".work-bundle/orchestration")
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)


def node(graph: dict, family: str, identity: str) -> dict:
    return next(row for row in graph["artifacts"] if row["family"] == family and row["id"] == identity)


def test_ordinary_exact_graph_is_read_only_and_survives_projection_deletion(workspace: Path, capsys) -> None:
    _write_finalization_case(workspace)
    # This is schema-valid but its unrelated prose contains the queried ID.
    original = outlines._located_record(workspace, "specification", "spec-stage5")
    write_artifact(LEGACY_CATALOG_V12, "specification", {"workspace_root": workspace},
                   {**original["data"], "id": "spec-unrelated", "purpose": "Mentions plan-stage5 incidentally"},
                   state="active", body="# unrelated\n")
    broken = workspace / ".work-bundle/orchestration/outline/active/outline-broken.outline.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("---\nid: outline-broken\n---\n")
    stray = workspace / ".work-bundle/orchestration/plan/active/stray.yaml"
    stray.write_text("id: plan-stage5\nrelated: plan-stage5\n")
    args = _args(workspace, id="plan-stage5", family="root-plan")
    before = {path: path.read_bytes() for path in workspace.rglob("*") if path.is_file()}
    documents.cmd_related(args)
    graph = json.loads(capsys.readouterr().out)
    assert before == {path: path.read_bytes() for path in workspace.rglob("*") if path.is_file()}
    assert {row["family"] for row in graph["artifacts"]} == {
        "specification", "root-plan", "phase", "task", "executor-result",
        "implementation-review", "accepted-task-result", "final-workflow-review",
    }
    assert "spec-unrelated" not in {row["id"] for row in graph["artifacts"]}
    assert graph["unresolved"] == [] and graph["diagnostics"] == []
    assert node(graph, "final-workflow-review", "final-stage5")["schema"] == "final-workflow-review-v2"
    for row in graph["artifacts"]:
        assert Path(row["path"]).is_absolute()
        assert row["state"] == "active" and row["grouping"] is None
        assert row["schema"] and row["reader_schema"]
    for path in (workspace / ".work-bundle/orchestration").rglob("*.jsonl"):
        path.unlink()
    documents.cmd_related(args)
    assert json.loads(capsys.readouterr().out) == graph
    # A shorter substring ID has no graph authority.
    documents.cmd_related(_args(workspace, id="plan-stage"))
    assert json.loads(capsys.readouterr().out)["artifacts"] == []


def test_settled_stage_exposes_exact_state_and_never_queues_retained_tasks(workspace: Path, capsys) -> None:
    _group(workspace)
    _settle(workspace)
    capsys.readouterr()
    args = _args(workspace, id="outline-program")
    documents.cmd_related(args)
    graph = json.loads(capsys.readouterr().out)
    assert graph["unresolved"] == []
    outline = node(graph, "outline-specification", "outline-program")
    assert outline["completion"]["state"] == "open"
    stage = outline["roadmap"][0]
    assert stage["disposition"] == "accepted" and stage["lifecycle_state"] == "settled-retained"
    for family, identity in (("specification", "spec-stage5"), ("root-plan", "plan-stage5"), ("task", "task-stage5")):
        row = node(graph, family, identity)
        assert row["state"] == "active" and row["lifecycle_state"] == "settled-retained"
        assert row["grouping"]["closure"] == stage["closure"]
    documents.cmd_next_action_candidates(args)
    assert capsys.readouterr().out == ""
    documents.cmd_state(args)
    state = json.loads(capsys.readouterr().out)
    assert state["lifecycle"]["settled-retained"] > 0
    assert node(state, "task", "task-stage5")["lifecycle_state"] == "settled-retained"
    outlines.cmd_read_outline(args)
    read = json.loads(capsys.readouterr().out)
    assert read["navigation"]["roadmap"] == outline["roadmap"]
    outlines.cmd_index_outlines(args)
    indexed = json.loads(capsys.readouterr().out)
    assert indexed["outlines"][0]["roadmap"] == outline["roadmap"]
    assert outlines.index_outlines(args)[0]["schema"] == "outline-specification-v4"


def test_group_archive_navigation_keeps_historical_state_after_product_changes(workspace: Path, capsys) -> None:
    _group(workspace)
    _settle(workspace)
    (workspace / "src/current.py").unlink()
    _close(workspace)
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    capsys.readouterr()
    graph = documents.canonical_graph(_args(workspace))
    assert graph["unresolved"] == []
    assert all(row["state"] == "archived" for row in graph["artifacts"])
    assert node(graph, "outline-specification", "outline-program")["roadmap"][0]["lifecycle_state"] == "archived"


def test_orphan_parent_and_stale_closure_are_reported_without_membership_or_requeue(workspace: Path, capsys) -> None:
    _group(workspace)
    _settle(workspace)
    capsys.readouterr()
    task = outlines._located_record(workspace, "task", "task-stage5", {"plan": "plan-stage5", "phase": "phase-stage5"})
    policy = family_policy(load_catalog(documents.CATALOG), "task")
    orphan = {**task["data"], "id": "task-orphan", "phase_id": "phase-missing"}
    path = canonical_artifact_path(policy, {"workspace_root": workspace}, identity="task-orphan", state="active",
                                   bindings={"plan": "plan-stage5", "phase": "phase-missing"})
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(orphan))
    graph = documents.canonical_graph(_args(workspace))
    assert node(graph, "task", "task-orphan")["grouping"] is None
    assert node(graph, "task", "task-orphan")["relationship_state"] == "unresolved"
    assert any(item["target_id"] == "phase-missing" for item in graph["unresolved"])
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    content = Path(parent["path"]).read_text().replace(parent["data"]["stages"][0]["closure"]["final_review"]["sha256"], "f" * 64)
    Path(parent["path"]).write_text(content)
    graph = documents.canonical_graph(_args(workspace))
    assert node(graph, "outline-specification", "outline-program")["roadmap"][0]["lifecycle_state"] == "unresolved"
    assert any(item["code"] == "relationship.closure-mismatch" for item in graph["unresolved"])
    documents.cmd_next_action_candidates(_args(workspace))
    assert capsys.readouterr().out == ""


def test_duplicate_locations_do_not_choose_a_winner(workspace: Path) -> None:
    _write_finalization_case(workspace)
    spec = outlines._located_record(workspace, "specification", "spec-stage5")
    destination = Path(spec["path"]).parent.parent / "archived" / Path(spec["path"]).name
    destination.parent.mkdir()
    destination.write_bytes(Path(spec["path"]).read_bytes())
    graph = documents.canonical_graph(_args(workspace))
    assert not any(row["family"] == "specification" for row in graph["artifacts"])
    assert any(item["code"] == "identity.duplicate" for item in graph["diagnostics"])
    assert node(graph, "root-plan", "plan-stage5")["relationship_state"] == "unresolved"


def test_partial_outline_reference_is_visible_without_adoption(workspace: Path, capsys) -> None:
    _write_finalization_case(workspace)
    path = workspace / ".work-bundle/orchestration/outline/active/outline-partial.outline.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nid: outline-partial\nstages:\n  - specification_id: spec-stage5\n---\n")
    documents.cmd_related(_args(workspace, id="plan-stage5"))
    graph = json.loads(capsys.readouterr().out)
    assert node(graph, "root-plan", "plan-stage5")["grouping"] is None
    assert not any(row["family"] == "outline-specification" for row in graph["artifacts"])
    assert any(item["path"] == str(path) for item in graph["diagnostics"])


def test_reopened_active_stage_remains_amendable_and_not_historically_settled(workspace: Path, capsys) -> None:
    _group(workspace)
    _settle(workspace)
    capsys.readouterr()
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    data = dict(parent["data"])
    data["stages"] = [{**data["stages"][0], "disposition": "selected", "closure": None}]
    write_artifact(documents.CATALOG, "outline-specification", {"workspace_root": workspace}, data,
                   state="active", body=None)
    graph = documents.canonical_graph(_args(workspace))
    assert node(graph, "task", "task-stage5")["lifecycle_state"] == "unsettled"
    assert node(graph, "task", "task-stage5")["grouping"]["closure"] is None
    documents.cmd_next_action_candidates(_args(workspace))
    actions = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(action.get("task_id") == "task-stage5" for action in actions)
