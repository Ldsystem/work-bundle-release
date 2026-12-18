from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import yaml

# Load the sibling module by path: both script families expose a top-level
# `core.py`, and shared Python harnesses must not bind this helper to the other one.
_core_spec = importlib.util.spec_from_file_location("_work_bundle_core", Path(__file__).with_name("core.py"))
if _core_spec is None or _core_spec.loader is None:
    raise ImportError("cannot load Work-Bundle core")
_work_bundle_core = importlib.util.module_from_spec(_core_spec)
_core_spec.loader.exec_module(_work_bundle_core)
out = _work_bundle_core.out
WBArgumentParser = _work_bundle_core.WBArgumentParser
utc_now_rfc3339 = _work_bundle_core.utc_now_rfc3339
work_bundle_config_root = _work_bundle_core.work_bundle_config_root
from workspace_resources import _load_yaml
from invocation_observation import report_workspace
from platform_runtime import contains_link_like_component, is_link_like
from branch_policy import BranchPolicyError, require_nonprotected_working_branch, resolve_branch_policy


def resolve_working_workspace(start: Path, *, workspace_id: str | None = None) -> Path | None:
    """Resolve portable workspace root from a workspace, member, or bound worktree."""
    current = Path(os.path.abspath(start.expanduser()))
    if not is_link_like(current) and current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        metadata = candidate / ".work-bundle/project.yaml"
        if metadata.is_file():
            if is_link_like(candidate) or contains_link_like_component(metadata, anchor=candidate):
                return None
            return candidate.resolve()
    config_root = Path(os.environ.get("WB_CONFIG_ROOT", Path.home() / ".work-bundle")).expanduser()
    bootstrap = config_root / "bootstrap.yaml"
    if not bootstrap.is_file():
        return None
    try:
        bootstrap_data = _load_yaml(bootstrap.read_text(encoding="utf-8"))
        registry_value = bootstrap_data.get("project_registry") if isinstance(bootstrap_data, Mapping) else None
        if not isinstance(registry_value, str):
            return None
        registry = Path(registry_value.replace("$work_bundle_config_root", str(config_root))).expanduser().resolve()
        registry_data = _load_yaml(registry.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(registry_data, Mapping):
        return None
    bindings = registry_data.get("device_bindings")
    if not isinstance(bindings, Mapping):
        return None
    candidates = bindings.items() if workspace_id is None else [(workspace_id, bindings.get(workspace_id))]
    for identity, raw in candidates:
        if not isinstance(raw, Mapping):
            continue
        root_value = raw.get("workspace_root")
        if not isinstance(root_value, str):
            continue
        raw_root = Path(root_value).expanduser()
        if is_link_like(raw_root):
            continue
        root = raw_root.resolve()
        metadata = root / ".work-bundle/project.yaml"
        if (
            not metadata.is_file()
            or is_link_like(root)
            or contains_link_like_component(metadata, anchor=root)
        ):
            continue
        if workspace_id is not None and identity == workspace_id:
            return root
        repositories = raw.get("repositories", [])
        raw_locators = [root_value]
        repository_values = repositories.values() if isinstance(repositories, Mapping) else repositories
        if isinstance(repository_values, (list, tuple)) or hasattr(repository_values, "__iter__"):
            raw_locators.extend(
                str(item["project_root"])
                for item in repository_values
                if isinstance(item, Mapping) and isinstance(item.get("project_root"), str)
            )
        for raw_locator in raw_locators:
            unresolved = Path(raw_locator).expanduser()
            if is_link_like(unresolved):
                continue
            locator = unresolved.resolve()
            anchor = next(
                (
                    candidate
                    for candidate in (current, *current.parents)
                    if not is_link_like(candidate) and candidate.resolve() == locator
                ),
                None,
            )
            if anchor is not None and not contains_link_like_component(current, anchor=anchor):
                return root
    return None


_ORCHESTRATION_MODULE_CACHE: dict[tuple[str, str], object] = {}


@contextmanager
def _orchestration_context():
    orch_dir = Path(__file__).resolve().parents[1] / "orchestration"
    prior_path, prior_core = sys.path[:], sys.modules.get("core")
    loaded_file = getattr(prior_core, "__file__", None) if prior_core is not None else None
    loaded_path = Path(loaded_file) if isinstance(loaded_file, str) and loaded_file else None
    swapped_core = prior_core is not None and (loaded_path is None or orch_dir not in loaded_path.parents)
    try:
        if not sys.path or sys.path[0] != str(orch_dir):
            sys.path.insert(0, str(orch_dir))
        if swapped_core:
            sys.modules.pop("core", None)
        yield orch_dir
    finally:
        sys.path[:] = prior_path
        if swapped_core:
            if prior_core is None:
                sys.modules.pop("core", None)
            else:
                sys.modules["core"] = prior_core
        elif prior_core is None and "core" in sys.modules:
            sys.modules.pop("core", None)


def _load_orchestration_module(filename: str, *, alias: str):
    key = (filename, alias)
    cached = _ORCHESTRATION_MODULE_CACHE.get(key)
    if cached is not None:
        return cached
    module_path = Path(__file__).resolve().parents[1] / "orchestration" / filename
    spec = importlib.util.spec_from_file_location(alias, module_path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _ORCHESTRATION_MODULE_CACHE[key] = module
    return module


OWNERS = frozenset({"work-bundle", "harness", "user"})
KINDS = frozenset({"worktree", "existing"})
CLEANUP_POLICIES = frozenset({"after_integration", "manual"})
LIFECYCLE_STATUSES = frozenset({"active", "integrated", "discarded", "retired"})
TERMINAL_LIFECYCLE_STATUSES = frozenset({"integrated", "discarded", "retired"})
HYDRATION_STRATEGIES = frozenset({"regenerate", "copy", "credential-inject", "symlink-readonly", "omit"})
SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SECRET_SUFFIXES = frozenset({".key", ".pem", ".secret", ".p12", ".pfx"})


class ExecutionWorkspaceError(RuntimeError):
    def __init__(self, code: str, result: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.result = result or {}


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=False)
    if check and result.returncode:
        raise ExecutionWorkspaceError(
            "WB_EXECUTION_GIT_FAILED",
            {"git_exit_code": result.returncode, "git_error": (result.stderr.strip() or "git failed")[:300]},
        )
    return result.stdout.strip()


def _require_working_branch(branch: str, repository: dict[str, object] | None = None) -> str:
    policy = resolve_branch_policy(repository or {"default_branch": branch})
    try:
        return require_nonprotected_working_branch(branch, release_branch=policy["release_branch"],
                                                   protected_patterns=policy["protected_patterns"])
    except BranchPolicyError as error:
        raise ExecutionWorkspaceError(error.code, error.details) from error


def _selected_repository(workspace_root: Path, workspace_id: str, repository_id: str,
                         *, with_binding: bool = False) -> tuple[dict[str, object], dict[str, object]]:
    import infrastructure
    try:
        document = infrastructure.load_workspace_metadata(workspace_root)
        if document["workspace"]["id"] != workspace_id:
            raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
        matches = [row for row in document["source_repositories"] if row["id"] == repository_id]
        if len(matches) != 1:
            raise ExecutionWorkspaceError("WB_EXECUTION_REPOSITORY_MISMATCH")
        local = {}
        if with_binding:
            registry = infrastructure.load_project_registry(config_root=work_bundle_config_root())
            infrastructure.join_workspace_binding(document, registry, expected_workspace_root=workspace_root)
            local = registry['device_bindings'][workspace_id]['repositories'].get(repository_id) or {}
        return dict(matches[0]), dict(local)
    except infrastructure.InfrastructureError as error:
        raise ExecutionWorkspaceError(error.code) from error


def _safe_component(value: str, field: str) -> str:
    if not SAFE_COMPONENT.fullmatch(value):
        raise ExecutionWorkspaceError("WB_EXECUTION_ID_INVALID", {"field": field})
    return value


def _relative_path(value: object) -> Path:
    raw = str(value or "").strip()
    candidate = Path(raw)
    if not raw or candidate.is_absolute() or ".." in candidate.parts or candidate == Path("."):
        raise ExecutionWorkspaceError("WB_EXECUTION_HYDRATION_PATH_INVALID", {"path": raw})
    return candidate


def default_runtime_root() -> Path:
    return work_bundle_config_root() / "worktrees"


def _inside(root: Path, candidate: Path) -> bool:
    root = root.resolve()
    candidate = candidate.resolve(strict=False)
    return candidate == root or root in candidate.parents


def workspace_path(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
) -> Path:
    parts = (
        _safe_component(workspace_id, "workspace_id"),
        _safe_component(execution_id, "execution_id"),
        _safe_component(repository_id, "repository_id"),
    )
    root = runtime_root.expanduser().resolve()
    candidate = root / parts[0] / parts[1] / parts[2]
    if any(path.is_symlink() for path in (root / parts[0], root / parts[0] / parts[1], candidate)):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if not _inside(root, candidate):
        raise ExecutionWorkspaceError("WB_EXECUTION_RUNTIME_PATH_ESCAPE")
    return candidate.resolve(strict=False)


def state_path(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
) -> Path:
    target = workspace_path(runtime_root, workspace_id, execution_id, repository_id)
    root = runtime_root.expanduser().resolve()
    candidate = target.parent / ".state" / f"{target.name}.json"
    if candidate.parent.is_symlink() or candidate.is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if not _inside(root, candidate):
        raise ExecutionWorkspaceError("WB_EXECUTION_RUNTIME_PATH_ESCAPE")
    return candidate.resolve(strict=False)


def _is_secret_copy_path(path: Path) -> bool:
    lowered = [part.lower() for part in path.parts]
    name = path.name.lower()
    return (
        any(part in {"credential", "credentials", "secret", "secrets"} for part in lowered)
        or name == ".env"
        or name.startswith(".env.")
        or path.suffix.lower() in SECRET_SUFFIXES
    )


def hydrate_workspace(source_root: Path, target_root: Path, profile: dict[str, object]) -> list[dict[str, str]]:
    """Apply only explicitly safe hydration and classify deferred strategies.

    Credential-inject entries are deliberately never opened. Regeneration is
    reported for the owning tool/project setup to perform in the isolated root.
    """
    source_root = source_root.expanduser().resolve()
    target_root = target_root.expanduser().resolve()
    entries = profile.get("hydrate", [])
    if entries is None:
        entries = []
    if not isinstance(entries, list):
        raise ExecutionWorkspaceError("WB_EXECUTION_HYDRATION_PROFILE_INVALID")
    report: list[dict[str, str]] = []
    for index, raw_entry in enumerate(entries):
        if not isinstance(raw_entry, dict):
            raise ExecutionWorkspaceError("WB_EXECUTION_HYDRATION_ENTRY_INVALID", {"index": index})
        relative = _relative_path(raw_entry.get("path"))
        strategy = str(raw_entry.get("strategy") or "")
        if strategy not in HYDRATION_STRATEGIES:
            raise ExecutionWorkspaceError("WB_EXECUTION_HYDRATION_STRATEGY_INVALID", {"index": index})
        public = {"path": relative.as_posix(), "strategy": strategy}
        if strategy == "regenerate":
            report.append({**public, "classification": "regenerate-required"})
            continue
        if strategy == "credential-inject":
            report.append({**public, "classification": "credential-boundary-required"})
            continue
        if strategy == "omit":
            report.append({**public, "classification": "omitted"})
            continue

        sensitivity = str(raw_entry.get("sensitivity") or "")
        if sensitivity != "non-secret" or _is_secret_copy_path(relative):
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_HYDRATION_SECRET_COPY_FORBIDDEN",
                {"index": index, "path": relative.as_posix()},
            )
        if relative.parts[0] == ".codegraph":
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_CODEGRAPH_SHARED_STATE_FORBIDDEN",
                {"index": index, "path": relative.as_posix()},
            )
        source = source_root / relative
        destination = target_root / relative
        if not _inside(source_root, source) or not _inside(target_root, destination):
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_HYDRATION_PATH_ESCAPE",
                {"index": index, "path": relative.as_posix()},
            )
        if not source.is_file() or source.is_symlink():
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_HYDRATION_SOURCE_INVALID",
                {"index": index, "path": relative.as_posix()},
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_HYDRATION_COLLISION",
                {"index": index, "path": relative.as_posix()},
            )
        if strategy == "copy":
            shutil.copy2(source, destination, follow_symlinks=False)
            report.append({**public, "classification": "copied-non-secret"})
            continue
        if raw_entry.get("concurrent_safe") is not True:
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_SYMLINK_SAFETY_UNPROVEN",
                {"index": index, "path": relative.as_posix()},
            )
        if source.stat().st_mode & 0o222:
            raise ExecutionWorkspaceError(
                "WB_EXECUTION_SYMLINK_SOURCE_WRITABLE",
                {"index": index, "path": relative.as_posix()},
            )
        destination.symlink_to(source)
        report.append({**public, "classification": "symlinked-readonly"})
    return report


