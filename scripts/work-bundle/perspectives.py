"""Read-only perspective catalog validation, exact resolution and bounded traversal.

Catalog text is untrusted descriptive data. These helpers enforce mechanics;
they do not choose a suitable catalog, classify knowledge or grant write rights.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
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
    if root.is_symlink():
        _fail("PATH_UNSAFE", "Catalog root cannot be a symbolic link.")
    current = root
    for part in relative.split("/"):
        current = current / part
        if current.is_symlink():
            _fail("PATH_UNSAFE", "Catalog locator cannot traverse symbolic links.", path=relative)
    if not current.resolve().is_relative_to(root.resolve()):
        _fail("PATH_UNSAFE", "Catalog locator escapes its owning root.", path=relative)
    return current


def _read_bytes(path: Path) -> bytes:
    try:
        if not path.is_file() or path.is_symlink():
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
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        _fail("PATH_UNSAFE", "Catalog locator cannot traverse symbolic links.", path=str(path))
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


def resolve_workspace_catalog(workspace_root: str | Path, *, toolkit_root: str | Path | None = None) -> PerspectiveCatalog:
    """Resolve local portable authority, or the explicit compatibility default when unbound."""
    root = Path(workspace_root).expanduser().absolute()
    _contained(root, ".work-bundle/project.yaml")
    metadata = load_workspace_metadata(root, toolkit_root=toolkit_root)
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
                            if candidate.is_dir() or candidate.is_symlink():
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
            else:
                workspace = Path(args.workspace_root) if args.workspace_root else find_workspace_root(Path.cwd())
                if workspace is None:
                    _fail("WORKSPACE_REQUIRED", "Specify a workspace or exact source and ID.")
                catalog = resolve_workspace_catalog(workspace)
                from invocation_observation import report_workspace
                report_workspace(workspace)
            result = query_catalog(catalog, args.path, mode=args.mode, limit=args.limit, offset=args.offset)
        _emit(result, args.format)
        return 0
    except InfrastructureError as exc:
        from core import out
        out({"status": "blocked", "failure_code": exc.code, "message": str(exc), "details": exc.details})
        return 1
