"""One rebuildable local SQLite graph projection per workspace.

Canonical files are authority. SQLite stores independent summaries, detail and
context with indexed containment, endpoint incidence and repository membership.
"""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Mapping

from artifact_store import _fail
from semantic_store import checked_path, digest, load_source, part_path, read_manifest, store_lock

INDEX_VERSION = 7
KIND_RANK = {"repository": 0, "capability": 1, "component": 2}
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
CREATE INDEX IF NOT EXISTS ancestors_page ON ancestors(source_id,ancestor_id,node_id,depth);
CREATE INDEX IF NOT EXISTS ancestors_owner ON ancestors(source_id,node_id,depth,ancestor_id);
CREATE TABLE IF NOT EXISTS ancestor_relations(source_id TEXT NOT NULL,ancestor_id TEXT NOT NULL,
 relation_id TEXT NOT NULL,PRIMARY KEY(source_id,ancestor_id,relation_id));
CREATE TABLE IF NOT EXISTS node_relations(source_id TEXT NOT NULL,node_id TEXT NOT NULL,relation_id TEXT NOT NULL,
 PRIMARY KEY(source_id,node_id,relation_id));
CREATE TABLE IF NOT EXISTS level_relations(source_id TEXT NOT NULL,scope_parent TEXT NOT NULL,id TEXT NOT NULL,
 source_node TEXT NOT NULL,target_node TEXT NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(source_id,scope_parent,id));
CREATE TABLE IF NOT EXISTS neighbors(source_id TEXT NOT NULL,node_id TEXT NOT NULL,neighbor_id TEXT NOT NULL,
 PRIMARY KEY(source_id,node_id,neighbor_id));
CREATE TABLE IF NOT EXISTS task_link_scopes(spec_id TEXT NOT NULL,source_id TEXT NOT NULL,node_id TEXT NOT NULL,
 mode TEXT NOT NULL,link_id TEXT NOT NULL,linked_node TEXT NOT NULL,
 PRIMARY KEY(spec_id,source_id,node_id,mode,link_id));
