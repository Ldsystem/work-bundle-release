"""Canonical outline authoring and exact ordinary-specification associations.

The roadmap and closure decisions are supplied by the controller. This adapter
checks their structure and current referenced facts, never their sufficiency.
"""
from __future__ import annotations

import argparse
import json
import hashlib
import copy
import re
import subprocess
from pathlib import Path
import sys
from typing import Any, Mapping

from artifact_presentation import retain_fields, validate_repository_labels
from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH as CATALOG_PATH, _fail, _scan_candidates, artifact_locations,
    canonical_artifact_path, family_policy, family_variants, load_catalog, parse_markdown_artifact,
    parse_yaml_mapping, read_artifact, read_markdown_artifact, read_text_input, read_yaml_input,
    read_yaml_mapping, rebuild_index, select_artifact_policy, transition_artifact, validate_artifact,
    write_artifact,
)
from core import now_date, rel, resolve_workspace_root
from bounded_closure import require_orchestration_admission, resolve_working_workspace

FAMILY = "outline-specification"
STRUCTURAL_INPUT_FIELDS = {
    "artifact_type", "schema_version", "id", "title", "purpose", "status",
    "date_created", "last_updated",
}
QUALIFICATION_TRANSITIONS = {"draft": {"verified", "superseded"},
                            "verified": {"draft", "superseded"}, "superseded": set()}


def _policy(family: str = FAMILY) -> dict[str, Any]:
    return family_policy(load_catalog(CATALOG_PATH), family)


def _structure(data: Mapping[str, Any]) -> None:
    sources: set[str] = set()
    for collection, prefix in (("outcomes", "OUT-"), ("boundaries", "CON-")):
        for source in data[collection]:
            identity = source["id"]
            if not identity.startswith(prefix):
                _fail("Outline source record kind does not match its collection", code="outline.source-kind")
            if identity in sources:
                _fail("Duplicate outline source ID", code="outline.source-duplicate")
            sources.add(identity)
    stages: set[str] = set()
    stage_by_id: dict[str, Mapping[str, Any]] = {}
    specifications: set[str] = set()
    task_plans: set[str] = set()
    for stage in data["stages"]:
        if stage["id"] in stages:
            _fail("Duplicate outline stage ID", code="outline.stage-duplicate")
        stages.add(stage["id"])
        stage_by_id[stage["id"]] = stage
        if not set(stage["source_ids"]).issubset(sources):
            _fail("Unknown outline source ID", code="outline.source-missing")
        spec_id = stage["specification_id"]
        if spec_id is not None:
            if spec_id in specifications:
                _fail("Duplicate outline specification association", code="outline.association-duplicate")
            specifications.add(spec_id)
        tp_id = stage.get("task_plan_id")
        if tp_id is not None:
            if tp_id in task_plans:
                _fail("Duplicate outline task plan association", code="outline.association-duplicate")
            task_plans.add(tp_id)
        if stage["closure"] is not None:
            if execution_path(data, stage) == "lightweight":
                if spec_id is None and tp_id is None:
                    _fail("Outline closure requires a specification or task plan association", code="outline.closure-specification")
            elif spec_id is None:
                _fail("Outline closure requires a specification association", code="outline.closure-specification")
    if data["completion"]["state"] != "open" and any(
        stage["disposition"] in {"proposed", "selected"} for stage in data["stages"]
    ):
        _fail("Closed outline has unsettled stages", code="outline.unsettled")
    flows: set[str] = set()
    for flow in data.get("business_flow_outline", []):
        flow_id = flow["id"]
        if flow_id in flows:
            _fail("Duplicate outline business flow ID", code="outline.flow-duplicate")
        flows.add(flow_id)
        if not set(flow["stage_ids"]).issubset(stages):
            _fail("Unknown outline stage ID in business flow outline", code="outline.stage-missing")
    modules: set[str] = set()
    for module in data.get("modules", []):
        module_id = module["id"]
        if module_id in modules:
            _fail("Duplicate outline module ID", code="outline.module-duplicate")
        modules.add(module_id)
    contracts: dict[str, Mapping[str, Any]] = {}
    for contract in data.get("contracts", []):
        contract_id = contract["id"]
        if contract_id in contracts:
            _fail("Duplicate outline contract ID", code="outline.contract-duplicate")
        contracts[contract_id] = contract
        if contract["owner_stage_id"] not in stages:
            _fail("Unknown outline owner stage ID in contract", code="outline.stage-missing")
        if not set(contract.get("consumer_stage_ids", [])).issubset(stages):
            _fail("Unknown outline consumer stage ID in contract", code="outline.stage-missing")
        producer_module_id = contract.get("producer_module_id")
        if producer_module_id is not None and producer_module_id not in modules:
            _fail("Unknown outline producer module ID in contract", code="outline.module-missing")
        if not set(contract.get("consumer_module_ids", [])).issubset(modules):
            _fail("Unknown outline consumer module ID in contract", code="outline.module-missing")
        if not set(contract.get("source_ids", [])).issubset(sources):
            _fail("Unknown outline source ID in contract", code="outline.source-missing")
    for stage in data["stages"]:
        for contract_id in stage.get("produces_contract_ids", []):
            if contract_id not in contracts:
                _fail("Unknown produced outline contract ID", code="outline.contract-missing")
            if contracts[contract_id]["owner_stage_id"] != stage["id"]:
                _fail("Produced contract owner stage contradicts contract owner_stage_id",
                      code="outline.contract-owner-mismatch")
        for contract_id in stage.get("consumes_contract_ids", []):
            if contract_id not in contracts:
                _fail("Unknown consumed outline contract ID", code="outline.contract-missing")
            if stage["id"] not in contracts[contract_id].get("consumer_stage_ids", []):
                _fail(
                    "Consumed contract stage contradicts contract consumer_stage_ids",
                    code="outline.contract-consumer-mismatch",
                )
    for contract_id, contract in contracts.items():
        for consumer_stage_id in contract.get("consumer_stage_ids", []):
            if contract_id not in stage_by_id[consumer_stage_id].get("consumes_contract_ids", []):
                _fail(
                    "Contract consumer stage contradicts stage consumes_contract_ids",
                    code="outline.contract-consumer-mismatch",
                )
    questions: set[str] = set()
    for question in data.get("open_questions", []):
        question_id = question["id"]
        if question_id in questions:
            _fail("Duplicate outline open question ID", code="outline.question-duplicate")
        questions.add(question_id)


def _matching_stages(data: Any, specification_id: str) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        return []
    return [stage for stage in data["stages"] if isinstance(stage, dict)
            and stage.get("specification_id") == specification_id]


def _matching_task_plan_stages(data: Any, task_plan_id: str) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        return []
    return [stage for stage in data["stages"] if isinstance(stage, dict)
            and stage.get("task_plan_id") == task_plan_id]


def _has_stage_reference(data: Any) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        return False
    return any(
        isinstance(stage, dict)
        and (isinstance(stage.get("specification_id"), str) or isinstance(stage.get("task_plan_id"), str))
        for stage in data["stages"]
    )


def _excluded_paths(exclude: Path | set[Path] | frozenset[Path] | None) -> set[Path]:
    if exclude is None:
        return set()
    if isinstance(exclude, Path):
        return {exclude.resolve()}
    return {path.resolve() for path in exclude}


