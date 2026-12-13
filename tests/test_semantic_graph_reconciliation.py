"""Regressions for workspace typed-semantic graph reconciliation and disposition contracts."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context
from test_orchestration_plans import _args, _write_yaml
from test_orchestration_stage5_current_path import (
    CATALOG as CURRENT_CATALOG,
    _write_finalization_case,
    workspace,
)
from test_orchestration_stage_lifecycle import _group, _semantic
from test_semantic_flow_authority import (
    CATALOG as FLOW_CATALOG,
    LEGACY_CATALOG_V16,
    flow_spec,
    spec_input,
    write_spec,
)
from test_semantic_flow_contracts import validate
from test_semantic_models import example, invoke, write_model
from artifact_store import read_artifact, write_artifact
from dispatcher import build_parser
import outlines
import plans
import review_runtime
import scaffolds
import semantic_models
import specs


@pytest.fixture(autouse=True)
def _bind_test_workspace(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if "workspace" not in request.fixturenames:
        return
    root = request.getfixturevalue("workspace")
    for module in (specs, plans, outlines, review_runtime, scaffolds):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args, _root=root: _root, raising=False)
        if hasattr(module, "resolve_working_workspace"):
            monkeypatch.setattr(module, "resolve_working_workspace", lambda _root: None)
        if hasattr(module, "rel"):
            monkeypatch.setattr(module, "rel", lambda path, _args, _root=root: Path(path).relative_to(_root).as_posix() if Path(path).is_relative_to(_root) else str(path))


def test_scaffolds_expose_semantic_model_disposition_fields(workspace, monkeypatch):
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: workspace)
    _write_finalization_case(workspace)

    spec_shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "specification-v4",
    ]))
    assert "semantic_model_disposition" in spec_shell["semantic_input"]

    final_shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "final-workflow-review-v3",
        "--plan-id", "plan-stage5", "--id", "final-check",
    ]))
    assert "semantic_model_disposition" in final_shell["semantic_input"]

    light_shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "task-plan-v4",
    ]))
    assert "semantic_model_disposition" not in light_shell["semantic_input"]
    assert "semantic_model_disposition" in light_shell["optional_semantic_fields"]

    acc_shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "accepted-task-result-v4",
        "--plan-id", "plan-stage5", "--task-id", "task-stage5",
    ]))
    assert "semantic_model_disposition" not in acc_shell["semantic_input"]
    assert "semantic_model_disposition" in acc_shell["optional_semantic_fields"]


def test_write_spec_v3_requires_semantic_model_disposition_and_accepts_all_dispositions(workspace, tmp_path):
    missing = flow_spec()
    missing.pop("semantic_model_disposition", None)
    missing_path = spec_input(tmp_path / "missing-disp.yaml", missing)
    with pytest.raises(SystemExit, match="semantic_model_disposition"):
        write_spec(workspace, missing_path, missing)
    assert not (workspace / ".work-bundle/orchestration/spec/active/spec-ordering.spec.yaml").exists()

    for idx, disp in enumerate(("not-needed", "required", "amended", "blocked"), start=1):
        data = flow_spec()
        data["id"] = f"spec-disp-{idx}"
        data["semantic_model_disposition"] = {
            "disposition": disp,
            "rationale": f"Verified rationale for {disp}",
            "model_id": "model-ordering",
            "affected_node_ids": ["entity-intake"],
        }
        stored = write_spec(workspace, spec_input(tmp_path / f"disp-{idx}.yaml", data), data)
        assert stored["data"]["semantic_model_disposition"]["disposition"] == disp

    md_content = tmp_path / "legacy-v1.md"
    md_content.write_text(
        "---\nproject: demo\nsource_knowledge: []\nrelated_handoffs: []\ntags: []\n"
        "execution_workspace:\n  isolation: existing\n  profile: default\n  cleanup: manual\n---\n"
        "# Legacy spec\n\n- REQ-001: Retired Markdown write input.\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="retired"):
        specs.cmd_write_spec(_args(
            workspace, id="spec-legacy-md", title="Legacy Markdown", purpose="Verify retired Markdown write",
            component="orch", version="1", status="draft", content_file=str(md_content),
        ))
    assert not (workspace / ".work-bundle/orchestration/spec/active/spec-legacy-md.spec.md").exists()


def test_write_final_workflow_review_requires_semantic_model_disposition(workspace, tmp_path):
    _write_finalization_case(workspace)
    old = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
    missing = {k: v for k, v in old["data"].items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    missing.update(stage_outcome=None, delivery=None)
    missing.pop("semantic_model_disposition", None)
    with pytest.raises(SystemExit, match="semantic_model_disposition"):
        review_runtime.write_final_workflow_review(_args(
            workspace, id="final-missing-disp", plan_id="plan-stage5",
            content_file=str(_write_yaml(tmp_path / "missing-final.yaml", missing)),
        ))

    valid = {
        **missing,
        "semantic_model_disposition": {
            "disposition": "amended",
            "rationale": "Amended model-ordering after stage completion",
            "model_id": "model-ordering",
            "affected_node_ids": ["entity-intake"],
        },
    }
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-valid-disp", plan_id="plan-stage5",
        content_file=str(_write_yaml(tmp_path / "valid-final.yaml", valid)),
    ))
    stored = review_runtime._reference(_args(workspace), "final-workflow-review", "final-valid-disp", {"plan": "plan-stage5"})
    assert stored["data"]["semantic_model_disposition"]["disposition"] == "amended"


def test_historical_spec_v3_and_final_review_v2_without_disposition_stay_readable_and_finalizable(workspace):
    _write_finalization_case(workspace)
    # Historical specification-v3 (no semantic_model_disposition) written directly as pre-guard artifact
    # stays readable and archivable without silent rewrite.
    hist_spec = flow_spec()
    hist_spec["schema_version"] = 2
    hist_spec["id"] = "spec-hist-v3"
    hist_spec.pop("semantic_model_disposition", None)
    hist_spec["status"] = "verified"
    hist_spec["date_created"] = "2026-11-15"
    hist_spec["last_updated"] = "2026-11-15"
    write_artifact(LEGACY_CATALOG_V16, "specification", {"workspace_root": workspace}, hist_spec, state="active")
    assert read_artifact(FLOW_CATALOG, "specification", {"workspace_root": workspace}, identity="spec-hist-v3", state="active")["data"]["status"] == "verified"
    specs.cmd_set_spec_status(_args(workspace, id="spec-hist-v3", status="archived"))
    archived_spec = read_artifact(FLOW_CATALOG, "specification", {"workspace_root": workspace}, identity="spec-hist-v3", state="archived")
    assert archived_spec["data"]["schema_version"] == 2
    assert "semantic_model_disposition" not in archived_spec["data"]

    # Historical final-workflow-review-v2 (no semantic_model_disposition) remains finalizable.
    old = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    hist_final = {
        **old,
        "schema_version": 2,
        "stage_binding": None,
        "stage_outcome": None,
        "delivery": None,
    }
    hist_final.pop("semantic_model_disposition", None)
    write_artifact(CURRENT_CATALOG, "final-workflow-review", {"workspace_root": workspace},
                   hist_final, state="active", bindings={"plan": "plan-stage5"})
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    archived = read_artifact(CURRENT_CATALOG, "final-workflow-review", {"workspace_root": workspace},
                             identity="final-stage5", state="archived", bindings={"plan": "plan-stage5"})
    assert archived["data"]["schema_version"] == 2
    assert "semantic_model_disposition" not in archived["data"]


@pytest.mark.parametrize("grouped", [False, True])
def test_finalize_reviewed_plan_emits_pending_semantic_model_observation_when_required(
    workspace: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, grouped: bool,
) -> None:
    if grouped:
        monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)
        final = _group(workspace, version=2)
        sem = _semantic(final)
    else:
        _write_finalization_case(workspace)
        old = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})
        sem = {k: v for k, v in old["data"].items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
        sem.update(stage_outcome=None, delivery=None)
    sem["semantic_model_disposition"] = {
        "disposition": "required",
        "rationale": "Stage changed component contracts; reconcile model before closure.",
        "model_id": "model-work-bundle",
        "affected_node_ids": ["entity-intake"],
    }
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle/req-final.yaml", sem)),
    ))
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    output = json.loads(capsys.readouterr().out)
    assert output["semantic_model_observation"] == {
        "status": "pending",
        "disposition": "required",
        "model_id": "model-work-bundle",
        "message": "Semantic model reconciliation was marked required and not yet amended; reconcile via orch.py amend-semantic-model.",
    }


def test_finalize_reviewed_plan_falls_back_to_spec_disposition_and_omits_when_amended(
    workspace: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    spec_data = flow_spec()
    spec_data["id"] = "spec-stage5"
    spec_data["status"] = "verified"
    spec_data["semantic_model_disposition"] = {
        "disposition": "required",
        "rationale": "Spec requires model reconciliation.",
        "model_id": "model-work-bundle",
    }
    # Replace active Markdown spec with YAML specification-v3 marking required
    spec_data["obligations"] = [
        {"id": "REQ-009", "kind": "requirement", "text": "Stage 5 requirement"},
        {"id": "DEC-001", "kind": "decision", "text": "Stage 5 decision"},
    ]
    for view_key in ("business_flow", "implementation_flow"):
        for node in spec_data[view_key]["nodes"]:
            node.pop("obligation_ids", None)
            for io in [*node.get("inputs", []), *node.get("outputs", [])]:
                io.pop("obligation_ids", None)
        for rel in spec_data[view_key].get("relations", []):
            rel.pop("obligation_ids", None)
        for gap in spec_data[view_key].get("gaps", []):
            gap.pop("obligation_ids", None)
    (workspace / ".work-bundle/orchestration/spec/active/spec-stage5.spec.md").unlink()
    write_artifact(FLOW_CATALOG, "specification", {"workspace_root": workspace}, spec_data, state="active")

    # Refresh accepted-stage5 authority_identity & plan_identity to bind the replaced spec-stage5 cleanly
    acc = read_artifact(CURRENT_CATALOG, "accepted-task-result", {"workspace_root": workspace},
                        identity="accepted-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})["data"]
    acc["schema_version"] = 2
    acc["authority_identity"] = review_runtime.canonical_task_authority_identity(workspace, "plan-stage5", "task-stage5")
    acc_written = write_artifact(CURRENT_CATALOG, "accepted-task-result", {"workspace_root": workspace},
                                 acc, state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})

    # Case A: Historical final review omits semantic_model_disposition -> falls back to spec disposition
    old = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    hist_final = {
        **old,
        "schema_version": 2,
        "plan_identity": review_runtime.canonical_plan_tree_identity(workspace, "plan-stage5", finalization=True),
        "accepted_results": [{"id": "accepted-stage5", "task_id": "task-stage5", "sha256": acc_written["digest"]}],
        "stage_binding": None,
        "stage_outcome": None,
        "delivery": None,
    }
    hist_final.pop("semantic_model_disposition", None)
    write_artifact(CURRENT_CATALOG, "final-workflow-review", {"workspace_root": workspace},
                   hist_final, state="active", bindings={"plan": "plan-stage5"})
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    out_req = json.loads(capsys.readouterr().out)
    assert out_req["semantic_model_observation"]["disposition"] == "required"


def test_finalize_reviewed_plan_omits_semantic_model_observation_when_amended(
    workspace: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    old2 = review_runtime._reference(_args(workspace), "final-workflow-review", "final-stage5", {"plan": "plan-stage5"})["data"]
    sem2 = {k: v for k, v in old2.items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    sem2.update(
        stage_outcome=None, delivery=None,
        semantic_model_disposition={
            "disposition": "amended",
            "rationale": "Already reconciled via amend-semantic-model.",
            "model_id": "model-work-bundle",
        },
    )
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle/amended-final.yaml", sem2)),
    ))
    capsys.readouterr()
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    out_amended = json.loads(capsys.readouterr().out)
    assert "semantic_model_observation" not in out_amended


def test_basis_repository_revisions_validates_amends_and_projects(tmp_path, example, capsys):
    bad = {key: value for key, value in example["model"].items() if key not in semantic_models.STRUCTURAL_FIELDS}
    bad = copy.deepcopy(bad)
    bad["basis"]["repository_revisions"] = {"orders": "not-a-hex-sha!"}
    with pytest.raises(SystemExit):
        write_model(tmp_path, example, semantic=bad)

    good = copy.deepcopy(example)
    revs = {"orders": "abcdef1234567", "fulfillment": "0123456789abcdef"}
    good["model"]["basis"]["repository_revisions"] = revs
    write_model(tmp_path, good)
    capsys.readouterr()

    stored = semantic_models.read_model_record(tmp_path, "model-ordering")
    assert stored["data"]["basis"]["repository_revisions"] == revs

    new_revs = {"orders": "1111111111111111111111111111111111111111", "fulfillment": "2222222"}
    new_basis = copy.deepcopy(stored["data"]["basis"])
    new_basis["repository_revisions"] = new_revs
    amend_file = tmp_path / "amend-basis.yaml"
    amend_file.write_text(yaml.safe_dump({"basis": new_basis}))
    invoke(tmp_path, "amend-semantic-model", "--id", "model-ordering",
           "--expected-digest", stored["digest"], "--content-file", str(amend_file))
    capsys.readouterr()

    invoke(tmp_path, "read-semantic-model", "--id", "model-ordering", "--scope", "roots")
    proj = json.loads(capsys.readouterr().out)
    validate("semantic-projection-v2", proj)
    assert proj["basis"]["repository_revisions"] == new_revs
