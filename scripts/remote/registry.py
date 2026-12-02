"""Machine registry, repository remote markers, (workspace_id, repo, env) bindings, and resource ledger."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import ipaddress
from pathlib import Path
import re
import subprocess
from typing import Any, Callable, Mapping, Sequence, TypeVar

sys.modules.setdefault("wb_remote_registry", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models  # noqa: E402

models = models.load_remote_module("models")

_T = TypeVar("_T")

FORBIDDEN_PORTABLE_KEYS = frozenset(
    {
        "host",
        "hostname",
        "hosts",
        "ip",
        "ip_address",
        "ipv4",
        "ipv6",
        "ssh_alias",
        "alias",
        "aliases",
        "ssh_host",
        "machine_id",
        "local_checkout_root",
        "remote_mirror_root",
        "mirror_root",
        "default_mirror_root",
        "workspace_root",
        "project_root",
        "absolute_path",
        "abs_path",
        "user",
        "username",
        "port",
        "ssh_port",
        "identity_file",
        "ssh_config",
    }
)

_IPV4_CANDIDATE_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6_BRACKET_RE = re.compile(r"\[[0-9a-fA-F:]+\]")
_USER_AT_HOST_RE = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9._-]+")
_SSH_URI_RE = re.compile(r"(?i)\bssh://")
_ABS_OR_TRAVERSAL_RE = re.compile(r"^(?:/|\\|~|[A-Za-z]:)")


def _machines_path(config_root: str | Path | None = None) -> Path:
    return models.resolve_remote_state_dir(config_root) / "machines.yaml"


def _bindings_path(config_root: str | Path | None = None) -> Path:
    return models.resolve_remote_state_dir(config_root) / "bindings.yaml"


def _ledger_path(config_root: str | Path | None = None) -> Path:
    return models.resolve_remote_state_dir(config_root) / "resource-ledger.json"


def _worktrees_root(config_root: str | Path | None = None, worktrees_root: str | Path | None = None) -> Path:
    if worktrees_root is not None:
        return Path(worktrees_root).expanduser().resolve()
    return models.resolve_config_root(config_root) / "worktrees"


def _contains_ip_literal(text: str) -> str | None:
    for match in _IPV4_CANDIDATE_RE.finditer(text):
        candidate = match.group(0)
        try:
            ipaddress.IPv4Address(candidate)
            return candidate
        except ValueError:
            continue
    for match in _IPV6_BRACKET_RE.finditer(text):
        candidate = match.group(0)[1:-1]
        try:
            ipaddress.IPv6Address(candidate)
            return candidate
        except ValueError:
            continue
    for token in re.split(r"[\s,;\"']+", text):
        if ":" in token:
            try:
                ipaddress.IPv6Address(token)
                return token
            except ValueError:
                pass
    return None


def _check_portable_remote_execution_tree(node: Any, path_ctx: str, *, key_name: str = "") -> None:
    if isinstance(node, Mapping):
        for k, v in node.items():
            k_str = str(k)
            if k_str.lower() in FORBIDDEN_PORTABLE_KEYS:
                raise models.SshRemoteError(
                    "INVALID_REMOTE_EXECUTION_MARKER",
                    f"Portable remote_execution forbids host/alias/path field '{k_str}' at {path_ctx}",
                    {"field": k_str, "location": path_ctx},
                )
            _check_portable_remote_execution_tree(v, f"{path_ctx}.{k_str}", key_name=k_str)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _check_portable_remote_execution_tree(item, f"{path_ctx}[{idx}]", key_name=key_name)
    elif isinstance(node, str):
        ip_found = _contains_ip_literal(node)
        if ip_found:
            raise models.SshRemoteError(
                "INVALID_REMOTE_EXECUTION_MARKER",
                f"Portable remote_execution must not contain IP address {ip_found!r} at {path_ctx}",
                {"location": path_ctx},
            )
        if _SSH_URI_RE.search(node) or _USER_AT_HOST_RE.search(node):
            raise models.SshRemoteError(
                "INVALID_REMOTE_EXECUTION_MARKER",
                f"Portable remote_execution must not contain SSH URI or user@host at {path_ctx}",
                {"location": path_ctx},
            )
        if key_name == "sync_excludes":
            if _ABS_OR_TRAVERSAL_RE.match(node) or ".." in re.split(r"[/\\]+", node):
                raise models.SshRemoteError(
                    "INVALID_REMOTE_EXECUTION_MARKER",
                    f"Portable sync_excludes entries must be relative without '..': {node!r}",
                    {"field": key_name, "location": path_ctx},
                )


def validate_repository_remote_execution(marker: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a portable repository-remote-execution-v1 marker strictly."""
    if not isinstance(marker, Mapping):
        raise models.SshRemoteError(
            "INVALID_REMOTE_EXECUTION_MARKER",
            "remote_execution marker must be a mapping",
        )
    data = dict(marker)
    _check_portable_remote_execution_tree(data, "remote_execution")
    models.validate_against_schema(
        data,
        "repository-remote-execution-v1.schema.json",
        infrastructure=True,
        error_code="INVALID_REMOTE_EXECUTION_MARKER",
    )
    environments = data.get("environments") or {}
    default_env = data.get("default_environment")
    if default_env not in environments:
        raise models.SshRemoteError(
            "INVALID_REMOTE_EXECUTION_MARKER",
            f"default_environment {default_env!r} must reference a declared environment key",
            {"default_environment": default_env, "declared_environments": sorted(environments)},
        )
    return data


def _load_machines_doc(config_root: str | Path | None = None) -> dict[str, Any]:
    path = _machines_path(config_root)
    if not path.is_file():
        return {"schema_version": 1, "machines": {}}
    doc = models.load_yaml_unique(path, error_code="INVALID_MACHINE_REGISTRY")
    models.validate_against_schema(
        doc,
        "machines-v1.schema.json",
        error_code="INVALID_MACHINE_REGISTRY",
        context={"path": str(path)},
    )
    return doc


def load_machines(config_root: str | Path | None = None) -> dict[str, models.MachineSpec]:
    """Load all registered machines from $WB_CONFIG_ROOT/ssh-remote/machines.yaml."""
    doc = _load_machines_doc(config_root)
    machines: dict[str, models.MachineSpec] = {}
    for machine_id, entry in (doc.get("machines") or {}).items():
        machines[machine_id] = models.MachineSpec.from_dict(entry, machine_id=machine_id)
    return machines


def list_machines(config_root: str | Path | None = None) -> list[models.MachineSpec]:
    """Return registered machines sorted by machine_id."""
    machines = load_machines(config_root)
    return [machines[mid] for mid in sorted(machines)]


