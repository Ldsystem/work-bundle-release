"""Finite indexed graph selection and complete-page continuation mechanics."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sqlite3
from contextlib import contextmanager

from artifact_store import _fail

MAX_SQL_STEPS = 2_000_000


def wire(value) -> str:
    """The exact public serialization, including its terminating newline."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n"


def binding(scope, generation, limits):
    value = {"scope": {key: item for key, item in scope.items() if key != "cursor"}, "generation": generation, "limits": limits}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def encode_cursor(bound, state):
    return base64.urlsafe_b64encode(json.dumps([bound, state], separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor, bound):
    if cursor is None:
        return {"phase": "nodes", "after": ""}
    try:
        if len(cursor) > 4096:
            raise ValueError()
        value = json.loads(base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True))
        if not isinstance(value, list) or len(value) != 2 or value[0] != bound:
            raise ValueError()
        state = value[1]
        if (set(state) != {"phase", "after"} or state["phase"] not in {"nodes", "edges", "tasks"}
                or not isinstance(state["after"], str) or len(state["after"]) > 1024):
            raise ValueError()
        return state
    except (ValueError, TypeError, KeyError, binascii.Error, UnicodeError):
        _fail("Cursor does not match the exact selected generation and scope", code="semantic.cursor")


@contextmanager
def work_budget(connection, max_steps=None):
    remaining = MAX_SQL_STEPS if max_steps is None else max_steps
    def progress():
        nonlocal remaining
        remaining -= 1
        return int(remaining <= 0)
    connection.set_progress_handler(progress, 1)
    try:
        yield
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            _fail("SQL work budget exhausted; narrow the selected scope", code="semantic.work-limit")
        raise
    finally:
        connection.set_progress_handler(None, 0)


def payload(connection, table, source, identity, max_bytes, field="payload", *, scope_parent=None):
    # CASE prevents transferring/decoding an oversized indivisible payload.
    where = "source_id=? AND scope_parent=? AND id=?" if scope_parent is not None else "source_id=? AND id=?"
    params = (max_bytes, source, scope_parent, identity) if scope_parent is not None else (max_bytes, source, identity)
    row = connection.execute(f"SELECT CASE WHEN length(CAST({field} AS BLOB))<=? THEN {field} END FROM {table} WHERE {where}",
                             params).fetchone()
    if row is None:
        return None
    if row[0] is None:
        _fail("Selected payload exceeds the byte budget", code="semantic.item-too-large")
    return json.loads(row[0])


def _uses_level_relations(scope):
    return scope["source_kind"] == "semantic-model" and scope["operation"] in {"roots", "children"}


def selection(scope):
    operation = scope["operation"]
    identity = scope.get("node_id")
    if operation == "roots":
        return "SELECT id FROM nodes WHERE source_id=:source AND parent_id IS NULL"
    if operation == "children":
        return "SELECT id FROM nodes WHERE source_id=:source AND parent_id=:node"
    if operation == "detail":
        return "SELECT id FROM nodes WHERE source_id=:source AND id=:node"
    if operation == "subtree":
        return "SELECT node_id AS id FROM ancestors INDEXED BY ancestors_page WHERE source_id=:source AND ancestor_id=:node AND depth<=:depth"
    return "SELECT neighbor_id AS id FROM neighbors WHERE source_id=:source AND node_id=:node"



def parameters(scope, source):
    return {"source": source, "node": scope.get("node_id"), "depth": scope.get("depth", 1)}


def node_rows(connection, source, scope, after, count):
    return connection.execute(f"WITH selected AS ({selection(scope)}) SELECT id FROM selected WHERE id>:after ORDER BY id LIMIT :count",
        {**parameters(scope, source), "after": after, "count": count}).fetchall()


