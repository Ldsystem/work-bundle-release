#!/usr/bin/env python3
"""Task execution bindings, workspace scope normalization, renewal, and force-retire recovery."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

from artifact_inputs import _as_list
from artifact_store import (
    atomic_write_bytes,
    canonical_artifact_path,
    family_policy,
    load_catalog,
    read_yaml_mapping,
)
from task_ownership import (
    OwnershipBlocker,
    _scopes_overlap,
    canonical_relative_path,
)


def _ec():
    import execution_context
    return execution_context


def _binding_path(control_root: Path, plan_id: str, task_id: str) -> Path:
    return control_root / ".work-bundle/runtime/execution" / plan_id / task_id / "execution-binding.json"


def _write_binding(path: Path, binding: dict[str, Any]) -> None:
    atomic_write_bytes(path, (json.dumps(binding, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _persist_binding(binding: dict[str, Any], control_root: Path) -> None:
    _write_binding(_binding_path(control_root, str(binding["plan_id"]), str(binding["task_id"])), binding)


def _read_binding_file(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise SystemExit("Task execution binding is missing harness provenance")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit("Task execution binding provenance is invalid") from error
    if not isinstance(document, dict):
        raise SystemExit("Task execution binding provenance is invalid")
    return document


def task_binding_started_at(control_root: Path, plan_id: str, task_id: str) -> str | None:
    """Observe creation of the exact current binding without rebuilding history."""
    ec = _ec()
    try:
        binding = _read_binding_file(_binding_path(control_root.expanduser().resolve(), plan_id, task_id))
        if binding.get("plan_id") != plan_id or binding.get("task_id") != task_id:
            return None
        ownership = binding.get("ownership")
        if not isinstance(ownership, dict) or not ec._completion_provenance_module().matches_execution_binding_id(
            ownership.get("binding_id"),
            plan_id=plan_id,
            task_id=task_id,
            execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
        ):
            return None
        history = ownership.get("history")
        if not isinstance(history, list) or not history or not isinstance(history[0], dict):
            return None
        creation = history[0]
        if creation.get("from") != "active" or creation.get("to") != "active" or creation.get("owner") != task_id:
            return None
        timestamp = creation.get("timestamp")
        if not isinstance(timestamp, str) or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z", timestamp
        ) is None:
            return None
        ec._completion_provenance_module()._utc(timestamp, "binding creation timestamp")
        return timestamp
    except (OSError, SystemExit, ValueError, TypeError):
        return None


def _iter_task_bindings(control_root: Path) -> list[dict[str, Any]]:
    root = control_root / ".work-bundle/runtime/execution"
    if not root.is_dir():
        return []
    bindings: list[dict[str, Any]] = []
    for path in sorted(root.glob("*/*/execution-binding.json")):
        if path.is_file() and not path.is_symlink():
            bindings.append(_read_binding_file(path))
    return bindings


def _is_accepted_serial_predecessor(
    control_root: Path, binding: dict[str, Any], other: dict[str, Any],
) -> bool:
    """Observe compact acceptance; never release or rewrite retained ownership.

    Controllers stop executors before serial dispatch. Retained lifecycle
    ownership is not itself evidence that a completed executor is still running.
    """
    from review_identity import task_authority_identity_is_current, load_canonical_plan_tree

    ec = _ec()
    if any(other.get(key) != binding.get(key) for key in ("plan_id", "workspace_id", "repository_id")):
        return False
    plan_id, task_id = str(other["plan_id"]), str(other["task_id"])
    try:
        retained = _load_task_binding_ownership(control_root, plan_id, task_id)
        owner = retained["ownership"]
        if (owner["state"] not in {"active", "releasable"}
                or owner["original_owner"] != task_id or owner["current_owner"] != task_id
                or owner["repair_owner"] is not None or owner["rereview_owner"] is not None):
            return False
        ec._verify_binding_provenance(retained)
        tree = load_canonical_plan_tree(control_root, plan_id, state="active")
        tasks = tree["tasks"]
        ancestors: set[str] = set()
        pending = list(tasks[str(binding["task_id"])].get("depends_on") or [])
        while pending:
            dependency = str(pending.pop())
            if dependency not in ancestors:
                ancestors.add(dependency)
                pending.extend(tasks[dependency].get("depends_on") or [])
        if task_id not in ancestors:
            return False
        anchors, bindings = {"workspace_root": control_root}, {"plan": plan_id, "task": task_id}
        policy = family_policy(load_catalog(ec.PLAN_CATALOG), "accepted-task-result")
        directory = canonical_artifact_path(
            policy, anchors, identity="accepted-probe",
            state="active", bindings=bindings,
        ).parent
        records = []
        for path in directory.glob("*.accepted-task-result.yaml"):
            identity = str(read_yaml_mapping(path).get("id") or "")
            record = ec.read_artifact(
                ec.PLAN_CATALOG, "accepted-task-result", anchors,
                identity=identity, state="active", bindings=bindings,
            )
            if Path(record["path"]) != path:
                return False
            records.append(record["data"])
        if len(records) != 1:
            return False
        accepted = records[0]
        current_authority = task_authority_identity_is_current(
            control_root, plan_id, task_id, accepted.get("authority_identity"),
        )
        if (accepted.get("unresolved_material_defects")
                or not accepted.get("started_at")
                or accepted["started_at"] != task_binding_started_at(control_root, plan_id, task_id)):
            return False
        provenance = ec._completion_provenance_module()
        if provenance._utc(accepted.get("accepted_at"), "acceptance time") < provenance._utc(
                owner["history"][-1]["timestamp"], "ownership time"):
            return False
    except (OSError, SystemExit, ValueError, KeyError, TypeError):
        return False
    if not current_authority:
        raise SystemExit(
            "workspace-blocked: accepted predecessor authority is stale or unverifiable; "
            "historical acceptance is retained. The controller assesses current governing scope; "
            "this is not a concurrent-writer finding."
        )
    return True


def _assert_no_overlapping_mutating_siblings(control_root: Path, binding: dict[str, Any]) -> None:
    ec = _ec()
    execution_path = Path(str(binding.get("execution_path") or "")).resolve()
    for other in _iter_task_bindings(control_root):
        if other.get("plan_id") == binding.get("plan_id") and other.get("task_id") == binding.get("task_id"):
            continue
        other_path = Path(str(other.get("execution_path") or "")).resolve()
        if other_path != execution_path:
            continue
        if isinstance(other.get("ownership"), dict) and other["ownership"].get("state") == "released":
            ec._completion_provenance_module().validate_execution_binding_ownership(
                control_root / ".work-bundle/runtime/completion-provenance", other["ownership"],
            )
            continue
        if other.get("mutating") is True and not _is_accepted_serial_predecessor(control_root, binding, other):
            raise SystemExit(
                "workspace-blocked: mutating sibling tasks on the same execution path must isolate via prepare_worktree or serialize"
            )


def _verify_binding_provenance(binding: dict[str, Any]) -> dict[str, Any]:
    ew = _ec()._execution_workspace_module()
    runtime_root = Path(str(binding.get("runtime_root") or ""))
    try:
        loaded = ew.load_state(
            runtime_root,
            str(binding.get("workspace_id") or ""),
            str(binding.get("execution_id") or ""),
            str(binding.get("repository_id") or ""),
        )
        status = ew.workspace_status(
            runtime_root,
            str(binding.get("workspace_id") or ""),
            str(binding.get("execution_id") or ""),
            str(binding.get("repository_id") or ""),
        )
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(f"Task execution binding provenance is stale: {error.code}") from error
    if status.get("status") != "active":
        raise SystemExit("Task execution binding provenance is stale or mismatched")
    state = loaded.get("execution_workspace_state") if isinstance(loaded.get("execution_workspace_state"), dict) else {}
    identity = loaded.get("git_identity") if isinstance(loaded.get("git_identity"), dict) else {}
    expected_path = Path(str(binding.get("execution_path") or "")).resolve()
    actual_path = Path(str(state.get("path") or "")).resolve()
    if expected_path != actual_path:
        raise SystemExit("Task execution binding path does not match execution-workspace provenance")
    stored_identity = binding.get("git_identity") if isinstance(binding.get("git_identity"), dict) else {}
    for key in ("source_repository", "git_common_dir", "git_dir", "branch_ref"):
        if stored_identity.get(key) != identity.get(key):
            raise SystemExit("Task execution binding Git provenance mismatch")
    return loaded


def _portable_workspace_members(root: Path) -> list[dict[str, str]]:
    """Read declared source_repositories from portable .work-bundle/project.yaml only."""
    ec = _ec()
    metadata_path = root / ".work-bundle/project.yaml"
    if not metadata_path.is_file():
        return []
    try:
        metadata = ec._loaded_core._infrastructure.load_workspace_metadata(root)
    except ec._loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error
    members: list[dict[str, str]] = []
    for item in metadata.get("source_repositories", []):
        if not isinstance(item, Mapping):
            continue
        rid = str(item.get("id") or "").strip()
        if not rid:
            continue
        wb = item.get("workspace_binding")
        member_name = (
            str(wb.get("name") or "").strip()
            if isinstance(wb, Mapping)
            else ""
        ) or rid
        members.append({"id": rid, "member_name": member_name})
    return members


def _members_from_resolved_targets(
    control_root: Path, targets: Iterable[Mapping[str, Any]] | None
) -> list[dict[str, str]]:
    members: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in targets or ():
        if not isinstance(row, Mapping):
            continue
        meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        rid = str(meta.get("id") or "").strip()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        wb = meta.get("workspace_binding")
        member_name = (
            str(wb.get("name") or "").strip() if isinstance(wb, Mapping) else ""
        )
        if not member_name and row.get("path"):
            try:
                resolved_row = Path(str(row["path"])).resolve()
                if resolved_row != control_root and resolved_row.is_relative_to(control_root):
                    member_name = resolved_row.relative_to(control_root).as_posix()
            except OSError:
                pass
        members.append({"id": rid, "member_name": member_name or rid})
    return members


def _source_member_prefixes(
    control_root: Path,
    selected_source: Path,
    repository_id: str | None,
    *,
    resolved_targets: Iterable[Mapping[str, Any]] | None = None,
) -> tuple[list[str], set[str]]:
    """Return ordered member prefixes for selected_source plus other member prefixes."""
    resolved_control = control_root.expanduser().resolve()
    resolved_source = selected_source.expanduser().resolve()
    try:
        members = _portable_workspace_members(resolved_control)
    except SystemExit:
        if resolved_targets is None:
            raise
        members = _members_from_resolved_targets(resolved_control, resolved_targets)
    if not members and resolved_targets:
        members = _members_from_resolved_targets(resolved_control, resolved_targets)
    selected_prefixes: list[str] = []

    def _add_prefix(candidate: str | None) -> None:
        if not candidate:
            return
        cleaned = candidate.strip().strip("/")
        if cleaned and cleaned != "." and cleaned not in selected_prefixes:
            selected_prefixes.append(cleaned)

    if resolved_source != resolved_control:
        if resolved_source.is_relative_to(resolved_control):
            _add_prefix(resolved_source.relative_to(resolved_control).as_posix())
        if repository_id:
            for member in members:
                if member["id"] == repository_id:
                    _add_prefix(member["member_name"])
                    _add_prefix(member["id"])
            _add_prefix(repository_id)
    other_prefixes: set[str] = set()
    selected_set = set(selected_prefixes)
    for member in members:
        if repository_id and member["id"] == repository_id:
            continue
        for token in (member["member_name"], member["id"]):
            if token and token not in selected_set:
                other_prefixes.add(token)
    return selected_prefixes, other_prefixes


def _normalize_bound_path(
    raw_path: str,
    *,
    selected_prefixes: list[str],
    other_member_prefixes: set[str],
    allow_tree_pattern: bool = False,
    allow_cross_repo: bool = False,
) -> str:
    canonical = canonical_relative_path(raw_path, allow_tree_pattern=allow_tree_pattern)
    is_tree = allow_tree_pattern and canonical.endswith("/**")
    base = canonical[:-3] if is_tree else canonical
    for prefix in selected_prefixes:
        if base == prefix:
            if allow_cross_repo:
                return canonical
            raise OwnershipBlocker("workspace-blocked", "scope path names repository root")
        if base.startswith(prefix + "/"):
            inner = base[len(prefix) + 1:]
            return f"{inner}/**" if is_tree else inner
    first = PurePosixPath(base).parts[0] if PurePosixPath(base).parts else ""
    if first in other_member_prefixes or first == ".work-bundle":
        if allow_cross_repo:
            return canonical
        raise OwnershipBlocker("workspace-blocked", f"scope path escapes selected repository: {raw_path}")
    return canonical


def _normalize_scope_paths_for_source(
    paths: Iterable[str],
    *,
    selected_prefixes: list[str],
    other_member_prefixes: set[str],
    allow_tree_pattern: bool = False,
    allow_cross_repo: bool = False,
    label: str = "scope",
) -> list[str]:
    normalized: list[str] = []
    for raw in paths:
        try:
            item = _normalize_bound_path(
                str(raw),
                selected_prefixes=selected_prefixes,
                other_member_prefixes=other_member_prefixes,
                allow_tree_pattern=allow_tree_pattern,
                allow_cross_repo=allow_cross_repo,
            )
        except OwnershipBlocker as error:
            raise SystemExit(f"Task {label} is invalid for selected repository: {error.reason}") from error
        if item not in normalized:
            normalized.append(item)
    return normalized


def create_or_load_task_execution_binding(
    *,
    control_root: Path,
    plan_id: str,
    task_id: str,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    runtime_root: Path,
    write_scope: list[str] | None = None,
    forbidden_scope: list[str] | None = None,
    phase_id: str | None = None,
) -> dict[str, Any]:
    """Capture runtime provenance once; approved scope lives in the current task.

    Reuse preserves initial scope snapshots and baseline, not a second authority
    over an active same-owner task's subsequently qualified amendment.
    """
    ec = _ec()
    control_root = control_root.expanduser().resolve()
    runtime_root = runtime_root.expanduser().resolve()
    try:
        raw_write_scope = [canonical_relative_path(path) for path in (write_scope or [])]
        raw_forbidden_scope = [
            canonical_relative_path(path, allow_tree_pattern=True)
            for path in (forbidden_scope or [])
        ]
    except OwnershipBlocker as error:
        raise SystemExit(f"Task execution binding scope is unsafe: {error.reason}") from error
    if phase_id is not None and (not isinstance(phase_id, str) or not ec.SAFE_ID_RE.fullmatch(phase_id)):
        raise SystemExit("Task execution binding phase_id is invalid")
    plan_path, _ = ec._find_plan(control_root, plan_id)
    plan = ec.read_structured_artifact(plan_path)
    if str(plan.get("status") or "").lower() != "verified":
        raise SystemExit("Task execution binding requires a verified canonical plan")
    targets: list[dict[str, Any]] = []
    canonical_phase_id: str | None = None
    task_paths = list((plan_path.parent / plan_id).glob(f"*/{task_id}.task.yaml"))
    if (control_root / ".work-bundle/project.yaml").is_file():
        from repository_preflight import resolve_target_repositories

        if len(task_paths) != 1:
            raise SystemExit("Task execution binding requires one canonical task")
        task = read_yaml_mapping(task_paths[0])
        if task.get("id") != task_id or task.get("plan_id") != plan_id or task.get("phase_id") != task_paths[0].parent.name:
            raise SystemExit("Task execution binding canonical task identity mismatch")
        canonical_phase_id = str(task["phase_id"])
        files = task.get("files") if isinstance(task.get("files"), dict) else {}
        if not (_as_list(files.get("write")) or _as_list(task.get("target_files"))):
            raise SystemExit("Task execution binding requires a canonical write target")
        targets = resolve_target_repositories(control_root, task_files=[task_paths[0]])
        write_members = {
            str(row["metadata"]["id"])
            for row in targets
            if row["source"] == "task-write-scope" and isinstance(row.get("metadata"), dict)
        }
        if write_members != {repository_id}:
            raise SystemExit("Task execution binding repository mismatch with canonical write target")
    elif len(task_paths) == 1:
        task = read_yaml_mapping(task_paths[0])
        if isinstance(task.get("phase_id"), str) and ec.SAFE_ID_RE.fullmatch(task["phase_id"]):
            canonical_phase_id = str(task["phase_id"])
    resolved_phase_id = phase_id if phase_id is not None else canonical_phase_id
    if phase_id is not None and canonical_phase_id is not None and phase_id != canonical_phase_id:
        raise SystemExit("Task execution binding phase_id mismatch with canonical task")
    path = _binding_path(control_root, plan_id, task_id)
    if path.exists():
        binding = load_task_execution_binding(control_root, plan_id, task_id)
        for field, value in (
            ("workspace_id", workspace_id),
            ("execution_id", execution_id),
            ("repository_id", repository_id),
        ):
            if str(binding.get(field) or "") != str(value):
                raise SystemExit(f"Task execution binding {field} mismatch")
        if phase_id is not None and binding.get("phase_id") not in (None, phase_id):
            raise SystemExit("Task execution binding phase_id mismatch")
        if Path(str(binding.get("runtime_root") or "")).resolve() != runtime_root:
            raise SystemExit("Task execution binding runtime root mismatch")
        ec._verify_binding_provenance(binding)
        _assert_no_overlapping_mutating_siblings(control_root, binding)
        return binding
    loaded = ec._execution_workspace_module().load_state(runtime_root, workspace_id, execution_id, repository_id)
    state = loaded["execution_workspace_state"]
    identity = loaded["git_identity"]
    source = Path(str(identity["source_repository"])).resolve()
    selected: list[dict[str, Any]] = []
    if (control_root / ".work-bundle/project.yaml").is_file():
        selected = [row for row in targets if isinstance(row.get("metadata"), dict)
                    and row["metadata"].get("id") == repository_id]
        if selected:
            source = Path(str(selected[0]["path"])).resolve()
        common = subprocess.run(["git", "-C", str(source), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, check=False)
        if common.returncode or Path(common.stdout.strip()).resolve() != Path(str(identity["git_common_dir"])).resolve():
            raise SystemExit("Task execution binding source Git identity does not match the selected repository")
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, source, repository_id, resolved_targets=targets
    )
    canonical_write_scope = _normalize_scope_paths_for_source(
        raw_write_scope,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="execution binding write scope",
    )
    canonical_forbidden_scope = _normalize_scope_paths_for_source(
        raw_forbidden_scope,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="execution binding forbidden scope",
    )
    repository = selected[0]["metadata"] if (control_root / ".work-bundle/project.yaml").is_file() and selected else None
    ew = ec._execution_workspace_module()
    try:
        ew._require_working_branch(str(state["branch"]), repository)
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(error.code) from error
    source_spec = ec.read_artifact(
        ec.PLAN_CATALOG, "specification", {"workspace_root": control_root},
        identity=str(plan["source_spec_id"]), state="active",
    )["data"]
    required = any((authority.get("execution_workspace") or {}).get("isolation") == "required"
                   for authority in (source_spec, plan))
    if required:
        actual = Path(str(state["path"])).resolve()
        branch = subprocess.run(["git", "-C", str(source), "symbolic-ref", "-q", "HEAD"],
                                capture_output=True, text=True, check=False)
        if actual == source or branch.returncode != 0 or not identity.get("branch_ref") or identity["branch_ref"] == branch.stdout.strip():
            raise SystemExit("Task policy requires an isolated execution checkout and branch, not the permanent source member")
    target_kind = "isolated_worktree" if state.get("kind") == "worktree" else "git_backed"
    binding: dict[str, Any] = {
        "plan_id": plan_id,
        "task_id": task_id,
        **({"phase_id": resolved_phase_id} if resolved_phase_id is not None else {}),
        "control_root": str(control_root),
        "workspace_id": workspace_id,
        "execution_id": execution_id,
        "repository_id": repository_id,
        "runtime_root": str(runtime_root),
        "execution_path": str(Path(str(state["path"])).resolve()),
        "state_path": loaded["state_path"],
        "git_identity": identity,
        "write_scope": canonical_write_scope,
        "forbidden_scope": canonical_forbidden_scope,
        "mutating": True,
        "baseline": None,
    }
    ec._verify_binding_provenance(binding)
    _assert_no_overlapping_mutating_siblings(control_root, binding)
    provenance = ec._completion_provenance_module()
    store_root = control_root / ".work-bundle/runtime/completion-provenance"
    binding["ownership"] = provenance.execution_binding_ownership(
        store_root, binding_id=provenance.execution_binding_id(plan_id, task_id, execution_id),
        target_kind=target_kind, owner=task_id,
    )
    try:
        ec._persist_binding(binding, control_root)
    except (Exception, SystemExit) as error:
        try:
            provenance.discard_uninstalled_execution_binding_registration(
                store_root, ownership=binding["ownership"], owner=task_id,
                target_kind=target_kind, binding_path=path,
            )
        except (Exception, SystemExit) as rollback_error:
            raise SystemExit(json.dumps({
                "status": "partial", "code": "WB_BINDING_CREATION_PARTIAL_EFFECT",
                "plan_id": plan_id, "task_id": task_id, "execution_id": execution_id,
                "completed_operations": ["execution-binding-ownership"],
                "binding_path_present": path.exists() or path.is_symlink(),
                "error": str(error), "rollback_refusal": str(rollback_error),
            }, sort_keys=True)) from error
        raise
    return binding


def _load_task_binding_ownership(control_root: Path, plan_id: str, task_id: str) -> dict[str, Any]:
    """Read current ownership without depending on a released execution's workspace."""
    ec = _ec()
    binding = _read_binding_file(_binding_path(control_root.expanduser().resolve(), plan_id, task_id))
    if "ownership" not in binding:
        raise SystemExit("Task execution binding ownership is invalid")
    required = {
        "plan_id",
        "task_id",
        "workspace_id",
        "execution_id",
        "repository_id",
        "runtime_root",
        "execution_path",
        "state_path",
        "git_identity",
        "ownership",
    }
    if not required.issubset(binding):
        raise SystemExit("Task execution binding provenance is invalid")
    if binding.get("plan_id") != plan_id or binding.get("task_id") != task_id:
        raise SystemExit("Task execution binding identity mismatch")
    provenance = ec._completion_provenance_module()
    try:
        ownership, reconciled = provenance.reconcile_released_binding_ownership(
            control_root.expanduser().resolve() / ".work-bundle/runtime/completion-provenance",
            binding["ownership"],
        )
    except (KeyError, TypeError, provenance.CompletionProvenanceError) as error:
        raise SystemExit("Task execution binding ownership is invalid") from error
    if not provenance.matches_execution_binding_id(
        ownership.get("binding_id"),
        plan_id=plan_id,
        task_id=task_id,
        execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
    ):
        raise SystemExit("Task execution binding ownership identity mismatch")
    if reconciled:
        return {**binding, "ownership": ownership}
    return binding


