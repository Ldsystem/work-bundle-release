"""Native reference behavior; isolated canonical artifacts, no live stores."""
import copy
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from test_knowledge_transactions import modules, local_projections, note_request, write_existing, digest, snapshot

REPO = Path(__file__).resolve().parents[1]


def create_artifact(refs, workspace, family="specification", plan="plan-one", *, outline_version=4, source_spec_id=None):
    legacy_md = False
    if family == "specification":
        data = {
            "artifact_type": family, "schema_version": 3, "id": "spec-one", "title": "One",
            "status": "verified", "project": "fixture", "date_created": "2026-10-13", "last_updated": "2026-10-13",
            "purpose": "Reference behavior", "component": "fixture", "version": "1", "source_knowledge": [],
            "related_handoffs": [], "tags": [],
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
            "initial_user_purpose": "Verify reference behavior.",
            "requirement_breakdown": ["Verify reference resolution"],
            "truth_basis": {
                "purpose": "Reference behavior", "as_is_evidence": ["Fixture"],
                "decision_authority": ["none-relevant"], "expected_delta": ["Resolve reference"],
                "conflict_status": "clear",
            },
            "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
            "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Reference behavior"}],
            "business_flow": {
                "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
                "nodes": [{"id": "bf-1", "title": "Entry", "summary": "Entry", "repository_ids": []}],
            },
            "implementation_flow": {
                "nodes": [{"id": "if-1", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-1"]}],
            },
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        }
        bindings = {}
    elif family == "outline-specification":
        data = {"artifact_type": family, "schema_version": outline_version, "id": "outline-one", "project": "fixture",
                "title": "Outline", "purpose": "Reference behavior", "status": "draft",
                "date_created": "2026-10-13", "last_updated": "2026-10-13", "source_knowledge": [],
                "outcomes": [{"id": "OUT-001", "statement": "A bounded outcome"}], "boundaries": [],
                "stages": [{"id": "stage-one", "title": "One", "intended_outcome": "A bounded outcome",
                            "source_ids": ["OUT-001"], "disposition": "proposed", "specification_id": None,
                            "closure": None, "reason": None}], "completion": {"state": "open", "summary": None}}
        bindings = {}
        if outline_version in {1, 2}:
            legacy_md = True
        if outline_version in {2, 3, 4}:
            data["stages"][0]["execution_path"] = None
        if outline_version in {3, 4}:
            data["contracts"] = [{
                "id": "CTR-001", "kind": "schema", "owner_stage_id": "stage-one",
                "statement": "Pure-YAML outline reference contract", "source_ids": ["OUT-001"],
            }]
            data["stages"][0]["produces_contract_ids"] = ["CTR-001"]
    elif family == "task-plan":
        data = {
            "artifact_type": family, "schema_version": 3, "id": "task-plan-one", "project": "fixture",
            "title": "Retained light plan", "source_spec_id": source_spec_id, "status": "stopped",
            "date_created": "2026-10-26", "last_updated": "2026-10-26",
            "outcome": {"summary": "Actual stopped work", "validation_outcomes": [],
                        "controller_assessment": "Stopped", "knowledge_disposition": "none"},
            "goal": "Retained lightweight work",
            "methodology": {"method": "direct", "capabilities": ["source-editing"]},
            "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
            "steps": [{"id": "step-1", "summary": "Fixture step"}],
            "essential_checks": ["Check fixture"],
        }
        bindings = {"source_spec": source_spec_id} if source_spec_id else {}
    else:
        data = {"artifact_type": "task", "schema_version": 5, "id": "task-one", "plan_id": plan, "phase_id": "phase-one",
                "name": "One", "status": "planned", "order": 1, "task_type": "implementation", "date_created": "2026-10-13",
                "last_updated": "2026-10-13", "source_ids": ["REQ-001"],
                "source_obligations": [{"source_id": "REQ-001", "semantic": "Exact reference"}],
                "truth_basis": {"purpose": "Test", "as_is_evidence": ["Fixture"], "decision_authority": ["Fixture"],
                                "expected_delta": ["Reference"], "conflict_status": "clear"},
                "depends_on": [], "source_files": [], "target_files": ["example.py"], "target_symbols": ["example"],
                "interfaces": {"external_targets": []}, "steps": ["Test"],
                "validation": [{"id": "VAL-001", "kind": "process", "process": {"argv": ["python", "-V"],
                               "repository_id": "source", "working_directory": ".", "timeout_seconds": 10}}],
                "evidence_capability": {"result": "mapped", "reason": "Fixture", "invariants": []},
                "completion_criteria": ["Test"], "methodology": {"primary": "tdd"},
                "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
                "acceptance_review": {"required": True}, "allocated_rules": [], "allocated_skills": [], "handoff_contract": "executor-result-v2"}
        bindings = {"plan": plan, "phase": "phase-one"}
    if legacy_md:
        # Seed historical Markdown read-variant directly on disk to verify read-only legacy compatibility.
        code = (
            "import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            "from artifact_store import canonical_artifact_path,family_policy,load_catalog,select_artifact_policy,serialize_artifact;"
            "cat=Path(sys.argv[2]);pol=select_artifact_policy(family_policy(load_catalog(cat),sys.argv[3]),json.loads(sys.argv[5]),catalog_path=cat);"
            "data=json.loads(sys.argv[5]);bindings=json.loads(sys.argv[6]);"
            "p=canonical_artifact_path(pol,{'workspace_root':Path(sys.argv[4])},identity=data[pol['identity']['field']],state='active',bindings=bindings);"
            "p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(serialize_artifact(pol,data,'Reference fixture'));"
            "print(json.dumps({'path':str(p)}))"
        )
    else:
        code = "import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from artifact_store import write_artifact;print(json.dumps(write_artifact(Path(sys.argv[2]),sys.argv[3],{'workspace_root':Path(sys.argv[4])},json.loads(sys.argv[5]),state='active',bindings=json.loads(sys.argv[6]),body=None,rebuild=False)))"
    observed = subprocess.run([sys.executable, "-c", code, str(REPO / "scripts/orchestration"), str(refs.CATALOG_PATH), family,
                               str(workspace), json.dumps(data), json.dumps(bindings)], check=True, capture_output=True, text=True)
    return json.loads(observed.stdout)


def test_outline_reference_restores_caller_modules_and_path(modules, tmp_path):
    refs = modules["references"]
    knowledge = tmp_path / ".work-bundle/knowledge"
    artifact = create_artifact(refs, tmp_path, "outline-specification")
    reference = {"type": "outline-specification", "id": "outline-one", "relation": "confirms"}
    names = ("core", "artifact_store", "outlines")
    prior = {name: sys.modules.get(name) for name in names}
    prior_path = sys.path[:]
    before = snapshot(tmp_path)
    assert refs.resolve_reference(knowledge, reference)["resolved"]["path"] == artifact["path"]
    assert sys.path == prior_path
    assert all(sys.modules.get(name) is module for name, module in prior.items())
    assert snapshot(tmp_path) == before
    # Structurally invalid bytes remain invalid, rather than borrowing a caller's
    # module or bypassing the outline owner's cross-field checks.
    path = Path(artifact["path"])
    path.write_text(path.read_text().replace("source_ids:\n  - OUT-001", "source_ids:\n  - OUT-404"))
    assert refs.resolve_reference(knowledge, reference)["status"] == "invalid"
    assert sys.path == prior_path
    assert all(sys.modules.get(name) is module for name, module in prior.items())


def test_public_ks_outline_reference_without_import_path_injection(modules, tmp_path):
    refs = modules["references"]
    workspace = tmp_path / "workspace"
    knowledge = workspace / ".work-bundle/knowledge"
    artifact = create_artifact(refs, workspace, "outline-specification", outline_version=2)
    request = note_request()
    request["record"]["evidence"] = [{"type": "outline-specification", "id": "outline-one", "relation": "confirms"}]
    content = tmp_path / "request.yaml"
    content.write_text(yaml.safe_dump(request), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    argv = [sys.executable, str(REPO / "scripts/ks.py"), "mutate-knowledge", "--project", "fixture",
            "--knowledge-root", str(knowledge), "--request-file", str(content), "--dry-run"]
    before = snapshot(tmp_path)
    observed = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert observed.returncode == 0, observed.stdout + observed.stderr
    assert json.loads(observed.stdout)["canonical_status"] == "unchanged"
    assert snapshot(tmp_path) == before
    path = Path(artifact["path"])
    valid_bytes = path.read_bytes()
    path.write_bytes(valid_bytes.replace(b"source_ids:\n  - OUT-001", b"source_ids:\n  - OUT-404"))
    before = snapshot(tmp_path)
    observed = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert observed.returncode == 2 and json.loads(observed.stdout)["error"] == "KS_REFERENCE_TARGET"
    assert snapshot(tmp_path) == before
    # The same identity in another workspace grants no local reference.
    path.unlink()
    create_artifact(refs, tmp_path / "other-workspace", "outline-specification", outline_version=2)
    before = snapshot(tmp_path)
    observed = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert observed.returncode == 2 and json.loads(observed.stdout)["error"] == "KS_REFERENCE_MISSING"
    assert snapshot(tmp_path) == before


def test_ks_outline_v3_yaml_reference_resolution_and_invalid_detection(modules, tmp_path):
    refs = modules["references"]
    assert refs.CATALOG_PATH.name == "artifact-family-catalog-v17.yaml"
    workspace = tmp_path / "workspace-v3"
    knowledge = workspace / ".work-bundle/knowledge"
    artifact = create_artifact(refs, workspace, "outline-specification", outline_version=4)
    assert artifact["path"].endswith(".outline.yaml")
    reference = {"type": "outline-specification", "id": "outline-one", "relation": "confirms"}
    resolved = refs.resolve_reference(knowledge, reference)
    assert resolved["status"] == "resolved"
    assert resolved["resolved"]["path"] == artifact["path"]

    request = note_request()
    request["record"]["evidence"] = [reference]
    content = tmp_path / "request-v3.yaml"
    content.write_text(yaml.safe_dump(request), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    argv = [sys.executable, str(REPO / "scripts/ks.py"), "mutate-knowledge", "--project", "fixture",
            "--knowledge-root", str(knowledge), "--request-file", str(content), "--dry-run"]
    observed = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert observed.returncode == 0, observed.stdout + observed.stderr

    # Corrupt a v3 contract stage reference -> ks.py must detect invalid target via outlines._structure
    path = Path(artifact["path"])
    path.write_text(path.read_text(encoding="utf-8").replace("owner_stage_id: stage-one", "owner_stage_id: stage-missing"), encoding="utf-8")
    assert refs.resolve_reference(knowledge, reference)["status"] == "invalid"
    observed = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert observed.returncode == 2 and json.loads(observed.stdout)["error"] == "KS_REFERENCE_TARGET"


def archive_native(refs, workspace, family, identity, bindings):
    # Separate interpreter preserves the orchestration owner's module namespace.
    code = "import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from artifact_store import transition_artifact;transition_artifact(Path(sys.argv[2]),sys.argv[3],{'workspace_root':Path(sys.argv[4])},identity=sys.argv[5],current_state='active',target_state='archived',bindings=json.loads(sys.argv[6]))"
    subprocess.run([sys.executable, "-c", code, str(REPO / "scripts/orchestration"), str(refs.CATALOG_PATH), family,
                    str(workspace), identity, json.dumps(bindings)], check=True, capture_output=True, text=True)


@pytest.mark.parametrize("linked", [False, True])
def test_note_task_plan_reference_needs_no_optional_spec_namespace_and_survives_archive(
    modules, local_projections, tmp_path, linked,
):
    refs = modules["references"]
    knowledge = tmp_path / ".work-bundle/knowledge"
    if linked:
        create_artifact(refs, tmp_path)
    created = create_artifact(refs, tmp_path, "task-plan", source_spec_id="spec-one" if linked else None)
    reference = {"type": "task-plan", "id": "task-plan-one", "relation": "confirms"}
    request = note_request("Retained")
    request["record"]["evidence"] = [reference]
    assert local_projections.mutate_record(knowledge, "fixture", request)["canonical_status"] == "replaced"
    note = knowledge / request["path"]
    original = note.read_bytes()
    before = refs.resolve_reference(knowledge, reference)
    assert before["status"] == "resolved" and before["bindings"] == {}
    assert before["resolved"]["path"] == created["path"]
    archive_native(refs, tmp_path, "task-plan", "task-plan-one", {"source_spec": "spec-one"} if linked else {})
    after = refs.resolve_reference(knowledge, reference)
    assert after["status"] == "resolved" and after["bindings"] == {}
    assert after["resolved"]["state"] == "archived" and note.read_bytes() == original
    duplicate = Path(created["path"])
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    duplicate.write_bytes(Path(after["resolved"]["path"]).read_bytes())
    assert refs.resolve_reference(knowledge, reference)["status"] == "ambiguous"
    assert note.read_bytes() == original


def test_archive_changes_resolution_not_note_bytes(modules, local_projections, tmp_path):
    refs = modules["references"]
    knowledge = tmp_path / ".work-bundle/knowledge"
    create_artifact(refs, tmp_path)
    create_artifact(refs, tmp_path, "task")
    request = note_request()
    request["record"]["evidence"] = [{"type": "specification", "id": "spec-one", "relation": "confirms"},
        {"type": "task", "id": "task-one", "bindings": {"plan": "plan-one", "phase": "phase-one"}, "relation": "implements"}]
    local_projections.mutate_record(knowledge, "fixture", request)
    note = knowledge / request["path"]
    before = note.read_bytes()
    for reference in request["record"]["evidence"]:
        assert refs.resolve_reference(knowledge, reference)["resolved"]["state"] == "active"
        archive_native(refs, tmp_path, reference["type"], reference["id"], reference.get("bindings", {}))
        assert refs.resolve_reference(knowledge, reference)["resolved"]["state"] == "archived"
    assert note.read_bytes() == before


def test_namespace_duplicates_and_unrelated_malformed_sibling(modules, tmp_path):
    refs = modules["references"]
    knowledge = tmp_path / ".work-bundle/knowledge"
    first = create_artifact(refs, tmp_path, "task")
    create_artifact(refs, tmp_path, "task", "plan-two")
    reference = {"type": "task", "id": "task-one", "relation": "validates", "bindings": {"plan": "plan-one", "phase": "phase-one"}}
    sibling = Path(first["path"]).with_name("task-bad.task.yaml")
    sibling.write_text("id: [broken")
    assert refs.resolve_reference(knowledge, reference)["status"] == "resolved"
    assert refs.resolve_reference(knowledge, {**reference, "bindings": {"plan": "plan-two", "phase": "phase-one"}})["status"] == "resolved"
    assert refs.resolve_reference(knowledge, {**reference, "bindings": {"plan": "plan-one"}})["status"] == "invalid"
    wrong = copy.deepcopy(reference)
    wrong["bindings"]["phase"] = "phase-other"
    assert refs.resolve_reference(knowledge, wrong)["status"] == "missing"
    active = Path(first["path"])
    duplicate = tmp_path / ".work-bundle/orchestration/plan/archived" / active.relative_to(
        tmp_path / ".work-bundle/orchestration/plan/active")
    duplicate.parent.mkdir(parents=True)
    duplicate.write_bytes(Path(first["path"]).read_bytes())
    assert refs.resolve_reference(knowledge, reference)["status"] == "ambiguous"


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_migration_is_selected_atomic_and_dry_run_is_inert(modules, local_projections, tmp_path, newline):
    refs = modules["references"]
    knowledge = tmp_path / ".work-bundle/knowledge"
    artifact = create_artifact(refs, tmp_path)
    source = tmp_path / "source.py"
    source.write_text("print('example')\n")
    request = note_request()
    request["record"].pop("schema_version")
    request["record"]["evidence"] = [
        {"type": "specification", "path": Path(artifact["path"]).relative_to(tmp_path).as_posix(), "relation": "confirms"},
        {"type": "source_code", "path": "source.py", "relation": "implements"}]
    path = write_existing(knowledge, request, newline=newline)
    before = snapshot(tmp_path)
    observed = local_projections.migrate_note_references(knowledge, "fixture", request["path"], digest(path), dry_run=True)
    assert observed["unresolved"] == [] and snapshot(tmp_path) == before
    request["record"]["evidence"].append({"type": "plan", "path": "absent.yaml", "relation": "validates"})
    write_existing(knowledge, request, newline=newline)
    before = snapshot(tmp_path)
    blocked = local_projections.migrate_note_references(knowledge, "fixture", request["path"], digest(path))
    assert blocked["canonical_status"] == "unchanged" and blocked["unresolved_count"] == 1
    assert len(blocked["convertible"]) == 1 and snapshot(tmp_path) == before
    request["record"]["evidence"].pop()
    write_existing(knowledge, request, newline=newline)
    original_body = modules["core"].parse_front_matter(path.read_bytes().decode("utf-8"))[1]
    result = local_projections.migrate_note_references(knowledge, "fixture", request["path"], digest(path))
    assert result["canonical_status"] == "replaced"
    record, body = modules["core"].parse_front_matter(path.read_bytes().decode("utf-8"))
    assert record == {**request["record"], "schema_version": 3, "evidence": [
        {"type": "specification", "id": "spec-one", "relation": "confirms"}, request["record"]["evidence"][1]]}
    assert body == original_body


def test_source_note_selected_conversion_refuses_duplicate_identity(modules, local_projections, tmp_path):
    target = note_request("Target")
    target["record"].pop("schema_version")
    target_path = write_existing(tmp_path, target)
    request = note_request()
    request["record"].pop("schema_version")
    request["record"]["evidence"] = [{"type": "source_note", "path": target["path"], "relation": "derives_from"}]
    path = write_existing(tmp_path, request)
    second = target_path.with_name("duplicate.md")
    second.write_bytes(target_path.read_bytes())
    before = snapshot(tmp_path)
    result = local_projections.migrate_note_references(tmp_path, "fixture", request["path"], digest(path))
    assert result["unresolved"][0]["code"] == "KS_REFERENCE_DUPLICATE" and snapshot(tmp_path) == before
    second.unlink()
    result = local_projections.migrate_note_references(tmp_path, "fixture", request["path"], digest(path))
    assert result["canonical_status"] == "replaced"
    assert modules["core"].read_front_matter(path)[0]["evidence"] == [{"type": "source_note", "id": target["record"]["id"], "relation": "derives_from"}]


def test_native_doctor_migration_finding_is_read_only_and_clears(modules, local_projections, tmp_path, monkeypatch, capsys):
    doctor = importlib.import_module("doctor")
    # Isolate unrelated toolkit documentation/anchor checks, not the diagnostic.
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **kwargs: None)
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "project.yaml").write_text("statuses: [draft, current, confirmed, implemented, superseded, deprecated, rejected, proposed]\n")
    target = note_request("Target")
    target["record"].pop("schema_version")
    write_existing(root, target)
    request = note_request()
    request["record"].pop("schema_version")
    request["record"]["evidence"] = [{"type": "source_note", "path": target["path"], "relation": "derives_from"},
        {"type": "source_code", "path": "file.py", "relation": "implements"}]
    (root / "file.py").write_text("pass\n")
    path = write_existing(root, request)
    args = modules["dispatcher"].build_parser().parse_args(["doctor", "--project", "fixture", "--knowledge-root", str(root)])
    before = snapshot(tmp_path)
    with pytest.raises(SystemExit) as error:
        doctor.cmd_doctor(args)
    assert error.value.code == 1
    output = capsys.readouterr().out
    assert "migration-required:" in output and "evidence[0]" in output and "evidence[1]" not in output
    assert snapshot(tmp_path) == before
    local_projections.migrate_note_references(root, "fixture", request["path"], digest(path))
    capsys.readouterr()
    try:
        doctor.cmd_doctor(args)
    except SystemExit:
        pass  # Other existing projection diagnostics do not affect this claim.
    assert "migration-required:" not in capsys.readouterr().out


def test_selected_migration_route_is_dry_run_and_rejects_protected_selector_before_read(modules, tmp_path, capsys, monkeypatch):
    request = note_request()
    request["record"].pop("schema_version")
    path = write_existing(tmp_path, request)
    before = snapshot(tmp_path)
    args = modules["dispatcher"].build_parser().parse_args([
        "migrate-references", "--project", "fixture", "--knowledge-root", str(tmp_path),
        "--note", request["path"], "--expected-digest", digest(path), "--dry-run"])
    args.func(args)
    observed = json.loads(capsys.readouterr().out)
    assert observed["dry_run"] and observed["canonical_status"] == "unchanged" and snapshot(tmp_path) == before
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("protected selector must not be read"))
    with pytest.raises(modules["transactions"].KnowledgeError, match="invalid selected note path"):
        modules["transactions"].migrate_note_references(tmp_path, "fixture", "credentials/credentials.yaml", "unavailable")


