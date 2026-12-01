"""Observable grouped retention and archive boundaries in temporary stores."""
from __future__ import annotations

import json
import copy
import datetime as dt
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
loaded_core = sys.modules.get("core")
loaded_core_file = getattr(loaded_core, "__file__", None) if loaded_core is not None else None
loaded_core_path = Path(loaded_core_file) if isinstance(loaded_core_file, str) and loaded_core_file else None
if loaded_core is not None and (loaded_core_path is None or ORCHESTRATION not in loaded_core_path.parents):
    sys.modules.pop("core", None)
if not sys.path or sys.path[0] != str(ORCHESTRATION):
    sys.path.insert(0, str(ORCHESTRATION))

from test_orchestration_stage5_current_path import (
    workspace, _args, _write_yaml, _write_finalization_case, _write_peer_task, _executor_semantics,
    _plan_integrated_review_reference,
)
from test_orchestration_binding_renewal import case, git, renewal_args
from artifact_store import read_artifact, write_artifact, transition_artifact
import outlines
import plans
import review_runtime
import execution_context
import scaffolds
import dispatcher
import specs
from completion_provenance import FailureOwnershipV1, ManagedProvenanceStore


def _outline(root: Path) -> dict:
    return {
        "artifact_type": "outline-specification", "schema_version": 1,
        "id": "outline-program", "project": "test", "title": "Program",
        "purpose": "Deliver two useful slices", "status": "verified",
        "date_created": "2026-10-09", "last_updated": "2026-10-09",
        "source_knowledge": [], "outcomes": [{"id": "OUT-001", "statement": "Useful slices"}],
        "boundaries": [], "stages": [{
            "id": "stage-first", "title": "First", "intended_outcome": "A useful slice",
            "source_ids": ["OUT-001"], "disposition": "selected",
            "specification_id": "spec-stage5", "closure": None, "reason": None,
        }], "completion": {"state": "open", "summary": None},
    }


def _group(root: Path, *, version: int = 1) -> dict:
    _write_finalization_case(root)
    data = _outline(root)
    if version == 2:
        data["schema_version"] = 2
        data["stages"][0]["execution_path"] = "full"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": root},
                   data, state="active", body="# Program\n")
    old = review_runtime._reference(_args(root), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
    semantic = dict(old["data"])
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS:
        semantic.pop(field, None)
    semantic.update(stage_outcome="accepted", archive_ready=False,
                    semantic_model_disposition={"disposition": "not-needed", "rationale": "Test fixture"},
                    delivery={"reference": "src/current.py", "instructions": "Run the product",
                              "observable_result": "The first slice works", "limitations": []},
                    knowledge_return={"status": "pending", "reference": "owned follow-up"})
    args = _args(root, id="final-stage5", plan_id="plan-stage5",
                 content_file=str(_write_yaml(root / ".work-bundle", "stage-final.yaml", semantic)))
    review_runtime.write_final_workflow_review(args)
    return review_runtime._reference(args, "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})


@pytest.fixture(autouse=True)
def outline_workspace(request: pytest.FixtureRequest, monkeypatch) -> None:
    if "workspace" in request.fixturenames:
        workspace = request.getfixturevalue("workspace")
        monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(plans, "rel", lambda path, _args: str(path))


@pytest.mark.parametrize("version", [1, 2])
def test_stage_settlement_retains_records_and_retries_after_source_changes(workspace: Path, capsys, version: int) -> None:
    final = _group(workspace, version=version)
    assert final["data"]["schema_version"] == 2
    assert final["data"]["stage_binding"] == {"outline_id": "outline-program", "stage_id": "stage-first"}
    args = _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
    plans.cmd_finalize_reviewed_plan(args)
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "settled-retained"
    outline = outlines._located_record(workspace, "outline-specification", "outline-program")
    assert outline["data"]["stages"][0]["closure"] == {
        "plan_id": "plan-stage5", "final_review": {"id": "final-stage5", "sha256": final["digest"]},
    }
    assert Path(final["path"]).is_file()
    (workspace / "src/current.py").write_text("a later stage changed the product\n")
    plans.cmd_finalize_reviewed_plan(args)
    assert json.loads(capsys.readouterr().out)["status"] == "settled-retained"


def _semantic(final: dict) -> dict:
    data = dict(final["data"])
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS | {"stage_binding"}:
        data.pop(field, None)
    return data


def _update_final(root: Path, data: dict) -> dict:
    return review_runtime.write_final_workflow_review(_args(
        root, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(root / ".work-bundle", "refresh.yaml", data)),
    ))


def _settle(root: Path) -> None:
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage5", final_review_id="final-stage5"))


@pytest.mark.parametrize("version", [1, 2])
def test_exact_reviewed_uncommitted_stage_settles(workspace: Path, version: int) -> None:
    (workspace / "src/current.py").write_text("print('reviewed uncommitted slice')\n")
    final = _group(workspace, version=version)
    _binding(workspace)
    before = Path(final["path"]).read_bytes()
    _settle(workspace)
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"]["state"] == "released"
    assert Path(final["path"]).read_bytes() == before
    assert (workspace / "src/current.py").read_text() == "print('reviewed uncommitted slice')\n"


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("dirty_source", [False, True])
def test_multi_repository_stage_settles_exact_source_without_reviewing_clean_peer(
    workspace: Path, tmp_path: Path, version: int, dirty_source: bool,
) -> None:
    peer = tmp_path / ".work-bundle/peer"
    subprocess.run(["git", "clone", "-q", str(workspace), str(peer)], check=True)
    if dirty_source:
        (workspace / "src/current.py").write_text("print('reviewed multi-repository slice')\n")
    final = _group(workspace, version=version)
    data = _semantic(final)
    data["repository_finalization"]["repositories"].append(
        {"repository_id": "peer", "root": str(peer), "head": git(peer, "rev-parse", "HEAD")}
    )
    _update_final(workspace, data)
    _binding(workspace)
    _settle(workspace)
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"]["state"] == "released"
    assert git(peer, "status", "--porcelain") == ""


def test_review_for_one_repository_does_not_admit_dirty_peer(workspace: Path) -> None:
    peer = workspace / ".work-bundle/peer"
    subprocess.run(["git", "clone", "-q", str(workspace), str(peer)], check=True)
    final = _group(workspace)
    data = _semantic(final)
    data["repository_finalization"]["repositories"].append(
        {"repository_id": "peer", "root": str(peer), "head": git(peer, "rev-parse", "HEAD")}
    )
    _update_final(workspace, data)
    owner = _binding(workspace)
    (peer / "src/current.py").write_text("print('unreviewed peer change')\n")
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    before = Path(parent["path"]).read_bytes()
    with pytest.raises(SystemExit):
        _settle(workspace)
    assert Path(parent["path"]).read_bytes() == before
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"] == owner.to_dict()


def test_integrated_review_requires_unambiguous_repository_basis(workspace: Path) -> None:
    peer = workspace / ".work-bundle/peer"
    subprocess.run(["git", "clone", "-q", str(workspace), str(peer)], check=True)
    final = _group(workspace)
    _plan_integrated_review_reference(workspace)
    data = _semantic(final)
    data["repository_finalization"]["repositories"].append(
        {"repository_id": "peer", "root": str(peer), "head": git(peer, "rev-parse", "HEAD")}
    )
    _update_final(workspace, data)
    owner = _binding(workspace)
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    before = Path(parent["path"]).read_bytes()
    with pytest.raises(SystemExit, match="association is ambiguous"):
        _settle(workspace)
    assert Path(parent["path"]).read_bytes() == before
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"] == owner.to_dict()


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("drift", ["candidate", "outside", "reset"])
def test_unreviewed_stage_drift_refuses_before_settlement(workspace: Path, version: int, drift: str) -> None:
    if drift == "reset":
        (workspace / "src/current.py").write_text("print('reviewed dirty candidate')\n")
    _group(workspace, version=version)
    owner = _binding(workspace)
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    before = Path(parent["path"]).read_bytes()
    if drift == "candidate":
        (workspace / "src/current.py").write_text("print('unreviewed drift')\n")
    elif drift == "outside":
        (workspace / "unreviewed.txt").write_text("unreviewed additional scope\n")
    else:
        git(workspace, "checkout", "--", "src/current.py")
    with pytest.raises(SystemExit):
        _settle(workspace)
    assert Path(parent["path"]).read_bytes() == before
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"] == owner.to_dict()


def test_standalone_finalization_still_requires_clean_repository(workspace: Path) -> None:
    _write_finalization_case(workspace)
    (workspace / "src/current.py").write_text("print('uncommitted standalone')\n")
    with pytest.raises(SystemExit, match="not exact and clean"):
        _settle(workspace)
    assert outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["state"] == "active"


def test_mixed_outline_navigation_and_exact_group_archive(workspace, monkeypatch):
    from test_orchestration_outlines import _lightweight_spec, _settle_lightweight
    from documents import canonical_graph
    _group(workspace, version=2)
    _settle(workspace)
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    original = copy.deepcopy(parent["data"]["stages"][0])
    _lightweight_spec(workspace)
    data = copy.deepcopy(parent["data"])
    data["stages"].extend([
        {"id": "stage-light", "title": "Bounded next stage", "intended_outcome": "Useful bounded change",
         "source_ids": ["OUT-001"], "disposition": "selected", "specification_id": "spec-light",
         "execution_path": "lightweight", "closure": None, "reason": None},
        {"id": "stage-future", "title": "Later coordinated stage", "intended_outcome": "Provisional outcome",
         "source_ids": ["OUT-001"], "disposition": "proposed", "specification_id": None,
         "execution_path": "full", "closure": None, "reason": None},
    ])
    write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                   data, state="active", body=parent["body"])
    (workspace / "src/current.py").write_text("a bounded later change\n")
    _settle_lightweight(workspace, monkeypatch, stage_id="stage-light")
    current = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    assert current["data"]["stages"][0] == original
    graph = canonical_graph(_args(workspace), root=workspace)
    roadmap = next(row["roadmap"] for row in graph["artifacts"] if row["family"] == outlines.FAMILY)
    assert [stage["execution_path"] for stage in roadmap] == ["full", "lightweight", "full"]
    assert [stage["lifecycle_state"] for stage in roadmap[:2]] == ["settled-retained", "settled-retained"]
    assert not any(edge.get("stage_id") == "stage-light" and "closure" in edge["field"]
                   for edge in graph["relationships"])
    closed = copy.deepcopy(current["data"])
    closed["stages"][2].update(disposition="omitted", reason="No later scope selected")
    closed["completion"] = {"state": "completed", "summary": "Current outcomes accepted"}
    write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                   closed, state="active", body=current["body"])
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    archived = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    assert archived["state"] == "archived"
    assert archived["data"]["stages"][0] == original
    assert outlines._located_record(workspace, "specification", "spec-light")["state"] == "archived"
    assert not (workspace / ".work-bundle/orchestration/plan/archived/plan-light.plan.yaml").exists()
    assert outlines._located_record(workspace, "root-plan", "plan-stage5",
                                    {"source_spec": "spec-stage5"})["state"] == "archived"