def load_hydration_profile(workspace_root: Path, profile_name: str) -> dict[str, object]:
    metadata_path = workspace_root.expanduser().resolve() / ".work-bundle" / "project.yaml"
    if not metadata_path.is_file():
        raise ExecutionWorkspaceError("WB_PROJECT_METADATA_MISSING")
    try:
        document = _load_yaml(metadata_path.read_text(encoding="utf-8"))
    except (ValueError, TypeError, SyntaxError):
        raise ExecutionWorkspaceError("WB_PROJECT_METADATA_INVALID") from None
    if not isinstance(document, dict):
        raise ExecutionWorkspaceError("WB_PROJECT_METADATA_INVALID")
    profiles = document.get("execution_workspace_profiles")
    if not isinstance(profiles, dict) or not isinstance(profiles.get(profile_name), dict):
        raise ExecutionWorkspaceError("WB_EXECUTION_HYDRATION_PROFILE_MISSING", {"profile": profile_name})
    return dict(profiles[profile_name])


def _worktree_entries(source_repository: Path) -> list[dict[str, str]]:
    output = _git("-C", str(source_repository), "worktree", "list", "--porcelain")
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in [*output.splitlines(), ""]:
        if not line:
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        current[key] = value
    return entries


def _git_identity(
    source_repository: Path,
    target: Path,
    *,
    entries: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    target = target.resolve()
    worktrees = entries if entries is not None else _worktree_entries(source_repository)
    entry = next(
        (item for item in worktrees if Path(item.get("worktree", "")).resolve() == target),
        None,
    )
    if entry is None:
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    parsed = _git(
        "-C", str(target), "rev-parse", "--path-format=absolute",
        "--git-common-dir", "--git-dir", "HEAD",
    ).splitlines()
    if len(parsed) == 3:
        common_raw, git_dir_raw, head = parsed
    else:
        common_raw = _git("-C", str(target), "rev-parse", "--path-format=absolute", "--git-common-dir")
        git_dir_raw = _git("-C", str(target), "rev-parse", "--path-format=absolute", "--git-dir")
        head = _git("-C", str(target), "rev-parse", "HEAD")
    return {
        "source_repository": str(source_repository.resolve()),
        "git_common_dir": str(Path(common_raw).resolve()),
        "git_dir": str(Path(git_dir_raw).resolve()),
        "head": head,
        "branch_ref": entry.get("branch", ""),
    }


def _write_state(path: Path, state: dict[str, object], identity: dict[str, str]) -> None:
    _work_bundle_core.atomic_write_text(path,
        json.dumps({"execution_workspace_state": state, "git_identity": identity}, indent=2, sort_keys=True) + "\n")


def prepare_worktree(
    source_repository: Path,
    *,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    branch: str,
    created_for: str,
    runtime_root: Path | None = None,
    cleanup_policy: str = "after_integration",
    hydration_profile: str = "default",
    profile: dict[str, object] | None = None,
    workspace_root: Path | None = None,
    flow_id: str | None = None,
) -> dict[str, object]:
    source_repository = source_repository.expanduser().resolve()
    authority = Path(workspace_root).expanduser().resolve() if workspace_root else resolve_working_workspace(source_repository, workspace_id=workspace_id)
    if authority is not None:
        report_workspace(authority)
    repository = None
    if authority is not None and (authority / ".work-bundle/project.yaml").is_file():
        repository, _ = _selected_repository(authority, workspace_id, repository_id)
    branch = _require_working_branch(branch, repository)
    runtime_root = (runtime_root or default_runtime_root()).expanduser().resolve()
    target = workspace_path(runtime_root, workspace_id, execution_id, repository_id)
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    if cleanup_policy not in CLEANUP_POLICIES:
        raise ExecutionWorkspaceError("WB_EXECUTION_CLEANUP_POLICY_INVALID")
    if not source_repository.is_dir():
        raise ExecutionWorkspaceError("WB_EXECUTION_SOURCE_MISSING")
    if target.exists() or target.is_symlink() or record.exists():
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_COLLISION", {"path": str(target)})
    branch_exists = subprocess.run(
        ["git", "-C", str(source_repository), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        text=True,
        capture_output=True,
        check=False,
    ).returncode == 0
    if branch_exists or any(item.get("branch") == f"refs/heads/{branch}" for item in _worktree_entries(source_repository)):
        raise ExecutionWorkspaceError("WB_EXECUTION_BRANCH_CONFLICT", {"branch": branch})
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _git("-C", str(source_repository), "worktree", "add", "-b", branch, str(target), "HEAD")
        identity = _git_identity(source_repository, target)
        hydration = hydrate_workspace(source_repository, target, profile or {"hydrate": []})
        state: dict[str, object] = {
            "id": execution_id,
            "kind": "worktree",
            "owner": "work-bundle",
            "repository_id": repository_id,
            "path": str(target),
            "branch": branch,
            "created_for": created_for,
            "cleanup_policy": cleanup_policy,
            "hydration_profile": hydration_profile,
            "created_at": utc_now_rfc3339(),
            "lifecycle_status": "active",
            "terminal_evidence": None,
            "terminal_recorded_at": None,
        }
        _write_state(record, state, identity)
    except Exception:
        if target.exists():
            subprocess.run(
                ["git", "-C", str(source_repository), "worktree", "remove", "--force", str(target)],
                text=True,
                capture_output=True,
                check=False,
            )
        subprocess.run(
            ["git", "-C", str(source_repository), "branch", "-D", branch],
            text=True,
            capture_output=True,
            check=False,
        )
        record.unlink(missing_ok=True)
        raise
    return {
        "status": "prepared",
        "execution_workspace_state": state,
        "git_identity": identity,
        "hydration": hydration,
        "setup": list((profile or {}).get("setup", [])) if isinstance((profile or {}).get("setup", []), list) else [],
        "baseline": list((profile or {}).get("baseline", [])) if isinstance((profile or {}).get("baseline", []), list) else [],
        "state_path": str(record),
    }


def register_existing(
    path: Path,
    *,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    created_for: str,
    owner: str,
    runtime_root: Path | None = None,
    cleanup_policy: str = "manual",
    hydration_profile: str = "default",
    workspace_root: Path | None = None,
) -> dict[str, object]:
    """Record an existing harness/user workspace without taking cleanup ownership."""
    if owner not in {"harness", "user"}:
        raise ExecutionWorkspaceError("WB_EXECUTION_EXISTING_OWNER_INVALID")
    if cleanup_policy not in CLEANUP_POLICIES:
        raise ExecutionWorkspaceError("WB_EXECUTION_CLEANUP_POLICY_INVALID")
    path = path.expanduser().resolve()
    runtime_root = (runtime_root or default_runtime_root()).expanduser().resolve()
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    if record.exists():
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_COLLISION", {"state_path": str(record)})
    identity = _git_identity(path, path)
    branch_ref = identity.get("branch_ref", "")
    authority = workspace_root or resolve_working_workspace(path, workspace_id=workspace_id)
    repository = _selected_repository(authority, workspace_id, repository_id)[0] if authority else None
    branch = _require_working_branch(branch_ref.removeprefix("refs/heads/"), repository)
    state: dict[str, object] = {
        "id": execution_id,
        "kind": "existing",
        "owner": owner,
        "repository_id": repository_id,
        "path": str(path),
        "branch": branch,
        "created_for": created_for,
        "cleanup_policy": cleanup_policy,
        "hydration_profile": hydration_profile,
        "created_at": utc_now_rfc3339(),
        "lifecycle_status": "active",
        "terminal_evidence": None,
        "terminal_recorded_at": None,
    }
    _write_state(record, state, identity)
    return {
        "status": "registered",
        "execution_workspace_state": state,
        "git_identity": identity,
        "hydration": [],
        "state_path": str(record),
    }


def load_state(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
) -> dict[str, object]:
    """Read-only load of existing execution-workspace path and Git provenance."""
    runtime_root = runtime_root.expanduser().resolve()
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    return {
        "execution_workspace_state": state,
        "git_identity": identity,
        "state_path": str(record),
    }


def preflight_fresh_binding(
    runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
    *, created_for: str, source_repository: Path, repository: dict[str, object] | None = None,
) -> dict[str, object]:
    """Read fresh execution provenance without changing ownership or lifecycle."""
    loaded = load_state(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = loaded["execution_workspace_state"], loaded["git_identity"]
    _require_working_branch(str(state["branch"]), repository)
    if (state["id"] != execution_id or state["repository_id"] != repository_id
        or state.get("created_for") != created_for or state.get("lifecycle_status", "active") != "active"
        or state.get("completion_binding_ownership") is not None):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    if (Path(str(identity["source_repository"])).resolve() != source_repository.resolve()
        or not _identity_matches(state, identity)):
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    if state["kind"] == "worktree" and (
        state["owner"] != "work-bundle"
        or Path(str(state["path"])).resolve() != workspace_path(runtime_root, workspace_id, execution_id, repository_id)
    ):
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_OWNED")
    return loaded


def _read_record(path: Path) -> tuple[dict[str, object], dict[str, str]]:
    if not path.is_file() or path.is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_MISSING")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID") from None
    state = document.get("execution_workspace_state") if isinstance(document, dict) else None
    identity = document.get("git_identity") if isinstance(document, dict) else None
    required = {
        "id", "kind", "owner", "repository_id", "path", "branch", "created_for",
        "cleanup_policy", "hydration_profile", "created_at",
    }
    if not isinstance(state, dict) or not required.issubset(state) or not isinstance(identity, dict):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID")
    if (
        state.get("kind") not in KINDS
        or state.get("owner") not in OWNERS
        or state.get("cleanup_policy") not in CLEANUP_POLICIES
    ):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID")
    lifecycle_status = state.get("lifecycle_status", "active")
    if lifecycle_status not in LIFECYCLE_STATUSES:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID")
    terminal_evidence = state.get("terminal_evidence")
    terminal_recorded_at = state.get("terminal_recorded_at")
    if lifecycle_status in TERMINAL_LIFECYCLE_STATUSES:
        if not isinstance(terminal_evidence, str) or not terminal_evidence.strip() or not terminal_recorded_at:
            raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID")
    elif terminal_evidence is not None or terminal_recorded_at is not None:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_INVALID")
    integration = state.get('working_integration')
    if integration is not None:
        fields = {'workspace_root', 'source_head', 'target_path', 'target_ref', 'target_head_before',
                  'integrated_head', 'operation_policy'}
        if (not isinstance(integration, dict) or not fields.issubset(integration)
                or any(not isinstance(integration[key], str) or not integration[key] for key in fields)
                or any(not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', integration[key])
                       for key in ('source_head', 'target_head_before', 'integrated_head'))):
            raise ExecutionWorkspaceError('WB_EXECUTION_PROVENANCE_INVALID')
    return state, {str(key): str(value) for key, value in identity.items()}


def _identity_matches(
    state: dict[str, object],
    expected: dict[str, str],
    *,
    command_root: Path | None = None,
    entries: list[dict[str, str]] | None = None,
) -> bool:
    if state.get("kind") not in KINDS:
        return False
    target = Path(str(state["path"]))
    source_raw = expected.get("source_repository", "")
    if not target.is_dir() or not source_raw:
        return False
    try:
        actual = _git_identity(command_root or Path(source_raw), target, entries=entries)
    except ExecutionWorkspaceError:
        return False
    # HEAD is creation provenance, not stable identity: task commits may advance it.
    keys = {"git_common_dir", "git_dir", "branch_ref"}
    if command_root is None:
        keys.add("source_repository")
    return all(actual.get(key) == expected.get(key) for key in keys)


def assert_binding_released_for_cleanup(ownership: dict[str, object]) -> dict[str, object]:
    """Fail closed while API-006 still assigns completion, repair, or rereview ownership."""

    normalized = _validated_binding_ownership(ownership)
    if (
        normalized.get("state") != "released"
        or normalized.get("releasable") is not True
        or normalized.get("repair_owner") is not None
        or normalized.get("rereview_owner") is not None
        or normalized.get("current_owner") != normalized.get("original_owner")
    ):
        raise ExecutionWorkspaceError(
            "WB_EXECUTION_BINDING_RETAINED",
            {
                "binding_id": normalized.get("binding_id"),
                "current_owner": normalized.get("current_owner"),
            },
        )
    return normalized


def _completion_provenance_module():
    with _orchestration_context():
        module = _load_orchestration_module(
            "completion_provenance.py", alias="_execution_workspace_completion_provenance",
        )
        if module is None:
            raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
        return module


def _validated_binding_ownership(ownership: dict[str, object]) -> dict[str, object]:
    try:
        return _completion_provenance_module().validate_ownership_shape(ownership)
    except Exception as error:
        raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID") from error


def _is_same_plan_accepted(
    binding: Mapping[str, object] | dict[str, object],
    finalizing_plan_id: str | None,
    accepted_task_ids: set[str] | frozenset[str] | None,
) -> bool:
    if not finalizing_plan_id or not accepted_task_ids:
        return False
    if binding.get("plan_id") != finalizing_plan_id or binding.get("task_id") not in accepted_task_ids:
        return False
    ownership = binding.get("ownership")
    if not isinstance(ownership, dict):
        return False
    return (
        ownership.get("state") in {"active", "releasable", "released"}
        and ownership.get("current_owner") == ownership.get("original_owner")
        and ownership.get("repair_owner") is None
        and ownership.get("rereview_owner") is None
    )


def _current_binding_owners(
    runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
    state: dict[str, object], identity: dict[str, str], *, workspace_root: Path | None = None,
    finalizing_plan_id: str | None = None,
    accepted_task_ids: set[str] | frozenset[str] | None = None,
    require_current_layout: bool = True,
) -> list[dict[str, object]]:
    """Resolve exact current owners; retained completion snapshots are locators only."""
    cached = state.get("completion_binding_ownership")
    if cached is not None:
        cached = _validated_binding_ownership(cached)
    try:
        with _orchestration_context():
            owner = _load_orchestration_module("execution_context.py", alias="_wb_cleanup_execution_context")
            if owner is None:
                raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
            recorded_root = (state.get('working_integration') or {}).get('workspace_root')
            root = workspace_root or (Path(str(recorded_root)).resolve() if recorded_root else None)
            if root is not None:
                if require_current_layout:
                    _selected_repository(root, workspace_id, repository_id)
            else:
                root = resolve_working_workspace(Path(identity.get("source_repository", "")), workspace_id=workspace_id)
            if root is None:
                if cached is not None:
                    raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
                return []
            target = Path(str(state["path"])).resolve()
            record = state_path(runtime_root, workspace_id, execution_id, repository_id)
            owners = []
            all_bindings = owner._iter_task_bindings(root)
            binding_targets = {
                (b.get("plan_id"), b.get("task_id")): (b.get("workspace_id"), b.get("repository_id"))
                for b in all_bindings
            }
            for candidate in all_bindings:
                same_path = Path(str(candidate.get("execution_path", ""))).resolve() == target
                same_ids = (candidate.get("workspace_id"), candidate.get("execution_id"), candidate.get("repository_id")) == (workspace_id, execution_id, repository_id)
                same_git = candidate.get("git_identity") == identity
                if not (same_path or same_ids or same_git):
                    continue
                binding = owner._load_task_binding_ownership(root, str(candidate.get("plan_id", "")), str(candidate.get("task_id", "")))
                # A released prior registration can name this reused checkout without
                # owning its current execution. Validate provenance before exclusion;
                # creation HEAD/source locators may differ, but the Git resource may not.
                if (same_path and not same_ids
                        and binding["execution_id"] != execution_id
                        and (binding["workspace_id"], binding["repository_id"]) == (workspace_id, repository_id)
                        and Path(str(binding["execution_path"])).resolve() == target
                        and Path(str(binding["runtime_root"])).resolve() == runtime_root.resolve()
                        and Path(str(binding["state_path"])).resolve() == state_path(
                            runtime_root, workspace_id, binding["execution_id"], repository_id)
                        and isinstance(binding["git_identity"], dict)
                        and all(binding["git_identity"].get(key) == identity.get(key)
                                for key in ("git_common_dir", "git_dir", "branch_ref"))
                        and binding["ownership"]["original_owner"] == binding["task_id"]):
                    if not _is_same_plan_accepted(binding, finalizing_plan_id, accepted_task_ids):
                        assert_binding_released_for_cleanup(binding["ownership"])
                    continue
                if (not same_path or not same_ids
                        or Path(str(binding["runtime_root"])).resolve() != runtime_root.resolve()
                        or Path(str(binding["state_path"])).resolve() != record
                        or binding["git_identity"] != identity
                        or binding["ownership"]["original_owner"] != binding["task_id"]):
                    raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
                owners.append(binding["ownership"])
            cp = _completion_provenance_module()
            snapshot = cp.read_provenance_snapshot(root / ".work-bundle/runtime/completion-provenance")
            store_bindings = snapshot.get("bindings", {}) if isinstance(snapshot, dict) else {}
            seen_bids = {item["binding_id"] for item in owners if isinstance(item, dict) and "binding_id" in item}
            for bid, raw_owner in store_bindings.items():
                parsed = cp.parse_execution_binding_id(bid)
                if parsed is None or parsed[2] != execution_id or bid in seen_bids:
                    continue
                key = (parsed[0], parsed[1])
                if key in binding_targets and binding_targets[key] != (workspace_id, repository_id):
                    continue
                owners.append(cp.validate_ownership_shape(raw_owner))
                seen_bids.add(bid)
            if cached is not None and cached.get("binding_id") not in seen_bids:
                cached_bid = cached.get("binding_id")
                stored = store_bindings.get(cached_bid)
                parsed_cached = cp.parse_execution_binding_id(cached_bid)
                if not isinstance(stored, dict):
                    raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
                stored_owner = cp.validate_ownership_shape(stored)
                if stored_owner["state"] != "released":
                    raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
                renewed_elsewhere = (
                    parsed_cached is not None
                    and any(
                        b.get("plan_id") == parsed_cached[0]
                        and b.get("task_id") == parsed_cached[1]
                        and b.get("execution_id") != execution_id
                        for b in all_bindings
                    )
                )
                if not (parsed_cached is not None and parsed_cached[2] == execution_id) and not renewed_elsewhere:
                    raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
                owners.append(stored_owner)
                seen_bids.add(str(cached_bid))
            return owners
    except (SystemExit, ValueError, TypeError, KeyError, OSError, ImportError, AttributeError) as error:
        raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID") from error


def _prove_missing_owned_worktree(runtime_root: Path, state: dict[str, object], identity: dict[str, str], *, command_root: Path | None = None) -> None:
    """Prove absence without deleting Git registrations, administrative data or refs."""
    target = Path(str(state["path"]))
    if any(not isinstance(identity.get(key), str) or not identity[key] for key in
           ("source_repository", "git_common_dir", "git_dir", "head", "branch_ref")):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    source = command_root or Path(identity.get("source_repository", ""))
    selected = target
    while selected != runtime_root and runtime_root in selected.parents:
        if selected.is_symlink():
            raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
        selected = selected.parent
    if runtime_root.is_symlink() or (target.parent / ".state").is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if target.exists() or target.is_symlink() or not source.is_dir() or source.is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    if not state.get("branch") or identity.get("branch_ref") != f"refs/heads/{state['branch']}":
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    rev = _git("-C", str(source), "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel").splitlines()
    if len(rev) == 2:
        common, source_root = Path(rev[0]).resolve(), Path(rev[1]).resolve()
    else:
        common = Path(_git("-C", str(source), "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        source_root = Path(_git("-C", str(source), "rev-parse", "--show-toplevel")).resolve()
    git_dir = Path(identity.get("git_dir", ""))
    if (source_root != source or str(common) != identity.get("git_common_dir") or git_dir.is_symlink()
            or git_dir.parent != common / "worktrees" or not git_dir.name):
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", identity["head"]):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    for entry in _worktree_entries(source):
        if Path(entry.get("worktree", "")).resolve() == target or entry.get("branch") == identity["branch_ref"]:
            raise ExecutionWorkspaceError("WB_EXECUTION_WORKTREE_STILL_REGISTERED")


def retain_binding_owner(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    *,
    ownership: dict[str, object],
) -> dict[str, object]:
    """Persist API-006 ownership so terminal cleanup cannot lose a retained owner."""

    record = state_path(runtime_root.expanduser().resolve(), workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    if state.get("owner") != "work-bundle" or state.get("kind") != "worktree":
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_OWNED")
    if state.get("id") != execution_id or state.get("repository_id") != repository_id:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    expected_target = workspace_path(runtime_root, workspace_id, execution_id, repository_id)
    if Path(str(state.get("path", ""))).resolve() != expected_target or not _identity_matches(state, identity):
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    normalized = _validated_binding_ownership(ownership)
    return {"status": "binding-owner-retained", "completion_binding_ownership": normalized}


def _tombstone_command_root(
    runtime_root: Path,
    workspace_id: str,
    repository_id: str,
    state: dict[str, object],
    identity: dict[str, str],
) -> tuple[bool, Path | None]:
    """Resolve and verify a missing-checkout cleanup tombstone across branch switches."""
    target = Path(str(state["path"]))
    tombstone = (
        state.get("cleanup_complete") is True
        and isinstance(state.get("working_integration"), dict)
        and not target.exists()
    )
    command_root = (
        _integration_command_root(
            state, identity, workspace_id, repository_id, require_working_branch=not tombstone,
        )
        if isinstance(state.get("working_integration"), dict)
        else None
    )
    if tombstone and command_root is not None:
        _prove_missing_owned_worktree(runtime_root, state, identity, command_root=command_root)
    elif (
        command_root is None
        and not tombstone
        and target.is_dir()
        and not target.is_symlink()
        and state.get("kind") == "worktree"
        and state.get("owner") == "work-bundle"
    ):
        source_raw = identity.get("source_repository", "")
        common_raw = identity.get("git_common_dir", "")
        if source_raw and common_raw:
            source_path = Path(source_raw)
            common_dir = Path(common_raw)
            if (
                not source_path.exists()
                and _inside(runtime_root, source_path)
                and common_dir.is_dir()
                and not common_dir.is_symlink()
            ):
                command_root = common_dir
    return tombstone, command_root


def workspace_status(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
) -> dict[str, object]:
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    target = Path(str(state["path"]))
    try:
        tombstone, command_root = _tombstone_command_root(
            runtime_root, workspace_id, repository_id, state, identity,
        )
        matched = _identity_matches(state, identity, command_root=command_root)
        status = "active" if matched else ("stale-missing" if not target.exists() else "identity-mismatch")
        if command_root is not None and tombstone:
            if not _git('-C', str(command_root), 'rev-parse', '--verify', identity['branch_ref'], check=False):
                status = 'cleaned'
    except ExecutionWorkspaceError:
        matched, status = False, 'identity-mismatch'

    return {
        "status": status,
        "git_identity": "matched" if matched else "mismatched",
        "execution_workspace_state": state,
        "state_path": str(record),
    }


def record_codegraph_observation(
    runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
    *, observation: dict[str, object],
) -> None:
    """Update only navigation observations on the exact existing runtime owner."""
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    if (state['id'] != execution_id or state['repository_id'] != repository_id
            or state.get('lifecycle_status', 'active') != 'active'
            or Path(str(state['path'])).resolve() != Path(str(observation['root'])).resolve()
            or not _identity_matches(state, identity)):
        raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
    state['codegraph'] = observation
    _write_state(record, state, identity)


def _remove_empty_runtime_parents(record: Path, runtime_root: Path) -> None:
    runtime_root = runtime_root.resolve()
    for candidate in (record.parent, record.parent.parent, record.parent.parent.parent):
        if candidate == runtime_root or runtime_root not in candidate.resolve().parents:
            break
        try:
            candidate.rmdir()
        except OSError:
            pass


def _require_clean(repository: Path) -> None:
    dirty = _git('-C', str(repository), 'status', '--porcelain=v1', '--untracked-files=all')
    if dirty:
        raise ExecutionWorkspaceError('WB_EXECUTION_WORKSPACE_DIRTY',
                                      {'path': str(repository), 'changed_paths': [line[3:] for line in dirty.splitlines()]})
    # An unfinished operation can have an otherwise clean index/worktree.
    markers = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply')
    marker_args = [item for marker in markers for item in ('--git-path', marker)]
    for raw in _git('-C', str(repository), 'rev-parse', '--path-format=absolute', *marker_args).splitlines():
        if not raw:
            continue
        path = Path(raw)
        if not path.is_absolute():
            path = repository / path
        if path.exists():
            raise ExecutionWorkspaceError('WB_EXECUTION_GIT_OPERATION_ACTIVE')


def _ancestor(repository: Path, ancestor: str, descendant: str) -> bool:
    return subprocess.run(['git', '-C', str(repository), 'merge-base', '--is-ancestor', ancestor, descendant],
                          capture_output=True, text=True, check=False).returncode == 0


def _require_no_target_writer(
    workspace_root: Path,
    target: Path,
    *,
    finalizing_plan_id: str | None = None,
    accepted_task_ids: set[str] | frozenset[str] | None = None,
) -> None:
    try:
        with _orchestration_context():
            owner = _load_orchestration_module('execution_context.py', alias='_wb_cleanup_execution_context')
            if owner is None:
                raise ExecutionWorkspaceError('WB_EXECUTION_BINDING_OWNERSHIP_INVALID')
            for candidate in owner._iter_task_bindings(workspace_root):
                # Isolated descendants may read this checkout as their base. Only an
                # actual writer in the selected integration checkout conflicts.
                if Path(str(candidate.get('execution_path', ''))).resolve() != target:
                    continue
                current = owner._load_task_binding_ownership(workspace_root, candidate['plan_id'], candidate['task_id'])
                if (
                    current.get('mutating')
                    and current['ownership']['state'] != 'released'
                    and not _is_same_plan_accepted(current, finalizing_plan_id, accepted_task_ids)
                ):
                    raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_TARGET_OWNED',
                                                  {'binding_id': current['ownership']['binding_id']})
    except (OSError, ValueError, KeyError, TypeError, SystemExit) as error:
        raise ExecutionWorkspaceError('WB_EXECUTION_BINDING_OWNERSHIP_INVALID') from error


def _require_source_owners(runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
                           state: dict[str, object], identity: dict[str, str], workspace_root: Path,
                           *, finalizing_plan_id: str | None = None,
                           accepted_task_ids: set[str] | frozenset[str] | None = None) -> None:
    for ownership in _current_binding_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity,
                                              workspace_root=workspace_root,
                                              finalizing_plan_id=finalizing_plan_id,
                                              accepted_task_ids=accepted_task_ids):
        if (ownership['state'] not in {'active', 'releasable', 'released'}
                or ownership['current_owner'] != ownership['original_owner']
                or ownership['repair_owner'] is not None or ownership['rereview_owner'] is not None):
            raise ExecutionWorkspaceError('WB_EXECUTION_BINDING_RETAINED', {'binding_id': ownership['binding_id']})


def _integration_registry_snapshot(workspace_root: Path, workspace_id: str, repository_id: str,
                                   local: dict[str, object], target: Path, identity: dict[str, str],
                                   working: str, allowed_heads: set[str]) -> dict[str, object]:
    import infrastructure
    try:
        path = infrastructure.resolve_project_registry_path(config_root=work_bundle_config_root())
        if path.is_symlink() or path.parent.is_symlink():
            raise ExecutionWorkspaceError('WB_EXECUTION_REGISTRY_PATH_UNSAFE')
        document = infrastructure.load_infrastructure_document(path, family='project-registry')
        workspace = document.get('device_bindings', {}).get(workspace_id, {})
        current = workspace.get('repositories', {}).get(repository_id)
        observed_common = Path(str((current or {}).get('git_common_dir', ''))).expanduser()
        if not observed_common.is_absolute():
            observed_common = target / observed_common
        if (Path(str(workspace.get('workspace_root', ''))).resolve() != workspace_root
                or not isinstance(current, dict) or current != local
                or Path(str(current.get('project_root', ''))).expanduser().resolve() != target
                or observed_common.resolve() != Path(identity['git_common_dir']).resolve()
                or current.get('observed_branch') != working or current.get('observed_head') not in allowed_heads):
            raise ExecutionWorkspaceError('WB_EXECUTION_DEVICE_OBSERVATION_CHANGED', {
                'changed_fields': sorted(key for key in set(current or {}) | set(local) if (current or {}).get(key) != local.get(key)),
                'observed_branch_matches': (current or {}).get('observed_branch') == working,
                'observed_head_matches': (current or {}).get('observed_head') in allowed_heads,
            })
        return {'path': path, 'local': dict(current), 'workspace_root': workspace['workspace_root'],
                'workspace_id': workspace_id, 'repository_id': repository_id}
    except infrastructure.InfrastructureError as error:
        raise ExecutionWorkspaceError(error.code) from error


def _publish_integration_observation(snapshot: dict[str, object], head: str) -> dict[str, object]:
    import infrastructure
    try:
        return infrastructure.publish_repository_head_observation(snapshot, head)
    except infrastructure.InfrastructureError as error:
        code = {'WB_INFRASTRUCTURE_OBSERVATION_CHANGED': 'WB_EXECUTION_DEVICE_OBSERVATION_CHANGED',
                'WB_INFRASTRUCTURE_REGISTRY_PATH_UNSAFE': 'WB_EXECUTION_REGISTRY_PATH_UNSAFE'}.get(error.code, error.code)
        raise ExecutionWorkspaceError(code, error.details) from error


def integrate_working(
    runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
    *, workspace_root: Path, source_repository: Path, target_repository: Path,
    expected_source_head: str, expected_target_head: str, dry_run: bool = False,
    finalizing_plan_id: str | None = None,
    accepted_task_ids: set[str] | frozenset[str] | None = None,
    projected_target_heads: tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> dict[str, object]:
    """Merge an exact committed execution into its selected persistent working ref.

    The caller supplies accepted commit scope. This owner checks Git/provenance
    facts only and never stages source or creates an implementation commit.
    """
    runtime_root = runtime_root.expanduser().resolve()
    workspace_root = workspace_root.expanduser().resolve()
    source_repository = source_repository.expanduser().resolve()
    target = target_repository.expanduser().resolve()
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    execution = Path(str(state['path'])).resolve()
    command_root = (_integration_command_root(state, identity, workspace_id, repository_id)
                    if isinstance(state.get('working_integration'), dict) else None)
    if command_root is None and not source_repository.is_dir() and target.is_dir() and not target.is_symlink():
        try:
            if _git_identity(target, target).get('git_common_dir') == identity.get('git_common_dir'):
                command_root = target
        except ExecutionWorkspaceError:
            command_root = None
    if (state['id'] != execution_id or state['repository_id'] != repository_id
            or Path(identity.get('source_repository', '')).resolve() != source_repository
            or not _identity_matches(state, identity, command_root=command_root)):
        raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
    if state['kind'] == 'worktree' and (state['owner'] != 'work-bundle' or execution != workspace_path(
            runtime_root, workspace_id, execution_id, repository_id)):
        raise ExecutionWorkspaceError('WB_EXECUTION_WORKSPACE_NOT_OWNED')
    repository, local = _selected_repository(workspace_root, workspace_id, repository_id, with_binding=True)
    operation_policy = repository.get('operation_policy')
    if operation_policy != 'inherit':
        raise ExecutionWorkspaceError('WB_EXECUTION_OPERATION_POLICY_UNRESOLVED', {'operation_policy': operation_policy})
    policy = resolve_branch_policy(repository)
    working = _require_working_branch(policy['working_branch'], repository)
    _require_working_branch(str(state['branch']), repository)
    if not local.get('project_root') or Path(str(local['project_root'])).expanduser().resolve() != target:
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_TARGET_MISMATCH')
    actual = _git_identity(command_root or source_repository, target)
    if (actual['git_common_dir'] != identity['git_common_dir']
            or actual['branch_ref'] != f'refs/heads/{working}' or target == execution):
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_TARGET_MISMATCH')
    if any(not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', value) for value in (expected_source_head, expected_target_head)):
        raise ExecutionWorkspaceError('WB_EXECUTION_EXPECTED_TIP_INVALID')
    if _git('-C', str(execution), 'rev-parse', 'HEAD') != expected_source_head:
        raise ExecutionWorkspaceError('WB_EXECUTION_SOURCE_TIP_CHANGED')
    _require_clean(execution)
    _require_clean(target)
    _require_no_target_writer(workspace_root, target, finalizing_plan_id=finalizing_plan_id, accepted_task_ids=accepted_task_ids)
    _require_source_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity, workspace_root,
                           finalizing_plan_id=finalizing_plan_id, accepted_task_ids=accepted_task_ids)
    if not _ancestor(target, identity['head'], expected_source_head):
        raise ExecutionWorkspaceError('WB_EXECUTION_SOURCE_ANCESTRY_MISMATCH')
    target_head = actual['head']
    previous = state.get('working_integration')
    retry = isinstance(previous, dict) and all(previous.get(key) == value for key, value in {
        'source_head': expected_source_head, 'target_path': str(target),
        'target_ref': f'refs/heads/{working}', 'target_head_before': expected_target_head,
        'workspace_root': str(workspace_root),
    }.items())
    already = _ancestor(target, expected_source_head, target_head)
    effective_already = already or (
        dry_run
        and bool(finalizing_plan_id)
        and bool(projected_target_heads)
        and any(_ancestor(target, expected_source_head, head) for head in projected_target_heads)
    )
    if target_head != expected_target_head and not (retry and already):
        raise ExecutionWorkspaceError('WB_EXECUTION_TARGET_TIP_CHANGED')
    allowed_observed_heads = {target_head, previous['target_head_before']} if retry else {target_head}
    registry_snapshot = _integration_registry_snapshot(workspace_root, workspace_id, repository_id, local,
                                                       target, identity, working, allowed_observed_heads)
    if not _git('-C', str(target), 'merge-base', expected_source_head, target_head, check=False):
        raise ExecutionWorkspaceError('WB_EXECUTION_UNRELATED_HISTORIES')
    lifecycle = state.get('lifecycle_status', 'active')
    if lifecycle != 'active' and not retry and not (lifecycle == 'integrated' and effective_already):
        raise ExecutionWorkspaceError('WB_EXECUTION_WORKSPACE_NOT_ACTIVE')
    if not effective_already:
        preflight = subprocess.run(['git', '-C', str(target), 'merge-tree', '--write-tree', target_head,
                                    expected_source_head], capture_output=True, text=True, check=False)
        if preflight.returncode:
            raise ExecutionWorkspaceError('WB_EXECUTION_MERGE_PREFLIGHT_FAILED', {'git_exit_code': preflight.returncode})
    if dry_run:
        return {'status': 'already-integrated' if effective_already else 'integration-ready',
                'source_head': expected_source_head, 'target_head': target_head,
                'target_ref': f'refs/heads/{working}', 'operation_policy': operation_policy}
    # Recheck observable facts immediately before the ref/index mutation.
    if (not _identity_matches(state, identity, command_root=command_root) or _git('-C', str(execution), 'rev-parse', 'HEAD') != expected_source_head
            or _git_identity(command_root or source_repository, target) != actual):
        raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
    _require_clean(execution)
    _require_clean(target)
    _require_no_target_writer(workspace_root, target, finalizing_plan_id=finalizing_plan_id, accepted_task_ids=accepted_task_ids)
    _require_source_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity, workspace_root,
                           finalizing_plan_id=finalizing_plan_id, accepted_task_ids=accepted_task_ids)
    _integration_registry_snapshot(workspace_root, workspace_id, repository_id, registry_snapshot['local'],
                                   target, identity, working, allowed_observed_heads)
    effects = []
    if not already:
        merged = subprocess.run(['git', '-C', str(target), 'merge', '--no-edit', '--no-stat', '--no-autostash', '--no-squash', expected_source_head],
                                capture_output=True, text=True, check=False)
        current_head = _git('-C', str(target), 'rev-parse', 'HEAD')
        if merged.returncode:
            raise ExecutionWorkspaceError('WB_EXECUTION_MERGE_FAILED', {
                'status': 'partial', 'target_head': current_head, 'target_path': str(target),
                'target_dirty': bool(_git('-C', str(target), 'status', '--porcelain=v1', '--untracked-files=all')),
                'source_head': expected_source_head, 'git_exit_code': merged.returncode,
                'completed_operations': ['working-merge'] if current_head != target_head else [],
            })
        effects.append('working-merge')
    current_head = _git('-C', str(target), 'rev-parse', 'HEAD')
    try:
        if not _ancestor(target, expected_source_head, current_head):
            raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_NOT_INTEGRATED')
        _require_clean(target)
    except ExecutionWorkspaceError as error:
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_PARTIAL_EFFECT', {
            'status': 'partial', 'completed_operations': effects, 'source_head': expected_source_head,
            'target_head': current_head, 'failed_operation': 'post-merge-verification', 'cause': error.code,
        }) from error
    integration = {'workspace_root': str(workspace_root), 'source_head': expected_source_head,
                   'target_path': str(target), 'target_ref': f'refs/heads/{working}',
                   'target_head_before': previous['target_head_before'] if retry else target_head,
                   'integrated_head': current_head, 'operation_policy': operation_policy}
    state['working_integration'] = integration
    try:
        _write_state(record, state, identity)
    except Exception as error:
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_PARTIAL_EFFECT', {
            'status': 'partial', 'completed_operations': effects, 'source_head': expected_source_head,
            'target_head': current_head, 'failed_operation': 'integration-provenance',
        }) from error
    effects.append('integration-provenance')
    try:
        observation = _publish_integration_observation(registry_snapshot, current_head)
    except (ExecutionWorkspaceError, OSError) as error:
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_PARTIAL_EFFECT', {
            'status': 'partial', 'completed_operations': effects, 'source_head': expected_source_head,
            'target_head': current_head, 'failed_operation': 'selected-device-observation',
            'cause': getattr(error, 'code', type(error).__name__),
            'failure_details': error.result if isinstance(error, ExecutionWorkspaceError) else {},
        }) from error
    return {'status': 'already-integrated' if already else 'integrated', **integration,
            'device_observation': observation,
            'completed_operations': effects + (['selected-device-observation'] if observation['changed_files'] else [])}


