"""Optional planning records; supplied decisions, shared artifact mechanics."""
from __future__ import annotations

import argparse
import copy
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any, Mapping
from uuid import uuid4

from artifact_store import (
    ArtifactError, _fail, _scan_candidates, _validated_bindings, canonical_artifact_path, family_policy,
    load_catalog, read_artifact, read_markdown_artifact, read_yaml_mapping, rebuild_index,
    transition_artifact, write_artifact,
)
# Keep cross-family readers usable from the knowledge CLI, whose sibling is
# also called core.py. Do not replace its live module binding.
_core_spec = importlib.util.spec_from_file_location("_planning_orchestration_core", Path(__file__).with_name("core.py"))
_core = importlib.util.module_from_spec(_core_spec)
_core_spec.loader.exec_module(_core)
_infrastructure, now_date, resolve_workspace_root = _core._infrastructure, _core.now_date, _core.resolve_workspace_root

CATALOG = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/artifact-family-catalog-v13.yaml"
FAMILIES = ("agenda", "sprint")
STRUCTURAL_FIELDS = {"artifact_type", "schema_version", "id", "workspace_id", "date_created", "last_updated"}


def workspace_identity(root: Path) -> str:
    return str(_infrastructure.load_workspace_metadata(root)["workspace"]["id"])


def validate_workspace(root: Path, data: Mapping[str, Any]) -> None:
    if data["workspace_id"] != workspace_identity(root):
        _fail("Planning record belongs to another workspace", code="planning.workspace")


def validate_structure(data: Mapping[str, Any]) -> None:
    if data["last_updated"] < data["date_created"]:
        _fail("Planning update date precedes creation", code="planning.dates")
    if data["artifact_type"] == "sprint":
        if data.get("start_date") and data.get("end_date") and data["end_date"] < data["start_date"]:
            _fail("Sprint end date precedes start date", code="planning.dates")
        refs = data["members"]
        keys = [(ref["type"], ref["id"], tuple(sorted(ref.get("bindings", {}).items()))) for ref in refs]
        if len(keys) != len(set(keys)):
            _fail("Duplicate sprint member identity", code="planning.member-duplicate")


def located(root: Path, family: str, identity: str, *, catalog: Path = CATALOG,
            bindings: Mapping[str, str] | None = None) -> dict[str, Any] | None:
    policy = family_policy(load_catalog(catalog), family)
    anchors = {"workspace_root": root}
    paths = [(state, canonical_artifact_path(policy, anchors, identity=identity, state=state, bindings=bindings))
             for state in policy["lifecycle"]["states"]]
    present = [(state, path) for state, path in paths if path.exists()]
    if len(present) > 1:
        _fail("Canonical identity exists in multiple lifecycle locations", code="identity.duplicate")
    if not present:
        return None
    state, _path = present[0]
    non_locator = {item["name"] for item in policy["relationships"]["bindings"]
                   if item["required"] and item["name"] not in policy["locator"]["variables"]}
    if non_locator - (bindings or {}).keys():
        # A reference supplies its locator namespace. Derive other required
        # relationships only from the canonical record, then revalidate it.
        data = read_yaml_mapping(_path) if policy["representation"] == "yaml" else read_markdown_artifact(_path)[0]
        bindings = _validated_bindings(policy, data, bindings, derive_from_data=True)
    return read_artifact(catalog, family, anchors, identity=identity, state=state, bindings=bindings)


@contextmanager
def knowledge_reference_owner():
    # The two CLI families have historical absolute sibling imports. Follow the
    # existing cross-area loader pattern, restoring the caller's modules/path.
    # No index/model startup and no second note-validator implementation.
    directory = Path(__file__).resolve().parents[1] / "keep-summarizing"
    names = ("core", "indexes", "references", "transactions", "migration")
    prior = {name: sys.modules.get(name) for name in names}
    prior_path = sys.path[:]
    try:
        sys.path.insert(0, str(directory))
        for name in names:
            sys.modules.pop(name, None)
        owner = importlib.import_module("references")
        yield owner
    finally:
        sys.path[:] = prior_path
        for name, module in prior.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def _note_reference(root: Path, reference: Mapping[str, Any]) -> dict[str, Any]:
    with knowledge_reference_owner() as owner:
        return owner.resolve_reference(root / ".work-bundle/knowledge", dict(reference), catalog_path=CATALOG)