def test_genuine_orchestration_runtime_file_is_not_identity_evidence(modules, local_projections, tmp_path, monkeypatch, capsys):
    root = tmp_path / ".work-bundle/knowledge"
    root.mkdir(parents=True)
    (root / "project.yaml").write_text("statuses: [draft, current, confirmed, implemented, superseded, deprecated, rejected, proposed]\n")
    runtime_path = ".work-bundle/orchestration/qa/logs/run.log"
    log = tmp_path / runtime_path
    log.parent.mkdir(parents=True)
    log.write_text("Observed process exited normally.\n")
    request = note_request()
    reference = {"type": "runtime_observation", "path": runtime_path, "relation": "observes"}
    request["record"]["evidence"] = [reference]
    result = local_projections.mutate_record(root, "fixture", request)
    assert result["canonical_status"] == "replaced"
    assert modules["references"].requires_reference_migration(reference) is False
    assert modules["references"].convert_legacy_reference(root, reference) == (reference, None)
    doctor = modules["doctor"]
    toolkit = tmp_path / "toolkit"
    toolkit.mkdir()
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **kwargs: None)
    before = snapshot(tmp_path)
    args = modules["dispatcher"].build_parser().parse_args(["doctor", "--project", "fixture", "--knowledge-root", str(root)])
    try:
        doctor.cmd_doctor(args)
    except SystemExit:
        pass
    assert "migration-required:" not in capsys.readouterr().out
    assert snapshot(tmp_path) == before


