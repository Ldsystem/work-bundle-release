"""Bounded disposable authored history; never orchestration authority."""
from __future__ import annotations

import argparse
import base64
import copy
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Mapping
from uuid import uuid4
import zlib

import jsonschema

import planning
from artifact_store import _fail, family_policy, load_catalog, read_markdown_artifact, read_yaml_input, read_yaml_mapping

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/sprint-entry-v1.schema.json"
TEXT_BYTES = 16 * 1024
ENTRY_BYTES = 32 * 1024
MAX_ENTRIES = 10_000
MAX_COMPRESSED_BYTES = 32 * 1024 * 1024
MAX_DATABASE_BYTES = 64 * 1024 * 1024
LOCK_SECONDS = 1.0
APPLICATION_ID = 0x57425348
OWNED = {"schema_version", "id", "workspace_id", "recorded_at"}


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _validate(data: Mapping) -> bytes:
    errors = jsonschema.Draft202012Validator(_schema(), format_checker=jsonschema.FormatChecker()).iter_errors(data)
    error = next(errors, None)
    if error:
        _fail("Invalid sprint entry at /" + "/".join(map(str, error.absolute_path)), code="sprint-history.input")
    try:
        # jsonschema's optional date-time checker is not installed in every
        # supported minimal runtime; the standard parser owns calendar validity.
        for field in ("recorded_at", "observed_at"):
            if field in data and datetime.fromisoformat(data[field]).tzinfo is None:
                raise ValueError()
        encoded = _json(data).encode("utf-8")
        text_size = len(data["text"].encode("utf-8"))
    except (UnicodeError, ValueError, TypeError):
        _fail("Sprint entry requires valid UTF-8 JSON and timezone-qualified dates", code="sprint-history.input")
    if text_size > TEXT_BYTES or len(encoded) > ENTRY_BYTES:
        _fail("Sprint entry exceeds text or complete JSON byte limit", code="sprint-history.limit")
    return encoded


def _validate_target(target: Mapping) -> None:
    schema = _schema()
    validator = jsonschema.Draft202012Validator({"$ref": "#/$defs/target", "$defs": schema["$defs"]})
    if next(validator.iter_errors(target), None):
        _fail("Invalid closed sprint history target", code="sprint-history.target")


def _target_key(target: Mapping) -> str:
    value = dict(target)
    value.pop("label", None)
    # Omitted and empty namespace bindings denote the same exact identity.
    for field in ("reference", "outline"):
        if field in value:
            value[field] = dict(value[field])
            if not value[field].get("bindings"):
                value[field].pop("bindings", None)
    return _json(value)


def _references(data: Mapping) -> list[dict]:
    target = data["target"]
    refs = list(data.get("references", []))
    if target["type"] == "artifact":
        refs.append(target["reference"])
    elif target["type"] == "stage":
        refs.append(target["outline"])
    if "sprint_id" in data:
        refs.append({"type": "sprint", "id": data["sprint_id"]})
    return refs


def _observe(root: Path, reference: dict) -> dict:
    policy = family_policy(load_catalog(planning.CATALOG), reference["type"])
    namespace = set(policy["locator"]["variables"]) - {"state", "id"}
    if set(reference.get("bindings", {})) != namespace:
        return {"type": reference["type"], "id": reference["id"], "status": "invalid", "code": "binding.mismatch"}
    observed = planning.observe_reference(root, reference)
    if observed["status"] == "resolved":
        observed["bindings"] = dict(reference.get("bindings", {}))
    return observed


def _observations(root: Path, data: Mapping, *, reference_cache: dict | None = None) -> list[dict]:
    def observe(reference):
        if reference_cache is None:
            return _observe(root, reference)
        key = _json([reference["type"], reference["id"], reference.get("bindings", {})])
        if key not in reference_cache:
            reference_cache[key] = _observe(root, reference)
        return copy.deepcopy(reference_cache[key])
    observations = [observe(ref) for ref in _references(data)]
    target = data["target"]
    if target["type"] == "stage":
        outline = observe(target["outline"])
        if outline["status"] == "resolved":
            outline_path = Path(outline["resolved"]["path"])
            content = read_yaml_mapping(outline_path) if outline_path.suffix == ".yaml" else read_markdown_artifact(outline_path)[0]
            if not any(stage["id"] == target["stage_id"] for stage in content["stages"]):
                observations.append({"type": "stage", "id": target["stage_id"], "status": "missing", "code": "sprint-history.stage"})
    return observations