def observe_reference(root: Path, reference: Mapping[str, Any], *,
                      prospective: Mapping[tuple[str, str], Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Resolve literal same-workspace identities, not meaning or completion."""
    result = {"type": reference["type"], "id": reference["id"]}
    if reference["type"] == "source_note":
        return _note_reference(root, reference)
    try:
        key = (reference["type"], reference["id"])
        if prospective and key in prospective:
            target = prospective[key]
            policy = family_policy(load_catalog(CATALOG), reference["type"])
            bindings = reference.get("bindings", {})
            namespace = set(policy["locator"]["variables"]) - {"state", "id"}
            if not isinstance(bindings, dict) or not namespace <= bindings.keys():
                _fail("Missing or invalid reference namespace bindings", code="binding.mismatch")
            _validated_bindings(policy, target, bindings, derive_from_data=True)
            validate_workspace(root, target)
            return {**result, "status": "resolved", "code": None, "prospective": True}
        record = located(root, reference["type"], reference["id"], bindings=reference.get("bindings"))
        if record is None:
            return {**result, "status": "missing", "code": "planning.reference-missing"}
        return {**result, "status": "resolved", "code": None,
                "resolved": {"path": record["path"], "state": record["state"]}}
    except (OSError, SystemExit) as exc:
        diagnostic = getattr(exc, "diagnostic", None) or {}
        return {**result, "status": "ambiguous" if diagnostic.get("code") == "identity.duplicate" else "invalid",
                "code": diagnostic.get("code", "planning.reference-invalid")}


def reference_observations(root: Path, data: Mapping[str, Any], *,
                           prospective: Mapping[tuple[str, str], Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    field = "links" if data["artifact_type"] == "agenda" else "members"
    return [observe_reference(root, ref, prospective=prospective) for ref in data[field]]


def validate_write(root: Path, data: Mapping[str, Any], *, target: Path,
                   expected_digest: str | None = None,
                   prospective: Mapping[tuple[str, str], Mapping[str, Any]] | None = None) -> None:
    validate_workspace(root, data)
    old = located(root, data["artifact_type"], data["id"])
    if old is None:
        if expected_digest is not None:
            _fail("Expected digest supplied for an absent planning record", code="planning.stale-digest")
    else:
        if old["state"] != "active" or Path(old["path"]) != target:
            _fail("Archived planning records are not writable", code="planning.archived")
        if expected_digest != old["digest"]:
            _fail("Expected digest differs from current canonical bytes", code="planning.stale-digest")
        if data["date_created"] != old["data"]["date_created"]:
            _fail("Creation date is immutable", code="planning.structural")
    observations = reference_observations(root, data, prospective=prospective)
    invalid = [item for item in observations if item["status"] != "resolved"]
    if invalid:
        raise ArtifactError("Declared planning reference does not resolve", [
            {"code": item["code"], "type": item["type"], "id": item["id"]} for item in invalid])


def validate_archive(root: Path, data: Mapping[str, Any], source: Path, expected_digest: str | None) -> None:
    validate_workspace(root, data)
    if expected_digest != hashlib.sha256(source.read_bytes()).hexdigest():
        _fail("Expected digest differs from current canonical bytes", code="planning.stale-digest")
    terminal = {"resolved", "dismissed"} if data["artifact_type"] == "agenda" else {"closed"}
    if data["status"] not in terminal:
        _fail("Archive requires caller-declared terminal planning state", code="planning.archive-state")


def require_sprint_enabled(root: Path, *, config_root: Path | None = None) -> dict:
    try:
        return _infrastructure.sprint_policy_module().require_enabled(root, config_root=config_root)
    except _infrastructure.InfrastructureError as exc:
        _fail(exc.code + ": " + str(exc), code=exc.code)


def write_record(root: Path, family: str, semantic: Mapping[str, Any], *,
                 identity: str | None = None, expected_digest: str | None = None,
                 config_root: Path | None = None) -> dict[str, Any]:
    if family == "sprint":
        require_sprint_enabled(root, config_root=config_root)
    overridden = STRUCTURAL_FIELDS & semantic.keys()
    if overridden:
        _fail("Script-owned planning fields cannot be supplied: " + ", ".join(sorted(overridden)), code="planning.structural")
    identity = identity or family + "-" + now_date().replace("-", "") + "-" + uuid4().hex[:12]
    old = located(root, family, identity)
    if family == "agenda" and old is None and not identity.startswith("agenda-"):
        _fail("New agenda authoring requires agenda-* identity; oq IDs belong to selected migration", code="identity.invalid")
    today = now_date()
    data = {**copy.deepcopy(dict(semantic)), "artifact_type": family, "schema_version": 1,
            "id": identity, "workspace_id": workspace_identity(root),
            "date_created": old["data"]["date_created"] if old else today, "last_updated": today}
    return write_artifact(CATALOG, family, {"workspace_root": root}, data, state="active", expected_digest=expected_digest)


def get_record(root: Path, family: str, identity: str) -> dict[str, Any]:
    record = located(root, family, identity)
    if record is None:
        _fail("Planning record not found", code="planning.missing")
    record["references"] = reference_observations(root, record["data"])
    return record


def list_records(root: Path, family: str, *, state: str | None = None, status: str | None = None,
                 kind: str | None = None, tag: str | None = None, member_id: str | None = None,
                 offset: int = 0, limit: int = 100) -> dict[str, Any]:
    if offset < 0 or not 1 <= limit <= 500:
        _fail("Planning pagination requires offset >= 0 and 1 <= limit <= 500", code="planning.pagination")
    policy = family_policy(load_catalog(CATALOG), family)
    candidates = _scan_candidates(CATALOG, policy, {"workspace_root": root}, [state] if state else policy["lifecycle"]["states"])
    diagnostics = [item["diagnostic"] for item in candidates if "diagnostic" in item]
    duplicate_ids = {item["data"]["id"] for item in candidates if item.get("diagnostic", {}).get("code") == "identity.duplicate"}
    identities = []
    for item in candidates:
        if "diagnostic" in item or item["data"]["id"] in duplicate_ids:
            continue
        data = item["data"]
        if ((status and data["status"] != status) or (kind and data.get("kind") != kind)
                or (tag and tag not in data.get("tags", []))
                or (member_id and not any(ref["id"] == member_id for ref in data.get("members", [])))):
            continue
        identities.append(data["id"])
    identities.sort()
    records = [get_record(root, family, identity) for identity in identities[offset:offset + limit]]
    return {"records": records, "total": len(identities), "offset": offset,
            "limit": limit, "diagnostics": diagnostics}


def archive_record(root: Path, family: str, identity: str, expected_digest: str) -> dict[str, Any]:
    record = get_record(root, family, identity)
    if record["state"] == "archived":
        if record["digest"] != expected_digest:
            _fail("Expected digest differs from current canonical bytes", code="planning.stale-digest")
        return {**record, "write_effect": "unchanged"}
    result = transition_artifact(CATALOG, family, {"workspace_root": root}, identity=identity,
                                 current_state="active", target_state="archived", expected_digest=expected_digest)
    result["write_effect"] = "applied"
    try:
        rebuild_index(CATALOG, family, {"workspace_root": root})
        result["index_effect"] = "rebuilt"
    except (OSError, SystemExit) as exc:
        result.update(index_effect="stale", partial_effect=True,
                      index_diagnostics=getattr(exc, "diagnostics", [{"code": "index.io"}]))
    return result


def cmd_sprint_policy(args: argparse.Namespace) -> None:
    print(json.dumps(_infrastructure.sprint_policy_module().effective_policy(
        resolve_workspace_root(args), config_root=getattr(args, "config_root", None)), ensure_ascii=False))


def cmd_write(args: argparse.Namespace) -> None:
    print(json.dumps(write_record(resolve_workspace_root(args), args.planning_family, read_yaml_mapping(Path(args.content_file)),
                                  identity=args.id, expected_digest=args.expected_digest,
                                  config_root=getattr(args, "config_root", None)), ensure_ascii=False))


def cmd_get(args: argparse.Namespace) -> None:
    print(json.dumps(get_record(resolve_workspace_root(args), args.planning_family, args.id), ensure_ascii=False))


def cmd_list(args: argparse.Namespace) -> None:
    print(json.dumps(list_records(resolve_workspace_root(args), args.planning_family, state=args.state,
                                 status=args.status, kind=args.kind, tag=args.tag, member_id=args.member_id,
                                 offset=args.offset, limit=args.limit), ensure_ascii=False))


def cmd_archive(args: argparse.Namespace) -> None:
    print(json.dumps(archive_record(resolve_workspace_root(args), args.planning_family, args.id, args.expected_digest), ensure_ascii=False))


def cmd_index(args: argparse.Namespace) -> None:
    print(json.dumps(rebuild_index(CATALOG, args.planning_family, {"workspace_root": resolve_workspace_root(args)})))
