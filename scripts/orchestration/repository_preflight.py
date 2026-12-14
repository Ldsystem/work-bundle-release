#!/usr/bin/env python3
"""Repository inspection with bounded workspace-entry instruction maintenance."""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Mapping

from core import _infrastructure, resolve_workspace_root


STATUS_COMMAND = ["git", "status", "--porcelain=v1", "--untracked-files=all"]
TASK_SCOPE_KEYS = ("target_files", "source_files", "references")
_KS_INDEXES_MODULE = None


def _codegraph_module():
    path = Path(__file__).resolve().parents[1] / 'work-bundle/codegraph.py'
    spec = importlib.util.spec_from_file_location('_preflight_codegraph', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ks_indexes_module():
    """Load keep-summarizing indexes.py (stdlib + yaml/jsonschema only) without disturbing orchestration core."""
    global _KS_INDEXES_MODULE
    if _KS_INDEXES_MODULE is not None:
        return _KS_INDEXES_MODULE
    ks_dir = Path(__file__).resolve().parents[1] / "keep-summarizing"
    ks_core_path = ks_dir / "core.py"
    ks_indexes_path = ks_dir / "indexes.py"
    previous_core = sys.modules.get("core")
    ks_core_spec = importlib.util.spec_from_file_location("_preflight_ks_core", ks_core_path)
    if ks_core_spec is None or ks_core_spec.loader is None:
        raise ImportError(f"Unable to load keep-summarizing core: {ks_core_path}")
    ks_core = importlib.util.module_from_spec(ks_core_spec)
    ks_core_spec.loader.exec_module(ks_core)
    sys.modules["core"] = ks_core
    try:
        indexes_spec = importlib.util.spec_from_file_location("_preflight_ks_indexes", ks_indexes_path)
        if indexes_spec is None or indexes_spec.loader is None:
            raise ImportError(f"Unable to load keep-summarizing indexes: {ks_indexes_path}")
        indexes_mod = importlib.util.module_from_spec(indexes_spec)
        indexes_spec.loader.exec_module(indexes_mod)
    finally:
        if previous_core is None:
            sys.modules.pop("core", None)
        else:
            sys.modules["core"] = previous_core
    _KS_INDEXES_MODULE = indexes_mod
    return _KS_INDEXES_MODULE


def _run_git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        capture_output=True,
        check=False,
        text=True,
    )


def _existing_parent(path: Path) -> Path | None:
    candidate = path.resolve()
    while not candidate.exists():
        if candidate == candidate.parent:
            return None
        candidate = candidate.parent
    return candidate if candidate.is_dir() else candidate.parent


