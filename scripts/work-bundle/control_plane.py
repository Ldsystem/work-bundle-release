from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import stat
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlsplit

from core import (
    WBArgumentParser,
    out,
    read,
    resolve_project_registry_path,
    resolve_work_bundle_root,
    utc_now_rfc3339,
)
from workspace_resources import (
    CREDENTIAL_TEMPLATE,
    SCRIPT_INDEX_TEMPLATE,
    _load_yaml,
    ensure_workspace_resources,
)
from infrastructure import (
    InfrastructureError,
    atomic_write_bytes,
    atomic_write_text,
    atomic_publish,
    dump_canonical_yaml,
    join_workspace_binding,
    git_head_observation,
    parse_yaml_mapping,
    validate_infrastructure_document,
    validate_current_workspace_layout,
    sync_workspace_agents,
    validate_agents_sync_paths,
    load_workspace_metadata,
    load_project_registry,
    publish_repository_head_observation,
    resolve_config_root,
)
from branch_policy import BranchPolicyError, require_nonprotected_working_branch, resolve_branch_policy, working_branch_candidate
from invocation_observation import report_workspace
from worktree import materialize_source, managed_source_layout, discard_materialized_source, source_store, convert_source_store, preflight_materialize_source


VERSION = "4"
LOCAL_ONLY_GITIGNORE_REFERENCE = Path("references/wb-control-plane-default-gitignore")
AGENTS_TEMPLATE_REFERENCE = Path("references/assets/template/AGENTS.md")
LOCAL_V3_KEYS = {
    "workspace_root",
    "workspace_mode",
    "project_root",
    "source_repository_roles",
    "operation_policy",
    "lifecycle_transaction",
    "migration",
    "source_repositories",
    "metadata_compatibility",
}
RESERVED_V4_KEYS = {"metadata_version", "authority", "workspace", "control_plane", "source_repositories"}
CURRENT_ORCHESTRATION_STORE_ROOTS = (
    "orchestration/spec/active",
    "orchestration/spec/archived",
    "orchestration/plan/active",
    "orchestration/plan/archived",
    "orchestration/result/executor/active",
    "orchestration/result/executor/reviewed",
    "orchestration/result/executor/superseded",
    "orchestration/result/executor/archived",
    "orchestration/result/accepted/active",
    "orchestration/result/accepted/superseded",
    "orchestration/result/accepted/archived",
    "orchestration/review/implementation/active",
    "orchestration/review/implementation/superseded",
    "orchestration/review/implementation/archived",
    "orchestration/review/final/active",
    "orchestration/review/final/archived",
)
CURRENT_ORCHESTRATION_PORTABLE_PATHS = (
    "orchestration/spec/",
    "orchestration/plan/",
    "orchestration/result/executor/",
    "orchestration/result/accepted/",
    "orchestration/review/implementation/",
    "orchestration/review/final/",
)


class ControlPlaneError(RuntimeError):
    def __init__(self, code: str, details: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details or {}


def _yaml_scalar(text: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}:\s*(.*?)\s*$", text, re.MULTILINE)
    return match.group(1).strip().strip('"').strip("'") if match else ""


def _local_only_gitignore() -> str:
    toolkit_root = resolve_work_bundle_root()
    path = toolkit_root / LOCAL_ONLY_GITIGNORE_REFERENCE if toolkit_root else None
    if path is None or not path.is_file():
        raise ControlPlaneError("WB_CONTROL_PLANE_GITIGNORE_REFERENCE_MISSING")
    return path.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n") + "\n"


def _merged_local_only_gitignore(existing: str) -> str:
    required = _local_only_gitignore()
    if not existing:
        return required
    normalized = existing.replace("\r\n", "\n")
    present = {line.strip() for line in normalized.splitlines() if line.strip()}
    missing = [
        line for line in required.splitlines()
        if line and not line.startswith("#") and line not in present
    ]
    if not missing:
        return normalized
    preserved = normalized if normalized.endswith("\n") else normalized + "\n"
    prefix = "# WorkBundle required portable control-plane exclusions\n" + "\n".join(missing) + "\n\n"
    return prefix + preserved


def _agents_template() -> str:
    toolkit_root = resolve_work_bundle_root()
    path = toolkit_root / AGENTS_TEMPLATE_REFERENCE if toolkit_root else None
    if path is None or not path.is_file():
        raise ControlPlaneError("WB_CONTROL_PLANE_AGENTS_REFERENCE_MISSING")
    return path.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n") + "\n"


def _agents_contract_block() -> str:
    checksum = hashlib.sha256(_agents_template().encode("utf-8")).hexdigest()
    return "\n".join([
        "agents_sync:",
        "  managed_section: workspace-agents",
        "  template_path: references/assets/template/AGENTS.md",
        f'  template_checksum_sha256: "{checksum}"',
        "  status: current",
    ])


def _render_synced_agents(workspace_root: Path) -> str:
    try:
        validate_agents_sync_paths(workspace_root)
    except InfrastructureError as exc:
        raise ControlPlaneError(exc.code) from exc
    return _agents_template()


def _sync_agents(workspace_root: Path) -> list[str]:
    return sync_workspace_agents(workspace_root, _agents_template())["changed_files"]


def _repository_execution_issues(path: Path, expected_branch: str, repository_id: str) -> list[str]:
    issues: list[str] = []
    actual_branch = _git(path, "branch", "--show-current")
    if expected_branch and expected_branch != "manual" and actual_branch != expected_branch:
        issues.append(f"WB_CONTROL_PLANE_BRANCH_MISMATCH:{repository_id}")
    if _git(path, "status", "--porcelain=v1", "--untracked-files=all"):
        issues.append(f"WB_CONTROL_PLANE_CHECKOUT_DIRTY:{repository_id}")
    return issues


def _top_level_blocks(text: str) -> dict[str, list[str]]:
    lines = text.splitlines()
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s|$)", line)
        if match:
            current = match.group(1)
            blocks[current] = [line]
        elif current is not None:
            blocks[current].append(line)
    return blocks


def _parse_bool(value: str, default: bool = False) -> bool:
    normalized = value.strip().strip('"').strip("'").lower()
    if normalized in {"true", "yes", "on", "1"}:
        return True
    if normalized in {"false", "no", "off", "0"}:
        return False
    return default


def _quote(value: object) -> str:
    text = str(value or "")
    if not text:
        return '""'
    if re.search(r"[\s:#\[\]{},&*?|<>=!%@`\"']", text):
        return json.dumps(text, ensure_ascii=False)
    return text


def canonical_remote(value: object) -> str:
    remote = str(value or "").strip()
    if not remote:
        return ""
    if re.match(r"^[^/@:\s]+@[^/:\s]+:[^\s]+$", remote):
        user_host, path = remote.split(":", 1)
        remote = f"ssh://{user_host}/{path}"
    if remote.startswith("file://"):
        parsed = urlsplit(remote)
        if parsed.netloc and re.fullmatch(r"[A-Za-z]:", parsed.netloc):
            candidate = parsed.netloc + parsed.path
        elif parsed.netloc:
            candidate = "//" + parsed.netloc + parsed.path
        else:
            candidate = parsed.path
        if re.match(r"^/[A-Za-z]:[\\/]", candidate):
            candidate = candidate[1:]
        remote = str(Path(candidate).expanduser().resolve())
    elif remote.startswith(("/", "./", "../", "~")):
        remote = str(Path(remote).expanduser().resolve())
    elif re.match(r"^[A-Za-z]:[\\/]", remote) or remote.startswith("\\\\"):
        remote = str(Path(remote).expanduser().resolve())
    remote = remote.rstrip("/")
    return remote[:-4] if remote.endswith(".git") and "://" in remote else remote


def validated_remote(value: object) -> str:
    raw = str(value or "").strip()
    if "://" in raw:
        parsed = urlsplit(raw)
        sensitive_query = {"token", "access_token", "password", "passwd", "secret", "key", "credential"}
        if parsed.password is not None or (parsed.username is not None and parsed.scheme in {"http", "https"}) or any(
            key.lower() in sensitive_query for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
        ):
            raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_CREDENTIALS_FORBIDDEN")
    return canonical_remote(raw)


def _declared_remote_values(repository: dict[str, object]) -> frozenset[str]:
    canonical = repository.get("canonical_remote", repository.get("remote"))
    if isinstance(canonical, dict):
        canonical = canonical.get("canonical")
    aliases = repository.get("remote_aliases") or ()
    values = [canonical, *(aliases if isinstance(aliases, (list, tuple)) else ())]
    return frozenset(validated_remote(value) for value in values if str(value or "").strip())


def _remote_matches_declared(actual: object, repository: dict[str, object]) -> bool:
    declared = _declared_remote_values(repository)
    return validated_remote(actual) in declared if declared else not validated_remote(actual)


def _member_with_declared_remotes(
    member: dict[str, object], repository: dict[str, object]
) -> dict[str, object]:
    return {
        **member,
        "remote": str(repository.get("canonical_remote", repository.get("remote")) or ""),
        "remote_aliases": list(repository.get("remote_aliases") or []),
    }


def _git(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args], check=False, capture_output=True, text=True
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _git_checkout_observation(path: Path) -> dict[str, str] | None:
    resolved = path.expanduser().resolve()
    top_level = _git(resolved, "rev-parse", "--show-toplevel")
    if not top_level or Path(top_level).expanduser().resolve() != resolved:
        return None
    branch = _git(resolved, "branch", "--show-current")
    head = git_head_observation(resolved)
    common_dir = _git(resolved, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not branch or head is None or not common_dir:
        raise ControlPlaneError("WB_CONTROL_PLANE_BOUND_GIT_INVALID")
    return {
        "observed_branch": branch,
        "observed_head": head,
        "git_common_dir": common_dir,
    }


def _git_remote(path: Path) -> str:
    return validated_remote(_git(path, "remote", "get-url", "origin"))


def _local_remote_path(remote: str, repository_path: Path) -> Path | None:
    raw = remote.strip()
    if raw.startswith("file://"):
        parsed = urlsplit(raw)
        if parsed.netloc and re.fullmatch(r"[A-Za-z]:", parsed.netloc):
            candidate = parsed.netloc + parsed.path
        elif parsed.netloc:
            candidate = "//" + parsed.netloc + parsed.path
        else:
            candidate = parsed.path
        if re.match(r"^/[A-Za-z]:[\\/]", candidate):
            candidate = candidate[1:]
        return Path(candidate).expanduser().resolve()
    if raw.startswith(("/", "~")):
        return Path(raw).expanduser().resolve()
    if raw.startswith(("./", "../")):
        return (repository_path / raw).resolve()
    if re.match(r"^[A-Za-z]:[\\/]", raw) or raw.startswith("\\\\"):
        return Path(raw).expanduser().resolve()
    return None


def _remove_owned_tree(path: Path) -> None:
    """Remove a transaction-owned tree, including read-only Git object files."""
    def onerror(function, target, _exc_info):
        target_path = Path(target)
        try:
            target_path.chmod(stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        function(target)

    shutil.rmtree(path, onerror=onerror)


def _resolved_git_remote(path: Path) -> str:
    current = path.expanduser().resolve()
    seen: set[Path] = set()
    for depth in range(12):
        if current in seen:
            raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_CHAIN_CYCLE")
        seen.add(current)
        raw = _git(current, "remote", "get-url", "origin")
        if not raw:
            if depth:
                return canonical_remote(str(current))
            raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_REQUIRED")
        validated_remote(raw)
        local = _local_remote_path(raw, current)
        if local is None:
            return canonical_remote(raw)
        if not local.exists():
            raise ControlPlaneError("WB_CONTROL_PLANE_LOCAL_REMOTE_MISSING")
        current = local
    raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_CHAIN_LIMIT_EXCEEDED")


def _resolved_declared_remote(value: object, repository_path: Path) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    validated_remote(raw)
    local = _local_remote_path(raw, repository_path)
    if local is None:
        return canonical_remote(raw)
    if not local.exists():
        raise ControlPlaneError("WB_CONTROL_PLANE_LOCAL_REMOTE_MISSING")
    if not _git(local, "remote", "get-url", "origin"):
        return canonical_remote(str(local))
    return _resolved_git_remote(local)


def _registry_repository_entries(workspace_root: Path) -> list[dict[str, object]]:
    registry = resolve_project_registry_path()
    document = _load_yaml(read(registry)) if registry.is_file() else {}
    projects = document.get("projects") if isinstance(document, dict) else None
    if not isinstance(projects, list):
        return []
    control = (workspace_root / ".work-bundle").resolve()
    matches: list[dict[str, object]] = []
    for project in projects:
        if not isinstance(project, dict):
            continue
        raw_root = str(project.get("work_bundle_root") or "")
        if raw_root and Path(raw_root).expanduser().resolve() == control:
            matches.append(project)
    if len(matches) > 1:
        raise ControlPlaneError("WB_CONTROL_PLANE_REGISTRY_WORKSPACE_AMBIGUOUS")
    if not matches:
        return []
    repositories = matches[0].get("repository_origins")
    if not isinstance(repositories, list):
        repositories = matches[0].get("source_repositories")
    if not isinstance(repositories, list):
        return []
    result: list[dict[str, object]] = []
    for repository in repositories:
        if not isinstance(repository, dict):
            continue
        repository_id = str(repository.get("id") or "")
        if repository_id:
            result.append(dict(repository))
    return result


def _registry_repository_remotes(workspace_root: Path) -> dict[str, str]:
    return {
        str(item.get("id")): str(item.get("remote"))
        for item in _registry_repository_entries(workspace_root)
        if item.get("id") and item.get("remote")
    }


def _is_local_remote(remote: str, repository_path: Path) -> bool:
    return _local_remote_path(remote, repository_path) is not None


def _canonical_migration_remote(
    repository_id: str,
    repository_path: Path,
    declared: object,
    registry: object,
    override: object,
) -> str:
    if not any((declared, registry, override, _git(repository_path, "remote", "get-url", "origin"))):
        if _git_checkout_observation(repository_path) is None:
            raise ControlPlaneError("WB_CONTROL_PLANE_BOUND_GIT_INVALID", {"repository_id": repository_id})
        return ""
    live = _resolved_git_remote(repository_path)
    if override:
        return _resolved_declared_remote(override, repository_path)
    declared_remote = _resolved_declared_remote(declared, repository_path) if declared else ""
    registry_remote = _resolved_declared_remote(registry, repository_path) if registry else ""
    if declared_remote:
        if declared_remote != live:
            raise ControlPlaneError(
                "WB_CONTROL_PLANE_REMOTE_CONFLICT", {"repository_id": repository_id}
            )
        if registry_remote and declared_remote != registry_remote:
            raise ControlPlaneError(
                "WB_CONTROL_PLANE_CANONICAL_REMOTE_CONFLICT", {"repository_id": repository_id}
            )
        return declared_remote
    if registry_remote and registry_remote != live and not _is_local_remote(live, repository_path):
        raise ControlPlaneError(
            "WB_CONTROL_PLANE_CANONICAL_REMOTE_CONFLICT", {"repository_id": repository_id}
        )
    return registry_remote or live


def _workspace_slug(workspace_root: Path, text: str) -> str:
    workspace = parse_yaml_mapping(text, source="project metadata").get("workspace")
    return (str(workspace.get("slug") or "") if isinstance(workspace, dict) else workspace_root.name) or "workspace"


def _workspace_id(text: str) -> str:
    workspace = parse_yaml_mapping(text, source="project metadata").get("workspace")
    return str(workspace.get("id") or "") if isinstance(workspace, dict) else ""


def _workspace_value(text: str, key: str) -> str:
    workspace = parse_yaml_mapping(text, source="project metadata").get("workspace")
    return str(workspace.get(key) or "") if isinstance(workspace, dict) else ""


def _control_plane_remote(text: str) -> str:
    control = parse_yaml_mapping(text, source="project metadata").get("control_plane")
    repository = control.get("repository") if isinstance(control, dict) else None
    return str(repository.get("remote") or "") if isinstance(repository, dict) else ""


def _v3_repositories(text: str) -> list[dict[str, object]]:
    document = parse_yaml_mapping(text, source="historical project metadata")
    raw = document.get("source_repositories", [])
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORIES_INVALID")
    repositories = [dict(item) for item in raw]
    for repository in repositories:
        repository["git_repository"] = _parse_bool(str(repository.get("git_repository", "false")))
        repository["remote"] = validated_remote(repository.get("remote"))
    return repositories


def _v4_repositories(text: str) -> list[dict[str, object]]:
    document = parse_yaml_mapping(text, source="project metadata")
    raw_repositories = document.get("source_repositories")
    repositories = [dict(item) for item in raw_repositories if isinstance(item, dict)] if isinstance(raw_repositories, list) else []
    # The generic parser retains remote as a mapping. Normalize its canonical field.
    for repository in repositories:
        remote = repository.get("remote")
        if isinstance(remote, dict):
            canonical_value = remote.get("canonical")
            repository["canonical_remote"] = validated_remote(
                "" if str(canonical_value).lower() in {"null", "~", "none"} else canonical_value
            )
            aliases = remote.get("aliases")
            repository["remote_aliases"] = [
                validated_remote(alias)
                for alias in aliases
            ] if isinstance(aliases, list) else []
        else:
            repository["canonical_remote"] = validated_remote(repository.get("canonical"))
            repository["remote_aliases"] = []
        materialization = repository.get("materialization")
        locator = repository.get("locator")
        repository["locator_type"] = str(locator.get("type", "")) if isinstance(locator, dict) else ""
        repository["materialization_raw"] = (
            materialization.get("required", "") if isinstance(materialization, dict) else ""
        )
        repository["materialization_state"] = (
            str(materialization.get("state", "")) if isinstance(materialization, dict) else ""
        )
        repository["required"] = (
            _parse_bool(str(materialization.get("required", "false")))
            if isinstance(materialization, dict)
            else False
        )
        workspace_binding = repository.get("workspace_binding")
        repository["workspace_binding_type"] = (
            str(workspace_binding.get("type", "")) if isinstance(workspace_binding, dict) else ""
        )
        repository["workspace_binding_name"] = (
            str(workspace_binding.get("name", "")) if isinstance(workspace_binding, dict) else ""
        )
        repository["workspace_binding_path"] = (
            str(workspace_binding.get("path", "")) if isinstance(workspace_binding, dict) else ""
        )
        deferred = repository.get("deferred_remote")
        repository["deferred_proposal_id"] = (
            str(deferred.get("proposal_id", "")) if isinstance(deferred, dict) else ""
        )
        repository["deferred_transaction_id"] = (
            str(deferred.get("transaction_id", "")) if isinstance(deferred, dict) else ""
        )
        repository["deferred_replay_key"] = (
            str(deferred.get("replay_key", "")) if isinstance(deferred, dict) else ""
        )
    return repositories


def _portable_unknown_blocks(text: str) -> list[str]:
    result: list[str] = []
    for key, lines in _top_level_blocks(text).items():
        if key in LOCAL_V3_KEYS or key in RESERVED_V4_KEYS or key in {"prefer_subagent", "agents_sync"}:
            continue
        result.append("\n".join(lines).rstrip())
    return [item for item in result if item]


def _derive_workspace_id(slug: str, repositories: Iterable[dict[str, object]]) -> str:
    identities = [
        "|".join(
            [
                str(repo.get("id", "")),
                canonical_remote(repo.get("remote")),
                str(repo.get("workspace_binding_type", "")),
                str(repo.get("workspace_binding_name", "")),
            ]
        )
        for repo in repositories
    ]
    payload = "\n".join([slug, *sorted(identities)])
    return "wb-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _render_v4(
    workspace_root: Path,
    v3_text: str,
    remote_overrides: dict[str, str] | None = None,
) -> tuple[str, str, list[dict[str, object]]]:
    document = parse_yaml_mapping(v3_text, source="historical project metadata")
    mode = str(document.get("workspace_mode") or "")
    if not mode and str(document.get("metadata_version")) == "2":
        declared_root = document.get("project_root")
        if declared_root and Path(str(declared_root)).expanduser().resolve() == workspace_root:
            mode = "single-repository"
        elif declared_root and Path(str(declared_root)).expanduser().resolve().parent == workspace_root:
            mode = "multi-repository"
    if mode not in {"single-repository", "multi-repository"}:
        raise ControlPlaneError("WB_CONTROL_PLANE_WORKSPACE_MODE_INVALID")
    repositories = _v3_repositories(v3_text)
    if not repositories and _yaml_scalar(v3_text, "metadata_version") == "2":
        registered = _registry_repository_entries(workspace_root)
        if not registered:
            local_root = Path(str(document.get("project_root") or workspace_root)).expanduser().resolve()
            registered = [{
                "id": local_root.name,
                "path": str(local_root),
                "remote": _git_remote(local_root),
                "git_repository": bool(_git(local_root, "rev-parse", "--git-dir")),
            }]
        repositories = [
            {
                "id": str(item.get("id") or workspace_root.name),
                "project_root": str(item.get("path") or workspace_root),
                "origin_id": str(item.get("id") or workspace_root.name),
                "git_repository": bool(item.get("git_repository", True)),
                "expected_branch": str(item.get("expected_branch") or "main"),
                "remote": str(item.get("remote") or ""),
                "operation_policy": "inherit",
            }
            for item in registered
        ]
    if not repositories:
        raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORIES_MISSING")
    if mode == "single-repository" and len(repositories) != 1:
        raise ControlPlaneError("WB_CONTROL_PLANE_SINGLE_REPOSITORY_COUNT_INVALID")
    overrides = remote_overrides or {}
    repository_ids = {str(repository.get("id") or "") for repository in repositories}
    unknown_overrides = sorted(set(overrides) - repository_ids)
    if unknown_overrides:
        raise ControlPlaneError(
            "WB_CONTROL_PLANE_REMOTE_OVERRIDE_UNKNOWN", {"repository_id": unknown_overrides[0]}
        )
    registry_remotes = _registry_repository_remotes(workspace_root)
    for repository in repositories:
        repository_id = str(repository.get("id") or "")
        local_path = Path(str(repository.get("project_root") or "")).expanduser().resolve()
        if mode == "single-repository":
            if local_path != workspace_root:
                raise ControlPlaneError("WB_CONTROL_PLANE_ROOT_BINDING_PATH_MISMATCH")
            repository["workspace_binding_type"] = "root"
            repository["workspace_binding_name"] = ""
        else:
            if local_path.parent != workspace_root:
                raise ControlPlaneError("WB_WORKSPACE_LAYOUT_NONCANONICAL", {"repository_id": repository_id, "declared_root": str(local_path)})
            repository["workspace_binding_type"] = "member"
            repository["workspace_binding_name"] = local_path.name
        if bool(repository.get("git_repository")):
            try:
                actual_remote = _canonical_migration_remote(
                    repository_id,
                    local_path,
                    repository.get("remote"),
                    registry_remotes.get(repository_id),
                    overrides.get(repository_id),
                )
            except ControlPlaneError as exc:
                raise ControlPlaneError(exc.code, {"repository_id": repository.get("id")}) from exc
            repository["remote"] = actual_remote
    slug = _workspace_slug(workspace_root, v3_text)
    workspace_id = _workspace_id(v3_text) or _derive_workspace_id(slug, repositories)
    lines = [
        "metadata_version: 4",
        "authority: canonical",
        "workspace:",
        f"  id: {_quote(workspace_id)}",
        f"  slug: {_quote(slug)}",
        f"  mode: {mode}",
        "control_plane:",
        "  schema_version: 1",
        "  repository:",
        '    remote: ""',
        "  sync_policy:",
        "    mode: manual",
        "source_repositories:",
    ]
    for repository in repositories:
        remote = canonical_remote(repository.get("remote"))
        default_branch = str(repository.get("expected_branch") or "main")
        lines.extend(
            ([
                f"  - id: {_quote(repository.get('id'))}",
                "    role: source",
                "    remote:",
                f"      canonical: {_quote(remote)}",
                "      aliases: []",
                *(["    locator:", "      type: manual", f"      value: {_quote(repository.get('id'))}"] if not remote else []),
                f"    default_branch: {_quote(default_branch)}",
            ] if bool(repository.get("git_repository")) else [
                f"  - id: {_quote(repository.get('id'))}",
                "    role: source",
                "    locator:",
                "      type: manual",
                f"      value: {_quote(repository.get('origin_id') or repository.get('id'))}",
                "    default_branch: manual",
            ]) + ([
                "    workspace_binding:",
                "      type: root",
            ] if mode == "single-repository" else [
                "    workspace_binding:",
                "      type: member",
                f"      name: {_quote(repository.get('workspace_binding_name'))}",
            ]) + [
                "    materialization:",
                "      required: true",
                "    operation_policy: inherit",
            ]
        )
    lines.append(_agents_contract_block())
    lines.extend(_portable_unknown_blocks(v3_text))
    return "\n".join(lines).rstrip() + "\n", workspace_id, repositories


def _proposal(
    workspace_root: Path, text: str, remote_overrides: dict[str, str] | None = None
) -> dict[str, object]:
    rendered, workspace_id, repositories = _render_v4(workspace_root, text, remote_overrides)
    digest = hashlib.sha256()
    digest.update(text.encode("utf-8"))
    digest.update(b"\0")
    digest.update(rendered.encode("utf-8"))
    return {
        "proposal_id": "cp4-" + digest.hexdigest()[:24],
        "workspace_id": workspace_id,
        "rendered": rendered,
        "repositories": repositories,
        "portable_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
    }


def _migration_layout(workspace_root: Path, document: dict[str, object]) -> str:
    """Classify explicit historical bindings, independently of current admission."""
    version = str(document.get("metadata_version"))
    if version == "4":
        validate_infrastructure_document(document, family="workspace-project-metadata")
        mode = document["workspace"]["mode"]
        if mode == "single-repository":
            return "single"
        validate_current_workspace_layout(document, workspace_root=workspace_root)
        return "container"
    if version not in {"2", "3"}:
        raise ControlPlaneError("WB_CONTROL_PLANE_MIGRATION_SOURCE_UNSUPPORTED")
    mode = document.get("workspace_mode")
    if version == "2" and not mode:
        declared = document.get("project_root")
        if declared and Path(str(declared)).expanduser().resolve() == workspace_root:
            return "single"
        if declared and Path(str(declared)).expanduser().resolve().parent == workspace_root:
            return "container"
    if mode == "single-repository":
        declared = document.get("project_root")
        repositories = document.get("source_repositories", [])
        roots = [item.get("project_root") for item in repositories if isinstance(item, dict)] if isinstance(repositories, list) else []
        if declared and Path(str(declared)).expanduser().resolve() != workspace_root:
            raise ControlPlaneError("WB_CONTROL_PLANE_ROOT_BINDING_PATH_MISMATCH")
        if roots and (len(roots) != 1 or not roots[0] or Path(str(roots[0])).expanduser().resolve() != workspace_root):
            raise ControlPlaneError("WB_CONTROL_PLANE_ROOT_BINDING_PATH_MISMATCH")
        if not declared and not roots:
            raise ControlPlaneError("WB_CONTROL_PLANE_ROOT_BINDING_PATH_MISMATCH")
        return "single"
    if mode == "multi-repository":
        return "container"
    raise ControlPlaneError("WB_WORKSPACE_LAYOUT_NONCANONICAL", {"declared_mode": mode, "required_action": "separately authorized canonical replication"})


def _conversion_entry(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value or Path(value).is_absolute():
        raise ControlPlaneError("WB_CONTROL_PLANE_OWNERSHIP_ENTRY_INVALID")
    return value


def _conversion_git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}, capture_output=True, text=True)
    if result.returncode:
        raise ControlPlaneError("WB_CONTROL_PLANE_SOURCE_GIT_INVALID", {"git_exit_code": result.returncode})
    return result.stdout.rstrip("\n")


