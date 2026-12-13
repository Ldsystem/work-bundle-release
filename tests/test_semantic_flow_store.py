"""Native shared-store behavior for declared Markdown/YAML catalog variants."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_artifact_foundation import _temporary_catalog, isolated_workspace_context
import artifact_inputs
import artifact_store
from artifact_store import (
    ArtifactError, canonical_artifact_path, family_policy,
    load_catalog, read_artifact, rebuild_index,
    select_artifact_policy, serialize_artifact, transition_artifact, write_artifact,
)

CONTRACT = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract"
CATALOG = artifact_store.CURRENT_CATALOG_PATH
LEGACY_CATALOG_V16 = CONTRACT / "legacy/artifact-family-catalog-v16.yaml"


def _seed_variant(catalog_path: Path, family: str, anchors: dict, data: dict, *, state: str = "active", body: str | None = None, bindings: dict | None = None) -> Path:
    policy = select_artifact_policy(family_policy(load_catalog(catalog_path), family), data, catalog_path=catalog_path)
    path = canonical_artifact_path(policy, anchors, identity=data[policy["identity"]["field"]], state=state, bindings=bindings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(serialize_artifact(policy, data, body))
    return path


def example_payload(family: str, *, legacy: bool = False) -> dict:
    if family == "semantic-model" and not legacy:
        scale = yaml.safe_load((CONTRACT / "semantic-scale-example.yaml").read_text())
        data = copy.deepcopy(scale["manifest"])
        data["id"] = "model-ordering"
        return data
    example = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())
    key = {"specification": "specification", "task-plan": "light_plan", "semantic-model": "model"}[family]
    data = copy.deepcopy(example[key])
    if family == "specification":
        data["repository_ids"] = []
    if legacy:
        schema = json.loads((CONTRACT / f"{family}-v2.schema.json").read_text())
        data = {key: value for key, value in data.items() if key in schema["properties"]}
        data["schema_version"] = 1
        if family == "specification":
            for entry in data["source_knowledge"]:
                entry.pop("id")
    elif family == "specification":
        data["schema_version"] = 3
        data["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "Fixture only."}
    elif family == "task-plan":
        data["schema_version"] = 3
    return data


def declared_policy(family: str, data: dict) -> dict:
    return select_artifact_policy(family_policy(load_catalog(CATALOG), family), data, catalog_path=CATALOG)


@pytest.mark.parametrize("family", ["specification", "task-plan"])
@pytest.mark.parametrize("legacy", [False, True])
def test_declared_forms_round_trip_update_and_archive_without_conversion(tmp_path, family, legacy):
    data = example_payload(family, legacy=legacy)
    anchors = {"workspace_root": tmp_path}
    bindings = {"source_spec": data["source_spec_id"]} if family == "task-plan" else None
    if family == "task-plan":
        _seed_variant(CATALOG, "specification", anchors, example_payload("specification", legacy=True),
                      state="active", body="# Exact retained source specification\n")
    body = "# Retained semantic body\n\nHistorical meaning.\n" if legacy else None
    if legacy:
        if family == "task-plan":
            data = {
                **data,
                "status": "completed",
                "outcome": {
                    "summary": "Supplied terminal storage fixture.", "validation_outcomes": [],
                    "controller_assessment": "Supplied for archive testing.",
                    "knowledge_disposition": "No knowledge change in this fixture.",
                },
            }
        seeded = _seed_variant(CATALOG, family, anchors, data, state="active", body=body, bindings=bindings)
        assert seeded.suffix == ".md"
        with pytest.raises(ArtifactError):
            write_artifact(CATALOG, family, anchors, data, state="active", body=body, bindings=bindings)
        record = read_artifact(CATALOG, family, anchors, identity=data["id"], state="active", bindings=bindings)
        assert (record["data"], record["body"]) == (data, body or "")
        assert rebuild_index(CATALOG, family, anchors)["count"] == 1
        source = seeded
        expected_read_back = data
    else:
        written = write_artifact(CATALOG, family, anchors, data, state="active", body=None, bindings=bindings)
        assert written["index_effect"] == "rebuilt"
        assert written["representation"] == "yaml"
        assert Path(written["path"]).suffix == ".yaml"
        record = read_artifact(CATALOG, family, anchors, identity=data["id"], state="active", bindings=bindings)
        assert (record["data"], record["body"]) == (data, "")
        updated = {**data, "last_updated": "2026-11-16"}
        if family == "task-plan":
            updated.update(status="completed", outcome={
                "summary": "Supplied terminal storage fixture.", "validation_outcomes": [],
                "controller_assessment": "Supplied for archive testing.",
                "knowledge_disposition": "No knowledge change in this fixture.",
            })
        result = write_artifact(CATALOG, family, anchors, updated, state="active", body=None, bindings=bindings)
        assert (result["path"], result["schema"]) == (written["path"], written["schema"])
        source = Path(result["path"])
        expected_read_back = updated
    # Archive must move canonical bytes, including historical comments/line endings.
    decorated = source.read_bytes().replace(b"\n", b"\r\n")
    source.write_bytes(decorated)
    archived = transition_artifact(CATALOG, family, anchors, identity=data["id"],
                                   current_state="active", target_state="archived", bindings=bindings)
    assert Path(archived["path"]).read_bytes() == decorated
    assert not source.exists()
    read_back = read_artifact(CATALOG, family, anchors, identity=data["id"], state="archived", bindings=bindings)
    assert read_back["data"] == expected_read_back
    assert archived["digest"] == hashlib.sha256(decorated).hexdigest()


def test_mixed_format_index_and_source_lookup_keep_the_actual_schema(tmp_path):
    anchors = {"workspace_root": tmp_path}
    expected = []
    for legacy in (False, True):
        data = example_payload("specification", legacy=legacy)
        data["id"] += "-legacy" if legacy else "-yaml"
        if legacy:
            path = _seed_variant(CATALOG, "specification", anchors, data, state="active", body="# Preserved legacy semantics\n")
        else:
            result = write_artifact(CATALOG, "specification", anchors, data, state="active", body=None)
            path = Path(result["path"])
        expected.append(path)
        assert artifact_inputs._resolve_spec_paths(tmp_path, {}, {"source_spec_id": data["id"]}) == [expected[-1]]
    index = rebuild_index(CATALOG, "specification", anchors)
    rows = [json.loads(line) for line in Path(index["path"]).read_text().splitlines()]
    assert {row["id"] for row in rows} == {"spec-ordering-yaml", "spec-ordering-legacy"}
    observations = artifact_store._scan_candidates(CATALOG, family_policy(load_catalog(CATALOG), "specification"),
                                                  anchors, ["active", "archived"])
    assert {item["schema"] for item in observations} == {"specification-v2", "specification-v4"}


@pytest.mark.parametrize("other_state", ["active", "archived"])
@pytest.mark.parametrize("malformed", [False, True])
def test_duplicate_formats_refuse_reads_writes_and_moves_before_effects(tmp_path, other_state, malformed):
    anchors = {"workspace_root": tmp_path}
    data = example_payload("specification")
    original = write_artifact(CATALOG, "specification", anchors, data, state="active")
    legacy = example_payload("specification", legacy=True)
    policy = declared_policy("specification", legacy)
    other = canonical_artifact_path(policy, anchors, identity=data["id"], state=other_state)
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"invalid\xff" if malformed else serialize_artifact(policy, legacy, "# Same identity\n"))
    source, index = Path(original["path"]), tmp_path / policy["index"]["path"]
    before = (source.read_bytes(), other.read_bytes(), index.read_bytes())
    for operation in (
        lambda: read_artifact(CATALOG, "specification", anchors, identity=data["id"], state="active"),
        lambda: write_artifact(CATALOG, "specification", anchors, {**data, "title": "Changed"}, state="active"),
        lambda: transition_artifact(CATALOG, "specification", anchors, identity=data["id"],
                                    current_state="active", target_state="archived"),
    ):
        with pytest.raises(ArtifactError) as caught:
            operation()
        assert caught.value.write_effect == "rejected"
        assert (source.read_bytes(), other.read_bytes(), index.read_bytes()) == before
    with pytest.raises(SystemExit):
        artifact_inputs._resolve_spec_paths(tmp_path, {}, {"source_spec_id": data["id"]})
    with pytest.raises(ArtifactError):
        rebuild_index(CATALOG, "specification", anchors)
    assert index.read_bytes() == before[2]


def test_new_payload_cannot_silently_replace_a_legacy_record(tmp_path):
    anchors = {"workspace_root": tmp_path}
    legacy = example_payload("specification", legacy=True)
    old_path = _seed_variant(CATALOG, "specification", anchors, legacy, state="active", body="# Legacy\n")
    before = old_path.read_bytes()
    with pytest.raises(ArtifactError, match="target conflict"):
        write_artifact(CATALOG, "specification", anchors, example_payload("specification"), state="active")
    assert old_path.read_bytes() == before
    assert not old_path.with_suffix(".yaml").exists()


def test_wrong_serialized_version_at_new_location_is_not_a_legacy_fallback(tmp_path):
    anchors = {"workspace_root": tmp_path}
    policy = family_policy(load_catalog(CATALOG), "specification")
    legacy = example_payload("specification", legacy=True)
    path = canonical_artifact_path(policy, anchors, identity=legacy["id"], state="active")
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(legacy))
    before = path.read_bytes()
    with pytest.raises(ArtifactError):
        read_artifact(CATALOG, "specification", anchors, identity=legacy["id"], state="active")
    with pytest.raises(ArtifactError):
        write_artifact(CATALOG, "specification", anchors, legacy, state="active", body="# Body\n")
    assert path.read_bytes() == before
    assert not path.with_suffix(".md").exists()


def test_invalid_other_format_only_stales_projection_and_can_be_repaired(tmp_path):
    anchors = {"workspace_root": tmp_path}
    data = example_payload("specification")
    result = write_artifact(CATALOG, "specification", anchors, data, state="active")
    index = tmp_path / family_policy(load_catalog(CATALOG), "specification")["index"]["path"]
    previous = index.read_bytes()
    legacy = example_payload("specification", legacy=True)
    legacy["id"] = "spec-unrelated"
    policy = declared_policy("specification", legacy)
    sibling = canonical_artifact_path(policy, anchors, identity=legacy["id"], state="active")
    sibling.write_bytes(serialize_artifact(policy, {**legacy, "title": 42}, "# Unchanged\n"))
    invalid_bytes = sibling.read_bytes()
    result = write_artifact(CATALOG, "specification", anchors, {**data, "title": "Updated"}, state="active")
    assert (result["write_effect"], result["index_effect"], result["partial_effect"]) == ("applied", "stale", True)
    assert result["index_diagnostics"][0]["schema"] == "specification-v2"
    assert (index.read_bytes(), sibling.read_bytes()) == (previous, invalid_bytes)
    sibling.write_bytes(serialize_artifact(policy, legacy, "# Unchanged\n"))
    assert rebuild_index(CATALOG, "specification", anchors)["count"] == 2


def test_model_reuses_transitive_reference_owner_and_has_no_lifecycle_machine(tmp_path):
    data = example_payload("semantic-model")
    anchors = {"workspace_root": tmp_path}
    result = write_artifact(CATALOG, "semantic-model", anchors, data, state="current")
    assert result["schema"] == "semantic-model-v2"
    assert Path(result["path"]).relative_to(tmp_path).as_posix() == ".work-bundle/semantic/models/model-ordering.semantic.yaml"
    assert read_artifact(CATALOG, "semantic-model", anchors, identity=data["id"], state="current")["data"] == data
    with pytest.raises(ArtifactError, match="Invalid artifact lifecycle state"):
        transition_artifact(CATALOG, "semantic-model", anchors, identity=data["id"],
                            current_state="current", target_state="archived")


def variant_catalog(tmp_path):
    catalog = _temporary_catalog(tmp_path)
    document = yaml.safe_load(catalog.read_text())
    document["schema_version"] = 2
    policy = document["families"][0]
    original_path = tmp_path / "schemas/note-v1.schema.json"
    original = json.loads(original_path.read_text())
    original["required"].append("schema_version")
    original["properties"]["schema_version"] = {"const": 1}
    original_path.write_text(json.dumps(original))
    current = copy.deepcopy(original)
    current["$id"] = "note-v2"
    current["properties"]["schema_version"] = {"const": 2}
    (tmp_path / "schemas/note-v2.schema.json").write_text(json.dumps(current))
    policy["schema"] = {"id": "note-v2", "path": "schemas/note-v2.schema.json"}
    policy["locator"] = {"template": "artifacts/{state}/{parent}/{id}.yaml", "variables": ["state", "parent", "id"]}
    policy["read_variants"] = [{
        "schema": {"id": "note-v1", "path": "schemas/note-v1.schema.json"},
        "representation": "markdown-front-matter",
        "locator": {"template": "artifacts/{state}/{parent}/{id}.md", "variables": ["state", "parent", "id"]},
    }]
    catalog.write_text(yaml.safe_dump(document))
    return catalog


def test_mixed_formats_keep_locator_namespace_and_reject_same_namespace_collision(tmp_path):
    catalog = variant_catalog(tmp_path)
    anchors = {"workspace_root": tmp_path}
    _seed_variant(catalog, "note", anchors,
                  {"id": "note-001", "parent_id": "parent-001", "schema_version": 1, "value": "ok"},
                  state="active", bindings={"parent": "parent-001"}, body="# Legacy\n")
    result = write_artifact(catalog, "note", anchors,
                            {"id": "note-001", "parent_id": "parent-002", "schema_version": 2, "value": "ok"},
                            state="active", bindings={"parent": "parent-002"})
    assert result["index_effect"] == "rebuilt"
    assert rebuild_index(catalog, "note", anchors)["count"] == 2
    with pytest.raises(ArtifactError, match="target conflict"):
        write_artifact(catalog, "note", anchors,
                       {"id": "note-001", "parent_id": "parent-001", "schema_version": 2, "value": "changed"},
                       state="active", bindings={"parent": "parent-001"})


@pytest.mark.parametrize("change", ["schema-escape", "locator-escape", "schema-identity", "namespace", "duplicate"])
def test_read_variant_policy_is_validated_before_effects(tmp_path, change):
    catalog = variant_catalog(tmp_path)
    document = yaml.safe_load(catalog.read_text())
    variant = document["families"][0]["read_variants"][0]
    if change == "schema-escape":
        variant["schema"]["path"] = "../outside.schema.json"
    elif change == "locator-escape":
        variant["locator"]["template"] = "../artifacts/{state}/{parent}/{id}.md"
    elif change == "schema-identity":
        variant["schema"]["id"] = "missing-v1"
    elif change == "namespace":
        variant["locator"] = {"template": "artifacts/{state}/{id}.md", "variables": ["state", "id"]}
    else:
        document["families"][0]["read_variants"].append(copy.deepcopy(variant))
    catalog.write_text(yaml.safe_dump(document))
    with pytest.raises(ArtifactError):
        load_catalog(catalog)
    assert not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize("reference", ["https://example.invalid/private.schema.json", "../../../outside.schema.json", "outside-file-uri"])
def test_unsafe_schema_reference_refuses_before_reading_or_writing(tmp_path, monkeypatch, reference):
    catalog = _temporary_catalog(tmp_path)
    outside = tmp_path.parent / (tmp_path.name + "-outside.schema.json")
    outside.write_text('{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "string"}')
    schema_path = tmp_path / "schemas/note-v1.schema.json"
    schema = json.loads(schema_path.read_text())
    schema["properties"]["value"] = {"$ref": outside.as_uri() if reference == "outside-file-uri" else reference}
    schema_path.write_text(json.dumps(schema))
    read_text = Path.read_text
    def protected_read(path, *args, **kwargs):
        assert path.resolve() != outside.resolve(), "Refused schema target must not be read"
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", protected_read)
    with pytest.raises(ArtifactError) as caught:
        write_artifact(catalog, "note", {"workspace_root": tmp_path},
                       {"id": "note-001", "parent_id": "parent-001", "value": "ok"},
                       state="active", bindings={"parent": "parent-001"})
    assert caught.value.diagnostic["code"] == "schema.reference"
    assert caught.value.write_effect == "rejected"
    assert not (tmp_path / "artifacts").exists()


def test_same_location_schema_versions_are_one_record_not_duplicate_identity(tmp_path):
    catalog = variant_catalog(tmp_path)
    document = yaml.safe_load(catalog.read_text())
    policy = document["families"][0]
    policy["read_variants"][0].update(representation="yaml", locator=copy.deepcopy(policy["locator"]))
    catalog.write_text(yaml.safe_dump(document))
    anchors = {"workspace_root": tmp_path}
    bindings = {"parent": "parent-001"}
    data = {"id": "note-001", "parent_id": "parent-001", "schema_version": 1, "value": "historical version"}
    seeded = _seed_variant(catalog, "note", anchors, data, state="active", bindings=bindings)
    with pytest.raises(ArtifactError) as write_err:
        write_artifact(catalog, "note", anchors, data, state="active", bindings=bindings)
    assert write_err.value.diagnostic["schema"] == "note-v2"
    assert read_artifact(catalog, "note", anchors, identity=data["id"], state="active", bindings=bindings)["schema"] == "note-v1"
    assert rebuild_index(catalog, "note", anchors)["count"] == 1
    before = seeded.read_bytes()
    archived = transition_artifact(catalog, "note", anchors, identity=data["id"], current_state="active",
                                   target_state="archived", bindings=bindings)
    assert Path(archived["path"]).read_bytes() == before
    assert archived["schema"] == "note-v1"


def test_overlapping_schema_matches_refuse_unambiguous_selection_before_effects(tmp_path):
    catalog = variant_catalog(tmp_path)
    document = yaml.safe_load(catalog.read_text())
    policy = document["families"][0]
    policy["read_variants"][0].update(representation="yaml", locator=copy.deepcopy(policy["locator"]))
    catalog.write_text(yaml.safe_dump(document))
    historical_path = tmp_path / "schemas/note-v1.schema.json"
    historical = json.loads(historical_path.read_text())
    historical["properties"]["schema_version"] = {"const": 2}
    historical_path.write_text(json.dumps(historical))
    data = {"id": "note-001", "parent_id": "parent-001", "schema_version": 2, "value": "ambiguous"}
    # Write strictly validates primary schema only; read/select detects overlapping variant ambiguity.
    written = write_artifact(catalog, "note", {"workspace_root": tmp_path}, data,
                             state="active", bindings={"parent": "parent-001"}, rebuild=False)
    assert written["schema"] == "note-v2"
    with pytest.raises(ArtifactError) as caught:
        read_artifact(catalog, "note", {"workspace_root": tmp_path}, identity="note-001",
                      state="active", bindings={"parent": "parent-001"})
    assert caught.value.diagnostic["code"] == "schema.ambiguous"


def test_resolved_schema_symlink_cannot_escape_asset_root(tmp_path, monkeypatch):
    catalog = _temporary_catalog(tmp_path)
    outside = tmp_path / "outside.schema.json"
    outside.write_text('{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "string"}')
    link = tmp_path / "schemas/link.schema.json"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Schema-link check requires filesystem symlink capability")
    schema_path = tmp_path / "schemas/note-v1.schema.json"
    schema = json.loads(schema_path.read_text())
    schema["properties"]["value"] = {"$ref": "link.schema.json"}
    schema_path.write_text(json.dumps(schema))
    monkeypatch.setattr(artifact_store, "_ASSETS_ROOT", tmp_path / "schemas")
    read_text = Path.read_text
    def protected_read(path, *args, **kwargs):
        assert path.resolve() != outside.resolve(), "Escaping schema symlink must not be read"
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", protected_read)
    with pytest.raises(ArtifactError) as caught:
        write_artifact(catalog, "note", {"workspace_root": tmp_path},
                       {"id": "note-001", "parent_id": "parent-001", "value": "ok"},
                       state="active", bindings={"parent": "parent-001"})
    assert caught.value.diagnostic["code"] == "schema.reference"
    assert not (tmp_path / "artifacts").exists()