def _git_root(path: Path) -> Path | None:
    parent = _existing_parent(path)
    if parent is None:
        return None
    result = _run_git(parent, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        return None
    return Path(result.stdout.strip()).resolve()


def _front_matter_lists(path: Path) -> dict[str, list[str]]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    result: dict[str, list[str]] = {}
    current: str | None = None
    for line in text[4:end].splitlines():
        if line and not line.startswith(" "):
            current = line.split(":", 1)[0] if ":" in line else None
            continue
        stripped = line.strip()
        if current in TASK_SCOPE_KEYS and stripped.startswith("- "):
            result.setdefault(current, []).append(stripped[2:].strip().strip("'\""))
    return result


def _task_scope_lists(path: Path) -> dict[str, list[str]]:
    if path.suffix not in {".yaml", ".yml"}:
        return _front_matter_lists(path)
    try:
        task = _infrastructure.parse_yaml_mapping(path.read_text(encoding="utf-8"), source=str(path))
    except _infrastructure.InfrastructureError as exc:
        raise SystemExit(exc.code) from exc
    files = task.get("files") if isinstance(task.get("files"), Mapping) else {}
    result = {
        key: [str(value) for value in task.get(key, [])]
        for key in TASK_SCOPE_KEYS
        if isinstance(task.get(key), list)
    }
    for field, key in (("write", "target_files"), ("read", "source_files")):
        if isinstance(files.get(field), list) and files[field]:
            result[key] = [str(value) for value in files[field]]
    return result


def _v4_metadata_repository_entries(root: Path, text: str) -> list[dict[str, object]]:
    try:
        document = _infrastructure.load_workspace_metadata(root)
        registry = _infrastructure.load_project_registry()
        binding = _infrastructure.join_workspace_binding(
            document, registry, expected_workspace_root=root
        )
    except _infrastructure.InfrastructureError as exc:
        raise SystemExit(exc.code) from exc
    local = binding.get("repositories")
    if not isinstance(local, Mapping):
        raise SystemExit("WB_DEVICE_BINDING_REPOSITORIES_MISSING")
    repositories = document.get("source_repositories")
    if not isinstance(repositories, list):
        return []
    entries: list[dict[str, object]] = []
    for raw in repositories:
        if not isinstance(raw, Mapping):
            continue
        entry = {
            str(key): value
            for key, value in raw.items()
            if not isinstance(value, Mapping)
        }
        if isinstance(raw.get("branch_policy"), Mapping):
            entry["branch_policy"] = copy.deepcopy(dict(raw["branch_policy"]))
        if isinstance(raw.get("remote_execution"), Mapping):
            entry["remote_execution"] = copy.deepcopy(dict(raw["remote_execution"]))
        remote = raw.get("remote")
        if isinstance(remote, Mapping) and remote.get("canonical") is not None:
            entry["remote"] = remote["canonical"]
        materialization = raw.get("materialization")
        if isinstance(materialization, Mapping) and materialization.get("required") is not None:
            entry["materialization_required"] = materialization["required"]
        entries.append(entry)
    resolved: list[dict[str, object]] = []
    for entry in entries:
        repository_id = str(entry.get("id") or "")
        binding = local.get(repository_id) or {}
        entry.update(binding)
        entry["git_repository"] = True
        entry["expected_branch"] = entry.get("default_branch") or ""
        entry["observed_branch"] = binding.get("observed_branch") or ""
        if "observed_head" in binding:
            entry["observed_head"] = binding["observed_head"]
        project_root = str(binding.get("project_root") or "")
        entry["observation_project_root_status"] = "present" if project_root else "missing"
        entry["baseline_status"] = "local-observation"
        if project_root:
            entry["project_root"] = project_root
            entry["path"] = project_root
        project_path = Path(project_root).expanduser().resolve() if project_root else None
        stored_graph = binding.get("codegraph") if isinstance(binding.get("codegraph"), dict) else None
        entry["codegraph"] = (
            _codegraph_module().inspect_codegraph(project_path, last_preparation=stored_graph)
            if project_path
            else {
                "supported": False,
                "index_present": False,
                "status": "not-indexed",
                "reason": "source-unmaterialized",
            }
        )
        if stored_graph is not None:
            entry["codegraph"]["last_preparation"] = stored_graph
        resolved.append(entry)
    return resolved


def _metadata_repository_entries(root: Path) -> list[dict[str, object]]:
    metadata = root / ".work-bundle" / "project.yaml"
    if not metadata.exists():
        return []
    return _v4_metadata_repository_entries(root, metadata.read_text(encoding="utf-8"))


def _metadata_repositories(root: Path) -> list[Path]:
    repositories: list[Path] = []
    for entry in _metadata_repository_entries(root):
        raw = entry.get("project_root") or entry.get("path")
        if raw:
            repositories.append(Path(str(raw)).expanduser().resolve())
    return repositories


def _v4_metadata_targets(root: Path) -> list[dict[str, object]]:
    targets: list[dict[str, object]] = []
    for entry in _metadata_repository_entries(root):
        raw = entry.get("project_root") or entry.get("path")
        path = Path(str(raw)).expanduser().resolve() if raw else root.resolve()
        targets.append({"path": str(path), "source": "project-metadata", "metadata": entry})
    return targets


def _enrich_with_metadata(root: Path, targets: list[dict[str, str]]) -> list[dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    for entry in _metadata_repository_entries(root):
        raw = entry.get("project_root") or entry.get("path")
        if raw:
            entries[str(Path(str(raw)).expanduser().resolve())] = entry
    enriched: list[dict[str, object]] = []
    for target in targets:
        row: dict[str, object] = dict(target)
        metadata = entries.get(str(Path(target["path"]).resolve()))
        if metadata:
            row["metadata"] = metadata
            row["source"] = "project-metadata" if target["source"] == "project-metadata" else target["source"]
        enriched.append(row)
    return enriched


def _is_orchestration_artifact(root: Path, path: Path) -> bool:
    absolute = path if path.is_absolute() else root / path
    try:
        absolute.resolve().relative_to((root / ".work-bundle" / "orchestration").resolve())
    except ValueError:
        return False
    return True


def _resolve_candidates(
    root: Path, candidates: Iterable[tuple[Path, str]]
) -> list[dict[str, str]]:
    repositories: dict[str, dict[str, str]] = {}
    for candidate, source in candidates:
        absolute = candidate if candidate.is_absolute() else root / candidate
        repository = _git_root(absolute)
        target = repository or absolute.resolve()
        key = str(target)
        if key not in repositories:
            repositories[key] = {"path": key, "source": source}
    return [repositories[key] for key in sorted(repositories)]


def resolve_target_repositories(
    root: Path,
    task_files: Iterable[Path] = (),
    referenced_files: Iterable[Path] = (),
    repositories: Iterable[Path] = (),
) -> list[dict[str, object]]:
    """Resolve exact repository targets; task scope takes precedence over explicit selectors."""
    if root.is_symlink():
        raise SystemExit("WB_WORKSPACE_LAYOUT_NONCANONICAL")
    root = root.resolve()
    task_files = tuple(task_files)
    explicit = [(path, "explicit-repository") for path in repositories]
    if explicit and not task_files:
        return _enrich_with_metadata(root, _resolve_candidates(root, explicit))

    write_scopes: list[tuple[Path, str]] = []
    references: list[tuple[Path, str]] = [
        (path, "referenced-file")
        for path in referenced_files
        if not _is_orchestration_artifact(root, path)
    ]
    for task_file in task_files:
        scopes = _task_scope_lists(task_file)
        write_scopes.extend(
            (candidate, "task-write-scope")
            for path in scopes.get("target_files", [])
            if not _is_orchestration_artifact(root, candidate := Path(path))
        )
        for key in ("source_files", "references"):
            references.extend(
                (candidate, "referenced-file")
                for path in scopes.get(key, [])
                if not _is_orchestration_artifact(root, candidate := Path(path))
            )

    metadata_path = root / ".work-bundle" / "project.yaml"
    if metadata_path.is_file():
        try:
            document = _infrastructure.parse_yaml_mapping(
                metadata_path.read_text(encoding="utf-8"), source=str(metadata_path)
            )
        except _infrastructure.InfrastructureError as exc:
            raise SystemExit(exc.code) from exc
        if document.get("metadata_version") == 4:
            targets = _v4_metadata_targets(root)
            entries = [row["metadata"] for row in targets]
            selected: dict[str, dict[str, object]] = {}
            for candidate, source in [*write_scopes, *references]:
                absolute = (candidate if candidate.is_absolute() else root / candidate).resolve()
                matches = [
                    entry for entry in entries
                    if entry.get("project_root")
                    and absolute.is_relative_to(Path(str(entry["project_root"])).resolve())
                ]
                if not matches:
                    raise SystemExit(f"WB_REPOSITORY_TASK_TARGET_UNBOUND: {candidate}")
                entry = max(matches, key=lambda item: len(Path(str(item["project_root"])).parts))
                path = str(Path(str(entry["project_root"])).resolve())
                selected.setdefault(path, {"path": path, "source": source, "metadata": entry})
            if selected:
                return [selected[key] for key in sorted(selected)]
            return targets

    resolved = _resolve_candidates(root, write_scopes)
    if resolved:
        return _enrich_with_metadata(root, resolved)
    resolved = _resolve_candidates(root, references)
    if resolved:
        return _enrich_with_metadata(root, resolved)
    return _enrich_with_metadata(
        root,
        _resolve_candidates(root, ((path, "project-metadata") for path in _metadata_repositories(root))),
    )


def _classify_changes(changes: list[str]) -> dict[str, list[str]]:
    classifications = {"staged": [], "unstaged": [], "deleted": [], "untracked": []}
    for change in changes:
        status = change[:2]
        if status == "??":
            classifications["untracked"].append(change)
            continue
        if status[0] not in {" ", "?"}:
            classifications["staged"].append(change)
        if status[1] not in {" ", "?"}:
            classifications["unstaged"].append(change)
        if "D" in status:
            classifications["deleted"].append(change)
    return classifications


def compare_accepted_baseline(current: Iterable[str], accepted: Iterable[str]) -> list[str]:
    """Return current changes not proven by the accepted executor-result baseline."""
    accepted_set = set(accepted)
    return sorted(change for change in current if change not in accepted_set)


def _porcelain_paths(line: str) -> list[str]:
    if len(line) < 4:
        return []
    rest = line[3:]
    if " -> " in rest:
        old, new = rest.split(" -> ", 1)
        return [old, new]
    return [rest]


def _path_digest(root: Path, relative: str) -> str:
    target = root / relative
    if not target.exists():
        return "missing"
    if not target.is_file() or target.is_symlink():
        return "non-file"
    return hashlib.sha256(target.read_bytes()).hexdigest()


def _index_entries(ls_files_output: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in ls_files_output.splitlines():
        if "\t" not in line:
            continue
        meta, relative = line.split("\t", 1)
        parts = meta.split()
        if len(parts) < 2:
            continue
        stage = parts[2] if len(parts) > 2 else "0"
        entries[relative] = f"{parts[0]} {parts[1]} {stage}"
    return entries


def capture_repository_evidence(repository: Path) -> dict[str, object]:
    """Capture HEAD/tree, index identity, and content state for dirty/untracked paths."""
    path = repository.resolve()
    inspected = inspect_repository_state(path)
    head = _run_git(path, "rev-parse", "HEAD")
    tree = _run_git(path, "rev-parse", "HEAD^{tree}")
    ls_files = _run_git(path, "ls-files", "-s")
    if head.returncode != 0 or tree.returncode != 0:
        raise RuntimeError("Git identity is unavailable for repository evidence")
    index_entries = _index_entries(ls_files.stdout)
    entries: dict[str, dict[str, str]] = {}
    for line in inspected.get("changes") or []:
        text = str(line)
        for relative in _porcelain_paths(text):
            entries[relative] = {
                "porcelain": text[:2],
                "digest": _path_digest(path, relative),
                "index": index_entries.get(relative, ""),
            }
    return {
        "head": head.stdout.strip(),
        "tree": tree.stdout.strip(),
        "index_digest": hashlib.sha256(ls_files.stdout.encode("utf-8")).hexdigest(),
        "index_entries": index_entries,
        "entries": entries,
        "status": inspected.get("status"),
    }


def task_caused_paths(
    baseline: dict[str, object],
    terminal: dict[str, object],
    repository: Path,
) -> list[str]:
    """Paths whose HEAD/tree, index, or dirty/untracked identity changed after the baseline."""
    caused: set[str] = set()
    if baseline.get("head") != terminal.get("head") or baseline.get("tree") != terminal.get("tree"):
        diff = _run_git(
            repository.resolve(),
            "diff",
            "--name-status",
            f"{baseline['head']}..{terminal['head']}",
        )
        for line in diff.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) > 1:
                caused.update(parts[1:])
    base_entries = baseline.get("entries") if isinstance(baseline.get("entries"), dict) else {}
    term_entries = terminal.get("entries") if isinstance(terminal.get("entries"), dict) else {}
    for relative in set(base_entries) | set(term_entries):
        if base_entries.get(relative) != term_entries.get(relative):
            caused.add(str(relative))
    base_index = baseline.get("index_entries") if isinstance(baseline.get("index_entries"), dict) else {}
    term_index = terminal.get("index_entries") if isinstance(terminal.get("index_entries"), dict) else {}
    for relative in set(base_index) | set(term_index):
        if base_index.get(relative) != term_index.get(relative):
            caused.add(str(relative))
    return sorted(caused)


def inspect_repository_state(
    repository: Path,
    *,
    source: str = "explicit-repository",
    metadata: dict[str, object] | None = None,
    accepted_changes: Iterable[str] | None = None,
    allow_local_project: bool = False,
) -> dict[str, object]:
    """Inspect one repository using porcelain v1 without invoking mutation commands."""
    path = repository.resolve()
    baseline = "accepted-handoff" if accepted_changes is not None else "initial"
    result: dict[str, object] = {
        "path": str(path),
        "source": source,
        "target_kind": "git-backed",
        "preflight_kind": "git-clean-worktree",
        "status": "clean",
        "baseline": baseline,
        "changes": [],
    }
    if metadata and metadata.get("observation_project_root_status") == "missing":
        result["status"] = "missing-observation"
        result["failure_code"] = "WB_REPOSITORY_OBSERVATION_PROJECT_ROOT_MISSING"
        result["metadata"] = {
            "repository_id": metadata.get("id"),
            "expected_branch": metadata.get("expected_branch") or None,
            "actual_branch": None,
            "branch_status": "not-observed",
            "expected_commit": metadata.get("observed_head") or None,
            "actual_commit": None,
            "commit_status": "not-observed",
            "observation_branch_status": "missing",
            "observation_head_status": "missing",
            "baseline_status": metadata.get("baseline_status"),
            "codegraph": metadata.get("codegraph") or {},
        }
        if isinstance(metadata.get("remote_execution"), Mapping):
            result["metadata"]["remote_execution"] = copy.deepcopy(dict(metadata["remote_execution"]))
        return result
    if not path.exists():
        result["status"] = "inaccessible"
        return result
    git_root = _git_root(path)
    if not path.is_dir() or git_root != path:
        if allow_local_project and path.is_dir() and git_root is None:
            result["target_kind"] = "local-project"
            result["preflight_kind"] = "local-project"
            result["git_clean_worktree_applicable"] = False
            result["local_project_evidence"] = {
                "exists": True,
                "is_dir": True,
                "git_root": None,
                "declared_source": source,
            }
            return result
        result["status"] = "not-git"
        return result

    status = _run_git(path, "status", "--porcelain=v1", "--untracked-files=all")
    if status.returncode != 0:
        result["status"] = "inaccessible"
        result["error"] = status.stderr.strip()
        return result

    if metadata:
        actual_branch = _run_git(path, "branch", "--show-current").stdout.strip()
        actual_head = _infrastructure.git_head_observation(path)
        if actual_head is None:
            result["status"] = "inaccessible"
            result["error"] = "Invalid Git HEAD observation"
            return result
        expected_branch = str(metadata.get("expected_branch") or metadata.get("working_branch") or "")
        expected_head = str(metadata.get("observed_head") or metadata.get("last_commit_id") or "")
        observed_branch = str(metadata.get("observed_branch") or "")
        device_observation = "observation_project_root_status" in metadata
        head_observed = "observed_head" in metadata if device_observation else bool(expected_head)
        branch_status = "not-applicable"
        commit_status = "not-applicable"
        if bool(metadata.get("git_repository")):
            branch_status = "matched" if expected_branch == actual_branch else "mismatch"
            if head_observed:
                commit_status = "matched" if expected_head == actual_head else "stale"
            elif str(metadata.get("baseline_status") or "") == "unborn":
                commit_status = "unborn"
            else:
                commit_status = "missing"
        codegraph_metadata = metadata.get("codegraph") if isinstance(metadata.get("codegraph"), dict) else {}
        codegraph_index_present = (path / ".codegraph").is_dir()
        result["metadata"] = {
            "repository_id": metadata.get("id"),
            "expected_branch": expected_branch or None,
            "actual_branch": actual_branch or None,
            "branch_status": branch_status,
            "expected_commit": expected_head or None,
            "actual_commit": actual_head or None,
            "commit_status": commit_status,
            "baseline_status": metadata.get("baseline_status"),
            "observation_branch_status": (
                "matched" if observed_branch == actual_branch else "stale"
            ) if device_observation and observed_branch else ("missing" if device_observation else "not-applicable"),
            "observation_head_status": (
                "matched" if expected_head == actual_head else "stale"
            ) if device_observation and head_observed else ("missing" if device_observation else "not-applicable"),
            "codegraph": {
                **codegraph_metadata,
                "supported": bool(codegraph_metadata.get("supported")),
                "index_present": bool(codegraph_metadata.get("index_present")),
                "actual_index_present": codegraph_index_present,
                "status": codegraph_metadata.get("status") or ("indexed" if codegraph_index_present else "not-indexed"),
                "synced_commit_id": codegraph_metadata.get("synced_commit_id") or "",
                "reason": codegraph_metadata.get("reason") or ("" if codegraph_index_present else "no-index"),
            },
        }
        if isinstance(metadata.get("remote_execution"), Mapping):
            result["metadata"]["remote_execution"] = copy.deepcopy(dict(metadata["remote_execution"]))
        if branch_status == "mismatch":
            result["status"] = "branch-mismatch"
            return result
        if device_observation and (not observed_branch or not head_observed):
            result["status"] = "missing-observation"
            result["failure_code"] = "WB_REPOSITORY_OBSERVATION_MISSING"
            return result
        if device_observation and (observed_branch != actual_branch or expected_head != actual_head):
            result["status"] = "stale-observation"
            result["failure_code"] = "WB_REPOSITORY_OBSERVATION_STALE"
            return result
        if commit_status in {"stale", "missing"}:
            result["status"] = "stale-baseline"
            return result

    changes = sorted(line for line in status.stdout.splitlines() if line)
    result["changes"] = changes
    result.update(_classify_changes(changes))
    if any("U" in change[:2] or change[:2] in {"AA", "DD"} for change in changes):
        result["status"] = "unresolved"
        return result
    if accepted_changes is None:
        result["status"] = "dirty" if changes else "clean"
        return result

    unexplained = compare_accepted_baseline(changes, accepted_changes)
    result["unexplained_changes"] = unexplained
    result["status"] = "dirty" if unexplained else "clean"
    return result


def _observed_heads_for_workspace(
    workspace_root: Path,
    repositories: Iterable[Mapping[str, object]],
) -> dict[str, str]:
    """Collect observed Git HEAD SHAs from inspected rows and workspace metadata read-only."""
    observed: dict[str, str] = {}
    for row in repositories:
        metadata = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        repo_id = str(metadata.get("repository_id") or "").strip()
        actual_commit = str(metadata.get("actual_commit") or "").strip()
        if repo_id and actual_commit:
            observed[repo_id] = actual_commit
    try:
        entries = _metadata_repository_entries(workspace_root)
    except (OSError, SystemExit):
        entries = []
    for entry in entries:
        repo_id = str(entry.get("id") or "").strip()
        if not repo_id or repo_id in observed:
            continue
        raw_root = str(entry.get("project_root") or entry.get("path") or "").strip()
        if not raw_root:
            continue
        candidate = Path(raw_root).expanduser().resolve()
        if not candidate.is_dir():
            continue
        head = _infrastructure.git_head_observation(candidate)
        if isinstance(head, str) and head.strip():
            observed[repo_id] = head.strip()
    return observed


def inspect_semantic_models(
    workspace_root: Path,
    repositories: Iterable[Mapping[str, object]] = (),
) -> dict[str, object]:
    """Read top-level semantic model manifests and compare basis.repository_revisions without blocking."""
    root = workspace_root.expanduser().resolve()
    models_dir = root / ".work-bundle" / "semantic" / "models"
    if not models_dir.is_dir() or models_dir.is_symlink():
        return {"status": "missing", "models": []}
    manifest_paths = sorted(
        path for path in models_dir.glob("*.semantic.yaml")
        if path.is_file() and not path.is_symlink()
    )
    if not manifest_paths:
        return {"status": "missing", "models": []}

    observed_heads = _observed_heads_for_workspace(root, repositories)
    models: list[dict[str, object]] = []
    for manifest_path in manifest_paths:
        rel_path = manifest_path.relative_to(root).as_posix()
        fallback_id = manifest_path.name.removesuffix(".semantic.yaml")
        try:
            doc = _infrastructure.parse_yaml_mapping(
                manifest_path.read_text(encoding="utf-8"),
                source=str(manifest_path),
            )
        except (OSError, _infrastructure.InfrastructureError):
            models.append({
                "id": fallback_id,
                "path": rel_path,
                "title": "",
                "schema_version": None,
                "status": "drifted",
                "reason": "invalid-manifest",
                "revisions_unrecorded": True,
                "unrecorded_repositories": [],
                "recorded_revisions": {},
                "matched_repositories": [],
                "drifted_repositories": [],
                "unobserved_repositories": [],
            })
            continue

        model_id = str(doc.get("id") or fallback_id)
        title = str(doc.get("title") or "")
        schema_version = doc.get("schema_version")
        basis = doc.get("basis") if isinstance(doc.get("basis"), Mapping) else {}
        raw_revisions = (
            basis.get("repository_revisions")
            if isinstance(basis.get("repository_revisions"), Mapping)
            else {}
        )
        recorded_revisions = {
            str(repo_id).strip(): str(revision).strip()
            for repo_id, revision in sorted(raw_revisions.items())
            if isinstance(repo_id, str)
            and repo_id.strip()
            and isinstance(revision, str)
            and revision.strip()
        }
        basis_repo_ids = (
            [str(item).strip() for item in basis.get("repository_ids", []) if isinstance(item, str) and item.strip()]
            if isinstance(basis.get("repository_ids"), list)
            else []
        )
        unrecorded_repositories = sorted(
            repo_id for repo_id in set(basis_repo_ids) if repo_id not in recorded_revisions
        )
        revisions_unrecorded = (not recorded_revisions) or bool(unrecorded_repositories)
        matched_repositories: list[str] = []
        drifted_repositories: list[dict[str, object]] = []
        unobserved_repositories: list[dict[str, object]] = []

        for repo_id, recorded_rev in recorded_revisions.items():
            actual_commit = observed_heads.get(repo_id)
            if actual_commit is None:
                unobserved_repositories.append({
                    "repository_id": repo_id,
                    "recorded_revision": recorded_rev,
                    "actual_commit": None,
                })
                continue
            if actual_commit.lower().startswith(recorded_rev.lower()):
                matched_repositories.append(repo_id)
            else:
                drifted_repositories.append({
                    "repository_id": repo_id,
                    "recorded_revision": recorded_rev,
                    "actual_commit": actual_commit,
                })

        is_current = (
            bool(recorded_revisions)
            and not revisions_unrecorded
            and not drifted_repositories
            and not unobserved_repositories
        )
        models.append({
            "id": model_id,
            "path": rel_path,
            "title": title,
            "schema_version": schema_version,
            "status": "current" if is_current else "drifted",
            "revisions_unrecorded": revisions_unrecorded,
            "unrecorded_repositories": unrecorded_repositories,
            "recorded_revisions": recorded_revisions,
            "matched_repositories": matched_repositories,
            "drifted_repositories": drifted_repositories,
            "unobserved_repositories": unobserved_repositories,
        })

    overall_status = "current" if all(model["status"] == "current" for model in models) else "drifted"
    return {"status": overall_status, "models": models}


def inspect_knowledge_indexes(
    workspace_root: Path,
    *,
    config_root: str | Path | None = None,
) -> dict[str, object]:
    """Read-only, stdlib-only knowledge index freshness check without importing fastembed or sqlite_vec."""
    root = workspace_root.expanduser().resolve()
    knowledge_root = root / ".work-bundle" / "knowledge"
    if not knowledge_root.is_dir() or knowledge_root.is_symlink():
        return {
            "status": "absent",
            "index_status": "absent",
            "requires_rebuild": False,
            "needs_rebuild": False,
            "note_count": 0,
            "stale_reason": None,
            "stale_reasons": [],
            "knowledge_root": str(knowledge_root),
        }
    try:
        freshness = _ks_indexes_module().inspect_index_freshness(
            knowledge_root,
            config_root=config_root,
        )
    except Exception as exc:
        return {
            "status": "error",
            "index_status": "error",
            "requires_rebuild": False,
            "needs_rebuild": False,
            "stale_reason": str(exc),
            "stale_reasons": [str(exc)],
            "knowledge_root": str(knowledge_root),
            "error": str(exc),
        }
    requires_rebuild = bool(freshness.get("needs_rebuild"))
    index_status = str(freshness.get("index_status") or "unknown")
    return {
        **freshness,
        "status": index_status,
        "requires_rebuild": requires_rebuild,
        "needs_rebuild": requires_rebuild,
        "knowledge_root": str(knowledge_root),
    }


def _ks_script_path() -> Path:
    sibling = Path(__file__).resolve().parents[1] / "ks.py"
    if sibling.is_file():
        return sibling
    bootstrap = _infrastructure.load_bootstrap()
    return Path(bootstrap["work_bundle_root"]) / "scripts" / "ks.py"


def _auto_rebuild_knowledge_indexes(
    workspace_root: Path,
    *,
    config_root: str | Path | None = None,
    triggered_by: list[str] | None = None,
) -> dict[str, object]:
    """Delegate expired/missing/mismatched knowledge index rebuilds to ks.py index offline-safely."""
    root = workspace_root.expanduser().resolve()
    reasons = list(triggered_by or [])
    ks_script = _ks_script_path()
    if not ks_script.is_file():
        return {
            "attempted": False,
            "status": "unavailable",
            "reason": f"ks.py script missing: {ks_script}",
            "triggered_by": reasons,
        }
    uv = shutil.which("uv")
    if uv is None:
        return {
            "attempted": False,
            "status": "unavailable",
            "reason": "uv executable unavailable for ks.py index delegation",
            "triggered_by": reasons,
        }
    cmd = [
        uv,
        "run",
        "--python",
        "3.13",
        "--script",
        str(ks_script),
        "index",
        "--workspace-root",
        str(root),
    ]
    env = dict(os.environ)
    if config_root is not None:
        env["WB_CONFIG_ROOT"] = str(config_root)
    try:
        completed = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "attempted": True,
            "status": "failed",
            "command": cmd,
            "returncode": None,
            "reason": str(exc),
            "triggered_by": reasons,
        }
    parsed: dict[str, object] | None = None
    if completed.stdout.strip():
        try:
            loaded = json.loads(completed.stdout)
            if isinstance(loaded, dict):
                parsed = loaded
        except json.JSONDecodeError:
            parsed = None
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit {completed.returncode}"
        return {
            "attempted": True,
            "status": "failed",
            "command": cmd,
            "returncode": completed.returncode,
            "reason": detail,
            "triggered_by": reasons,
        }
    index_status = (
        parsed.get("index_status")
        if isinstance(parsed, dict) and isinstance(parsed.get("index_status"), dict)
        else {}
    )
    vector_status = (
        parsed.get("vector_status")
        if isinstance(parsed, dict) and isinstance(parsed.get("vector_status"), dict)
        else {}
    )
    return {
        "attempted": True,
        "status": "rebuilt",
        "command": cmd,
        "returncode": 0,
        "sqlite_fts": index_status.get("sqlite_fts"),
        "vector_status": vector_status.get("status") or index_status.get("vector_index"),
        "vector_reason": vector_status.get("reason"),
        "counts": parsed.get("counts") if isinstance(parsed, dict) else None,
        "triggered_by": reasons,
    }


def repository_preflight(
    targets: Iterable[dict[str, object]],
    accepted_baselines: dict[str, list[str]] | None = None,
    *,
    workspace_root: Path | None = None,
    config_root: str | Path | None = None,
) -> dict[str, object]:
    accepted_baselines = accepted_baselines or {}
    repositories = [
        inspect_repository_state(
            Path(str(target["path"])),
            source=str(target["source"]),
            metadata=target.get("metadata") if isinstance(target.get("metadata"), dict) else None,
            accepted_changes=accepted_baselines.get(str(target["path"])),
            allow_local_project=True,
        )
        for target in targets
    ]
    payload: dict[str, object] = {
        "status": "passed" if repositories and all(row["status"] == "clean" for row in repositories) else "blocked",
        "command": "git status --porcelain=v1 --untracked-files=all",
        "repositories": repositories,
    }
    if workspace_root is not None:
        payload["semantic_models"] = inspect_semantic_models(workspace_root, repositories)
        payload["knowledge_indexes"] = inspect_knowledge_indexes(workspace_root, config_root=config_root)
    return {"repository_preflight": payload}


def _load_baselines(path: str | None) -> dict[str, list[str]]:
    if not path:
        return {}
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise SystemExit(f"Accepted baseline file could not be read: {path}: {error}") from error
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise SystemExit(f"Accepted baseline must contain valid JSON: {path}: {error.msg}") from error
    if not isinstance(value, dict) or not all(isinstance(item, list) for item in value.values()):
        raise SystemExit("Accepted baseline must be a JSON object mapping repository paths to change lists.")
    return {str(Path(key).resolve()): [str(change) for change in changes] for key, changes in value.items()}


def cmd_repository_preflight(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    catalogs = _infrastructure.perspective_module()
    try:
        catalogs.resolve_workspace_catalog(root)
    except catalogs.InfrastructureError as exc:
        print(json.dumps({"repository_preflight": {"status": "blocked", "failure_code": exc.code,
                         "message": str(exc), "details": exc.details}}, ensure_ascii=False))
        raise SystemExit(1) from exc
    targets = resolve_target_repositories(
        root,
        task_files=((Path(path) if Path(path).is_absolute() else root / path).resolve() for path in args.task_file),
        referenced_files=(Path(path) for path in args.reference),
        repositories=(Path(path) for path in args.repository),
    )
    baselines = _load_baselines(args.accepted_baseline)
    bootstrap = _infrastructure.load_bootstrap()
    template = Path(bootstrap["work_bundle_root"]) / _infrastructure.AGENTS_TEMPLATE_PATH
    if not template.is_file():
        raise SystemExit("WB_REFERENCE_ASSET_MISSING")
    agents_sync = _infrastructure.sync_workspace_agents(root, template.read_text(encoding="utf-8"))
    config_root = getattr(args, "config_root", None)
    result = repository_preflight(targets, baselines, workspace_root=root, config_root=config_root)
    result["repository_preflight"]["agents_sync"] = agents_sync
    knowledge_indexes = result["repository_preflight"].get("knowledge_indexes")
    if isinstance(knowledge_indexes, dict):
        if knowledge_indexes.get("requires_rebuild"):
            rebuild_effect = _auto_rebuild_knowledge_indexes(
                root,
                config_root=config_root,
                triggered_by=list(knowledge_indexes.get("stale_reasons") or []),
            )
            refreshed = inspect_knowledge_indexes(root, config_root=config_root)
            refreshed["rebuild_effect"] = rebuild_effect
            result["repository_preflight"]["knowledge_indexes"] = refreshed
        else:
            knowledge_indexes["rebuild_effect"] = {
                "attempted": False,
                "status": "not-needed",
            }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
