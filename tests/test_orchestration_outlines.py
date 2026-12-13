"""Outline contracts, exact ordinary-spec membership and retained archive effects."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = ROOT / "scripts/orchestration"
loaded_core = sys.modules.get("core")
loaded_core_path = Path(getattr(loaded_core, "__file__", "")) if loaded_core is not None else None
if loaded_core_path is not None and ORCHESTRATION not in loaded_core_path.parents:
    sys.modules.pop("core", None)
sys.path.insert(0, str(ORCHESTRATION))
import artifact_store as store
import dispatcher
import scaffolds
import outlines
import plans
import specs
from test_orchestration_stage5_current_path import _write_finalization_case, workspace


def _lightweight_spec(root):
    specification = {
        "artifact_type": "specification", "schema_version": 3, "id": "spec-light",
        "title": "Bounded stage", "project": "test", "status": "verified",
        "date_created": "2026-10-10", "last_updated": "2026-10-10",
        "purpose": "A bounded observable change", "component": "test", "version": "1",
        "source_knowledge": [], "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "A bounded observable change",
        "requirement_breakdown": ["Deliver bounded change"],
        "truth_basis": {
            "purpose": "A bounded observable change",
            "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"],
            "expected_delta": ["Bounded change delivered"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
        "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Deliver bounded change."}],
        "business_flow": {
            "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
            "nodes": [{"id": "bf-light", "title": "Entry", "summary": "Entry", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-light", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-light"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
    }
    store.write_artifact(outlines.CATALOG_PATH, "specification", {"workspace_root": root},
                         specification, state="active", body=None)


def _lightweight_group(root):
    data = outline(schema_version=4, status="verified")
    data["stages"][0].update(specification_id="spec-light", disposition="selected",
                             execution_path="lightweight")
    _lightweight_spec(root)
    store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": root},
                         data, state="active", body=None)
    return outlines._located_record(root, outlines.FAMILY, data["id"])


def _lightweight_input():
    return {
        "outcome": "accepted", "reason": None,
        "closure": {
            "summary": "The bounded feature is ready.",
            "delivery": {"reference": "src/current.py", "instructions": "Run the product",
                         "observable_result": "Current feature works", "limitations": ["Not published"]},
            "validation_outcomes": [
                {"id": "unit", "result": "passed", "summary": "Relevant tests passed"},
                {"id": "optional", "result": "not-run", "summary": "Not relevant to current scope"},
            ],
            "knowledge_disposition": {"action": "update", "reason": "Owned follow-up pending permission"},
        },
    }


def _settle_lightweight(root, monkeypatch, semantic=None, *, stage_id="stage-first"):
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: root)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    content = root / ".work-bundle/runtime/lightweight-input.yaml"
    content.parent.mkdir(parents=True, exist_ok=True)
    content.write_text(yaml.safe_dump(semantic or _lightweight_input()), encoding="utf-8")
    args = dispatcher.build_parser().parse_args([
        "settle-lightweight-stage", "--outline-id", "outline-program",
        "--stage-id", stage_id, "--content-file", str(content),
    ])
    args.func(args)


def test_lightweight_stage_settlement_is_inline_and_retryable(workspace, monkeypatch, capsys):
    record = _lightweight_group(workspace)
    runtime_plan = workspace / ".work-bundle/runtime/dev-plans/stage.md"
    runtime_plan.parent.mkdir(parents=True, exist_ok=True)
    runtime_plan.write_text("# Bounded plan\n", encoding="utf-8")
    (workspace / "src/current.py").write_text("print('uncommitted feature')\n")
    import subprocess
    head = subprocess.check_output(["git", "-C", str(workspace), "rev-parse", "HEAD"])
    _settle_lightweight(workspace, monkeypatch)
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "settled-retained"
    data = store.read_yaml_mapping(Path(record["path"]))
    assert data["status"] == "verified"
    assert data["stages"][0]["disposition"] == "accepted"
    assert data["stages"][0]["closure"] == _lightweight_input()["closure"]
    assert not list(workspace.rglob("*.plan.yaml"))
    assert not list(workspace.rglob("*.implementation-review.yaml"))
    assert not list(workspace.rglob("*.final-workflow-review.yaml"))
    assert not list(workspace.rglob("*.executor-result.yaml"))
    assert not list(workspace.rglob("*.accepted-task-result.yaml"))
    before = Path(record["path"]).read_bytes()
    runtime_plan.unlink()
    _settle_lightweight(workspace, monkeypatch)
    assert json.loads(capsys.readouterr().out)["write_effect"] == "unchanged"
    assert Path(record["path"]).read_bytes() == before
    assert subprocess.check_output(["git", "-C", str(workspace), "rev-parse", "HEAD"]) == head


def test_v2_outline_scaffold_is_explicit_and_v1_payload_stays_supported(workspace, monkeypatch):
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda args: workspace)
    parser = dispatcher.build_parser()
    alias = scaffolds.build_scaffold(parser.parse_args(["scaffold", "--family", "outline-specification"]))
    explicit = scaffolds.build_scaffold(parser.parse_args(["scaffold", "--family", "outline-specification-v4"]))
    assert "schema_version" not in alias["invocation_inputs"]
    assert "schema_version" not in explicit["invocation_inputs"]
    assert explicit["writer_command"] == alias["writer_command"] == "write-outline"
    assert alias["semantic_input"] == explicit["semantic_input"]
    write(workspace, outline())
    assert outlines._located_record(workspace, outlines.FAMILY, "outline-program")["data"]["schema_version"] == 1


@pytest.mark.parametrize("damage", ["delivery", "full-closure", "unknown-field", "outcome", "stopped-reason"])
def test_lightweight_settlement_rejects_invalid_input_before_write(workspace, monkeypatch, damage):
    record = _lightweight_group(workspace)
    semantic = _lightweight_input()
    if damage == "delivery":
        semantic["closure"]["delivery"] = None
    elif damage == "full-closure":
        semantic["closure"] = {"plan_id": "plan-phantom", "final_review": {"id": "final-phantom", "sha256": "a" * 64}}
    elif damage == "unknown-field":
        semantic["review_receipt"] = "not-authority"
    elif damage == "outcome":
        semantic["outcome"] = "almost-accepted"
    else:
        semantic["outcome"] = "stopped"
    before = Path(record["path"]).read_bytes()
    with pytest.raises(SystemExit):
        _settle_lightweight(workspace, monkeypatch, semantic)
    assert Path(record["path"]).read_bytes() == before


def test_lightweight_stopping_and_reopening_preserve_other_rows(workspace, monkeypatch, capsys):
    record = _lightweight_group(workspace)
    data = record["data"]
    future = {**data["stages"][0], "id": "stage-future", "disposition": "proposed",
              "specification_id": None, "execution_path": None}
    data["stages"].append(future)
    store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                         data, state="active", body=None)
    semantic = _lightweight_input()
    semantic.update(outcome="stopped", reason="Current outcome cannot be completed")
    semantic["closure"]["delivery"] = None
    semantic["closure"]["validation_outcomes"][0]["result"] = "blocked"
    _settle_lightweight(workspace, monkeypatch, semantic)
    capsys.readouterr()
    current = outlines._located_record(workspace, outlines.FAMILY, "outline-program")
    assert current["data"]["stages"][0]["disposition"] == "omitted"
    assert current["data"]["stages"][1] == future
    reopened = copy.deepcopy(current["data"])
    reopened["stages"][0].update(disposition="selected", closure=None, reason=None)
    store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                         reopened, state="active", body=None)
    _settle_lightweight(workspace, monkeypatch)
    assert outlines._located_record(workspace, outlines.FAMILY, "outline-program")["data"]["stages"][1] == future


def test_lightweight_acceptance_records_failed_optional_observation(workspace, monkeypatch):
    record = _lightweight_group(workspace)
    semantic = _lightweight_input()
    semantic["closure"]["validation_outcomes"][1].update(result="failed", summary="Optional diagnostic failed")
    _settle_lightweight(workspace, monkeypatch, semantic)
    assert store.read_yaml_mapping(Path(record["path"]))["stages"][0]["disposition"] == "accepted"


def test_lightweight_settlement_checks_live_full_ownership(workspace, monkeypatch):
    record = _lightweight_group(workspace)
    fixture_tree(workspace)
    plan = outlines._located_record(workspace, "root-plan", "plan-stage5", {"source_spec": "spec-stage5"})["data"]
    plan = {**plan, "id": "plan-light", "source_spec_id": "spec-light"}
    store.write_artifact(outlines.CATALOG_PATH, "root-plan", {"workspace_root": workspace}, plan,
                         state="active", bindings={"source_spec": "spec-light"})
    from completion_provenance import FailureOwnershipV1, ManagedProvenanceStore
    import execution_context
    owner = FailureOwnershipV1.create(
        ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance"),
        "binding:plan-light:task-light", "local_project", "task-light",
    )
    execution_context._persist_binding({"plan_id": "plan-light", "task_id": "task-light",
                                        "ownership": owner.to_dict()}, workspace)
    before = Path(record["path"]).read_bytes()
    with pytest.raises(SystemExit, match="live full execution"):
        _settle_lightweight(workspace, monkeypatch)
    assert Path(record["path"]).read_bytes() == before


def test_lightweight_settlement_reports_applied_target_and_stale_index(workspace, monkeypatch, capsys):
    record = _lightweight_group(workspace)
    def fail_index(*args):
        raise store.ArtifactError("Unrelated sibling is invalid", [{"code": "schema.validation", "path": "sibling"}])
    monkeypatch.setattr(store, "rebuild_index", fail_index)
    _settle_lightweight(workspace, monkeypatch)
    outcome = json.loads(capsys.readouterr().out)
    assert outcome["write_effect"] == "applied"
    assert outcome["index_effect"] == "stale"
    assert store.read_yaml_mapping(Path(record["path"]))["stages"][0]["disposition"] == "accepted"

CONTRACT_DIR = ROOT / "references/assets/orchestration/contract"
LEGACY_DIR = CONTRACT_DIR / "legacy"
CATALOG = LEGACY_DIR / "artifact-family-catalog-v8.yaml"
OLD_CATALOG = LEGACY_DIR / "artifact-family-catalog-v7.yaml"


@pytest.fixture(autouse=True)
def initialized_workspace(workspace):
    return workspace


def outline(**changes):
    data = {
        "artifact_type": "outline-specification", "schema_version": 1,
        "id": "outline-program", "project": "test", "title": "Program",
        "purpose": "Observe the first slice and refine later work", "status": "draft",
        "date_created": "2026-10-09", "last_updated": "2026-10-09",
        "source_knowledge": [], "outcomes": [{"id": "OUT-001", "statement": "Usable slice"}],
        "boundaries": [{"id": "CON-001", "statement": "No GUI changes"}],
        "stages": [{"id": "stage-first", "title": "First", "intended_outcome": "Usable slice",
                    "source_ids": ["OUT-001", "CON-001"], "disposition": "proposed",
                    "specification_id": "spec-stage5", "closure": None, "reason": None}],
        "completion": {"state": "open", "summary": None},
    }
    data.update(changes)
    return data


def write(root, data):
    return store.write_artifact(CATALOG, "outline-specification", {"workspace_root": root},
                                data, state="active", body="# Rationale\nFuture work is provisional.")


def fixture_tree(root):
    _write_finalization_case(root)


def test_catalog_release_preserves_existing_policies():
    old = store.load_catalog(OLD_CATALOG)
    new = store.load_catalog(CATALOG)
    assert new["catalog_id"] == "artifact-family-catalog-v8"
    for policy in old["families"]:
        actual = store.family_policy(new, policy["name"])
        if policy["name"] != "artifact-family-catalog":
            assert actual == policy
    assert store.family_policy(new, "final-workflow-review")["schema"]["id"] == "final-workflow-review-v1"


def test_bootstrap_round_trip_and_ordinary_spec_schema(tmp_path):
    result = write(tmp_path, outline())
    read = store.read_artifact(CATALOG, "outline-specification", {"workspace_root": tmp_path},
                               identity="outline-program", state="active")
    assert read["data"] == outline()
    assert result["index_effect"] == "rebuilt"
    fixture_tree(tmp_path)
    data = outline(status="verified")
    data["stages"][0]["disposition"] = "selected"
    write(tmp_path, data)
    spec = store.read_artifact(OLD_CATALOG, "specification", {"workspace_root": tmp_path},
                               identity="spec-stage5", state="active")
    assert "stage_binding" not in spec["data"]
    from artifact_inputs import _resolve_spec_paths
    assert _resolve_spec_paths(tmp_path, {}, {"source_spec_id": "spec-stage5"}) == [Path(spec["path"])]


@pytest.mark.parametrize("damage", ["schema", "stage-id", "source-id", "source-kind", "unknown-source",
                                      "spec-duplicate", "missing-selected", "closed-selected", "date"])
def test_invalid_outline_rejected_before_mutation(tmp_path, damage):
    data = outline()
    if damage == "schema":
        data["tasks"] = []
    elif damage == "stage-id":
        data["stages"].append(copy.deepcopy(data["stages"][0]))
    elif damage == "source-id":
        data["outcomes"].append(copy.deepcopy(data["outcomes"][0]))
    elif damage == "source-kind":
        data["boundaries"][0]["id"] = "OUT-002"
    elif damage == "unknown-source":
        data["stages"][0]["source_ids"] = ["OUT-999"]
    elif damage == "spec-duplicate":
        other = copy.deepcopy(data["stages"][0]); other["id"] = "stage-later"
        data["stages"].append(other)
    elif damage == "missing-selected":
        data["stages"][0]["disposition"] = "selected"
    elif damage == "date":
        data["date_created"] = "not-a-date"
    else:
        data["stages"][0]["disposition"] = "selected"
        data["completion"] = {"state": "completed", "summary": "Done"}
    with pytest.raises(SystemExit):
        write(tmp_path, data)
    assert not list(tmp_path.rglob("*.outline.md"))


def test_verified_outline_retains_missing_future_reservation(workspace):
    def write_current(data):
        return store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                                    data, state="active", body=None)

    fixture_tree(workspace)
    data = outline(schema_version=4, status="verified")
    data["stages"][0]["disposition"] = "selected"
    data["stages"][0]["execution_path"] = "full"
    future = {**data["stages"][0], "id": "stage-future", "specification_id": "spec-future",
              "disposition": "proposed", "execution_path": None}
    data["stages"].append(future)
    written = write_current(data)
    before = Path(written["path"]).read_bytes()
    assert outlines.specification_association(workspace, "spec-future")["stage"]["disposition"] == "proposed"
    future["disposition"] = "selected"
    future["execution_path"] = "full"
    with pytest.raises(SystemExit, match="does not resolve"):
        write_current(data)
    assert Path(written["path"]).read_bytes() == before
    duplicate = copy.deepcopy(data)
    duplicate["stages"][1]["specification_id"] = "spec-stage5"
    with pytest.raises(SystemExit, match="Duplicate outline specification"):
        write_current(duplicate)
    assert Path(written["path"]).read_bytes() == before


def test_duplicate_association_project_and_identity_collisions(tmp_path):
    write(tmp_path, outline())
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(SystemExit, match="association"):
        write(tmp_path, outline(id="outline-other"))
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    fixture_tree(tmp_path)
    with pytest.raises(SystemExit, match="project"):
        write(tmp_path, outline(project="different"))
    with pytest.raises(SystemExit, match="identity"):
        write(tmp_path, outline(id="../escape"))


@pytest.mark.parametrize("family", ["specification", "root-plan", "phase", "task", "executor-result",
                                    "implementation-review", "accepted-task-result", "final-workflow-review"])
def test_shared_retention_guard_covers_old_catalog_calls(tmp_path, family):
    fixture_tree(tmp_path)
    data = outline(); data["stages"][0]["disposition"] = "selected"
    write(tmp_path, data)
    policy = store.family_policy(store.load_catalog(OLD_CATALOG), family)
    path = next(tmp_path.glob(store._candidate_pattern(policy, "active")))
    item = store.read_markdown_artifact(path)[0] if family == "specification" else store.read_yaml_mapping(path)
    bindings = {b["name"]: item[b["field"]] for b in policy["relationships"]["bindings"] if item.get(b["field"]) is not None}
    before = path.read_bytes()
    with pytest.raises(SystemExit, match="outline.*open"):
        store.transition_artifact(OLD_CATALOG, family, {"workspace_root": tmp_path}, identity=item["id"],
                                   current_state="active", target_state="archived", bindings=bindings)
    assert path.read_bytes() == before
    assert not store.canonical_artifact_path(policy, {"workspace_root": tmp_path}, identity=item["id"],
                                            state="archived", bindings=bindings).exists()


def test_unrelated_malformed_outline_does_not_block_ordinary_archive(tmp_path):
    fixture_tree(tmp_path)
    stray = tmp_path / ".work-bundle/orchestration/outline/active/outline-stray.outline.md"
    stray.parent.mkdir(parents=True)
    stray.write_text("---\n[invalid\n---\n")
    store.transition_artifact(OLD_CATALOG, "root-plan", {"workspace_root": tmp_path},
                              identity="plan-stage5", current_state="active", target_state="archived",
                              bindings={"source_spec": "spec-stage5"})
    result = store.transition_artifact(OLD_CATALOG, "specification", {"workspace_root": tmp_path},
                                      identity="spec-stage5", current_state="active", target_state="archived")
    assert Path(result["path"]).is_file()


def test_schema_future_final_v2_preserves_v1_and_requires_stage_delivery(tmp_path):
    fixture_tree(tmp_path)
    path = next(tmp_path.rglob("*.final-workflow-review.yaml"))
    v1 = store.read_yaml_mapping(path)
    schema = json.loads((CONTRACT_DIR / "final-workflow-review-v2.schema.json").read_text())
    validator = jsonschema.Draft202012Validator(schema)
    validator.validate(v1)
    v2 = {**v1, "schema_version": 2, "stage_binding": None, "stage_outcome": None, "delivery": None}
    validator.validate(v2)
    v2.update(stage_binding={"outline_id": "outline-program", "stage_id": "stage-first"},
              stage_outcome="accepted", archive_ready=False)
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(v2)
    v2["delivery"] = {"reference": "src/product", "instructions": "Run the ordinary product",
                       "observable_result": "Usable slice", "limitations": ["Later work pending"]}
    validator.validate(v2)
    v2["stage_outcome"] = "stopped"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(v2)
    v2.update(verdict="blocked", delivery=None)
    validator.validate(v2)


def test_outline_scaffold_and_public_routes_are_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda args: tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    args = dispatcher.build_parser().parse_args(["scaffold", "--family", "outline-specification-v4",
                                                "--id", "outline-program", "--title", "Program",
                                                "--purpose", "Outcome", "--status", "draft"])
    shell = scaffolds.build_scaffold(args)
    assert shell["writer_command"] == "write-outline"
    assert set(shell["semantic_input"]) == {"project", "source_knowledge", "outcomes", "boundaries", "stages", "completion"}
    assert shell["semantic_format"] == "yaml"
    assert "semantic_body" not in shell
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    for command in ("list-outlines", "index-outlines", "read-outline", "set-outline-status"):
        argv = [command] + (["--id", "outline-program"] if command in {"read-outline", "set-outline-status"} else [])
        if command == "set-outline-status": argv += ["--status", "verified"]
        assert callable(dispatcher.build_parser().parse_args(argv).func)


def test_null_only_open_outline_cannot_archive(tmp_path):
    data = outline(); data["stages"][0]["specification_id"] = None
    write(tmp_path, data)
    before = (tmp_path / ".work-bundle/orchestration/outline/active/outline-program.outline.md").read_bytes()
    with pytest.raises(SystemExit, match="outline.*open"):
        store.transition_artifact(CATALOG, "outline-specification", {"workspace_root": tmp_path},
                                   identity=data["id"], current_state="active", target_state="archived")
    assert (tmp_path / ".work-bundle/orchestration/outline/active/outline-program.outline.md").read_bytes() == before


def test_grouped_finalizer_rejects_legacy_record_without_stage_binding_before_release(tmp_path, monkeypatch):
    fixture_tree(tmp_path)
    data = outline(); data["stages"][0]["disposition"] = "selected"
    write(tmp_path, data)
    final = store.read_yaml_mapping(next(tmp_path.rglob("*.final-workflow-review.yaml")))
    assert final["schema_version"] == 1
    assert "stage_binding" not in final
    # The ordinary fixture resolves plans/reviews into this temporary workspace;
    # its grouped settlement adapter must use the same explicit test boundary.
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: tmp_path)
    called = []
    monkeypatch.setattr(plans, "_release_plan_bindings", lambda *args: called.append("release"))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(store.ArtifactError, match="requires its exact active open outline association") as raised:
        plans.cmd_finalize_reviewed_plan(argparse.Namespace(plan_id="plan-stage5", final_review_id="final-stage5",
                                                           workspace_root=str(tmp_path), project_root=None))
    assert raised.value.diagnostic["code"] == "outline.settlement-binding"
    assert called == []
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_ordinary_spec_write_checks_reserved_project_before_mutation(tmp_path):
    fixture_tree(tmp_path)
    write(tmp_path, outline())
    path = tmp_path / ".work-bundle/orchestration/spec/active/spec-stage5.spec.md"
    data, body = store.read_markdown_artifact(path)
    before = path.read_bytes()
    with pytest.raises(SystemExit, match="project"):
        store.write_artifact(OLD_CATALOG, "specification", {"workspace_root": tmp_path},
                              {**data, "project": "another-workspace"}, state="active", body=body)
    assert path.read_bytes() == before


@pytest.mark.parametrize("damage", [None, "digest", "stage", "specification", "plan", "outcome"])
def test_exact_accepted_closure_reader(tmp_path, damage):
    fixture_tree(tmp_path)
    final_path = next(tmp_path.rglob("*.final-workflow-review.yaml"))
    final = store.read_yaml_mapping(final_path)
    final.update(schema_version=2, stage_binding={"outline_id": "outline-program", "stage_id": "stage-first"},
                 stage_outcome="accepted", archive_ready=False,
                 delivery={"reference": "src/current.py", "instructions": "Run the product",
                           "observable_result": "Usable slice", "limitations": []})
    if damage == "stage": final["stage_binding"]["stage_id"] = "stage-wrong"
    if damage == "specification": final["specification_id"] = "spec-other"
    if damage == "plan": final["plan_identity"]["id"] = "plan-other"
    if damage == "outcome": final.update(stage_outcome="stopped", verdict="blocked", delivery=None)
    # Construct the terminal record directly to isolate exact closure-reader
    # checks from the current v2 producer and grouped settlement behavior.
    final_path.write_text(yaml.safe_dump(final), encoding="utf-8")
    import hashlib
    digest = hashlib.sha256(final_path.read_bytes()).hexdigest()
    data = outline(status="verified")
    data["stages"][0].update(disposition="accepted", closure={"plan_id": "plan-stage5",
        "final_review": {"id": "final-stage5", "sha256": "f" * 64 if damage == "digest" else digest}})
    if damage:
        with pytest.raises(SystemExit, match="closure"):
            write(tmp_path, data)
        assert not list(tmp_path.rglob("*.outline.md"))
    else:
        write(tmp_path, data)
        assert outlines.specification_association(tmp_path, "spec-stage5")["stage"]["closure"]["final_review"]["sha256"] == digest


def test_outline_writer_status_repair_and_stale_index(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: tmp_path)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(tmp_path).as_posix())
    monkeypatch.setattr(specs, "resolve_workspace_root", lambda args: tmp_path)
    monkeypatch.setattr(specs, "resolve_working_workspace", lambda root: None)
    content = tmp_path / "outline-input.yaml"
    data = outline(schema_version=4)
    data["stages"][0].update(specification_id=None, execution_path=None)
    semantic = {k: v for k, v in data.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    content.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    args = dispatcher.build_parser().parse_args(["write-outline", "--id", data["id"], "--title", data["title"],
        "--purpose", data["purpose"], "--content-file", str(content)])
    outlines.cmd_write_outline(args)
    path = tmp_path / ".work-bundle/orchestration/outline/active/outline-program.outline.yaml"
    created = outlines.read_outline(args)["data"]["date_created"]
    outlines.cmd_set_outline_status(argparse.Namespace(id=data["id"], status="verified"))
    outlines.cmd_write_outline(args)
    assert outlines.read_outline(args)["data"]["status"] == "draft"
    path.write_text("[invalid\n", encoding="utf-8")
    outlines.cmd_write_outline(args)
    assert outlines.read_outline(args)["data"]["date_created"] == created
    sibling = path.with_name("outline-broken.outline.yaml")
    sibling.write_text("id: outline-broken\n", encoding="utf-8")
    outlines.cmd_write_outline(args)
    output = capsys.readouterr().err
    assert '"write_effect": "applied"' in output and '"index_effect": "stale"' in output
    rows = outlines.index_outlines(args)
    assert [row["id"] for row in rows] == [data["id"]]


def test_plan_cannot_use_outline_as_source(tmp_path, monkeypatch):
    from test_orchestration_plans import _args, _plan_semantics
    # Refusal precedes authoritative mutation even when the ordinary semantic
    # input is otherwise complete.
    content = tmp_path / "plan-input.yaml"
    content.write_text(yaml.safe_dump(_plan_semantics()), encoding="utf-8")
    args = _args(tmp_path, content_file=str(content), source_spec_id="outline-program")
    with pytest.raises(SystemExit, match="outline.*plan source"):
        plans.cmd_write_plan(args)
    assert not list(tmp_path.rglob("*.plan.yaml"))


def test_symlink_candidates_are_not_read_and_unsafe_destination_is_rejected(tmp_path, monkeypatch):
    directory = tmp_path / ".work-bundle/orchestration/outline/active"
    directory.mkdir(parents=True)
    outside = tmp_path.parent / (tmp_path.name + "-external")
    outside.mkdir()
    linked = outside / "external.md"
    linked.write_text("Do not inspect this candidate.", encoding="utf-8")
    (directory / "outline-linked.outline.md").symlink_to(linked)
    reads = []
    original = store.read_markdown_artifact
    def observed(path):
        reads.append(path)
        return original(path)
    monkeypatch.setattr(store, "read_markdown_artifact", observed)
    policy = store.family_policy(store.load_catalog(CATALOG), "outline-specification")
    observations = store._scan_candidates(CATALOG, policy, {"workspace_root": tmp_path}, ["active"])
    assert observations[0]["diagnostic"]["code"] == "location.noncanonical"
    assert reads == []
    (directory / "outline-program.outline.md").symlink_to(outside / "escape.md")
    with pytest.raises(SystemExit, match="escapes anchor"):
        write(tmp_path, outline())
    assert not (outside / "escape.md").exists()
    protected = tmp_path / "protected.md"
    protected.write_text("Preserve this unrelated file.", encoding="utf-8")
    (directory / "outline-inside.outline.md").symlink_to(protected)
    with pytest.raises(SystemExit, match="uses a symlink"):
        write(tmp_path, outline(id="outline-inside"))
    assert protected.read_text() == "Preserve this unrelated file."


def test_outline_finalizer_reports_archive_with_stale_projection(tmp_path, monkeypatch):
    data = outline()
    data["stages"][0].update(disposition="omitted", specification_id=None, reason="Controller stopped before work")
    data["completion"] = {"state": "stopped", "summary": "Initial scope was not started"}
    write(tmp_path, data)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: tmp_path)
    sibling = tmp_path / ".work-bundle/orchestration/outline/active/outline-invalid.outline.md"
    sibling.write_text("---\nid: outline-invalid\n---\n", encoding="utf-8")
    with pytest.raises(SystemExit) as raised:
        outlines.cmd_finalize_outline(argparse.Namespace(id=data["id"]))
    partial = json.loads(str(raised.value))
    assert partial["status"] == "partial"
    assert partial["mutation_started"] is True
    assert partial["completed_operations"] == [{
        "operation": "artifact-transition", "family": "outline-specification",
        "identity": data["id"],
    }]
    assert partial["failed_operation"] == {
        "operation": "index-rebuild", "family": "outline-specification",
        "identity": data["id"],
    }
    assert sibling.read_text(encoding="utf-8") == "---\nid: outline-invalid\n---\n"
    assert not (sibling.parent / "outline-program.outline.md").exists()
    assert (tmp_path / ".work-bundle/orchestration/outline/archived/outline-program.outline.md").exists()


def test_preflight_stage_bindings_accepts_execution_scoped_and_recovers_split_brain(tmp_path):
    from completion_provenance import ManagedProvenanceStore, FailureOwnershipV1, release_completion_binding
    import execution_context as ec

    store = ManagedProvenanceStore(tmp_path / ".work-bundle/runtime/completion-provenance")
    scoped_id = "binding:plan-s1:task-a:exec-a"
    ownership = FailureOwnershipV1.create(store, scoped_id, "isolated_worktree", "task-a").to_dict()
    binding = {
        "plan_id": "plan-s1",
        "task_id": "task-a",
        "execution_id": "exec-a",
        "ownership": copy.deepcopy(ownership),
    }
    ec._persist_binding(binding, tmp_path)

    checked = outlines.preflight_stage_bindings(
        tmp_path, "plan-s1", task_ids={"task-a"}, accepted_ids={"task-a"},
    )
    assert len(checked) == 1
    assert checked[0]["ownership"]["binding_id"] == scoped_id

    # Simulate crash after releasing store entry but before execution-binding.json persisted.
    released = release_completion_binding(store, scoped_id, owner="task-a").to_dict()
    recovered = outlines.preflight_stage_bindings(
        tmp_path, "plan-s1", task_ids={"task-a"}, accepted_ids=set(),
    )
    assert recovered[0]["ownership"] == released

    # _release_plan_bindings heals the binding file cleanly without failing on released store state.
    completed = []
    out_rel = plans._release_plan_bindings(tmp_path, "plan-s1", recovered, completed)
    assert out_rel["released"] == ["task-a"]
    persisted = ec._read_binding_file(ec._binding_path(tmp_path, "plan-s1", "task-a"))
    assert persisted["ownership"] == released

    # Live repair ownership mismatch remains strictly blocked.
    bad_id = "binding:plan-s1:task-b:exec-b"
    bad_owner = FailureOwnershipV1.create(store, bad_id, "isolated_worktree", "task-b")
    bad_snapshot = bad_owner.to_dict()
    bad_owner.record_failure("foreign-repair", "blocked")
    ec._persist_binding({
        "plan_id": "plan-s1", "task_id": "task-b", "execution_id": "exec-b",
        "ownership": bad_snapshot,
    }, tmp_path)
    from artifact_store import ArtifactError
    with pytest.raises(ArtifactError, match="Stage binding ownership is invalid") as raised:
        outlines.preflight_stage_bindings(
            tmp_path, "plan-s1", task_ids={"task-a", "task-b"}, accepted_ids={"task-a", "task-b"},
        )
    assert raised.value.diagnostics == [{"code": "outline.release-ownership"}]


def _init_portable_workspace_metadata(tmp_path_factory: pytest.TempPathFactory, repo_ids: tuple[str, ...] = ("core-repo", "gui-repo")) -> Path:
    root = tmp_path_factory.mktemp("ws-v3")
    (root / ".work-bundle/orchestration").mkdir(parents=True, exist_ok=True)
    metadata = root / ".work-bundle/project.yaml"
    metadata.write_text(yaml.safe_dump({
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-outline-v3-fixture", "slug": "demo", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": repo_id,
                "role": "source",
                "locator": {"type": "manual", "value": f"fixture-{repo_id}"},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": repo_id},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
            for repo_id in repo_ids
        ],
    }), encoding="utf-8")
    return root


def _outline_v3_semantic(**overrides) -> dict:
    semantic = {
        "project": "test",
        "repository_ids": ["core-repo"],
        "source_knowledge": [{"path": "notes/arch.md", "constraint": "Keep outlines coarse"}],
        "outcomes": [{"id": "OUT-001", "statement": "Typed pure-YAML outline roadmap"}],
        "boundaries": [{"id": "CON-001", "statement": "Preserve v1/v2 markdown outlines"}],
        "business_flow_outline": [
            {
                "id": "FLOW-001",
                "title": "Primary authoring flow",
                "kind": "primary",
                "steps": ["Author v3 outline", "Settle lightweight stage"],
                "stage_ids": ["stage-first", "stage-second"],
                "summary": "Core end-to-end outline progression",
            }
        ],
        "modules": [
            {
                "id": "MOD-store",
                "title": "Outline Store",
                "responsibility": "Validate and persist canonical outlines",
                "owns": ["outline-specification-v3 schema", "outlines.py writer"],
                "excludes": ["cross-stage task scheduling"],
                "repository_id": "core-repo",
            },
            {
                "id": "MOD-gui",
                "title": "Outline GUI",
                "responsibility": "Display typed outline sections read-only",
                "owns": ["outline view rendering"],
                "excludes": ["canonical file writes"],
                "repository_id": "gui-repo",
            },
        ],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "schema",
                "owner_stage_id": "stage-first",
                "consumer_stage_ids": ["stage-second"],
                "producer_module_id": "MOD-store",
                "consumer_module_ids": ["MOD-gui"],
                "statement": "Pure-YAML outline-specification-v3 persists under .outline.yaml",
                "source_ids": ["OUT-001", "CON-001"],
            }
        ],
        "allocated_rules": ["wb-truth-basis-evidence", "bottom-up-composition-and-closure"],
        "allocated_skills": ["orch-design-architecture"],
        "stages": [
            {
                "id": "stage-first",
                "title": "Core Store",
                "intended_outcome": "Deliver pure-YAML outline v3 store",
                "source_ids": ["OUT-001", "CON-001"],
                "disposition": "selected",
                "specification_id": "spec-light",
                "closure": None,
                "reason": None,
                "execution_path": "lightweight",
                "produces_contract_ids": ["CTR-001"],
                "allocated_rules": ["wb-script-runtime"],
                "allocated_skills": ["dev-test-driven-development"],
            },
            {
                "id": "stage-second",
                "title": "GUI Display",
                "intended_outcome": "Render typed outline v3 architecture sections",
                "source_ids": ["OUT-001"],
                "disposition": "proposed",
                "specification_id": None,
                "closure": None,
                "reason": None,
                "execution_path": None,
                "consumes_contract_ids": ["CTR-001"],
                "allocated_rules": ["verification-evidence-before-claim"],
            },
        ],
        "completion": {"state": "open", "summary": None},
        "notes": "Coarse multi-stage outline without cross-stage task DAG.",
    }
    semantic.update(overrides)
    return semantic


def test_catalog_v16_preserves_v15_policies_and_adds_outline_v3_with_v2_read_variant():
    v15 = store.load_catalog(LEGACY_DIR / "artifact-family-catalog-v15.yaml")
    v16 = store.load_catalog(LEGACY_DIR / "artifact-family-catalog-v16.yaml")
    v17 = store.load_catalog(outlines.CATALOG_PATH)
    assert v16["catalog_id"] == "artifact-family-catalog-v16"
    assert v17["catalog_id"] == "artifact-family-catalog-v17"
    assert outlines.CATALOG_PATH.name == "artifact-family-catalog-v17.yaml"
    for policy in v15["families"]:
        name = policy["name"]
        if name in {"artifact-family-catalog", "outline-specification"}:
            continue
        assert store.family_policy(v16, name) == policy
    outline_v15 = store.family_policy(v15, "outline-specification")
    outline_v16 = store.family_policy(v16, "outline-specification")
    outline_v17 = store.family_policy(v17, "outline-specification")
    assert outline_v16["schema"] == {"id": "outline-specification-v3", "path": "outline-specification-v3.schema.json"}
    assert outline_v16["representation"] == "yaml"
    assert outline_v16["locator"]["template"] == ".work-bundle/orchestration/outline/{state}/{id}.outline.yaml"
    assert outline_v16["index"] == outline_v15["index"]
    variant, = outline_v16["read_variants"]
    assert variant["schema"] == {"id": "outline-specification-v2", "path": "outline-specification-v2.schema.json"}
    assert variant["representation"] == "markdown-front-matter"
    assert variant["locator"]["template"] == ".work-bundle/orchestration/outline/{state}/{id}.outline.md"
    assert outline_v17["schema"] == {"id": "outline-specification-v4", "path": "outline-specification-v4.schema.json"}
    assert [v["schema"]["id"] for v in outline_v17["read_variants"]] == [
        "outline-specification-v3",
        "outline-specification-v2",
    ]


def test_outline_v3_pure_yaml_round_trip_typed_architecture_and_settlement(tmp_path_factory, monkeypatch, capsys):
    workspace = _init_portable_workspace_metadata(tmp_path_factory)
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(workspace).as_posix())

    content = workspace / "outline-v3.yaml"
    content.write_text(yaml.safe_dump(_outline_v3_semantic(), sort_keys=False), encoding="utf-8")
    parser = dispatcher.build_parser()
    args = parser.parse_args([
        "write-outline", "--id", "outline-program", "--title", "Program V3",
        "--purpose", "Validate v3 YAML outline", "--content-file", str(content),
    ])
    outlines.cmd_write_outline(args)
    written_rel = capsys.readouterr().out.strip()
    assert written_rel == ".work-bundle/orchestration/outline/active/outline-program.outline.yaml"
    yaml_path = workspace / written_rel
    assert yaml_path.is_file()
    assert not list(workspace.rglob("*.outline.md"))

    record = outlines.read_outline(argparse.Namespace(id="outline-program"))
    assert record["schema"] == "outline-specification-v4"
    assert record["representation"] == "yaml"
    assert record["data"]["schema_version"] == 4
    assert record["data"]["contracts"][0]["id"] == "CTR-001"

    # Qualify v3 outline
    outlines.cmd_set_outline_status(argparse.Namespace(id="outline-program", status="verified"))
    capsys.readouterr()
    assert outlines.read_outline(argparse.Namespace(id="outline-program"))["data"]["status"] == "verified"

    # Settle lightweight stage on schema_version 3 and verify idempotent retry
    _settle_lightweight(workspace, monkeypatch, stage_id="stage-first")
    settled = json.loads(capsys.readouterr().out)
    assert settled["status"] == "settled-retained"
    assert settled["write_effect"] == "applied"
    before_retry = yaml_path.read_bytes()
    _settle_lightweight(workspace, monkeypatch, stage_id="stage-first")
    retried = json.loads(capsys.readouterr().out)
    assert retried["write_effect"] == "unchanged"
    assert yaml_path.read_bytes() == before_retry

    # Omit stage-second, mark outline completed, and archive via finalize-outline
    updated = outlines.read_outline(argparse.Namespace(id="outline-program"))["data"]
    updated["stages"][1].update(disposition="omitted", reason="Deferred")
    updated["completion"] = {"state": "completed", "summary": "Stage 1 delivered"}
    semantic_close = {k: v for k, v in updated.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    content.write_text(yaml.safe_dump(semantic_close, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(args)
    capsys.readouterr()
    outlines.cmd_finalize_outline(argparse.Namespace(id="outline-program"))
    finalized = json.loads(capsys.readouterr().out)
    assert finalized["status"] == "archived"
    assert not yaml_path.exists()
    assert (workspace / ".work-bundle/orchestration/outline/archived/outline-program.outline.yaml").is_file()


@pytest.mark.parametrize("damage,expected_code", [
    ("flow-duplicate", "outline.flow-duplicate"),
    ("flow-stage-missing", "outline.stage-missing"),
    ("module-duplicate", "outline.module-duplicate"),
    ("contract-duplicate", "outline.contract-duplicate"),
    ("contract-owner-stage-missing", "outline.stage-missing"),
    ("contract-consumer-stage-missing", "outline.stage-missing"),
    ("contract-producer-module-missing", "outline.module-missing"),
    ("contract-consumer-module-missing", "outline.module-missing"),
    ("contract-source-missing", "outline.source-missing"),
    ("stage-produces-missing", "outline.contract-missing"),
    ("stage-consumes-missing", "outline.contract-missing"),
    ("stage-owner-contradiction", "outline.contract-owner-mismatch"),
    ("stage-consumes-contradicts-contract", "outline.contract-consumer-mismatch"),
    ("contract-consumer-contradicts-stage", "outline.contract-consumer-mismatch"),
    ("stage-consumes-when-contract-has-no-consumers", "outline.contract-consumer-mismatch"),
    ("root-repo-unknown", "presentation.repository"),
    ("module-repo-unknown", "presentation.repository"),
    ("stage-dag-forbidden", "schema.additionalProperties"),
    ("question-duplicate", "outline.question-duplicate"),
])
def test_outline_v3_referential_integrity_and_repository_validation_reject_before_write(
    tmp_path_factory, monkeypatch, damage, expected_code,
):
    workspace = _init_portable_workspace_metadata(tmp_path_factory)
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    semantic = _outline_v3_semantic()
    if damage == "flow-duplicate":
        semantic["business_flow_outline"].append(copy.deepcopy(semantic["business_flow_outline"][0]))
    elif damage == "flow-stage-missing":
        semantic["business_flow_outline"][0]["stage_ids"] = ["stage-ghost"]
    elif damage == "module-duplicate":
        semantic["modules"].append(copy.deepcopy(semantic["modules"][0]))
    elif damage == "contract-duplicate":
        semantic["contracts"].append(copy.deepcopy(semantic["contracts"][0]))
    elif damage == "contract-owner-stage-missing":
        semantic["contracts"][0]["owner_stage_id"] = "stage-ghost"
    elif damage == "contract-consumer-stage-missing":
        semantic["contracts"][0]["consumer_stage_ids"] = ["stage-ghost"]
    elif damage == "contract-producer-module-missing":
        semantic["contracts"][0]["producer_module_id"] = "MOD-ghost"
    elif damage == "contract-consumer-module-missing":
        semantic["contracts"][0]["consumer_module_ids"] = ["MOD-ghost"]
    elif damage == "contract-source-missing":
        semantic["contracts"][0]["source_ids"] = ["OUT-999"]
    elif damage == "stage-produces-missing":
        semantic["stages"][0]["produces_contract_ids"] = ["CTR-999"]
    elif damage == "stage-consumes-missing":
        semantic["stages"][1]["consumes_contract_ids"] = ["CTR-999"]
    elif damage == "stage-owner-contradiction":
        semantic["stages"][1]["produces_contract_ids"] = ["CTR-001"]
    elif damage == "stage-consumes-contradicts-contract":
        semantic["stages"][0]["consumes_contract_ids"] = ["CTR-001"]
    elif damage == "contract-consumer-contradicts-stage":
        semantic["stages"][1].pop("consumes_contract_ids", None)
    elif damage == "stage-consumes-when-contract-has-no-consumers":
        semantic["contracts"][0].pop("consumer_stage_ids", None)
    elif damage == "root-repo-unknown":
        semantic["repository_ids"] = ["unknown-repo"]
    elif damage == "module-repo-unknown":
        semantic["modules"][0]["repository_id"] = "unknown-repo"
    elif damage == "stage-dag-forbidden":
        semantic["stages"][1]["depends_on"] = ["stage-first"]
    elif damage == "question-duplicate":
        q = {
            "id": "OUT-OQ-1",
            "uncertainty": "Should stages split into two repos?",
            "scope": "outline",
            "source": "architecture review",
            "blocking": True,
            "required_resolution": "Choose single or split repo charter.",
            "advised_options": [
                {
                    "id": "A",
                    "label": "Single repo charter",
                    "tendency": "fundamental",
                    "summary": "Keep unified patterns in one repo.",
                    "recommended": True,
                }
            ],
            "status": "open",
        }
        semantic["open_questions"] = [q, copy.deepcopy(q)]

    content = workspace / "bad-v3.yaml"
    content.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    args = dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-bad", "--title", "Bad V3",
        "--purpose", "Should fail", "--content-file", str(content),
    ])
    with pytest.raises(store.ArtifactError) as raised:
        outlines.cmd_write_outline(args)
    assert raised.value.diagnostic is not None
    assert raised.value.diagnostic["code"] == expected_code
    assert not list(workspace.rglob("*.outline.yaml"))
    assert not list(workspace.rglob("*.outline.md"))


def test_outline_v1_v2_markdown_compat_update_status_settle_archive_without_false_duplicate(
    workspace, monkeypatch, capsys,
):
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(workspace).as_posix())
    parser = dispatcher.build_parser()

    v2_data = outline(schema_version=2, status="verified")
    v2_data["stages"][0].update(
        specification_id="spec-light", disposition="accepted", execution_path="lightweight",
        closure=_lightweight_input()["closure"],
    )
    v2_data["completion"] = {"state": "completed", "summary": "Legacy done"}
    legacy_policy = store.family_policy(store.load_catalog(LEGACY_DIR / "artifact-family-catalog-v16.yaml"), "outline-specification")
    legacy_md = next(v for v in store.family_variants(legacy_policy) if v["representation"] == "markdown-front-matter")
    md_canonical = store.canonical_artifact_path(legacy_md, {"workspace_root": workspace}, identity="outline-program", state="active")
    store.atomic_write_bytes(md_canonical, store.serialize_artifact(legacy_md, v2_data, "# Legacy V2\n"))

    # Read legacy v2 .outline.md under Catalog v17
    assert outlines.read_outline(argparse.Namespace(id="outline-program"))["data"]["schema_version"] == 2

    # In-place write / status mutation / settlement refuse with artifact.markdown-retired
    md_file = workspace / "outline-v2.md"
    md_semantic = {k: v for k, v in v2_data.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    md_file.write_bytes(store.serialize_markdown_mapping(md_semantic, "# Legacy V2\n"))
    with pytest.raises(SystemExit, match="retired"):
        outlines.cmd_write_outline(parser.parse_args([
            "write-outline", "--id", "outline-program", "--title", "Program V2 Updated",
            "--purpose", "Legacy compat updated", "--content-file", str(md_file),
        ]))
    with pytest.raises(SystemExit, match="cannot be mutated in place"):
        outlines.cmd_set_outline_status(argparse.Namespace(id="outline-program", status="draft"))

    # Closed legacy v2 .outline.md still archives cleanly via finalize-outline
    outlines.cmd_finalize_outline(argparse.Namespace(id="outline-program"))
    archived = json.loads(capsys.readouterr().out)
    assert archived["status"] == "archived"
    assert (workspace / ".work-bundle/orchestration/outline/archived/outline-program.outline.md").is_file()


def test_write_outline_format_aware_dispatch_mismatch_downgrade_and_same_id_collision(
    tmp_path_factory, monkeypatch, capsys,
):
    workspace = _init_portable_workspace_metadata(tmp_path_factory)
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(workspace).as_posix())
    parser = dispatcher.build_parser()

    yaml_semantic = _outline_v3_semantic()
    yaml_semantic["stages"][0]["specification_id"] = None
    yaml_semantic["stages"][0]["disposition"] = "proposed"
    yaml_semantic["stages"][0]["execution_path"] = None
    yaml_file = workspace / "input.yaml"
    yaml_file.write_text(yaml.safe_dump(yaml_semantic, sort_keys=False), encoding="utf-8")

    md_v2_data = outline(schema_version=2)
    md_v2_data["stages"][0].update(specification_id=None, execution_path=None)
    md_v2_semantic = {k: v for k, v in md_v2_data.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    md_v2_file = workspace / "input-v2.md"
    md_v2_file.write_bytes(store.serialize_markdown_mapping(md_v2_semantic, "# Legacy V2\n"))

    # Markdown write input refuses before mutation under Catalog v17
    with pytest.raises(SystemExit, match="retired"):
        outlines.cmd_write_outline(parser.parse_args([
            "write-outline", "--id", "outline-mismatch", "--title", "T", "--purpose", "P", "--content-file", str(md_v2_file),
        ]))
    assert not list(workspace.rglob("*.outline.*"))

    # Seed legacy v2 .outline.md; refuse silent same-ID YAML collision
    legacy_policy = store.family_policy(store.load_catalog(LEGACY_DIR / "artifact-family-catalog-v16.yaml"), "outline-specification")
    legacy_md = next(v for v in store.family_variants(legacy_policy) if v["representation"] == "markdown-front-matter")
    md_path = store.canonical_artifact_path(legacy_md, {"workspace_root": workspace}, identity="outline-md", state="active")
    store.atomic_write_bytes(md_path, store.serialize_artifact(legacy_md, {**md_v2_data, "id": "outline-md"}, "# Legacy V2\n"))
    md_before = md_path.read_bytes()
    with pytest.raises(SystemExit, match="cannot be mutated in place"):
        outlines.cmd_write_outline(parser.parse_args([
            "write-outline", "--id", "outline-md", "--title", "YAML", "--purpose", "P",
            "--content-file", str(yaml_file),
        ]))
    assert md_path.read_bytes() == md_before
    assert not (workspace / ".work-bundle/orchestration/outline/active/outline-md.outline.yaml").exists()

    # Create canonical v4 .outline.yaml; refuse Markdown overwrite
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-yaml", "--title", "YAML", "--purpose", "P",
        "--content-file", str(yaml_file),
    ]))
    capsys.readouterr()
    yaml_path = workspace / ".work-bundle/orchestration/outline/active/outline-yaml.outline.yaml"
    yaml_before = yaml_path.read_bytes()
    with pytest.raises(SystemExit, match="retired"):
        outlines.cmd_write_outline(parser.parse_args([
            "write-outline", "--id", "outline-yaml", "--title", "MD", "--purpose", "P",
            "--content-file", str(md_v2_file),
        ]))
    assert yaml_path.read_bytes() == yaml_before
    assert not (workspace / ".work-bundle/orchestration/outline/active/outline-yaml.outline.md").exists()


def test_outline_v3_scaffold_emits_yaml_without_body(workspace, monkeypatch):
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda args: workspace)
    parser = dispatcher.build_parser()
    shell = scaffolds.build_scaffold(parser.parse_args(["scaffold", "--family", "outline-specification-v4"]))
    assert shell["artifact_family"] == "outline-specification-v4"
    assert shell["writer_command"] == "write-outline"
    assert shell["semantic_format"] == "yaml"
    assert "semantic_body" not in shell
    assert "business_flow_outline" in shell["optional_semantic_fields"]
    assert "modules" in shell["optional_semantic_fields"]
    assert "contracts" in shell["optional_semantic_fields"]
    assert "open_questions" in shell["optional_semantic_fields"]
    assert scaffolds.reader_schemas("outline-specification-v4") == {"outline-specification-v4"}


def test_outline_v3_open_questions_round_trip_with_typed_option_tendencies(tmp_path_factory, monkeypatch, capsys):
    workspace = _init_portable_workspace_metadata(tmp_path_factory)
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(workspace).as_posix())

    semantic = _outline_v3_semantic(
        open_questions=[
            {
                "id": "OUT-OQ-1",
                "uncertainty": "Should the outline stay in one repository?",
                "scope": "stage-first, stage-second",
                "source": "architecture review",
                "blocking": True,
                "required_resolution": "Confirm repository ownership before qualifying.",
                "status": "open",
                "advised_options": [
                    {
                        "id": "A",
                        "label": "Single repository",
                        "tendency": "fundamental",
                        "summary": "Unify both stages in one repository.",
                        "tradeoffs": "Broader entry documentation.",
                        "recommended": True,
                    },
                    {
                        "id": "B",
                        "label": "Defer stage two",
                        "tendency": "conservative-deferral",
                        "summary": "Postpone second stage to a separate repository.",
                        "tradeoffs": "Splits shared contracts across repos.",
                    },
                ],
            },
            {
                "id": "OUT-OQ-2",
                "uncertainty": "Preserve backward compatibility for legacy markdown outlines?",
                "scope": "outline",
                "source": "existing policy",
                "blocking": False,
                "required_resolution": "Record compatibility boundary.",
                "status": "resolved",
                "resolution": "Retained under read_variants.",
                "advised_options": ["Keep read_variants intact"],
            },
        ]
    )
    content = workspace / "outline-v3-questions.yaml"
    content.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    parser = dispatcher.build_parser()
    args = parser.parse_args([
        "write-outline", "--id", "outline-program-oq", "--title", "Program V3 OQ",
        "--purpose", "Validate v3 open_questions", "--content-file", str(content),
    ])
    outlines.cmd_write_outline(args)
    capsys.readouterr()

    record = outlines.read_outline(argparse.Namespace(id="outline-program-oq"))
    questions = record["data"]["open_questions"]
    assert [q["id"] for q in questions] == ["OUT-OQ-1", "OUT-OQ-2"]
    assert questions[0]["advised_options"][0]["tendency"] == "fundamental"
    assert questions[1]["status"] == "resolved"


def test_resolve_stage_outline_projection_merges_allocations_and_isolates_stage_records(
    tmp_path_factory, monkeypatch, capsys,
):
    workspace = _init_portable_workspace_metadata(tmp_path_factory)
    _lightweight_spec(workspace)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, args: Path(path).relative_to(workspace).as_posix())

    semantic = _outline_v3_semantic(
        business_flow_outline=[
            {
                "id": "FLOW-001",
                "title": "Shared authoring flow",
                "kind": "primary",
                "steps": ["Author v3 outline", "Render stage UI"],
                "stage_ids": ["stage-first", "stage-second"],
            },
            {
                "id": "FLOW-002",
                "title": "GUI-only failure flow",
                "kind": "failure",
                "steps": ["Render missing contract fallback"],
                "stage_ids": ["stage-second"],
            },
        ],
        open_questions=[
            {
                "id": "OUT-OQ-1",
                "uncertainty": "Global rule scoping",
                "scope": "outline",
                "source": "review",
                "blocking": False,
                "required_resolution": "Confirm",
                "advised_options": ["Keep global"],
            },
            {
                "id": "OUT-OQ-2",
                "uncertainty": "Stage two only question",
                "scope": "stage-second",
                "source": "review",
                "blocking": True,
                "required_resolution": "Confirm GUI behavior",
                "advised_options": ["Defer"],
            },
        ],
    )
    # Add overlapping root/stage rule to verify deduplication order
    semantic["stages"][0]["allocated_rules"] = ["wb-truth-basis-evidence", "wb-script-runtime"]
    content = workspace / "outline-proj.yaml"
    content.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    args = dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-proj", "--title", "Projection V3",
        "--purpose", "Test stage projection", "--content-file", str(content),
    ])
    outlines.cmd_write_outline(args)
    capsys.readouterr()

    before = {p: p.read_bytes() for p in workspace.rglob("*") if p.is_file()}
    by_spec = outlines.resolve_stage_outline_projection(workspace, spec_id="spec-light")
    by_pair = outlines.resolve_stage_outline_projection(workspace, outline_id="outline-proj", stage_id="stage-first")
    assert by_spec == by_pair
    assert by_spec is not None
    assert by_spec["outline_id"] == "outline-proj"
    assert by_spec["stage_id"] == "stage-first"
    assert by_spec["allocated_rules"] == [
        "wb-truth-basis-evidence",
        "bottom-up-composition-and-closure",
        "wb-script-runtime",
    ]
    assert by_spec["allocated_skills"] == [
        "orch-design-architecture",
        "dev-test-driven-development",
    ]
    assert [c["id"] for c in by_spec["produced_contracts"]] == ["CTR-001"]
    assert by_spec["consumed_contracts"] == []
    assert [m["id"] for m in by_spec["modules"]] == ["MOD-store"]
    assert by_spec["modules"][0]["owns"] == ["outline-specification-v3 schema", "outlines.py writer"]
    assert by_spec["modules"][0]["excludes"] == ["cross-stage task scheduling"]
    assert [f["id"] for f in by_spec["business_flows"]] == ["FLOW-001"]
    assert [o["id"] for o in by_spec["outcomes"]] == ["OUT-001"]
    assert [b["id"] for b in by_spec["boundaries"]] == ["CON-001"]
    assert [q["id"] for q in by_spec["open_questions"]] == ["OUT-OQ-1"]

    stage_two = outlines.resolve_stage_outline_projection(workspace, outline_id="outline-proj", stage_id="stage-second")
    assert stage_two is not None
    assert stage_two["produced_contracts"] == []
    assert [c["id"] for c in stage_two["consumed_contracts"]] == ["CTR-001"]
    assert [m["id"] for m in stage_two["modules"]] == ["MOD-gui"]
    assert [f["id"] for f in stage_two["business_flows"]] == ["FLOW-001", "FLOW-002"]
    assert [o["id"] for o in stage_two["outcomes"]] == ["OUT-001"]
    assert stage_two["boundaries"] == []
    assert [q["id"] for q in stage_two["open_questions"]] == ["OUT-OQ-1", "OUT-OQ-2"]
    assert outlines.resolve_stage_outline_projection(workspace, spec_id="spec-unassociated") is None
    assert before == {p: p.read_bytes() for p in workspace.rglob("*") if p.is_file()}
