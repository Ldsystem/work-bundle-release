"""Public new/legacy authoring, structural graph and scoped authority behavior."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_plans import workspace, _args, _create_tree, _write_yaml
import specs
import plans
import task_plans
import scaffolds
import execution_context
from artifact_store import ArtifactError, read_artifact, write_artifact
from dispatcher import build_parser
from flow_specs import (build_task_map, flow_nodes, read_source, source_records,
                        validate_graph, validate_specification)
from review_identity import canonical_task_authority_identity, canonical_yaml_plan_value

CONTRACT = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract"
CATALOG = CONTRACT / "artifact-family-catalog-v15.yaml"


def flow_spec() -> dict:
    data = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())["specification"]
    data["repository_ids"] = []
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
    assert record["representation"] == "yaml" and record["data"]["schema_version"] == 2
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
    for family in ("specification-v3", "task-plan-v3"):
        args = build_parser().parse_args(["scaffold", "--family", family])
        shell = scaffolds.build_scaffold(args)
        assert shell["semantic_format"] == "yaml" and "semantic_body" not in shell
        assert set(shell["semantic_input"]).isdisjoint(shell["script_owned_fields"])
        if family == "specification-v3":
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
    (workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.md").unlink()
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
    assert task["schema_version"] == 4
    source_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    before = source_path.read_bytes()
    admitted = execution_context.static_plan_task_admission(workspace, plan_path)
    assert admitted[0]["source_node_ids"] == task["source_node_ids"]
    assert admitted[0]["source_flow_context"][0]["selected_node_ids"] == task["source_node_ids"]
    shell = scaffolds.build_scaffold(build_parser().parse_args([
        "scaffold", "--family", "task-v5", "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
        "--source-id", "REQ-001A", "--source-node-id", "action-contract"]))
    assert shell["semantic_input"]["source_node_ids"] == ["action-contract"]
    assert shell["resolved_context"]["source_ids"][0]["semantic"] == source_records(data)["REQ-001A"]
    identity = canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    task["source_node_ids"] = ["behavior-check-first"]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == identity
    assert source_path.read_bytes() == before
    changed = copy.deepcopy(data)
    changed["business_flow"]["nodes"][0]["title"] = "Renamed presentation"
    changed["status"] = "verified"
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, changed, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == identity
    assert canonical_yaml_plan_value(changed) == canonical_yaml_plan_value(data)
    changed["obligations"][0]["text"] += " Additional normative constraint."
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, changed, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") != identity
    assert "tasks" not in read_source(source_path, representation="yaml")[0]


def test_task_map_is_one_loaded_traversal_and_separates_direct_descendants():
    data = flow_spec()
    counts = {"tasks": 0, "lights": 0}
    def tasks():
        counts["tasks"] += 1
        yield {"id": "task-one", "plan_id": "plan-one", "phase_id": "phase-one", "source_node_ids": ["behavior-check-first"]}
    def lights():
        counts["lights"] += 1
        yield {"id": "task-plan-one", "source_spec_id": data["id"], "steps": [{"id": "step-one", "source_node_ids": ["behavior-check-retry"]}]}
    coverage = build_task_map(data, tasks=tasks(), light_plans=lights(), plan_sources={"plan-one": data["id"]}, coverage="partial")
    entries = {item["node_id"]: item for item in coverage["entries"]}
    assert counts == {"tasks": 1, "lights": 1} and coverage["coverage"] == "partial"
    assert entries["behavior-check-first"]["direct"][0]["artifact"]["id"] == "task-one"
    assert entries["behavior-intake"]["direct"] == []
    assert entries["behavior-intake"]["descendant"][0]["artifact"]["id"] == "task-one"
    assert build_task_map(data)["coverage"] == "unloaded"
    assert build_task_map(data, tasks=[{"id": "task-unknown", "plan_id": "plan-unloaded", "phase_id": "phase-one"}], coverage="complete")["coverage"] == "partial"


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
    assert json.dumps(brief).count("Retain the original constraint value.") == 1
    assert "Selected local constraint value." not in json.dumps(brief)
    assert "CON-001" not in brief["semantic_authority"]["records"]
    selected = next(node for node in brief["source_flow_context"][0]["nodes"] if node["id"] == "behavior-check-retry")
    assert "obligations" not in selected and "CON-001" in selected["obligation_ids"]
    task["source_ids"].append("CON-001")
    task["source_obligations"].append({"source_id": "CON-001", "semantic": source_records(data)["CON-001"]})
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    allocated = execution_context.static_task_brief(workspace, task_path)
    assert json.dumps(allocated).count("Selected local constraint value.") == 1
    assert allocated["semantic_authority"]["records"]["CON-001"]["canonical_field"] == "constraints"
    identity = canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    data["source_knowledge"][0]["constraint"] += " Additional binding condition."
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, data, state="active")
    assert canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") != identity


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