def test_explicit_v1_upgrade_preserves_full_closure_and_default_write_version(workspace, monkeypatch):
    import artifact_store
    _group(workspace)
    _settle(workspace)
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    original = copy.deepcopy(parent["data"]["stages"][0])
    semantic = {key: value for key, value in parent["data"].items()
                if key not in outlines.STRUCTURAL_INPUT_FIELDS}
    semantic["stages"][0]["execution_path"] = "full"
    input_path = workspace / ".work-bundle/runtime/outline-input.md"
    input_path.parent.mkdir(parents=True, exist_ok=True)
    input_path.write_bytes(artifact_store.serialize_markdown_mapping(semantic, parent["body"]))
    argv = ["write-outline", "--id", "outline-program", "--title", parent["data"]["title"],
            "--purpose", parent["data"]["purpose"], "--content-file", str(input_path)]
    parser = dispatcher.build_parser()
    args = parser.parse_args([*argv, "--schema-version", "2"])
    monkeypatch.setattr(outlines, "rel", lambda path, _args: str(path))
    outlines.cmd_write_outline(args)
    updated = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    assert updated["data"]["schema_version"] == 2
    assert updated["data"]["stages"][0] == {**original, "execution_path": "full"}
    outlines.cmd_write_outline(parser.parse_args(argv))
    assert outlines._located_record(workspace, outlines.FAMILY, "outline-program")["data"]["schema_version"] == 2
    before = Path(parent["path"]).read_bytes()
    with pytest.raises(SystemExit, match="downgraded"):
        outlines.cmd_write_outline(parser.parse_args([*argv, "--schema-version", "1"]))
    assert Path(parent["path"]).read_bytes() == before


def test_full_final_writer_refuses_lightweight_path_before_mutation(workspace):
    final = _group(workspace, version=2)
    parent = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    data = copy.deepcopy(parent["data"])
    data["stages"][0]["execution_path"] = "lightweight"
    write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                   data, state="active", body=parent["body"])
    before = Path(final["path"]).read_bytes()
    with pytest.raises(SystemExit, match="full stage path"):
        _update_final(workspace, _semantic(final))
    assert Path(final["path"]).read_bytes() == before


def _close(root: Path, *, state="completed") -> None:
    record = outlines._located_record(root, "outline-specification", "outline-program")
    data = copy.deepcopy(record["data"])
    data["completion"] = {"state": state, "summary": "Scope completed" if state == "completed" else "Remaining scope stopped explicitly"}
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": root}, data,
                   state="active", body=record["body"])


def _binding(root: Path, *, task_id="task-stage5") -> FailureOwnershipV1:
    owner = FailureOwnershipV1.create(ManagedProvenanceStore(root / ".work-bundle/runtime/completion-provenance"),
                                     f"binding:plan-stage5:{task_id}", "local_project", task_id)
    execution_context._persist_binding({"plan_id": "plan-stage5", "task_id": task_id,
                                         "ownership": owner.to_dict()}, root)
    return owner


def test_settlement_releases_real_ownership_without_archiving(workspace: Path) -> None:
    _group(workspace)
    _binding(workspace)
    _settle(workspace)
    binding = execution_context._iter_task_bindings(workspace)[0]
    assert binding["ownership"]["state"] == "released"
    assert outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["state"] == "active"
    _settle(workspace)


def test_stage_refuses_foreign_repair_owner_before_parent_or_release(workspace: Path) -> None:
    _group(workspace)
    owner = _binding(workspace)
    foreign = owner.record_failure("foreign-agent", "Owned repair is still live")
    execution_context._persist_binding({"plan_id": "plan-stage5", "task_id": "task-stage5", "ownership": foreign.to_dict()}, workspace)
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    before = Path(parent["path"]).read_bytes()
    with pytest.raises(SystemExit, match="unsettled execution"):
        _settle(workspace)
    assert Path(parent["path"]).read_bytes() == before
    assert execution_context._iter_task_bindings(workspace)[0]["ownership"] == foreign.to_dict()


def test_product_update_requires_explicit_affected_stage_reopening(workspace: Path) -> None:
    final = _group(workspace)
    _settle(workspace)
    data = _semantic(final)
    data["candidate_identity"] = {"kind": "commit", "sha256": "9" * 64}
    before = Path(final["path"]).read_bytes()
    with pytest.raises(SystemExit, match="reopening the affected stage"):
        _update_final(workspace, data)
    assert Path(final["path"]).read_bytes() == before


def test_knowledge_refresh_updates_exact_parent_without_product_replay(workspace: Path, monkeypatch) -> None:
    final = _group(workspace)
    _settle(workspace)
    data = _semantic(final)
    data["knowledge_return"] = {"status": "completed", "reference": "curated-note"}
    (workspace / "src/current.py").unlink()
    monkeypatch.setattr(review_runtime, "validate_final_workflow_chain", lambda *a, **k: pytest.fail("historical product replay"))
    changed = _update_final(workspace, data)
    stage = outlines._located_record(workspace, "outline-specification", "outline-program")["data"]["stages"][0]
    assert stage["closure"]["final_review"]["sha256"] == changed["digest"]
    assert changed["digest"] != final["digest"]
    _settle(workspace)


def test_knowledge_parent_refresh_failure_has_exact_bounded_retry(workspace: Path, monkeypatch) -> None:
    final = _group(workspace)
    _settle(workspace)
    data = _semantic(final)
    data["knowledge_return"] = {"status": "completed", "reference": "note"}
    real = outlines.refresh_stage_reference
    monkeypatch.setattr(outlines, "refresh_stage_reference", lambda *a, **k: (_ for _ in ()).throw(OSError("injected parent write failure")))
    with pytest.raises(SystemExit, match="WB_FINALIZATION_PARTIAL_EFFECT"):
        _update_final(workspace, data)
    monkeypatch.setattr(outlines, "refresh_stage_reference", real)
    next_day = (dt.date.fromisoformat(final["data"]["last_updated"]) + dt.timedelta(days=1)).isoformat()
    monkeypatch.setattr(review_runtime, "now_date", lambda: next_day)
    _update_final(workspace, data)
    _settle(workspace)


def test_stopped_stage_partitions_actual_acceptance_and_rejects_live_repair_owner(workspace: Path) -> None:
    final = _group(workspace)
    _write_peer_task(workspace)
    data = _semantic(final)
    data.update(stage_outcome="stopped", verdict="blocked", delivery=None,
                coverage={"planned": 2, "accepted": 1, "missing": ["task-peer"]},
                plan_identity=review_runtime.canonical_plan_tree_identity(workspace, "plan-stage5"),
                unresolved_material_defects=["Peer scope was not implemented"], reasons=["Controller stopped the remaining scope"])
    _update_final(workspace, data)
    owner = _binding(workspace, task_id="task-peer")
    repairing = owner.record_failure("repair-agent", "Live repair still owns task-peer")
    execution_context._persist_binding({"plan_id": "plan-stage5", "task_id": "task-peer", "ownership": repairing.to_dict()}, workspace)
    before = outlines._located_record(workspace, "outline-specification", "outline-program")["data"]
    with pytest.raises(SystemExit, match="unsettled execution"):
        _settle(workspace)
    assert outlines._located_record(workspace, "outline-specification", "outline-program")["data"] == before
    reviewed = repairing.complete_repair("repair-agent", "reviewer-peer").complete_rereview("reviewer-peer")
    execution_context._persist_binding({"plan_id": "plan-stage5", "task_id": "task-peer", "ownership": reviewed.to_dict()}, workspace)
    _settle(workspace)
    stage = outlines._located_record(workspace, "outline-specification", "outline-program")["data"]["stages"][0]
    assert stage["disposition"] == "omitted" and stage["closure"] is not None
    final = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    assert final["coverage"] == {"planned": 2, "accepted": 1, "missing": ["task-peer"]}
    assert [reference["task_id"] for reference in final["accepted_results"]] == ["task-stage5"]
    _close(workspace, state="stopped")
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))


@pytest.mark.parametrize("missing", [[], ["task-stage5"], ["task-peer", "task-peer"], ["task-foreign"]])
def test_stopped_partition_refuses_false_coverage_before_write(workspace: Path, missing: list[str]) -> None:
    final = _group(workspace)
    _write_peer_task(workspace)
    data = _semantic(final)
    data.update(stage_outcome="stopped", verdict="blocked", delivery=None,
                coverage={"planned": 2, "accepted": 1, "missing": missing},
                plan_identity=review_runtime.canonical_plan_tree_identity(workspace, "plan-stage5"))
    before = Path(final["path"]).read_bytes()
    with pytest.raises(SystemExit, match="partition stopped coverage"):
        _update_final(workspace, data)
    assert Path(final["path"]).read_bytes() == before


