"""Bounded override/entry/relocation behavior; no live store or release fixture."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from test_control_plane_v4 import config_root, run_wb, init_one_member_v4
from perspectives import write_override, resolve_workspace_catalog
from infrastructure import InfrastructureError
from test_perspective_catalogs import laboratory
from test_perspective_knowledge import modules
from test_knowledge_transactions import note_request, question_request, write_existing, snapshot

ROOT = Path(__file__).resolve().parents[1]
LEAF = "investigation/research-question"


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_override_native_create_update_and_stale_refusal(tmp_path):
    config = config_root(tmp_path)
    proposal = tmp_path / "proposal.yaml"
    data = laboratory()
    proposal.write_text(yaml.safe_dump(data))
    created = run_wb(config, "perspective-write", "--operation", "create", "--input", str(proposal))
    assert created.returncode == 0, created.stdout
    target = config / "perspective/override/laboratory-research/catalog.yaml"
    assert json.loads(created.stdout)["path"] == str(target)
    before = snapshot(config)
    assert run_wb(config, "perspective-write", "--operation", "create", "--input", str(proposal)).returncode == 1
    assert snapshot(config) == before
    data["description"] = "Local research"
    proposal.write_text(yaml.safe_dump(data))
    stale = run_wb(config, "perspective-write", "--operation", "update", "--input", str(proposal), "--expected-digest", "sha256:stale")
    assert stale.returncode == 1 and snapshot(config) == before
    updated = run_wb(config, "perspective-write", "--operation", "update", "--input", str(proposal), "--expected-digest", digest(target))
    assert updated.returncode == 0, updated.stdout
    assert yaml.safe_load(target.read_text())["description"] == "Local research"
    assert not (config / "perspective/registry").exists()


@pytest.mark.parametrize("fault", ["id", "tree", "symlink"])
def test_override_invalid_inputs_do_not_touch_official_or_unrelated_data(tmp_path, fault):
    config = config_root(tmp_path)
    official = config / "perspective/registry/untouched"
    official.parent.mkdir(parents=True)
    official.write_text("official")
    data = laboratory()
    if fault == "id":
        data["id"] = "../escape"
    elif fault == "tree":
        data["nodes"][0]["kind"] = "leaf"
    else:
        override = config / "perspective/override"
        override.parent.mkdir(exist_ok=True)
        try:
            override.symlink_to(official.parent, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symlink unavailable: {exc}")
    before = snapshot(config)
    with pytest.raises(InfrastructureError):
        write_override(data, operation="create", config_root=config)
    assert snapshot(config) == before


def relocation_fixture(tmp_path, modules):
    config, workspace, _, _ = init_one_member_v4(tmp_path)
    write_override(laboratory(), operation="create", config_root=config)
    root = workspace / ".work-bundle/knowledge"
    move = note_request()
    source = write_existing(root, move, newline="\n")
    target = copy.deepcopy(move)
    target["record"].update(perspective=LEAF, lifecycle_stage="investigation")
    target["path"] = f"notes/{LEAF}/example.md"
    entry = {k: target[k] for k in ("kind", "path", "record", "body")}
    entry.update(source=move["path"], expected_digest=digest(source))
    return config, workspace, root, source, {
        "schema_version": 1, "catalog": {"source": "override", "id": "laboratory-research"},
        "moves": [entry], "references": [],
    }


def test_relocation_preserves_exact_crlf_body_and_rejects_prose_edit(tmp_path, modules):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    source.write_bytes(source.read_bytes().replace(b"\n", b"\r\n"))
    record, body = modules["core"].parse_front_matter(source.read_bytes().decode("utf-8"))
    entry = request["moves"][0]
    entry.update(expected_digest=digest(source), body=body + "A new claim.\r\n")
    before = snapshot(workspace)
    with pytest.raises(modules["transactions"].KnowledgeError, match="prose"):
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert snapshot(workspace) == before
    entry["body"] = body
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated" and not source.exists()
    saved, saved_body = modules["core"].parse_front_matter((root / entry["path"]).read_bytes().decode("utf-8"))
    assert saved["id"] == record["id"] and saved["status"] == record["status"]
    assert saved_body == body


def test_joint_selection_and_relocation_preserves_ids_status_and_unrelated_legacy(tmp_path, modules):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    question = question_request()
    qsource = write_existing(root, question, newline="\n")
    qtarget = copy.deepcopy(question)
    qtarget["record"]["perspective"] = LEAF
    qtarget["record"]["source_note_ids"] = [request["moves"][0]["record"]["id"]]
    # Preserve content/evidence: the original relationship is already present.
    question["record"]["source_note_ids"] = qtarget["record"]["source_note_ids"]
    qsource = write_existing(root, question, newline="\n")
    qtarget["path"] = f"open-questions/{LEAF}/example.md"
    qentry = {k: qtarget[k] for k in ("kind", "path", "record", "body")}
    qentry.update(source=question["path"], expected_digest=digest(qsource))
    request["moves"].append(qentry)
    legacy = root / "notes/architecture/decisions/old.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("---\nid: retained-legacy\nperspective: architecture/decisions\n---\nLegacy content.\n")
    before = legacy.read_bytes()
    dry = modules["migration"].relocate_records(root, "fixture", request, config_root=config, dry_run=True)
    assert dry["canonical_status"] == "unchanged" and source.exists()
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated" and result["projection_status"] == "rebuilt"
    assert not source.exists() and not qsource.exists()
    assert legacy.read_bytes() == before
    assert resolve_workspace_catalog(workspace).id == "laboratory-research"
    for entry in request["moves"]:
        record, _ = modules["core"].read_front_matter(root / entry["path"])
        assert record["id"] == entry["record"]["id"]
        assert record["status"] == entry["record"]["status"]
    identity = modules["transactions"].canonical_catalog(root)
    assert len(identity["note-example"]) == len(identity["oq-example"]) == 1


@pytest.mark.parametrize("fault", ["stale", "collision", "promotion", "prose", "removed-leaf", "incoming-link"])
def test_relocation_refusals_leave_canonical_state_unchanged(tmp_path, modules, fault):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    entry = request["moves"][0]
    if fault == "stale":
        entry["expected_digest"] = "sha256:wrong"
    elif fault == "collision":
        target = root / entry["path"]
        target.parent.mkdir(parents=True)
        target.write_text("occupied")
    elif fault == "promotion":
        entry["record"]["status"] = "current"
    elif fault == "prose":
        entry["body"] += "\nA new claim.\n"
    else:
        other = note_request("Other")
        if fault == "incoming-link":
            other["record"].update(perspective="architecture/decisions")
            other["path"] = "notes/architecture/decisions/other.md"
            other["body"] = "[Example](../../development-design/architecture/decisions/example.md)\n"
        write_existing(root, other, newline="\n")
    before = snapshot(workspace)
    with pytest.raises(modules["transactions"].KnowledgeError):
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert snapshot(workspace) == before


def test_publication_rollback_and_projection_failure_are_distinct(tmp_path, modules, monkeypatch):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    infra = modules["core"]._infrastructure
    real_write = infra.atomic_write_text
    def fail_source_write(path, text):
        if path == root / request["moves"][0]["path"]:
            raise OSError("injected")
        return real_write(path, text)
    monkeypatch.setattr(infra, "atomic_write_text", fail_source_write)
    before = snapshot(workspace)
    with pytest.raises(infra.InfrastructureError, match="publication failed"):
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert snapshot(workspace) == before
    monkeypatch.setattr(infra, "atomic_write_text", real_write)
    monkeypatch.setattr(modules["migration"], "rebuild_projections",
                        lambda *_: (_ for _ in ()).throw(OSError("index unavailable")))
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated" and result["projection_status"] == "stale"
    assert not source.exists() and (root / request["moves"][0]["path"]).exists()


def test_companion_path_edit_and_stable_id_reference_survive_selected_move(tmp_path, modules):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    other = note_request("Other")
    other["record"].update(perspective="architecture/decisions")
    other["record"]["related_notes"] = [request["moves"][0]["record"]["id"]]
    other["path"] = "notes/architecture/decisions/other.md"
    other["body"] = "[Example](../../development-design/architecture/decisions/example.md)\n"
    path = write_existing(root, other, newline="\n")
    companion = {k: copy.deepcopy(other[k]) for k in ("kind", "path", "record", "body")}
    companion["expected_digest"] = digest(path)
    companion["body"] = f"[Example](../../{request['moves'][0]['path'].removeprefix('notes/')})\n"
    request["references"].append(companion)
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated"
    record, body = modules["core"].read_front_matter(path)
    assert record["related_notes"] == ["note-example"]
    assert "investigation/research-question/example.md" in body
    assert not source.exists()


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_move_removal_failure_reports_existing_rollback_outcome(tmp_path, modules, monkeypatch, rollback_fails):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    infra = modules["core"]._infrastructure
    real_unlink = Path.unlink
    def fail_remove(path, *args, **kwargs):
        if path == source:
            raise OSError("source removal unavailable")
        return real_unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", fail_remove)
    if rollback_fails:
        monkeypatch.setattr(infra, "atomic_write_bytes",
                            lambda *_: (_ for _ in ()).throw(OSError("rollback unavailable")))
    before = snapshot(workspace)
    with pytest.raises(infra.InfrastructureError) as error:
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    expected = "WB_CONTROL_PLANE_TRANSACTION_RECOVERY_REQUIRED" if rollback_fails else "WB_CONTROL_PLANE_TRANSACTION_FAILED"
    assert error.value.code == expected
    assert source.exists()
    if rollback_fails:
        assert error.value.details["rollback_failures"]
    else:
        assert snapshot(workspace) == before


def test_selected_historical_version_is_retained_without_incidental_upgrade(tmp_path, modules):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    record, body = modules["core"].read_front_matter(source)
    record.pop("schema_version")
    record["perspective"] = "architecture/decisions"
    source.unlink()
    old_request = {"path": "notes/architecture/decisions/example.md", "record": record, "body": body}
    source = write_existing(root, old_request, newline="\n")
    entry = request["moves"][0]
    entry.update(source=old_request["path"], expected_digest=digest(source))
    entry["record"].pop("schema_version")
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated"
    saved, _ = modules["core"].read_front_matter(root / entry["path"])
    assert "schema_version" not in saved
    assert saved["id"] == record["id"] and saved["status"] == record["status"]


def test_affected_legacy_evidence_requires_declared_equivalent_id_edit(tmp_path, modules):
    config, workspace, root, source, request = relocation_fixture(tmp_path, modules)
    other = note_request("Evidence")
    other["record"].update(schema_version=1, perspective="architecture/decisions")
    other["record"]["evidence"] = [{
        "type": "source_note", "path": request["moves"][0]["source"], "relation": "validates",
    }]
    other["path"] = "notes/architecture/decisions/evidence.md"
    path = write_existing(root, other, newline="\n")
    before = snapshot(workspace)
    with pytest.raises(modules["transactions"].KnowledgeError, match="evidence"):
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert snapshot(workspace) == before
    companion = {k: copy.deepcopy(other[k]) for k in ("kind", "path", "record", "body")}
    companion["expected_digest"] = digest(path)
    companion["record"]["evidence"] = [{"type": "source_note", "id": "note-example", "relation": "validates"}]
    request["references"].append(companion)
    companion["record"]["evidence"][0]["relation"] = "confirms"
    with pytest.raises(modules["transactions"].KnowledgeError, match="evidence"):
        modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert snapshot(workspace) == before
    companion["record"]["evidence"][0]["relation"] = "validates"
    result = modules["migration"].relocate_records(root, "fixture", request, config_root=config)
    assert result["canonical_status"] == "relocated"
    saved, _ = modules["core"].read_front_matter(path)
    assert saved["evidence"] == companion["record"]["evidence"]


def test_native_relocation_dry_run_and_unbound_preflight_need_no_new_records(tmp_path, modules):
    config, workspace, checkout, _ = init_one_member_v4(tmp_path)
    root = workspace / ".work-bundle/knowledge"
    original = note_request()
    source = write_existing(root, original, newline="\n")
    request = {"schema_version": 1, "catalog": None, "references": [], "moves": [{
        "kind": "note", "source": original["path"], "path": original["path"],
        "expected_digest": digest(source), "record": original["record"], "body": original["body"],
    }]}
    input_file = tmp_path / "relocation.yaml"
    input_file.write_text(yaml.safe_dump(request))
    metadata_path = workspace / ".work-bundle/project.yaml"
    metadata = yaml.safe_load(metadata_path.read_text())
    del metadata["perspective_catalog"]
    metadata_path.write_text(yaml.safe_dump(metadata))
    (workspace / ".work-bundle/perspective/catalog.yaml").unlink()
    import os
    env = os.environ.copy()
    env.update(HOME=str(config.parent), USERPROFILE=str(config.parent), WB_CONFIG_ROOT=str(config),
               WB_WORK_BUNDLE_ROOT=str(ROOT), WORK_BUNDLE_INVOCATION_LOG="0")
    registry_path = config / "registry/projects.yaml"
    registry = yaml.safe_load(registry_path.read_text())
    registry.pop("bindings", None)  # generic old fixture; use current native context input
    registry["registry_schema_version"] = 1
    registry_path.write_text(yaml.safe_dump(registry))
    before = snapshot(workspace)
    result = subprocess.run([sys.executable, str(ROOT / "scripts/ks.py"), "relocate-perspectives",
                             "--project", "fixture", "--workspace-root", str(workspace),
                             "--request-file", str(input_file), "--dry-run"],
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["canonical_status"] == "unchanged"
    assert snapshot(workspace) == before
    preflight = subprocess.run([sys.executable, str(ROOT / "scripts/orch.py"), "repository-preflight",
                               "--workspace-root", str(workspace), "--repository", str(workspace / "source-main")],
                              env=env, capture_output=True, text=True)
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    assert json.loads(preflight.stdout)["repository_preflight"]["status"] == "passed"


@pytest.mark.parametrize("fault", ["missing", "identity", "invalid"])
def test_native_preflight_and_doctor_reject_same_bound_catalog(tmp_path, fault):
    config, workspace, checkout, _ = init_one_member_v4(tmp_path)
    catalog = workspace / ".work-bundle/perspective/catalog.yaml"
    if fault == "missing":
        catalog.unlink()
    elif fault == "identity":
        catalog.write_text(catalog.read_text().replace("id: software-development", "id: wrong"))
    else:
        catalog.write_text("nodes: invalid\n")
    import os
    env = os.environ.copy()
    env.update(HOME=str(config.parent), USERPROFILE=str(config.parent), WB_CONFIG_ROOT=str(config),
               WB_WORK_BUNDLE_ROOT=str(ROOT), WORK_BUNDLE_INVOCATION_LOG="0")
    preflight = subprocess.run([sys.executable, str(ROOT / "scripts/orch.py"), "repository-preflight",
                              "--workspace-root", str(workspace), "--repository", str(checkout)],
                              env=env, capture_output=True, text=True)
    assert preflight.returncode != 0, preflight.stdout
    code = json.loads(preflight.stdout)["repository_preflight"]["failure_code"]
    doctor = run_wb(config, "doctor-workspace", str(workspace))
    assert doctor.returncode != 0
    assert code in doctor.stdout
