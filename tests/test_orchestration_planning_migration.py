"""Selected native watchpoint transfer, existing publication and real consumers."""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from contextlib import contextmanager

import pytest
import yaml

_ORCHESTRATION = Path(__file__).resolve().parents[1] / "scripts/orchestration"
_loaded_core = sys.modules.get("core")
_loaded_core_path = Path(getattr(_loaded_core, "__file__", "")) if _loaded_core is not None else None
if _loaded_core_path is not None and _ORCHESTRATION not in _loaded_core_path.parents:
    sys.modules.pop("core", None)
    sys.modules.pop("dispatcher", None)

from test_orchestration_planning import ROOT, workspace, cli, input_file
from test_knowledge_transactions import question_request, note_request, write_existing, snapshot
import planning
import planning_migration as transfer
import artifact_store as store


def transfer_request(root, question):
    knowledge = root / ".work-bundle/knowledge"
    path = write_existing(knowledge, question)
    return {"schema_version": 1, "watchpoints": [{
        "id": question["record"]["id"], "path": question["path"],
        "expected_digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
    }], "references": []}


def native_apply(root, request_path):
    completed = subprocess.run([sys.executable, str(ROOT / "scripts/orch.py"), "--workspace-root", str(root),
        "migrate-watchpoints", "--request-file", request_path, "--apply"], capture_output=True, text=True,
        env={**os.environ, "HOME": str(root / ".fixture-home"), "USERPROFILE": str(root / ".fixture-home"),
             "WB_CONFIG_ROOT": str(root / ".fixture-home/.work-bundle")})
    assert completed.returncode in (0, 1), completed.stdout + completed.stderr
    result = json.loads(completed.stdout)
    if completed.returncode:
        assert result["canonical_status"] == "moved" and result["projection_status"] == "stale"
    return result


