"""Descriptive associations, not execution scope or acceptance authority."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


FIELDS = ("repository_ids", "related_artifacts", "products")
FAMILIES = frozenset({"outline-specification", "specification", "root-plan", "phase", "task", "task-plan"})


def retain_fields(existing: Mapping[str, Any] | None, supplied: Mapping[str, Any]) -> dict[str, Any]:
    """Omission preserves existing metadata; an explicit empty list clears it."""
    return {**{key: value for key, value in (existing or {}).items() if key in FIELDS}, **supplied}


def validate_repository_labels(root: Path, supplied: set[str], *, retained: set[str] = frozenset()) -> None:
    """Validate new descriptive member IDs; labels never grant source effects."""
    added = supplied - retained
    if not added:
        return
    from core import _infrastructure
    from artifact_store import _fail
    workspace = _infrastructure.load_workspace_metadata(root)
    known = {row["id"] for row in workspace["source_repositories"]}
    if added - known:
        _fail("Presentation repository ID is not a declared source member", code="presentation.repository")


def validate_write(catalog: Path, policy: Mapping[str, Any], anchors: Mapping[str, Path],
                   data: Mapping[str, Any], state: str, bindings: Mapping[str, str], path: Path) -> None:
    """Check supplied mechanical references before mutation; never require targets to exist."""
    if policy["name"] not in FAMILIES or not any(key in data for key in FIELDS):
        return
    import re
    from artifact_store import (ArtifactError, _fail, _safe_relative, canonical_artifact_path,
                                family_policy, load_catalog, read_artifact)

    for reference in data.get("related_artifacts", []):
        target = family_policy(load_catalog(catalog), reference["type"])
        namespace = set(target["locator"]["variables"]) - {"state", "id"}
        allowed = {item["name"] for item in target["relationships"]["bindings"]}
        supplied = reference.get("bindings", {})
        if (not namespace <= supplied.keys() or not supplied.keys() <= allowed
                or re.fullmatch(target["identity"]["pattern"], reference["id"]) is None):
            _fail("Related artifact requires its exact family identity and namespace", code="presentation.reference")
        canonical_artifact_path(target, anchors, identity=reference["id"],
                                state=target["lifecycle"]["states"][0], bindings=supplied)
    for product in data.get("products", []):
        value = product["path"]
        _safe_relative(value, label="Product path", reject_glob=True)
        if ":" in value or any(ord(character) < 32 for character in value):
            _fail("Product path is not a canonical repository-relative file", code="presentation.path")
    previous: Mapping[str, Any] = {}
    if path.is_file():
        try:
            previous = read_artifact(catalog, policy["name"], anchors,
                                     identity=data["id"], state=state, bindings=bindings)["data"]
        except (ArtifactError, FileNotFoundError):
            pass  # Malformed-target repair still validates the complete new payload.
    # Labels and product associations have distinct declarations. A retained
    # unavailable label cannot introduce a new product association for that ID.
    added = set(data.get("repository_ids", [])) - set(previous.get("repository_ids", []))
    added |= ({item["repository_id"] for item in data.get("products", [])}
              - {item["repository_id"] for item in previous.get("products", [])})
    validate_repository_labels(Path(anchors["workspace_root"]), added)
