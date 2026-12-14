"""Synthetic catalog consumers, canonical transactions and neutral discovery."""
from __future__ import annotations

import importlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest
import yaml

from test_infrastructure_metadata import portable_metadata
from test_knowledge_transactions import note_request, question_request, snapshot, write_existing
from test_perspective_catalogs import laboratory

ROOT = Path(__file__).resolve().parents[1]
LEAF = "investigation/research-question"
OBSERVATION = "operation/experimental-observation"


@pytest.fixture
def modules(monkeypatch):
    names = ("core", "indexes", "references", "doctor", "transactions", "notes", "questions", "project", "migration", "dispatcher")
    previous = {name: sys.modules.pop(name, None) for name in names}
    monkeypatch.syspath_prepend(str(ROOT / "scripts/keep-summarizing"))
    try:
        loaded = {name: importlib.import_module(name) for name in names}
        # Real Markdown/FTS/question projections; backend-independent consumer test.
        def fake_vector_status(root, chunks, project, *_args, **_kwargs):
            disk_status = {
                "status": "unavailable",
                "reason": "isolated vector backend in perspective fixture",
                "fallback": "sqlite_fts",
                "chunks_indexed": 0,
                **loaded["indexes"].expected_vector_metadata(root),
            }
            indexes_dir = root / "indexes"
            indexes_dir.mkdir(parents=True, exist_ok=True)
            (indexes_dir / loaded["core"].VECTOR_INDEX_STATUS_FILE).write_text(
                json.dumps(disk_status) + "\n", encoding="utf-8"
            )
            (indexes_dir / loaded["core"].VECTOR_INDEX_ARTIFACT_FILE).write_text("", encoding="utf-8")
            return {"status": "rebuilt"}

        monkeypatch.setattr(loaded["indexes"], "build_vector_index_status", fake_vector_status)
        yield loaded
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if previous[name] is not None:
                sys.modules[name] = previous[name]


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    metadata = portable_metadata()
    metadata["perspective_catalog"] = {
        "schema_version": 1, "id": "laboratory-research", "path": ".work-bundle/perspective/catalog.yaml",
        "imported_from": {"source": "override", "id": "laboratory-research", "version": "1"},
    }
    for relative, data in ((".work-bundle/project.yaml", metadata), (".work-bundle/perspective/catalog.yaml", laboratory())):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
    knowledge = root / ".work-bundle/knowledge"
    knowledge.mkdir()
    return root, knowledge


def custom_note(title="Example", perspective=LEAF, stage="investigation"):
    request = note_request(title)
    request["record"].update(perspective=perspective, lifecycle_stage=stage)
    request["path"] = f"notes/{perspective}/{title.lower()}.md"
    return request


def custom_question():
    request = question_request()
    request["record"]["perspective"] = LEAF
    request["path"] = f"open-questions/{LEAF}/example.md"
    return request


def test_custom_transactions_reference_filter_and_fts_agree(modules, workspace, capsys):
    _, knowledge = workspace
    tx = modules["transactions"]
    first = custom_note()
    assert tx.mutate_record(knowledge, "fixture", first)["canonical_status"] == "replaced"
    second = custom_note("Observation", OBSERVATION, "operation")
    second["record"].update(status="confirmed", evidence=[{
        "type": "source_note", "id": first["record"]["id"], "relation": "derives_from",
    }])
    assert tx.mutate_record(knowledge, "fixture", second)["projection_status"] == "rebuilt"
    question = custom_question()
    question["record"]["source_note_ids"] = [first["record"]["id"]]
    write_existing(knowledge, question)
    modules["indexes"].build_open_question_index(knowledge, "fixture")
    reference = modules["references"].resolve_reference(knowledge, second["record"]["evidence"][0])
    assert reference["status"] == "resolved"
    assert Path(reference["resolved"]["path"]) == knowledge / first["path"]
    args = modules["dispatcher"].build_parser().parse_args([
        "list-questions", "--project", "fixture", "--knowledge-root", str(knowledge), "--perspective", LEAF,
    ])
    args.func(args)
    assert json.loads(capsys.readouterr().out)["id"] == question["record"]["id"]
    with sqlite3.connect(knowledge / "indexes/knowledge.sqlite") as connection:
        assert connection.execute("SELECT id, status FROM knowledge_note ORDER BY id").fetchall() == [
            ("note-example", "draft"), ("note-observation", "confirmed"),
        ]
        assert connection.execute("SELECT count(*) FROM knowledge_note_fts WHERE knowledge_note_fts MATCH 'structurally'").fetchone()[0] == 2
    for request in (first, second):
        path = knowledge / request["path"]
        assert modules["indexes"].v3_note_issues(knowledge, path, modules["core"].read_front_matter(path)[0]) == []


