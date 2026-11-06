"""Workspace catalog effects are observable independently of derived lookups."""
import copy
import json
import subprocess

import pytest
import yaml

from test_control_plane_v4 import config_root, run_wb
from test_control_plane_v4 import git, init_one_member_v4
from perspectives import (load_catalog, resolve_workspace_catalog, mutate_workspace_catalog,
                          query_catalog, resolve_catalog_selection, selection_payload)
from infrastructure import InfrastructureError
from control_plane import ControlPlaneError


CHOICE = ["--perspective-source", "bundled", "--perspective-id", "software-development"]


def initialize(tmp_path, *, choice=CHOICE, count=1):
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    args = ["init-workspace", str(workspace), "--slug", "catalog-test"]
    for number in range(count):
        args += ["--repository", f"source-{number}=https://example.com/source-{number}.git"]
    return config, workspace, run_wb(config, *args, *choice, "--apply")


@pytest.mark.parametrize("count", [1, 2])
def test_initialization_copies_full_catalog_and_portable_binding(tmp_path, count):
    config, workspace, result = initialize(tmp_path, count=count)
    assert result.returncode == 0, result.stdout + result.stderr
    metadata = yaml.safe_load((workspace / ".work-bundle/project.yaml").read_text())
    binding = metadata["perspective_catalog"]
    assert binding["path"] == ".work-bundle/perspective/catalog.yaml"
    assert binding["imported_from"] == {"source": "bundled", "id": "software-development", "version": "1"}
    data = yaml.safe_load((workspace / binding["path"]).read_text())
    assert data["id"] == binding["id"]
    assert len([node for node in data["nodes"] if node["kind"] == "leaf"]) == 89
    assert not any((workspace / f"source-{number}").exists() for number in range(count))


def test_omitted_choice_initializes_without_binding_or_catalog_copy(tmp_path):
    config, workspace, result = initialize(tmp_path, choice=[])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "perspective_catalog" not in yaml.safe_load((workspace / ".work-bundle/project.yaml").read_text())
    assert not catalog_path(workspace).exists()
    assert resolve_workspace_catalog(workspace).id == "software-development"
    assert not (config / "perspective/registry").exists()


@pytest.mark.parametrize("choice", [["--perspective-source", "bundled", "--perspective-id", "missing"], ["--perspective-source", "bundled"]])
def test_invalid_explicit_choice_has_no_initialization_effect(tmp_path, choice):
    config, workspace, result = initialize(tmp_path, choice=choice)
    assert result.returncode == 1
    assert json.loads(result.stdout)["changed_files"] == []
    assert not workspace.exists()
    assert (config / "registry/projects.yaml").read_text() == "bindings: []\n"


def catalog_path(workspace):
    return workspace / ".work-bundle/perspective/catalog.yaml"


def record(workspace, perspective, *, family="notes", status="superseded", name="record"):
    path = workspace / ".work-bundle/knowledge" / family / perspective / (name + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + yaml.safe_dump({"id": name, "perspective": perspective, "status": status}) + "---\nBody stays unchanged.\n")
    return path


def unbind(workspace):
    path = workspace / ".work-bundle/project.yaml"
    metadata = yaml.safe_load(path.read_text())
    del metadata["perspective_catalog"]
    path.write_text(yaml.safe_dump(metadata))
    catalog_path(workspace).unlink()
    return path