def _integration_command_root(
    state: dict[str, object],
    identity: dict[str, str],
    workspace_id: str,
    repository_id: str,
    *,
    require_working_branch: bool = True,
) -> Path:
    """Use the recorded persistent target without changing creation provenance."""
    integration = state['working_integration']
    target = Path(str(integration['target_path'])).expanduser().resolve()
    repository, local = _selected_repository(Path(str(integration['workspace_root'])), workspace_id, repository_id,
                                              with_binding=True)
    working = _require_working_branch(resolve_branch_policy(repository)['working_branch'], repository)
    if (integration['target_ref'] != f'refs/heads/{working}'
            or Path(str(local.get('project_root', ''))).expanduser().resolve() != target):
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_TARGET_MISMATCH')
    actual = _git_identity(target, target)
    if actual['git_common_dir'] != identity['git_common_dir'] or (
        require_working_branch and actual['branch_ref'] != integration['target_ref']
    ):
        raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
    return target


def _cleanup_integrated(runtime_root: Path, workspace_id: str, execution_id: str, repository_id: str,
                        record: Path, state: dict[str, object], identity: dict[str, str]) -> dict[str, object]:
    integration = state['working_integration']
    execution = Path(str(state['path']))
    target = _integration_command_root(state, identity, workspace_id, repository_id)
    source = target
    repository, local = _selected_repository(Path(str(integration['workspace_root'])), workspace_id, repository_id,
                                              with_binding=True)
    policy = resolve_branch_policy(repository)
    working = _require_working_branch(policy['working_branch'], repository)
    branch = _require_working_branch(str(state['branch']), repository)
    if (integration['target_ref'] != f'refs/heads/{working}' or branch == working
            or Path(str(local.get('project_root', ''))).expanduser().resolve() != target):
        raise ExecutionWorkspaceError('WB_EXECUTION_INTEGRATION_TARGET_MISMATCH')
    actual_target = _git_identity(source, target)
    if (actual_target['git_common_dir'] != identity['git_common_dir']
            or actual_target['branch_ref'] != integration['target_ref']):
        raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
    tip = str(integration['source_head'])
    if not _ancestor(target, tip, actual_target['head']):
        raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_NOT_INTEGRATED')
    ref = identity['branch_ref']
    current = _git('-C', str(source), 'rev-parse', '--verify', ref, check=False)
    if _git('-C', str(source), 'symbolic-ref', '-q', ref, check=False):
        raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_SYMBOLIC_REF')
    if current and current != tip:
        raise ExecutionWorkspaceError('WB_EXECUTION_SOURCE_TIP_CHANGED')
    entries = _worktree_entries(source)
    if any(item.get('branch') == ref and Path(item['worktree']).resolve() != execution for item in entries):
        raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_CHECKED_OUT')
    missing = not execution.exists()
    if missing:
        _prove_missing_owned_worktree(runtime_root, state, identity, command_root=source)
    else:
        if not current or not _identity_matches(state, identity, command_root=source, entries=entries):
            raise ExecutionWorkspaceError('WB_EXECUTION_GIT_IDENTITY_MISMATCH')
        _require_clean(execution)
    effects = []
    try:
        if not missing:
            # Repeat ownership and tip checks before removing the checkout.
            for ownership in _current_binding_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity):
                assert_binding_released_for_cleanup(ownership)
            if _git('-C', str(source), 'rev-parse', '--verify', ref) != tip:
                raise ExecutionWorkspaceError('WB_EXECUTION_SOURCE_TIP_CHANGED')
            _require_clean(execution)
            _git('-C', str(source), 'worktree', 'remove', str(execution))
            effects.append('worktree-remove')
        if current:
            # Git's compare-and-delete prevents a concurrently advanced branch
            # from being deleted. No other checkout may hold this ref.
            if any(item.get('branch') == ref for item in _worktree_entries(source)):
                raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_CHECKED_OUT')
            for ownership in _current_binding_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity):
                assert_binding_released_for_cleanup(ownership)
            if not _ancestor(target, tip, _git('-C', str(target), 'rev-parse', integration['target_ref'])):
                raise ExecutionWorkspaceError('WB_EXECUTION_BRANCH_NOT_INTEGRATED')
            _git('-C', str(source), 'update-ref', '--no-deref', '-d', ref, tip)
            effects.append('branch-delete')
        state['cleanup_complete'] = True
        _write_state(record, state, identity)
    except Exception as error:
        if effects or missing:
            raise ExecutionWorkspaceError('WB_EXECUTION_CLEANUP_PARTIAL_EFFECT', {
                'status': 'partial', 'completed_operations': effects,
                'failure_code_detail': getattr(error, 'code', type(error).__name__),
                'path': str(execution), 'branch': branch, 'state_path': str(record),
                'worktree_present': execution.exists(),
            }) from error
        raise
    return {'status': 'already-cleaned' if missing and not current else 'cleaned',
            'path': str(execution), 'state_path': str(record), 'branch_removed': branch,
            'completed_operations': effects}