def test_group_archive_enumerates_unaccepted_superseded_and_reserved_draft_children(workspace: Path, monkeypatch) -> None:
    _group(workspace)
    _settle(workspace)
    anchors = {"workspace_root": workspace}
    # Both extra unaccepted records belong by canonical bindings, not closure lists.
    executor = review_runtime._reference(_args(workspace), "executor-result", "result-stage5", {"plan": "plan-stage5", "task": "task-stage5"})["data"]
    for identity, state in (("result-extra", "active"), ("result-old", "superseded")):
        historical = {**executor, "id": identity}
        if identity == "result-extra":
            historical.update(result_state="blocked", unresolved_product_blockers=["Stopped historical attempt"])
        write_artifact(outlines.CATALOG_PATH, "executor-result", anchors, historical,
                       state=state, bindings={"plan": "plan-stage5", "task": "task-stage5"})
    review = review_runtime._reference(_args(workspace), "implementation-review", "review-stage5", {"plan": "plan-stage5"})["data"]
    write_artifact(outlines.CATALOG_PATH, "implementation-review", anchors, {**review, "id": "review-old"},
                   state="superseded", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    # A draft reserved child can have an incomplete draft plan, with no terminal ref.
    spec = outlines._located_record(workspace, "specification", "spec-stage5")
    write_artifact(outlines.CATALOG_PATH, "specification", anchors, {**spec["data"], "id": "spec-reserved", "status": "draft"}, state="active", body=spec["body"])
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    data = copy.deepcopy(parent["data"])
    data["stages"].append({**data["stages"][0], "id": "stage-later", "specification_id": "spec-reserved",
                           "disposition": "omitted", "closure": None, "reason": "Controller omitted this scope"})
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, data, state="active", body=parent["body"])
    plan = outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["data"]
    draft = {**plan, "id": "plan-draft", "source_spec_id": "spec-reserved", "status": "draft"}
    write_artifact(outlines.CATALOG_PATH, "root-plan", anchors, draft, state="active", bindings={"source_spec": "spec-reserved"})
    # Independent ordinary flow is deliberately outside the outline.
    write_artifact(outlines.CATALOG_PATH, "specification", anchors, {**spec["data"], "id": "spec-unrelated"}, state="active", body=spec["body"])
    unrelated = write_artifact(outlines.CATALOG_PATH, "root-plan", anchors,
                               {**plan, "id": "plan-unrelated", "source_spec_id": "spec-unrelated"},
                               state="active", bindings={"source_spec": "spec-unrelated"})
    untouched = Path(unrelated["path"]).read_bytes()
    _close(workspace, state="stopped")
    monkeypatch.setattr(review_runtime, "validate_final_workflow_chain", lambda *a, **k: pytest.fail("group product replay"))
    (workspace / "src/current.py").write_text("later product change\n")
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    for identity in ("result-extra", "result-old"):
        assert review_runtime._reference(_args(workspace), "executor-result", identity, {"plan": "plan-stage5", "task": "task-stage5"})["state"] == "archived"
    assert outlines._located_record(workspace, "root-plan", "plan-draft", {"source_spec": "spec-reserved"})["state"] == "archived"
    assert Path(unrelated["path"]).read_bytes() == untouched
    assert review_runtime._reference(_args(workspace), "executor-result", "result-extra", {"plan": "plan-stage5", "task": "task-stage5"})["data"]["result_state"] == "blocked"
    parent = outlines.read_outline(_args(workspace, id="outline-program"))
    members = outlines._group_members(workspace, parent["data"], parent)
    protected = {Path(item["path"]): Path(item["path"]).read_bytes() for item in members
                 if not (item["family"] == "specification" and item["data"]["id"] == "spec-reserved")}
    monkeypatch.setattr(specs, "resolve_workspace_root", lambda _args: workspace)
    specs.cmd_set_spec_status(_args(workspace, id="spec-reserved", status="superseded"))
    reserved = outlines._located_record(workspace, "specification", "spec-reserved")
    assert reserved["state"] == "archived" and reserved["data"]["status"] == "superseded"
    assert all(path.read_bytes() == content for path, content in protected.items())
    assert not (workspace / ".work-bundle/orchestration/spec/active/spec-reserved.spec.md").exists()
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    assert all(path.read_bytes() == content for path, content in protected.items())


def test_group_archive_refuses_destination_before_any_move(workspace: Path) -> None:
    final = _group(workspace)
    _settle(workspace)
    _close(workspace)
    target = workspace / ".work-bundle/orchestration/review/final/archived/plan-stage5/final-stage5.final-workflow-review.yaml"
    target.parent.mkdir(parents=True)
    target.write_text("occupied\n")
    with pytest.raises(SystemExit):
        outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    assert Path(final["path"]).is_file()
    assert outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["state"] == "active"


def test_started_omission_requires_truthful_stopped_reference(workspace: Path) -> None:
    final = _group(workspace)
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    data = copy.deepcopy(parent["data"])
    data["stages"][0].update(disposition="omitted", closure=None, reason="Remaining work stopped")
    data["completion"] = {"state": "stopped", "summary": "Controller stopped this program"}
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": workspace}, data,
                   state="active", body=parent["body"])
    with pytest.raises(SystemExit, match="exact stopped final reference"):
        outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    assert Path(final["path"]).is_file()


