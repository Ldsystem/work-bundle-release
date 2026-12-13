"""Scoped projections preserve declared identities, basis and loaded coverage."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from test_semantic_models import example, invoke, write_model
from test_orchestration_artifact_foundation import isolated_workspace_context
from test_orchestration_artifact_diagnostics import _current_family_payload
from test_semantic_flow_contracts import validate
from artifact_store import family_policy, load_catalog, validate_artifact, write_artifact
from semantic_models import CATALOG, model_path
import semantic_projection
from semantic_projection import ProjectionReader


def projection(reader, root, kind="semantic-model", identity="model-ordering", **selectors):
    value = reader.read(root, kind, identity, **selectors)
    validate("semantic-projection-v2", value)
    ids = {node["id"] for node in value["nodes"]}
    assert len(ids) == len(value["nodes"])
    assert all({edge["source_id"], edge["target_id"]} <= ids for edge in value["relations"])
    return value


def store(root, family, data, **options):
    policy = family_policy(load_catalog(CATALOG), family)
    options.setdefault("bindings", validate_artifact(policy, data, catalog_path=CATALOG, derive_bindings=True))
    return write_artifact(CATALOG, family, {"workspace_root": root}, data, state=options.pop("state", "active"), **options)


def test_model_scopes_cross_boundaries_loops_and_on_demand_detail(tmp_path, example, capsys, monkeypatch):
    write_model(tmp_path, example)
    capsys.readouterr()
    reader = ProjectionReader()
    roots = projection(reader, tmp_path)
    assert {node["id"] for node in roots["nodes"] if not node.get("boundary")} == {"entity-orders", "entity-fulfillment"}
    assert roots["basis"] == example["model"]["basis"]
    children = projection(reader, tmp_path, operation="children", node_id="entity-intake")
    assert {node["id"] for node in children["nodes"] if not node.get("boundary")} == {"entity-validator", "entity-router"}
    assert children["relations"] == [example["model"]["relations"][1]]
    assert next(node for node in children["nodes"] if node["id"] == "entity-dispatch")["boundary"] is True
    assert all("context" not in node for node in children["nodes"])
    neighbors = projection(reader, tmp_path, operation="neighbors", node_id="entity-dispatch")
    assert {edge["id"] for edge in neighbors["relations"]} == {"rel-route", "rel-shared", "rel-retry"}
    assert next(edge for edge in neighbors["relations"] if edge["id"] == "rel-retry")["condition"] == "Recoverable rejection"
    # No linked knowledge/source file is opened by projection navigation.
    original = Path.read_text
    def guarded(path, *args, **kwargs):
        assert "note-validation" not in str(path) and "dispatch.ts" not in str(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", guarded)
    detail = projection(reader, tmp_path, operation="detail", node_id="entity-validator")
    assert detail["selected_detail"]["context"] == example["model"]["nodes"][4]["context"]
    assert "selected_detail" not in children and detail["coverage"]["tasks"] == "unloaded"
    subtree = projection(reader, tmp_path, operation="subtree", node_id="entity-intake", depth=0)
    assert [node["id"] for node in subtree["nodes"] if not node.get("boundary")] == ["entity-intake"]
    subtree = projection(reader, tmp_path, operation="subtree", node_id="entity-intake", depth=1)
    assert {node["id"] for node in subtree["nodes"] if not node.get("boundary")} == {"entity-intake", "entity-validator", "entity-router"}


def test_model_roots_and_children_isolate_levels_with_rolled_up_edges(tmp_path, example, capsys):
    hierarchical = {
        "title": "Three-level workspace slice",
        "summary": "Repository, capability and component tiers stay isolated at each zoom level.",
        "nodes": [
            {"id": "repo-a", "kind": "repository", "title": "Repo A", "summary": "Repo A", "repository_ids": ["orders"]},
            {"id": "cap-a", "kind": "capability", "parent_id": "repo-a", "title": "Cap A", "summary": "Cap A", "repository_ids": ["orders"]},
            {"id": "comp-a", "kind": "component", "parent_id": "cap-a", "title": "Comp A", "summary": "Comp A", "repository_ids": ["orders"]},
            {"id": "repo-b", "kind": "repository", "title": "Repo B", "summary": "Repo B", "repository_ids": ["fulfillment"]},
            {"id": "cap-b", "kind": "capability", "parent_id": "repo-b", "title": "Cap B", "summary": "Cap B", "repository_ids": ["fulfillment"]},
            {"id": "comp-b", "kind": "component", "parent_id": "cap-b", "title": "Comp B", "summary": "Comp B", "repository_ids": ["fulfillment"]},
        ],
        "relations": [
            {"id": "rel-ab-comp", "source_id": "comp-a", "target_id": "comp-b", "kind": "uses", "label": "Deep contract"},
        ],
    }
    write_model(tmp_path, example, identity="model-levels", semantic=hierarchical)
    capsys.readouterr()
    reader = ProjectionReader()
    roots = projection(reader, tmp_path, identity="model-levels")
    assert {node["id"] for node in roots["nodes"]} == {"repo-a", "repo-b"}
    assert len(roots["relations"]) == 1 and roots["relations"][0]["source_id"] == "repo-a" and roots["relations"][0]["target_id"] == "repo-b"
    assert roots["relations"][0]["condition"] == "Rolled up from 1 nested link"
    cap_level = projection(reader, tmp_path, identity="model-levels", operation="children", node_id="repo-a")
    assert {node["id"] for node in cap_level["nodes"]} == {"cap-a", "cap-b"}
    assert next(node for node in cap_level["nodes"] if node["id"] == "cap-b")["boundary"] is True
    assert len(cap_level["relations"]) == 1 and cap_level["relations"][0]["target_id"] == "cap-b"
    comp_level = projection(reader, tmp_path, identity="model-levels", operation="children", node_id="cap-a")
    assert {node["id"] for node in comp_level["nodes"]} == {"comp-a", "comp-b"}
    assert comp_level["relations"][0]["id"] == "rel-ab-comp"
    neighbors = projection(reader, tmp_path, identity="model-levels", operation="neighbors", node_id="comp-a")
    assert [edge["id"] for edge in neighbors["relations"]] == ["rel-ab-comp"]


def test_paging_is_bound_to_source_and_scope_and_marks_both_pages_partial(tmp_path, example, capsys):
    write_model(tmp_path, example)
    capsys.readouterr()
    reader = ProjectionReader()
    first = projection(reader, tmp_path, limit=1)
    second = projection(reader, tmp_path, limit=1, cursor=first["next_cursor"])
    assert first["coverage"]["children"] == "partial"
    assert second["coverage"]["children"] == "complete"
    assert "next_cursor" not in second
    assert {node["id"] for node in first["nodes"] if not node.get("boundary")} != {node["id"] for node in second["nodes"] if not node.get("boundary")}
    for selectors in ({"cursor": "!"}, {"cursor": first["next_cursor"], "limit": 2},
                      {"cursor": first["next_cursor"], "operation": "children", "node_id": "entity-intake", "limit": 1}):
        refused = projection(reader, tmp_path, **selectors)
        assert refused["diagnostic"]["code"] == "semantic.cursor"
    example["model"]["title"] = "Changed authored slice"
    write_model(tmp_path, example)
    capsys.readouterr()
    refused = projection(reader, tmp_path, limit=1, cursor=first["next_cursor"])
    assert refused["diagnostic"]["code"] == "semantic.cursor"


@pytest.mark.parametrize("selectors", [{"operation": "detail"}, {"node_id": "entity-intake"},
    {"depth": 1}, {"limit": 0},
    {"operation": "subtree", "node_id": "entity-intake", "depth": -1}])
def test_invalid_selection_rejects(tmp_path, example, capsys, selectors):
    write_model(tmp_path, example)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        ProjectionReader().read(tmp_path, "semantic-model", "model-ordering", **selectors)


def test_absence_legacy_and_captured_codegraph_are_honest(tmp_path, example, capsys):
    reader = ProjectionReader()
    absent = projection(reader, tmp_path, identity="model-absent")
    assert absent["basis"]["availability"] == "unavailable" and not absent["nodes"]
    legacy_catalog = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v16.yaml"
    legacy = {
        "artifact_type": "specification", "schema_version": 1, "id": "spec-stage4",
        "title": "Legacy prose", "project": "demo", "status": "verified",
        "date_created": "2026-10-01", "last_updated": "2026-10-01",
        "purpose": "Legacy prose spec", "component": "demo", "version": "1",
        "source_knowledge": [{"path": ".work-bundle/knowledge/notes/note-old.md", "constraint": "Retain old authority."}],
        "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    from artifact_store import atomic_write_bytes, canonical_artifact_path, family_variants, serialize_artifact
    legacy_spec_variant = next(v for v in family_variants(family_policy(load_catalog(legacy_catalog), "specification")) if v["representation"] == "markdown-front-matter")
    legacy_spec_path = canonical_artifact_path(legacy_spec_variant, {"workspace_root": tmp_path}, identity=legacy["id"], state="active")
    atomic_write_bytes(legacy_spec_path, serialize_artifact(legacy_spec_variant, legacy, "# Existing prose\n## Requirements\nREQ-001: Old prose.\n"))
    value = projection(reader, tmp_path, "specification", legacy["id"], view="business")
    assert value["nodes"] == [] and value["basis"]["availability"] == "unavailable"
    assert value["global_authority"][0]["constraint"] == "Retain old authority."
    spec = example["specification"]
    spec["business_flow"] = copy.deepcopy(example["codegraph_business_flow"])
    action = spec["implementation_flow"]["nodes"][0]
    action["business_target_ids"] = ["behavior-captured-retry"]
    action.pop("gap_ids")
    spec["implementation_flow"] = {"nodes": [action]}
    store(tmp_path, "specification", spec)
    # It remains readable with no model, CodeGraph runtime or source file present.
    invoke(tmp_path, "read-spec-flow", "--id", spec["id"], "--view", "business", "--scope", "detail", "--node-id", "behavior-captured-retry")
    value = json.loads(capsys.readouterr().out)
    validate("semantic-projection-v2", value)
    assert value["basis"] == example["codegraph_business_flow"]["source_basis"]
    assert value["selected_detail"]["source_refs"][0]["source_node_id"] == "symbol:dispatch.ts:retryOrder"
    proposed = projection(reader, tmp_path, "specification", spec["id"], view="business", operation="detail", node_id="behavior-proposed-retention")
    assert proposed["selected_detail"]["semantic_state"] == "proposed" and "gaps" not in proposed


def test_spec_detail_preserves_io_authority_evidence_and_gap_only_cross_links(tmp_path, example):
    spec = example["specification"]
    spec["implementation_flow"]["nodes"][1].pop("business_target_ids")
    store(tmp_path, "specification", spec)
    reader = ProjectionReader()
    detail = projection(reader, tmp_path, "specification", spec["id"], view="business", operation="detail", node_id="behavior-check-retry")
    assert detail["basis"] == spec["business_flow"]["source_basis"]
    assert detail["selected_detail"]["inputs"][0]["from"] == {"node_id": "behavior-check-first", "output_id": "constraints"}
    assert detail["observations"] == spec["business_flow"]["observations"]
    assert detail["gaps"] == spec["business_flow"]["gaps"]
    assert [item["id"] for item in detail["global_authority"]] == ["REQ-001", "REQ-002", "IF-001", "AC-001", "AUTH-007"]
    action = projection(reader, tmp_path, "specification", spec["id"], view="implementation", operation="detail", node_id="action-dispatch")
    assert action["observations"] == detail["observations"]
    assert action["cross_view_links"] == [{"source_view": "implementation", "source_node_id": "action-dispatch",
        "target_view": "business", "target_node_id": "behavior-check-retry", "gap_id": "gap-retry"}]
    assert "task_map" not in action and action["coverage"]["tasks"] == "unloaded"


def test_loaded_flow_adjacency_is_reused_for_details_and_rebuilt_on_source_change(tmp_path, example, monkeypatch):
    spec = example["specification"]
    observation = copy.deepcopy(spec["business_flow"]["observations"][0])
    observation.update(id="observation-first", targets=[{"kind": "node", "ids": ["behavior-check-first"]}])
    spec["business_flow"]["observations"].append(observation)
    gap = copy.deepcopy(spec["business_flow"]["gaps"][0])
    gap.update(id="gap-relation", targets=[{"kind": "relation", "ids": ["behavior-retry"]}],
               observation_ids=["observation-first"])
    spec["business_flow"]["gaps"].append(gap)
    action = spec["implementation_flow"]["nodes"][1]
    action.pop("business_target_ids")
    action["gap_ids"].append("gap-relation")
    store(tmp_path, "specification", spec)

    class NoRescan(list):
        def __iter__(self):
            raise AssertionError("Detail navigation rescanned a loaded flow collection")

    builds = []
    original = semantic_projection._flow_adjacency
    def indexed(data, business):
        result = original(data, business)
        builds.append(1)
        for field in ("observations", "gaps"):
            data["business_flow"][field] = NoRescan(data["business_flow"][field])
        data["implementation_flow"]["nodes"] = NoRescan(data["implementation_flow"]["nodes"])
        return result
    monkeypatch.setattr(semantic_projection, "_flow_adjacency", indexed)
    reader = ProjectionReader()
    detail = projection(reader, tmp_path, "specification", spec["id"], view="business",
                        operation="detail", node_id="behavior-check-retry")
    assert detail["observations"] == spec["business_flow"]["observations"]
    assert detail["gaps"] == spec["business_flow"]["gaps"]
    assert detail["selected_detail"]["inputs"] == spec["business_flow"]["nodes"][2]["inputs"]
    assert next(edge for edge in detail["relations"] if edge["id"] == "behavior-retry")["condition"] == "Recoverable failure"
    expected = [{"source_view": "implementation", "source_node_id": "action-dispatch", "target_view": "business",
                 "target_node_id": node, "gap_id": gap_id} for node, gap_id in (
                     ("behavior-check-retry", "gap-retry"),
                     ("behavior-check-retry", "gap-relation"), ("behavior-dispatch", "gap-relation"))]
    for node in ("action-contract", "action-dispatch"):
        action_detail = projection(reader, tmp_path, "specification", spec["id"], view="implementation",
                                   operation="detail", node_id=node)
    assert action_detail["cross_view_links"] == expected
    assert action_detail["observations"] == detail["observations"]
    assert action_detail["coverage"] == {"observations": "complete", "children": "unloaded", "relations": "complete", "tasks": "unloaded"}
    children = projection(reader, tmp_path, "specification", spec["id"], view="business",
                          operation="children", node_id="behavior-intake")
    assert children["coverage"]["observations"] == "unloaded"
    assert len(builds) == 1
    # Projection output cannot mutate the in-memory adjacency for later reads.
    action_detail["cross_view_links"][0]["target_node_id"] = "mutated-output"
    repeated = projection(reader, tmp_path, "specification", spec["id"], view="implementation",
                          operation="detail", node_id="action-dispatch")
    assert repeated["cross_view_links"] == expected and len(builds) == 1

    gap["summary"] = "Changed relation assessment."
    action["gap_ids"] = ["gap-relation"]
    store(tmp_path, "specification", spec)
    updated = projection(reader, tmp_path, "specification", spec["id"], view="implementation",
                         operation="detail", node_id="action-dispatch")
    assert len(builds) == 2
    assert updated["gaps"] == [gap] and updated["observations"] == [observation]
    assert updated["cross_view_links"] == expected[1:]


def test_selected_task_links_reused_until_inputs_change_and_roots_leave_unloaded(tmp_path, example, monkeypatch):
    spec = example["specification"]
    store(tmp_path, "specification", spec)
    plan = _current_family_payload("root-plan")
    plan["source_spec_id"] = spec["id"]
    store(tmp_path, "root-plan", plan)
    store(tmp_path, "phase", _current_family_payload("phase"))
    task = _current_family_payload("task")
    task.update(schema_version=5, source_node_ids=["behavior-check-first", "action-contract"])
    store(tmp_path, "task", task)
    store(tmp_path, "task-plan", example["light_plan"])
    unrelated = copy.deepcopy(plan)
    unrelated.update(id="plan-other", source_spec_id="spec-other")
    store(tmp_path, "root-plan", unrelated)
    original_read = Path.read_text
    def guarded(path, *args, **kwargs):
        assert "plan-other/" not in str(path)
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", guarded)
    reader = ProjectionReader()
    root = projection(reader, tmp_path, "specification", spec["id"], view="business")
    assert root["coverage"]["tasks"] == "unloaded" and "task_map" not in root
    selected = dict(view="business", operation="task-links", node_id="behavior-check-first")
    page = projection(reader, tmp_path, "specification", spec["id"], **selected)
    assert page["coverage"]["tasks"] == "complete"
    assert page["task_links"]["entries"][0]["reference"]["artifact"]["bindings"] == {"plan": "plan-stage4", "phase": "phase-stage4"}
    descendant = projection(reader, tmp_path, "specification", spec["id"], view="business", operation="task-links", node_id="behavior-intake", link_mode="descendant")
    assert descendant["task_links"]["entries"] == page["task_links"]["entries"]
    original_located = __import__("semantic_task_links").located
    def no_inventory(*args, **kwargs):
        raise AssertionError("Warm task read reopened inventory")
    monkeypatch.setattr("semantic_task_links.located", no_inventory)
    repeated = projection(reader, tmp_path, "specification", spec["id"], **selected)
    assert repeated == page
    monkeypatch.setattr("semantic_task_links.located", original_located)
    task["source_node_ids"] = ["action-dispatch"]
    store(tmp_path, "task", task)
    updated = projection(reader, tmp_path, "specification", spec["id"], **selected)
    assert updated["generation"] != page["generation"] and updated["task_links"]["entries"] == []
    for family in ("root-plan", "task-plan"):
        index = tmp_path / family_policy(load_catalog(CATALOG), family)["index"]["path"]
        index.unlink()
    missing = projection(reader, tmp_path, "specification", spec["id"], **selected)
    assert missing["coverage"]["tasks"] == "unavailable" and not missing["task_links"]["entries"]
    assert not index.exists()


def test_invalid_linked_input_is_partial_not_zero_complete(tmp_path, example):
    spec = example["specification"]
    store(tmp_path, "specification", spec)
    store(tmp_path, "task-plan", example["light_plan"])
    root_policy = family_policy(load_catalog(CATALOG), "root-plan")
    index = tmp_path / root_policy["index"]["path"]
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"id": "invalid-id", "source_spec_id": spec["id"]}) + "\n")
    result = projection(ProjectionReader(), tmp_path, "specification", spec["id"], view="implementation", operation="task-links", node_id="action-dispatch")
    assert result["coverage"]["tasks"] == "partial"
    assert result["task_links"]["entries"]


def test_legacy_lightweight_mapping_is_unknown_without_invented_steps(tmp_path, example):
    spec = example["specification"]
    store(tmp_path, "specification", spec)
    root_index = tmp_path / family_policy(load_catalog(CATALOG), "root-plan")["index"]["path"]
    root_index.parent.mkdir(parents=True, exist_ok=True)
    root_index.write_text("")
    legacy = {key: copy.deepcopy(value) for key, value in example["light_plan"].items()
              if key in {"artifact_type", "schema_version", "id", "project", "title", "source_spec_id", "status", "date_created", "last_updated", "outcome"}}
    legacy["schema_version"] = 1
    legacy_catalog = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v16.yaml"
    from artifact_store import atomic_write_bytes, canonical_artifact_path, family_variants, rebuild_index, serialize_artifact
    legacy_tp_variant = next(v for v in family_variants(family_policy(load_catalog(legacy_catalog), "task-plan")) if v["representation"] == "markdown-front-matter")
    legacy_tp_path = canonical_artifact_path(legacy_tp_variant, {"workspace_root": tmp_path}, identity=legacy["id"], state="active")
    atomic_write_bytes(legacy_tp_path, serialize_artifact(legacy_tp_variant, legacy, "# Repair\n- Existing prose step\n"))
    rebuild_index(CATALOG, "task-plan", {"workspace_root": tmp_path})
    result = projection(ProjectionReader(), tmp_path, "specification", spec["id"], view="implementation", operation="task-links", node_id="action-dispatch")
    assert result["coverage"]["tasks"] == "partial"
    assert not result["task_links"]["entries"]


def test_spec_detail_resolves_node_centered_flowchart_obligations_without_bloating_roots_or_children(
    tmp_path, example,
):
    spec = copy.deepcopy(example["specification"])
    # Move REQ-001, IF-001, AC-001 onto business_flow nodes so root obligations hold ONLY REQ-002
    spec["obligations"] = [
        {"id": "REQ-002", "kind": "requirement", "text": "Global cross-cutting requirement."},
    ]
    bf_first = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-check-first")
    bf_first["obligations"] = [
        {"id": "IF-001", "kind": "interface", "text": "Node-authored interface obligation."},
    ]
    bf_retry = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-check-retry")
    bf_retry["obligations"] = [
        {"id": "REQ-001", "kind": "requirement", "text": "Node-authored retry requirement."},
        {"id": "AC-001", "kind": "acceptance", "text": "Node-authored retry acceptance."},
        {"id": "CON-099", "kind": "constraint", "text": "Node-authored gap constraint."},
        {"id": "REQ-098", "kind": "requirement", "text": "Unreferenced node obligation."},
    ]
    spec["business_flow"]["gaps"][0]["obligation_ids"] = ["REQ-001", "CON-099"]
    action_contract = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    action_contract["obligation_ids"] = ["REQ-001"]
    action_contract["inputs"] = [
        {
            "description": "Constraints from business check",
            "from": {"node_id": "behavior-check-first", "output_id": "constraints"},
            "obligation_ids": ["IF-001"],
        }
    ]
    action_contract["outputs"] = [
        {
            "id": "contract-out",
            "description": "Emits retry contract",
            "obligation_ids": ["AC-001", "REQ-001"],
        }
    ]
    action_contract["gap_ids"] = ["gap-retry"]
    store(tmp_path, "specification", spec)

    reader = ProjectionReader()
    # roots and children pages MUST remain strictly root-only (zero bloat)
    biz_roots = projection(reader, tmp_path, "specification", spec["id"], view="business", operation="roots")
    assert [item["id"] for item in biz_roots["global_authority"]] == ["REQ-002", "AUTH-007"]
    biz_children = projection(
        reader, tmp_path, "specification", spec["id"], view="business",
        operation="children", node_id="behavior-intake",
    )
    assert [item["id"] for item in biz_children["global_authority"]] == ["REQ-002", "AUTH-007"]
    impl_roots = projection(reader, tmp_path, "specification", spec["id"], view="implementation", operation="roots")
    assert [item["id"] for item in impl_roots["global_authority"]] == ["REQ-002", "AUTH-007"]

    # implementation detail MUST resolve node.obligation_ids, inputs/outputs.obligation_ids,
    # and attached gaps.obligation_ids from business_flow nodes, deduplicated by id, schema-valid!
    detail = projection(
        reader, tmp_path, "specification", spec["id"], view="implementation",
        operation="detail", node_id="action-contract",
    )
    ids = [item["id"] for item in detail["global_authority"]]
    assert len(ids) == len(set(ids))
    assert ids[:2] == ["REQ-002", "AUTH-007"]
    assert set(ids) == {"REQ-002", "AUTH-007", "REQ-001", "IF-001", "AC-001", "CON-099"}
    assert "REQ-098" not in ids
    by_id = {item["id"]: item for item in detail["global_authority"]}
    assert by_id["REQ-001"]["text"] == "Node-authored retry requirement."
    assert by_id["IF-001"]["text"] == "Node-authored interface obligation."
    assert by_id["AC-001"]["text"] == "Node-authored retry acceptance."
    assert by_id["CON-099"]["text"] == "Node-authored gap constraint."

    # A second implementation node that does NOT reference IF-001 does not get IF-001
    dispatch_detail = projection(
        reader, tmp_path, "specification", spec["id"], view="implementation",
        operation="detail", node_id="action-dispatch",
    )
    dispatch_ids = [item["id"] for item in dispatch_detail["global_authority"]]
    assert set(dispatch_ids) == {"REQ-002", "AUTH-007", "AC-001", "REQ-001", "CON-099"}
    assert "IF-001" not in dispatch_ids
    assert "REQ-098" not in dispatch_ids