def test_note_directory_is_not_a_blanket_identity_boundary(modules, local_projections, tmp_path):
    root = tmp_path / ".work-bundle/knowledge"
    file_path = ".work-bundle/knowledge/notes/development-design/architecture/decisions/run.log"
    log = tmp_path / file_path
    log.parent.mkdir(parents=True)
    log.write_text("A genuine process observation.\n")
    reference = {"type": "runtime_observation", "path": file_path, "relation": "observes"}
    request = note_request()
    request["record"]["evidence"] = [reference]
    assert local_projections.mutate_record(root, "fixture", request)["canonical_status"] == "replaced"
    assert not modules["references"].requires_reference_migration(reference, root)
    assert modules["references"].convert_legacy_reference(root, reference) == (reference, None)
    target = note_request("Target")
    target_path = write_existing(root, target)
    disguised = {"type": "source_code", "path": target_path.relative_to(tmp_path).as_posix(), "relation": "implements"}
    assert modules["references"].requires_reference_migration(disguised, root)
    with pytest.raises(ValueError, match="KS_REFERENCE_FILE_INVALID"):
        modules["references"].validate_new_reference(root, disguised)
    assert modules["references"].convert_legacy_reference(root, disguised) == (
        {"type": "source_note", "id": target["record"]["id"], "relation": "implements"}, None)