def test_current_final_v2_scaffold_round_trips_and_preserves_exact_v1_reads(workspace: Path, monkeypatch) -> None:
    _write_finalization_case(workspace)
    args = _args(workspace, id="final-stage5", plan_id="plan-stage5")
    old = review_runtime._reference(args, "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
    assert old["data"]["schema_version"] == 1
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: workspace)
    shell = scaffolds.build_scaffold(dispatcher.build_parser().parse_args([
        "scaffold", "--family", "final-workflow-review-v2", "--plan-id", "plan-stage5", "--id", "final-current",
    ]))
    assert "stage_binding" in shell["script_owned_fields"]
    authored = _semantic(old)
    authored.update(
        semantic_model_disposition={"disposition": "not-needed", "rationale": "Test fixture"},
        stage_outcome=None,
        delivery=None,
    )
    content = {key: authored[key] for key in shell["semantic_input"]}
    review_runtime.write_final_workflow_review(_args(workspace, id="final-current", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "scaffold-final.yaml", content))))
    current = review_runtime._reference(args, "final-workflow-review", "final-current", {"plan": "plan-stage5"})
    assert current["data"]["schema_version"] == 2
    assert current["data"]["stage_binding"] is None
    assert Path(old["path"]).read_bytes() != Path(current["path"]).read_bytes()
    assert review_runtime._reference(args, "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["digest"] == old["digest"]


def _new_plan_args(root: Path):
    source = outlines._located_record(root, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["data"]
    semantic = {key: value for key, value in source.items() if key not in plans.PLAN_STRUCTURAL_INPUT_FIELDS}
    return _args(root, id="plan-next", source_spec_id="spec-stage5", status="draft", filename=None,
                 title="Next concrete plan", purpose=source["purpose"], component=source["component"],
                 version=source["version"], content_file=str(_write_yaml(root / ".work-bundle", "next-plan.yaml", semantic)))


@pytest.mark.parametrize("state", ["proposed", "accepted", "unqualified"])
def test_grouped_plan_refuses_unselected_or_unqualified_current_authority_before_write(workspace: Path, state: str) -> None:
    _group(workspace)
    if state == "accepted":
        _settle(workspace)
    else:
        current = outlines._located_record(workspace, "outline-specification", "outline-program")
        data = copy.deepcopy(current["data"])
        if state == "proposed":
            data["stages"][0]["disposition"] = "proposed"
        else:
            data["status"] = "draft"
        write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": workspace}, data,
                       state="active", body=current["body"])
    args = _new_plan_args(workspace)
    before = {path: path.read_bytes() for path in (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file()}
    with pytest.raises(SystemExit, match="selected.*verified.*open outline"):
        plans.cmd_write_plan(args)
    assert before == {path: path.read_bytes() for path in (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file()}


@pytest.mark.parametrize("grouped", ["selected", "reopened", None])
def test_selected_grouped_and_detached_plan_sources_still_write(workspace: Path, grouped: str | None) -> None:
    if grouped:
        _group(workspace)
        if grouped == "reopened":
            _settle(workspace)
            current = outlines._located_record(workspace, "outline-specification", "outline-program")
            data = copy.deepcopy(current["data"])
            data["stages"][0].update(disposition="selected", closure=None)
            write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": workspace}, data,
                           state="active", body=current["body"])
    else:
        _write_finalization_case(workspace)
    plans.cmd_write_plan(_new_plan_args(workspace))
    created = outlines._located_record(workspace, "root-plan", "plan-next", {"source_spec": "spec-stage5"})
    assert created["state"] == "active" and created["data"]["status"] == "draft"


@pytest.mark.parametrize("family, identity, bindings", [
    ("outline-specification", "outline-program", {}),
    ("specification", "spec-stage5", {}),
    ("root-plan", "plan-stage5", {"source_spec": "spec-stage5"}),
    ("executor-result", "result-stage5", {"plan": "plan-stage5", "task": "task-stage5"}),
])
@pytest.mark.parametrize("scope", [None, "outline-foreign"])
def test_closed_group_direct_archive_cannot_bypass_whole_group_preflight(workspace: Path, family: str, identity: str, bindings: dict, scope: str | None) -> None:
    _group(workspace)
    _settle(workspace)
    _close(workspace)
    before = {path: path.read_bytes() for path in (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file()}
    with pytest.raises(SystemExit, match="exact group finalizer scope"):
        transition_artifact(outlines.CATALOG_PATH, family, {"workspace_root": workspace}, identity=identity,
                            current_state="active", target_state="archived", bindings=bindings, group_archive_id=scope)
    assert before == {path: path.read_bytes() for path in (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file()}


def test_group_archive_reports_partial_moves_and_retries_without_replay(workspace: Path, monkeypatch, capsys) -> None:
    _group(workspace)
    _settle(workspace)
    capsys.readouterr()
    _close(workspace)
    real = outlines.transition_artifact
    count = 0
    def fail_later(*args, **kwargs):
        nonlocal count
        count += 1
        if count == 3:
            raise OSError("injected third move failure")
        return real(*args, **kwargs)
    monkeypatch.setattr(outlines, "transition_artifact", fail_later)
    with pytest.raises(SystemExit) as caught:
        outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    partial = json.loads(str(caught.value))
    assert partial["status"] == "partial" and len(partial["completed_operations"]) == 2
    monkeypatch.setattr(outlines, "transition_artifact", real)
    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    assert json.loads(capsys.readouterr().out)["status"] == "archived"


def _write_case_final(case: dict, *, final_id="final-repair", plan_id="plan-stage4", spec_id="spec-stage4", baseline_root=None, archive_ready=False, additional_roots=()) -> dict:
    root = case["root"]
    anchors = {"workspace_root": root}
    tree = review_runtime.load_canonical_plan_tree(root, plan_id)
    refs = []
    for task_id, task in tree["tasks"].items():
        suffix = task_id.removeprefix("task-")
        current_authority = review_runtime.canonical_task_authority_identity(root, plan_id, task_id)
        existing = outlines._located_record(root, "accepted-task-result", f"accepted-{suffix}", {"plan": plan_id, "task": task_id})
        if existing is not None and existing["data"]["authority_identity"] == current_authority:
            refs.append({"id": f"accepted-{suffix}", "task_id": task_id, "sha256": existing["digest"]})
            continue
        executor = write_artifact(outlines.CATALOG_PATH, "executor-result", anchors, {
            **_executor_semantics(), "artifact_type": "executor-result", "schema_version": 2,
            "id": f"result-{suffix}", "plan_id": plan_id, "phase_id": task["phase_id"], "task_id": task_id,
            "date_created": "2026-10-09", "last_updated": "2026-10-09",
        }, state="active", bindings={"plan": plan_id, "task": task_id})
        accepted = write_artifact(outlines.CATALOG_PATH, "accepted-task-result", anchors, {
            "artifact_type": "accepted-task-result", "schema_version": 2, "id": f"accepted-{suffix}",
            "plan_id": plan_id, "task_id": task_id,
            "authority_identity": current_authority,
            "product_identity": {"kind": "commit", "sha256": "1" * 64}, "product_sha256": "1" * 64,
            "executor_result": {"id": f"result-{suffix}", "sha256": executor["digest"]}, "implementation_review": None,
            "validation_outcomes": [], "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "none", "reason": "No durable delta"}, "knowledge_action": "none",
            "date_created": "2026-10-09", "last_updated": "2026-10-09",
        }, state="active", bindings={"plan": plan_id, "task": task_id})
        refs.append({"id": f"accepted-{suffix}", "task_id": task_id, "sha256": accepted["digest"]})
    baseline_root = baseline_root or case["source"]
    semantic = {
        "specification_id": spec_id, "plan_identity": review_runtime.canonical_plan_tree_identity(root, plan_id),
        "candidate_identity": {"kind": "commit", "sha256": "1" * 64},
        "coverage": {"planned": len(refs), "accepted": len(refs), "missing": []},
        "accepted_results": refs, "accepted_reviews": [], "test_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable delta"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
        "knowledge_return": {"status": "not-needed", "reference": None},
        "repository_finalization": {"repositories": [{"repository_id": "repo-main", "root": str(path), "head": git(path, "rev-parse", "HEAD")} for path in [baseline_root, *additional_roots]]},
        "verdict": "accept", "archive_ready": archive_ready, "reasons": ["Controller accepted the observed slice"], "stage_outcome": "accepted",
        "delivery": {"reference": str(case["source"] / "src/current.py"), "instructions": "Inspect the product source",
                     "observable_result": "Useful slice", "limitations": []},
    }
    if archive_ready and outlines.specification_association(root, spec_id) is None:
        semantic['stage_outcome'] = None
        semantic['delivery'] = None
    review_runtime.write_final_workflow_review(_args(root, id=final_id, plan_id=plan_id,
        content_file=str(_write_yaml(root / ".work-bundle", "case-final.yaml", semantic))))
    return review_runtime._reference(_args(root), "final-workflow-review", final_id, {"plan": plan_id})


def test_real_cleanup_exact_task_renewal_repair_and_later_stage_archive(case: dict, monkeypatch) -> None:
    root = case["root"]
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: root)
    anchors = {"workspace_root": root}
    outline = _outline(root)
    outline["stages"][0]["specification_id"] = "spec-stage4"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, outline, state="active", body="# Program\n")
    _adopt_case_working(case)
    final = _write_case_final(case)
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    old = execution_context._iter_task_bindings(root)[0]
    assert old["ownership"]["state"] == "released"
    case["released"] = old
    assert not Path(old["execution_path"]).exists()
    assert json.loads(Path(old['state_path']).read_text())['execution_workspace_state']['cleanup_complete'] is True
    assert git(case['source'], 'branch', '--list', 'work/old') == ''
    # Retry succeeds after actual deletion of the execution checkout/provenance.
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    sibling = review_runtime._reference(_args(root), "accepted-task-result", "accepted-sibling", {"plan": "plan-stage4", "task": "task-sibling"})
    sibling_bytes = Path(sibling["path"]).read_bytes()
    sibling_authority = review_runtime.canonical_task_authority_identity(root, "plan-stage4", "task-sibling")
    current = outlines._located_record(root, "outline-specification", "outline-program")
    repaired_outline = copy.deepcopy(current["data"])
    repaired_outline["stages"][0].update(disposition="selected", closure=None)
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, repaired_outline, state="active", body=current["body"])
    plans.cmd_set_plan_status(_args(root, id="plan-stage4", kind=None, status="draft"))
    semantic = {key: value for key, value in case["task"].items() if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS}
    semantic["steps"] = ["Repair the affected task in a fresh workspace"]
    plans.cmd_amend_task(_args(root, plan_id="plan-stage4", phase_id="phase-stage4", task_id="task-stage4",
                              title="Affected repair", status="planned",
                              content_file=str(_write_yaml(root / ".work-bundle", "amend.yaml", semantic))))
    plans.cmd_set_plan_status(_args(root, id="plan-stage4", kind=None, status="verified"))
    assert review_runtime.canonical_task_authority_identity(root, "plan-stage4", "task-sibling") == sibling_authority
    assert Path(sibling["path"]).read_bytes() == sibling_bytes
    case["prepare"]("fresh")
    fresh = execution_context.renew_task_execution_binding(**renewal_args(case))
    execution = Path(fresh["execution_path"])
    (execution / "src/current.py").write_text("repaired = True\n")
    git(execution, "add", "src/current.py")
    git(execution, "commit", "-qm", "repair")
    # Existing sibling acceptance remains the same observation and is not rewritten.
    repaired = _write_case_final(case, baseline_root=execution)
    assert repaired["digest"] != final["digest"]
    assert Path(sibling["path"]).read_bytes() == sibling_bytes
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    # A later ordinary stage shares the product file and moves source HEAD.
    spec = outlines._located_record(root, "specification", "spec-stage4")
    write_artifact(outlines.CATALOG_PATH, "specification", anchors, {**spec["data"], "id": "spec-second"}, state="active", body=spec["body"])
    parent = outlines._located_record(root, "outline-specification", "outline-program")
    data = copy.deepcopy(parent["data"])
    data["stages"].append({**data["stages"][0], "id": "stage-second", "specification_id": "spec-second", "disposition": "selected", "closure": None})
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, data, state="active", body=parent["body"])
    replacements = {"plan-stage4": "plan-second", "spec-stage4": "spec-second", "phase-stage4": "phase-second",
                    "task-stage4": "task-second", "task-sibling": "task-second-sibling"}
    def replace(value):
        if isinstance(value, str): return replacements.get(value, value)
        if isinstance(value, list): return [replace(item) for item in value]
        if isinstance(value, dict): return {replace(key): replace(item) for key, item in value.items()}
        return value
    tree = review_runtime.load_canonical_plan_tree(root, "plan-stage4")
    for family, rows in (("root-plan", [tree["root"]]), ("phase", tree["phases"].values()), ("task", tree["tasks"].values())):
        for row in rows:
            row = replace(row)
            bindings = ({"source_spec": "spec-second"} if family == "root-plan" else {"plan": "plan-second"})
            if family == "task": bindings["phase"] = "phase-second"
            write_artifact(outlines.CATALOG_PATH, family, anchors, row, state="active", bindings=bindings)
    (case["source"] / "src/current.py").write_text("later_stage = True\n")
    git(case["source"], "commit", "-qam", "later stage")
    _write_case_final(case, final_id="final-second", plan_id="plan-second", spec_id="spec-second")
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-second", final_review_id="final-second"))
    _close(root)
    monkeypatch.setattr(review_runtime, "validate_final_workflow_chain", lambda *a, **k: pytest.fail("historical product replay"))
    outlines.cmd_finalize_outline(_args(root, id="outline-program"))
    assert outlines._located_record(root, "root-plan", "plan-stage4", {"source_spec": "spec-stage4"})["state"] == "archived"
    assert outlines._located_record(root, "root-plan", "plan-second", {"source_spec": "spec-second"})["state"] == "archived"


def _adopt_case_working(case):
    git(case['source'], 'checkout', '-qb', 'working')
    metadata = case['root'] / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main',
        'default_branch: working\n    branch_policy:\n      schema_version: 1\n      release_branch: main\n      protected_patterns: []'))
    import yaml
    registry = yaml.safe_load(case['registry'].read_text())
    local = registry['device_bindings']['wb-test']['repositories']['repo-main']
    local.update(observed_branch='working', observed_head=git(case['source'], 'rev-parse', 'HEAD'))
    case['registry'].write_text(yaml.safe_dump(registry))


