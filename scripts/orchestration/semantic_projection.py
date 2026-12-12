"""Bounded v2 semantic projections from the local rebuildable graph index."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping

from artifact_store import ArtifactError, _fail
from core import resolve_workspace_root
from semantic_models import workspace_identity
from semantic_index import ensure_model_index, ensure_specification_index, spec_source_id, source_fingerprint
from semantic_queries import binding, decode_cursor, encode_cursor, fits, graph_page, payload, wire, work_budget

SCOPES = frozenset({"roots", "children", "neighbors", "detail", "subtree", "task-links", "resolve-link", "node-view"})
DEFAULT_LIMIT = 50


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _authority(data: Mapping[str, Any]) -> list[dict]:
    knowledge = [{**entry, "id": entry.get("id", f"AUTH-{index:03d}")}
                 for index, entry in enumerate(data.get("source_knowledge", []), 1)]
    return copy.deepcopy([*data.get("obligations", []), *knowledge])


def _detail_obligations(
    node: Mapping[str, Any],
    attached_gaps: list[Mapping[str, Any]],
    obligations_by_id: Mapping[str, Mapping[str, Any]],
    *,
    exclude_ids: set[str] | frozenset[str] = frozenset(),
) -> list[dict]:
    """Resolve node-referenced flowchart obligations for detail global_authority."""
    referenced: list[str] = []
    referenced.extend(str(oid) for oid in node.get("obligation_ids", []) if isinstance(oid, str))
    for io_field in ("inputs", "outputs"):
        for item in node.get(io_field, []):
            if isinstance(item, Mapping):
                referenced.extend(str(oid) for oid in item.get("obligation_ids", []) if isinstance(oid, str))
    for gap in attached_gaps:
        if isinstance(gap, Mapping):
            referenced.extend(str(oid) for oid in gap.get("obligation_ids", []) if isinstance(oid, str))
    resolved: list[dict] = []
    seen = set(exclude_ids)
    for oid in referenced:
        if oid in seen or oid not in obligations_by_id:
            continue
        seen.add(oid)
        resolved.append(copy.deepcopy(dict(obligations_by_id[oid])))
    return resolved


def _flow_adjacency(data: Mapping[str, Any], business: Mapping[str, Any]) -> dict:
    """Index declared evidence and links once, in authored response order."""
    observations, gaps = {}, {}
    observation_targets, gap_targets = {}, {}
    for item in data["business_flow"].get("observations", []):
        observations[item["id"]] = item
        for group in item["targets"]:
            for target in group["ids"]:
                observation_targets.setdefault(target, set()).add(item["id"])
    for item in data["business_flow"].get("gaps", []):
        gaps[item["id"]] = item
        for group in item["targets"]:
            for target in group["ids"]:
                gap_targets.setdefault(target, set()).add(item["id"])
    links, business_links, implementation_links = [], {}, {}
    for action in data["implementation_flow"]["nodes"]:
        targets = {(target, None) for target in action.get("business_target_ids", [])}
        for gap_id in action.get("gap_ids", []):
            targets.update((target, gap_id) for group in gaps[gap_id]["targets"] for target in group["ids"])
        for target, gap_id in sorted(targets, key=lambda pair: (pair[0], pair[1] or "")):
            target_nodes = ({target} if target in business["nodes"] else
                            {business["relations"][target]["source_id"], business["relations"][target]["target_id"]})
            for target_node in sorted(target_nodes):
                position = len(links)
                links.append({"source_view": "implementation", "source_node_id": action["id"],
                              "target_view": "business", "target_node_id": target_node,
                              **({"gap_id": gap_id} if gap_id else {})})
                business_links.setdefault(target_node, set()).add(position)
                implementation_links.setdefault(action["id"], set()).add(position)
    return {"observations": observations, "gaps": gaps,
            "observation_order": {identity: index for index, identity in enumerate(observations)},
            "gap_order": {identity: index for index, identity in enumerate(gaps)},
            "observation_targets": observation_targets, "gap_targets": gap_targets,
            "links": links, "business_links": business_links, "implementation_links": implementation_links}



def _scope(root, kind, identity, view, operation, node_id, depth, limit, cursor, link_mode, link_id):
    if any(not isinstance(value, str) or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", value) is None
           for value in (identity, *([node_id] if node_id is not None else []))):
        _fail("Source and node selectors must be valid semantic IDs", code="semantic.scope")
    if (kind not in {"semantic-model", "specification"} or operation not in SCOPES
            or (kind == "semantic-model" and (view != "model" or operation in {"task-links", "resolve-link", "node-view"}))
            or (kind == "specification" and view not in {"business", "implementation"})
            or (operation == "roots" and node_id is not None) or (operation != "roots" and not node_id)):
        _fail("Flow scope requires the exact source/view/operation/node selector", code="semantic.scope")
    if depth is not None and (operation != "subtree" or type(depth) is not int or not 0 <= depth <= 64):
        _fail("Depth must be a subtree selector from 0 through 64", code="semantic.scope")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= 256):
        _fail("Limit must be from 1 through 256", code="semantic.scope")
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        _fail("Cursor must be nonempty", code="semantic.scope")
    if (link_mode not in {"direct", "descendant"} or (operation == "resolve-link" and not link_id)
            or (link_id is not None and operation != "resolve-link") or (cursor is not None and operation in {"resolve-link", "node-view"})):
        _fail("Exact link resolution requires a link ID and supported mode", code="semantic.scope")
    return {"workspace_id": workspace_identity(root), "source_kind": kind, "source_id": identity,
            "view": view, "operation": operation, **({"node_id": node_id} if node_id else {}),
            **({"depth": 1 if depth is None else depth} if operation == "subtree" else {}),
            "limit": DEFAULT_LIMIT if limit is None else limit, **({"cursor": cursor} if cursor else {}),
            **({"link_mode": link_mode} if operation in {"task-links", "resolve-link"} else {}),
            **({"link_id": link_id} if link_id else {})}


def _base(scope, limits, generation="unavailable", basis=None):
    return {"artifact_type": "semantic-projection", "schema_version": 2, "scope": scope,
            "generation": generation, "limits": limits,
            "basis": basis or {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Requested source is unavailable."},
            "nodes": [], "relations": [], "coverage": {"observations": "unloaded", "children": "partial", "relations": "partial", "tasks": "unloaded"},
            **({"global_authority": []} if scope["source_kind"] == "specification" else {})}


def _refusal(scope, limits, code):
    codes = {"semantic.cursor", "semantic.scope", "semantic.source-changed", "semantic.source-invalid", "semantic.not-found",
             "semantic.node-view-ambiguous", "semantic.item-too-large", "semantic.index-unavailable", "semantic.link-unavailable", "semantic.work-limit"}
    code = code if code in codes else "semantic.source-invalid"
    # Source authority cannot be silently abbreviated to fit a refusal. Empty
    # authority here is explicitly unavailable, never a complete source result.
    safe_scope = dict(scope)
    result = _base(safe_scope, limits)
    result["coverage"].update(observations="unavailable", children="unavailable", relations="unavailable")
    result["diagnostic"] = {"code": code, "message": {
        "semantic.cursor": "Cursor does not match the exact selected source generation and scope.",
        "semantic.item-too-large": "Selected indivisible content exceeds this byte budget; increase max-bytes or select a narrower surface.",
        "semantic.work-limit": "SQL work budget exhausted; narrow the selected scope.",
        "semantic.link-unavailable": "Exact task link is no longer admitted by the current source inputs."
    }.get(code, "Selected semantic source or operation is unavailable; recheck the exact source and selectors."), "retryable": code not in {"semantic.scope", "semantic.not-found"}}
    return result


def _task_page(connection, identity, source, scope, result, bound, state, task_source):
    if state["phase"] not in {"nodes", "tasks"}:
        _fail("Cursor phase does not match task operation", code="semantic.cursor")
    params = {"spec": identity, "source": source, "node": scope["node_id"], "after": state["after"], "count": scope["limit"] + 1,
              "mode": scope["link_mode"], "bytes": result["limits"]["max_bytes"], "link": scope.get("link_id")}
    exact = "AND link_id=:link" if scope["operation"] == "resolve-link" else "AND link_id>:after"
    rows = connection.execute(f"""SELECT linked_node AS node_id,link_id FROM task_link_scopes
        WHERE spec_id=:spec AND source_id=:source AND node_id=:node AND mode=:mode {exact}
        ORDER BY link_id LIMIT :count""", params).fetchall()
    def reference(row):
        value = connection.execute("""SELECT CASE WHEN length(CAST(reference AS BLOB))<=? THEN reference END
            FROM task_links WHERE spec_id=? AND node_id=? AND link_id=?""",
            (params["bytes"], identity, row["node_id"], row["link_id"])).fetchone()
        if value is None or value[0] is None:
            _fail("Task reference exceeds the byte budget", code="semantic.item-too-large")
        return json.loads(value[0])
    result["coverage"].update(children="unloaded", relations="unloaded", tasks=task_source["coverage"])
    if scope["operation"] == "resolve-link":
        if len(rows) != 1:
            _fail("Exact task link is unavailable", code="semantic.link-unavailable")
        result["resolved_link"] = {"link_id": rows[0]["link_id"], "reference": reference(rows[0])}
    else:
        result["task_links"] = {"mode": scope["link_mode"], "entries": []}
        for row in rows[:scope["limit"]]:
            entry = {"link_id": row["link_id"], "node_id": row["node_id"], "reference": reference(row)}
            result["task_links"]["entries"].append(entry)
            result["next_cursor"] = encode_cursor(bound, {"phase": "tasks", "after": row["link_id"]})
            if not fits(result):
                result["task_links"]["entries"].pop()
                if not result["task_links"]["entries"]:
                    _fail("Task entry exceeds the response budget", code="semantic.item-too-large")
                result["next_cursor"] = encode_cursor(bound, {"phase": "tasks", "after": result["task_links"]["entries"][-1]["link_id"]})
                result["coverage"]["tasks"] = "partial"
                return result
        if len(rows) > scope["limit"]:
            result["coverage"]["tasks"] = "partial"
        else:
            result.pop("next_cursor", None)
    return result


class ProjectionReader:
    """Ephemeral query owner; canonical sources and task inventories stay unloaded."""
    def read(self, root: Path, kind: str, identity: str, *, view: str | None = "model", operation: str = "roots",
             node_id: str | None = None, depth: int | None = None, limit: int | None = None, cursor: str | None = None,
             max_nodes: int = 128, max_relations: int = 128, max_bytes: int = 65536,
             link_mode: str = "direct", link_id: str | None = None) -> dict:
        root = root.resolve()
        for value, lower, upper in ((max_nodes, 2, 256), (max_relations, 1, 256), (max_bytes, 1024, 262144)):
            if type(value) is not int or not lower <= value <= upper:
                _fail("Projection hard limit is outside its supported range", code="semantic.scope")
        limits = {"max_nodes": max_nodes, "max_relations": max_relations, "max_bytes": max_bytes}
        requested_view = view
        if kind == "specification" and operation == "node-view" and view is None:
            view = "business"  # Diagnostic envelope until the indexed unique-view lookup resolves.
        scope = _scope(root, kind, identity, view, operation, node_id, depth, limit, cursor, link_mode, link_id)
        if not fits(_refusal(scope, limits, "semantic.item-too-large")):
            _fail("Selectors cannot fit the requested byte budget", code="semantic.scope")
        try:
            manager = ensure_model_index(root, identity) if kind == "semantic-model" else ensure_specification_index(root, identity)
            with manager as connection:
                source = identity if kind == "semantic-model" else spec_source_id(identity, view)
                with work_budget(connection):
                    if operation == "node-view":
                        views = [item for item in ("business", "implementation") if connection.execute("SELECT 1 FROM nodes WHERE source_id=? AND id=?",
                            (spec_source_id(identity, item), node_id)).fetchone()]
                        if len(views) != 1:
                            _fail("Node view is ambiguous or unavailable", code="semantic.node-view-ambiguous" if views else "semantic.not-found")
                        if requested_view is not None and requested_view != views[0]:
                            _fail("Node is absent from the selected view", code="semantic.not-found")
                        scope["view"] = view = views[0]
                        source = spec_source_id(identity, view)
                    row = connection.execute("SELECT generation,CASE WHEN length(CAST(metadata AS BLOB))<=? THEN metadata END AS metadata FROM sources WHERE source_id=?", (max_bytes, source)).fetchone()
                    if row["metadata"] is None:
                        _fail("Source metadata exceeds byte budget", code="semantic.item-too-large")
                    metadata = json.loads(row["metadata"])
                    if kind == "semantic-model" and metadata.get("workspace_id") != scope["workspace_id"]:
                        _fail("Semantic source belongs to another workspace", code="semantic.source-invalid")
                    basis = metadata.get("basis")
                    if not isinstance(basis, dict):
                        _fail("Derived source basis is unavailable", code="semantic.index-unavailable")
                    result = _base(scope, limits, row["generation"], basis)
                    if kind == "specification":
                        result["global_authority"] = payload(connection, "contexts", source, "_authority", max_bytes)
                    if metadata.get("legacy"):
                        result["coverage"].update(observations="unavailable", children="unavailable", relations="unavailable")
                        if not fits(result):
                            _fail("Legacy authority exceeds budget", code="semantic.item-too-large")
                        return result
                    if node_id and not connection.execute("SELECT 1 FROM nodes WHERE source_id=? AND id=?", (source, node_id)).fetchone():
                        _fail("Selected semantic node is not declared", code="semantic.not-found")
                task_source = None
                if operation in {"task-links", "resolve-link"}:
                    from semantic_task_links import ensure_task_index
                    task_source = ensure_task_index(connection, root, identity)
                    result["generation"] = _hash([row["generation"], task_source["generation"]])
                with work_budget(connection):
                    bound = binding(scope, result["generation"], limits)
                    state = decode_cursor(cursor, bound)
                    if operation == "node-view":
                        result["node_view"] = {"node_id": node_id, "view": view}
                        result["coverage"].update(children="unloaded", relations="unloaded")
                    elif task_source is not None:
                        result = _task_page(connection, identity, source, scope, result, bound, state, task_source)
                    else:
                        if operation == "detail":
                            result["selected_detail"] = payload(connection, "node_details", source, node_id, max_bytes)
                            context = payload(connection, "contexts", source, node_id, max_bytes)
                            if context is not None:
                                if kind == "semantic-model":
                                    result["selected_detail"]["context"] = context
                                else:
                                    result.update({key: value for key, value in context.items() if value})
                            if kind == "specification":
                                extra_authority = payload(connection, "contexts", source, "_detail_authority:" + node_id, max_bytes)
                                if extra_authority:
                                    seen_authority = {
                                        item["id"] for item in result["global_authority"]
                                        if isinstance(item, Mapping) and "id" in item
                                    }
                                    result["global_authority"] = [
                                        *result["global_authority"],
                                        *(
                                            item for item in extra_authority
                                            if isinstance(item, Mapping) and item.get("id") not in seen_authority
                                        ),
                                    ]
                                result["coverage"]["observations"] = "complete"
                        result = graph_page(connection, source, scope, result, bound, state)
                    if not fits(result):
                        _fail("Response exceeds byte budget", code="semantic.item-too-large")
                if kind == "semantic-model":
                    current = connection.execute("SELECT fingerprint,manifest FROM sources WHERE source_id=?", (source,)).fetchone()
                    if source_fingerprint(root, identity, json.loads(current["manifest"])) != current["fingerprint"]:
                        _fail("Model changed during read", code="semantic.source-changed")
                if task_source:
                    from semantic_task_links import task_inputs_current
                    if not task_inputs_current(connection, root, identity):
                        _fail("Task inputs changed during read", code="semantic.source-changed")
                return result
        except ArtifactError as error:
            result = _refusal(scope, limits, error.diagnostic["code"])
            return result
        except (OSError, ValueError):
            return _refusal(scope, limits, "semantic.index-unavailable")


_reader = ProjectionReader()


def read_projection(args, kind: str) -> dict:
    # Selector errors remain malformed CLI usage, outside the operational envelope.
    if kind == "specification" and args.scope != "node-view" and args.view is None:
        _fail("--view is required except for node-view", code="semantic.scope")
    return _reader.read(resolve_workspace_root(args), kind, args.id, view=args.view if kind == "specification" else "model",
                        operation=args.scope, node_id=args.node_id, depth=args.depth, limit=args.limit, cursor=args.cursor,
                        max_nodes=args.max_nodes, max_relations=args.max_relations, max_bytes=args.max_bytes,
                        link_mode=args.link_mode, link_id=args.link_id)


def cmd_read_semantic_model(args) -> None:
    print(wire(read_projection(args, "semantic-model")), end="")


def cmd_read_spec_flow(args) -> None:
    print(wire(read_projection(args, "specification")), end="")
