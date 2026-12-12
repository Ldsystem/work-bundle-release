"""Read-only structural doctor for the current orchestration surface."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from artifact_store import family_policy, load_catalog


CATALOG = (
    Path(__file__).resolve().parents[2]
    / "references/assets/orchestration/contract/artifact-family-catalog-v16.yaml"
)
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
CURRENT_COMMANDS = {
    "amend-semantic-model",
    "amend-task",
    "append-sprint-entry",
    "archive-agenda",
    "archive-sprint",
    "archive-task-plan",
    "build-implementation-review-candidate",
    "build-task-brief",
    "clear-sprint-history",
    "convert-flow-artifacts",
    "doctor",
    "execution-inventory",
    "finalize-outline",
    "finalize-reviewed-plan",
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


def cmd_doctor(_args: argparse.Namespace) -> None:
    issues: list[str] = []
    root = Path(__file__).resolve().parents[2]
    try:
        catalog = load_catalog(CATALOG)
        for family in ("agenda", "sprint"):
            policy = family_policy(catalog, family)
            if policy["representation"] != "yaml" or policy["anchor"] != "workspace_root":
                issues.append("planning family is not workspace-owned YAML: " + family)
        for family in STAGE5_FAMILIES:
            policy = family_policy(catalog, family)
            if policy["representation"] != "yaml" or policy["lifecycle"]["authority"] != "location":
                issues.append(f"current family policy is not schema/location owned: {family}")
        for family in LOCATION_OWNED_FAMILIES:
            policy = family_policy(catalog, family)
            if policy["lifecycle"]["authority"] != "location":
                issues.append(f"location family policy is not lifecycle/location owned: {family}")
        semantic_model = family_policy(catalog, "semantic-model")
        if semantic_model["representation"] != "yaml" or semantic_model["lifecycle"]["authority"] != "current":
            issues.append("semantic-model family policy is not yaml/current owned")
        outline = family_policy(catalog, "outline-specification")
        if outline["representation"] != "yaml" or outline["lifecycle"]["authority"] != "location":
            issues.append("outline family policy is not schema/location owned")
        from scaffolds import SUPPORTED_FAMILIES, reader_schemas
        for schema, (family, _command) in SUPPORTED_FAMILIES.items():
            selected = (load_catalog(CATALOG.with_name("artifact-family-catalog-v9.yaml"))
                        if schema == "outline-specification-v1" else catalog)
            if family_policy(selected, family)["schema"]["id"] not in reader_schemas(schema):
                issues.append(f"scaffold schema does not match current family: {schema}")
    except (OSError, SystemExit) as error:
        issues.append(f"invalid current artifact-family catalog: {error}")

    from dispatcher import build_parser

    registered = {
        command
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
        for command in action.choices
    }
    missing = sorted(CURRENT_COMMANDS - registered)
    if missing:
        issues.append(f"missing current orchestration commands: {', '.join(missing)}")

    evals = root / "references/evals/orchestration/evals.json"
    try:
        cases = json.loads(evals.read_text(encoding="utf-8")).get("evals")
        if not isinstance(cases, list) or not cases:
            issues.append("orchestration evals do not contain current cases")
    except (OSError, json.JSONDecodeError) as error:
        issues.append(f"invalid orchestration evals: {error}")

    if issues:
        for issue in issues:
            print(issue)
        raise SystemExit(1)
    print("ok")
