"""Perspective catalog validation, exact resolution, traversal and owned mutations.

Catalog text is untrusted descriptive data. These helpers enforce mechanics;
they do not choose a suitable catalog, classify knowledge or grant write rights.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from infrastructure import (
    CONFIG_ROOT_TOKEN, InfrastructureError, WBArgumentParser, find_workspace_root,
    load_bootstrap, load_workspace_metadata, parse_yaml_mapping, resolve_config_root,
    validate_infrastructure_document,
)
from platform_runtime import contains_link_like_component, is_link_like


LIFECYCLE_PATH_SEGMENTS = {
    "tender": "tender", "investigation": "investigation",
    "customer_design": "customer-design", "bidding": "bidding",
    "development_design": "development-design", "implementation": "implementation",
    "deployment": "deployment", "go_live_delivery": "go-live-delivery", "operation": "operation",
}
PATH_SEGMENT_LIFECYCLES = {segment: stage for stage, segment in LIFECYCLE_PATH_SEGMENTS.items()}
BUNDLED_CATALOG = Path("references/assets/keep-summarizing/perspective/software-development.yaml")
SELECTION_PATH = ".work-bundle/perspective/catalog.yaml"
MAX_DOCUMENT_BYTES = 1024 * 1024
MAX_QUERY_NODES = 256
_CACHE_SIZE = 32
_catalog_cache: OrderedDict[tuple[Path, Path], tuple[str, PerspectiveCatalog]] = OrderedDict()
_SAFE_RELATIVE = re.compile(r"[a-z0-9]+(?:[a-z0-9._-]*[a-z0-9])?(?:/[a-z0-9]+(?:[a-z0-9._-]*[a-z0-9])?)*\Z")


def _fail(code: str, message: str, **details: Any) -> None:
    raise InfrastructureError("WB_PERSPECTIVE_" + code, message, details=details) from None


def validate_catalog(data: Mapping[str, Any], *, toolkit_root: str | Path | None = None) -> dict[str, Any]:
    """Return a detached schema-valid catalog after exact hierarchy checks."""
    document = validate_infrastructure_document(data, family="perspective-catalog", toolkit_root=toolkit_root)
    nodes = {node["path"]: node for node in document["nodes"]}
    if len(nodes) != len(document["nodes"]):
        _fail("PATH_DUPLICATE", "Catalog contains duplicate node paths.")
    children: dict[str, list[str]] = {path: [] for path in nodes}
    for path, node in nodes.items():
        root = path.split("/", 1)[0]
        if root not in PATH_SEGMENT_LIFECYCLES:
            _fail("LIFECYCLE_INVALID", "Unknown lifecycle root.", path=path)
        parent, separator, _ = path.rpartition("/")
        if not separator:
            if node["kind"] != "branch":
                _fail("ROOT_NOT_BRANCH", "Lifecycle root must be an explicit branch.", path=path)
        elif parent not in nodes or nodes[parent]["kind"] != "branch":
            _fail("PARENT_INVALID", "Every parent must be an explicit branch.", path=path, parent=parent)
        else:
            children[parent].append(path)
    # A connected finite tree whose branches all have children ends at true leaves.
    for path, node in nodes.items():
        if node["kind"] == "branch" and not children[path]:
            _fail("BRANCH_EMPTY", "Every branch must have a leaf descendant.", path=path)
    return document


def validate_selection(binding: Mapping[str, Any], *, toolkit_root: str | Path | None = None) -> dict[str, Any]:
    """Validate portable binding structure and same-identity import provenance."""
    result = validate_infrastructure_document(binding, family="perspective-selection", toolkit_root=toolkit_root)
    if result["id"] != result["imported_from"]["id"]:
        _fail("BINDING_ID_MISMATCH", "Binding and import provenance must identify the same catalog.")
    return result


@dataclass(frozen=True)
class PerspectiveCatalog:
    id: str
    name: str
    description: str
    version: str
    nodes: Mapping[str, Mapping[str, str]]
    children: Mapping[str, tuple[str, ...]]
    leaves: frozenset[str]
    digest: str
    path: Path | None = None

    @classmethod
    def from_data(cls, data: Mapping[str, Any], *, toolkit_root: str | Path | None = None,
                  digest: str | None = None, path: Path | None = None) -> PerspectiveCatalog:
        document = validate_catalog(data, toolkit_root=toolkit_root)
        nodes = {node["path"]: MappingProxyType(node) for node in document["nodes"]}
        children: dict[str, list[str]] = {"": []}
        children.update({node: [] for node in nodes})
        for node in nodes:
            children[node.rpartition("/")[0]].append(node)
        return cls(
            document["id"], document["name"], document["description"], document["version"],
            MappingProxyType(nodes), MappingProxyType({key: tuple(sorted(value)) for key, value in children.items()}),
            frozenset(path for path, node in nodes.items() if node["kind"] == "leaf"),
            digest or hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest(), path,
        )

    def to_data(self) -> dict[str, Any]:
        return {"schema_version": 1, "id": self.id, "name": self.name, "description": self.description,
                "version": self.version, "nodes": [dict(node) for node in self.nodes.values()]}


@dataclass(frozen=True)
class CatalogSelection:
    source: str
    catalog: PerspectiveCatalog

    @property
    def digest(self) -> str:
        return self.catalog.digest

    def binding(self) -> dict[str, Any]:
        return {"schema_version": 1, "id": self.catalog.id, "path": SELECTION_PATH,
                "imported_from": {"source": self.source, "id": self.catalog.id, "version": self.catalog.version}}


def _contained(root: Path, relative: str) -> Path:
    """Refuse links and lexical escape before following a catalog locator."""
    checked = relative[len(".work-bundle/"):] if isinstance(relative, str) and relative.startswith(".work-bundle/") else relative
    if not isinstance(checked, str) or not _SAFE_RELATIVE.fullmatch(checked):
        _fail("PATH_UNSAFE", "Catalog locator must be a safe relative path.", path=str(relative)[:256])
    root = root.expanduser().absolute()
    current = root / relative
    if contains_link_like_component(current, anchor=root):
        _fail("PATH_UNSAFE", "Catalog locator cannot traverse link-like paths.", path=relative)
    if not current.resolve().is_relative_to(root.resolve()):
        _fail("PATH_UNSAFE", "Catalog locator escapes its owning root.", path=relative)
    return current


def _read_bytes(path: Path) -> bytes:
    try:
        if not path.is_file() or is_link_like(path):
            _fail("READ_FAILED", "Catalog document must be a regular file.", path=str(path))
        with path.open("rb") as handle:
            content = handle.read(MAX_DOCUMENT_BYTES + 1)
    except OSError as exc:
        _fail("READ_FAILED", "Unable to read catalog document.", path=str(path),
              error_class=type(exc).__name__, errno=exc.errno)
    if len(content) > MAX_DOCUMENT_BYTES:
        _fail("INPUT_TOO_LARGE", "Catalog document exceeds the bounded input size.", path=str(path))
    return content


def _yaml_failure(path: Path, error: Exception) -> None:
    details = {"path": str(path), "error_class": type(error).__name__}
    mark = getattr(error, "problem_mark", None)
    if mark is not None:
        details.update(line=mark.line + 1, column=mark.column + 1)
    _fail("YAML_INVALID", "Invalid bounded catalog YAML.", **details)


def _parse(content: bytes, path: Path) -> dict[str, Any]:
    try:
        text = content.decode("utf-8")
        # Aliases add no catalog meaning and can amplify or cycle untrusted input.
        depth = 0
        for count, token in enumerate(yaml.scan(text)):
            if count >= 150000:
                _fail("INPUT_TOO_LARGE", "Catalog document exceeds the bounded YAML token count.", path=str(path))
            if isinstance(token, (yaml.tokens.BlockSequenceStartToken, yaml.tokens.BlockMappingStartToken,
                                  yaml.tokens.FlowSequenceStartToken, yaml.tokens.FlowMappingStartToken)):
                depth += 1
                if depth > 16:
                    _fail("YAML_INVALID", "Catalog YAML nesting exceeds its data contract.", path=str(path))
            elif isinstance(token, (yaml.tokens.BlockEndToken, yaml.tokens.FlowSequenceEndToken, yaml.tokens.FlowMappingEndToken)):
                depth -= 1
            if isinstance(token, yaml.tokens.AliasToken):
                _fail("YAML_INVALID", "Catalog documents cannot contain YAML aliases.", path=str(path))
        return parse_yaml_mapping(text, source=str(path))
    except InfrastructureError as exc:
        if exc.code == "WB_INFRASTRUCTURE_YAML_INVALID":
            _yaml_failure(path, exc.__cause__ or exc)
        if exc.code == "WB_INFRASTRUCTURE_MAPPING_REQUIRED":
            _fail("YAML_INVALID", "Catalog YAML must be a mapping.", path=str(path), error_class="MappingRequired")
        raise
    except (UnicodeError, yaml.YAMLError, RecursionError, TypeError) as exc:
        _yaml_failure(path, exc)


def load_catalog(path: str | Path, *, toolkit_root: str | Path | None = None) -> PerspectiveCatalog:
    """Read content every time; reuse its immutable parsed lookup only on digest equality."""
    path = Path(path).expanduser().absolute()
    if contains_link_like_component(path, anchor=Path(path.anchor)):
        _fail("PATH_UNSAFE", "Catalog locator cannot traverse link-like paths.", path=str(path))
    content = _read_bytes(path)
    digest = hashlib.sha256(content).hexdigest()
    key = (_toolkit(toolkit_root), path)
    cached = _catalog_cache.get(key)
    if cached is not None and cached[0] == digest:
        _catalog_cache.move_to_end(key)
        return cached[1]
    catalog = PerspectiveCatalog.from_data(_parse(content, path), toolkit_root=toolkit_root, digest=digest, path=path)
    _catalog_cache[key] = (digest, catalog)
    _catalog_cache.move_to_end(key)
    while len(_catalog_cache) > _CACHE_SIZE:
        _catalog_cache.popitem(last=False)
    return catalog


def _toolkit(toolkit_root: str | Path | None) -> Path:
    return Path(toolkit_root).expanduser().resolve() if toolkit_root is not None else Path(__file__).resolve().parents[2]


def resolve_workspace_catalog(workspace_root: str | Path, *, toolkit_root: str | Path | None = None,
                              metadata: Mapping[str, Any] | None = None) -> PerspectiveCatalog:
    """Resolve local portable authority, or the explicit compatibility default when unbound."""
    root = Path(workspace_root).expanduser().absolute()
    _contained(root, ".work-bundle/project.yaml")
    metadata = load_workspace_metadata(root, toolkit_root=toolkit_root) if metadata is None else metadata
    if "perspective_catalog" not in metadata:
        return load_catalog(_contained(_toolkit(toolkit_root), BUNDLED_CATALOG.as_posix()), toolkit_root=toolkit_root)
    binding = validate_selection(metadata["perspective_catalog"], toolkit_root=toolkit_root)
    catalog = load_catalog(_contained(root, binding["path"]), toolkit_root=toolkit_root)
    if catalog.id != binding["id"]:
        _fail("BINDING_ID_MISMATCH", "Workspace binding does not match local catalog identity.", path=binding["path"])
    return catalog


def resolve_discovery_paths(*, config_root: str | Path | None = None,
                            toolkit_root: str | Path | None = None) -> dict[str, Path]:
    root = resolve_config_root(config_root)
    bootstrap_path = root / "bootstrap.yaml"
    bootstrap = load_bootstrap(config_root=root, toolkit_root=toolkit_root) if bootstrap_path.exists() else {}
    projection = {"perspective_registry": bootstrap.get("perspective_registry", CONFIG_ROOT_TOKEN + "/perspective/registry"),
                  "perspective_overrides": bootstrap.get("perspective_overrides", CONFIG_ROOT_TOKEN + "/perspective/override")}
    validate_infrastructure_document(projection, family="perspective-discovery", toolkit_root=toolkit_root)
    paths = {}
    for field, raw in projection.items():
        if raw.startswith(CONFIG_ROOT_TOKEN + "/"):
            relative = raw[len(CONFIG_ROOT_TOKEN) + 1:]
        elif Path(raw).is_absolute():
            try:
                relative = Path(raw).relative_to(root).as_posix()
            except ValueError:
                _fail("DISCOVERY_PATH_UNSAFE", "Perspective discovery must stay inside config root.", field=field)
        else:
            relative = raw
        paths[field] = _contained(root, relative)
    registry, overrides = paths.values()
    if registry == overrides or registry in overrides.parents or overrides in registry.parents:
        _fail("DISCOVERY_PATH_CONFLICT", "Registry and overrides must be distinct non-overlapping locations.")
    return paths


def _registry(root: Path, *, toolkit_root: str | Path | None) -> dict[str, Any]:
    path = _contained(root, "index.yaml")
    data = validate_infrastructure_document(_parse(_read_bytes(path), path), family="perspective-registry", toolkit_root=toolkit_root)
    ids = [item["id"] for item in data["catalogs"]]
    if len(set(ids)) != len(ids):
        _fail("REGISTRY_ID_DUPLICATE", "Perspective registry contains duplicate IDs.")
    if data["default_catalog"] not in ids:
        _fail("REGISTRY_DEFAULT_MISSING", "Perspective registry must contain its named default.")
    return data


def _registry_catalog(root: Path, entry: Mapping[str, Any], *, toolkit_root: str | Path | None) -> PerspectiveCatalog:
    catalog = load_catalog(_contained(root, entry["path"]), toolkit_root=toolkit_root)
    if catalog.id != entry["id"]:
        _fail("SELECTION_ID_MISMATCH", "Registry entry and catalog identities differ.", source="registry", id=entry["id"])
    if catalog.version != entry["version"]:
        _fail("REGISTRY_VERSION_MISMATCH", "Registry entry and catalog versions differ.", id=entry["id"])
    return catalog


def resolve_catalog_selection(source: str, id: str, config_root: str | Path | None = None, *,
                              toolkit_root: str | Path | None = None) -> CatalogSelection:
    """Resolve an exact source and ID; never substitute another source on failure."""
    if source not in {"registry", "override", "bundled"} or not isinstance(id, str) or len(id) > 128 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", id):
        _fail("SELECTOR_INVALID", "Catalog selector requires an exact supported source and safe ID.")
    if source == "bundled":
        if id != "software-development":
            _fail("SELECTION_NOT_FOUND", "No matching bundled catalog.", source=source, id=id)
        catalog = load_catalog(_contained(_toolkit(toolkit_root), BUNDLED_CATALOG.as_posix()), toolkit_root=toolkit_root)
    else:
        paths = resolve_discovery_paths(config_root=config_root, toolkit_root=toolkit_root)
        if source == "override":
            path = _contained(paths["perspective_overrides"], id + "/catalog.yaml")
            catalog = load_catalog(path, toolkit_root=toolkit_root)
        else:
            root = paths["perspective_registry"]
            index = _registry(root, toolkit_root=toolkit_root)
            entry = next((entry for entry in index["catalogs"] if entry["id"] == id), None)
            if entry is None:
                _fail("SELECTION_NOT_FOUND", "No matching registry catalog.", source=source, id=id)
            catalog = _registry_catalog(root, entry, toolkit_root=toolkit_root)
    if catalog.id != id:
        _fail("SELECTION_ID_MISMATCH", "Selected locator and catalog identities differ.", source=source, id=id)
    return CatalogSelection(source, catalog)


def selection_payload(selection: CatalogSelection, *, toolkit_root=None) -> str:
    """Copy the exact observed valid bytes, refusing a changed import observation."""
    catalog = selection.catalog
    content = _read_bytes(catalog.path)
    if hashlib.sha256(content).hexdigest() != selection.digest:
        _fail("SOURCE_CHANGED", "Selected catalog changed before publication.", path=str(catalog.path))
    validate_selection(selection.binding(), toolkit_root=toolkit_root)
    return content.decode("utf-8")


def _record_references(root: Path) -> list[dict[str, str]]:
    """Inspect canonical record front matter across all maturity/status values."""
    references = []
    for family in ("notes", "open-questions"):
        base = _contained(root, ".work-bundle/knowledge/" + family)
        if not base.exists():
            continue
        if not base.is_dir():
            _fail("RECORD_READ_FAILED", "Canonical record root must be a directory.", path=str(base))
        def traversal_error(error):
            _fail("RECORD_READ_FAILED", "Unable to inspect canonical record directory.",
                  path=str(error.filename), error_class=type(error).__name__, errno=error.errno)
        # This is canonical-record discovery, never a derived index lookup.
        candidates = []
        for directory, names, files in os.walk(base, followlinks=False, onerror=traversal_error):
            for name in names:
                _contained(root, (Path(directory) / name).relative_to(root).as_posix())
            candidates.extend(Path(directory) / name for name in files if name.endswith(".md"))
        for path in sorted(candidates):
            if path.name == "index.md":
                continue
            relative = path.relative_to(root).as_posix()
            _contained(root, relative)
            content = _read_bytes(path)
            try:
                lines = content.decode("utf-8").splitlines()
            except UnicodeError:
                _fail("RECORD_INVALID", "Record front matter must be UTF-8.", path=relative)
            if not lines or lines[0] != "---" or "---" not in lines[1:]:
                _fail("RECORD_INVALID", "Record requires canonical front matter.", path=relative)
            end = lines.index("---", 1)
            record = _parse("\n".join(lines[1:end]).encode(), path)
            perspective = record.get("perspective")
            if not isinstance(perspective, str) or not perspective:
                _fail("RECORD_INVALID", "Record requires a perspective field.", path=relative, field="perspective")
            references.append({"path": relative, "perspective": perspective})
    return references


def _check_references(root: Path, previous: PerspectiveCatalog, candidate: PerspectiveCatalog, *, replacement=False) -> None:
    if not replacement and previous.leaves <= candidate.leaves:
        return  # Descriptive/additive edits cannot orphan a previously allowed leaf.
    conflicts = [reference for reference in _record_references(root)
                 if reference["perspective"] not in candidate.leaves
                 and (replacement or reference["perspective"] in previous.leaves)]
    if conflicts:
        _fail("REFERENCED_LEAF", "Catalog change would orphan referenced leaves; records are unchanged.", references=conflicts)


def _with_selection(text: str, metadata: dict, binding: dict) -> str:
    """Replace the validated extension while preserving unrelated block YAML bytes."""
    from infrastructure import dump_canonical_yaml
    rendered = dump_canonical_yaml({"perspective_catalog": binding})
    document = yaml.compose(text, Loader=yaml.SafeLoader)
    if not document.flow_style and all(key.start_mark.column == 0 for key, _ in document.value):
        for key, value in document.value:
            if key.value == "perspective_catalog":
                return text[:key.start_mark.index] + rendered + text[value.end_mark.index:]
        return text.rstrip() + "\n" + rendered
    # A flow mapping has no independent block to replace.
    return dump_canonical_yaml(metadata)


def _catalog_payload(catalog: PerspectiveCatalog, *, toolkit_root=None) -> str:
    from infrastructure import dump_canonical_yaml
    text = dump_canonical_yaml(catalog.to_data())
    if len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        _fail("INPUT_TOO_LARGE", "Serialized catalog exceeds the bounded input size.")
    validate_catalog(_parse(text.encode("utf-8"), Path(SELECTION_PATH)), toolkit_root=toolkit_root)
    return text


def write_override(data, *, operation, expected_digest=None, config_root=None, toolkit_root=None):
    """Create/update one named config-root override; never mutate an import."""
    from infrastructure import atomic_publish
    catalog = PerspectiveCatalog.from_data(data, toolkit_root=toolkit_root)
    overrides = resolve_discovery_paths(config_root=config_root, toolkit_root=toolkit_root)["perspective_overrides"]
    target = _contained(overrides, catalog.id + "/catalog.yaml")
    before = _read_bytes(target) if target.exists() else None
    if operation == "create":
        if before is not None or expected_digest is not None:
            _fail("OVERRIDE_CONFLICT", "Create requires an absent named override and no digest.")
    elif operation == "update":
        if before is None or expected_digest != "sha256:" + hashlib.sha256(before).hexdigest():
            _fail("CURRENT_STATE_CHANGED", "Update requires the named override's current digest.")
    else:
        _fail("OPERATION_INVALID", "Use create or update.")
    text = _catalog_payload(catalog, toolkit_root=toolkit_root)
    if (_read_bytes(target) if target.exists() else None) != before:
        _fail("CURRENT_STATE_CHANGED", "Override changed before publication.")
    changed = atomic_publish({target: text})
    return {"write_effect": "applied" if changed else "unchanged", "changed_files": changed,
            "id": catalog.id, "version": catalog.version, "path": str(target)}


def selection_writes(workspace_root, selection, *, toolkit_root=None):
    """Prepare the existing local-copy/binding effects for a joint publication."""
    from infrastructure import validate_current_workspace_layout
    root = Path(workspace_root).absolute()
    metadata_path = _contained(root, ".work-bundle/project.yaml")
    before = {metadata_path: _read_bytes(metadata_path)}
    metadata = load_workspace_metadata(root, toolkit_root=toolkit_root)
    validate_current_workspace_layout(metadata, workspace_root=root)
    resolve_workspace_catalog(root, toolkit_root=toolkit_root)
    target = _contained(root, SELECTION_PATH)
    if "perspective_catalog" not in metadata and target.exists():
        _fail("DESTINATION_CONFLICT", "Unbound catalog destination already exists.")
    before[target] = _read_bytes(target) if target.exists() else None
    metadata["perspective_catalog"] = selection.binding()
    rendered = _with_selection(before[metadata_path].decode("utf-8"), metadata, selection.binding())
    validate_infrastructure_document(parse_yaml_mapping(rendered, source=str(metadata_path)),
                                     family="workspace-project-metadata", toolkit_root=toolkit_root)
    return {target: selection_payload(selection, toolkit_root=toolkit_root), metadata_path: rendered}, before


def cmd_perspective_write(argv):
    parser = WBArgumentParser(prog="wb.py perspective-write")
    parser.add_argument("--input", required=True)
    parser.add_argument("--operation", choices=("create", "update"), required=True)
    parser.add_argument("--expected-digest")
    parser.add_argument("--config-root")
    args = parser.parse_args(argv)
    from core import out
    try:
        result = write_override(load_catalog(args.input).to_data(), operation=args.operation,
                                expected_digest=args.expected_digest, config_root=args.config_root)
        out(result)
        return 0
    except InfrastructureError as exc:
        out({"write_effect": "recovery-required" if exc.code.endswith("RECOVERY_REQUIRED") else "unchanged",
             "failure_code": exc.code, "message": str(exc), "details": exc.details})
        return 1


def mutate_workspace_catalog(workspace_root: str | Path, operation: str, *, data=None,
                             source=None, id=None, config_root=None, replace_override=None,
                             toolkit_root=None) -> dict[str, Any]:
    """Publish a complete local edit/import or explicitly export its named override."""
    from control_plane import _atomic_publish
    from infrastructure import validate_current_workspace_layout

    root = Path(workspace_root).expanduser().absolute()
    metadata_path = _contained(root, ".work-bundle/project.yaml")
    metadata_before = _read_bytes(metadata_path)
    metadata = load_workspace_metadata(root, toolkit_root=toolkit_root)
    validate_current_workspace_layout(metadata, workspace_root=root)
    previous = resolve_workspace_catalog(root, toolkit_root=toolkit_root)
    bound = "perspective_catalog" in metadata
    target = _contained(root, SELECTION_PATH)
    previous_bytes = _read_bytes(target) if bound else None
    if bound and hashlib.sha256(previous_bytes).hexdigest() != previous.digest:
        _fail("CURRENT_STATE_CHANGED", "Workspace catalog changed while reading its current state.")
    if not bound and target.exists():
        _fail("DESTINATION_CONFLICT", "Unbound catalog destination already exists.", path=str(target))
    export_before = None
    if operation == "export":
        if replace_override is not None and replace_override != previous.id:
            _fail("SELECTOR_INVALID", "Override replacement intent must name the exported catalog.", field="replace_override")
        overrides = resolve_discovery_paths(config_root=config_root, toolkit_root=toolkit_root)["perspective_overrides"]
        target = _contained(overrides, previous.id + "/catalog.yaml")
        text = _catalog_payload(previous, toolkit_root=toolkit_root)
        if target.exists():
            export_before = _read_bytes(target)
            if replace_override != previous.id:
                try:
                    existing = load_catalog(target, toolkit_root=toolkit_root)
                    identical = existing.to_data() == previous.to_data()
                except InfrastructureError:
                    identical = False
                if not identical:
                    _fail("OVERRIDE_CONFLICT", "Conflicting override requires its exact replacement ID.", id=previous.id, path=str(target))
        writes = {target: text}
    elif operation in {"adopt", "replace", "update"}:
        if operation == "update":
            if not bound:
                _fail("ADOPTION_REQUIRED", "Explicitly adopt a catalog before local updates.")
            candidate = PerspectiveCatalog.from_data(data, toolkit_root=toolkit_root)
            if candidate.id != previous.id:
                _fail("IDENTITY_CHANGE", "Local update retains bound identity; use explicit replacement.", field="id")
            text = _catalog_payload(candidate, toolkit_root=toolkit_root)
        else:
            if operation == "adopt" and bound:
                _fail("ALREADY_BOUND", "Workspace already has a bound catalog.")
            if operation == "replace" and (not source or not id):
                _fail("SELECTOR_INVALID", "Replacement requires exact source and ID.")
            if operation == "adopt" and source is None and id is None:
                source, id = "bundled", "software-development"
            selection = resolve_catalog_selection(source, id, config_root, toolkit_root=toolkit_root)
            candidate = selection.catalog
            text = selection_payload(selection, toolkit_root=toolkit_root)
            metadata["perspective_catalog"] = selection.binding()
        # Identical effective default adoption preserves historical discovery records.
        _check_references(root, previous, candidate, replacement=(operation != "update" and candidate.to_data() != previous.to_data()))
        writes = {target: text}
        if operation != "update":
            writes[metadata_path] = _with_selection(metadata_before.decode("utf-8"), metadata, metadata["perspective_catalog"])
            validate_infrastructure_document(
                parse_yaml_mapping(writes[metadata_path], source=str(metadata_path)),
                family="workspace-project-metadata", toolkit_root=toolkit_root)
        validate_selection(metadata["perspective_catalog"], toolkit_root=toolkit_root)
        if metadata["perspective_catalog"]["id"] != candidate.id:
            _fail("BINDING_ID_MISMATCH", "Candidate identity differs from portable binding.")
    else:
        _fail("OPERATION_INVALID", "Unknown catalog mutation operation.")
    # Refuse stale local observations before publishing any file.
    if _read_bytes(metadata_path) != metadata_before or (bound and _read_bytes(_contained(root, SELECTION_PATH)) != previous_bytes):
        _fail("CURRENT_STATE_CHANGED", "Workspace catalog or metadata changed before publication.")
    _contained(root, SELECTION_PATH)
    if not bound and (root / SELECTION_PATH).exists():
        _fail("CURRENT_STATE_CHANGED", "Unbound catalog destination appeared before publication.", path=SELECTION_PATH)
    if operation == "export":
        _contained(overrides, previous.id + "/catalog.yaml")
        current = _read_bytes(target) if target.exists() else None
        if current != export_before:
            _fail("CURRENT_STATE_CHANGED", "Override changed before publication.", path=str(target))
    changed = _atomic_publish(writes)
    return {"operation": operation, "write_effect": "applied" if changed else "unchanged", "changed_files": changed,
            "id": previous.id if operation == "export" else candidate.id, "path": str(target)}


def cmd_perspective_mutation(command: str, argv: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py " + command)
    parser.add_argument("--workspace-root", required=True)
    parser.add_argument("--config-root")
    operation = command.removeprefix("perspective-")
    if operation == "update":
        parser.add_argument("--input", required=True, help="Complete catalog YAML; identity is retained.")
    if operation in {"adopt", "replace"}:
        parser.add_argument("--source", choices=("registry", "override", "bundled"))
        parser.add_argument("--id")
    if operation == "export":
        parser.add_argument("--replace-override", metavar="ID", help="Explicit overwrite intent for this exact override ID.")
    args = parser.parse_args(argv)
    from core import out
    from control_plane import ControlPlaneError
    try:
        data = load_catalog(args.input).to_data() if operation == "update" else None
        result = mutate_workspace_catalog(args.workspace_root, operation, data=data,
                 source=getattr(args, "source", None), id=getattr(args, "id", None),
                 config_root=args.config_root, replace_override=getattr(args, "replace_override", None))
        out({"command": command, **result})
        return 0
    except (InfrastructureError, ControlPlaneError) as exc:
        out({"command": command, "write_effect": "unchanged" if exc.code != "WB_CONTROL_PLANE_TRANSACTION_RECOVERY_REQUIRED" else "recovery-required",
             "failure_code": exc.code, "details": exc.details, "changed_files": []})
        return 1


def query_catalog(catalog: PerspectiveCatalog, path: str = "", *, mode: str = "node",
                  limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Return only requested node/children/subtree page; empty children path lists roots."""
    if not isinstance(path, str) or len(path) > 1024 or mode not in {"node", "children", "subtree"} or type(limit) is not int or not 1 <= limit <= MAX_QUERY_NODES or type(offset) is not int or offset < 0:
        _fail("QUERY_INVALID", "Query mode or bounded pagination is invalid.")
    if path not in catalog.nodes and not (path == "" and mode in {"children", "subtree"}):
        _fail("NODE_NOT_FOUND", "Exact catalog node does not exist.", path=path)
    if mode == "node":
        paths = [path]
    elif mode == "children":
        paths = catalog.children[path]
    else:
        paths = []
        pending = [path] if path else list(reversed(catalog.children[""]))
        while pending:
            node = pending.pop()
            paths.append(node)
            pending.extend(reversed(catalog.children[node]))
    page = paths[offset:offset + limit]
    return {"id": catalog.id, "version": catalog.version, "path": path, "mode": mode,
            "nodes": [dict(catalog.nodes[node]) for node in page], "total": len(paths),
            "next_offset": offset + len(page) if offset + len(page) < len(paths) else None}


