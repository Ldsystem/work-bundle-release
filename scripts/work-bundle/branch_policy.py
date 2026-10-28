"""Shared branch policy; callers decide when a new mutation needs its guard.

Names and patterns are stripped of surrounding whitespace and one optional
``refs/heads/`` prefix. Matching preserves Git's case sensitivity. Globs use
``fnmatchcase`` against the entire normalized name: ``*`` (and ``**``) cross
slashes, ``?`` matches one character, and bracket classes are supported. No
substring search, remote lookup, or claim of complete hosting evidence occurs.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
import re
import subprocess
from typing import Any, Mapping, Sequence


CONVENTIONAL_PROTECTED_PATTERNS = (
    "main", "master", "trunk", "release", "releases", "stable", "support",
    "maintenance", "production", "prod", "staging", "gh-pages",
    "release/**", "releases/**", "stable/**", "support/**", "maintenance/**",
    "production/**", "prod/**", "staging/**", "release-*", "releases-*",
)


def _normalize_branch(branch: str) -> str:
    return branch.strip().removeprefix("refs/heads/")


class BranchPolicyError(RuntimeError):
    """Stable policy code and details for the public command owners."""

    def __init__(self, code: str, details: Mapping[str, Any]):
        super().__init__(code)
        self.code = code
        self.details = dict(details)


def working_branch_candidate(workspace_slug: str, repository_id: str) -> str:
    """Join abbreviations as ``workspace-repository`` for new registrations.

    Each abbreviation uses ASCII alphanumeric tokens: up to twelve initials
    for multiple tokens, or the first three characters of a single token.
    Empty token sets fall back to ``ws``/``repo``. Callers still run the guard
    with their supplied policy; agents own whether the candidate is suitable.
    This function never reads or replaces an existing repository declaration.
    """
    def abbreviation(value: str, fallback: str) -> str:
        tokens = re.findall(r"[a-z0-9]+", value.lower())
        if not tokens:
            return fallback
        return "".join(token[0] for token in tokens)[:12] if len(tokens) > 1 else tokens[0][:3]

    return f"{abbreviation(workspace_slug, 'ws')}-{abbreviation(repository_id, 'repo')}"


def protected_branch_match(
    branch: str, *, release_branch: str, protected_patterns: Sequence[str] = ()
) -> str | None:
    """Return the first conventional, exact release, or caller pattern match.

    Reasons are normalized literals/patterns. Conventional inventory order is
    stable; caller additions retain their supplied order. The declared release
    is compared literally, even if a malformed declaration contains glob syntax.
    """
    normalized = _normalize_branch(branch)
    for pattern in CONVENTIONAL_PROTECTED_PATTERNS:
        if fnmatchcase(normalized, pattern):
            return pattern
    release = _normalize_branch(release_branch)
    if release and normalized == release:
        return release
    for supplied in protected_patterns:
        pattern = _normalize_branch(supplied)
        if pattern and fnmatchcase(normalized, pattern):
            return pattern
    return None


def require_nonprotected_working_branch(
    branch: str, *, release_branch: str, protected_patterns: Sequence[str] = ()
) -> str:
    """Validate a concrete branch with Git, then refuse protected mutations.

    Only this read-only Git command runs; the caller performs subsequent effects.
    Git's context-dependent ``@{-n}`` shorthand is not a concrete policy name.
    """
    normalized = _normalize_branch(branch)
    try:
        result = subprocess.run(
            ["git", "check-ref-format", "--branch", normalized],
            capture_output=True, text=True, check=False,
        )
    except ValueError:
        # Embedded NUL cannot be passed to Git's argv at all.
        raise BranchPolicyError("WB_BRANCH_NAME_INVALID", {"branch": normalized}) from None
    if result.returncode != 0 or result.stdout.strip() != normalized:
        raise BranchPolicyError("WB_BRANCH_NAME_INVALID", {"branch": normalized})
    matched = protected_branch_match(
        normalized, release_branch=release_branch, protected_patterns=protected_patterns
    )
    if matched is not None:
        raise BranchPolicyError(
            "WB_WORKING_BRANCH_PROTECTED", {"branch": normalized, "matched_pattern": matched}
        )
    return normalized


def resolve_branch_policy(
    repository: Mapping[str, Any], *, remote_default_branch: str | None = None
) -> dict[str, Any]:
    """Resolve validated metadata without rejecting a legacy working branch.

    The versioned extension wins over an observed remote default. Without either,
    an existing ``master`` declaration establishes that release fallback;
    otherwise the local-only fallback is ``main``. Missing remote evidence stays
    missing: this helper neither queries hosting nor infers that a ref is safe.
    """
    working = _normalize_branch(repository["default_branch"])
    extension = repository.get("branch_policy", {})
    if not isinstance(extension, Mapping) or extension.get("schema_version") != 1:
        extension = {}  # Historical descriptive metadata supplies no branch authority.
    release = extension.get("release_branch") or remote_default_branch
    if not release:
        release = "master" if working == "master" else "main"
    return {
        "working_branch": working,
        "release_branch": _normalize_branch(release),
        "protected_patterns": list(extension.get("protected_patterns", ())),
    }