def test_local_edit_preserves_provenance_and_updates_traversal_without_touching_import(tmp_path):
    config, workspace, result = initialize(tmp_path)
    assert result.returncode == 0
    before = resolve_workspace_catalog(workspace)
    official = before.to_data()
    metadata = (workspace / ".work-bundle/project.yaml").read_bytes()
    leaf = next(iter(before.leaves))
    note = record(workspace, leaf)
    note_bytes = note.read_bytes()
    data = copy.deepcopy(official)
    data["version"] = "local-2"
    next(node for node in data["nodes"] if node["path"] == leaf)["description"] = "Local description"
    applied = mutate_workspace_catalog(workspace, "update", data=data)
    assert applied["write_effect"] == "applied"
    after = resolve_workspace_catalog(workspace)
    assert query_catalog(after, leaf)["nodes"][0]["description"] == "Local description"
    assert before.nodes[leaf]["description"] != "Local description"
    assert (workspace / ".work-bundle/project.yaml").read_bytes() == metadata
    assert note.read_bytes() == note_bytes
    assert resolve_catalog_selection("bundled", "software-development").catalog.to_data() == official
    data["id"] = "another-identity"
    saved = catalog_path(workspace).read_bytes()
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "update", data=data)
    assert refusal.value.code == "WB_PERSPECTIVE_IDENTITY_CHANGE"
    assert catalog_path(workspace).read_bytes() == saved


def test_description_only_edit_does_not_qualify_unrelated_record_front_matter(tmp_path):
    _, workspace, _ = initialize(tmp_path)
    note = record(workspace, "operation/runtime-observation")
    note.write_text("Unrelated malformed legacy note stays unchanged.\n")
    data = resolve_workspace_catalog(workspace).to_data()
    data["description"] = "A local description"
    assert mutate_workspace_catalog(workspace, "update", data=data)["write_effect"] == "applied"
    assert note.read_text() == "Unrelated malformed legacy note stays unchanged.\n"


@pytest.mark.parametrize("family,status", [("notes", "superseded"), ("notes", "deprecated"), ("open-questions", "resolved"), ("open-questions", "cancelled")])
def test_removing_referenced_leaf_refuses_with_exact_canonical_paths(tmp_path, family, status):
    _, workspace, _ = initialize(tmp_path)
    previous = resolve_workspace_catalog(workspace)
    leaf = next(path for path in previous.leaves if len(previous.children[path.rpartition("/")[0]]) > 1)
    note = record(workspace, leaf, family=family, status=status)
    data = previous.to_data()
    data["nodes"] = [node for node in data["nodes"] if node["path"] != leaf]
    before = catalog_path(workspace).read_bytes()
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "update", data=data)
    assert refusal.value.code == "WB_PERSPECTIVE_REFERENCED_LEAF"
    assert refusal.value.details["references"] == [{"path": note.relative_to(workspace).as_posix(), "perspective": leaf}]
    assert catalog_path(workspace).read_bytes() == before


def test_unbound_reads_and_default_adoption_preserve_historical_records(tmp_path):
    _, workspace, _ = initialize(tmp_path)
    metadata = unbind(workspace)
    note = record(workspace, "system/architecture")
    snapshot = metadata.read_bytes(), note.read_bytes()
    assert resolve_workspace_catalog(workspace).id == "software-development"
    assert not catalog_path(workspace).exists()
    assert snapshot == (metadata.read_bytes(), note.read_bytes())
    mutate_workspace_catalog(workspace, "adopt")
    assert note.read_bytes() == snapshot[1]
    assert yaml.safe_load(metadata.read_text())["perspective_catalog"]["id"] == "software-development"
    assert "system/architecture" not in resolve_workspace_catalog(workspace).leaves


def test_export_reimport_is_independent_and_conflicting_overwrite_requires_named_intent(tmp_path):
    config, workspace, _ = initialize(tmp_path)
    unrelated = config / "perspective/override/unrelated/catalog.yaml"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("retained\n")
    mutate_workspace_catalog(workspace, "export", config_root=config)
    override = config / "perspective/override/software-development/catalog.yaml"
    original = override.read_bytes()
    data = resolve_workspace_catalog(workspace).to_data()
    data["description"] = "Local version"
    mutate_workspace_catalog(workspace, "update", data=data)
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "export", config_root=config)
    assert refusal.value.code == "WB_PERSPECTIVE_OVERRIDE_CONFLICT"
    assert override.read_bytes() == original
    mutate_workspace_catalog(workspace, "export", config_root=config, replace_override="software-development")
    metadata = unbind(workspace)
    mutate_workspace_catalog(workspace, "adopt", source="override", id="software-development", config_root=config)
    local = catalog_path(workspace).read_bytes()
    override.write_bytes(original)
    assert catalog_path(workspace).read_bytes() == local
    assert resolve_workspace_catalog(workspace).description == "Local version"
    assert yaml.safe_load(metadata.read_text())["perspective_catalog"]["imported_from"]["source"] == "override"
    assert unrelated.read_text() == "retained\n"