def load_task_execution_binding(control_root: Path, plan_id: str, task_id: str) -> dict[str, Any]:
    binding = _load_task_binding_ownership(control_root, plan_id, task_id)
    if binding["ownership"]["state"] == "released":
        raise SystemExit("Task execution binding is released; explicit renewal is required")
    _ec()._verify_binding_provenance(binding)
    return binding


def force_retire_task_binding(
    *,
    control_root: Path,
    plan_id: str,
    task_id: str,
    controller_authorized: bool,
    reason: str,
    controller_owner: str = "controller",
) -> dict[str, Any]:
    """Controller-authorized force-retire syncing completion-provenance-v1.json and execution-binding.json."""
    ec = _ec()
    if controller_authorized is not True:
        raise SystemExit("Task binding force-retire requires explicit controller authorization")
    cleaned_reason = str(reason or "").strip()
    if not cleaned_reason:
        raise SystemExit("Task binding force-retire requires a non-empty reason")
    if not isinstance(plan_id, str) or not ec.SAFE_ID_RE.fullmatch(plan_id):
        raise SystemExit("Task binding force-retire plan_id is invalid")
    if not isinstance(task_id, str) or not ec.SAFE_ID_RE.fullmatch(task_id):
        raise SystemExit("Task binding force-retire task_id is invalid")
    provenance = ec._completion_provenance_module()
    try:
        provenance._identifier(controller_owner, "controller_owner")
    except provenance.CompletionProvenanceError as error:
        raise SystemExit(f"Task binding force-retire controller_owner is invalid: {error}") from error

    resolved_root = control_root.expanduser().resolve()
    binding_file = _binding_path(resolved_root, plan_id, task_id)
    binding = _read_binding_file(binding_file)
    if binding.get("plan_id") != plan_id or binding.get("task_id") != task_id:
        raise SystemExit("Task execution binding identity mismatch")
    try:
        ownership = provenance.validate_ownership_shape(binding.get("ownership"))
    except (KeyError, TypeError, provenance.CompletionProvenanceError) as error:
        raise SystemExit("Task execution binding ownership is invalid") from error
    binding_id = str(ownership["binding_id"])
    if not provenance.matches_execution_binding_id(
        binding_id,
        plan_id=plan_id,
        task_id=task_id,
        execution_id=binding.get("execution_id") if isinstance(binding.get("execution_id"), str) else None,
    ):
        raise SystemExit("Task execution binding ownership identity mismatch")

    store_root = resolved_root / ".work-bundle/runtime/completion-provenance"
    store = provenance.ManagedProvenanceStore(store_root)
    try:
        stored = provenance._load_failure_ownership(store, binding_id)
    except provenance.CompletionProvenanceError as error:
        raise SystemExit(f"Task binding force-retire provenance unavailable: {error}") from error
    stored_dict = stored.to_dict()
    split_brain_released = (
        stored_dict["binding_id"] == ownership["binding_id"]
        and stored_dict["target_kind"] == ownership["target_kind"]
        and stored_dict["original_owner"] == ownership["original_owner"]
        and stored_dict["state"] == "released"
        and stored_dict["releasable"] is True
        and stored_dict["current_owner"] == stored_dict["original_owner"]
        and stored_dict["repair_owner"] is None
        and stored_dict["rereview_owner"] is None
        and len(stored_dict["history"]) > len(ownership["history"])
        and stored_dict["history"][:len(ownership["history"])] == ownership["history"]
    )
    if stored_dict != ownership and not split_brain_released:
        raise SystemExit("Task execution binding ownership does not match managed provenance store")

    try:
        retired = provenance.force_retire_completion_binding(
            store,
            binding_id,
            controller_owner=controller_owner,
            reason=cleaned_reason,
        )
    except provenance.CompletionProvenanceError as error:
        raise SystemExit(f"Task binding force-retire refused: {error}") from error

    retired_dict = retired.to_dict()
    updated_binding = {**binding, "ownership": retired_dict}
    try:
        ec._persist_binding(updated_binding, resolved_root)
    except (Exception, SystemExit) as error:
        raise SystemExit(json.dumps({
            "status": "partial",
            "code": "WB_BINDING_FORCE_RETIRE_PARTIAL_EFFECT",
            "plan_id": plan_id,
            "task_id": task_id,
            "binding_id": binding_id,
            "completed_operations": ["completion-provenance-force-retire"],
            "error": str(error),
        }, sort_keys=True)) from error
    return {
        "status": "force-retired",
        "plan_id": plan_id,
        "task_id": task_id,
        "binding_id": binding_id,
        "execution_id": updated_binding.get("execution_id"),
        "repository_id": updated_binding.get("repository_id"),
        "ownership": retired_dict,
        "binding_path": str(binding_file),
    }


