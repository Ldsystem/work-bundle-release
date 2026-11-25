"""Capable bounds and locality observations on real indexed source shapes."""
from __future__ import annotations

import json
from pathlib import Path
import time
import tracemalloc

import pytest

from test_semantic_models import example, write_model
from test_semantic_projection import store, projection
from test_orchestration_artifact_foundation import isolated_workspace_context
from test_orchestration_artifact_diagnostics import _current_family_payload
from semantic_projection import ProjectionReader
from semantic_queries import wire
import semantic_index
import semantic_queries


def node(identity, parent=None, **extra):
    return {"id": identity, "kind": "component", "title": identity, "summary": "Declared responsibility.",
            "repository_ids": ["orders"], **({"parent_id": parent} if parent else {}), **extra}


def seed_partitioned_model(root, model):
    """Independent bounded canonical fixture; exercise the real cold reader/index.

    Publication/packing has its own capable store tests. Read qualification need
    not repeatedly invoke that packer's per-record serialization work.
    """
    from semantic_store import encode, digest, PART_ITEMS
    from semantic_models import model_path, workspace_identity
    manifest = {key: value for key, value in model.items() if key not in {"nodes", "relations"}}
    manifest.update(artifact_type="semantic-model", schema_version=2, id="model-scale",
                    workspace_id=workspace_identity(root), partitions=[], relations_present=True)
    for field in ("nodes", "relations"):
        for offset in range(0, len(model[field]), PART_ITEMS):
            part = {"artifact_type": "semantic-partition", "schema_version": 1, "model_id": "model-scale",
                    "group": {"repository_ids": ["orders"]}, "nodes": [], "relations": [],
                    field: model[field][offset:offset + PART_ITEMS]}
            raw = encode(part)
            content_id = digest(raw)
            relative = f".work-bundle/semantic/parts/model-scale/{content_id}.yaml"
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            manifest["partitions"].append({"path": relative, "digest": content_id, "bytes": len(raw),
                "node_count": len(part["nodes"]), "relation_count": len(part["relations"]), "group": part["group"]})
    path = model_path(root, "model-scale")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode(manifest))
    with semantic_index.ensure_model_index(root, "model-scale"):
        pass


def bounded(value, *, nodes=128, edges=128, size=65536):
    from test_semantic_flow_contracts import validate
    validate("semantic-projection-v2", value)
    assert "diagnostic" not in value, value.get("diagnostic")
    assert len(value["nodes"]) <= nodes and len(value["relations"]) <= edges
    assert len(wire(value).encode()) <= size
    ids = {item["id"] for item in value["nodes"]}
    assert len(ids) == len(value["nodes"])
    assert all({item["source_id"], item["target_id"]} <= ids for item in value["relations"])


def pages(reader, root, **selectors):
    seen = set()
    while True:
        value = reader.read(root, "semantic-model", "model-scale", **selectors)
        bounded(value, nodes=selectors.get("max_nodes", 128), edges=selectors.get("max_relations", 128), size=selectors.get("max_bytes", 65536))
        yield value
        cursor = value.get("next_cursor")
        if cursor is None:
            break
        assert cursor not in seen, "Continuation made no progress"
        seen.add(cursor)
        selectors["cursor"] = cursor


def observe_queries(monkeypatch):
    observed = {"vm_steps": 0, "selected_decodes": 0, "queries": 0}
    original_connect = semantic_index._connect
    original_payload = semantic_queries.payload
    def connect(root):
        connection = original_connect(root)
        # Count all query VM operations independently of production's work guard.
        connection.set_trace_callback(lambda statement: observed.__setitem__("queries", observed["queries"] + 1))
        return connection
    from contextlib import contextmanager
    @contextmanager
    def work(connection, max_steps=None):
        remaining = semantic_queries.MAX_SQL_STEPS if max_steps is None else max_steps
        def progress():
            nonlocal remaining
            observed["vm_steps"] += 1
            remaining -= 1
            return int(remaining <= 0)
        # Wrap rather than disable the actual production cutoff.
        connection.set_progress_handler(progress, 1)
        try:
            yield
        finally:
            connection.set_progress_handler(None, 0)
    def payload(*args, **kwargs):
        observed["selected_decodes"] += 1
        return original_payload(*args, **kwargs)
    monkeypatch.setattr(semantic_index, "_connect", connect)
    monkeypatch.setattr(semantic_queries, "payload", payload)
    # Projection imports work_budget directly; observe without changing its policy.
    monkeypatch.setattr("semantic_projection.work_budget", work)
    return observed