def test_working_branch_finalization_public_commands_preserve_history_and_remove_owned_resources(case, tmp_path):
    """Join selected adoption, preparation, integration and full closure via public routes."""
    import yaml
    from test_control_plane_v4 import run_wb, run_orch

    root, source = case['root'], case['source']
    toolkit = Path(__file__).resolve().parents[1]
    config = tmp_path / 'public-home/.work-bundle'
    config.mkdir(parents=True)
    (config / 'bootstrap.yaml').write_text(yaml.safe_dump({
        'bootstrap_version': 'v1', 'authority': 'canonical', 'work_bundle_root': str(toolkit),
        'project_registry': str(case['registry']), 'skill_registry': str(config / 'skills.yaml'),
    }))
    metadata = root / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    document['execution_workspace_profiles'] = {'default': {'hydrate': []}}
    metadata.write_text(yaml.safe_dump(document))

    def public(surface, *arguments):
        result = (run_wb if surface == 'wb' else run_orch)(config, *map(str, arguments))
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout)

    # The established fixture has a legacy protected main and one isolated task.
    # Its declared hosting locator is supplied evidence only: no network is used.
    git(source, 'remote', 'add', 'origin', 'https://example.com/repo.git')
    release_head = git(source, 'rev-parse', 'main')
    common_store = Path(git(source, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    git(source, 'branch', 'other-preserved')
    adoption = ('set-repository-branch-policy', root, '--repository-id', 'repo-main',
                '--working-branch', 'wb', '--release-branch', 'main')
    proposal = public('wb', *adoption, '--dry-run')
    assert git(source, 'branch', '--show-current') == 'main'
    public('wb', *adoption, '--apply', '--accepted-proposal-id', proposal['proposal_id'])
    assert git(source, 'branch', '--show-current') == 'wb'
    assert git(source, 'rev-parse', 'main') == release_head

    selectors = ('--runtime-root', case['runtime'], '--workspace-id', 'wb-test',
                 '--execution-id', 'public-finalization', '--repository-id', 'repo-main')
    prepared = public('wb', 'execution-workspace-prepare', *selectors, '--workspace-root', root,
                      '--source-repository', source, '--branch', 'work/public-finalization',
                      '--created-for', 'task-sibling')
    execution = Path(prepared['execution_workspace_state']['path'])
    execution_context.create_or_load_task_execution_binding(control_root=root, plan_id='plan-stage4',
        task_id='task-sibling', workspace_id='wb-test', execution_id='public-finalization',
        repository_id='repo-main', runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    (execution / 'src/sibling.py').write_text('accepted_public_feature = True\n')
    git(execution, 'add', 'src/sibling.py')
    git(execution, 'commit', '-qm', 'accepted public fixture change')
    accepted_head = git(execution, 'rev-parse', 'HEAD')
    integration = ('execution-workspace-integrate', *selectors, '--workspace-root', root,
                   '--source-repository', source, '--target-repository', source,
                   '--expected-source-head', accepted_head, '--expected-target-head', release_head)
    assert public('wb', *integration, '--dry-run')['status'] == 'integration-ready'
    assert git(source, 'rev-parse', 'HEAD') == release_head
    assert public('wb', *integration)['status'] == 'integrated'
    assert public('wb', *integration)['status'] == 'already-integrated'
    assert execution_context._iter_task_bindings(root)[0]['ownership']['state'] == 'active'
    final = _write_case_final(case, baseline_root=execution, archive_ready=True,
                             additional_roots=[Path(case['binding']['execution_path'])])
    final_bytes = Path(final['path']).read_bytes()
    closed = public('orch', 'finalize-reviewed-plan', '--workspace-root', root,
                    '--plan-id', 'plan-stage4', '--final-review-id', 'final-repair')
    assert all(row['cleanup']['status'] == 'cleaned' for row in closed['execution_resources'])
    assert all(row['ownership']['state'] == 'released' for row in execution_context._iter_task_bindings(root))
    assert not execution.exists()
    assert not Path(case['binding']['execution_path']).exists()
    assert git(source, 'branch', '--list', 'work/public-finalization', 'work/old') == ''
    assert git(source, 'merge-base', '--is-ancestor', accepted_head, 'wb') == ''
    assert git(source, 'rev-parse', 'main') == git(source, 'rev-parse', 'other-preserved') == release_head
    assert common_store.is_dir() and source.is_dir()
    assert git(source, 'status', '--porcelain') == ''
    archived = outlines._located_record(root, 'final-workflow-review', 'final-repair', {'plan': 'plan-stage4'})
    assert archived['state'] == 'archived' and Path(archived['path']).read_bytes() == final_bytes
    assert outlines._located_record(root, 'specification', 'spec-stage4')['state'] == 'archived'
    assert public('wb', 'execution-workspace-cleanup-owned', *selectors)['status'] == 'already-cleaned'


@pytest.mark.parametrize('grouped', [False, True])
def test_native_finalization_integrates_before_release_and_cleans_after_canonical_disposition(case, monkeypatch, capsys, grouped):
    root, ew = case['root'], case['ew']
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, 'resolve_workspace_root', lambda _args: root)
    _adopt_case_working(case)
    if grouped:
        outline = _outline(root)
        outline['stages'][0]['specification_id'] = 'spec-stage4'
        write_artifact(outlines.CATALOG_PATH, 'outline-specification', {'workspace_root': root},
                       outline, state='active', body='# Program\n')
    execution = Path(case['binding']['execution_path'])
    (execution / 'src/current.py').write_text('accepted_feature = True\n')
    git(execution, 'add', 'src/current.py')
    git(execution, 'commit', '-qm', 'accepted feature')
    accepted_tip = git(execution, 'rev-parse', 'HEAD')
    _write_case_final(case, baseline_root=execution, archive_ready=not grouped)
    capsys.readouterr()
    release = plans._release_plan_bindings
    cleanup = ew.cleanup_owned
    order = []
    def observe_release(*args):
        assert git(case['source'], 'merge-base', '--is-ancestor', accepted_tip, 'HEAD') == ''
        assert execution_context._iter_task_bindings(root)[0]['ownership']['state'] == 'active'
        if grouped:
            assert outlines._located_record(root, outlines.FAMILY, 'outline-program')['data']['stages'][0]['closure'] is None
        order.append('release-after-integration')
        return release(*args)
    def observe_cleanup(*args):
        assert execution_context._iter_task_bindings(root)[0]['ownership']['state'] == 'released'
        if grouped:
            assert outlines._located_record(root, outlines.FAMILY, 'outline-program')['data']['stages'][0]['closure'] is not None
        else:
            assert outlines._located_record(root, 'root-plan', 'plan-stage4', {'source_spec': 'spec-stage4'})['state'] == 'archived'
        order.append('cleanup-after-canonical-disposition')
        return cleanup(*args)
    monkeypatch.setattr(plans, '_release_plan_bindings', observe_release)
    monkeypatch.setattr(ew, 'cleanup_owned', observe_cleanup)
    args = _args(root, plan_id='plan-stage4', final_review_id='final-repair')
    plans.cmd_finalize_reviewed_plan(args)
    result = json.loads(capsys.readouterr().out)
    assert order == ['release-after-integration', 'cleanup-after-canonical-disposition']
    assert result['execution_resources'][0]['cleanup']['status'] == 'cleaned'
    from repository_preflight import _metadata_repository_entries, inspect_repository_state
    observed = inspect_repository_state(case['source'], metadata=_metadata_repository_entries(root)[0])
    assert observed['metadata']['observation_head_status'] == 'matched'
    assert observed['status'] == 'clean'
    assert not execution.exists()
    assert git(case['source'], 'branch', '--list', 'work/old') == ''
    assert git(case['source'], 'rev-parse', 'main') == case['binding']['git_identity']['head']
    # Historical retry retains the decision without integrating later source.
    monkeypatch.setattr(plans, '_release_plan_bindings', release)
    (case['source'] / 'later.txt').write_text('later independent work\n')
    plans.cmd_finalize_reviewed_plan(args)
    assert 'execution_resources' not in json.loads(capsys.readouterr().out)
    assert order == ['release-after-integration', 'cleanup-after-canonical-disposition']


def test_native_grouped_partial_settlement_reports_merge_and_retries_same_commits(case, monkeypatch, capsys):
    root = case['root']
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, 'resolve_workspace_root', lambda _args: root)
    _adopt_case_working(case)
    outline = _outline(root)
    outline['stages'][0]['specification_id'] = 'spec-stage4'
    write_artifact(outlines.CATALOG_PATH, 'outline-specification', {'workspace_root': root}, outline,
                   state='active', body='# Program\n')
    execution = Path(case['binding']['execution_path'])
    (execution / 'src/current.py').write_text('accepted_feature = True\n')
    git(execution, 'add', 'src/current.py')
    git(execution, 'commit', '-qm', 'accepted feature')
    tip = git(execution, 'rev-parse', 'HEAD')
    _write_case_final(case, baseline_root=execution)
    refresh = outlines.refresh_stage_reference
    monkeypatch.setattr(outlines, 'refresh_stage_reference', lambda *args:
                        (_ for _ in ()).throw(OSError('injected canonical settlement failure')))
    args = _args(root, plan_id='plan-stage4', final_review_id='final-repair')
    with pytest.raises(SystemExit) as caught:
        plans.cmd_finalize_reviewed_plan(args)
    partial = json.loads(str(caught.value))
    assert partial['status'] == 'partial'
    assert partial['completed_operations'][0]['operation'] == 'working-integration'
    assert partial['failed_operation']['operation'] == 'outline-settlement'
    assert git(case['source'], 'rev-parse', 'HEAD') == tip
    assert execution.is_dir()
    monkeypatch.setattr(outlines, 'refresh_stage_reference', refresh)
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(args)
    result = json.loads(capsys.readouterr().out)
    assert result['execution_resources'][0]['status'] == 'already-integrated'
    assert result['execution_resources'][0]['cleanup']['status'] == 'cleaned'
    assert not execution.exists()


@pytest.mark.parametrize('retain_child', [False, True])
def test_native_nested_origin_cleanup_and_retry_survive_removed_origin(case, monkeypatch, capsys, retain_child):
    root, ew = case['root'], case['ew']
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, 'resolve_workspace_root', lambda _args: root)
    _adopt_case_working(case)
    outline = _outline(root)
    outline['stages'][0]['specification_id'] = 'spec-stage4'
    write_artifact(outlines.CATALOG_PATH, 'outline-specification', {'workspace_root': root}, outline,
                   state='active', body='# Program\n')
    origin = Path(case['binding']['execution_path'])
    (origin / 'src/current.py').write_text('parent_feature = True\n')
    git(origin, 'add', 'src/current.py')
    git(origin, 'commit', '-qm', 'parent accepted feature')
    prepared = ew.prepare_worktree(origin, workspace_root=root, workspace_id='wb-test', execution_id='child',
        repository_id='repo-main', branch='work/child', created_for='task-sibling', runtime_root=case['runtime'])
    child = Path(prepared['execution_workspace_state']['path'])
    (child / 'src/sibling.py').write_text('child_feature = True\n')
    git(child, 'add', 'src/sibling.py')
    git(child, 'commit', '-qm', 'child accepted feature')
    binding = execution_context.create_or_load_task_execution_binding(control_root=root, plan_id='plan-stage4',
        task_id='task-sibling', workspace_id='wb-test', execution_id='child', repository_id='repo-main',
        runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    original_identity = dict(binding['git_identity'])
    _write_case_final(case, baseline_root=child, additional_roots=[origin])
    original_bindings = plans._iter_task_bindings
    monkeypatch.setattr(plans, '_iter_task_bindings', lambda root:
        sorted(original_bindings(root), key=lambda row: row['execution_id'] != 'old'))
    original_cleanup = ew.cleanup_owned
    order = []
    def observe_cleanup(*args):
        order.append(args[2])
        if args[2] == 'child':
            assert not origin.exists()
            assert ew.workspace_status(*args)['git_identity'] == 'matched'
            if retain_child:
                (child / 'retain.txt').write_text('current private work\n')
        return original_cleanup(*args)
    monkeypatch.setattr(ew, 'cleanup_owned', observe_cleanup)
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id='plan-stage4', final_review_id='final-repair'))
    result = json.loads(capsys.readouterr().out)
    assert order == ['old', 'child']
    assert not origin.exists()
    assert git(case['source'], 'branch', '--list', 'work/old') == ''
    monkeypatch.setattr(ew, 'cleanup_owned', original_cleanup)
    ids = (case['runtime'], 'wb-test', 'child', 'repo-main')
    if retain_child:
        assert child.is_dir()
        assert result['execution_resources'][1]['cleanup']['reason'] == 'WB_EXECUTION_WORKSPACE_DIRTY'
        assert ew.load_state(*ids)['git_identity'] == original_identity
        (child / 'retain.txt').unlink()
        assert ew.cleanup_owned(*ids)['status'] == 'cleaned'
    else:
        assert not child.exists()
        assert result['execution_resources'][1]['cleanup']['status'] == 'cleaned'
    assert ew.load_state(*ids)['git_identity'] == original_identity
    assert ew.workspace_status(*ids)['status'] == 'cleaned'
    assert ew.cleanup_owned(*ids)['status'] == 'already-cleaned'
    assert git(case['source'], 'branch', '--list', 'work/child') == ''