def edge_rows(connection, source, scope, after, count):
    if _uses_level_relations(scope):
        scope_parent = "" if scope["operation"] == "roots" else scope["node_id"]
        return connection.execute(
            "SELECT id FROM level_relations WHERE source_id=:source AND scope_parent=:scope_parent AND id>:after ORDER BY id LIMIT :count",
            {"source": source, "scope_parent": scope_parent, "after": after, "count": count},
        ).fetchall()
    params = {**parameters(scope, source), "after": after, "count": count}
    if scope["operation"] == "neighbors":
        sql = "SELECT relation_id AS id FROM node_relations WHERE source_id=:source AND node_id=:node AND relation_id>:after ORDER BY relation_id LIMIT :count"
    else:
        collapsed = scope["operation"] in {"roots", "children", "subtree"}
        if collapsed:
            operation = scope["operation"]
            selected = ("n.parent_id IS NULL" if operation == "roots" else "n.parent_id=:node" if operation == "children" else
                        "EXISTS (SELECT 1 FROM ancestors sa WHERE sa.source_id=:source AND sa.ancestor_id=:node AND sa.node_id=n.id AND sa.depth<=:depth)")
            def owner(endpoint):
                return f"""(SELECT n.id FROM ancestors a INDEXED BY ancestors_owner CROSS JOIN nodes n ON n.source_id=a.source_id AND n.id=a.ancestor_id
                    WHERE a.source_id=:source AND a.node_id=r.{endpoint} AND {selected} ORDER BY a.depth LIMIT 1)"""
            # Keyset scan of the relation PK: SQLite stops at LIMIT or the fixed
            # instruction budget. No complete descendant/candidate set is sorted
            # or materialized before the first relation can be returned.
            candidate = ("relations r" if operation == "roots" else
                         "ancestor_relations ar CROSS JOIN relations r ON r.source_id=ar.source_id AND r.id=ar.relation_id")
            restriction = "r.id>:after" if operation == "roots" else "ar.source_id=:source AND ar.ancestor_id=:node AND ar.relation_id>:after"
            sql = f"""SELECT r.id FROM {candidate} WHERE r.source_id=:source AND {restriction} AND
                ({owner('source_node')} IS NOT {owner('target_node')} OR
                (EXISTS (SELECT 1 FROM nodes n WHERE n.source_id=:source AND n.id=r.source_node AND {selected}) AND
                 EXISTS (SELECT 1 FROM nodes n WHERE n.source_id=:source AND n.id=r.target_node AND {selected})))
                ORDER BY {"r.id" if operation == "roots" else "ar.relation_id"} LIMIT :count"""
        else:
            sql = "SELECT relation_id AS id FROM node_relations WHERE source_id=:source AND node_id=:node AND relation_id>:after ORDER BY relation_id LIMIT :count"
    return connection.execute(sql, params).fetchall()


def fits(result):
    return len(wire(result).encode("utf-8")) <= result["limits"]["max_bytes"]


def graph_page(connection, source, scope, result, bound, state):
    maximum = result["limits"]
    def continuation(phase, after):
        result["next_cursor"] = encode_cursor(bound, {"phase": phase, "after": after})
    def oversized():
        _fail("Selected indivisible payload exceeds the response budget", code="semantic.item-too-large")
    if not fits(result):
        oversized()
    if state["phase"] not in {"nodes", "edges"}:
        _fail("Cursor phase does not match graph operation", code="semantic.cursor")
    if state["phase"] == "nodes":
        rows = node_rows(connection, source, scope, state["after"], min(scope["limit"], maximum["max_nodes"]) + 1)
        capacity = min(scope["limit"], maximum["max_nodes"])
        for row in rows[:capacity]:
            node = payload(connection, "nodes", source, row["id"], maximum["max_bytes"], "summary")
            result["nodes"].append(node)
            links = None
            if scope["source_kind"] == "specification" and scope["operation"] != "detail":
                links = payload(connection, "contexts", source, "_links:" + row["id"], maximum["max_bytes"])
                if links:
                    result.setdefault("cross_view_links", []).extend(links)
            continuation("nodes", row["id"])
            if not fits(result):
                result["nodes"].pop()
                if links:
                    del result["cross_view_links"][-len(links):]
                    if not result["cross_view_links"]:
                        result.pop("cross_view_links")
                if not result["nodes"]:
                    oversized()
                continuation("nodes", result["nodes"][-1]["id"])
                return result
        if len(rows) > capacity:
            result["coverage"]["children"] = "partial"
            return result
        # Primary selection is now exhausted. One cursor subsequently advances
        # deferred relations, including pages containing only boundary stubs.
        state = {"phase": "edges", "after": ""}
        result.pop("next_cursor", None)
    result["coverage"]["children"] = "unloaded" if scope["operation"] in {"detail", "neighbors"} else "complete"
    use_level = _uses_level_relations(scope)
    level_scope_parent = ("" if scope["operation"] == "roots" else scope["node_id"]) if use_level else None
    rows = edge_rows(connection, source, scope, state["after"], maximum["max_relations"] + 1)
    after = state["after"]
    for row in rows[:maximum["max_relations"]]:
        relation = payload(connection, "level_relations" if use_level else "relations",
                           source, row["id"], maximum["max_bytes"], scope_parent=level_scope_parent)
        ids = {node["id"] for node in result["nodes"]}
        missing = sorted({relation["source_id"], relation["target_id"]} - ids)
        if len(ids) + len(missing) > maximum["max_nodes"]:
            continuation("edges", after)
            return result
        stubs = [dict(payload(connection, "nodes", source, item, maximum["max_bytes"], "summary"), boundary=True) for item in missing]
        result["nodes"].extend(stubs)
        result["relations"].append(relation)
        continuation("edges", row["id"])
        if not fits(result):
            if stubs:
                del result["nodes"][-len(stubs):]
            result["relations"].pop()
            if not result["nodes"] and not result["relations"]:
                oversized()
            continuation("edges", after)
            return result
        after = row["id"]
    if len(rows) > maximum["max_relations"]:
        continuation("edges", after)
    else:
        result.pop("next_cursor", None)
        result["coverage"]["relations"] = "complete"
    return result
