"""Public new/legacy authoring, structural graph and scoped authority behavior."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from test_orchestration_plans import workspace, _args, _create_tree, _write_yaml
import specs
import plans
import task_plans
import scaffolds
import execution_context
from artifact_store import ArtifactError, CURRENT_CATALOG_PATH, read_artifact, write_artifact
from dispatcher import build_parser
from flow_specs import (flow_nodes, read_source, source_records,
                        validate_graph, validate_specification)
from review_identity import (
    canonical_task_authority_identity,
    canonical_yaml_plan_value,
    task_authority_identity_is_current,
)

CONTRACT = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract"
LEGACY_CATALOG_V16 = CONTRACT / "legacy/artifact-family-catalog-v16.yaml"
CATALOG = CURRENT_CATALOG_PATH
BRIEF_V2_SCHEMA = json.loads((CONTRACT / "compiled-task-brief-v2.schema.json").read_text(encoding="utf-8"))


def _validate_brief_v2(envelope: dict) -> None:
    jsonschema.Draft202012Validator(BRIEF_V2_SCHEMA).validate(envelope)


def flow_spec() -> dict:
    data = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())["specification"]
    data["schema_version"] = 3
    data["repository_ids"] = []
    data["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "Test fixture"}
    return data


def spec_input(path: Path, data: dict, *, marker: bool = False) -> Path:
    semantic = {key: value for key, value in data.items() if key not in specs.STRUCTURAL_INPUT_FIELDS}
    path.write_text(("---\n" if marker else "") + yaml.safe_dump(semantic, sort_keys=False))
    return path


def write_spec(root, path, data, *, status="draft"):
    args = _args(root, id=data["id"], title=data["title"], purpose=data["purpose"], component=data["component"],
                 version=data["version"], status=status, content_file=str(path))
    specs.cmd_write_spec(args)
    return read_artifact(CATALOG, "specification", {"workspace_root": root}, identity=data["id"], state="active")


@pytest.mark.parametrize("marker", [False, True])
def test_yaml_spec_round_trip_marker_qualification_and_archive(workspace, tmp_path, marker):
    data = flow_spec()
    content = spec_input(tmp_path / "new.yaml", data, marker=marker)
    record = write_spec(workspace, content, data)
    assert record["representation"] == "yaml" and record["data"]["schema_version"] == 3
    assert Path(record["path"]).name == "spec-ordering.spec.yaml"
    assert read_source(content)[0]["business_flow"] == data["business_flow"]
    assert source_records(record["data"])["AUTH-007"] == data["source_knowledge"][0]["constraint"]
    specs.cmd_set_spec_status(_args(workspace, id=data["id"], status="verified"))
    before = Path(record["path"]).read_bytes()
    archived = specs._archive_specification(_args(workspace), data["id"])
    assert archived.read_bytes() == before
    specs.cmd_set_spec_status(_args(workspace, id=data["id"], status="superseded"))
    archived_record = read_artifact(CATALOG, "specification", {"workspace_root": workspace}, identity=data["id"], state="archived")
    assert archived_record["data"]["business_flow"] == data["business_flow"]
    assert archived_record["data"]["status"] == "superseded"


@pytest.mark.parametrize("case", ["duplicate-node", "dangling-relation", "parent-cycle", "missing-output", "missing-obligation", "dangling-action"])
def test_native_writer_rejects_invalid_graph_before_mutation(workspace, tmp_path, case):
    data = flow_spec()
    business = data["business_flow"]
    if case == "duplicate-node":
        data["implementation_flow"]["nodes"][0]["id"] = business["nodes"][0]["id"]
    elif case == "dangling-relation":
        business["relations"][0]["target_id"] = "missing"
    elif case == "parent-cycle":
        business["nodes"][0]["parent_id"] = business["nodes"][1]["id"]
    elif case == "missing-output":
        business["nodes"][2]["inputs"][0]["from"]["output_id"] = "missing"
    elif case == "missing-obligation":
        business["nodes"][0]["obligation_ids"] = ["REQ-999"]
    else:
        data["implementation_flow"]["nodes"][0]["business_target_ids"] = ["missing"]
    content = spec_input(tmp_path / "invalid.yaml", data)
    target = workspace / ".work-bundle/orchestration/spec/active/spec-ordering.spec.yaml"
    with pytest.raises(ArtifactError):
        write_spec(workspace, content, data)
    assert not target.exists()


def test_shared_validator_allows_flow_loop_and_optional_node_payloads():
    graph = {"nodes": [{"id": "one", "title": "One", "summary": "Grouping", "repository_ids": []}],
             "relations": [{"id": "repeat", "source_id": "one", "target_id": "one", "kind": "flow", "condition": "Repeat requested"}]}
    observed = validate_graph(graph)
    assert observed["endpoints"] == {"one": ["repeat"]}
    graph["nodes"][0]["parent_id"] = "one"
    with pytest.raises(ArtifactError, match="Containment cycle"):
        validate_graph(graph)


def test_new_scaffolds_are_yaml_semantic_inputs_without_invented_nodes(workspace, monkeypatch):
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(task_plans, "resolve_workspace_root", lambda _args: workspace)
    for family in ("specification-v4", "task-plan-v4"):
        args = build_parser().parse_args(["scaffold", "--family", family])
        shell = scaffolds.build_scaffold(args)
        assert shell["semantic_format"] == "yaml" and "semantic_body" not in shell
        assert set(shell["semantic_input"]).isdisjoint(shell["script_owned_fields"])
        if family == "specification-v4":
            assert shell["semantic_input"]["business_flow"] == "<agent-authored-business-flow>"
        else:
            assert shell["semantic_input"]["steps"] == "<agent-authored-steps>"


def test_linked_and_standalone_yaml_light_steps_remain_one_record(workspace, tmp_path, monkeypatch):
    data = flow_spec()
    write_spec(workspace, spec_input(tmp_path / "source.yaml", data), data, status="verified")
    monkeypatch.setattr(task_plans, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(task_plans, "resolve_working_workspace", lambda _root: None)
    original_context = task_plans.project_context
    monkeypatch.setattr(task_plans, "project_context", lambda root, source: original_context(root, source) if source else "demo")
    light = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())["light_plan"]
    semantic = {key: value for key, value in light.items() if key not in task_plans.STRUCTURAL_FIELDS}
    content = _write_yaml(tmp_path / "light.yaml", semantic)
    args = argparse.Namespace(workspace_root=str(workspace), project_root=None, id="task-plan-linked", title="Linked flow",
                              source_spec_id="spec-ordering", status="active", content_file=str(content))
    result = task_plans.write_task_plan(args)
    record = task_plans.read_task_plan(args)
    assert record["data"]["steps"] == light["steps"] and record["body"] == ""
    assert result["path"].endswith(".task-plan.yaml")
    source_before = Path(task_plans.source_specification(workspace, "spec-ordering")["path"]).read_bytes()
    standalone = copy.deepcopy(semantic)
    for step in standalone["steps"]:
        step.pop("source_ids")
        step.pop("source_node_ids")
    _write_yaml(content, standalone)
    args.id, args.source_spec_id = "task-plan-standalone", None
    task_plans.write_task_plan(args)
    assert task_plans.read_task_plan(args)["data"]["source_spec_id"] is None
    assert Path(task_plans.source_specification(workspace, "spec-ordering")["path"]).read_bytes() == source_before


def _flow_tree(workspace, tmp_path):
    plan_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    old_task = yaml.safe_load(task_path.read_text())
    data = flow_spec()
    data["id"], data["project"], data["source_knowledge"] = "spec-stage4", "demo", []
    data["obligations"] = [{"id": item["source_id"], "kind": "acceptance" if item["source_id"].startswith("AC-") else "requirement",
                            "text": item["semantic"]} for item in old_task["source_obligations"]]
    for node in flow_nodes(data):
        node.pop("obligation_ids", None)
        for io in [*node.get("inputs", []), *node.get("outputs", [])]:
            io.pop("obligation_ids", None)
    for relation in data["business_flow"]["relations"]:
        relation.pop("obligation_ids", None)
    for gap in data["business_flow"].get("gaps", []):
        gap.pop("obligation_ids", None)
    (workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml").unlink()
    write_spec(workspace, spec_input(tmp_path / "flow.yaml", data), data, status="verified")
    semantic = {key: value for key, value in old_task.items() if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS}
    semantic["source_node_ids"] = ["action-contract", "behavior-check-retry"]
    path = _write_yaml(tmp_path / "task-flow.yaml", semantic)
    args = _args(workspace, task_id=old_task["id"], plan_id=old_task["plan_id"], phase_id=old_task["phase_id"],
                 title=old_task["name"], status="planned", content_file=str(path))
    plans.cmd_write_task(args)
    return plan_path, task_path, data


def test_task_scaffold_admission_brief_identity_and_forward_links(workspace, tmp_path, monkeypatch):
    plan_path, task_path, data = _flow_tree(workspace, tmp_path)
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    task = yaml.safe_load(task_path.read_text())
    assert task["schema_version"] == 5
    source_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    before = source_path.read_bytes()
    admitted = execution_context.static_plan_task_admission(workspace, plan_path)
    assert admitted[0]["source_node_ids"] == task["source_node_ids"]
    assert admitted[0]["source_flow_context"][0]["selected_node_ids"] == task["source_node_ids"]
    assert isinstance(admitted[0]["source_flow_context"][0]["upstream_contracts"], list)
    assert isinstance(admitted[0]["source_flow_context"][0]["relations"], list)
    shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "task-v6", "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
        "--source-id", "REQ-001A", "--source-node-id", "action-contract"]))
    assert shell["semantic_input"]["source_node_ids"] == ["action-contract"]
    assert shell["resolved_context"]["source_ids"][0]["semantic"] == source_records(data)["REQ-001A"]
    identity = canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    # Switching from implementation_flow node (action-contract with contract ports) to a business_flow
    # node changes carrier-aware task authority identity under DEC-014/REQ-003.
    task["source_node_ids"] = ["behavior-check-first"]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    switched_identity = canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert switched_identity != identity
    assert source_path.read_bytes() == before
    # Presentation-only edits (such as node title) preserve carrier-aware identity.
    changed = copy.deepcopy(data)
    changed["business_flow"]["nodes"][0]["title"] = "Renamed presentation"
    changed["status"] = "verified"
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, changed, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == switched_identity
    assert canonical_yaml_plan_value(changed) == canonical_yaml_plan_value(data)
    changed["obligations"][0]["text"] += " Additional normative constraint."
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, changed, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") != switched_identity
    assert "tasks" not in read_source(source_path, representation="yaml")[0]


def test_explicit_global_authority_is_carried_once_and_changes_task_identity(workspace, tmp_path, monkeypatch):
    _plan, task_path, data = _flow_tree(workspace, tmp_path)
    data["source_knowledge"] = [{"id": "AUTH-007", "path": ".work-bundle/knowledge/notes/existing.md",
                               "constraint": "Retain the original constraint value."}]
    node = next(node for node in flow_nodes(data) if node["id"] == "behavior-check-retry")
    node["obligations"] = [{"id": "CON-001", "kind": "constraint", "text": "Selected local constraint value."}]
    data["status"] = "verified"
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, data, state="active")
    task = yaml.safe_load(task_path.read_text())
    task["truth_basis"]["decision_authority"] = ["AUTH-007"]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    brief = execution_context.static_task_brief(workspace, task_path)
    assert brief["schema_version"] == 2
    assert brief["phase_id"] == "phase-stage4"
    for removed in ("semantic_authority", "requirements", "constraints", "capability_projection"):
        assert removed not in brief
    assert json.dumps(brief).count("Retain the original constraint value.") == 1
    assert "Selected local constraint value." not in json.dumps(brief)
    assert "CON-001" not in {item["id"] for item in brief["obligations"]}
    selected = next(node for node in brief["source_flow_context"][0]["nodes"] if node["id"] == "behavior-check-retry")
    assert "obligations" not in selected and "CON-001" in selected["obligation_ids"]
    task["source_ids"].append("CON-001")
    task["source_obligations"].append({"source_id": "CON-001", "semantic": source_records(data)["CON-001"]})
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    allocated = execution_context.static_task_brief(workspace, task_path)
    assert json.dumps(allocated).count("Selected local constraint value.") == 1
    con_entry = next(item for item in allocated["obligations"] if item["id"] == "CON-001")
    assert con_entry["kind"] == "constraint"
    assert con_entry["text"] == "Selected local constraint value."
    assert not con_entry["text"].startswith("CON-001:")
    assert con_entry["origin_node_id"] == "behavior-check-retry"
    assert len(con_entry["digest"]) == 64
    _validate_brief_v2({"task_brief": execution_context._plain_brief_for_validation(allocated)})
    identity = canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", identity) is True
    data["source_knowledge"][0]["constraint"] += " Additional binding condition."
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, data, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") != identity


def test_slim_v2_brief_emits_typed_obligations_single_home_decisions_and_zero_sidecars(
    workspace, tmp_path, monkeypatch,
):
    _plan, task_path, data = _flow_tree(workspace, tmp_path)
    data["source_knowledge"] = [{
        "id": "AUTH-007",
        "path": ".work-bundle/knowledge/notes/existing.md",
        "constraint": "Retain single-source authority.",
    }]
    data["obligations"] = [
        {"id": "REQ-001A", "kind": "requirement", "text": "Root requirement text."},
        {"id": "AC-001", "kind": "acceptance", "text": "Acceptance buckets into requirement."},
        {"id": "DEC-001", "kind": "decision", "text": "Decision obligation buckets into requirement."},
        {"id": "GUIDE-001", "kind": "guideline", "text": "Guideline buckets into requirement."},
        {"id": "IFACE-001", "kind": "interface", "text": "Interface contract text."},
        {"id": "VAL-001", "kind": "validation", "text": "Validation oracle text."},
        {"id": "REQ-088", "kind": "requirement", "text": "Sibling-only unallocated obligation."},
    ]
    data["context"] = {
        "decisions": [
            {
                "id": "DEC-ROOT-MATCH",
                "title": "Root decision matching REQ-001A",
                "rationale": "Applies whenever REQ-001A is allocated.",
                "obligation_ids": ["REQ-001A"],
            },
            {
                "id": "DEC-ROOT-UNSCOPED",
                "title": "Root unscoped decision",
                "rationale": "Must not leak into unrelated task.",
            },
            {
                "id": "DEC-ROOT-SIBLING",
                "title": "Root sibling decision",
                "rationale": "Only for REQ-088.",
                "obligation_ids": ["REQ-088"],
            },
        ],
    }
    bf_first = next(n for n in data["business_flow"]["nodes"] if n["id"] == "behavior-check-first")
    bf_first["context"] = {
        "decisions": [
            {
                "id": "DEC-BT-UNSCOPED",
                "title": "Business target unscoped decision",
                "rationale": "Applies to behavior-check-first.",
            },
            {
                "id": "DEC-BT-UNALLOCATED",
                "title": "Business target sibling decision",
                "rationale": "Only for REQ-088; must not leak.",
                "obligation_ids": ["REQ-088"],
            },
        ],
        "alternatives": ["Rejected historical alternative"],
    }
    bf_dispatch = next(n for n in data["business_flow"]["nodes"] if n["id"] == "behavior-dispatch")
    bf_dispatch["obligations"] = [
        {"id": "CON-002", "kind": "constraint", "text": "Node-anchored constraint text."},
    ]
    bf_dispatch["context"] = {
        "decisions": [
            {
                "id": "DEC-OTHER-INTERSECT",
                "title": "Other node decision matching IFACE-001",
                "rationale": "Cross-node decision tied to IFACE-001.",
                "obligation_ids": ["IFACE-001"],
            },
            {
                "id": "DEC-OTHER-UNSCOPED",
                "title": "Other node unscoped decision",
                "rationale": "Must not leak.",
            },
        ],
    }
    action = next(n for n in data["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    action["business_target_ids"] = ["behavior-check-first"]
    action["gap_ids"] = ["gap-retry"]
    action["context"] = {
        "decisions": [
            {
                "id": "DEC-NODE-DIRECT",
                "title": "Direct node decision",
                "rationale": "Governs action-contract.",
            },
            {
                "id": "DEC-NODE-SIBLING",
                "title": "Direct node sibling decision",
                "rationale": "Only for REQ-088.",
                "obligation_ids": ["REQ-088"],
            },
        ],
        "questions": [
            {
                "id": "OQ-HISTORY",
                "uncertainty": "Historical node question",
                "scope": "action-contract",
                "source": "audit",
                "blocking": False,
                "required_resolution": "Historical",
                "advised_options": ["Keep"],
            }
        ],
    }
    data["status"] = "verified"
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, data, state="active")

    task = yaml.safe_load(task_path.read_text())
    task["source_node_ids"] = ["action-contract"]
    task["source_ids"] = ["REQ-001A", "AC-001", "DEC-001", "GUIDE-001", "IFACE-001", "VAL-001", "CON-002", "AUTH-007"]
    # Intentionally include double-prefixed "ID: ID: ..." semantics to confirm clean single-source text.
    task["source_obligations"] = [
        {"source_id": "REQ-001A", "semantic": "REQ-001A: Root requirement text."},
        {"source_id": "AC-001", "semantic": "AC-001: Acceptance buckets into requirement."},
        {"source_id": "DEC-001", "semantic": "DEC-001: Decision obligation buckets into requirement."},
        {"source_id": "GUIDE-001", "semantic": "GUIDE-001: Guideline buckets into requirement."},
        {"source_id": "IFACE-001", "semantic": "IFACE-001: Interface contract text."},
        {"source_id": "VAL-001", "semantic": "VAL-001: Validation oracle text."},
        {"source_id": "CON-002", "semantic": "CON-002: Node-anchored constraint text."},
        {"source_id": "AUTH-007", "semantic": "Retain single-source authority."},
    ]
    task["truth_basis"]["decision_authority"] = ["AUTH-007"]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})

    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    brief_path = execution_context.build_task_brief(
        argparse.Namespace(workspace_root=str(workspace), task=str(task_path), _resolved_root=str(workspace))
    )
    # Zero sidecar files (only task-brief.yaml and optional advisory task-progress.json).
    siblings = {p.name for p in brief_path.parent.iterdir()}
    assert "task-brief.yaml" in siblings
    assert not any("metrics" in name for name in siblings)

    loaded = yaml.safe_load(brief_path.read_text(encoding="utf-8"))
    assert list(loaded.keys()) == ["task_brief"]
    _validate_brief_v2(loaded)
    tb = loaded["task_brief"]
    assert tb["schema_version"] == 2
    assert tb["phase_id"] == "phase-stage4"
    assert tb["target_symbols"] == ["_task_context"]
    assert tb["files"]["path_base"] == "workspace_root"

    obs_by_id = {item["id"]: item for item in tb["obligations"]}
    assert "AUTH-007" not in obs_by_id  # Carried once in truth_basis.decision_authority
    assert json.dumps(tb).count("Retain single-source authority.") == 1
    assert obs_by_id["REQ-001A"]["kind"] == "requirement" and "origin_node_id" not in obs_by_id["REQ-001A"]
    assert obs_by_id["AC-001"]["kind"] == "requirement"
    assert obs_by_id["DEC-001"]["kind"] == "requirement"
    assert obs_by_id["GUIDE-001"]["kind"] == "requirement"
    assert obs_by_id["IFACE-001"]["kind"] == "interface"
    assert obs_by_id["VAL-001"]["kind"] == "validation"
    assert obs_by_id["CON-002"]["kind"] == "constraint"
    assert obs_by_id["CON-002"]["origin_node_id"] == "behavior-dispatch"
    for item in tb["obligations"]:
        assert not item["text"].startswith(f"{item['id']}:")

    dec_ids = [d["id"] for d in tb["decisions"]]
    assert dec_ids == ["DEC-BT-UNSCOPED", "DEC-NODE-DIRECT", "DEC-OTHER-INTERSECT", "DEC-ROOT-MATCH"]
    dec_by_id = {d["id"]: d for d in tb["decisions"]}
    assert dec_by_id["DEC-NODE-DIRECT"]["origin_node_id"] == "action-contract"
    assert dec_by_id["DEC-BT-UNSCOPED"]["origin_node_id"] == "behavior-check-first"
    assert dec_by_id["DEC-OTHER-INTERSECT"]["origin_node_id"] == "behavior-dispatch"
    assert "origin_node_id" not in dec_by_id["DEC-ROOT-MATCH"]

    # Zero duplication inside source_flow_context; node.context / historical alternatives stripped.
    sfc = tb["source_flow_context"][0]
    sfc_json = json.dumps(sfc)
    assert "DEC-NODE-DIRECT" not in sfc_json
    assert "DEC-BT-UNSCOPED" not in sfc_json
    assert "Rejected historical alternative" not in sfc_json
    assert "OQ-HISTORY" not in sfc_json
    assert [bt["id"] for bt in sfc["business_targets"]] == ["behavior-check-first"]
    assert [tg["id"] for tg in sfc["target_gaps"]] == ["gap-retry"]

    # On-demand in-memory metrics delegate to stage_events with zero sidecars created.
    metrics = execution_context.compiled_context_metrics(brief_path, task_data=task)
    assert metrics["capability_projection_bytes"] == 0
    assert metrics["task_brief_bytes"] == len(brief_path.read_bytes())
    assert metrics["semantic_authority_bytes"] > 0
    assert not any("metrics" in p.name for p in brief_path.parent.iterdir())


def test_slim_v2_brief_omits_source_flow_context_when_flow_spec_task_omits_source_node_ids(
    workspace, tmp_path, monkeypatch,
):
    _plan, task_path, data = _flow_tree(workspace, tmp_path)
    data["context"] = {
        "decisions": [
            {
                "id": "DEC-ROOT-ONLY",
                "title": "Root decision matching REQ-001A",
                "rationale": "Applies via source_ids even when source_node_ids is absent.",
                "obligation_ids": ["REQ-001A"],
            },
            {
                "id": "DEC-UNSCOPED",
                "title": "Unscoped root decision",
                "rationale": "Must not leak without node anchor.",
            },
        ]
    }
    data["status"] = "verified"
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, data, state="active")

    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task["schema_version"] = 3
    task.pop("source_node_ids", None)
    write_artifact(
        LEGACY_CATALOG_V16, "task", {"workspace_root": workspace}, task,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    phase_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml"
    phase_data = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    spec_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    records = {item["source_id"]: item["semantic"] for item in task["source_obligations"]}

    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(
        execution_context,
        "_task_context",
        lambda _args, *, task_override=None: (workspace, task_path, task, phase_data, records, [spec_path]),
    )
    brief_path = execution_context.build_task_brief(
        argparse.Namespace(workspace_root=str(workspace), task=str(task_path), _resolved_root=str(workspace))
    )
    loaded = yaml.safe_load(brief_path.read_text(encoding="utf-8"))
    _validate_brief_v2(loaded)
    tb = loaded["task_brief"]
    assert "source_node_ids" not in tb
    assert "source_flow_context" not in tb
    assert [d["id"] for d in tb["decisions"]] == ["DEC-ROOT-ONLY"]
    assert {o["id"] for o in tb["obligations"]} >= {"REQ-001A", "AC-001"}


def test_yaml_source_records_retain_internal_normative_whitespace():
    data = flow_spec()
    data["obligations"][0]["text"] = "Literal contract:\n  preserve  two spaces"
    assert source_records(data)["REQ-001"] == "REQ-001: Literal contract:\n  preserve  two spaces"


def test_inventory_reads_canonical_yaml_without_treating_project_label_as_workspace_identity(workspace, tmp_path):
    from execution_inventory import ReadContext
    data = flow_spec()
    data["project"] = "business-context-label"
    write_spec(workspace, spec_input(tmp_path / "inventory-source.yaml", data), data)
    context = ReadContext(workspace)
    context.project = "owning-workspace-slug"
    record = context.find("specification", data["id"])
    assert record["data"]["project"] == "business-context-label"
    assert record["reference"]["path"].endswith(".spec.yaml")
    assert context.complete("specification", identity=data["id"])