def test_brewing_efficiency_multiwave_dag_finalizes_cleanly(case, monkeypatch, capsys) -> None:
    """Exact brewing-efficiency topology: legacy 3-part bindings + cached .state + workers merged into integration worktree."""
    root, source, ew = case["root"], case["source"], case["ew"]
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: root)
    _adopt_case_working(case)
    anchors = {"workspace_root": root}
    store = ManagedProvenanceStore(root / ".work-bundle/runtime/completion-provenance")

    # Worker 1: existing case["binding"] ("old", task-stage4), rewritten to legacy 3-part binding ID + cached .state.
    w1_path = Path(case["binding"]["execution_path"])
    (w1_path / "src/current.py").write_text("wave1_t1b = True\n")
    git(w1_path, "add", "src/current.py")
    git(w1_path, "commit", "-qm", "wave1 t1b")
    w1_bid = "binding:plan-stage4:task-stage4"
    old_bid = case["binding"]["ownership"]["binding_id"]
    with store.locked():
        sdoc = store._read_unlocked()
        sdoc["bindings"][w1_bid] = {**sdoc["bindings"].pop(old_bid), "binding_id": w1_bid}
        sdoc["identities"][w1_bid] = "execution_binding"
        sdoc["identities"].pop(old_bid, None)
        store._write_unlocked(sdoc)
    legacy_w1_owner = sdoc["bindings"][w1_bid]
    execution_context._persist_binding({**case["binding"], "ownership": legacy_w1_owner}, root)

    # Worker 2: task-sibling ("exec-t2"), also legacy 3-part binding ID + cached .state.
    prep_w2 = case["prepare"]("exec-t2", "task-sibling")
    w2_path = Path(prep_w2["execution_workspace_state"]["path"])
    (w2_path / "src/sibling.py").write_text("wave1_t2 = True\n")
    git(w2_path, "add", "src/sibling.py")
    git(w2_path, "commit", "-qm", "wave1 t2")
    w2_bid = "binding:plan-stage4:task-sibling"
    w2_own = FailureOwnershipV1.create(store, w2_bid, "isolated_worktree", "task-sibling").to_dict()
    execution_context._persist_binding({
        "plan_id": "plan-stage4", "task_id": "task-sibling", "control_root": str(root),
        "workspace_id": "wb-test", "execution_id": "exec-t2", "repository_id": "repo-main",
        "runtime_root": str(case["runtime"]), "execution_path": str(w2_path.resolve()),
        "state_path": prep_w2["state_path"], "git_identity": prep_w2["git_identity"],
        "write_scope": ["repo-main/src/sibling.py"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": w2_own,
    }, root)

    # Integration worktree (task-integration, "exec-onboarding-ux"): merges both workers, marks workers terminal 'integrated'
    # without prior working_integration onto target branch.
    phase_rec = outlines._located_record(root, "phase", "phase-stage4", {"plan": "plan-stage4"})
    phase_data = copy.deepcopy(phase_rec["data"])
    phase_data["task_index"].append({"id": "task-integration", "order": 3})
    write_artifact(outlines.CATALOG_PATH, "phase", anchors, phase_data, state="active", bindings={"plan": "plan-stage4"})
    sib_task = copy.deepcopy(outlines._located_record(root, "task", "task-sibling", {"plan": "plan-stage4", "phase": "phase-stage4"})["data"])
    sib_task.update(id="task-integration", order=3, name="Integration convergence", target_files=["repo-main/src/integration.py"])
    sib_task["evidence_capability"]["invariants"][0]["task_id"] = "task-integration"
    write_artifact(outlines.CATALOG_PATH, "task", anchors, sib_task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})

    prep_int = case["prepare"]("exec-onboarding-ux", "task-integration")
    int_path = Path(prep_int["execution_workspace_state"]["path"])
    git(int_path, "merge", "--no-edit", "work/old")
    git(int_path, "merge", "--no-edit", "work/exec-t2")
    int_bid = "binding:plan-stage4:task-integration"
    int_own = FailureOwnershipV1.create(store, int_bid, "isolated_worktree", "task-integration").to_dict()
    execution_context._persist_binding({
        "plan_id": "plan-stage4", "task_id": "task-integration", "control_root": str(root),
        "workspace_id": "wb-test", "execution_id": "exec-onboarding-ux", "repository_id": "repo-main",
        "runtime_root": str(case["runtime"]), "execution_path": str(int_path.resolve()),
        "state_path": prep_int["state_path"], "git_identity": prep_int["git_identity"],
        "write_scope": ["repo-main/src/integration.py"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": int_own,
    }, root)

    # Mark worker worktrees integrated into onboarding-ux AND seed legacy cached .state field.
    for eid, legacy_owner in (("old", legacy_w1_owner), ("exec-t2", w2_own)):
        ew.mark_terminal(case["runtime"], "wb-test", eid, "repo-main", lifecycle_status="integrated", evidence="merged into onboarding-ux")
        st_p = ew.state_path(case["runtime"], "wb-test", eid, "repo-main")
        s_json = json.loads(st_p.read_text())
        s_json["execution_workspace_state"]["completion_binding_ownership"] = legacy_owner
        st_p.write_text(json.dumps(s_json))

    _write_case_final(case, baseline_root=int_path, archive_ready=True)
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    result = json.loads(capsys.readouterr().out)

    by_eid = {row["execution_id"]: row for row in result["execution_resources"]}
    assert by_eid["exec-onboarding-ux"]["status"] == "integrated"
    assert by_eid["old"]["status"] == "already-integrated"
    assert by_eid["exec-t2"]["status"] == "already-integrated"
    assert all(row["cleanup"]["status"] == "cleaned" for row in result["execution_resources"])
    assert all(b["ownership"]["state"] == "released" for b in execution_context._iter_task_bindings(root))
    assert (source / "src/current.py").read_text() == "wave1_t1b = True\n"
    assert (source / "src/sibling.py").read_text() == "wave1_t2 = True\n"
    for eid, wpath, branch in (("old", w1_path, "work/old"), ("exec-t2", w2_path, "work/exec-t2"), ("exec-onboarding-ux", int_path, "work/exec-onboarding-ux")):
        assert not wpath.exists()
        assert git(source, "branch", "--list", branch) == ""
        ids = (case["runtime"], "wb-test", eid, "repo-main")
        assert ew.load_state(*ids)["execution_workspace_state"]["cleanup_complete"] is True
        assert ew.workspace_status(*ids)["status"] == "cleaned"
        assert ew.cleanup_owned(*ids)["status"] == "already-cleaned"
    assert ew.doctor_stale(case["runtime"], max_age_hours=0)["stale_count"] == 0
    assert outlines._located_record(root, "root-plan", "plan-stage4", {"source_spec": "spec-stage4"})["state"] == "archived"
    assert outlines._located_record(root, "specification", "spec-stage4")["state"] == "archived"


def test_chained_merge_tree_preflight_blocks_pairwise_task_conflict_before_ref_mutation(case, monkeypatch) -> None:
    root, source = case["root"], case["source"]
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: root)
    _adopt_case_working(case)

    w1 = Path(case["binding"]["execution_path"])
    (w1 / "src/current.py").write_text("task1_change = 1\n")
    git(w1, "add", "src/current.py")
    git(w1, "commit", "-qm", "task1 change")

    case["prepare"]("sib-conflict", "task-sibling")
    sib_binding = execution_context.create_or_load_task_execution_binding(
        control_root=root, plan_id="plan-stage4", task_id="task-sibling", workspace_id="wb-test",
        execution_id="sib-conflict", repository_id="repo-main", runtime_root=case["runtime"],
        write_scope=["repo-main/src/current.py"],
    )
    w2 = Path(sib_binding["execution_path"])
    (w2 / "src/current.py").write_text("task2_conflicting_change = 2\n")
    git(w2, "add", "src/current.py")
    git(w2, "commit", "-qm", "task2 conflict")

    _write_case_final(case, baseline_root=w1, archive_ready=True, additional_roots=[w2])
    # Empty git author/committer + isolated global config ensures fallback identity env in commit-tree works.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "")
    head_before = git(source, "rev-parse", "HEAD")
    refs_before = git(source, "show-ref")
    with pytest.raises(SystemExit) as caught:
        plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    payload = json.loads(str(caught.value))
    assert payload["code"] == "WB_EXECUTION_MERGE_PREFLIGHT_FAILED"
    assert git(source, "rev-parse", "HEAD") == head_before
    assert git(source, "show-ref") == refs_before