def test_joint_replacement_rolls_back_catalog_and_metadata(tmp_path, monkeypatch):
    config, workspace, _ = initialize(tmp_path)
    data = {"schema_version": 1, "id": "research", "name": "Research", "description": "Observations", "version": "1",
            "nodes": [{"path": "investigation", "kind": "branch", "label": "Research", "description": "Research"},
                      {"path": "investigation/observation", "kind": "leaf", "label": "Observation", "description": "Observation"}]}
    override = config / "perspective/override/research/catalog.yaml"
    override.parent.mkdir(parents=True)
    override.write_text(yaml.safe_dump(data))
    metadata = workspace / ".work-bundle/project.yaml"
    before = metadata.read_bytes(), catalog_path(workspace).read_bytes()
    import control_plane
    atomic = control_plane._atomic_write
    def fail_metadata(path, text):
        if path == metadata:
            raise OSError("synthetic publication failure")
        return atomic(path, text)
    monkeypatch.setattr(control_plane, "_atomic_write", fail_metadata)
    with pytest.raises(ControlPlaneError, match="TRANSACTION_FAILED"):
        mutate_workspace_catalog(workspace, "replace", source="override", id="research", config_root=config)
    assert before == (metadata.read_bytes(), catalog_path(workspace).read_bytes())
    monkeypatch.setattr(control_plane, "_atomic_write", atomic)
    note = record(workspace, next(iter(resolve_workspace_catalog(workspace).leaves)))
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "replace", source="override", id="research", config_root=config)
    assert refusal.value.code == "WB_PERSPECTIVE_REFERENCED_LEAF"
    assert before == (metadata.read_bytes(), catalog_path(workspace).read_bytes())
    note.unlink()
    mutate_workspace_catalog(workspace, "replace", source="override", id="research", config_root=config)
    assert resolve_workspace_catalog(workspace).id == "research"


@pytest.mark.parametrize("corruption", ["missing", "identity", "invalid", "link"])
def test_bound_catalog_never_falls_back(tmp_path, corruption):
    config, workspace, _ = initialize(tmp_path)
    target = catalog_path(workspace)
    original = target.read_bytes()
    if corruption == "missing":
        target.unlink()
    elif corruption == "link":
        other = tmp_path / "other.yaml"
        other.write_bytes(original)
        target.unlink()
        target.symlink_to(other)
    elif corruption == "identity":
        target.write_bytes(original.replace(b"id: software-development", b"id: other"))
    else:
        target.write_text("nodes: invalid\n")
    with pytest.raises(InfrastructureError):
        resolve_workspace_catalog(workspace)
    result = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert result.returncode == 1
    failure = json.loads(result.stdout)["failure_code"]
    assert failure.startswith("WB_PERSPECTIVE_") or failure == "WB_INFRASTRUCTURE_SCHEMA_INVALID"


def test_import_observation_rejects_changed_selected_bytes(tmp_path):
    config, workspace, _ = initialize(tmp_path)
    mutate_workspace_catalog(workspace, "export", config_root=config)
    selection = resolve_catalog_selection("override", "software-development", config)
    selection.catalog.path.write_text("changed\n")
    with pytest.raises(InfrastructureError) as refusal:
        selection_payload(selection)
    assert refusal.value.code == "WB_PERSPECTIVE_SOURCE_CHANGED"


