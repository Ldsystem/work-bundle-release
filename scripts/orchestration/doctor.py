"""Read-only structural doctor for the current orchestration surface."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from artifact_store import family_policy, load_catalog


CATALOG = (
    Path(__file__).resolve().parents[2]
    / "references/assets/orchestration/contract/artifact-family-catalog-v7.yaml"
)
STAGE5_FAMILIES = (
    "executor-result",
    "implementation-review",
    "accepted-task-result",
    "final-workflow-review",
)
CURRENT_COMMANDS = {
    "write-executor-result", "list-executor-results", "transition-executor-result",
    "index-executor-results", "build-implementation-review-candidate",
    "write-implementation-review", "list-implementation-reviews",
    "write-accepted-task-result", "list-accepted-task-results",
    "write-final-workflow-review", "list-final-workflow-reviews",
    "finalize-reviewed-plan",
}


def cmd_doctor(_args: argparse.Namespace) -> None:
    issues: list[str] = []
    root = Path(__file__).resolve().parents[2]
    try:
        catalog = load_catalog(CATALOG)
        for family in STAGE5_FAMILIES:
            policy = family_policy(catalog, family)
            if policy["representation"] != "yaml" or policy["lifecycle"]["authority"] != "location":
                issues.append(f"current family policy is not schema/location owned: {family}")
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
