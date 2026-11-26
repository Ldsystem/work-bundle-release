"""Selected semantic-model mutation and migration CLI operations."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from artifact_store import _fail, read_yaml_mapping
from core import resolve_workspace_root
from semantic_models import reject_proposed_nodes, repository_labels, validate_model
from artifact_presentation import validate_repository_labels
from semantic_store import digest, encode, load_source, partition_model, publish, store_lock


def amend_model(root: Path, identity: str, amendment: dict, expected_digest: str) -> dict:
    allowed = {"nodes", "relations", "remove_node_ids", "remove_relation_ids", "title", "summary", "basis", "context"}
    if set(amendment) - allowed:
        _fail("Amendment contains undeclared or structural fields", code="semantic.structural-override")
    for field in ("nodes", "relations", "remove_node_ids", "remove_relation_ids"):
        if field in amendment and not isinstance(amendment[field], list):
            _fail("Amendment collections must be lists", code="semantic.scope")
    with store_lock(root):
        source = load_source(root, identity)
        if source is None:
            _fail("Selected semantic model does not exist", code="semantic.not-found")
        if source["digest"] != expected_digest.removeprefix("sha256:"):
            _fail("Amendment source changed", code="semantic.source-changed")
        if source["manifest"]["schema_version"] != 2:
            _fail("Explicitly migrate the selected v1 model before partition amendments", code="semantic.scope")
        data = copy.deepcopy(source["data"])
        for field, remove in (("nodes", "remove_node_ids"), ("relations", "remove_relation_ids")):
            original = {record["id"]: record for record in data.get(field, [])}
            removals = amendment.get(remove, [])
            incoming = amendment.get(field, [])
            ids = [record.get("id") for record in incoming if isinstance(record, dict)]
            if len(ids) != len(incoming) or any(not isinstance(value, str) for value in ids):
                _fail("Selected amendment records require IDs", code="semantic.scope")
            if len(ids) != len(set(ids)) or len(removals) != len(set(removals)) or set(ids) & set(removals):
                _fail("Selected amendment repeats or contradicts an identity", code="semantic.duplicate-id")
            if set(removals) - original.keys():
                _fail("Selected removal does not exist", code="semantic.not-found")
            for node_id in removals:
                del original[node_id]
            original.update({record["id"]: record for record in incoming})
            if field in data or incoming:
                data[field] = list(original.values())
        data.update({key: value for key, value in amendment.items() if key in {"title", "summary", "basis", "context"}})
        validate_model(root, data)  # Complete references, I/O closure and containment.
        reject_proposed_nodes(amendment.get("nodes", []))
        validate_repository_labels(root, repository_labels(data), retained=repository_labels(source["data"]))
        return publish(root, data, expected_digest=source["digest"], previous=source)


def migrate_model(root: Path, identity: str, *, apply: bool = False, expected_digest: str | None = None) -> dict:
    with store_lock(root):
        source = load_source(root, identity)
        if source is None:
            _fail("Selected semantic model does not exist", code="semantic.not-found")
        if source["manifest"]["schema_version"] != 1:
            _fail("Selected migration requires a historical v1 model", code="semantic.scope")
        if apply and (not expected_digest or expected_digest.removeprefix("sha256:") != source["digest"]):
            _fail("Migration apply requires the exact dry-run source digest", code="semantic.source-changed")
        manifest, contents = partition_model(source["data"])
        for relative, raw in contents.items():
            from semantic_store import checked_path
            path = checked_path(root, relative)
            if path.exists() and path.read_bytes() != raw:
                _fail("Migration immutable destination collision", code="semantic.source-changed")
        if not apply:
            return {"operation": "migrate-semantic-model", "identity": identity, "write_effect": "none",
                    "source_digest": source["digest"], "target_digest": digest(encode(manifest)),
                    "partition_count": len(contents), "maximum_partition_bytes": max(map(len, contents.values())),
                    "node_count": len(source["data"]["nodes"]), "relation_count": len(source["data"].get("relations", []))}
        return publish(root, source["data"], expected_digest=source["digest"])


def cmd_amend_semantic_model(args):
    result = amend_model(resolve_workspace_root(args), args.id, read_yaml_mapping(Path(args.content_file)), args.expected_digest)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def cmd_migrate_semantic_model(args):
    result = migrate_model(resolve_workspace_root(args), args.id, apply=args.apply, expected_digest=args.expected_digest)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def cmd_index_semantic_model(args):
    from semantic_index import ensure_model_index, index_path
    root = resolve_workspace_root(args)
    with ensure_model_index(root, args.id, rebuild=args.rebuild) as connection:
        row = connection.execute("SELECT generation FROM sources WHERE source_id=?", (args.id,)).fetchone()
        result = {"identity": args.id, "generation": row["generation"], "index_effect": "ready", "path": str(index_path(root))}
    print(json.dumps(result, sort_keys=True))