def test_named_registry_initialization_copies_a_full_offline_authority(tmp_path):
    config = config_root(tmp_path)
    data = {"schema_version": 1, "id": "research", "name": "Research", "description": "Observations", "version": "r1",
            "nodes": [{"path": "operation", "kind": "branch", "label": "Operation", "description": "Operation"},
                      {"path": "operation/observation", "kind": "leaf", "label": "Observation", "description": "Observation"}]}
    imported = config / "perspective/registry/research/catalog.yaml"
    imported.parent.mkdir(parents=True)
    imported.write_text(yaml.safe_dump(data))
    default = imported.parent.parent / "software-development/catalog.yaml"
    default.parent.mkdir()
    default.write_text(selection_payload(resolve_catalog_selection("bundled", "software-development")))
    index = {"schema_version": 1, "default_catalog": "software-development", "catalogs": [
        {"id": "software-development", "name": "Default", "description": "Default", "version": "1", "path": "software-development/catalog.yaml"},
        {"id": "research", "name": "Research", "description": "Observations", "version": "r1", "path": "research/catalog.yaml"}]}
    (imported.parent.parent / "index.yaml").write_text(yaml.safe_dump(index))
    workspace = tmp_path / "workspace"
    result = run_wb(config, "init-workspace", str(workspace), "--slug", "research", "--repository", "source=https://example.com/source.git",
                    "--perspective-source", "registry", "--perspective-id", "research", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert catalog_path(workspace).read_bytes() == imported.read_bytes()
    imported.unlink()
    assert resolve_workspace_catalog(workspace).to_data() == data


@pytest.mark.parametrize("defect", ["path", "branch", "extra-field", "identity"])
def test_invalid_full_local_update_preserves_every_authoritative_byte(tmp_path, defect):
    config, workspace, _ = initialize(tmp_path)
    data = resolve_workspace_catalog(workspace).to_data()
    if defect == "path":
        data["nodes"][0]["path"] = "../escape"
    elif defect == "branch":
        data["nodes"][0]["kind"] = "leaf"
    elif defect == "extra-field":
        data["hook"] = "execute"
    else:
        data["id"] = "different"
    before = (workspace / ".work-bundle/project.yaml").read_bytes(), catalog_path(workspace).read_bytes()
    with pytest.raises(InfrastructureError):
        mutate_workspace_catalog(workspace, "update", data=data)
    assert before == ((workspace / ".work-bundle/project.yaml").read_bytes(), catalog_path(workspace).read_bytes())


def test_command_routes_apply_local_edit_and_explicit_export(tmp_path):
    config, workspace, _ = initialize(tmp_path)
    data = resolve_workspace_catalog(workspace).to_data()
    data["version"] = "locally-authored"
    proposed = tmp_path / "proposal.yaml"
    proposed.write_text(yaml.safe_dump(data))
    updated = run_wb(config, "perspective-update", "--workspace-root", str(workspace), "--input", str(proposed))
    assert updated.returncode == 0, updated.stdout + updated.stderr
    assert json.loads(updated.stdout)["write_effect"] == "applied"
    exported = run_wb(config, "perspective-export", "--workspace-root", str(workspace))
    assert exported.returncode == 0, exported.stdout + exported.stderr
    assert load_catalog(config / "perspective/override/software-development/catalog.yaml").version == "locally-authored"


def test_named_export_can_replace_invalid_override_only_with_exact_intent(tmp_path):
    config, workspace, _ = initialize(tmp_path)
    target = config / "perspective/override/software-development/catalog.yaml"
    target.parent.mkdir(parents=True)
    target.write_text("invalid\n")
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "export", config_root=config)
    assert refusal.value.code == "WB_PERSPECTIVE_OVERRIDE_CONFLICT"
    assert target.read_text() == "invalid\n"
    mutate_workspace_catalog(workspace, "export", config_root=config, replace_override="software-development")
    assert load_catalog(target).id == "software-development"