def test_native_selected_transfer_preview_apply_and_literal_read(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    literal_body = store.read_markdown_artifact(root / ".work-bundle/knowledge" / question["path"])[1]
    before = snapshot(root / ".work-bundle")
    request_path = input_file(tmp_path, request)
    preview = cli(root, "migrate-watchpoints", "--request-file", request_path, "--dry-run")
    assert preview["dry_run"] and preview["canonical_status"] == "unchanged"
    assert snapshot(root / ".work-bundle") == before
    applied = native_apply(root, request_path)
    assert applied["canonical_status"] == "moved"
    assert not (root / ".work-bundle/knowledge" / question["path"]).exists()
    agenda = cli(root, "get-agenda", "--id", "oq-example")["data"]
    assert agenda["description"] == literal_body
    assert agenda["date_created"] == question["record"]["created_at"]
    assert agenda["last_updated"] == question["record"]["updated_at"]
    assert agenda["context"]["trigger_terms"] == question["record"]["trigger_terms"]
    assert agenda["kind"] == "decision" and agenda["status"] == "open"
    before = snapshot(root / ".work-bundle")
    repeated = cli(root, "migrate-watchpoints", "--request-file", request_path, "--apply")
    assert repeated["canonical_status"] == "unchanged"
    assert repeated["existing_destinations"][0]["source_absent"] is True
    assert snapshot(root / ".work-bundle") == before


@pytest.fixture
def knowledge_owner(monkeypatch):
    with planning.knowledge_reference_owner() as refs:
        tx = importlib.import_module("transactions")
        index_owner = importlib.import_module("indexes")
        core = importlib.import_module("core")
        @contextmanager
        def reuse_owner():
            yield refs
        monkeypatch.setattr(planning, "knowledge_reference_owner", reuse_owner)
        # This fixture owns vector isolation only; actual canonical validators,
        # link resolution, FTS, summary/index writers and publication remain live.
        monkeypatch.setattr(index_owner, "build_vector_index_status", lambda *args: {"status": "rebuilt"})
        yield {"references": refs, "transactions": tx, "indexes": index_owner, "core": core}


def test_joint_transfer_preserves_resolved_data_and_selected_companion_links(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    knowledge = root / ".work-bundle/knowledge"
    note = note_request("Source")
    note_path = write_existing(knowledge, note)
    question = question_request()
    question["record"].update(status="resolved", source_note_ids=["note-source"], resolved_at="2026-09-30",
                               resolved_by_note_id="note-source", resolution_summary="The accepted answer.")
    request = transfer_request(root, question)
    question_path = knowledge / question["path"]
    literal_body = store.read_markdown_artifact(question_path)[1]
    note["body"] = "# Source\n\nSee [question](" + os.path.relpath(question_path, note_path.parent) + ").\n"
    write_existing(knowledge, note)
    original_record = copy.deepcopy(note["record"])
    note["record"]["evidence"] = [{"type": "agenda", "id": "oq-example", "relation": "confirms"}]
    request["references"] = [{"path": note["path"],
        "expected_digest": knowledge_owner["transactions"].content_digest(note_path.read_bytes()),
        "record": note["record"], "body": "# Source\n\nSee the related planning agenda.\n"}]
    unselected = question_request()
    unselected["record"]["id"] = "oq-unselected"
    unselected["path"] = unselected["path"].replace("example.md", "unselected.md")
    unselected_path = write_existing(knowledge, unselected)
    unselected_bytes = unselected_path.read_bytes()
    knowledge_owner["indexes"].build_open_question_index(knowledge, "fixture")
    assert transfer.transfer_watchpoints(root, request, dry_run=True)["canonical_status"] == "unchanged"
    result = transfer.transfer_watchpoints(root, request, dry_run=False)
    assert result["canonical_status"] == "moved" and result["projection_status"] == "rebuilt"
    observed = planning.get_record(root, "agenda", "oq-example")
    data = observed["data"]
    assert data["id"] == question["record"]["id"] and data["description"] == literal_body
    assert data["date_created"] == question["record"]["created_at"] and data["last_updated"] == question["record"]["updated_at"]
    assert data["context"] == {"perspective": question["record"]["perspective"], "trigger_terms": question["record"]["trigger_terms"]}
    assert data["resolution"] == {"summary": question["record"]["resolution_summary"], "closed_at": question["record"]["resolved_at"]}
    assert data["links"] == [{"type": "source_note", "id": "note-source", "relation": "source"},
                             {"type": "source_note", "id": "note-source", "relation": "resolution"}]
    assert all(ref["status"] == "resolved" for ref in observed["references"])
    current, body = knowledge_owner["core"].read_front_matter(note_path)
    assert current["id"] == original_record["id"] and current["status"] == original_record["status"]
    assert current["evidence"] == request["references"][0]["record"]["evidence"]
    assert body == request["references"][0]["body"]
    assert unselected_path.read_bytes() == unselected_bytes
    registry = (knowledge / "indexes/open-question-registry.jsonl").read_text()
    assert "oq-unselected" in registry and "oq-example" not in registry
    assert knowledge_owner["references"].resolve_reference(knowledge, current["evidence"][0])["status"] == "resolved"


@pytest.mark.parametrize("damage", ["digest", "identity", "source-shape", "resolution", "collision", "missing-note", "path", "duplicate", "extra"])
def test_transfer_refusals_leave_all_authority_unchanged(tmp_path, knowledge_owner, damage):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    if damage == "source-shape":
        question["record"]["unknown"] = True
    elif damage == "resolution":
        question["record"]["status"] = "resolved"
    elif damage == "missing-note":
        question["record"]["source_note_ids"] = ["note-missing"]
    request = transfer_request(root, question)
    if damage == "digest":
        request["watchpoints"][0]["expected_digest"] = "sha256:" + "0" * 64
    elif damage == "identity":
        request["watchpoints"][0]["id"] = "oq-other"
    elif damage == "collision":
        data = transfer._agenda(root, question["record"], question["body"])
        import artifact_store
        artifact_store.write_artifact(planning.CATALOG, "agenda", {"workspace_root": root}, data, state="active")
    elif damage == "path":
        request["watchpoints"][0]["path"] = "../outside.md"
    elif damage == "duplicate":
        request["watchpoints"].append(copy.deepcopy(request["watchpoints"][0]))
    elif damage == "extra":
        request["unowned"] = True
    before = snapshot(root / ".work-bundle")
    with pytest.raises((SystemExit, ValueError)):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(root / ".work-bundle") == before


def test_undeclared_or_incomplete_incoming_note_edit_refuses(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    knowledge = root / ".work-bundle/knowledge"
    note = note_request("Reference")
    note_path = write_existing(knowledge, note)
    note["body"] = "# Reference\n\n[Pending](" + os.path.relpath(knowledge / question["path"], note_path.parent) + ")\n"
    write_existing(knowledge, note)
    before = snapshot(root / ".work-bundle")
    with pytest.raises(ValueError, match="Markdown link"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    request["references"] = [{"path": note["path"], "expected_digest": knowledge_owner["transactions"].content_digest(note_path.read_bytes()),
                              "record": note["record"], "body": "# Reference\n\nThe pending agenda is linked in metadata.\n"}]
    with pytest.raises(ValueError, match="typed agenda"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(root / ".work-bundle") == before


def test_existing_publication_rolls_back_and_projection_failure_reports_applied(tmp_path, knowledge_owner, monkeypatch):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    before = snapshot(root / ".work-bundle")
    literal_body = store.read_markdown_artifact(root / ".work-bundle/knowledge" / question["path"])[1]
    original_write = planning._infrastructure.atomic_write_text
    def fail_write(path, text):
        original_write(path, text)
        raise OSError("injected after write")
    with monkeypatch.context() as scoped:
        scoped.setattr(planning._infrastructure, "atomic_write_text", fail_write)
        with pytest.raises(planning._infrastructure.InfrastructureError) as error:
            transfer.transfer_watchpoints(root, request, dry_run=False)
        assert error.value.code == "WB_CONTROL_PLANE_TRANSACTION_FAILED"
    assert snapshot(root / ".work-bundle") == before
    def unavailable(*args):
        raise RuntimeError("index unavailable")
    monkeypatch.setattr(knowledge_owner["transactions"], "rebuild_projections", unavailable)
    result = transfer.transfer_watchpoints(root, request, dry_run=False)
    assert result["canonical_status"] == "moved" and result["projection_status"] == "stale"
    assert planning.get_record(root, "agenda", "oq-example")["data"]["description"] == literal_body


def test_leaf_projection_disappears_when_last_watchpoint_moves(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    knowledge = root / ".work-bundle/knowledge"
    knowledge_owner["indexes"].build_open_question_index(knowledge, "fixture")
    summary = (knowledge / question["path"]).parent / "index.md"
    assert summary.exists()
    transfer.transfer_watchpoints(root, request, dry_run=False)
    assert not summary.exists()
    assert (knowledge / "indexes/open-question-registry.jsonl").read_text() == ""


def test_knowledge_mutation_scope_is_notes_only(tmp_path, knowledge_owner):
    request = question_request()
    before = snapshot(tmp_path)
    with pytest.raises(knowledge_owner["transactions"].KnowledgeError) as error:
        knowledge_owner["transactions"].mutate_record(tmp_path, "fixture", request)
    assert error.value.code == "KS_INVALID_REQUEST"
    assert snapshot(tmp_path) == before


def test_native_preview_validates_joint_note_reference_without_model_startup(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    knowledge = root / ".work-bundle/knowledge"
    note = note_request("Reference")
    path = write_existing(knowledge, note)
    question = question_request()
    question["record"]["source_note_ids"] = ["note-reference"]
    request = transfer_request(root, question)
    note["record"]["evidence"] = [{"type": "agenda", "id": "oq-example", "relation": "confirms"}]
    request["references"] = [{"path": note["path"], "expected_digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
                              "record": note["record"], "body": note["body"]}]
    before = snapshot(root / ".work-bundle")
    result = cli(root, "migrate-watchpoints", "--request-file", input_file(tmp_path, request), "--dry-run")
    assert result["dry_run"] and result["canonical_status"] == "unchanged"
    assert snapshot(root / ".work-bundle") == before


def test_input_change_before_publication_refuses_without_destination(tmp_path, knowledge_owner, monkeypatch):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    source = root / ".work-bundle/knowledge" / question["path"]
    validate = planning.validate_write
    def changed_input(*args, **kwargs):
        validate(*args, **kwargs)
        source.write_bytes(source.read_bytes() + b"Changed by another writer.\n")
    monkeypatch.setattr(planning, "validate_write", changed_input)
    with pytest.raises(ValueError, match="changed before publication"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert source.is_file()
    assert not (root / ".work-bundle/orchestration/agenda").exists()


@pytest.mark.parametrize("relative", [".", "open-questions", "open-questions/x/index.md", "open-questions/x/not-a-markdown-file"])
def test_absent_source_requires_safe_canonical_shape(tmp_path, knowledge_owner, relative):
    root = workspace(tmp_path / "workspace", "wb-test")
    request = {"schema_version": 1, "watchpoints": [{"id": "oq-missing", "path": relative,
                "expected_digest": "sha256:" + "0" * 64}], "references": []}
    before = snapshot(root / ".work-bundle")
    with pytest.raises((ValueError, SystemExit)):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(root / ".work-bundle") == before


def test_knowledge_anchor_cannot_redirect_migration_outside_workspace(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = root / ".work-bundle/knowledge"
    try:
        target.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlink unavailable")
    question = question_request()
    request = transfer_request(root, question)
    before = snapshot(outside)
    with pytest.raises(ValueError, match="anchor"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(outside) == before


def test_transfer_reuses_collision_owner_for_misplaced_agenda_identity(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    question = question_request()
    request = transfer_request(root, question)
    data = transfer._agenda(root, question["record"], question["body"])
    policy = store.family_policy(store.load_catalog(planning.CATALOG), "agenda")
    misplaced = root / ".work-bundle/orchestration/agenda/active/oq-other.agenda.yaml"
    misplaced.parent.mkdir(parents=True)
    misplaced.write_bytes(store.serialize_artifact(policy, data))
    before = snapshot(root / ".work-bundle")
    with pytest.raises(SystemExit, match="target conflict"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(root / ".work-bundle") == before
    assert (root / ".work-bundle/knowledge" / question["path"]).is_file()


def test_prospective_agenda_note_reference_rejects_foreign_namespace(tmp_path, knowledge_owner):
    root = workspace(tmp_path / "workspace", "wb-test")
    knowledge = root / ".work-bundle/knowledge"
    question = question_request()
    request = transfer_request(root, question)
    note = note_request("Reference")
    path = write_existing(knowledge, note)
    note["record"]["evidence"] = [{"type": "agenda", "id": "oq-example",
                                  "bindings": {"plan": "plan-x"}, "relation": "confirms"}]
    request["references"] = [{"path": note["path"],
        "expected_digest": knowledge_owner["transactions"].content_digest(path.read_bytes()),
        "record": note["record"], "body": note["body"]}]
    before = snapshot(root / ".work-bundle")
    with pytest.raises(ValueError, match="prospective reference"):
        transfer.transfer_watchpoints(root, request, dry_run=False)
    assert snapshot(root / ".work-bundle") == before
    assert (knowledge / question["path"]).is_file()
