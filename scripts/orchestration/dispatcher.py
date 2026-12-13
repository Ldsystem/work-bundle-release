#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib
from pathlib import Path
from core import _infrastructure
from invocation_observation import ObservedArgumentParser, observation_active, report_workspace
import script_guide
from doctor import cmd_catalog_info, cmd_doctor
from execution_context import (
    cmd_build_implementation_review_candidate,
    cmd_build_task_brief,
    cmd_renew_task_execution_binding,
)
from handoffs import (
    cmd_index_executor_results,
    cmd_list_executor_results,
    cmd_transition_executor_result,
    cmd_write_executor_result,
)
from init import cmd_init
from review_runtime import (
    cmd_list_accepted_task_results,
    cmd_list_final_workflow_reviews,
    cmd_list_implementation_reviews,
    cmd_transition_accepted_task_result,
    cmd_transition_implementation_review,
    cmd_write_accepted_task_result,
    cmd_write_final_workflow_review,
    cmd_write_implementation_review,
)
from repository_preflight import cmd_repository_preflight


def _lazy_command(module_name: str, function_name: str):
    """Keep unrelated lifecycle modules outside the selected command graph."""

    def invoke(args: argparse.Namespace) -> None:
        function = getattr(importlib.import_module(module_name), function_name)
        function(args)

    return invoke


cmd_write_spec = _lazy_command("specs", "cmd_write_spec")
cmd_list_specs = _lazy_command("specs", "cmd_list_specs")
cmd_set_spec_status = _lazy_command("specs", "cmd_set_spec_status")
cmd_index_specs = _lazy_command("specs", "cmd_index_specs")
cmd_write_plan = _lazy_command("plans", "cmd_write_plan")
cmd_list_plans = _lazy_command("plans", "cmd_list_plans")
cmd_set_plan_status = _lazy_command("plans", "cmd_set_plan_status")
cmd_index_plans = _lazy_command("plans", "cmd_index_plans")
cmd_write_phase = _lazy_command("plans", "cmd_write_phase")
cmd_write_task = _lazy_command("plans", "cmd_write_task")
cmd_amend_task = _lazy_command("plans", "cmd_amend_task")
cmd_validate_plan = _lazy_command("plans", "cmd_validate_plan")
cmd_ready_wave = _lazy_command("plans", "cmd_ready_wave")
cmd_finalize_reviewed_plan = _lazy_command("plans", "cmd_finalize_reviewed_plan")
cmd_archive_task_plan = _lazy_command("task_plans", "cmd_archive_task_plan")
cmd_git_status = _lazy_command("documents", "cmd_git_status")
cmd_next_action_candidates = _lazy_command("documents", "cmd_next_action_candidates")
cmd_related = _lazy_command("documents", "cmd_related")
cmd_state = _lazy_command("documents", "cmd_state")
cmd_write_doc = _lazy_command("documents", "cmd_write_doc")
cmd_scaffold = _lazy_command("scaffolds", "cmd_scaffold")
cmd_write_outline = _lazy_command("outlines", "cmd_write_outline")
cmd_read_outline = _lazy_command("outlines", "cmd_read_outline")
cmd_list_outlines = _lazy_command("outlines", "cmd_list_outlines")
cmd_set_outline_status = _lazy_command("outlines", "cmd_set_outline_status")
cmd_index_outlines = _lazy_command("outlines", "cmd_index_outlines")
cmd_finalize_outline = _lazy_command("outlines", "cmd_finalize_outline")
cmd_settle_lightweight_stage = _lazy_command("outlines", "cmd_settle_lightweight_stage")
cmd_write_semantic_model = _lazy_command("semantic_models", "cmd_write_semantic_model")
cmd_list_semantic_models = _lazy_command("semantic_models", "cmd_list_semantic_models")
cmd_read_semantic_model = _lazy_command("semantic_projection", "cmd_read_semantic_model")
cmd_read_spec_flow = _lazy_command("semantic_projection", "cmd_read_spec_flow")
cmd_force_retire_task_binding = _lazy_command("execution_bindings", "cmd_force_retire_task_binding")



