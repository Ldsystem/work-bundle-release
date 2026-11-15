"""Normalized specification authority and declared graph mechanics.

Agents author meaning, gap classifications and obligation allocation. This module
checks identities/references and reads that supplied authority without expanding it.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from artifact_store import ArtifactError, _fail, parse_markdown_artifact, parse_yaml_mapping, parse_yaml_value


def is_flow_spec(data: Mapping[str, Any]) -> bool:
    return data.get("artifact_type") == "specification" and data.get("schema_version") == 2


def _front_matter(text: str) -> bool:
    return text.startswith("---\n") and "\n---\n" in text[4:]


def read_source(path: Path, *, representation: str | None = None) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    markdown = representation == "markdown-front-matter" or (representation is None and _front_matter(text))
    return (parse_markdown_artifact(text, source=str(path)) if markdown
            else (parse_yaml_mapping(text, source=str(path)), ""))


def semantic_input(path: Path, structural_fields: set[str], label: str, *,
                   override_code: str = "artifact.invalid") -> tuple[dict[str, Any], str, int]:
    text = path.read_text(encoding="utf-8")
    if _front_matter(text):
        data, body = parse_markdown_artifact(text, source=str(path))
        version = 1
    else:
        try:
            parsed = parse_yaml_value(text, source=str(path))
        except ArtifactError:
            if path.suffix.lower() in {".yaml", ".yml", ".json"}:
                raise
            parsed = None
        data, body, version = (parsed, "", 2) if isinstance(parsed, dict) else ({}, text, 1)
    overrides = sorted(structural_fields.intersection(data))
    if overrides:
        _fail(f"{label} semantic input contains structural field override: " + ", ".join(overrides), code=override_code)
    return data, body, version


def _unique(items: Iterable[Mapping[str, Any]], label: str) -> dict[str, Mapping[str, Any]]:
    result = {}
    for item in items:
        identity = item["id"]
        if identity in result:
            _fail(f"Duplicate {label} ID: {identity}", code="semantic.duplicate-id")
        result[identity] = item
    return result


def flow_nodes(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [node for view in ("business_flow", "implementation_flow")
            for node in data.get(view, {}).get("nodes", [])]


def obligation_definitions(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [*data.get("obligations", []),
            *(item for node in flow_nodes(data) for item in node.get("obligations", []))]


def _resolve(references: Iterable[str], available: Mapping[str, Any] | set[str], label: str) -> None:
    missing = sorted(set(references) - set(available))
    if missing:
        _fail(f"Unresolved {label}: {', '.join(missing)}", code="semantic.dangling-reference")


def _obligation_links(value: Any, available: set[str]) -> None:
    if isinstance(value, Mapping):
        _resolve(value.get("obligation_ids", []), available, "obligation IDs")
        if "obligation_id" in value:
            _resolve([value["obligation_id"]], available, "knowledge authority")
        for child in value.values():
            _obligation_links(child, available)
    elif isinstance(value, list):
        for child in value:
            _obligation_links(child, available)


def validate_graph(graph: Mapping[str, Any], *, source_nodes: Mapping[str, Any] | None = None,
                   obligation_ids: set[str] | None = None) -> dict[str, Any]:
    """Validate one containment graph; directed flow loops remain permitted."""
    nodes = _unique(graph.get("nodes", []), "node")
    relations = _unique(graph.get("relations", []), "relation")
    if set(nodes) & set(relations):
        _fail("Node and relation IDs overlap in one view", code="semantic.duplicate-id")
    children: dict[str, list[str]] = {}
    endpoints: dict[str, list[str]] = {}
    for identity, node in nodes.items():
        parent = node.get("parent_id")
        if parent is not None:
            _resolve([parent], nodes, "parent")
            children.setdefault(parent, []).append(identity)
    # Iterative parent walks avoid a recursion limit for a deeper declared slice.
    settled: set[str] = set()
    for identity in nodes:
        current, visiting = identity, set()
        while current not in settled:
            if current in visiting:
                _fail("Containment cycle", code="semantic.containment-cycle")
            visiting.add(current)
            parent = nodes[current].get("parent_id")
            if parent is None:
                break
            current = parent
        settled.update(visiting)
    for identity, relation in relations.items():
        _resolve([relation["source_id"], relation["target_id"]], nodes, "relation endpoints")
        for endpoint in {relation["source_id"], relation["target_id"]}:
            endpoints.setdefault(endpoint, []).append(identity)
    producers = source_nodes if source_nodes is not None else nodes
    outputs = {identity: _unique(node.get("outputs", []), "node-local output")
               for identity, node in producers.items()}
    for node in nodes.values():
        for item in node.get("inputs", []):
            if "from" in item:
                producer = item["from"]
                _resolve([producer["node_id"]], producers, "producer node")
                _resolve([producer["output_id"]], outputs[producer["node_id"]], "producer output")
    if obligation_ids is not None:
        _obligation_links(graph, obligation_ids)
    return {"nodes": nodes, "relations": relations, "children": children, "endpoints": endpoints}


def _targets(items: Iterable[Mapping[str, Any]], graph: Mapping[str, Any]) -> None:
    for item in items:
        available = graph["relations"] if item["kind"] == "relation" else graph["nodes"]
        _resolve(item["ids"], available, "observation/gap target")


def validate_specification(data: Mapping[str, Any]) -> None:
    if not is_flow_spec(data):
        return
    nodes = _unique(flow_nodes(data), "specification node")
    obligations = _unique(obligation_definitions(data), "obligation")
    authority = _unique(data.get("source_knowledge", []), "accepted authority")
    if set(obligations) & set(authority):
        _fail("Accepted authority repeats an obligation ID", code="semantic.duplicate-id")
    ids = set(obligations) | set(authority)
    _obligation_links(data.get("context", {}), ids)
    _obligation_links(data.get("obligations", []), ids)
    business = validate_graph(data["business_flow"], source_nodes=nodes, obligation_ids=ids)
    implementation = validate_graph(data["implementation_flow"], source_nodes=nodes, obligation_ids=ids)
    observations = _unique(data["business_flow"].get("observations", []), "observation")
    gaps = _unique(data["business_flow"].get("gaps", []), "gap")
    for item in [*observations.values(), *gaps.values()]:
        _targets(item["targets"], business)
        _resolve(item.get("observation_ids", []), observations, "gap observations")
    for node in implementation["nodes"].values():
        _resolve(node.get("business_target_ids", []), set(business["nodes"]) | set(business["relations"]), "business targets")
        _resolve(node.get("gap_ids", []), gaps, "business gaps")


def authority_records(data: Mapping[str, Any]) -> dict[str, str]:
    return {(entry["id"] if is_flow_spec(data) else f"AUTH-{index:03d}"):
            str(entry.get("constraint") or "").strip()
            for index, entry in enumerate(data.get("source_knowledge", []), 1)
            if isinstance(entry, Mapping) and entry.get("constraint")}


def source_records(data: Mapping[str, Any], body: str = "") -> dict[str, str]:
    if not is_flow_spec(data):
        # Retain the exact established Markdown projection and historical aliases.
        from review_identity import _specification_source_records
        return _specification_source_records(body, data.get("source_knowledge"))
    validate_specification(data)
    records = {}
    for item in obligation_definitions(data):
        text = item["text"].strip()
        records[item["id"]] = text if text.startswith(item["id"] + ":") else item["id"] + ": " + text
    records.update(authority_records(data))
    return records


def validate_source_links(specification: Mapping[str, Any], value: Mapping[str, Any], *, require_nodes: bool = False) -> None:
    records = source_records(specification["data"], str(specification.get("body") or ""))
    _resolve(value.get("source_ids", []), records, "source obligations")
    nodes = _unique(flow_nodes(specification["data"]), "specification node")
    if require_nodes and is_flow_spec(specification["data"]) and not value.get("source_node_ids"):
        _fail("A task against a flow specification requires source_node_ids", code="semantic.node-links-required")
    _resolve(value.get("source_node_ids", []), nodes, "source nodes")
    if is_flow_spec(specification["data"]):
        for item in value.get("source_obligations", []):
            identity = item["source_id"]
            carried = item["semantic"].removeprefix(identity + ":").strip()
            expected = records.get(identity, "").removeprefix(identity + ":").strip()
            if identity in records and carried != expected:
                _fail("Carried source obligation differs from the specification", code="semantic.source-mismatch")


def validate_light(data: Mapping[str, Any], specification: Mapping[str, Any] | None = None) -> None:
    if data.get("schema_version") != 2:
        return
    _unique(data.get("steps", []), "lightweight step")
    if specification is not None:
        for step in data["steps"]:
            validate_source_links(specification, step)


def semantic_specification_value(data: Mapping[str, Any]) -> dict[str, Any]:
    """Presentation-neutral new-form projection; legacy identities stay unchanged."""
    value = copy.deepcopy(dict(data))
    value.pop("title", None)
    value.pop("tags", None)
    value.pop("repository_ids", None)
    for node in flow_nodes(value):
        for field in ("title", "repository_ids", "entity_ref", "source_refs"):
            node.pop(field, None)
        if "obligations" in node:
            node["obligations"].sort(key=lambda item: item["id"])
    for field in ("obligations", "source_knowledge"):
        if field in value:
            value[field].sort(key=lambda item: item["id"])
    for view in ("business_flow", "implementation_flow"):
        for field in ("nodes", "relations", "observations", "gaps"):
            if field in value[view]:
                value[view][field].sort(key=lambda item: item["id"])
    value["business_flow"]["source_basis"].pop("repository_ids", None)
    return value


def selected_context(data: Mapping[str, Any], node_ids: Iterable[str]) -> dict[str, Any]:
    """Carry selected descriptive context; allocated text stays in task authority."""
    nodes = _unique(flow_nodes(data), "specification node")
    selected = list(node_ids)
    _resolve(selected, nodes, "selected context nodes")
    context = []
    for identity in selected:
        node = copy.deepcopy(dict(nodes[identity]))
        definitions = node.pop("obligations", [])
        if definitions:
            node["obligation_ids"] = list(dict.fromkeys([*node.get("obligation_ids", []), *(item["id"] for item in definitions)]))
        context.append(node)
    return {"specification_id": data["id"], "role": "context", "selected_node_ids": selected,
            "source_basis": copy.deepcopy(data["business_flow"]["source_basis"]), "nodes": context}


def build_task_map(specification: Mapping[str, Any], *, tasks: Iterable[Mapping[str, Any]] = (),
                   light_plans: Iterable[Mapping[str, Any]] = (), plan_sources: Mapping[str, str] | None = None,
                   coverage: str = "unloaded") -> dict[str, Any]:
    """One traversal of caller-loaded task/step inputs; coverage is supplied fact."""
    validate_specification(specification)
    nodes = _unique(flow_nodes(specification), "specification node")
    entries = {identity: {"node_id": identity, "direct": [], "descendant": []} for identity in nodes}
    def add(node_ids, reference):
        _resolve(node_ids, nodes, "task coverage source nodes")
        for identity in node_ids:
            entries[identity]["direct"].append(reference)
            current = nodes[identity].get("parent_id")
            while current is not None:
                entries[current]["descendant"].append(reference)
                current = nodes[current].get("parent_id")
    missing_plan = False
    for task in tasks:
        if task["plan_id"] not in (plan_sources or {}):
            missing_plan = True
        if (plan_sources or {}).get(task["plan_id"]) == specification["id"]:
            add(task.get("source_node_ids", []), {"artifact": {"type": "task", "id": task["id"],
                "bindings": {"plan": task["plan_id"], "phase": task["phase_id"]}}})
    for light in light_plans:
        if light.get("source_spec_id") == specification["id"]:
            for step in light.get("steps", []):
                add(step.get("source_node_ids", []), {"artifact": {"type": "task-plan", "id": light["id"]}, "step_id": step["id"]})
    for entry in entries.values():
        for kind in ("direct", "descendant"):
            entry[kind] = list({json.dumps(ref, sort_keys=True): ref for ref in entry[kind]}.values())
    return {"source_spec_id": specification["id"], "coverage": "partial" if missing_plan and coverage == "complete" else coverage,
            "entries": list(entries.values())}