def register_machine(
    machine: models.MachineSpec | Mapping[str, Any] | None = None,
    *,
    machine_id: str | None = None,
    ssh_alias: str | None = None,
    os_family: str | None = None,
    arch: str | None = None,
    default_shell: str | None = None,
    default_mirror_root: str | None = None,
    description: str = "",
    probe: Mapping[str, Any] | None = None,
    config_root: str | Path | None = None,
    overwrite: bool = True,
) -> models.MachineSpec:
    """Register or update a machine in $WB_CONFIG_ROOT/ssh-remote/machines.yaml."""
    now = models.utc_now_rfc3339()
    if isinstance(machine, models.MachineSpec):
        spec = machine
    elif isinstance(machine, Mapping):
        spec = models.MachineSpec.from_dict(machine, machine_id=machine_id)
    elif machine is None:
        if not all([machine_id, ssh_alias, os_family, arch, default_shell, default_mirror_root]):
            raise models.SshRemoteError(
                "INVALID_MACHINE_SPEC",
                "register_machine requires a MachineSpec or all required machine fields",
            )
        spec = models.MachineSpec(
            machine_id=str(machine_id),
            ssh_alias=str(ssh_alias),
            os_family=str(os_family),
            arch=str(arch),
            default_shell=str(default_shell),
            default_mirror_root=str(default_mirror_root),
            description=description,
            probe=dict(probe or {}),
            created_at=now,
            updated_at=now,
        )
    else:
        raise models.SshRemoteError("INVALID_MACHINE_SPEC", f"Unsupported machine input type: {type(machine).__name__}")

    path = _machines_path(config_root)
    with models.locked_file(path, shared=False):
        doc = _load_machines_doc(config_root)
        machines_map = dict(doc.get("machines") or {})
        existing = machines_map.get(spec.machine_id)
        if not overwrite and existing is not None:
            raise models.SshRemoteError(
                "MACHINE_EXISTS",
                f"Machine '{spec.machine_id}' is already registered",
                {"machine_id": spec.machine_id},
            )
        created_at = (
            spec.created_at
            or (existing.get("created_at") if isinstance(existing, Mapping) else None)
            or now
        )
        entry = spec.to_dict()
        entry["created_at"] = str(created_at)
        entry["updated_at"] = now
        machines_map[spec.machine_id] = entry
        new_doc = {"schema_version": 1, "machines": machines_map}
        models.validate_against_schema(
            new_doc,
            "machines-v1.schema.json",
            error_code="INVALID_MACHINE_REGISTRY",
            context={"path": str(path)},
        )
        models.atomic_write_yaml(path, new_doc, acquire_lock=False)
        return models.MachineSpec.from_dict(entry, machine_id=spec.machine_id)


def remove_machine(machine_id: str, config_root: str | Path | None = None) -> bool:
    """Remove a machine by ID from $WB_CONFIG_ROOT/ssh-remote/machines.yaml."""
    path = _machines_path(config_root)
    with models.locked_file(path, shared=False):
        doc = _load_machines_doc(config_root)
        machines_map = dict(doc.get("machines") or {})
        if machine_id not in machines_map:
            raise models.SshRemoteError(
                "MACHINE_NOT_FOUND",
                f"Machine '{machine_id}' is not registered",
                {"machine_id": machine_id},
            )
        del machines_map[machine_id]
        new_doc = {"schema_version": 1, "machines": machines_map}
        models.validate_against_schema(
            new_doc,
            "machines-v1.schema.json",
            error_code="INVALID_MACHINE_REGISTRY",
            context={"path": str(path)},
        )
        models.atomic_write_yaml(path, new_doc, acquire_lock=False)
        return True


def is_legacy_bindings_doc(doc: Mapping[str, Any]) -> bool:
    """Return True if bindings.yaml uses legacy PAP workspace_root -> targets structure."""
    workspaces = doc.get("workspaces")
    if not isinstance(workspaces, Mapping):
        return False
    for ws_key, ws_entry in workspaces.items():
        if not models.WORKSPACE_ID_RE.match(str(ws_key)):
            return True
        if isinstance(ws_entry, Mapping) and ("targets" in ws_entry or "workspace_root" in ws_entry):
            return True
    return False