def specification_association(
    root: Path, specification_id: str, *, exclude: Path | set[Path] | frozenset[Path] | None = None,
) -> dict[str, Any] | None:
    """Discover exact structured references, ignoring unrelated malformed records.

    A malformed candidate that explicitly references this target cannot establish
    membership; report that bounded conflict rather than silently archiving it.
    """
    anchors = {"workspace_root": root}
    policy = _policy()
    excluded = _excluded_paths(exclude)
    matches: list[dict[str, Any]] = []
    for item in _scan_candidates(CATALOG_PATH, policy, anchors, policy["lifecycle"]["states"]):
        if item["path"].resolve() in excluded:
            continue
        stages = _matching_stages(item["data"], specification_id)
        if not stages:
            continue
        if "diagnostic" in item:
            raise ArtifactError("Invalid outline association candidate", [item["diagnostic"]])
        _structure(item["data"])
        for stage in stages:
            matches.append({"outline": item["data"], "stage": stage,
                            "path": item["path"], "state": item["state"]})
    if len(matches) > 1:
        _fail("Duplicate outline specification association", code="outline.association-duplicate")
    return matches[0] if matches else None


def task_plan_association(
    root: Path, task_plan_id: str, *, exclude: Path | set[Path] | frozenset[Path] | None = None,
) -> dict[str, Any] | None:
    """Discover exact structured stage.task_plan_id references, ignoring unrelated malformed records."""
    anchors = {"workspace_root": root}
    policy = _policy()
    excluded = _excluded_paths(exclude)
    matches: list[dict[str, Any]] = []
    for item in _scan_candidates(CATALOG_PATH, policy, anchors, policy["lifecycle"]["states"]):
        if item["path"].resolve() in excluded:
            continue
        stages = _matching_task_plan_stages(item["data"], task_plan_id)
        if not stages:
            continue
        if "diagnostic" in item:
            raise ArtifactError("Invalid outline association candidate", [item["diagnostic"]])
        _structure(item["data"])
        for stage in stages:
            matches.append({"outline": item["data"], "stage": stage,
                            "path": item["path"], "state": item["state"]})
    if len(matches) > 1:
        _fail("Duplicate outline task plan association", code="outline.association-duplicate")
    return matches[0] if matches else None


_STAGE_ID_MENTION_RE = re.compile(r"\bstage-[a-z0-9][a-z0-9-]*\b")


def project_stage_outline(
    outline: Mapping[str, Any],
    stage: Mapping[str, Any],
    *,
    outline_path: str | None = None,
    outline_state: str | None = None,
) -> dict[str, Any]:
    """Return a pure read-only stage projection from a validated outline record."""
    stage_id = str(stage["id"])
    all_stage_ids = {
        str(row["id"])
        for row in outline.get("stages", [])
        if isinstance(row, Mapping) and isinstance(row.get("id"), str)
    }
    stage_source_ids = [str(sid) for sid in stage.get("source_ids", [])]
    stage_source_set = set(stage_source_ids)
    outcomes = [
        copy.deepcopy(dict(item))
        for item in outline.get("outcomes", [])
        if isinstance(item, Mapping) and item.get("id") in stage_source_set
    ]
    boundaries = [
        copy.deepcopy(dict(item))
        for item in outline.get("boundaries", [])
        if isinstance(item, Mapping) and item.get("id") in stage_source_set
    ]
    business_flows = [
        copy.deepcopy(dict(flow))
        for flow in outline.get("business_flow_outline", [])
        if isinstance(flow, Mapping) and stage_id in flow.get("stage_ids", [])
    ]
    declared_produced = set(stage.get("produces_contract_ids", []))
    declared_consumed = set(stage.get("consumes_contract_ids", []))
    produced_contracts: list[dict[str, Any]] = []
    consumed_contracts: list[dict[str, Any]] = []
    stage_contracts: list[dict[str, Any]] = []
    stage_module_ids: set[str] = set()
    for contract in outline.get("contracts", []):
        if not isinstance(contract, Mapping):
            continue
        cid = contract.get("id")
        is_produced = contract.get("owner_stage_id") == stage_id or cid in declared_produced
        is_consumed = stage_id in contract.get("consumer_stage_ids", []) or cid in declared_consumed
        if is_produced:
            produced_contracts.append(copy.deepcopy(dict(contract)))
            producer_mod = contract.get("producer_module_id")
            if isinstance(producer_mod, str) and producer_mod:
                stage_module_ids.add(producer_mod)
        if is_consumed:
            consumed_contracts.append(copy.deepcopy(dict(contract)))
            for consumer_mod in contract.get("consumer_module_ids", []):
                if isinstance(consumer_mod, str) and consumer_mod:
                    stage_module_ids.add(consumer_mod)
        if is_produced or is_consumed:
            stage_contracts.append(copy.deepcopy(dict(contract)))
    if not stage_module_ids and len(outline.get("stages", [])) == 1:
        stage_module_ids = {
            str(mod["id"])
            for mod in outline.get("modules", [])
            if isinstance(mod, Mapping) and isinstance(mod.get("id"), str)
        }
    modules = [
        copy.deepcopy(dict(mod))
        for mod in outline.get("modules", [])
        if isinstance(mod, Mapping) and mod.get("id") in stage_module_ids
    ]
    allocated_rules = list(dict.fromkeys(
        str(rule)
        for rule in [*outline.get("allocated_rules", []), *stage.get("allocated_rules", [])]
        if isinstance(rule, str) and rule
    ))
    allocated_skills = list(dict.fromkeys(
        str(skill)
        for skill in [*outline.get("allocated_skills", []), *stage.get("allocated_skills", [])]
        if isinstance(skill, str) and skill
    ))
    open_questions: list[dict[str, Any]] = []
    for question in outline.get("open_questions", []):
        if not isinstance(question, Mapping):
            continue
        scope_text = str(question.get("scope") or "")
        mentioned = {
            match for match in _STAGE_ID_MENTION_RE.findall(scope_text)
            if match in all_stage_ids
        }
        if not mentioned or stage_id in mentioned:
            open_questions.append(copy.deepcopy(dict(question)))
    projection: dict[str, Any] = {
        "outline_id": str(outline["id"]),
        "outline_title": str(outline["title"]),
        "outline_status": str(outline["status"]),
        "outline_schema_version": outline["schema_version"],
        "stage_id": stage_id,
        "stage_title": str(stage["title"]),
        "intended_outcome": str(stage["intended_outcome"]),
        "specification_id": stage.get("specification_id"),
        "task_plan_id": stage.get("task_plan_id"),
        "disposition": str(stage["disposition"]),
        "execution_path": execution_path(outline, stage),
        "source_ids": stage_source_ids,
        "outcomes": outcomes,
        "boundaries": boundaries,
        "business_flows": business_flows,
        "modules": modules,
        "produced_contracts": produced_contracts,
        "consumed_contracts": consumed_contracts,
        "contracts": stage_contracts,
        "allocated_rules": allocated_rules,
        "allocated_skills": allocated_skills,
        "open_questions": open_questions,
    }
    if outline_path is not None:
        projection["outline_path"] = outline_path
    if outline_state is not None:
        projection["outline_state"] = outline_state
    return projection


