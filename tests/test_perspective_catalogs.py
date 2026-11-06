from __future__ import annotations

import importlib.util
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]


def load_perspectives():
    path = ROOT / "scripts/work-bundle/perspectives.py"
    assert path.is_file(), "shared perspective catalog owner is missing"
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("wb_perspectives_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def laboratory():
    return {
        "schema_version": 1, "id": "laboratory-research", "name": "Laboratory Research",
        "description": "Research questions and measured experimental knowledge.", "version": "1",
        "nodes": [
            {"path": "investigation", "kind": "branch", "label": "Investigation", "description": "Research context."},
            {"path": "investigation/research-question", "kind": "leaf", "label": "Research question", "description": "Question and observed constraints."},
            {"path": "operation", "kind": "branch", "label": "Operation", "description": "Recorded observations."},
            {"path": "operation/experimental-observation", "kind": "leaf", "label": "Experimental observation", "description": "Measured results and conditions."},
        ],
    }


def test_native_query_reports_effective_source_without_confusing_import_provenance(tmp_path, capsys):
    p = load_perspectives()
    assert p.cmd_perspective_read("perspective-query", ["--source", "bundled", "--id", "software-development"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "bundled"
    assert "imported_from" not in result
    assert Path(result["catalog_path"]).parts[-2:] == ("perspective", "software-development.yaml")
    root = workspace(tmp_path, binding=binding())
    write_yaml(root / p.SELECTION_PATH, laboratory())
    assert p.cmd_perspective_read("perspective-query", ["--workspace-root", str(root)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "workspace"
    assert result["imported_from"] == binding()["imported_from"]
    assert result["catalog_path"] == str(root / p.SELECTION_PATH)
    assert result["id"] == "laboratory-research"


def test_non_software_catalog_preserves_exact_tree():
    p = load_perspectives()
    data = laboratory()
    assert p.validate_catalog(data) == data
    catalog = p.PerspectiveCatalog.from_data(data)
    assert catalog.leaves == {"investigation/research-question", "operation/experimental-observation"}
    assert p.query_catalog(catalog, "investigation", mode="children")["nodes"] == [data["nodes"][1]]
    assert p.query_catalog(catalog, "operation/experimental-observation")["nodes"] == [data["nodes"][3]]
    assert catalog.children[""] == ("investigation", "operation")
    assert catalog.children["operation/experimental-observation"] == ()
    assert catalog.to_data() == data
    assert p.query_catalog(catalog, "operation", mode="subtree")["nodes"] == data["nodes"][2:]
    with pytest.raises(TypeError):
        catalog.nodes["operation"]["kind"] = "leaf"


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(hooks="execute"),
    lambda d: d.update(schema_version=2),
    lambda d: d["nodes"][0].update(policy="authority"),
    lambda d: d["nodes"].append(deepcopy(d["nodes"][0])),
    lambda d: d["nodes"].pop(0),
    lambda d: d["nodes"][0].update(kind="leaf"),
    lambda d: d["nodes"][1].update(path="investigation/nested/missing"),
    lambda d: d["nodes"][1].update(kind="branch"),
    lambda d: d["nodes"][1].update(path="unknown/root"),
    lambda d: d["nodes"][1].update(path="/operation/escaped"),
    lambda d: d["nodes"][1].update(path="operation/../escaped"),
    lambda d: d["nodes"][1].update(path="operation//escaped"),
    lambda d: d["nodes"][1].update(path="operation\\escaped"),
    lambda d: d["nodes"][1].update(path="operation/$(escaped)"),
    lambda d: d["nodes"][1].update(path="C:/escaped"),
    lambda d: d.update(version=""),
])
def test_invalid_catalog_rejected_without_modifying_input(mutate):
    p = load_perspectives()
    data = laboratory()
    mutate(data)
    before = deepcopy(data)
    with pytest.raises(p.InfrastructureError):
        p.validate_catalog(data)
    assert data == before


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["newline", "crlf"])
@pytest.mark.parametrize("field", ["catalog-id", "root-path", "leaf-path", "registry-id", "registry-path", "selection-id", "provenance-id"])
def test_schema_identifiers_and_paths_require_exact_end(field, ending):
    p = load_perspectives()
    if field in {"catalog-id", "root-path", "leaf-path"}:
        family = "perspective-catalog"
        data = laboratory()
        target, key = (data, "id") if field == "catalog-id" else (data["nodes"][2 if field == "root-path" else 3], "path")
    elif field.startswith("registry"):
        family = "perspective-registry"
        data = {"schema_version": 1, "default_catalog": "software-development", "catalogs": [
            {"id": "software-development", "name": "Software Development", "description": "Software project knowledge.",
             "version": "1", "path": "software-development/catalog.yaml"},
        ]}
        target, key = data["catalogs"][0], "id" if field == "registry-id" else "path"
    else:
        family = "perspective-selection"
        data = binding()
        target, key = (data, "id") if field == "selection-id" else (data["imported_from"], "id")
    # Valid identifiers remain accepted; only the line ending changes.
    assert p.validate_infrastructure_document(data, family=family) == data
    target[key] += ending
    with pytest.raises(p.InfrastructureError) as failure:
        p.validate_infrastructure_document(data, family=family)
    assert failure.value.details["keyword"] == "pattern"


def write_yaml(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def workspace(tmp_path, *, binding=None):
    from test_infrastructure_metadata import portable_metadata
    root = tmp_path / "workspace"
    data = portable_metadata()
    if binding is not None:
        data["perspective_catalog"] = binding
    write_yaml(root / ".work-bundle/project.yaml", data)
    return root


def test_bundled_default_matches_original_v3_paths_and_descriptions():
    p = load_perspectives()
    catalog = p.resolve_catalog_selection("bundled", "software-development").catalog
    assert len(catalog.nodes) == 104
    assert len(catalog.leaves) == 89
    # Golden characterization of all original lifecycle-aware leaf paths/descriptions.
    # Historical taxonomy is intentionally absent from the authoring default.
    pairs = sorted([path, catalog.nodes[path]["description"]] for path in catalog.leaves)
    digest = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()
    assert digest == "ff282c3c9a3401f34b61f7147d50ef87c8f5a83d45396a63478efe46951d959c"
    assert "architecture/source-of-truth" not in catalog.leaves


def test_unbound_offline_default_is_read_only(tmp_path):
    p = load_perspectives()
    root = workspace(tmp_path)
    before = (root / ".work-bundle/project.yaml").read_bytes()
    catalog = p.resolve_workspace_catalog(root)
    assert catalog.id == "software-development"
    assert (root / ".work-bundle/project.yaml").read_bytes() == before
    assert not (root / p.SELECTION_PATH).exists()


def binding():
    return {"schema_version": 1, "id": "laboratory-research", "path": ".work-bundle/perspective/catalog.yaml",
            "imported_from": {"source": "override", "id": "laboratory-research", "version": "original"}}


def test_bound_local_catalog_is_authority_and_provenance_is_not_freshness(tmp_path):
    p = load_perspectives()
    root = workspace(tmp_path, binding=binding())
    data = laboratory()
    data["version"] = "locally-changed"
    write_yaml(root / p.SELECTION_PATH, data)
    catalog = p.resolve_workspace_catalog(root)
    assert catalog.id == data["id"] and catalog.version == "locally-changed"
    assert "operation/experimental-observation" in catalog.leaves
    assert "operation/runtime-observation" not in catalog.leaves


@pytest.mark.parametrize("bad", ["missing", "invalid", "identity", "link", "parent-link"])
def test_bound_failure_never_substitutes_default(tmp_path, bad):
    p = load_perspectives()
    root = workspace(tmp_path, binding=binding())
    target = root / p.SELECTION_PATH
    if bad == "invalid":
        write_yaml(target, {"invalid": True})
    elif bad == "identity":
        data = laboratory()
        data["id"] = "different"
        write_yaml(target, data)
    elif bad == "link":
        write_yaml(tmp_path / "external.yaml", laboratory())
        target.parent.mkdir()
        target.symlink_to(tmp_path / "external.yaml")
    elif bad == "parent-link":
        write_yaml(tmp_path / "external/catalog.yaml", laboratory())
        target.parent.symlink_to(tmp_path / "external", target_is_directory=True)
    before = (root / ".work-bundle/project.yaml").read_bytes()
    with pytest.raises(p.InfrastructureError):
        p.resolve_workspace_catalog(root)
    assert (root / ".work-bundle/project.yaml").read_bytes() == before


@pytest.mark.parametrize("change", [
    {"path": "../catalog.yaml"}, {"path": "/absolute/catalog.yaml"}, {"version": "duplicate"},
    {"imported_from": {"source": "remote", "id": "laboratory-research", "version": "1"}},
    {"imported_from": {"source": "registry", "id": "other", "version": "1"}},
])
def test_closed_selection_extension_validated_by_metadata_owner(tmp_path, change):
    p = load_perspectives()
    selected = binding()
    selected.update(change)
    with pytest.raises(p.InfrastructureError):
        p.validate_selection(selected)
    root = workspace(tmp_path, binding=selected)
    with pytest.raises(p.InfrastructureError):
        p.load_workspace_metadata(root)


def registry(tmp_path, *, catalog=None):
    root = tmp_path / "config"
    data = catalog or laboratory()
    entries = [{key: data[key] for key in ("id", "name", "description", "version")}]
    entries[0]["path"] = data["id"] + "/catalog.yaml"
    default = load_perspectives().resolve_catalog_selection("bundled", "software-development").catalog.to_data()
    if data["id"] != default["id"]:
        entries.append({**{key: default[key] for key in ("id", "name", "description", "version")}, "path": "software-development/catalog.yaml"})
        write_yaml(root / "perspective/registry/software-development/catalog.yaml", default)
    write_yaml(root / "perspective/registry/index.yaml", {"schema_version": 1, "default_catalog": "software-development", "catalogs": entries})
    write_yaml(root / "perspective/registry" / entries[0]["path"], data)
    return root


def test_exact_source_selection_preserves_same_id_origins(tmp_path):
    p = load_perspectives()
    config = registry(tmp_path)
    override = laboratory()
    override["version"] = "override-release"
    write_yaml(config / "perspective/override/laboratory-research/catalog.yaml", override)
    selected = p.resolve_catalog_selection("registry", "laboratory-research", config)
    assert selected.catalog.version == "1"
    assert selected.binding()["imported_from"] == {"source": "registry", "id": "laboratory-research", "version": "1"}
    assert selected.digest == selected.catalog.digest
    assert p.resolve_catalog_selection("override", "laboratory-research", config).catalog.version == "override-release"
    result = p.list_catalogs(config_root=config)
    assert {(item["source"], item["id"]) for item in result["catalogs"]} == {
        ("registry", "laboratory-research"), ("registry", "software-development"),
        ("override", "laboratory-research"), ("bundled", "software-development")}
    assert result["diagnostics"] == []


@pytest.mark.parametrize("bad", ["missing", "identity", "version", "escape", "link", "duplicate", "default-missing", "unknown"])
def test_explicit_registry_failure_has_no_source_fallback(tmp_path, bad):
    p = load_perspectives()
    default = p.resolve_catalog_selection("bundled", "software-development").catalog.to_data()
    config = registry(tmp_path, catalog=default)
    index_path = config / "perspective/registry/index.yaml"
    catalog_path = config / "perspective/registry/software-development/catalog.yaml"
    index = yaml.safe_load(index_path.read_text())
    if bad == "missing":
        catalog_path.unlink()
    elif bad == "identity":
        default["id"] = "other"
        write_yaml(catalog_path, default)
    elif bad == "version":
        index["catalogs"][0]["version"] = "other"
    elif bad == "escape":
        index["catalogs"][0]["path"] = "../external.yaml"
    elif bad == "link":
        catalog_path.unlink()
        write_yaml(tmp_path / "external.yaml", default)
        catalog_path.symlink_to(tmp_path / "external.yaml")
    elif bad == "duplicate":
        index["catalogs"].append(deepcopy(index["catalogs"][0]))
    elif bad == "default-missing":
        index["catalogs"][0]["id"] = "other"
    else:
        index["execute"] = "shell"
    write_yaml(index_path, index)
    with pytest.raises(p.InfrastructureError):
        p.resolve_catalog_selection("registry", "software-development", config)
    with pytest.raises(p.InfrastructureError):
        p.list_catalogs(source="registry", config_root=config)


def test_discovery_defaults_do_not_write_and_invalid_locators_fail(tmp_path):
    p = load_perspectives()
    config = tmp_path / "config"
    assert p.resolve_discovery_paths(config_root=config) == {
        "perspective_registry": config / "perspective/registry", "perspective_overrides": config / "perspective/override"}
    assert not config.exists()
    bootstrap = {"bootstrap_version": "v1", "authority": "canonical", "work_bundle_root": str(ROOT),
                 "project_registry": "$work_bundle_config_root/registry/projects.yaml", "skill_registry": "registry.yaml"}
    write_yaml(config / "bootstrap.yaml", bootstrap)
    original = (config / "bootstrap.yaml").read_bytes()
    p.resolve_discovery_paths(config_root=config)
    assert (config / "bootstrap.yaml").read_bytes() == original
    for registry_path, overrides_path in [(str(tmp_path / "outside"), "perspective/override"),
                                           ("perspective/registry", "perspective/registry/nested"),
                                           ("../escape", "perspective/override")]:
        write_yaml(config / "bootstrap.yaml", {**bootstrap, "perspective_registry": registry_path, "perspective_overrides": overrides_path})
        with pytest.raises(p.InfrastructureError):
            p.resolve_discovery_paths(config_root=config)


def test_content_bound_cache_reuses_lookup_and_invalidates_in_place(tmp_path, monkeypatch):
    p = load_perspectives()
    path = tmp_path / "catalog.yaml"
    write_yaml(path, laboratory())
    first = p.load_catalog(path)
    stat = path.stat()
    with monkeypatch.context() as context:
        context.setattr(p, "_parse", lambda *args: pytest.fail("unchanged content was parsed again"))
        second = p.load_catalog(path)
        assert first is second
        assert p.query_catalog(second, "operation", mode="children")["total"] == 1
    data = laboratory()
    data["nodes"][3]["description"] = "New measured results."
    write_yaml(path, data)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    changed = p.load_catalog(path)
    assert changed is not first and changed.digest != first.digest
    assert changed.nodes["operation/experimental-observation"]["description"] == "New measured results."
    write_yaml(path, {"broken": True})
    with pytest.raises(p.InfrastructureError):
        p.load_catalog(path)
    p._catalog_cache.clear()
    write_yaml(path, laboratory())
    assert p.load_catalog(path).to_data() == laboratory()


@pytest.mark.parametrize("payload", ["schema_version: 1\nschema_version: 1\n", "loop: &loop [*loop]\n", "? [unhashable]\n: value\n"])
def test_untrusted_yaml_is_rejected_with_bounded_failure(tmp_path, payload):
    p = load_perspectives()
    path = tmp_path / "catalog.yaml"
    path.write_text(payload)
    with pytest.raises(p.InfrastructureError):
        p.load_catalog(path)


def test_input_limits_and_schema_errors_are_bounded(tmp_path):
    p = load_perspectives()
    path = tmp_path / "catalog.yaml"
    path.write_bytes(b"x" * (p.MAX_DOCUMENT_BYTES + 1))
    with pytest.raises(p.InfrastructureError, match="bounded input size"):
        p.load_catalog(path)
    path.write_text("nested: " + "[" * 17 + "0" + "]" * 17)
    with pytest.raises(p.InfrastructureError, match="nesting"):
        p.load_catalog(path)
    data = laboratory()
    data["description"] = "x" * 100000
    write_yaml(path, data)
    with pytest.raises(p.InfrastructureError) as failure:
        p.load_catalog(path)
    assert len(str(failure.value)) < 700
    assert failure.value.details == {"family": "perspective-catalog", "path": "description", "keyword": "maxLength"}


def test_direct_catalog_reader_refuses_linked_parent(tmp_path):
    p = load_perspectives()
    write_yaml(tmp_path / "real/catalog.yaml", laboratory())
    (tmp_path / "linked").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(p.InfrastructureError):
        p.load_catalog(tmp_path / "linked/catalog.yaml")


@pytest.mark.parametrize("kind", ["JUNCTION", "REPARSE"])
def test_shared_platform_link_classification_rejects_catalog_readers(tmp_path, monkeypatch, kind):
    p = load_perspectives()
    import platform_runtime

    root = workspace(tmp_path, binding=binding())
    target = root / p.SELECTION_PATH
    write_yaml(target, laboratory())
    blocked = {target.parent}
    original = platform_runtime.classify_path

    def simulated_classification(path):
        return getattr(platform_runtime.PathKind, kind) if Path(path) in blocked else original(path)

    monkeypatch.setattr(platform_runtime, "classify_path", simulated_classification)
    # The target remains inside its owner, so containment alone cannot reject it.
    assert target.resolve().is_relative_to(root.resolve())
    for reader in (lambda: p.resolve_workspace_catalog(root), lambda: p.load_catalog(target)):
        with pytest.raises(p.InfrastructureError):
            reader()
    blocked.clear()
    blocked.add(target)
    with pytest.raises(p.InfrastructureError):
        p._read_bytes(target)

    config = tmp_path / "config"
    candidate = config / "perspective/override/laboratory-research"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("simulated link-like object")
    blocked.clear()
    blocked.add(candidate)
    with pytest.raises(p.InfrastructureError):
        p.resolve_catalog_selection("override", "laboratory-research", config)
    with pytest.raises(p.InfrastructureError):
        p.list_catalogs(config_root=config, source="override")


@pytest.mark.parametrize("invalid", ["schema-value", "schema-key", "malformed", "duplicate-key"])
def test_native_errors_and_listing_diagnostics_do_not_echo_payload(tmp_path, invalid):
    p = load_perspectives()
    canary = "SYNTHETIC_CATALOG_PAYLOAD_CANARY"
    default = p.resolve_catalog_selection("bundled", "software-development").catalog.to_data()
    config = registry(tmp_path, catalog=default)
    target = config / "perspective/registry/software-development/catalog.yaml"
    if invalid == "schema-value":
        default["description"] = {canary: "not a string"}
        write_yaml(target, default)
    elif invalid == "schema-key":
        default[canary] = "unknown field"
        write_yaml(target, default)
    elif invalid == "malformed":
        target.write_text("description: [" + canary + "\n")
    else:
        target.write_text("description: first\ndescription: " + canary + "\n")
    with pytest.raises(p.InfrastructureError) as failure:
        p.load_catalog(target)
    assert canary not in str(failure.value)
    assert canary not in json.dumps(failure.value.details)
    if invalid.startswith("schema"):
        assert failure.value.details["keyword"] in {"type", "additionalProperties"}
        assert failure.value.details["path"] == ("description" if invalid == "schema-value" else "")
    else:
        assert failure.value.details["error_class"] in {"ParserError", "ConstructorError"}
        assert failure.value.details["line"] >= 1 and failure.value.details["column"] >= 1

    environment = {**os.environ, "WORK_BUNDLE_INVOCATION_LOG": "0"}
    commands = [
        ["perspective-query", "--source", "registry", "--id", "software-development", "--path", "operation", "--mode", "children"],
        ["perspective-list"], ["perspective-list", "--format", "text"],
    ]
    for command in commands:
        result = subprocess.run([sys.executable, str(ROOT / "scripts/wb.py"), *command, "--config-root", str(config)],
                                cwd=tmp_path, capture_output=True, text=True, env=environment)
        assert result.returncode == (1 if command[0] == "perspective-query" else 0)
        assert canary not in result.stdout + result.stderr
        assert result.stderr == ""
        if command == ["perspective-list"]:
            diagnostics = json.loads(result.stdout)["diagnostics"]
            assert len(diagnostics) == 1 and diagnostics[0]["source"] == "registry"
            assert diagnostics[0]["code"] in {"WB_INFRASTRUCTURE_SCHEMA_INVALID", "WB_PERSPECTIVE_YAML_INVALID"}


def test_read_failure_reports_os_facts_without_exception_payload(tmp_path, monkeypatch):
    p = load_perspectives()
    canary = "SYNTHETIC_READ_ERROR_PAYLOAD_CANARY"
    path = tmp_path / "catalog.yaml"
    write_yaml(path, laboratory())

    def denied_open(*args, **kwargs):
        raise PermissionError(13, canary)

    monkeypatch.setattr(Path, "open", denied_open)
    with pytest.raises(p.InfrastructureError) as failure:
        p.load_catalog(path)
    assert canary not in str(failure.value) + json.dumps(failure.value.details)
    assert failure.value.details == {"path": str(path), "error_class": "PermissionError", "errno": 13}


def test_bounded_query_and_read_only_native_commands(tmp_path):
    p = load_perspectives()
    catalog = p.PerspectiveCatalog.from_data(laboratory())
    first = p.query_catalog(catalog, "", mode="subtree", limit=2)
    assert len(first["nodes"]) == 2 and first["total"] == 4 and first["next_offset"] == 2
    assert p.query_catalog(catalog, "", mode="subtree", limit=2, offset=2)["next_offset"] is None
    for kwargs in ({"limit": 0}, {"limit": 257}, {"offset": -1}, {"mode": "rank"}):
        with pytest.raises(p.InfrastructureError):
            p.query_catalog(catalog, "operation", **kwargs)
    config = tmp_path / "config"
    environment = {**os.environ, "WORK_BUNDLE_INVOCATION_LOG": "0"}
    result = subprocess.run([sys.executable, str(ROOT / "scripts/wb.py"), "perspective-query", "--source", "bundled", "--id", "software-development",
                             "--path", "operation/troubleshooting", "--mode", "node", "--config-root", str(config)],
                            cwd=tmp_path, capture_output=True, text=True, env=environment)
    assert result.returncode == 0, result.stderr
    assert [node["path"] for node in json.loads(result.stdout)["nodes"]] == ["operation/troubleshooting"]
    listing = subprocess.run([sys.executable, str(ROOT / "scripts/wb.py"), "perspective-list", "--config-root", str(config), "--format", "text"],
                             cwd=tmp_path, capture_output=True, text=True, env=environment)
    assert listing.returncode == 0, listing.stderr
    assert "bundled:software-development" in listing.stdout and "registry: WB_PERSPECTIVE_READ_FAILED" in listing.stdout
    assert not config.exists()
