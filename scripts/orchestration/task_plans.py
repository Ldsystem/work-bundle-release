"""Compact retained lightweight plans; semantic decisions stay with callers."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import sys
from typing import Any, Mapping
from uuid import uuid4

from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH as CATALOG, _fail, _scan_candidates, _validated_bindings,
    artifact_locations, canonical_artifact_path, extract_index_field, family_policy, family_variants,
    load_catalog, parse_markdown_artifact, read_artifact, read_markdown_artifact,
    rebuild_index, transition_artifact, validate_artifact, write_artifact,
)
from bounded_closure import require_orchestration_admission, resolve_working_workspace
from core import _infrastructure, now_date, resolve_workspace_root
from planning import located
from artifact_presentation import retain_fields
from flow_specs import read_source, semantic_input, validate_light


FAMILY = "task-plan"
STATUSES = ("draft", "active", "completed", "stopped", "superseded")
TERMINAL_STATUSES = frozenset({"completed", "stopped", "superseded"})
STRUCTURAL_FIELDS = {
    "artifact_type", "schema_version", "id", "project", "title", "source_spec_id",
    "status", "date_created", "last_updated",
}


def source_specification(root: Path, identity: str) -> dict[str, Any]:
    record = located(root, "specification", identity, catalog=CATALOG)
    if record is None:
        _fail("Task plan source specification is unavailable", code="relationship.unresolved")
    return record


def project_context(root: Path, source_spec_id: str | None) -> str:
    """Derive a child label from its exact parent, never use labels as identity."""
    if source_spec_id is not None:
        return source_specification(root, source_spec_id)["data"]["project"]
    return _infrastructure.load_workspace_metadata(root)["workspace"]["slug"]


def _record_bindings(record: Mapping[str, Any]) -> dict[str, str]:
    return _validated_bindings(
        family_policy(load_catalog(CATALOG), FAMILY),
        record["data"],
        record.get("validated_bindings"),
        derive_from_data=True,
    )


def read_task_plan(args: argparse.Namespace, identity: str | None = None) -> dict[str, Any]:
    root = resolve_workspace_root(args)
    record = located(root, FAMILY, identity or args.id, catalog=CATALOG)
    if record is None:
        _fail("Task plan not found at canonical location", code="task-plan.missing")
    # Optional relationships are not locator namespaces. Derive the declared
    # binding through the shared validator after canonical admission.
    record["validated_bindings"] = _record_bindings(record)
    version = record["data"].get("schema_version")
    if type(version) is int and version >= 2:
        spec_id = record["data"].get("source_spec_id")
        source = located(root, "specification", spec_id, catalog=CATALOG) if spec_id else None
        validate_light(record["data"], source)
    return record


def _semantic_input(path: str | Path) -> tuple[dict[str, Any], str, int]:
    return semantic_input(path, STRUCTURAL_FIELDS, "Task plan", override_code="task-plan.structural-override")


def _creation_date(existing: dict[str, Any], today: str) -> str:
    value = existing.get("date_created")
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return today


def write_task_plan(args: argparse.Namespace) -> dict[str, Any]:
    root = resolve_workspace_root(args)
    identity = args.id or f"task-plan-{now_date().replace('-', '')}-{uuid4().hex[:8]}"
    authority = resolve_working_workspace(root)
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=identity)
    policy = family_policy(load_catalog(CATALOG), FAMILY)
    anchors = {"workspace_root": root}
    semantic, _body, version = _semantic_input(args.content_file)
    source_spec_id = getattr(args, "source_spec_id", None)
    bindings = {"source_spec": source_spec_id} if source_spec_id is not None else {}
    paths = [item for item in artifact_locations(policy, anchors, identity=identity, states=["active"],
                                                       bindings=bindings) if item["path"].exists()]
    if len(paths) > 1:
        _fail("Task plan canonical identity collision", code="identity.duplicate")
    existing: dict[str, Any] = {}
    if paths:
        if paths[0]["policy"]["representation"] != "yaml":
            _fail(
                f"Active Markdown task plan {identity} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
                code="artifact.markdown-retired",
            )
        try:
            existing = read_source(paths[0]["path"], representation=paths[0]["policy"]["representation"])[0]
        except ArtifactError:
            pass  # The shared writer still checks target identity and binding conflicts.
    if existing.get("status") == "superseded":
        _fail("Superseded task plan content cannot be changed", code="task-plan.superseded")
    from outlines import execution_path, specification_association, task_plan_association
    tp_association = task_plan_association(root, identity)
    if tp_association is not None:
        if tp_association["state"] == "archived":
            _fail("Task plan cannot bind to an archived outline specification", code="task-plan.archived-outline")
        if execution_path(tp_association["outline"], tp_association["stage"]) == "full":
            _fail("Lightweight task plan cannot bind to a full outline stage", code="outline.execution-path")
        stage_spec_id = tp_association["stage"].get("specification_id")
        if stage_spec_id is not None and source_spec_id != stage_spec_id:
            _fail("Task plan source_spec_id must match its outline stage specification_id", code="outline.association-mismatch")
    source_spec = None
    if source_spec_id is not None:
        source_spec = source_specification(root, source_spec_id)
        if source_spec["state"] == "archived" and args.status not in TERMINAL_STATUSES:
            _fail("Non-terminal task plan cannot bind to an archived specification", code="task-plan.archived-source")
        association = specification_association(root, source_spec_id)
        if association is not None:
            if association["state"] == "archived":
                _fail("Task plan cannot bind to an archived outline specification", code="task-plan.archived-outline")
            if execution_path(association["outline"], association["stage"]) == "full":
                _fail("Lightweight task plan cannot bind to a full outline stage", code="outline.execution-path")
            if tp_association is not None and (
                tp_association["outline"]["id"] != association["outline"]["id"]
                or tp_association["stage"]["id"] != association["stage"]["id"]
            ):
                _fail("Task plan outline associations contradict each other", code="outline.association-mismatch")
    today = now_date()
    if source_spec is not None:
        if tp_association is not None and source_spec["data"]["project"] != tp_association["outline"]["project"]:
            _fail("Task plan source specification project contradicts its outline project", code="outline.project-mismatch")
        project = source_spec["data"]["project"]
    elif tp_association is not None:
        project = tp_association["outline"]["project"]
    else:
        project = project_context(root, None)
    data = {
        "outcome": None, **retain_fields(existing, semantic), "artifact_type": FAMILY, "schema_version": version,
        "id": identity, "project": project, "title": args.title,
        "source_spec_id": source_spec_id, "status": args.status,
        "date_created": _creation_date(existing, today), "last_updated": today,
    }
    primary_policy = family_variants(policy)[0]
    validate_artifact(primary_policy, data, catalog_path=CATALOG, bindings=bindings)
    validate_light(data, source_spec)
    return write_artifact(CATALOG, FAMILY, anchors, data, state="active", bindings=bindings, body=None)


def cmd_write_task_plan(args: argparse.Namespace) -> None:
    print(json.dumps(write_task_plan(args), ensure_ascii=False, sort_keys=True))


def cmd_read_task_plan(args: argparse.Namespace) -> None:
    from documents import canonical_graph
    record = read_task_plan(args)
    navigation = next(row for row in canonical_graph(args)["artifacts"]
                      if row["family"] == FAMILY and row["path"] == record["path"])
    print(json.dumps({**record, "navigation": navigation}, ensure_ascii=False, sort_keys=True))


def index_task_plans(args: argparse.Namespace) -> list[dict[str, Any]]:
    root = resolve_workspace_root(args)
    anchors = {"workspace_root": root}
    policy = family_policy(load_catalog(CATALOG), FAMILY)
    try:
        rebuild_index(CATALOG, FAMILY, anchors)
    except ArtifactError as error:
        print(json.dumps({"family": FAMILY, "index_effect": "stale",
                          "index_diagnostics": error.diagnostics,
                          "index_diagnostic_count": error.diagnostic_count}, sort_keys=True), file=sys.stderr)
    observations = _scan_candidates(CATALOG, policy, anchors, policy["index"]["source_states"])
    duplicates = {item["data"]["id"] for item in observations
                  if item.get("diagnostic", {}).get("code") == "identity.duplicate" and item.get("data")}
    rows = []
    for item in observations:
        if "diagnostic" in item or item["data"]["id"] in duplicates:
            continue
        record = read_artifact(CATALOG, FAMILY, anchors, identity=item["data"]["id"],
                               state=item["state"], bindings=item["bindings"])
        rows.append({**{field: extract_index_field(record["data"], field) for field in policy["index"]["projection"]},
                     "family": FAMILY, "schema": record["schema"], "schema_version": record["data"]["schema_version"],
                     "path": record["path"], "state": record["state"]})
    return sorted(rows, key=lambda row: row["id"])


def cmd_list_task_plans(args: argparse.Namespace) -> None:
    for row in index_task_plans(args):
        if (not args.status or row["status"] == args.status) and (not args.state or row["state"] == args.state):
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def associated_task_plans(root: Path, specification_id: str, *, states=("active", "archived")) -> list[dict[str, Any]]:
    """Find exact declared consumers, not title/path matches or index rows."""
    policy = family_policy(load_catalog(CATALOG), FAMILY)
    records = []
    for item in _scan_candidates(CATALOG, policy, {"workspace_root": root}, policy["lifecycle"]["states"]):
        if not isinstance(item.get("data"), dict) or item["data"].get("source_spec_id") != specification_id:
            continue
        if "diagnostic" in item:
            raise ArtifactError("Invalid associated task plan", [item["diagnostic"]])
        record = located(root, FAMILY, item["data"]["id"], catalog=CATALOG, bindings=item["bindings"])
        if record["state"] in states:
            records.append(record)
    return records


def preflight_archive(root: Path, record: dict[str, Any], *, group_archive_id: str | None = None) -> None:
    if record["state"] == "archived":
        return
    from outlines import require_archive_allowed
    anchors = {"workspace_root": root}
    require_archive_allowed(anchors, FAMILY, record["data"], group_archive_id=group_archive_id)
    bindings = _record_bindings(record)
    targets = artifact_locations(family_policy(load_catalog(CATALOG), FAMILY), anchors,
                                 identity=record["data"]["id"], states=["archived"],
                                 bindings=bindings)
    if any(item["path"].exists() for item in targets):
        _fail("Task plan archive destination already exists", code="task-plan.archive-destination")


def archive_record(root: Path, record: dict[str, Any]) -> dict[str, Any]:
    bindings = _record_bindings(record)
    preflight_archive(root, record)
    current_state = record["state"]
    result = transition_artifact(CATALOG, FAMILY, {"workspace_root": root},
                                 identity=record["data"]["id"], current_state=current_state,
                                 target_state="archived", bindings=bindings)
    result["archive_effect"] = "already-archived" if current_state == "archived" else "moved"
    try:
        rebuild_index(CATALOG, FAMILY, {"workspace_root": root})
        result["index_effect"] = "rebuilt"
    except (ArtifactError, OSError) as error:
        result.update(index_effect="stale", partial_effect=True,
                      index_diagnostics=getattr(error, "diagnostics", [{"code": "index.io"}]),
                      index_diagnostic_count=getattr(error, "diagnostic_count", 1))
    return result


def cmd_archive_task_plan(args: argparse.Namespace) -> None:
    print(json.dumps(archive_record(resolve_workspace_root(args), read_task_plan(args)),
                     ensure_ascii=False, sort_keys=True))
