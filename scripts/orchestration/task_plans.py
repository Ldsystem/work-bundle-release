"""Compact retained lightweight plans; semantic decisions stay with callers."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import sys
from typing import Any
from uuid import uuid4

from artifact_store import (
    ArtifactError, _fail, _scan_candidates, _validated_bindings, canonical_artifact_path, family_policy,
    load_catalog, parse_markdown_artifact, read_artifact, read_markdown_artifact,
    rebuild_index, validate_artifact, write_artifact,
)
from bounded_closure import require_orchestration_admission, resolve_working_workspace
from core import _infrastructure, now_date, resolve_workspace_root
from planning import located


CATALOG = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/artifact-family-catalog-v13.yaml"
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


def read_task_plan(args: argparse.Namespace, identity: str | None = None) -> dict[str, Any]:
    root = resolve_workspace_root(args)
    record = located(root, FAMILY, identity or args.id, catalog=CATALOG)
    if record is None:
        _fail("Task plan not found at canonical location", code="task-plan.missing")
    # Optional relationships are not locator namespaces. Derive the declared
    # binding through the shared validator after canonical admission.
    record["validated_bindings"] = _validated_bindings(
        family_policy(load_catalog(CATALOG), FAMILY), record["data"], None,
        derive_from_data=True,
    )
    return record


def _semantic_input(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    data, body = parse_markdown_artifact(text, source=str(path)) if text.startswith("---\n") else ({}, text)
    overrides = sorted(STRUCTURAL_FIELDS.intersection(data))
    if overrides:
        _fail("Task plan semantic input contains structural field override: " + ", ".join(overrides),
              code="task-plan.structural-override")
    return data, body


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
    authority = resolve_working_workspace(root)
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=args.id)
    identity = args.id or f"task-plan-{now_date().replace('-', '')}-{uuid4().hex[:8]}"
    policy = family_policy(load_catalog(CATALOG), FAMILY)
    anchors = {"workspace_root": root}
    semantic, body = _semantic_input(Path(args.content_file))
    source_spec_id = getattr(args, "source_spec_id", None)
    bindings = {"source_spec": source_spec_id} if source_spec_id is not None else {}
    path = canonical_artifact_path(policy, anchors, identity=identity, state="active", bindings=bindings)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = read_markdown_artifact(path)[0]
        except ArtifactError:
            pass  # The shared writer still checks target identity and binding conflicts.
    today = now_date()
    project = _infrastructure.load_workspace_metadata(root)["workspace"]["slug"]
    data = {
        "outcome": None, **semantic, "artifact_type": FAMILY, "schema_version": 1,
        "id": identity, "project": project, "title": args.title,
        "source_spec_id": source_spec_id, "status": args.status,
        "date_created": _creation_date(existing, today), "last_updated": today,
    }
    validate_artifact(policy, data, catalog_path=CATALOG, bindings=bindings)
    if source_spec_id is not None:
        source = source_specification(root, source_spec_id)
        if source["data"]["project"] != project:
            _fail("Task plan source specification belongs to another project", code="relationship.project-mismatch")
    return write_artifact(CATALOG, FAMILY, anchors, data, state="active", bindings=bindings, body=body)


def cmd_write_task_plan(args: argparse.Namespace) -> None:
    print(json.dumps(write_task_plan(args), ensure_ascii=False, sort_keys=True))


def cmd_read_task_plan(args: argparse.Namespace) -> None:
    print(json.dumps(read_task_plan(args), ensure_ascii=False, sort_keys=True))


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
        rows.append({**{field: record["data"][field] for field in policy["index"]["projection"]},
                     "family": FAMILY, "schema": record["schema"], "schema_version": 1,
                     "path": record["path"], "state": record["state"]})
    return sorted(rows, key=lambda row: row["id"])


def cmd_list_task_plans(args: argparse.Namespace) -> None:
    for row in index_task_plans(args):
        if (not args.status or row["status"] == args.status) and (not args.state or row["state"] == args.state):
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))
