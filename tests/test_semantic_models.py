"""Native model persistence and public command boundaries, without a graph provider."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context
from test_semantic_flow_contracts import CONTRACT, validate
from artifact_store import serialize_artifact
from dispatcher import build_parser
from semantic_models import STRUCTURAL_FIELDS, model_path, model_policy, read_model_record


@pytest.fixture
def example(tmp_path, isolated_workspace_context):
    value = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())
    metadata_path = tmp_path / ".work-bundle/project.yaml"
    metadata = yaml.safe_load(metadata_path.read_text())
    registry_path = tmp_path / "home/.work-bundle/registry/projects.yaml"
    registry = yaml.safe_load(registry_path.read_text())
    bindings = registry["device_bindings"][metadata["workspace"]["id"]]["repositories"]
    for identity in ("orders", "fulfillment"):
        member = copy.deepcopy(metadata["source_repositories"][0])
        member.update(id=identity, workspace_binding={"type": "member", "name": identity})
        metadata["source_repositories"].append(member)
        (tmp_path / identity).mkdir()
        bindings[identity] = {**bindings["source"], "project_root": str(tmp_path / identity)}
    metadata_path.write_text(yaml.safe_dump(metadata))
    registry_path.write_text(yaml.safe_dump(registry))
    value["model"]["workspace_id"] = metadata["workspace"]["id"]
    value["specification"]["schema_version"] = 3
    value["specification"]["semantic_model_disposition"] = {
        "disposition": "not-needed",
        "rationale": "Example fixture does not change durable model.",
    }
    value["light_plan"]["schema_version"] = 3
    return value


def invoke(root, command, *flags):
    args = build_parser().parse_args([command, "--workspace-root", str(root), *flags])
    return args.func(args)


def write_model(root, example, *, identity="model-ordering", semantic=None):
    path = root / "model-input.yaml"
    path.write_text(yaml.safe_dump(semantic if semantic is not None else {
        key: value for key, value in example["model"].items() if key not in STRUCTURAL_FIELDS}))
    invoke(root, "write-semantic-model", "--content-file", str(path), "--id", identity)
    return model_path(root, identity)


def test_public_model_roundtrip_update_and_observational_listing(tmp_path, example, capsys):
    path = write_model(tmp_path, example)
    written = json.loads(capsys.readouterr().out)
    assert written["write_effect"] == "applied"
    assert written["index_effect"] == "rebuilt"
    before = read_model_record(tmp_path, "model-ordering")["data"]
    validate("semantic-model-v1", before)
    expected = copy.deepcopy(example["model"])
    for field in ("nodes", "relations"):
        before[field].sort(key=lambda item: item["id"])
        expected[field].sort(key=lambda item: item["id"])
    assert "status" not in before and before == expected
    changed = copy.deepcopy(example)
    entity = next(node for node in changed["model"]["nodes"] if node["id"] == "entity-validator")
    entity.update(title="Constraint checker", parent_id="entity-dispatch")
    write_model(tmp_path, changed)
    capsys.readouterr()
    assert sorted(read_model_record(tmp_path, "model-ordering")["data"]["nodes"], key=lambda item: item["id"]) == sorted(changed["model"]["nodes"], key=lambda item: item["id"])
    index = tmp_path / ".work-bundle/semantic/index.jsonl"
    index.unlink()
    bytes_before = path.read_bytes()
    invoke(tmp_path, "list-semantic-models")
    row = json.loads(capsys.readouterr().out)
    assert row["id"] == "model-ordering" and row["workspace_id"] == "wb-artifact-foundation"
    assert row["path"] == str(path)
    assert not index.exists() and path.read_bytes() == bytes_before


@pytest.mark.parametrize("case,code", [("duplicate", "semantic.duplicate-id"), ("dangling", "semantic.dangling-reference"),
                                      ("cycle", "semantic.containment-cycle"), ("override", "semantic.structural-override"),
                                      ("repository", "presentation.repository"), ("output", "semantic.dangling-reference")])
def test_invalid_authoring_refuses_before_any_persistence(tmp_path, example, case, code):
    semantic = {key: value for key, value in example["model"].items() if key not in STRUCTURAL_FIELDS}
    if case == "duplicate":
        semantic["nodes"].append(copy.deepcopy(semantic["nodes"][0]))
    elif case == "dangling":
        semantic["relations"][0]["target_id"] = "entity-missing"
    elif case == "cycle":
        semantic["nodes"][0]["parent_id"] = "entity-validator"
    elif case == "override":
        semantic["workspace_id"] = "wb-other"
    elif case == "repository":
        semantic["nodes"][0]["repository_ids"] = ["undeclared"]
    else:
        semantic["nodes"][0]["inputs"] = [{"description": "Missing output", "from": {"node_id": "entity-validator", "output_id": "absent"}}]
    with pytest.raises(SystemExit) as error:
        write_model(tmp_path, example, semantic=semantic)
    assert error.value.diagnostic["code"] == code
    assert not (tmp_path / ".work-bundle/semantic").exists()


def test_discovery_failure_is_distinct_from_absence_and_exact_reads_are_independent(tmp_path, example, capsys):
    invoke(tmp_path, "list-semantic-models")
    assert capsys.readouterr().out == ""
    bad = model_path(tmp_path, "model-bad")
    bad.parent.mkdir(parents=True)
    bad.write_text("not: a semantic model\n")
    with pytest.raises(SystemExit) as error:
        invoke(tmp_path, "list-semantic-models")
    output = capsys.readouterr()
    assert error.value.code == 1 and output.out == ""
    assert json.loads(output.err)["diagnostics"][0]["path"] == str(bad)
    # Seed one valid record without rebuilding an index over the deliberately bad sibling.
    good = model_path(tmp_path, "model-ordering")
    good.write_bytes(serialize_artifact(model_policy(), example["model"]))
    invoke(tmp_path, "read-semantic-model", "--id", "model-ordering")
    projection = json.loads(capsys.readouterr().out)
    validate("semantic-projection-v2", projection)
    assert projection["nodes"] and projection["scope"]["source_id"] == "model-ordering"
    with pytest.raises(SystemExit):
        invoke(tmp_path, "list-semantic-models")
    output = capsys.readouterr()
    assert json.loads(output.out)["id"] == "model-ordering" and json.loads(output.err)["diagnostics"]


def test_foreign_workspace_record_does_not_appear_as_current(tmp_path, example):
    example["model"]["workspace_id"] = "wb-other"
    path = model_path(tmp_path, "model-ordering")
    path.parent.mkdir(parents=True)
    path.write_bytes(serialize_artifact(model_policy(), example["model"]))
    with pytest.raises(SystemExit) as error:
        read_model_record(tmp_path, "model-ordering")
    assert error.value.diagnostic["code"] == "semantic.workspace"


def test_writer_preserves_partial_effect_and_repairs_malformed_target(tmp_path, example, capsys):
    bad = model_path(tmp_path, "model-bad")
    bad.parent.mkdir(parents=True)
    bad.write_text("id: [unterminated\n")
    path = write_model(tmp_path, example)
    result = json.loads(capsys.readouterr().out)
    assert path.exists() and result["write_effect"] == "applied"
    assert result["index_effect"] == "stale" and result["partial_effect"] is True
    assert result["index_diagnostics"][0]["path"] == str(bad)
    write_model(tmp_path, example, identity="model-bad")
    result = json.loads(capsys.readouterr().out)
    assert result["index_effect"] == "rebuilt" and result["partial_effect"] is False
    assert read_model_record(tmp_path, "model-bad")["data"]["id"] == "model-bad"


def test_public_entrypoint_emits_jsonl_and_one_scoped_json(tmp_path, example, capsys):
    write_model(tmp_path, example)
    capsys.readouterr()
    script = Path(__file__).resolve().parents[1] / "scripts/orch.py"
    for command, flags in (("list-semantic-models", []), ("read-semantic-model", ["--id", "model-ordering", "--scope", "detail", "--node-id", "entity-validator"])):
        result = subprocess.run([sys.executable, str(script), command, "--workspace-root", str(tmp_path), *flags], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        if command == "list-semantic-models":
            assert data["id"] == "model-ordering"
        else:
            validate("semantic-projection-v2", data)
            assert data["selected_detail"]["id"] == "entity-validator"


def test_workspace_semantic_model_rejects_proposed_on_write_and_amend_while_preserving_reads(tmp_path, example, capsys):
    semantic = {key: value for key, value in example["model"].items() if key not in STRUCTURAL_FIELDS}
    bad_semantic = copy.deepcopy(semantic)
    bad_semantic["nodes"][0]["semantic_state"] = "proposed"
    with pytest.raises(SystemExit) as error:
        write_model(tmp_path, example, semantic=bad_semantic)
    assert error.value.diagnostic["code"] == "semantic.scope"
    assert not (tmp_path / ".work-bundle/semantic").exists()

    write_model(tmp_path, example)
    capsys.readouterr()
    current = read_model_record(tmp_path, "model-ordering")
    amend_file = tmp_path / "amend-proposed.yaml"
    proposed_node = copy.deepcopy(current["data"]["nodes"][0])
    proposed_node["semantic_state"] = "proposed"
    amend_file.write_text(yaml.safe_dump({"nodes": [proposed_node]}))
    with pytest.raises(SystemExit) as error:
        invoke(tmp_path, "amend-semantic-model", "--id", "model-ordering", "--expected-digest", current["digest"], "--content-file", str(amend_file))
    assert error.value.diagnostic["code"] == "semantic.scope"
    assert read_model_record(tmp_path, "model-ordering")["digest"] == current["digest"]

    # Pre-existing persisted historical models with semantic_state=proposed stay readable and repairable.
    legacy = copy.deepcopy(example["model"])
    legacy["id"] = "model-legacy-proposed"
    legacy["nodes"][0]["semantic_state"] = "proposed"
    legacy_path = model_path(tmp_path, "model-legacy-proposed")
    legacy_path.write_bytes(serialize_artifact(model_policy(), legacy))
    assert read_model_record(tmp_path, "model-legacy-proposed")["data"]["nodes"][0]["semantic_state"] == "proposed"
    invoke(tmp_path, "migrate-semantic-model", "--id", "model-legacy-proposed", "--dry-run")
    migration = json.loads(capsys.readouterr().out)
    invoke(tmp_path, "migrate-semantic-model", "--id", "model-legacy-proposed", "--apply", "--expected-digest", migration["source_digest"])
    capsys.readouterr()
    migrated = read_model_record(tmp_path, "model-legacy-proposed")
    repaired_node = copy.deepcopy(migrated["data"]["nodes"][0])
    repaired_node["semantic_state"] = "authored-current"
    repair_file = tmp_path / "amend-repair.yaml"
    repair_file.write_text(yaml.safe_dump({"nodes": [repaired_node]}))
    invoke(tmp_path, "amend-semantic-model", "--id", "model-legacy-proposed", "--expected-digest", migrated["digest"], "--content-file", str(repair_file))
    capsys.readouterr()
    assert read_model_record(tmp_path, "model-legacy-proposed")["data"]["nodes"][0]["semantic_state"] == "authored-current"