def test_malformed_source_note_target_and_sibling_are_bounded(modules, local_projections, tmp_path):
    target = note_request("Target")
    target_path = write_existing(tmp_path, target)
    malformed = target_path.with_name("malformed.md")
    malformed.write_text("---\nid: [broken\n---\nBody\n")
    reference = {"type": "source_note", "id": target["record"]["id"], "relation": "confirms"}
    before = snapshot(tmp_path)
    assert modules["references"].resolve_reference(tmp_path, reference)["status"] == "resolved"
    assert snapshot(tmp_path) == before
    request = note_request()
    request["record"].pop("schema_version")
    request["record"]["evidence"] = [{"type": "source_note", "path": malformed.relative_to(tmp_path).as_posix(), "relation": "confirms"}]
    path = write_existing(tmp_path, request)
    before = snapshot(tmp_path)
    result = local_projections.migrate_note_references(tmp_path, "fixture", request["path"], digest(path))
    assert result["unresolved"] == [{"index": 0, "code": "KS_REFERENCE_TARGET"}]
    assert result["canonical_status"] == "unchanged" and snapshot(tmp_path) == before
    target_path.write_bytes(malformed.read_bytes())
    before = snapshot(tmp_path)
    assert modules["references"].resolve_reference(tmp_path, reference)["status"] in {"missing", "invalid"}
    assert snapshot(tmp_path) == before


