"""Read-only, explicitly supported semantic inputs for current artifact writers."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from artifact_store import (
    CURRENT_CATALOG_PATH as CATALOG, attach_safe_diagnostic, canonical_artifact_path,
    family_policy, load_catalog, read_artifact,
)
from core import resolve_workspace_root
from review_identity import (
    canonical_plan_tree_identity,
    canonical_task_authority_identity, load_canonical_plan_tree,
)
from flow_specs import flow_nodes, is_flow_spec, selected_context, source_records, validate_source_links


# Deliberate feature boundary: adding a catalog family does not add a scaffold.
SUPPORTED_FAMILIES = {
    "agenda": ("agenda", "write-agenda"),
    "agenda-v1": ("agenda", "write-agenda"),
    "sprint": ("sprint", "write-sprint"),
    "sprint-v1": ("sprint", "write-sprint"),
    "outline-specification": ("outline-specification", "write-outline"),
    "outline-specification-v4": ("outline-specification", "write-outline"),
    "specification": ("specification", "write-spec"),
    "specification-v4": ("specification", "write-spec"),
    "root-plan": ("root-plan", "write-plan"),
    "plan": ("root-plan", "write-plan"),
    "plan-v2": ("root-plan", "write-plan"),
    "task-plan": ("task-plan", "write-task-plan"),
    "task-plan-v4": ("task-plan", "write-task-plan"),
    "phase": ("phase", "write-phase"),
    "phase-v4": ("phase", "write-phase"),
    "task": ("task", "write-task"),
    "task-v6": ("task", "write-task"),
    "executor-result": ("executor-result", "write-executor-result"),
    "executor-result-v2": ("executor-result", "write-executor-result"),
    "implementation-review": ("implementation-review", "write-implementation-review"),
    "implementation-review-v4": ("implementation-review", "write-implementation-review"),
    "accepted-task-result": ("accepted-task-result", "write-accepted-task-result"),
    "accepted-task-result-v4": ("accepted-task-result", "write-accepted-task-result"),
    "final-workflow-review": ("final-workflow-review", "write-final-workflow-review"),
    "final-workflow-review-v3": ("final-workflow-review", "write-final-workflow-review"),
    "semantic-model": ("semantic-model", "write-semantic-model"),
    "semantic-model-v2": ("semantic-model", "write-semantic-model"),
}

CANONICAL_SCHEMA_BY_FAMILY = {
    "agenda": "agenda-v1",
    "sprint": "sprint-v1",
    "outline-specification": "outline-specification-v4",
    "specification": "specification-v4",
    "root-plan": "plan-v2",
    "task-plan": "task-plan-v4",
    "phase": "phase-v4",
    "task": "task-v6",
    "executor-result": "executor-result-v2",
    "implementation-review": "implementation-review-v4",
    "accepted-task-result": "accepted-task-result-v4",
    "final-workflow-review": "final-workflow-review-v3",
    "semantic-model": "semantic-model-v2",
}


def reader_schemas(requested: str) -> set[str]:
    """Explicit canonical schema for supported scaffold identifiers."""
    if requested in SUPPORTED_FAMILIES:
        family, _command = SUPPORTED_FAMILIES[requested]
        return {CANONICAL_SCHEMA_BY_FAMILY[family]}
    return {requested}


def _placeholder(field: str) -> str:
    return f"<agent-authored-{field.replace('_', '-')}>"


def _semantic_shell(family: str) -> dict[str, Any]:
    # Only writer-permitted semantic keys. Collection placeholders require an
    # explicit caller decision even when an empty collection would be valid.
    fields = {
        "agenda": "title kind status description tags links resolution",
        "sprint": "title goal status members",
        "outline-specification": "project source_knowledge outcomes boundaries stages completion",
        "specification": "execution_workspace initial_user_purpose requirement_breakdown truth_basis scope business_flow implementation_flow knowledge_disposition semantic_model_disposition",
        "root-plan": "source_coverage authority strategy phase_index dependency_graph risks validation_strategy completion_criteria knowledge_base_update semantic_loop execution_workspace",
        "phase": "order source_ids depends_on task_index barriers validation completion_criteria allocated_rules allocated_skills",
        "task": "order source_ids source_obligations truth_basis target_files interfaces steps validation evidence_capability completion_criteria methodology",
        "executor-result": "result_state summary changes validation_observations unresolved_product_blockers task_fit repository_observations codegraph_observations delegation knowledge_disposition",
        "implementation-review": "scope specification_id authority_identity target implementor_agent_id reviewer reviewed_obligations focused_observations verdict findings",
        "accepted-task-result": "product_identity executor_result implementation_review validation_outcomes unresolved_material_defects knowledge_disposition",
        "final-workflow-review": "specification_id plan_identity candidate_identity coverage accepted_results accepted_reviews test_outcomes unresolved_material_defects knowledge_disposition semantic_model_disposition knowledge_return repository_finalization verdict archive_ready reasons stage_outcome delivery",
        "semantic-model": "title summary nodes",
    }
    semantic = {field: _placeholder(field) for field in fields[family].split()}
    if family == "implementation-review":
        # Expose the persisted target shape as editable input, never compute a
        # candidate or infer review/acceptance from canonical reference facts.
        semantic["target"] = {
            "kind": _placeholder("kind"),
            "base_commit": "<agent-authored-candidate-commit-or-worktree-baseline>",
            "manifest": _placeholder("manifest"),
            "sha256": _placeholder("sha256"),
        }
    return semantic


def _structural_fields(family: str) -> set[str]:
    # The actual readers are the restriction owners.
    if family in {"agenda", "sprint"}:
        from planning import STRUCTURAL_FIELDS
        return set(STRUCTURAL_FIELDS)
    if family == "semantic-model":
        from semantic_models import STRUCTURAL_FIELDS
        return set(STRUCTURAL_FIELDS)
    if family == "task-plan":
        from task_plans import STRUCTURAL_FIELDS
        return set(STRUCTURAL_FIELDS)
    if family == "outline-specification":
        from outlines import STRUCTURAL_INPUT_FIELDS
        return set(STRUCTURAL_INPUT_FIELDS)
    if family == "specification":
        from specs import STRUCTURAL_INPUT_FIELDS
        return set(STRUCTURAL_INPUT_FIELDS)
    if family in {"root-plan", "phase", "task"}:
        from plans import PLAN_STRUCTURAL_INPUT_FIELDS, PHASE_STRUCTURAL_INPUT_FIELDS, TASK_STRUCTURAL_INPUT_FIELDS
        return set({"root-plan": PLAN_STRUCTURAL_INPUT_FIELDS,
                    "phase": PHASE_STRUCTURAL_INPUT_FIELDS, "task": TASK_STRUCTURAL_INPUT_FIELDS}[family])
    if family == "executor-result":
        from handoffs import STRUCTURAL_FIELDS
        return set(STRUCTURAL_FIELDS)
    from review_runtime import CURRENT_STRUCTURAL_FIELDS, ACCEPTED_STRUCTURAL_FIELDS
    return (set(CURRENT_STRUCTURAL_FIELDS)
            | (set(ACCEPTED_STRUCTURAL_FIELDS) if family == "accepted-task-result" else set())
            | ({"stage_binding"} if family == "final-workflow-review" else set()))


def _outline_stage_context(projection: dict[str, Any]) -> dict[str, Any]:
    return {
        "outline_id": projection["outline_id"],
        "outline_title": projection["outline_title"],
        "outline_status": projection["outline_status"],
        "stage_id": projection["stage_id"],
        "stage_title": projection["stage_title"],
        "intended_outcome": projection["intended_outcome"],
        "specification_id": projection["specification_id"],
        "task_plan_id": projection.get("task_plan_id"),
        "execution_path": projection["execution_path"],
        "business_flow_seeds": {
            "flows": projection["business_flows"],
            "outcomes": projection["outcomes"],
            "boundaries": projection["boundaries"],
        },
        "implementation_flow_seeds": {
            "modules": projection["modules"],
            "produced_contracts": projection["produced_contracts"],
            "consumed_contracts": projection["consumed_contracts"],
        },
        "inherited_allocations": {
            "allocated_rules": projection["allocated_rules"],
            "allocated_skills": projection["allocated_skills"],
        },
        "open_questions": projection["open_questions"],
    }


def build_scaffold(args: argparse.Namespace) -> dict[str, Any]:
    requested = str(args.family)
    if requested not in SUPPORTED_FAMILIES:
        raise SystemExit(f"Unsupported scaffold family: {requested}")
    family, command = SUPPORTED_FAMILIES[requested]
    raw_node_ids = list(getattr(args, "source_node_id", None) or getattr(args, "source_node_ids", None) or [])
    if family != "task" and raw_node_ids:
        raise SystemExit("Scaffold source node IDs require the task family")
    root = resolve_workspace_root(args)
    anchors = {"workspace_root": root}
    if family == "semantic-model":
        unsupported = [key for key in ("title", "purpose", "component", "version", "status", "source_spec_id", "plan_id",
                                       "phase_id", "task_id", "source_root", "outline_id", "stage_id")
                       if getattr(args, key, None) is not None]
        if unsupported or getattr(args, "source_id", []):
            raise SystemExit("Semantic-model scaffold accepts only --id; business fields belong to semantic input")
        identity = getattr(args, "id", None)
        if identity:
            policy = family_policy(load_catalog(CATALOG), family)
            canonical_artifact_path(policy, anchors, identity=identity, state="current")
        return {
            "artifact_family": requested,
            "writer_command": command,
            "semantic_format": "yaml",
            "invocation_inputs": {"id": identity} if identity else {},
            "semantic_input": _semantic_shell(family),
            "optional_semantic_fields": ["basis", "relations", "context"],
            "resolved_context": {},
            "script_owned_fields": sorted(_structural_fields(family)),
        }
    if family == "task-plan":
        from task_plans import STATUSES, source_specification
        unsupported = [key for key in ("purpose", "component", "version", "plan_id", "phase_id",
                                       "task_id", "source_root")
                       if getattr(args, key, None) is not None]
        if unsupported or getattr(args, "source_id", []):
            raise SystemExit("Task-plan scaffold accepts only --id, --title, --status, --source-spec-id, --outline-id and --stage-id")
        identity = getattr(args, "id", None)
        source_spec_id = getattr(args, "source_spec_id", None)
        outline_id = getattr(args, "outline_id", None)
        stage_id = getattr(args, "stage_id", None)
        if outline_id is not None or stage_id is not None:
            if not (isinstance(outline_id, str) and outline_id.strip() and isinstance(stage_id, str) and stage_id.strip()):
                raise SystemExit("Scaffold outline hydration requires both --outline-id and --stage-id")
        status = getattr(args, "status", None) or "draft"
        if status not in STATUSES:
            raise SystemExit("Unsupported task-plan status")
        context: dict[str, Any] = {}
        if outline_id is not None and stage_id is not None:
            from outlines import resolve_stage_outline_projection
            projection = resolve_stage_outline_projection(
                root,
                spec_id=source_spec_id,
                outline_id=str(outline_id),
                stage_id=str(stage_id),
                task_plan_id=identity,
                require_lightweight=True,
            )
            assert projection is not None
            if identity is None and projection.get("task_plan_id"):
                identity = str(projection["task_plan_id"])
            if source_spec_id is None and projection.get("specification_id"):
                source_spec_id = str(projection["specification_id"])
            context["outline_stage"] = _outline_stage_context(projection)
        bindings = {"source_spec": source_spec_id} if source_spec_id is not None else {}
        canonical_artifact_path(family_policy(load_catalog(CATALOG), family), anchors,
                                identity=identity or "task-plan-placeholder", state="active", bindings=bindings)
        if source_spec_id is not None:
            source = source_specification(root, source_spec_id)
            context["specification"] = {"id": source_spec_id, "artifact": source["path"],
                                        "status": source["data"]["status"], "state": source["state"]}
        invocation = {"title": getattr(args, "title", None) or _placeholder("title"), "status": status}
        if identity is not None:
            invocation["id"] = identity
        if source_spec_id is not None:
            invocation["source_spec_id"] = source_spec_id
        outcome = None if status in {"draft", "active"} else {
            "summary": _placeholder("summary"), "validation_outcomes": [],
            "controller_assessment": _placeholder("controller_assessment"),
            "knowledge_disposition": _placeholder("knowledge_disposition"),
        }
        semantic_input = {
            "outcome": outcome,
            **{field: _placeholder(field) for field in ("goal", "methodology", "scope", "steps", "essential_checks")},
        }
        return {
            "artifact_family": requested,
            "writer_command": command,
            "semantic_format": "yaml",
            "invocation_inputs": invocation,
            "semantic_input": semantic_input,
            "optional_semantic_fields": [
                "truth_basis",
                "interfaces",
                "optional_diagnostics",
                "stopping_conditions",
                "knowledge_disposition",
                "semantic_model_disposition",
                "context",
                "repository_ids",
                "related_artifacts",
                "products",
            ],
            "resolved_context": context,
            "script_owned_fields": sorted(_structural_fields(family)),
        }
    if family in {"agenda", "sprint"}:
        unsupported = [key for key in ("title", "purpose", "component", "version", "status", "source_spec_id", "plan_id",
                                     "phase_id", "task_id", "source_root", "outline_id", "stage_id")
                       if getattr(args, key, None) is not None]
        if unsupported or getattr(args, "source_id", []):
            raise SystemExit("Planning scaffold accepts only --id; business fields belong to semantic input")
        identity = getattr(args, "id", None)
        if identity:
            policy = family_policy(load_catalog(CATALOG), family)
            canonical_artifact_path(policy, anchors, identity=identity, state="active")
        return {"artifact_family": requested, "writer_command": command, "semantic_format": "yaml",
                "invocation_inputs": {"id": identity} if identity else {},
                "semantic_input": _semantic_shell(family), "resolved_context": {},
                "script_owned_fields": sorted(_structural_fields(family))}
    catalog = load_catalog(CATALOG)
    policy = family_policy(catalog, family)
    if policy["schema"]["id"] not in reader_schemas(requested):
        raise SystemExit(f"Scaffold requires its explicit supported schema: {requested}")
    allowed = set() if family in {"phase", "task"} else {"id"}
    if family == "outline-specification":
        allowed.update({"title", "purpose", "status"})
    if family in {"specification", "root-plan", "phase", "task"}:
        allowed.add("title")
    if family in {"phase", "task"}:
        allowed.add("status")
    if family in {"specification", "root-plan"}:
        allowed.update({"purpose", "component", "version", "status"})
    if family not in {"specification", "outline-specification"}:
        allowed.add("source_spec_id")
    if family not in {"specification", "root-plan", "outline-specification"}:
        allowed.add("plan_id")
    if family in {"phase", "task", "executor-result"}:
        allowed.add("phase_id")
    if family in {"task", "executor-result", "implementation-review", "accepted-task-result"}:
        allowed.add("task_id")
    if family == "implementation-review":
        allowed.add("source_root")
    if family == "specification":
        allowed.update({"outline_id", "stage_id"})
    options = {"id", "title", "purpose", "component", "version", "status",
               "source_spec_id", "plan_id", "phase_id", "task_id", "source_root",
               "outline_id", "stage_id"}
    supplied = {key: getattr(args, key, None) for key in options if getattr(args, key, None) is not None}
    unexpected = sorted(set(supplied) - allowed)
    if unexpected:
        raise SystemExit("Unsupported scaffold invocation binding: " + ", ".join(unexpected))
    outline_id = supplied.get("outline_id")
    stage_id = supplied.get("stage_id")
    if outline_id is not None or stage_id is not None:
        if not (isinstance(outline_id, str) and outline_id.strip() and isinstance(stage_id, str) and stage_id.strip()):
            raise SystemExit("Scaffold outline hydration requires both --outline-id and --stage-id")
    invocation = dict(supplied)
    invocation.pop("outline_id", None)
    invocation.pop("stage_id", None)
    context: dict[str, Any] = {"source_ids": []}
    if family == "specification" and outline_id is not None and stage_id is not None:
        from outlines import resolve_stage_outline_projection
        projection = resolve_stage_outline_projection(
            root, spec_id=supplied.get("id"), outline_id=str(outline_id), stage_id=str(stage_id),
        )
        assert projection is not None
        if supplied.get("id") is None and projection.get("specification_id"):
            supplied["id"] = str(projection["specification_id"])
            invocation["id"] = str(projection["specification_id"])
        context["outline_stage"] = _outline_stage_context(projection)
    source_spec_id = supplied.get("source_spec_id")
    task = None
    if family not in {"specification", "root-plan", "outline-specification"}:
        plan_id = supplied.get("plan_id")
        if not plan_id:
            raise SystemExit(f"{requested} requires --plan-id")
        from plans import _active_root_plan
        plan = _active_root_plan(args, str(plan_id))
        if source_spec_id and source_spec_id != plan["source_spec_id"]:
            raise SystemExit("Scaffold source specification binding does not match canonical plan")
        source_spec_id = plan["source_spec_id"]
        context["plan"] = {"id": plan_id, "source_spec_id": source_spec_id}
        if family == "task":
            phase_id = supplied.get("phase_id")
            if not phase_id:
                raise SystemExit(f"{requested} requires --phase-id")
            parent = read_artifact(CATALOG, "phase", anchors, identity=str(phase_id),
                                   state="active", bindings={"plan": str(plan_id)})
            context["phase"] = {"id": phase_id, "artifact": str(parent["path"])}
        if family in {"executor-result", "implementation-review", "accepted-task-result"}:
            task_id = supplied.get("task_id")
            if family != "implementation-review" and not task_id:
                raise SystemExit(f"{requested} requires --task-id")
            if task_id:
                tree = load_canonical_plan_tree(root, str(plan_id), state="active")
                task = tree["tasks"].get(str(task_id))
                if task is None:
                    raise SystemExit(f"Unknown canonical task binding: {task_id}")
                phase_id = task["phase_id"]
                if supplied.get("phase_id") and supplied["phase_id"] != phase_id:
                    raise SystemExit("Scaffold phase binding does not match canonical task")
                context["task"] = {"id": task_id, "phase_id": phase_id}
                if family == "executor-result":
                    invocation["phase_id"] = phase_id
    source_ids = list(getattr(args, "source_id", []) or [])
    if len(source_ids) != len(set(source_ids)):
        raise SystemExit("Duplicate scaffold source ID")
    if family == "root-plan" and not source_spec_id:
        raise SystemExit(f"{requested} requires --source-spec-id")
    if source_ids and not source_spec_id:
        raise SystemExit("Scaffold source IDs require a canonical source specification")
    if source_spec_id:
        source = read_artifact(CATALOG, "specification", anchors, identity=str(source_spec_id), state="active")
        if source["data"]["status"] != "verified":
            raise SystemExit("Scaffold source specification must be active and verified")
        records = source_records(source["data"], str(source["body"]))
        unknown = sorted(set(source_ids) - set(records))
        if unknown:
            raise SystemExit("Unknown source ID: " + ", ".join(unknown))
        context["specification"] = {"id": source_spec_id, "artifact": str(source["path"]),
                                    "status": "verified", "sha256": source["digest"]}
        context["source_ids"] = [{"id": source_id, "artifact": str(source["path"]),
                                   "status": "verified", "semantic": records[source_id]}
                                  for source_id in source_ids]
    # Use the store's identity/path checker without creating any path or index.
    identity = (supplied.get("task_id") if family == "task" else supplied.get("phase_id")
                if family == "phase" else supplied.get("id"))
    bindings = {key: str(value) for key, value in {
        "plan": supplied.get("plan_id"), "phase": supplied.get("phase_id"),
        "task": supplied.get("task_id"), "source_spec": source_spec_id,
    }.items() if value is not None}
    relevant = {item["name"] for item in policy["relationships"]["bindings"]}
    canonical_artifact_path(policy, anchors, identity=str(identity or {
        "specification": "spec-placeholder", "root-plan": "plan-placeholder", "phase": "phase-placeholder",
        "outline-specification": "outline-placeholder",
        "task": "task-placeholder", "executor-result": "result-placeholder", "implementation-review": "review-placeholder",
        "accepted-task-result": "accepted-placeholder", "final-workflow-review": "final-placeholder",
    }[family]), state="active", bindings={key: value for key, value in bindings.items() if key in relevant})
    if supplied.get("source_root"):
        if not Path(str(supplied["source_root"])).expanduser().is_dir():
            raise SystemExit("Scaffold source-root must be an existing repository directory")
    if supplied.get("status"):
        from specs import QUALIFICATION_STATUSES
        from plans import PLAN_QUALIFICATION_STATUSES, PLANNED_STATUS
        statuses = ({PLANNED_STATUS} if family in {"phase", "task"} else
                    QUALIFICATION_STATUSES if family in {"specification", "outline-specification"} else PLAN_QUALIFICATION_STATUSES - {"verified"})
        if supplied["status"] not in statuses:
            raise SystemExit("Unsupported writer qualification status")
    if source_spec_id and family != "root-plan":
        invocation.pop("source_spec_id", None)  # Resolution-only option, absent from these writers.
    for key in allowed - {"source_spec_id", "source_root", "outline_id", "stage_id"}:
        if key == "status" and family in {"phase", "task"} and key not in supplied:
            continue  # Preserve the existing writer default when omitted.
        invocation.setdefault(key, _placeholder(key))
    if family == "root-plan":
        invocation["source_spec_id"] = source_spec_id
    if family == "implementation-review":
        invocation.setdefault("source_root", _placeholder("source_root"))
        if not supplied.get("task_id"):
            invocation.pop("task_id", None)
    semantic = _semantic_shell(family)
    if family == "implementation-review":
        task_id = supplied.get("task_id")
        authority = (canonical_task_authority_identity(root, str(supplied["plan_id"]), str(task_id))
                     if task_id else canonical_plan_tree_identity(root, str(supplied["plan_id"])))
        context["authority_identity"] = authority
        semantic.update(scope="task" if task_id else "integrated",
                        specification_id=source_spec_id, authority_identity=dict(authority))
    if family in {"phase", "task"} and source_ids:
        semantic["source_ids"] = source_ids
    if family == "task" and source_ids:
        semantic["source_obligations"] = [
            {"source_id": item["id"], "semantic": item["semantic"]}
            for item in context["source_ids"]
        ]
    if family == "task":
        node_ids = raw_node_ids
        if len(node_ids) != len(set(node_ids)):
            raise SystemExit("Duplicate scaffold source node ID")
        if node_ids:
            validate_source_links(source, {"source_node_ids": node_ids})
            if source_spec_id and is_flow_spec(source["data"]):
                flow_slice = selected_context(source["data"], node_ids)
                context["source_nodes"] = [
                    {
                        "id": node["id"],
                        "title": node.get("title", node["id"]),
                        "summary": node.get("summary", ""),
                        **({"kind": node["kind"]} if "kind" in node else {}),
                        **({"repository_ids": list(node["repository_ids"])} if node.get("repository_ids") else {}),
                        **({"obligation_ids": list(node["obligation_ids"])} if node.get("obligation_ids") else {}),
                    }
                    for node in flow_slice["nodes"]
                ]
                context["business_targets"] = flow_slice["business_targets"]
                context["target_gaps"] = flow_slice["target_gaps"]
                context["upstream_contracts"] = flow_slice["upstream_contracts"]
                all_nodes_by_id = {
                    node["id"]: node
                    for node in flow_nodes(source["data"])
                    if isinstance(node, dict) and isinstance(node.get("id"), str)
                }
                if not source_ids:
                    derived_candidates: list[str] = []
                    for nid in node_ids:
                        node = all_nodes_by_id.get(nid, {})
                        derived_candidates.extend(str(oid) for oid in node.get("obligation_ids", []))
                        derived_candidates.extend(
                            str(item["id"]) for item in node.get("obligations", [])
                            if isinstance(item, dict) and item.get("id")
                        )
                    derived_source_ids = [
                        oid for oid in dict.fromkeys(derived_candidates)
                        if oid in records
                    ]
                    if derived_source_ids:
                        context["source_ids"] = [
                            {"id": oid, "artifact": str(source["path"]), "status": "verified", "semantic": records[oid]}
                            for oid in derived_source_ids
                        ]
                        semantic["source_ids"] = derived_source_ids
                        semantic["source_obligations"] = [
                            {"source_id": item["id"], "semantic": item["semantic"]}
                            for item in context["source_ids"]
                        ]
                impl_nodes_by_id = {
                    node["id"]: node
                    for node in source["data"].get("implementation_flow", {}).get("nodes", [])
                    if isinstance(node, dict) and isinstance(node.get("id"), str)
                }
                selected_impl_nodes = [impl_nodes_by_id[nid] for nid in node_ids if nid in impl_nodes_by_id]
                selected_set = set(node_ids)
                if selected_impl_nodes:
                    derived_consumes: list[str] = []
                    derived_produces: list[str] = []
                    derived_repos: list[str] = []
                    for node in selected_impl_nodes:
                        for inp in node.get("inputs", []):
                            if not isinstance(inp, dict):
                                continue
                            src = inp.get("from")
                            if not isinstance(src, dict):
                                continue
                            prod_id = src.get("node_id")
                            out_id = src.get("output_id")
                            if isinstance(prod_id, str) and isinstance(out_id, str) and prod_id not in selected_set:
                                derived_consumes.append(f"{prod_id}:{out_id}")
                        for out in node.get("outputs", []):
                            if isinstance(out, dict) and isinstance(out.get("id"), str) and out["id"]:
                                derived_produces.append(f"{node['id']}:{out['id']}")
                        for repo_id in node.get("repository_ids", []):
                            if isinstance(repo_id, str) and repo_id:
                                derived_repos.append(repo_id)
                    semantic["interfaces"] = {
                        "consumes": list(dict.fromkeys(derived_consumes)),
                        "produces": list(dict.fromkeys(derived_produces)),
                        "external_targets": [],
                    }
                    dedup_repos = list(dict.fromkeys(derived_repos))
                    if dedup_repos:
                        semantic["repository_ids"] = dedup_repos
        if node_ids or (source_spec_id and is_flow_spec(source["data"])):
            semantic["source_node_ids"] = node_ids or _placeholder("source_node_ids")
    result = {"artifact_family": requested, "writer_command": command, "semantic_format": "yaml",
              "invocation_inputs": invocation, "semantic_input": semantic,
              "resolved_context": context, "script_owned_fields": sorted(_structural_fields(family))}
    if family == "outline-specification":
        result["optional_semantic_fields"] = [
            "repository_ids",
            "business_flow_outline",
            "modules",
            "contracts",
            "allocated_rules",
            "allocated_skills",
            "open_questions",
            "notes",
        ]
    elif family == "specification":
        result["optional_semantic_fields"] = [
            "project",
            "source_knowledge",
            "related_handoffs",
            "tags",
            "obligations",
            "context",
            "repository_ids",
        ]
    elif family == "root-plan":
        result["optional_semantic_fields"] = ["repository_ids"]
    elif family == "phase":
        result["optional_semantic_fields"] = ["repository_ids"]
    elif family == "task":
        result["optional_semantic_fields"] = [
            "task_type",
            "depends_on",
            "source_files",
            "forbidden_files",
            "target_symbols",
            "executor_profile",
            "acceptance_review",
            "allocated_rules",
            "allocated_skills",
            "handoff_contract",
            "repository_ids",
            "source_node_ids",
        ]
    elif family == "accepted-task-result":
        result["optional_semantic_fields"] = ["semantic_model_disposition"]
    return result


def cmd_scaffold(args: argparse.Namespace) -> None:
    try:
        print(json.dumps(build_scaffold(args), ensure_ascii=False, indent=2, sort_keys=True))
    except SystemExit as exc:
        if exc.code not in (None, 0):
            attach_safe_diagnostic(exc, "scaffold.invalid")
        raise
