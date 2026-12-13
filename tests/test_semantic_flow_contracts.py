"""Versioned shape and compatibility checks; native graph checks are separate."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

import jsonschema
import pytest
import yaml
from referencing import Registry, Resource


ASSETS = Path(__file__).resolve().parents[1] / "references/assets"
CONTRACT = ASSETS / "orchestration/contract"
NEW_SCHEMAS = (
    "artifact-family-catalog-v2", "specification-v3", "specification-v4",
    "task-plan-v3", "task-plan-v4", "task-v5", "task-v6", "phase-v4",
    "outline-specification-v4", "implementation-review-v4",
    "accepted-task-result-v4", "final-workflow-review-v3", "task-plan-migration-v2",
    "semantic-model-v1", "semantic-flow-v1", "semantic-projection-v1",
    "semantic-model-v2", "semantic-partition-v1", "semantic-projection-v2",
)


def load_schema(name: str) -> dict:
    return json.loads((CONTRACT / f"{name}.schema.json").read_text())


def retrieve_schema(uri: str) -> Resource:
    # All references are maintained local schema dependencies, never the network.
    parsed = urlsplit(uri)
    assert parsed.scheme == "file"
    path = Path(unquote(parsed.path)).resolve()
    assert path.is_relative_to(ASSETS)
    return Resource.from_contents(json.loads(path.read_text()))


REGISTRY = Registry(retrieve=retrieve_schema)


def validate(name: str, value: dict) -> None:
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema",
              "$ref": (CONTRACT / f"{name}.schema.json").as_uri()}
    jsonschema.Draft202012Validator(schema, registry=REGISTRY).validate(value)


@pytest.fixture
def example() -> dict:
    return yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())


@pytest.mark.parametrize("name", NEW_SCHEMAS)
def test_new_schemas_are_well_formed(name):
    jsonschema.Draft202012Validator.check_schema(load_schema(name))


def test_catalog_selects_new_forms_and_preserves_historical_variants():
    catalog = yaml.safe_load((CONTRACT / "artifact-family-catalog-v17.yaml").read_text())
    validate("artifact-family-catalog-v2", catalog)
    families = {family["name"]: family for family in catalog["families"]}
    for name, suffix in (("specification", "spec"), ("task-plan", "task-plan"), ("outline-specification", "outline")):
        policy = families[name]
        assert policy["representation"] == "yaml"
        assert policy["locator"]["template"].endswith(f".{suffix}.yaml")
        variants = policy["read_variants"]
        assert any(v["representation"] == "yaml" and v["locator"]["template"].endswith(f".{suffix}.yaml") for v in variants)
        historical = [v for v in variants if v["representation"] == "markdown-front-matter"]
        assert len(historical) == 1
        assert historical[0]["locator"]["template"].endswith(f".{suffix}.md")
    model = families["semantic-model"]
    assert model["anchor"] == "workspace_root"
    assert model["locator"]["template"] == ".work-bundle/semantic/models/{id}.semantic.yaml"
    assert model["index"]["path"] == ".work-bundle/semantic/index.jsonl"
    assert model["lifecycle"] == {"authority": "current", "states": ["current"], "transitions": {}}


def test_historical_specification_and_light_metadata_still_match_read_variants(example):
    for family, fixture in (("specification", "specification"), ("task-plan", "light_plan")):
        schema_name = family + "-v2"
        old = {key: copy.deepcopy(value) for key, value in example[fixture].items()
               if key in load_schema(schema_name)["properties"]}
        old["schema_version"] = 1
        if family == "specification":
            for authority in old["source_knowledge"]:
                authority.pop("id")
        validate(schema_name, old)


def test_partition_manifest_and_bounded_projection_examples():
    value = yaml.safe_load((CONTRACT / "semantic-scale-example.yaml").read_text())
    validate("semantic-model-v2", value["manifest"])
    validate("semantic-partition-v1", value["partition"])
    for projection in value["projections"].values():
        validate("semantic-projection-v2", projection)
        assert "task_map" not in projection
    assert value["projections"]["deferred_edges"]["relations"]
    assert all(node.get("boundary") for node in value["projections"]["deferred_edges"]["nodes"])
    invalid = copy.deepcopy(value["projections"]["model_children"])
    invalid["limits"]["max_nodes"] = 1
    with pytest.raises(jsonschema.ValidationError):
        validate("semantic-projection-v2", invalid)
    invalid = copy.deepcopy(value["manifest"])
    invalid["partitions"][0]["path"] = "../outside.yaml"
    with pytest.raises(jsonschema.ValidationError):
        validate("semantic-model-v2", invalid)


def test_representative_model_and_two_flows(example):
    validate("semantic-model-v1", example["model"])
    validate("specification-v3", example["specification"])
    flow = example["specification"]["business_flow"]
    validator_occurrences = [node for node in flow["nodes"]
                             if node.get("entity_ref", {}).get("node_id") == "entity-validator"]
    assert len({node["id"] for node in validator_occurrences}) == 2
    # A stable entity may be renamed or moved while references retain its identity.
    model = copy.deepcopy(example["model"])
    entity = next(node for node in model["nodes"] if node["id"] == "entity-validator")
    entity.update(title="Constraint checker", parent_id="entity-dispatch")
    validate("semantic-model-v1", model)


def test_captured_codegraph_route_needs_no_model_or_live_provider(example):
    flow = example["codegraph_business_flow"]
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema",
              "$ref": (CONTRACT / "semantic-flow-v1.schema.json").as_uri() + "#/$defs/businessFlow"}
    jsonschema.Draft202012Validator(schema, registry=REGISTRY).validate(flow)
    reference = flow["nodes"][0]["source_refs"][0]
    assert reference["source_node_id"] == "symbol:dispatch.ts:retryOrder"
    assert "entity_ref" not in flow["nodes"][0]
    assert flow["nodes"][1]["semantic_state"] == "proposed"


def test_optional_node_payloads_and_no_assessed_gap(example):
    spec = copy.deepcopy(example["specification"])
    spec["business_flow"].pop("observations")
    spec["business_flow"].pop("gaps")
    for node in spec["implementation_flow"]["nodes"]:
        node.pop("gap_ids")
    validate("specification-v3", spec)
    minimal = {"nodes": [{"id": "group-intake", "title": "Intake", "summary": "Group intake behavior.",
                           "repository_ids": []}]}
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema",
              "$ref": (CONTRACT / "semantic-flow-v1.schema.json").as_uri() + "#/$defs/graph"}
    validator = jsonschema.Draft202012Validator(schema, registry=REGISTRY)
    validator.validate(minimal)
    malformed = copy.deepcopy(minimal)
    malformed["nodes"][0].pop("id")
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(malformed)


def test_linked_light_and_standalone_light_retain_one_record(example):
    light = example["light_plan"]
    validate("task-plan-v3", light)
    standalone = copy.deepcopy(light)
    standalone["source_spec_id"] = None
    for step in standalone["steps"]:
        step.pop("source_ids")
        step.pop("source_node_ids")
    validate("task-plan-v3", standalone)
    standalone.update(status="completed", outcome={
        "summary": "Retained accepted constraints.", "validation_outcomes": ["Focused retry check passed."],
        "controller_assessment": "Supplied terminal disposition.", "knowledge_disposition": "Existing authority unchanged.",
    }, products=[{"repository_id": "fulfillment", "path": "src/dispatch.ts"}])
    validate("task-plan-v3", standalone)


@pytest.mark.parametrize("key", ["model_children", "business_detail", "unavailable_model"])
def test_scoped_projection_shapes(example, key):
    validate("semantic-projection-v1", example["projections"][key])


def test_projection_scope_does_not_mix_model_and_specification_views(example):
    projection = copy.deepcopy(example["projections"]["model_children"])
    projection["scope"]["view"] = "business"
    with pytest.raises(jsonschema.ValidationError):
        validate("semantic-projection-v1", projection)
    projection = copy.deepcopy(example["projections"]["business_detail"])
    projection.pop("global_authority")
    with pytest.raises(jsonschema.ValidationError):
        validate("semantic-projection-v1", projection)


@pytest.mark.parametrize("case", ["unknown-node-field", "missing-output-id", "invented-gap-kind",
                                  "unclassified-knowledge", "authority-without-id", "uncaptured-codegraph"])
def test_spec_rejects_invalid_payload_shapes(example, case):
    spec = copy.deepcopy(example["specification"])
    nodes = spec["business_flow"]["nodes"]
    if case == "unknown-node-field":
        nodes[0]["completion_status"] = "accepted"
    elif case == "missing-output-id":
        nodes[1]["outputs"][0].pop("id")
    elif case == "invented-gap-kind":
        spec["business_flow"]["gaps"][0]["kind"] = "uninvestigated"
    elif case == "unclassified-knowledge":
        nodes[0]["context"] = {"knowledge": [{"reference": {"type": "source_note", "id": "note-x", "relation": "observes"}, "role": "context"}]}
    elif case == "authority-without-id":
        spec["source_knowledge"][0].pop("id")
    else:
        spec["business_flow"]["source_basis"] = {"kind": "codegraph", "availability": "available",
                                                  "summary": "Missing captured probe", "repository_ids": ["orders"]}
    with pytest.raises(jsonschema.ValidationError):
        validate("specification-v3", spec)


def test_standalone_links_and_nonterminal_outcome_are_invalid(example):
    light = copy.deepcopy(example["light_plan"])
    light["source_spec_id"] = None
    with pytest.raises(jsonschema.ValidationError):
        validate("task-plan-v3", light)
    light = copy.deepcopy(example["light_plan"])
    light["outcome"] = {"summary": "done", "validation_outcomes": [], "controller_assessment": "done",
                        "knowledge_disposition": "none"}
    with pytest.raises(jsonschema.ValidationError):
        validate("task-plan-v3", light)


def task_record(version: int) -> dict:
    return {
        "artifact_type": "task", "schema_version": version, "id": "task-retry", "plan_id": "plan-ordering",
        "phase_id": "phase-ordering", "name": "Retain constraints", "status": "planned", "order": 1,
        "task_type": "code", "date_created": "2026-11-15", "last_updated": "2026-11-15",
        "source_ids": ["REQ-001"], "source_obligations": [{"source_id": "REQ-001", "semantic": "Retain constraints."}],
        "truth_basis": {"purpose": "Retain constraints", "as_is_evidence": ["Captured retry source"],
                        "decision_authority": ["User request"], "expected_delta": ["Retain constraints"], "conflict_status": "clear"},
        "depends_on": [], "source_files": ["src/dispatch.ts"], "target_files": ["src/dispatch.ts"],
        "target_symbols": ["retryOrder"], "interfaces": {"external_targets": []}, "steps": ["Retain constraints"],
        "validation": [{"kind": "inspection", "mechanism": "Inspect the request contract."}],
        "evidence_capability": {"result": "mapped", "reason": "Contract inspection", "invariants": []},
        "completion_criteria": ["Retained constraints are consumed"], "methodology": {"primary": "direct"},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": False}, "allocated_rules": [], "allocated_skills": [],
        "handoff_contract": "executor-result-v1" if version == 2 else "executor-result-v2",
    }


@pytest.mark.parametrize("version", [2, 3])
def test_task_historical_serialized_versions_remain_valid(version):
    task = task_record(version)
    validate("task-v4", task)
    validate("task-v5", task)
    task["source_node_ids"] = ["action-contract"]
    with pytest.raises(jsonschema.ValidationError):
        validate("task-v5", task)


def test_forward_task_links_have_an_explicit_serialized_version():
    task = task_record(4)
    task["source_node_ids"] = ["action-contract", "behavior-check-retry"]
    validate("task-v5", task)
    with pytest.raises(jsonschema.ValidationError):
        validate("task-v4", task)
    task["source_node_ids"].append("action-contract")
    with pytest.raises(jsonschema.ValidationError):
        validate("task-v5", task)


def test_native_invalid_graph_cases_are_shapes_not_a_fake_validator(example):
    cases = {case["id"]: case for case in example["native_invalid_cases"]}
    for name in ("duplicate-node-id", "dangling-relation", "containment-cycle"):
        model = copy.deepcopy(example["model"])
        case = cases[name]
        if case["operation"] == "append-node":
            model["nodes"].append(case["value"])
        elif case["operation"] == "append-relation":
            model["relations"].append(case["value"])
        else:
            next(node for node in model["nodes"] if node["id"] == case["node_id"])["parent_id"] = case["parent_id"]
        # These must be rejected by the later native graph reader/writer, not JSON Schema.
        validate("semantic-model-v1", model)
    spec = copy.deepcopy(example["specification"])
    spec["business_flow"]["nodes"][2]["inputs"][0]["from"] = cases["dangling-output"]["value"]
    validate("specification-v3", spec)


def test_resolved_open_questions_retain_schema_validity(example):
    spec = copy.deepcopy(example["specification"])
    question = copy.deepcopy(spec["context"]["questions"][0])
    question.update(
        blocking=True,
        status="resolved",
        resolved=True,
        resolution="Retained in canonical context after decision settlement.",
        decision_id="DEC-1",
    )
    spec["context"]["questions"] = [question]
    validate("specification-v3", spec)

    invalid = copy.deepcopy(spec)
    invalid["context"]["questions"][0]["status"] = "bogus"
    with pytest.raises(jsonschema.ValidationError):
        validate("specification-v3", invalid)


def test_advised_options_accepts_legacy_strings_and_typed_tendency_objects(example):
    tendencies = (
        "fundamental",
        "incremental-compromise",
        "transitional-compromise",
        "conservative-deferral",
        "convenience-tradeoff",
    )

    # Legacy plain string[] remains valid.
    legacy_spec = copy.deepcopy(example["specification"])
    legacy_spec["context"]["questions"][0]["advised_options"] = [
        "Keep payment retries out of scope for this slice",
    ]
    validate("specification-v3", legacy_spec)

    # Typed option objects across all 5 tendency enum values (minimal, full, and mixed with legacy string).
    typed_options = [
        {
            "id": f"opt-{idx}",
            "label": f"Option {idx}",
            "tendency": tendency,
            "summary": f"Resolves scope via {tendency}.",
            "tradeoffs": f"Remaining debt for {tendency}.",
            "recommended": idx == 0,
        }
        for idx, tendency in enumerate(tendencies)
    ]
    minimal_option = {
        "label": "Minimal typed option",
        "tendency": "fundamental",
        "summary": "Resolves root cause directly.",
    }
    typed_spec = copy.deepcopy(example["specification"])
    typed_spec["context"]["questions"][0]["advised_options"] = [
        *typed_options,
        minimal_option,
        "Legacy string option alongside typed options",
    ]
    validate("specification-v3", typed_spec)


@pytest.mark.parametrize(
    "bad_option",
    [
        "",
        {"tendency": "fundamental", "summary": "Missing label"},
        {"label": "Missing tendency", "summary": "No tendency field"},
        {"label": "Missing summary", "tendency": "fundamental"},
        {"label": "Unknown tendency", "tendency": "quick-hack", "summary": "Invalid enum"},
        {"label": "Extra field", "tendency": "fundamental", "summary": "Closed object", "extra": True},
        {"label": "Bad recommended", "tendency": "fundamental", "summary": "Must be bool", "recommended": "yes"},
        {"id": "", "label": "Empty id", "tendency": "fundamental", "summary": "Invalid id"},
        {"label": "Empty tradeoffs", "tendency": "fundamental", "summary": "Valid summary", "tradeoffs": ""},
    ],
)
def test_advised_options_rejects_malformed_entries(example, bad_option):
    spec = copy.deepcopy(example["specification"])
    spec["context"]["questions"][0]["advised_options"] = [bad_option]
    with pytest.raises(jsonschema.ValidationError):
        validate("specification-v3", spec)
