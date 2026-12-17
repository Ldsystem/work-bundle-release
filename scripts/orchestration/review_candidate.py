#!/usr/bin/env python3
"""Freeze exact commit or worktree review candidate manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable


def _ec():
    import execution_context
    return execution_context


def build_implementation_review_candidate(
    *,
    source_root: Path,
    kind: str,
    changed_paths: Iterable[str],
    candidate_commit: str | None = None,
    base_commit: str | None = None,
) -> dict[str, Any]:
    """Freeze an exact commit or worktree manifest without requiring clean HEAD.

    This function validates identity and scope facts only. It does not judge the
    implementation, its tests, or its acceptability.

    Commit mode reads candidate_commit; worktree mode uses base_commit to admit
    deleted paths. The persisted target.base_commit contract carries that commit
    in either mode for supported active review records.
    """
    ec = _ec()
    root = source_root.expanduser().resolve()
    if kind not in {"commit", "worktree"}:
        raise SystemExit(f"Unsupported implementation candidate kind: {kind}")
    if kind == "commit":
        if candidate_commit is None or base_commit is not None:
            raise SystemExit("Commit candidate requires only candidate_commit")
        commit, label = candidate_commit, "candidate commit"
    else:
        if base_commit is None or candidate_commit is not None:
            raise SystemExit("Worktree candidate requires only base_commit")
        commit, label = base_commit, "base commit"
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise SystemExit(f"Implementation candidate requires a 40-character {label}")
    resolved = subprocess.run(
        ["git", "-C", str(root), "rev-parse", f"{commit}^{{commit}}"],
        capture_output=True, text=True, check=False,
    )
    if resolved.returncode or resolved.stdout.strip() != commit:
        raise SystemExit(f"Implementation candidate {label} is not a canonical Git commit")
    graph_policy = ec._codegraph_policy_module()
    normalized: list[str] = []
    for raw in changed_paths:
        path = Path(str(raw))
        if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
            raise SystemExit(f"Implementation candidate path is not canonical: {raw}")
        value = path.as_posix()
        if graph_policy.is_generated_graph_path(value):
            raise SystemExit(f'WB_REVIEW_GENERATED_CODEGRAPH_PATH: {value}')
        if value in normalized:
            raise SystemExit(f"Implementation candidate path is duplicated: {value}")
        normalized.append(value)
    manifest: list[dict[str, str]] = []
    reviewer_ws = ec._reviewer_workspace_module() if kind == "commit" else None
    for relative in sorted(normalized):
        if kind == "commit":
            assert reviewer_ws is not None
            try:
                entry_state, content = reviewer_ws.resolve_commit_path(
                    root, candidate_commit, relative
                )
            except reviewer_ws.ReviewerWorkspaceError as error:
                raise SystemExit(
                    f"Implementation candidate commit path is unavailable: {relative}"
                ) from error
            if entry_state == "present":
                assert content is not None
                entry = {
                    "path": relative,
                    "state": "present",
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            else:
                entry = {"path": relative, "state": "deleted"}
        else:
            worktree_path = root / relative
            path = worktree_path.resolve(strict=False)
            if root not in path.parents or worktree_path.is_symlink():
                raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
            if worktree_path.is_file():
                content = worktree_path.read_bytes()
                entry = {
                    "path": relative,
                    "state": "present",
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            elif worktree_path.exists():
                raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
            else:
                base_type = subprocess.run(
                    ["git", "-C", str(root), "cat-file", "-t", f"{base_commit}:{relative}"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if base_type.returncode or base_type.stdout.strip() != "blob":
                    raise SystemExit(f"Implementation candidate path is unavailable: {relative}")
                entry = {"path": relative, "state": "deleted"}
        manifest.append(entry)
    manifest_bytes = "".join(
        (
            f"present {item['sha256']}  {item['path']}\n"
            if item["state"] == "present"
            else f"deleted -  {item['path']}\n"
        )
        for item in manifest
    ).encode("utf-8")
    return {
        "kind": kind,
        "base_commit": commit,
        "manifest": manifest,
        "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }


def cmd_build_implementation_review_candidate(args: argparse.Namespace) -> None:
    from artifact_store import attach_safe_diagnostic

    source_root = Path(str(args.source_root)).expanduser().resolve()
    try:
        candidate = _ec().build_implementation_review_candidate(
            source_root=source_root,
            kind=str(args.kind),
            candidate_commit=args.candidate_commit,
            base_commit=args.base_commit,
            changed_paths=getattr(args, "changed_path", []),
        )
    except SystemExit as exc:
        if exc.code not in (None, 0):
            attach_safe_diagnostic(exc, "candidate.invalid")
        raise
    print(json.dumps(candidate, ensure_ascii=False, sort_keys=True))
