"""Observable partition publication, selected mutation and derived index recovery."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context
from test_semantic_models import example, invoke, write_model
from test_semantic_flow_contracts import CONTRACT, validate
from artifact_store import ArtifactError, serialize_artifact
from semantic_models import model_path, model_policy, read_model_record
from semantic_commands import amend_model, migrate_model
from semantic_store import PART_BYTES, PART_ITEMS, digest, encode, load_source, part_path, read_manifest
from semantic_index import ensure_model_index, index_path


def logical(data):
    value = copy.deepcopy(data)
    for field in ("nodes", "relations"):
        if field in value:
            value[field] = sorted(value[field], key=lambda item: item["id"])
    return value


def seed_legacy(root, data):
    path = model_path(root, data["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(serialize_artifact(model_policy(), data))
    return path


def test_new_writer_parts_bounded_and_index_has_independent_closure(tmp_path, example, capsys):
    model = example["model"]
    parent = model["nodes"][0]
    for index in range(280):
        model["nodes"].append({"id": f"component-{index:04d}", "title": f"Component {index}",
                               "summary": "A bounded component.", "kind": "component",
                               "repository_ids": ["orders"], "parent_id": parent["id"]})
    path = write_model(tmp_path, example)
    result = json.loads(capsys.readouterr().out)
    assert result["index_effect"] == "rebuilt", result
    manifest, generation = read_manifest(tmp_path, model["id"])
    validate("semantic-model-v2", manifest)
    assert len(manifest["partitions"]) >= 3
    for descriptor in manifest["partitions"]:
        assert descriptor["node_count"] + descriptor["relation_count"] <= PART_ITEMS
        assert descriptor["bytes"] <= PART_BYTES
        raw = part_path(tmp_path, model["id"], descriptor).read_bytes()
        assert digest(raw) == descriptor["digest"] and len(raw) == descriptor["bytes"]
    assert logical(load_source(tmp_path, model["id"])["data"]) == logical(model)
    with ensure_model_index(tmp_path, model["id"]) as connection:
        assert connection.execute("SELECT count(*) FROM nodes WHERE source_id=?", (model["id"],)).fetchone()[0] == len(model["nodes"])
        assert connection.execute("SELECT depth FROM ancestors WHERE source_id=? AND node_id=? AND ancestor_id=?",
                                  (model["id"], "component-0279", parent["id"])).fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM ancestor_relations WHERE source_id=?", (model["id"],)).fetchone()[0] > 0
        assert connection.execute("SELECT payload FROM contexts WHERE source_id=?", (model["id"],)).fetchone()
        query = "SELECT id FROM nodes WHERE source_id=? AND parent_id=? ORDER BY id LIMIT 1"
        assert "nodes_parent" in str([tuple(row) for row in connection.execute("EXPLAIN QUERY PLAN " + query, (model["id"], parent["id"]))])
    assert path.read_bytes() == encode(manifest)


def test_explicit_migration_lossless_dry_run_source_collision_and_historical_read(tmp_path, example, capsys):
    path = seed_legacy(tmp_path, example["model"])
    before = path.read_bytes()
    assert read_model_record(tmp_path, example["model"]["id"])["data"] == example["model"]
    invoke(tmp_path, "migrate-semantic-model", "--id", example["model"]["id"], "--dry-run")
    preview = json.loads(capsys.readouterr().out)
    assert preview["write_effect"] == "none" and path.read_bytes() == before
    assert not (tmp_path / ".work-bundle/semantic/parts").exists()
    path.write_bytes(before + b"\n")
    with pytest.raises(ArtifactError) as error:
        migrate_model(tmp_path, example["model"]["id"], apply=True, expected_digest=preview["source_digest"])
    assert error.value.diagnostic["code"] == "semantic.source-changed"
    path.write_bytes(before)
    invoke(tmp_path, "migrate-semantic-model", "--id", example["model"]["id"], "--apply", "--expected-digest", preview["source_digest"])
    assert json.loads(capsys.readouterr().out)["write_effect"] == "applied"
    assert logical(load_source(tmp_path, example["model"]["id"])["data"]) == logical(example["model"])


def test_selected_amendment_preserves_siblings_and_refuses_invalid_closure(tmp_path, example, capsys):
    write_model(tmp_path, example)
    capsys.readouterr()
    before = load_source(tmp_path, example["model"]["id"])
    node = copy.deepcopy(before["data"]["nodes"][0]);node["summary"] = "New authored summary."
    amended = amend_model(tmp_path, example["model"]["id"], {"nodes": [node]}, before["digest"])
    assert amended["index_effect"] == "rebuilt"
    after = load_source(tmp_path, example["model"]["id"])
    old_paths = {descriptor["path"] for descriptor, _ in before["parts"]}
    new_paths = {descriptor["path"] for descriptor, _ in after["parts"]}
    assert len(old_paths - new_paths) == 1 and len(new_paths - old_paths) == 1
    assert all(not (tmp_path / path).exists() for path in old_paths - new_paths)
    assert all((tmp_path / path).exists() for path in new_paths)
    with pytest.raises(ArtifactError) as error:
        amend_model(tmp_path, example["model"]["id"], {"remove_node_ids": [node["id"]]}, after["digest"])
    assert error.value.diagnostic["code"] == "semantic.dangling-reference"
    assert read_manifest(tmp_path, example["model"]["id"])[1] == after["digest"]
    with pytest.raises(ArtifactError) as error:
        amend_model(tmp_path, example["model"]["id"], {"nodes": [node]}, before["digest"])
    assert error.value.diagnostic["code"] == "semantic.source-changed"


@pytest.mark.parametrize("after_replace", [False, True])
def test_interrupted_manifest_publication_leaves_complete_generation(tmp_path, example, capsys, monkeypatch, after_replace):
    import semantic_store
    write_model(tmp_path, example);capsys.readouterr()
    before = load_source(tmp_path, example["model"]["id"])
    node = copy.deepcopy(before["data"]["nodes"][0]);node["summary"] = "Published if replacement succeeded."
    original = semantic_store.atomic_write_bytes
    def interrupted(path, raw):
        if path == model_path(tmp_path, example["model"]["id"]):
            if after_replace:original(path, raw)
            raise OSError("simulated publication interruption")
        original(path, raw)
    monkeypatch.setattr(semantic_store, "atomic_write_bytes", interrupted)
    with pytest.raises(ArtifactError if after_replace else OSError) as error:
        amend_model(tmp_path, example["model"]["id"], {"nodes": [node]}, before["digest"])
    if after_replace:
        assert error.value.write_effect == "applied" and error.value.index_effect == "stale"
    after = load_source(tmp_path, example["model"]["id"])
    assert (after["digest"] != before["digest"]) == after_replace
    expected = copy.deepcopy(before["data"])
    if after_replace:
        expected["nodes"] = [node if item["id"] == node["id"] else item for item in expected["nodes"]]
    assert logical(after["data"]) == logical(expected)


def test_warm_external_part_edit_refused_even_with_restored_mtime(tmp_path, example, capsys):
    write_model(tmp_path, example);capsys.readouterr()
    source = load_source(tmp_path, example["model"]["id"])
    descriptor = source["manifest"]["partitions"][0]
    path = part_path(tmp_path, example["model"]["id"], descriptor)
    stat = path.stat();raw = path.read_bytes()
    replacement = raw.replace(b"summary:", b"summarY:", 1)
    assert replacement != raw and len(replacement) == len(raw)
    path.write_bytes(replacement);os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ArtifactError) as error:
        with ensure_model_index(tmp_path, example["model"]["id"]):pass
    assert error.value.diagnostic["code"] == "semantic.source-changed"
    path.write_bytes(raw)
    with ensure_model_index(tmp_path, example["model"]["id"]) as connection:
        assert connection.execute("SELECT count(*) FROM nodes").fetchone()[0] == len(example["model"]["nodes"])


def test_index_deletion_corruption_and_manifest_external_edit_rebuild(tmp_path, example, capsys):
    write_model(tmp_path, example);capsys.readouterr()
    identity = example["model"]["id"]
    for content in (None, b"corrupt local projection"):
        index_path(tmp_path).unlink(missing_ok=True)
        if content:index_path(tmp_path).write_bytes(content)
        with ensure_model_index(tmp_path, identity) as connection:
            assert connection.execute("SELECT count(*) FROM nodes").fetchone()[0] == len(example["model"]["nodes"])
    path = model_path(tmp_path, identity)
    manifest = yaml.safe_load(path.read_text());manifest["title"] = "Out of band authored title"
    path.write_bytes(encode(manifest))
    with ensure_model_index(tmp_path, identity) as connection:
        row = connection.execute("SELECT generation,metadata FROM sources WHERE source_id=?", (identity,)).fetchone()
        assert row["generation"] == digest(path.read_bytes())
        assert json.loads(row["metadata"])["title"] == manifest["title"]


def test_committed_source_and_retired_parts_recover_after_index_refresh_failure(tmp_path, example, capsys, monkeypatch):
    import semantic_index
    from artifact_store import _fail
    write_model(tmp_path, example);capsys.readouterr()
    identity = example["model"]["id"]
    before = load_source(tmp_path, identity)
    node = copy.deepcopy(before["data"]["nodes"][0]);node["summary"] = "Committed despite unavailable derived cache."
    original = semantic_index.ensure_model_index
    def unavailable(*args, **kwargs):
        _fail("Simulated unavailable derived projection", code="semantic.index-unavailable")
    monkeypatch.setattr(semantic_index, "ensure_model_index", unavailable)
    result = amend_model(tmp_path, identity, {"nodes": [node]}, before["digest"])
    assert result["write_effect"] == "applied" and result["index_effect"] == "stale" and result["partial_effect"]
    after = load_source(tmp_path, identity)
    assert after["digest"] != before["digest"]
    assert any(not part_path(tmp_path, identity, descriptor).exists() for descriptor, _ in before["parts"])
    monkeypatch.setattr(semantic_index, "ensure_model_index", original)
    invoke(tmp_path, "index-semantic-model", "--id", identity)
    assert json.loads(capsys.readouterr().out)["generation"] == after["digest"]
    with ensure_model_index(tmp_path, identity) as connection:
        payload = connection.execute("SELECT summary FROM nodes WHERE source_id=? AND id=?", (identity, node["id"])).fetchone()[0]
        assert json.loads(payload)["summary"] == node["summary"]


def test_concurrent_selected_writers_have_one_exact_basis_winner(tmp_path, example, capsys):
    write_model(tmp_path, example);capsys.readouterr()
    source = load_source(tmp_path, example["model"]["id"])
    def update(title):
        try:return amend_model(tmp_path, example["model"]["id"], {"title": title}, source["digest"])["write_effect"]
        except ArtifactError as error:return error.diagnostic["code"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(update, ["First title", "Second title"]))
    assert sorted(outcomes) == ["applied", "semantic.source-changed"]
    assert load_source(tmp_path, example["model"]["id"])["data"]["title"] in {"First title", "Second title"}


def test_busy_index_is_retained_and_v1_warm_read_avoids_full_payload(tmp_path, example, monkeypatch):
    import semantic_index
    seed_legacy(tmp_path, example["model"])
    identity = example["model"]["id"]
    with ensure_model_index(tmp_path, identity) as connection:
        assert json.loads(connection.execute("SELECT manifest FROM sources").fetchone()[0]) == {"schema_version": 1}
    def no_full_load(*args, **kwargs):
        raise AssertionError("warm v1 read decoded complete canonical payload")
    monkeypatch.setattr(semantic_index, "load_source", no_full_load)
    with ensure_model_index(tmp_path, identity) as connection:
        assert connection.execute("SELECT count(*) FROM nodes").fetchone()[0] == len(example["model"]["nodes"])
    before = index_path(tmp_path).read_bytes()
    held = sqlite3.connect(index_path(tmp_path))
    held.execute("BEGIN EXCLUSIVE")
    original_connect = sqlite3.connect
    class BusyConnection:
        def __init__(self, connection):
            self.connection = connection
        def __setattr__(self, name, value):
            if name == "row_factory":self.connection.row_factory = value
            else:object.__setattr__(self, name, value)
        def execute(self, query, *args):
            return self.connection.execute("PRAGMA busy_timeout=0" if query.startswith("PRAGMA busy_timeout") else query, *args)
        def __getattr__(self, name):return getattr(self.connection, name)
    monkeypatch.setattr(semantic_index.sqlite3, "connect", lambda *args, **kwargs: BusyConnection(original_connect(*args, **kwargs)))
    try:
        with pytest.raises(ArtifactError) as error:
            with ensure_model_index(tmp_path, identity):pass
        assert error.value.diagnostic["code"] == "semantic.index-unavailable"
        assert index_path(tmp_path).read_bytes() == before
    finally:
        held.rollback();held.close()


@pytest.mark.parametrize("kind", ["oversize", "path", "symlink", "collision"])
def test_migration_guards_before_canonical_mutation(tmp_path, example, kind):
    if kind == "oversize":example["model"]["nodes"][0]["summary"] = "a" * PART_BYTES
    path = seed_legacy(tmp_path, example["model"]);before = path.read_bytes()
    if kind in {"symlink", "collision"}:
        from semantic_store import partition_model
        _, contents = partition_model(example["model"])
        relative = next(iter(contents));target = tmp_path / relative
        target.parent.mkdir(parents=True)
        if kind == "symlink":
            outside = tmp_path / "outside.yaml";outside.write_text("untouched")
            target.symlink_to(outside)
        else:target.write_text("conflicting content identity")
    if kind == "path":
        from semantic_store import checked_path
        with pytest.raises(ArtifactError):checked_path(tmp_path, "../outside")
    else:
        with pytest.raises(ArtifactError):migrate_model(tmp_path, example["model"]["id"], apply=True, expected_digest=digest(before))
    assert path.read_bytes() == before
