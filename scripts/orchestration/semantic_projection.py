"""Demand-scoped semantic projections over one loaded canonical source."""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from artifact_store import _fail, family_policy, load_catalog
from core import resolve_workspace_root
from flow_specs import build_task_map, flow_nodes, is_flow_spec, validate_graph, validate_specification
from planning import located
from semantic_models import CATALOG, model_path, read_model_record, workspace_identity

SCOPES = frozenset({"roots", "children", "neighbors", "detail", "subtree"})
SUMMARY_FIELDS = ("id", "title", "summary", "repository_ids", "kind", "parent_id", "entity_ref", "semantic_state")
DEFAULT_LIMIT = 100


def _stamp(path: Path) -> tuple | None:
    try:
        stat = path.stat()
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except FileNotFoundError:
        return None


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _summary(node: Mapping[str, Any], *, boundary: bool = False) -> dict[str, Any]:
    return {**{field: copy.deepcopy(node[field]) for field in SUMMARY_FIELDS if field in node},
            **({"boundary": True} if boundary else {})}


def _page(ids: list[str], scope: dict, digest: str, cursor: str | None, limit: int) -> tuple[list[str], str | None]:
    binding = _hash({"scope": {key: value for key, value in scope.items() if key != "cursor"}, "digest": digest})
    offset = 0
    if cursor is not None:
        try:
            parsed = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if (set(parsed) != {"binding", "offset"} or parsed["binding"] != binding
                    or type(parsed["offset"]) is not int or not 0 <= parsed["offset"] < len(ids)):
                raise ValueError()
            offset = parsed["offset"]
        except (ValueError, TypeError, KeyError, UnicodeError, binascii.Error):
            _fail("Cursor does not match the exact source basis and scope", code="semantic.cursor")
    end = offset + limit
    next_cursor = (base64.urlsafe_b64encode(json.dumps({"binding": binding, "offset": end}, separators=(",", ":")).encode()).decode().rstrip("=")
                   if end < len(ids) else None)
    return ids[offset:end], next_cursor


def _scope(root: Path, source_kind: str, identity: str, view: str, operation: str,
           node_id: str | None, depth: int | None, limit: int | None, cursor: str | None) -> dict:
    if operation not in SCOPES or (operation == "roots" and node_id is not None) or (operation != "roots" and not node_id):
        _fail("Flow scope requires the exact operation/node selector", code="semantic.scope")
    if depth is not None and (operation != "subtree" or type(depth) is not int or depth < 0):
        _fail("Depth is a non-negative subtree selector", code="semantic.scope")
    if limit is not None and (type(limit) is not int or limit < 1):
        _fail("Limit must be a positive integer", code="semantic.scope")
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        _fail("Cursor must be non-empty", code="semantic.cursor")
    return {"workspace_id": workspace_identity(root), "source_kind": source_kind, "source_id": identity,
            "view": view, "operation": operation, **({"node_id": node_id} if node_id else {}),
            **({"depth": 1 if depth is None else depth} if operation == "subtree" else {}),
            "limit": DEFAULT_LIMIT if limit is None else limit, **({"cursor": cursor} if cursor else {})}


def _unavailable(scope: dict, message: str, authority: list | None = None) -> dict:
    return {"artifact_type": "semantic-projection", "schema_version": 1, "scope": scope,
            "basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": message},
            "nodes": [], "relations": [],
            "coverage": {"observations": "unavailable", "children": "unavailable", "relations": "unavailable", "tasks": "unloaded"},
            **({"global_authority": authority or []} if scope["source_kind"] == "specification" else {})}


def _authority(data: Mapping[str, Any]) -> list[dict]:
    knowledge = [{**entry, "id": entry.get("id", f"AUTH-{index:03d}")}
                 for index, entry in enumerate(data.get("source_knowledge", []), 1)]
    return copy.deepcopy([*data.get("obligations", []), *knowledge])