def test_unsupported_existing_note_version_is_not_silently_updated(modules, local_projections, tmp_path):
    request = note_request()
    old = copy.deepcopy(request)
    old["record"]["schema_version"] = 99
    path = write_existing(tmp_path, old)
    request.update(effect="update", expected_digest=digest(path), body="Replacement prose.\n")
    before = snapshot(tmp_path)
    with pytest.raises(modules["transactions"].KnowledgeError, match="unsupported.*version"):
        local_projections.mutate_record(tmp_path, "fixture", request)
    assert snapshot(tmp_path) == before


def test_supported_explicit_v1_note_updates_to_current_writer_version(modules, local_projections, tmp_path):
    request = note_request()
    old = copy.deepcopy(request)
    old["record"]["schema_version"] = 1
    path = write_existing(tmp_path, old)
    request.update(effect="update", expected_digest=digest(path), body="A bounded correction.\n")
    assert local_projections.mutate_record(tmp_path, "fixture", request)["canonical_status"] == "replaced"
    record, body = modules["core"].read_front_matter(path)
    assert record["schema_version"] == 3 and record["id"] == old["record"]["id"] and body == request["body"]


@pytest.mark.parametrize("evidence", [
    {"type": "source_code", "path": "credentials/credentials.yaml", "relation": "observes"},
    {"type": "source_code", "path": "../outside.py", "relation": "observes"},
    {"type": "source_code", "path": ".work-bundle/orchestration/spec/active/spec-one.spec.md", "relation": "observes"},
    {"type": "specification", "id": "spec-missing", "relation": "confirms"},
])
def test_new_invalid_references_refuse_before_effect(modules, tmp_path, evidence):
    request = note_request()
    request["record"]["evidence"] = [evidence]
    before = snapshot(tmp_path)
    with pytest.raises(modules["transactions"].KnowledgeError):
        modules["transactions"].mutate_record(tmp_path, "fixture", request)
    assert snapshot(tmp_path) == before


