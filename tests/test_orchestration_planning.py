"""Optional planning records through the real CLI/store producer-consumer seam."""
from __future__ import annotations

import hashlib
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/orchestration"))
import dispatcher
import artifact_store as store
import planning


def workspace(path, identity):
    control = path / ".work-bundle"
    control.mkdir(parents=True)
    (control / "project.yaml").write_text(yaml.safe_dump({
        "metadata_version": 4, "authority": "canonical",
        "workspace": {"id": identity, "slug": identity, "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [{"id": "source", "role": "source", "locator": {"type": "manual", "value": "fixture"},
            "default_branch": "main", "workspace_binding": {"type": "member", "name": "source"},
            "materialization": {"required": True}, "operation_policy": "inherit"}],
    }))
    (path / "source").mkdir()
    config = path / ".fixture-home/.work-bundle"
    (config / "registry").mkdir(parents=True)
    (config / "bootstrap.yaml").write_text(yaml.safe_dump({
        "bootstrap_version": "v1", "authority": "canonical", "work_bundle_root": str(ROOT),
        "project_registry": "$work_bundle_config_root/registry/projects.yaml",
        "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
    }))
    (config / "registry/projects.yaml").write_text(yaml.safe_dump({
        "registry_schema_version": 1, "projects": [],
        "device_bindings": {identity: {"slug": identity, "workspace_root": str(path), "control_plane_path": str(control),
            "control_plane_remote": "", "observed_control_plane_head": "", "repositories": {
                "source": {"project_root": str(path / "source"), "checkout_kind": "manual", "observed_branch": "",
                    "observed_head": "", "observed_at": "2026-10-23T00:00:00Z", "git_common_dir": ""}}}},
    }))
    return path


def cli(root, *args, ok=True):
    result = subprocess.run([sys.executable, str(ROOT / "scripts/orch.py"), "--workspace-root", str(root), *args],
                            text=True, capture_output=True, env={**os.environ, "HOME": str(root / ".fixture-home"),
                                "USERPROFILE": str(root / ".fixture-home"), "WB_CONFIG_ROOT": str(root / ".fixture-home/.work-bundle")})
    if not ok:
        assert result.returncode != 0, result.stdout
        return result
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def input_file(tmp_path, value):
    path = tmp_path / "semantic.yaml"
    path.write_text(yaml.safe_dump(value))
    return str(path)


def configured_cli(root, config_root, *args, ok=True, prefix=False):
    selectors = ["--config-root", str(config_root)]
    argv = [*selectors, *args] if prefix else [*args, *selectors]
    result = subprocess.run([sys.executable, str(ROOT / "scripts/orch.py"), "--workspace-root", str(root), *argv],
                            text=True, capture_output=True)
    if not ok:
        assert result.returncode != 0, result.stdout
        return result
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def agenda(**changes):
    return {"title": "Investigate", "kind": "idea", "status": "open", "description": "A useful early idea.",
            "tags": [], "links": [], "resolution": None, **changes}


def test_public_cli_workspace_bound_lifecycle(tmp_path):
    a = workspace(tmp_path / "a", "wb-a")
    b = workspace(tmp_path / "b", "wb-b")
    payload = input_file(tmp_path, agenda())
    first = cli(a, "write-agenda", "--id", "agenda-local", "--content-file", payload)
    second = cli(b, "write-agenda", "--id", "agenda-local", "--content-file", payload)
    assert first["write_effect"] == second["write_effect"] == "applied"
    read_a = cli(a, "get-agenda", "--id", "agenda-local")
    read_b = cli(b, "get-agenda", "--id", "agenda-local")
    assert read_a["data"]["workspace_id"] == "wb-a"
    assert read_b["data"]["workspace_id"] == "wb-b"
    assert len(cli(a, "list-agendas")["records"]) == 1


    sprint = {"title": "Optional grouping", "goal": "See current work", "status": "planned",
              "members": [{"type": "agenda", "id": "agenda-local"}]}
    created = cli(a, "write-sprint", "--id", "sprint-one", "--content-file", input_file(tmp_path, sprint))
    assert cli(a, "get-sprint", "--id", "sprint-one")["data"]["members"] == sprint["members"]
    before = Path(first["path"]).read_bytes()
    sprint["status"] = "closed"
    closed = cli(a, "write-sprint", "--id", "sprint-one", "--expected-digest", created["digest"],
                 "--content-file", input_file(tmp_path, sprint))
    cli(a, "archive-sprint", "--id", "sprint-one", "--expected-digest", closed["digest"])
    assert Path(first["path"]).read_bytes() == before
    resolved = agenda(status="resolved", resolution={"summary": "Recorded the outcome.", "closed_at": "2026-10-23"})
    updated = cli(a, "write-agenda", "--id", "agenda-local", "--expected-digest", first["digest"],
                  "--content-file", input_file(tmp_path, resolved))
    archived = cli(a, "archive-agenda", "--id", "agenda-local", "--expected-digest", updated["digest"])
    assert archived["state"] == "archived"
    assert cli(a, "get-agenda", "--id", "agenda-local")["data"]["status"] == "resolved"
    # Canonical reads do not need the disposable projection.
    (a / ".work-bundle/orchestration/agenda/index.jsonl").unlink()
    assert cli(a, "get-agenda", "--id", "agenda-local")["identity"] == "agenda-local"
    cli(a, "index-agendas")
    assert len(cli(a, "list-agendas")["records"]) == 1