@pytest.mark.parametrize("kind,defect", [
    (kind, defect) for kind in ("note", "question")
    for defect in ("branch", "old-leaf", "historical-leaf", "stage", "path", "escape")
    if kind == "note" or defect != "stage"
])
def test_invalid_custom_writes_have_no_effect(modules, workspace, defect, kind):
    _, knowledge = workspace
    request = custom_note() if kind == "note" else custom_question()
    if defect == "stage":
        request["record"]["lifecycle_stage"] = "operation"
    elif defect == "path":
        request["path"] = request["path"].replace(LEAF, OBSERVATION)
    else:
        perspective = {"branch": "investigation", "old-leaf": "development-design/architecture/decisions",
                       "historical-leaf": "architecture/decisions", "escape": "investigation/../../escaped"}[defect]
        request["record"]["perspective"] = perspective
        request["path"] = f"{'notes' if kind == 'note' else 'open-questions'}/{perspective}/example.md"
    before = snapshot(workspace[0])
    with pytest.raises(modules["transactions"].KnowledgeError):
        modules["transactions"].mutate_record(knowledge, "fixture", request)
    assert snapshot(workspace[0]) == before


def test_custom_breakdown_requires_explicit_leaf(modules, workspace, tmp_path, capsys):
    source = tmp_path / "source.md"
    source.write_text("# Question\n\nWhich experiment?\n", encoding="utf-8")
    parser = modules["dispatcher"].build_parser()
    args = parser.parse_args(["breakdown-design", "--project", "fixture", "--knowledge-root", str(workspace[1]), "--input", str(source)])
    with pytest.raises(SystemExit, match="explicit.*--parts"):
        args.func(args)
    args.parts = LEAF
    args.func(args)
    assert f"notes/{LEAF}/" in capsys.readouterr().out


def test_valid_update_survives_projection_failure(modules, workspace, monkeypatch):
    _, knowledge = workspace
    tx = modules["transactions"]
    request = custom_note()
    tx.mutate_record(knowledge, "fixture", request)
    path = knowledge / request["path"]
    request.update(effect="update", expected_digest=tx.content_digest(path.read_bytes()), body="# Updated\n")
    def unavailable(*_):
        raise OSError("synthetic rebuild failure")
    monkeypatch.setattr(tx, "rebuild_projections", unavailable)
    outcome = tx.mutate_record(knowledge, "fixture", request)
    assert (outcome["canonical_status"], outcome["projection_status"]) == ("replaced", "stale")
    assert modules["core"].read_front_matter(path)[1] == "# Updated\n"


def test_doctor_and_initialization_share_custom_leaves(modules, workspace, tmp_path, monkeypatch, capsys):
    _, knowledge = workspace
    project = modules["project"]
    monkeypatch.setattr(project, "upsert_registry_project", lambda *_args, **_kwargs: None)
    parser = modules["dispatcher"].build_parser()
    args = parser.parse_args(["init", "--project", "fixture", "--knowledge-root", str(knowledge)])
    args.func(args)
    for category in ("notes", "open-questions"):
        assert (knowledge / category / LEAF).is_dir()
        assert (knowledge / category / OBSERVATION).is_dir()
        assert not (knowledge / category / "architecture").exists()
        assert not (knowledge / category / "development-design").exists()
    tx = modules["transactions"]
    tx.mutate_record(knowledge, "fixture", custom_note())
    write_existing(knowledge, custom_question())
    modules["indexes"].build_open_question_index(knowledge, "fixture")
    # Isolate the unrelated toolkit-link and device-anchor probes.
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    doctor = modules["doctor"]
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **_: None)
    capsys.readouterr()
    args = parser.parse_args(["doctor", "--project", "fixture", "--knowledge-root", str(knowledge)])
    before = snapshot(workspace[0])
    args.func(args)
    assert capsys.readouterr().out.strip() == "ok"
    assert snapshot(workspace[0]) == before
    path = knowledge / f"open-questions/{LEAF}/example.md"
    record, body = modules["core"].read_front_matter(path)
    record["perspective"] = "investigation"
    path.write_text("---\n" + yaml.safe_dump(record) + "---\n" + body, encoding="utf-8")
    with pytest.raises(SystemExit):
        args.func(args)
    assert "invalid open-question perspective investigation:" in capsys.readouterr().out


def test_doctor_uses_workspace_configuration_without_child_metadata(modules, workspace, tmp_path, monkeypatch, capsys):
    root, knowledge = workspace
    doctor = modules["doctor"]
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **_: None)
    args = modules["dispatcher"].build_parser().parse_args([
        "doctor", "--project", "fixture", "--knowledge-root", str(knowledge),
    ])
    before = snapshot(root)
    args.func(args)
    assert capsys.readouterr().out.strip() == "ok"
    assert not (knowledge / "project.yaml").exists()
    assert snapshot(root) == before


def test_doctor_keeps_standalone_configuration_diagnostic(modules, tmp_path, monkeypatch, capsys):
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    doctor = modules["doctor"]
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **_: None)
    args = modules["dispatcher"].build_parser().parse_args([
        "doctor", "--project", "fixture", "--knowledge-root", str(knowledge),
    ])
    before = snapshot(knowledge)
    with pytest.raises(SystemExit) as error:
        args.func(args)
    assert error.value.code == 1
    assert capsys.readouterr().out.strip() == "missing project.yaml"
    assert snapshot(knowledge) == before
    (knowledge / "project.yaml").write_text("slug: fixture\n", encoding="utf-8")
    args.func(args)
    assert capsys.readouterr().out.strip() == "ok"