def list_catalogs(*, config_root: str | Path | None = None, toolkit_root: str | Path | None = None,
                  source: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Bounded source-qualified choices; optional unavailable origins are disclosed."""
    if source not in {None, "registry", "override", "bundled"} or type(limit) is not int or not 1 <= limit <= MAX_QUERY_NODES or type(offset) is not int or offset < 0:
        _fail("QUERY_INVALID", "Catalog listing source or pagination is invalid.")
    entries, diagnostics = [], []
    for origin in ([source] if source else ["registry", "override", "bundled"]):
        try:
            registry_entries = None
            if origin == "bundled":
                ids = ["software-development"]
            else:
                paths = resolve_discovery_paths(config_root=config_root, toolkit_root=toolkit_root)
                if origin == "registry":
                    registry_entries = _registry(paths["perspective_registry"], toolkit_root=toolkit_root)["catalogs"]
                    ids = [entry["id"] for entry in registry_entries]
                else:
                    directory = paths["perspective_overrides"]
                    if not directory.exists():
                        ids = []
                    else:
                        # Discovery is bounded and candidates are validated by the exact reader.
                        ids = []
                        for count, candidate in enumerate(directory.iterdir()):
                            if count >= MAX_QUERY_NODES:
                                _fail("LIST_TOO_LARGE", "Override listing exceeds the bounded catalog count.")
                            if candidate.is_dir() or is_link_like(candidate):
                                ids.append(candidate.name)
                        ids.sort()
            for index, id in enumerate(ids):
                if registry_entries is not None:
                    catalog = _registry_catalog(paths["perspective_registry"], registry_entries[index], toolkit_root=toolkit_root)
                else:
                    catalog = resolve_catalog_selection(origin, id, config_root, toolkit_root=toolkit_root).catalog
                entries.append({"source": origin, "id": catalog.id, "name": catalog.name,
                                "description": catalog.description, "version": catalog.version})
        except InfrastructureError as exc:
            if source is not None:
                raise
            diagnostics.append({"source": origin, "code": exc.code, "message": str(exc)[:256]})
    page = entries[offset:offset + limit]
    return {"catalogs": page, "total": len(entries),
            "next_offset": offset + len(page) if offset + len(page) < len(entries) else None,
            "diagnostics": diagnostics}


def _emit(result: Mapping[str, Any], format: str) -> None:
    if format == "json":
        from core import out
        out(result)
    elif "nodes" in result:
        if "source" in result:
            print(f'catalog: {result["source"]}:{result["id"]} ({result["version"]}) {result["catalog_path"]}')
        for node in result["nodes"]:
            print(f'{node["path"]} [{node["kind"]}] {node["label"]}: {node["description"]}')
        if result["next_offset"] is not None:
            print(f'next_offset: {result["next_offset"]}')
    else:
        for item in result["catalogs"]:
            print(f'{item["source"]}:{item["id"]} ({item["version"]}) {item["name"]}: {item["description"]}')
        for item in result["diagnostics"]:
            print(f'{item["source"]}: {item["code"]}: {item["message"]}')
        if result["next_offset"] is not None:
            print(f'next_offset: {result["next_offset"]}')


def cmd_perspective_read(command: str, argv: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py " + command)
    parser.add_argument("--config-root")
    parser.add_argument("--source", choices=("registry", "override", "bundled"))
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    if command == "perspective-query":
        parser.add_argument("--workspace-root")
        parser.add_argument("--id")
        parser.add_argument("--path", default="")
        parser.add_argument("--mode", choices=("node", "children", "subtree"), default="children")
    args = parser.parse_args(argv)
    try:
        if command == "perspective-list":
            result = list_catalogs(config_root=args.config_root, source=args.source, limit=args.limit, offset=args.offset)
        else:
            if args.source is not None or args.id is not None:
                if not args.source or not args.id or args.workspace_root:
                    _fail("SELECTOR_INVALID", "Use exact source and ID together, or a workspace selector.")
                catalog = resolve_catalog_selection(args.source, args.id, args.config_root).catalog
                origin = {"source": args.source}
            else:
                workspace = Path(args.workspace_root) if args.workspace_root else find_workspace_root(Path.cwd())
                if workspace is None:
                    _fail("WORKSPACE_REQUIRED", "Specify a workspace or exact source and ID.")
                catalog = resolve_workspace_catalog(workspace)
                binding = load_workspace_metadata(workspace).get("perspective_catalog")
                origin = ({"source": "workspace", "imported_from": binding["imported_from"]}
                          if binding is not None else {"source": "bundled"})
                from invocation_observation import report_workspace
                report_workspace(workspace)
            result = query_catalog(catalog, args.path, mode=args.mode, limit=args.limit, offset=args.offset)
            result.update(origin, catalog_path=str(catalog.path))
        _emit(result, args.format)
        return 0
    except InfrastructureError as exc:
        from core import out
        out({"status": "blocked", "failure_code": exc.code, "message": str(exc), "details": exc.details})
        return 1