def _load_remote_module(name: str):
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


def _has_matching_remote_resources(
    ledger: dict[str, object],
    *,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
) -> bool:
    def _matches(entry: object) -> bool:
        return (
            isinstance(entry, dict)
            and entry.get("workspace_id") == workspace_id
            and entry.get("execution_id") == execution_id
            and entry.get("repository_id") == repository_id
        )

    for coll_name, active_check in (
        ("mirrors", lambda e: e.get("state") == "active"),
        ("temp_files", lambda e: e.get("state") == "staged"),
        ("jobs", lambda e: e.get("state") not in ("cleaned", "pending-cleanup")),
        ("tunnels", lambda e: e.get("state") == "active"),
        ("connections", lambda e: e.get("state") == "active"),
    ):
        coll = ledger.get(coll_name)
        if not isinstance(coll, dict):
            continue
        for entry in coll.values():
            if _matches(entry) and active_check(entry):
                return True
    return False


def _finalize_remote_execution_resources(
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    *,
    config_root: Path | None = None,
    runner=None,
) -> dict[str, object]:
    """Best-effort remote resource finalization with offline tombstone queue (never fails local cleanup)."""
    cfg = work_bundle_config_root() if config_root is None else Path(config_root).expanduser().resolve()
    ledger_file = cfg / "ssh-remote" / "resource-ledger.json"
    if not ledger_file.is_file():
        return {"status": "skipped", "reason": "no_remote_state"}
    try:
        remote_registry = _load_remote_module("registry")
        ledger = remote_registry.load_ledger(cfg)
        if not _has_matching_remote_resources(
            ledger,
            workspace_id=workspace_id,
            execution_id=execution_id,
            repository_id=repository_id,
        ):
            return {"status": "skipped", "reason": "no_matching_remote_resources"}
        remote_lifecycle = _load_remote_module("lifecycle")
        return remote_lifecycle.finalize_resources(
            config_root=cfg,
            workspace_id=workspace_id,
            repository_id=repository_id,
            execution_id=execution_id,
            stop_jobs=False,
            clean_mirrors=False,
            runner=runner,
        )
    except Exception as exc:
        return {
            "status": "degraded",
            "error_code": getattr(exc, "code", type(exc).__name__),
        }