@pytest.mark.parametrize("bound", [True, False])
def test_historical_records_remain_neutral_readable_and_updatable(modules, workspace, bound, capsys):
    root, knowledge = workspace
    if not bound:
        metadata = portable_metadata()
        (root / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    old = note_request("Historical", status="superseded")
    old["record"]["schema_version"] = 1
    old["record"]["perspective"] = "architecture/decisions"
    old["path"] = "notes/architecture/decisions/historical.md"
    path = write_existing(knowledge, old)
    old_v3 = note_request("Historicalv3", status="rejected")
    write_existing(knowledge, old_v3)
    question = question_request()
    write_existing(knowledge, question)
    modules["indexes"].rebuild_indexes(knowledge, "fixture")
    assert modules["indexes"].v3_note_issues(knowledge, path, old["record"]) == []
    with sqlite3.connect(knowledge / "indexes/knowledge.sqlite") as connection:
        assert connection.execute("SELECT id, status FROM knowledge_note ORDER BY id").fetchall() == [
            ("note-historical", "superseded"), ("note-historicalv3", "rejected"),
        ]
        assert connection.execute("SELECT count(*) FROM knowledge_note_fts WHERE knowledge_note_fts MATCH 'structurally'").fetchone()[0] == 2
    args = modules["dispatcher"].build_parser().parse_args([
        "list-questions", "--project", "fixture", "--knowledge-root", str(knowledge),
        "--perspective", question["record"]["perspective"],
    ])
    args.func(args)
    assert json.loads(capsys.readouterr().out)["id"] == "oq-example"
    tx = modules["transactions"]
    old.update(effect="update", expected_digest=tx.content_digest(path.read_bytes()), body="# Retained historical fields\n")
    old["record"]["schema_version"] = 3
    old["record"]["embedding"] = {"include": True}
    assert tx.mutate_record(knowledge, "fixture", old)["canonical_status"] == "replaced"
    reference = {"type": "source_note", "id": old["record"]["id"], "relation": "derives_from"}
    assert modules["references"].resolve_reference(knowledge, reference)["status"] == "resolved"
    old.update(effect="create", expected_digest=None, path="notes/architecture/decisions/new.md")
    old["record"]["id"] = "note-new"
    before = snapshot(root)
    with pytest.raises(tx.KnowledgeError):
        tx.mutate_record(knowledge, "fixture", old)
    assert snapshot(root) == before


@pytest.mark.parametrize("defect", ["missing", "invalid", "binding"])
def test_bound_catalog_failure_never_falls_back_or_writes(modules, workspace, tmp_path, defect, capsys, monkeypatch):
    root, knowledge = workspace
    path = root / ".work-bundle/perspective/catalog.yaml"
    if defect == "missing":
        path.unlink()
    else:
        data = laboratory()
        data["id" if defect == "binding" else "schema_version"] = "other" if defect == "binding" else 99
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
    request = note_request()
    request_file = tmp_path / "request.yaml"
    request_file.write_text(yaml.safe_dump(request), encoding="utf-8")
    args = modules["dispatcher"].build_parser().parse_args([
        "write-note", "--project", "fixture", "--knowledge-root", str(knowledge), "--request-file", str(request_file),
    ])
    before = snapshot(root)
    with pytest.raises(SystemExit) as error:
        args.func(args)
    assert error.value.code == 2
    observation = json.loads(capsys.readouterr().out)
    assert observation["code"].startswith("WB_") and observation["canonical_status"] == "unchanged"
    assert "path" in observation["details"]
    assert snapshot(root) == before
    with pytest.raises(modules["core"].PerspectiveCatalogError):
        modules["indexes"].rebuild_indexes(knowledge, "fixture")
    assert snapshot(root) == before
    monkeypatch.setattr(sys, "argv", ["ks.py", "index", "--project", "fixture", "--knowledge-root", str(knowledge)])
    assert modules["dispatcher"].main() == 2
    assert "path" in json.loads(capsys.readouterr().out)["details"]
    assert snapshot(root) == before


def test_source_note_target_requires_exact_leaf_path(modules, workspace):
    _, knowledge = workspace
    request = custom_note()
    path = write_existing(knowledge, request)
    moved = path.parent / "nested" / path.name
    moved.parent.mkdir()
    path.rename(moved)
    observed = modules["references"].resolve_reference(knowledge, {
        "type": "source_note", "id": request["record"]["id"], "relation": "derives_from",
    })
    assert observed["status"] == "invalid"


def test_unbound_v4_default_write_does_not_adopt_catalog(modules, workspace):
    root, knowledge = workspace
    metadata = root / ".work-bundle/project.yaml"
    metadata.write_text(yaml.safe_dump(portable_metadata()), encoding="utf-8")
    before = metadata.read_bytes()
    local_catalog = root / ".work-bundle/perspective/catalog.yaml"
    local_catalog.unlink()
    assert modules["transactions"].mutate_record(knowledge, "fixture", note_request())["canonical_status"] == "replaced"
    assert metadata.read_bytes() == before
    assert not local_catalog.exists()
