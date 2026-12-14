"""Explicit selected watchpoint transfer; no live-store discovery or promotion."""
from __future__ import annotations

import argparse
import copy
import importlib
import json
from pathlib import Path
from typing import Any, Mapping

import jsonschema

from artifact_store import (
    _fail, _check_target_conflicts, canonical_artifact_path, family_policy, load_catalog, read_yaml_input,
    serialize_artifact, validate_artifact, rebuild_index,
)
import planning

SCHEMA = planning.CATALOG.with_name("watchpoint-migration-request-v1.schema.json")


def _shape(request: Mapping[str, Any]) -> None:
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    errors = sorted(validator.iter_errors(request), key=lambda error: str(list(error.absolute_path)))
    if errors:
        error = errors[0]
        _fail("Migration input " + "/" + "/".join(str(part) for part in error.absolute_path) + ": " + error.validator,
              code="planning.migration-shape")


def _agenda(root: Path, old: dict, body: str) -> dict:
    # The legacy owner validates its complete source contract first. Do not
    # guess a resolution from a status or summarize/change literal prose.
    if old["status"] == "open" and any(old[key] is not None for key in ("resolved_at", "resolved_by_note_id", "resolution_summary")):
        _fail("Open watchpoint contains contradictory resolution fields", code="planning.migration-source")
    links = [{"type": "source_note", "id": identity, "relation": "source"} for identity in old["source_note_ids"]]
    if old["resolved_by_note_id"]:
        links.append({"type": "source_note", "id": old["resolved_by_note_id"], "relation": "resolution"})
    return {"artifact_type": "agenda", "schema_version": 1, "id": old["id"],
            "workspace_id": planning.workspace_identity(root), "title": old["title"],
            "kind": "decision", "status": old["status"], "description": body, "tags": [], "links": links,
            "context": {"perspective": old["perspective"], "trigger_terms": old["trigger_terms"]},
            "resolution": (None if old["status"] == "open" else
                           {"summary": old["resolution_summary"], "closed_at": old["resolved_at"]}),
            "date_created": old["created_at"], "last_updated": old["updated_at"]}


