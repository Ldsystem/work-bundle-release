#!/usr/bin/env python3
"""Current Stage 5 review, accepted-result, and final-review adapters."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH, _scan_candidates, attach_safe_diagnostic,
    canonical_artifact_path, extract_index_field, family_policy, load_catalog,
    raise_safe_exit, read_artifact, read_yaml_input, read_yaml_mapping, rebuild_index,
    serialize_artifact, transition_artifact, validate_artifact,
)
from core import now_date, resolve_workspace_root
from review_identity import (
    canonical_plan_tree_identity,
    canonical_task_authority_identity,
    canonical_task_data,
    load_canonical_plan_tree,
    plan_tree_identity_is_current,
    require_qualified_plan_and_spec,
    task_authority_identity_is_current,
)


CURRENT_CATALOG = CURRENT_CATALOG_PATH
CURRENT_FAMILIES = {"implementation-review", "accepted-task-result", "final-workflow-review"}
CURRENT_STRUCTURAL_FIELDS = {
    "artifact_type", "schema_version", "id", "plan_id", "task_id",
    "target_sha256", "product_sha256", "knowledge_action", "date_created", "last_updated",
}
ACCEPTED_STRUCTURAL_FIELDS = {"authority_identity", "started_at", "accepted_at"}


def _schema_version_at_least(data: Mapping[str, Any], minimum: int) -> bool:
    version = data.get("schema_version")
    return type(version) is int and version >= minimum


def _review_target_sha256(review_data: Mapping[str, Any]) -> Any:
    target = review_data.get("target")
    if isinstance(target, Mapping) and target.get("sha256") is not None:
        return target.get("sha256")
    return review_data.get("target_sha256")


def _accepted_product_sha256(accepted_data: Mapping[str, Any]) -> Any:
    product = accepted_data.get("product_identity")
    if isinstance(product, Mapping) and product.get("sha256") is not None:
        return product.get("sha256")
    return accepted_data.get("product_sha256")


def _accepted_knowledge_action(accepted_data: Mapping[str, Any]) -> Any:
    knowledge = accepted_data.get("knowledge_disposition")
    if isinstance(knowledge, Mapping) and knowledge.get("action") is not None:
        return knowledge.get("action")
    return accepted_data.get("knowledge_action")


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def plan_review_identity(root: Path, plan_path: Path, *, content: str | None = None) -> dict[str, Any]:
    """Digest one canonical, schema-valid plan tree."""

    plan_root = root / ".work-bundle/orchestration/plan"
    if not plan_path.resolve().is_relative_to(plan_root.resolve()):
        raise SystemExit("plan identity path escapes the canonical plan store")
    if content is not None:
        raise SystemExit("plan identity requires canonical stored authority")
    root_data = read_yaml_mapping(plan_path)
    plan_id = str(root_data.get("id") or "")
    tree = load_canonical_plan_tree(root, plan_id)
    lifecycle = str(tree["state"])
    expected = canonical_artifact_path(
        _policy("root-plan"),
        {"workspace_root": root},
        identity=plan_id,
        state=lifecycle,
    )
    if expected.resolve() != plan_path.resolve():
        raise SystemExit("plan identity requires the canonical root plan path")
    return canonical_plan_tree_identity(root, plan_id, state=lifecycle)


def _workspace(args: argparse.Namespace) -> Path:
    return resolve_workspace_root(args)


def _anchors(args: argparse.Namespace) -> dict[str, Path]:
    return {"workspace_root": _workspace(args)}


def _policy(family: str) -> dict[str, Any]:
    if family not in CURRENT_FAMILIES and family not in {
        "executor-result", "root-plan", "phase", "task"
    }:
        raise SystemExit(f"Unsupported current review family: {family}")
    return family_policy(load_catalog(CURRENT_CATALOG), family)


def _creation_date(data: Mapping[str, Any], today: str) -> str:
    value = data.get("date_created")
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return today


def _semantic_input(args: argparse.Namespace, family: str) -> dict[str, Any]:
    data = read_yaml_input(args.content_file)
    forbidden = set(CURRENT_STRUCTURAL_FIELDS)
    if family == "accepted-task-result":
        forbidden.update(ACCEPTED_STRUCTURAL_FIELDS)
    if family == "final-workflow-review":
        forbidden.add("stage_binding")
    overrides = sorted(forbidden.intersection(data))
    if overrides:
        raise SystemExit(f"{family} semantic input contains structural field override: " + ", ".join(overrides))
    return data


def _bindings(family: str, *, plan_id: str, task_id: str | None = None) -> dict[str, str]:
    result = {"plan": plan_id}
    if family == "accepted-task-result" or (family == "implementation-review" and task_id):
        if not task_id:
            raise_safe_exit(f"{family} requires task binding", "review.missing-binding")
        result["task"] = task_id
    return result


def _active_or_none(
    args: argparse.Namespace, family: str, bindings: Mapping[str, str],
    *, anchors: Mapping[str, Path] | None = None,
) -> dict[str, Any] | None:
    anchors = _anchors(args) if anchors is None else anchors
    policy = _policy(family)
    active = canonical_artifact_path(
        policy, anchors, identity=str(args.id), state="active", bindings=bindings
    )
    if active.is_file():
        # Only recover immutable metadata. Replacement content is independently
        # validated and the store rejects recoverable target identity conflicts.
        try:
            data = read_yaml_mapping(active)
        except ArtifactError:
            data = {}
        return {"data": data}
    return None


def _write(
    args: argparse.Namespace, family: str, data: Mapping[str, Any], bindings: Mapping[str, str],
    *, anchors: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    from artifact_store import write_artifact

    anchors = _anchors(args) if anchors is None else anchors
    existing = _active_or_none(args, family, bindings, anchors=anchors)
    if family == "implementation-review" and existing is not None:
        existing_data = existing["data"]
        if (
            existing_data.get("scope") in ("task", "integrated")
            and existing_data["scope"] != data.get("scope")
        ):
            raise SystemExit(
                "Implementation review update cannot change scope or task binding"
            )
    document = _document(args, family, data, existing=existing)
    return write_artifact(CURRENT_CATALOG, family, anchors, document, state="active", bindings=bindings)


def _document(args: argparse.Namespace, family: str, data: Mapping[str, Any], *, existing: Mapping[str, Any] | None) -> dict[str, Any]:
    today = now_date()
    schema_id = str(_policy(family)["schema"]["id"])
    try:
        schema_version = int(schema_id.rsplit("-v", 1)[1])
    except (IndexError, ValueError) as error:
        raise SystemExit(f"Current {family} schema has no numeric version: {schema_id}") from error
    document = {
        **dict(data), "artifact_type": family, "schema_version": schema_version,
        "id": str(args.id), "plan_id": str(args.plan_id),
        "task_id": getattr(args, "task_id", None),
        "date_created": _creation_date(existing["data"] if existing else {}, today),
        "last_updated": today,
    }
    if family == "final-workflow-review":
        document.pop("task_id", None)
    if family == "accepted-task-result":
        previous = existing["data"] if existing else {}
        if existing is not None and previous.get("product_identity") == data.get("product_identity"):
            # Bookkeeping does not invent or advance an acceptance observation.
            document["started_at"] = previous.get("started_at")
            document["accepted_at"] = previous.get("accepted_at")
        else:
            from execution_context import task_binding_started_at
            document["started_at"] = task_binding_started_at(
                _workspace(args), str(args.plan_id), str(args.task_id)
            )
            document["accepted_at"] = _utc_now()
    return document


def _validate_plan_authority(
    args: argparse.Namespace, data: Mapping[str, Any], *, finalization: bool = False,
    anchors: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    anchors = _anchors(args) if anchors is None else anchors
    root = anchors["workspace_root"]
    plan_id = str(args.plan_id)
    tree = load_canonical_plan_tree(root, plan_id, finalization=finalization)
    supplied = data.get("plan_identity")
    if (
        not isinstance(supplied, dict)
        or data.get("specification_id") != tree["root"].get("source_spec_id")
        or not plan_tree_identity_is_current(
            root, plan_id, supplied, finalization=finalization, plan_tree=tree,
        )
    ):
        raise_safe_exit("plan/specification identity is stale", "review.stale-identity")
    return tree


def _validate_review_authority(
    args: argparse.Namespace, data: Mapping[str, Any]
) -> dict[str, Any]:
    root = _workspace(args)
    plan_id = str(args.plan_id)
    task_id = getattr(args, "task_id", None)
    scope = data.get("scope")
    if scope == "task":
        if not task_id:
            raise_safe_exit("Task implementation review requires task binding", "review.missing-binding")
        current = canonical_task_authority_identity(root, plan_id, str(task_id))
    elif scope == "integrated":
        if task_id:
            raise_safe_exit("Integrated implementation review cannot use task binding", "review.missing-binding")
        current = canonical_plan_tree_identity(root, plan_id)
    else:
        raise SystemExit("Implementation review scope is invalid")
    supplied = data.get("authority_identity")
    tree = require_qualified_plan_and_spec(
        root, plan_id, tree=load_canonical_plan_tree(root, plan_id)
    )
    if (
        not isinstance(supplied, dict)
        or supplied != current
        or data.get("specification_id") != tree["root"].get("source_spec_id")
    ):
        raise_safe_exit("review authority/specification identity is stale", "review.stale-identity")
    return tree


def _rows(args: argparse.Namespace, family: str) -> list[dict[str, Any]]:
    try:
        result = rebuild_index(CURRENT_CATALOG, family, _anchors(args))
    except ArtifactError as error:
        print(json.dumps({"family": family, "index_effect": "stale",
                          "index_diagnostics": error.diagnostics,
                          "index_diagnostic_count": error.diagnostic_count}, sort_keys=True), file=sys.stderr)
        policy = _policy(family)
        observations = _scan_candidates(CURRENT_CATALOG, policy, _anchors(args), policy["index"]["source_states"])
        rows = [{key: extract_index_field(item["data"], key) for key in policy["index"]["projection"]}
                for item in observations if "diagnostic" not in item]
        rows.sort(key=lambda row: str(row[policy["identity"]["field"]]))
    else:
        rows = [json.loads(line) for line in Path(str(result["path"])).read_text(encoding="utf-8").splitlines() if line]
    plan_id, task_id = getattr(args, "plan_id", None), getattr(args, "task_id", None)
    return [row for row in rows if (not plan_id or row.get("plan_id") == plan_id) and (not task_id or row.get("task_id") == task_id)]


def _reference(
    args: argparse.Namespace, family: str, identity: str, bindings: Mapping[str, str],
    *, anchors: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    from planning import located
    anchors = _anchors(args) if anchors is None else anchors
    record = located(Path(anchors["workspace_root"]), family, identity, catalog=CURRENT_CATALOG, bindings=bindings)
    if record is None:
        raise_safe_exit(f"Current {family} reference is not canonical: {identity}", "review.missing-binding")
    return record


def _candidate_validator():
    """Load the current validator for the unchanged persisted v2/v3 target contract."""
    path = Path(__file__).resolve().parents[1] / "work-bundle/reviewer_workspace.py"
    spec = importlib.util.spec_from_file_location("_wb_current_candidate", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load exact-candidate validator")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_implementation_review(args: argparse.Namespace) -> dict[str, Any]:
    data = _semantic_input(args, "implementation-review")
    _validate_review_authority(args, data)
    reviewer = data.get("reviewer")
    if not isinstance(reviewer, dict) or set(reviewer) != {"agent_id"}:
        raise SystemExit("Implementation review requires one concrete reviewer identity")
    implementor = str(data.get("implementor_agent_id") or "")
    source_root = Path(str(getattr(args, "source_root", "") or ""))
    if not implementor or not str(reviewer.get("agent_id") or "") or not source_root:
        raise SystemExit("Implementation review requires concrete source, implementor, and reviewer identities")
    try:
        checked = _candidate_validator().validate_current_candidate_and_independence(
            source_root, data.get("target"),
            reviewer_agent_id=str(reviewer["agent_id"]), implementor_agent_id=implementor,
        )
    except ValueError as error:
        raise SystemExit(str(error)) from error
    data["target"] = checked["target"]
    return _write(args, "implementation-review", data, _bindings("implementation-review", plan_id=str(args.plan_id), task_id=getattr(args, "task_id", None)))


def list_implementation_reviews(args: argparse.Namespace) -> list[dict[str, Any]]:
    return _rows(args, "implementation-review")


def write_accepted_task_result(args: argparse.Namespace) -> dict[str, Any]:
    data = _semantic_input(args, "accepted-task-result")
    product, executor, review, knowledge = (data.get(key) for key in ("product_identity", "executor_result", "implementation_review", "knowledge_disposition"))
    if not all(isinstance(value, dict) for value in (product, executor, knowledge)):
        raise SystemExit("Accepted task result requires canonical product, executor, and knowledge facts")
    root = _workspace(args)
    plan_id = str(args.plan_id)
    task_id = str(args.task_id)
    tree = require_qualified_plan_and_spec(root, plan_id)
    task = canonical_task_data(root, plan_id, task_id)
    acceptance_review = task.get("acceptance_review")
    required = acceptance_review.get("required") if isinstance(acceptance_review, dict) else None
    if type(required) is not bool:
        raise SystemExit("Canonical task acceptance_review.required must be boolean")
    if required and review is None:
        raise SystemExit("Canonical task requires an implementation review")
    executor_record = _reference(args, "executor-result", str(executor.get("id")), {"plan": plan_id, "task": task_id})
    if executor_record["digest"] != executor.get("sha256"):
        raise SystemExit("Accepted task result executor digest mismatch")
    if executor_record["state"] not in {"active", "reviewed"}:
        raise SystemExit("Accepted task result executor result is not active")
    matched_authority: dict[str, Any] | None = None
    if review is not None:
        if not isinstance(review, dict):
            raise SystemExit("Accepted task result implementation review reference is invalid")
        reviewed = _reference(args, "implementation-review", str(review.get("id")), _bindings("implementation-review", plan_id=plan_id, task_id=task_id))
        if reviewed["digest"] != review.get("sha256"):
            raise SystemExit("Accepted task result requires the exact implementation review advice")
        if reviewed["state"] != "active":
            raise SystemExit("Accepted task result implementation review is not active")
        if _schema_version_at_least(reviewed["data"], 3):
            review_authority = reviewed["data"].get("authority_identity")
            if not isinstance(review_authority, dict) or not task_authority_identity_is_current(
                root, plan_id, task_id, review_authority, plan_tree=tree,
            ):
                raise_safe_exit("Accepted task result implementation review authority is stale", "review.stale-identity")
            matched_authority = dict(review_authority)
        if _review_target_sha256(reviewed["data"]) != product.get("sha256"):
            raise SystemExit("Accepted task result product identity does not match review target")
    data["authority_identity"] = (
        matched_authority
        if matched_authority is not None
        else canonical_task_authority_identity(root, plan_id, task_id)
    )
    written = _write(args, "accepted-task-result", data, _bindings("accepted-task-result", plan_id=plan_id, task_id=task_id))
    from execution_status import best_effort_clear_task_progress
    best_effort_clear_task_progress(root, plan_id=plan_id, task_id=task_id)
    return written


def list_accepted_task_results(args: argparse.Namespace) -> list[dict[str, Any]]:
    return _rows(args, "accepted-task-result")


def validate_final_workflow_chain(
    args: argparse.Namespace, data: Mapping[str, Any], *, finalization: bool = False,
    anchors: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    """Validate current mechanical references before storing or finalizing a decision."""

    anchors = _anchors(args) if anchors is None else anchors
    tree = _validate_plan_authority(args, data, finalization=finalization, anchors=anchors)
    task_ids = set(tree["tasks"])
    accepted_refs = data.get("accepted_results")
    if not isinstance(accepted_refs, list):
        raise SystemExit("Final workflow review requires accepted task results")
    referenced_task_ids = [
        str(reference.get("task_id"))
        for reference in accepted_refs
        if isinstance(reference, dict)
    ]
    coverage = data.get("coverage")
    stopped = data.get("stage_binding") is not None and data.get("stage_outcome") == "stopped"
    missing = coverage.get("missing") if isinstance(coverage, dict) else None
    if (not isinstance(missing, list) or len(missing) != len(set(missing))
            or len(referenced_task_ids) != len(set(referenced_task_ids))
            or set(referenced_task_ids).intersection(missing)
            or set(referenced_task_ids).union(missing) != task_ids
            or (not stopped and missing)):
        raise SystemExit("Final workflow review must reference every planned task exactly once, or explicitly partition stopped coverage")
    expected_coverage = {"planned": len(task_ids), "accepted": len(referenced_task_ids), "missing": missing}
    if coverage != expected_coverage:
        raise SystemExit("Final workflow review coverage does not match canonical tasks")
    if stopped and (data.get("verdict") != "blocked" or not data.get("reasons")):
        raise SystemExit("Stopped stage requires a blocked verdict and explicit reason")

    declared_review_refs = {
        (str(reference.get("id")), str(reference.get("sha256")))
        for reference in data.get("accepted_reviews", [])
        if isinstance(reference, dict)
    }
    if len(declared_review_refs) != len(data.get("accepted_reviews", [])):
        raise SystemExit("Final workflow review contains invalid or duplicate review references")

    accepted_records: list[tuple[dict[str, Any], dict[str, str]]] = []
    executor_records: list[tuple[dict[str, Any], dict[str, str], str]] = []
    expected_review_refs: set[tuple[str, str]] = set()
    stale_authority_error: str | None = None
    for reference in accepted_refs:
        if not isinstance(reference, dict):
            raise SystemExit("Final workflow review contains an invalid accepted-result reference")
        task_id = str(reference["task_id"])
        bindings = {"plan": str(args.plan_id), "task": task_id}
        accepted = _reference(
            args, "accepted-task-result", str(reference.get("id")), bindings, anchors=anchors
        )
        if accepted["digest"] != reference.get("sha256"):
            raise SystemExit("Final workflow review accepted-result digest mismatch")
        if accepted["state"] == "superseded" or (not finalization and accepted["state"] != "active"):
            raise SystemExit("Final workflow review accepted result is not current")
        accepted_data = accepted["data"]
        recorded_authority = None
        if _schema_version_at_least(accepted_data, 2):
            recorded_authority = accepted_data.get("authority_identity")
            if not isinstance(recorded_authority, dict) or recorded_authority.get("id") != task_id:
                raise_safe_exit("Accepted task result authority binding mismatch", "review.missing-binding")
            if not task_authority_identity_is_current(
                anchors["workspace_root"], str(args.plan_id), task_id, recorded_authority, finalization=finalization,
                accepted_results=accepted_refs if finalization else None,
            ):
                stale_authority_error = "Accepted task result authority is stale"

        executor_ref = accepted_data.get("executor_result")
        if not isinstance(executor_ref, dict):
            raise SystemExit("Accepted task result executor reference is invalid")
        executor = _reference(args, "executor-result", str(executor_ref.get("id")), bindings, anchors=anchors)
        if executor["digest"] != executor_ref.get("sha256"):
            raise_safe_exit("Accepted task result executor reference is stale", "review.stale-identity")
        if executor["state"] == "superseded" or (not finalization and executor["state"] not in {"active", "reviewed"}):
            raise SystemExit("Accepted task result executor reference is not current")
        executor_records.append((executor, bindings, str(executor["state"])))

        task = tree["tasks"][task_id]
        acceptance_review = task.get("acceptance_review")
        required = acceptance_review.get("required") if isinstance(acceptance_review, dict) else None
        if type(required) is not bool:
            raise SystemExit(f"Canonical task acceptance_review.required is invalid: {task_id}")
        review_ref = accepted_data.get("implementation_review")
        if review_ref is None:
            if required:
                raise SystemExit("Final workflow review omits a required implementation review")
        elif isinstance(review_ref, dict):
            review_identity = (str(review_ref.get("id")), str(review_ref.get("sha256")))
            reviewed = _reference(
                args, "implementation-review", review_identity[0], {"plan": str(args.plan_id)}, anchors=anchors
            )
            if reviewed["digest"] != review_identity[1]:
                raise_safe_exit("Accepted task result implementation review is stale", "review.stale-identity")
            if reviewed["state"] == "superseded" or (not finalization and reviewed["state"] != "active"):
                raise SystemExit("Accepted task result implementation review is not current")
            if _schema_version_at_least(reviewed["data"], 3):
                review_authority = reviewed["data"].get("authority_identity")
                if recorded_authority is not None and (
                    review_authority != recorded_authority
                    or reviewed["data"].get("scope") != "task"
                    or reviewed["data"].get("task_id") != task_id
                ):
                    raise_safe_exit("Accepted task result and implementation review authority binding mismatch", "review.missing-binding")
                if not task_authority_identity_is_current(
                    anchors["workspace_root"], str(args.plan_id), task_id, review_authority, finalization=finalization,
                    accepted_results=accepted_refs if finalization else None,
                ):
                    if recorded_authority is None:
                        raise_safe_exit("Accepted task result implementation review authority is stale", "review.stale-identity")
                    stale_authority_error = stale_authority_error or "Accepted task result implementation review authority is stale"
            product = accepted_data.get("product_identity")
            if not isinstance(product, dict) or _review_target_sha256(reviewed["data"]) != _accepted_product_sha256(accepted_data):
                raise SystemExit("Accepted task result product identity does not match review target")
            expected_review_refs.add(review_identity)
        else:
            raise SystemExit("Accepted task result implementation review reference is invalid")
        accepted_records.append((accepted, bindings))

    if not expected_review_refs.issubset(declared_review_refs):
        raise SystemExit("Final workflow review task implementation-review coverage is not exact")
    integrated_refs = declared_review_refs - expected_review_refs
    for identity, digest in sorted(integrated_refs):
        reviewed = _reference(
            args, "implementation-review", identity, {"plan": str(args.plan_id)}, anchors=anchors
        )
        if reviewed["digest"] != digest or reviewed["state"] == "superseded" or (not finalization and reviewed["state"] != "active"):
            raise SystemExit("Final workflow review integrated review reference is not current")
        integrated = reviewed["data"]
        if integrated.get("scope") != "integrated" or integrated.get("task_id") is not None:
            raise SystemExit("Final workflow review integrated review scope is invalid")
        integrated_authority = integrated.get("authority_identity")
        if (
            not isinstance(integrated_authority, dict)
            or integrated.get("specification_id") != tree["root"].get("source_spec_id")
            or not plan_tree_identity_is_current(
                anchors["workspace_root"],
                str(args.plan_id),
                integrated_authority,
                finalization=finalization,
                plan_tree=tree,
            )
        ):
            raise_safe_exit("Final workflow review integrated review authority is stale", "review.stale-identity")
        candidate = data.get("candidate_identity")
        if not isinstance(candidate, dict) or _review_target_sha256(integrated) != candidate.get("sha256"):
            raise_safe_exit("Final workflow review integrated review candidate is stale", "review.stale-identity")
    if stale_authority_error and not integrated_refs:
        raise_safe_exit(stale_authority_error, "review.stale-identity")
    review_records = [
        _reference(args, "implementation-review", identity, {"plan": str(args.plan_id)}, anchors=anchors)
        for identity, _digest in sorted(declared_review_refs)
    ]
    return {
        "tree": tree,
        "accepted_records": accepted_records,
        "executor_records": executor_records,
        "review_records": review_records,
    }


def _current_plan_integrated_review_refs(
    args: argparse.Namespace, data: Mapping[str, Any],
    *, anchors: Mapping[str, Path] | None = None,
) -> list[dict[str, str]]:
    """Find current plan-wide advice as canonical candidates, not verdicts."""

    policy = _policy("implementation-review")
    anchors = _anchors(args) if anchors is None else anchors
    root = anchors["workspace_root"]
    plan_id = str(args.plan_id)
    bindings = {"plan": plan_id}
    directory = canonical_artifact_path(
        policy, anchors, identity="review-probe", state="active",
        bindings=bindings,
    ).parent
    if not directory.is_dir():
        return []
    candidate = data.get("candidate_identity")
    if not isinstance(candidate, dict):
        return []
    plan_tree: dict[str, Any] | None = None
    refs: list[dict[str, str]] = []
    for path in sorted(directory.glob("*.implementation-review.yaml")):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            identity = str(read_yaml_mapping(path).get("id") or "")
            expected = canonical_artifact_path(
                policy, anchors, identity=identity, state="active",
                bindings=bindings,
            )
            if path.resolve() != expected.resolve():
                continue
            reviewed = read_artifact(
                CURRENT_CATALOG, "implementation-review", anchors,
                identity=identity, state="active", bindings=bindings,
            )
        except (OSError, SystemExit, ValueError):
            continue
        content = reviewed["data"]
        authority_identity = content.get("authority_identity")
        if (
            content.get("scope") == "integrated"
            and content.get("task_id") is None
            and isinstance(authority_identity, dict)
            and content.get("specification_id") == data.get("specification_id")
            and _review_target_sha256(content) == candidate.get("sha256")
        ):
            try:
                if plan_tree is None:
                    plan_tree = load_canonical_plan_tree(root, plan_id)
                is_current = (
                    content.get("specification_id") == plan_tree["root"].get("source_spec_id")
                    and plan_tree_identity_is_current(
                        root, plan_id, authority_identity, plan_tree=plan_tree,
                    )
                )
            except (OSError, SystemExit, ValueError):
                return []
            if is_current:
                refs.append({"id": identity, "sha256": reviewed["digest"]})
    return refs


def write_final_workflow_review(args: argparse.Namespace) -> dict[str, Any]:
    data = _semantic_input(args, "final-workflow-review")
    # Reuse admission context only; canonical records below are still freshly read.
    anchors = _anchors(args)
    from outlines import specification_association, refresh_stage_reference, preflight_stage_reference, execution_path
    association = specification_association(anchors["workspace_root"], str(data.get("specification_id") or ""))
    if association is not None:
        if execution_path(association["outline"], association["stage"]) != "full":
            raise SystemExit("Final workflow review requires a full stage path")
        if association["state"] != "active" or association["outline"]["completion"]["state"] != "open":
            raise SystemExit("Stage final review requires an active open outline")
        data["stage_binding"] = {"outline_id": association["outline"]["id"], "stage_id": association["stage"]["id"]}
    else:
        data["stage_binding"] = None
        data.setdefault("stage_outcome", None)
        data.setdefault("delivery", None)
    candidate = data.get("candidate_identity")
    if not isinstance(candidate, dict) or not isinstance(candidate.get("sha256"), str):
        raise SystemExit("Final workflow review requires exact candidate identity")
    declared_reviews = data.get("accepted_reviews")
    if not isinstance(declared_reviews, list):
        raise SystemExit("Final workflow review requires review references")
    # An exact retained settlement permits closure bookkeeping without renewing
    # current product authority or requiring its former source checkout.
    closure = association["stage"]["closure"] if association else None
    if closure is not None and closure["final_review"]["id"] == args.id:
        old = _reference(args, "final-workflow-review", str(args.id), {"plan": str(args.plan_id)}, anchors=anchors)
        if closure["plan_id"] != args.plan_id:
            raise_safe_exit("Stage settlement reference is stale", "review.stale-identity")
        declared_ids = {
            str(reference.get("id")) for reference in declared_reviews
            if isinstance(reference, dict)
        }
        carried_integrated: list[dict[str, str]] = []
        for old_ref in old["data"].get("accepted_reviews", []):
            if not isinstance(old_ref, dict):
                continue
            ref_id = str(old_ref.get("id") or "")
            if not ref_id or ref_id in declared_ids:
                continue
            try:
                reviewed = _reference(
                    args, "implementation-review", ref_id, {"plan": str(args.plan_id)}, anchors=anchors,
                )
            except SystemExit:
                continue
            if (
                reviewed["digest"] == old_ref.get("sha256")
                and reviewed["data"].get("scope") == "integrated"
                and reviewed["data"].get("task_id") is None
            ):
                carried_integrated.append({"id": ref_id, "sha256": reviewed["digest"]})
        if carried_integrated:
            data["accepted_reviews"] = [*declared_reviews, *carried_integrated]
        document = _document(args, "final-workflow-review", data, existing=old)
        validate_artifact(_policy("final-workflow-review"), document, catalog_path=CURRENT_CATALOG, bindings={"plan": str(args.plan_id)})
        if closure["final_review"]["sha256"] != old["digest"]:
            # A prior final write may have succeeded before its parent refresh.
            # Only the exact already-stored decision is eligible for this retry.
            retry_ignored = {"date_created", "last_updated", "schema_version", "target_sha256"}
            if ({key: value for key, value in document.items() if key not in retry_ignored}
                    != {key: value for key, value in old["data"].items() if key not in retry_ignored}):
                raise_safe_exit("Stage settlement reference is stale", "review.stale-identity")
            return refresh_stage_reference(anchors["workspace_root"], association, old)
        closure_fields = {"knowledge_return", "knowledge_disposition", "semantic_model_disposition", "archive_ready", "reasons", "delivery", "repository_finalization"}
        product_fields = set(old["data"]) - CURRENT_STRUCTURAL_FIELDS - closure_fields
        if any(data.get(field) != old["data"].get(field) for field in product_fields):
            raise SystemExit("Product amendment requires reopening the affected stage with closure null")
        import hashlib
        predicted = {"data": document, "digest": hashlib.sha256(serialize_artifact(_policy("final-workflow-review"), document)).hexdigest()}
        preflight_stage_reference(anchors["workspace_root"], association, predicted)
        result = _write(args, "final-workflow-review", data, {"plan": str(args.plan_id)}, anchors=anchors)
        try:
            refresh_stage_reference(anchors["workspace_root"], association,
                                    _reference(args, "final-workflow-review", str(args.id), {"plan": str(args.plan_id)}, anchors=anchors))
        except (Exception, SystemExit) as error:
            from plans import _raise_finalization_partial
            _raise_finalization_partial([{"operation": "final-review-write", "identity": str(args.id)}],
                                        {"operation": "outline-settlement", "identity": association["outline"]["id"]}, error)
        return result
    declared_ids = {
        str(reference.get("id")) for reference in declared_reviews
        if isinstance(reference, dict)
    }
    data["accepted_reviews"] = [
        *declared_reviews,
        *(
            reference for reference in _current_plan_integrated_review_refs(args, data, anchors=anchors)
            if reference["id"] not in declared_ids
        ),
    ]
    chain = validate_final_workflow_chain(args, data, anchors=anchors)
    require_qualified_plan_and_spec(
        anchors["workspace_root"], str(args.plan_id), tree=chain["tree"]
    )
    return _write(args, "final-workflow-review", data, _bindings("final-workflow-review", plan_id=str(args.plan_id)), anchors=anchors)


def list_final_workflow_reviews(args: argparse.Namespace) -> list[dict[str, Any]]:
    return _rows(args, "final-workflow-review")


def _transition_review_or_acceptance(
    args: argparse.Namespace, family: str, bindings: Mapping[str, str],
) -> dict[str, Any]:
    target_state = str(args.target_state)
    if target_state == "archived":
        raise SystemExit(
            "Direct archival is not permitted; use finalize-reviewed-plan, set-plan-status, or finalize-outline"
        )
    if target_state != "superseded":
        raise SystemExit(f"Unsupported transition target state for {family}: {target_state}")
    current_state = str(args.current_state)
    if current_state != "active":
        raise SystemExit(
            f"Only active -> superseded transitions are permitted for {family}; got {current_state} -> {target_state}"
        )
    anchors = _anchors(args)
    result = transition_artifact(
        CURRENT_CATALOG,
        family,
        anchors,
        identity=str(args.id),
        current_state=str(args.current_state),
        target_state=target_state,
        bindings=bindings,
    )
    rebuild_index(CURRENT_CATALOG, family, anchors)
    return result


def transition_implementation_review(args: argparse.Namespace) -> dict[str, Any]:
    task_id = getattr(args, "task_id", None)
    if task_id is not None:
        task_id = str(task_id).strip()
        if not task_id:
            raise_safe_exit("--task-id must not be empty", "review.missing-binding")
    if task_id is None and str(args.target_state) == "superseded":
        anchors = _anchors(args)
        policy = family_policy(load_catalog(CURRENT_CATALOG), "implementation-review")
        if str(args.current_state) in [str(item) for item in policy["lifecycle"]["states"]]:
            source = canonical_artifact_path(
                policy,
                anchors,
                identity=str(args.id),
                state=str(args.current_state),
                bindings={"plan": str(args.plan_id)},
            )
            if source.is_file():
                stored = read_yaml_mapping(source)
                if isinstance(stored.get("task_id"), str) and stored["task_id"].strip():
                    task_id = stored["task_id"].strip()
    return _transition_review_or_acceptance(
        args,
        "implementation-review",
        _bindings("implementation-review", plan_id=str(args.plan_id), task_id=task_id),
    )


def transition_accepted_task_result(args: argparse.Namespace) -> dict[str, Any]:
    task_id = str(args.task_id).strip()
    if not task_id:
        raise_safe_exit("--task-id must not be empty", "review.missing-binding")
    return _transition_review_or_acceptance(
        args,
        "accepted-task-result",
        _bindings("accepted-task-result", plan_id=str(args.plan_id), task_id=task_id),
    )


def _print_review_write(writer: Any, args: argparse.Namespace) -> None:
    try:
        print(json.dumps(writer(args), ensure_ascii=False, sort_keys=True))
    except SystemExit as exc:
        if exc.code not in (None, 0):
            attach_safe_diagnostic(exc, "review.invalid")
        raise


def cmd_write_implementation_review(args: argparse.Namespace) -> None:
    _print_review_write(write_implementation_review, args)


def cmd_transition_implementation_review(args: argparse.Namespace) -> None:
    print(json.dumps(transition_implementation_review(args), ensure_ascii=False, sort_keys=True))


def cmd_list_implementation_reviews(args: argparse.Namespace) -> None:
    for row in list_implementation_reviews(args): print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def cmd_write_accepted_task_result(args: argparse.Namespace) -> None:
    _print_review_write(write_accepted_task_result, args)


def cmd_transition_accepted_task_result(args: argparse.Namespace) -> None:
    print(json.dumps(transition_accepted_task_result(args), ensure_ascii=False, sort_keys=True))


def cmd_list_accepted_task_results(args: argparse.Namespace) -> None:
    for row in list_accepted_task_results(args): print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def cmd_write_final_workflow_review(args: argparse.Namespace) -> None:
    _print_review_write(write_final_workflow_review, args)


def cmd_list_final_workflow_reviews(args: argparse.Namespace) -> None:
    for row in list_final_workflow_reviews(args): print(json.dumps(row, ensure_ascii=False, sort_keys=True))