@pytest.mark.parametrize("changes", [
    {"unknown": True}, {"workspace_id": "wb-foreign"}, {"schema_version": 1},
    {"kind": "feature"}, {"status": "resolved", "resolution": None},
    {"description": "  "}, {"resolution": {"summary": "Not closed", "closed_at": "2026-99-99"}},
    {"links": [{"type": "agenda", "id": "agenda-missing", "relation": "related"}]},
    {"links": [{"type": "agenda", "id": "agenda-missing", "relation": "related", "bindings": {"path": "../escape"}}]},
])
def test_rejected_semantic_writes_preserve_existing_authority(tmp_path, changes):
    root = workspace(tmp_path / "workspace", "wb-test")
    first = planning.write_record(root, "agenda", agenda(), identity="agenda-one")
    before = {path: path.read_bytes() for path in (root / ".work-bundle/orchestration").rglob("*") if path.is_file()}
    with pytest.raises(SystemExit):
        planning.write_record(root, "agenda", agenda(**changes), identity="agenda-one", expected_digest=first["digest"])
    assert before == {path: path.read_bytes() for path in (root / ".work-bundle/orchestration").rglob("*") if path.is_file()}


def test_stale_duplicate_foreign_and_symlink_effects_refuse(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    first = planning.write_record(root, "agenda", agenda(), identity="agenda-one")
    path = Path(first["path"])
    before = path.read_bytes()
    for expected in (None, "0" * 64):
        with pytest.raises(SystemExit, match="digest"):
            planning.write_record(root, "agenda", agenda(title="Changed"), identity="agenda-one", expected_digest=expected)
    with pytest.raises(SystemExit, match="identity"):
        planning.write_record(root, "agenda", agenda(), identity="../escape")
    with pytest.raises(SystemExit, match="terminal"):
        planning.archive_record(root, "agenda", "agenda-one", first["digest"])
    assert path.read_bytes() == before
    duplicate = path.parent.parent / "archived" / path.name
    duplicate.parent.mkdir()
    duplicate.write_bytes(before)
    with pytest.raises(SystemExit, match="multiple"):
        planning.write_record(root, "agenda", agenda(), identity="agenda-one", expected_digest=first["digest"])
    observed = planning.list_records(root, "agenda")
    assert observed["records"] == [] and observed["diagnostics"][0]["code"] == "identity.duplicate"
    duplicate.unlink()
    other = workspace(tmp_path / "other", "wb-other")
    data = store.read_yaml_mapping(path)
    with pytest.raises(SystemExit, match="another workspace"):
        store.write_artifact(planning.CATALOG, "agenda", {"workspace_root": other}, data, state="active")
    # Unsafe canonical directories cannot redirect writes outside the workspace.
    target = root / ".work-bundle/orchestration/sprint"
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        target.symlink_to(outside, target_is_directory=True)
    except OSError:
        return  # Platform lacks directory symlink permission; other refusals still ran.
    with pytest.raises(SystemExit, match="symlink|anchor"):
        planning.write_record(root, "sprint", {"title": "One", "goal": "Try", "status": "planned", "members": []}, identity="sprint-one")
    assert not list(outside.iterdir())


def test_bounded_filters_minimal_kinds_and_supplied_terminal_states(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    assert planning.list_records(root, "agenda")["records"] == []
    assert not (root / ".work-bundle/orchestration").exists()
    for kind in ("decision", "idea", "todo"):
        record = planning.write_record(root, "agenda", agenda(kind=kind, tags=["selected"]), identity="agenda-" + kind)
        supplied = agenda(kind=kind, status="dismissed", resolution={"summary": "User changed direction", "closed_at": "2026-10-23"})
        planning.write_record(root, "agenda", supplied, identity=record["identity"], expected_digest=record["digest"])
    assert planning.list_records(root, "agenda", kind="todo")["total"] == 1
    assert planning.list_records(root, "agenda", status="dismissed", offset=1, limit=1)["total"] == 3
    assert len(planning.list_records(root, "agenda", offset=1, limit=1)["records"]) == 1
    with pytest.raises(SystemExit, match="pagination"):
        planning.list_records(root, "agenda", limit=501)
    base = {"title": "Group", "goal": "Try", "status": "planned", "members": []}
    for bad in (
        {**base, "start_date": "2026-10-24", "end_date": "2026-10-23"},
        {**base, "start_date": "2026-02-30"},
        {**base, "members": [{"type": "agenda", "id": "agenda-todo"}, {"type": "agenda", "id": "agenda-todo", "bindings": {}}]},
    ):
        with pytest.raises(SystemExit):
            planning.write_record(root, "sprint", bad, identity="sprint-invalid")
    assert not (root / ".work-bundle/orchestration/sprint").exists()
    members = [{"type": "agenda", "id": "agenda-todo"}, {"type": "agenda", "id": "agenda-decision"}]
    for identity in ("sprint-one", "sprint-two"):
        planning.write_record(root, "sprint", {**base, "members": members}, identity=identity)
    assert planning.get_record(root, "sprint", "sprint-one")["data"]["members"] == members
    assert planning.list_records(root, "sprint", member_id="agenda-todo")["total"] == 2


def test_reference_reads_survive_archive_and_expose_missing_without_repair(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    target = planning.write_record(root, "agenda", agenda(status="resolved", resolution={"summary": "Done", "closed_at": "2026-10-23"}), identity="agenda-target")
    source = planning.write_record(root, "agenda", agenda(links=[{"type": "agenda", "id": "agenda-target", "relation": "related"}]), identity="agenda-source")
    before = Path(source["path"]).read_bytes()
    archived = planning.archive_record(root, "agenda", target["identity"], target["digest"])
    assert planning.get_record(root, "agenda", source["identity"])["references"][0]["resolved"]["state"] == "archived"
    Path(archived["path"]).unlink()
    assert planning.get_record(root, "agenda", source["identity"])["references"][0]["status"] == "missing"
    assert Path(source["path"]).read_bytes() == before
    with pytest.raises(SystemExit, match="reference"):
        planning.write_record(root, "agenda", agenda(links=[{"type": "agenda", "id": "agenda-target", "relation": "related"}]),
                              identity=source["identity"], expected_digest=source["digest"])


def test_projection_failure_reports_applied_canonical_write(tmp_path, monkeypatch):
    root = workspace(tmp_path / "workspace", "wb-test")
    def unavailable(*args, **kwargs):
        raise OSError("projection unavailable")
    monkeypatch.setattr(store, "rebuild_index", unavailable)
    first = planning.write_record(root, "agenda", agenda(), identity="agenda-one")
    assert first["write_effect"] == "applied" and first["index_effect"] == "stale" and first["partial_effect"]
    assert planning.get_record(root, "agenda", "agenda-one")["data"]["title"] == "Investigate"
    terminal = planning.write_record(root, "agenda", agenda(status="dismissed", resolution={"summary": "Done", "closed_at": "2026-10-23"}),
                                    identity="agenda-one", expected_digest=first["digest"])
    monkeypatch.setattr(planning, "rebuild_index", unavailable)
    archived = planning.archive_record(root, "agenda", "agenda-one", terminal["digest"])
    assert archived["write_effect"] == "applied" and archived["index_effect"] == "stale"
    assert planning.get_record(root, "agenda", "agenda-one")["state"] == "archived"


def test_typed_graph_and_task_authority_are_independent_of_planning(tmp_path):
    from test_orchestration_stage5_current_path import _write_stage5_plan_tree
    import documents
    import review_identity
    root = workspace(tmp_path / "workspace", "wb-test")
    _write_stage5_plan_tree(root)
    before = {path: path.read_bytes() for path in (root / ".work-bundle/orchestration").rglob("*") if path.is_file()}
    authority = review_identity.canonical_task_authority_identity(root, "plan-stage5", "task-stage5")
    record = planning.write_record(root, "agenda", agenda(links=[{"type": "specification", "id": "spec-stage5", "relation": "implementation"}]), identity="agenda-one")
    sprint = planning.write_record(root, "sprint", {"title": "Group", "goal": "Try", "status": "closed",
        "members": [{"type": "specification", "id": "spec-stage5"}, {"type": "agenda", "id": "agenda-one"}]}, identity="sprint-one")
    planning.archive_record(root, "sprint", "sprint-one", sprint["digest"])
    assert authority == review_identity.canonical_task_authority_identity(root, "plan-stage5", "task-stage5")
    assert all(path.read_bytes() == content for path, content in before.items())
    graph = documents.canonical_graph(None, root=root)
    assert not graph["unresolved"]
    assert any(edge["source"] == record["path"] and edge["field"] == "links" for edge in graph["relationships"])
    assert sum(edge["field"] == "members" for edge in graph["relationships"]) == 2


def test_source_note_reference_uses_existing_owner_without_module_or_model_side_effects(tmp_path):
    from test_knowledge_transactions import note_request, write_existing
    root = workspace(tmp_path / "workspace", "wb-test")
    request = note_request("Target")
    path = write_existing(root / ".work-bundle/knowledge", request)
    core_before = sys.modules["core"]
    record = planning.write_record(root, "agenda", agenda(links=[{"type": "source_note", "id": "note-target", "relation": "source"}]), identity="agenda-note")
    assert sys.modules["core"] is core_before
    assert planning.get_record(root, "agenda", "agenda-note")["references"][0]["resolved"]["path"] == str(path)
    assert "fastembed" not in sys.modules
    assert Path(record["path"]).is_file()
    # The reciprocal knowledge consumer loads its own core.py in a fresh process.
    code = ("import json,sys;from pathlib import Path;"
            "sys.path.insert(0,sys.argv[1]);import references;"
            "print(json.dumps(references.resolve_reference(Path(sys.argv[2]),"
            "{'type':'agenda','id':'agenda-note','relation':'confirms'})))")
    consumer = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts/keep-summarizing"),
                               str(root / ".work-bundle/knowledge")], text=True, capture_output=True)
    assert consumer.returncode == 0, consumer.stderr
    assert json.loads(consumer.stdout)["status"] == "resolved"


def test_planning_scaffold_is_inert_and_actual_writer_compatible(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    shell = cli(root, "scaffold", "--family", "agenda-v1", "--id", "agenda-from-shell")
    assert not (root / ".work-bundle/orchestration").exists()
    assert set(shell["semantic_input"]).isdisjoint(shell["script_owned_fields"])
    authored = {key: agenda()[key] for key in shell["semantic_input"]}
    result = cli(root, shell["writer_command"], "--id", shell["invocation_inputs"]["id"], "--content-file", input_file(tmp_path, authored))
    assert result["identity"] == "agenda-from-shell"


def test_safe_migrated_oq_identity_is_preserved_and_updatable(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    identity = "oq-Legacy_ID.1"
    with pytest.raises(SystemExit, match="migration"):
        planning.write_record(root, "agenda", agenda(), identity=identity)
    # Transfer owns this initial preserved structural payload, not ordinary capture.
    data = {**agenda(), "artifact_type": "agenda", "schema_version": 1,
            "id": identity, "workspace_id": "wb-test", "date_created": "2026-09-01", "last_updated": "2026-09-02"}
    created = store.write_artifact(planning.CATALOG, "agenda", {"workspace_root": root}, data, state="active")
    updated = planning.write_record(root, "agenda", agenda(title="Current direction"), identity=identity,
                                    expected_digest=created["digest"])
    observed = planning.get_record(root, "agenda", identity)
    assert observed["data"]["date_created"] == "2026-09-01"
    assert observed["data"]["id"] == identity
    assert observed["digest"] == updated["digest"]


def test_list_resolves_references_only_for_selected_page(tmp_path, monkeypatch):
    root = workspace(tmp_path / "workspace", "wb-test")
    for suffix in ("c", "a", "b"):
        planning.write_record(root, "agenda", agenda(), identity="agenda-" + suffix)
    resolved = []
    def selected_references(workspace_root, data):
        assert data["id"] == "agenda-b", "Off-page record must not resolve references"
        resolved.append(data["id"])
        return []
    monkeypatch.setattr(planning, "reference_observations", selected_references)
    page = planning.list_records(root, "agenda", kind="idea", offset=1, limit=1)
    assert page["total"] == 3 and page["offset"] == 1 and page["limit"] == 1
    assert [item["identity"] for item in page["records"]] == ["agenda-b"]
    assert page["records"][0]["data"]["description"] == agenda()["description"]
    assert page["diagnostics"] == [] and resolved == ["agenda-b"]


def test_public_policy_is_inert_and_disabled_groups_do_not_block_other_work(tmp_path):
    root = workspace(tmp_path / "workspace", "wb-test")
    policy = cli(root, "sprint-policy")
    assert policy["enabled"] and policy["valid"]
    assert not (root / ".work-bundle/runtime/sprint").exists()
    closed = cli(root, "write-sprint", "--id", "sprint-retained", "--content-file",
                 input_file(tmp_path, {"title": "Retained group", "goal": "Observe", "status": "closed", "members": []}))
    metadata = root / ".work-bundle/project.yaml"
    data = yaml.safe_load(metadata.read_text())
    data["sprint"] = {"schema_version": 1, "enabled": False}
    metadata.write_text(yaml.safe_dump(data))
    before = metadata.read_bytes()
    assert cli(root, "sprint-policy")["enabled"] is False
    refused = cli(root, "write-sprint", "--id", "sprint-blocked", "--content-file",
        input_file(tmp_path, {"title": "Blocked group", "goal": "Observe", "status": "planned", "members": []}), ok=False)
    assert "WB_SPRINT_UNAVAILABLE" in refused.stderr and "Traceback" not in refused.stderr
    assert not (root / ".work-bundle/orchestration/sprint/active/sprint-blocked.sprint.yaml").exists()
    assert cli(root, "get-sprint", "--id", "sprint-retained")["data"]["status"] == "closed"
    cli(root, "archive-sprint", "--id", "sprint-retained", "--expected-digest", closed["digest"])
    agenda_result = cli(root, "write-agenda", "--id", "agenda-independent", "--content-file", input_file(tmp_path, agenda()))
    assert agenda_result["write_effect"] == "applied"
    assert metadata.read_bytes() == before and not (root / ".work-bundle/runtime/sprint").exists()


def test_explicit_config_selects_registry_and_global_policy_without_environment_changes(tmp_path):
    a = workspace(tmp_path / "a", "wb-config-a")
    b = workspace(tmp_path / "b", "wb-config-b")
    ca, cb = (root / ".fixture-home/.work-bundle" for root in (a, b))
    assert configured_cli(a, ca, "list-agendas")["records"] == []
    made = configured_cli(b, cb, "write-agenda", "--id", "agenda-configured", "--content-file",
                          input_file(tmp_path, agenda()))
    wrong_registry = configured_cli(b, ca, "list-agendas", ok=False)
    assert "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING" in wrong_registry.stderr
    assert configured_cli(b, cb, "get-agenda", "--id", "agenda-configured", prefix=True)["digest"] == made["digest"]
    assert configured_cli(b, cb, "list-agendas")["total"] == 1
    assert configured_cli(a, ca, "list-agendas")["total"] == 0
    # Member resolution uses the same explicit registry rather than the default.
    args = argparse.Namespace(workspace_root=str(b), project_root=str(b / "source"), config_root=str(cb))
    assert planning._core.resolve_member_project_root(args) == b / "source"
    bootstrap = cb / "bootstrap.yaml"
    settings = yaml.safe_load(bootstrap.read_text())
    settings["sprint"] = {"schema_version": 1, "enabled": False}
    bootstrap.write_text(yaml.safe_dump(settings))
    before = bootstrap.read_bytes()
    policy = configured_cli(b, cb, "sprint-policy")
    assert policy["enabled"] is False and policy["global"]["path"] == str(bootstrap)
    assert configured_cli(a, ca, "sprint-policy")["enabled"] is True
    refused = configured_cli(b, cb, "write-sprint", "--id", "sprint-disabled", "--content-file",
                             input_file(tmp_path, {"title": "Disabled", "goal": "No write", "status": "planned", "members": []}), ok=False)
    assert "WB_SPRINT_UNAVAILABLE" in refused.stderr
    configured_cli(b, cb, "write-agenda", "--id", "agenda-ordinary", "--content-file", input_file(tmp_path, agenda()))
    assert configured_cli(b, cb, "get-agenda", "--id", "agenda-configured")["data"]["workspace_id"] == "wb-config-b"
    assert configured_cli(b, cb, "list-agendas")["total"] == 2
    assert bootstrap.read_bytes() == before and not (b / ".work-bundle/runtime/sprint").exists()