def transfer_watchpoints(root: Path, request: dict, *, dry_run: bool = True) -> dict:
    """Prevalidate the declared joint state, publish once, project separately."""
    _shape(request)
    root = root.resolve()
    project = planning._infrastructure.load_workspace_metadata(root)["workspace"]["slug"]
    knowledge = root / ".work-bundle/knowledge"
    with planning.knowledge_reference_owner() as refs:
        tx = importlib.import_module("transactions")
        core = importlib.import_module("core")
        require = tx.require
        require(refs.protected_file(root, ".work-bundle/knowledge") == knowledge,
                "KS_INVALID_PATH", "knowledge anchor must not traverse symlinks")
        identities = tx.canonical_catalog(knowledge)
        policy = family_policy(load_catalog(planning.CATALOG), "agenda")
        writes, observed, removals, selected = {}, {}, [], set()
        prospective, changes, existing = {}, [], []
        source_ids = set()
        for item in request["watchpoints"]:
            relative = Path(item["path"])
            require(len(relative.parts) >= 3 and relative.parts[0] == "open-questions",
                    "KS_INVALID_PATH", "watchpoint path must remain inside a knowledge perspective")
            source = refs.protected_file(knowledge, item["path"])
            require(source is not None and source.name != "index.md" and (not source.exists() or source.is_file()),
                    "KS_INVALID_PATH", "watchpoint path must be canonical knowledge-relative input")
            tx.record_path(knowledge, "open-question", item["path"],
                           {"perspective": Path(*relative.parts[1:-1]).as_posix()})
            require(source not in selected and item["id"] not in source_ids, "KS_COLLISION", "watchpoint selected twice")
            selected.add(source)
            source_ids.add(item["id"])
            destination = canonical_artifact_path(policy, {"workspace_root": root}, identity=item["id"], state="active")
            current = planning.located(root, "agenda", item["id"])
            if not source.is_file():
                require(current is not None, "KS_RECORD_NOT_FOUND", "source and destination are both absent")
                existing.append({"id": item["id"], "source_absent": True, "destination": current["path"],
                                 "destination_state": current["state"]})
                continue
            old_bytes = source.read_bytes()
            require(item["expected_digest"] == tx.content_digest(old_bytes), "KS_STALE_DIGEST", "watchpoint source bytes differ")
            old, body = core.parse_front_matter(old_bytes.decode("utf-8"))
            require(old.get("id") == item["id"] and tx.record_path(knowledge, "open-question", item["path"], old) == source,
                    "KS_IDENTITY_CONFLICT", "watchpoint identity or canonical placement differs")
            require(identities.get(old["id"]) == [source], "KS_COLLISION", "watchpoint ID is ambiguous")
            tx.validate_record(knowledge, source, "open-question", old, body, old=old)
            require(current is None and not destination.exists(), "KS_COLLISION", "agenda destination already exists")
            data = _agenda(root, old, body)
            bindings = validate_artifact(policy, data, catalog_path=planning.CATALOG)
            _check_target_conflicts(planning.CATALOG, policy, {"workspace_root": root},
                                    destination, data["id"], bindings)
            prospective[("agenda", data["id"])] = data
            observed[source], observed[destination] = old_bytes, None
            writes[destination] = serialize_artifact(policy, data).decode("utf-8")
            removals.append(source)
            changes.append({"id": data["id"], "source": str(source), "destination": str(destination)})
        result = {"canonical_status": "unchanged", "projection_status": "not-run", "dry_run": dry_run,
                  "changed_files": [], "moves": changes, "existing_destinations": existing}
        if not changes:
            # No source bytes remain to compare. Report only current facts; do
            # not claim that the destination equals unobservable former bytes.
            return result
        future = {path: None for path in removals}
        projected = {identity: [path for path in paths if path not in removals] for identity, paths in identities.items()}
        note_changes = []
        for item in request["references"]:
            path = refs.protected_file(knowledge, item["path"])
            require(path is not None and path.is_file() and Path(item["path"]).parts[0] == "notes",
                    "KS_INVALID_PATH", "companion path must name a current canonical note")
            require(path not in selected, "KS_COLLISION", "reference selected twice")
            selected.add(path)
            before = path.read_bytes()
            require(item["expected_digest"] == tx.content_digest(before), "KS_STALE_DIGEST", "companion note bytes differ")
            old, old_body = core.parse_front_matter(before.decode("utf-8"))
            record, body = item["record"], item["body"]
            require(tx.record_path(knowledge, "note", item["path"], old) == path
                    and identities.get(old["id"]) == [path], "KS_IDENTITY_CONFLICT", "companion note identity/placement is ambiguous")
            old_sv = old.get("schema_version", 1)
            target_sv = record.get("schema_version")
            require(
                type(old_sv) is int and old_sv in {1, 2, 3}
                and type(target_sv) is int and target_sv in {2, 3}
                and target_sv >= old_sv,
                "KS_INVALID_RECORD",
                "companion note schema_version must remain compatible (v2 or v3)",
            )
            retained = copy.deepcopy(old)
            retained["schema_version"] = target_sv
            if (
                target_sv == 3
                and isinstance(retained.get("embedding"), dict)
                and "chunk_strategy" in retained["embedding"]
            ):
                retained["embedding"] = {
                    k: v for k, v in retained["embedding"].items() if k != "chunk_strategy"
                }
            allowed = {"evidence", "updated_at"}
            require({key: value for key, value in retained.items() if key not in allowed}
                    == {key: value for key, value in record.items() if key not in allowed},
                    "KS_IDENTITY_CONFLICT", "reference edit must preserve note identity, state and other metadata")
            tx.validate_record(knowledge, path, "note", record, body, old=old)
            for moving in changes:
                target = Path(moving["source"])
                affected = False
                try:
                    tx.validate_links(knowledge, path, "note", old, old_body, projected, old,
                                      future={target: None}, affected={target})
                except tx.KnowledgeError as exc:
                    if exc.code != "KS_INVALID_LINK":
                        raise
                    affected = True
                if any(ref.get("type") == "open-question" and ref.get("id") == moving["id"]
                       for ref in old.get("evidence", []) if isinstance(ref, dict)):
                    affected = True
                require(not affected or any(ref.get("type") == "agenda" and ref.get("id") == moving["id"]
                                           for ref in record["evidence"]), "KS_INVALID_LINK",
                        "companion edit requires typed agenda evidence for " + moving["id"])
            rendered = "---\n" + core.yaml.safe_dump(record, sort_keys=False, allow_unicode=True) + "---\n" + body
            require(core.parse_front_matter(rendered) == (record, body), "KS_INVALID_RECORD", "companion note must round-trip")
            writes[path], observed[path] = rendered, before
            future[path] = (record, body)
            note_changes.append((path, record, body, old))
        for data in prospective.values():
            destination = canonical_artifact_path(policy, {"workspace_root": root}, identity=data["id"], state="active")
            planning.validate_write(root, data, target=destination, prospective=prospective)
        def prospective_reference(reference):
            observed_ref = planning.observe_reference(root, reference, prospective=prospective)
            require(observed_ref["status"] == "resolved", "KS_INVALID_LINK",
                    "prospective reference does not resolve: " + reference["type"] + ":" + reference["id"])
        for path, record, body, old in note_changes:
            tx.validate_links(knowledge, path, "note", record, body, projected, old,
                              future=future, reference_validator=prospective_reference)
        # Inspect only incoming edges into removed records; unrelated outgoing
        # references and note state are not requalified.
        affected = set(removals)
        for paths in identities.values():
            for path in paths:
                if path in selected:
                    continue
                record, body = core.read_front_matter(path)
                kind = "note" if path.relative_to(knowledge).parts[0] == "notes" else "open-question"
                tx.validate_links(knowledge, path, kind, record, body, projected, record, future=future, affected=affected)
                for evidence in (record.get("evidence", []) if isinstance(record.get("evidence"), list) else []):
                    require(not (isinstance(evidence, dict) and evidence.get("type") == "open-question"
                                 and evidence.get("id") in source_ids), "KS_INVALID_LINK",
                            "undeclared incoming watchpoint reference: " + str(path))
        for path, before in observed.items():
            require((path.read_bytes() if path.is_file() else None) == before,
                    "KS_STALE_DIGEST", "authoritative input changed before publication")
        if dry_run:
            return result
        result["changed_files"] = planning._infrastructure.atomic_publish(writes, deletions=removals)
        result["canonical_status"] = "moved"
        projections, failures = {}, []
        for name, rebuild in (
            ("agendas", lambda: rebuild_index(planning.CATALOG, "agenda", {"workspace_root": root})),
            ("knowledge", lambda: tx.rebuild_projections(knowledge, project)),
        ):
            try:
                projections[name] = rebuild()
                if name == "knowledge" and projections[name].get("vector_status", {}).get("status") != "rebuilt":
                    failures.append({"owner": name, "code": "KS_PROJECTION_STALE"})
            except (OSError, ValueError, RuntimeError, SystemExit) as exc:
                failures.append({"owner": name, "code": getattr(exc, "code", "projection.unavailable")})
        result.update(projection_status="stale" if failures else "rebuilt", projections=projections, projection_diagnostics=failures)
        if failures:
            result["rebuild_commands"] = [
                ["scripts/orch.py", "index-agendas", "--workspace-root", str(root)],
                ["scripts/ks.py", "index", "--project", project, "--knowledge-root", str(knowledge)],
            ]
        return result


def cmd_migrate_watchpoints(args: argparse.Namespace) -> None:
    try:
        result = transfer_watchpoints(planning.resolve_workspace_root(args), read_yaml_input(args.request_file),
                                      dry_run=not args.apply)
    except (OSError, ValueError, RuntimeError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            raise
        diagnostic = getattr(exc, "diagnostic", None)
        code = (diagnostic.get("code") if isinstance(diagnostic, dict) else None) or getattr(exc, "code", None) or "planning.migration-invalid"
        print(json.dumps({"code": code, "error": str(exc), "canonical_status":
                          "recovery-required" if isinstance(code, str) and code.endswith("RECOVERY_REQUIRED") else "unchanged",
                          "details": getattr(exc, "details", {})}))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False))
    if result["projection_status"] == "stale":
        raise SystemExit(1)