def test_multi_task_retry_and_grouped_post_merge_cleanup_preserve_auth002(case, monkeypatch, capsys) -> None:
    root, source, ew = case["root"], case["source"], case["ew"]
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: root)
    _adopt_case_working(case)
    pre_merge_head = git(source, "rev-parse", "HEAD")

    w1 = Path(case["binding"]["execution_path"])
    (w1 / "src/current.py").write_text("task1_retry = True\n")
    git(w1, "add", "src/current.py")
    git(w1, "commit", "-qm", "t1")
    h1 = git(w1, "rev-parse", "HEAD")

    case["prepare"]("sib-retry", "task-sibling")
    sib_binding = execution_context.create_or_load_task_execution_binding(
        control_root=root, plan_id="plan-stage4", task_id="task-sibling", workspace_id="wb-test",
        execution_id="sib-retry", repository_id="repo-main", runtime_root=case["runtime"],
        write_scope=["repo-main/src/sibling.py"],
    )
    w2 = Path(sib_binding["execution_path"])
    (w2 / "src/sibling.py").write_text("task2_retry = True\n")
    git(w2, "add", "src/sibling.py")
    git(w2, "commit", "-qm", "t2")
    h2 = git(w2, "rev-parse", "HEAD")

    # Part A: Integrate w1 first (T0 -> T1), simulate second task running BEFORE w1 in apply order on retry ->
    # w1 preserves its recorded expected_target_head (T0) instead of being overwritten by own_target_tips[target] (T2).
    ew.integrate_working(
        case["runtime"], "wb-test", "old", "repo-main",
        workspace_root=root, source_repository=source, target_repository=source,
        expected_source_head=h1, expected_target_head=pre_merge_head,
    )
    monkeypatch.setattr(plans, "_iter_task_bindings", lambda r: sorted(
        execution_context._iter_task_bindings(r), key=lambda row: row["task_id"] != "task-sibling",
    ))
    completed, outcomes = [], []
    review_multi = {
        "repository_finalization": {"repositories": [
            {"repository_id": "repo-main", "root": str(w1), "head": h1},
            {"repository_id": "repo-main", "root": str(w2), "head": h2},
        ]},
    }
    plans._integrate_plan_resources(
        root, "plan-stage4", review_multi, plans._iter_task_bindings(root), completed, outcomes,
        accepted_task_ids={"task-stage4", "task-sibling"},
    )
    statuses = {row["task_id"]: row["status"] for row in outcomes}
    assert statuses == {"task-sibling": "integrated", "task-stage4": "already-integrated"}
    assert (source / "src/sibling.py").read_text() == "task2_retry = True\n"

    # Part B: Grouped post-merge baseline admission (clean target HEAD at post-merge commit while review baseline was T0),
    # followed by closure-present uncleaned worktree cleanup retry & idempotent empty retry.
    outline = _outline(root)
    outline["stages"][0]["specification_id"] = "spec-stage4"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": root}, outline, state="active", body="# Program\n")
    final_grouped = _write_case_final(case, baseline_root=source, archive_ready=False, additional_roots=[w1, w2])
    # Rewind final review's source baseline entry to pre_merge_head while target is already cleanly post-merge (T2).
    fg_data = dict(final_grouped["data"])
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS | {"stage_binding"}:
        fg_data.pop(field, None)
    fg_data["repository_finalization"]["repositories"][0]["head"] = pre_merge_head
    review_runtime.write_final_workflow_review(_args(root, id="final-repair", plan_id="plan-stage4",
        content_file=str(_write_yaml(root / ".work-bundle", "fg-postmerge.yaml", fg_data))))
    # Reset task-sibling's working_integration integrated_head to match current source HEAD after rewinding baseline test:
    # actually source HEAD IS T1 (old integrated_head) BEFORE task-sibling merged, wait — w2 just merged so source HEAD matches w2's integrated_head!
    capsys.readouterr()
    real_cleanup = plans._cleanup_plan_resources
    monkeypatch.setattr(plans, "_cleanup_plan_resources", lambda *a, **k: (_ for _ in ()).throw(OSError("crash before cleanup")))
    with pytest.raises(OSError, match="crash before cleanup"):
        plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    assert outlines._located_record(root, outlines.FAMILY, "outline-program")["data"]["stages"][0]["closure"] is not None
    assert w1.is_dir() and w2.is_dir()

    monkeypatch.setattr(plans, "_cleanup_plan_resources", real_cleanup)
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    retried = json.loads(capsys.readouterr().out)
    assert len(retried["execution_resources"]) == 2
    assert all(row["cleanup"]["status"] == "cleaned" for row in retried["execution_resources"])
    assert not w1.exists() and not w2.exists()

    # Subsequent retry after all owned integrated worktrees are cleaned omits execution_resources.
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    second_retry = json.loads(capsys.readouterr().out)
    assert "execution_resources" not in second_retry


def test_archived_fast_path_retries_uncleaned_worktree_and_preserves_auth002_spec(case, monkeypatch, capsys) -> None:
    root, ew = case["root"], case["ew"]
    for module in (outlines, plans, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: root)
    _adopt_case_working(case)
    anchors = {"workspace_root": root}
    rp = outlines._located_record(root, "root-plan", "plan-stage4", {"source_spec": "spec-stage4"})["data"]
    write_artifact(outlines.CATALOG_PATH, "root-plan", anchors, {**rp, "id": "plan-peer-active"}, state="active", bindings={"source_spec": "spec-stage4"})

    w1 = Path(case["binding"]["execution_path"])
    (w1 / "src/current.py").write_text("archived_retry = True\n")
    git(w1, "add", "src/current.py")
    git(w1, "commit", "-qm", "archived retry")
    _write_case_final(case, baseline_root=w1, archive_ready=True)

    real_cleanup = plans._cleanup_plan_resources
    monkeypatch.setattr(plans, "_cleanup_plan_resources", lambda *a, **k: (_ for _ in ()).throw(OSError("crash before cleanup")))
    with pytest.raises(OSError, match="crash before cleanup"):
        plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    assert outlines._located_record(root, "root-plan", "plan-stage4", {"source_spec": "spec-stage4"})["state"] == "archived"
    assert outlines._located_record(root, "specification", "spec-stage4")["state"] == "active"
    assert w1.is_dir()

    monkeypatch.setattr(plans, "_cleanup_plan_resources", real_cleanup)
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    retried = json.loads(capsys.readouterr().out)
    assert retried["execution_resources"][0]["cleanup"]["status"] == "cleaned"
    assert not w1.exists()
    assert outlines._located_record(root, "specification", "spec-stage4")["state"] == "active"

    # Once all owned integrated worktrees are cleaned, historical fast-path omits execution_resources and retains active spec.
    plans.cmd_finalize_reviewed_plan(_args(root, plan_id="plan-stage4", final_review_id="final-repair"))
    second = json.loads(capsys.readouterr().out)
    assert "execution_resources" not in second
    assert outlines._located_record(root, "specification", "spec-stage4")["state"] == "active"


def test_stopped_stage_and_superseded_group_plan_release_active_bindings(workspace: Path, capsys) -> None:
    final = _group(workspace, version=2)
    _write_peer_task(workspace)
    data = _semantic(final)
    data.update(
        stage_outcome="stopped", verdict="blocked", delivery=None,
        coverage={"planned": 2, "accepted": 1, "missing": ["task-peer"]},
        plan_identity=review_runtime.canonical_plan_tree_identity(workspace, "plan-stage5"),
        unresolved_material_defects=["Peer scope stopped"],
        reasons=["Stopped stage releases repair-free active bindings"],
    )
    _update_final(workspace, data)
    _binding(workspace, task_id="task-peer")

    # Superseded peer plan on the same stage with its own active task binding.
    rp = outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["data"]
    ph = outlines._located_record(workspace, "phase", "phase-stage5", {"plan": "plan-stage5"})["data"]
    tk = outlines._located_record(workspace, "task", "task-stage5", {"plan": "plan-stage5", "phase": "phase-stage5"})["data"]
    anchors = {"workspace_root": workspace}
    write_artifact(outlines.CATALOG_PATH, "root-plan", anchors, {**rp, "id": "plan-old", "status": "superseded"}, state="active", bindings={"source_spec": "spec-stage5"})
    write_artifact(outlines.CATALOG_PATH, "phase", anchors, {**ph, "plan_id": "plan-old"}, state="active", bindings={"plan": "plan-old"})
    write_artifact(outlines.CATALOG_PATH, "task", anchors, {**tk, "plan_id": "plan-old", "task_id": "task-stage5"} if "task_id" in tk else {**tk, "plan_id": "plan-old"}, state="active", bindings={"plan": "plan-old", "phase": "phase-stage5"})
    sup_owner = FailureOwnershipV1.create(
        ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance"),
        "binding:plan-old:task-stage5", "local_project", "task-stage5",
    )
    execution_context._persist_binding({"plan_id": "plan-old", "task_id": "task-stage5", "ownership": sup_owner.to_dict()}, workspace)

    _settle(workspace)
    capsys.readouterr()
    by_plan = {(row["plan_id"], row["task_id"]): row["ownership"]["state"] for row in execution_context._iter_task_bindings(workspace)}
    assert by_plan[("plan-stage5", "task-peer")] == "released"
    assert by_plan[("plan-old", "task-stage5")] == "active"

    # Also include a stopped lightweight stage (whose closure has no plan_id) to ensure finalize-outline handles mixed stopped stages.
    from test_orchestration_outlines import _lightweight_input, _lightweight_spec
    _lightweight_spec(workspace)
    outline_rec = outlines._located_record(workspace, "outline-specification", "outline-program")
    outline_data = copy.deepcopy(outline_rec["data"])
    light_closure = copy.deepcopy(_lightweight_input()["closure"])
    outline_data["stages"].append({
        "id": "stage-light-stopped", "title": "Light stopped", "intended_outcome": "Light",
        "source_ids": ["OUT-001"], "disposition": "omitted", "specification_id": "spec-light",
        "execution_path": "lightweight", "closure": light_closure, "reason": "Light stage stopped",
    })
    write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, anchors, outline_data, state="active", body=outline_rec["body"])

    # cmd_write_plan rejects lightweight stages before writes, and set-outline-status --status archived directs callers cleanly.
    with pytest.raises(SystemExit, match="open"):
        outlines.cmd_set_outline_status(_args(workspace, id="outline-program", status="archived"))
    _close(workspace, state="stopped")
    with pytest.raises(SystemExit, match="finalize-outline"):
        outlines.cmd_set_outline_status(_args(workspace, id="outline-program", status="archived"))

    outlines.cmd_finalize_outline(_args(workspace, id="outline-program"))
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "archived"
    by_plan_after = {(row["plan_id"], row["task_id"]): row["ownership"]["state"] for row in execution_context._iter_task_bindings(workspace)}
    assert by_plan_after[("plan-old", "task-stage5")] == "released"


