"""One rebuildable local SQLite graph projection per workspace.

Canonical files are authority. SQLite stores independent summaries, detail and
context with indexed containment, endpoint incidence and repository membership.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Any

from artifact_store import _fail
from semantic_store import checked_path, digest, load_source, part_path, read_manifest, store_lock

INDEX_VERSION = 1
SUMMARY_FIELDS = ("id", "title", "summary", "repository_ids", "kind", "parent_id", "entity_ref", "semantic_state")
DDL = """
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources(source_id TEXT PRIMARY KEY, generation TEXT NOT NULL,
 fingerprint TEXT NOT NULL, manifest TEXT NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS nodes(source_id TEXT NOT NULL, id TEXT NOT NULL, parent_id TEXT,
 kind TEXT NOT NULL, summary TEXT NOT NULL, PRIMARY KEY(source_id,id));
CREATE INDEX IF NOT EXISTS nodes_parent ON nodes(source_id,parent_id,id);
CREATE TABLE IF NOT EXISTS node_details(source_id TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(source_id,id));
CREATE TABLE IF NOT EXISTS contexts(source_id TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(source_id,id));
CREATE TABLE IF NOT EXISTS relations(source_id TEXT NOT NULL,id TEXT NOT NULL,source_node TEXT NOT NULL,
 target_node TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(source_id,id));
CREATE INDEX IF NOT EXISTS relations_source ON relations(source_id,source_node,id);
CREATE INDEX IF NOT EXISTS relations_target ON relations(source_id,target_node,id);
CREATE INDEX IF NOT EXISTS relations_kind ON relations(source_id,kind,id);
CREATE TABLE IF NOT EXISTS repositories(source_id TEXT NOT NULL,repository_id TEXT NOT NULL,
 node_id TEXT NOT NULL,PRIMARY KEY(source_id,repository_id,node_id));
CREATE TABLE IF NOT EXISTS ancestors(source_id TEXT NOT NULL,node_id TEXT NOT NULL,ancestor_id TEXT NOT NULL,
 depth INTEGER NOT NULL,PRIMARY KEY(source_id,ancestor_id,node_id));
CREATE INDEX IF NOT EXISTS ancestors_node ON ancestors(source_id,node_id,ancestor_id);
CREATE INDEX IF NOT EXISTS ancestors_depth ON ancestors(source_id,ancestor_id,depth,node_id);
CREATE TABLE IF NOT EXISTS ancestor_relations(source_id TEXT NOT NULL,ancestor_id TEXT NOT NULL,
 relation_id TEXT NOT NULL,PRIMARY KEY(source_id,ancestor_id,relation_id));
"""


def index_path(root: Path) -> Path:
    return checked_path(root, ".work-bundle/runtime/semantic/graph.sqlite3")


def _stamp(path: Path) -> list[int]:
    try:
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    except OSError:
        _fail("Canonical semantic source is unavailable", code="semantic.source-invalid")


def source_fingerprint(root: Path, identity: str, manifest: dict) -> str:
    """Metadata probe catches external edits/replacements, including preserved mtimes.

    Every referenced canonical path is checked. Content hashes are verified during
    rebuild; no warm read decodes complete canonical graph payloads.
    """
    from semantic_models import model_path
    stamps = [_stamp(model_path(root, identity))]
    for descriptor in manifest.get("partitions", []):
        stamps.append(_stamp(part_path(root, identity, descriptor)))
    return json.dumps(stamps, separators=(",", ":"))


def _connect(root: Path) -> sqlite3.Connection:
    path = index_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        connection = None
        try:
            connection = sqlite3.connect(path, timeout=30)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            connection.executescript(DDL)
            version = connection.execute("SELECT value FROM metadata WHERE key='version'").fetchone()
            if version and version[0] != str(INDEX_VERSION):
                raise sqlite3.DatabaseError("derived version changed")
            connection.execute("INSERT OR IGNORE INTO metadata VALUES('version',?)", (str(INDEX_VERSION),))
            connection.commit()
            return connection
        except sqlite3.DatabaseError as error:
            if connection is not None:
                connection.close()
            code = getattr(error, "sqlite_errorcode", None)
            if str(error) != "derived version changed" and code not in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                _fail("Local semantic index cannot be opened", code="semantic.index-unavailable")
            # The selected owned runtime projection is disposable, never source.
            for suffix in ("", "-journal", "-wal", "-shm"):
                checked_path(root, str(path.relative_to(root)) + suffix).unlink(missing_ok=True)
    _fail("Local semantic index cannot be rebuilt", code="semantic.index-unavailable")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def rebuild_model(connection: sqlite3.Connection, root: Path, identity: str) -> dict:
    initial = read_manifest(root, identity)
    if initial is None:
        _fail("Semantic model not found", code="semantic.not-found")
    before = source_fingerprint(root, identity, initial[0])
    source = load_source(root, identity)
    if source is None:
        _fail("Semantic model not found", code="semantic.not-found")
    if initial[1] != source["generation"]:
        _fail("Canonical source changed during index build", code="semantic.source-changed")
    data, graph = source["data"], source["graph"]
    with connection:
        for table in ("sources", "nodes", "node_details", "contexts", "relations", "repositories", "ancestors", "ancestor_relations"):
            connection.execute(f"DELETE FROM {table} WHERE source_id=?", (identity,))
        for node in data["nodes"]:
            summary = {key: node[key] for key in SUMMARY_FIELDS if key in node}
            connection.execute("INSERT INTO nodes VALUES(?,?,?,?,?)",
                               (identity, node["id"], node.get("parent_id"), node["kind"], _json(summary)))
            connection.execute("INSERT INTO node_details VALUES(?,?,?)",
                               (identity, node["id"], _json({key: value for key, value in node.items() if key != "context"})))
            if "context" in node:
                connection.execute("INSERT INTO contexts VALUES(?,?,?)", (identity, node["id"], _json(node["context"])))
            connection.executemany("INSERT INTO repositories VALUES(?,?,?)",
                                   ((identity, repository, node["id"]) for repository in node["repository_ids"]))
            current, depth = node["id"], 0
            while current is not None:
                connection.execute("INSERT INTO ancestors VALUES(?,?,?,?)", (identity, node["id"], current, depth))
                current = graph["nodes"][current].get("parent_id")
                depth += 1
        for relation in data.get("relations", []):
            connection.execute("INSERT INTO relations VALUES(?,?,?,?,?,?)", (identity, relation["id"], relation["source_id"],
                               relation["target_id"], relation["kind"], _json(relation)))
            connection.execute("""INSERT OR IGNORE INTO ancestor_relations
                SELECT source_id,ancestor_id,? FROM ancestors WHERE source_id=? AND node_id IN (?,?)""",
                (relation["id"], identity, relation["source_id"], relation["target_id"]))
        if "context" in data:
            connection.execute("INSERT INTO contexts VALUES(?,?,?)", (identity, "", _json(data["context"])))
        after = source_fingerprint(root, identity, source["manifest"])
        current = read_manifest(root, identity)
        if before != after or current is None or current[1] != source["generation"]:
            _fail("Canonical source changed during index build", code="semantic.source-changed")
        metadata = {key: value for key, value in data.items() if key not in {"nodes", "relations", "context"}}
        fingerprint_manifest = (source["manifest"] if source["manifest"]["schema_version"] == 2
                                else {"schema_version": 1})
        connection.execute("INSERT INTO sources VALUES(?,?,?,?,?)",
                           (identity, source["generation"], after, _json(fingerprint_manifest), _json(metadata)))
    return source


@contextmanager
def ensure_model_index(root: Path, identity: str, *, rebuild: bool = False, locked: bool = False):
    """Yield a connection with an exact-source selected model snapshot.

    Internal query seam: parameterized SQL against this model's source_id; summaries
    and context payloads are separate. Callers must impose row/work bounds before
    fetching/decoding. Store lock serializes publication, recovery and snapshot use.
    """
    if not locked:
        with store_lock(root):
            with ensure_model_index(root, identity, rebuild=rebuild, locked=True) as connection:
                yield connection
        return
    connection = _connect(root)
    try:
        row = connection.execute("SELECT * FROM sources WHERE source_id=?", (identity,)).fetchone()
        if row and not rebuild:
            from semantic_models import model_path
            try:
                manifest = json.loads(row["manifest"])
                previous_manifest_stamp = json.loads(row["fingerprint"])[0]
            except (ValueError, TypeError, KeyError, IndexError):
                row = None
            else:
                if _stamp(model_path(root, identity)) != previous_manifest_stamp:
                    # Old parts may already be retired after a canonical commit
                    # whose index refresh failed. Rebuild from the new manifest.
                    row = None
                elif source_fingerprint(root, identity, manifest) != row["fingerprint"]:
                    row = None
        if row is None or rebuild:
            rebuild_model(connection, root, identity)
        # Snapshot transactions keep all scoped reads on one generation.
        connection.execute("BEGIN")
        yield connection
    except sqlite3.Error:
        _fail("Local semantic graph index is unavailable", code="semantic.index-unavailable")
    finally:
        connection.rollback()
        connection.close()