def test_current_writer_emits_v3(modules, local_projections, tmp_path):
    request = note_request()
    request["record"].pop("schema_version")
    local_projections.mutate_record(tmp_path, "fixture", request)
    assert modules["core"].read_front_matter(tmp_path / request["path"])[0]["schema_version"] == 3


def test_note_id_reference_and_new_legacy_path_refusal(modules, local_projections, tmp_path):
    target = note_request("Target")
    write_existing(tmp_path, target)
    request = note_request()
    request["record"]["evidence"] = [{"type": "source_note", "id": "note-target", "relation": "confirms"}]
    local_projections.mutate_record(tmp_path, "fixture", request)
    other = note_request("Other")
    other["record"]["evidence"] = [{"type": "source_note", "path": target["path"], "relation": "confirms"}]
    before = snapshot(tmp_path)
    with pytest.raises(modules["transactions"].KnowledgeError):
        local_projections.mutate_record(tmp_path, "fixture", other)
    assert snapshot(tmp_path) == before


def test_prose_and_removal_keep_unavailable_unchanged_refs(modules, local_projections, tmp_path):
    request = note_request()
    request["record"].pop("schema_version")
    request["record"]["evidence"] = [
        {"type": "specification", "path": "missing.spec.md", "relation": "confirms"},
        {"type": "source_note", "id": "note-missing", "relation": "derives_from"},
    ]
    path = write_existing(tmp_path, request)
    request.update(effect="update", expected_digest=digest(path), body="A scoped prose correction.\n")
    local_projections.mutate_record(tmp_path, "fixture", request)
    request.update(expected_digest=digest(path))
    request["record"]["evidence"].pop()
    local_projections.mutate_record(tmp_path, "fixture", request)
    assert modules["core"].read_front_matter(path)[0]["evidence"] == request["record"]["evidence"]


@pytest.mark.parametrize("version", [1, 2, 4, True, "3"])
def test_writer_refuses_unknown_or_old_explicit_version(modules, tmp_path, version):
    request = note_request()
    request["record"]["schema_version"] = version
    with pytest.raises(modules["transactions"].KnowledgeError):
        modules["transactions"].mutate_record(tmp_path, "fixture", request)
    assert snapshot(tmp_path) == {}
