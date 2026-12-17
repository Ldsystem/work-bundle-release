"""Read-only structural doctor and active catalog query for the orchestration surface."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

from artifact_store import (
    CURRENT_CATALOG_PATH,
    _load_catalog_readonly,
    _scan_candidates,
    extract_index_field,
    family_policy,
    load_active_catalog_manifest,
    load_catalog,
    raise_safe_exit,
)
from core import _infrastructure, resolve_workspace_root


CATALOG = CURRENT_CATALOG_PATH
STAGE5_FAMILIES = (
    "executor-result",
    "implementation-review",
    "accepted-task-result",
    "final-workflow-review",
)
LOCATION_OWNED_FAMILIES = (
    "specification",
    "root-plan",
    "phase",
    "task",
    "task-plan",
)
TERMINAL_AGENDA_STATUSES = frozenset({"resolved", "dismissed"})
CURRENT_COMMANDS = {
    "amend-semantic-model",
    "amend-task",
    "append-sprint-entry",
    "archive-agenda",
    "archive-sprint",
    "archive-task-plan",
    "build-implementation-review-candidate",
    "build-task-brief",
    "catalog-info",
    "clear-sprint-history",
    "convert-flow-artifacts",
    "doctor",
    "execution-inventory",
    "finalize-outline",
    "finalize-reviewed-plan",
    "force-retire-task-binding",
    "get-agenda",
    "get-sprint",
    "git-status",
    "guide",
    "index-agendas",
    "index-executor-results",
    "index-outlines",
    "index-plans",
    "index-semantic-model",
    "index-specs",
    "index-sprints",
    "init",
    "list-accepted-task-results",
    "list-agendas",
    "list-executor-results",
    "list-final-workflow-reviews",
    "list-implementation-reviews",
    "list-outlines",
    "list-plans",
    "list-semantic-models",
    "list-specs",
    "list-sprint-entries",
    "list-sprints",
    "list-task-plans",
    "migrate-semantic-model",
    "migrate-task-plans",
    "migrate-watchpoints",
    "next-action-candidates",
    "plan-execution-status",
    "read-outline",
    "read-semantic-model",
    "read-spec-flow",
    "read-task-plan",
    "ready-wave",
    "related",
    "renew-task-execution-binding",
    "repository-preflight",
    "scaffold",
    "set-outline-status",
    "set-plan-status",
    "set-spec-status",
    "set-task-progress",
    "settle-lightweight-stage",
    "sprint-policy",
    "state",
    "transition-accepted-task-result",
    "transition-executor-result",
    "transition-implementation-review",
    "validate-plan",
    "write-accepted-task-result",
    "write-agenda",
    "write-doc",
    "write-executor-result",
    "write-final-workflow-review",
    "write-implementation-review",
    "write-outline",
    "write-phase",
    "write-plan",
    "write-semantic-model",
    "write-spec",
    "write-sprint",
    "write-task",
    "write-task-plan",
}


def cmd_catalog_info(_args: argparse.Namespace) -> None:
    """Emit read-only active catalog metadata and family summary from active-catalog.json."""
    manifest = load_active_catalog_manifest()
    catalog = _load_catalog_readonly(CATALOG)
    families = [
        {
            "name": family["name"],
            "schema_id": family["schema"]["id"],
            "schema_path": family["schema"]["path"],
            "representation": family["representation"],
            "anchor": family["anchor"],
            "locator_template": family["locator"]["template"],
            "read_variant_schemas": [
                variant["schema"]["id"] for variant in family.get("read_variants", [])
            ],
            "lifecycle_authority": family["lifecycle"]["authority"],
            "lifecycle_states": list(family["lifecycle"]["states"]),
            "index_path": (
                family["index"].get("path")
                if family.get("index", {}).get("policy") != "none"
                else None
            ),
        }
        for family in catalog.get("families", [])
    ]
    payload = {
        "catalog_id": manifest["catalog_id"],
        "active_catalog_path": manifest["active_catalog_path"],
        "manifest_schema_version": manifest["schema_version"],
        "schema_version": catalog["schema_version"],
        "families": families,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _resolve_workspace_for_doctor(args: argparse.Namespace) -> tuple[Path | None, str | None]:
    """Resolve optional workspace strictly read-only; fail closed on invalid explicit selectors."""
    explicit_workspace = getattr(args, "workspace_root", None)
    explicit_project = getattr(args, "project_root", None)
    explicit_config = getattr(args, "config_root", None)
    if explicit_workspace or explicit_project:
        try:
            return resolve_workspace_root(args), None
        except SystemExit as error:
            return None, f"invalid workspace selector: {error}"
    discovered = _infrastructure.find_workspace_root(Path.cwd())
    if discovered is None:
        return None, None
    try:
        context = _infrastructure.resolve_anchor_context(
            workspace_root=discovered,
            cwd=Path.cwd(),
            config_root=explicit_config,
        )
        return context.workspace_root, None
    except _infrastructure.InfrastructureError as error:
        if explicit_config is not None:
            return None, f"invalid workspace selector: {error.code}"
        try:
            _infrastructure.load_workspace_metadata(discovered)
            return discovered.resolve(), None
        except _infrastructure.InfrastructureError as meta_error:
            return None, f"invalid discovered workspace {discovered}: {meta_error.code}"


def _relative_display(workspace_root: Path, raw_path: str | Path) -> str:
    candidate = Path(raw_path)
    try:
        return candidate.resolve().relative_to(workspace_root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(raw_path)


def _check_index_parity(
    workspace_root: Path,
    catalog_path: Path,
    policy: dict[str, Any],
    anchors: dict[str, Path],
) -> tuple[dict[str, Any] | None, str | None]:
    """Compare on-disk index.jsonl rows against canonical files without writing anything."""
    index_policy = policy.get("index") or {}
    if index_policy.get("policy") == "none":
        return None, None
    family = str(policy["name"])
    index_rel = str(index_policy["path"])
    index_path = workspace_root / index_rel
    source_states = index_policy["source_states"]
    observations = _scan_candidates(
        catalog_path, policy, anchors, source_states, readonly=True, include_data=False,
    )
    valid_observations = [item for item in observations if "diagnostic" not in item]
    expected_rows = [
        item["index_row"]
        if item.get("index_row") is not None
        else {field: extract_index_field(item["data"], field) for field in index_policy["projection"]}
        for item in valid_observations
    ]
    if not observations and not index_path.exists() and not index_path.is_symlink():
        return None, None
    if index_path.is_symlink():
        finding = {
            "family": family,
            "path": index_rel,
            "code": "index.symlink",
        }
        return finding, f"index path is a symlink ({family}): {index_rel}"
    if not index_path.exists():
        finding = {
            "family": family,
            "path": index_rel,
            "code": "index.missing",
            "expected_count": len(expected_rows),
        }
        return (
            finding,
            f"missing index for {family}: {index_rel} ({len(observations)} artifact(s) on disk)",
        )
    try:
        raw_text = index_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        finding = {
            "family": family,
            "path": index_rel,
            "code": "index.unreadable",
            "error": str(error),
        }
        return finding, f"unreadable index for {family}: {index_rel}: {error}"
    actual_rows: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as error:
            finding = {
                "family": family,
                "path": index_rel,
                "code": "index.invalid-json",
                "line": line_no,
            }
            return finding, f"invalid JSON in {index_rel} line {line_no} ({family}): {error.msg}"
        if not isinstance(parsed, dict):
            finding = {
                "family": family,
                "path": index_rel,
                "code": "index.invalid-row",
                "line": line_no,
            }
            return finding, f"non-object row in {index_rel} line {line_no} ({family})"
        actual_rows.append(parsed)
    actual_counter = Counter(
        json.dumps(row, ensure_ascii=False, sort_keys=True) for row in actual_rows
    )
    expected_counter = Counter(
        json.dumps(row, ensure_ascii=False, sort_keys=True) for row in expected_rows
    )
    if actual_counter != expected_counter:
        missing_count = sum((expected_counter - actual_counter).values())
        extra_count = sum((actual_counter - expected_counter).values())
        finding = {
            "family": family,
            "path": index_rel,
            "code": "index.drift",
            "actual_count": len(actual_rows),
            "expected_count": len(expected_rows),
            "missing_count": missing_count,
            "extra_count": extra_count,
        }
        return (
            finding,
            f"index parity drift for {family} ({index_rel}): "
            f"actual={len(actual_rows)} expected={len(expected_rows)} "
            f"(missing={missing_count}, extra={extra_count})",
        )
    return None, None


def _find_empty_active_dirs(workspace_root: Path) -> list[str]:
    """Return empty directories strictly below .work-bundle/orchestration/**/active/."""
    orch_root = workspace_root / ".work-bundle" / "orchestration"
    if not orch_root.is_dir() or orch_root.is_symlink():
        return []
    empty_dirs: list[str] = []
    seen: set[Path] = set()
    for active_root in sorted(orch_root.rglob("active")):
        if not active_root.is_dir() or active_root.is_symlink():
            continue
        for candidate in sorted(active_root.rglob("*")):
            if candidate in seen or not candidate.is_dir() or candidate.is_symlink():
                continue
            seen.add(candidate)
            try:
                has_entries = any(candidate.iterdir())
            except OSError:
                continue
            if not has_entries:
                empty_dirs.append(candidate.relative_to(workspace_root).as_posix())
    return sorted(empty_dirs)


def _run_workspace_checks(
    workspace_root: Path,
    catalog_path: Path,
    catalog: dict[str, Any],
    args: argparse.Namespace,
) -> tuple[dict[str, Any], list[str]]:
    """Run strictly read-only workspace checks without mutating files or indexes."""
    anchors = {"workspace_root": workspace_root}
    active_schema_diagnostics: list[dict[str, Any]] = []
    index_parity: list[dict[str, Any]] = []
    terminal_active_agendas: list[dict[str, Any]] = []
    issues: list[str] = []
    seen_diag_keys: set[tuple[str, str]] = set()

    workspace_id: str | None = None
    try:
        workspace_id = str(_infrastructure.load_workspace_metadata(workspace_root)["workspace"]["id"])
    except (_infrastructure.InfrastructureError, KeyError, TypeError):
        workspace_id = None

    workspace_families = [
        policy for policy in catalog.get("families", []) if policy.get("anchor") == "workspace_root"
    ]
    for policy in workspace_families:
        family = str(policy["name"])
        active_states = [
            state for state in policy["lifecycle"]["states"] if state in {"active", "current"}
        ]
        if active_states:
            observations = _scan_candidates(catalog_path, policy, anchors, active_states, readonly=True)
            for item in observations:
                if "diagnostic" in item:
                    diag = dict(item["diagnostic"])
                    active_schema_diagnostics.append(diag)
                    key = (str(diag.get("path") or ""), str(diag.get("code") or ""))
                    seen_diag_keys.add(key)
                    rel_path = _relative_display(workspace_root, diag.get("path") or item["path"])
                    issues.append(
                        f"active artifact invalid ({family}, {diag.get('code', 'invalid')}): {rel_path}"
                    )
                    continue
                data = item["data"]
                if family == "semantic-model" and workspace_id is not None and data.get("workspace_id") != workspace_id:
                    diag = {
                        "code": "semantic.workspace",
                        "family": family,
                        "path": str(item["path"]),
                    }
                    active_schema_diagnostics.append(diag)
                    seen_diag_keys.add((str(item["path"]), "semantic.workspace"))
                    rel_path = _relative_display(workspace_root, item["path"])
                    issues.append(f"active semantic model belongs to another workspace: {rel_path}")
                if family == "agenda" and item["state"] == "active":
                    status = str(data.get("status") or "")
                    if status in TERMINAL_AGENDA_STATUSES:
                        rel_path = _relative_display(workspace_root, item["path"])
                        terminal_active_agendas.append({
                            "id": str(data["id"]),
                            "status": status,
                            "path": rel_path,
                        })
                        issues.append(
                            f"active agenda has terminal status '{status}' and should be archived: "
                            f"{data['id']} ({rel_path})"
                        )

        parity_finding, parity_message = _check_index_parity(
            workspace_root, catalog_path, policy, anchors
        )
        if parity_finding is not None and parity_message is not None:
            index_parity.append(parity_finding)
            issues.append(parity_message)

    from documents import canonical_graph

    graph = canonical_graph(args, root=workspace_root)
    graph_unresolved = list(graph.get("unresolved") or [])
    graph_diagnostics = list(graph.get("diagnostics") or [])

    for diag in graph_diagnostics:
        key = (str(diag.get("path") or ""), str(diag.get("code") or ""))
        if key in seen_diag_keys:
            continue
        seen_diag_keys.add(key)
        rel_path = _relative_display(workspace_root, diag.get("path") or "")
        issues.append(
            f"canonical graph diagnostic ({diag.get('family', 'unknown')}, "
            f"{diag.get('code', 'invalid')}): {rel_path}"
        )

    for item in graph_unresolved:
        src = _relative_display(workspace_root, item.get("source") or "")
        issues.append(
            f"unresolved canonical reference ({item.get('code', 'relationship.unresolved')}): "
            f"{src} -> {item.get('field', '')} ({item.get('target_family', '')}:{item.get('target_id', '')})"
        )

    empty_active_dirs = _find_empty_active_dirs(workspace_root)
    for rel_dir in empty_active_dirs:
        issues.append(f"empty directory under active orchestration tree: {rel_dir}")

    workspace_report = {
        "active_schema_diagnostics": active_schema_diagnostics,
        "index_parity": index_parity,
        "graph_unresolved": graph_unresolved,
        "graph_diagnostics": graph_diagnostics,
        "empty_active_dirs": empty_active_dirs,
        "terminal_active_agendas": terminal_active_agendas,
    }
    return workspace_report, issues


def cmd_doctor(args: argparse.Namespace) -> None:
    static_issues: list[str] = []
    root = Path(__file__).resolve().parents[2]
    catalog: dict[str, Any] | None = None
    catalog_id: str | None = None
    try:
        catalog = _load_catalog_readonly(CATALOG)
        catalog_id = str(catalog.get("catalog_id") or "")
        if CATALOG.resolve() == CURRENT_CATALOG_PATH.resolve():
            manifest = load_active_catalog_manifest()
            if manifest["catalog_id"] != catalog_id:
                static_issues.append(
                    f"active-catalog.json catalog_id mismatch: {manifest['catalog_id']} != {catalog_id}"
                )
        for family in ("agenda", "sprint"):
            policy = family_policy(catalog, family)
            if policy["representation"] != "yaml" or policy["anchor"] != "workspace_root":
                static_issues.append("planning family is not workspace-owned YAML: " + family)
        for family in STAGE5_FAMILIES:
            policy = family_policy(catalog, family)
            if policy["representation"] != "yaml" or policy["lifecycle"]["authority"] != "location":
                static_issues.append(f"current family policy is not schema/location owned: {family}")
        for family in LOCATION_OWNED_FAMILIES:
            policy = family_policy(catalog, family)
            if policy["lifecycle"]["authority"] != "location":
                static_issues.append(f"location family policy is not lifecycle/location owned: {family}")
        semantic_model = family_policy(catalog, "semantic-model")
        if semantic_model["representation"] != "yaml" or semantic_model["lifecycle"]["authority"] != "current":
            static_issues.append("semantic-model family policy is not yaml/current owned")
        outline = family_policy(catalog, "outline-specification")
        if outline["representation"] != "yaml" or outline["lifecycle"]["authority"] != "location":
            static_issues.append("outline family policy is not schema/location owned")
        from scaffolds import SUPPORTED_FAMILIES, reader_schemas

        for schema, (family, _command) in SUPPORTED_FAMILIES.items():
            if family_policy(catalog, family)["schema"]["id"] not in reader_schemas(schema):
                static_issues.append(f"scaffold schema does not match current family: {schema}")
    except (OSError, SystemExit) as error:
        static_issues.append(f"invalid current artifact-family catalog: {error}")

    from dispatcher import build_parser

    registered = {
        command
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
        for command in action.choices
    }
    missing = sorted(CURRENT_COMMANDS - registered)
    if missing:
        static_issues.append(f"missing current orchestration commands: {', '.join(missing)}")

    evals = root / "references/evals/orchestration/evals.json"
    try:
        cases = json.loads(evals.read_text(encoding="utf-8")).get("evals")
        if not isinstance(cases, list) or not cases:
            static_issues.append("orchestration evals do not contain current cases")
    except (OSError, json.JSONDecodeError) as error:
        static_issues.append(f"invalid orchestration evals: {error}")

    workspace_root, workspace_error = _resolve_workspace_for_doctor(args)
    workspace_checks: dict[str, Any] | None = None
    workspace_issues: list[str] = []
    if workspace_error is not None:
        workspace_issues.append(workspace_error)
    elif workspace_root is not None and catalog is not None:
        workspace_checks, workspace_issues = _run_workspace_checks(
            workspace_root, CATALOG, catalog, args
        )

    all_issues = [*static_issues, *workspace_issues]
    json_output = bool(getattr(args, "json_output", False))
    if json_output:
        report = {
            "status": "issues-found" if all_issues else "ok",
            "mode": "workspace" if (workspace_root is not None or workspace_error is not None) else "static-only",
            "workspace_root": str(workspace_root) if workspace_root is not None else None,
            "catalog_id": catalog_id,
            "static_issues": static_issues,
            "workspace_checks": workspace_checks,
            "issues": all_issues,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        if all_issues:
            raise_safe_exit(1, "doctor.issues-found")
        return

    if all_issues:
        for issue in all_issues:
            print(issue)
        raise_safe_exit(1, "doctor.issues-found")
    print("ok")