def test_write_plan_refuses_lightweight_outline_stage(workspace: Path, tmp_path: Path) -> None:
    from test_orchestration_outlines import _lightweight_spec
    from test_orchestration_plans import _args as plan_args, _plan_semantics
    _write_finalization_case(workspace)
    _lightweight_spec(workspace)
    outline_doc = _outline(workspace)
    outline_doc["schema_version"] = 2
    outline_doc["stages"][0]["execution_path"] = "full"
    outline_doc["stages"].append({
        "id": "stage-light", "title": "Light", "intended_outcome": "Light",
        "source_ids": ["OUT-001"], "disposition": "selected", "specification_id": "spec-light",
        "execution_path": "lightweight", "closure": None, "reason": None,
    })
    write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace}, outline_doc, state="active", body="# Program\n")
    content = tmp_path / "plan-light.yaml"
    content.write_text(yaml.safe_dump(_plan_semantics()), encoding="utf-8")
    with pytest.raises(SystemExit, match="selected full stage"):
        plans.cmd_write_plan(plan_args(workspace, content_file=str(content), source_spec_id="spec-light"))


def test_parallel_worktrees_commit_candidate_and_settled_bookkeeping_integrated_carry(
    workspace: Path, tmp_path: Path, monkeypatch,
) -> None:
    for module in (outlines, review_runtime):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: workspace)
    w1 = workspace
    w2 = workspace / ".work-bundle/worktree-peer"
    subprocess.run(["git", "-C", str(w1), "worktree", "add", "-q", "-b", "work/peer-slice", str(w2), "HEAD"], check=True)
    (w2 / "src/peer.py").write_text("peer = True\n")
    git(w2, "add", "src/peer.py")
    git(w2, "commit", "-qm", "peer commit")
    h1 = git(w1, "rev-parse", "HEAD")
    h2 = git(w2, "rev-parse", "HEAD")

    _write_finalization_case(workspace)
    _plan_integrated_review_reference(workspace)
    data = _outline(workspace)
    data["schema_version"] = 2
    data["stages"][0]["execution_path"] = "full"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": workspace}, data, state="active", body="# Program\n")

    # Initial final review omits integrated review in input; auto-append adds it, with both shared-common-dir worktrees listed.
    old = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
    semantic = _semantic(old)
    semantic.update(
        stage_outcome="accepted", archive_ready=False,
        semantic_model_disposition={"disposition": "not-needed", "rationale": "Test fixture"},
        delivery={"reference": "src/current.py", "instructions": "Run", "observable_result": "Pass", "limitations": []},
        knowledge_return={"status": "pending", "reference": "note"},
        repository_finalization={"repositories": [
            {"repository_id": "main", "root": str(w1), "head": h1},
            {"repository_id": "main", "root": str(w2), "head": h2},
        ]},
    )
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "parallel-final.yaml", semantic)),
    ))
    _settle(workspace)

    # Settled bookkeeping update omitting the auto-appended integrated review preserves it and updates knowledge_return.
    semantic["knowledge_return"] = {"status": "completed", "reference": "notes/ok.md"}
    _update_final(workspace, semantic)
    updated = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    assert updated["knowledge_return"]["status"] == "completed"
    assert len(updated["accepted_reviews"]) == len(old["data"]["accepted_reviews"]) + 1


def test_commit_mode_stage_preflight_rejects_unreviewed_dirty_files(workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)
    _write_finalization_case(workspace)
    commit_head = git(workspace, "rev-parse", "HEAD")
    cand = execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="commit", candidate_commit=commit_head, changed_paths=["src/current.py"],
    )
    rev_path = next(workspace.rglob("*.implementation-review.yaml"))
    rev_data = yaml.safe_load(rev_path.read_text())
    rev_sem = {k: v for k, v in rev_data.items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    rev_sem.update(target=cand, reviewer={"agent_id": "rev-1"}, implementor_agent_id="worker-1")
    rev_out = review_runtime.write_implementation_review(_args(
        workspace, id=rev_data["id"], plan_id="plan-stage5", task_id="task-stage5",
        source_root=str(workspace), content_file=str(_write_yaml(workspace / ".work-bundle", "rev-commit.yaml", rev_sem)),
    ))
    acc_path = next(workspace.rglob("*.accepted-task-result.yaml"))
    acc_data = yaml.safe_load(acc_path.read_text())
    acc_sem = {k: v for k, v in acc_data.items() if k not in (review_runtime.CURRENT_STRUCTURAL_FIELDS | review_runtime.ACCEPTED_STRUCTURAL_FIELDS)}
    acc_sem["product_identity"] = {"kind": cand["kind"], "sha256": cand["sha256"]}
    acc_sem["implementation_review"] = {"id": rev_data["id"], "sha256": rev_out["digest"]}
    acc_out = review_runtime.write_accepted_task_result(_args(
        workspace, id=acc_data["id"], plan_id="plan-stage5", task_id="task-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "acc-commit.yaml", acc_sem)),
    ))
    write_artifact(outlines.CATALOG_PATH, "outline-specification", {"workspace_root": workspace}, _outline(workspace), state="active", body="# P\n")
    fin_data = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    fin_sem = {k: v for k, v in fin_data.items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    fin_sem.update(
        stage_outcome="accepted", archive_ready=False,
        semantic_model_disposition={"disposition": "not-needed", "rationale": "Test fixture"},
        delivery={"reference": "src/current.py", "instructions": "Run", "observable_result": "Ok", "limitations": []},
        candidate_identity={"kind": cand["kind"], "sha256": cand["sha256"]},
        accepted_results=[{"id": acc_data["id"], "task_id": "task-stage5", "sha256": acc_out["digest"]}],
        accepted_reviews=[{"id": rev_data["id"], "sha256": rev_out["digest"]}],
    )
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "fin-commit.yaml", fin_sem)),
    ))
    # Dirty uncommitted change must NOT be excused by commit-mode review.
    (workspace / "src/current.py").write_text("dirty uncommitted change\n")
    with pytest.raises(SystemExit, match="dirty repository"):
        _settle(workspace)
    git(workspace, "checkout", "--", "src/current.py")
    _settle(workspace)


def test_grouped_settlement_requires_verified_outline_selected_stage_and_verified_plan_spec(
    workspace: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    _group(workspace, version=2)
    anchors = {"workspace_root": workspace}

    # Draft outline or non-selected disposition rejects new grouped settlement.
    outline = copy.deepcopy(_outline(workspace))
    outline.update(schema_version=2, status="draft")
    outline["stages"][0]["execution_path"] = "full"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, outline, state="active", body="# Program\n")
    with pytest.raises(SystemExit, match="verified outline and selected stage"):
        _settle(workspace)

    outline["status"] = "verified"
    outline["stages"][0]["disposition"] = "proposed"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, outline, state="active", body="# Program\n")
    with pytest.raises(SystemExit, match="verified outline and selected stage"):
        _settle(workspace)

    # Preserve legacy v1 binding error precedence over qualification check.
    bad_v1 = copy.deepcopy(_outline(workspace))
    bad_v1["status"] = "draft"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, bad_v1, state="active", body="# Program\n")
    fin_rec = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
    fin_data = dict(fin_rec["data"])
    fin_data["stage_binding"] = {"outline_id": "outline-program", "stage_id": "stage-other"}
    write_artifact(review_runtime.CURRENT_CATALOG, "final-workflow-review", anchors, fin_data, state="active", bindings={"plan": "plan-stage5"})
    with pytest.raises(SystemExit, match="exact active open outline association"):
        _settle(workspace)

    # Restore valid final binding and outline, then verify draft spec fails grouped settlement.
    fin_data["stage_binding"] = {"outline_id": "outline-program", "stage_id": "stage-first"}
    write_artifact(review_runtime.CURRENT_CATALOG, "final-workflow-review", anchors, fin_data, state="active", bindings={"plan": "plan-stage5"})
    outline["stages"][0]["disposition"] = "selected"
    write_artifact(outlines.CATALOG_PATH, "outline-specification", anchors, outline, state="active", body="# Program\n")

    spec_rec = read_artifact(review_runtime.CURRENT_CATALOG, "specification", anchors, identity="spec-stage5", state="active")
    spec_draft = dict(spec_rec["data"])
    spec_draft["status"] = "draft"
    write_artifact(review_runtime.CURRENT_CATALOG, "specification", anchors, spec_draft, state="active", body=str(spec_rec["body"]))
    with pytest.raises(SystemExit, match="verified source specification"):
        _settle(workspace)

    # Re-qualifying spec allows clean settlement; historical settled retry keeps working.
    spec_draft["status"] = "verified"
    write_artifact(review_runtime.CURRENT_CATALOG, "specification", anchors, spec_draft, state="active", body=str(spec_rec["body"]))
    _settle(workspace)
    capsys.readouterr()