CREATE TABLE IF NOT EXISTS task_sources(spec_id TEXT PRIMARY KEY,generation TEXT NOT NULL,coverage TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_inputs(spec_id TEXT NOT NULL,path TEXT NOT NULL,fingerprint TEXT NOT NULL,
 PRIMARY KEY(spec_id,path));
CREATE TABLE IF NOT EXISTS task_links(spec_id TEXT NOT NULL,node_id TEXT NOT NULL,link_id TEXT NOT NULL,
 reference TEXT NOT NULL,PRIMARY KEY(spec_id,node_id,link_id));
CREATE INDEX IF NOT EXISTS task_links_exact ON task_links(spec_id,link_id,node_id);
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


def index_relation(connection, source_id, relation):
    left, right = relation["source_id"], relation["target_id"]
    connection.executemany("INSERT OR IGNORE INTO node_relations VALUES(?,?,?)", ((source_id, node, relation["id"]) for node in (left, right)))
    if left != right:
        connection.executemany("INSERT OR IGNORE INTO neighbors VALUES(?,?,?)", ((source_id, left, right), (source_id, right, left)))


def _build_level_relations(data: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """Precompute strict same-level edges for workspace model roots and children scopes."""
    nodes = data.get("nodes", [])
    parent_of = {node["id"]: node.get("parent_id") for node in nodes}
    kind_of = {node["id"]: node["kind"] for node in nodes}
    children_of: dict[str, list[str]] = {}
    for node in nodes:
        parent = node.get("parent_id")
        if parent is not None:
            children_of.setdefault(parent, []).append(node["id"])
    chain: dict[str, list[str]] = {}
    for node in nodes:
        cur: str | None = node["id"]
        path: list[str] = []
        while cur is not None:
            path.append(cur)
            cur = parent_of.get(cur)
        chain[node["id"]] = list(reversed(path))

    def materialize(scope_parent: str, groups: dict[tuple[str, str], dict[str, list[dict]]]) -> list[tuple[str, str, str, str, str]]:
        rows: list[tuple[str, str, str, str, str]] = []
        for (src, dst), bucket in sorted(groups.items()):
            direct = bucket["direct"]
            nested = bucket["nested"]
            nested_count = len(nested)
            if direct:
                for idx, raw_rel in enumerate(direct):
                    rel = copy.deepcopy(raw_rel)
                    if idx == 0 and nested_count > 0:
                        suffix = f"+{nested_count} nested link" + ("" if nested_count == 1 else "s")
                        rel["condition"] = f"{rel['condition']} · {suffix}" if rel.get("condition") else suffix
                    rows.append((scope_parent, rel["id"], rel["source_id"], rel["target_id"], _json(rel)))
            elif nested_count >= 1:
                rid = "rollup-" + hashlib.sha256(f"{scope_parent}|{src}|{dst}".encode()).hexdigest()[:12]
                if nested_count == 1:
                    first = nested[0]
                    kind = first["kind"]
                    label = first.get("label") or kind
                    cond = f"{first['condition']} · Rolled up from 1 nested link" if first.get("condition") else "Rolled up from 1 nested link"
                else:
                    counts: dict[str, int] = {}
                    for item in nested:
                        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
                    kind = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
                    label = f"{nested_count} nested {kind} links"
                    cond = f"Rolled up from {nested_count} nested links"
                rel = {"id": rid, "source_id": src, "target_id": dst, "kind": kind, "label": label, "condition": cond}
                rows.append((scope_parent, rid, src, dst, _json(rel)))
        return rows

    relations = data.get("relations", [])
    result: list[tuple[str, str, str, str, str]] = []

    root_groups: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for rel in relations:
        u, v = rel["source_id"], rel["target_id"]
        u_root, v_root = chain[u][0], chain[v][0]
        if u_root == v_root and not (u == u_root and v == v_root):
            continue
        bucket = root_groups.setdefault((u_root, v_root), {"direct": [], "nested": []})
        bucket["direct" if (u == u_root and v == v_root) else "nested"].append(rel)
    result.extend(materialize("", root_groups))

    for parent, kids in children_of.items():
        child_set = set(kids)
        target_rank = max(KIND_RANK.get(kind_of[child], 2) for child in child_set)

        def direct_child(node_id: str) -> str | None:
            for item in chain[node_id]:
                if parent_of.get(item) == parent:
                    return item
            return None

        def external_peer(node_id: str) -> str:
            for item in reversed(chain[node_id]):
                if KIND_RANK.get(kind_of[item], 2) <= target_rank:
                    return item
            return chain[node_id][0]

        child_groups: dict[tuple[str, str], dict[str, list[dict]]] = {}
        for rel in relations:
            u, v = rel["source_id"], rel["target_id"]
            du, dv = direct_child(u), direct_child(v)
            if du is None and dv is None:
                continue
            u_p = du if du is not None else external_peer(u)
            v_p = dv if dv is not None else external_peer(v)
            if u_p == v_p and not (u == u_p and v == v_p):
                continue
            bucket = child_groups.setdefault((u_p, v_p), {"direct": [], "nested": []})
            bucket["direct" if (u == u_p and v == v_p) else "nested"].append(rel)
        result.extend(materialize(parent, child_groups))
    return result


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
        for table in ("sources", "nodes", "node_details", "contexts", "relations", "repositories", "ancestors", "ancestor_relations", "node_relations", "level_relations", "neighbors"):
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
            index_relation(connection, identity, relation)
            connection.execute("INSERT INTO relations VALUES(?,?,?,?,?,?)", (identity, relation["id"], relation["source_id"],
                               relation["target_id"], relation["kind"], _json(relation)))
            connection.execute("""INSERT OR IGNORE INTO ancestor_relations
                SELECT source_id,ancestor_id,? FROM ancestors WHERE source_id=? AND node_id IN (?,?)""",
                (relation["id"], identity, relation["source_id"], relation["target_id"]))
        for scope_parent, rid, src, dst, raw_payload in _build_level_relations(data):
            connection.execute("INSERT INTO level_relations VALUES(?,?,?,?,?,?)",
                               (identity, scope_parent, rid, src, dst, raw_payload))
        if "context" in data:
            connection.execute("INSERT INTO contexts VALUES(?,?,?)", (identity, "", _json(data["context"])))
        after = source_fingerprint(root, identity, source["manifest"])
        current = read_manifest(root, identity)
        if before != after or current is None or current[1] != source["generation"]:
            _fail("Canonical source changed during index build", code="semantic.source-changed")
        metadata = {key: value for key, value in data.items() if key not in {"nodes", "relations", "context"}}
        if "basis" not in metadata:
            metadata["basis"] = {"kind": "authored", "availability": "available",
                "summary": "Current authored semantic slice: " + data["title"],
                "repository_ids": sorted({repository for node in data["nodes"] for repository in node["repository_ids"]}),
                "revision": "sha256:" + source["digest"]}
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


def spec_source_id(identity: str, view: str) -> str:
    return f"spec:{identity}:{view}"


def specification_path(root: Path, identity: str) -> Path | None:
    from artifact_store import artifact_locations, family_policy, load_catalog
    from semantic_models import CATALOG
    policy = family_policy(load_catalog(CATALOG), "specification")
    paths = [entry["path"] for entry in artifact_locations(policy, {"workspace_root": root}, identity=identity)
             if entry["path"].exists()]
    if len(paths) > 1:
        _fail("Ambiguous specification identity", code="semantic.source-invalid")
    if not paths:
        return None
    checked_path(root, str(paths[0].relative_to(root)))
    return paths[0]


def rebuild_specification(connection, root: Path, identity: str, path: Path) -> None:
    from flow_specs import is_flow_spec, validate_specification, validate_graph, flow_nodes, obligation_definitions
    from planning import located
    from semantic_models import CATALOG
    from semantic_projection import _authority, _detail_obligations, _flow_adjacency
    before = _stamp(path)
    record = located(root, "specification", identity, catalog=CATALOG)
    if record is None:
        _fail("Specification not found", code="semantic.not-found")
    data = record["data"]
    flow = is_flow_spec(data)
    root_authority = _authority(data)
    root_authority_ids = {item["id"] for item in root_authority if isinstance(item, Mapping) and "id" in item}
    all_obligations: dict[str, Mapping[str, Any]] = {}
    graphs = {}
    if flow:
        validate_specification(data)
        all_obligations = {item["id"]: item for item in obligation_definitions(data)}
        nodes = {node["id"]: node for node in flow_nodes(data)}
        graphs = {view: validate_graph(data[view + "_flow"], source_nodes=nodes)
                  for view in ("business", "implementation")}
        adjacency = _flow_adjacency(data, graphs["business"])
    with connection:
        for view in ("business", "implementation"):
            source_id = spec_source_id(identity, view)
            for table in ("sources", "nodes", "node_details", "contexts", "relations", "repositories", "ancestors", "ancestor_relations", "node_relations", "level_relations", "neighbors"):
                connection.execute(f"DELETE FROM {table} WHERE source_id=?", (source_id,))
            if flow:
                graph = graphs[view]
                for node in graph["nodes"].values():
                    connection.execute("INSERT INTO nodes VALUES(?,?,?,?,?)", (source_id, node["id"], node.get("parent_id"),
                        node.get("kind", "behavior" if view == "business" else "action"),
                        _json({key: node[key] for key in SUMMARY_FIELDS if key in node})))
                    connection.execute("INSERT INTO node_details VALUES(?,?,?)", (source_id, node["id"], _json(node)))
                    current, depth = node["id"], 0
                    while current is not None:
                        connection.execute("INSERT INTO ancestors VALUES(?,?,?,?)", (source_id, node["id"], current, depth))
                        current = graph["nodes"][current].get("parent_id")
                        depth += 1
                    # Evidence incidence is built once; scoped navigation reads only the selected payload.
                    targets = {node["id"], *graph["endpoints"].get(node["id"], [])}
                    gaps = set(node.get("gap_ids", []))
                    observations = set()
                    for target in targets:
                        gaps.update(adjacency["gap_targets"].get(target, ()))
                        observations.update(adjacency["observation_targets"].get(target, ()))
                    for gap in gaps:
                        observations.update(adjacency["gaps"][gap].get("observation_ids", []))
                    context = {"gaps": [adjacency["gaps"][item] for item in sorted(gaps, key=adjacency["gap_order"].__getitem__)],
                               "observations": [adjacency["observations"][item] for item in sorted(observations, key=adjacency["observation_order"].__getitem__)],
                               "cross_view_links": [adjacency["links"][position] for position in sorted(adjacency[view + "_links"].get(node["id"], ())) ]}
                    connection.execute("INSERT INTO contexts VALUES(?,?,?)", (source_id, node["id"], _json(context)))
                    if context["cross_view_links"]:
                        connection.execute("INSERT INTO contexts VALUES(?,?,?)",
                            (source_id, "_links:" + node["id"], _json(context["cross_view_links"])))
                    detail_obligations = _detail_obligations(
                        node, context["gaps"], all_obligations, exclude_ids=root_authority_ids,
                    )
                    if detail_obligations:
                        connection.execute("INSERT INTO contexts VALUES(?,?,?)",
                            (source_id, "_detail_authority:" + node["id"], _json(detail_obligations)))
                for relation in graph["relations"].values():
                    index_relation(connection, source_id, relation)
                    connection.execute("INSERT INTO relations VALUES(?,?,?,?,?,?)", (source_id, relation["id"], relation["source_id"],
                        relation["target_id"], relation["kind"], _json(relation)))
                    connection.execute("""INSERT OR IGNORE INTO ancestor_relations SELECT source_id,ancestor_id,?
                        FROM ancestors WHERE source_id=? AND node_id IN (?,?)""",
                        (relation["id"], source_id, relation["source_id"], relation["target_id"]))
            metadata = {"basis": data["business_flow"]["source_basis"] if flow else
                        {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Supported legacy specification has no semantic flow."},
                        "legacy": not flow}
            connection.execute("INSERT INTO contexts VALUES(?,?,?)", (source_id, "_authority", _json(root_authority)))
            connection.execute("INSERT INTO sources VALUES(?,?,?,?,?)", (source_id, record["digest"], _json(before),
                _json({"path": str(path.relative_to(root))}), _json(metadata)))
        if _stamp(path) != before:
            _fail("Specification changed during index build", code="semantic.source-changed")


@contextmanager
def ensure_specification_index(root: Path, identity: str):
    with store_lock(root):
        path = specification_path(root, identity)
        if path is None:
            _fail("Specification not found", code="semantic.not-found")
        connection = _connect(root)
        try:
            row = connection.execute("SELECT fingerprint FROM sources WHERE source_id=?", (spec_source_id(identity, "business"),)).fetchone()
            if row is None or row[0] != _json(_stamp(path)):
                rebuild_specification(connection, root, identity, path)
            connection.execute("BEGIN")
            yield connection
            if connection.execute("SELECT fingerprint FROM sources WHERE source_id=?", (spec_source_id(identity, "business"),)).fetchone()[0] != _json(_stamp(path)):
                _fail("Specification changed during read", code="semantic.source-changed")
        except sqlite3.Error:
            _fail("Local semantic graph index is unavailable", code="semantic.index-unavailable")
        finally:
            connection.rollback()
            connection.close()