def _basis(record: Mapping[str, Any], source_kind: str) -> dict:
    data = record["data"]
    authored = data.get("basis") if source_kind == "semantic-model" else data["business_flow"]["source_basis"]
    if authored:
        return copy.deepcopy(authored)
    return {"kind": "authored", "availability": "available", "summary": "Current authored semantic slice: " + data["title"],
            "repository_ids": sorted({repository for node in data["nodes"] for repository in node["repository_ids"]}),
            "revision": "sha256:" + record["digest"]}


def _descendants(graph: Mapping[str, Any], identities: set[str]) -> set[str]:
    pending, result = list(identities), set(identities)
    while pending:
        for child in graph["children"].get(pending.pop(), []):
            if child not in result:
                result.add(child)
                pending.append(child)
    return result


def _selection(graph: Mapping[str, Any], scope: Mapping[str, Any]) -> list[str]:
    nodes, operation = graph["nodes"], scope["operation"]
    identity = scope.get("node_id")
    if identity is not None and identity not in nodes:
        _fail("Selected semantic node is not declared in this view", code="semantic.node-not-found")
    if operation == "roots":
        return sorted(identity for identity, node in nodes.items() if "parent_id" not in node)
    if operation == "children":
        return sorted(graph["children"].get(identity, []))
    if operation == "detail":
        return [identity]
    if operation == "neighbors":
        related = {endpoint for relation_id in graph["endpoints"].get(identity, [])
                   for endpoint in (graph["relations"][relation_id]["source_id"], graph["relations"][relation_id]["target_id"])}
        return sorted(related - {identity})
    selected, frontier = {identity}, {identity}
    for _ in range(scope["depth"]):
        frontier = {child for parent in frontier for child in graph["children"].get(parent, [])}
        selected.update(frontier)
        if not frontier:
            break
    return sorted(selected)


def _relations(graph: Mapping[str, Any], selected: set[str], scope: Mapping[str, Any]) -> tuple[list[dict], set[str]]:
    collapsed = scope["operation"] in {"roots", "children", "subtree"}
    included = _descendants(graph, selected) if collapsed else set(selected)
    if scope["operation"] == "neighbors":
        included.add(scope["node_id"])
    candidate_ids = {relation for identity in included for relation in graph["endpoints"].get(identity, [])}
    def owner(identity):
        current = identity
        while current not in selected:
            if not collapsed or "parent_id" not in graph["nodes"][current]:
                return None
            current = graph["nodes"][current]["parent_id"]
        return current
    result, endpoints = [], set()
    for identity in sorted(candidate_ids):
        relation = graph["relations"][identity]
        source, target = relation["source_id"], relation["target_id"]
        if scope["operation"] == "neighbors":
            visible = scope["node_id"] in {source, target} and bool({source, target} & selected)
            visible = visible or (source == target == scope["node_id"])
        else:
            left, right = owner(source), owner(target)
            visible = (left is not None or right is not None) and (left != right or {source, target} <= selected)
        if visible:
            # Relations retain actual endpoint identities, direction and conditions.
            result.append(copy.deepcopy(relation))
            endpoints.update((source, target))
    return result, endpoints - selected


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