def build_parser() -> argparse.ArgumentParser:
    parser = ObservedArgumentParser(
        prog="orch.py",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=script_guide.render_help_epilog("orch"),
    )
    parser.guide_surface = "orch"
    parser.add_argument("--project-root")
    parser.add_argument("--workspace-root")
    parser.add_argument("--config-root", help="Explicit WorkBundle configuration root; defaults to ~/.work-bundle")
    parent = ObservedArgumentParser(add_help=False)
    parent.add_argument("--project-root", default=argparse.SUPPRESS)
    parent.add_argument("--workspace-root", default=argparse.SUPPRESS)
    parent.add_argument("--config-root", default=argparse.SUPPRESS)
    parent.add_argument("--workspace-id", observation_safe=True)
    parent.add_argument("--execution-id", observation_safe=True)
    parent.add_argument("--repository-id", observation_safe=True)
    parent.add_argument("--execution-runtime-root")
    sub = parser.add_subparsers(dest="command", required=True)
    guide = sub.add_parser("guide", help="Browse categorized orchestration CLI commands and contract ASTs")
    script_guide.add_guide_arguments(guide, "orch")
    guide.set_defaults(func=lambda a, p=parser: script_guide.run_guide("orch", a.target, fmt=a.format, all_surfaces=bool(getattr(a, "all_surfaces", False)), active_parser=p))
    model_write = sub.add_parser("write-semantic-model", parents=[parent])
    model_write.add_argument("--content-file", required=True)
    model_write.add_argument("--id", observation_safe=True)
    model_write.set_defaults(func=cmd_write_semantic_model)
    sub.add_parser("list-semantic-models", parents=[parent]).set_defaults(func=cmd_list_semantic_models)
    amendment = sub.add_parser("amend-semantic-model", parents=[parent])
    amendment.add_argument("--id", required=True, observation_safe=True)
    amendment.add_argument("--content-file", required=True)
    amendment.add_argument("--expected-digest", required=True)
    amendment.set_defaults(func=_lazy_command("semantic_commands", "cmd_amend_semantic_model"))
    migration = sub.add_parser("migrate-semantic-model", parents=[parent])
    migration.add_argument("--id", required=True, observation_safe=True)
    migration.add_argument("--expected-digest")
    migration_mode = migration.add_mutually_exclusive_group(required=True)
    migration_mode.add_argument("--dry-run", action="store_true")
    migration_mode.add_argument("--apply", action="store_true")
    migration.set_defaults(func=_lazy_command("semantic_commands", "cmd_migrate_semantic_model"))
    graph_index = sub.add_parser("index-semantic-model", parents=[parent])
    graph_index.add_argument("--id", required=True, observation_safe=True)
    graph_index.add_argument("--rebuild", action="store_true")
    graph_index.set_defaults(func=_lazy_command("semantic_commands", "cmd_index_semantic_model"))
    for command, function in (("read-semantic-model", cmd_read_semantic_model), ("read-spec-flow", cmd_read_spec_flow)):
        flow_read = sub.add_parser(command, parents=[parent])
        flow_read.add_argument("--id", observation_safe=True, required=True, help="Canonical semantic model or specification ID")
        flow_read.add_argument("--scope", choices=["roots", "children", "neighbors", "detail", "subtree"] + (["task-links", "resolve-link", "node-view"] if command == "read-spec-flow" else []), default="roots", help="Projection operation scope (use --scope, not --operation)")
        flow_read.add_argument("--node-id", observation_safe=True, help="Required for all scopes except roots; forbidden for roots")
        flow_read.add_argument("--depth", type=int, help="Subtree traversal depth (0..64; subtree scope only)")
        flow_read.add_argument("--limit", type=int)
        flow_read.add_argument("--cursor")
        flow_read.add_argument("--max-nodes", type=int, default=128)
        flow_read.add_argument("--max-relations", type=int, default=128)
        flow_read.add_argument("--max-bytes", type=int, default=65536)
        flow_read.add_argument("--link-mode", choices=["direct", "descendant"], default="direct")
        flow_read.add_argument("--link-id", help="Required only for --scope resolve-link")
        if command == "read-spec-flow":
            flow_read.add_argument("--view", choices=["business", "implementation"], help="Required for all scopes except --scope node-view")
        flow_read.set_defaults(func=function)
    conversion = sub.add_parser("convert-flow-artifacts", parents=[parent], help="Convert explicitly selected records using agent-authored semantic mappings")
    conversion.add_argument("--input-file", required=True)
    conversion_mode = conversion.add_mutually_exclusive_group(required=True)
    conversion_mode.add_argument("--dry-run", action="store_true")
    conversion_mode.add_argument("--apply", action="store_true")
    conversion.set_defaults(func=_lazy_command("flow_migration", "cmd_convert_flow_artifacts"))
    task_plan_write = sub.add_parser("write-task-plan", parents=[parent], help="Write or repair one retained lightweight plan")
    task_plan_write.add_argument("--id", observation_safe=True)
    task_plan_write.add_argument("--title", required=True)
    task_plan_write.add_argument("--source-spec-id", observation_safe=True)
    task_plan_write.add_argument("--status", choices=("draft", "active", "completed", "stopped", "superseded"), default="draft")
    task_plan_write.add_argument("--content-file", required=True)
    task_plan_write.set_defaults(func=_lazy_command("task_plans", "cmd_write_task_plan"))
    task_plan_read = sub.add_parser("read-task-plan", parents=[parent], help="Read one exact lightweight plan across lifecycle locations")
    task_plan_read.add_argument("--id", required=True, observation_safe=True)
    task_plan_read.set_defaults(func=_lazy_command("task_plans", "cmd_read_task_plan"))
    task_plan_list = sub.add_parser("list-task-plans", parents=[parent], help="List canonical lightweight plans")
    task_plan_list.add_argument("--status", choices=("draft", "active", "completed", "stopped", "superseded"))
    task_plan_list.add_argument("--state", choices=("active", "archived"))
    task_plan_list.set_defaults(func=_lazy_command("task_plans", "cmd_list_task_plans"))
    task_plan_migration = sub.add_parser("migrate-task-plans", parents=[parent], help="Observe or apply one caller-classified registered-fleet task-plan batch")
    task_plan_migration.add_argument("--all-registered", action="store_true", required=True)
    task_plan_migration.add_argument("--input-file")
    task_plan_mode = task_plan_migration.add_mutually_exclusive_group(required=True)
    task_plan_mode.add_argument("--dry-run", action="store_true")
    task_plan_mode.add_argument("--apply", action="store_true")
    task_plan_migration.set_defaults(func=_lazy_command("task_plan_migration", "cmd_migrate_task_plans"))
    inventory = sub.add_parser("execution-inventory", parents=[parent], help="Observe selected native execution records without changing workspace state")
    inventory.add_argument("--detail", choices=("summary", "owners"), default="summary")
    inventory.add_argument("--response-version", type=int, choices=(1, 2), default=1)
    inventory.set_defaults(func=_lazy_command("execution_inventory", "cmd_execution_inventory"))
    plan_status = sub.add_parser("plan-execution-status", parents=[parent], help="Observe bounded plan and task lifecycle/execution status without mutating workspace state")
    plan_status.add_argument("--plan-id", observation_safe=True)
    plan_status.add_argument("--state", choices=("active", "archived"))
    plan_status.set_defaults(func=_lazy_command("execution_status", "cmd_plan_execution_status"))
    task_progress = sub.add_parser("set-task-progress", parents=[parent], help="Record advisory runtime task progress (in-progress, completed, blocked, planned) without mutating canonical task files")
    task_progress.add_argument("--plan-id", required=True, observation_safe=True)
    task_progress.add_argument("--task-id", required=True, observation_safe=True)
    task_progress.add_argument("--state", required=True, choices=("planned", "in-progress", "in_progress", "completed", "blocked"), observation_safe=True)
    task_progress.add_argument("--owner")
    task_progress.add_argument("--note")
    task_progress.set_defaults(func=_lazy_command("execution_status", "cmd_set_task_progress"))
    sub.add_parser("sprint-policy", parents=[parent], help="Read effective optional sprint availability without opening history").set_defaults(
        func=_lazy_command("planning", "cmd_sprint_policy"))
    append_entry = sub.add_parser("append-sprint-entry", parents=[parent], help="Append one explicitly supplied sprint-history annotation")
    append_entry.add_argument("--content-file", required=True)
    append_entry.set_defaults(func=_lazy_command("sprint_history", "cmd_append_sprint_entry"))
    list_entries = sub.add_parser("list-sprint-entries", parents=[parent], help="Read bounded retained sprint history")
    list_entries.add_argument("--sprint-id", observation_safe=True)
    list_entries.add_argument("--target-file")
    list_entries.add_argument("--limit", type=int, default=100)
    list_entries.add_argument("--cursor")
    list_entries.set_defaults(func=_lazy_command("sprint_history", "cmd_list_sprint_entries"))
    clear_history = sub.add_parser("clear-sprint-history", parents=[parent], help="Preview or explicitly clear selected disposable history")
    history_selection = clear_history.add_mutually_exclusive_group(required=True)
    history_selection.add_argument("--sprint-id")
    history_selection.add_argument("--target-file")
    history_selection.add_argument("--workspace", action="store_true")
    history_mode = clear_history.add_mutually_exclusive_group()
    history_mode.add_argument("--apply", action="store_true")
    history_mode.add_argument("--dry-run", action="store_true")
    clear_history.set_defaults(func=_lazy_command("sprint_history", "cmd_clear_sprint_history"))
    migrate_watchpoints = sub.add_parser("migrate-watchpoints", parents=[parent],
                                        help="Preview or apply one explicitly selected watchpoint-to-agenda transfer")
    migrate_watchpoints.add_argument("--request-file", required=True)
    transfer_mode = migrate_watchpoints.add_mutually_exclusive_group()
    transfer_mode.add_argument("--apply", action="store_true")
    transfer_mode.add_argument("--dry-run", action="store_true")
    migrate_watchpoints.set_defaults(func=_lazy_command("planning_migration", "cmd_migrate_watchpoints"))
    for family in ("agenda", "sprint"):
        for operation, handler in (("write", "cmd_write"), ("get", "cmd_get"), ("list", "cmd_list"),
                                   ("archive", "cmd_archive"), ("index", "cmd_index")):
            command = operation + "-" + family + ("s" if operation in {"list", "index"} else "")
            planning = sub.add_parser(command, parents=[parent], help="Optional planning record " + operation)
            planning.set_defaults(func=_lazy_command("planning", handler), planning_family=family)
            if operation in {"write", "get", "archive"}:
                planning.add_argument("--id", required=operation != "write", observation_safe=True)
            if operation in {"write", "archive"}:
                planning.add_argument("--expected-digest", required=operation == "archive")
            if operation == "write":
                planning.add_argument("--content-file", required=True)
            if operation == "list":
                planning.add_argument("--state", choices=["active", "archived"])
                for field in ("status", "kind", "tag", "member-id"):
                    planning.add_argument("--" + field)
                planning.add_argument("--offset", type=int, default=0)
                planning.add_argument("--limit", type=int, default=100)
    from scaffolds import SUPPORTED_FAMILIES
    scaffold = sub.add_parser("scaffold", parents=[parent], help="Print current semantic input and canonical review authority identities without writes")
    scaffold.add_argument("--family", choices=tuple(SUPPORTED_FAMILIES), required=True)
    for option in ("id", "title", "purpose", "component", "version", "status", "outline-id", "stage-id", "source-spec-id", "plan-id", "phase-id", "task-id", "source-root"):
        scaffold.add_argument("--" + option, observation_safe=option.endswith("-id") or option == "id")
    scaffold.add_argument("--source-id", observation_safe=True, action="append", default=[])
    scaffold.add_argument("--source-node-id", observation_safe=True, action="append", default=[])
    scaffold.set_defaults(func=cmd_scaffold)
    sub.add_parser("init", parents=[parent]).set_defaults(func=cmd_init)
    sub.add_parser(
        "catalog-info",
        parents=[parent],
        help="Emit active orchestration catalog pointer, schema version, and family summary",
    ).set_defaults(func=cmd_catalog_info)
    doctor_cmd = sub.add_parser(
        "doctor",
        parents=[parent],
        help="Run read-only static toolkit and optional workspace orchestration diagnostics",
    )
    doctor_cmd.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit structured JSON diagnostic report",
    )
    doctor_cmd.set_defaults(func=cmd_doctor)
    sub.add_parser("state", parents=[parent]).set_defaults(func=cmd_state)
    sub.add_parser("next-action-candidates", parents=[parent]).set_defaults(func=cmd_next_action_candidates)
    sub.add_parser("git-status", parents=[parent]).set_defaults(func=cmd_git_status)
    repository_preflight = sub.add_parser("repository-preflight", parents=[parent])
    repository_preflight.add_argument("--task-file", action="append", default=[])
    repository_preflight.add_argument("--reference", action="append", default=[])
    repository_preflight.add_argument("--repository", action="append", default=[])
    repository_preflight.add_argument(
        "--accepted-baseline",
        help="JSON file containing accepted repository baselines that reconcile observed branch or commit drift",
    )
    repository_preflight.set_defaults(func=cmd_repository_preflight)
    task_brief = sub.add_parser("build-task-brief", parents=[parent])
    task_brief.add_argument("--task", help="Path to canonical .task.yaml file (or pass --plan-id and --task-id)")
    task_brief.add_argument("--plan-id", observation_safe=True, help="Canonical plan ID (paired with --task-id when --task is omitted)")
    task_brief.add_argument("--task-id", observation_safe=True, help="Canonical task ID (paired with --plan-id when --task is omitted)")
    task_brief.set_defaults(func=cmd_build_task_brief)
    renewal = sub.add_parser("renew-task-execution-binding", parents=[parent])
    for option in ("plan-id", "task-id", "prior-execution-id", "prior-ownership-transition-id"):
        renewal.add_argument("--" + option, required=True, observation_safe=True)
    renewal.add_argument("--controller-authorized", action="store_true")
    renewal.add_argument("--write-scope", action="append", required=True)
    renewal.add_argument("--forbidden-scope", action="append", default=[])
    renewal.set_defaults(func=cmd_renew_task_execution_binding)
    force_retire = sub.add_parser(
        "force-retire-task-binding",
        parents=[parent],
        help="Controller-authorized force-retire of a crashed task execution binding",
    )
    force_retire.add_argument("--plan-id", required=True, observation_safe=True)
    force_retire.add_argument("--task-id", required=True, observation_safe=True)
    force_retire.add_argument("--controller-authorized", action="store_true")
    force_retire.add_argument("--reason", required=True)
    force_retire.add_argument(
        "--owner",
        "--controller-owner",
        dest="controller_owner",
        default="controller",
        help="Controller owner identifier recorded in ownership history (default: controller)",
    )
    force_retire.set_defaults(func=cmd_force_retire_task_binding)
    related = sub.add_parser("related", parents=[parent], help="Read exact canonical artifact relationships, lifecycle and unresolved references")
    related.add_argument("--id", observation_safe=True, required=True)
    related.add_argument("--family", choices=("agenda", "sprint", "outline-specification", "specification", "root-plan", "task-plan", "phase", "task", "executor-result", "implementation-review", "accepted-task-result", "final-workflow-review"))
    related.add_argument("--plan-id", observation_safe=True)
    related.add_argument("--phase-id", observation_safe=True)
    related.set_defaults(func=cmd_related)
    write_doc = sub.add_parser("write-doc", parents=[parent])
    write_doc.add_argument("--title", required=True)
    write_doc.add_argument("--content-file", required=True)
    write_doc.set_defaults(func=cmd_write_doc)
    write_outline = sub.add_parser("write-outline", parents=[parent])
    for flag in ("id", "title", "purpose", "content-file"):
        write_outline.add_argument("--" + flag, required=True, observation_safe=flag == "id")
    write_outline.add_argument("--status", default="draft")
    write_outline.set_defaults(func=cmd_write_outline)
    list_outlines = sub.add_parser("list-outlines", parents=[parent])
    list_outlines.add_argument("--status")
    list_outlines.set_defaults(func=cmd_list_outlines)
    read_outline = sub.add_parser("read-outline", parents=[parent])
    read_outline.add_argument("--id", observation_safe=True, required=True)
    read_outline.set_defaults(func=cmd_read_outline)
    set_outline = sub.add_parser("set-outline-status", parents=[parent])
    set_outline.add_argument("--id", observation_safe=True, required=True)
    set_outline.add_argument("--status", required=True)
    set_outline.set_defaults(func=cmd_set_outline_status)
    sub.add_parser("index-outlines", parents=[parent]).set_defaults(func=cmd_index_outlines)
    light_settlement = sub.add_parser("settle-lightweight-stage", parents=[parent], help="Record the supplied lightweight stage outcome in its outline row")
    for flag in ("outline-id", "stage-id", "content-file"):
        light_settlement.add_argument("--" + flag, required=True, observation_safe=flag != "content-file")
    light_settlement.set_defaults(func=cmd_settle_lightweight_stage)
    write_spec = sub.add_parser("write-spec", parents=[parent])
    write_spec.add_argument("--title", required=True)
    write_spec.add_argument("--purpose", required=True)
    write_spec.add_argument("--component", required=True)
    write_spec.add_argument("--version", default="1")
    write_spec.add_argument("--content-file", required=True)
    write_spec.add_argument("--status", default="draft")
    write_spec.add_argument("--id", observation_safe=True)
    write_spec.set_defaults(func=cmd_write_spec)
    list_specs = sub.add_parser("list-specs", parents=[parent])
    list_specs.add_argument("--status")
    list_specs.set_defaults(func=cmd_list_specs)
    set_spec = sub.add_parser("set-spec-status", parents=[parent])
    set_spec.add_argument("--id", observation_safe=True, required=True)
    set_spec.add_argument("--status", required=True)
    set_spec.set_defaults(func=cmd_set_spec_status)
    sub.add_parser("index-specs", parents=[parent]).set_defaults(func=cmd_index_specs)
    write_plan = sub.add_parser("write-plan", parents=[parent])
    write_plan.add_argument("--title", required=True)
    write_plan.add_argument("--purpose", required=True)
    write_plan.add_argument("--component", required=True)
    write_plan.add_argument("--version", default="1")
    write_plan.add_argument("--content-file", required=True)
    write_plan.add_argument("--status", default="draft")
    write_plan.add_argument("--id", observation_safe=True)
    write_plan.add_argument("--source-spec-id", observation_safe=True, required=True)
    write_plan.add_argument("--filename")
    write_plan.set_defaults(func=cmd_write_plan)
    list_plans = sub.add_parser("list-plans", parents=[parent])
    list_plans.add_argument("--status")
    list_plans.add_argument("--kind", choices=["plan", "phase", "task"])
    list_plans.set_defaults(func=cmd_list_plans)
    set_plan = sub.add_parser("set-plan-status", parents=[parent], help="Set qualification, or archive an explicitly superseded standalone plan and all its evidence")
    set_plan.add_argument("--id", observation_safe=True, required=True)
    set_plan.add_argument("--status", required=True)
    set_plan.add_argument("--kind", choices=["plan", "phase", "task"])
    set_plan.add_argument("--plan-id", observation_safe=True)
    set_plan.set_defaults(func=cmd_set_plan_status)
    sub.add_parser("index-plans", parents=[parent]).set_defaults(func=cmd_index_plans)
    write_phase = sub.add_parser("write-phase", parents=[parent])
    write_phase.add_argument("--plan-id", observation_safe=True, required=True)
    write_phase.add_argument("--phase-id", observation_safe=True, required=True)
    write_phase.add_argument("--title", required=True)
    write_phase.add_argument("--content-file", required=True)
    write_phase.add_argument("--status", default="planned")
    write_phase.set_defaults(func=cmd_write_phase)
    write_task = sub.add_parser("write-task", parents=[parent])
    write_task.add_argument("--plan-id", observation_safe=True, required=True)
    write_task.add_argument("--phase-id", observation_safe=True, required=True)
    write_task.add_argument("--task-id", observation_safe=True, required=True)
    write_task.add_argument("--title", required=True)
    write_task.add_argument("--content-file", required=True)
    write_task.add_argument("--status", default="planned")
    write_task.set_defaults(func=cmd_write_task)
    amend_task = sub.add_parser("amend-task", parents=[parent])
    amend_task.add_argument("--plan-id", observation_safe=True, required=True)
    amend_task.add_argument("--phase-id", observation_safe=True, required=True)
    amend_task.add_argument("--task-id", observation_safe=True, required=True)
    amend_task.add_argument("--title", required=True)
    amend_task.add_argument("--content-file", required=True)
    amend_task.add_argument("--status", default="planned")
    amend_task.set_defaults(func=cmd_amend_task)
    validate_plan_cmd = sub.add_parser("validate-plan", parents=[parent], help="Run read-only static admission and advisory diagnostics on a draft or verified plan")
    validate_plan_cmd.add_argument("--plan-id", observation_safe=True, required=True)
    validate_plan_cmd.set_defaults(func=cmd_validate_plan)
    ready_wave_cmd = sub.add_parser("ready-wave", parents=[parent], help="Emit advisory scheduling observations for ready, blocked, accepted, and write-overlapping tasks")
    ready_wave_cmd.add_argument("--plan-id", observation_safe=True, required=True)
    ready_wave_cmd.set_defaults(func=cmd_ready_wave)
    write_result = sub.add_parser("write-executor-result", parents=[parent])
    for flag in ("id", "plan-id", "task-id", "content-file"):
        write_result.add_argument(f"--{flag}", observation_safe=flag != "content-file", required=True, **(
            {"help": "Artifact ID: result-[a-z0-9][a-z0-9-]*"} if flag == "id" else {}
        ))
    write_result.add_argument("--phase-id", observation_safe=True)
    write_result.set_defaults(func=cmd_write_executor_result)
    list_results = sub.add_parser("list-executor-results", parents=[parent])
    list_results.add_argument("--plan-id", observation_safe=True)
    list_results.add_argument("--task-id", observation_safe=True)
    list_results.set_defaults(func=cmd_list_executor_results)
    transition_result = sub.add_parser("transition-executor-result", parents=[parent])
    for flag in ("id", "plan-id", "task-id", "current-state", "target-state"):
        transition_result.add_argument(f"--{flag}", observation_safe=flag in {"id", "plan-id", "task-id"}, required=True)
    transition_result.set_defaults(func=cmd_transition_executor_result)
    sub.add_parser("index-executor-results", parents=[parent]).set_defaults(func=cmd_index_executor_results)
    candidate = sub.add_parser("build-implementation-review-candidate", parents=[parent])
    candidate.add_argument("--source-root", required=True)
    candidate.add_argument("--kind", choices=["commit", "worktree"], required=True)
    commit_input = candidate.add_mutually_exclusive_group(required=True)
    commit_input.add_argument("--candidate-commit", help="Canonical reviewed commit (required for --kind commit)")
    commit_input.add_argument("--base-commit", help="Canonical worktree baseline (required for --kind worktree)")
    candidate.add_argument("--changed-path", action="append", default=[])
    candidate.set_defaults(func=cmd_build_implementation_review_candidate)
    for command, function, task_optional in (
        ("write-implementation-review", cmd_write_implementation_review, True),
        ("write-accepted-task-result", cmd_write_accepted_task_result, False),
        ("write-final-workflow-review", cmd_write_final_workflow_review, None),
    ):
        current = sub.add_parser(command, parents=[parent])
        prefix = {"write-implementation-review": "review", "write-accepted-task-result": "accepted",
                  "write-final-workflow-review": "final"}[command]
        current.add_argument("--id", observation_safe=True, required=True, help=f"Artifact ID: {prefix}-[a-z0-9][a-z0-9-]*")
        current.add_argument("--plan-id", observation_safe=True, required=True)
        if task_optional is not None:
            current.add_argument("--task-id", observation_safe=True, required=not task_optional)
        if command == "write-implementation-review":
            current.add_argument("--source-root", required=True)
        current.add_argument("--content-file", required=True)
        current.set_defaults(func=function)
    for command, function, has_task in (
        ("list-implementation-reviews", cmd_list_implementation_reviews, True),
        ("list-accepted-task-results", cmd_list_accepted_task_results, True),
        ("list-final-workflow-reviews", cmd_list_final_workflow_reviews, False),
    ):
        current = sub.add_parser(command, parents=[parent])
        current.add_argument("--plan-id", observation_safe=True)
        if has_task:
            current.add_argument("--task-id", observation_safe=True)
        current.set_defaults(func=function)
    for command, function, task_required in (
        ("transition-implementation-review", cmd_transition_implementation_review, False),
        ("transition-accepted-task-result", cmd_transition_accepted_task_result, True),
    ):
        transition_cmd = sub.add_parser(command, parents=[parent])
        for flag in ("id", "plan-id", "current-state", "target-state"):
            transition_cmd.add_argument(
                f"--{flag}",
                observation_safe=flag in {"id", "plan-id"},
                required=True,
            )
        transition_cmd.add_argument("--task-id", observation_safe=True, required=task_required)
        transition_cmd.set_defaults(func=function)
    task_plan_archive = sub.add_parser("archive-task-plan", parents=[parent], help="Archive an exact terminal canonical lightweight plan")
    task_plan_archive.add_argument("--id", required=True, observation_safe=True)
    task_plan_archive.set_defaults(func=cmd_archive_task_plan)
    finalize = sub.add_parser("finalize-reviewed-plan", parents=[parent], help="Release a settled stage and retain grouped records; archive an eligible standalone specification, plan and evidence")
    finalize.add_argument("--plan-id", observation_safe=True, required=True)
    finalize.add_argument("--final-review-id", observation_safe=True, required=True)
    finalize.set_defaults(func=cmd_finalize_reviewed_plan)
    grouped_finalize = sub.add_parser("finalize-outline", parents=[parent], help="Archive the exact descendants of a controller-closed outline without replaying settled product review")
    grouped_finalize.add_argument("--id", observation_safe=True, required=True)
    grouped_finalize.set_defaults(func=cmd_finalize_outline)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if observation_active():
        # Context resolvers replace this lightweight fallback with their actual
        # result. Explicit selectors cannot fall back to an unrelated cwd.
        if any(getattr(args, name, None) for name in (
            "workspace_root", "project_root", "workspace_id", "execution_id",
            "repository_id", "execution_runtime_root",
        )):
            report_workspace(None)
        else:
            try:
                report_workspace(_infrastructure.find_workspace_root(Path.cwd()))
            except Exception:
                report_workspace(None)
    rc = args.func(args)
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
