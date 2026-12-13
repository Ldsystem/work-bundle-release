"""Normalized specification authority and declared graph mechanics.

Agents author meaning, gap classifications and obligation allocation. This module
checks identities/references and reads that supplied authority without expanding it.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Iterable, Mapping

from artifact_store import (
    ArtifactError, _fail, parse_markdown_artifact, parse_yaml_mapping, read_text_input,
)


def is_flow_spec(data: Mapping[str, Any]) -> bool:
    version = data.get("schema_version")
    return data.get("artifact_type") == "specification" and type(version) is int and version >= 2


def _front_matter(text: str) -> bool:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.startswith("---\n") and "\n---\n" in normalized[4:]


def read_source(path: Path, *, representation: str | None = None) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    markdown = representation == "markdown-front-matter" or (representation is None and _front_matter(text))
    return (parse_markdown_artifact(text, source=str(path)) if markdown
            else (parse_yaml_mapping(text, source=str(path)), ""))


def semantic_input(
    path: str | Path,
    structural_fields: set[str] | frozenset[str] = frozenset(),
    label: str = "Artifact",
    *,
    override_code: str = "artifact.invalid",
) -> tuple[dict[str, Any], str, int]:
    source = "<stdin>" if str(path) == "-" else str(path)
    text = read_text_input(path)
    if _front_matter(text):
        _fail(
            f"{label} Markdown write input is retired; provide canonical YAML input ({source})",
            code="artifact.markdown-retired",
        )
    data = parse_yaml_mapping(text, source=source)
    overrides = sorted(set(structural_fields).intersection(data))
    if overrides:
        _fail(f"{label} semantic input contains structural field override: " + ", ".join(overrides), code=override_code)
    return data, "", 3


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


def obligation_origins(data: Mapping[str, Any]) -> dict[str, str | None]:
    """Map each specification obligation ID to its defining flowchart node ID, or None for root."""
    origins: dict[str, str | None] = {}
    for item in data.get("obligations", []):
        if isinstance(item, Mapping) and isinstance(item.get("id"), str):
            origins[item["id"]] = None
    for node in flow_nodes(data):
        node_id = node.get("id")
        if not isinstance(node_id, str):
            continue
        for item in node.get("obligations", []):
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                origins[item["id"]] = node_id
    return origins


def _project_settled_decision(
    decision: Mapping[str, Any],
    *,
    origin_node_id: str | None = None,
) -> dict[str, Any]:
    dec_oids = list(dict.fromkeys(
        str(oid) for oid in decision.get("obligation_ids", [])
        if isinstance(oid, str) and oid
    ))
    projected: dict[str, Any] = {
        "id": str(decision["id"]),
        "title": str(decision["title"]),
        "rationale": str(decision["rationale"]),
    }
    if dec_oids:
        projected["obligation_ids"] = dec_oids
    if origin_node_id is not None:
        projected["origin_node_id"] = origin_node_id
    return projected


def slice_settled_decisions(
    data: Mapping[str, Any],
    source_node_ids: Iterable[str],
    source_ids: Iterable[str],
) -> list[dict[str, Any]]:
    """Collect and deduplicate slice-relevant settled decisions across nodes, targets, and root."""
    if not is_flow_spec(data):
        return []
    selected_node_ids = list(dict.fromkeys(
        str(nid) for nid in (source_node_ids or []) if isinstance(nid, str) and nid
    ))
    source_id_set = {str(sid) for sid in (source_ids or []) if isinstance(sid, str) and sid}

    biz_nodes = {
        str(node["id"]): node
        for node in data.get("business_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    impl_nodes = {
        str(node["id"]): node
        for node in data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    all_nodes: dict[str, Mapping[str, Any]] = {**biz_nodes, **impl_nodes}

    collected: dict[str, dict[str, Any]] = {}

    def _collect_from(
        context_obj: Any,
        *,
        origin_node_id: str | None,
        allow_unscoped: bool,
    ) -> None:
        if not isinstance(context_obj, Mapping):
            return
        decisions = context_obj.get("decisions")
        if not isinstance(decisions, list):
            return
        for dec in decisions:
            if not isinstance(dec, Mapping):
                continue
            dec_id = dec.get("id")
            if not isinstance(dec_id, str) or not dec_id or dec_id in collected:
                continue
            dec_oids = [
                str(oid) for oid in dec.get("obligation_ids", [])
                if isinstance(oid, str) and oid
            ]
            if dec_oids:
                if not (set(dec_oids) & source_id_set):
                    continue
            elif not allow_unscoped:
                continue
            collected[dec_id] = _project_settled_decision(dec, origin_node_id=origin_node_id)

    # (a) Direct source_node_ids node-local context.decisions (matching obligation_ids ∩ source_ids or unscoped)
    for nid in selected_node_ids:
        node = all_nodes.get(nid)
        if node is not None:
            _collect_from(node.get("context"), origin_node_id=nid, allow_unscoped=True)

    # (b) Referenced business_target_ids nodes from selected implementation_flow nodes (same guard)
    seen_targets: set[str] = set()
    for nid in selected_node_ids:
        impl_node = impl_nodes.get(nid)
        if impl_node is None:
            continue
        for target_id in impl_node.get("business_target_ids", []):
            if not isinstance(target_id, str) or target_id in seen_targets:
                continue
            seen_targets.add(target_id)
            biz_node = biz_nodes.get(target_id)
            if biz_node is not None:
                _collect_from(biz_node.get("context"), origin_node_id=target_id, allow_unscoped=True)

    # (c) Root + any flowchart-node context.decisions whose obligation_ids intersect source_ids
    _collect_from(data.get("context"), origin_node_id=None, allow_unscoped=False)
    for view in ("business_flow", "implementation_flow"):
        for node in data.get(view, {}).get("nodes", []):
            if isinstance(node, Mapping) and isinstance(node.get("id"), str):
                _collect_from(node.get("context"), origin_node_id=str(node["id"]), allow_unscoped=False)

    return [collected[dec_id] for dec_id in sorted(collected)]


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
    version = data.get("schema_version")
    if type(version) is not int or version < 2:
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
    """Carry selected descriptive context; allocated text and decisions stay outside context."""
    nodes = _unique(flow_nodes(data), "specification node")
    selected = list(node_ids)
    selected_set = set(selected)
    _resolve(selected, nodes, "selected context nodes")
    biz_nodes = {
        str(node["id"]): node
        for node in data.get("business_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    biz_relations = {
        str(rel["id"]): rel
        for rel in data.get("business_flow", {}).get("relations", [])
        if isinstance(rel, Mapping) and isinstance(rel.get("id"), str)
    }
    biz_gaps = {
        str(gap["id"]): gap
        for gap in data.get("business_flow", {}).get("gaps", [])
        if isinstance(gap, Mapping) and isinstance(gap.get("id"), str)
    }
    impl_nodes = {
        str(node["id"]): node
        for node in data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    context = []
    business_targets: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    target_gaps: list[dict[str, Any]] = []
    seen_gaps: set[str] = set()
    upstream_contracts: list[dict[str, Any]] = []
    seen_upstream: set[tuple[str, str]] = set()
    for identity in selected:
        node = copy.deepcopy(dict(nodes[identity]))
        definitions = node.pop("obligations", [])
        if definitions:
            node["obligation_ids"] = list(dict.fromkeys([*node.get("obligation_ids", []), *(item["id"] for item in definitions)]))
        node.pop("context", None)
        node.pop("source_refs", None)
        context.append(node)
        if identity in impl_nodes:
            impl_node = impl_nodes[identity]
            for target_id in impl_node.get("business_target_ids", []):
                if not isinstance(target_id, str) or target_id in seen_targets:
                    continue
                if target_id in biz_nodes:
                    seen_targets.add(target_id)
                    target = biz_nodes[target_id]
                    business_targets.append({
                        "id": target_id,
                        "kind": str(target.get("kind") or "behavior"),
                        "title": str(target.get("title") or target_id),
                        "summary": str(target.get("summary") or ""),
                    })
                elif target_id in biz_relations:
                    seen_targets.add(target_id)
                    rel = biz_relations[target_id]
                    summary = str(
                        rel.get("condition")
                        or rel.get("label")
                        or f"{rel.get('source_id', '')} -> {rel.get('target_id', '')}"
                    ).strip()
                    business_targets.append({
                        "id": target_id,
                        "kind": str(rel.get("kind") or "relation"),
                        "title": str(rel.get("label") or target_id),
                        "summary": summary,
                    })
            for gap_id in impl_node.get("gap_ids", []):
                if not isinstance(gap_id, str) or gap_id in seen_gaps or gap_id not in biz_gaps:
                    continue
                seen_gaps.add(gap_id)
                gap = biz_gaps[gap_id]
                target_gaps.append({
                    "id": gap_id,
                    "kind": str(gap.get("kind") or ""),
                    "summary": str(gap.get("summary") or ""),
                    "obligation_ids": list(dict.fromkeys(str(oid) for oid in gap.get("obligation_ids", []))),
                })
        for inp in node.get("inputs", []):
            if not isinstance(inp, Mapping):
                continue
            source_ref = inp.get("from")
            if not isinstance(source_ref, Mapping):
                continue
            producer_id = source_ref.get("node_id")
            output_id = source_ref.get("output_id")
            if (
                not isinstance(producer_id, str)
                or not isinstance(output_id, str)
                or producer_id in selected_set
                or producer_id not in nodes
            ):
                continue
            key = (producer_id, output_id)
            if key in seen_upstream:
                continue
            producer = nodes[producer_id]
            output = next(
                (
                    item for item in producer.get("outputs", [])
                    if isinstance(item, Mapping) and item.get("id") == output_id
                ),
                None,
            )
            if output is None:
                continue
            seen_upstream.add(key)
            upstream_contracts.append({
                "node_id": producer_id,
                "node_title": str(producer.get("title") or producer_id),
                "output_id": output_id,
                "description": str(output.get("description") or ""),
                "obligation_ids": list(dict.fromkeys(str(oid) for oid in output.get("obligation_ids", []))),
            })
    relations: list[dict[str, Any]] = []
    for view in ("business_flow", "implementation_flow"):
        for relation in data.get(view, {}).get("relations", []):
            if not isinstance(relation, Mapping):
                continue
            if relation.get("source_id") in selected_set or relation.get("target_id") in selected_set:
                projected_rel = copy.deepcopy(dict(relation))
                projected_rel.pop("context", None)
                relations.append(projected_rel)
    return {
        "specification_id": data["id"],
        "role": "context",
        "selected_node_ids": selected,
        "source_basis": copy.deepcopy(data["business_flow"]["source_basis"]),
        "nodes": context,
        "business_targets": business_targets,
        "target_gaps": target_gaps,
        "upstream_contracts": upstream_contracts,
        "relations": relations,
    }