def cleanup_owned(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    *,
    config_root: Path | None = None,
    remote_runner=None,
    discard_dirty: bool = False,
) -> dict[str, object]:
    if runtime_root.expanduser().is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    runtime_root = runtime_root.expanduser().resolve()
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    if state.get("owner") != "work-bundle" or state.get("kind") != "worktree":
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_OWNED")
    if state.get("id") != execution_id or state.get("repository_id") != repository_id:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    if identity.get("branch_ref") != f"refs/heads/{state.get('branch', '')}":
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    expected_target = workspace_path(runtime_root, workspace_id, execution_id, repository_id)
    if Path(str(state.get("path", ""))).resolve() != expected_target:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    tombstone, command_root = _tombstone_command_root(
        runtime_root, workspace_id, repository_id, state, identity,
    )
    missing = not expected_target.exists()
    if missing and not tombstone and (state.get("lifecycle_status") == "retired" or isinstance(state.get("working_integration"), dict)):
        _prove_missing_owned_worktree(runtime_root, state, identity, command_root=command_root)
    elif not missing and not _identity_matches(state, identity, command_root=command_root):
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    elif missing and not tombstone:
        raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
    if state.get("lifecycle_status", "active") not in TERMINAL_LIFECYCLE_STATUSES:
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_TERMINAL")
    owners = _current_binding_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity)
    for ownership in owners:
        assert_binding_released_for_cleanup(ownership)
    if discard_dirty and state.get("lifecycle_status") != "discarded":
        if not missing:
            dirty_check = _git("-C", str(expected_target), "status", "--porcelain=v1", "--untracked-files=all")
            if dirty_check:
                raise ExecutionWorkspaceError(
                    "WB_EXECUTION_WORKSPACE_DIRTY",
                    {"changed_paths": [line[3:] for line in dirty_check.splitlines() if len(line) > 3]},
                )
        raise ExecutionWorkspaceError("WB_EXECUTION_DISCARD_DIRTY_REQUIRES_DISCARDED")
    if tombstone and command_root is not None:
        integration = state["working_integration"]
        tip = str(integration["source_head"])
        target_tip = _git("-C", str(command_root), "rev-parse", "--verify", integration["target_ref"], check=False)
        if not target_tip or not _ancestor(command_root, tip, target_tip):
            raise ExecutionWorkspaceError("WB_EXECUTION_BRANCH_NOT_INTEGRATED")
        if _git("-C", str(command_root), "rev-parse", "--verify", identity["branch_ref"], check=False):
            raise ExecutionWorkspaceError("WB_EXECUTION_WORKTREE_STILL_REGISTERED")
        result: dict[str, object] = {
            "status": "already-cleaned",
            "path": str(expected_target),
            "state_path": str(record),
            "branch_removed": str(state["branch"]),
            "completed_operations": [],
        }
        result["remote_finalization"] = _finalize_remote_execution_resources(
            workspace_id, execution_id, repository_id, config_root=config_root, runner=remote_runner
        )
        return result
    if isinstance(state.get("working_integration"), dict):
        result = _cleanup_integrated(runtime_root, workspace_id, execution_id, repository_id, record, state, identity)
        result["remote_finalization"] = _finalize_remote_execution_resources(
            workspace_id, execution_id, repository_id, config_root=config_root, runner=remote_runner
        )
        return result
    cached = state.get("completion_binding_ownership")
    completion_ownership = next((item for item in owners if isinstance(cached, dict) and item["binding_id"] == cached.get("binding_id")), owners[0] if len(owners) == 1 else None)
    if missing:
        record.unlink()
        _remove_empty_runtime_parents(record, runtime_root)
        result = {"status": "cleaned", "path": str(expected_target), "state_path": str(record), "removed": "runtime-state-only"}
        result["remote_finalization"] = _finalize_remote_execution_resources(
            workspace_id, execution_id, repository_id, config_root=config_root, runner=remote_runner
        )
        return result
    dirty = _git("-C", str(expected_target), "status", "--porcelain=v1", "--untracked-files=all")
    if dirty and not (discard_dirty and state.get("lifecycle_status") == "discarded"):
        raise ExecutionWorkspaceError(
            "WB_EXECUTION_WORKSPACE_DIRTY",
            {"changed_paths": [line[3:] for line in dirty.splitlines() if len(line) > 3]},
        )
    source_repository = Path(identity["source_repository"])
    if discard_dirty and state.get("lifecycle_status") == "discarded":
        _git("-C", str(source_repository), "worktree", "remove", "--force", str(expected_target))
    else:
        _require_clean(expected_target)
        _git("-C", str(source_repository), "worktree", "remove", str(expected_target))
    if expected_target.exists():
        raise ExecutionWorkspaceError("WB_EXECUTION_CLEANUP_INCOMPLETE")
    record.unlink()
    _remove_empty_runtime_parents(record, runtime_root)
    result = {"status": "cleaned", "path": str(expected_target), "state_path": str(record),
              "branch_retained": state['branch'], "branch_retained_reason": "native-working-integration-proof-missing"}
    if discard_dirty:
        result["discarded_dirty"] = bool(dirty)
    if isinstance(completion_ownership, dict):
        result["completion_binding_ownership"] = completion_ownership
    result["remote_finalization"] = _finalize_remote_execution_resources(
        workspace_id, execution_id, repository_id, config_root=config_root, runner=remote_runner
    )
    return result