def test_large_collapsed_crossbranch_pages_have_hard_total_bounds_and_complete_union(tmp_path, example, capsys, monkeypatch):
    model = {"title": "Wide relation fixture", "summary": "Two collapsed branches with real crossbranch endpoints.",
             "nodes": [node("left"), node("right")], "relations": []}
    for index in range(5000):
        left, right = f"l{index:05}", f"r{index:05}"
        model["nodes"].extend([node(left, "left"), node(right, "right")])
        model["relations"].append({"id": f"edge{index:05}", "source_id": left, "target_id": right, "kind": "uses"})
    seed_partitioned_model(tmp_path, model)
    capsys.readouterr()
    # The warm read must not parse a single source partition or materialize load_source.
    def no_canonical_decode(*args, **kwargs):
        raise AssertionError("Warm scoped read decoded the full canonical model")
    monkeypatch.setattr(semantic_index, "load_source", no_canonical_decode)
    reader = ProjectionReader()
    tracemalloc.start()
    started = time.perf_counter()
    first = reader.read(tmp_path, "semantic-model", "model-scale", limit=1, max_nodes=16, max_relations=7, max_bytes=8192)
    elapsed = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    bounded(first, nodes=16, edges=7, size=8192)
    second = reader.read(tmp_path, "semantic-model", "model-scale", limit=1, max_nodes=16, max_relations=7, max_bytes=8192, cursor=first["next_cursor"])
    bounded(second, nodes=16, edges=7, size=8192)
    all_pages = list(pages(reader, tmp_path, limit=1, max_nodes=256, max_relations=256))
    primary = [item["id"] for page in all_pages for item in page["nodes"] if not item.get("boundary")]
    relations = [item for page in all_pages for item in page["relations"]]
    assert primary == ["left", "right"]
    assert all(item["id"] in {"left", "right"} for page in all_pages for item in page["nodes"])
    single = reader.read(tmp_path, "semantic-model", "model-scale", limit=10, max_nodes=256, max_relations=256)
    assert [item["id"] for item in single["nodes"]] == ["left", "right"]
    assert all(not item.get("boundary") for item in single["nodes"])
    assert len(relations) == 1
    assert relations[0]["source_id"] == "left" and relations[0]["target_id"] == "right"
    assert relations[0]["kind"] == "uses" and "5000 nested uses links" in relations[0]["label"]
    assert "5000 nested links" in relations[0]["condition"]
    assert all_pages[-1]["coverage"]["relations"] == "complete"
    print("GRAPH_READ_OBSERVATION " + json.dumps({"shape": "10002 nodes / 5000 crossbranch edges (rolled up at roots)", "first_page_ms": elapsed * 1000,
        "first_page_peak_bytes": peak, "first_page_bytes": len(wire(first).encode()), "pages": len(all_pages)}))


def test_sparse_branch_and_high_fanout_neighbors_use_selected_incidence(tmp_path, example, capsys, monkeypatch):
    model = {"title": "Sparse selected fixture", "summary": "Unrelated edges cannot dominate selected reads.",
             "nodes": [node("selected"), node("child", "selected"), node("other"), node("hub")], "relations": []}
    for index in range(1200):
        identity = f"remote{index:05}"
        model["nodes"].append(node(identity, "other"))
        model["relations"].append({"id": f"a{index:05}", "source_id": identity, "target_id": "hub", "kind": "uses"})
    model["relations"].append({"id": "z-selected", "source_id": "child", "target_id": "hub", "kind": "uses"})
    write_model(tmp_path, example, identity="model-scale", semantic=model)
    capsys.readouterr()
    observations = observe_queries(monkeypatch)
    # A bounded tiny selection must work even with a budget far below scanning all
    # unrelated edges. This distinguishes an indexed branch from a guarded scan.
    monkeypatch.setattr(semantic_queries, "MAX_SQL_STEPS", 10000)
    reader = ProjectionReader()
    selected = reader.read(tmp_path, "semantic-model", "model-scale", operation="children", node_id="selected", limit=1)
    bounded(selected)
    assert [item["id"] for item in selected["relations"]] == ["z-selected"]
    assert selected["basis"]["repository_ids"] == ["orders"]
    selected_ops = dict(observations)
    fanout = reader.read(tmp_path, "semantic-model", "model-scale", operation="neighbors", node_id="hub", limit=1, max_relations=2, max_nodes=4)
    bounded(fanout, nodes=4, edges=2)
    assert fanout["next_cursor"] and len([item for item in fanout["nodes"] if not item.get("boundary")]) == 1
    assert observations["selected_decodes"] <= 5
    print("GRAPH_READ_OPERATIONS " + json.dumps({"sparse": selected_ops, "sparse_plus_fanout": observations}))


