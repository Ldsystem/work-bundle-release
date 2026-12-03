"""Immutable semantic parts and one atomic canonical manifest publication.

Storage mechanics only: callers supply meaning; historical v1 records stay readable.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import yaml

from artifact_store import (
    ArtifactError, _fail, atomic_write_bytes, parse_yaml_mapping, validate_artifact,
    family_policy, load_catalog, select_artifact_policy, rebuild_index,
)
from platform_runtime import blocking_file_lock, contains_link_like_component

CONTRACT = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract"
CATALOG = CONTRACT / "artifact-family-catalog-v16.yaml"
PART_BYTES = 262144
PART_ITEMS = 128


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def encode(value: Mapping[str, Any]) -> bytes:
    return yaml.safe_dump(dict(value), allow_unicode=True, sort_keys=True).encode("utf-8")


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        _fail("Canonical semantic source is not valid UTF-8", code="semantic.source-invalid")


def checked_path(root: Path, relative: str) -> Path:
    """Reject links, traversal and non-canonical locations before touching bytes."""
    path = root / relative
    if (Path(relative).is_absolute() or any(part in {"..", "."} for part in Path(relative).parts)
            or not path.is_relative_to(root) or contains_link_like_component(path, anchor=root)):
        _fail("Semantic storage path is not canonical", code="location.noncanonical")
    return path


@contextmanager
def store_lock(root: Path, *, shared: bool = False):
    path = checked_path(root, ".work-bundle/runtime/semantic/store.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream, blocking_file_lock(stream, shared=shared):
        yield


def validate_schema(name: str, value: Mapping[str, Any]) -> None:
    validate_artifact({"name": "semantic-model" if name.startswith("semantic-model") else "semantic-partition",
                       "schema": {"id": name, "path": name + ".schema.json"},
                       "identity": {"field": "id" if name.startswith("semantic-model") else "model_id",
                                    "pattern": "^model-[a-z0-9][a-z0-9-]*$"},
                       "relationships": {"bindings": []}}, value, catalog_path=CATALOG)


def _manifest_path(root: Path, identity: str) -> Path:
    from semantic_models import model_path
    return model_path(root, identity)


def read_manifest(root: Path, identity: str) -> tuple[dict[str, Any], str] | None:
    path = _manifest_path(root, identity)
    if not path.exists():
        return None
    raw = path.read_bytes()
    value = parse_yaml_mapping(_decode(raw), source=str(path))
    policy = select_artifact_policy(family_policy(load_catalog(CATALOG), "semantic-model"), value, catalog_path=CATALOG)
    validate_artifact(policy, value, catalog_path=CATALOG)
    from semantic_models import workspace_identity
    if value["id"] != identity:
        _fail("Semantic model identity differs from its location", code="semantic.source-invalid")
    if value["workspace_id"] != workspace_identity(root):
        _fail("Semantic model belongs to another workspace", code="semantic.workspace")
    return value, digest(raw)


def part_path(root: Path, identity: str, descriptor: Mapping[str, Any]) -> Path:
    expected = f".work-bundle/semantic/parts/{identity}/{descriptor['digest']}.yaml"
    if descriptor["path"] != expected:
        _fail("Partition path differs from its model/content identity", code="location.noncanonical")
    return checked_path(root, expected)


def read_partition(root: Path, identity: str, descriptor: Mapping[str, Any]) -> dict[str, Any]:
    path = part_path(root, identity, descriptor)
    try:
        if path.stat().st_size > PART_BYTES:
            _fail("Semantic partition exceeds its byte bound", code="semantic.item-too-large")
        raw = path.read_bytes()
    except OSError:
        _fail("Referenced semantic partition is unavailable", code="semantic.source-invalid")
    if len(raw) != descriptor["bytes"] or digest(raw) != descriptor["digest"]:
        _fail("Semantic partition differs from the committed content identity", code="semantic.source-changed")
    value = parse_yaml_mapping(_decode(raw), source=str(path))
    validate_schema("semantic-partition-v1", value)
    if (value["model_id"] != identity or value["group"] != descriptor["group"]
            or len(value["nodes"]) != descriptor["node_count"]
            or len(value["relations"]) != descriptor["relation_count"]
            or len(value["nodes"]) + len(value["relations"]) > PART_ITEMS):
        _fail("Partition descriptor differs from its records", code="semantic.source-invalid")
    return value


def load_source(root: Path, identity: str) -> dict[str, Any] | None:
    """Full source for validation/writes/index build; scoped reads use semantic_index."""
    selected = read_manifest(root, identity)
    if selected is None:
        return None
    manifest, generation = selected
    parts = []
    if manifest["schema_version"] == 1:
        data = copy.deepcopy(manifest)
    else:
        data = {key: copy.deepcopy(value) for key, value in manifest.items()
                if key not in {"partitions", "relations_present"}}
        data.update(schema_version=1, nodes=[], relations=[])
        seen = set()
        for descriptor in manifest["partitions"]:
            if descriptor["path"] in seen:
                _fail("Repeated partition descriptor", code="semantic.source-invalid")
            seen.add(descriptor["path"])
            part = read_partition(root, identity, descriptor)
            parts.append((descriptor, part))
            data["nodes"].extend(part["nodes"])
            data["relations"].extend(part["relations"])
            if "context" in part:
                if "context" in data:
                    _fail("Repeated model context partition", code="semantic.source-invalid")
                data["context"] = part["context"]
        # Absence and empty optional relations must remain logically distinct.
        if not any(part[1].get("relations") for part in parts) and not manifest.get("relations_present", True):
            data.pop("relations", None)
    from semantic_models import validate_model
    graph = validate_model(root, data)
    for _, part in parts:
        for field in ("nodes", "relations"):
            for record in part[field]:
                owner = record if field == "nodes" else graph["nodes"][record["source_id"]]
                if _group(owner, graph["nodes"]) != part["group"]:
                    _fail("Partition placement differs from declared repository/capability grouping",
                          code="semantic.source-invalid")
    return {"manifest": manifest, "data": data, "parts": parts, "graph": graph,
            "digest": generation, "generation": generation, "path": str(_manifest_path(root, identity))}


def _group(node: Mapping[str, Any], nodes: Mapping[str, Any]) -> dict[str, Any]:
    current = node
    while current.get("kind") != "capability" and current.get("parent_id"):
        current = nodes[current["parent_id"]]
    return {"repository_ids": sorted(node["repository_ids"]),
            **({"capability_id": current["id"]} if current.get("kind") == "capability" else {})}


def _part(identity: str, group: Mapping[str, Any]) -> dict[str, Any]:
    return {"artifact_type": "semantic-partition", "schema_version": 1,
            "model_id": identity, "group": dict(group), "nodes": [], "relations": []}


def partition_model(data: Mapping[str, Any], *, previous: Mapping[str, Any] | None = None) -> tuple[dict, dict[str, bytes]]:
    """Pack records with hard bounds; retain unchanged old parts during amendments."""
    nodes = {node["id"]: node for node in data["nodes"]}
    remaining = {"nodes": dict(nodes), "relations": {r["id"]: r for r in data.get("relations", [])}}
    groups: list[dict[str, Any]] = []
    # Keeping old allocation makes a selected edit independent of sibling pack shifts.
    if previous and previous["manifest"]["schema_version"] == 2:
        for _, old in previous["parts"]:
            candidate = _part(data["id"], old["group"])
            for field in ("nodes", "relations"):
                for record in old[field]:
                    if record["id"] in remaining[field]:
                        replacement = remaining[field][record["id"]]
                        owner = replacement if field == "nodes" else nodes[replacement["source_id"]]
                        if _group(owner, nodes) == old["group"]:
                            candidate[field].append(remaining[field].pop(record["id"]))
            if candidate["nodes"] or candidate["relations"]:
                groups.append(candidate)
    by_group: dict[str, dict] = {}
    for field in ("nodes", "relations"):
        for record in remaining[field].values():
            group = _group(record if field == "nodes" else nodes[record["source_id"]], nodes)
            key = json.dumps(group, sort_keys=True)
            by_group.setdefault(key, _part(data["id"], group))[field].append(record)
    groups.extend(by_group.values())
    parts = []
    for group in groups:
        current = _part(data["id"], group["group"])
        for field in ("nodes", "relations"):
            for record in group[field]:
                candidate = copy.deepcopy(current)
                candidate[field].append(record)
                if len(candidate["nodes"]) + len(candidate["relations"]) > PART_ITEMS or len(encode(candidate)) > PART_BYTES:
                    if current["nodes"] or current["relations"]:
                        parts.append(current)
                    current = _part(data["id"], group["group"])
                    current[field].append(record)
                    if len(encode(current)) > PART_BYTES:
                        _fail(f"Indivisible semantic {field} record exceeds {PART_BYTES} bytes: {record['id']}", code="semantic.item-too-large")
                else:
                    current = candidate
        if current["nodes"] or current["relations"]:
            parts.append(current)
    if "context" in data:
        context = {**_part(data["id"], {"repository_ids": []}), "context": data["context"]}
        if len(encode(context)) > PART_BYTES:
            _fail("Indivisible model context exceeds partition byte bound", code="semantic.item-too-large")
        parts.append(context)
    manifest = {key: copy.deepcopy(value) for key, value in data.items() if key not in {"nodes", "relations", "context"}}
    manifest.update(schema_version=2, partitions=[], relations_present="relations" in data)
    contents = {}
    for part in parts:
        validate_schema("semantic-partition-v1", part)
        raw = encode(part)
        content_id = digest(raw)
        relative = f".work-bundle/semantic/parts/{data['id']}/{content_id}.yaml"
        manifest["partitions"].append({"path": relative, "digest": content_id, "bytes": len(raw),
                                       "node_count": len(part["nodes"]), "relation_count": len(part["relations"]),
                                       "group": part["group"]})
        contents[relative] = raw
    validate_schema("semantic-model-v2", manifest)
    return manifest, contents


def _assert_basis(path: Path, expected: str | None, *, allow_absent: bool = False) -> None:
    current = digest(path.read_bytes()) if path.exists() else None
    if (expected is None and not allow_absent) or current != expected:
        _fail("Semantic model changed; read its current exact digest before retrying", code="semantic.source-changed")


def publish(root: Path, data: Mapping[str, Any], *, expected_digest: str | None,
            previous: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Called under store_lock after complete structural closure validation."""
    from semantic_models import validate_model
    validate_model(root, data)
    path = _manifest_path(root, data["id"])
    _assert_basis(path, expected_digest, allow_absent=True)
    manifest, contents = partition_model(data, previous=previous)
    created = []
    published = False
    try:
        for relative, raw in contents.items():
            target = checked_path(root, relative)
            if target.exists():
                if target.read_bytes() != raw:
                    _fail("Immutable semantic partition collision", code="semantic.source-changed")
            else:
                atomic_write_bytes(target, raw)
                created.append(target)
        _assert_basis(path, expected_digest, allow_absent=True)
        atomic_write_bytes(path, encode(manifest))
        published = True  # This one replacement is the canonical commit point.
    except OSError as error:
        try:
            committed = path.read_bytes() == encode(manifest)
        except OSError:
            committed = False
        if committed:
            raise ArtifactError("Canonical manifest was published before a subsequent I/O failure",
                                [{"code": "write.integrity", "path": str(path)}],
                                write_effect="applied", index_effect="stale") from error
        raise
    finally:
        if not published:
            # Replacement may have succeeded before a later fsync/fault raised.
            # In that case the new manifest owns these bytes and they must survive.
            try:
                published = path.read_bytes() == encode(manifest)
            except FileNotFoundError:
                published = False
            except OSError:
                published = True  # Unverifiable ownership is retained, never pruned.
        if not published:
            # Only this invocation's unreachable bytes; retained generations are never pruned.
            for target in created:
                target.unlink(missing_ok=True)
    result = {"family": "semantic-model", "identity": data["id"], "path": str(path),
              "schema": "semantic-model-v2", "representation": "yaml", "state": "current",
              "digest": digest(encode(manifest)), "write_effect": "applied", "index_effect": "rebuilt",
              "partial_effect": False, "index_diagnostics": [], "index_diagnostic_count": 0}
    # Projection failure cannot roll back a successful canonical publication.
    try:
        rebuild_index(CATALOG, "semantic-model", {"workspace_root": root})
        from semantic_index import ensure_model_index
        with ensure_model_index(root, data["id"], locked=True):
            pass
    except (OSError, SystemExit, ValueError) as error:
        result.update(index_effect="stale", partial_effect=True,
                      index_diagnostics=getattr(error, "diagnostics", [{"code": "semantic.index-unavailable"}]))
        result["index_diagnostic_count"] = len(result["index_diagnostics"])
    # All admitted readers hold store_lock through materialization/snapshot use.
    # Only exact prior-generation owned records are candidates; never sweep a tree.
    retained = set(contents)
    result["cleanup_diagnostics"] = []
    if previous and previous["manifest"]["schema_version"] == 2:
        for descriptor, _ in previous["parts"]:
            if descriptor["path"] in retained:
                continue
            try:
                target = part_path(root, data["id"], descriptor)
                if target.exists() and digest(target.read_bytes()) == descriptor["digest"]:
                    target.unlink()
            except (OSError, ArtifactError):
                # Unverifiable/non-owned bytes survive; publication remains applied.
                if len(result["cleanup_diagnostics"]) < 20:
                    result["cleanup_diagnostics"].append({"code": "semantic.cleanup-retained", "path": descriptor["path"]})
    return result
