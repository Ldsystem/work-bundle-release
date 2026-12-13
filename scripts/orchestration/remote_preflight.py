#!/usr/bin/env python3
"""Remote execution target validation and device-local preflight for compiled briefs."""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping


REMOTE_TARGET_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REMOTE_TARGET_ENV_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _ec():
    import execution_context
    return execution_context


def _load_remote_module(name: str) -> Any:
    """Lazily load a module from scripts/remote/ without colliding across script families."""
    remote_dir = Path(__file__).resolve().parents[1] / "remote"
    models_path = remote_dir / "models.py"
    existing_models = sys.modules.get("wb_remote_models")
    if (
        existing_models is None
        or Path(str(getattr(existing_models, "__file__", ""))).resolve() != models_path.resolve()
    ):
        spec = importlib.util.spec_from_file_location("wb_remote_models", models_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load remote models module: {models_path}")
        models_mod = importlib.util.module_from_spec(spec)
        sys.modules["wb_remote_models"] = models_mod
        spec.loader.exec_module(models_mod)
    else:
        models_mod = existing_models
    if name == "models":
        return models_mod
    return models_mod.load_remote_module(name)


def _parse_remote_external_targets(
    external_targets: Iterable[Any],
) -> list[tuple[str, str, str]]:
    """Extract (target_id, repository_id, env) tuples for remote.<repository_id>.<env> targets."""
    parsed: list[tuple[str, str, str]] = []
    for item in external_targets:
        if not isinstance(item, Mapping):
            continue
        target_id = item.get("target_id")
        if not isinstance(target_id, str) or not target_id.startswith("remote."):
            continue
        parts = target_id.split(".")
        if (
            len(parts) != 3
            or not REMOTE_TARGET_REPO_RE.fullmatch(parts[1])
            or not REMOTE_TARGET_ENV_RE.fullmatch(parts[2])
        ):
            raise SystemExit(
                f"Invalid remote external_target '{target_id}': "
                "expected 'remote.<repository_id>.<env>' where repository_id matches "
                "^[a-z0-9][a-z0-9-]*$ and env matches ^[a-z0-9][a-z0-9_-]*$"
            )
        parsed.append((target_id, parts[1], parts[2]))
    return parsed


def _validate_portable_remote_external_targets(
    root: Path, external_targets: Iterable[Any]
) -> list[tuple[str, str, str]]:
    """Phase (a) portable check: validate remote.<repo>.<env> against project.yaml only (zero bindings.yaml I/O)."""
    ec = _ec()
    parsed = _parse_remote_external_targets(external_targets)
    if not parsed:
        return []
    metadata_path = root / ".work-bundle/project.yaml"
    if not metadata_path.is_file():
        target_id, repo_id, env_name = parsed[0]
        raise SystemExit(
            f"Remote external_target '{target_id}' requires .work-bundle/project.yaml "
            f"declaring repository '{repo_id}' and environment '{env_name}'"
        )
    try:
        metadata = ec._loaded_core._infrastructure.load_workspace_metadata(root)
    except ec._loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error
    repos_by_id = {
        str(item["id"]): item
        for item in metadata.get("source_repositories", [])
        if isinstance(item, Mapping) and item.get("id")
    }
    for target_id, repo_id, env_name in parsed:
        repo = repos_by_id.get(repo_id)
        if repo is None:
            raise SystemExit(
                f"Remote external_target '{target_id}' references unknown repository '{repo_id}'"
            )
        marker = repo.get("remote_execution")
        if not isinstance(marker, Mapping):
            raise SystemExit(
                f"Remote external_target '{target_id}' references repository '{repo_id}' "
                "which has no remote_execution marker in .work-bundle/project.yaml"
            )
        environments = marker.get("environments")
        if not isinstance(environments, Mapping) or env_name not in environments:
            raise SystemExit(
                f"Remote external_target '{target_id}' references undeclared environment "
                f"'{env_name}' on repository '{repo_id}'"
            )
    return parsed


def _apply_local_remote_execution_preflight(
    args: argparse.Namespace, task_brief: dict[str, Any]
) -> None:
    """Phase (b) device-local check: strictly in build_task_brief() only (never in static admission).

    Enforces local bindings for explicitly selected remote.<repo>.<env> targets and for
    mode='required' repos targeted by >=1 kind='process' validation item (unless an explicit
    remote target was chosen for that repo), and projects non-secret remote_execution context.
    """
    ec = _ec()
    root = Path(str((task_brief.get("workspace") or {}).get("root") or ec.resolve_workspace_root(args)))
    if not (root / ".work-bundle/project.yaml").is_file():
        return
    try:
        metadata = ec._loaded_core._infrastructure.load_workspace_metadata(root)
    except ec._loaded_core._infrastructure.InfrastructureError as error:
        raise SystemExit(error.code) from error

    workspace_id = str((metadata.get("workspace") or {}).get("id") or "")
    source_repos = [
        item
        for item in metadata.get("source_repositories", [])
        if isinstance(item, Mapping) and item.get("id")
    ]
    repo_markers: dict[str, dict[str, Any]] = {
        str(item["id"]): dict(item["remote_execution"])
        for item in source_repos
        if isinstance(item.get("remote_execution"), Mapping)
    }
    if not repo_markers:
        return

    explicit_targets = _parse_remote_external_targets(
        (task_brief.get("interfaces") or {}).get("external_targets") or ()
    )
    explicit_envs_by_repo: dict[str, list[str]] = {}
    for _target_id, repo_id, env_name in explicit_targets:
        explicit_envs_by_repo.setdefault(repo_id, []).append(env_name)

    process_repo_ids: set[str] = set()
    for item in task_brief.get("validation") or []:
        if not isinstance(item, Mapping) or item.get("kind") != "process":
            continue
        process = item.get("process")
        if isinstance(process, Mapping) and process.get("repository_id"):
            process_repo_ids.add(str(process["repository_id"]))

    scoped_repo_ids: set[str] = set(explicit_envs_by_repo) | process_repo_ids
    member_name_to_id: dict[str, str] = {}
    for repo in source_repos:
        rid = str(repo["id"])
        member_name_to_id[rid] = rid
        wb = repo.get("workspace_binding")
        if isinstance(wb, Mapping) and wb.get("name"):
            member_name_to_id[str(wb["name"])] = rid
    files_map = task_brief.get("files") if isinstance(task_brief.get("files"), Mapping) else {}
    for scope_key in ("read", "write"):
        for raw_path in files_map.get(scope_key) or []:
            first = Path(str(raw_path)).parts[0] if Path(str(raw_path)).parts else ""
            if first in member_name_to_id:
                scoped_repo_ids.add(member_name_to_id[first])
    if len(source_repos) == 1:
        scoped_repo_ids.add(str(source_repos[0]["id"]))

    relevant_repo_ids = sorted(rid for rid in scoped_repo_ids if rid in repo_markers)
    if not relevant_repo_ids and not explicit_targets:
        return

    cfg = ec._loaded_core._infrastructure.resolve_config_root(getattr(args, "config_root", None))
    models = _load_remote_module("models")
    remote_registry = _load_remote_module("registry")

    machines: dict[str, Any] = {}
    ws_bindings: Mapping[str, Any] = {}
    legacy_bindings = False
    remote_config_error: str | None = None

    if (cfg / "ssh-remote").is_dir():
        try:
            machines = remote_registry.load_machines(cfg)
        except models.SshRemoteError as exc:
            remote_config_error = exc.code
        try:
            bindings_doc = remote_registry.load_bindings_doc(cfg, allow_legacy=True)
            legacy_bindings = bool(remote_registry.is_legacy_bindings_doc(bindings_doc))
            if not legacy_bindings and workspace_id:
                ws_bindings = ((bindings_doc.get("workspaces") or {}).get(workspace_id) or {}).get("repositories") or {}
        except models.SshRemoteError as exc:
            remote_config_error = remote_config_error or exc.code

    def _resolve_env_binding(repo_id: str, env_name: str) -> tuple[bool, str | None, str, str, str | None]:
        marker = repo_markers[repo_id]
        env_spec = (marker.get("environments") or {}).get(env_name) or {}
        declared_os = str(env_spec.get("os_family") or "")
        repo_b = (ws_bindings.get(repo_id) or {}).get("environments") if isinstance(ws_bindings, Mapping) else {}
        bound_entry = repo_b.get(env_name) if isinstance(repo_b, Mapping) else None
        bound_mid = str(bound_entry["machine_id"]) if isinstance(bound_entry, Mapping) and bound_entry.get("machine_id") else None
        eff_sync = str(
            (bound_entry.get("preferred_sync") if isinstance(bound_entry, Mapping) else None)
            or env_spec.get("preferred_sync")
            or "auto"
        )
        slug = models.compute_mirror_slug(repository_id=repo_id, environment=env_name)
        if remote_config_error:
            return False, bound_mid, eff_sync, slug, f"remote config error ({remote_config_error})"
        if legacy_bindings and not bound_mid:
            return False, None, eff_sync, slug, "legacy bindings.yaml detected; run 'scripts/remote.py migrate-bindings'"
        if not bound_mid:
            return False, None, eff_sync, slug, "unbound"
        machine = machines.get(bound_mid)
        if machine is None:
            return False, bound_mid, eff_sync, slug, f"bound machine '{bound_mid}' is not registered"
        if declared_os and machine.os_family != declared_os:
            return (
                False,
                bound_mid,
                eff_sync,
                slug,
                f"os_family mismatch (required {declared_os!r}, machine '{bound_mid}' has {machine.os_family!r})",
            )
        return True, bound_mid, eff_sync, slug, None

    selected_targets_out: list[dict[str, Any]] = []
    seen_selected: set[tuple[str, str]] = set()

    # 1. Fail fast if any explicitly selected remote.<repository_id>.<env> is unbound or invalid
    for target_id, repo_id, env_name in explicit_targets:
        ok, mid, eff_sync, slug, reason = _resolve_env_binding(repo_id, env_name)
        if not ok:
            raise SystemExit(
                f"WB_REMOTE_EXECUTION_BINDING_MISSING: selected external_target '{target_id}' "
                f"is not ready ({reason}) for workspace '{workspace_id}'; "
                f"run 'scripts/remote.py repo-bind --repo {repo_id} --env {env_name} --machine <machine_id>'"
            )
        env_spec = (repo_markers[repo_id].get("environments") or {}).get(env_name) or {}
        if (repo_id, env_name) not in seen_selected:
            seen_selected.add((repo_id, env_name))
            selected_targets_out.append(
                {
                    "target_id": target_id,
                    "repository_id": repo_id,
                    "environment": env_name,
                    "selection": "explicit",
                    "machine_id": mid,
                    "os_family": str(env_spec.get("os_family") or ""),
                    "mirror_slug": slug,
                    "preferred_sync": eff_sync,
                }
            )

    # 2. Fail fast when task has >=1 kind='process' validation targeting a mode='required' repo
    #    without an explicit remote target for that repo and its default_environment is unbound.
    for repo_id in sorted(process_repo_ids):
        if repo_id not in repo_markers or repo_id in explicit_envs_by_repo:
            continue
        marker = repo_markers[repo_id]
        if marker.get("mode") != "required":
            continue
        default_env = str(marker.get("default_environment") or "")
        ok, mid, eff_sync, slug, reason = _resolve_env_binding(repo_id, default_env)
        if not ok:
            raise SystemExit(
                f"WB_REMOTE_EXECUTION_BINDING_MISSING: repository '{repo_id}' declares "
                f"remote_execution.mode='required' and task has kind='process' validation, "
                f"but default_environment '{default_env}' is not ready ({reason}) for workspace "
                f"'{workspace_id}'; run 'scripts/remote.py repo-bind --repo {repo_id} "
                f"--env {default_env} --machine <machine_id>'"
            )
        env_spec = (marker.get("environments") or {}).get(default_env) or {}
        if (repo_id, default_env) not in seen_selected:
            seen_selected.add((repo_id, default_env))
            selected_targets_out.append(
                {
                    "target_id": f"remote.{repo_id}.{default_env}",
                    "repository_id": repo_id,
                    "environment": default_env,
                    "selection": "required_default",
                    "machine_id": mid,
                    "os_family": str(env_spec.get("os_family") or ""),
                    "mirror_slug": slug,
                    "preferred_sync": eff_sync,
                }
            )

    # 3. Project strictly non-secret per-repository remote_execution context into task_brief
    repositories_out: dict[str, dict[str, Any]] = {}
    for repo_id in relevant_repo_ids:
        marker = repo_markers[repo_id]
        envs_out: dict[str, dict[str, Any]] = {}
        for env_name, env_spec in sorted((marker.get("environments") or {}).items()):
            if not isinstance(env_spec, Mapping):
                continue
            ok, mid, eff_sync, slug, _reason = _resolve_env_binding(repo_id, env_name)
            env_row: dict[str, Any] = {
                "os_family": str(env_spec.get("os_family") or ""),
                "preferred_sync": eff_sync,
                "bound": ok,
                "machine_id": mid if ok else None,
                "mirror_slug": slug if ok else None,
            }
            if env_spec.get("arch"):
                env_row["arch"] = str(env_spec["arch"])
            if env_spec.get("purpose"):
                env_row["purpose"] = str(env_spec["purpose"])
            envs_out[env_name] = env_row
        repositories_out[repo_id] = {
            "mode": str(marker.get("mode") or ""),
            "default_environment": str(marker.get("default_environment") or ""),
            "environments": envs_out,
        }

    task_brief["remote_execution"] = {
        "selected_targets": selected_targets_out,
        "repositories": repositories_out,
    }