def test_depth_context_byte_refusal_work_cutoff_and_scope_integrity(tmp_path, example, capsys, monkeypatch):
    model = {"title": "Deep fixture", "summary": "Deep containment with oversized selected detail.",
             "nodes": [node(f"depth{index:03}", f"depth{index-1:03}" if index else None) for index in range(130)], "relations": []}
    model["nodes"][-1]["context"] = {"rationale": "x" * 70000}
    write_model(tmp_path, example, identity="model-scale", semantic=model)
    capsys.readouterr()
    reader = ProjectionReader()
    loaded = list(pages(reader, tmp_path, operation="subtree", node_id="depth000", depth=64, limit=7, max_nodes=8, max_bytes=4096))
    assert {item["id"] for page in loaded for item in page["nodes"] if not item.get("boundary")} == {f"depth{index:03}" for index in range(65)}
    detail = projection(reader, tmp_path, identity="model-scale", operation="detail", node_id="depth129")
    assert detail["diagnostic"]["code"] == "semantic.item-too-large" and detail["scope"]["operation"] == "detail"
    assert detail["coverage"]["children"] == "unavailable" and len(wire(detail).encode()) <= 65536
    tiny = projection(reader, tmp_path, identity="model-scale", operation="detail", node_id="depth129", max_bytes=1024)
    assert tiny["diagnostic"]["code"] == "semantic.item-too-large" and tiny["scope"]["node_id"] == "depth129"
    assert len(wire(tiny).encode()) <= 1024
    with pytest.raises(SystemExit) as invalid:
        reader.read(tmp_path, "semantic-model", "model-scale", operation="detail", node_id="x" * 5000, max_bytes=1024)
    assert invalid.value.diagnostic["code"] == "semantic.scope"
    monkeypatch.setattr(semantic_queries, "MAX_SQL_STEPS", 1)
    refused = projection(reader, tmp_path, identity="model-scale", operation="subtree", node_id="depth000", depth=64)
    assert refused["diagnostic"]["code"] == "semantic.work-limit"
    assert refused["coverage"]["children"] == refused["coverage"]["relations"] == "unavailable"


def test_out_of_band_warm_partition_edit_refuses_stale_continuation(tmp_path, example, capsys):
    write_model(tmp_path, example)
    capsys.readouterr()
    reader = ProjectionReader()
    first = projection(reader, tmp_path, limit=1)
    from semantic_models import model_path
    import yaml
    manifest = yaml.safe_load(model_path(tmp_path, "model-ordering").read_text())
    partition = tmp_path / manifest["partitions"][0]["path"]
    partition.write_text(partition.read_text().replace("Order", "Other"))
    changed = projection(reader, tmp_path, limit=1, cursor=first["next_cursor"])
    assert changed["diagnostic"]["code"] in {"semantic.source-changed", "semantic.source-invalid"}
    assert changed["coverage"]["relations"] == "unavailable"


