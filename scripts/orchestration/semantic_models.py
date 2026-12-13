"""Workspace-anchored authored semantic models, without orchestration lifecycle."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping
from uuid import uuid4

from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH as CATALOG, _fail, _scan_candidates, canonical_artifact_path,
    extract_index_field, family_policy, load_catalog, read_yaml_input, _check_target_conflicts,
)
from artifact_presentation import validate_repository_labels
from core import _infrastructure, now_date, resolve_workspace_root
from flow_specs import validate_graph
from planning import located

FAMILY = "semantic-model"
STRUCTURAL_FIELDS = frozenset({"artifact_type", "schema_version", "id", "workspace_id"})


def workspace_identity(root: Path) -> str:
    return str(_infrastructure.load_workspace_metadata(root)["workspace"]["id"])


def model_policy() -> dict[str, Any]:
    return family_policy(load_catalog(CATALOG), FAMILY)


def model_path(root: Path, identity: str) -> Path:
    return canonical_artifact_path(model_policy(), {"workspace_root": root}, identity=identity, state="current")


def repository_labels(data: Mapping[str, Any]) -> set[str]:
    return (set(data.get("basis", {}).get("repository_ids", []))
            | {identity for node in data.get("nodes", []) for identity in node["repository_ids"]})


def reject_proposed_nodes(nodes: Iterable[Mapping[str, Any]]) -> None:
    """Refuse proposed node state on workspace semantic-model writes while leaving released read schemas intact."""
    if any(isinstance(node, Mapping) and node.get("semantic_state") == "proposed" for node in nodes):
        _fail(
            "Workspace semantic models describe current authored architecture and cannot persist semantic_state=proposed; use specification business_flow for proposed target overlays",
            code="semantic.scope",
        )


def validate_model(root: Path, data: Mapping[str, Any]) -> dict[str, Any]:
    from semantic_store import validate_schema
    version = data.get("schema_version")
    if version == 1:
        validate_schema("semantic-model-v1", data)
    else:
        validate_schema("semantic-model-v2", data)
    if data["workspace_id"] != workspace_identity(root):
        _fail("Semantic model belongs to another workspace", code="semantic.workspace")
    return validate_graph(data) if version == 1 else {}


def read_model_record(root: Path, identity: str) -> dict[str, Any] | None:
    from semantic_store import load_source, store_lock
    with store_lock(root, shared=True):
        record = located(root, FAMILY, identity, catalog=CATALOG)
        if record is not None:
            source = load_source(root, identity)
            record.update(data=source["data"], manifest=source["manifest"], graph=source["graph"])
        return record


def write_semantic_model(args) -> dict[str, Any]:
    root = resolve_workspace_root(args)
    semantic = read_yaml_input(args.content_file)
    if STRUCTURAL_FIELDS & semantic.keys():
        _fail("Semantic model input overrides script-owned structural fields", code="semantic.structural-override")
    identity = args.id or f"model-{now_date().replace('-', '')}-{uuid4().hex[:8]}"
    data = {**semantic, "artifact_type": FAMILY, "schema_version": 1,
            "id": identity, "workspace_id": workspace_identity(root)}
    validate_model(root, data)
    reject_proposed_nodes(data.get("nodes", []))
    try:
        previous = read_model_record(root, identity)
    except ArtifactError as error:
        if error.diagnostic.get("code") == "semantic.workspace":
            raise
        previous = None  # The shared store still guards collisions during malformed-target repair.
    validate_repository_labels(root, repository_labels(data),
                               retained=repository_labels(previous["data"]) if previous else set())
    from semantic_store import digest, store_lock, load_source, publish
    with store_lock(root):
        try:
            current = load_source(root, identity)
        except ArtifactError as error:
            if error.diagnostic.get("code") == "semantic.workspace":
                raise
            if error.diagnostic.get("code") in {"semantic.source-changed", "semantic.source-invalid", "semantic.item-too-large"}:
                raise
            # Preserve the established malformed-target repair/collision boundary, publishing canonical v2.
            target_path = model_path(root, identity)
            _check_target_conflicts(CATALOG, model_policy(), {"workspace_root": root}, target_path, identity, {})
            malformed_digest = digest(target_path.read_bytes()) if target_path.is_file() else None
            return publish(root, data, expected_digest=malformed_digest, previous=None)
        if current and current["manifest"]["schema_version"] == 1:
            _fail(
                f"Historical semantic-model-v1 record {identity} cannot be rewritten in place; migrate it via orch.py migrate-semantic-model first",
                code="semantic.migration-required",
            )
        return publish(root, data, expected_digest=current["digest"] if current else None, previous=current)


def list_semantic_models(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Observational discovery in this one declared family; never rebuild an index."""
    rows, diagnostics = [], []
    policy = model_policy()
    for item in _scan_candidates(CATALOG, policy, {"workspace_root": root}, ["current"]):
        if "diagnostic" in item:
            diagnostics.append(item["diagnostic"])
            continue
        try:
            data = item["data"]
            validate_model(root, data)
            rows.append({**{field: extract_index_field(data, field) for field in policy["index"]["projection"]},
                         "schema": item["schema"], "path": str(item["path"])})
        except (ArtifactError, OSError) as error:
            diagnostics.append({**(getattr(error, "diagnostic", None) or {"code": "read.io"}),
                                "path": str(item["path"]), "family": FAMILY})
    return sorted(rows, key=lambda row: row["id"]), diagnostics


def cmd_write_semantic_model(args) -> None:
    print(json.dumps(write_semantic_model(args), ensure_ascii=False, sort_keys=True))


def cmd_list_semantic_models(args) -> None:
    import sys
    rows, diagnostics = list_semantic_models(resolve_workspace_root(args))
    for row in rows:
        print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    if diagnostics:
        print(json.dumps({"family": FAMILY, "diagnostics": diagnostics}, sort_keys=True), file=sys.stderr)
        raise SystemExit(1)
