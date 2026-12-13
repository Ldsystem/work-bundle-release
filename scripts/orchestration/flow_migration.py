"""Explicit, selected Markdown-to-YAML conversion with caller-authored meaning."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH as CATALOG, _fail, _scan_candidates, artifact_locations,
    canonical_artifact_path, family_policy, family_variants, load_catalog, read_yaml_input,
    rebuild_index, serialize_artifact, validate_artifact, write_artifact,
)
from bounded_closure import require_orchestration_admission, resolve_working_workspace
from core import now_date, resolve_workspace_root
from flow_specs import read_source, source_records, validate_light, validate_specification
from planning import located


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pins(root: Path, family: str, identity: str, data: Mapping[str, Any]) -> None:
    if data.get("status") == "superseded" or (family == "task-plan" and data.get("status") != "draft"):
        _fail("Selected record has a retained terminal or started disposition", code="conversion.pinned")
    if family == "outline-specification":
        return
    specification = identity if family == "specification" else data.get("source_spec_id")
    if specification is None:
        return  # A standalone light plan has no specification/stage binding.

    def unrelated_binding(record, field, *, nullable=False):
        if not isinstance(record, Mapping) or field not in record:
            return False
        value = record[field]
        return (nullable and value is None) or (isinstance(value, str)
            and re.fullmatch(r"spec-[a-z0-9][a-z0-9-]*", value) is not None and value != specification)

    anchors = {"workspace_root": root}
    consumers = ("root-plan", "task-plan", "outline-specification") if family == "specification" else ("outline-specification",)
    for other in consumers:
        policy = family_policy(load_catalog(CATALOG), other)
        for observation in _scan_candidates(CATALOG, policy, anchors, policy["lifecycle"]["states"]):
            candidate = observation.get("data")
            if other == "outline-specification":
                stages = candidate.get("stages") if isinstance(candidate, Mapping) else None
                unrelated = isinstance(stages, list) and all(
                    unrelated_binding(stage, "specification_id", nullable=True) for stage in stages)
            else:
                unrelated = unrelated_binding(candidate, "source_spec_id", nullable=other == "task-plan")
            if unrelated:
                continue
            if "diagnostic" in observation:
                raise ArtifactError("Potential source consumer is unavailable for pin inspection", [{
                    "code": "conversion.reference-unavailable", "path": str(observation["path"]), "family": other}])
            if other in {"root-plan", "task-plan"}:
                _fail("Selected specification is retained by a declared consumer", code="conversion.pinned")
            for stage in candidate["stages"]:
                if stage["specification_id"] == specification and stage["closure"] is not None:
                    _fail("Selected record belongs to a settled retained stage", code="conversion.pinned")


def _prepare(root: Path, item: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {"family", "id", "source_sha256", "semantic", "obligation_mapping"}
    if set(item) - allowed or not {"family", "id", "source_sha256", "semantic"} <= set(item):
        _fail("Conversion requires family, id, source_sha256, semantic and obligation_mapping", code="conversion.input")
    family, identity = item["family"], item["id"]
    if family not in {"specification", "task-plan", "outline-specification"} or not isinstance(item["semantic"], dict):
        _fail("Unsupported selected conversion payload", code="conversion.input")
    if family in {"specification", "task-plan"} and "obligation_mapping" not in item:
        _fail("Conversion requires family, id, source_sha256, semantic and obligation_mapping", code="conversion.input")
    obligation_mapping = item.get("obligation_mapping", {})
    if not isinstance(obligation_mapping, dict):
        _fail("Unsupported selected conversion payload", code="conversion.input")
    if not isinstance(item["source_sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", item["source_sha256"]) is None:
        _fail("Conversion requires an exact source SHA256", code="conversion.input")
    policy = family_policy(load_catalog(CATALOG), family)
    primary = family_variants(policy)[0]
    legacy, = [variant for variant in family_variants(policy) if variant["representation"] == "markdown-front-matter"]
    anchors = {"workspace_root": root}
    source = canonical_artifact_path(legacy, anchors, identity=identity, state="active")
    destination = canonical_artifact_path(primary, anchors, identity=identity, state="active")
    backup = source.with_name("." + source.name + "." + item["source_sha256"] + ".flow-backup")
    recovery = backup.exists() or backup.is_symlink()
    if recovery and (backup.is_symlink() or source.exists()):
        _fail("Conversion recovery source collides with a current record", code="conversion.recovery-conflict")
    if recovery:
        if any(location["path"].exists() and location["path"] != destination for location in
               artifact_locations(policy, anchors, identity=identity)):
            _fail("Conversion recovery has a competing canonical record", code="conversion.recovery-conflict")
        data, body = read_source(backup, representation="markdown-front-matter")
        validate_artifact(legacy, data, catalog_path=CATALOG, derive_bindings=True)
        if data["id"] != identity:
            _fail("Recovery source identity differs", code="conversion.recovery-conflict")
        original = backup
    else:
        record = located(root, family, identity, catalog=CATALOG)
        if record is None or record["state"] != "active" or record["representation"] != "markdown-front-matter":
            _fail("Selected conversion requires one active supported Markdown record", code="conversion.source")
        data, body, original = record["data"], record["body"], Path(record["path"])
        if original != source:
            _fail("Selected conversion source differs from its declared location", code="conversion.source")
    if _digest(original) != item["source_sha256"]:
        _fail("Selected conversion source changed", code="conversion.source-changed")
    from outlines import STRUCTURAL_INPUT_FIELDS as OUTLINE_STRUCTURAL_FIELDS, validate_outline_write
    from specs import STRUCTURAL_INPUT_FIELDS as SPEC_STRUCTURAL_FIELDS
    from task_plans import STRUCTURAL_FIELDS as TASK_PLAN_STRUCTURAL_FIELDS
    fields = (
        SPEC_STRUCTURAL_FIELDS if family == "specification"
        else TASK_PLAN_STRUCTURAL_FIELDS if family == "task-plan"
        else OUTLINE_STRUCTURAL_FIELDS
    )
    if set(item["semantic"]) & fields:
        _fail("Conversion semantic mapping overrides structural metadata", code="conversion.structural")
    target_version = 4 if family == "outline-specification" else 3
    candidate = {**data, **item["semantic"], "schema_version": target_version,
                 "status": "draft", "last_updated": now_date()}
    if family == "outline-specification":
        if "stages" not in item["semantic"] and isinstance(candidate.get("stages"), list):
            normalized_stages = []
            for stage in candidate["stages"]:
                st = dict(stage)
                if "execution_path" not in st:
                    st["execution_path"] = "full" if st.get("disposition") in {"selected", "accepted"} else None
                normalized_stages.append(st)
            candidate["stages"] = normalized_stages
        if data.get("schema_version") == 1:
            stages_by_id = {row["id"]: row for row in candidate.get("stages", []) if isinstance(row, Mapping) and "id" in row}
            for old in data.get("stages", []):
                if old.get("disposition") != "accepted":
                    continue
                current = stages_by_id.get(old["id"], {})
                if (any(current.get(key) != old.get(key) for key in ("specification_id", "closure", "disposition"))
                        or current.get("execution_path") != "full"):
                    _fail("Outline upgrade must preserve accepted full associations", code="outline.upgrade-association")
    if recovery and destination.exists():
        published = located(root, family, identity, catalog=CATALOG)
        if published is None or published["representation"] != "yaml" or published["state"] != "active":
            _fail("Conversion recovery target is not canonical YAML", code="conversion.recovery-conflict")
        # The already-persisted native timestamp is authoritative for recovery;
        # the supplied semantic mapping is still compared in full below.
        candidate["last_updated"] = published["data"]["last_updated"]
    bindings = {"source_spec": candidate["source_spec_id"]} if family == "task-plan" and candidate.get("source_spec_id") else {}
    validate_artifact(primary, candidate, catalog_path=CATALOG, bindings=bindings)
    if family == "specification":
        validate_specification(candidate)
        previous, current = source_records(data, body), source_records(candidate)
        if obligation_mapping != {key: key for key in previous} or any(current.get(key) != value for key, value in previous.items()):
            _fail("Conversion must preserve every supported obligation ID and full text", code="conversion.obligations")
    elif family == "task-plan":
        if obligation_mapping:
            _fail("Light steps consume source obligations; they define no specification aliases", code="conversion.obligations")
        specification = located(root, "specification", candidate["source_spec_id"], catalog=CATALOG) if candidate.get("source_spec_id") else None
        if candidate.get("source_spec_id") and specification is None:
            _fail("Conversion source specification is unavailable", code="conversion.source")
        validate_light(candidate, specification)
    else:
        if obligation_mapping:
            _fail("Outline conversion does not accept specification obligation mappings", code="conversion.obligations")
        validate_outline_write(anchors, candidate, exclude_paths={destination, original})
    selected = primary
    content = serialize_artifact(selected, candidate)
    # Validate presentation/core effects while the original remains canonical.
    from artifact_presentation import validate_write
    validate_write(CATALOG, selected, anchors, candidate, "active", bindings, destination)
    if destination.exists() and (not recovery or destination.read_bytes() != content):
        _fail("Conversion destination collision", code="conversion.destination")
    if not (recovery and destination.exists()):
        _pins(root, family, identity, data)
    return {"item": item, "data": candidate, "original_data": data, "source": source,
            "destination": destination, "backup": backup, "recovery": recovery,
            "bindings": bindings, "content": content}


def _apply(root: Path, prepared: Mapping[str, Any]) -> dict[str, Any]:
    item = prepared["item"]
    source, target, backup = prepared["source"], prepared["destination"], prepared["backup"]
    if prepared["recovery"] and target.exists():
        if target.read_bytes() != prepared["content"] or _digest(backup) != item["source_sha256"]:
            _fail("Conversion recovery bytes changed", code="conversion.recovery-conflict")
        backup.unlink()
        try:
            rebuild_index(CATALOG, item["family"], {"workspace_root": root})
            return {"status": "converted", "write_effect": "already-applied", "index_effect": "rebuilt"}
        except (OSError, SystemExit) as error:
            return {"status": "converted", "write_effect": "already-applied", "index_effect": "stale",
                    "index_diagnostics": getattr(error, "diagnostics", [{"code": "index.io"}])}
    if prepared["recovery"]:
        if source.exists() or target.exists() or _digest(backup) != item["source_sha256"]:
            _fail("Conversion recovery bytes changed", code="conversion.recovery-conflict")
        os.replace(backup, source)
    _pins(root, item["family"], item["id"], prepared["original_data"])
    if _digest(source) != item["source_sha256"] or target.exists() or backup.exists():
        _fail("Conversion inputs changed before mutation", code="conversion.source-changed")
    os.replace(source, backup)
    try:
        result = write_artifact(CATALOG, item["family"], {"workspace_root": root}, prepared["data"],
                                state="active", bindings=prepared["bindings"])
    except (Exception, SystemExit):
        if not target.exists():
            os.replace(backup, source)
        # An applied/unknown target retains its exact recovery source; never replay.
        raise
    backup.unlink()
    return {**result, "status": "converted"}


def convert_selected(root: Path, request: Mapping[str, Any], *, apply: bool = False) -> dict[str, Any]:
    if (set(request) != {"items"} or not isinstance(request["items"], list) or not request["items"]
            or any(not isinstance(item, Mapping) for item in request["items"])):
        _fail("Selected conversion requires a non-empty items list", code="conversion.input")
    prepared, rows, seen = [], [], set()
    for item in request["items"]:
        row = {"family": item.get("family"), "id": item.get("id"), "write_effect": "none", "index_effect": "not-requested"}
        rows.append(row)
        try:
            if not isinstance(item.get("family"), str) or not isinstance(item.get("id"), str):
                _fail("Selected family and identity must be strings", code="conversion.input")
            key = (item.get("family"), item.get("id"))
            if key in seen:
                _fail("Duplicate selected conversion identity", code="conversion.input")
            seen.add(key)
            entry = _prepare(root, item)
            prepared.append(entry)
            row.update(status="ready", recovery_required=entry["recovery"])
        except (OSError, SystemExit, ValueError) as error:
            row.update(status="blocked", diagnostic=getattr(error, "diagnostic", {"code": "conversion.input"}))
    if any(row["status"] == "blocked" for row in rows) or not apply:
        return {"command": "convert-flow-artifacts", "dry_run": not apply, "items": rows}
    authority = resolve_working_workspace(root)
    for entry, row in zip(prepared, rows):
        try:
            if authority is not None:
                require_orchestration_admission(authority, operation="ordinary_new", flow_id=entry["item"]["id"])
            row.update(_apply(root, entry))
        except (Exception, SystemExit) as error:
            applied = entry["destination"].exists()
            row.update(status="partial" if applied else "blocked", write_effect="applied" if applied else "rejected",
                       diagnostic=getattr(error, "diagnostic", {"code": "conversion.interrupted"}))
            if entry["backup"].exists():
                row["recovery_source"] = str(entry["backup"])
            break
    return {"command": "convert-flow-artifacts", "dry_run": False, "items": rows}


def cmd_convert_flow_artifacts(args) -> None:
    request = read_yaml_input(args.input_file)
    result = convert_selected(resolve_workspace_root(args), request, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if any(row["status"] in {"blocked", "partial"} for row in result["items"]):
        raise SystemExit(1)