def test_selected_task_cursor_exact_resolution_and_unique_node_view(tmp_path, example):
    spec = example["specification"]
    store(tmp_path, "specification", spec)
    light = example["light_plan"]
    # Multiple admitted references at one selected node exercise task-only changes.
    plan = _current_family_payload("root-plan")
    plan["source_spec_id"] = spec["id"]
    store(tmp_path, "root-plan", plan)
    store(tmp_path, "phase", _current_family_payload("phase"))
    task = _current_family_payload("task")
    task.update(schema_version=4, source_node_ids=["action-dispatch"])
    store(tmp_path, "task", task)
    for step in light["steps"]:
        step["source_node_ids"] = ["action-dispatch"]
    store(tmp_path, "task-plan", light)
    reader = ProjectionReader()
    selectors = dict(view="implementation", operation="task-links", node_id="action-dispatch", limit=1)
    first = projection(reader, tmp_path, "specification", spec["id"], **selectors)
    entry = first["task_links"]["entries"][0]
    exact = projection(reader, tmp_path, "specification", spec["id"], view="implementation", operation="resolve-link", node_id="action-dispatch", link_id=entry["link_id"])
    assert exact["resolved_link"] == {key: entry[key] for key in ("link_id", "reference")}
    view = projection(reader, tmp_path, "specification", spec["id"], view=None, operation="node-view", node_id="action-dispatch")
    assert view["node_view"] == {"node_id": "action-dispatch", "view": "implementation"}
    old_generation = first["generation"]
    task["source_node_ids"] = ["action-contract"]
    store(tmp_path, "task", task)
    stale = projection(reader, tmp_path, "specification", spec["id"], **selectors, cursor=first["next_cursor"])
    assert stale["diagnostic"]["code"] == "semantic.cursor"
    fresh = projection(reader, tmp_path, "specification", spec["id"], **selectors)
    assert fresh["generation"] != old_generation


def test_public_operational_refusal_is_stdout_zero_and_bad_selector_is_stderr(tmp_path, example, capsys):
    import subprocess
    import sys
    from test_semantic_flow_contracts import validate
    script = Path(__file__).resolve().parents[1] / "scripts/orch.py"
    base = [sys.executable, str(script), "read-semantic-model", "--workspace-root", str(tmp_path), "--id", "model-absent"]
    result = subprocess.run(base, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stderr == ""
    value = json.loads(result.stdout)
    validate("semantic-projection-v2", value)
    assert value["diagnostic"]["code"] == "semantic.not-found"
    assert len(result.stdout.encode()) <= value["limits"]["max_bytes"]
    invalid = subprocess.run([*base, "--max-nodes", "1"], capture_output=True, text=True, timeout=10)
    assert invalid.returncode != 0 and invalid.stdout == "" and invalid.stderr
    malformed_id = subprocess.run([*base, "--scope", "detail", "--node-id", "bad/id"], capture_output=True, text=True, timeout=10)
    assert malformed_id.returncode != 0 and malformed_id.stdout == "" and malformed_id.stderr


def test_index_filesystem_failure_is_a_bounded_operational_diagnostic(tmp_path, example, monkeypatch):
    def denied(root):
        raise PermissionError("Derived index is not writable")
    monkeypatch.setattr(semantic_index, "_connect", denied)
    result = projection(ProjectionReader(), tmp_path, identity="model-absent", max_bytes=1024)
    assert result["diagnostic"]["code"] == "semantic.index-unavailable"
    assert len(wire(result).encode()) <= 1024


def test_indivisible_global_authority_refuses_without_silent_truncation(tmp_path, example):
    spec = example["specification"]
    spec["obligations"][0]["text"] += "x" * 70000
    store(tmp_path, "specification", spec)
    reader = ProjectionReader()
    refused = projection(reader, tmp_path, "specification", spec["id"], view="business")
    assert refused["diagnostic"]["code"] == "semantic.item-too-large"
    assert refused["coverage"]["children"] == "unavailable" and len(wire(refused).encode()) <= 65536
    expanded = projection(reader, tmp_path, "specification", spec["id"], view="business", max_bytes=262144)
    assert "diagnostic" not in expanded
    assert expanded["global_authority"][0]["text"] == spec["obligations"][0]["text"]
    assert len(wire(expanded).encode()) <= 262144


def test_warm_index_does_not_rebind_a_foreign_workspace_source(tmp_path, example, capsys):
    import yaml
    write_model(tmp_path, example)
    capsys.readouterr()
    reader = ProjectionReader()
    assert projection(reader, tmp_path)["nodes"]
    path = tmp_path / ".work-bundle/project.yaml"
    metadata = yaml.safe_load(path.read_text())
    metadata["workspace"]["id"] = "wb-other"
    path.write_text(yaml.safe_dump(metadata))
    refused = projection(reader, tmp_path)
    assert refused["diagnostic"]["code"] == "semantic.source-invalid"
    assert refused["coverage"]["children"] == "unavailable"