def resolve_stage_outline_projection(
    root: Path,
    spec_id: str | None = None,
    outline_id: str | None = None,
    stage_id: str | None = None,
    task_plan_id: str | None = None,
    *,
    require_lightweight: bool = False,
) -> dict[str, Any] | None:
    """Resolve read-only stage outline projection by specification ID, task plan ID, or (outline_id, stage_id)."""
    workspace_root = Path(root)
    if outline_id is not None or stage_id is not None:
        if not outline_id or not stage_id:
            _fail(
                "Outline stage projection requires both outline_id and stage_id",
                code="outline.stage-selector",
            )
        record = _located_record(workspace_root, FAMILY, str(outline_id))
        if record is None:
            _fail(f"Outline not found at canonical location: {outline_id}", code="outline.missing")
        _structure(record["data"])
        stage = next(
            (row for row in record["data"]["stages"] if row["id"] == str(stage_id)),
            None,
        )
        if stage is None:
            _fail(f"Unknown outline stage ID: {stage_id}", code="outline.stage-missing")
        if spec_id is not None and stage.get("specification_id") not in {None, spec_id}:
            _fail(
                "Outline stage specification_id contradicts requested specification ID",
                code="outline.association-mismatch",
            )
        if (task_plan_id is not None or require_lightweight) and execution_path(record["data"], stage) == "full":
            _fail(
                "Lightweight task plan cannot bind to a full outline stage",
                code="outline.execution-path",
            )
        if task_plan_id is not None and stage.get("task_plan_id") not in {None, task_plan_id}:
            _fail(
                "Outline stage task_plan_id contradicts requested task plan ID",
                code="outline.association-mismatch",
            )
        return project_stage_outline(
            record["data"],
            stage,
            outline_path=str(record["path"]),
            outline_state=str(record["state"]),
        )
    if task_plan_id is not None:
        association = task_plan_association(workspace_root, str(task_plan_id))
        if association is not None:
            if execution_path(association["outline"], association["stage"]) == "full":
                _fail(
                    "Lightweight task plan cannot bind to a full outline stage",
                    code="outline.execution-path",
                )
            if spec_id is not None and association["stage"].get("specification_id") not in {None, spec_id}:
                _fail(
                    "Outline stage specification_id contradicts requested specification ID",
                    code="outline.association-mismatch",
                )
            return project_stage_outline(
                association["outline"],
                association["stage"],
                outline_path=str(association["path"]),
                outline_state=str(association["state"]),
            )
        if spec_id is None:
            return None
    if spec_id is not None:
        association = specification_association(workspace_root, str(spec_id))
        if association is None:
            return None
        if require_lightweight and execution_path(association["outline"], association["stage"]) == "full":
            _fail(
                "Lightweight task plan cannot bind to a full outline stage",
                code="outline.execution-path",
            )
        return project_stage_outline(
            association["outline"],
            association["stage"],
            outline_path=str(association["path"]),
            outline_state=str(association["state"]),
        )
    _fail("Outline stage projection requires spec_id, task_plan_id, or outline_id and stage_id", code="outline.stage-selector")