def _validate_existing_retirement(record: Path, runtime_root: Path, state: dict[str, object], identity: dict[str, str]) -> None:
    """Validate kind='existing' provenance without modifying the external checkout or requiring branch preservation."""
    if contains_link_like_component(record, anchor=runtime_root):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if any(not isinstance(identity.get(key), str) or not identity[key] for key in
           ("source_repository", "git_common_dir", "git_dir", "head", "branch_ref")):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", identity["head"]):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    if identity["branch_ref"] != f"refs/heads/{state.get('branch', '')}":
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    existing_target = Path(str(state.get("path", "")))
    if not existing_target.is_absolute() or contains_link_like_component(existing_target, anchor=Path(existing_target.anchor)):
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if existing_target.exists():
        if not existing_target.is_dir():
            raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
        actual = _git_identity(existing_target, existing_target)
        if actual.get("git_common_dir") != identity["git_common_dir"] or actual.get("git_dir") != identity["git_dir"]:
            raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
        return
    common_dir = Path(identity["git_common_dir"])
    if common_dir.is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    if common_dir.is_dir():
        resolved_target = existing_target.resolve(strict=False)
        for entry in _worktree_entries(common_dir):
            if Path(entry.get("worktree", "")).resolve(strict=False) == resolved_target:
                raise ExecutionWorkspaceError("WB_EXECUTION_WORKTREE_STILL_REGISTERED")