class ProjectionReader:
    """One ephemeral loaded-source and task context; no persistent cache owner."""
    def __init__(self):
        self.loaded = None
        self.task_context = None

    def _load(self, root: Path, kind: str, identity: str):
        if kind == "semantic-model":
            path = model_path(root, identity)
        else:
            # Exact family location lookup; it never scans task/phase trees.
            from artifact_store import artifact_locations
            policy = family_policy(load_catalog(CATALOG), "specification")
            present = [entry["path"] for entry in artifact_locations(policy, {"workspace_root": root}, identity=identity)
                       if entry["path"].exists()]
            if len(present) > 1:
                _fail("Ambiguous specification identity", code="identity.duplicate")
            path = present[0] if present else None
        key = (root, kind, identity, path, _stamp(path) if path else None, workspace_identity(root))
        if self.loaded is not None and self.loaded["key"] == key:
            return self.loaded
        record = read_model_record(root, identity) if kind == "semantic-model" else located(root, "specification", identity, catalog=CATALOG)
        if record is None:
            loaded = {"key": key, "record": None, "graphs": {}}
        elif kind == "semantic-model":
            loaded = {"key": key, "record": record, "graphs": {"model": record["graph"]}}
        elif is_flow_spec(record["data"]):
            validate_specification(record["data"])
            nodes = {node["id"]: node for node in flow_nodes(record["data"])}
            loaded = {"key": key, "record": record, "graphs": {
                "business": validate_graph(record["data"]["business_flow"], source_nodes=nodes),
                "implementation": validate_graph(record["data"]["implementation_flow"], source_nodes=nodes)}}
            loaded["flow_adjacency"] = _flow_adjacency(record["data"], loaded["graphs"]["business"])
        else:
            loaded = {"key": key, "record": record, "graphs": {}}
        self.loaded = loaded
        return loaded

    def _tasks(self, root: Path, record: dict) -> dict:
        topology = sorted((node["id"], node.get("parent_id")) for node in flow_nodes(record["data"]))
        key = (root, record["identity"], _hash(topology))
        previous = self.task_context
        if previous and previous["key"] == key and all(_stamp(path) == stamp for path, stamp in previous["inputs"].items()):
            return copy.deepcopy(previous["map"])
        inputs, plans, tasks, lights, problems, available = {}, {}, [], [], False, False
        def index(family):
            nonlocal problems, available
            policy = family_policy(load_catalog(CATALOG), family)
            path = root / policy["index"]["path"]
            inputs[path] = _stamp(path)
            if path.resolve() != path.absolute() or inputs[path] is None:
                problems = True
                return []
            try:
                rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
                if any(not isinstance(row, dict) for row in rows):
                    raise ValueError()
                available = True
                return rows
            except (OSError, ValueError, UnicodeError):
                problems = True
                return []
        def exact(family, identity, bindings=None):
            nonlocal problems
            from artifact_store import artifact_locations
            policy = family_policy(load_catalog(CATALOG), family)
            try:
                for entry in artifact_locations(policy, {"workspace_root": root}, identity=identity, bindings=bindings):
                    inputs[entry["path"]] = _stamp(entry["path"])
                item = located(root, family, identity, catalog=CATALOG, bindings=bindings)
                if item is None:
                    problems = True
                return item
            except (OSError, SystemExit, ValueError):
                problems = True
                return None
        known_nodes = {node["id"] for node in flow_nodes(record["data"])}
        for row in index("root-plan"):
            if row.get("source_spec_id") != record["identity"]:
                continue
            plan = exact("root-plan", str(row.get("id") or ""), {"source_spec": record["identity"]})
            if plan is None:
                continue
            plans[plan["identity"]] = record["identity"]
            for phase_ref in plan["data"]["phase_index"]:
                phase = exact("phase", phase_ref["id"], {"plan": plan["identity"]})
                if phase is None:
                    continue
                for task_ref in phase["data"]["task_index"]:
                    task = exact("task", task_ref["id"], {"plan": plan["identity"], "phase": phase["identity"]})
                    if task is not None:
                        ids = task["data"].get("source_node_ids", [])
                        if not ids or set(ids) - known_nodes:
                            problems = True
                        else:
                            tasks.append(task["data"])
        for row in index("task-plan"):
            if row.get("source_spec_id") != record["identity"]:
                continue
            light = exact("task-plan", str(row.get("id") or ""), {"source_spec": record["identity"]})
            if light is not None:
                if (light["data"]["schema_version"] != 2 or
                        any(set(step.get("source_node_ids", [])) - known_nodes for step in light["data"].get("steps", []))):
                    problems = True
                else:
                    lights.append(light["data"])
        coverage = "partial" if problems and available else "unavailable" if problems else "complete"
        task_map = build_task_map(record["data"], tasks=tasks, light_plans=lights, plan_sources=plans, coverage=coverage)
        self.task_context = {"key": key, "inputs": inputs, "map": task_map}
        return copy.deepcopy(task_map)

    def read(self, root: Path, kind: str, identity: str, *, view: str = "model", operation: str = "roots",
             node_id: str | None = None, depth: int | None = None, limit: int | None = None, cursor: str | None = None) -> dict:
        root = root.resolve()
        if (kind not in {"semantic-model", "specification"} or (kind == "semantic-model" and view != "model")
                or (kind == "specification" and view not in {"business", "implementation"})):
            _fail("Source kind and flow view do not match", code="semantic.scope")
        scope = _scope(root, kind, identity, view, operation, node_id, depth, limit, cursor)
        loaded = self._load(root, kind, identity)
        record = loaded["record"]
        if record is None:
            return _unavailable(scope, "Requested authored source is unavailable.")
        if view not in loaded["graphs"]:
            return _unavailable(scope, "The supported legacy specification declares no semantic flow.", _authority(record["data"]))
        graph = loaded["graphs"][view]
        ids = _selection(graph, scope)
        selected, next_cursor = _page(ids, scope, record["digest"], cursor, scope["limit"])
        relations, boundary = _relations(graph, set(selected), scope)
        result = {"artifact_type": "semantic-projection", "schema_version": 1, "scope": scope,
                  "basis": _basis(record, kind), "nodes": [_summary(graph["nodes"][identity]) for identity in selected]
                  + [_summary(graph["nodes"][identity], boundary=True) for identity in sorted(boundary)],
                  "relations": relations, "coverage": {"observations": "unloaded",
                    "children": "unloaded" if operation in {"detail", "neighbors"} else "partial" if cursor or next_cursor else "complete",
                    "relations": "partial" if cursor or next_cursor else "complete", "tasks": "unloaded"}}
        if next_cursor:
            result["next_cursor"] = next_cursor
        if operation == "detail":
            result["selected_detail"] = copy.deepcopy(graph["nodes"][node_id])
        if kind == "specification":
            data = record["data"]
            adjacency = loaded["flow_adjacency"]
            result["global_authority"] = _authority(data)
            if operation == "roots":
                result["task_map"] = self._tasks(root, record)
                result["coverage"]["tasks"] = result["task_map"]["coverage"]
            if operation == "detail":
                targets = set(selected) | {relation["id"] for relation in relations}
                gap_ids = set(graph["nodes"][node_id].get("gap_ids", []))
                observation_ids = set()
                for target in targets:
                    gap_ids.update(adjacency["gap_targets"].get(target, ()))
                    observation_ids.update(adjacency["observation_targets"].get(target, ()))
                gaps = [adjacency["gaps"][identity] for identity in sorted(gap_ids, key=adjacency["gap_order"].__getitem__)]
                observation_ids.update(identity for gap in gaps for identity in gap.get("observation_ids", []))
                observations = [adjacency["observations"][identity] for identity in
                                sorted(observation_ids, key=adjacency["observation_order"].__getitem__)]
                if observations:
                    result["observations"] = copy.deepcopy(observations)
                if gaps:
                    result["gaps"] = copy.deepcopy(gaps)
                result["coverage"]["observations"] = "complete"
            link_ids = {position for identity in selected for position in adjacency[view + "_links"].get(identity, ())}
            links = [copy.deepcopy(adjacency["links"][position]) for position in sorted(link_ids)]
            if links:
                result["cross_view_links"] = links
        return result


_reader = ProjectionReader()


def read_projection(args, kind: str) -> dict:
    return _reader.read(resolve_workspace_root(args), kind, args.id, view=args.view if kind == "specification" else "model",
                        operation=args.scope, node_id=args.node_id, depth=args.depth, limit=args.limit, cursor=args.cursor)


def cmd_read_semantic_model(args) -> None:
    print(json.dumps(read_projection(args, "semantic-model"), ensure_ascii=False, sort_keys=True))


def cmd_read_spec_flow(args) -> None:
    print(json.dumps(read_projection(args, "specification"), ensure_ascii=False, sort_keys=True))
