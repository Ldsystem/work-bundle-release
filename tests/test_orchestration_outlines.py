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
        "artifact_type": "specification", "schema_version": 1, "id": "spec-light",
        "title": "Bounded stage", "project": "test", "status": "verified",
        "date_created": "2026-10-10", "last_updated": "2026-10-10",
        "purpose": "A bounded observable change", "component": "test", "version": "1",
        "source_knowledge": [], "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    store.write_artifact(outlines.CATALOG_PATH, "specification", {"workspace_root": root},
                         specification, state="active", body="# Bounded stage\n")


def _lightweight_group(root):
    data = outline(schema_version=2, status="verified")
    data["stages"][0].update(specification_id="spec-light", disposition="selected",
                             execution_path="lightweight")
    _lightweight_spec(root)
    store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": root},
                         data, state="active", body="# Program\n")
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
    data, body = store.read_markdown_artifact(Path(record["path"]))
    assert data["status"] == "verified"
    assert data["stages"][0]["disposition"] == "accepted"
    assert data["stages"][0]["closure"] == _lightweight_input()["closure"]
    assert body == "# Program\n"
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
    old = scaffolds.build_scaffold(parser.parse_args(["scaffold", "--family", "outline-specification-v1"]))
    new = scaffolds.build_scaffold(parser.parse_args(["scaffold", "--family", "outline-specification-v2"]))
    assert "schema_version" not in old["invocation_inputs"]
    assert new["invocation_inputs"]["schema_version"] == 2
    assert new["writer_command"] == old["writer_command"] == "write-outline"
    assert old["semantic_input"] == new["semantic_input"]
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
                         data, state="active", body=record["body"])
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
                         reopened, state="active", body=current["body"])
    _settle_lightweight(workspace, monkeypatch)
    assert outlines._located_record(workspace, outlines.FAMILY, "outline-program")["data"]["stages"][1] == future


def test_lightweight_acceptance_records_failed_optional_observation(workspace, monkeypatch):
    record = _lightweight_group(workspace)
    semantic = _lightweight_input()
    semantic["closure"]["validation_outcomes"][1].update(result="failed", summary="Optional diagnostic failed")
    _settle_lightweight(workspace, monkeypatch, semantic)
    assert store.read_markdown_artifact(Path(record["path"]))[0]["stages"][0]["disposition"] == "accepted"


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
    assert store.read_markdown_artifact(Path(record["path"]))[0]["stages"][0]["disposition"] == "accepted"

CATALOG = ROOT / "references/assets/orchestration/contract/artifact-family-catalog-v8.yaml"
OLD_CATALOG = CATALOG.with_name("artifact-family-catalog-v7.yaml")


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


@pytest.mark.parametrize("version", [1, 2])
def test_verified_outline_retains_missing_future_reservation(workspace, version):
    def write_current(data):
        return store.write_artifact(outlines.CATALOG_PATH, outlines.FAMILY, {"workspace_root": workspace},
                                    data, state="active", body="# Program\n")

    fixture_tree(workspace)
    data = outline(schema_version=version, status="verified")
    data["stages"][0]["disposition"] = "selected"
    future = {**data["stages"][0], "id": "stage-future", "specification_id": "spec-future",
              "disposition": "proposed"}
    if version == 2:
        data["stages"][0]["execution_path"] = "full"
        future["execution_path"] = None
    data["stages"].append(future)
    written = write_current(data)
    before = Path(written["path"]).read_bytes()
    assert outlines.specification_association(workspace, "spec-future")["stage"]["disposition"] == "proposed"
    future["disposition"] = "selected"
    if version == 2:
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
    schema = json.loads(CATALOG.with_name("final-workflow-review-v2.schema.json").read_text())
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
    args = dispatcher.build_parser().parse_args(["scaffold", "--family", "outline-specification-v1",
                                                "--id", "outline-program", "--title", "Program",
                                                "--purpose", "Outcome", "--status", "draft"])
    shell = scaffolds.build_scaffold(args)
    assert shell["writer_command"] == "write-outline"
    assert set(shell["semantic_input"]) == {"project", "source_knowledge", "outcomes", "boundaries", "stages", "completion"}
    assert "semantic_body" in shell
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
    content = tmp_path / "outline-input.md"
    data = outline(); data["stages"][0]["specification_id"] = None
    semantic = {k: v for k, v in data.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    content.write_bytes(store.serialize_markdown_mapping(semantic, "# Rationale\n"))
    args = dispatcher.build_parser().parse_args(["write-outline", "--id", data["id"], "--title", data["title"],
        "--purpose", data["purpose"], "--content-file", str(content)])
    outlines.cmd_write_outline(args)
    path = tmp_path / ".work-bundle/orchestration/outline/active/outline-program.outline.md"
    created = outlines.read_outline(args)["data"]["date_created"]
    outlines.cmd_set_outline_status(argparse.Namespace(id=data["id"], status="verified"))
    outlines.cmd_write_outline(args)
    assert outlines.read_outline(args)["data"]["status"] == "draft"
    path.write_text("---\n[invalid\n---\n", encoding="utf-8")
    outlines.cmd_write_outline(args)
    assert outlines.read_outline(args)["data"]["date_created"] == created
    sibling = path.with_name("outline-broken.outline.md")
    sibling.write_text("---\nid: outline-broken\n---\n", encoding="utf-8")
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
    assert recovered[0]["_sync_binding_file"] is True

    # _release_plan_bindings heals the binding file cleanly without failing on released store state.
    completed = []
    out_rel = plans._release_plan_bindings(tmp_path, "plan-s1", recovered, completed)
    assert out_rel["released"] == ["task-a"]
    persisted = ec._read_binding_file(ec._binding_path(tmp_path, "plan-s1", "task-a"))
    assert "_sync_binding_file" not in persisted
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