def mark_terminal(
    runtime_root: Path,
    workspace_id: str,
    execution_id: str,
    repository_id: str,
    *,
    lifecycle_status: str,
    evidence: str,
    completion_binding_ownership: dict[str, object] | None = None,
) -> dict[str, object]:
    if lifecycle_status not in TERMINAL_LIFECYCLE_STATUSES:
        raise ExecutionWorkspaceError("WB_EXECUTION_LIFECYCLE_STATUS_INVALID")
    if not evidence.strip():
        raise ExecutionWorkspaceError("WB_EXECUTION_TERMINAL_EVIDENCE_REQUIRED")
    if runtime_root.expanduser().is_symlink():
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
    runtime_root = runtime_root.expanduser().resolve()
    record = state_path(runtime_root, workspace_id, execution_id, repository_id)
    state, identity = _read_record(record)
    kind = state.get("kind")
    if kind == "existing":
        if lifecycle_status != "retired":
            raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_OWNED")
    elif kind != "worktree" or state.get("owner") != "work-bundle":
        raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_NOT_OWNED")
    if state.get("id") != execution_id or state.get("repository_id") != repository_id:
        raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
    if kind == "existing":
        _validate_existing_retirement(record, runtime_root, state, identity)
        owners = _current_binding_owners(
            runtime_root, workspace_id, execution_id, repository_id, state, identity, require_current_layout=False,
        )
        for ownership in owners:
            assert_binding_released_for_cleanup(ownership)
    else:
        expected_target = workspace_path(runtime_root, workspace_id, execution_id, repository_id)
        if Path(str(state.get("path", ""))).resolve() != expected_target:
            raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_PATH_MISMATCH")
        if identity.get("branch_ref") != f"refs/heads/{state.get('branch', '')}":
            raise ExecutionWorkspaceError("WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH")
        command_root = (_integration_command_root(state, identity, workspace_id, repository_id)
                        if isinstance(state.get('working_integration'), dict) else None)
        missing = not expected_target.exists()
        if missing and (lifecycle_status == "retired" or isinstance(state.get("working_integration"), dict)):
            _prove_missing_owned_worktree(runtime_root, state, identity, command_root=command_root)
        elif not _identity_matches(state, identity, command_root=command_root):
            raise ExecutionWorkspaceError("WB_EXECUTION_GIT_IDENTITY_MISMATCH")
        owners = _current_binding_owners(runtime_root, workspace_id, execution_id, repository_id, state, identity)
        if missing:
            for ownership in owners:
                assert_binding_released_for_cleanup(ownership)
    if completion_binding_ownership is not None:
        supplied = _validated_binding_ownership(completion_binding_ownership)
        if supplied not in owners:
            raise ExecutionWorkspaceError("WB_EXECUTION_BINDING_OWNERSHIP_INVALID")
    state.pop("completion_binding_ownership", None)
    state["lifecycle_status"] = lifecycle_status
    state["terminal_evidence"] = evidence.strip()
    state["terminal_recorded_at"] = utc_now_rfc3339()
    _write_state(record, state, identity)
    return {
        "status": "terminal-recorded",
        "execution_workspace_state": state,
        "state_path": str(record),
    }