def load_bindings_doc(
    config_root: str | Path | None = None,
    *,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    """Load $WB_CONFIG_ROOT/ssh-remote/bindings.yaml validated against bindings-v1.schema.json."""
    path = _bindings_path(config_root)
    if not path.is_file():
        return {"schema_version": 1, "workspaces": {}}
    doc = models.load_yaml_unique(path, error_code="INVALID_BINDINGS")
    if is_legacy_bindings_doc(doc):
        if allow_legacy:
            return doc
        raise models.SshRemoteError(
            "LEGACY_BINDINGS_DETECTED",
            "Legacy workspace_root-keyed bindings.yaml detected; run 'remote.py migrate-bindings' to upgrade.",
            {"path": str(path)},
        )
    models.validate_against_schema(
        doc,
        "bindings-v1.schema.json",
        error_code="INVALID_BINDINGS",
        context={"path": str(path)},
    )
    return doc


def _project_yaml_path(workspace_root: str | Path) -> Path:
    return Path(workspace_root).expanduser().resolve() / ".work-bundle" / "project.yaml"


def load_workspace_project(workspace_root: str | Path) -> dict[str, Any]:
    """Load portable .work-bundle/project.yaml using _UniqueKeyLoader."""
    path = _project_yaml_path(workspace_root)
    if not path.is_file():
        raise models.SshRemoteError(
            "WORKSPACE_METADATA_NOT_FOUND",
            f"No .work-bundle/project.yaml found under {workspace_root}",
            {"workspace_root": str(workspace_root)},
        )
    return models.load_yaml_unique(path, error_code="INVALID_WORKSPACE_METADATA")


def find_workspace_root_upward(start: str | Path | None = None) -> Path | None:
    """Walk upward to locate a containing directory with .work-bundle/project.yaml."""
    cursor = Path(start or Path.cwd()).expanduser().resolve()
    if cursor.is_file():
        cursor = cursor.parent
    for candidate in (cursor, *cursor.parents):
        if (candidate / ".work-bundle" / "project.yaml").is_file():
            return candidate
    return None


def _try_load_project_registry(config_root: str | Path | None = None) -> dict[str, Any] | None:
    cfg = models.resolve_config_root(config_root)
    bootstrap_path = cfg / "bootstrap.yaml"
    registry_path = cfg / "registry" / "projects.yaml"
    if bootstrap_path.is_file():
        try:
            boot = models.load_yaml_unique(bootstrap_path)
            raw = str(boot.get("project_registry") or "")
            if raw.startswith("$work_bundle_config_root/"):
                registry_path = (cfg / raw[len("$work_bundle_config_root/") :]).resolve()
            elif raw:
                registry_path = Path(raw).expanduser().resolve()
        except models.SshRemoteError:
            pass
    if not registry_path.is_file():
        return None
    try:
        return models.load_yaml_unique(registry_path)
    except models.SshRemoteError:
        return None


def resolve_workspace_root_by_id(workspace_id: str, *, config_root: str | Path | None = None) -> Path | None:
    """Resolve local workspace_root for workspace_id via projects.yaml device_bindings if present."""
    reg = _try_load_project_registry(config_root)
    if not isinstance(reg, Mapping):
        return None
    bindings = reg.get("device_bindings")
    if not isinstance(bindings, Mapping):
        return None
    entry = bindings.get(workspace_id)
    if not isinstance(entry, Mapping):
        return None
    raw_root = entry.get("workspace_root")
    if not isinstance(raw_root, str) or not raw_root.strip():
        return None
    return Path(raw_root).expanduser().resolve()


def _find_repo_entry(project_doc: Mapping[str, Any], repository_id: str) -> dict[str, Any]:
    repos = project_doc.get("source_repositories")
    if not isinstance(repos, list):
        raise models.SshRemoteError(
            "INVALID_WORKSPACE_METADATA",
            "Workspace metadata has no source_repositories list",
        )
    for item in repos:
        if isinstance(item, dict) and item.get("id") == repository_id:
            return item
    raise models.SshRemoteError(
        "REPOSITORY_NOT_FOUND",
        f"Repository '{repository_id}' is not declared in .work-bundle/project.yaml",
        {"repository_id": repository_id},
    )


def _project_metadata_lock(workspace_root: str | Path):
    """Lock project.yaml edits under ignored .work-bundle/runtime/locks/ without polluting control-plane git."""
    lock_path = Path(workspace_root).expanduser().resolve() / ".work-bundle" / "runtime" / "locks" / "project-metadata.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    return models._platform_runtime.blocking_file_lock(lock_path, shared=False)


def mark_repository(
    workspace_root: str | Path,
    repository_id: str,
    *,
    mode: str | None = None,
    env: str | None = None,
    os_family: str | None = None,
    arch: str | None = None,
    purpose: str | None = None,
    preferred_sync: str | None = None,
    sync_excludes: Sequence[str] | None = None,
    set_default: bool = False,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create or update source_repositories[].remote_execution in .work-bundle/project.yaml."""
    project_path = _project_yaml_path(workspace_root)
    if not project_path.is_file():
        raise models.SshRemoteError(
            "WORKSPACE_METADATA_NOT_FOUND",
            f"Missing .work-bundle/project.yaml under {workspace_root}",
            {"workspace_root": str(workspace_root)},
        )

    with _project_metadata_lock(workspace_root):
        doc = models.load_yaml_unique(project_path, error_code="INVALID_WORKSPACE_METADATA")
        repo = _find_repo_entry(doc, repository_id)

        if payload is not None:
            marker = validate_repository_remote_execution(payload)
        else:
            existing = repo.get("remote_execution")
            existing_map = dict(existing) if isinstance(existing, Mapping) else {}
            envs = dict(existing_map.get("environments") or {})
            resolved_mode = mode or existing_map.get("mode") or "preferred"
            if env is not None:
                models.validate_env_key(env, "env")
                env_entry = dict(envs.get(env) or {})
                if os_family is not None:
                    env_entry["os_family"] = os_family
                elif "os_family" not in env_entry:
                    raise models.SshRemoteError(
                        "INVALID_REMOTE_EXECUTION_MARKER",
                        f"Environment '{env}' requires --os (linux|windows)",
                        {"env": env},
                    )
                if arch is not None:
                    env_entry["arch"] = arch
                if purpose is not None:
                    env_entry["purpose"] = purpose
                if preferred_sync is not None:
                    env_entry["preferred_sync"] = preferred_sync
                if sync_excludes:
                    env_entry["sync_excludes"] = list(sync_excludes)
                envs[env] = env_entry
            elif not envs:
                raise models.SshRemoteError(
                    "INVALID_REMOTE_EXECUTION_MARKER",
                    "repo-mark requires --env and --os when marking a repository for the first time",
                )

            default_env = existing_map.get("default_environment")
            if env is not None and (set_default or not default_env or default_env not in envs):
                default_env = env
            elif not default_env or default_env not in envs:
                default_env = sorted(envs)[0]

            marker = validate_repository_remote_execution(
                {
                    "schema_version": 1,
                    "mode": resolved_mode,
                    "default_environment": default_env,
                    "environments": envs,
                }
            )

        repo["remote_execution"] = marker
        models.atomic_write_yaml(project_path, doc, mode=None, sort_keys=True, acquire_lock=False)
        return marker


def unmark_repository(
    workspace_root: str | Path,
    repository_id: str,
    *,
    env: str | None = None,
) -> dict[str, Any] | None:
    """Remove an environment or the entire remote_execution marker from .work-bundle/project.yaml."""
    project_path = _project_yaml_path(workspace_root)
    if not project_path.is_file():
        raise models.SshRemoteError(
            "WORKSPACE_METADATA_NOT_FOUND",
            f"Missing .work-bundle/project.yaml under {workspace_root}",
        )

    with _project_metadata_lock(workspace_root):
        doc = models.load_yaml_unique(project_path, error_code="INVALID_WORKSPACE_METADATA")
        repo = _find_repo_entry(doc, repository_id)
        existing = repo.get("remote_execution")
        if not isinstance(existing, Mapping):
            return None

        if env is None:
            repo.pop("remote_execution", None)
            models.atomic_write_yaml(project_path, doc, mode=None, sort_keys=True, acquire_lock=False)
            return None

        envs = dict(existing.get("environments") or {})
        if env not in envs:
            raise models.SshRemoteError(
                "ENVIRONMENT_NOT_FOUND",
                f"Environment '{env}' is not declared on repository '{repository_id}'",
                {"repository_id": repository_id, "env": env},
            )
        del envs[env]
        if not envs:
            repo.pop("remote_execution", None)
            models.atomic_write_yaml(project_path, doc, mode=None, sort_keys=True, acquire_lock=False)
            return None

        default_env = existing.get("default_environment")
        if default_env == env or default_env not in envs:
            default_env = sorted(envs)[0]

        updated = validate_repository_remote_execution(
            {
                "schema_version": 1,
                "mode": existing.get("mode", "preferred"),
                "default_environment": default_env,
                "environments": envs,
            }
        )
        repo["remote_execution"] = updated
        models.atomic_write_yaml(project_path, doc, mode=None, sort_keys=True, acquire_lock=False)
        return updated


def bind_repository(
    workspace_id: str,
    repository_id: str,
    environment: str,
    machine_id: str,
    *,
    workspace_root: str | Path | None = None,
    remote_mirror_root: str | None = None,
    preferred_sync: str | None = None,
    sync_excludes: Sequence[str] = (),
    config_root: str | Path | None = None,
) -> dict[str, Any]:
    """Persist a device-local (workspace_id, repository_id, environment) -> machine binding."""
    models.validate_workspace_id(workspace_id)
    models._validate_identifier(repository_id, "repository_id")
    models.validate_env_key(environment, "environment")

    machines = load_machines(config_root)
    if machine_id not in machines:
        raise models.SshRemoteError(
            "MACHINE_NOT_FOUND",
            f"Cannot bind '{repository_id}.{environment}' to unknown machine '{machine_id}'",
            {"repository_id": repository_id, "environment": environment, "machine_id": machine_id},
        )
    machine = machines[machine_id]

    if preferred_sync is not None and preferred_sync not in models.VALID_SYNC_MODES:
        raise models.SshRemoteError(
            "INVALID_SYNC_MODE",
            f"preferred_sync must be one of {models.VALID_SYNC_MODES}, got {preferred_sync!r}",
        )

    resolved_ws_root = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else resolve_workspace_root_by_id(workspace_id, config_root=config_root)
    )
    ws_slug = workspace_id
    if resolved_ws_root is not None and _project_yaml_path(resolved_ws_root).is_file():
        project_doc = load_workspace_project(resolved_ws_root)
        ws_meta = project_doc.get("workspace") or {}
        if ws_meta.get("id") and ws_meta.get("id") != workspace_id:
            raise models.SshRemoteError(
                "WORKSPACE_ID_MISMATCH",
                f"Workspace root {resolved_ws_root} has id {ws_meta.get('id')!r}, expected {workspace_id!r}",
            )
        ws_slug = str(ws_meta.get("slug") or workspace_id)
        repo_entry = _find_repo_entry(project_doc, repository_id)
        marker = repo_entry.get("remote_execution")
        if isinstance(marker, Mapping):
            validated = validate_repository_remote_execution(marker)
            env_spec = (validated.get("environments") or {}).get(environment)
            if isinstance(env_spec, Mapping):
                declared_os = env_spec.get("os_family")
                if declared_os and declared_os != machine.os_family:
                    raise models.SshRemoteError(
                        "OS_MISMATCH",
                        (
                            f"Repository '{repository_id}' environment '{environment}' requires "
                            f"os_family={declared_os!r}, but machine '{machine_id}' has {machine.os_family!r}"
                        ),
                        {
                            "repository_id": repository_id,
                            "environment": environment,
                            "required_os": declared_os,
                            "machine_id": machine_id,
                            "machine_os": machine.os_family,
                        },
                    )

    if remote_mirror_root is not None and str(remote_mirror_root).strip():
        resolved_mirror = str(remote_mirror_root)
    else:
        rel_mirror = f"{models.sanitize_relative_slug(ws_slug)}/{repository_id}/{environment}"
        resolved_mirror = models.join_remote_path(machine.default_mirror_root, rel_mirror, machine.os_family)

    now = models.utc_now_rfc3339()
    path = _bindings_path(config_root)
    with models.locked_file(path, shared=False):
        doc = load_bindings_doc(config_root)
        workspaces = dict(doc.get("workspaces") or {})
        ws_entry = dict(workspaces.get(workspace_id) or {"repositories": {}})
        repos_map = dict(ws_entry.get("repositories") or {})
        repo_entry_b = dict(repos_map.get(repository_id) or {"environments": {}})
        envs_map = dict(repo_entry_b.get("environments") or {})

        binding_entry: dict[str, Any] = {
            "machine_id": machine_id,
            "remote_mirror_root": resolved_mirror,
            "updated_at": now,
        }
        if preferred_sync is not None:
            binding_entry["preferred_sync"] = preferred_sync
        if sync_excludes:
            binding_entry["sync_excludes"] = [str(x) for x in sync_excludes]

        envs_map[environment] = binding_entry
        repo_entry_b["environments"] = envs_map
        repos_map[repository_id] = repo_entry_b
        ws_entry["repositories"] = repos_map
        workspaces[workspace_id] = ws_entry

        new_doc = {"schema_version": 1, "workspaces": workspaces}
        models.validate_against_schema(
            new_doc,
            "bindings-v1.schema.json",
            error_code="INVALID_BINDINGS",
            context={"path": str(path)},
        )
        models.atomic_write_yaml(path, new_doc, acquire_lock=False)

    return {
        "workspace_id": workspace_id,
        "repository_id": repository_id,
        "environment": environment,
        **binding_entry,
    }


def unbind_repository(
    workspace_id: str,
    repository_id: str,
    environment: str | None = None,
    *,
    config_root: str | Path | None = None,
) -> bool:
    """Remove one environment binding (or all bindings for repository_id) in bindings.yaml."""
    path = _bindings_path(config_root)
    if not path.is_file():
        return False
    with models.locked_file(path, shared=False):
        doc = load_bindings_doc(config_root)
        workspaces = dict(doc.get("workspaces") or {})
        ws_entry = workspaces.get(workspace_id)
        if not isinstance(ws_entry, Mapping):
            return False
        repos_map = dict(ws_entry.get("repositories") or {})
        repo_entry = repos_map.get(repository_id)
        if not isinstance(repo_entry, Mapping):
            return False

        if environment is None:
            del repos_map[repository_id]
        else:
            envs_map = dict(repo_entry.get("environments") or {})
            if environment not in envs_map:
                return False
            del envs_map[environment]
            if envs_map:
                repos_map[repository_id] = {"environments": envs_map}
            else:
                del repos_map[repository_id]

        if repos_map:
            workspaces[workspace_id] = {"repositories": repos_map}
        else:
            del workspaces[workspace_id]

        new_doc = {"schema_version": 1, "workspaces": workspaces}
        models.validate_against_schema(
            new_doc,
            "bindings-v1.schema.json",
            error_code="INVALID_BINDINGS",
            context={"path": str(path)},
        )
        models.atomic_write_yaml(path, new_doc, acquire_lock=False)
        return True


def remove_workspace_bindings(workspace_id: str, *, config_root: str | Path | None = None) -> bool:
    """Remove all bindings for a workspace_id from bindings.yaml (used by detach-workspace)."""
    path = _bindings_path(config_root)
    if not path.is_file():
        return False
    with models.locked_file(path, shared=False):
        doc = load_bindings_doc(config_root, allow_legacy=True)
        if is_legacy_bindings_doc(doc):
            return False
        workspaces = dict(doc.get("workspaces") or {})
        if workspace_id not in workspaces:
            return False
        del workspaces[workspace_id]
        new_doc = {"schema_version": 1, "workspaces": workspaces}
        models.validate_against_schema(
            new_doc,
            "bindings-v1.schema.json",
            error_code="INVALID_BINDINGS",
            context={"path": str(path)},
        )
        models.atomic_write_yaml(path, new_doc, acquire_lock=False)
        return True


def _merge_excludes(*groups: Sequence[str] | None) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for group in groups:
        if not group:
            continue
        for item in group:
            val = str(item)
            if val not in seen:
                seen.add(val)
                ordered.append(val)
    return tuple(ordered)


def detect_execution_worktree(
    cwd: str | Path,
    *,
    config_root: str | Path | None = None,
    worktrees_root: str | Path | None = None,
) -> tuple[str, str, str, Path] | None:
    """If cwd lies inside <worktrees_root>/<workspace_id>/<execution_id>/<repository_id>, return that tuple."""
    wt_root = _worktrees_root(config_root, worktrees_root)
    target = Path(cwd).expanduser().resolve()
    try:
        rel = target.relative_to(wt_root)
    except ValueError:
        return None
    if len(rel.parts) < 3:
        return None
    ws_id, exec_id, repo_id = rel.parts[0], rel.parts[1], rel.parts[2]
    if not models.WORKSPACE_ID_RE.match(ws_id):
        return None
    checkout_root = (wt_root / ws_id / exec_id / repo_id).resolve()
    return ws_id, exec_id, repo_id, checkout_root


def _resolve_member_checkout_root(
    workspace_root: Path,
    workspace_id: str,
    repository_id: str,
    project_doc: Mapping[str, Any],
    *,
    config_root: str | Path | None = None,
) -> Path:
    reg = _try_load_project_registry(config_root)
    if isinstance(reg, Mapping):
        dev_ws = (reg.get("device_bindings") or {}).get(workspace_id)
        if isinstance(dev_ws, Mapping):
            dev_repo = (dev_ws.get("repositories") or {}).get(repository_id)
            if isinstance(dev_repo, Mapping) and dev_repo.get("project_root"):
                return Path(str(dev_repo["project_root"])).expanduser().resolve()
    repo_entry = _find_repo_entry(project_doc, repository_id)
    wb = repo_entry.get("workspace_binding") or {}
    if wb.get("type") == "member":
        rel = str(wb.get("path") or wb.get("name") or "")
        if not rel or rel in (".", "..") or "/" in rel or "\\" in rel:
            raise models.SshRemoteError(
                "INVALID_MEMBER_PATH",
                f"Repository '{repository_id}' has non-canonical workspace_binding path {rel!r}",
            )
        return (workspace_root / rel).resolve()
    raise models.SshRemoteError(
        "NONCANONICAL_WORKSPACE_BINDING",
        f"Repository '{repository_id}' is not bound as a canonical v4 direct member",
        {"repository_id": repository_id},
    )


def _infer_member_from_cwd(
    cwd: Path,
    workspace_root: Path,
    workspace_id: str,
    project_doc: Mapping[str, Any],
    *,
    config_root: str | Path | None = None,
) -> str | None:
    resolved_cwd = cwd.resolve()
    candidates: list[tuple[int, str]] = []
    for repo in project_doc.get("source_repositories") or []:
        if not isinstance(repo, Mapping) or not repo.get("id"):
            continue
        rid = str(repo["id"])
        try:
            root = _resolve_member_checkout_root(workspace_root, workspace_id, rid, project_doc, config_root=config_root)
        except models.SshRemoteError:
            continue
        if resolved_cwd == root or root in resolved_cwd.parents:
            candidates.append((len(root.parts), rid))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def _git_toplevel(path: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).expanduser().resolve()
    return None


def _derive_execution_mirror_root(base_mirror: str, execution_id: str, os_family: str) -> str:
    clean_exec = models.sanitize_relative_slug(execution_id, fallback="exec").replace("/", "-")
    base_clean = base_mirror.rstrip("/\\")
    if os_family == "windows":
        return f"{base_clean}__exec__{clean_exec}"
    return f"{base_clean}__exec__{clean_exec}"


def list_repository_bindings(
    *,
    workspace_root: str | Path | None = None,
    workspace_id: str | Path | None = None,
    config_root: str | Path | None = None,
) -> dict[str, Any]:
    """List workspace repositories with portable remote_execution markers and local machine bindings."""
    ws_root: Path | None = Path(workspace_root).expanduser().resolve() if workspace_root else None
    ws_id: str | None = str(workspace_id) if workspace_id else None
    if ws_root is None and ws_id is not None:
        ws_root = resolve_workspace_root_by_id(ws_id, config_root=config_root)
    if ws_root is None:
        ws_root = find_workspace_root_upward()

    project_doc: dict[str, Any] | None = None
    if ws_root is not None and _project_yaml_path(ws_root).is_file():
        project_doc = load_workspace_project(ws_root)
        ws_id = ws_id or str((project_doc.get("workspace") or {}).get("id") or "")

    bindings_doc = load_bindings_doc(config_root, allow_legacy=True)
    ws_bindings: Mapping[str, Any] = {}
    if not is_legacy_bindings_doc(bindings_doc) and ws_id:
        ws_bindings = ((bindings_doc.get("workspaces") or {}).get(ws_id) or {}).get("repositories") or {}

    machines = load_machines(config_root)
    repos_out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if project_doc is not None:
        for repo in project_doc.get("source_repositories") or []:
            if not isinstance(repo, Mapping) or not repo.get("id"):
                continue
            rid = str(repo["id"])
            seen_ids.add(rid)
            marker = repo.get("remote_execution")
            marker_dict = dict(marker) if isinstance(marker, Mapping) else None
            bound_envs = dict((ws_bindings.get(rid) or {}).get("environments") or {})
            env_names = sorted(set((marker_dict or {}).get("environments", {}).keys()) | set(bound_envs.keys()))
            env_rows: list[dict[str, Any]] = []
            for env_name in env_names:
                m_env = (marker_dict or {}).get("environments", {}).get(env_name)
                b_env = bound_envs.get(env_name)
                mid = b_env.get("machine_id") if isinstance(b_env, Mapping) else None
                env_rows.append(
                    {
                        "environment": env_name,
                        "is_default": bool(marker_dict and marker_dict.get("default_environment") == env_name),
                        "portable": dict(m_env) if isinstance(m_env, Mapping) else None,
                        "binding": dict(b_env) if isinstance(b_env, Mapping) else None,
                        "machine_registered": bool(mid and mid in machines),
                    }
                )
            repos_out.append(
                {
                    "repository_id": rid,
                    "marked": marker_dict is not None,
                    "mode": marker_dict.get("mode") if marker_dict else None,
                    "default_environment": marker_dict.get("default_environment") if marker_dict else None,
                    "environments": env_rows,
                }
            )

    for rid in sorted(set(ws_bindings.keys()) - seen_ids):
        bound_envs = dict((ws_bindings.get(rid) or {}).get("environments") or {})
        repos_out.append(
            {
                "repository_id": rid,
                "marked": False,
                "mode": None,
                "default_environment": None,
                "environments": [
                    {
                        "environment": env_name,
                        "is_default": False,
                        "portable": None,
                        "binding": dict(b_env),
                        "machine_registered": b_env.get("machine_id") in machines,
                    }
                    for env_name, b_env in sorted(bound_envs.items())
                ],
            }
        )

    return {
        "workspace_id": ws_id,
        "workspace_root": str(ws_root) if ws_root is not None else None,
        "repositories": repos_out,
    }


def resolve_target(
    *,
    workspace_root: str | Path | None = None,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    environment: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    local: bool = False,
    cwd: str | Path | None = None,
    config_root: str | Path | None = None,
    worktrees_root: str | Path | None = None,
) -> models.ResolvedTarget:
    """Resolve local checkout/worktree root, portable marker, and remote machine/mirror target."""
    if local and machine_id:
        raise models.SshRemoteError(
            "CONFLICTING_TARGET_OPTIONS",
            "Cannot combine --local with --machine",
            {"local": local, "machine_id": machine_id},
        )

    current_cwd = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    resolved_ws_root: Path | None = Path(workspace_root).expanduser().resolve() if workspace_root else None
    resolved_ws_id: str | None = workspace_id
    resolved_repo_id: str | None = repository_id
    resolved_exec_id: str | None = execution_id
    worktree_checkout: Path | None = None

    # 1. Detect active isolated execution worktree (~/.work-bundle/worktrees/<ws>/<exec>/<repo>)
    detected_wt = detect_execution_worktree(current_cwd, config_root=config_root, worktrees_root=worktrees_root)
    if detected_wt is not None:
        wt_ws_id, wt_exec_id, wt_repo_id, wt_checkout = detected_wt
        resolved_ws_id = resolved_ws_id or wt_ws_id
        resolved_exec_id = resolved_exec_id or wt_exec_id
        resolved_repo_id = resolved_repo_id or wt_repo_id
        worktree_checkout = wt_checkout
    elif resolved_exec_id is not None:
        if resolved_ws_id is None and resolved_ws_root is not None and _project_yaml_path(resolved_ws_root).is_file():
            resolved_ws_id = str((load_workspace_project(resolved_ws_root).get("workspace") or {}).get("id") or "")
        if resolved_ws_id and resolved_repo_id:
            candidate_wt = (_worktrees_root(config_root, worktrees_root) / resolved_ws_id / resolved_exec_id / resolved_repo_id).resolve()
            if not candidate_wt.is_dir():
                raise models.SshRemoteError(
                    "EXECUTION_WORKTREE_NOT_FOUND",
                    f"Execution worktree does not exist: {candidate_wt}",
                    {
                        "workspace_id": resolved_ws_id,
                        "execution_id": resolved_exec_id,
                        "repository_id": resolved_repo_id,
                    },
                )
            worktree_checkout = candidate_wt

    # 2. Resolve WorkBundle workspace metadata if present
    if resolved_ws_root is None and resolved_ws_id is not None:
        resolved_ws_root = resolve_workspace_root_by_id(resolved_ws_id, config_root=config_root)
    if resolved_ws_root is None and worktree_checkout is None:
        resolved_ws_root = find_workspace_root_upward(current_cwd)

    project_doc: dict[str, Any] | None = None
    if resolved_ws_root is not None and _project_yaml_path(resolved_ws_root).is_file():
        project_doc = load_workspace_project(resolved_ws_root)
        meta_ws_id = str((project_doc.get("workspace") or {}).get("id") or "")
        if resolved_ws_id and meta_ws_id and resolved_ws_id != meta_ws_id:
            raise models.SshRemoteError(
                "WORKSPACE_ID_MISMATCH",
                f"Specified workspace_id {resolved_ws_id!r} disagrees with metadata id {meta_ws_id!r}",
            )
        resolved_ws_id = resolved_ws_id or meta_ws_id

    # 3. Standalone non-WorkBundle fallback (--machine or --local outside any workspace)
    if project_doc is None and worktree_checkout is None:
        checkout_root = _git_toplevel(current_cwd) or current_cwd
        if local:
            return models.ResolvedTarget(
                target_name="local",
                machine=None,
                local_checkout_root=checkout_root,
                remote_mirror_root=str(checkout_root),
                is_local=True,
                mirror_slug=models.sanitize_relative_slug(checkout_root.name or "local"),
            )
        if not machine_id:
            raise models.SshRemoteError(
                "TARGET_NOT_SELECTED",
                "Not inside a WorkBundle workspace; pass --machine <machine_id> or --local.",
            )
        machines = load_machines(config_root)
        if machine_id not in machines:
            raise models.SshRemoteError(
                "MACHINE_NOT_FOUND",
                f"Machine '{machine_id}' is not registered",
                {"machine_id": machine_id},
            )
        machine = machines[machine_id]
        mirror_root = models.join_remote_path(machine.default_mirror_root, checkout_root.name, machine.os_family)
        return models.ResolvedTarget(
            target_name=machine_id,
            machine=machine,
            local_checkout_root=checkout_root,
            remote_mirror_root=mirror_root,
            is_local=False,
            mirror_slug=models.sanitize_relative_slug(checkout_root.name or machine_id),
        )

    # 4. WorkBundle workspace member resolution (never walk container root '.')
    if resolved_repo_id is None and project_doc is not None and resolved_ws_root is not None and resolved_ws_id:
        resolved_repo_id = _infer_member_from_cwd(
            current_cwd, resolved_ws_root, resolved_ws_id, project_doc, config_root=config_root
        )
        if resolved_repo_id is None:
            repos = [r for r in (project_doc.get("source_repositories") or []) if isinstance(r, Mapping) and r.get("id")]
            marked = [str(r["id"]) for r in repos if isinstance(r.get("remote_execution"), Mapping)]
            if len(marked) == 1:
                resolved_repo_id = marked[0]
            elif len(repos) == 1:
                resolved_repo_id = str(repos[0]["id"])
            else:
                raise models.SshRemoteError(
                    "REPOSITORY_NOT_SELECTED",
                    "Multiple repositories exist in this WorkBundle workspace; pass --repo <repository_id> or run inside a member checkout.",
                    {"workspace_id": resolved_ws_id, "repositories": [str(r["id"]) for r in repos]},
                )

    if worktree_checkout is not None:
        checkout_root = worktree_checkout
    elif project_doc is not None and resolved_ws_root is not None and resolved_ws_id and resolved_repo_id:
        checkout_root = _resolve_member_checkout_root(
            resolved_ws_root, resolved_ws_id, resolved_repo_id, project_doc, config_root=config_root
        )
    else:
        raise models.SshRemoteError(
            "CHECKOUT_NOT_RESOLVED",
            "Unable to resolve canonical repository checkout root or execution worktree",
        )

    # Read portable remote_execution marker if present
    marker: dict[str, Any] | None = None
    if project_doc is not None and resolved_repo_id is not None:
        repo_entry = _find_repo_entry(project_doc, resolved_repo_id)
        raw_marker = repo_entry.get("remote_execution")
        if isinstance(raw_marker, Mapping):
            marker = validate_repository_remote_execution(raw_marker)

    # Resolve environment name
    bindings_doc = load_bindings_doc(config_root)
    repo_bindings = (
        ((bindings_doc.get("workspaces") or {}).get(resolved_ws_id or "") or {})
        .get("repositories", {})
        .get(resolved_repo_id or "", {})
        .get("environments", {})
    )

    chosen_env = environment
    if chosen_env is not None:
        models.validate_env_key(chosen_env, "environment")
    elif marker is not None:
        chosen_env = str(marker["default_environment"])
    elif len(repo_bindings) == 1:
        chosen_env = next(iter(repo_bindings))

    portable_env = (marker.get("environments") or {}).get(chosen_env, {}) if (marker and chosen_env) else {}

    if local:
        excludes = _merge_excludes(portable_env.get("sync_excludes"))
        return models.ResolvedTarget(
            target_name=resolved_repo_id or "local",
            machine=None,
            local_checkout_root=checkout_root,
            remote_mirror_root=str(checkout_root),
            is_local=True,
            sync_excludes=excludes,
            preferred_sync="auto",
            workspace_id=resolved_ws_id,
            workspace_root=resolved_ws_root,
            repository_id=resolved_repo_id,
            environment=chosen_env,
            execution_id=resolved_exec_id,
            is_execution_mirror=bool(resolved_exec_id),
        )

    machines = load_machines(config_root)

    # Direct --machine override inside workspace
    if machine_id is not None:
        if machine_id not in machines:
            raise models.SshRemoteError(
                "MACHINE_NOT_FOUND",
                f"Machine '{machine_id}' is not registered",
                {"machine_id": machine_id},
            )
        machine = machines[machine_id]
        declared_os = portable_env.get("os_family")
        if declared_os and declared_os != machine.os_family:
            raise models.SshRemoteError(
                "OS_MISMATCH",
                f"Environment '{chosen_env}' requires os_family={declared_os!r}, but machine '{machine_id}' has {machine.os_family!r}",
                {"environment": chosen_env, "required_os": declared_os, "machine_id": machine_id, "machine_os": machine.os_family},
            )
        bound = repo_bindings.get(chosen_env or "", {})
        if bound.get("machine_id") == machine_id:
            base_mirror = str(bound["remote_mirror_root"])
            pref_sync = bound.get("preferred_sync") or portable_env.get("preferred_sync") or "auto"
            excludes = _merge_excludes(portable_env.get("sync_excludes"), bound.get("sync_excludes"))
        else:
            ws_slug = str((project_doc or {}).get("workspace", {}).get("slug") or resolved_ws_id or "ws")
            rel = f"{models.sanitize_relative_slug(ws_slug)}/{resolved_repo_id or checkout_root.name}/{chosen_env or machine_id}"
            base_mirror = models.join_remote_path(machine.default_mirror_root, rel, machine.os_family)
            pref_sync = portable_env.get("preferred_sync") or "auto"
            excludes = _merge_excludes(portable_env.get("sync_excludes"))

        is_exec = bool(resolved_exec_id)
        mirror_root = (
            _derive_execution_mirror_root(base_mirror, resolved_exec_id, machine.os_family)
            if is_exec and resolved_exec_id
            else base_mirror
        )
        return models.ResolvedTarget(
            target_name=f"{resolved_repo_id or machine_id}.{chosen_env}" if chosen_env else machine_id,
            machine=machine,
            local_checkout_root=checkout_root,
            remote_mirror_root=mirror_root,
            is_local=False,
            sync_excludes=excludes,
            preferred_sync=pref_sync,
            workspace_id=resolved_ws_id,
            workspace_root=resolved_ws_root,
            repository_id=resolved_repo_id,
            environment=chosen_env,
            execution_id=resolved_exec_id,
            is_execution_mirror=is_exec,
        )

    # Binding lookup by (workspace_id, repository_id, environment)
    if not chosen_env:
        raise models.SshRemoteError(
            "ENVIRONMENT_NOT_SELECTED",
            f"No default environment declared or bound for repository '{resolved_repo_id}'; pass --env or --machine.",
            {"workspace_id": resolved_ws_id, "repository_id": resolved_repo_id},
        )
    if chosen_env not in repo_bindings:
        raise models.SshRemoteError(
            "BINDING_NOT_FOUND",
            f"No device-local binding for ({resolved_ws_id}, {resolved_repo_id}, {chosen_env}). Run 'remote.py repo-bind'.",
            {"workspace_id": resolved_ws_id, "repository_id": resolved_repo_id, "environment": chosen_env},
        )
    bound = repo_bindings[chosen_env]
    bound_mid = str(bound["machine_id"])
    if bound_mid not in machines:
        raise models.SshRemoteError(
            "MACHINE_NOT_FOUND",
            f"Bound machine '{bound_mid}' for ({resolved_repo_id}, {chosen_env}) is not registered",
            {"machine_id": bound_mid, "repository_id": resolved_repo_id, "environment": chosen_env},
        )
    machine = machines[bound_mid]
    declared_os = portable_env.get("os_family")
    if declared_os and declared_os != machine.os_family:
        raise models.SshRemoteError(
            "OS_MISMATCH",
            f"Environment '{chosen_env}' requires os_family={declared_os!r}, but bound machine '{bound_mid}' has {machine.os_family!r}",
            {"environment": chosen_env, "required_os": declared_os, "machine_id": bound_mid, "machine_os": machine.os_family},
        )

    base_mirror = str(bound["remote_mirror_root"])
    is_exec = bool(resolved_exec_id)
    mirror_root = (
        _derive_execution_mirror_root(base_mirror, resolved_exec_id, machine.os_family)
        if is_exec and resolved_exec_id
        else base_mirror
    )
    pref_sync = bound.get("preferred_sync") or portable_env.get("preferred_sync") or "auto"
    excludes = _merge_excludes(portable_env.get("sync_excludes"), bound.get("sync_excludes"))

    return models.ResolvedTarget(
        target_name=f"{resolved_repo_id}.{chosen_env}",
        machine=machine,
        local_checkout_root=checkout_root,
        remote_mirror_root=mirror_root,
        is_local=False,
        sync_excludes=excludes,
        preferred_sync=pref_sync,
        workspace_id=resolved_ws_id,
        workspace_root=resolved_ws_root,
        repository_id=resolved_repo_id,
        environment=chosen_env,
        execution_id=resolved_exec_id,
        is_execution_mirror=is_exec,
    )


def _normalize_env_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"env-{cleaned}" if cleaned else "default"
    return cleaned


def migrate_legacy_bindings(
    *,
    config_root: str | Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Upgrade legacy workspace_root-keyed bindings.yaml to (workspace_id, repository_id, env)."""
    path = _bindings_path(config_root)
    if not path.is_file():
        return {
            "legacy_detected": False,
            "migrated": [],
            "skipped": [],
            "unresolved": [],
            "written": False,
        }

    with models.locked_file(path, shared=False):
        raw_doc = load_bindings_doc(config_root, allow_legacy=True)
        if not is_legacy_bindings_doc(raw_doc):
            return {
                "legacy_detected": False,
                "migrated": [],
                "skipped": [],
                "unresolved": [],
                "written": False,
            }

        migrated: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        new_workspaces: dict[str, dict[str, Any]] = {}
        now = models.utc_now_rfc3339()

        for ws_key, ws_entry in (raw_doc.get("workspaces") or {}).items():
            if not isinstance(ws_entry, Mapping):
                unresolved.append({"legacy_key": str(ws_key), "reason": "workspace entry is not a mapping"})
                continue

            # Preserve any already-canonical entries verbatim.
            if models.WORKSPACE_ID_RE.match(str(ws_key)) and isinstance(ws_entry.get("repositories"), Mapping):
                new_workspaces[str(ws_key)] = dict(ws_entry)
                skipped.append({"workspace_id": str(ws_key), "reason": "already canonical"})
                continue

            ws_root_str = str(ws_entry.get("workspace_root") or ws_key)
            ws_root = Path(ws_root_str).expanduser()
            project_path = ws_root / ".work-bundle" / "project.yaml"
            if not project_path.is_file():
                unresolved.append(
                    {
                        "legacy_workspace": ws_root_str,
                        "reason": "missing .work-bundle/project.yaml; cannot resolve canonical workspace_id",
                    }
                )
                continue

            try:
                project_doc = models.load_yaml_unique(project_path)
            except models.SshRemoteError as exc:
                unresolved.append({"legacy_workspace": ws_root_str, "reason": exc.message})
                continue

            ws_id = str((project_doc.get("workspace") or {}).get("id") or "")
            if not models.WORKSPACE_ID_RE.match(ws_id):
                unresolved.append({"legacy_workspace": ws_root_str, "reason": "invalid or missing workspace.id"})
                continue

            member_by_path: dict[Path, str] = {}
            all_repo_ids: list[str] = []
            for repo in project_doc.get("source_repositories") or []:
                if not isinstance(repo, Mapping) or not repo.get("id"):
                    continue
                rid = str(repo["id"])
                all_repo_ids.append(rid)
                try:
                    mroot = _resolve_member_checkout_root(ws_root.resolve(), ws_id, rid, project_doc, config_root=config_root)
                    member_by_path[mroot] = rid
                except models.SshRemoteError:
                    pass

            targets = ws_entry.get("targets")
            if not isinstance(targets, Mapping):
                unresolved.append({"legacy_workspace": ws_root_str, "reason": "no targets mapping"})
                continue

            for target_name, t_entry in targets.items():
                if not isinstance(t_entry, Mapping):
                    unresolved.append({"legacy_workspace": ws_root_str, "target_name": str(target_name), "reason": "invalid entry"})
                    continue
                raw_checkout = t_entry.get("local_checkout_root")
                resolved_repo: str | None = None
                if isinstance(raw_checkout, str) and raw_checkout.strip():
                    checkout_p = Path(raw_checkout).expanduser().resolve()
                    if checkout_p in member_by_path:
                        resolved_repo = member_by_path[checkout_p]
                    else:
                        for mroot, rid in member_by_path.items():
                            if mroot in checkout_p.parents:
                                resolved_repo = rid
                                break
                if resolved_repo is None and len(all_repo_ids) == 1:
                    resolved_repo = all_repo_ids[0]
                if resolved_repo is None:
                    unresolved.append(
                        {
                            "legacy_workspace": ws_root_str,
                            "target_name": str(target_name),
                            "reason": "could not match local_checkout_root to a declared workspace member",
                        }
                    )
                    continue

                env_key = _normalize_env_key(str(target_name))
                ws_out = new_workspaces.setdefault(ws_id, {"repositories": {}})
                repo_out = ws_out["repositories"].setdefault(resolved_repo, {"environments": {}})
                b_entry: dict[str, Any] = {
                    "machine_id": str(t_entry["machine_id"]),
                    "remote_mirror_root": str(t_entry["remote_mirror_root"]),
                    "updated_at": now,
                }
                if t_entry.get("preferred_sync") in models.VALID_SYNC_MODES:
                    b_entry["preferred_sync"] = str(t_entry["preferred_sync"])
                if isinstance(t_entry.get("sync_excludes"), list) and t_entry["sync_excludes"]:
                    b_entry["sync_excludes"] = [str(x) for x in t_entry["sync_excludes"] if str(x)]
                repo_out["environments"][env_key] = b_entry
                migrated.append(
                    {
                        "legacy_target": str(target_name),
                        "workspace_id": ws_id,
                        "repository_id": resolved_repo,
                        "environment": env_key,
                        "machine_id": b_entry["machine_id"],
                    }
                )

        new_doc = {"schema_version": 1, "workspaces": new_workspaces}
        models.validate_against_schema(
            new_doc,
            "bindings-v1.schema.json",
            error_code="INVALID_BINDINGS",
            context={"path": str(path)},
        )

        written = False
        if not dry_run:
            backup_path = path.parent / "bindings.yaml.legacy.bak"
            if not backup_path.exists():
                models._platform_runtime.atomic_replace_bytes(backup_path, path.read_bytes(), mode=0o600)
            models.atomic_write_yaml(path, new_doc, acquire_lock=False)
            written = True

        return {
            "legacy_detected": True,
            "migrated": migrated,
            "skipped": skipped,
            "unresolved": unresolved,
            "written": written,
        }


def empty_ledger() -> dict[str, Any]:
    """Return an empty resource-ledger-v1 compliant document."""
    return {
        "schema_version": 1,
        "updated_at": models.utc_now_rfc3339(),
        "mirrors": {},
        "temp_files": {},
        "jobs": {},
        "tunnels": {},
        "connections": {},
        "pending_cleanups": {},
    }


def load_ledger(config_root: str | Path | None = None) -> dict[str, Any]:
    """Read resource-ledger.json strictly read-only without creating files or directories."""
    path = _ledger_path(config_root)
    if not path.is_file():
        return empty_ledger()
    doc = models.load_json_object(path, error_code="INVALID_RESOURCE_LEDGER")
    models.validate_against_schema(
        doc,
        "resource-ledger-v1.schema.json",
        error_code="INVALID_RESOURCE_LEDGER",
        context={"path": str(path)},
    )
    return doc


def mutate_ledger(
    mutator: Callable[[dict[str, Any]], _T],
    *,
    config_root: str | Path | None = None,
) -> _T:
    """Atomically lock, load, mutate, validate, and persist resource-ledger.json."""
    path = _ledger_path(config_root)
    with models.locked_file(path, shared=False):
        ledger = load_ledger(config_root)
        result = mutator(ledger)
        ledger["updated_at"] = models.utc_now_rfc3339()
        models.validate_against_schema(
            ledger,
            "resource-ledger-v1.schema.json",
            error_code="INVALID_RESOURCE_LEDGER",
            context={"path": str(path)},
        )
        models.atomic_write_json(path, ledger, acquire_lock=False)
        return result


class RemoteRegistry:
    """Object facade bound to one config_root for machine, marker, binding, and ledger persistence."""

    def __init__(self, config_root: str | Path | None = None) -> None:
        self.config_root = models.resolve_config_root(config_root)

    def load_machines(self) -> dict[str, models.MachineSpec]:
        return load_machines(self.config_root)

    def list_machines(self) -> list[models.MachineSpec]:
        return list_machines(self.config_root)

    def register_machine(self, machine: models.MachineSpec | Mapping[str, Any] | None = None, **kwargs: Any) -> models.MachineSpec:
        return register_machine(machine, config_root=self.config_root, **kwargs)

    def remove_machine(self, machine_id: str) -> bool:
        return remove_machine(machine_id, config_root=self.config_root)

    def mark_repository(self, workspace_root: str | Path, repository_id: str, **kwargs: Any) -> dict[str, Any]:
        return mark_repository(workspace_root, repository_id, **kwargs)

    def unmark_repository(self, workspace_root: str | Path, repository_id: str, **kwargs: Any) -> dict[str, Any] | None:
        return unmark_repository(workspace_root, repository_id, **kwargs)

    def bind_repository(
        self,
        workspace_id: str,
        repository_id: str,
        environment: str,
        machine_id: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return bind_repository(
            workspace_id,
            repository_id,
            environment,
            machine_id,
            config_root=self.config_root,
            **kwargs,
        )

    def unbind_repository(self, workspace_id: str, repository_id: str, environment: str | None = None) -> bool:
        return unbind_repository(workspace_id, repository_id, environment, config_root=self.config_root)

    def list_repository_bindings(
        self,
        *,
        workspace_root: str | Path | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return list_repository_bindings(
            workspace_root=workspace_root,
            workspace_id=workspace_id,
            config_root=self.config_root,
        )

    def resolve_target(self, **kwargs: Any) -> models.ResolvedTarget:
        return resolve_target(config_root=self.config_root, **kwargs)

    def migrate_legacy_bindings(self, *, dry_run: bool = False) -> dict[str, Any]:
        return migrate_legacy_bindings(config_root=self.config_root, dry_run=dry_run)

    def load_ledger(self) -> dict[str, Any]:
        return load_ledger(self.config_root)

    def mutate_ledger(self, mutator: Callable[[dict[str, Any]], _T]) -> _T:
        return mutate_ledger(mutator, config_root=self.config_root)