def _path(root: Path) -> Path:
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    for candidate in (path, *path.parents):
        if candidate == root:
            break
        if candidate.is_symlink():
            _fail("Sprint history path uses a symlink", code="sprint-history.location")
    for suffix in ("-journal", "-wal", "-shm"):
        if Path(str(path) + suffix).is_symlink():
            _fail("Sprint history sidecar uses a symlink", code="sprint-history.location")
    return path


@contextmanager
def _connection(root: Path, *, write: bool = False):
    path = _path(root)
    if not path.exists() and not write:
        yield None
        return
    temporary = None
    con = None
    try:
        if write and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor, name = tempfile.mkstemp(prefix=".history-", suffix=".sqlite3", dir=path.parent)
            temporary = Path(name)
            os.close(descriptor)
        database = temporary or path
        if not database.is_file() or database.stat().st_size > MAX_DATABASE_BYTES:
            _fail("Sprint history exceeds its file boundary", code="sprint-history.storage")
        con = sqlite3.connect(database.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=LOCK_SECONDS)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=" + str(int(LOCK_SECONDS * 1000)))
        if write:
            # Do not change or repair an unknown existing store.
            if temporary is None:
                _check_store(con, root)
            else:
                con.execute("PRAGMA auto_vacuum=FULL")
            mode = con.execute("PRAGMA journal_mode").fetchone()[0]
            if mode != "delete":
                _fail("Unsupported sprint history journal mode", code="sprint-history.version")
            page_size = con.execute("PRAGMA page_size").fetchone()[0]
            con.execute("PRAGMA max_page_count=" + str(MAX_DATABASE_BYTES // page_size))
            con.execute("BEGIN IMMEDIATE")
            if temporary is not None:
                _initialize(con, root)
        else:
            con.execute("BEGIN")
        _check_store(con, root)
        yield con
        if write:
            con.commit()
        if temporary is not None:
            # Publish only a closed, committed store, without replacing a
            # competing creator. Failed initialization never owns this path.
            con.close()
            con = None
            try:
                os.link(temporary, path)
            except FileExistsError:
                _fail("Sprint history was created concurrently; retry the current store", code="sprint-history.concurrent")
    except (sqlite3.Error, OSError) as exc:
        # Do not quote SQL, entry content or arbitrary filesystem exception text.
        _fail("Local sprint history storage operation failed", code="sprint-history." +
              ("locked" if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc) else "storage"))
    finally:
        if con is not None:
            try:
                if con.in_transaction:
                    con.rollback()
            finally:
                con.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _initialize(con: sqlite3.Connection, root: Path) -> None:
    con.execute("PRAGMA application_id=" + str(APPLICATION_ID))
    con.execute("PRAGMA user_version=1")
    con.execute("CREATE TABLE metadata (singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace_id TEXT NOT NULL, generation TEXT NOT NULL, pruned INTEGER NOT NULL, cleared INTEGER NOT NULL)")
    con.execute("INSERT INTO metadata VALUES (1, ?, ?, 0, 0)", (planning.workspace_identity(root), uuid4().hex))
    con.execute("CREATE TABLE entries (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, sprint_id TEXT, target_key TEXT NOT NULL, recorded_at TEXT NOT NULL, payload BLOB NOT NULL)")
    con.execute("CREATE INDEX entries_sprint_order ON entries(sprint_id, sequence)")
    con.execute("CREATE INDEX entries_target_order ON entries(target_key, sequence)")


def _check_store(con: sqlite3.Connection, root: Path) -> None:
    if con.execute("PRAGMA user_version").fetchone()[0] != 1 or con.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        _fail("Unsupported sprint history format; retained bytes unchanged", code="sprint-history.version")
    expected = {"metadata": ["singleton", "workspace_id", "generation", "pruned", "cleared"],
                "entries": ["sequence", "id", "sprint_id", "target_key", "recorded_at", "payload"]}
    for table, columns in expected.items():
        if [row[1] for row in con.execute("PRAGMA table_info(" + table + ")")] != columns:
            _fail("Invalid sprint history structure", code="sprint-history.storage")
    meta = con.execute("SELECT * FROM metadata").fetchall()
    if len(meta) != 1 or meta[0]["workspace_id"] != planning.workspace_identity(root):
        _fail("Sprint history belongs to another workspace", code="sprint-history.workspace")
    if con.execute("PRAGMA auto_vacuum").fetchone()[0] != 1:
        _fail("Unsupported sprint history reclamation format", code="sprint-history.version")


def _facts(con: sqlite3.Connection | None, where: str = "", params: tuple = ()) -> dict:
    if con is None:
        return {"total": 0, "range": {"first_recorded_at": None, "last_recorded_at": None},
                "retention": {"max_entries": MAX_ENTRIES, "max_compressed_bytes": MAX_COMPRESSED_BYTES,
                              "max_database_bytes": MAX_DATABASE_BYTES, "rollback_journal_budget_bytes": MAX_DATABASE_BYTES + 1024 * 1024,
                              "retained_entries": 0, "compressed_bytes": 0, "pruned_entries": 0, "cleared_entries": 0},
                "partial_history": False,
                "limitations": ["Only explicitly authored entries are recorded; this is not a complete activity or acceptance log."]}
    row = con.execute("SELECT COUNT(*), MIN(recorded_at), MAX(recorded_at) FROM entries" + where, params).fetchone()
    global_row = con.execute("SELECT COUNT(*), COALESCE(SUM(length(payload)),0) FROM entries").fetchone()
    meta = con.execute("SELECT * FROM metadata").fetchone()
    value = _facts(None)
    value.update(total=row[0], range={"first_recorded_at": row[1], "last_recorded_at": row[2]},
                 partial_history=bool(meta["pruned"] or meta["cleared"]))
    value["retention"].update(retained_entries=global_row[0], compressed_bytes=global_row[1],
                              pruned_entries=meta["pruned"], cleared_entries=meta["cleared"])
    if value["partial_history"]:
        value["limitations"].append("Entries were pruned or explicitly cleared; retained history is partial.")
    return value


def append_entry(root: Path, semantic: Mapping, *, config_root: Path | None = None) -> dict:
    root = Path(root).resolve()
    policy_owner = planning._infrastructure.sprint_policy_module()
    planning.require_sprint_enabled(root, config_root=config_root)
    if not isinstance(semantic, Mapping) or OWNED & semantic.keys():
        _fail("Sprint entry structural fields are script-owned", code="sprint-history.input")
    data = {**semantic, "schema_version": 1, "id": "entry-" + uuid4().hex,
            "workspace_id": planning.workspace_identity(root),
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")}
    encoded = _validate(data)
    observations = _observations(root, data)
    if any(item["status"] != "resolved" for item in observations):
        _fail("Sprint entry current reference does not resolve", code="sprint-history.reference")
    compressed = zlib.compress(encoded)
    if len(compressed) > MAX_COMPRESSED_BYTES or MAX_ENTRIES < 1:
        _fail("Sprint entry cannot fit retention limits", code="sprint-history.limit")
    with _connection(root, write=True) as con:
        # Recording time follows acquisition of the writer lock, so concurrent
        # callers' prepared payloads do not invert recorded chronology.
        data["recorded_at"] = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        compressed = zlib.compress(_validate(data))
        con.execute("INSERT INTO entries(id,sprint_id,target_key,recorded_at,payload) VALUES(?,?,?,?,?)",
                    (data["id"], data.get("sprint_id"), _target_key(data["target"]), data["recorded_at"], compressed))
        count, size = con.execute("SELECT COUNT(*),SUM(length(payload)) FROM entries").fetchone()
        pruned = 0
        for row in con.execute("SELECT sequence,length(payload) FROM entries ORDER BY sequence").fetchall():
            if count <= MAX_ENTRIES and size <= MAX_COMPRESSED_BYTES:
                break
            con.execute("DELETE FROM entries WHERE sequence=?", (row[0],))
            count, size, pruned = count - 1, size - row[1], pruned + 1
        con.execute("UPDATE metadata SET generation=?, pruned=pruned+?", (uuid4().hex, pruned))
        facts = _facts(con)
    return {"entry": data, "reference_observations": observations, "write_effect": "applied",
            "pruned": pruned, **facts, "effective_policy": policy_owner.effective_policy(root, config_root=config_root)}


def _selection(*, sprint_id: str | None, target: Mapping | None) -> tuple[str, tuple]:
    clauses, params = [], []
    if sprint_id is not None:
        if not isinstance(sprint_id, str) or not re.fullmatch(r"sprint-[a-z0-9][a-z0-9._-]*", sprint_id):
            _fail("Invalid sprint history sprint selector", code="sprint-history.selection")
        clauses.append("sprint_id=?")
        params.append(sprint_id)
    if target is not None:
        _validate_target(target)
        clauses.append("target_key=?")
        params.append(_target_key(target))
    return (" WHERE " + " AND ".join(clauses) if clauses else "", tuple(params))


def _decode(payload: bytes, workspace_id: str) -> dict:
    try:
        if not isinstance(payload, bytes) or len(payload) > ENTRY_BYTES + 128:
            raise ValueError()
        decoder = zlib.decompressobj()
        raw = decoder.decompress(payload, ENTRY_BYTES + 1)
        if len(raw) > ENTRY_BYTES or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError()
        data = json.loads(raw.decode("utf-8"))
        _validate(data)
        if data["workspace_id"] != workspace_id:
            raise ValueError()
        return data
    except (ValueError, UnicodeError, zlib.error, TypeError):
        _fail("Invalid or oversized compressed sprint entry", code="sprint-history.payload")


def list_entries(root: Path, *, sprint_id: str | None = None, target: Mapping | None = None,
                 limit: int = 100, cursor: str | None = None, config_root: Path | None = None) -> dict:
    root = Path(root).resolve()
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        _fail("Sprint history page limit must be 1..500", code="sprint-history.pagination")
    where, params = _selection(sprint_id=sprint_id, target=target)
    workspace_id = planning.workspace_identity(root)
    filter_id = hashlib.sha256(_json([workspace_id, where, params]).encode()).hexdigest()
    policy = planning._infrastructure.sprint_policy_module().effective_policy(root, config_root=config_root)
    with _connection(root) as con:
        if con is None:
            if cursor:
                _fail("Sprint history cursor no longer has a store", code="sprint-history.cursor")
            return {"entries": [], "count": 0, "next_cursor": None, "diagnostics": [], **_facts(None), "effective_policy": policy}
        generation = con.execute("SELECT generation FROM metadata").fetchone()[0]
        after = 0
        if cursor:
            try:
                if len(cursor) > 512:
                    raise ValueError()
                value = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
                if (set(value) != {"generation", "filter", "after"} or value["generation"] != generation or value["filter"] != filter_id
                        or type(value["after"]) is not int or value["after"] < 0):
                    raise ValueError()
                after = value["after"]
            except (ValueError, TypeError, UnicodeError):
                _fail("Stale or mismatched sprint history cursor", code="sprint-history.cursor")
        query = where + (" AND " if where else " WHERE ") + "sequence>?"
        rows = con.execute("SELECT sequence,payload FROM entries" + query + " ORDER BY sequence LIMIT ?", (*params, after, limit + 1)).fetchall()
        entries = [_decode(row["payload"], workspace_id) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = base64.urlsafe_b64encode(_json({"generation": generation, "filter": filter_id, "after": rows[limit - 1]["sequence"]}).encode()).decode()
        facts = _facts(con, where, params)
    reference_cache = {}
    return {"entries": entries, "reference_observations": [{"entry_id": data["id"], "references": _observations(root, data, reference_cache=reference_cache)} for data in entries],
            "count": len(entries), "next_cursor": next_cursor, "diagnostics": [], **facts, "effective_policy": policy}


def clear_history(root: Path, *, sprint_id: str | None = None, target: Mapping | None = None,
                  workspace: bool = False, apply: bool = False, config_root: Path | None = None) -> dict:
    root = Path(root).resolve()
    if sum((sprint_id is not None, target is not None, workspace is True)) != 1:
        _fail("Select exactly one sprint, target or workspace history scope", code="sprint-history.selection")
    where, params = _selection(sprint_id=sprint_id, target=target)
    policy = planning._infrastructure.sprint_policy_module().effective_policy(root, config_root=config_root)
    # An absent cleanup is inert even in apply mode.
    present = _path(root).exists()
    with _connection(root, write=apply and present) as con:
        matched = _facts(con, where, params)["total"]
        removed = 0
        if apply and con is not None and matched:
            con.execute("DELETE FROM entries" + where, params)
            con.execute("UPDATE metadata SET generation=?,cleared=cleared+?", (uuid4().hex, matched))
            removed = matched
        facts = _facts(con)
    return {"matched": matched, "removed": removed, "write_effect": "applied" if removed else "unchanged" if apply else "preview",
            "selector": {"workspace": workspace, "sprint_id": sprint_id, "target": target}, **facts, "effective_policy": policy}


def cmd_append_sprint_entry(args: argparse.Namespace) -> None:
    print(json.dumps(append_entry(planning.resolve_workspace_root(args), read_yaml_input(args.content_file),
                                  config_root=getattr(args, "config_root", None)), ensure_ascii=False))


def cmd_list_sprint_entries(args: argparse.Namespace) -> None:
    target = read_yaml_input(args.target_file) if args.target_file else None
    print(json.dumps(list_entries(planning.resolve_workspace_root(args), sprint_id=args.sprint_id, target=target,
                                  limit=args.limit, cursor=args.cursor, config_root=getattr(args, "config_root", None)), ensure_ascii=False))


def cmd_clear_sprint_history(args: argparse.Namespace) -> None:
    target = read_yaml_input(args.target_file) if args.target_file else None
    print(json.dumps(clear_history(planning.resolve_workspace_root(args), sprint_id=args.sprint_id, target=target,
                                   workspace=args.workspace, apply=args.apply, config_root=getattr(args, "config_root", None)), ensure_ascii=False))