def _located_record(root: Path, family: str, identity: str, bindings: Mapping[str, str] | None = None,
                    *, policy: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    selected = dict(policy or _policy(family))
    anchors = {"workspace_root": root}
    paths = [(item["state"], item["path"]) for item in artifact_locations(selected, anchors, identity=identity,
                                                                        bindings=bindings)]
    paths = [(state, path) for state, path in paths if path.is_file()]
    if len(paths) > 1:
        _fail(f"Canonical identity collision for {family}", code="identity.duplicate")
    if not paths:
        return None
    state, path = paths[0]
    if policy is None:
        return read_artifact(CATALOG_PATH, family, anchors, identity=identity, state=state, bindings=bindings)
    # Explicit supplied policy is used only for maintained exact schema reads.
    data = read_yaml_mapping(path)
    validate_artifact(selected, data, catalog_path=CATALOG_PATH, bindings=bindings)
    if data["id"] != identity:
        _fail("Final review identity does not match canonical location", code="identity.mismatch")
    return {"data": data, "path": str(path), "state": state,
            "digest": hashlib.sha256(path.read_bytes()).hexdigest()}


def _closure(root: Path, outline: Mapping[str, Any], stage: Mapping[str, Any], *, final_override: Mapping[str, Any] | None = None) -> None:
    closure = stage["closure"]
    if execution_path(outline, stage) == "lightweight":
        return  # The schema owns inline facts; no full record is referenced.
    plan_id = closure["plan_id"]
    plan = _located_record(root, "root-plan", plan_id, {"source_spec": stage["specification_id"]})
    if plan is None:
        _fail("Outline closure plan not found", code="outline.closure-plan")
    final = (final_override if final_override is not None
             and final_override["data"]["id"] == closure["final_review"]["id"]
             and final_override["data"]["plan_id"] == plan_id
             else _located_record(root, "final-workflow-review", closure["final_review"]["id"], {"plan": plan_id}))
    if final is None or final["digest"] != closure["final_review"]["sha256"]:
        _fail("Outline closure final review reference mismatch", code="outline.closure-reference")
    data = final["data"]
    expected_outcome = "accepted" if stage["disposition"] == "accepted" else "stopped"
    if (data.get("specification_id") != stage["specification_id"]
            or data["plan_identity"]["id"] != plan_id
            or data.get("stage_binding") != {"outline_id": outline["id"], "stage_id": stage["id"]}
            or data.get("stage_outcome") != expected_outcome):
        _fail("Outline closure does not belong to its exact stage", code="outline.closure-binding")


def execution_path(outline: Mapping[str, Any], stage: Mapping[str, Any]) -> str | None:
    return "full" if outline["schema_version"] == 1 else stage["execution_path"]


def _require_no_live_full_owner(root: Path, specification_id: str) -> None:
    from plans import _iter_task_bindings
    plan_ids = set()
    policy = _policy("root-plan")
    for item in _scan_candidates(CATALOG_PATH, policy, {"workspace_root": root},
                                 policy["lifecycle"]["states"]):
        if not isinstance(item["data"], dict) or item["data"].get("source_spec_id") != specification_id:
            continue
        if "diagnostic" in item:
            raise ArtifactError("Invalid associated full plan", [item["diagnostic"]])
        plan_ids.add(item["data"]["id"])
    for binding in _iter_task_bindings(root):
        if binding.get("plan_id") in plan_ids and (binding.get("ownership") or {}).get("state") != "released":
            _fail("Lightweight stage conflicts with a live full execution owner", code="outline.live-full-owner")


def validate_outline_write(
    anchors: Mapping[str, Path],
    data: Mapping[str, Any],
    *,
    final_override: Mapping[str, Any] | None = None,
    exclude_paths: set[Path] | frozenset[Path] | None = None,
) -> None:
    """Prewrite obligations of the shared owner, including direct store callers."""
    root = Path(anchors["workspace_root"])
    _structure(data)
    selected = select_artifact_policy(_policy(), data, catalog_path=CATALOG_PATH)
    target = canonical_artifact_path(selected, anchors, identity=data["id"], state="active")
    excluded = {target.resolve(), *(path.resolve() for path in (exclude_paths or set()))}
    supplied_module_repos = {
        module["repository_id"]
        for module in data.get("modules", [])
        if isinstance(module, Mapping) and isinstance(module.get("repository_id"), str)
    }
    if supplied_module_repos:
        previous: Mapping[str, Any] = {}
        if target.is_file():
            try:
                previous = read_artifact(CATALOG_PATH, FAMILY, anchors, identity=data["id"], state="active")["data"]
            except (ArtifactError, FileNotFoundError):
                pass
        retained_module_repos = {
            module["repository_id"]
            for module in previous.get("modules", [])
            if isinstance(module, Mapping) and isinstance(module.get("repository_id"), str)
        }
        validate_repository_labels(root, supplied_module_repos, retained=retained_module_repos)
    stage_specs = {
        stage["specification_id"]: stage["id"]
        for stage in data["stages"]
        if stage.get("specification_id") is not None
    }
    stage_tps = {
        stage["task_plan_id"]: stage["id"]
        for stage in data["stages"]
        if stage.get("task_plan_id") is not None
    }
    for stage in data["stages"]:
        spec_id = stage["specification_id"]
        tp_id = stage.get("task_plan_id")
        if spec_id is not None:
            if specification_association(root, spec_id, exclude=excluded) is not None:
                _fail("Specification already has an outline association", code="outline.association-duplicate")
            spec = _located_record(root, "specification", spec_id)
            if spec is None:
                if stage["disposition"] != "proposed":
                    _fail("Outline specification association does not resolve in this workspace", code="outline.specification-missing")
            elif spec["data"]["project"] != data["project"]:
                _fail("Outline specification project mismatch", code="outline.project-mismatch")
            from task_plans import associated_task_plans
            for consuming_tp in associated_task_plans(root, spec_id):
                consuming_tp_id = consuming_tp["data"]["id"]
                if (
                    task_plan_association(root, consuming_tp_id, exclude=excluded) is not None
                    or (consuming_tp_id in stage_tps and stage_tps[consuming_tp_id] != stage["id"])
                ):
                    _fail(
                        "Specification has a task plan already bound to another outline stage",
                        code="outline.association-mismatch",
                    )
            if execution_path(data, stage) == "lightweight":
                _require_no_live_full_owner(root, spec_id)
        if tp_id is not None:
            if execution_path(data, stage) == "full":
                _fail("Full outline stage cannot bind to a task plan", code="outline.execution-path")
            if task_plan_association(root, tp_id, exclude=excluded) is not None:
                _fail("Task plan already has an outline association", code="outline.association-duplicate")
            tp = _located_record(root, "task-plan", tp_id)
            if tp is None:
                if stage["disposition"] != "proposed":
                    _fail("Outline task plan association does not resolve in this workspace", code="outline.task-plan-missing")
            else:
                if tp["data"]["project"] != data["project"]:
                    _fail("Outline task plan project mismatch", code="outline.project-mismatch")
                tp_spec_id = tp["data"].get("source_spec_id")
                if spec_id is not None:
                    if tp_spec_id != spec_id:
                        _fail("Outline stage task_plan_id source_spec_id does not match stage specification_id", code="outline.association-mismatch")
                elif tp_spec_id is not None:
                    spec_assoc = specification_association(root, tp_spec_id, exclude=excluded)
                    if spec_assoc is not None or tp_spec_id in stage_specs:
                        _fail("Outline stage task plan binds to a specification owned by another stage", code="outline.association-mismatch")
        if stage["closure"] is not None:
            _closure(root, data, stage, final_override=final_override)


def validate_specification_association(anchors: Mapping[str, Path], data: Mapping[str, Any]) -> None:
    """The unchanged ordinary specification must match any exact reservation."""
    association = specification_association(Path(anchors["workspace_root"]), str(data["id"]))
    if association is not None and association["outline"]["project"] != data["project"]:
        _fail("Outline specification project mismatch", code="outline.project-mismatch")


def _require_no_active_specification_consumer(root: Path, specification_id: str, *,
                                              closing_task_plans: set[str] = frozenset()) -> None:
    for family in ("root-plan", "task-plan"):
        for item in _scan_candidates(CATALOG_PATH, _policy(family), {"workspace_root": root}, ["active"]):
            if isinstance(item["data"], dict) and item["data"].get("source_spec_id") == specification_id:
                if "diagnostic" in item:
                    raise ArtifactError("Invalid active specification consumer", [item["diagnostic"]])
                if family == "task-plan" and item["data"]["id"] in closing_task_plans:
                    continue  # Preflight only; the real spec transition rechecks without exclusions.
                _fail("Cannot archive specification while an active plan consumes it", code="specification.active-plan")


def require_archive_allowed(anchors: Mapping[str, Path], family: str, data: Mapping[str, Any], *, group_archive_id: str | None = None) -> None:
    """Location retention policy shared by old and current catalog callers."""
    if "workspace_root" not in anchors:
        return
    root = Path(anchors["workspace_root"])
    if family == "task-plan":
        from task_plans import TERMINAL_STATUSES, source_specification
        if data["status"] not in TERMINAL_STATUSES:
            _fail("Task plan requires a supplied terminal disposition before archive", code="task-plan.nonterminal")
        if data["source_spec_id"] is not None:
            spec = source_specification(root, data["source_spec_id"])
            if spec["data"]["project"] != data["project"]:
                _fail("Task plan specification project mismatch", code="relationship.project-mismatch")
    if family == FAMILY:
        if data["completion"]["state"] == "open":
            _fail("Cannot archive outline while it is open", code="outline.retained")
        if group_archive_id != data["id"]:
            _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
        return
    # No declared outline reference means no grouped retention scope. This also
    # preserves ordinary detached-record transitions when only stray files exist.
    candidates = _scan_candidates(CATALOG_PATH, _policy(), {"workspace_root": root}, ["active", "archived"])
    if not any(_has_stage_reference(item["data"]) for item in candidates):
        if group_archive_id is not None:
            _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
        if family == "specification":
            _require_no_active_specification_consumer(root, str(data["id"]))
        return
    if family == "task-plan":
        tp_assoc = task_plan_association(root, str(data["id"]))
        spec_id = data["source_spec_id"]
        spec_assoc = specification_association(root, spec_id) if spec_id is not None else None
        if tp_assoc is not None and spec_assoc is not None:
            if (tp_assoc["outline"]["id"] != spec_assoc["outline"]["id"]
                    or tp_assoc["stage"]["id"] != spec_assoc["stage"]["id"]):
                _fail("Task plan outline associations contradict each other", code="outline.association-duplicate")
        association = tp_assoc or spec_assoc
        if association is not None:
            if association["outline"]["completion"]["state"] == "open":
                _fail("Cannot archive grouped artifact while its outline is open", code="outline.retained")
            if group_archive_id != association["outline"]["id"]:
                _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
        elif group_archive_id is not None:
            _fail("Unbound task plan has no group membership", code="outline.archive-scope")
        return
    if family == "specification":
        spec_id = str(data["id"])
    elif family == "root-plan":
        spec_id = data["source_spec_id"]
    elif family in {"phase", "task", "executor-result", "implementation-review",
                    "accepted-task-result", "final-workflow-review"}:
        plan_id = str(data["plan_id"])
        policy = _policy("root-plan")
        # The root-plan locator has no source-spec variable. Parse only to obtain
        # the declared binding, then require the canonical structured reader.
        paths = [canonical_artifact_path(policy, {"workspace_root": root}, identity=plan_id, state=state)
                 for state in policy["lifecycle"]["states"]]
        existing = [path for path in paths if path.is_file()]
        if not existing:
            if group_archive_id is not None:
                _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
            return  # No canonical plan can establish exact grouped membership.
        if len(existing) != 1:
            _fail("Archive plan association cannot resolve canonically", code="outline.archive-plan")
        raw = read_yaml_mapping(existing[0])
        spec_id = str(raw.get("source_spec_id", ""))
        _located_record(root, "root-plan", plan_id, {"source_spec": spec_id})
    else:
        return
    association = specification_association(root, spec_id)
    if association is not None:
        if association["outline"]["completion"]["state"] == "open":
            _fail("Cannot archive grouped artifact while its outline is open", code="outline.retained")
        if group_archive_id != association["outline"]["id"]:
            _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
    elif group_archive_id is not None:
        _fail("Grouped archive requires its exact group finalizer scope", code="outline.archive-scope")
    elif family == "specification":
        _require_no_active_specification_consumer(root, spec_id)


def read_outline(args: argparse.Namespace, identity: str | None = None) -> dict[str, Any]:
    record = _located_record(resolve_workspace_root(args), FAMILY, identity or args.id)
    if record is None:
        _fail("Outline not found at canonical location", code="outline.missing")
    _structure(record["data"])
    return record


_OUTLINE_GRAPH_FAMILIES = frozenset({
    FAMILY,
    "specification",
    "task-plan",
    "root-plan",
    "final-workflow-review",
})


def cmd_read_outline(args: argparse.Namespace) -> None:
    record = read_outline(args)
    from documents import canonical_graph
    navigation = next(
        row for row in canonical_graph(
            args, root=resolve_workspace_root(args), families=_OUTLINE_GRAPH_FAMILIES,
        )["artifacts"]
        if row["family"] == FAMILY and row["path"] == record["path"]
    )
    print(json.dumps({**record, "navigation": navigation}, ensure_ascii=False, sort_keys=True))


def index_outlines(args: argparse.Namespace) -> list[dict[str, Any]]:
    anchors = {"workspace_root": resolve_workspace_root(args)}
    try:
        rebuild_index(CATALOG_PATH, FAMILY, anchors)
    except ArtifactError as error:
        print(json.dumps({"family": FAMILY, "index_effect": "stale", "index_diagnostics": error.diagnostics,
                          "index_diagnostic_count": error.diagnostic_count}, sort_keys=True), file=sys.stderr)
    from documents import canonical_graph
    return [{**read_artifact(CATALOG_PATH, FAMILY, anchors, identity=row["id"], state=row["state"])["data"], **row}
            for row in canonical_graph(
                args, root=anchors["workspace_root"], families=_OUTLINE_GRAPH_FAMILIES,
            )["artifacts"] if row["family"] == FAMILY]


def cmd_list_outlines(args: argparse.Namespace) -> None:
    for row in index_outlines(args):
        if not args.status or row["status"] == args.status:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def cmd_index_outlines(args: argparse.Namespace) -> None:
    result = rebuild_index(CATALOG_PATH, FAMILY, {"workspace_root": resolve_workspace_root(args)})
    from documents import canonical_graph
    graph = canonical_graph(args, root=resolve_workspace_root(args))
    print(json.dumps({**result, "outlines": [row for row in graph["artifacts"] if row["family"] == FAMILY],
                      "unresolved": graph["unresolved"]}, sort_keys=True))


def _is_markdown_front_matter(text: str) -> bool:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.startswith("---\n") and "\n---\n" in normalized[4:]


def cmd_write_outline(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    authority = resolve_working_workspace(root)
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=args.id)
    if args.status not in QUALIFICATION_TRANSITIONS:
        _fail("Invalid outline qualification status")
    source_label = "<stdin>" if str(args.content_file) == "-" else str(args.content_file)
    raw_text = read_text_input(args.content_file)
    if _is_markdown_front_matter(raw_text):
        _fail(
            f"Outline Markdown write input is retired; provide canonical YAML input ({source_label})",
            code="artifact.markdown-retired",
        )
    semantic = parse_yaml_mapping(raw_text, source=source_label)
    if STRUCTURAL_INPUT_FIELDS.intersection(semantic):
        _fail("Outline semantic input contains structural field override")
    requested_version = getattr(args, "schema_version", None)
    if requested_version not in {None, 4}:
        _fail("Canonical YAML outline input emits schema_version 4 only", code="outline.schema-version")
    version = 4
    anchors = {"workspace_root": root}
    active_locations = [
        item for item in artifact_locations(_policy(), anchors, identity=args.id, states=["active"])
        if item["path"].exists()
    ]
    if len(active_locations) > 1:
        _fail(f"Outline canonical identity collision: {args.id}", code="identity.duplicate")
    existing = None
    existing_location = active_locations[0] if active_locations else None
    if existing_location is not None:
        if existing_location["policy"]["representation"] != "yaml":
            _fail(
                f"Active Markdown outline {args.id} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
                code="artifact.markdown-retired",
            )
        try:
            existing = read_yaml_mapping(existing_location["path"])
        except ArtifactError:
            existing = {}
    if existing is not None and args.status != "draft":
        _fail("Outline content updates must return the outline to draft")
    if existing is not None and existing.get("status") == "superseded":
        _fail("Superseded outline content cannot be changed")
    from specs import _creation_date
    today = now_date()
    merged_semantic = retain_fields(existing, semantic) if version >= 3 else semantic
    data = {**merged_semantic, "artifact_type": FAMILY, "schema_version": version, "id": args.id,
            "title": args.title, "purpose": args.purpose, "status": args.status,
            "date_created": _creation_date(existing or {}, today), "last_updated": today}
    result = write_artifact(
        CATALOG_PATH, FAMILY, anchors, data, state="active", body=None,
    )
    if result["index_effect"] == "stale":
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(rel(Path(result["path"]), args))


def cmd_set_outline_status(args: argparse.Namespace) -> None:
    record = read_outline(args)
    anchors = {"workspace_root": resolve_workspace_root(args)}
    if args.status == "archived":
        if record["state"] != "archived":
            if record["data"]["completion"]["state"] == "open":
                _fail("Cannot archive outline while it is open", code="outline.retained")
            _fail("Use finalize-outline to archive a closed outline and its grouped members", code="outline.archive-scope")
    else:
        data = dict(record["data"])
        if record["state"] != "active":
            _fail("Archived outline qualification cannot be changed")
        if record["representation"] != "yaml":
            _fail(
                f"Active Markdown outline {args.id} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
                code="artifact.markdown-retired",
            )
        if args.status != data["status"]:
            if args.status not in QUALIFICATION_TRANSITIONS.get(data["status"], set()):
                _fail("Invalid outline qualification transition")
            data.update(status=args.status, last_updated=now_date())
        if data.get("schema_version") == 3:
            data["schema_version"] = 4
        result = write_artifact(CATALOG_PATH, FAMILY, anchors, data, state="active", body=None)
        if result["index_effect"] == "stale":
            print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(args.id)


def _stage_settlement_data(association: Mapping[str, Any], review: Mapping[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(association["outline"])
    stage = next(row for row in data["stages"] if row["id"] == association["stage"]["id"])
    final = review["data"]
    if execution_path(data, stage) != "full":
        _fail("Full settlement requires a full stage path", code="outline.execution-path")
    final_version = final.get("schema_version")
    if (association["state"] != "active" or data["completion"]["state"] != "open"
            or not (type(final_version) is int and final_version >= 2)
            or final.get("stage_binding") != {"outline_id": data["id"], "stage_id": stage["id"]}
            or final.get("specification_id") != stage["specification_id"]):
        _fail("Stage settlement requires its exact active open outline association", code="outline.settlement-binding")
    outcome = final.get("stage_outcome")
    if outcome == "accepted" and final.get("verdict") == "accept":
        stage.update(disposition="accepted", reason=None)
    elif outcome == "stopped" and final.get("verdict") == "blocked" and final.get("reasons"):
        stage.update(disposition="omitted", reason="; ".join(final["reasons"]))
    else:
        _fail("Stage settlement requires an accepted or explicitly stopped controller decision", code="outline.settlement-outcome")
    stage["closure"] = {"plan_id": final["plan_id"], "final_review": {"id": final["id"], "sha256": review["digest"]}}
    if data.get("schema_version") == 3:
        data["schema_version"] = 4
    data["last_updated"] = now_date()
    return data


def cmd_settle_lightweight_stage(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    record = read_outline(args, args.outline_id)
    data = copy.deepcopy(record["data"])
    stage = next((row for row in data["stages"] if row["id"] == args.stage_id), None)
    outline_version = data.get("schema_version")
    if (stage is None or not (type(outline_version) is int and outline_version >= 2)
            or execution_path(data, stage) != "lightweight"):
        _fail("Settlement requires an exact lightweight stage", code="outline.execution-path")
    if record["representation"] != "yaml":
        _fail(
            f"Active Markdown outline {args.outline_id} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
            code="artifact.markdown-retired",
        )
    semantic = read_yaml_input(args.content_file)
    if set(semantic) - {"outcome", "reason", "closure"} or not {"outcome", "closure"}.issubset(semantic):
        _fail("Invalid lightweight settlement input", code="outline.settlement-input")
    outcome = semantic["outcome"]
    reason = semantic.get("reason")
    if outcome == "accepted":
        if reason is not None:
            _fail("Accepted settlement reason must be null", code="outline.settlement-input")
        disposition = "accepted"
    elif outcome == "stopped" and isinstance(reason, str) and reason.strip():
        disposition = "omitted"
    else:
        _fail("Supply accepted or stopped with its reason", code="outline.settlement-input")
    closure = semantic["closure"]
    if not isinstance(closure, dict):
        _fail("Lightweight settlement requires inline closure", code="outline.settlement-input")
    supplied = {"disposition": disposition, "reason": reason, "closure": closure}
    candidate = copy.deepcopy(data)
    if candidate.get("schema_version") == 3:
        candidate["schema_version"] = 4
    candidate_stage = next(row for row in candidate["stages"] if row["id"] == stage["id"])
    candidate_stage.update(supplied)
    validate_artifact(family_variants(_policy())[0], candidate, catalog_path=CATALOG_PATH)
    if all(stage[key] == value for key, value in supplied.items()):
        print(json.dumps({"status": "settled-retained", "outline_id": data["id"],
                          "stage_id": stage["id"], "stage_outcome": outcome,
                          "write_effect": "unchanged", "index_effect": "not-run"}, sort_keys=True))
        return
    if (record["state"] != "active" or data["status"] != "verified"
            or data["completion"]["state"] != "open" or stage["disposition"] != "selected"
            or stage["closure"] is not None):
        _fail("Settlement requires its qualified active selected stage", code="outline.settlement-transition")
    spec_id = stage.get("specification_id")
    tp_id = stage.get("task_plan_id")
    if spec_id is None and tp_id is None:
        _fail("Settlement requires a specification or task plan association", code="outline.settlement-binding")
    if spec_id is not None:
        association = specification_association(root, spec_id)
        if (association is None or association["outline"]["id"] != data["id"]
                or association["stage"]["id"] != stage["id"]):
            _fail("Settlement specification association is not exact", code="outline.settlement-binding")
        spec = _located_record(root, "specification", spec_id)
        if spec is None or spec["state"] != "active" or spec["data"]["status"] != "verified":
            _fail("Settlement requires an active qualified ordinary specification", code="outline.specification")
    if tp_id is not None:
        tp_assoc = task_plan_association(root, tp_id)
        if (tp_assoc is None or tp_assoc["outline"]["id"] != data["id"]
                or tp_assoc["stage"]["id"] != stage["id"]):
            _fail("Settlement task plan association is not exact", code="outline.settlement-binding")
        tp = _located_record(root, "task-plan", tp_id)
        if tp is None or tp["state"] != "active" or tp["data"]["status"] == "superseded":
            _fail("Settlement requires an active non-superseded task plan", code="outline.task-plan")
        if tp["data"]["project"] != data["project"]:
            _fail("Outline task plan project mismatch", code="outline.project-mismatch")
        if spec_id is not None and tp["data"].get("source_spec_id") != spec_id:
            _fail("Settlement task plan source_spec_id contradicts stage specification_id", code="outline.settlement-binding")
    authority = resolve_working_workspace(root)
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=data["id"])
    candidate["last_updated"] = now_date()
    written = write_artifact(CATALOG_PATH, FAMILY, {"workspace_root": root}, candidate,
                             state="active", body=None)
    print(json.dumps({**written, "status": "settled-retained", "outline_id": data["id"],
                      "stage_id": stage["id"], "stage_outcome": outcome, "archived": 0}, sort_keys=True))


def preflight_stage_reference(root: Path, association: Mapping[str, Any], review: Mapping[str, Any]) -> tuple[dict[str, Any], None]:
    data = _stage_settlement_data(association, review)
    current = _located_record(root, FAMILY, data["id"])
    if current is None or current["state"] != "active" or current["data"] != association["outline"]:
        _fail("Outline association changed before settlement", code="outline.settlement-stale")
    if current["representation"] != "yaml":
        _fail(
            f"Active Markdown outline {data['id']} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
            code="artifact.markdown-retired",
        )
    validate_artifact(family_variants(_policy())[0], data, catalog_path=CATALOG_PATH)
    validate_outline_write({"workspace_root": root}, data, final_override=review)
    return data, None


def refresh_stage_reference(root: Path, association: Mapping[str, Any], review: Mapping[str, Any]) -> dict[str, Any]:
    data, body = preflight_stage_reference(root, association, review)
    return write_artifact(CATALOG_PATH, FAMILY, {"workspace_root": root}, data,
                          state="active", body=body)


def preflight_stage_bindings(
    root: Path,
    plan_id: str,
    *,
    task_ids: set[str],
    accepted_ids: set[str],
    allow_active_release: bool = False,
) -> list[dict[str, Any]]:
    from plans import (_iter_task_bindings, validate_ownership_shape,
                       CompletionProvenanceError)
    from completion_provenance import matches_execution_binding_id, reconcile_released_binding_ownership
    bindings = [binding for binding in _iter_task_bindings(root) if binding.get("plan_id") == plan_id]
    seen: set[str] = set()
    for binding in bindings:
        task_id = str(binding.get("task_id") or "")
        if task_id not in task_ids or task_id in seen:
            _fail("Stage release binding does not belong to one exact canonical task", code="outline.release-membership")
        seen.add(task_id)
        try:
            ownership = validate_ownership_shape(binding.get("ownership"))
            ownership, reconciled = reconcile_released_binding_ownership(
                root / ".work-bundle/runtime/completion-provenance", ownership,
            )
            if reconciled:
                binding["ownership"] = ownership
                binding["_sync_binding_file"] = True
        except (CompletionProvenanceError, TypeError) as error:
            _fail("Stage binding ownership is invalid", code="outline.release-ownership")
        state = ownership["state"]
        if (not matches_execution_binding_id(
                ownership["binding_id"],
                plan_id=plan_id,
                task_id=task_id,
                execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
            )
                or ownership["original_owner"] != task_id
                or state not in {"active", "releasable", "released"}
                or ownership["current_owner"] != ownership["original_owner"]
                or ownership["repair_owner"] is not None or ownership["rereview_owner"] is not None
                or (state in {"released", "releasable"} and ownership["releasable"] is not True)
                or (state == "active" and not allow_active_release and task_id not in accepted_ids)):
            _fail("Stage binding has an unsettled execution or repair owner", code="outline.release-live-owner")
    return bindings


def _git_common_dir(source: Path) -> Path | None:
    completed = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode or not completed.stdout.strip():
        return None
    raw = Path(completed.stdout.strip())
    return raw.resolve() if raw.is_absolute() else (source / raw).resolve()


def _candidate_matches_root(
    source_root: Path,
    target: Mapping[str, Any],
    builder,
) -> bool:
    kind = str(target["kind"])
    changed_paths = [item["path"] for item in target["manifest"]]
    try:
        if kind == "commit":
            current = builder(
                source_root=source_root,
                kind="commit",
                candidate_commit=target["base_commit"],
                changed_paths=changed_paths,
            )
        else:
            current = builder(
                source_root=source_root,
                kind="worktree",
                base_commit=target["base_commit"],
                changed_paths=changed_paths,
            )
    except (ValueError, SystemExit):
        return False
    return current["manifest"] == target["manifest"] and current["sha256"] == target["sha256"]


def _preflight_stage_candidate(source: Path, baseline: Mapping[str, Any],
                               repositories: list[dict[str, Any]], chain: Mapping[str, Any],
                               candidate: Mapping[str, Any], *, dirty: bool) -> None:
    from execution_context import build_implementation_review_candidate

    repo_roots = [Path(item["root"]).expanduser().resolve() for item in repositories]
    common_dirs = {root_path: _git_common_dir(root_path) for root_path in repo_roots}
    source_common = common_dirs.get(source)

    paths: set[str] = set()
    if dirty:
        changed = subprocess.run(["git", "-C", str(source), "diff", "--name-only", "--no-renames", "-z", "HEAD"], capture_output=True, text=True)
        untracked = subprocess.run(["git", "-C", str(source), "ls-files", "--others", "--exclude-standard", "-z"], capture_output=True, text=True)
        if changed.returncode or untracked.returncode:
            _fail("Stage repository changes are unavailable", code="outline.repository-candidate")
        paths = set((changed.stdout + untracked.stdout).split("\0")) - {""}
    covered: set[str] = set()
    checked: set[tuple[str, str, str]] = set()
    for record in chain["review_records"]:
        reviewed = record["data"]
        target = reviewed["target"]
        final_candidate = all(target[key] == candidate[key] for key in ("kind", "sha256"))
        if not dirty and not final_candidate:
            continue
        repository_ids = {
            repository_id
            for executor, bindings, _state in chain["executor_records"]
            if reviewed.get("scope") == "task" and bindings["task"] == reviewed.get("task_id")
            for repository_id in [executor["data"]["repository_observations"].get("repository_id")]
            if isinstance(repository_id, str) and repository_id
        }
        if len(repository_ids) == 1:
            if baseline["repository_id"] not in repository_ids:
                continue
            peer_roots = [
                Path(item["root"]).expanduser().resolve()
                for item in repositories
                if item.get("repository_id") == baseline["repository_id"]
                and common_dirs.get(Path(item["root"]).expanduser().resolve()) == source_common
            ]
        else:
            # An unscoped review is usable only where its exact Git basis has
            # one declared repository common-dir; multiple worktrees of one repo share it.
            roots = {
                root_path for root_path in repo_roots
                if subprocess.run(["git", "-C", str(root_path), "cat-file", "-e",
                                   target["base_commit"] + "^{commit}"], capture_output=True).returncode == 0
            }
            if source not in roots:
                continue
            matched_commons = {common_dirs.get(root_path) for root_path in roots}
            if None in matched_commons or len(matched_commons) != 1:
                if len(matched_commons) > 1 or roots != {source}:
                    if final_candidate:
                        _fail("Stage candidate repository association is ambiguous", code="outline.repository-candidate")
                    continue
            peer_roots = [
                root_path for root_path in roots
                if common_dirs.get(root_path) == source_common
            ]
        target_kind = str(target["kind"])
        identity = (target_kind, target["base_commit"], target["sha256"])
        if identity in checked:
            continue
        checked.add(identity)
        if target_kind == "commit":
            if _candidate_matches_root(source, target, build_implementation_review_candidate):
                # Commit reviews verify immutable commit bytes, never uncommitted dirty worktree files.
                continue
            if not dirty and final_candidate:
                _fail("Stage reviewed candidate is not exact", code="outline.repository-candidate")
            continue
        matched_source = _candidate_matches_root(source, target, build_implementation_review_candidate)
        if matched_source:
            covered.update(item["path"] for item in target["manifest"])
        elif not dirty and final_candidate:
            if not any(
                peer != source and _candidate_matches_root(peer, target, build_implementation_review_candidate)
                for peer in peer_roots
            ):
                _fail("Stage reviewed candidate is not exact", code="outline.repository-candidate")
    if dirty and (not paths or not paths.issubset(covered)):
        _fail("Stage dirty repository lacks an exact repository-bound candidate covering its changes",
              code="outline.repository-candidate")


def settle_reviewed_stage(args: argparse.Namespace, association: Mapping[str, Any], review: Mapping[str, Any], *, before_release=None) -> dict[str, Any]:
    from plans import _release_plan_bindings, _raise_finalization_partial
    from review_runtime import validate_final_workflow_chain
    from review_identity import load_canonical_plan_tree, require_qualified_plan_and_spec
    root = resolve_workspace_root(args)
    data = _stage_settlement_data(association, review)
    closure = association["stage"]["closure"]
    exact = {"plan_id": review["data"]["plan_id"], "final_review": {"id": review["data"]["id"], "sha256": review["digest"]}}
    if closure is not None and closure != exact:
        _fail("Stage settlement reference is stale; refresh through its final writer", code="outline.settlement-stale")
    if closure is None:
        if (
            association["outline"].get("status") != "verified"
            or association["stage"].get("disposition") != "selected"
        ):
            _fail(
                "Stage settlement requires a verified outline and selected stage",
                code="outline.settlement-qualification",
            )
        chain = validate_final_workflow_chain(
            args, review["data"], finalization=True, anchors={"workspace_root": root},
        )
        tree = require_qualified_plan_and_spec(root, str(args.plan_id), tree=chain["tree"])
        repositories = review["data"]["repository_finalization"]["repositories"]
        accepted = review["data"]["stage_outcome"] == "accepted"
        from plans import _repository_post_merge_baseline_matches
        for baseline in repositories:
            source = Path(baseline["root"]).expanduser().resolve()
            head = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True)
            dirty = subprocess.run(["git", "-C", str(source), "status", "--porcelain"], capture_output=True, text=True)
            current_head = head.stdout.strip()
            post_merge = (
                not head.returncode and not dirty.returncode and not dirty.stdout
                and current_head != baseline["head"]
                and _repository_post_merge_baseline_matches(root, str(args.plan_id), baseline, current_head)
            )
            if head.returncode or dirty.returncode or (current_head != baseline["head"] and not post_merge):
                _fail("Stage settlement repository baseline is not exact and safely retained", code="outline.repository-baseline")
            if accepted and not post_merge:
                _preflight_stage_candidate(source, baseline, repositories, chain,
                                           review["data"]["candidate_identity"], dirty=bool(dirty.stdout))
    else:
        # Settlement is historical. Read structural task membership only; never
        # renew old acceptance/source authority just to retry resource release.
        _closure(root, association["outline"], association["stage"])
        tree = load_canonical_plan_tree(root, str(args.plan_id), finalization=True)
    accepted_ids = {reference["task_id"] for reference in review["data"]["accepted_results"]}
    allow_active_release = (
        closure is None and review["data"].get("stage_outcome") == "stopped"
    )
    bindings = preflight_stage_bindings(
        root, str(args.plan_id), task_ids=set(tree["tasks"]),
        accepted_ids=accepted_ids, allow_active_release=allow_active_release,
    )
    validate_outline_write({"workspace_root": root}, data)
    completed: list[dict[str, str]] = []
    if closure is None and before_release is not None:
        before_release(bindings, completed)
    released = _release_plan_bindings(root, str(args.plan_id), bindings, completed)
    if closure is None:
        try:
            written = refresh_stage_reference(root, association, review)
            if written["index_effect"] == "stale":
                raise ArtifactError("Stage settled but outline index is stale", written["index_diagnostics"],
                                    write_effect="applied", index_effect="stale")
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed, {"operation": "outline-settlement", "identity": data["id"]}, error)
    return {"status": "settled-retained", "plan_id": str(args.plan_id),
            "final_review_id": review["data"]["id"], "stage_outcome": review["data"]["stage_outcome"],
            "released_tasks": released["released"], "archived": 0}


def _group_members(root: Path, outline: Mapping[str, Any], outline_record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Enumerate catalog candidates, then establish exact declared relationships.

    Terminal references establish settlement, while canonical parent bindings
    establish the complete archive set, including draft and superseded members.
    """
    anchors = {"workspace_root": root}
    specs = {stage["specification_id"] for stage in outline["stages"] if stage["specification_id"] is not None}
    members: list[dict[str, Any]] = []
    for spec_id in sorted(specs):
        association = specification_association(root, spec_id)
        if association is None or association["outline"]["id"] != outline["id"]:
            _fail("Grouped specification association changed", code="outline.group-membership")
        record = _located_record(root, "specification", spec_id)
        if record is not None:
            if record["data"]["project"] != outline["project"]:
                _fail("Grouped specification project mismatch", code="outline.project-mismatch")
            members.append({**record, "family": "specification", "bindings": {}})
        elif any(stage["specification_id"] == spec_id and stage["closure"] is not None for stage in outline["stages"]):
            _fail("Settled stage specification is missing", code="outline.specification-missing")
    policy = _policy("root-plan")
    plan_ids: set[str] = set()
    for item in _scan_candidates(CATALOG_PATH, policy, anchors, policy["lifecycle"]["states"]):
        if not isinstance(item["data"], dict) or item["data"].get("source_spec_id") not in specs:
            continue
        if "diagnostic" in item:
            raise ArtifactError("Invalid grouped plan", [item["diagnostic"]])
        plan_ids.add(item["data"]["id"])
        members.append({**item, "family": "root-plan"})
    from artifact_store import plan_descendants
    members.extend(plan_descendants(CATALOG_PATH, anchors, plan_ids))
    from task_plans import associated_task_plans
    direct_task_plans = {stage["task_plan_id"] for stage in outline["stages"] if stage.get("task_plan_id") is not None}
    seen_task_plans: set[str] = set()
    for tp_id in sorted(direct_task_plans):
        tp_assoc = task_plan_association(root, tp_id)
        if tp_assoc is None or tp_assoc["outline"]["id"] != outline["id"]:
            _fail("Grouped task plan association changed", code="outline.group-membership")
        record = _located_record(root, "task-plan", tp_id)
        if record is not None:
            if record["data"]["project"] != outline["project"]:
                _fail("Grouped task plan project mismatch", code="outline.project-mismatch")
            tp_bindings = (
                {"source_spec": record["data"]["source_spec_id"]}
                if record["data"].get("source_spec_id") is not None
                else {}
            )
            members.append({**record, "family": "task-plan", "bindings": tp_bindings})
            seen_task_plans.add(tp_id)
        elif any(stage.get("task_plan_id") == tp_id and stage["closure"] is not None for stage in outline["stages"]):
            _fail("Settled stage task plan is missing", code="outline.task-plan-missing")
    for spec_id in sorted(specs):
        for record in associated_task_plans(root, spec_id):
            if record["data"]["id"] in seen_task_plans:
                continue
            seen_task_plans.add(record["data"]["id"])
            members.append({**record, "family": "task-plan", "bindings": record["validated_bindings"]})
    members.append({**outline_record, "family": FAMILY, "bindings": {}})
    return members


def cmd_finalize_outline(args: argparse.Namespace) -> None:
    from plans import _release_plan_bindings, _raise_finalization_partial
    root = resolve_workspace_root(args)
    anchors = {"workspace_root": root}
    record = read_outline(args)
    outline = record["data"]
    if outline["completion"]["state"] == "open":
        _fail("Group archive requires an explicit completed or stopped outline decision", code="outline.unsettled")
    # Exact terminal records are historical settlement facts. Do not validate
    # current task authority, live product bytes, or former checkout cleanliness.
    for stage in outline["stages"]:
        if stage["closure"] is not None:
            _closure(root, outline, stage)
            if execution_path(outline, stage) == "lightweight":
                continue
            final = _located_record(root, "final-workflow-review", stage["closure"]["final_review"]["id"],
                                    {"plan": stage["closure"]["plan_id"]})["data"]
            knowledge = final["knowledge_return"]
            if knowledge["status"] in {"pending", "blocked"} and not str(knowledge["reference"] or "").strip():
                _fail("Deferred stage knowledge return requires an explicit owned disposition", code="outline.knowledge-disposition")
    members = _group_members(root, outline, record)
    source_by_plan = {item["data"]["id"]: item["data"]["source_spec_id"]
                      for item in members if item["family"] == "root-plan"}
    from plans import _iter_task_bindings
    current_bindings = _iter_task_bindings(root)
    for stage in outline["stages"]:
        if stage["disposition"] != "omitted" or stage["closure"] is not None:
            continue
        if stage["specification_id"] is None:
            continue
        plan_ids = {plan_id for plan_id, spec_id in source_by_plan.items() if spec_id == stage["specification_id"]}
        factual = any(item["family"] in {"executor-result", "accepted-task-result", "implementation-review", "final-workflow-review"}
                      and item["data"]["plan_id"] in plan_ids for item in members)
        started = factual or any(binding.get("plan_id") in plan_ids for binding in current_bindings)
        if started:
            _fail("Started omitted stage requires its exact stopped final reference", code="outline.stop-reference")
    plan_items = {item["data"]["id"]: item["data"] for item in members if item["family"] == "root-plan"}
    stopped_plan_ids = {
        stage["closure"]["plan_id"]
        for stage in outline["stages"]
        if (
            execution_path(outline, stage) == "full"
            and stage["disposition"] == "omitted"
            and stage["closure"] is not None
        )
    }
    releases: list[tuple[str, list[dict[str, Any]]]] = []
    for plan_id in sorted(plan_items):
        task_ids = {item["data"]["id"] for item in members if item["family"] == "task" and item["data"]["plan_id"] == plan_id}
        allow_active_release = (
            plan_items[plan_id].get("status") == "superseded"
            or plan_id in stopped_plan_ids
        )
        # Superseded/stopped grouped plans may still retain repair-free active bindings after abandonment.
        releases.append((
            plan_id,
            preflight_stage_bindings(
                root, plan_id, task_ids=task_ids, accepted_ids=set(),
                allow_active_release=allow_active_release,
            ),
        ))
    for item in members:
        if item["state"] == "archived":
            continue
        require_archive_allowed(anchors, item["family"], item["data"], group_archive_id=outline["id"])
        policy = _policy(item["family"])
        if "archived" not in policy["lifecycle"]["transitions"].get(item["state"], []):
            _fail("Grouped member cannot be archived from its current state", code="outline.group-transition")
        bindings = item["bindings"]
        destinations = artifact_locations(policy, anchors, identity=item["data"]["id"], states=["archived"], bindings=bindings)
        if any(destination["path"].exists() for destination in destinations):
            _fail("Group archive destination already exists", code="outline.group-destination")
    completed: list[dict[str, str]] = []
    released: list[str] = []
    for plan_id, bindings in releases:
        released.extend(_release_plan_bindings(root, plan_id, bindings, completed)["released"])
    archived = 0
    for item in members:
        if item["state"] == "archived":
            continue
        operation = {"operation": "artifact-transition", "family": item["family"], "identity": item["data"]["id"]}
        try:
            transition_artifact(CATALOG_PATH, item["family"], anchors, identity=item["data"]["id"],
                                current_state=item["state"], target_state="archived", bindings=item["bindings"],
                                group_archive_id=outline["id"])
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed, operation, error)
        completed.append(operation)
        archived += 1
    for family in sorted({item["family"] for item in members}):
        operation = {"operation": "index-rebuild", "family": family, "identity": outline["id"]}
        try:
            rebuild_index(CATALOG_PATH, family, anchors)
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed, operation, error)
        completed.append(operation)
    import plans as plans_module
    for plan_id in sorted(plan_items):
        plans_module.prune_released_plan_staging(root, plan_id)
    print(json.dumps({"status": "archived", "outline_id": outline["id"], "archived": archived,
                      "released_tasks": sorted(set(released))}, sort_keys=True))
