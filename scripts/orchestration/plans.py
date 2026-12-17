import json
import hashlib
import subprocess
import os
from typing import Any, Mapping, Sequence

from core import *
from execution_context import (
    _assert_static_task_fields,
    _dump_yaml,
    _format_static_admission_error,
    _iter_task_bindings,
    _persist_binding,
    _portable_workspace_members,
    _validate_phase_dependencies,
    _catalog_repository_ids,
    _validate_task_processes,
    compile_task_authority,
    compile_task_candidate,
    static_plan_task_admission,
)
from artifact_store import (
    CURRENT_CATALOG_PATH,
    ArtifactError,
    _check_target_conflicts,
    _load_catalog_readonly,
    _scan_candidates,
    _scope_policy_plan,
    _suppress_scan_cache_writes,
    artifact_locations,
    atomic_write_bytes,
    canonical_artifact_path,
    extract_index_field,
    family_policy,
    load_catalog,
    read_artifact,
    read_yaml_input,
    read_yaml_mapping,
    rebuild_index,
    validate_artifact,
    write_artifact,
)
from completion_provenance import (
    CompletionProvenanceError,
    ManagedProvenanceStore,
    reconcile_released_binding_ownership,
    release_completion_binding,
    validate_execution_binding_ownership,
    validate_ownership_shape,
)
from bounded_closure import require_orchestration_admission, resolve_working_workspace
from review_identity import (
    canonical_plan_tree_identity,
    extract_interface_contract_tokens,
    interface_contract_tokens,
    require_qualified_plan_and_spec,
    source_obligation_records,
)
from task_ownership import (
    OwnershipBlocker,
    TaskCandidate,
    canonical_relative_path,
    ready_wave_observations,
)
from artifact_presentation import retain_fields

CATALOG_PATH = CURRENT_CATALOG_PATH
PLAN_FAMILIES = ("root-plan", "phase", "task")
PLAN_QUALIFICATION_STATUSES = {"draft", "verified", "superseded"}
PLAN_QUALIFICATION_TRANSITIONS = {
    "draft": {"verified", "superseded"},
    "verified": {"draft", "superseded"},
    "superseded": set(),
}
PLANNED_STATUS = "planned"
PLAN_STRUCTURAL_INPUT_FIELDS = {
    "artifact_type", "schema_version", "id", "goal", "purpose", "component",
    "version", "source_spec_id", "status", "date_created", "last_updated",
}
PHASE_STRUCTURAL_INPUT_FIELDS = {
    "artifact_type", "schema_version", "id", "plan_id", "name", "status",
    "date_created", "last_updated",
}
TASK_STRUCTURAL_INPUT_FIELDS = {
    "artifact_type", "schema_version", "id", "plan_id", "phase_id", "name",
    "status", "date_created", "last_updated",
}


def _plan_anchors(args: argparse.Namespace) -> dict[str, Path]:
    return {"workspace_root": resolve_workspace_root(args)}


def _plan_policy(family: str) -> dict[str, object]:
    return family_policy(_load_catalog_readonly(CATALOG_PATH), family)


def _creation_date(data: dict[str, object], today: str) -> str:
    value = data.get("date_created")
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return today


def _semantic_yaml(source: str | Path, forbidden: set[str], label: str) -> dict[str, object]:
    data = read_yaml_input(source)
    overrides = sorted(forbidden.intersection(data))
    if overrides:
        raise SystemExit(
            f"{label} semantic input contains structural field override: "
            + ", ".join(overrides)
        )
    return data


def _family_bindings(family: str, row: dict[str, object]) -> dict[str, str]:
    if family == "root-plan":
        return {"source_spec": str(row["source_spec_id"])}
    if family == "phase":
        return {"plan": str(row["plan_id"])}
    return {"plan": str(row["plan_id"]), "phase": str(row["phase_id"])}


def _canonical_row(
    args: argparse.Namespace, family: str, row: dict[str, object],
    *, anchors: dict[str, Path], policy: dict[str, object],
) -> dict[str, object]:
    identity = str(row["id"])
    bindings = _family_bindings(family, row)
    matches: list[tuple[str, Path]] = []
    for state in ("active", "archived"):
        path = canonical_artifact_path(
            policy, anchors, identity=identity,
            state=state, bindings=bindings,
        )
        if path.is_file():
            matches.append((state, path))
    if len(matches) != 1:
        raise SystemExit(
            f"Planning artifact identity must resolve to one canonical location: {family} {identity}"
        )
    state, path = matches[0]
    stored = read_artifact(
        CATALOG_PATH, family, anchors, identity=identity,
        state=state, bindings=bindings,
    )["data"]
    return _presentation_row(args, family, stored, state, path, anchors=anchors)


