#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from core import RETRIEVAL_POLICY_HINTS, PerspectiveCatalogError, _infrastructure
import json
from invocation_observation import ObservedArgumentParser, observation_active, report_failure, report_workspace
import script_guide
from doctor import cmd_doctor
from git_ops import cmd_git
from indexes import cmd_index, cmd_index_open_questions
from migration import cmd_relocate_perspectives
from notes import cmd_breakdown_design, cmd_write_note
from project import cmd_init, cmd_language_policy, cmd_resolve
from query import cmd_query
from questions import cmd_list_questions, cmd_match_questions
from registry import cmd_list_projects, cmd_register_project, cmd_registry_doctor, cmd_unregister_project
from transactions import cmd_mutate_knowledge, cmd_migrate_references


def build_parser() -> argparse.ArgumentParser:
    parser = ObservedArgumentParser(
        prog="ks.py",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=script_guide.render_help_epilog("ks"),
    )
    parser.guide_surface = "ks"
    sub = parser.add_subparsers(dest="command", required=True)
    guide = sub.add_parser("guide", help="Browse categorized knowledge CLI commands and contract ASTs")
    script_guide.add_guide_arguments(guide, "ks")
    guide.set_defaults(func=lambda a, p=parser: script_guide.run_guide("ks", a.target, fmt=a.format, all_surfaces=bool(getattr(a, "all_surfaces", False)), active_parser=p))

    def add_resolution_args(command: argparse.ArgumentParser) -> None:
        command.add_argument("--workspace-root")
        command.add_argument("--project-root")
        command.add_argument("--knowledge-root")
        command.add_argument("--cwd")

    def add_mutation_args(command: argparse.ArgumentParser) -> None:
        command.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
        command.add_argument("--request-file", required=True, help="YAML/JSON declared one-record effect")
        command.add_argument("--dry-run", action="store_true")
        add_resolution_args(command)

    init = sub.add_parser("init")
    init.add_argument("--project", required=True, observation_safe=True)
    init.add_argument("--source")
    add_resolution_args(init)
    init.set_defaults(func=cmd_init)
    resolve = sub.add_parser("resolve")
    add_resolution_args(resolve)
    resolve.set_defaults(func=cmd_resolve)
    language_policy = sub.add_parser("language-policy", help="Read effective knowledge language policy")
    add_resolution_args(language_policy)
    language_policy.add_argument("--config-root")
    language_policy.set_defaults(func=cmd_language_policy)
    write_note = sub.add_parser("write-note")
    add_mutation_args(write_note)
    write_note.set_defaults(func=cmd_write_note)
    mutate = sub.add_parser("mutate-knowledge")
    add_mutation_args(mutate)
    mutate.set_defaults(func=cmd_mutate_knowledge)
    migrate_refs = sub.add_parser("migrate-references", help="Convert legacy evidence references in explicitly selected note(s)")
    migrate_refs.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    migrate_refs.add_argument("--note", help="Single canonical knowledge-relative note path (requires --expected-digest)")
    migrate_refs.add_argument("--expected-digest", help="Expected sha256:<hex> digest for single --note selection")
    migrate_refs.add_argument("--notes", nargs="+", help="One or more canonical knowledge-relative note paths for batch migration")
    migrate_refs.add_argument("--all", dest="select_all", action="store_true", help="Select all canonical notes with legacy references requiring migration")
    migrate_refs.add_argument("--allow-partial", action="store_true", help="Convert resolvable entries even when other references remain unresolved (strict fail-closed by default)")
    migrate_refs.add_argument("--dry-run", action="store_true")
    add_resolution_args(migrate_refs)
    migrate_refs.set_defaults(func=cmd_migrate_references)
    index = sub.add_parser("index")
    index.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    add_resolution_args(index)
    index.set_defaults(func=cmd_index)
    query = sub.add_parser("query")
    query.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    query.add_argument("--target", choices=sorted(RETRIEVAL_POLICY_HINTS))
    query.add_argument("--query", required=True)
    query.add_argument("--mode", default="neutral")
    query.add_argument("--limit", type=int, default=20, help="Maximum candidate records to return")
    query.add_argument("--include-background", action="store_true")
    add_resolution_args(query)
    query.set_defaults(func=cmd_query)
    index_oq = sub.add_parser("index-open-questions")
    index_oq.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    add_resolution_args(index_oq)
    index_oq.set_defaults(func=cmd_index_open_questions)
    git = sub.add_parser("git")
    git.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    add_resolution_args(git)
    git.add_argument("git_args", nargs=argparse.REMAINDER)
    git.set_defaults(func=cmd_git)
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    add_resolution_args(doctor)
    doctor.set_defaults(func=cmd_doctor)
    breakdown = sub.add_parser("breakdown-design")
    breakdown.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    breakdown.add_argument("--input", required=True)
    breakdown.add_argument("--parts", help="Comma-separated agent-selected catalog leaves; required when the software scaffold is absent")
    breakdown.add_argument("--language", default=None, help="Target BCP-47 knowledge language (defaults to effective workspace/global language)")
    add_resolution_args(breakdown)
    breakdown.set_defaults(func=cmd_breakdown_design)
    list_questions = sub.add_parser("list-questions")
    list_questions.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    list_questions.add_argument("--status")
    list_questions.add_argument("--perspective")
    add_resolution_args(list_questions)
    list_questions.set_defaults(func=cmd_list_questions)
    match_questions = sub.add_parser("match-questions")
    match_questions.add_argument("--project", observation_safe=True, help="Project slug (optional when resolved from workspace metadata)")
    match_questions.add_argument("--text-file")
    match_questions.add_argument("--text")
    match_questions.add_argument("--include-resolved", action="store_true")
    add_resolution_args(match_questions)
    match_questions.set_defaults(func=cmd_match_questions)
    relocate = sub.add_parser("relocate-perspectives", help="Apply exact selected record moves and declared reference edits")
    add_mutation_args(relocate)
    relocate.add_argument("--config-root")
    relocate.set_defaults(func=cmd_relocate_perspectives)
    register = sub.add_parser("register-project")
    register.add_argument("--project", required=True, observation_safe=True)
    register.add_argument("--project-root", required=True)
    register.add_argument("--name")
    register.add_argument("--alias", action="append")
    register.add_argument("--source", action="append")
    register.set_defaults(func=cmd_register_project)
    unregister = sub.add_parser("unregister-project")
    unregister.add_argument("--project", required=True, observation_safe=True)
    unregister.set_defaults(func=cmd_unregister_project)
    list_projects = sub.add_parser("list-projects")
    list_projects.set_defaults(func=cmd_list_projects)
    registry_doctor = sub.add_parser("registry-doctor")
    registry_doctor.set_defaults(func=cmd_registry_doctor)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if observation_active():
        report_workspace(None)
        if not any(getattr(args, name, None) for name in ("workspace_root", "project_root", "cwd", "knowledge_root")):
            try:
                report_workspace(_infrastructure.find_workspace_root(Path.cwd()))
            except Exception:
                pass
    try:
        rc = args.func(args)
    except PerspectiveCatalogError as exc:
        if isinstance(exc.code, str) and exc.code:
            report_failure(code=exc.code, code_safe=True)
        print(json.dumps({"code": exc.code, "error": str(exc), "details": exc.details}, ensure_ascii=False))
        return 2
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