def _conversion_git_facts(root: Path) -> dict[str, object]:
    git_dir = root / ".git"
    if not git_dir.is_dir() or any(path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())
                                   for path in (git_dir, git_dir / 'objects')):
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    if (git_dir / 'config.worktree').exists() or _git(root, 'config', '--bool', '--get', 'extensions.worktreeConfig') == 'true':
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    common = Path(_conversion_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    if common != git_dir or Path(_conversion_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    if _git(root, "config", "--get", "core.worktree") or (git_dir / "objects/info/alternates").exists():
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    from execution_workspace import _worktree_entries
    if len(_worktree_entries(root)) != 1:
        raise ControlPlaneError("WB_CONTROL_PLANE_ACTIVE_WORKTREE")
    locks = sorted(str(path.relative_to(git_dir)) for path in git_dir.rglob("*.lock"))
    if locks:
        raise ControlPlaneError("WB_CONTROL_PLANE_RESOURCE_LOCKED", {"locked_paths": [f".git/{path}" for path in locks]})
    index = git_dir / "index"
    if any((git_dir / name).is_symlink() for name in ('index', 'config', 'config.worktree', 'HEAD')):
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    if any(item.startswith("160000 ") for item in _conversion_git(root, "ls-files", "--stage", "-z").split("\0")):
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    remotes = {}
    for remote in _conversion_git(root, "remote").splitlines():
        values = _conversion_git(root, "remote", "get-url", "--all", remote).splitlines()
        push_values = _conversion_git(root, "remote", "get-url", "--push", "--all", remote).splitlines()
        # Relative local remotes change meaning when the root moves.
        for value in [*values, *push_values]:
            validated_remote(value)
            if _is_local_remote(value, root) and not Path(value).is_absolute() and not value.startswith("file://"):
                raise ControlPlaneError("WB_CONTROL_PLANE_RELATIVE_REMOTE_UNSUPPORTED")
        remotes[remote] = {"fetch": values, "push": push_values}
    return {"head": _conversion_git(root, "rev-parse", "HEAD"), "branch": _conversion_git(root, "branch", "--show-current"), "refs": _conversion_git(root, "for-each-ref", "--format=%(refname) %(objectname)"), "remotes": remotes, "index_entries": _conversion_git(root, "ls-files", "--stage", "-z"), "git_common_dir": str(common)}


def _conversion_execution_facts(workspace_root: Path, workspace_id: str, runtime_roots: list[Path], *, source_roots: list[Path] | None = None) -> dict[str, object]:
    from execution_workspace import (
        default_runtime_root, _read_record, _current_binding_owners, assert_binding_released_for_cleanup,
        ExecutionWorkspaceError, _orchestration_context, _load_orchestration_module,
    )
    roots = {default_runtime_root(), workspace_root / ".work-bundle/runtime/worktrees", *runtime_roots}
    bindings = []
    selected_roots = {path.resolve() for path in (source_roots or [workspace_root])}
    # Consume the current task-binding owner without borrowing the other CLI's
    # top-level core module in a mixed-process harness.
    try:
        with _orchestration_context():
            owner = _load_orchestration_module("execution_context.py", alias="_wb_conversion_execution_context")
            if owner is None:
                raise ControlPlaneError("WB_CONTROL_PLANE_EXECUTION_BINDINGS_UNAVAILABLE")
            for candidate in owner._iter_task_bindings(workspace_root):
                identity = candidate.get("git_identity", {})
                source = identity.get("source_repository") if isinstance(identity, dict) else None
                execution_path = candidate.get("execution_path")
                affects_source = (source and Path(str(source)).resolve() in selected_roots) or (execution_path and Path(str(execution_path)).resolve() in selected_roots)
                if candidate.get("workspace_id") != workspace_id or not affects_source:
                    continue
                binding = owner._load_task_binding_ownership(workspace_root, str(candidate.get("plan_id", "")), str(candidate.get("task_id", "")))
                roots.add(Path(str(binding["runtime_root"])))
                bindings.append(binding)
                if binding["ownership"]["state"] != "released":
                    raise ControlPlaneError("WB_CONTROL_PLANE_ACTIVE_EXECUTION_BINDING", {"plan_id": binding["plan_id"], "task_id": binding["task_id"]})
    except SystemExit as exc:
        raise ControlPlaneError("WB_CONTROL_PLANE_EXECUTION_BINDING_INVALID") from exc
    inspected = []
    for runtime in sorted(roots):
        if runtime.is_symlink() or (runtime / workspace_id).is_symlink():
            raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED", {"runtime_root": str(runtime)})
        runtime = runtime.expanduser().resolve()
        inspected.append(str(runtime))
        for record in sorted((runtime / workspace_id).glob("*/.state/*.json")):
            try:
                state, identity = _read_record(record)
                if not identity.get("source_repository") or Path(identity["source_repository"]).resolve() not in selected_roots:
                    continue
                if state.get("lifecycle_status", "active") == "active":
                    raise ControlPlaneError("WB_CONTROL_PLANE_ACTIVE_EXECUTION_BINDING", {"state_path": str(record)})
                for live_owner in _current_binding_owners(
                    runtime, workspace_id, str(state["id"]), str(state["repository_id"]),
                    state, identity, workspace_root=workspace_root, require_current_layout=False,
                ):
                    assert_binding_released_for_cleanup(live_owner)
            except ExecutionWorkspaceError as exc:
                raise ControlPlaneError(exc.code, {"state_path": str(record)}) from exc
    return {"inspected_runtime_roots": inspected, "released_task_bindings": bindings}


def _single_conversion_proposal(
    workspace_root: Path, before: str, *, source_owned: list[str], retained_entries: list[str],
    member_name: str | None = None, remote_overrides: dict[str, str] | None = None,
    execution_runtime_roots: list[Path] | None = None,
) -> dict[str, object]:
    registry = resolve_project_registry_path()
    if registry.is_symlink() or registry.parent.is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED")
    document = parse_yaml_mapping(before, source="historical project metadata")
    if _migration_layout(workspace_root, document) != "single":
        raise ControlPlaneError("WB_WORKSPACE_LAYOUT_NONCANONICAL")
    if workspace_root.is_symlink() or (workspace_root / ".work-bundle").is_symlink() or (workspace_root / ".work-bundle/project.yaml").is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED")
    if str(document.get("metadata_version")) == "4":
        rendered_document = parse_yaml_mapping(before, source="project metadata")
        repository = rendered_document["source_repositories"][0]
        if remote_overrides:
            if set(remote_overrides) != {repository["id"]}:
                raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_OVERRIDE_UNKNOWN")
            repository["remote"]["canonical"] = remote_overrides[repository["id"]]
        portable_repositories = _v4_repositories(dump_canonical_yaml(rendered_document))
        for item in portable_repositories:
            if item.get("canonical_remote"):
                _canonical_migration_remote(str(item["id"]), workspace_root, item.get("canonical_remote"), _registry_repository_remotes(workspace_root).get(str(item["id"])), (remote_overrides or {}).get(str(item["id"])))
    else:
        rendered, _, _ = _render_v4(workspace_root, before, remote_overrides)
        rendered_document = parse_yaml_mapping(rendered, source="project metadata")
        repository = rendered_document["source_repositories"][0]
    workspace_id = str(rendered_document["workspace"]["id"])
    repository_id = str(repository["id"])
    name = member_name or repository_id
    _conversion_entry(name)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_PATH_INVALID")
    rendered_document["workspace"]["mode"] = "multi-repository"
    repository["workspace_binding"] = {"type": "member", "name": name}
    rendered_document["agents_sync"] = parse_yaml_mapping(_agents_contract_block(), source="AGENTS sync metadata")["agents_sync"]
    validate_current_workspace_layout(rendered_document)
    rendered = dump_canonical_yaml(rendered_document)
    member = workspace_root / name
    if member.exists() or member.is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION", {"member_root": str(member)})
    sources = {_conversion_entry(value) for value in source_owned}
    retained = {".work-bundle", "credentials", *(_conversion_entry(value) for value in retained_entries)}
    resources = document.get("workspace_resources", {})
    if isinstance(resources, dict):
        for resource in resources.values():
            if isinstance(resource, dict) and resource.get("path"):
                path = Path(str(resource["path"]))
                if path.is_absolute() or ".." in path.parts or not path.parts:
                    raise ControlPlaneError("WB_CONTROL_PLANE_RESOURCE_PATH_INVALID")
                retained.add(_conversion_entry(path.parts[0]))
    if sources & retained or ".git" in retained:
        raise ControlPlaneError("WB_CONTROL_PLANE_OWNERSHIP_CONFLICT", {"conflicting_entries": sorted(sources & retained)})
    entries = {path.name for path in workspace_root.iterdir()}
    if sources - entries or (set(retained_entries) - entries):
        raise ControlPlaneError("WB_CONTROL_PLANE_OWNERSHIP_ENTRY_MISSING")
    source_git = workspace_root / ".git"
    if source_git.exists() or source_git.is_symlink():
        facts = _conversion_git_facts(workspace_root)
    else:
        locator = repository.get("locator", {})
        if locator.get("type") != "manual" or _git(workspace_root, "rev-parse", "--show-toplevel"):
            raise ControlPlaneError("WB_CONTROL_PLANE_SOURCE_GIT_INVALID")
        facts = None
    tracked = _conversion_git(workspace_root, "ls-files", "-z").split("\0") if facts is not None else []
    conflicts = sorted(path for path in tracked if path and path.split("/", 1)[0] in retained)
    if conflicts:
        code = "WB_CONTROL_PLANE_SOURCE_TRACKS_CONTROL_PLANE" if any(path.startswith(".work-bundle/") for path in conflicts) else "WB_CONTROL_PLANE_RETAINED_RESOURCE_TRACKED"
        raise ControlPlaneError(code, {"conflicting_paths": conflicts, "required_action": "resource owner resolves tracking under separate authority; then obtain a fresh proposal"})
    unresolved = sorted(entries - sources - retained)
    if unresolved or (facts is not None and ".git" not in sources):
        raise ControlPlaneError("WB_CONTROL_PLANE_OWNERSHIP_UNRESOLVED", {"unclassified_entries": unresolved, "retained_entries": sorted(entries & retained), "source_owned_entries": sorted(sources)})
    for relative in sorted(retained & entries):
        if (workspace_root / relative).is_symlink():
            raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED", {"path": relative})
    credential_store = workspace_root / "credentials/credentials.yaml"
    if credential_store.is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED", {"path": "credentials/credentials.yaml"})
    control_git = workspace_root / ".work-bundle/.git"
    if control_git.exists() and (control_git.is_symlink() or not control_git.is_dir()):
        raise ControlPlaneError("WB_CONTROL_PLANE_LINKED_CHECKOUT_UNSUPPORTED")
    if control_git.is_dir() and any(control_git.rglob("*.lock")):
        raise ControlPlaneError("WB_CONTROL_PLANE_RESOURCE_LOCKED", {"path": ".work-bundle/.git"})
    registry = resolve_project_registry_path()
    if registry.is_symlink() or registry.parent.is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED")
    registry_before = read(registry)
    bindings = _registry_bindings()
    _bindings_document(bindings, registry_before or "projects: []\n")
    binding = bindings.get(workspace_id)
    if binding:
        repositories = binding.get("repositories", {})
        local = repositories.get(repository_id) if isinstance(repositories, dict) else None
        if Path(str(binding.get("workspace_root") or "")).resolve() != workspace_root or not isinstance(local, dict) or Path(str(local.get("project_root") or "")).resolve() != workspace_root or set(repositories) != {repository_id}:
            raise ControlPlaneError("WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH")
    execution = _conversion_execution_facts(workspace_root, workspace_id, execution_runtime_roots or [])
    placement = []
    for relative in sorted(entries):
        item = (workspace_root / relative).lstat()
        stable_identity = [relative, item.st_dev, item.st_ino, item.st_mode]
        placement.append(stable_identity if relative in {".git", ".codegraph"} else [*stable_identity, item.st_size, item.st_mtime_ns])
    source_root_mode = stat.S_IMODE(workspace_root.stat().st_mode)
    identity = {"before": before, "rendered": rendered, "registry": registry_before, "source_root": str(workspace_root), "source_root_mode": source_root_mode, "member_root": str(member), "source_owned_entries": sorted(sources), "retained_entries": sorted(entries & retained), "source_git": facts, "placement": placement, "execution": execution}
    proposal_id = "cp4-" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return {"proposal_id": proposal_id, "workspace_id": workspace_id, "repository_id": repository_id, "rendered": rendered, "portable_sha256": hashlib.sha256(rendered.encode()).hexdigest(), "source_git": facts, "source_root": str(workspace_root), "source_root_mode": source_root_mode, "member_root": str(member), "source_owned_entries": sorted(sources), "retained_entries": sorted(entries & retained), "inspected_runtime_roots": execution["inspected_runtime_roots"]}


def _apply_single_conversion(workspace_root: Path, proposal: dict[str, object]) -> dict[str, object]:
    """Own only direct renames and the existing atomic publication boundary."""
    member = Path(str(proposal["member_root"]))
    moves: list[str] = []
    created_member = False
    try:
        member.mkdir()
        created_member = True
        if os.name != "nt":
            member.chmod(int(proposal["source_root_mode"]))
        for entry in proposal["source_owned_entries"]:
            (workspace_root / entry).rename(member / entry)
            moves.append(entry)
        document = parse_yaml_mapping(str(proposal["rendered"]), source="converted project metadata")
        validate_current_workspace_layout(document, workspace_root=workspace_root)
        before = proposal["source_git"]
        if before is not None:
            current = _conversion_git_facts(member)
            if any(current[key] != before[key] for key in ("head", "branch", "refs", "remotes", "index_entries")):
                raise ControlPlaneError("WB_CONTROL_PLANE_SOURCE_IDENTITY_CHANGED")
        else:
            if (member / ".git").exists() or _git(member, "rev-parse", "--show-toplevel"):
                raise ControlPlaneError("WB_CONTROL_PLANE_SOURCE_IDENTITY_CHANGED")
            current = {"head": "", "branch": "", "git_common_dir": ""}
        bindings = _registry_bindings()
        workspace_id = str(proposal["workspace_id"])
        binding = dict(bindings.get(workspace_id) or {})
        repository_id = str(proposal["repository_id"])
        local = dict(binding.get("repositories", {}).get(repository_id) or {})
        manual = document["source_repositories"][0].get("locator", {}).get("type") == "manual"
        local.update({"project_root": str(member), "checkout_kind": "manual" if manual else "local-project", "observed_branch": current["branch"], "observed_head": current["head"], "observed_at": utc_now_rfc3339(), "git_common_dir": _git(member, "rev-parse", "--git-common-dir") if manual and before is not None else current["git_common_dir"]})
        control = workspace_root / ".work-bundle"
        binding.update({"slug": document["workspace"]["slug"], "workspace_root": str(workspace_root), "control_plane_path": str(control), "control_plane_remote": _git_remote(control), "observed_control_plane_head": _git(control, "rev-parse", "HEAD"), "repositories": {repository_id: local}})
        bindings[workspace_id] = binding
        registry = resolve_project_registry_path()
        registry_text = _bindings_document(bindings, read(registry) or "projects: []\n")
        join_workspace_binding(document, parse_yaml_mapping(registry_text, source="project registry"), expected_workspace_root=workspace_root)
        changed = _atomic_publish({control / "project.yaml": str(proposal["rendered"]), registry: registry_text, workspace_root / "AGENTS.md": _render_synced_agents(workspace_root)})
        return {"workspace_id": workspace_id, "changed_files": [*changed, *[str(member / entry) for entry in moves]], "moved_entries": moves}
    except BaseException as exc:
        remaining = []
        for entry in reversed(moves):
            try:
                if (workspace_root / entry).exists() or (workspace_root / entry).is_symlink():
                    raise OSError("inverse destination exists")
                (member / entry).rename(workspace_root / entry)
            except OSError:
                remaining.append({"from": str(workspace_root / entry), "to": str(member / entry)})
        if created_member:
            try:
                member.rmdir()
            except OSError:
                pass
        details = {"partial_moves": remaining, "changed_files": [item["to"] for item in remaining]}
        if isinstance(exc, ControlPlaneError):
            details.update(exc.details)
            details["changed_files"] = sorted(set(details["changed_files"]) | set(exc.details.get("rollback_failures", [])))
        raise ControlPlaneError("WB_CONTROL_PLANE_CONVERSION_PARTIAL" if remaining or getattr(exc, "code", "") == "WB_CONTROL_PLANE_TRANSACTION_RECOVERY_REQUIRED" else "WB_CONTROL_PLANE_CONVERSION_FAILED", {**details, "cause": getattr(exc, "code", type(exc).__name__)}) from exc


def _atomic_write(path: Path, text: str) -> bool:
    if read(path) == text:
        return False
    atomic_write_text(path, text)
    return True


def _atomic_publish(payloads: dict[Path, str]) -> list[str]:
    try:
        return atomic_publish(payloads, writer=_atomic_write)
    except InfrastructureError as exc:
        raise ControlPlaneError(exc.code, exc.details) from exc


def _protected_tracked_paths(workspace_root: Path) -> list[str]:
    control = (workspace_root / ".work-bundle").resolve()
    top_raw = _git(control, "rev-parse", "--show-toplevel")
    if not top_raw:
        return []
    top = Path(top_raw).resolve()
    tracked = _git(top, "ls-files").splitlines()
    protected: list[str] = []
    for tracked_path in tracked:
        relative = tracked_path
        if top != control:
            prefix = ".work-bundle/"
            if not relative.startswith(prefix):
                continue
            relative = relative[len(prefix) :]
        name = Path(relative).name
        if (
            relative == "git" or relative.startswith("git/")
            or relative == "runtime" or relative.startswith("runtime/")
            or relative == "orchestration/execution-state"
            or (
                relative.startswith("orchestration/execution-state/")
                and not relative.startswith("orchestration/execution-state/archived/")
            )
            or relative == "credentials" or relative.startswith("credentials/")
            or name.endswith((".secret", ".key", ".pem", ".log"))
            or name == ".env" or name.startswith(".env.")
        ):
            protected.append(relative)
    return sorted(set(protected))


def _source_tracks_control_plane(workspace_root: Path) -> bool:
    top = _git(workspace_root, "rev-parse", "--show-toplevel")
    return bool(top and Path(top).resolve() == workspace_root and _git(workspace_root, "ls-files", ".work-bundle"))


def _write_bindings(bindings: dict[str, dict[str, object]]) -> Path:
    registry = resolve_project_registry_path()
    _atomic_write(registry, _bindings_document(bindings, read(registry) or "projects: []\n"))
    return registry


def _bindings_document(bindings: dict[str, dict[str, object]], original: str) -> str:
    document = parse_yaml_mapping(original, source="project registry")
    document.setdefault("projects", [])
    document["device_bindings"] = bindings
    validate_infrastructure_document(document, family="project-registry")
    return dump_canonical_yaml(document)


def _registry_bindings() -> dict[str, dict[str, object]]:
    registry = resolve_project_registry_path()
    document = parse_yaml_mapping(read(registry) or "projects: []\ndevice_bindings: {}\n", source="project registry")
    bindings = document.get("device_bindings")
    return {
        str(key): dict(value)
        for key, value in bindings.items()
        if isinstance(value, dict)
    } if isinstance(bindings, dict) else {}


def _binding_root_matches(actual_root: Path | None, expected_root: Path, *, portable_valid: bool) -> bool:
    """Consume the native portable-valid and exact device-root comparison facts."""
    matched = actual_root == expected_root
    report_workspace(expected_root if portable_valid and matched else None)
    return matched


def _binding_from_v3(
    workspace_root: Path, workspace_id: str, slug: str, repositories: list[dict[str, object]]
) -> dict[str, object]:
    local: dict[str, dict[str, object]] = {}
    for repository in repositories:
        path = Path(str(repository.get("project_root") or "")).expanduser().resolve()
        observed_branch = _git(path, "branch", "--show-current")
        observed_head = _git(path, "rev-parse", "HEAD")
        git_common_dir = _git(path, "rev-parse", "--git-common-dir")
        checkout_kind = str(repository.get("checkout_kind") or "external")
        if not repository.get("remote") or (not observed_branch and not observed_head and not git_common_dir):
            checkout_kind = "manual"
        local[str(repository.get("id") or "")] = {
            "project_root": str(path),
            "checkout_kind": checkout_kind,
            "observed_branch": observed_branch,
            "observed_head": observed_head,
            "observed_at": utc_now_rfc3339(),
            "git_common_dir": git_common_dir,
        }
    control = workspace_root / ".work-bundle"
    return {
        "slug": slug,
        "workspace_root": str(workspace_root),
        "control_plane_path": str(control),
        "control_plane_remote": _git_remote(control),
        "observed_control_plane_head": _git(control, "rev-parse", "HEAD"),
        "repositories": local,
    }


def _portable_failures(text: str, workspace_root: Path | None = None, *, diagnostics: list[dict[str, object]] | None = None, catalog=None) -> list[str]:
    failures: list[str] = []
    try:
        document = validate_infrastructure_document(
            parse_yaml_mapping(text, source="project metadata"),
            family="workspace-project-metadata",
        )
        validate_current_workspace_layout(document, workspace_root=workspace_root)
        if "perspective_catalog" in document:
            from perspectives import validate_selection, resolve_workspace_catalog
            binding = validate_selection(document["perspective_catalog"])
            if catalog is None and workspace_root is not None:
                catalog = resolve_workspace_catalog(workspace_root, metadata=document)
            if catalog is not None and catalog.id != binding["id"]:
                raise InfrastructureError("WB_PERSPECTIVE_BINDING_ID_MISMATCH", "Workspace catalog identity differs from binding.")
    except InfrastructureError as exc:
        if diagnostics is not None:
            diagnostics.append({"failure_code": exc.code, **exc.details})
        return [exc.code]
    try:
        repositories = _v4_repositories(text)
        configured_control_remote = _control_plane_remote(text)
        if configured_control_remote:
            validated_remote(configured_control_remote)
    except ControlPlaneError as exc:
        failures.append(exc.code)
        repositories = []
    if not repositories:
        failures.append("WB_CONTROL_PLANE_REPOSITORIES_MISSING")
    seen_ids: set[str] = set()
    seen_member_names: set[str] = set()
    for repository in repositories:
        repository_id = str(repository.get("id") or "")
        if not repository.get("id"):
            failures.append("WB_CONTROL_PLANE_REPOSITORY_ID_MISSING")
        elif repository_id in seen_ids:
            failures.append(f"WB_CONTROL_PLANE_REPOSITORY_ID_DUPLICATE:{repository_id}")
        seen_ids.add(repository_id)
        materialization_state = str(repository.get("materialization_state") or "")
        if (
            not repository.get("canonical_remote")
            and repository.get("locator_type") != "manual"
            and materialization_state != "deferred"
        ):
            failures.append(f"WB_CONTROL_PLANE_REMOTE_REQUIRED:{repository.get('id', '')}")
        if materialization_state and materialization_state not in {"deferred", "attaching", "attached", "failed"}:
            failures.append(f"WB_CONTROL_PLANE_MATERIALIZATION_INVALID:{repository_id}")
        if materialization_state == "deferred" and (
            repository.get("canonical_remote")
            or not repository.get("deferred_proposal_id")
            or not repository.get("deferred_transaction_id")
            or not repository.get("deferred_replay_key")
        ):
            failures.append(f"WB_CONTROL_PLANE_DEFERRED_REMOTE_INVALID:{repository_id}")
        if not repository.get("default_branch"):
            failures.append(f"WB_CONTROL_PLANE_DEFAULT_BRANCH_MISSING:{repository_id}")
        if repository.get("materialization_raw") not in {"true", "false", True, False}:
            failures.append(f"WB_CONTROL_PLANE_MATERIALIZATION_INVALID:{repository_id}")
        member_name = str(repository.get("workspace_binding_name") or "")
        if not member_name:
            failures.append(f"WB_CONTROL_PLANE_MEMBER_BINDING_INVALID:{repository_id}")
        elif member_name in seen_member_names:
            failures.append(f"WB_CONTROL_PLANE_MEMBER_BINDING_DUPLICATE:{member_name}")
        seen_member_names.add(member_name)
    return failures


def _render_new_v4_for_mode(
    slug: str, repositories: list[dict[str, object]], mode: str
) -> tuple[str, str]:
    if mode != "multi-repository":
        raise ControlPlaneError("WB_WORKSPACE_LAYOUT_NONCANONICAL")
    for repository in repositories:
        repository["workspace_binding_type"] = "member"
        repository["workspace_binding_name"] = str(repository.get("id") or "")
    workspace_id = _derive_workspace_id(slug, repositories)
    lines = [
        "metadata_version: 4",
        "authority: canonical",
        "workspace:",
        f"  id: {_quote(workspace_id)}",
        f"  slug: {_quote(slug)}",
        f"  mode: {mode}",
        "control_plane:",
        "  schema_version: 1",
        "  repository:",
        '    remote: ""',
        "  sync_policy:",
        "    mode: manual",
        "source_repositories:",
    ]
    for repository in repositories:
        lines.extend([
            f"  - id: {_quote(repository.get('id'))}",
            "    role: source",
            "    remote:",
            f"      canonical: {_quote(canonical_remote(repository.get('remote')))}",
            "      aliases: []",
            *(["    locator:", "      type: manual", f"      value: {_quote(repository.get('id'))}"] if not repository.get("remote") else []),
            f"    default_branch: {_quote(repository['default_branch'])}",
            "    branch_policy:",
            "      schema_version: 1",
            f"      release_branch: {_quote(repository['branch_policy']['release_branch'])}",
            "      protected_patterns: " + json.dumps(repository['branch_policy']['protected_patterns']),
            "    workspace_binding:",
            "      type: member",
            f"      name: {_quote(repository.get('id'))}",
            "    materialization:",
            f"      required: {str(bool(repository.get('required', True))).lower()}",
            "    operation_policy: inherit",
        ])
    lines.append(_agents_contract_block())
    return "\n".join(lines) + "\n", workspace_id


def _parse_repository_specs(values: list[str], *, required: bool = True) -> list[dict[str, object]]:
    repositories: list[dict[str, object]] = []
    ids: set[str] = set()
    for value in values:
        repository_id, _, remote = value.partition("=")
        normalized = validated_remote(remote)
        if not repository_id or repository_id in ids:
            raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID")
        ids.add(repository_id)
        repositories.append({"id": repository_id, "remote": normalized, "required": required})
    return repositories


def _branch_policy_inputs(parser, *, per_repository: bool = False, working: bool = True) -> None:
    """Remote facts are supplied observations; omitted facts stay unknown/offline."""
    for name in (("working-branch",) if working else ()) + ("release-branch", "protected-pattern", "remote-default-branch", "remote-protected-pattern"):
        parser.add_argument('--' + name, action='append' if per_repository or 'pattern' in name else 'store',
                            default=[] if per_repository or 'pattern' in name else None,
                            metavar='ID=VALUE' if per_repository else 'VALUE')


def _new_repository_policy(repository: dict, working: str, release: str | None = None,
                           patterns=(), remote_default: str | None = None, remote_patterns=()) -> dict:
    extension = {'schema_version': 1, 'release_branch': release or remote_default or ('master' if working.strip().removeprefix('refs/heads/') == 'master' else 'main'),
                 'protected_patterns': list(dict.fromkeys([*patterns, *remote_patterns]))}
    validate_infrastructure_document(extension, family='repository-branch-policy')
    # Git validates release names too; they can never be revision expressions.
    chosen_release = extension['release_branch'].strip().removeprefix('refs/heads/')
    result = subprocess.run(['git', 'check-ref-format', '--branch', chosen_release], capture_output=True, text=True)
    if result.returncode or result.stdout.strip() != chosen_release:
        raise ControlPlaneError('WB_BRANCH_NAME_INVALID', {'branch': chosen_release})
    extension['release_branch'] = chosen_release
    repository['default_branch'] = require_nonprotected_working_branch(working, release_branch=chosen_release, protected_patterns=extension['protected_patterns'])
    repository['branch_policy'] = extension
    return {'remote_default_branch': remote_default, 'remote_protected_patterns': list(remote_patterns),
            'default_evidence': 'supplied' if remote_default else 'unknown',
            'protection_evidence': 'supplied-additions' if remote_patterns else 'unknown'}


def _init_repository_policies(parsed, repositories: list[dict]) -> dict:
    ids = {repository['id'] for repository in repositories}
    choices = {}
    for field in ('working_branch', 'release_branch', 'protected_pattern', 'remote_default_branch', 'remote_protected_pattern'):
        values = {}
        for item in getattr(parsed, field):
            repository_id, separator, value = item.partition('=')
            if not separator or repository_id not in ids or not value or ('pattern' not in field and repository_id in values):
                raise ControlPlaneError('WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID')
            if 'pattern' in field:
                values.setdefault(repository_id, []).append(value)
            else:
                values[repository_id] = value
        choices[field] = values
    evidence = {}
    for repository in repositories:
        repository_id = repository['id']
        evidence[repository_id] = _new_repository_policy(repository,
            choices['working_branch'].get(repository_id, working_branch_candidate(parsed.slug, repository_id)),
            choices['release_branch'].get(repository_id), choices['protected_pattern'].get(repository_id, ()),
            choices['remote_default_branch'].get(repository_id), choices['remote_protected_pattern'].get(repository_id, ()))
        if not repository['remote']:
            _preflight_materialization(repository['remote'], repository)
    return evidence


def _preflight_materialization(remote: str, repository: dict) -> None:
    policy = resolve_branch_policy(repository)
    try:
        preflight_materialize_source(remote, policy['working_branch'], release_branch=policy['release_branch'], protected_patterns=policy['protected_patterns'])
    except BranchPolicyError as exc:
        details = {**exc.details}
        if exc.code == 'WB_WORKING_BRANCH_PROTECTED':
            details['required_action'] = 'set-repository-branch-policy'
            details['repository_id'] = repository.get('id') or repository.get('repository_id')
        raise ControlPlaneError(exc.code, details) from exc
    except ValueError as exc:
        raise ControlPlaneError(str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise ControlPlaneError('WB_BRANCH_NAME_INVALID') from exc


def cmd_init_workspace(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py init-workspace")
    parser.add_argument("workspace_root")
    parser.add_argument("--slug", required=True, observation_safe=True)
    parser.add_argument("--mode", choices=["single-repository", "multi-repository"], default="multi-repository")
    parser.add_argument("--repository", action="append", default=[], metavar="ID[=REMOTE]")
    parser.add_argument("--optional-repository", action="append", default=[], metavar="ID[=REMOTE]")
    _branch_policy_inputs(parser, per_repository=True)
    parser.add_argument("--perspective-source", choices=["registry", "override", "bundled"], help="Optional exact origin; omit both selectors for the offline default without a binding.")
    parser.add_argument("--perspective-id", help="Exact catalog ID; use bundled/software-development for the offline default.")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "init-workspace", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    if parsed.mode != "multi-repository":
        out({"command": "init-workspace", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    metadata = workspace_root / ".work-bundle/project.yaml"
    if metadata.exists():
        out({"command": "init-workspace", "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_ALREADY_INITIALIZED", "changed_files": []})
        return 1
    try:
        repositories = _parse_repository_specs(parsed.repository) + _parse_repository_specs(parsed.optional_repository, required=False)
        if not repositories or len({str(item["id"]) for item in repositories}) != len(repositories):
            raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORIES_MISSING" if not repositories else "WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID")
        branch_evidence = _init_repository_policies(parsed, repositories)
        rendered, workspace_id = _render_new_v4_for_mode(parsed.slug, repositories, parsed.mode)
        from perspectives import resolve_catalog_selection, selection_payload, _contained
        selection = None
        catalog_writes = {}
        if parsed.perspective_source is not None or parsed.perspective_id is not None:
            if not parsed.perspective_source or not parsed.perspective_id:
                raise ControlPlaneError("WB_PERSPECTIVE_SELECTOR_INVALID")
            selection = resolve_catalog_selection(parsed.perspective_source, parsed.perspective_id)
            catalog_text = selection_payload(selection)
            catalog_path = _contained(workspace_root, selection.binding()["path"])
            if catalog_path.exists():
                raise ControlPlaneError("WB_PERSPECTIVE_DESTINATION_CONFLICT", {"path": str(catalog_path)})
            catalog_writes[catalog_path] = catalog_text
            rendered += dump_canonical_yaml({"perspective_catalog": selection.binding()})
        failures = _portable_failures(rendered, workspace_root, catalog=selection.catalog if selection else None)
        if failures:
            raise ControlPlaneError(failures[0])
        local_members = [workspace_root / str(repo["id"]) for repo in repositories if not repo["remote"]]
        if any(path.exists() or path.is_symlink() for path in local_members):
            raise ControlPlaneError("WB_CONTROL_PLANE_MATERIALIZATION_PATH_EXISTS")
        gitignore_text = _merged_local_only_gitignore(read(workspace_root / ".work-bundle/.gitignore"))
    except (ControlPlaneError, InfrastructureError, BranchPolicyError) as exc:
        out({"command": "init-workspace", "status": "issues-found", "failure_code": exc.code, "details": exc.details, "changed_files": []})
        return 1
    report_workspace(workspace_root)
    if parsed.dry_run:
        out({"command": "init-workspace", "status": "passed", "dry_run": True, "workspace_id": workspace_id, "branch_evidence": branch_evidence, "changed_files": []})
        return 0
    bindings = _registry_bindings()
    control = workspace_root / ".work-bundle"
    local_repositories: dict[str, dict[str, object]] = {}
    for repository in repositories:
        repository_id = str(repository["id"])
        project_root = workspace_root / repository_id
        local_repositories[repository_id] = {
            "project_root": str(project_root),
            "checkout_kind": "manual" if not repository["remote"] else "unmaterialized-member",
            "observed_branch": repository["default_branch"] if not repository["remote"] else (_git(project_root, "branch", "--show-current") if project_root.exists() else ""),
            "observed_head": _git(project_root, "rev-parse", "HEAD") if project_root.exists() else "",
            "observed_at": utc_now_rfc3339(),
            "git_common_dir": ".git" if not repository["remote"] else (_git(project_root, "rev-parse", "--git-common-dir") if project_root.exists() else ""),
        }
    bindings[workspace_id] = {
        "slug": parsed.slug,
        "workspace_root": str(workspace_root),
        "control_plane_path": str(control),
        "control_plane_remote": "",
        "observed_control_plane_head": "",
        "repositories": local_repositories,
    }
    registry = resolve_project_registry_path()
    registry_text = _bindings_document(bindings, read(registry) or "projects: []\n")
    try:
        portable = validate_infrastructure_document(
            parse_yaml_mapping(rendered, source=str(metadata)), family="workspace-project-metadata"
        )
        registry_document = validate_infrastructure_document(
            parse_yaml_mapping(registry_text, source=str(registry)), family="project-registry"
        )
        from infrastructure import join_workspace_binding
        join_workspace_binding(portable, registry_document, expected_workspace_root=workspace_root)
    except InfrastructureError as exc:
        out({"command": "init-workspace", "status": "issues-found", "failure_code": exc.code, "changed_files": []})
        return 1
    payloads = {
        metadata: rendered,
        **catalog_writes,
        control / ".gitignore": gitignore_text,
        registry: registry_text,
        workspace_root / "AGENTS.md": _render_synced_agents(workspace_root),
    }
    script_index = workspace_root / "script/index.yaml"
    credential_file = workspace_root / "credentials/credentials.yaml"
    if not script_index.exists():
        payloads[script_index] = SCRIPT_INDEX_TEMPLATE
    if not credential_file.exists():
        payloads[credential_file] = CREDENTIAL_TEMPLATE
    created_directories: list[Path] = []
    created_members: list[Path] = []
    try:
        for path in local_members:
            repository = next(item for item in repositories if item["id"] == path.name)
            _materialize("", path, default_branch=repository["default_branch"], branch_policy=repository["branch_policy"])
            created_members.append(path)
            local_repositories[path.name].update(_git_checkout_observation(path) or {})
        payloads[registry] = _bindings_document(bindings, read(registry) or "projects: []\n")
        validate_infrastructure_document(parse_yaml_mapping(payloads[registry], source=str(registry)), family='project-registry')
        for relative in (
            "knowledge/notes",
            "knowledge/open-questions",
            "knowledge/context-packs",
            "knowledge/indexes",
            *CURRENT_ORCHESTRATION_STORE_ROOTS,
            "orchestration/docs",
            "orchestration/principles",
            "rules",
            "git",
            "runtime",
            "orchestration/execution-state",
        ):
            path = control / relative
            if not path.exists():
                path.mkdir(parents=True)
                created_directories.append(path)
        changed = _atomic_publish(payloads)
    except (OSError, ControlPlaneError):
        for path in reversed(created_members):
            discard_materialized_source(workspace_root, path, path.name)
        for path in reversed(created_directories):
            try:
                path.rmdir()
            except OSError:
                pass
        raise
    changed.extend(str(path) for path in created_directories)
    changed.extend(str(path) for path in created_members)
    credential_file.parent.chmod(0o700)
    credential_file.chmod(0o600)
    out({"command": "init-workspace", "status": "passed", "dry_run": False, "workspace_id": workspace_id, "branch_evidence": branch_evidence, "changed_files": sorted(set(changed))})
    return 0


def _set_control_plane_remote(text: str, remote: str) -> str:
    lines = text.splitlines()
    in_control = False
    in_repository = False
    for index, line in enumerate(lines):
        if line == "control_plane:":
            in_control = True
            continue
        if in_control and line and not line.startswith(" "):
            break
        if in_control and line == "  repository:":
            in_repository = True
            continue
        if in_repository and line.startswith("    remote:"):
            lines[index] = f"    remote: {_quote(remote)}"
            return "\n".join(lines) + "\n"
    raise ControlPlaneError("WB_CONTROL_PLANE_METADATA_INVALID")


def _run_git_checked(path: Path, *args: str) -> None:
    result = subprocess.run(["git", "-C", str(path), *args], check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise ControlPlaneError("WB_CONTROL_PLANE_GIT_OPERATION_FAILED", {"git_operation": args[0] if args else "unknown"})


def _publish_evidence(control: Path, payload: dict[str, object]) -> Path:
    stamp = utc_now_rfc3339().replace(":", "").replace("-", "")
    path = control / "runtime/publish" / f"publish-{stamp}.json"
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return path


def _control_plane_gitlink_paths(control: Path) -> list[str]:
    paths = {
        str(marker.parent.relative_to(control)).replace("\\", "/")
        for marker in control.rglob(".git")
        if marker.parent != control and (marker.is_dir() or marker.is_file())
    }
    if (control / ".git").exists():
        result = subprocess.run(
            ["git", "-C", str(control), "ls-files", "--stage", "-z"],
            check=False,
            capture_output=True,
        )
        if result.returncode == 0:
            for entry in result.stdout.split(b"\0"):
                if not entry.startswith(b"160000 ") or b"\t" not in entry:
                    continue
                paths.add(entry.split(b"\t", 1)[1].decode("utf-8", errors="surrogateescape"))
    return sorted(paths)


def cmd_publish_control_plane(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py publish-control-plane")
    parser.add_argument("workspace_root")
    parser.add_argument("--remote", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "publish-control-plane", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    control = workspace_root / ".work-bundle"
    metadata = control / "project.yaml"
    text = read(metadata)
    failures = _portable_failures(text, workspace_root)
    protected = _protected_tracked_paths(workspace_root)
    if failures or protected:
        code = failures[0] if failures else "WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED"
        out({"command": "publish-control-plane", "status": "issues-found", "failure_code": code, "protected_paths": protected, "changed_files": []})
        return 1
    report_workspace(workspace_root)
    try:
        remote = validated_remote(parsed.remote)
    except ControlPlaneError as exc:
        out({"command": "publish-control-plane", "status": "issues-found", "failure_code": exc.code, "changed_files": []})
        return 1
    if not remote:
        out({"command": "publish-control-plane", "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_REMOTE_REQUIRED", "changed_files": []})
        return 1
    gitlink_paths = _control_plane_gitlink_paths(control)
    if gitlink_paths:
        out({
            "command": "publish-control-plane",
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_GITLINK_FORBIDDEN",
            "gitlink_paths": gitlink_paths,
            "changed_files": [],
        })
        return 1
    if parsed.dry_run:
        out({"command": "publish-control-plane", "status": "passed", "dry_run": True, "remote": remote, "changed_files": [], "git_actions": ["init", "configure-origin", "commit", "push"]})
        return 0
    metadata_before = text
    metadata_before_bytes = metadata.read_bytes()
    git_existed = (control / ".git").exists()
    snapshot_failures: list[str] = []
    previous_origin = ""
    previous_head = ""
    previous_status = ""
    previous_staged = ""
    config_locator = ""
    if git_existed:
        snapshot_commands = {
            "head": ("rev-parse", "--verify", "HEAD"),
            "status": ("status", "--porcelain=v1", "--untracked-files=all"),
            "index": ("diff", "--cached", "--name-status"),
            "config": ("rev-parse", "--git-path", "config"),
            "remotes": ("remote",),
        }
        snapshots: dict[str, subprocess.CompletedProcess[str]] = {
            name: subprocess.run(
                ["git", "-C", str(control), *command],
                check=False,
                capture_output=True,
                text=True,
            )
            for name, command in snapshot_commands.items()
        }
        snapshot_failures.extend(
            f"{name}_snapshot_failed"
            for name, result in snapshots.items()
            if result.returncode != 0
        )
        previous_head = snapshots["head"].stdout.strip() if snapshots["head"].returncode == 0 else ""
        previous_status = snapshots["status"].stdout.strip() if snapshots["status"].returncode == 0 else ""
        previous_staged = snapshots["index"].stdout.strip() if snapshots["index"].returncode == 0 else ""
        config_locator = snapshots["config"].stdout.strip() if snapshots["config"].returncode == 0 else ""
        remotes = snapshots["remotes"].stdout.splitlines() if snapshots["remotes"].returncode == 0 else []
        if "origin" in remotes:
            origin_result = subprocess.run(
                ["git", "-C", str(control), "remote", "get-url", "origin"],
                check=False,
                capture_output=True,
                text=True,
            )
            if origin_result.returncode != 0:
                snapshot_failures.append("origin_snapshot_failed")
            else:
                previous_origin = origin_result.stdout.strip()
    config_path = Path(config_locator)
    if config_locator and not config_path.is_absolute():
        config_path = control / config_path
    config_before = config_path.read_bytes() if git_existed and config_path.is_file() else None
    evidence_base = {
        "operation": "publish-control-plane",
        "workspace_id": _workspace_id(text),
        "previous_head": previous_head,
        "previous_origin_configured": bool(previous_origin),
        "remote": remote,
    }
    if git_existed and (
        snapshot_failures or not previous_head or previous_status or previous_staged or config_before is None
    ):
        evidence = _publish_evidence(
            control,
            {
                **evidence_base,
                "state": "recovery-required",
                "failure_code": "WB_CONTROL_PLANE_PUBLISH_RECOVERY_REQUIRED",
                "snapshot_failures": snapshot_failures,
                "recovery_required": True,
            },
        )
        out({
            "command": "publish-control-plane",
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_PUBLISH_RECOVERY_REQUIRED",
            "transaction_evidence": str(evidence),
        })
        return 1
    try:
        probe = subprocess.run(["git", "ls-remote", "--", remote], check=False, capture_output=True, text=True)
        if probe.returncode != 0:
            raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_UNREACHABLE")
        _atomic_write(metadata, _set_control_plane_remote(text, remote))
        if not (control / ".git").exists():
            _run_git_checked(control, "init", "-q", "-b", "main")
        existing = _git(control, "remote", "get-url", "origin")
        _run_git_checked(control, "remote", "set-url" if existing else "add", "origin", remote)
        _run_git_checked(control, "add", ".")
        protected = _protected_tracked_paths(workspace_root)
        if protected:
            raise ControlPlaneError("WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED", {"protected_paths": protected})
        if _git(control, "diff", "--cached", "--name-only"):
            if not _git(control, "config", "user.name"):
                _run_git_checked(control, "config", "user.name", "WorkBundle")
            if not _git(control, "config", "user.email"):
                _run_git_checked(control, "config", "user.email", "work-bundle@local.invalid")
            _run_git_checked(control, "commit", "-q", "-m", "chore: publish WorkBundle control plane")
        _run_git_checked(control, "push", "-q", "-u", "origin", "HEAD:main")
    except ControlPlaneError as exc:
        rollback_failures: list[str] = []
        if not git_existed and (control / ".git").is_dir():
            if metadata.read_bytes() != metadata_before_bytes:
                atomic_write_bytes(metadata, metadata_before_bytes)
            _remove_owned_tree(control / ".git")
        elif git_existed:
            reset = subprocess.run(
                ["git", "-C", str(control), "reset", "--hard", previous_head],
                check=False,
                capture_output=True,
                text=True,
            )
            if reset.returncode != 0:
                rollback_failures.append("head_reset_failed")
            if config_before is not None:
                config_path.write_bytes(config_before)
            if metadata.read_bytes() != metadata_before_bytes:
                atomic_write_bytes(metadata, metadata_before_bytes)
            refresh = subprocess.run(
                ["git", "-C", str(control), "add", "--", "project.yaml"],
                check=False,
                capture_output=True,
                text=True,
            )
            if refresh.returncode != 0:
                rollback_failures.append("index_refresh_failed")
            if _git(control, "rev-parse", "HEAD") != previous_head:
                rollback_failures.append("head_mismatch")
            if metadata.read_bytes() != metadata_before_bytes:
                rollback_failures.append("metadata_mismatch")
            if _git(control, "remote", "get-url", "origin") != previous_origin:
                rollback_failures.append("origin_mismatch")
            if _git(control, "status", "--porcelain=v1", "--untracked-files=all") != previous_status:
                rollback_failures.append("worktree_mismatch")
            if _git(control, "diff", "--cached", "--name-status") != previous_staged:
                rollback_failures.append("index_mismatch")
        recovery_required = bool(rollback_failures)
        failure_code = "WB_CONTROL_PLANE_PUBLISH_RECOVERY_REQUIRED" if recovery_required else exc.code
        evidence = _publish_evidence(control, {
            **evidence_base,
            "state": "recovery-required" if recovery_required else "rolled-back",
            "failure_code": failure_code,
            "original_failure_code": exc.code,
            "rollback_failures": rollback_failures,
            "recovery_required": recovery_required,
        })
        out({"command": "publish-control-plane", "status": "issues-found", "failure_code": failure_code, "transaction_evidence": str(evidence), **exc.details})
        return 1
    evidence = _publish_evidence(control, {**evidence_base, "state": "published", "control_plane_head": _git(control, "rev-parse", "HEAD"), "recovery_required": False})
    out({"command": "publish-control-plane", "status": "passed", "dry_run": False, "remote": remote, "control_plane_head": _git(control, "rev-parse", "HEAD"), "transaction_evidence": str(evidence), "git_actions": ["init", "configure-origin", "commit", "push"]})
    return 0


def apply_historical_layout_to_v4(
    workspace_root: Path,
    remote_overrides: dict[str, str] | None = None,
) -> dict[str, object]:
    """Upgrade historical metadata v2 or v3 directly to portable v4."""
    workspace_root = workspace_root.expanduser().resolve()
    metadata_path = workspace_root / ".work-bundle/project.yaml"
    if metadata_path.is_symlink() or metadata_path.parent.is_symlink():
        raise ControlPlaneError("WB_CONTROL_PLANE_PATH_LINKED")
    before = read(metadata_path)
    if _migration_layout(workspace_root, parse_yaml_mapping(before, source="historical metadata")) != "container":
        raise ControlPlaneError("WB_CONTROL_PLANE_SINGLE_CONVERSION_REQUIRED", {"required_command": "migrate-control-plane"})
    protected = _protected_tracked_paths(workspace_root)
    if protected:
        raise ControlPlaneError("WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED", {"protected_paths": protected})
    if _source_tracks_control_plane(workspace_root):
        raise ControlPlaneError("WB_CONTROL_PLANE_SOURCE_TRACKS_CONTROL_PLANE")
    proposal = _proposal(workspace_root, before, remote_overrides)
    failures = _portable_failures(str(proposal["rendered"]), workspace_root)
    if failures:
        raise ControlPlaneError(failures[0])
    gitignore_text = _merged_local_only_gitignore(read(workspace_root / ".work-bundle/.gitignore"))
    source_version = _yaml_scalar(before, "metadata_version")
    if source_version not in {"2", "3"}:
        raise ControlPlaneError("WB_CONTROL_PLANE_MIGRATION_SOURCE_UNSUPPORTED")
    backup = workspace_root / ".work-bundle/runtime/migrations" / str(proposal["proposal_id"]) / f"project-v{source_version}.yaml"
    gitignore = workspace_root / ".work-bundle/.gitignore"
    bindings = _registry_bindings()
    workspace_id = str(proposal["workspace_id"])
    repositories = proposal["repositories"]
    assert isinstance(repositories, list)
    bindings[workspace_id] = _binding_from_v3(
        workspace_root, workspace_id, _workspace_slug(workspace_root, before), repositories
    )
    registry = resolve_project_registry_path()
    registry_text = _bindings_document(bindings, read(registry) or "projects: []\n")
    payloads = {
        backup: before,
        metadata_path: str(proposal["rendered"]),
        gitignore: gitignore_text,
        registry: registry_text,
        workspace_root / "AGENTS.md": _render_synced_agents(workspace_root),
    }
    changed_files = _atomic_publish(payloads)
    return {
        "status": "passed",
        "from_version": _yaml_scalar(before, "metadata_version"),
        "to_version": VERSION,
        "changed_files": changed_files,
        "failures": [],
        "workspace_id": workspace_id,
        "proposal_id": proposal["proposal_id"],
    }


def _convert_managed_member(workspace_root: Path, text: str, repository_id: str, *, apply: bool, accepted: str | None, runtime_roots: list[Path]) -> dict[str, object]:
    document = parse_yaml_mapping(text, source='project metadata')
    validate_current_workspace_layout(document, workspace_root=workspace_root)
    matches = [row for row in _v4_repositories(text) if row['id'] == repository_id]
    if len(matches) != 1:
        raise ControlPlaneError('WB_INFRASTRUCTURE_PROJECT_BINDING_MISSING')
    repository = matches[0]
    member = workspace_root / _member_segment(repository, str(repository['workspace_binding_name']))
    store = source_store(workspace_root, repository_id)
    if managed_source_layout(workspace_root, member, repository_id)['valid']:
        return {'migration': {'disposition': 'current'}, 'changed_files': [], 'dry_run': not apply}
    facts = _conversion_git_facts(member)
    if store.exists() or any((member / '.git' / name).exists() for name in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer')):
        raise ControlPlaneError('WB_MANAGED_SOURCE_CONVERSION_UNSUPPORTED')
    _require_observed_branch(member, str(repository['default_branch']), repository_id)
    control = workspace_root / '.work-bundle'
    if _git(control, 'ls-files', '--', 'git'):
        raise ControlPlaneError('WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED')
    execution = _conversion_execution_facts(workspace_root, _workspace_id(text), runtime_roots, source_roots=[member])
    registry = resolve_project_registry_path()
    registry_before = read(registry)
    material = {'metadata': text, 'registry': registry_before, 'repository_id': repository_id, 'source': facts,
                'config': hashlib.sha256((member / '.git/config').read_bytes()).hexdigest(), 'target': str(store),
                'runtime_roots': execution['inspected_runtime_roots']}
    proposal_id = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
    payload = {'migration': {'from_version': 4, 'to_version': 4, 'disposition': 'managed-source-conversion', 'proposal_id': proposal_id},
               'proposal': {'repository_id': repository_id, 'member': str(member), 'git_store': str(store), 'inspected_runtime_roots': execution['inspected_runtime_roots']},
               'dry_run': not apply, 'changed_files': []}
    if not apply:
        return payload
    if accepted != proposal_id:
        raise ControlPlaneError('WB_CONTROL_PLANE_PROPOSAL_STALE')
    changed: list[str] = []

    def publish() -> None:
        bindings = _registry_bindings()
        workspace_id = _workspace_id(text)
        binding = bindings.get(workspace_id)
        if not isinstance(binding, dict) or not _binding_root_matches(Path(str(binding.get('workspace_root') or '')).resolve(), workspace_root, portable_valid=True):
            raise ControlPlaneError('WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH')
        local = dict(binding.get('repositories') or {})
        local[repository_id] = {**dict(local.get(repository_id) or {}), 'project_root': str(member),
                                'checkout_kind': 'manual' if repository.get('locator_type') == 'manual' else 'managed-worktree',
                                **(_git_checkout_observation(member) or {}),
                                'observed_at': utc_now_rfc3339()}
        bindings[workspace_id] = {**binding, 'repositories': local}
        writes = {registry: _bindings_document(bindings, registry_before),
                  control / '.gitignore': _merged_local_only_gitignore(read(control / '.gitignore'))}
        validate_infrastructure_document(parse_yaml_mapping(writes[registry], source=str(registry)), family='project-registry')
        changed.extend(_atomic_publish(writes))

    convert_source_store(workspace_root, member, repository_id, str(facts['branch']), publish)
    return {**payload, 'changed_files': sorted(set(changed + [str(member / '.git'), str(store)]))}


def cmd_migrate_control_plane(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py migrate-control-plane")
    parser.add_argument("workspace_root")
    parser.add_argument("--accepted-proposal-id", observation_safe=True)
    parser.add_argument('--managed-source', metavar='REPOSITORY_ID', help='Explicitly convert one ordinary direct member to its managed source store.')
    parser.add_argument("--repository-remote", action="append", default=[], metavar="ID=REMOTE")
    parser.add_argument("--member-name")
    parser.add_argument("--source-owned-entry", action="append", default=[], metavar="ROOT_ENTRY")
    parser.add_argument("--retained-entry", action="append", default=[], metavar="ROOT_ENTRY")
    parser.add_argument("--execution-runtime-root", action="append", default=[], type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "migrate-control-plane", "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_PATH_LINKED", "changed_files": []})
        return 1
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    metadata_path = workspace_root / ".work-bundle/project.yaml"
    if metadata_path.is_symlink() or metadata_path.parent.is_symlink():
        out({"command": "migrate-control-plane", "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_PATH_LINKED", "changed_files": []})
        return 1
    before = read(metadata_path)
    try:
        source_document = parse_yaml_mapping(before, source=str(metadata_path))
    except InfrastructureError as exc:
        out({
            "command": "migrate-control-plane",
            "status": "issues-found",
            "failure_code": exc.code,
            "changed_files": [],
        })
        return 1
    source_version = source_document.get("metadata_version")
    try:
        if parsed.managed_source:
            if source_version != 4:
                raise ControlPlaneError('WB_METADATA_MIGRATION_REQUIRED')
            result = _convert_managed_member(workspace_root, before, parsed.managed_source, apply=parsed.apply,
                                             accepted=parsed.accepted_proposal_id, runtime_roots=parsed.execution_runtime_root)
            out({'command': 'migrate-control-plane', 'status': 'passed', **result})
            return 0
        layout = _migration_layout(workspace_root, source_document)
        remote_overrides = {str(item["id"]): str(item["remote"]) for item in _parse_repository_specs(parsed.repository_remote)}
        if layout == "single":
            proposal = _single_conversion_proposal(workspace_root, before, source_owned=parsed.source_owned_entry, retained_entries=parsed.retained_entry, member_name=parsed.member_name, remote_overrides=remote_overrides, execution_runtime_roots=parsed.execution_runtime_root)
            base = {"command": "migrate-control-plane", "workspace_root": str(workspace_root), "migration": {"from_version": source_version, "to_version": 4, "proposal_id": proposal["proposal_id"], "portable_sha256": proposal["portable_sha256"], "disposition": "single-conversion"}, "proposal": {key: proposal[key] for key in ("source_root", "member_root", "source_owned_entries", "retained_entries", "workspace_id", "repository_id", "inspected_runtime_roots")}}
            if parsed.dry_run:
                out({**base, "status": "passed", "dry_run": True, "changed_files": []})
                return 0
            if parsed.accepted_proposal_id != proposal["proposal_id"]:
                raise ControlPlaneError("WB_CONTROL_PLANE_PROPOSAL_STALE")
            applied = _apply_single_conversion(workspace_root, proposal)
            out({**base, "status": "passed", "dry_run": False, **applied, "local_binding_path": str(resolve_project_registry_path())})
            return 0
    except (ControlPlaneError, InfrastructureError, ValueError, OSError, RuntimeError) as exc:
        code = exc.code if isinstance(exc, (ControlPlaneError, InfrastructureError)) else 'WB_MANAGED_SOURCE_CONVERSION_FAILED'
        details = exc.details if isinstance(exc, (ControlPlaneError, InfrastructureError)) else {}
        out({"command": "migrate-control-plane", "status": "issues-found", "failure_code": code, "changed_files": [], **details})
        return 1
    if source_version == 4:
        out({
            "command": "migrate-control-plane",
            "status": "passed",
            "dry_run": bool(parsed.dry_run),
            "workspace_root": str(workspace_root),
            "migration": {"from_version": 4, "to_version": 4, "disposition": "current"},
            "changed_files": [],
        })
        return 0
    if source_version not in {2, 3, "2", "3"}:
        out({
            "command": "migrate-control-plane",
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_MIGRATION_SOURCE_UNSUPPORTED",
            "metadata_version": source_version,
            "changed_files": [],
        })
        return 1
    try:
        remote_overrides = {
            str(item["id"]): str(item["remote"])
            for item in _parse_repository_specs(parsed.repository_remote)
        }
    except ControlPlaneError as exc:
        out({"command": "migrate-control-plane", "status": "issues-found", "failure_code": exc.code})
        return 1
    protected = _protected_tracked_paths(workspace_root)
    if protected:
        out({
            "command": "migrate-control-plane", "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED",
            "protected_paths": protected, "changed_files": [],
        })
        return 1
    if _source_tracks_control_plane(workspace_root):
        out({
            "command": "migrate-control-plane", "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_SOURCE_TRACKS_CONTROL_PLANE", "changed_files": [],
        })
        return 1
    try:
        proposal = _proposal(workspace_root, before, remote_overrides)
        failures = _portable_failures(str(proposal["rendered"]), workspace_root)
        if failures:
            raise ControlPlaneError(failures[0])
    except ControlPlaneError as exc:
        out({"command": "migrate-control-plane", "status": "issues-found", "failure_code": exc.code, **exc.details})
        return 1
    base = {
        "command": "migrate-control-plane",
        "workspace_root": str(workspace_root),
        "migration": {
            "from_version": _yaml_scalar(before, "metadata_version"),
            "to_version": 4,
            "proposal_id": proposal["proposal_id"],
            "portable_sha256": proposal["portable_sha256"],
        },
        "proposal": {
            "topology": _yaml_scalar(before, "workspace_mode") or "single-repository",
            "portable_fields_to_retain": ["workspace identity", "source repository ids", "canonical remotes", "portable policy", "knowledge", "orchestration"],
            "local_fields_to_move": ["workspace_root", "project_root", "observed_head", "observation_time", "git_control_root", "codegraph observation"],
            "unresolved_fields": [],
            "repositories": [
                {"id": item.get("id"), "canonical_remote": canonical_remote(item.get("remote"))}
                for item in proposal["repositories"] if isinstance(item, dict)
            ],
            "portable_paths": [
                "project.yaml",
                "knowledge/",
                *CURRENT_ORCHESTRATION_PORTABLE_PATHS,
                "orchestration/docs/",
                "rules/",
            ],
            "local_only_paths": ["git/", "runtime/", "orchestration/execution-state/"],
            "control_plane_git": {
                "currently_initialized": (
                    Path(_git(workspace_root / ".work-bundle", "rev-parse", "--show-toplevel")).resolve()
                    == (workspace_root / ".work-bundle").resolve()
                    if _git(workspace_root / ".work-bundle", "rev-parse", "--show-toplevel")
                    else False
                ),
                "apply_initializes_git": False,
            },
        },
    }
    if parsed.dry_run:
        out({**base, "status": "passed", "dry_run": True, "changed_files": []})
        return 0
    if parsed.accepted_proposal_id != proposal["proposal_id"]:
        out({**base, "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_PROPOSAL_STALE", "changed_files": []})
        return 1
    try:
        applied = apply_historical_layout_to_v4(workspace_root, remote_overrides)
    except ControlPlaneError as exc:
        out({**base, "status": "issues-found", "failure_code": exc.code, "changed_files": [], **exc.details})
        return 1
    out(
        {
            **base,
            "status": "passed",
            "dry_run": False,
            "workspace_id": applied["workspace_id"],
            "changed_files": applied["changed_files"],
            "local_binding_path": str(resolve_project_registry_path()),
        }
    )
    return 0


def _parse_repository_paths(values: list[str]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for value in values:
        if "=" not in value:
            raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORY_PATH_INVALID")
        repository_id, raw_path = value.split("=", 1)
        if not repository_id or not raw_path:
            raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORY_PATH_INVALID")
        path = Path(raw_path).expanduser()
        if path.is_symlink():
            raise ControlPlaneError("WB_WORKSPACE_LAYOUT_NONCANONICAL")
        result[repository_id] = path.resolve()
    return result


def _materialize(remote: str, path: Path, *, default_branch: str = "main", repository_id: str | None = None, branch_policy: dict | None = None) -> None:
    try:
        policy = resolve_branch_policy({"default_branch": default_branch, **({"branch_policy": branch_policy} if branch_policy else {})})
        materialize_source(path.parent, path, repository_id or path.name, remote, default_branch, release_branch=policy["release_branch"], protected_patterns=policy["protected_patterns"])
    except BranchPolicyError as exc:
        raise ControlPlaneError(exc.code, exc.details) from exc
    except ValueError as exc:
        if str(exc) == 'WB_MANAGED_SOURCE_BRANCH_MISSING':
            raise ControlPlaneError(f'WB_CONTROL_PLANE_BRANCH_MISMATCH:{repository_id or path.name}') from exc
        raise ControlPlaneError(str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise ControlPlaneError("WB_CONTROL_PLANE_MATERIALIZATION_FAILED") from exc


def _validate_member_path(raw: str) -> str:
    path = str(raw or "").strip()
    if path == ".work-bundle" or path.startswith(".work-bundle/"):
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_PATH_OVERLAPS_CONTROL_PLANE")
    candidate = Path(path)
    if (
        not path
        or candidate.is_absolute()
        or len(candidate.parts) != 1
        or candidate.parts[0] in {".", ".."}
        or "/" in path
        or "\\" in path
    ):
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_PATH_INVALID")
    return path


def _metadata_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _member_segment(repository: dict[str, object], binding_name: str) -> str:
    return str(repository.get("workspace_binding_path") or binding_name)


def _classify_workspace_member(
    repositories: list[dict[str, object]], member: dict[str, str]
) -> str:
    for repository in repositories:
        repository_id = str(repository.get("id") or "")
        binding_type = str(repository.get("workspace_binding_type") or "")
        name = str(repository.get("workspace_binding_name") or "")
        path = _member_segment(repository, name) if binding_type == "member" else ""
        branch = str(repository.get("default_branch") or "")
        same_id = repository_id == member["repository_id"]
        same_name = bool(name) and name == member["name"]
        same_path = bool(path) and path == member["path"]
        if not same_id and not (binding_type == "member" and (same_name or same_path)):
            continue
        if (
            same_id
            and same_name
            and same_path
            and _remote_matches_declared(member["remote"], repository)
            and branch == member["default_branch"]
            and (not member.get("branch_policy") or resolve_branch_policy(repository) == resolve_branch_policy(member))
        ):
            return "match"
        return "collision"
    return "absent"


def _member_metadata_record(member: dict[str, str]) -> dict[str, object]:
    state = member.get("materialization", "")
    binding: dict[str, object] = {"type": "member", "name": member["name"]}
    record: dict[str, object] = {
        "id": member["repository_id"],
        "role": "source",
        "remote": {"canonical": member["remote"] or None, "aliases": []},
        "default_branch": member["default_branch"],
        "workspace_binding": binding,
        "materialization": {"required": True},
        "operation_policy": "inherit",
    }
    if member.get("branch_policy"):
        record["branch_policy"] = member["branch_policy"]
    if not member["remote"] and not state:
        record["locator"] = {"type": "manual", "value": member["name"]}
    if state:
        record["materialization"]["state"] = state
        record["deferred_remote"] = {
            "proposal_id": member["proposal_id"],
            "transaction_id": member["transaction_id"],
            "replay_key": member["replay_key"],
        }
    return record


def _append_member_metadata(text: str, member: dict[str, str]) -> str:
    document = parse_yaml_mapping(text, source="project metadata")
    workspace = document.get("workspace")
    repositories = document.get("source_repositories")
    if not isinstance(workspace, dict) or not isinstance(repositories, list):
        raise ControlPlaneError("WB_CONTROL_PLANE_METADATA_INVALID")
    repositories.append(
        _member_metadata_record(member)
    )
    validate_infrastructure_document(document, family="workspace-project-metadata")
    return dump_canonical_yaml(document)


def _replace_member_metadata(text: str, repository_id: str, member: dict[str, str]) -> str:
    document = parse_yaml_mapping(text, source="project metadata")
    workspace = document.get("workspace")
    repositories = document.get("source_repositories")
    if not isinstance(workspace, dict) or not isinstance(repositories, list):
        raise ControlPlaneError("WB_CONTROL_PLANE_METADATA_INVALID")
    for index, repository in enumerate(repositories):
        if not isinstance(repository, dict) or str(repository.get("id") or "") != repository_id:
            continue
        repositories[index] = {**repository, **_member_metadata_record(member)}
        validate_infrastructure_document(document, family="workspace-project-metadata")
        return dump_canonical_yaml(document)
    raise ControlPlaneError("WB_CONTROL_PLANE_DEFERRED_REMOTE_MISSING")


def _require_observed_branch(path: Path, expected: str, repository_id: str) -> str:
    actual = _git(path, "branch", "--show-current")
    if actual != expected:
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BRANCH_MISMATCH:{repository_id}")
    return actual


def _add_workspace_member_preflight(
    workspace_root: Path, text: str, *, portable_valid: bool = False
) -> dict[str, object]:
    failures = _portable_failures(text, workspace_root)
    if failures:
        raise ControlPlaneError(failures[0])
    workspace_id = _workspace_id(text)
    binding = _registry_bindings().get(workspace_id)
    if not isinstance(binding, dict):
        raise ControlPlaneError("WB_CONTROL_PLANE_BINDING_MISSING")
    bound_root = str(binding.get("workspace_root") or "")
    if not bound_root or not _binding_root_matches(
        Path(bound_root).expanduser().resolve(), workspace_root, portable_valid=portable_valid
    ):
        raise ControlPlaneError("WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH")
    if (workspace_root / ".git").exists():
        raise ControlPlaneError("WB_CONTROL_PLANE_SINGLE_REPOSITORY_TOPOLOGY_UNRESOLVED")
    repositories = binding.get("repositories")
    for repo in _v4_repositories(text):
        repository_id = str(repo["id"])
        local = repositories.get(repository_id) if isinstance(repositories, dict) else None
        if str(repo.get("materialization_state") or "") in {"deferred", "failed"}:
            if isinstance(local, dict) and local.get("project_root"):
                raise ControlPlaneError(f"WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:{repository_id}")
            continue
        if not isinstance(local, dict) or not local.get("project_root"):
            if repo.get("required"):
                raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:{repository_id}")
            continue
        path = Path(str(local["project_root"])).expanduser()
        expected = workspace_root / _member_segment(repo, str(repo.get("workspace_binding_name") or repository_id))
        if path.resolve() != expected or path.is_symlink():
            raise ControlPlaneError(f"WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:{repository_id}")
        if repo.get("locator_type") == "manual":
            if not path.is_dir():
                raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:{repository_id}")
            if not (path / ".git").exists():
                continue
        _require_multi_member_checkout(workspace_root, path, {
            "repository_id": repository_id,
            "remote": str(repo.get("canonical_remote") or ""),
            "remote_aliases": list(repo.get("remote_aliases") or []),
            "default_branch": str(repo.get("default_branch") or ""),
        }, require_managed=False)
    return binding

def _require_add_workspace_member_request(member: dict[str, str]) -> None:
    if not member["default_branch"]:
        raise ControlPlaneError(f"WB_CONTROL_PLANE_DEFAULT_BRANCH_MISSING:{member['repository_id']}")


def _require_add_workspace_member_target(text: str, member: dict[str, str], classification: str) -> None:
    _require_add_workspace_member_request(member)
    rendered = text if classification == "match" else _append_member_metadata(text, member)
    failures = _portable_failures(rendered)
    if failures:
        raise ControlPlaneError(failures[0])
    # Verify the intended change through the portable metadata reader. A block
    # outside the source list must never pass just because older sources remain
    # valid. Unmodified owner fields must not inherit the script-index YAML
    # loader's restricted grammar or acquire an optional dependency requirement.
    repositories = _v4_repositories(rendered)
    if _classify_workspace_member(repositories, member) != "match":
        raise ControlPlaneError("WB_CONTROL_PLANE_METADATA_INVALID")
    if classification != "match" and repositories[:-1] != _v4_repositories(text):
        raise ControlPlaneError("WB_CONTROL_PLANE_METADATA_INVALID")


def _require_add_workspace_member_replay_state(
    workspace_root: Path, member: dict[str, str], binding: dict[str, object]
) -> None:
    member_path = (workspace_root / member["path"]).resolve()
    if not member_path.is_dir() or not (member_path / ".git").exists():
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:{member['repository_id']}")
    if _declared_remote_values(member) and not _remote_matches_declared(_resolved_git_remote(member_path), member):
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_REMOTE_CONFLICT:{member['repository_id']}")
    _require_observed_branch(member_path, member["default_branch"], member["repository_id"])
    repositories = binding.get("repositories")
    local = repositories.get(member["repository_id"]) if isinstance(repositories, dict) else None
    if not isinstance(local, dict) or not local.get("project_root"):
        raise ControlPlaneError(f"WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISSING:{member['repository_id']}")
    bound_path = Path(str(local["project_root"])).expanduser().resolve()
    expected_kind = "managed-worktree" if member["remote"] else "manual"
    if bound_path != member_path or str(local.get("checkout_kind") or "") != expected_kind:
        raise ControlPlaneError(f"WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:{member['repository_id']}")
    _require_multi_member_checkout(workspace_root, workspace_root / member["path"], member)


def _inspect_existing_member_checkout(member_path: Path, member: dict[str, str]) -> None:
    if not member_path.is_dir():
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
    if _declared_remote_values(member) and not _remote_matches_declared(_resolved_git_remote(member_path), member):
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
    _require_observed_branch(member_path, member["default_branch"], member["repository_id"])


def _require_multi_member_checkout(workspace_root: Path, path: Path, member: dict[str, str], *, require_managed: bool = True) -> None:
    """A multi-repository member and its Git store must stay inside the workspace."""
    repository_id = member["repository_id"]
    if path.is_symlink() or path.resolve().parent != workspace_root:
        raise ControlPlaneError(f"WB_CONTROL_PLANE_MATERIALIZATION_PATH_INVALID:{repository_id}")
    if not path.is_dir() or not (path / ".git").exists():
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:{repository_id}")
    if _git_checkout_observation(path) is None:
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_GIT_INVALID:{repository_id}")
    common = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or not Path(common).resolve().is_relative_to(workspace_root):
        raise ControlPlaneError(f"WB_CONTROL_PLANE_BOUND_GIT_INVALID:{repository_id}")
    if require_managed and not managed_source_layout(workspace_root, path, repository_id)['valid']:
        raise ControlPlaneError('WB_MANAGED_SOURCE_CONVERSION_REQUIRED', {'repository_id': repository_id})
    _inspect_existing_member_checkout(path, member)
    issues = _repository_execution_issues(path, member["default_branch"], repository_id)
    if issues:
        raise ControlPlaneError(issues[0])


def _materialize_member_checkout(member_path: Path, member: dict[str, str]) -> None:
    _materialize(member["remote"], member_path, default_branch=member["default_branch"], repository_id=member['repository_id'], branch_policy=member.get('branch_policy'))
    current_branch = _git(member_path, "branch", "--show-current")
    if current_branch != member["default_branch"]:
        try:
            _run_git_checked(member_path, "checkout", "-q", member["default_branch"])
        except ControlPlaneError:
            raise ControlPlaneError(f"WB_CONTROL_PLANE_BRANCH_MISMATCH:{member['repository_id']}")
    _require_observed_branch(member_path, member["default_branch"], member["repository_id"])


def _add_workspace_member_proposal(
    workspace_root: Path, text: str, member: dict[str, str]
) -> dict[str, object]:
    facts = {
        "current_mode": _workspace_value(text, "mode"),
        "target_mode": "multi-repository",
        "root": {
            "workspace_id": _workspace_id(text),
            "repository_id": "",
        },
        "member": dict(member),
        "exclude_patterns": [],
        "device_binding_delta": {
            "repository_id": member["repository_id"],
            "project_root": str(workspace_root / member["path"]),
            "checkout_kind": "managed-worktree" if member["remote"] else "manual",
        },
        "metadata_digest": _metadata_digest(text),
    }
    encoded = json.dumps(facts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"proposal_id": "awm-" + hashlib.sha256(encoded).hexdigest()[:24], **facts}


def _deferred_member_record(
    workspace_root: Path, member: dict[str, str], *, device_binding: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "member_id": member["name"],
        "repository_id": member["repository_id"],
        "portable_path": member["path"],
        "default_branch": member["default_branch"],
        "required": True,
        "remote": member["remote"] or None,
        "materialization": member["materialization"],
        "proposal_id": member["proposal_id"],
        "transaction_id": member["transaction_id"],
        "replay_key": member["replay_key"],
        "device_binding": device_binding,
    }


def _deferred_member_from_repository(repository: dict[str, object]) -> dict[str, object]:
    name = str(repository.get("workspace_binding_name") or repository.get("id") or "")
    return {
        **({'branch_policy': repository['branch_policy']} if repository.get('branch_policy') else {}),
        "repository_id": str(repository.get("id") or ""),
        "name": name,
        "path": _member_segment(repository, name),
        "remote": str(repository.get("canonical_remote") or ""),
        "remote_aliases": list(repository.get("remote_aliases") or []),
        "default_branch": str(repository.get("default_branch") or ""),
        "materialization": str(repository.get("materialization_state") or ""),
        "proposal_id": str(repository.get("deferred_proposal_id") or ""),
        "transaction_id": str(repository.get("deferred_transaction_id") or ""),
        "replay_key": str(repository.get("deferred_replay_key") or ""),
    }


def _find_deferred_repository(text: str, repository_id: str) -> dict[str, object]:
    repository = next(
        (item for item in _v4_repositories(text) if str(item.get("id") or "") == repository_id), None
    )
    if repository is None or str(repository.get("materialization_state") or "") not in {"deferred", "attached"}:
        raise ControlPlaneError("WB_CONTROL_PLANE_DEFERRED_REMOTE_MISSING")
    return repository


def _deferred_proposal(workspace_root: Path, text: str, member: dict[str, str]) -> dict[str, object]:
    existing = next(
        (item for item in _v4_repositories(text) if str(item.get("id") or "") == member["repository_id"]), None
    )
    if existing is not None:
        current = _deferred_member_from_repository(existing)
        if (
            current["materialization"] == "deferred"
            and current["name"] == member["name"]
            and current["path"] == member["path"]
            and current["default_branch"] == member["default_branch"]
            and resolve_branch_policy(current) == resolve_branch_policy(member)
            and current["replay_key"] == member["replay_key"]
        ):
            return {"proposal_id": current["proposal_id"], "member": current, "replay": True}
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
    facts = {
        "workspace_id": _workspace_id(text),
        "metadata_digest": _metadata_digest(text),
        "member": {key: member[key] for key in ("repository_id", "name", "path", "default_branch", "replay_key", "branch_policy")},
    }
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode("utf-8")).hexdigest()
    completed = {
        **member,
        "remote": "",
        "materialization": "deferred",
        "proposal_id": "drm-" + digest[:24],
        "transaction_id": "drt-" + digest[24:48],
    }
    return {"proposal_id": completed["proposal_id"], "member": completed, "replay": False}


def _attach_deferred_proposal(text: str, repository_id: str, remote: str) -> dict[str, object]:
    repository = _find_deferred_repository(text, repository_id)
    member = _deferred_member_from_repository(repository)
    if member["materialization"] == "attached" and not _remote_matches_declared(remote, repository):
        raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
    facts = {
        "metadata_digest": _metadata_digest(text),
        "repository_id": repository_id,
        "remote": remote,
        "transaction_id": member["transaction_id"],
    }
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode("utf-8")).hexdigest()
    return {"proposal_id": "adr-" + digest[:24], "member": member}


def _attach(
    workspace_root: Path,
    materialize: str,
    repository_paths: dict[str, Path],
    apply: bool,
    *,
    create_script_index: bool = True,
) -> tuple[dict[str, object], int]:
    try:
        validate_agents_sync_paths(workspace_root)
    except InfrastructureError as exc:
        raise ControlPlaneError(exc.code) from exc
    metadata_path = workspace_root / ".work-bundle/project.yaml"
    text = read(metadata_path)
    failures = _portable_failures(text, workspace_root)
    if failures:
        return {"status": "issues-found", "failure_code": failures[0], "portable_failures": failures}, 1
    configured_control_remote = validated_remote(_control_plane_remote(text)) if _control_plane_remote(text) else ""
    actual_control_remote = _git_remote(workspace_root / ".work-bundle")
    if configured_control_remote and actual_control_remote != configured_control_remote:
        return {
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_ORIGIN_CONFLICT",
            "workspace_id": _workspace_id(text),
        }, 1
    workspace_id = _workspace_id(text)
    slug = _workspace_slug(workspace_root, text)
    repositories = _v4_repositories(text)
    bindings = _registry_bindings()
    existing_binding = bindings.get(workspace_id, {})
    existing_root = str(existing_binding.get("workspace_root") or "") if isinstance(existing_binding, dict) else ""
    if existing_root and not _binding_root_matches(
        Path(existing_root).expanduser().resolve(), workspace_root, portable_valid=True
    ):
        return {
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_DUPLICATE_MATERIALIZATION",
            "workspace_id": workspace_id,
            "existing_workspace_root": existing_root,
            "requested_workspace_root": str(workspace_root),
        }, 1
    protected = _protected_tracked_paths(workspace_root)
    if protected:
        return {
            "status": "issues-found",
            "failure_code": "WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED",
            "protected_paths": protected,
        }, 1
    existing_repositories_value = existing_binding.get("repositories") if isinstance(existing_binding, dict) else {}
    existing_repositories = existing_repositories_value if isinstance(existing_repositories_value, dict) else {}
    for repository in repositories:
        repository_id = str(repository["id"])
        local = existing_repositories.get(repository_id, {})
        selected = repository_paths.get(repository_id)
        if selected is None and isinstance(local, dict) and local.get("project_root"):
            selected = Path(str(local["project_root"])).expanduser()
        expected = workspace_root / _member_segment(repository, str(repository["workspace_binding_name"]))
        if selected is not None and (selected.is_symlink() or selected.resolve() != expected):
            raise ControlPlaneError("WB_INFRASTRUCTURE_PROJECT_ROOT_ESCAPE", {"repository_id": repository_id})
    states: list[dict[str, object]] = []
    readiness_failures: list[str] = []
    local_repositories: dict[str, dict[str, object]] = {
        key: dict(value) for key, value in existing_repositories.items() if isinstance(value, dict)
    }
    owned_member_paths: list[Path] = []
    agents_path = workspace_root / "AGENTS.md"
    agents_before = agents_path.read_bytes() if agents_path.is_file() else None
    metadata_before = metadata_path.read_bytes()

    def rollback_attach() -> None:
        for owned_path in reversed(owned_member_paths):
            try:
                relative = owned_path.resolve().relative_to(workspace_root)
            except ValueError:
                continue
            if not relative.parts or relative.parts[0] == ".work-bundle":
                continue
            owned_id = next(str(repo['id']) for repo in repositories if _member_segment(repo, str(repo['workspace_binding_name'])) == owned_path.name)
            discard_materialized_source(workspace_root, owned_path, owned_id)
        if agents_before is None:
            agents_path.unlink(missing_ok=True)
        else:
            agents_path.parent.mkdir(parents=True, exist_ok=True)
            agents_path.write_bytes(agents_before)
        if metadata_path.read_bytes() != metadata_before:
            atomic_write_bytes(metadata_path, metadata_before)
    try:
        for repository in repositories:
            repository_id = str(repository.get("id") or "")
            if str(repository.get("materialization_state") or "") in {"deferred", "failed"}:
                if repository_id in repository_paths:
                    raise ControlPlaneError(
                        "WB_CONTROL_PLANE_DEFERRED_REMOTE_ATTACH_REQUIRED",
                        {"repository_id": repository_id},
                    )
                states.append(
                    {"repository_id": repository_id, "required": bool(repository.get("required")), "state": "deferred"}
                )
                continue
            remote = str(repository.get("canonical_remote") or "")
            manual_locator = repository.get("locator_type") == "manual"
            binding_name = str(repository.get("workspace_binding_name") or repository_id)
            candidate = repository_paths.get(repository_id)
            existing_repository = local_repositories.get(repository_id, {})
            if candidate is None and existing_repository.get("project_root"):
                bound_path = Path(str(existing_repository["project_root"])).expanduser().resolve()
                if bound_path.exists():
                    candidate = bound_path
            if candidate is None:
                default_candidate = (workspace_root / _member_segment(repository, binding_name)).resolve()
                if default_candidate.parent != workspace_root or default_candidate.name == ".work-bundle":
                    raise ControlPlaneError(
                        "WB_CONTROL_PLANE_MATERIALIZATION_PATH_INVALID",
                        {"repository_id": repository_id},
                    )
                if default_candidate.exists() or default_candidate.is_symlink():
                    candidate = default_candidate
            if candidate is None and materialize in {"missing", "all"}:
                _preflight_materialization(remote, repository)
                if apply:
                    candidate = (workspace_root / _member_segment(repository, binding_name)).resolve()
                    if candidate.parent != workspace_root or candidate.name == ".work-bundle":
                        raise ControlPlaneError(
                            "WB_CONTROL_PLANE_MATERIALIZATION_PATH_INVALID",
                            {"repository_id": repository_id},
                        )
                    _materialize(remote, candidate, default_branch=str(repository.get("default_branch") or "main"), repository_id=repository_id, branch_policy=repository.get("branch_policy"))
                    owned_member_paths.append(candidate)
            state = "absent"
            if candidate is not None and candidate.exists():
                manual_observation = _git_checkout_observation(candidate) if manual_locator else None
                actual_remote = "" if manual_locator else _resolved_git_remote(candidate)
                if not manual_locator and not _remote_matches_declared(actual_remote, repository):
                    raise ControlPlaneError(
                        "WB_CONTROL_PLANE_REMOTE_CONFLICT",
                        {"repository_id": repository_id},
                    )
                if manual_locator:
                    state = "manual-existing"
                else:
                    state = "materialized-managed" if candidate in owned_member_paths else "compatible-existing"
                local_repositories[repository_id] = {
                    **existing_repository,
                    "project_root": str(candidate),
                    "checkout_kind": "manual" if manual_locator else "managed-worktree",
                    "observed_branch": (
                        manual_observation["observed_branch"]
                        if manual_observation is not None
                        else ("" if manual_locator else _git(candidate, "branch", "--show-current"))
                    ),
                    "observed_head": (
                        manual_observation["observed_head"]
                        if manual_observation is not None
                        else ("" if manual_locator else _git(candidate, "rev-parse", "HEAD"))
                    ),
                    "observed_at": utc_now_rfc3339(),
                    "git_common_dir": (
                        manual_observation["git_common_dir"]
                        if manual_observation is not None
                        else ("" if manual_locator else _git(candidate, "rev-parse", "--path-format=absolute", "--git-common-dir"))
                    ),
                }
                if not manual_locator or manual_observation is not None:
                    readiness_failures.extend(
                        _repository_execution_issues(candidate, str(repository.get("default_branch") or ""), repository_id)
                    )
            else:
                local_repositories.pop(repository_id, None)
            states.append({"id": repository_id, "state": state, "required": bool(repository.get("required"))})
    except (ControlPlaneError, BranchPolicyError) as exc:
        rollback_attach()
        if isinstance(exc, BranchPolicyError):
            raise ControlPlaneError(exc.code, exc.details) from exc
        raise
    except OSError as exc:
        rollback_attach()
        raise ControlPlaneError("WB_CONTROL_PLANE_TRANSACTION_FAILED") from exc
    if apply:
        try:
            changed = ensure_workspace_resources(
                workspace_root,
                create_script_index=create_script_index,
            )
            for relative in (".work-bundle/git", ".work-bundle/runtime", ".work-bundle/orchestration/execution-state"):
                path = workspace_root / relative
                if not path.exists():
                    path.mkdir(parents=True)
                    changed.append(str(path))
            changed.extend(_sync_agents(workspace_root))
            control = workspace_root / ".work-bundle"
            ignore_path = control / '.gitignore'
            ignore_text = _merged_local_only_gitignore(read(ignore_path))
            if read(ignore_path) != ignore_text:
                atomic_write_text(ignore_path, ignore_text)
                changed.append(str(ignore_path))
            bindings[workspace_id] = {
                **existing_binding,
                "slug": slug,
                "workspace_root": str(workspace_root),
                "control_plane_path": str(control),
                "control_plane_remote": _git_remote(control),
                "observed_control_plane_head": _git(control, "rev-parse", "HEAD"),
                "repositories": local_repositories,
            }
            registry_preview = parse_yaml_mapping(
                _bindings_document(bindings, read(resolve_project_registry_path()) or "projects: []\n"),
                source="project registry",
            )
            portable_preview = parse_yaml_mapping(read(metadata_path), source=str(metadata_path))
            join_workspace_binding(
                portable_preview,
                registry_preview,
                expected_workspace_root=workspace_root,
            )
            readiness_failures = []
            repositories_by_id = {str(item.get("id") or ""): item for item in repositories}
            for repository_id, local in local_repositories.items():
                portable = repositories_by_id.get(repository_id, {})
                project_root = Path(str(local.get("project_root") or "")).expanduser().resolve()
                if portable.get("locator_type") == "manual" and _git_checkout_observation(project_root) is None:
                    continue
                readiness_failures.extend(
                    _repository_execution_issues(
                        project_root, str(portable.get("default_branch") or ""), repository_id
                    )
                )
        except InfrastructureError as exc:
            rollback_attach()
            raise ControlPlaneError(exc.code, exc.details) from exc
        except ControlPlaneError:
            rollback_attach()
            raise
        except OSError as exc:
            rollback_attach()
            raise ControlPlaneError("WB_CONTROL_PLANE_TRANSACTION_FAILED") from exc
    else:
        changed = []
    ready = all(not row["required"] or row["state"] != "absent" for row in states) and not readiness_failures
    final_failures: list[str] = []
    if apply:
        final_failures.extend(_portable_failures(read(metadata_path), workspace_root))
        required_resources = ["credentials/credentials.yaml", "AGENTS.md"]
        if create_script_index:
            required_resources.insert(0, "script/index.yaml")
        final_failures.extend(
            f"WB_CONTROL_PLANE_RESOURCE_MISSING:{relative}"
            for relative in required_resources
            if not (workspace_root / relative).is_file()
        )
        agents_text = read(workspace_root / "AGENTS.md")
        if agents_text != _agents_template():
            final_failures.append("WB_CONTROL_PLANE_AGENTS_SYNC_INVALID")
        if _protected_tracked_paths(workspace_root):
            final_failures.append("WB_CONTROL_PLANE_PROTECTED_PATH_TRACKED")
    if final_failures:
        rollback_attach()
        raise ControlPlaneError(
            final_failures[0],
            {
                "final_validation_failures": final_failures,
                "changed_files": sorted(set(changed)),
            },
        )
    if apply:
        try:
            registry = _write_bindings(bindings)
            changed.append(str(registry))
        except (ControlPlaneError, OSError):
            rollback_attach()
            raise ControlPlaneError("WB_CONTROL_PLANE_TRANSACTION_FAILED")
    return {
        "status": "passed",
        "portable_status": "passed",
        "workspace_id": workspace_id,
        "repositories": states,
        "execution_ready": ready,
        "execution_readiness_failures": readiness_failures,
        "dry_run": not apply,
        "changed_files": sorted(set(changed)),
    }, 0


def _refresh_member_observation(workspace_root: Path, repository_id: str, *, apply: bool) -> dict[str, object]:
    """Explicit observation-only attachment; no source or scaffold effects."""
    metadata = load_workspace_metadata(workspace_root)
    path = resolve_project_registry_path()
    registry = load_project_registry()
    binding = join_workspace_binding(metadata, registry, expected_workspace_root=workspace_root)
    matches = [row for row in metadata['source_repositories'] if row['id'] == repository_id]
    if len(matches) != 1 or repository_id not in binding['repositories']:
        raise ControlPlaneError('WB_INFRASTRUCTURE_PROJECT_BINDING_MISSING', {'repository_id': repository_id})
    repository = matches[0]
    local = registry['device_bindings'][metadata['workspace']['id']]['repositories'][repository_id]
    target = Path(str(local['project_root'])).expanduser().resolve()
    observed = _git_checkout_observation(target)
    if observed is None or not local.get('git_common_dir'):
        raise ControlPlaneError('WB_CONTROL_PLANE_BOUND_GIT_INVALID', {'repository_id': repository_id})
    expected_common = Path(str(local['git_common_dir'])).expanduser()
    if not expected_common.is_absolute():
        expected_common = target / expected_common
    working = str(repository['default_branch'])
    if (observed['observed_branch'] != working or local.get('observed_branch') != working
            or Path(observed['git_common_dir']).resolve() != expected_common.resolve()):
        raise ControlPlaneError('WB_INFRASTRUCTURE_OBSERVATION_STALE', {'repository_id': repository_id})
    remote = repository.get('remote', {}).get('canonical')
    if remote:
        declared = next(row for row in _v4_repositories(read(workspace_root / '.work-bundle/project.yaml'))
                        if row['id'] == repository_id)
        if not _remote_matches_declared(_resolved_git_remote(target), declared):
            raise ControlPlaneError('WB_CONTROL_PLANE_REMOTE_CONFLICT', {'repository_id': repository_id})
    snapshot = {'path': path, 'workspace_id': metadata['workspace']['id'],
                'workspace_root': str(workspace_root), 'repository_id': repository_id, 'local': dict(local)}
    # Recheck the selected source before the shared publisher's registry CAS.
    if _git_checkout_observation(target) != observed:
        raise ControlPlaneError('WB_INFRASTRUCTURE_OBSERVATION_STALE', {'repository_id': repository_id})
    result = publish_repository_head_observation(snapshot, observed['observed_head'], dry_run=not apply)
    return {'status': 'passed', 'workspace_id': metadata['workspace']['id'], 'repository_id': repository_id,
            'observation': result, 'dry_run': not apply, 'changed_files': result['changed_files']}


def cmd_attach_workspace(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py attach-workspace")
    parser.add_argument("workspace_root")
    parser.add_argument("--materialize", choices=["none", "missing", "all"], default="none")
    parser.add_argument("--repository-path", action="append", default=[], metavar="ID=PATH")
    parser.add_argument("--repository-id", help="Refresh only this existing member's HEAD observation; --materialize none")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "attach-workspace", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    try:
        paths = _parse_repository_paths(parsed.repository_path)
        root = Path(parsed.workspace_root).expanduser().resolve()
        if parsed.repository_id:
            if parsed.materialize != 'none' or paths:
                raise ControlPlaneError('WB_CONTROL_PLANE_SELECTOR_CONFLICT')
            result, code = _refresh_member_observation(root, parsed.repository_id, apply=parsed.apply), 0
        else:
            result, code = _attach(root, parsed.materialize, paths, parsed.apply)
    except (ControlPlaneError, InfrastructureError) as exc:
        result, code = {"status": "issues-found", "failure_code": exc.code, **exc.details}, 1
    out({"command": "attach-workspace", **result})
    return code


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


def _inspect_remote_execution_readiness(
    workspace_id: str,
    repositories: list[dict[str, object]],
) -> tuple[dict[str, object], list[str]]:
    """Inspect portable remote_execution markers and local bindings strictly offline/read-only."""
    marked_repos = [
        repo
        for repo in repositories
        if isinstance(repo, dict) and isinstance(repo.get("remote_execution"), dict)
    ]
    if not marked_repos:
        return (
            {
                "repositories": [],
                "summary": {
                    "marked_repository_count": 0,
                    "required_environment_count": 0,
                    "unbound_required_count": 0,
                },
            },
            [],
        )

    cfg = resolve_config_root()
    state_dir = cfg / "ssh-remote"
    machines: dict[str, object] = {}
    ws_bindings: dict[str, object] = {}
    legacy_bindings = False
    remote_state_error: str | None = None

    if state_dir.is_dir():
        try:
            models = _load_remote_module("models")
            remote_registry = _load_remote_module("registry")
            try:
                machines = remote_registry.load_machines(cfg)
            except models.SshRemoteError as exc:
                remote_state_error = exc.code
            try:
                bindings_doc = remote_registry.load_bindings_doc(cfg, allow_legacy=True)
                legacy_bindings = bool(remote_registry.is_legacy_bindings_doc(bindings_doc))
                if not legacy_bindings and workspace_id:
                    ws_entry = (bindings_doc.get("workspaces") or {}).get(workspace_id) or {}
                    ws_bindings = ws_entry.get("repositories") or {}
            except models.SshRemoteError as exc:
                remote_state_error = remote_state_error or exc.code
        except Exception as exc:
            remote_state_error = getattr(exc, "code", type(exc).__name__)

    repo_summaries: list[dict[str, object]] = []
    readiness_failures: list[str] = []
    required_env_count = 0
    unbound_required_count = 0

    for repo in marked_repos:
        repository_id = str(repo.get("id") or "")
        marker = repo["remote_execution"]
        assert isinstance(marker, dict)
        mode = str(marker.get("mode") or "")
        default_env = str(marker.get("default_environment") or "")
        raw_envs = marker.get("environments") if isinstance(marker.get("environments"), dict) else {}
        repo_bound_envs = (
            (ws_bindings.get(repository_id) or {}).get("environments") or {}
            if isinstance(ws_bindings, dict)
            else {}
        )
        env_summaries: dict[str, dict[str, object]] = {}
        for env_name, env_spec in sorted(raw_envs.items()):
            if not isinstance(env_spec, dict):
                continue
            declared_os = str(env_spec.get("os_family") or "")
            bound_entry = repo_bound_envs.get(env_name) if isinstance(repo_bound_envs, dict) else None
            bound_mid = str(bound_entry["machine_id"]) if isinstance(bound_entry, dict) and bound_entry.get("machine_id") else None
            machine_spec = machines.get(bound_mid) if bound_mid else None
            machine_registered = machine_spec is not None
            machine_os = getattr(machine_spec, "os_family", None) if machine_spec is not None else None
            os_mismatch = bool(machine_registered and declared_os and machine_os != declared_os)
            if not bound_mid:
                binding_status = "unbound"
            elif not machine_registered:
                binding_status = "machine-missing"
            elif os_mismatch:
                binding_status = "os-mismatch"
            else:
                binding_status = "bound"

            env_summary: dict[str, object] = {
                "os_family": declared_os,
                "is_default": env_name == default_env,
                "bound": binding_status == "bound",
                "machine_id": bound_mid,
                "machine_registered": machine_registered,
                "machine_os_family": machine_os,
                "os_mismatch": os_mismatch,
                "binding_status": binding_status,
            }
            for opt_key in ("arch", "purpose", "preferred_sync"):
                if opt_key in env_spec:
                    env_summary[opt_key] = env_spec[opt_key]
            env_summaries[env_name] = env_summary

            if mode == "required":
                required_env_count += 1
                if binding_status == "unbound":
                    unbound_required_count += 1
                    readiness_failures.append(f"WB_REMOTE_ENVIRONMENT_UNBOUND:{repository_id}:{env_name}")
                elif binding_status == "machine-missing":
                    unbound_required_count += 1
                    readiness_failures.append(f"WB_REMOTE_MACHINE_NOT_REGISTERED:{repository_id}:{env_name}")
                elif binding_status == "os-mismatch":
                    unbound_required_count += 1
                    readiness_failures.append(f"WB_REMOTE_ENVIRONMENT_OS_MISMATCH:{repository_id}:{env_name}")

        repo_summaries.append(
            {
                "repository_id": repository_id,
                "mode": mode,
                "default_environment": default_env,
                "environments": env_summaries,
            }
        )

    summary: dict[str, object] = {
        "marked_repository_count": len(repo_summaries),
        "required_environment_count": required_env_count,
        "unbound_required_count": unbound_required_count,
    }
    if legacy_bindings:
        summary["legacy_bindings_detected"] = True
    if remote_state_error:
        summary["remote_state_error"] = remote_state_error
    return {"repositories": repo_summaries, "summary": summary}, readiness_failures


def _cleanup_remote_workspace_local_state(
    workspace_id: str,
    *,
    keep_bindings: bool = False,
) -> dict[str, object]:
    """Offline-safe local SSH remote cleanup invoked during wb.py detach-workspace."""
    cfg = resolve_config_root()
    state_dir = cfg / "ssh-remote"
    if not workspace_id or not state_dir.is_dir():
        return {
            "status": "skipped",
            "workspace_id": workspace_id,
            "keep_remote_bindings": keep_bindings,
            "removed_bindings": False,
            "removed_sync_states": [],
            "closed_tunnels": [],
        }
    try:
        models = _load_remote_module("models")
        remote_lifecycle = _load_remote_module("lifecycle")
        result = remote_lifecycle.cleanup_workspace_local_state(
            workspace_id,
            keep_bindings=keep_bindings,
            config_root=cfg,
        )
        return {
            "status": "cleaned",
            "keep_remote_bindings": keep_bindings,
            **result,
        }
    except Exception as exc:
        return {
            "status": "warning",
            "error_code": getattr(exc, "code", type(exc).__name__),
            "workspace_id": workspace_id,
            "keep_remote_bindings": keep_bindings,
            "removed_bindings": False,
            "removed_sync_states": [],
            "closed_tunnels": [],
        }


def cmd_doctor_workspace(args: list[str], *, command_name: str = "doctor-workspace") -> int:
    parser = WBArgumentParser(prog="wb.py doctor-workspace")
    parser.add_argument("workspace_root")
    parser.add_argument("--repair", action="store_true")
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        raw = Path(parsed.workspace_root).expanduser()
        details: list[dict[str, object]] = []
        _portable_failures(read(raw / ".work-bundle/project.yaml"), raw, diagnostics=details)
        out({"command": command_name, "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "diagnostics": details, "changed_files": []})
        return 1
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    text = read(workspace_root / ".work-bundle/project.yaml")
    diagnostics: list[dict[str, object]] = []
    portable_failures = _portable_failures(text, workspace_root, diagnostics=diagnostics)
    workspace_id = _workspace_id(text)
    bindings = _registry_bindings()
    binding = bindings.get(workspace_id)
    local_failures: list[str] = []
    layout_failures: list[str] = []
    changed_files: list[str] = []
    agents_sync: dict[str, object] = {}
    if not portable_failures and binding:
        try:
            join_workspace_binding(
                parse_yaml_mapping(text, source="project metadata"),
                {"device_bindings": bindings}, expected_workspace_root=workspace_root,
            )
        except InfrastructureError as exc:
            if exc.code not in {"WB_INFRASTRUCTURE_OBSERVATION_MISSING", "WB_INFRASTRUCTURE_GIT_COMMON_DIR_ESCAPE"}:
                local_failures.append(exc.code)
                diagnostics.append({"failure_code": exc.code, **exc.details})
    if parsed.repair and not portable_failures and not local_failures:
        try:
            repaired, code = _attach(
                workspace_root,
                "none",
                {},
                True,
                create_script_index=False,
            )
            changed_files.extend(repaired.get("changed_files", []))
        except ControlPlaneError as exc:
            local_failures.append(exc.code)
            code = 1
        if code == 0:
            bindings = _registry_bindings()
            binding = bindings.get(workspace_id)
    matching_root = _binding_root_matches(
        Path(str(binding.get("workspace_root") or "")).resolve() if binding else None,
        workspace_root, portable_valid=not portable_failures and bool(binding and binding.get("workspace_root")),
    )
    if not binding:
        local_failures.append("WB_CONTROL_PLANE_BINDING_MISSING")
    elif not matching_root:
        local_failures.append("WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH")
    if not portable_failures and not local_failures:
        try:
            agents_sync = sync_workspace_agents(workspace_root, _agents_template(), dry_run=True)
            if agents_sync["agents_status"] != "unchanged":
                local_failures.append("WB_AGENTS_SYNC_STALE")
        except (ControlPlaneError, InfrastructureError) as exc:
            local_failures.append(exc.code)
    repositories = binding.get("repositories") if isinstance(binding, dict) else {}
    local_repositories = repositories if isinstance(repositories, dict) else {}
    missing_required: list[str] = []
    remote_execution_report: dict[str, object] = {
        "repositories": [],
        "summary": {
            "marked_repository_count": 0,
            "required_environment_count": 0,
            "unbound_required_count": 0,
        },
    }
    if not portable_failures:
        v4_repos = _v4_repositories(text)
        remote_execution_report, remote_readiness_failures = _inspect_remote_execution_readiness(
            workspace_id, v4_repos
        )
        configured_control_remote = validated_remote(_control_plane_remote(text)) if _control_plane_remote(text) else ""
        actual_control_remote = _git_remote(workspace_root / ".work-bundle")
        if configured_control_remote and configured_control_remote != actual_control_remote:
            local_failures.append("WB_CONTROL_PLANE_ORIGIN_CONFLICT")
        for repo in v4_repos:
            repository_id = str(repo.get("id") or "")
            local = local_repositories.get(repository_id)
            if str(repo.get("materialization_state") or "") in {"deferred", "failed"}:
                if isinstance(local, dict) and local.get("project_root"):
                    local_failures.append(f"WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH:{repository_id}")
                continue
            if not isinstance(local, dict) or not local.get("project_root"):
                if repo.get("required"):
                    missing_required.append(repository_id)
                continue
            project_path = Path(str(local["project_root"])).expanduser().resolve()
            if not project_path.is_dir():
                local_failures.append(f"WB_CONTROL_PLANE_BOUND_CHECKOUT_MISSING:{repository_id}")
                if repo.get("required"):
                    missing_required.append(repository_id)
                continue
            try:
                layout = managed_source_layout(workspace_root, project_path, repository_id)
                if not layout['valid']:
                    layout_failures.append(f'WB_MANAGED_SOURCE_CONVERSION_REQUIRED:{repository_id}')
                    diagnostics.append({'failure_code': 'WB_MANAGED_SOURCE_CONVERSION_REQUIRED', **layout,
                                        'required_command': f'migrate-control-plane {workspace_root} --managed-source {repository_id} --dry-run'})
            except ValueError as exc:
                local_failures.append(str(exc))
            if repo.get("locator_type") == "manual":
                try:
                    observation = _git_checkout_observation(project_path)
                except ControlPlaneError as exc:
                    local_failures.append(f"{exc.code}:{repository_id}")
                    if repo.get("required"):
                        missing_required.append(f"{exc.code}:{repository_id}")
                    continue
                if observation is None:
                    continue
                if (
                    not local.get("observed_branch")
                    or "observed_head" not in local
                    or not local.get("git_common_dir")
                ):
                    missing_required.append(f"WB_REPOSITORY_OBSERVATION_MISSING:{repository_id}")
                elif (
                    str(local.get("observed_branch")) != observation["observed_branch"]
                    or str(local.get("observed_head")) != observation["observed_head"]
                    or str(local.get("git_common_dir")) != observation["git_common_dir"]
                ):
                    missing_required.append(f"WB_REPOSITORY_OBSERVATION_STALE:{repository_id}")
                readiness_issues = _repository_execution_issues(
                    project_path, str(repo.get("default_branch") or ""), repository_id
                )
                for issue in readiness_issues:
                    if issue not in missing_required:
                        missing_required.append(issue)
                continue
            if repo.get("locator_type") != "manual":
                try:
                    actual_remote = _resolved_git_remote(project_path)
                except ControlPlaneError as exc:
                    local_failures.append(f"{exc.code}:{repository_id}")
                    actual_remote = ""
                if not _remote_matches_declared(actual_remote, repo):
                    local_failures.append(f"WB_CONTROL_PLANE_BOUND_REMOTE_CONFLICT:{repository_id}")
                    if repo.get("required"):
                        missing_required.append(repository_id)
                if not _git(project_path, "rev-parse", "--git-common-dir"):
                    local_failures.append(f"WB_CONTROL_PLANE_BOUND_GIT_INVALID:{repository_id}")
                readiness_issues = _repository_execution_issues(
                    project_path, str(repo.get("default_branch") or ""), repository_id
                )
                for issue in readiness_issues:
                    if issue not in missing_required:
                        missing_required.append(issue)
        for issue in remote_readiness_failures:
            if issue not in missing_required:
                missing_required.append(issue)
    status = "passed" if not portable_failures and not local_failures else "issues-found"
    out(
        {
            "command": command_name,
            "status": status,
            "portable": {"status": "passed" if not portable_failures else "issues-found", "failures": portable_failures},
            "local_binding": {"status": "passed" if not local_failures else "issues-found", "failures": local_failures},
            "source_layout": {"status": "conversion-required" if layout_failures else "passed", "failures": layout_failures},
            "execution_readiness": {
                "status": "not-ready" if missing_required else "passed",
                "execution_readiness_failures": missing_required,
            },
            "remote_execution": remote_execution_report,
            "repair": parsed.repair,
            "agents_sync": agents_sync,
            "changed_files": sorted(set(changed_files)),
            "diagnostics": diagnostics,
        }
    )
    return 0 if status == "passed" else 1


def _metadata_present(metadata_path: Path) -> bool:
    """Return True when metadata exists or is a symlink; fail closed on inspection errors."""
    try:
        os.lstat(metadata_path)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_READ_FAILED",
            f"Unable to inspect {metadata_path}: {exc}",
            details={"path": str(metadata_path)},
        ) from exc


def _read_metadata_workspace_id(metadata_path: Path) -> str:
    if metadata_path.is_symlink():
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_READ_FAILED",
            f"Workspace metadata must not be a symlink: {metadata_path}",
            details={"path": str(metadata_path)},
        )
    try:
        text = metadata_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_READ_FAILED",
            f"Unable to read {metadata_path}: {exc}",
            details={"path": str(metadata_path)},
        ) from exc
    workspace_id = _workspace_id(text).strip()
    if not workspace_id:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            f"Workspace metadata is missing workspace.id: {metadata_path}",
            details={"path": str(metadata_path)},
        )
    return workspace_id


def _binding_workspace_root(binding: dict[str, object]) -> Path | None:
    raw = binding.get("workspace_root")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return Path(raw).expanduser().resolve()


def _resolve_detach_workspace_target(
    selected_root: Path | None,
    requested_id: str,
) -> tuple[str, dict[str, dict[str, object]]]:
    if selected_root is not None:
        metadata_path = selected_root / ".work-bundle/project.yaml"
        if _metadata_present(metadata_path):
            metadata_id = _read_metadata_workspace_id(metadata_path)
            if requested_id and metadata_id != requested_id:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                    f"Workspace metadata ID {metadata_id!r} contradicts --workspace-id {requested_id!r}",
                    details={"workspace_id": requested_id, "metadata_workspace_id": metadata_id},
                )
            bindings = _registry_bindings()
            binding = bindings.get(metadata_id)
            if binding is not None:
                bound_root = _binding_workspace_root(binding)
                if bound_root is None or bound_root != selected_root:
                    raise InfrastructureError(
                        "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                        f"Device binding workspace root for {metadata_id!r} contradicts {selected_root}",
                        details={"workspace_id": metadata_id},
                    )
            return metadata_id, bindings

        bindings = _registry_bindings()
        if requested_id:
            binding = bindings.get(requested_id)
            if binding is None:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
                    f"No device binding exists for workspace {requested_id!r}",
                    details={"workspace_id": requested_id},
                )
            bound_root = _binding_workspace_root(binding)
            if bound_root is None or bound_root != selected_root:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                    f"Device binding workspace root for {requested_id!r} contradicts {selected_root}",
                    details={"workspace_id": requested_id},
                )
            return requested_id, bindings

        matches = sorted(
            workspace_id
            for workspace_id, binding in bindings.items()
            if _binding_workspace_root(binding) == selected_root
        )
        if not matches:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
                f"No device binding matches workspace root {selected_root}",
                details={"workspace_root": str(selected_root)},
            )
        if len(matches) > 1:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                f"Multiple device bindings match workspace root {selected_root}; specify --workspace-id.",
                details={"workspace_root": str(selected_root), "matching_workspace_ids": matches},
            )
        return matches[0], bindings

    bindings = _registry_bindings()
    binding = bindings.get(requested_id)
    if binding is None:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
            f"No device binding exists for workspace {requested_id!r}",
            details={"workspace_id": requested_id},
        )
    bound_root = _binding_workspace_root(binding)
    if bound_root is None:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            f"Device binding for {requested_id!r} is missing workspace_root",
            details={"workspace_id": requested_id},
        )
    metadata_path = bound_root / ".work-bundle/project.yaml"
    if _metadata_present(metadata_path):
        metadata_id = _read_metadata_workspace_id(metadata_path)
        if metadata_id != requested_id:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                f"Workspace metadata ID {metadata_id!r} contradicts --workspace-id {requested_id!r}",
                details={"workspace_id": requested_id, "metadata_workspace_id": metadata_id},
            )
    return requested_id, bindings


def cmd_detach_workspace(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py detach-workspace")
    parser.add_argument(
        "workspace_root",
        nargs="?",
        help="Workspace container root (optional when --workspace-id is supplied).",
    )
    parser.add_argument(
        "--workspace-id",
        help="Workspace ID to detach (supports orphaned bindings when project.yaml is absent).",
    )
    parser.add_argument("--apply", action="store_true", required=True)
    parser.add_argument(
        "--keep-remote-bindings",
        action="store_true",
        help="Preserve device-local SSH remote bindings for this workspace.",
    )
    parsed = parser.parse_args(args)
    if parsed.workspace_root is not None and not parsed.workspace_root.strip():
        parser.error("argument workspace_root: expected a non-empty path")
    requested_id = parsed.workspace_id.strip() if parsed.workspace_id is not None else ""
    if parsed.workspace_id is not None and not requested_id:
        parser.error("argument --workspace-id: expected a non-empty workspace ID")
    if parsed.workspace_root is None and not requested_id:
        parser.error("at least one of workspace_root or --workspace-id is required")
    selected_root = Path(parsed.workspace_root).expanduser().resolve() if parsed.workspace_root is not None else None
    workspace_id, bindings = _resolve_detach_workspace_target(selected_root, requested_id)
    removed = bindings.pop(workspace_id, None) is not None
    registry = _write_bindings(bindings) if removed else resolve_project_registry_path()
    remote_cleanup = _cleanup_remote_workspace_local_state(
        workspace_id,
        keep_bindings=bool(parsed.keep_remote_bindings),
    )
    changed_files: list[str] = [str(registry)] if removed else []
    if remote_cleanup.get("removed_bindings"):
        changed_files.append(str(resolve_config_root() / "ssh-remote" / "bindings.yaml"))
    out(
        {
            "command": "detach-workspace",
            "status": "passed",
            "workspace_id": workspace_id,
            "binding_removed": removed,
            "changed_files": sorted(set(changed_files)),
            "portable_control_plane_preserved": True,
            "source_checkouts_preserved": True,
            "keep_remote_bindings": bool(parsed.keep_remote_bindings),
            "remote_cleanup": remote_cleanup,
        }
    )
    return 0


def _apply_add_workspace_member(
    workspace_root: Path, text: str, member: dict[str, str]
) -> dict[str, object]:
    metadata_path = workspace_root / ".work-bundle/project.yaml"
    registry = resolve_project_registry_path()
    member_path = workspace_root / member["path"]
    workspace_id = _workspace_id(text)
    owned_member = False
    try:
        _add_workspace_member_preflight(workspace_root, text, portable_valid=True)
        if member_path.exists() or member_path.is_symlink():
            _inspect_existing_member_checkout(member_path, member)
        else:
            _materialize_member_checkout(member_path, member)
            owned_member = True
        _require_multi_member_checkout(workspace_root, member_path, member)
        rendered = _append_member_metadata(text, member)
        portable = _portable_failures(rendered, workspace_root)
        if portable:
            raise ControlPlaneError(portable[0])
        bindings = _registry_bindings()
        existing = bindings.get(workspace_id, {})
        if not isinstance(existing, dict):
            existing = {}
        existing_repositories = existing.get("repositories")
        local_repositories = dict(existing_repositories) if isinstance(existing_repositories, dict) else {}
        current_binding = local_repositories.get(member["repository_id"])
        local_repositories[member["repository_id"]] = {
            **(current_binding if isinstance(current_binding, dict) else {}),
            "project_root": str(member_path.resolve()),
            "checkout_kind": "managed-worktree" if member["remote"] else "manual",
            "observed_branch": _git(member_path, "branch", "--show-current"),
            "observed_head": git_head_observation(member_path),
            "observed_at": utc_now_rfc3339(),
            "git_common_dir": _git(member_path, "rev-parse", "--path-format=absolute", "--git-common-dir") if member["remote"] else _git(member_path, "rev-parse", "--git-common-dir"),
        }
        bindings[workspace_id] = {
            **existing,
            "repositories": local_repositories,
        }
        writes = {
            metadata_path: rendered,
            registry: _bindings_document(bindings, read(registry) or "projects: []\n"),
        }
        changed = _atomic_publish(writes)
        return {
            "status": "passed",
            "dry_run": False,
            "replay": False,
            "changed_files": sorted(set(changed)),
            "workspace_id": workspace_id,
        }
    except (ControlPlaneError, OSError) as exc:
        if owned_member and member_path.exists():
            discard_materialized_source(workspace_root, member_path, member['repository_id'])
        if isinstance(exc, ControlPlaneError):
            raise
        raise ControlPlaneError("WB_CONTROL_PLANE_TRANSACTION_FAILED") from exc


def cmd_defer_workspace_member(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py defer-workspace-member")
    parser.add_argument("workspace_root")
    parser.add_argument("--repository-id", required=True, observation_safe=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("--default-branch", required=True)
    parser.add_argument("--replay-key", required=True)
    _branch_policy_inputs(parser, working=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--accepted-proposal-id", observation_safe=True)
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "defer-workspace-member", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    if parsed.apply and not parsed.accepted_proposal_id:
        parser.error("--accepted-proposal-id is required with --apply")
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    try:
        member = {
            "repository_id": str(parsed.repository_id or "").strip(),
            "name": str(parsed.name or "").strip(),
            "path": _validate_member_path(parsed.path),
            "remote": "",
            "default_branch": str(parsed.default_branch or "").strip(),
            "replay_key": str(parsed.replay_key or "").strip(),
        }
        required_values = (member["repository_id"], member["name"], member["path"], member["default_branch"], member["replay_key"])
        if not all(required_values) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", member["replay_key"]):
            raise ControlPlaneError("WB_CONTROL_PLANE_DEFERRED_REMOTE_REQUEST_INVALID")
        metadata_path = workspace_root / ".work-bundle/project.yaml"
        text = read(metadata_path)
        if member["name"] != member["path"]:
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_BINDING_INVALID")
        if member["path"] in {".git", "script", "credentials"}:
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_PATH_INVALID")
        if _portable_failures(text, workspace_root):
            raise ControlPlaneError(_portable_failures(text, workspace_root)[0])
        _add_workspace_member_preflight(workspace_root, text, portable_valid=True)
        _new_repository_policy(member, member['default_branch'], parsed.release_branch,
            parsed.protected_pattern, parsed.remote_default_branch, parsed.remote_protected_pattern)
        if (workspace_root / member["path"]).exists() or (workspace_root / member["path"]).is_symlink():
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
        proposal = _deferred_proposal(workspace_root, text, member)
        record = _deferred_member_record(workspace_root, proposal["member"])
        payload = {"command": "defer-workspace-member", "proposal_id": proposal["proposal_id"], "member": record}
        if parsed.dry_run:
            out({**payload, "status": "passed", "dry_run": True, "changed_files": []})
            return 0
        live_text = read(metadata_path)
        live = _deferred_proposal(workspace_root, live_text, member)
        if parsed.accepted_proposal_id != live["proposal_id"]:
            raise ControlPlaneError("WB_CONTROL_PLANE_PROPOSAL_STALE")
        if live["replay"]:
            out({**payload, "status": "passed", "dry_run": False, "replay": True, "changed_files": []})
            return 0
        rendered = _append_member_metadata(live_text, live["member"])
        failures = _portable_failures(rendered, workspace_root)
        if failures:
            raise ControlPlaneError(failures[0])
        changed = _atomic_publish({metadata_path: rendered})
        out({**payload, "status": "passed", "dry_run": False, "replay": False, "changed_files": changed})
        return 0
    except (ControlPlaneError, InfrastructureError, BranchPolicyError) as exc:
        out({"command": "defer-workspace-member", "status": "issues-found", "failure_code": exc.code, "changed_files": []})
        return 1


def _attached_device_identity(workspace_root: Path, member: dict[str, str]) -> dict[str, object]:
    path = (workspace_root / member["path"]).resolve()
    remote = member["remote"]
    return {
        "device_id": "device-" + hashlib.sha256(str(resolve_project_registry_path()).encode("utf-8")).hexdigest()[:16],
        "checkout_path_token": "path-sha256:" + hashlib.sha256(str(path).encode("utf-8")).hexdigest(),
        "remote_fingerprint": hashlib.sha256(remote.encode("utf-8")).hexdigest(),
        "observed_revision": _git(path, "rev-parse", "HEAD"),
        "observed_tree": _git(path, "rev-parse", "HEAD^{tree}"),
    }


def _deferred_attachment_preflight(
    workspace_root: Path, text: str, member: dict[str, str]
) -> tuple[dict[str, object], Path]:
    binding = _add_workspace_member_preflight(workspace_root, text)
    _preflight_materialization(member['remote'], member)
    member_path = workspace_root / member["path"]
    if member_path.exists() or member_path.is_symlink():
        if not member_path.is_dir() or not (member_path / ".git").exists():
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
        _inspect_existing_member_checkout(member_path, member)
        issues = _repository_execution_issues(
            member_path, member["default_branch"], member["repository_id"]
        )
        if issues:
            raise ControlPlaneError(issues[0])
        _require_multi_member_checkout(workspace_root, member_path, member)
    return binding, member_path


def cmd_attach_deferred_remote(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py attach-deferred-remote")
    parser.add_argument("workspace_root")
    parser.add_argument("--repository-id", required=True, observation_safe=True)
    parser.add_argument("--remote", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--accepted-proposal-id", observation_safe=True)
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "attach-deferred-remote", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    if parsed.apply and not parsed.accepted_proposal_id:
        parser.error("--accepted-proposal-id is required with --apply")
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    owned_member = False
    member_path: Path | None = None
    try:
        remote = validated_remote(parsed.remote)
        if not remote:
            raise ControlPlaneError("WB_CONTROL_PLANE_REMOTE_REQUIRED")
        metadata_path = workspace_root / ".work-bundle/project.yaml"
        text = read(metadata_path)
        proposal = _attach_deferred_proposal(text, parsed.repository_id, remote)
        member = dict(proposal["member"])
        if member["materialization"] != "attached":
            member["remote"] = remote
        _deferred_attachment_preflight(workspace_root, text, member)
        payload = {"command": "attach-deferred-remote", "proposal_id": proposal["proposal_id"]}
        if parsed.dry_run:
            out({**payload, "status": "passed", "dry_run": True, "changed_files": []})
            return 0
        live_text = read(metadata_path)
        live = _attach_deferred_proposal(live_text, parsed.repository_id, remote)
        if parsed.accepted_proposal_id != live["proposal_id"]:
            raise ControlPlaneError("WB_CONTROL_PLANE_PROPOSAL_STALE")
        member = dict(live["member"])
        if member["materialization"] != "attached":
            member["remote"] = remote
        binding, member_path = _deferred_attachment_preflight(workspace_root, live_text, member)
        if member["materialization"] == "attached":
            _require_add_workspace_member_replay_state(workspace_root, member, binding)
            device = _attached_device_identity(workspace_root, member)
            out({**payload, "status": "passed", "dry_run": False, "replay": True, "changed_files": [], "member": _deferred_member_record(workspace_root, member, device_binding=device)})
            return 0
        if not member_path.exists():
            _materialize_member_checkout(member_path, member)
            owned_member = True
        _require_multi_member_checkout(workspace_root, member_path, member)
        attached_member = {**member, "materialization": "attached"}
        rendered = _replace_member_metadata(live_text, member["repository_id"], attached_member)
        failures = _portable_failures(rendered, workspace_root)
        if failures:
            raise ControlPlaneError(failures[0])
        bindings = _registry_bindings()
        existing = bindings.get(_workspace_id(live_text), {})
        local_repositories = dict(existing.get("repositories") or {}) if isinstance(existing, dict) else {}
        local_repositories[member["repository_id"]] = {
            "project_root": str(member_path.resolve()),
            "checkout_kind": "managed-worktree",
            "observed_branch": _git(member_path, "branch", "--show-current"),
            "observed_head": _git(member_path, "rev-parse", "HEAD"),
            "observed_at": utc_now_rfc3339(),
            "git_common_dir": _git(member_path, "rev-parse", "--path-format=absolute", "--git-common-dir"),
        }
        bindings[_workspace_id(live_text)] = {**existing, "repositories": local_repositories}
        registry = resolve_project_registry_path()
        writes = {metadata_path: rendered, registry: _bindings_document(bindings, read(registry) or "projects: []\n")}
        changed = _atomic_publish(writes)
        device = _attached_device_identity(workspace_root, attached_member)
        out({**payload, "status": "passed", "dry_run": False, "replay": False, "changed_files": sorted(set(changed)), "member": _deferred_member_record(workspace_root, attached_member, device_binding=device)})
        return 0
    except (ControlPlaneError, OSError) as exc:
        if owned_member and member_path is not None and member_path.exists():
            discard_materialized_source(workspace_root, member_path, member['repository_id'])
        code = exc.code if isinstance(exc, ControlPlaneError) else "WB_CONTROL_PLANE_TRANSACTION_FAILED"
        out({"command": "attach-deferred-remote", "status": "issues-found", "failure_code": code, "changed_files": []})
        return 1


def cmd_add_workspace_member(args: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py add-workspace-member")
    parser.add_argument("workspace_root")
    parser.add_argument("--repository-id", required=True, observation_safe=True)
    parser.add_argument("--remote", default="")
    parser.add_argument("--name", required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("--default-branch", required=True)
    _branch_policy_inputs(parser, working=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--accepted-proposal-id", observation_safe=True)
    parsed = parser.parse_args(args)
    if Path(parsed.workspace_root).expanduser().is_symlink():
        out({"command": "add-workspace-member", "status": "issues-found", "failure_code": "WB_WORKSPACE_LAYOUT_NONCANONICAL", "changed_files": []})
        return 1
    if parsed.apply and not parsed.accepted_proposal_id:
        parser.error("--accepted-proposal-id is required with --apply")
    workspace_root = Path(parsed.workspace_root).expanduser().resolve()
    try:
        remote = validated_remote(parsed.remote)
        path = _validate_member_path(parsed.path)
        name = str(parsed.name or "").strip()
        if not name:
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_BINDING_INVALID")
        if not parsed.repository_id:
            raise ControlPlaneError("WB_CONTROL_PLANE_REPOSITORY_ID_MISSING")
        member = {
            "repository_id": parsed.repository_id,
            "name": name,
            "path": path,
            "remote": remote,
            "default_branch": str(parsed.default_branch or "").strip(),
        }
        metadata_path = workspace_root / ".work-bundle/project.yaml"
        text = read(metadata_path)
        if name != path:
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_BINDING_INVALID")
        if path in {".git", "script", "credentials"}:
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_PATH_INVALID")
        portable = _portable_failures(text, workspace_root)
        if portable:
            raise ControlPlaneError(portable[0])
        _add_workspace_member_preflight(workspace_root, text, portable_valid=True)
        repositories = _v4_repositories(text)
        _require_add_workspace_member_request(member)
        existing_policy = next((resolve_branch_policy(item) for item in repositories if item['id'] == member['repository_id']), {})
        branch_evidence = _new_repository_policy(member, member['default_branch'],
            parsed.release_branch or existing_policy.get('release_branch'),
            [*existing_policy.get('protected_patterns', ()), *parsed.protected_pattern],
            parsed.remote_default_branch, parsed.remote_protected_pattern)
        classification = _classify_workspace_member(repositories, member)
        if classification == "collision":
            raise ControlPlaneError("WB_CONTROL_PLANE_MEMBER_COLLISION")
        checkout_member = member
        if classification == "match":
            repository = next(
                item for item in repositories if str(item.get("id") or "") == member["repository_id"]
            )
            checkout_member = _member_with_declared_remotes(member, repository)
        member_path = workspace_root / path
        if member_path.exists() or member_path.is_symlink():
            _inspect_existing_member_checkout(member_path, checkout_member)
            _require_multi_member_checkout(workspace_root, member_path, checkout_member)
        else:
            _preflight_materialization(remote, member)
        _require_add_workspace_member_target(text, member, classification)
        proposal = _add_workspace_member_proposal(workspace_root, text, member)
        payload = {
            "command": "add-workspace-member",
            "branch_evidence": branch_evidence,
            "proposal_id": proposal["proposal_id"],
            "proposal": {key: value for key, value in proposal.items() if key != "proposal_id"},
        }
        if parsed.dry_run:
            out({**payload, "status": "passed", "dry_run": True, "changed_files": []})
            return 0
        live_text = read(metadata_path)
        live_proposal = _add_workspace_member_proposal(workspace_root, live_text, member)
        if parsed.accepted_proposal_id != live_proposal["proposal_id"]:
            out({**payload, "status": "issues-found", "failure_code": "WB_CONTROL_PLANE_PROPOSAL_STALE", "changed_files": []})
            return 1
        if classification == "match":
            live_binding = _add_workspace_member_preflight(workspace_root, live_text, portable_valid=True)
            live_repository = next(
                item
                for item in _v4_repositories(live_text)
                if str(item.get("id") or "") == member["repository_id"]
            )
            replay_member = _member_with_declared_remotes(member, live_repository)
            _require_add_workspace_member_replay_state(
                workspace_root, replay_member, live_binding
            )
            out({**payload, "status": "passed", "dry_run": False, "replay": True, "changed_files": []})
            return 0
        applied = _apply_add_workspace_member(workspace_root, live_text, member)
        out({**payload, **applied})
        return 0
    except (ControlPlaneError, InfrastructureError, BranchPolicyError) as exc:
        out(
            {
                "command": "add-workspace-member",
                "status": "issues-found",
                "failure_code": exc.code,
                "changed_files": [],
                **exc.details,
            }
        )
        return 1


def _selected_policy_proposal(workspace_root: Path, parsed) -> tuple[dict, dict, dict, Path, dict]:
    text = read(workspace_root / '.work-bundle/project.yaml')
    failures = _portable_failures(text, workspace_root)
    if failures:
        raise ControlPlaneError(failures[0])
    repositories = _v4_repositories(text)
    selected = next((item for item in repositories if item['id'] == parsed.repository_id), None)
    if selected is None or selected['workspace_binding_type'] != 'member':
        raise ControlPlaneError('WB_CONTROL_PLANE_REPOSITORY_MISSING')
    legacy_policy = selected.get('branch_policy')
    if legacy_policy and 'schema_version' not in legacy_policy:
        # The strict replacement has no slot for historical descriptive data.
        raise ControlPlaneError('WB_CONTROL_PLANE_LEGACY_BRANCH_POLICY_PRESERVATION_REQUIRED',
                                {'repository_id': parsed.repository_id})
    bindings = _registry_bindings()
    binding = bindings.get(_workspace_id(text))
    if binding is not None and (not binding.get('workspace_root') or Path(str(binding['workspace_root'])).resolve() != workspace_root):
        raise ControlPlaneError('WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH')
    local = binding.get('repositories', {}).get(parsed.repository_id) if binding else None
    path = workspace_root / _member_segment(selected, selected['workspace_binding_name'])
    if path.is_symlink() or path.resolve().parent != workspace_root:
        raise ControlPlaneError('WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH')
    if local is not None and (not isinstance(local, dict) or not local.get('project_root') or Path(str(local['project_root'])).resolve() != path):
        raise ControlPlaneError('WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH')
    observation = None
    common = administrative = None
    if path.exists():
        if local is None:
            raise ControlPlaneError('WB_CONTROL_PLANE_MEMBER_DEVICE_BINDING_MISMATCH')
        _require_multi_member_checkout(workspace_root, path, {
            'repository_id': parsed.repository_id, 'default_branch': str(selected['default_branch']),
            'remote': str(selected.get('canonical_remote') or ''), 'remote_aliases': selected['remote_aliases'],
        }, require_managed=False)
        observation = _git_checkout_observation(path)
        if observation is None or any(local.get(key) != observation[key] for key in ('observed_branch', 'observed_head')):
            raise ControlPlaneError('WB_INFRASTRUCTURE_OBSERVATION_STALE')
        common = Path(_git(path, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        administrative = Path(_git(path, 'rev-parse', '--absolute-git-dir'))
        if any((administrative / name).exists() for name in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'index.lock')):
            raise ControlPlaneError('WB_CONTROL_PLANE_RESOURCE_LOCKED')
    else:
        # No checkout means no observed HEAD, ref, or Git configuration. A prior
        # materialization is stale, not permission to bless a vanished source.
        if local is not None and (local.get('checkout_kind') != 'unmaterialized-member' or
                any(local.get(key) != '' for key in ('observed_branch', 'observed_head', 'git_common_dir'))):
            raise ControlPlaneError('WB_INFRASTRUCTURE_OBSERVATION_STALE')
        try:
            if source_store(workspace_root, parsed.repository_id).exists():
                raise ControlPlaneError('WB_MANAGED_SOURCE_COLLISION')
        except ValueError as exc:
            raise ControlPlaneError(str(exc)) from exc
    from execution_workspace import ExecutionWorkspaceError, _require_no_target_writer
    try:
        _require_no_target_writer(workspace_root, path)
    except ExecutionWorkspaceError as exc:
        raise ControlPlaneError(exc.code, exc.result) from exc
    previous_policy = resolve_branch_policy(selected, remote_default_branch=parsed.remote_default_branch)
    replacement = dict(selected)
    additions = [*previous_policy['protected_patterns'], *parsed.protected_pattern]
    release = parsed.release_branch or previous_policy['release_branch']
    if release.strip().removeprefix('refs/heads/') != previous_policy['release_branch']:
        additions.append(previous_policy['release_branch'])
    evidence = _new_repository_policy(replacement, parsed.working_branch, release, additions,
                                       parsed.remote_default_branch, parsed.remote_protected_pattern)
    target = replacement['default_branch']
    current = observation['observed_branch'] if observation is not None else None
    target_head = None
    if observation is not None:
        target_head = _git(path, 'rev-parse', '--verify', f'refs/heads/{target}^{{commit}}')
        # Only a checkout of the exact target blocks switching, not descendants.
        for entry in _git(path, 'worktree', 'list', '--porcelain').split('\n\n'):
            if f'branch refs/heads/{target}' in entry.splitlines() and f'worktree {path}' not in entry.splitlines():
                raise ControlPlaneError('WB_CONTROL_PLANE_WORKING_BRANCH_IN_USE')
        if not observation['observed_head']:
            _preflight_materialization('', replacement)
    facts = {
        'workspace_id': _workspace_id(text), 'repository_id': parsed.repository_id,
        'metadata_digest': _metadata_digest(text), 'binding': local, 'checkout': observation,
        'workspace_binding_present': binding is not None,
        'checkout_state': 'materialized' if observation is not None else 'unmaterialized',
        'git_dir': str(administrative) if administrative is not None else None,
        'git_common_dir': str(common) if common is not None else None,
        'git_config_digest': hashlib.sha256((common / 'config').read_bytes()).hexdigest() if common is not None else None,
        'current_ref': f'refs/heads/{current}' if current is not None else None, 'target_head': target_head,
        'working_branch': target, 'branch_policy': replacement['branch_policy'], 'branch_evidence': evidence,
    }
    proposal_id = 'rbp-' + hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:24]
    return {'proposal_id': proposal_id, **facts}, replacement, bindings, path, parse_yaml_mapping(text, source='project metadata')


def cmd_set_repository_branch_policy(args: list[str]) -> int:
    parser = WBArgumentParser(prog='wb.py set-repository-branch-policy')
    parser.add_argument('workspace_root')
    parser.add_argument('--repository-id', required=True, observation_safe=True)
    parser.add_argument('--working-branch', required=True)
    _branch_policy_inputs(parser, working=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--dry-run', action='store_true')
    action.add_argument('--apply', action='store_true')
    parser.add_argument('--accepted-proposal-id', observation_safe=True)
    parsed = parser.parse_args(args)
    if parsed.apply and not parsed.accepted_proposal_id:
        parser.error('--accepted-proposal-id is required with --apply')
    root = Path(parsed.workspace_root).expanduser()
    try:
        if root.is_symlink():
            raise ControlPlaneError('WB_WORKSPACE_LAYOUT_NONCANONICAL')
        root = root.resolve()
        proposal, selected, bindings, source, document = _selected_policy_proposal(root, parsed)
        payload = {'command': 'set-repository-branch-policy', 'proposal_id': proposal['proposal_id'],
                   'proposal': {key: value for key, value in proposal.items() if key != 'proposal_id'}}
        if parsed.dry_run:
            out({**payload, 'status': 'passed', 'dry_run': True, 'changed_files': []})
            return 0
        if parsed.accepted_proposal_id != proposal['proposal_id']:
            raise ControlPlaneError('WB_CONTROL_PLANE_PROPOSAL_STALE')
        # Re-observe immediately before effects; never create/reset implementation history.
        live, selected, bindings, source, document = _selected_policy_proposal(root, parsed)
        if live != proposal:
            raise ControlPlaneError('WB_CONTROL_PLANE_PROPOSAL_STALE')
        original = proposal['checkout']['observed_branch'] if proposal['checkout'] is not None else None
        target = selected['default_branch']
        created = not proposal['target_head']
        switched = False
        try:
            if proposal['checkout'] is not None and target != original:
                if proposal['target_head']:
                    _run_git_checked(source, 'switch', '--no-guess', target)
                elif proposal['checkout']['observed_head']:
                    _run_git_checked(source, 'switch', '--no-track', '-c', target, proposal['checkout']['observed_head'])
                else:
                    _run_git_checked(source, 'symbolic-ref', 'HEAD', f'refs/heads/{target}')
                switched = True
            observation = _git_checkout_observation(source) if proposal['checkout'] is not None else None
            if proposal['checkout'] is not None and (observation is None or observation['observed_branch'] != target):
                raise ControlPlaneError('WB_CONTROL_PLANE_SOURCE_GIT_INVALID')
            for item in document['source_repositories']:
                if item['id'] == parsed.repository_id:
                    item['default_branch'] = target
                    item['branch_policy'] = selected['branch_policy']
            validate_infrastructure_document(document, family='workspace-project-metadata')
            writes = {root / '.work-bundle/project.yaml': dump_canonical_yaml(document)}
            if observation is not None:
                bindings[proposal['workspace_id']]['repositories'][parsed.repository_id].update({**observation, 'observed_at': utc_now_rfc3339()})
                registry = resolve_project_registry_path()
                writes[registry] = _bindings_document(bindings, read(registry))
            changed = _atomic_publish(writes)
        except BaseException:
            if switched:
                if proposal['checkout']['observed_head']:
                    _run_git_checked(source, 'switch', '--no-guess', original)
                    if created:
                        _run_git_checked(source, 'branch', '-D', target)
                else:
                    if proposal['target_head']:
                        _run_git_checked(source, 'switch', '--orphan', original)
                    else:
                        _run_git_checked(source, 'symbolic-ref', 'HEAD', f'refs/heads/{original}')
            raise
        out({**payload, 'status': 'passed', 'dry_run': False, 'changed_files': sorted(changed)})
        return 0
    except (ControlPlaneError, InfrastructureError, BranchPolicyError) as exc:
        out({'command': 'set-repository-branch-policy', 'status': 'issues-found', 'failure_code': exc.code,
             'details': exc.details, 'changed_files': []})
        return 1
    except OSError:
        out({'command': 'set-repository-branch-policy', 'status': 'issues-found',
             'failure_code': 'WB_CONTROL_PLANE_TRANSACTION_FAILED', 'changed_files': []})
        return 1