def _presentation_row(
    args: argparse.Namespace, family: str, stored: dict[str, object], state: str, path: Path,
    *, anchors: dict[str, Path],
) -> dict[str, object]:
    presentation = dict(stored)
    presentation.update(
        {
            "type": "plan" if family == "root-plan" else family,
            "title": stored.get("goal") or stored.get("name"),
            "path": path.resolve().relative_to(anchors["workspace_root"]).as_posix(),
            "state": state,
            "created_at": stored["date_created"],
            "updated_at": stored["last_updated"],
        }
    )
    return presentation


def _index_rows(
    args: argparse.Namespace, family: str, *, presentation: bool = False,
    anchors: dict[str, Path] | None = None,
) -> list[dict[str, object]]:
    anchors = _plan_anchors(args) if anchors is None else anchors
    policy = _plan_policy(family)
    try:
        with _suppress_scan_cache_writes():
            result = rebuild_index(CATALOG_PATH, family, anchors)
    except ArtifactError as error:
        print(json.dumps({"family": family, "index_effect": "stale",
                          "index_diagnostics": error.diagnostics,
                          "index_diagnostic_count": error.diagnostic_count}, sort_keys=True), file=sys.stderr)
        observations = _scan_candidates(CATALOG_PATH, policy, anchors, policy["index"]["source_states"])
        if presentation:
            return sorted([_presentation_row(args, family, item["data"], item["state"], item["path"], anchors=anchors)
                           for item in observations if "diagnostic" not in item],
                          key=lambda row: str(row["id"]))
        rows = [{key: extract_index_field(item["data"], key) for key in policy["index"]["projection"]}
                for item in observations if "diagnostic" not in item]
        return sorted(rows, key=lambda row: str(row["id"]))
    index_path = Path(str(result["path"]))
    rows = [
        json.loads(line)
        for line in index_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [_canonical_row(args, family, row, anchors=anchors, policy=policy) for row in rows] if presentation else rows


def _identity_collision(
    args: argparse.Namespace,
    family: str,
    identity: str,
    *,
    bindings: dict[str, str] | None = None,
) -> bool:
    policy = _plan_policy(family)
    return any(
        canonical_artifact_path(
            policy,
            _plan_anchors(args),
            identity=identity,
            state=str(state),
            bindings=bindings,
        ).exists()
        for state in policy["lifecycle"]["states"]
    )


def _next_plan_id(args: argparse.Namespace) -> str:
    prefix = f"plan-{now_date().replace('-', '')}-"
    sequence = 1
    while _identity_collision(args, "root-plan", f"{prefix}{sequence:03d}"):
        sequence += 1
    return f"{prefix}{sequence:03d}"


def _validate_candidate(
    family: str, data: dict[str, object], bindings: dict[str, str]
) -> None:
    validate_artifact(
        _plan_policy(family),
        data,
        catalog_path=CATALOG_PATH,
        bindings=bindings,
    )


def _active_root_plan(args: argparse.Namespace, plan_id: str) -> dict[str, object]:
    policy = _plan_policy("root-plan")
    path = canonical_artifact_path(
        policy,
        _plan_anchors(args),
        identity=plan_id,
        state="active",
    )
    if not path.is_file():
        raise SystemExit(f"Root plan is not canonical and active: {plan_id}")
    raw = read_yaml_mapping(path)
    source_spec_id = str(raw.get("source_spec_id") or "")
    if not source_spec_id:
        raise SystemExit(f"Root plan source binding is invalid: {plan_id}")
    return dict(
        read_artifact(
            CATALOG_PATH,
            "root-plan",
            _plan_anchors(args),
            identity=plan_id,
            state="active",
            bindings={"source_spec": source_spec_id},
        )["data"]
    )


def _active_artifact(
    args: argparse.Namespace, family: str, identity: str, bindings: dict[str, str]
) -> dict[str, object]:
    return dict(
        read_artifact(
            CATALOG_PATH, family, _plan_anchors(args), identity=identity,
            state="active", bindings=bindings,
        )["data"]
    )


def _active_artifact_or_none(
    args: argparse.Namespace, family: str, identity: str, bindings: dict[str, str]
) -> dict[str, object] | None:
    policy = _plan_policy(family)
    path = canonical_artifact_path(
        policy, _plan_anchors(args), identity=identity,
        state="active", bindings=bindings,
    )
    _check_target_conflicts(CATALOG_PATH, policy, _plan_anchors(args), path, identity, bindings)
    if not path.is_file():
        return None
    # Recover metadata without admitting malformed target content as authority.
    # The replacement and recoverable identity/bindings are checked by the store.
    try:
        return read_yaml_mapping(path)
    except ArtifactError:
        return {}


def _require_draft_plan(args: argparse.Namespace, plan_id: str) -> dict[str, object]:
    plan = _active_root_plan(args, plan_id)
    if plan.get("status") != "draft":
        raise SystemExit(
            f"Plan content can be created or updated only while the plan is draft: {plan_id}"
        )
    return plan


def _validate_task_dependencies_before_write(
    args: argparse.Namespace, candidate: dict[str, object]
) -> dict[str, dict[str, object]]:
    """Reject invalid task dependency graphs before authoritative mutation."""

    tasks = _current_plan_tasks(args, str(candidate["plan_id"]))
    candidate_id = str(candidate["id"])
    tasks[candidate_id] = candidate
    _task_dependency_ancestors(tasks, candidate_id)
    return tasks


def _task_dependency_ancestors(
    tasks: dict[str, dict[str, object]], task_id: str,
) -> set[str]:
    """Validate one task's ancestor closure and return strict predecessors."""

    visiting: set[str] = set()
    visited: set[str] = set()
    ancestors: set[str] = set()

    def visit(current_id: str) -> None:
        if current_id in visiting:
            raise SystemExit(f"Task dependency cycle includes {current_id}")
        if current_id in visited:
            return
        visiting.add(current_id)
        raw = tasks[current_id].get("depends_on", [])
        if not isinstance(raw, list):
            raise SystemExit(f"Task depends_on is invalid: {current_id}")
        for dependency_id in map(str, raw):
            if dependency_id == current_id or dependency_id not in tasks:
                raise SystemExit(
                    f"Task dependency is not canonical: {current_id} -> {dependency_id}"
                )
            ancestors.add(dependency_id)
            visit(dependency_id)
        visiting.remove(current_id)
        visited.add(current_id)

    visit(task_id)
    return ancestors


def _task_write_paths(task: dict[str, object]) -> list[str]:
    files = task.get("files")
    raw = files.get("write") if isinstance(files, dict) else None
    if not isinstance(raw, list):
        raw = task.get("target_files")
    return [canonical_relative_path(str(value), allow_tree_pattern=True) for value in (raw or [])]


def _paths_overlap(left: str, right: str) -> bool:
    left = left.removesuffix("/**").rstrip("/")
    right = right.removesuffix("/**").rstrip("/")
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _active_plan_children(
    args: argparse.Namespace, family: str, plan_id: str,
) -> dict[str, dict[str, object]]:
    anchors = _plan_anchors(args)
    scoped = _scope_policy_plan(_plan_policy(family), plan_id)
    records: dict[str, dict[str, object]] = {}
    for item in _scan_candidates(CATALOG_PATH, scoped, anchors, ["active"], readonly=True):
        if "diagnostic" in item:
            continue
        data = item["data"]
        if str(data.get("plan_id") or "") != plan_id:
            continue
        records[str(data["id"])] = dict(data)
    return records


def _current_plan_tasks(
    args: argparse.Namespace, plan_id: str
) -> dict[str, dict[str, object]]:
    return _active_plan_children(args, "task", plan_id)


def _validate_complete_plan_candidate(
    args: argparse.Namespace, plan: dict[str, object],
    tasks: dict[str, dict[str, object]], *, phase_candidate: dict[str, object] | None = None,
) -> None:
    """Check available complete graphs before writes; draft mode assembly stays open."""

    phases = _active_plan_children(args, "phase", str(plan["id"]))
    if phase_candidate is not None:
        phases[str(phase_candidate["id"])] = phase_candidate
    if not phases or not plan.get("phase_index"):
        return
    if set(phases) != {str(row["id"]) for row in plan["phase_index"]}:
        return
    for phase_id, phase in phases.items():
        if not phase.get("task_index"):
            return
        if {str(row["id"]) for row in phase["task_index"]} != {
            task_id for task_id, task in tasks.items() if task["phase_id"] == phase_id
        }:
            return
    for task_id in tasks:
        _task_dependency_ancestors(tasks, task_id)
    _validate_phase_dependencies(phases)


def _extract_existing_index(existing: Mapping[str, object] | None, field: str) -> list[dict[str, object]]:
    if isinstance(existing, Mapping) and isinstance(existing.get(field), list):
        items = existing[field]
        if all(
            isinstance(item, Mapping)
            and isinstance(item.get("id"), str)
            and item["id"].strip()
            and isinstance(item.get("order"), int)
            and not isinstance(item.get("order"), bool)
            and item["order"] >= 1
            for item in items
        ):
            return [dict(item) for item in items]
    return []


def _upsert_child_index(
    existing_index: Sequence[Mapping[str, object]],
    child_id: str,
    order: int,
) -> tuple[list[dict[str, object]], bool]:
    by_id: dict[str, dict[str, object]] = {}
    original: list[dict[str, object]] = []
    for item in existing_index:
        if not isinstance(item, Mapping):
            continue
        copy_item = dict(item)
        original.append(copy_item)
        item_id = str(copy_item.get("id") or "")
        if item_id:
            by_id[item_id] = copy_item
    entry = dict(by_id.get(child_id, {}))
    entry["id"] = child_id
    entry["order"] = int(order)
    by_id[child_id] = entry
    updated = sorted(by_id.values(), key=lambda row: (int(row["order"]), str(row["id"])))
    return updated, updated != original


def _apply_task_ergonomics(
    root: Path,
    source: Mapping[str, Any],
    data: dict[str, object],
    semantic: Mapping[str, object],
    task_id: str,
) -> None:
    """Derive omitted flowchart and mechanical task fields while preserving explicit overrides."""
    from flow_specs import flow_nodes, is_flow_spec, source_records

    # 1. Mechanical evidence_capability fields (only when omitted)
    ev_cap = data.get("evidence_capability")
    if isinstance(ev_cap, Mapping) and isinstance(ev_cap.get("invariants"), list):
        raw_validation = data.get("validation")
        validation_ids: list[str] = []
        val_by_inv: dict[str, list[str]] = {}
        if isinstance(raw_validation, list):
            for val in raw_validation:
                if not isinstance(val, Mapping):
                    continue
                vid = val.get("id")
                if not isinstance(vid, str) or not vid.strip():
                    continue
                vid = vid.strip()
                if vid not in validation_ids:
                    validation_ids.append(vid)
                raw_inv_ids = val.get("invariant_ids")
                if isinstance(raw_inv_ids, list):
                    for inv_id in raw_inv_ids:
                        if isinstance(inv_id, str) and inv_id.strip():
                            bucket = val_by_inv.setdefault(inv_id.strip(), [])
                            if vid not in bucket:
                                bucket.append(vid)
        updated_invariants: list[object] = []
        for item in ev_cap["invariants"]:
            if not isinstance(item, Mapping):
                updated_invariants.append(item)
                continue
            inv = dict(item)
            if "task_id" not in inv:
                inv["task_id"] = task_id
            if "closure_result" not in inv:
                inv["closure_result"] = "pending"
            if "evidence_ids" not in inv:
                inv_id = inv.get("id")
                linked = list(val_by_inv.get(inv_id.strip(), ())) if isinstance(inv_id, str) and inv_id.strip() else []
                oracle = inv.get("oracle")
                if not linked and isinstance(oracle, str) and oracle.strip() in validation_ids:
                    linked = [oracle.strip()]
                if linked:
                    inv["evidence_ids"] = linked
            updated_invariants.append(inv)
        data["evidence_capability"] = {**ev_cap, "invariants": updated_invariants}

    # 2. Flowchart-driven specification-v3+ derivation (only when omitted)
    spec_data = source["data"]
    if not is_flow_spec(spec_data):
        return
    raw_node_ids = data.get("source_node_ids")
    if not isinstance(raw_node_ids, list) or not raw_node_ids:
        return
    node_ids = [str(nid) for nid in raw_node_ids if isinstance(nid, str) and nid]
    if not node_ids:
        return
    records = source_records(spec_data, str(source.get("body") or ""))
    all_nodes_by_id = {
        str(node["id"]): node
        for node in flow_nodes(spec_data)
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    impl_nodes_by_id = {
        str(node["id"]): node
        for node in spec_data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }

    if "source_ids" not in semantic:
        derived_candidates: list[str] = []
        for nid in node_ids:
            node = all_nodes_by_id.get(nid)
            if node is None:
                continue
            derived_candidates.extend(
                str(oid) for oid in node.get("obligation_ids", []) if isinstance(oid, str) and oid
            )
            derived_candidates.extend(
                str(item["id"])
                for item in node.get("obligations", [])
                if isinstance(item, Mapping) and isinstance(item.get("id"), str) and item["id"]
            )
        derived_source_ids = [oid for oid in dict.fromkeys(derived_candidates) if oid in records]
        if derived_source_ids:
            data["source_ids"] = derived_source_ids

    if "source_obligations" not in semantic and isinstance(data.get("source_ids"), list):
        data["source_obligations"] = [
            {"source_id": str(sid), "semantic": records[str(sid)]}
            for sid in data["source_ids"]
            if str(sid) in records
        ]

    selected_set = set(node_ids)
    selected_impl_nodes = [impl_nodes_by_id[nid] for nid in node_ids if nid in impl_nodes_by_id]
    if "interfaces" not in semantic or (
        isinstance(semantic.get("interfaces"), Mapping)
        and any(key not in semantic["interfaces"] for key in ("consumes", "produces", "external_targets"))
    ):
        derived_consumes: list[str] = []
        derived_produces: list[str] = []
        for node in selected_impl_nodes:
            for inp in node.get("inputs", []):
                if not isinstance(inp, Mapping):
                    continue
                src = inp.get("from")
                if not isinstance(src, Mapping):
                    continue
                prod_id = src.get("node_id")
                out_id = src.get("output_id")
                if (
                    isinstance(prod_id, str)
                    and isinstance(out_id, str)
                    and prod_id in impl_nodes_by_id
                    and prod_id not in selected_set
                ):
                    derived_consumes.append(f"{prod_id}:{out_id}")
            for out in node.get("outputs", []):
                if isinstance(out, Mapping) and isinstance(out.get("id"), str) and out["id"]:
                    derived_produces.append(f"{node['id']}:{out['id']}")
        if "interfaces" not in semantic:
            data["interfaces"] = {
                "consumes": list(dict.fromkeys(derived_consumes)),
                "produces": list(dict.fromkeys(derived_produces)),
                "external_targets": [],
            }
        elif isinstance(semantic.get("interfaces"), Mapping):
            iface = dict(semantic["interfaces"])
            if "consumes" not in iface:
                iface["consumes"] = list(dict.fromkeys(derived_consumes))
            if "produces" not in iface:
                iface["produces"] = list(dict.fromkeys(derived_produces))
            if "external_targets" not in iface:
                iface["external_targets"] = []
            data["interfaces"] = iface

    if "repository_ids" not in semantic and "repository_ids" not in data:
        derived_repos: list[str] = []
        for nid in node_ids:
            node = all_nodes_by_id.get(nid)
            if node is None:
                continue
            for repo_id in node.get("repository_ids", []):
                if isinstance(repo_id, str) and repo_id:
                    derived_repos.append(repo_id)
        catalog_repos = _catalog_repository_ids(root)
        if catalog_repos is not None:
            dedup_repos = [rid for rid in dict.fromkeys(derived_repos) if rid in catalog_repos]
            if dedup_repos:
                data["repository_ids"] = dedup_repos


def _validate_task_shared_authority_before_write(
    candidate: dict[str, object],
    plan: dict[str, object],
    tasks: dict[str, dict[str, object]],
) -> None:
    """Check deterministic allocation and ownership invariants for one task amendment."""

    candidate_id = str(candidate["id"])
    candidate_sources = set(map(str, candidate.get("source_ids", [])))
    for coverage in plan.get("source_coverage", []):
        if not isinstance(coverage, dict):
            continue
        if candidate_id in set(map(str, coverage.get("task_ids", []))):
            source_id = str(coverage.get("source_id") or "")
            if source_id not in candidate_sources:
                raise SystemExit(
                    f"Task amendment drops allocated source obligation: {candidate_id} -> {source_id}"
                )

    candidate_paths = _task_write_paths(candidate)
    candidate_ancestors = _task_dependency_ancestors(tasks, candidate_id)
    for peer_id, peer in tasks.items():
        if peer_id == candidate_id:
            continue
        collisions = sorted(
            {left for left in candidate_paths for right in _task_write_paths(peer) if _paths_overlap(left, right)}
        )
        if (
            collisions
            and peer_id not in candidate_ancestors
            and candidate_id not in _task_dependency_ancestors(tasks, peer_id)
        ):
            raise SystemExit(
                f"Task amendment write ownership collides with {peer_id}: {', '.join(collisions)}"
            )


def index_plans(args: argparse.Namespace) -> list[dict[str, object]]:
    anchors = _plan_anchors(args)
    rows = [
        row
        for family in PLAN_FAMILIES
        for row in _index_rows(args, family, presentation=True, anchors=anchors)
    ]
    return sorted(rows, key=lambda row: (str(row["artifact_type"]), str(row["id"])))


def cmd_index_plans(args: argparse.Namespace) -> None:
    results, errors = [], []
    for family in PLAN_FAMILIES:
        try:
            results.append(rebuild_index(CATALOG_PATH, family, _plan_anchors(args)))
        except ArtifactError as error:
            errors.append(error)
    if errors:
        raise ArtifactError(
            "Planning projection rebuild failed: " + "; ".join(map(str, errors)),
            [item for error in errors for item in error.diagnostics],
            total=sum(error.diagnostic_count for error in errors), index_effect="stale",
        )
    print(f"indexed {sum(result['count'] for result in results)} plan artifacts")


def _require_plan_admission(args: argparse.Namespace, flow_id: str) -> None:
    authority = resolve_working_workspace(resolve_workspace_root(args))
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=flow_id)


def cmd_write_plan(args: argparse.Namespace) -> None:
    if getattr(args, "filename", None):
        raise SystemExit("Plan filename override is not supported by the canonical family")
    if args.status not in PLAN_QUALIFICATION_STATUSES:
        raise SystemExit(f"Invalid plan qualification status: {args.status}")
    if args.status == "verified":
        raise SystemExit("Create the root plan as draft, then qualify its complete canonical tree with set-plan-status")
    pid = args.id or _next_plan_id(args)
    _require_plan_admission(args, pid)
    semantic = _semantic_yaml(
        args.content_file, PLAN_STRUCTURAL_INPUT_FIELDS, "Root plan"
    )
    source_spec_id = str(getattr(args, "source_spec_id", "") or "")
    if not source_spec_id:
        raise SystemExit("Root plan requires --source-spec-id")
    if source_spec_id.startswith("outline-"):
        raise SystemExit("An outline cannot be a plan source; use its concrete ordinary specification")
    bindings = {"source_spec": source_spec_id}
    existing = _active_artifact_or_none(args, "root-plan", pid, bindings)
    if existing is not None:
        if existing.get("status") == "superseded":
            raise SystemExit("Superseded root plan content cannot be changed")
        if args.status != "draft":
            raise SystemExit("Root plan content updates must return the plan to draft")
        created = _creation_date(existing, now_date())
    else:
        created = now_date()
    today = now_date()
    data = {
        **retain_fields(existing, semantic),
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": pid,
        "goal": args.title,
        "purpose": args.purpose,
        "component": args.component,
        "version": args.version,
        "source_spec_id": source_spec_id,
        "status": args.status,
        "date_created": created,
        "last_updated": today,
    }
    if "phase_index" not in semantic:
        data["phase_index"] = _extract_existing_index(existing, "phase_index")
    _validate_candidate("root-plan", data, bindings)
    source = read_artifact(
        CATALOG_PATH, "specification", _plan_anchors(args),
        identity=source_spec_id, state="active",
    )
    if source["data"].get("status") != "verified":
        raise SystemExit("Root plan source specification must be active and verified")
    from outlines import execution_path, specification_association
    association = specification_association(resolve_workspace_root(args), source_spec_id)
    if association is not None and (
        association["state"] != "active"
        or association["outline"]["status"] != "verified"
        or association["outline"]["completion"]["state"] != "open"
        or association["stage"]["disposition"] != "selected"
        or association["stage"]["closure"] is not None
        or execution_path(association["outline"], association["stage"]) != "full"
    ):
        raise SystemExit("Grouped planning requires a selected full stage with closure null in a verified active open outline")
    result = write_artifact(
        CATALOG_PATH, "root-plan", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    if result["index_effect"] == "stale":
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(rel(Path(str(result["path"])), args))


def cmd_list_plans(args: argparse.Namespace) -> None:
    rows = index_plans(args)
    for row in rows:
        if args.status and row.get("status") != args.status:
            continue
        if args.kind and row.get("type") != args.kind:
            continue
        print(json.dumps(row, ensure_ascii=False))


def cmd_set_plan_status(args: argparse.Namespace) -> None:
    kind = getattr(args, "kind", None)
    if kind in {"phase", "task"}:
        raise SystemExit("stage5-required: phase/task execution-state mutation is not owned by Stage 4")
    if args.status not in PLAN_QUALIFICATION_STATUSES | {"archived"}:
        raise SystemExit(f"Invalid plan qualification status: {args.status}")
    anchors = _plan_anchors(args)
    try:
        locations = artifact_locations(_plan_policy("root-plan"), anchors, identity=str(args.id))
        occupied = [item for item in locations if item["path"].is_file()]
        if len(occupied) != 1:
            raise SystemExit(f"Root plan not found at canonical location: {args.id}")
        raw = read_yaml_mapping(occupied[0]["path"])
    except ArtifactError:
        raise SystemExit(f"Root plan not found at canonical location: {args.id}")
    source_spec_id = raw.get("source_spec_id")
    if not isinstance(source_spec_id, str) or not source_spec_id:
        raise SystemExit(f"Root plan not found at canonical location: {args.id}")
    bindings = {"source_spec": source_spec_id}
    if args.status == "archived":
        from review_runtime import _reference
        record = _reference(args, "root-plan", str(args.id), bindings)
        if record["data"]["status"] != "superseded":
            raise SystemExit("Only superseded plans use direct archive; accepted plans use finalize-reviewed-plan")
        print(json.dumps(_archive_plan_bundle(args, record, archive_specification=False), sort_keys=True))
        return
    data = _active_artifact(args, "root-plan", args.id, bindings)
    if data["status"] == args.status:
        print(args.id)
        return
    if args.status not in PLAN_QUALIFICATION_TRANSITIONS[str(data["status"])]:
        raise SystemExit(
            f"Invalid plan qualification transition: {data['status']} -> {args.status}"
        )
    if args.status == "verified":
        root = resolve_workspace_root(args)
        report = validate_plan(root, str(args.id))
        if not report["valid"]:
            raise SystemExit(
                "plan review static-admission-blocked: "
                + "; ".join(_format_static_admission_error(item) for item in report["errors"])
            )
    data["status"] = args.status
    data["last_updated"] = now_date()
    write_artifact(
        CATALOG_PATH, "root-plan", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    print(args.id)


def cmd_write_phase(args: argparse.Namespace) -> None:
    if args.status != PLANNED_STATUS:
        raise SystemExit("Phase status must be planned; execution states require Stage 5")
    _require_plan_admission(args, str(args.plan_id))
    semantic = _semantic_yaml(
        args.content_file, PHASE_STRUCTURAL_INPUT_FIELDS, "Phase"
    )
    plan = _require_draft_plan(args, str(args.plan_id))
    bindings = {"plan": args.plan_id}
    existing = _active_artifact_or_none(args, "phase", args.phase_id, bindings)
    today = now_date()
    data = {
        **retain_fields(existing, semantic),
        "artifact_type": "phase", "schema_version": 3,
        "id": args.phase_id, "plan_id": args.plan_id, "name": args.title,
        "status": PLANNED_STATUS,
        "date_created": _creation_date(existing or {}, today),
        "last_updated": today,
    }
    if "task_index" not in semantic:
        data["task_index"] = _extract_existing_index(existing, "task_index")
    _validate_candidate("phase", data, bindings)
    updated_phase_index, parent_changed = _upsert_child_index(
        plan.get("phase_index", []), str(args.phase_id), int(data["order"])
    )
    plan_candidate = plan
    plan_bindings = _family_bindings("root-plan", plan)
    if parent_changed:
        plan_candidate = {
            **plan,
            "phase_index": updated_phase_index,
            "last_updated": today,
        }
        _validate_candidate("root-plan", plan_candidate, plan_bindings)
    tasks = _current_plan_tasks(args, str(args.plan_id))
    _validate_complete_plan_candidate(args, plan_candidate, tasks, phase_candidate=data)
    result = write_artifact(
        CATALOG_PATH, "phase", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    if parent_changed:
        parent_result = write_artifact(
            CATALOG_PATH, "root-plan", _plan_anchors(args), plan_candidate, state="active",
            bindings=plan_bindings,
        )
        if parent_result["index_effect"] == "stale":
            print(json.dumps(parent_result, sort_keys=True), file=sys.stderr)
    if result["index_effect"] == "stale":
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(rel(Path(str(result["path"])), args))


def _prepare_task_write(
    args: argparse.Namespace, *, require_existing: bool = False
) -> tuple[dict[str, object], dict[str, str], dict[str, object] | None, dict[str, object] | None]:
    if args.status != PLANNED_STATUS:
        raise SystemExit("Task status must be planned; execution states require Stage 5")
    _require_plan_admission(args, str(args.plan_id))
    semantic = _semantic_yaml(
        args.content_file, TASK_STRUCTURAL_INPUT_FIELDS, "Task"
    )
    plan = _require_draft_plan(args, str(args.plan_id))
    bindings = {"plan": args.plan_id, "phase": args.phase_id}
    existing = _active_artifact_or_none(args, "task", args.task_id, bindings)
    if require_existing and existing is None:
        raise SystemExit(f"Task amendment requires an existing active task: {args.task_id}")
    today = now_date()
    data = {
        **retain_fields(existing, semantic),
        "artifact_type": "task", "schema_version": 5,
        "id": args.task_id, "plan_id": args.plan_id, "phase_id": args.phase_id,
        "name": args.title, "status": PLANNED_STATUS,
        "date_created": _creation_date(existing or {}, today),
        "last_updated": today,
    }
    if "handoff_contract" not in data:
        data["handoff_contract"] = "executor-result-v2"
    if "task_type" not in data:
        data["task_type"] = "implementation"
    if "acceptance_review" not in data:
        data["acceptance_review"] = {"required": True}
    root = resolve_workspace_root(args)
    from flow_specs import validate_source_links, is_flow_spec
    source = read_artifact(CATALOG_PATH, "specification", _plan_anchors(args),
                           identity=str(plan["source_spec_id"]), state="active")
    _apply_task_ergonomics(root, source, data, semantic, str(args.task_id))
    if "source_obligations" in semantic:
        source_obligation_records(data, label="Task")
    if is_flow_spec(source["data"]) or "source_node_ids" in data:
        validate_source_links(source, data, require_nodes=True)
    source_obligation_records(data, label="Task")
    _validate_candidate("task", data, bindings)
    prefix_errors = _check_portable_target_file_prefixes(root, data)
    if prefix_errors:
        raise SystemExit(prefix_errors[0]["message"])
    try:
        phase = dict(read_artifact(
            CATALOG_PATH,
            "phase",
            _plan_anchors(args),
            identity=str(args.phase_id),
            state="active",
            bindings={"plan": str(args.plan_id)},
        )["data"])
    except (FileNotFoundError, SystemExit) as error:
        raise SystemExit(
            f"Task parent phase is not canonical for plan {args.plan_id}: {args.phase_id}"
        ) from error
    updated_task_index, parent_changed = _upsert_child_index(
        phase.get("task_index", []), str(args.task_id), int(data["order"])
    )
    phase_candidate: dict[str, object] | None = None
    if parent_changed:
        phase_candidate = {
            **phase,
            "schema_version": 3,
            "task_index": updated_task_index,
            "last_updated": today,
        }
        _validate_candidate("phase", phase_candidate, {"plan": str(args.plan_id)})
    _validate_task_processes(
        data, repository_ids=_catalog_repository_ids(root)
    )
    tasks = _validate_task_dependencies_before_write(args, data)
    _validate_task_shared_authority_before_write(data, plan, tasks)
    _validate_complete_plan_candidate(args, plan, tasks, phase_candidate=phase_candidate)
    return data, bindings, existing, phase_candidate


def cmd_write_task(args: argparse.Namespace) -> None:
    data, bindings, _existing, phase_candidate = _prepare_task_write(args)
    result = write_artifact(
        CATALOG_PATH, "task", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    if phase_candidate is not None:
        parent_result = write_artifact(
            CATALOG_PATH, "phase", _plan_anchors(args), phase_candidate, state="active",
            bindings={"plan": str(args.plan_id)},
        )
        if parent_result["index_effect"] == "stale":
            print(json.dumps(parent_result, sort_keys=True), file=sys.stderr)
    if result["index_effect"] == "stale":
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(rel(Path(str(result["path"])), args))


def cmd_amend_task(args: argparse.Namespace) -> None:
    """Validate, compile, and atomically amend one current task in place."""

    data, bindings, _existing, phase_candidate = _prepare_task_write(args, require_existing=True)
    task_path = canonical_artifact_path(
        _plan_policy("task"), _plan_anchors(args), identity=str(args.task_id),
        state="active", bindings=bindings,
    )
    brief_path, brief = compile_task_candidate(
        resolve_workspace_root(args), task_path, data
    )
    affected = _mechanically_affected_tasks(args, data)
    result = write_artifact(
        CATALOG_PATH, "task", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    if phase_candidate is not None:
        parent_result = write_artifact(
            CATALOG_PATH, "phase", _plan_anchors(args), phase_candidate, state="active",
            bindings={"plan": str(args.plan_id)},
        )
        if parent_result["index_effect"] == "stale":
            print(json.dumps(parent_result, sort_keys=True), file=sys.stderr)
    try:
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(
            brief_path, ("\n".join(_dump_yaml(brief)) + "\n").encode("utf-8")
        )
    except OSError as error:
        raise SystemExit(
            f"Task amendment committed but focused brief refresh failed (partial effect): {error}"
        ) from error
    print(json.dumps({
        **result,
        "path": rel(Path(str(result["path"])), args),
        "brief": rel(brief_path, args),
        "mechanically_affected_tasks": affected,
        "semantic_impact": "controller-assessment-required",
    }, sort_keys=True))


# Public and compatibility re-exports from extracted cohesive submodules.
from plan_validation import (  # noqa: E402,F401
    _BARRIER_METADATA_KEYS,
    _BARRIER_PHASE_LIST_KEYS,
    _BARRIER_PHASE_SINGLE_KEYS,
    _BARRIER_RECOGNIZED_KEYS,
    _BARRIER_REF_KEYS,
    _BARRIER_TASK_LIST_KEYS,
    _BARRIER_TASK_SINGLE_KEYS,
    _CANONICAL_BARRIER_KEYS,
    _CANONICAL_BARRIER_METADATA_KEYS,
    _CANONICAL_BARRIER_PHASE_LIST_KEYS,
    _CANONICAL_BARRIER_TASK_LIST_KEYS,
    _CANONICAL_BARRIER_TASK_SINGLE_KEYS,
    _DEP_GRAPH_RECOGNIZED_KEYS,
    _check_portable_target_file_prefixes,
    _implementation_flow_composition_edges,
    _interface_field_tokens,
    _is_typed_phase_barriers,
    _mechanically_affected_tasks,
    _phase_ancestor_map,
    _portable_v4_member_prefixes,
    _read_active_plan_tree_readonly,
    _read_plan_tree_readonly,
    _task_ancestor_map,
    _validate_barriers_and_dependency_graph,
    _validate_plan_core,
    cmd_validate_plan,
    validate_plan,
)
from plan_scheduling import (  # noqa: E402,F401
    _active_accepted_task_ids,
    cmd_ready_wave,
    compute_ready_wave,
)
from plan_finalization import (  # noqa: E402,F401
    _additional_targets_for_source,
    _archive_plan_bundle,
    _cleanup_plan_resources,
    _has_non_released_source_repo_bindings,
    _integrate_plan_resources,
    _is_uncleaned_integrated_worktree,
    _order_convergent_resources,
    _pending_cleanup_outcomes,
    _pending_semantic_model_observation,
    _preflight_chained_target_merges,
    _raise_finalization_partial,
    _release_plan_bindings,
    _repository_post_merge_baseline_matches,
    _validate_finalization_baselines,
    _verify_retained_in_place_source,
    cmd_finalize_reviewed_plan,
    prune_released_plan_staging,
)
