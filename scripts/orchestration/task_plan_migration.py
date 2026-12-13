"""Bounded registered-fleet observation and caller-classified task-plan transfer.

No semantic classifier, registry repair, rollback store or migration ledger.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import tempfile
from typing import Any

import jsonschema
import yaml

from artifact_store import (
    _artifact_validator, _check_target_conflicts, canonical_artifact_path, family_policy,
    family_variants, load_catalog, parse_yaml_mapping, read_yaml_input, rebuild_index,
    serialize_artifact, validate_artifact,
)
from core import _infrastructure
import task_plans


LEGACY_ROOT = Path(".work-bundle/runtime/dev-plans")
SCHEMA = task_plans.CATALOG.with_name("task-plan-migration-v2.schema.json")


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _native_text(value: str) -> str:
    # Model Path.read_text() at the existing native writer's input boundary.
    with io.StringIO(value, newline=None) as stream:
        return stream.read()


def _normalize_native_text(value: Any) -> Any:
    if isinstance(value, str):
        return _native_text(value)
    if isinstance(value, dict):
        return {key: _normalize_native_text(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_normalize_native_text(child) for child in value]
    return value


def _safe_path(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != relative or "\\" in relative:
        raise ValueError("migration.unsafe-path")
    nominal = root / path
    if nominal.resolve() != nominal:
        raise ValueError("migration.linked-path")
    return nominal


def source_path(root: Path, relative: str) -> Path:
    path = Path(relative)
    if path.parent not in {LEGACY_ROOT, LEGACY_ROOT / "archived"} or path.suffix != ".md":
        raise ValueError("migration.source-scope")
    return _safe_path(root, relative)


def discover(config_root: str | Path | None) -> dict[str, Any]:
    """Account every current registry entry; inspect only admitted legacy roots."""
    registry = _infrastructure.load_project_registry(config_root=config_root)
    if registry.get("registry_schema_version") != 1:
        raise ValueError("migration.registry-version")
    registrations, workspaces, candidates = [], {}, []
    entries = [("device_bindings/" + identity, identity, binding.get("workspace_root"))
               for identity, binding in sorted(registry["device_bindings"].items())]
    for index, entry in enumerate(registry["projects"]):
        raw = entry.get("workspace_root")
        if not raw and entry.get("work_bundle_root"):
            legacy = Path(entry["work_bundle_root"]).expanduser()
            raw = str(legacy.parent if legacy.name == ".work-bundle" else legacy)
        entries.append(("projects/" + str(index), None, raw))
    for registration, identity, raw in entries:
        row = {"registration": registration, "workspace_id": identity, "workspace_root": raw,
               "status": "blocked"}
        registrations.append(row)
        try:
            if not isinstance(raw, str) or not Path(raw).expanduser().is_absolute():
                raise ValueError("migration.registration-unbound")
            nominal = Path(raw).expanduser()
            if nominal.resolve() != nominal:
                raise ValueError("migration.registration-linked")
            root = nominal.resolve()
            _safe_path(root, ".work-bundle/project.yaml")
            context = _infrastructure.resolve_workspace_context(workspace_root=root, config_root=config_root)
            metadata = _infrastructure.load_workspace_metadata(root)
            if metadata["metadata_version"] != 4 or identity is not None and context.workspace_id != identity:
                raise ValueError("migration.registration-identity")
            row.update(workspace_root=str(root), workspace_id=context.workspace_id)
            key = (context.workspace_id, str(root))
            if key in workspaces:
                row.update(status="alias", alias_of=workspaces[key]["registration"])
            else:
                row["status"] = "admitted"
                workspaces[key] = row
        except (OSError, ValueError, RuntimeError) as error:
            row["code"] = getattr(error, "code", str(error))
    for row in workspaces.values():
        root = Path(row["workspace_root"])
        for relative in (LEGACY_ROOT, LEGACY_ROOT / "archived"):
            try:
                directory = _safe_path(root, relative.as_posix())
                if not directory.exists():
                    continue
                if not directory.is_dir():
                    raise ValueError("migration.source-directory")
                for nominal in sorted(directory.glob("*.md")):
                    candidate = {"workspace_id": row["workspace_id"], "workspace_root": str(root),
                                 "path": nominal.relative_to(root).as_posix(), "status": "blocked",
                                 "code": "migration.unclassified"}
                    candidates.append(candidate)
                    try:
                        path = source_path(root, candidate["path"])
                        if not path.is_file():
                            raise ValueError("migration.source-not-file")
                        content = path.read_bytes()
                        candidate.update(sha256=_digest(content), byte_count=len(content))
                    except (OSError, ValueError) as error:
                        candidate["code"] = str(error)
            except (OSError, ValueError) as error:
                row.update(status="blocked", code=str(error))
    return {"registrations": registrations, "candidates": candidates}


def _key(item: dict) -> tuple[str, str, str]:
    return item["workspace_id"], item["workspace_root"], item["path"]


def _contains_text(value: Any, needle: str) -> bool:
    if isinstance(value, str):
        return needle in value
    if isinstance(value, dict):
        return any(_contains_text(child, needle) for child in value.values())
    if isinstance(value, list):
        return any(_contains_text(child, needle) for child in value)
    return False


def _same(record: dict | None, expected_data: dict[str, Any]) -> bool:
    if record is None or record.get("representation") != "yaml":
        return False
    actual = {key: value for key, value in record["data"].items() if key not in {"date_created", "last_updated"}}
    expected = {key: value for key, value in expected_data.items() if key not in {"date_created", "last_updated"}}
    return actual == expected


def _prepare(item: dict, config_root) -> dict:
    """Use current native structural/safety owners, without applying effects."""
    root = Path(item["workspace_root"])
    source = source_path(root, item["path"])
    present = source.is_file()
    if source.exists() and not present:
        raise ValueError("migration.source-not-file")
    if present and _digest(source.read_bytes()) != item["expected_sha256"]:
        raise ValueError("migration.source-changed")
    if item["classification"] != "lightweight":
        if not present:
            raise ValueError("migration.source-missing")
        return {"item": item, "source": source}
    original = item["original_content"].encode("utf-8")
    plan = item["plan"]
    semantic = _normalize_native_text(plan["semantic"])
    outcome = _normalize_native_text(plan["outcome"])
    if _digest(original) != item["expected_sha256"]:
        raise ValueError("migration.original-digest")
    project = task_plans.project_context(root, plan["source_spec_id"])
    authority = task_plans.resolve_working_workspace(root)
    if authority is not None:
        task_plans.require_orchestration_admission(authority, operation="ordinary_new", flow_id=plan["id"])
    today = task_plans.now_date()
    data = {
        "outcome": outcome,
        **semantic,
        "artifact_type": "task-plan",
        "schema_version": 3,
        "id": plan["id"],
        "project": project,
        "title": plan["title"],
        "source_spec_id": plan["source_spec_id"],
        "status": plan["status"],
        "date_created": today,
        "last_updated": today,
    }
    bindings = {"source_spec": plan["source_spec_id"]} if plan["source_spec_id"] is not None else {}
    policy = family_policy(load_catalog(task_plans.CATALOG), "task-plan")
    primary = family_variants(policy)[0]
    validate_artifact(primary, data, catalog_path=task_plans.CATALOG, bindings=bindings)
    source_spec = task_plans.source_specification(root, plan["source_spec_id"]) if plan["source_spec_id"] is not None else None
    task_plans.validate_light(data, source_spec)
    rendered = serialize_artifact(primary, data)
    staged = parse_yaml_mapping(rendered.decode("utf-8"), source="migration input")
    if not _contains_text(staged, _native_text(item["original_content"])):
        raise ValueError("migration.original-not-preserved")
    current = task_plans.located(root, "task-plan", plan["id"], catalog=task_plans.CATALOG)
    if current is not None:
        if not _same(current, staged) or current["state"] == "archived" and plan["state"] != "archived":
            raise ValueError("migration.target-collision")
    elif not present:
        raise ValueError("migration.source-and-target-missing")
    else:
        destination = canonical_artifact_path(primary, {"workspace_root": root}, identity=plan["id"],
                                               state="active", bindings=bindings)
        _check_target_conflicts(task_plans.CATALOG, policy, {"workspace_root": root}, destination,
                                plan["id"], bindings)
    if plan["state"] == "archived":
        task_plans.preflight_archive(root, current or {"state": "active", "data": staged,
                                                      "validated_bindings": bindings})
    return {"item": item, "source": source, "source_present": present, "record": current,
            "project": project, "data": staged}


def _retire(source: Path, expected: str) -> None:
    if source.resolve() != source:
        raise ValueError("migration.linked-path")
    if _digest(source.read_bytes()) != expected:
        raise ValueError("migration.source-changed-before-retirement")
    source.unlink()


def _apply(prepared: dict, config_root, row: dict) -> None:
    item, source = prepared["item"], prepared["source"]
    plan, root = item["plan"], Path(item["workspace_root"])
    # Recheck immediately before this record's effects, including after peers.
    source_path(root, item["path"])
    if source.exists() and _digest(source.read_bytes()) != item["expected_sha256"]:
        raise ValueError("migration.source-changed")
    record = task_plans.located(root, "task-plan", plan["id"], catalog=task_plans.CATALOG)
    row["applied_operations"] = []
    if record is None:
        if not source.is_file():
            raise ValueError("migration.source-missing")
        with tempfile.TemporaryDirectory(prefix="task-plan-input-") as scratch:
            semantic_file = Path(scratch) / "input.yaml"
            payload = {
                "outcome": _normalize_native_text(plan["outcome"]),
                **_normalize_native_text(plan["semantic"]),
            }
            semantic_file.write_text(
                yaml.safe_dump(payload, allow_unicode=True, sort_keys=True),
                encoding="utf-8",
                newline="",
            )
            result = task_plans.write_task_plan(argparse.Namespace(
                workspace_root=str(root), project_root=None, config_root=config_root,
                id=plan["id"], title=plan["title"], source_spec_id=plan["source_spec_id"],
                status=plan["status"], content_file=str(semantic_file)))
        row["applied_operations"].append("written")
        row["index_effect"] = result["index_effect"]
        record = task_plans.located(root, "task-plan", plan["id"], catalog=task_plans.CATALOG)
    if not _same(record, prepared["data"]):
        raise ValueError("migration.target-changed")
    if record["state"] != plan["state"]:
        if plan["state"] != "archived":
            raise ValueError("migration.target-state")
        result = task_plans.archive_record(root, record)
        row["applied_operations"].append("archived")
        row["index_effect"] = result["index_effect"]
        record = task_plans.located(root, "task-plan", plan["id"], catalog=task_plans.CATALOG)
    # Native read proves retained semantic/original content before retiring source.
    if not _same(record, prepared["data"]) or record["state"] != plan["state"]:
        raise ValueError("migration.preservation-unconfirmed")
    if source.exists():
        _retire(source, item["expected_sha256"])
        row["applied_operations"].append("source-retired")
    if not any(operation in {"written", "archived"} for operation in row["applied_operations"]):
        try:
            rebuild_index(task_plans.CATALOG, "task-plan", {"workspace_root": root})
            row["index_effect"] = "rebuilt"
        except (OSError, ValueError, SystemExit) as error:
            row.update(index_effect="stale", index_code=str(error))
    row.update(status="imported" if "written" in row["applied_operations"] else "already-migrated",
               target_path=record["path"], target_state=record["state"])
    row.pop("code", None)


def _finish(report: dict) -> dict:
    accounted = {"ready", "imported", "already-migrated", "excluded"}
    pending = sum(row["status"] not in accounted for row in report["candidates"])
    blocked_registrations = sum(row["status"] == "blocked" for row in report["registrations"])
    report["coverage"] = {"registrations": len(report["registrations"]), "blocked_registrations": blocked_registrations,
                          "candidates": len(report["candidates"]), "accounted_candidates": len(report["candidates"]) - pending,
                          "pending_candidates": pending}
    if not pending and not blocked_registrations and not report.get("errors") and not report.get("coverage_changed"):
        if not any(row.get("index_effect") == "stale" for row in report["candidates"]):
            report["status"] = "complete"
    return report


def migrate(config_root: str | Path | None, request: dict | None = None, *, apply: bool = False) -> dict:
    report = discover(config_root)
    report.update(command="migrate-task-plans", dry_run=not apply,
                  status="incomplete", mutation_status="unchanged")
    if request is None:
        if apply:
            raise ValueError("migration.input-required")
        return _finish(report)
    validator = _artifact_validator(
        task_plans.CATALOG,
        {"name": "task-plan-migration", "schema": {"id": "task-plan-migration-v2", "path": SCHEMA.name}},
    )
    errors = sorted(validator.iter_errors(request), key=lambda error: str(list(error.absolute_path)))
    if errors:
        raise ValueError("migration.input-shape:" + "/".join(str(part) for part in errors[0].absolute_path)
                         + ":" + errors[0].validator)
    available = {(row["workspace_id"], row["workspace_root"]) for row in report["registrations"]
                 if row["status"] == "admitted"}
    rows = {_key(row): row for row in report["candidates"]}
    seen, destinations, prepared, errors = set(), set(), [], []
    for item in request["items"]:
        key = _key(item)
        row = rows.get(key)
        if row is None:
            row = {"workspace_id": item["workspace_id"], "workspace_root": item["workspace_root"],
                   "path": item["path"], "status": "blocked"}
            report["candidates"].append(row)
            rows[key] = row
        row.update(classification=item["classification"], reason=item["reason"], expected_sha256=item["expected_sha256"])
        try:
            if key in seen:
                raise ValueError("migration.duplicate-source")
            seen.add(key)
            if key[:2] not in available:
                raise ValueError("migration.workspace-not-admitted")
            candidate = _prepare(item, config_root)
            if item["classification"] == "lightweight":
                destination = (*key[:2], item["plan"]["id"])
                if destination in destinations:
                    raise ValueError("migration.duplicate-target")
                destinations.add(destination)
                prepared.append((candidate, row))
                row.update(status="ready", id=item["plan"]["id"])
                row.pop("code", None)
            elif item["classification"] == "excluded":
                row.update(status="excluded")
                row.pop("code", None)
            else:
                row["code"] = "migration.ambiguous"
        except (OSError, ValueError, RuntimeError, SystemExit) as error:
            row.update(status="blocked", code=str(error))
            errors.append({"workspace_id": key[0], "path": key[2], "code": str(error)})
    if errors:
        report.update(mutation_status="refused", errors=errors)
        return _finish(report)
    if not apply:
        return _finish(report)
    # Reobserve the whole bounded frontier after complete mapping preflight.
    def frontier(value):
        return value["registrations"], [(_key(row), row.get("sha256")) for row in value["candidates"]
                                       if "sha256" in row]
    if frontier(discover(config_root)) != frontier(report):
        report.update(mutation_status="refused", errors=[{"code": "migration.frontier-changed"}])
        return _finish(report)
    for index, (candidate, row) in enumerate(prepared):
        try:
            _apply(candidate, config_root, row)
        except (OSError, ValueError, RuntimeError, SystemExit) as error:
            row.update(status="failed", code=str(error))
            item = candidate["item"]
            try:
                observed = task_plans.located(Path(item["workspace_root"]), "task-plan", item["plan"]["id"],
                                              catalog=task_plans.CATALOG)
                row["failure_observation"] = {"source_present": candidate["source"].exists(),
                                              "target_path": observed["path"] if observed else None,
                                              "target_state": observed["state"] if observed else None}
            except (OSError, ValueError, RuntimeError, SystemExit):
                row["failure_observation"] = {"source_present": candidate["source"].exists(),
                                              "target_state": "unresolved"}
            for _, remaining in prepared[index + 1:]:
                remaining.update(status="blocked", code="migration.not-applied-after-failure")
            effects = any(row.get("applied_operations") for _, row in prepared)
            observed_effect = (candidate["record"] is None and row["failure_observation"]["target_state"] is not None
                               or candidate["source_present"] and not row["failure_observation"]["source_present"])
            report["mutation_status"] = "partial" if effects or observed_effect else "refused"
            break
    else:
        report["mutation_status"] = "applied" if any(row.get("applied_operations") for _, row in prepared) else "unchanged"
    try:
        final = discover(config_root)
    except (OSError, ValueError, RuntimeError, SystemExit) as error:
        report.update(coverage_changed=True, mutation_status="partial",
                      errors=[{"code": "migration.post-observation-failed", "detail": str(error)}])
        return _finish(report)
    if final["registrations"] != report["registrations"]:
        report.update(coverage_changed=True, initial_registrations=report["registrations"],
                      registrations=final["registrations"])
    for row in final["candidates"]:
        if _key(row) not in rows:
            report["candidates"].append(row)
            report["coverage_changed"] = True
        elif (row.get("sha256") != rows[_key(row)].get("expected_sha256", row.get("sha256"))
              or rows[_key(row)]["status"] in {"imported", "already-migrated"}):
            observed = rows[_key(row)]
            observed.update(current_source_sha256=row.get("sha256"), source_currentness="present-after-apply")
            if observed["status"] != "failed":
                observed.update(status="blocked", code="migration.source-present-after-apply")
    return _finish(report)


def cmd_migrate_task_plans(args: argparse.Namespace) -> None:
    try:
        request = read_yaml_input(args.input_file) if args.input_file else None
        if args.apply and request is None:
            raise ValueError("migration.input-required")
        result = migrate(args.config_root, request, apply=args.apply)
    except (OSError, ValueError, RuntimeError, jsonschema.ValidationError, SystemExit) as error:
        if isinstance(error, SystemExit) and error.code == 0:
            raise
        diagnostic = getattr(error, "diagnostic", None)
        code = (diagnostic.get("code") if isinstance(diagnostic, dict) else None) or getattr(error, "code", str(error))
        result = {"command": "migrate-task-plans", "status": "incomplete", "mutation_status": "refused",
                  "code": code}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if result["status"] != "complete":
        raise SystemExit(1 if result["mutation_status"] != "refused" else 2)