def cmd_force_retire_task_binding(args: argparse.Namespace) -> None:
    result = force_retire_task_binding(
        control_root=_ec().resolve_workspace_root(args),
        plan_id=str(args.plan_id),
        task_id=str(args.task_id),
        controller_authorized=bool(getattr(args, "controller_authorized", False)),
        reason=str(getattr(args, "reason", "") or ""),
        controller_owner=str(getattr(args, "controller_owner", None) or "controller"),
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def renew_task_execution_binding(
    *, control_root: Path, plan_id: str, task_id: str, controller_authorized: bool,
    prior_execution_id: str, prior_ownership_transition_id: str,
    workspace_id: str, execution_id: str, repository_id: str, runtime_root: Path,
    write_scope: list[str], forbidden_scope: list[str] | None = None,
) -> dict[str, Any]:
    """Install one fresh binding for an explicitly authorized affected-task amendment.

    Controller judgment authorizes the amendment. This owner checks exact current
    identities, declared scope, released prior ownership, and fresh execution facts.
    """
    ec = _ec()
    if controller_authorized is not True:
        raise SystemExit("Task binding renewal requires explicit controller authorization")
    control_root = control_root.expanduser().resolve()
    runtime_root = runtime_root.expanduser().resolve()
    plan_path, plan = ec._find_plan(control_root, plan_id)
    if plan_path.parent.name != "active" or plan.get("status") != "verified":
        raise SystemExit("Task binding renewal requires a current qualified canonical plan")
    from review_identity import load_canonical_plan_tree, canonical_task_authority_identity
    tree = load_canonical_plan_tree(control_root, plan_id, state="active")
    if task_id not in tree["tasks"]:
        raise SystemExit("Task binding renewal requires the exact canonical task")
    task = tree["tasks"][task_id]
    task_phase_id = str(task["phase_id"])
    task_path = canonical_artifact_path(
        family_policy(load_catalog(ec.PLAN_CATALOG), "task"),
        {"workspace_root": control_root}, identity=task_id, state="active",
        bindings={"plan": plan_id, "phase": task_phase_id},
    )
    from repository_preflight import resolve_target_repositories
    metadata = ec._loaded_core._infrastructure.load_workspace_metadata(control_root)
    if metadata["workspace"]["id"] != workspace_id:
        raise SystemExit("Task binding renewal workspace mismatch")
    targets = [row for row in resolve_target_repositories(control_root, task_files=[task_path])
               if row["source"] == "task-write-scope"]
    if len(targets) != 1 or str(targets[0]["metadata"]["id"]) != repository_id:
        raise SystemExit("Task binding renewal repository mismatch with canonical write target")
    selected_source = Path(str(targets[0]["path"])).resolve()
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, selected_source, repository_id, resolved_targets=targets
    )

    compile_args = argparse.Namespace(
        workspace_root=str(control_root),
        task=str(task_path),
        handoff=None,
        base=None,
        head=None,
        _resolved_root=str(control_root),
    )
    _target, compiled_envelope, compile_meta = ec._compile_task_brief_with_meta(compile_args)
    brief = compiled_envelope["task_brief"]
    authority_identity = canonical_task_authority_identity(control_root, plan_id, task_id)

    canonical_write = _normalize_scope_paths_for_source(
        brief["files"]["write"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="write scope",
    )
    canonical_forbidden = _normalize_scope_paths_for_source(
        brief["files"]["forbidden"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="forbidden scope",
    )
    canonical_static_forbidden = _normalize_scope_paths_for_source(
        compile_meta["static_forbidden"],
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        allow_tree_pattern=True,
        label="forbidden scope",
    )

    raw_write = ec._task_scope_paths(write_scope, control_root, "write scope")
    approved_write = _normalize_scope_paths_for_source(
        raw_write,
        selected_prefixes=selected_prefixes,
        other_member_prefixes=other_prefixes,
        label="binding renewal write scope",
    )
    for item in approved_write:
        if ec._directory_or_module_write_path(item, selected_source):
            raise SystemExit(f"Task write scope is a directory or module path and fails closed: {item}")
    if not approved_write or sorted(approved_write) != sorted(canonical_write):
        raise SystemExit("Task binding renewal scope does not match current canonical approved scope")
    if forbidden_scope is None:
        approved_forbidden = list(canonical_forbidden)
    else:
        raw_forbidden = ec._task_scope_paths(forbidden_scope, control_root, "forbidden scope")
        caller_forbidden = _normalize_scope_paths_for_source(
            raw_forbidden,
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="binding renewal forbidden scope",
        )
        if _scopes_overlap(approved_write, caller_forbidden):
            raise SystemExit("Task binding renewal write scope overlaps forbidden scope")
        if sorted(caller_forbidden) in (
            sorted(canonical_forbidden),
            sorted(canonical_static_forbidden),
        ):
            approved_forbidden = list(canonical_forbidden)
        else:
            raise SystemExit("Task binding renewal scope does not match current canonical approved scope")
    if _scopes_overlap(approved_write, approved_forbidden):
        raise SystemExit("Task binding renewal write scope overlaps forbidden scope")

    current = _load_task_binding_ownership(control_root, plan_id, task_id)
    if current["workspace_id"] != workspace_id or current["repository_id"] != repository_id:
        raise SystemExit("Task binding renewal prior workspace/repository mismatch")
    renewal = {"execution_id": prior_execution_id, "ownership_transition_id": prior_ownership_transition_id}
    if execution_id == prior_execution_id:
        raise SystemExit("Task binding renewal requires a fresh execution identity")
    if current["execution_id"] == execution_id:
        current_forbidden = _normalize_scope_paths_for_source(
            current.get("forbidden_scope") or [],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="current binding forbidden scope",
        )
        all_sibling_targets = _normalize_scope_paths_for_source(
            compile_meta.get("all_plan_sibling_targets") or [],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            allow_cross_repo=True,
            label="plan sibling targets",
        )
        static_set = set(canonical_static_forbidden)
        current_forbidden_set = set(current_forbidden)
        allowed_dynamic_universe = static_set | set(approved_forbidden) | set(all_sibling_targets)
        forbidden_matches = (
            sorted(current_forbidden) == sorted(approved_forbidden)
            or (
                static_set.issubset(current_forbidden_set)
                and current_forbidden_set.issubset(allowed_dynamic_universe)
                and not _scopes_overlap(approved_write, current_forbidden)
            )
        )
        if (current.get("renewal") != renewal or current.get("runtime_root") != str(runtime_root)
            or current.get("phase_id") not in (None, task_phase_id)
            or sorted(current.get("write_scope") or []) != sorted(approved_write)
            or not forbidden_matches
            or current.get("task_authority_identity") != authority_identity
            or current["ownership"]["state"] != "active" or current["ownership"]["current_owner"] != task_id):
            raise SystemExit("Task binding renewal retry identity mismatch")
        ec._verify_binding_provenance(current)
        _assert_no_overlapping_mutating_siblings(control_root, current)
        return current
    prior = current["ownership"]
    if (current["execution_id"] != prior_execution_id
        or prior["history"][-1]["transition_id"] != prior_ownership_transition_id):
        raise SystemExit("Task binding renewal prior identity mismatch")
    if (prior["state"] != "released" or prior["original_owner"] != task_id
        or prior["current_owner"] != task_id or prior["repair_owner"] is not None
        or prior["rereview_owner"] is not None or prior["releasable"] is not True):
        raise SystemExit("Task binding renewal requires released ownership; return to the current owner")
    ew = ec._execution_workspace_module()
    try:
        loaded = ew.preflight_fresh_binding(
            runtime_root, workspace_id, execution_id, repository_id,
            created_for=task_id, source_repository=selected_source, repository=targets[0]["metadata"],
        )
    except ew.ExecutionWorkspaceError as error:
        raise SystemExit(f"Task binding renewal workspace refused: {error.code}") from error
    state, identity = loaded["execution_workspace_state"], loaded["git_identity"]
    execution_path = Path(str(state["path"])).resolve()
    if execution_path == Path(str(current["execution_path"])).resolve():
        raise SystemExit("Task binding renewal cannot reuse the old execution workspace")
    for relative in approved_write:
        if not (execution_path / relative).resolve(strict=False).is_relative_to(execution_path):
            raise SystemExit("Task binding renewal write scope escapes fresh execution workspace")
    baseline = ec.capture_repository_evidence(execution_path)
    if baseline["status"] != "clean" or baseline["entries"]:
        raise SystemExit("Task binding renewal requires a clean baseline")
    if baseline["head"] != identity["head"] or baseline["head"] != _git_head(selected_source):
        raise SystemExit("Task binding renewal baseline does not match the current selected repository")
    fresh = {
        **current, "phase_id": task_phase_id, "execution_id": execution_id, "runtime_root": str(runtime_root),
        "execution_path": str(execution_path), "state_path": loaded["state_path"], "git_identity": identity,
        "write_scope": approved_write, "forbidden_scope": approved_forbidden, "baseline": baseline,
        "renewal": renewal, "task_authority_identity": authority_identity, "mutating": True,
    }
    _assert_no_overlapping_mutating_siblings(control_root, fresh)
    effects: list[str] = []
    provenance = ec._completion_provenance_module()

    def install(ownership: dict[str, Any]) -> None:
        if _read_binding_file(_binding_path(control_root, plan_id, task_id)) != current:
            raise SystemExit("Task binding renewal current binding changed concurrently")
        fresh["ownership"] = ownership
        ec._persist_binding(fresh, control_root)
        effects.append("current-task-binding")

    try:
        provenance.renew_execution_binding_ownership(
            control_root / ".work-bundle/runtime/completion-provenance", prior_ownership=prior,
            target_kind="isolated_worktree" if state["kind"] == "worktree" else "git_backed",
            owner=task_id, install=install,
            new_binding_id=provenance.execution_binding_id(plan_id, task_id, execution_id),
        )
    except (Exception, SystemExit) as error:
        if effects:
            raise SystemExit(json.dumps({
                "status": "partial", "code": "WB_BINDING_RENEWAL_PARTIAL_EFFECT",
                "plan_id": plan_id, "task_id": task_id, "execution_id": execution_id,
                "completed_operations": effects, "error": str(error),
            }, sort_keys=True)) from error
        raise SystemExit(f"Task binding renewal refused: {error}") from error
    return fresh


def _git_head(root: Path) -> str:
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit("Task binding renewal selected repository HEAD is unavailable")
    return result.stdout.strip()


def cmd_renew_task_execution_binding(args: argparse.Namespace) -> None:
    ec = _ec()
    if not (args.workspace_id and args.execution_id and args.repository_id):
        raise SystemExit("Task binding renewal requires workspace, execution, and repository IDs")
    binding = renew_task_execution_binding(
        control_root=ec.resolve_workspace_root(args),
        plan_id=args.plan_id, task_id=args.task_id, controller_authorized=args.controller_authorized,
        prior_execution_id=args.prior_execution_id, prior_ownership_transition_id=args.prior_ownership_transition_id,
        workspace_id=args.workspace_id, execution_id=args.execution_id, repository_id=args.repository_id,
        runtime_root=Path(args.execution_runtime_root or str(ec._execution_workspace_module().default_runtime_root())),
        write_scope=args.write_scope, forbidden_scope=args.forbidden_scope,
    )
    print(json.dumps(binding, sort_keys=True))


def capture_task_baseline_once(binding: dict[str, Any], control_root: Path | None = None) -> dict[str, Any]:
    existing = binding.get("baseline")
    if isinstance(existing, dict) and existing.get("head"):
        return binding
    try:
        evidence = _ec().capture_repository_evidence(Path(str(binding["execution_path"])))
    except RuntimeError as error:
        raise SystemExit(str(error)) from error
    updated = dict(binding)
    updated["baseline"] = evidence
    root = control_root or Path(str(binding.get("control_root") or ""))
    if not root.is_dir():
        raise SystemExit("Task execution binding control root is required to persist baseline")
    _ec()._persist_binding(updated, root)
    return updated


def _observation_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "workspace_id": getattr(args, "workspace_id", None) or None,
        "execution_id": getattr(args, "execution_id", None) or None,
        "repository_id": getattr(args, "repository_id", None) or None,
        "execution_runtime_root": getattr(args, "execution_runtime_root", None) or None,
        "accepted_dependency_deltas": (
            getattr(args, "accepted_dependency_deltas", None) or None
        ),
        "mutation_events": getattr(args, "mutation_events", None),
        "prior_ownership": getattr(args, "prior_ownership", None) or None,
        "repair_continuity": getattr(args, "repair_continuity", None) or None,
        "authorized_replacements": getattr(args, "authorized_replacements", None) or None,
    }


def _maybe_bind_execution_from_args(args: argparse.Namespace, brief: dict[str, Any]) -> None:
    ec = _ec()
    kwargs = _observation_kwargs(args)
    if not (kwargs["workspace_id"] and kwargs["execution_id"] and kwargs["repository_id"]):
        return
    runtime = Path(
        kwargs["execution_runtime_root"] or str(ec._execution_workspace_module().default_runtime_root())
    )
    control_root = Path(str((brief.get("workspace") or {}).get("root") or ec.resolve_workspace_root(args)))
    repository_id = str(kwargs["repository_id"])
    binding = create_or_load_task_execution_binding(
        control_root=control_root,
        plan_id=str(brief["plan_id"]),
        task_id=str(brief["task_id"]),
        phase_id=str(brief["phase_id"]) if brief.get("phase_id") else None,
        workspace_id=str(kwargs["workspace_id"]),
        execution_id=str(kwargs["execution_id"]),
        repository_id=repository_id,
        runtime_root=runtime,
        write_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("write"))],
        forbidden_scope=[str(path) for path in _as_list((brief.get("files") or {}).get("forbidden"))],
    )
    capture_task_baseline_once(binding, control_root)
    source_repo_raw = (binding.get("git_identity") or {}).get("source_repository")
    selected_source = (
        Path(str(source_repo_raw)).expanduser().resolve()
        if isinstance(source_repo_raw, str) and source_repo_raw
        else control_root
    )
    selected_prefixes, other_prefixes = _source_member_prefixes(
        control_root, selected_source, repository_id
    )
    files_map = brief.get("files") if isinstance(brief.get("files"), dict) else {}
    brief["files"] = {
        "path_base": "execution_root",
        "read": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("read"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_cross_repo=True,
            label="read scope",
        ),
        "write": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("write"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            label="write scope",
        ),
        "forbidden": _normalize_scope_paths_for_source(
            [str(path) for path in _as_list(files_map.get("forbidden"))],
            selected_prefixes=selected_prefixes,
            other_member_prefixes=other_prefixes,
            allow_tree_pattern=True,
            label="forbidden scope",
        ),
    }
    workspace_map = dict(brief.get("workspace") or {})
    workspace_map["repository_id"] = repository_id
    brief["workspace"] = workspace_map
