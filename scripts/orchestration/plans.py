import json
import hashlib
import subprocess
import os
from typing import Any, Mapping, Sequence

from core import *
from execution_context import (
    _assert_static_task_fields,
    _dump_yaml,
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
    ArtifactError, _check_target_conflicts, _scan_candidates,
    atomic_write_bytes,
    canonical_artifact_path,
    family_policy,
    load_catalog,
    read_artifact,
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

CATALOG_PATH = Path(__file__).resolve().parents[2] / "references/assets/orchestration/contract/artifact-family-catalog-v16.yaml"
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
    return family_policy(load_catalog(CATALOG_PATH), family)


def _creation_date(data: dict[str, object], today: str) -> str:
    value = data.get("date_created")
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return today


def _semantic_yaml(path: Path, forbidden: set[str], label: str) -> dict[str, object]:
    data = read_yaml_mapping(path)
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
        rows = [{key: item["data"][key] for key in policy["index"]["projection"]}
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
        raw = tasks[current_id].get("depends_on")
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


def _current_plan_tasks(
    args: argparse.Namespace, plan_id: str
) -> dict[str, dict[str, object]]:
    tasks: dict[str, dict[str, object]] = {}
    for row in _index_rows(args, "task"):
        if str(row.get("plan_id") or "") != plan_id:
            continue
        tasks[str(row["id"])] = _active_artifact(
            args, "task", str(row["id"]), _family_bindings("task", row)
        )
    return tasks


def _validate_complete_plan_candidate(
    args: argparse.Namespace, plan: dict[str, object],
    tasks: dict[str, dict[str, object]], *, phase_candidate: dict[str, object] | None = None,
) -> None:
    """Check available complete graphs before writes; draft mode assembly stays open."""

    phases = {
        str(row["id"]): _active_artifact(args, "phase", str(row["id"]), _family_bindings("phase", row))
        for row in _index_rows(args, "phase") if row.get("plan_id") == plan["id"]
    }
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


def _portable_v4_member_prefixes(root: Path) -> list[str]:
    """Return declared portable member prefixes from .work-bundle/project.yaml only."""
    members = _portable_workspace_members(root)
    prefixes: list[str] = []
    for member in members:
        for token in (member.get("member_name"), member.get("id")):
            cleaned = str(token or "").strip().strip("/")
            if cleaned and cleaned != "." and cleaned not in prefixes:
                prefixes.append(cleaned)
    return prefixes


def _check_portable_target_file_prefixes(
    root: Path,
    task: Mapping[str, object],
    *,
    prefixes: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Validate task write paths against portable .work-bundle/project.yaml member prefixes."""
    allowed = list(_portable_v4_member_prefixes(root) if prefixes is None else prefixes)
    if not allowed:
        return []
    files = task.get("files")
    raw_paths = files.get("write") if isinstance(files, Mapping) else None
    if not isinstance(raw_paths, list):
        raw_paths = task.get("target_files")
    if not isinstance(raw_paths, list):
        return []
    task_id = str(task.get("id") or "")
    errors: list[dict[str, Any]] = []
    for raw in raw_paths:
        raw_text = str(raw).strip()
        try:
            canonical = canonical_relative_path(raw_text, allow_tree_pattern=True)
        except OwnershipBlocker as error:
            errors.append({
                "code": "task.target-path-unsafe",
                "task_id": task_id,
                "path": raw_text,
                "message": f"Task {task_id} target_files path is unsafe: {raw_text} ({error.reason})",
            })
            continue
        base = canonical.removesuffix("/**")
        if base.startswith(".work-bundle/"):
            continue
        if base == ".work-bundle" or base in allowed:
            errors.append({
                "code": "task.target-prefix-invalid",
                "task_id": task_id,
                "path": raw_text,
                "declared_prefixes": allowed,
                "message": (
                    f"Task {task_id} target_files path names a workspace/member root instead of a member-scoped path: "
                    f"{raw_text}"
                ),
            })
            continue
        if not any(base.startswith(prefix + "/") for prefix in allowed):
            errors.append({
                "code": "task.target-prefix-invalid",
                "task_id": task_id,
                "path": raw_text,
                "declared_prefixes": allowed,
                "message": (
                    f"Task {task_id} target_files path must start with a declared member prefix from "
                    f".work-bundle/project.yaml ({', '.join(allowed)}): {raw_text}"
                ),
            })
    return errors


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

    # 2. Flowchart-driven specification-v3 derivation (only when omitted)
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


def _interface_field_tokens(
    interfaces: Mapping[str, object] | None, field: str,
) -> list[tuple[str, str, bool]]:
    """Extract (token, raw_text, prose_embedded) tuples from interfaces.{consumes,produces}."""
    if not isinstance(interfaces, Mapping):
        return []
    raw_values = interfaces.get(field)
    if not isinstance(raw_values, list):
        return []
    extracted: list[tuple[str, str, bool]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_values:
        candidates: list[str] = []
        if isinstance(item, str):
            candidates.append(item)
        elif isinstance(item, Mapping):
            val = item.get("id")
            if isinstance(val, str) and val.strip():
                candidates.append(val)
        for text in candidates:
            for token in sorted(extract_interface_contract_tokens(text)):
                pair = (token, text)
                if pair in seen:
                    continue
                seen.add(pair)
                prose_embedded = text.strip() != token
                extracted.append((token, text, prose_embedded))
    return extracted


def _implementation_flow_composition_edges(
    spec_data: Mapping[str, Any] | None,
    tasks: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve primary cross-task implementation_flow inputs[].from edges and bounded observations."""
    from flow_specs import is_flow_spec

    if not isinstance(spec_data, Mapping) or not is_flow_spec(spec_data):
        return [], []
    impl_nodes = {
        str(node["id"]): node
        for node in spec_data.get("implementation_flow", {}).get("nodes", [])
        if isinstance(node, Mapping) and isinstance(node.get("id"), str)
    }
    if not impl_nodes:
        return [], []

    owners_by_node: dict[str, list[str]] = {}
    task_produced_tokens: dict[str, set[str]] = {}
    for task_id in sorted(tasks):
        task = tasks[task_id]
        raw_nodes = task.get("source_node_ids")
        if isinstance(raw_nodes, list):
            for nid in raw_nodes:
                if isinstance(nid, str) and nid in impl_nodes:
                    bucket = owners_by_node.setdefault(nid, [])
                    if task_id not in bucket:
                        bucket.append(task_id)
        task_produced_tokens[task_id] = {
            token for token, _, _ in _interface_field_tokens(
                task.get("interfaces") if isinstance(task.get("interfaces"), Mapping) else None,
                "produces",
            )
        }

    resolved_edges: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str, str]] = set()
    seen_obs: set[tuple[str, str, str, str]] = set()

    for consumer_id in sorted(tasks):
        consumer = tasks[consumer_id]
        raw_nodes = consumer.get("source_node_ids")
        if not isinstance(raw_nodes, list):
            continue
        consumer_node_set = {str(nid) for nid in raw_nodes if isinstance(nid, str)}
        for nid in raw_nodes:
            if not isinstance(nid, str) or nid not in impl_nodes:
                continue
            node = impl_nodes[nid]
            for inp in node.get("inputs", []):
                if not isinstance(inp, Mapping):
                    continue
                src = inp.get("from")
                if not isinstance(src, Mapping):
                    continue
                prod_node_id = src.get("node_id")
                prod_output_id = src.get("output_id")
                if not isinstance(prod_node_id, str) or not isinstance(prod_output_id, str):
                    continue
                # Exclude descriptive business_flow producers and same-task self-edges.
                if prod_node_id not in impl_nodes or prod_node_id in consumer_node_set:
                    continue
                edge_token = f"{prod_node_id}:{prod_output_id}"
                candidate_owners = [
                    tid for tid in owners_by_node.get(prod_node_id, []) if tid != consumer_id
                ]
                if not candidate_owners:
                    obs_key = ("uncovered", consumer_id, prod_node_id, prod_output_id)
                    if obs_key not in seen_obs:
                        seen_obs.add(obs_key)
                        observations.append({
                            "code": "flow.uncovered-producer",
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "message": (
                                f"Task {consumer_id} ({nid}) consumes implementation_flow output {edge_token}, "
                                f"but no plan task owns {prod_node_id} in source_node_ids."
                            ),
                        })
                    continue
                if len(candidate_owners) == 1:
                    producer_id = candidate_owners[0]
                    edge_key = (producer_id, consumer_id, prod_node_id, prod_output_id)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        resolved_edges.append({
                            "producer_task_id": producer_id,
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "resolution": "unique-node-owner",
                        })
                    continue
                explicit_producers = [
                    tid for tid in candidate_owners if edge_token in task_produced_tokens.get(tid, set())
                ]
                if len(explicit_producers) == 1:
                    producer_id = explicit_producers[0]
                    edge_key = (producer_id, consumer_id, prod_node_id, prod_output_id)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        resolved_edges.append({
                            "producer_task_id": producer_id,
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "resolution": "unique-split-producer",
                        })
                else:
                    obs_key = ("ambiguous", consumer_id, prod_node_id, prod_output_id)
                    if obs_key not in seen_obs:
                        seen_obs.add(obs_key)
                        observations.append({
                            "code": "flow.ambiguous-split-producer",
                            "consumer_task_id": consumer_id,
                            "consumer_node_id": nid,
                            "producer_node_id": prod_node_id,
                            "output_id": prod_output_id,
                            "edge": edge_token,
                            "candidate_owner_task_ids": candidate_owners,
                            "explicit_producer_task_ids": explicit_producers,
                            "message": (
                                f"Task {consumer_id} ({nid}) consumes {edge_token}, but multiple tasks split "
                                f"{prod_node_id} ({', '.join(candidate_owners)}) without a unique interfaces.produces owner."
                            ),
                        })
    return resolved_edges, observations


def _mechanically_affected_tasks(
    args: argparse.Namespace, candidate: dict[str, object]
) -> list[str]:
    """Report candidates for controller semantic impact assessment without qualifying scope."""

    plan_id = str(candidate["plan_id"])
    tasks = _current_plan_tasks(args, plan_id)
    candidate_id = str(candidate["id"])
    tasks[candidate_id] = candidate
    affected = {candidate_id}

    # Primary implementation_flow inputs[].from composition edges (DEC-009 / DEC-014)
    flow_edges: list[dict[str, Any]] = []
    try:
        plan = _active_root_plan(args, plan_id)
        spec_record = read_artifact(
            CATALOG_PATH,
            "specification",
            _plan_anchors(args),
            identity=str(plan["source_spec_id"]),
            state="active",
        )
        flow_edges, _ = _implementation_flow_composition_edges(spec_record["data"], tasks)
    except (ArtifactError, FileNotFoundError, KeyError, SystemExit):
        flow_edges = []

    flow_upstream: dict[str, set[str]] = {}
    flow_downstream: dict[str, set[str]] = {}
    for edge in flow_edges:
        prod_id = str(edge["producer_task_id"])
        cons_id = str(edge["consumer_task_id"])
        flow_upstream.setdefault(cons_id, set()).add(prod_id)
        flow_downstream.setdefault(prod_id, set()).add(cons_id)

    dependency_frontier = list(map(str, candidate.get("depends_on", [])))
    dependency_frontier.extend(sorted(flow_upstream.get(candidate_id, set())))
    while dependency_frontier:
        dependency_id = dependency_frontier.pop()
        if dependency_id in affected or dependency_id not in tasks:
            continue
        affected.add(dependency_id)
        dependency_frontier.extend(map(str, tasks[dependency_id].get("depends_on", [])))
        dependency_frontier.extend(sorted(flow_upstream.get(dependency_id, set())))
    changed = True
    while changed:
        changed = False
        for task_id, task in tasks.items():
            if task_id in affected:
                continue
            dependencies = set(map(str, task.get("depends_on", []))) | flow_upstream.get(task_id, set())
            if dependencies.intersection(affected):
                affected.add(task_id)
                changed = True
    candidate_interfaces = candidate.get("interfaces") if isinstance(candidate.get("interfaces"), dict) else {}
    candidate_sources = set(map(str, candidate.get("source_ids", [])))
    tokens = {
        str(value)
        for values in candidate_interfaces.values()
        if isinstance(values, list)
        for value in values
    }
    contract_tokens = interface_contract_tokens(candidate_interfaces)
    for task_id, task in tasks.items():
        interfaces = task.get("interfaces") if isinstance(task.get("interfaces"), dict) else {}
        peer_tokens = {
            str(value)
            for values in interfaces.values()
            if isinstance(values, list)
            for value in values
        }
        peer_contracts = interface_contract_tokens(interfaces)
        peer_sources = set(map(str, task.get("source_ids", [])))
        if (
            tokens.intersection(peer_tokens)
            or contract_tokens.intersection(peer_contracts)
            or candidate_sources.intersection(peer_sources)
        ):
            affected.add(task_id)
    return sorted(affected)


_BARRIER_TASK_LIST_KEYS = frozenset({
    "participants", "barrier_participants", "task_ids", "tasks",
    "depends_on", "after_tasks", "requires_tasks", "blocked_tasks", "releases_tasks",
})
_BARRIER_TASK_SINGLE_KEYS = frozenset({"convergence_owner", "owner_task_id", "task_id"})
_BARRIER_PHASE_LIST_KEYS = frozenset({"phase_ids", "after_phases", "requires_phases", "blocks_phases"})
_BARRIER_PHASE_SINGLE_KEYS = frozenset({"phase_id", "target_phase_id"})
_BARRIER_METADATA_KEYS = frozenset({
    "id", "name", "kind", "type", "condition", "description", "summary", "reason",
    "common_contract", "contract", "contract_id", "contract_ids", "validation_ids", "notes",
})
_BARRIER_RECOGNIZED_KEYS = (
    _BARRIER_TASK_LIST_KEYS
    | _BARRIER_TASK_SINGLE_KEYS
    | _BARRIER_PHASE_LIST_KEYS
    | _BARRIER_PHASE_SINGLE_KEYS
    | _BARRIER_METADATA_KEYS
)
_BARRIER_REF_KEYS = (
    _BARRIER_TASK_LIST_KEYS
    | _BARRIER_TASK_SINGLE_KEYS
    | _BARRIER_PHASE_LIST_KEYS
    | _BARRIER_PHASE_SINGLE_KEYS
)
_DEP_GRAPH_RECOGNIZED_KEYS = frozenset({
    "nodes", "edges", "parallel_groups", "waves", "phases", "phase_edges",
    "tasks", "task_edges", "adjacency", "summary", "description", "notes", "mode", "kind",
})


def _validate_barriers_and_dependency_graph(
    plan: Mapping[str, object],
    phases: Mapping[str, Mapping[str, object]],
    tasks: Mapping[str, Mapping[str, object]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate recognized ID references in barriers/dependency_graph; observe unrecognized shapes."""
    errors: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    all_task_ids = set(tasks)
    all_phase_ids = set(phases)

    def _check_ref_id(
        ref_id: str,
        *,
        expected_kind: str,
        code_prefix: str,
        context: dict[str, Any],
    ) -> None:
        if expected_kind == "task":
            if ref_id not in all_task_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-task-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling task reference {ref_id} in {code_prefix}",
                })
        elif expected_kind == "phase":
            if ref_id not in all_phase_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-phase-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling phase reference {ref_id} in {code_prefix}",
                })
        else:
            if ref_id.startswith("phase-"):
                if ref_id not in all_phase_ids:
                    errors.append({
                        **context,
                        "code": f"{code_prefix}.dangling-phase-ref",
                        "missing_id": ref_id,
                        "message": f"Dangling phase reference {ref_id} in {code_prefix}",
                    })
            elif ref_id not in all_task_ids and ref_id not in all_phase_ids:
                errors.append({
                    **context,
                    "code": f"{code_prefix}.dangling-task-ref",
                    "missing_id": ref_id,
                    "message": f"Dangling task/phase reference {ref_id} in {code_prefix}",
                })

    # 1. phase.barriers
    for phase_id in sorted(phases):
        raw_barriers = phases[phase_id].get("barriers")
        if not isinstance(raw_barriers, list):
            continue
        for idx, barrier in enumerate(raw_barriers):
            if not isinstance(barrier, Mapping):
                observations.append({
                    "code": "barrier.unrecognized-shape",
                    "phase_id": phase_id,
                    "barrier_index": idx,
                    "message": f"Phase {phase_id} barrier[{idx}] is not a mapping.",
                })
                continue
            barrier_id = str(barrier.get("id") or f"{phase_id}:barrier-{idx}")
            ctx = {"phase_id": phase_id, "barrier_id": barrier_id}
            unknown_keys = sorted(set(barrier) - _BARRIER_RECOGNIZED_KEYS)
            has_recognized_ref = any(key in _BARRIER_REF_KEYS for key in barrier)
            if unknown_keys or not has_recognized_ref:
                observations.append({
                    **ctx,
                    "code": "barrier.unrecognized-shape",
                    **({"unrecognized_keys": unknown_keys} if unknown_keys else {}),
                    "message": (
                        f"Phase {phase_id} barrier {barrier_id} uses unrecognized or free-form keys "
                        f"({', '.join(unknown_keys) if unknown_keys else 'no recognized ref keys'})."
                    ),
                })
            for key in _BARRIER_TASK_LIST_KEYS:
                if key not in barrier:
                    continue
                val = barrier[key]
                if isinstance(val, list) and all(isinstance(item, str) for item in val):
                    for tid in val:
                        _check_ref_id(tid, expected_kind="task", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a list of task IDs.",
                    })
            for key in _BARRIER_TASK_SINGLE_KEYS:
                if key not in barrier or barrier[key] is None:
                    continue
                val = barrier[key]
                if isinstance(val, str) and val.strip():
                    _check_ref_id(val.strip(), expected_kind="task", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a task ID string.",
                    })
            for key in _BARRIER_PHASE_LIST_KEYS:
                if key not in barrier:
                    continue
                val = barrier[key]
                if isinstance(val, list) and all(isinstance(item, str) for item in val):
                    for pid in val:
                        _check_ref_id(pid, expected_kind="phase", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a list of phase IDs.",
                    })
            for key in _BARRIER_PHASE_SINGLE_KEYS:
                if key not in barrier or barrier[key] is None:
                    continue
                val = barrier[key]
                if isinstance(val, str) and val.strip():
                    _check_ref_id(val.strip(), expected_kind="phase", code_prefix="barrier", context={**ctx, "field": key})
                else:
                    observations.append({
                        **ctx,
                        "code": "barrier.unrecognized-shape",
                        "field": key,
                        "message": f"Phase {phase_id} barrier {barrier_id}.{key} is not a phase ID string.",
                    })

    # 2. plan.dependency_graph
    graph = plan.get("dependency_graph")
    if isinstance(graph, Mapping):
        unrecognized_top: list[str] = []
        for key, value in graph.items():
            key_str = str(key)
            if key_str in {"summary", "description", "notes", "mode", "kind"}:
                continue
            if key_str == "nodes":
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": "nodes",
                        "message": "plan.dependency_graph.nodes is not a list.",
                    })
                    continue
                for idx, item in enumerate(value):
                    if isinstance(item, str):
                        _check_ref_id(item, expected_kind="any", code_prefix="dependency_graph", context={"field": f"nodes[{idx}]"})
                    elif isinstance(item, Mapping) and isinstance(item.get("id"), str):
                        _check_ref_id(item["id"], expected_kind="any", code_prefix="dependency_graph", context={"field": f"nodes[{idx}].id"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"nodes[{idx}]",
                            "message": f"plan.dependency_graph.nodes[{idx}] has an unrecognized shape.",
                        })
                continue
            if key_str in {"edges", "phase_edges", "task_edges"}:
                expected_kind = "phase" if key_str == "phase_edges" else "task" if key_str == "task_edges" else "any"
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a list.",
                    })
                    continue
                for idx, edge in enumerate(value):
                    if isinstance(edge, Mapping):
                        matched_pair = False
                        for left_k, right_k in (("from", "to"), ("source", "target"), ("source_id", "target_id")):
                            if left_k in edge and right_k in edge:
                                matched_pair = True
                                for side_k in (left_k, right_k):
                                    side_val = edge[side_k]
                                    if isinstance(side_val, str):
                                        _check_ref_id(
                                            side_val,
                                            expected_kind=expected_kind,
                                            code_prefix="dependency_graph",
                                            context={"field": f"{key_str}[{idx}].{side_k}"},
                                        )
                                    else:
                                        observations.append({
                                            "code": "dependency_graph.unrecognized-shape",
                                            "field": f"{key_str}[{idx}].{side_k}",
                                            "message": f"plan.dependency_graph.{key_str}[{idx}].{side_k} is not a string ID.",
                                        })
                                break
                        if not matched_pair and "task_id" in edge and "depends_on" in edge:
                            matched_pair = True
                            if isinstance(edge["task_id"], str):
                                _check_ref_id(edge["task_id"], expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].task_id"})
                            deps = edge["depends_on"]
                            if isinstance(deps, list) and all(isinstance(d, str) for d in deps):
                                for dep_id in deps:
                                    _check_ref_id(dep_id, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].depends_on"})
                            else:
                                observations.append({
                                    "code": "dependency_graph.unrecognized-shape",
                                    "field": f"{key_str}[{idx}].depends_on",
                                    "message": f"plan.dependency_graph.{key_str}[{idx}].depends_on is not a string list.",
                                })
                        if not matched_pair:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}[{idx}]",
                                "message": f"plan.dependency_graph.{key_str}[{idx}] has unrecognized edge keys.",
                            })
                    elif isinstance(edge, list) and len(edge) == 2 and all(isinstance(s, str) for s in edge):
                        _check_ref_id(edge[0], expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}][0]"})
                        _check_ref_id(edge[1], expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}][1]"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"{key_str}[{idx}]",
                            "message": f"plan.dependency_graph.{key_str}[{idx}] is free-form or unrecognized.",
                        })
                continue
            if key_str in {"parallel_groups", "waves"}:
                if not isinstance(value, list):
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a list.",
                    })
                    continue
                for idx, group in enumerate(value):
                    if isinstance(group, Mapping):
                        recognized_group_field = False
                        if isinstance(group.get("phase_id"), str):
                            recognized_group_field = True
                            _check_ref_id(group["phase_id"], expected_kind="phase", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].phase_id"})
                        for tkey in ("tasks", "task_ids"):
                            if tkey in group:
                                recognized_group_field = True
                                tlist = group[tkey]
                                if isinstance(tlist, list) and all(isinstance(t, str) for t in tlist):
                                    for tid in tlist:
                                        _check_ref_id(tid, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}].{tkey}"})
                                else:
                                    observations.append({
                                        "code": "dependency_graph.unrecognized-shape",
                                        "field": f"{key_str}[{idx}].{tkey}",
                                        "message": f"plan.dependency_graph.{key_str}[{idx}].{tkey} is not a task ID list.",
                                    })
                        if not recognized_group_field:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}[{idx}]",
                                "message": f"plan.dependency_graph.{key_str}[{idx}] has no recognized task/phase keys.",
                            })
                    elif isinstance(group, list) and all(isinstance(t, str) for t in group):
                        for tid in group:
                            _check_ref_id(tid, expected_kind="task", code_prefix="dependency_graph", context={"field": f"{key_str}[{idx}]"})
                    else:
                        observations.append({
                            "code": "dependency_graph.unrecognized-shape",
                            "field": f"{key_str}[{idx}]",
                            "message": f"plan.dependency_graph.{key_str}[{idx}] has an unrecognized shape.",
                        })
                continue
            if key_str in {"tasks", "phases", "adjacency"}:
                expected_kind = "phase" if key_str == "phases" else "task" if key_str == "tasks" else "any"
                if isinstance(value, Mapping):
                    for k_id, deps in value.items():
                        _check_ref_id(str(k_id), expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.{k_id}"})
                        if isinstance(deps, list) and all(isinstance(d, str) for d in deps):
                            for dep_id in deps:
                                _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.{k_id}"})
                        else:
                            observations.append({
                                "code": "dependency_graph.unrecognized-shape",
                                "field": f"{key_str}.{k_id}",
                                "message": f"plan.dependency_graph.{key_str}.{k_id} is not a string ID list.",
                            })
                else:
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} is not a mapping.",
                    })
                continue
            if key_str.startswith("task-") or key_str.startswith("phase-"):
                expected_kind = "phase" if key_str.startswith("phase-") else "task"
                _check_ref_id(key_str, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": key_str})
                if isinstance(value, list) and all(isinstance(d, str) for d in value):
                    for dep_id in value:
                        _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": key_str})
                elif isinstance(value, Mapping) and isinstance(value.get("depends_on"), list) and all(isinstance(d, str) for d in value["depends_on"]):
                    for dep_id in value["depends_on"]:
                        _check_ref_id(dep_id, expected_kind=expected_kind, code_prefix="dependency_graph", context={"field": f"{key_str}.depends_on"})
                else:
                    observations.append({
                        "code": "dependency_graph.unrecognized-shape",
                        "field": key_str,
                        "message": f"plan.dependency_graph.{key_str} has an unrecognized adjacency shape.",
                    })
                continue
            unrecognized_top.append(key_str)
        if unrecognized_top:
            observations.append({
                "code": "dependency_graph.unrecognized-shape",
                "unrecognized_keys": sorted(unrecognized_top),
                "message": f"plan.dependency_graph contains unrecognized keys: {', '.join(sorted(unrecognized_top))}",
            })
    return errors, observations


def _read_active_plan_tree_readonly(
    root: Path, plan_id: str,
) -> tuple[dict[str, Any] | None, Path | None, dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, Path], list[dict[str, Any]]]:
    """Read an active plan tree (draft or verified) strictly read-only without rewriting indexes."""
    anchors = {"workspace_root": root}
    catalog = load_catalog(CATALOG_PATH)
    errors: list[dict[str, Any]] = []
    root_policy = family_policy(catalog, "root-plan")
    plan_path = canonical_artifact_path(root_policy, anchors, identity=plan_id, state="active")
    if not plan_path.is_file():
        errors.append({
            "code": "plan.missing",
            "plan_id": plan_id,
            "message": f"Active canonical root plan not found: {plan_id}",
        })
        return None, None, {}, {}, {}, errors
    try:
        raw_plan = read_yaml_mapping(plan_path)
        source_spec_id = str(raw_plan.get("source_spec_id") or "")
        plan_record = read_artifact(
            CATALOG_PATH, "root-plan", anchors, identity=plan_id,
            state="active", bindings={"source_spec": source_spec_id},
        )
        plan = dict(plan_record["data"])
    except (ArtifactError, FileNotFoundError, SystemExit, OSError) as error:
        errors.append({
            "code": "plan.invalid",
            "plan_id": plan_id,
            "message": f"Root plan {plan_id} failed canonical validation: {error}",
        })
        return None, plan_path, {}, {}, {}, errors

    # Scan active phases belonging to plan_id without writing indexes.
    phase_policy = family_policy(catalog, "phase")
    phases: dict[str, dict[str, Any]] = {}
    for obs in _scan_candidates(CATALOG_PATH, phase_policy, anchors, ["active"]):
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        if "diagnostic" in obs:
            errors.append({
                "code": "phase.invalid",
                "phase_id": str(data.get("id") or ""),
                "path": str(obs.get("path") or ""),
                "message": f"Phase artifact under plan {plan_id} is invalid: {obs['diagnostic']}",
            })
            continue
        pid = str(data["id"])
        phases[pid] = dict(data)

    # Scan active tasks belonging to plan_id without writing indexes.
    task_policy = family_policy(catalog, "task")
    tasks: dict[str, dict[str, Any]] = {}
    task_paths: dict[str, Path] = {}
    for obs in _scan_candidates(CATALOG_PATH, task_policy, anchors, ["active"]):
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        if "diagnostic" in obs:
            errors.append({
                "code": "task.invalid",
                "task_id": str(data.get("id") or ""),
                "path": str(obs.get("path") or ""),
                "message": f"Task artifact under plan {plan_id} is invalid: {obs['diagnostic']}",
            })
            continue
        tid = str(data["id"])
        if tid in tasks:
            errors.append({
                "code": "plan.duplicate-task",
                "task_id": tid,
                "message": f"Duplicate task ID {tid} in plan {plan_id}",
            })
            continue
        tasks[tid] = dict(data)
        task_paths[tid] = Path(str(obs["path"]))

    return plan, plan_path, phases, tasks, task_paths, errors


def _phase_ancestor_map(
    phases: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Compute transitive phase dependency ancestors and report invalid/cyclic phase dependencies."""
    errors: list[dict[str, Any]] = []
    ancestors: dict[str, set[str]] = {}
    for phase_id in sorted(phases):
        visiting: set[str] = set()
        visited: set[str] = set()
        seen_anc: set[str] = set()

        def visit(current_id: str) -> None:
            if current_id in visiting:
                errors.append({
                    "code": "phase.dependency-cycle",
                    "phase_id": current_id,
                    "message": f"Phase dependency cycle includes {current_id}",
                })
                return
            if current_id in visited:
                return
            visiting.add(current_id)
            raw_deps = phases[current_id].get("depends_on")
            if not isinstance(raw_deps, list):
                errors.append({
                    "code": "phase.dependency-invalid",
                    "phase_id": current_id,
                    "message": f"Phase {current_id} depends_on is invalid",
                })
            else:
                for dep_id in map(str, raw_deps):
                    if dep_id == current_id or dep_id not in phases:
                        errors.append({
                            "code": "phase.dependency-invalid",
                            "phase_id": current_id,
                            "dependency_id": dep_id,
                            "message": f"{current_id} has impossible dependency {dep_id}",
                        })
                        continue
                    seen_anc.add(dep_id)
                    visit(dep_id)
            visiting.remove(current_id)
            visited.add(current_id)

        visit(phase_id)
        ancestors[phase_id] = seen_anc
    # Deduplicate identical errors by (code, phase_id, dependency_id)
    deduped: list[dict[str, Any]] = []
    seen_err: set[tuple[str, str, str]] = set()
    for err in errors:
        key = (str(err.get("code") or ""), str(err.get("phase_id") or ""), str(err.get("dependency_id") or ""))
        if key not in seen_err:
            seen_err.add(key)
            deduped.append(err)
    return ancestors, deduped


def _task_ancestor_map(
    tasks: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Compute transitive task dependency ancestors and report invalid/cyclic task dependencies."""
    errors: list[dict[str, Any]] = []
    ancestors: dict[str, set[str]] = {}
    for task_id in sorted(tasks):
        visiting: set[str] = set()
        visited: set[str] = set()
        seen_anc: set[str] = set()

        def visit(current_id: str) -> None:
            if current_id in visiting:
                errors.append({
                    "code": "task.dependency-cycle",
                    "task_id": current_id,
                    "message": f"Task dependency cycle includes {current_id}",
                })
                return
            if current_id in visited:
                return
            visiting.add(current_id)
            raw_deps = tasks[current_id].get("depends_on")
            if not isinstance(raw_deps, list):
                errors.append({
                    "code": "task.dependency-invalid",
                    "task_id": current_id,
                    "message": f"Task {current_id} depends_on is invalid",
                })
            else:
                for dep_id in map(str, raw_deps):
                    if dep_id == current_id or dep_id not in tasks:
                        errors.append({
                            "code": "task.dependency-invalid",
                            "task_id": current_id,
                            "dependency_id": dep_id,
                            "message": f"{current_id} has impossible dependency {dep_id}",
                        })
                        continue
                    seen_anc.add(dep_id)
                    visit(dep_id)
            visiting.remove(current_id)
            visited.add(current_id)

        visit(task_id)
        ancestors[task_id] = seen_anc
    deduped: list[dict[str, Any]] = []
    seen_err: set[tuple[str, str, str]] = set()
    for err in errors:
        key = (str(err.get("code") or ""), str(err.get("task_id") or ""), str(err.get("dependency_id") or ""))
        if key not in seen_err:
            seen_err.add(key)
            deduped.append(err)
    return ancestors, deduped


def validate_plan(root: Path, plan_id: str) -> dict[str, Any]:
    """Run read-only deterministic static admission for an active draft or verified plan."""
    from flow_specs import flow_nodes, is_flow_spec, source_records, validate_source_links
    from outlines import specification_association

    resolved_root = root.expanduser().resolve()
    plan, _plan_path, phases, tasks, task_paths, errors = _read_active_plan_tree_readonly(resolved_root, plan_id)
    observations: list[dict[str, Any]] = []

    if plan is None:
        return {
            "plan_id": plan_id,
            "plan_status": None,
            "status": "invalid",
            "valid": False,
            "errors": errors,
            "observations": observations,
            "summary": {
                "phase_count": 0,
                "task_count": 0,
                "error_count": len(errors),
                "observation_count": 0,
            },
        }

    plan_status = str(plan.get("status") or "")
    anchors = {"workspace_root": resolved_root}

    # 1. Source specification
    source_spec_id = str(plan.get("source_spec_id") or "")
    source_record: dict[str, Any] | None = None
    spec_data: dict[str, Any] | None = None
    spec_records: dict[str, str] = {}
    try:
        source_record = read_artifact(
            CATALOG_PATH, "specification", anchors, identity=source_spec_id, state="active",
        )
        spec_data = dict(source_record["data"])
        spec_records = source_records(spec_data, str(source_record.get("body") or ""))
    except (ArtifactError, FileNotFoundError, SystemExit, OSError) as error:
        errors.append({
            "code": "plan.source-spec-invalid",
            "plan_id": plan_id,
            "source_spec_id": source_spec_id,
            "message": f"Plan {plan_id} source specification {source_spec_id} is unavailable or invalid: {error}",
        })

    # 2. phase_index >= 1, unique, matching canonical active phases
    raw_phase_index = [
        item for item in (plan.get("phase_index") or []) if isinstance(item, Mapping)
    ]
    declared_phase_ids = [str(item.get("id") or "") for item in raw_phase_index]
    if not declared_phase_ids:
        errors.append({
            "code": "plan.empty-phase-index",
            "plan_id": plan_id,
            "message": f"Plan {plan_id} must contain at least one phase before admission.",
        })
    if len(declared_phase_ids) != len(set(declared_phase_ids)):
        errors.append({
            "code": "plan.duplicate-phase-index",
            "plan_id": plan_id,
            "message": f"Plan {plan_id} phase_index contains duplicate phase IDs.",
        })
    if set(declared_phase_ids) != set(phases):
        errors.append({
            "code": "plan.phase-index-mismatch",
            "plan_id": plan_id,
            "declared_phase_ids": sorted(set(declared_phase_ids)),
            "canonical_phase_ids": sorted(phases),
            "message": f"Plan {plan_id} phase_index does not match canonical phases.",
        })

    # 3. task_index >= 1 per phase, unique, matching canonical active tasks
    tasks_by_phase: dict[str, set[str]] = {pid: set() for pid in phases}
    for tid, tdata in tasks.items():
        t_phase = str(tdata.get("phase_id") or "")
        if t_phase not in phases:
            errors.append({
                "code": "task.phase-missing",
                "task_id": tid,
                "phase_id": t_phase,
                "message": f"Task {tid} references unknown canonical phase {t_phase}.",
            })
        else:
            tasks_by_phase[t_phase].add(tid)

    for pid in sorted(phases):
        pdata = phases[pid]
        raw_tindex = [item for item in (pdata.get("task_index") or []) if isinstance(item, Mapping)]
        declared_tids = [str(item.get("id") or "") for item in raw_tindex]
        if not declared_tids:
            errors.append({
                "code": "phase.empty-task-index",
                "phase_id": pid,
                "message": f"Phase {pid} must contain at least one task before admission.",
            })
        if len(declared_tids) != len(set(declared_tids)):
            errors.append({
                "code": "phase.duplicate-task-index",
                "phase_id": pid,
                "message": f"Phase {pid} task_index contains duplicate task IDs.",
            })
        if set(declared_tids) != tasks_by_phase.get(pid, set()):
            errors.append({
                "code": "phase.task-index-mismatch",
                "phase_id": pid,
                "declared_task_ids": sorted(set(declared_tids)),
                "canonical_task_ids": sorted(tasks_by_phase.get(pid, set())),
                "message": f"Phase {pid} task_index does not match canonical tasks.",
            })

    # 4. source_coverage references
    validation_strategy_ids = {
        str(item.get("id") or "")
        for item in (plan.get("validation_strategy") or [])
        if isinstance(item, Mapping) and item.get("id")
    }
    for coverage in (plan.get("source_coverage") or []):
        if not isinstance(coverage, Mapping):
            continue
        unknown_phases = sorted(set(map(str, coverage.get("phase_ids") or [])) - set(phases))
        unknown_tasks = sorted(set(map(str, coverage.get("task_ids") or [])) - set(tasks))
        unknown_vals = sorted(set(map(str, coverage.get("validation_ids") or [])) - validation_strategy_ids)
        if unknown_phases or unknown_tasks or unknown_vals:
            errors.append({
                "code": "plan.source-coverage-dangling",
                "source_id": str(coverage.get("source_id") or ""),
                "unknown_phases": unknown_phases,
                "unknown_tasks": unknown_tasks,
                "unknown_validation_ids": unknown_vals,
                "message": "source_coverage references unknown plan members or validation IDs.",
            })

    # 5. Phase DAG & Task DAG & cross-phase coherence
    phase_ancestors, phase_dep_errors = _phase_ancestor_map(phases)
    errors.extend(phase_dep_errors)
    task_ancestors, task_dep_errors = _task_ancestor_map(tasks)
    errors.extend(task_dep_errors)

    for tid in sorted(tasks):
        t_phase = str(tasks[tid].get("phase_id") or "")
        if t_phase not in phases:
            continue
        for dep_id in map(str, tasks[tid].get("depends_on") or []):
            if dep_id not in tasks:
                continue
            dep_phase = str(tasks[dep_id].get("phase_id") or "")
            if dep_phase == t_phase or dep_phase not in phases:
                continue
            if t_phase in phase_ancestors.get(dep_phase, set()):
                errors.append({
                    "code": "phase.cross-phase-dependency-inversion",
                    "task_id": tid,
                    "phase_id": t_phase,
                    "dependency_task_id": dep_id,
                    "dependency_phase_id": dep_phase,
                    "message": (
                        f"Cross-phase dependency inversion: task {tid} (phase {t_phase}) depends on "
                        f"{dep_id} (phase {dep_phase}), while {dep_phase} depends on {t_phase}."
                    ),
                })
            elif dep_phase not in phase_ancestors.get(t_phase, set()):
                errors.append({
                    "code": "phase.cross-phase-coherence",
                    "task_id": tid,
                    "phase_id": t_phase,
                    "dependency_task_id": dep_id,
                    "dependency_phase_id": dep_phase,
                    "message": (
                        f"Cross-phase dependency incoherent: task {tid} (phase {t_phase}) depends on "
                        f"{dep_id} (phase {dep_phase}), but {t_phase}.depends_on does not transitively include {dep_phase}."
                    ),
                })

    # 6. Write-scope overlap between unordered tasks
    sorted_tids = sorted(tasks)
    write_paths_by_task: dict[str, list[str]] = {}
    for tid in sorted_tids:
        try:
            write_paths_by_task[tid] = _task_write_paths(tasks[tid])
        except OwnershipBlocker as error:
            write_paths_by_task[tid] = []
            errors.append({
                "code": "task.target-path-unsafe",
                "task_id": tid,
                "message": f"Task {tid} write scope is unsafe: {error.reason}",
            })
    for idx, left_id in enumerate(sorted_tids):
        for right_id in sorted_tids[idx + 1:]:
            if (
                right_id in task_ancestors.get(left_id, set())
                or left_id in task_ancestors.get(right_id, set())
            ):
                continue
            collisions = sorted({
                lp
                for lp in write_paths_by_task[left_id]
                for rp in write_paths_by_task[right_id]
                if _paths_overlap(lp, rp)
            })
            if collisions:
                errors.append({
                    "code": "task.write-scope-overlap",
                    "task_ids": [left_id, right_id],
                    "paths": collisions,
                    "message": (
                        f"Unordered tasks {left_id} and {right_id} overlap write scope: {', '.join(collisions)}"
                    ),
                })

    # 7. Portable v4 project.yaml target_files prefix checks (zero device_bindings / CodeGraph reads)
    try:
        member_prefixes = _portable_v4_member_prefixes(resolved_root)
    except SystemExit as error:
        member_prefixes = []
        errors.append({
            "code": "workspace.metadata-invalid",
            "message": f"Portable .work-bundle/project.yaml is invalid: {error}",
        })
    if member_prefixes:
        for tid in sorted_tids:
            errors.extend(
                _check_portable_target_file_prefixes(resolved_root, tasks[tid], prefixes=member_prefixes)
            )

    # 8. Task process repositories, source links, and read-only static brief compilation
    try:
        catalog_repos = _catalog_repository_ids(resolved_root)
    except SystemExit:
        catalog_repos = None
    for tid in sorted_tids:
        tdata = tasks[tid]
        try:
            _validate_task_processes(tdata, repository_ids=catalog_repos)
        except SystemExit as error:
            errors.append({
                "code": "task.process-repository-unknown",
                "task_id": tid,
                "message": str(error),
            })
        if source_record is not None and (is_flow_spec(source_record["data"]) or "source_node_ids" in tdata):
            try:
                validate_source_links(source_record, tdata, require_nodes=True)
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.source-links-invalid",
                    "task_id": tid,
                    "message": str(error),
                })
        tpath = task_paths.get(tid)
        if tpath is not None:
            try:
                _assert_static_task_fields(tdata, tpath)
                compile_task_authority(resolved_root, tpath)
            except (ArtifactError, SystemExit) as error:
                errors.append({
                    "code": "task.static-compilation-failed",
                    "task_id": tid,
                    "message": str(error),
                })

    # 9. Primary implementation_flow inputs[].from cross-task edges (DEC-009 / DEC-014)
    flow_edges, flow_obs = _implementation_flow_composition_edges(spec_data, tasks)
    observations.extend(flow_obs)
    reported_missing_edges: set[tuple[str, str, str]] = set()
    for edge in flow_edges:
        producer_id = str(edge["producer_task_id"])
        consumer_id = str(edge["consumer_task_id"])
        token = str(edge["edge"])
        if producer_id not in task_ancestors.get(consumer_id, set()):
            reported_missing_edges.add((consumer_id, producer_id, token))
            errors.append({
                "code": "flow.missing-composition-dependency",
                "consumer_task_id": consumer_id,
                "producer_task_id": producer_id,
                "producer_node_id": edge["producer_node_id"],
                "output_id": edge["output_id"],
                "edge": token,
                "message": (
                    f"Task {consumer_id} consumes implementation_flow output {token} owned by "
                    f"{producer_id}, but {consumer_id}.depends_on does not transitively include {producer_id}."
                ),
            })

    # 10. Secondary canonical contract-token checks via review_identity.extract_interface_contract_tokens
    outline_contract_ids: set[str] = set()
    has_outline_v3_contracts = False
    if source_spec_id:
        try:
            association = specification_association(resolved_root, source_spec_id)
        except (ArtifactError, SystemExit):
            association = None
        if association is not None:
            outline_data = association["outline"]
            outline_contract_ids = {
                str(c["id"])
                for c in outline_data.get("contracts", [])
                if isinstance(c, Mapping) and isinstance(c.get("id"), str)
            }
            has_outline_v3_contracts = bool(outline_data.get("schema_version") == 3 and outline_contract_ids)

    spec_is_flow = bool(spec_data is not None and is_flow_spec(spec_data))
    spec_node_outputs: set[str] = set()
    impl_nodes_by_id: dict[str, Mapping[str, Any]] = {}
    owners_by_impl_node: dict[str, list[str]] = {}
    if spec_is_flow and spec_data is not None:
        for node in flow_nodes(spec_data):
            if not isinstance(node, Mapping) or not isinstance(node.get("id"), str):
                continue
            for out in node.get("outputs", []):
                if isinstance(out, Mapping) and isinstance(out.get("id"), str) and out["id"]:
                    spec_node_outputs.add(f"{node['id']}:{out['id']}")
        impl_nodes_by_id = {
            str(node["id"]): node
            for node in spec_data.get("implementation_flow", {}).get("nodes", [])
            if isinstance(node, Mapping) and isinstance(node.get("id"), str)
        }
        for tid in sorted_tids:
            for nid in (tasks[tid].get("source_node_ids") or []):
                if isinstance(nid, str) and nid in impl_nodes_by_id:
                    owners_by_impl_node.setdefault(nid, []).append(tid)

    token_producers: dict[str, list[str]] = {}
    for tid in sorted_tids:
        iface = tasks[tid].get("interfaces") if isinstance(tasks[tid].get("interfaces"), Mapping) else None
        for token, _raw, _prose in _interface_field_tokens(iface, "produces"):
            bucket = token_producers.setdefault(token, [])
            if tid not in bucket:
                bucket.append(tid)

    for tid in sorted_tids:
        iface = tasks[tid].get("interfaces") if isinstance(tasks[tid].get("interfaces"), Mapping) else None
        # Validate produces tokens for unresolved node:output or unknown outline CTR-*
        for token, _raw, _prose in _interface_field_tokens(iface, "produces"):
            if ":" in token:
                if spec_is_flow and token not in spec_node_outputs:
                    errors.append({
                        "code": "contract.unresolved-node-output",
                        "task_id": tid,
                        "field": "produces",
                        "token": token,
                        "message": f"Task {tid} interfaces.produces cites unresolved node:output token {token}.",
                    })
            elif token.startswith("CTR-"):
                if has_outline_v3_contracts and token not in outline_contract_ids and token not in spec_records:
                    errors.append({
                        "code": "contract.unresolved-ctr",
                        "task_id": tid,
                        "field": "produces",
                        "token": token,
                        "message": f"Task {tid} interfaces.produces cites unresolved outline contract token {token}.",
                    })

        # Validate consumes tokens
        task_node_set = {str(n) for n in (tasks[tid].get("source_node_ids") or []) if isinstance(n, str)}
        for token, _raw, prose_embedded in _interface_field_tokens(iface, "consumes"):
            all_producers = token_producers.get(token, [])
            self_produced = tid in all_producers
            peer_producers = [] if self_produced else all_producers
            if ":" in token:
                if spec_is_flow:
                    if token not in spec_node_outputs:
                        errors.append({
                            "code": "contract.unresolved-node-output",
                            "task_id": tid,
                            "field": "consumes",
                            "token": token,
                            "message": f"Task {tid} interfaces.consumes cites unresolved node:output token {token}.",
                        })
                        continue
                else:
                    if token not in token_producers:
                        errors.append({
                            "code": "contract.unresolved-node-output",
                            "task_id": tid,
                            "field": "consumes",
                            "token": token,
                            "message": f"Task {tid} interfaces.consumes cites unresolved node:output token {token}.",
                        })
                        continue
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} which is produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
                elif spec_is_flow:
                    prod_node_id = token.split(":", 1)[0]
                    if prod_node_id in impl_nodes_by_id and prod_node_id not in task_node_set:
                        node_owners = [o for o in owners_by_impl_node.get(prod_node_id, []) if o != tid]
                        if len(node_owners) == 1:
                            prod_id = node_owners[0]
                            if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                                reported_missing_edges.add((tid, prod_id, token))
                                errors.append({
                                    "code": "contract.missing-producer-dependency",
                                    "consumer_task_id": tid,
                                    "producer_task_id": prod_id,
                                    "token": token,
                                    "message": (
                                        f"Task {tid} consumes {token} owned by {prod_id}, "
                                        f"but {tid}.depends_on does not transitively include {prod_id}."
                                    ),
                                })
            elif token.startswith("CTR-"):
                resolved_ctr = (
                    (token in outline_contract_ids)
                    or (token in spec_records)
                    or (not has_outline_v3_contracts and token in token_producers)
                )
                if not resolved_ctr:
                    errors.append({
                        "code": "contract.unresolved-ctr",
                        "task_id": tid,
                        "field": "consumes",
                        "token": token,
                        "message": f"Task {tid} interfaces.consumes cites unresolved contract token {token}.",
                    })
                    continue
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
            else:
                # API-* / IFACE-* / CON-* tokens: hard-fail ONLY on unique intra-plan producer missing depends_on;
                # emit unmatched or prose-embedded tokens strictly as bounded advisory observations.
                if self_produced:
                    continue
                if len(peer_producers) == 1:
                    prod_id = peer_producers[0]
                    if prod_id not in task_ancestors.get(tid, set()) and (tid, prod_id, token) not in reported_missing_edges:
                        reported_missing_edges.add((tid, prod_id, token))
                        errors.append({
                            "code": "contract.missing-producer-dependency",
                            "consumer_task_id": tid,
                            "producer_task_id": prod_id,
                            "token": token,
                            "message": (
                                f"Task {tid} consumes intra-plan contract token {token} produced by {prod_id}, "
                                f"but {tid}.depends_on does not transitively include {prod_id}."
                            ),
                        })
                elif len(peer_producers) > 1:
                    observations.append({
                        "code": "contract.ambiguous-token-producer",
                        "consumer_task_id": tid,
                        "token": token,
                        "producer_task_ids": peer_producers,
                        "message": f"Task {tid} consumes {token} produced by multiple tasks: {', '.join(peer_producers)}.",
                    })
                else:
                    observations.append({
                        "code": "contract.unmatched-advisory-token",
                        "task_id": tid,
                        "field": "consumes",
                        "token": token,
                        "prose_embedded": prose_embedded,
                        "message": (
                            f"Task {tid} interfaces.consumes cites {token} without an intra-plan producer; "
                            "reported as bounded observation only."
                        ),
                    })

    # 11. phase.barriers & plan.dependency_graph recognized refs vs unrecognized shapes
    bg_errors, bg_obs = _validate_barriers_and_dependency_graph(plan, phases, tasks)
    errors.extend(bg_errors)
    observations.extend(bg_obs)

    # 12. Uncovered implementation_flow action nodes and business_flow gaps (strictly advisory observations)
    if spec_is_flow and spec_data is not None:
        covered_nodes = {
            str(nid)
            for tdata in tasks.values()
            for nid in (tdata.get("source_node_ids") or [])
            if isinstance(nid, str)
        }
        parent_ids_with_children = {
            str(node["parent_id"])
            for node in impl_nodes_by_id.values()
            if isinstance(node.get("parent_id"), str) and node["parent_id"]
        }
        for nid in sorted(impl_nodes_by_id):
            node = impl_nodes_by_id[nid]
            if nid in covered_nodes:
                continue
            kind = node.get("kind")
            if kind == "group" or nid in parent_ids_with_children:
                continue
            observations.append({
                "code": "flow.uncovered-implementation-node",
                "node_id": nid,
                "title": str(node.get("title") or nid),
                "kind": str(kind or "action"),
                "message": f"implementation_flow node {nid} is not referenced by any task source_node_ids.",
            })
        covered_gap_ids = {
            str(gid)
            for nid in covered_nodes
            if nid in impl_nodes_by_id
            for gid in (impl_nodes_by_id[nid].get("gap_ids") or [])
            if isinstance(gid, str)
        }
        for gap in spec_data.get("business_flow", {}).get("gaps", []):
            if not isinstance(gap, Mapping) or not isinstance(gap.get("id"), str):
                continue
            gid = str(gap["id"])
            if gid not in covered_gap_ids:
                observations.append({
                    "code": "flow.uncovered-business-gap",
                    "gap_id": gid,
                    "kind": str(gap.get("kind") or ""),
                    "summary": str(gap.get("summary") or ""),
                    "message": f"business_flow gap {gid} is not covered by any task's implementation_flow nodes.",
                })

    valid = len(errors) == 0
    return {
        "plan_id": plan_id,
        "plan_status": plan_status,
        "status": "valid" if valid else "invalid",
        "valid": valid,
        "errors": errors,
        "observations": observations,
        "summary": {
            "phase_count": len(phases),
            "task_count": len(tasks),
            "error_count": len(errors),
            "observation_count": len(observations),
        },
    }


def cmd_validate_plan(args: argparse.Namespace) -> None:
    report = validate_plan(resolve_workspace_root(args), str(args.plan_id))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if not report["valid"]:
        raise SystemExit(1)


def _active_accepted_task_ids(root: Path, plan_id: str, valid_task_ids: set[str]) -> set[str]:
    """Read canonical active accepted-task-result records for plan_id strictly read-only."""
    anchors = {"workspace_root": root}
    catalog = load_catalog(CATALOG_PATH)
    policy = family_policy(catalog, "accepted-task-result")
    accepted: set[str] = set()
    for obs in _scan_candidates(CATALOG_PATH, policy, anchors, ["active"]):
        if "diagnostic" in obs:
            continue
        data = obs.get("data") or {}
        if str(data.get("plan_id") or "") != plan_id:
            continue
        tid = str(data.get("task_id") or "")
        if tid not in valid_task_ids:
            continue
        if data.get("unresolved_material_defects"):
            continue
        accepted.add(tid)
    return accepted


def compute_ready_wave(root: Path, plan_id: str) -> dict[str, Any]:
    """Compute advisory ready-wave scheduling observations via task_ownership._ready_wave."""
    resolved_root = root.expanduser().resolve()
    plan, _plan_path, phases, tasks, _task_paths, read_errors = _read_active_plan_tree_readonly(resolved_root, plan_id)
    if plan is None:
        raise SystemExit(read_errors[0]["message"] if read_errors else f"Active canonical root plan not found: {plan_id}")

    observations: list[dict[str, Any]] = []
    if read_errors:
        for err in read_errors:
            observations.append({
                "code": "ready_wave.plan_read_diagnostic",
                "message": err["message"],
            })
    plan_status = str(plan.get("status") or "")
    if plan_status != "verified":
        observations.append({
            "code": "ready_wave.draft_plan",
            "plan_status": plan_status,
            "message": f"Plan {plan_id} status is {plan_status}; qualify to verified before live execution.",
        })

    phase_ancestors, phase_dep_errors = _phase_ancestor_map(phases)
    for err in phase_dep_errors:
        observations.append({"code": "ready_wave.phase_dependency_diagnostic", "message": err["message"]})

    phase_order = {
        pid: (int(pdata.get("order") or 0), pid) for pid, pdata in phases.items()
    }
    ordered_task_ids = sorted(
        tasks,
        key=lambda tid: (
            phase_order.get(str(tasks[tid].get("phase_id") or ""), (999999, "")),
            int(tasks[tid].get("order") or 0),
            tid,
        ),
    )
    tasks_by_phase: dict[str, list[str]] = {}
    task_phases: dict[str, str] = {}
    for tid in ordered_task_ids:
        pid = str(tasks[tid].get("phase_id") or "")
        task_phases[tid] = pid
        tasks_by_phase.setdefault(pid, []).append(tid)

    # Extract barrier participant requirements for convergence_owner / blocked_tasks / releases_tasks
    barrier_info: dict[str, tuple[str, str, list[str]]] = {}
    for pid in sorted(phases):
        raw_barriers = phases[pid].get("barriers")
        if not isinstance(raw_barriers, list):
            continue
        for idx, barrier in enumerate(raw_barriers):
            if not isinstance(barrier, Mapping):
                continue
            barrier_id = str(barrier.get("id") or f"{pid}:barrier-{idx}")
            contract = str(barrier.get("common_contract") or barrier.get("contract") or barrier_id)
            participants: list[str] = []
            for pkey in ("participants", "barrier_participants", "task_ids", "tasks"):
                vals = barrier.get(pkey)
                if isinstance(vals, list):
                    for tid in vals:
                        if isinstance(tid, str) and tid in tasks and tid not in participants:
                            participants.append(tid)
            for pkey in ("after_phases", "requires_phases"):
                vals = barrier.get(pkey)
                if isinstance(vals, list):
                    for dep_pid in vals:
                        if isinstance(dep_pid, str):
                            for tid in tasks_by_phase.get(dep_pid, ()):
                                if tid not in participants:
                                    participants.append(tid)
            if not participants:
                continue
            targets: list[str] = []
            for tkey in ("convergence_owner", "owner_task_id", "task_id"):
                val = barrier.get(tkey)
                if isinstance(val, str) and val in tasks and val not in targets:
                    targets.append(val)
            for tkey in ("blocked_tasks", "releases_tasks"):
                vals = barrier.get(tkey)
                if isinstance(vals, list):
                    for tid in vals:
                        if isinstance(tid, str) and tid in tasks and tid not in targets:
                            targets.append(tid)
            for target_tid in targets:
                effective_participants = [p for p in participants if p != target_tid]
                if not effective_participants:
                    continue
                if target_tid in barrier_info:
                    prev_contract, prev_barrier, prev_parts = barrier_info[target_tid]
                    merged = list(dict.fromkeys([*prev_parts, *effective_participants]))
                    barrier_info[target_tid] = (prev_contract, prev_barrier, merged)
                else:
                    barrier_info[target_tid] = (contract, barrier_id, effective_participants)

    # Check live unreleased execution bindings to detect real shared-checkout conflicts
    active_workspace_by_task: dict[str, str] = {}
    for binding in _iter_task_bindings(resolved_root):
        if binding.get("plan_id") != plan_id:
            continue
        ownership = binding.get("ownership")
        if isinstance(ownership, Mapping) and ownership.get("state") == "released":
            continue
        btid = str(binding.get("task_id") or "")
        epath = str(binding.get("execution_path") or "").strip()
        if btid and epath:
            active_workspace_by_task[btid] = str(Path(epath).expanduser().resolve())

    accepted = _active_accepted_task_ids(resolved_root, plan_id, set(tasks))
    candidates: list[TaskCandidate] = []
    explicit_deps: dict[str, list[str]] = {}
    phase_dep_lists: dict[str, list[str]] = {
        pid: sorted(anc) for pid, anc in phase_ancestors.items()
    }
    valid_task_set = set(ordered_task_ids)

    for tid in ordered_task_ids:
        tdata = tasks[tid]
        own_phase = task_phases[tid]
        direct = [str(d) for d in (tdata.get("depends_on") or []) if str(d) in valid_task_set and str(d) != tid]
        explicit_deps[tid] = direct
        phase_inherited = [
            pt
            for dep_pid in sorted(phase_ancestors.get(own_phase, set()))
            for pt in tasks_by_phase.get(dep_pid, ())
            if pt != tid
        ]
        b_contract: str | None = None
        b_id: str | None = None
        b_parts: tuple[str, ...] = ()
        if tid in barrier_info:
            b_contract, b_id, parts_list = barrier_info[tid]
            b_parts = tuple(parts_list)
        effective_deps = tuple(dict.fromkeys([*direct, *phase_inherited, *b_parts]))
        try:
            write_scope = tuple(_task_write_paths(tdata))
        except OwnershipBlocker:
            write_scope = ()
        if not write_scope:
            observations.append({
                "code": "ready_wave.empty_write_scope",
                "task_id": tid,
                "message": f"Task {tid} has no valid write scope and is excluded from wave scheduling.",
            })
            continue
        exec_ws = active_workspace_by_task.get(tid, f"isolated:{tid}")
        candidates.append(
            TaskCandidate(
                task_id=tid,
                dependencies=effective_deps,
                write_scope=write_scope,
                execution_workspace=exec_ws,
                common_contract=b_contract,
                barrier=b_id,
                barrier_participants=b_parts,
            )
        )

    wave_obs = ready_wave_observations(
        candidates,
        completed=accepted,
        accepted_handoffs=accepted,
        explicit_dependencies=explicit_deps,
        phase_dependencies=phase_dep_lists,
        task_phases=task_phases,
    )
    ready_task_ids: list[str] = list(wave_obs["ready_task_ids"])
    ready_tasks = [
        {
            "task_id": tid,
            "phase_id": task_phases[tid],
            "order": int(tasks[tid].get("order") or 0),
            "write_scope": _task_write_paths(tasks[tid]),
            "repository_ids": list(tasks[tid].get("repository_ids") or []),
        }
        for tid in ready_task_ids
    ]
    return {
        "advisory": True,
        "plan_id": plan_id,
        "plan_status": plan_status,
        "ready_tasks": ready_tasks,
        "ready_task_ids": ready_task_ids,
        "accepted_tasks": list(wave_obs["accepted_tasks"]),
        "blocked_tasks": list(wave_obs["blocked_tasks"]),
        "write_scope_conflicts": list(wave_obs["write_scope_conflicts"]),
        "observations": observations,
    }


def cmd_ready_wave(args: argparse.Namespace) -> None:
    report = compute_ready_wave(resolve_workspace_root(args), str(args.plan_id))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))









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
        Path(args.content_file), PLAN_STRUCTURAL_INPUT_FIELDS, "Root plan"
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
    rows = [row for row in _index_rows(args, "root-plan") if row["id"] == args.id]
    if len(rows) != 1:
        raise SystemExit(f"Root plan not found at canonical location: {args.id}")
    row = rows[0]
    bindings = _family_bindings("root-plan", row)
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
        path = canonical_artifact_path(
            _plan_policy("root-plan"), _plan_anchors(args), identity=args.id,
            state="active", bindings=bindings,
        )
        static_plan_task_admission(root, path)
        report = validate_plan(root, str(args.id))
        if not report["valid"]:
            raise SystemExit(
                "plan review static-admission-blocked: "
                + "; ".join(item["message"] for item in report["errors"])
            )
    data["status"] = args.status
    data["last_updated"] = now_date()
    write_artifact(
        CATALOG_PATH, "root-plan", _plan_anchors(args), data, state="active",
        bindings=bindings,
    )
    print(args.id)


def _raise_finalization_partial(
    completed_operations: list[dict[str, str]],
    failed_operation: dict[str, str],
    error: BaseException,
) -> None:
    raise SystemExit(json.dumps({
        "status": "partial",
        "code": "WB_FINALIZATION_PARTIAL_EFFECT",
        "mutation_started": True,
        "completed_operations": completed_operations,
        "failed_operation": failed_operation,
        "error": str(error),
    }, ensure_ascii=False, sort_keys=True))


def _release_plan_bindings(
    control_root: Path,
    plan_id: str,
    bindings: list[dict[str, object]],
    completed_operations: list[dict[str, str]],
) -> dict[str, object]:
    """Release current task bindings whose ownership can truthfully terminate."""

    store = ManagedProvenanceStore(
        control_root / ".work-bundle/runtime/completion-provenance"
    )
    released: list[str] = []
    for binding in bindings:
        if binding.get("plan_id") != plan_id:
            continue
        clean_binding = {key: value for key, value in binding.items() if key != "_sync_binding_file"}
        ownership = clean_binding.get("ownership")
        assert isinstance(ownership, dict)
        state = str(ownership.get("state") or "")
        task_id = str(clean_binding.get("task_id") or "unknown")
        binding_id = str(ownership["binding_id"])
        if state == "released":
            if binding.get("_sync_binding_file"):
                persist_operation = {
                    "operation": "binding-file-persist",
                    "task_id": task_id,
                    "binding_id": binding_id,
                }
                try:
                    _persist_binding(clean_binding, control_root)
                except (Exception, SystemExit) as error:
                    _raise_finalization_partial(completed_operations, persist_operation, error)
                completed_operations.append(persist_operation)
            released.append(str(clean_binding.get("task_id") or ""))
            continue
        if store.path.is_file():
            try:
                reconciled_ownership, synced = reconcile_released_binding_ownership(store.root, ownership)
            except CompletionProvenanceError:
                reconciled_ownership, synced = None, False
            if synced and reconciled_ownership is not None:
                persist_operation = {
                    "operation": "binding-file-persist",
                    "task_id": task_id,
                    "binding_id": binding_id,
                }
                try:
                    _persist_binding({**clean_binding, "ownership": reconciled_ownership}, control_root)
                except (Exception, SystemExit) as error:
                    _raise_finalization_partial(completed_operations, persist_operation, error)
                completed_operations.append(persist_operation)
                released.append(task_id)
                continue
        release_operation = {
            "operation": "binding-release",
            "task_id": task_id,
            "binding_id": binding_id,
        }
        try:
            updated_ownership = release_completion_binding(
                store,
                binding_id,
                owner=str(ownership["original_owner"]),
            ).to_dict()
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed_operations, release_operation, error)
        completed_operations.append({
            "operation": "binding-provenance-release",
            "task_id": task_id,
            "binding_id": binding_id,
        })
        persist_operation = {
            "operation": "binding-file-persist",
            "task_id": task_id,
            "binding_id": binding_id,
        }
        try:
            _persist_binding({**clean_binding, "ownership": updated_ownership}, control_root)
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed_operations, persist_operation, error)
        completed_operations.append(persist_operation)
        released.append(task_id)
    return {"released": sorted(value for value in released if value)}


def cmd_write_phase(args: argparse.Namespace) -> None:
    if args.status != PLANNED_STATUS:
        raise SystemExit("Phase status must be planned; execution states require Stage 5")
    _require_plan_admission(args, str(args.plan_id))
    semantic = _semantic_yaml(
        Path(args.content_file), PHASE_STRUCTURAL_INPUT_FIELDS, "Phase"
    )
    plan = _require_draft_plan(args, str(args.plan_id))
    bindings = {"plan": args.plan_id}
    existing = _active_artifact_or_none(args, "phase", args.phase_id, bindings)
    today = now_date()
    data = {
        **retain_fields(existing, semantic),
        "artifact_type": "phase", "schema_version": 1,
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
        Path(args.content_file), TASK_STRUCTURAL_INPUT_FIELDS, "Task"
    )
    plan = _require_draft_plan(args, str(args.plan_id))
    bindings = {"plan": args.plan_id, "phase": args.phase_id}
    existing = _active_artifact_or_none(args, "task", args.task_id, bindings)
    if require_existing and existing is None:
        raise SystemExit(f"Task amendment requires an existing active task: {args.task_id}")
    today = now_date()
    data = {
        **retain_fields(existing, semantic),
        "artifact_type": "task", "schema_version": 4 if "source_node_ids" in semantic else 3,
        "id": args.task_id, "plan_id": args.plan_id, "phase_id": args.phase_id,
        "name": args.title, "status": PLANNED_STATUS,
        "date_created": _creation_date(existing or {}, today),
        "last_updated": today,
    }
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


def _is_uncleaned_integrated_worktree(state: dict[str, object]) -> bool:
    """Return whether state describes an owned after_integration worktree awaiting final cleanup."""
    return (
        state.get('owner') == 'work-bundle'
        and state.get('kind') == 'worktree'
        and state.get('cleanup_policy') == 'after_integration'
        and isinstance(state.get('working_integration'), dict)
        and state.get('cleanup_complete') is not True
    )


def _order_convergent_resources(candidates: list[dict[str, object]], ew) -> list[dict[str, object]]:
    """Order active resources first, then integrated resources descendant-before-ancestor per target."""
    non_integrated = [res for res in candidates if res['state'].get('lifecycle_status', 'active') != 'integrated']
    integrated = [res for res in candidates if res['state'].get('lifecycle_status', 'active') == 'integrated']
    if len(integrated) <= 1:
        return [*non_integrated, *integrated]
    remaining = list(integrated)
    ordered_integrated: list[dict[str, object]] = []
    while remaining:
        picked_idx = 0
        for idx, candidate in enumerate(remaining):
            c_target = candidate['target']
            c_head = str(candidate['args']['expected_source_head'])
            has_strict_descendant = any(
                other['target'] == c_target
                and str(other['args']['expected_source_head']) != c_head
                and ew._ancestor(c_target, c_head, str(other['args']['expected_source_head']))
                for j, other in enumerate(remaining)
                if j != idx
            )
            if not has_strict_descendant:
                picked_idx = idx
                break
        ordered_integrated.append(remaining.pop(picked_idx))
    return [*non_integrated, *ordered_integrated]


def _preflight_chained_target_merges(unintegrated_by_target: dict[str, list[dict[str, object]]], ew) -> None:
    """Simulate sequential refless merges per target repo before mutating any persistent branch ref."""
    env = dict(os.environ)
    for key, default in (
        ('GIT_AUTHOR_NAME', 'WorkBundle Preflight'),
        ('GIT_AUTHOR_EMAIL', 'workbundle-preflight@localhost'),
        ('GIT_COMMITTER_NAME', 'WorkBundle Preflight'),
        ('GIT_COMMITTER_EMAIL', 'workbundle-preflight@localhost'),
    ):
        if not env.get(key):
            env[key] = default
    for items in unintegrated_by_target.values():
        if len(items) < 2:
            continue
        target_repo = items[0]['target']
        sim_head = ew._git('-C', str(target_repo), 'rev-parse', 'HEAD')
        for resource in items:
            task_head = str(resource['args']['expected_source_head'])
            if ew._ancestor(target_repo, task_head, sim_head):
                continue
            mt = subprocess.run(
                ['git', '-C', str(target_repo), 'merge-tree', '--write-tree', sim_head, task_head],
                capture_output=True, text=True, check=False,
            )
            tree_oid = mt.stdout.splitlines()[0].strip() if mt.returncode == 0 and mt.stdout.strip() else ''
            if mt.returncode or not tree_oid:
                raise SystemExit(json.dumps({
                    'status': 'blocked',
                    'code': 'WB_EXECUTION_MERGE_PREFLIGHT_FAILED',
                    'task_id': resource['task_id'],
                    'execution_id': resource['binding']['execution_id'],
                    'repository_id': resource['binding']['repository_id'],
                    'git_exit_code': mt.returncode,
                }, sort_keys=True))
            ct = subprocess.run(
                ['git', '-C', str(target_repo), 'commit-tree', tree_oid, '-p', sim_head, '-p', task_head, '-m', 'preflight'],
                capture_output=True, text=True, check=False, env=env,
            )
            commit_oid = ct.stdout.strip()
            if ct.returncode or not commit_oid:
                raise SystemExit(json.dumps({
                    'status': 'blocked',
                    'code': 'WB_EXECUTION_MERGE_PREFLIGHT_FAILED',
                    'task_id': resource['task_id'],
                    'execution_id': resource['binding']['execution_id'],
                    'repository_id': resource['binding']['repository_id'],
                    'git_exit_code': ct.returncode,
                }, sort_keys=True))
            sim_head = commit_oid


def _integrate_plan_resources(
    root: Path, plan_id: str, review: dict[str, object], bindings: list[dict[str, object]],
    completed: list[dict[str, str]], outcomes: list[dict[str, object]],
    *, accepted_task_ids: set[str] | frozenset[str] | None = None,
) -> None:
    """Use only exact plan-bound execution resources and reviewed committed scope."""
    from execution_context import _execution_workspace_module, _load_task_binding_ownership, _verify_binding_provenance
    ew = _execution_workspace_module()
    if review.get('stage_outcome') == 'stopped':
        outcomes.extend({'task_id': binding.get('task_id'), 'status': 'retained', 'reason': 'stopped-disposition'}
                        for binding in bindings)
        return
    baselines = review.get('repository_finalization', {}).get('repositories', [])
    candidates: list[dict[str, object]] = []
    seen = set()
    for snapshot in bindings:
        task_id = str(snapshot.get('task_id') or '')
        if not snapshot.get('execution_id'):
            outcomes.append({'task_id': task_id, 'status': 'retained', 'reason': 'no-native-execution-resource'})
            continue
        binding = _load_task_binding_ownership(root, plan_id, task_id)
        if binding['ownership']['state'] == 'released':
            uncleaned_state = None
            try:
                loaded_rel = ew.load_state(
                    Path(binding['runtime_root']), binding['workspace_id'],
                    binding['execution_id'], binding['repository_id'],
                )
                rel_state = loaded_rel['execution_workspace_state']
                if _is_uncleaned_integrated_worktree(rel_state):
                    uncleaned_state = rel_state
            except ew.ExecutionWorkspaceError:
                uncleaned_state = None
            if uncleaned_state is None:
                outcomes.append({
                    'task_id': task_id,
                    'execution_id': binding['execution_id'],
                    'repository_id': binding['repository_id'],
                    'status': 'retained',
                    'reason': 'binding-already-released',
                })
                continue
            if not Path(binding['execution_path']).is_dir():
                outcomes.append({
                    'task_id': task_id,
                    'execution_id': binding['execution_id'],
                    'repository_id': binding['repository_id'],
                    'status': 'already-integrated',
                    'source_head': uncleaned_state['working_integration']['source_head'],
                    'target_ref': uncleaned_state['working_integration']['target_ref'],
                    '_binding': binding,
                })
                continue
        key = (binding['runtime_root'], binding['workspace_id'], binding['execution_id'], binding['repository_id'])
        if key in seen:
            continue
        seen.add(key)
        loaded = _verify_binding_provenance(binding)
        state, identity = loaded['execution_workspace_state'], loaded['git_identity']
        try:
            repository, local = ew._selected_repository(root, binding['workspace_id'], binding['repository_id'], with_binding=True)
        except ew.ExecutionWorkspaceError as error:
            raise SystemExit(json.dumps({'status': 'blocked', 'code': error.code, **error.result}, sort_keys=True)) from error
        target = Path(str(local.get('project_root') or '')).resolve()
        execution = Path(binding['execution_path']).resolve()
        if execution == target:
            outcomes.append({'task_id': task_id, 'execution_id': binding['execution_id'], 'status': 'retained',
                             'reason': 'persistent-in-place-execution'})
            continue
        source_head = ew._git('-C', str(execution), 'rev-parse', 'HEAD')
        accepted = []
        for baseline in baselines:
            if baseline.get('repository_id') != binding['repository_id']:
                continue
            baseline_root = Path(str(baseline.get('root') or '')).expanduser()
            if not baseline_root.is_dir() or baseline_root.is_symlink():
                continue
            baseline_root = baseline_root.resolve()
            common_proc = subprocess.run(
                ['git', '-C', str(baseline_root), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                capture_output=True, text=True, check=False,
            )
            if common_proc.returncode or not common_proc.stdout.strip():
                continue
            if Path(common_proc.stdout.strip()).resolve() == Path(identity['git_common_dir']).resolve() and ew._ancestor(
                    execution, source_head, str(baseline['head'])):
                accepted.append(baseline)
        if not accepted:
            raise SystemExit(f'Finalization requires committed scope containing exact bound execution: {task_id}')
        args = dict(workspace_root=root, source_repository=Path(identity['source_repository']),
                    target_repository=target, expected_source_head=source_head,
                    expected_target_head=ew._git('-C', str(target), 'rev-parse', 'HEAD'))
        previous = state.get('working_integration')
        has_previous = isinstance(previous, dict) and previous.get('source_head') == source_head
        if has_previous:
            args['expected_target_head'] = previous['target_head_before']
        candidates.append({
            'task_id': task_id, 'binding': binding, 'state': state, 'args': args,
            'target': target, 'has_previous': has_previous,
        })
    selected = _order_convergent_resources(candidates, ew)
    projected_heads_by_target: dict[str, list[str]] = {}
    unintegrated_by_target: dict[str, list[dict[str, object]]] = {}
    for resource in selected:
        binding, args = resource['binding'], resource['args']
        target_key = str(resource['target'])
        try:
            dry = ew.integrate_working(
                Path(binding['runtime_root']), binding['workspace_id'], binding['execution_id'],
                binding['repository_id'], **args,
                finalizing_plan_id=plan_id, accepted_task_ids=accepted_task_ids,
                projected_target_heads=tuple(projected_heads_by_target.get(target_key, ())),
                dry_run=True,
            )
        except ew.ExecutionWorkspaceError as error:
            raise SystemExit(json.dumps({'status': 'blocked', 'code': error.code, **error.result}, sort_keys=True)) from error
        if resource['state'].get('lifecycle_status', 'active') != 'integrated':
            projected_heads_by_target.setdefault(target_key, []).append(str(args['expected_source_head']))
        if dry.get('status') != 'already-integrated':
            unintegrated_by_target.setdefault(target_key, []).append(resource)
    _preflight_chained_target_merges(unintegrated_by_target, ew)
    own_target_tips = {}
    for resource in selected:
        binding, args = resource['binding'], dict(resource['args'])
        target_key = str(resource['target'])
        if target_key in own_target_tips and not resource['has_previous']:
            args['expected_target_head'] = own_target_tips[target_key]
        operation = {'operation': 'working-integration', 'task_id': resource['task_id'], 'execution_id': binding['execution_id']}
        try:
            result = ew.integrate_working(Path(binding['runtime_root']), binding['workspace_id'], binding['execution_id'],
                                          binding['repository_id'], **args,
                                          finalizing_plan_id=plan_id, accepted_task_ids=accepted_task_ids)
        except ew.ExecutionWorkspaceError as error:
            if completed or error.result.get('status') == 'partial':
                _raise_finalization_partial(completed, operation, json.dumps({'code': error.code, **error.result}, sort_keys=True))
            raise SystemExit(json.dumps({'status': 'blocked', 'code': error.code, **error.result}, sort_keys=True)) from error
        own_target_tips[target_key] = result['integrated_head']
        completed.append(operation)
        outcomes.append({'task_id': resource['task_id'], 'execution_id': binding['execution_id'],
                         'repository_id': binding['repository_id'], 'status': result['status'],
                         'source_head': result['source_head'], 'target_ref': result['target_ref'],
                         '_binding': binding})


def _cleanup_plan_resources(root: Path, outcomes: list[dict[str, object]], evidence: str) -> list[dict[str, object]]:
    """Cleanup follows successful canonical settlement/archive and binding release."""
    from execution_context import _execution_workspace_module
    ew = _execution_workspace_module()
    public = []
    for outcome in outcomes:
        entry = {key: value for key, value in outcome.items() if key != '_binding'}
        binding = outcome.get('_binding')
        if binding is None:
            public.append(entry)
            continue
        ids = (Path(binding['runtime_root']), binding['workspace_id'], binding['execution_id'], binding['repository_id'])
        try:
            loaded = ew.load_state(*ids)
            state = loaded['execution_workspace_state']
            if state['owner'] != 'work-bundle' or state['kind'] != 'worktree':
                entry['cleanup'] = {'status': 'retained', 'reason': 'execution-not-owned'}
            elif state['cleanup_policy'] != 'after_integration':
                entry['cleanup'] = {'status': 'retained', 'reason': 'manual-cleanup-policy'}
            else:
                ew.mark_terminal(*ids, lifecycle_status='integrated', evidence=evidence)
                entry['cleanup'] = ew.cleanup_owned(*ids)
        except ew.ExecutionWorkspaceError as error:
            entry['cleanup'] = {'status': error.result.get('status', 'retained'), 'reason': error.code, **error.result}
        public.append(entry)
    return public


def _additional_targets_for_source(workspace: Path, root: Path, chain: dict[str, object],
                                   roots: set[Path], unbound_tasks: set[str]) -> list[dict[str, object]] | None:
    """Resolve existing candidate commits only in the already-known Git stores."""
    records = [record['data'] for record in chain['review_records']
               if record['data'].get('scope') == 'integrated' or record['data'].get('task_id') in unbound_tasks]
    if (workspace / '.work-bundle/.git').exists():
        roots.add(workspace / '.work-bundle')
    selected = []
    for record in records:
        target = record.get('target')
        if not isinstance(target, dict):
            return None
        if record.get('task_id') in unbound_tasks:
            task = chain.get('tree', {}).get('tasks', {}).get(record['task_id'], {})
            paths = task.get('files', {}).get('write') if isinstance(task.get('files'), dict) else task.get('target_files')
            if not paths or not all(canonical_relative_path(path).startswith('.work-bundle/') for path in paths):
                return None
        matches = set()
        common_for_source = None
        common_for_control = None
        for candidate in roots:
            common = subprocess.run(['git', '-C', str(candidate), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                    capture_output=True, text=True, check=False)
            commit = str(target.get('base_commit') or '')
            probe = subprocess.run(['git', '-C', str(candidate), 'cat-file', '--batch-check=%(objecttype)'],
                                   input=(commit + '\n').encode(), capture_output=True, check=False)
            if common.returncode or probe.returncode or probe.stdout not in {b'commit\n', (commit + ' missing\n').encode()}:
                return None
            identity = Path(common.stdout.strip()).resolve()
            if candidate == root:
                common_for_source = identity
            if candidate == workspace / '.work-bundle':
                common_for_control = identity
            if probe.stdout == b'commit\n':
                matches.add(identity)
        if len(matches) != 1:
            return None
        if record.get('task_id') in unbound_tasks and matches != {common_for_control}:
            return None
        if common_for_source in matches:
            selected.append(target)
    return selected


def _verify_retained_in_place_source(
    workspace: Path, plan_id: str, baseline: dict[str, object], chain: dict[str, object],
) -> bool:
    """Admit unrelated dirt only with native permanent ownership and exact reviewed bytes."""
    from execution_context import (
        _execution_workspace_module, _load_task_binding_ownership,
        _verify_binding_provenance, build_implementation_review_candidate,
    )
    from review_runtime import _candidate_validator
    ew = _execution_workspace_module()
    root = Path(str(baseline['root'])).resolve()
    # Only the exact advice referenced by selected accepted results owns task bytes.
    reviews = []
    for accepted, _bindings in chain.get('accepted_records', []):
        reference = accepted['data'].get('implementation_review')
        if reference is None:
            continue
        matches = [record for record in chain['review_records']
                   if record['data'].get('id') == reference.get('id')
                   and record.get('digest') == reference.get('sha256')
                   and record['data'].get('scope') == 'task'
                   and record['data'].get('task_id') == accepted['data'].get('task_id')]
        if len(matches) != 1:
            return False
        reviews.append(matches[0])
    reviews.extend(record for record in chain['review_records'] if record['data'].get('scope') == 'integrated')
    chain = {**chain, 'review_records': reviews}
    bindings = [item for item in _iter_task_bindings(workspace) if item.get('plan_id') == plan_id]
    reviewed_tasks = {record['data'].get('task_id') for record in chain['review_records']
                      if record['data'].get('scope') == 'task'}
    unbound_tasks = reviewed_tasks - {item.get('task_id') for item in bindings}
    task_ids = set()
    roots = {root}
    for snapshot in bindings:
        binding = _load_task_binding_ownership(workspace, plan_id, str(snapshot['task_id']))
        if binding['ownership']['state'] == 'released':
            continue
        loaded = _verify_binding_provenance(binding)
        roots.add(Path(binding['execution_path']).resolve())
        if binding['repository_id'] != baseline['repository_id']:
            continue
        try:
            _repository, local = ew._selected_repository(
                workspace, binding['workspace_id'], binding['repository_id'], with_binding=True)
            common = ew._git('-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir')
        except ew.ExecutionWorkspaceError as error:
            raise SystemExit(f'Finalization in-place source identity is unavailable: {error.code}') from error
        if (root != Path(binding['execution_path']).resolve()
                or root != Path(str(local['project_root'])).resolve()
                or Path(common).resolve() != Path(str(local['git_common_dir'])).resolve()
                or Path(common).resolve() != Path(loaded['git_identity']['git_common_dir']).resolve()):
            return False
        task_ids.add(str(binding['task_id']))
    if not task_ids:
        return False
    task_targets = {record['data']['task_id']: record['data'].get('target') for record in reviews
                    if record['data'].get('scope') == 'task' and record['data'].get('task_id') in task_ids}
    targets = list(task_targets.values())
    integrated = _additional_targets_for_source(workspace, root, chain, roots, unbound_tasks)
    if integrated is None:
        return False
    targets.extend(integrated)
    if not targets or any(not isinstance(target, dict) or not target.get('manifest') for target in targets):
        return False  # Missing source-root evidence never becomes permission to guess.
    # Retain complete manifest integrity even when a descendant supplies current bytes.
    manifest_bytes = _candidate_validator()._manifest_bytes
    for target in targets:
        build_implementation_review_candidate(source_root=root, kind='worktree',
            changed_paths=[], base_commit=target['base_commit'])
        if hashlib.sha256(manifest_bytes(target['manifest'])).hexdigest() != target['sha256']:
            raise SystemExit('Finalization in-place review manifest digest mismatch')
    tasks = chain.get('tree', {}).get('tasks', {})
    ancestors = {task_id: _task_dependency_ancestors(tasks, task_id) for task_id in task_targets}
    try:
        prefix = root.relative_to(workspace.resolve()).as_posix() + '/'
    except ValueError:
        return False
    owners = {}
    declared_owners = {}
    declared_paths = {}
    owned_paths = set()
    for task_id, target in task_targets.items():
        task = tasks[task_id]
        files = task.get('files')
        declared = (files.get('write') if isinstance(files, dict) else None) or task.get('target_files', [])
        scope = {canonical_relative_path(path) for path in declared}
        source_scope = {path[len(prefix):] for path in scope if path.startswith(prefix)}
        declared_paths[task_id] = source_scope
        owned_paths.update(source_scope)
        for path in source_scope:
            declared_owners.setdefault(path, []).append(task_id)
        for item in target['manifest']:
            path = canonical_relative_path(item['path'])
            if prefix + path not in scope:
                raise SystemExit('Finalization in-place review path is outside declared task write scope')
            owners.setdefault(path, []).append(task_id)
    for task_owners in declared_owners.values():
        if any(left not in ancestors[right] and right not in ancestors[left]
               for index, left in enumerate(task_owners) for right in task_owners[index + 1:]):
            raise SystemExit('Finalization in-place reviewed source has unordered task overlap')
    current_owners = {}
    for path, task_owners in owners.items():
        current_owners[path] = next(owner for owner in task_owners
                                    if all(other == owner or other in ancestors[owner] for other in task_owners))
    covered_paths = {item['path'] for target in targets for item in target['manifest']}
    for task_id, paths in declared_paths.items():
        uncovered = sorted(paths - covered_paths)
        if not uncovered:
            continue
        # Omitted unchanged files need no manifest; later committed edits do.
        diff = subprocess.run(['git', '-C', str(root), '--literal-pathspecs', 'diff', '--quiet',
                               task_targets[task_id]['base_commit'], str(baseline['head']), '--', *uncovered],
                              capture_output=True, check=False)
        if diff.returncode:
            raise SystemExit('Finalization in-place declared source changed without accepted review evidence')
    # Unknown edits to selected owners' declared paths are not unrelated user dirt.
    if owned_paths:
        dirty = subprocess.run(['git', '-C', str(root), '--literal-pathspecs', 'status', '--porcelain',
                                '--untracked-files=all', '--', *sorted(owned_paths)], capture_output=True, check=False)
        if dirty.returncode or dirty.stdout:
            raise SystemExit('Finalization in-place owned source has worktree or staged conflicts')
    current_paths = {item['path'] for target in integrated for item in target['manifest']}
    for task_id, target in [*task_targets.items(), *((None, target) for target in integrated)]:
        entries = [item for item in target['manifest'] if task_id is None
                   or (item['path'] not in current_paths and current_owners[item['path']] == task_id)]
        if not entries:
            continue  # Exact accepted descendant/integrated coverage preserves historical advice.
        paths = [item['path'] for item in entries]
        observed = build_implementation_review_candidate(source_root=root, kind='worktree',
            changed_paths=paths, base_commit=target['base_commit'])
        if observed['manifest'] != entries or (entries == target['manifest'] and observed['sha256'] != target['sha256']):
            raise SystemExit('Finalization in-place reviewed source bytes changed')
        for cached in ([], ['--cached']):
            diff = subprocess.run(['git', '-C', str(root), '--literal-pathspecs', 'diff', '--quiet', *cached, 'HEAD', '--', *paths],
                                  capture_output=True, check=False)
            if diff.returncode:
                raise SystemExit('Finalization in-place reviewed source has worktree or staged conflicts')
        tracked = subprocess.run(['git', '-C', str(root), '--literal-pathspecs', 'ls-tree', '-z', 'HEAD', '--', *paths],
                                 capture_output=True, check=False)
        committed = {os.fsdecode(row.split(b'\t', 1)[1]) for row in tracked.stdout.split(b'\0') if row}
        if tracked.returncode or any((item['path'] in committed) != (item['state'] == 'present')
                                    for item in entries):
            raise SystemExit('Finalization in-place reviewed source is not committed')
    return True


def _repository_post_merge_baseline_matches(
    workspace: Path, plan_id: str, baseline: dict[str, object], current_head: str,
) -> bool:
    """Admit clean target HEAD shifts that exactly reflect recorded working integrations for this plan."""
    from execution_context import _execution_workspace_module
    ew = _execution_workspace_module()
    root_raw = Path(str(baseline.get('root') or '')).expanduser()
    if not root_raw.is_dir() or root_raw.is_symlink():
        return False
    root = root_raw.resolve()
    repo_id = str(baseline.get('repository_id') or '')
    ws_resolved = workspace.expanduser().resolve()
    matching: list[dict[str, object]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for binding in _iter_task_bindings(ws_resolved):
        if binding.get('plan_id') != plan_id or binding.get('repository_id') != repo_id or not binding.get('execution_id'):
            continue
        ids = (
            str(binding.get('runtime_root') or ''),
            str(binding.get('workspace_id') or ''),
            str(binding.get('execution_id') or ''),
            repo_id,
        )
        if ids in seen:
            continue
        seen.add(ids)
        try:
            loaded = ew.load_state(Path(ids[0]), ids[1], ids[2], ids[3])
        except ew.ExecutionWorkspaceError:
            continue
        integration = loaded['execution_workspace_state'].get('working_integration')
        if not isinstance(integration, dict):
            continue
        if (
            Path(str(integration.get('workspace_root') or '')).expanduser().resolve() == ws_resolved
            and Path(str(integration.get('target_path') or '')).expanduser().resolve() == root
        ):
            matching.append(integration)
    if not matching:
        return False
    try:
        actual = ew._git_identity(root, root)
    except ew.ExecutionWorkspaceError:
        return False
    base_head = str(baseline.get('head') or '')
    if not base_head or not ew._ancestor(root, base_head, current_head):
        return False
    integrated_heads = set()
    for integration in matching:
        if actual.get('branch_ref') != integration.get('target_ref'):
            return False
        source_head = str(integration.get('source_head') or '')
        integrated_head = str(integration.get('integrated_head') or '')
        if not source_head or not integrated_head:
            return False
        if not ew._ancestor(root, source_head, current_head) or not ew._ancestor(root, integrated_head, current_head):
            return False
        integrated_heads.add(integrated_head)
    return current_head in integrated_heads


def _pending_cleanup_outcomes(workspace: Path, plan_id: str) -> list[dict[str, object]]:
    """Collect integrated owned after_integration worktrees whose cleanup tombstone is not yet complete."""
    from execution_context import _execution_workspace_module
    ew = _execution_workspace_module()
    pending: list[dict[str, object]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for binding in _iter_task_bindings(workspace):
        if binding.get('plan_id') != plan_id or not binding.get('execution_id'):
            continue
        ids = (
            str(binding.get('runtime_root') or ''),
            str(binding.get('workspace_id') or ''),
            str(binding.get('execution_id') or ''),
            str(binding.get('repository_id') or ''),
        )
        if ids in seen:
            continue
        seen.add(ids)
        try:
            loaded = ew.load_state(Path(ids[0]), ids[1], ids[2], ids[3])
        except ew.ExecutionWorkspaceError:
            continue
        state = loaded['execution_workspace_state']
        if _is_uncleaned_integrated_worktree(state):
            integration = state['working_integration']
            pending.append({
                'task_id': str(binding.get('task_id') or ''),
                'execution_id': binding['execution_id'],
                'repository_id': binding['repository_id'],
                'status': 'already-integrated',
                'source_head': integration['source_head'],
                'target_ref': integration['target_ref'],
                '_binding': binding,
            })
    return pending


def _validate_finalization_baselines(
    workspace: Path, plan_id: str, data: dict[str, object], chain: dict[str, object],
) -> None:
    repository = data.get('repository_finalization')
    repositories = repository.get('repositories') if isinstance(repository, dict) else None
    if not isinstance(repositories, list) or not repositories:
        raise SystemExit('Final workflow review requires concrete repository baselines')
    for baseline in repositories:
        root = Path(str(baseline.get('root') or '')).expanduser().resolve()
        head = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=False)
        dirty = subprocess.run(['git', '-C', str(root), 'status', '--porcelain'], capture_output=True, text=True, check=False)
        current_head = head.stdout.strip()
        post_merge = (
            not head.returncode and not dirty.returncode and not dirty.stdout
            and current_head != baseline.get('head')
            and _repository_post_merge_baseline_matches(workspace, plan_id, baseline, current_head)
        )
        if head.returncode or dirty.returncode or (current_head != baseline.get('head') and not post_merge):
            raise SystemExit(f"Finalization repository baseline is not exact and clean: {baseline.get('repository_id')}")
        if dirty.stdout and not _verify_retained_in_place_source(workspace, plan_id, baseline, chain):
            raise SystemExit(f"Finalization repository baseline is not exact and clean: {baseline.get('repository_id')}")


def _pending_semantic_model_observation(anchors, data):
    disposition = data.get("semantic_model_disposition")
    if disposition is None and isinstance(data.get("specification_id"), str):
        try:
            from artifact_store import ArtifactError, artifact_locations, family_policy, load_catalog, read_artifact
            from specs import CATALOG_PATH, FAMILY as SPEC_FAMILY
            spec_id = str(data["specification_id"])
            for item in artifact_locations(
                family_policy(load_catalog(CATALOG_PATH), SPEC_FAMILY),
                anchors, identity=spec_id, states=["active", "archived"],
            ):
                if item["path"].is_file():
                    spec = read_artifact(CATALOG_PATH, SPEC_FAMILY, anchors, identity=spec_id, state=item["state"])
                    disposition = spec["data"].get("semantic_model_disposition")
                    break
        except (ArtifactError, SystemExit, OSError):
            disposition = None
    if not isinstance(disposition, dict) or disposition.get("disposition") != "required":
        return None
    observation = {
        "status": "pending",
        "disposition": "required",
        "message": "Semantic model reconciliation was marked required and not yet amended; reconcile via orch.py amend-semantic-model.",
    }
    if isinstance(disposition.get("model_id"), str) and disposition["model_id"]:
        observation["model_id"] = disposition["model_id"]
    return observation


def cmd_finalize_reviewed_plan(args: argparse.Namespace) -> None:
    """Integrate exact bound source, record canonical closure, and clean released owned resources."""

    from review_runtime import validate_final_workflow_chain, _reference

    anchors = _plan_anchors(args)
    review = _reference(args, "final-workflow-review", str(args.final_review_id), {"plan": str(args.plan_id)}, anchors=anchors)
    data = review["data"]
    all_plan_rows = _index_rows(args, "root-plan", anchors=anchors)
    plan_rows = [row for row in all_plan_rows if row.get("id") == args.plan_id]
    if len(plan_rows) != 1:
        raise SystemExit("Finalization requires one canonical plan identity")
    plan_row = plan_rows[0]
    plan_bindings = _family_bindings("root-plan", plan_row)
    plan_record = _reference(args, "root-plan", str(args.plan_id), plan_bindings, anchors=anchors)
    if data.get("specification_id") != plan_record["data"]["source_spec_id"]:
        raise SystemExit("Final workflow review specification binding mismatch")
    if plan_record["state"] == "archived" and review["state"] == "archived":
        # Historical closure is already recorded. Retention cannot requalify it
        # against later specification/source changes or retire that newer scope.
        result = _archive_plan_bundle(args, plan_record, archive_specification=False, anchors=anchors)
        pending = _pending_cleanup_outcomes(anchors['workspace_root'], str(args.plan_id))
        if pending:
            result['execution_resources'] = _cleanup_plan_resources(anchors['workspace_root'], pending,
                f"final-workflow-review:{args.final_review_id}")
        result["final_review_id"] = str(args.final_review_id)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return
    from outlines import specification_association, settle_reviewed_stage, require_archive_allowed
    association = specification_association(anchors["workspace_root"], str(data.get("specification_id") or ""))
    if association is not None:
        outcomes: list[dict[str, object]] = []
        grouped_accepted = frozenset(
            str(ref["task_id"]) for ref in data.get("accepted_results", [])
            if isinstance(ref, dict) and ref.get("task_id")
        )
        result = settle_reviewed_stage(args, association, review, before_release=lambda bindings, completed:
            _integrate_plan_resources(anchors['workspace_root'], str(args.plan_id), data, bindings, completed, outcomes,
                                      accepted_task_ids=grouped_accepted))
        pending = outcomes or _pending_cleanup_outcomes(anchors['workspace_root'], str(args.plan_id))
        if pending:
            result['execution_resources'] = _cleanup_plan_resources(anchors['workspace_root'], pending,
                f"final-workflow-review:{args.final_review_id}")
        semantic_observation = _pending_semantic_model_observation(anchors, data)
        if semantic_observation is not None:
            result["semantic_model_observation"] = semantic_observation
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return
    if data.get("verdict") != "accept" or data.get("archive_ready") is not True:
        raise SystemExit("Final workflow review does not authorize archive readiness")
    knowledge = data.get("knowledge_return")
    if not isinstance(knowledge, dict) or knowledge.get("status") not in {"completed", "not-needed"}:
        raise SystemExit("Final workflow review knowledge return is not closed")
    require_archive_allowed(anchors, "root-plan", plan_record["data"])
    chain = validate_final_workflow_chain(args, data, finalization=True, anchors=anchors)
    require_qualified_plan_and_spec(anchors["workspace_root"], str(args.plan_id), tree=chain["tree"])
    _validate_finalization_baselines(anchors['workspace_root'], str(args.plan_id), data, chain)

    standalone_accepted = frozenset(
        str(accepted["data"]["task_id"]) for accepted, _b in chain.get("accepted_records", [])
        if isinstance(accepted, dict) and isinstance(accepted.get("data"), dict) and accepted["data"].get("task_id")
    )
    outcomes: list[dict[str, object]] = []
    result = _archive_plan_bundle(args, plan_record, archive_specification=True, anchors=anchors,
        before_release=lambda bindings, completed: _integrate_plan_resources(
            anchors['workspace_root'], str(args.plan_id), data, bindings, completed, outcomes,
            accepted_task_ids=standalone_accepted))
    if outcomes:
        result['execution_resources'] = _cleanup_plan_resources(anchors['workspace_root'], outcomes,
            f"final-workflow-review:{args.final_review_id}")
    semantic_observation = _pending_semantic_model_observation(anchors, data)
    if semantic_observation is not None:
        result["semantic_model_observation"] = semantic_observation
    result["final_review_id"] = str(args.final_review_id)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def _archive_plan_bundle(
    args: argparse.Namespace, plan_record: dict[str, object], *, archive_specification: bool,
    anchors: dict[str, Path] | None = None, before_release=None,
) -> dict[str, object]:
    """Retain exact standalone members after the caller supplies closure scope."""
    from artifact_store import plan_descendants, transition_artifact
    from review_runtime import CURRENT_CATALOG, _reference
    from outlines import _located_record, require_archive_allowed

    plan_id = str(plan_record["data"]["id"])
    # set-plan-status identifies its target with --id, not --plan-id.
    args = argparse.Namespace(**{**vars(args), "plan_id": plan_id})
    anchors = _plan_anchors(args) if anchors is None else anchors
    plan_bindings = _family_bindings("root-plan", plan_record["data"])
    if plan_record["state"] != "archived":
        require_archive_allowed(anchors, "root-plan", plan_record["data"])
    workspace_root = anchors["workspace_root"]
    bindings = [binding for binding in _iter_task_bindings(workspace_root) if binding.get("plan_id") == args.plan_id]
    for binding in bindings:
        ownership = binding.get("ownership")
        try:
            validated_ownership = validate_ownership_shape(ownership) if isinstance(ownership, dict) else None
            if validated_ownership is not None and validated_ownership.get("state") != "released":
                store_root = workspace_root / ".work-bundle/runtime/completion-provenance"
                try:
                    validate_execution_binding_ownership(store_root, validated_ownership)
                except CompletionProvenanceError:
                    reconciled_ownership, synced = reconcile_released_binding_ownership(store_root, validated_ownership)
                    validated_ownership = reconciled_ownership
                    if synced:
                        binding["ownership"] = reconciled_ownership
                        binding["_sync_binding_file"] = True
        except CompletionProvenanceError as error:
            raise SystemExit("Finalization task binding ownership is invalid") from error
        if validated_ownership is None or validated_ownership.get("state") not in {"active", "releasable", "released"}:
            raise SystemExit("Finalization task binding cannot be safely released")
        if validated_ownership["state"] in {"active", "releasable"} and (
            validated_ownership.get("current_owner") != validated_ownership.get("original_owner")
            or validated_ownership.get("repair_owner") is not None
            or validated_ownership.get("rereview_owner") is not None
            or (
                validated_ownership["state"] == "releasable"
                and validated_ownership.get("releasable") is not True
            )
        ):
            raise SystemExit("Finalization task binding cannot be safely released")

    # Check every archive destination before the first mutation.
    transitions: list[tuple[Path, str, str, dict[str, str]]] = []
    transition_states: dict[tuple[str, str], str] = {}
    order = ("executor-result", "accepted-task-result", "implementation-review", "task", "phase")
    members = plan_descendants(CURRENT_CATALOG, anchors, {plan_id})
    for item in sorted(members, key=lambda item: (
        order.index(item["family"]) if item["family"] in order else len(order),
        str(item["data"]["id"]),
    )):
        key = (item["family"], str(item["data"]["id"]))
        transitions.append((CURRENT_CATALOG, key[0], key[1], item["bindings"]))
        transition_states[key] = item["state"]
    transitions.append((CATALOG_PATH, "root-plan", str(args.plan_id), plan_bindings))
    transition_states[("root-plan", str(args.plan_id))] = plan_record["state"]
    spec_id = str(plan_record["data"]["source_spec_id"])
    retained_specification = True
    if archive_specification:
        from task_plans import associated_task_plans, TERMINAL_STATUSES
        specification = _located_record(workspace_root, "specification", spec_id)
        if specification is None:
            raise SystemExit("Finalization source specification is unavailable")
        # Keep the ordinary active-consumer guard, including superseded records
        # that have not themselves been archived through their owner.
        retained_specification = any(
            row["id"] != args.plan_id and row["source_spec_id"] == spec_id
            and _reference(args, "root-plan", str(row["id"]), _family_bindings("root-plan", row), anchors=anchors)["state"] == "active"
            for row in _index_rows(args, "root-plan", anchors=anchors)
        )
        light_plans = associated_task_plans(workspace_root, spec_id, states=("active",))
        retained_specification = retained_specification or any(
            record["data"]["status"] not in TERMINAL_STATUSES for record in light_plans
        )
        if not retained_specification:
            for record in light_plans:
                transitions.append((CURRENT_CATALOG, "task-plan", record["data"]["id"],
                                    record["validated_bindings"]))
                transition_states[("task-plan", record["data"]["id"])] = record["state"]
            transitions.append((CURRENT_CATALOG, "specification", spec_id, {}))
            transition_states[("specification", spec_id)] = specification["state"]
    seen_transitions: set[tuple[str, str]] = set()
    for catalog, family, identity, bindings_for_item in transitions:
        transition_key = (family, identity)
        if transition_key in seen_transitions:
            raise SystemExit(f"Finalization contains a duplicate transition: {family}/{identity}")
        seen_transitions.add(transition_key)
        current_state = transition_states.get(transition_key, "active")
        if current_state == "archived":
            # Canonical membership reads already validated this retained record.
            continue
        policy = family_policy(load_catalog(catalog), family)
        if "archived" not in policy["lifecycle"]["transitions"].get(current_state, []):
            raise SystemExit(
                f"Finalization transition is not permitted: {family}/{identity} {current_state}->archived"
            )
        source = Path(read_artifact(catalog, family, anchors, identity=identity,
                                   state=current_state, bindings=bindings_for_item)["path"])
        if not source.is_file() or source.is_symlink():
            raise SystemExit(f"Finalization archive source is unavailable: {source}")
        try:
            source_record = read_artifact(
                catalog,
                family,
                anchors,
                identity=identity,
                state=current_state,
                bindings=bindings_for_item,
            )
            # The source specification follows this transaction's root plan;
            # other active consumers were checked above. Its ordinary guard
            # runs at the native transition after that plan has moved.
            if family != "specification":
                require_archive_allowed(anchors, family, source_record["data"])
        except (FileNotFoundError, SystemExit, ValueError) as error:
            raise SystemExit(
                f"Finalization archive source is invalid: {family}/{identity}"
            ) from error
        destination = canonical_artifact_path(
            policy, anchors,
            identity=identity, state="archived", bindings=bindings_for_item,
        )
        if destination.exists():
            raise SystemExit(f"Finalization archive destination already exists: {destination}")

    completed_operations: list[dict[str, str]] = []
    if before_release is not None:
        before_release(bindings, completed_operations)
    released = _release_plan_bindings(
        workspace_root,
        str(args.plan_id),
        bindings,
        completed_operations,
    )
    results = []
    for catalog, family, identity, bindings_for_item in transitions:
        if transition_states.get((family, identity)) == "archived":
            continue
        operation = {
            "operation": "artifact-transition",
            "family": family,
            "identity": identity,
        }
        try:
            results.append(transition_artifact(
                catalog, family, anchors, identity=identity,
                current_state=transition_states.get((family, identity), "active"),
                target_state="archived", bindings=bindings_for_item,
            ))
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed_operations, operation, error)
        completed_operations.append(operation)
    projected: set[tuple[Path, str]] = set()
    for catalog, family, _identity, _bindings_for_item in transitions:
        projection = (catalog.resolve(), family)
        if projection in projected:
            continue
        projected.add(projection)
        operation = {
            "operation": "index-rebuild",
            "family": family,
            "identity": _identity,
        }
        try:
            rebuild_index(catalog, family, anchors)
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed_operations, operation, error)
        completed_operations.append(operation)
    result = {
        "plan_id": str(args.plan_id),
        "archived": len(results), "released_tasks": released["released"],
    }
    if retained_specification:
        result["retained_specification"] = spec_id
    return result