def _state_records(runtime_root: Path) -> list[Path]:
    root = runtime_root.expanduser().resolve()
    return sorted(path for path in root.glob("*/*/.state/*.json") if path.is_file() and not path.is_symlink())


def doctor_stale(runtime_root: Path, *, max_age_hours: int = 168, cleanup: bool = False) -> dict[str, object]:
    report_workspace(None)
    try:
        if max_age_hours < 0:
            raise ExecutionWorkspaceError("WB_EXECUTION_STALE_AGE_INVALID")
        runtime_root = runtime_root.expanduser().resolve()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
        stale: list[dict[str, object]] = []
        cleaned = 0
        for record in _state_records(runtime_root):
            try:
                state, _ = _read_record(record)
                created = datetime.fromisoformat(str(state["created_at"]).replace("Z", "+00:00"))
            except (ExecutionWorkspaceError, TypeError, ValueError):
                stale.append({"state_path": str(record), "reason": "invalid-provenance", "cleaned": False})
                continue
            if state.get("owner") != "work-bundle" or state.get("cleanup_complete") is True or created > cutoff:
                continue
            item: dict[str, object] = {
                "state_path": str(record),
                "path": str(state["path"]),
                "created_at": str(state["created_at"]),
                "reason": "age-threshold-exceeded",
                "cleaned": False,
                "lifecycle_status": state.get("lifecycle_status", "active"),
            }
            if cleanup and state.get("cleanup_policy") == "after_integration":
                workspace_id = record.parents[2].name
                execution_id = record.parents[1].name
                repository_id = record.stem
                try:
                    cleanup_owned(runtime_root, workspace_id, execution_id, repository_id)
                    item["cleaned"] = True
                    cleaned += 1
                except ExecutionWorkspaceError as exc:
                    item["cleanup_failure_code"] = exc.code
            stale.append(item)
        return {
            "status": "reported",
            "runtime_root": str(runtime_root),
            "max_age_hours": max_age_hours,
            "cleanup_permitted": cleanup,
            "stale_count": len(stale),
            "cleaned_count": cleaned,
            "stale": stale,
        }
    finally:
        # Nested single-workspace owners cannot select a scalar for this batch.
        report_workspace(None)


def cmd_execution_workspace(action: str, argv: list[str]) -> int:
    prog = f"wb.py execution-workspace-{action}"
    parser = WBArgumentParser(prog=prog)
    parser.add_argument("--runtime-root", type=Path, default=default_runtime_root())
    if action == "prepare":
        parser.add_argument("--workspace-root", type=Path)
        parser.add_argument("--source-repository", type=Path, required=True)
        parser.add_argument("--workspace-id", required=True, observation_safe=True)
        parser.add_argument("--execution-id", required=True, observation_safe=True)
        parser.add_argument("--repository-id", required=True, observation_safe=True)
        parser.add_argument("--branch", help="Required for --kind worktree (the default); optional for --kind existing.")
        parser.add_argument("--created-for", required=True)
        parser.add_argument("--flow-id", observation_safe=True)
        parser.add_argument("--profile", default="default")
        parser.add_argument("--cleanup-policy", choices=sorted(CLEANUP_POLICIES))
        parser.add_argument("--kind", choices=sorted(KINDS), default="worktree")
        parser.add_argument("--owner", choices=sorted(OWNERS), default="work-bundle")
    elif action in {"status", "cleanup-owned", "mark-terminal", "integrate"}:
        parser.add_argument("--workspace-id", required=True, observation_safe=True)
        parser.add_argument("--execution-id", required=True, observation_safe=True)
        parser.add_argument("--repository-id", required=True, observation_safe=True)
        if action == "integrate":
            parser.add_argument(
                "--workspace-root",
                type=Path,
                required=True,
                help="Containing WorkBundle workspace root",
            )
            parser.add_argument(
                "--source-repository",
                type=Path,
                required=True,
                help="Originating persistent member checkout recorded in execution provenance (not the execution worktree path)",
            )
            parser.add_argument(
                "--target-repository",
                type=Path,
                required=True,
                help="Persistent target member checkout receiving the integrated commit",
            )
            parser.add_argument(
                "--expected-source-head",
                required=True,
                help="Committed HEAD SHA of the execution worktree to integrate",
            )
            parser.add_argument(
                "--expected-target-head",
                required=True,
                help="Expected current HEAD SHA of --target-repository before integration",
            )
            parser.add_argument("--dry-run", action="store_true")
        if action == "cleanup-owned":
            parser.add_argument(
                "--discard-dirty",
                action="store_true",
                help="Allow discarding dirty files strictly when lifecycle_status is discarded and ownership is released",
            )
        if action == "mark-terminal":
            parser.add_argument("--status", dest="lifecycle_status", choices=sorted(TERMINAL_LIFECYCLE_STATUSES), required=True)
            parser.add_argument("--evidence", required=True)
    elif action == "doctor-stale":
        parser.add_argument("--max-age-hours", type=int, default=168)
        parser.add_argument("--cleanup", action="store_true")
    else:
        raise ValueError("unsupported execution workspace action")
    parsed = parser.parse_args(argv)
    try:
        if action == "prepare":
            if parsed.kind == "existing":
                result = register_existing(
                    parsed.source_repository,
                    workspace_id=parsed.workspace_id,
                    execution_id=parsed.execution_id,
                    repository_id=parsed.repository_id,
                    created_for=parsed.created_for,
                    owner=parsed.owner,
                    runtime_root=parsed.runtime_root,
                    cleanup_policy=parsed.cleanup_policy or "manual",
                    hydration_profile=parsed.profile,
                    workspace_root=parsed.workspace_root,
                )
            else:
                if parsed.owner != "work-bundle":
                    raise ExecutionWorkspaceError("WB_EXECUTION_WORKTREE_OWNER_INVALID")
                if parsed.workspace_root is None:
                    raise ExecutionWorkspaceError("WB_EXECUTION_WORKSPACE_ROOT_REQUIRED")
                if not parsed.branch:
                    raise ExecutionWorkspaceError("WB_EXECUTION_BRANCH_REQUIRED")
                profile = load_hydration_profile(parsed.workspace_root, parsed.profile)
                result = prepare_worktree(
                    parsed.source_repository,
                    workspace_id=parsed.workspace_id,
                    execution_id=parsed.execution_id,
                    repository_id=parsed.repository_id,
                    branch=parsed.branch,
                    created_for=parsed.created_for,
                    runtime_root=parsed.runtime_root,
                    cleanup_policy=parsed.cleanup_policy or "after_integration",
                    hydration_profile=parsed.profile,
                    profile=profile,
                    workspace_root=parsed.workspace_root,
                    flow_id=parsed.flow_id,
                )
        elif action == "integrate":
            result = integrate_working(parsed.runtime_root, parsed.workspace_id, parsed.execution_id,
                parsed.repository_id, workspace_root=parsed.workspace_root, source_repository=parsed.source_repository,
                target_repository=parsed.target_repository, expected_source_head=parsed.expected_source_head,
                expected_target_head=parsed.expected_target_head, dry_run=parsed.dry_run)
        elif action == "status":
            result = workspace_status(
                parsed.runtime_root, parsed.workspace_id, parsed.execution_id, parsed.repository_id
            )
        elif action == "cleanup-owned":
            result = cleanup_owned(
                parsed.runtime_root,
                parsed.workspace_id,
                parsed.execution_id,
                parsed.repository_id,
                discard_dirty=bool(getattr(parsed, "discard_dirty", False)),
            )
        elif action == "mark-terminal":
            result = mark_terminal(
                parsed.runtime_root,
                parsed.workspace_id,
                parsed.execution_id,
                parsed.repository_id,
                lifecycle_status=parsed.lifecycle_status,
                evidence=parsed.evidence,
            )
        else:
            result = doctor_stale(
                parsed.runtime_root, max_age_hours=parsed.max_age_hours, cleanup=parsed.cleanup
            )
    except ExecutionWorkspaceError as exc:
        out({"command": f"execution-workspace-{action}", "status": "blocked", "failure_code": exc.code, **exc.result})
        return 1
    out({"command": f"execution-workspace-{action}", **result})
    return 0