def test_initialization_publication_failure_restores_metadata_catalog_and_device_binding(tmp_path, monkeypatch):
    import control_plane
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(control_plane.Path(__file__).resolve().parents[1]))
    before = (config / "registry/projects.yaml").read_bytes()
    atomic = control_plane._atomic_write
    failed_publications = []
    def fail_catalog(path, text):
        if path == catalog_path(workspace):
            failed_publications.append(path)
            raise OSError("synthetic catalog write failure")
        return atomic(path, text)
    monkeypatch.setattr(control_plane, "_atomic_write", fail_catalog)
    with pytest.raises(ControlPlaneError, match="TRANSACTION_FAILED"):
        control_plane.cmd_init_workspace([str(workspace), "--slug", "rollback", "--repository", "source=https://example.com/source.git", *CHOICE, "--apply"])
    assert failed_publications == [catalog_path(workspace)]
    assert not (workspace / ".work-bundle/project.yaml").exists()
    assert not catalog_path(workspace).exists()
    assert (config / "registry/projects.yaml").read_bytes() == before
    assert not (workspace / "source").exists()


def test_reference_discovery_refuses_nested_links_before_leaf_removal(tmp_path):
    _, workspace, _ = initialize(tmp_path)
    linked = workspace / ".work-bundle/knowledge/notes/linked"
    external = tmp_path / "external-records"
    external.mkdir()
    linked.symlink_to(external, target_is_directory=True)
    data = resolve_workspace_catalog(workspace).to_data()
    leaf = next(path for path in resolve_workspace_catalog(workspace).leaves
                if len(resolve_workspace_catalog(workspace).children[path.rpartition("/")[0]]) > 1)
    data["nodes"] = [node for node in data["nodes"] if node["path"] != leaf]
    before = catalog_path(workspace).read_bytes()
    with pytest.raises(InfrastructureError) as refusal:
        mutate_workspace_catalog(workspace, "update", data=data)
    assert refusal.value.code == "WB_PERSPECTIVE_PATH_UNSAFE"
    assert catalog_path(workspace).read_bytes() == before


def test_offline_control_plane_recovery_and_native_execution_keep_one_catalog_authority(tmp_path):
    config, workspace, _, workspace_id = init_one_member_v4(tmp_path / "original")
    control = workspace / ".work-bundle"
    metadata = control / "project.yaml"
    metadata.write_text(metadata.read_text() + "execution_workspace_profiles:\n  default:\n    hydrate: []\n")
    git(control, "init", "-q", "-b", "main")
    git(control, "config", "user.email", "test@example.com")
    git(control, "config", "user.name", "Test")
    git(control, "add", ".")
    git(control, "commit", "-qm", "portable control plane")
    assert "perspective/catalog.yaml" in git(control, "ls-files").splitlines()
    recovered = tmp_path / "recovered"
    recovered.mkdir()
    subprocess.run(["git", "clone", "-q", str(control), str(recovered / ".work-bundle")], check=True)
    offline_config = config_root(tmp_path / "offline-device")
    assert not (offline_config / "perspective/registry").exists()
    expected = resolve_workspace_catalog(workspace).to_data()
    assert resolve_workspace_catalog(recovered).to_data() == expected
    attached = run_wb(offline_config, "attach-workspace", str(recovered), "--materialize", "missing", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    prepared = run_wb(offline_config, "execution-workspace-prepare", "--workspace-root", str(recovered),
                     "--source-repository", str(recovered / "source-main"), "--workspace-id", workspace_id,
                     "--execution-id", "catalog-observation", "--repository-id", "source-main",
                     "--branch", "work/catalog-observation", "--created-for", "catalog-test",
                     "--runtime-root", str(tmp_path / "runtime"))
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    execution = tmp_path / "runtime" / workspace_id / "catalog-observation/source-main"
    assert (execution / "README.md").is_file()
    assert not (execution / ".work-bundle/perspective/catalog.yaml").exists()
    assert resolve_workspace_catalog(recovered).to_data() == expected
