from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from core import CLI_HELP_EPILOG, LEGACY_COMMAND_MIGRATIONS, WBArgumentParser, out
from infrastructure import find_workspace_root, knowledge_policy_module, sprint_policy_module
from invocation_observation import NO_COMMAND, UNKNOWN_COMMAND, observation_active, report_command, report_failure, report_workspace
import script_guide
from doctor import cmd_doctor
from instruction_audit import cmd_instruction_audit
from legacy import cmd_legacy_command_removed
from metadata_profile import cmd_domain_profile
from bootstrap_config import cmd_migrate_work_bundle_config
from project import cmd_cleanup_member, cmd_doctor_project, cmd_init_project, cmd_migrate_project, cmd_migrate_to_multi_repository, cmd_project, cmd_provision_member, cmd_register_project_command, cmd_show_project, cmd_validate_project
from rules import cmd_create_rules, cmd_validate_rules
from rule_packet import cmd_rule_packet
from skill_registry import cmd_merge_skill_hints, cmd_registry
from stage_events import cmd_stage_events
from defects import (
    cmd_defect_archive_evidence,
    cmd_defect_build_index,
    cmd_defect_create_evidence,
    cmd_defect_ensure_store,
    cmd_defect_migrate_store,
    cmd_defect_write_index,
)
from credential import CredentialError, export_index, list_metadata, set_operation
from execution_workspace import cmd_execution_workspace
from codegraph import cmd_prepare_codegraph
from control_plane import (
    cmd_add_workspace_member,
    cmd_set_repository_branch_policy,
    cmd_attach_deferred_remote,
    cmd_attach_workspace,
    cmd_defer_workspace_member,
    cmd_detach_workspace,
    cmd_doctor_workspace,
    cmd_init_workspace,
    cmd_migrate_control_plane,
    cmd_publish_control_plane,
)
from registry_layout import cmd_migrate_registered_projects
from perspectives import cmd_perspective_read, cmd_perspective_mutation, cmd_perspective_write


def _load_evaluation_identity():
    module_path = Path(__file__).resolve().parents[1] / 'orchestration' / 'evaluation_identity.py'
    spec = importlib.util.spec_from_file_location('_wb_evaluation_identity', module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'Unable to load evaluation identity runtime: {module_path}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

LEGACY_DEFECT_COMMANDS = {
    'violation-ensure-store': 'defect-ensure-store',
    'violation-create-evidence': 'defect-create-evidence',
    'violation-build-index': 'defect-build-index',
    'violation-write-index': 'defect-write-index',
    'violation-archive-evidence': 'defect-archive-evidence',
}
COMMAND_ALIASES = {
    'apply-project-initialization': 'init-project',
    'apply-repository-model': 'initialize-project',
    'extract-domain-profile': 'generate-project-metadata-profile',
    'merge-registry-entry': 'register-skill',
    'validate-project-initialization': 'validate-project',
    'validate-runtime-artifacts': 'doctor',
    'validate-repository-health': 'repository-health',
}


def _set_sprint_enabled(args):
    owner = sprint_policy_module()
    try:
        return owner.cmd_set_sprint_enabled(args)
    except owner.InfrastructureError as exc:
        out({'status': 'blocked', 'failure_code': exc.code, 'message': str(exc), 'details': exc.details})
        return 1


def _set_knowledge_language(args):
    owner = knowledge_policy_module()
    try:
        return owner.cmd_set_knowledge_language(args)
    except owner.InfrastructureError as exc:
        out({'status': 'blocked', 'failure_code': exc.code, 'message': str(exc), 'details': exc.details})
        return 1


def command_routes():
    """The authoritative native route table, including aliases and retired routes."""
    routes = {
        'guide': lambda args: _cmd_guide(args, routes),
        'set-sprint-enabled': _set_sprint_enabled,
        'set-knowledge-language': _set_knowledge_language,
        'perspective-list': lambda args: cmd_perspective_read('perspective-list', args),
        'perspective-query': lambda args: cmd_perspective_read('perspective-query', args),
        'perspective-write': cmd_perspective_write,
        **{name: (lambda args, command=name: cmd_perspective_mutation(command, args))
           for name in ('perspective-update', 'perspective-adopt', 'perspective-replace', 'perspective-export')},
        'prepare-codegraph': cmd_prepare_codegraph,
        'migrate-work-bundle-config': cmd_migrate_work_bundle_config,
        'init-project': cmd_init_project,
        'initialize-project': cmd_init_project,
        'register-project': cmd_register_project_command,
        'show-project': cmd_show_project,
        'migrate-project': cmd_migrate_project,
        'migrate-control-plane': cmd_migrate_control_plane,
        'migrate-registered-projects': cmd_migrate_registered_projects,
        'init-workspace': cmd_init_workspace,
        'publish-control-plane': cmd_publish_control_plane,
        'attach-workspace': cmd_attach_workspace,
        'doctor-workspace': cmd_doctor_workspace,
        'add-workspace-member': cmd_add_workspace_member,
        'set-repository-branch-policy': cmd_set_repository_branch_policy,
        'defer-workspace-member': cmd_defer_workspace_member,
        'attach-deferred-remote': cmd_attach_deferred_remote,
        'detach-workspace': cmd_detach_workspace,
        'migrate-to-multi-repository': cmd_migrate_to_multi_repository,
        'doctor-project': cmd_doctor_project,
        'provision-member': cmd_provision_member,
        'cleanup-member': cmd_cleanup_member,
        'credential-list': _credential_list,
        'credential-set-operation': _credential_set_operation,
        'instruction-audit': cmd_instruction_audit,
        'inspect-project-initialization': lambda args: cmd_project(args, inspect_only=True, repo_model=True),
        'validate-project': cmd_validate_project,
        'create-rules': cmd_create_rules,
        'validate-rules': cmd_validate_rules,
        'rule-packet': cmd_rule_packet,
        'defect-ensure-store': cmd_defect_ensure_store,
        'defect-create-evidence': cmd_defect_create_evidence,
        'defect-build-index': cmd_defect_build_index,
        'defect-write-index': cmd_defect_write_index,
        'defect-archive-evidence': cmd_defect_archive_evidence,
        'defect-migrate-store': cmd_defect_migrate_store,
        'doctor': cmd_doctor,
        'repository-health': cmd_doctor,
        'validate-directive-wiring': cmd_doctor,
        'validate-skill-registry': cmd_doctor,
        'validate-work-bundle-rules': cmd_doctor,
        'render-doctor-report': lambda args: cmd_doctor(args, report=True),
        'generate-project-metadata-profile': cmd_domain_profile,
        'merge-project-metadata-profile': lambda args: cmd_domain_profile(args, merge=True),
        'validate-project-metadata-profile': lambda args: cmd_domain_profile(args, validate=True),
        'inspect-skill': lambda args: cmd_registry(args, inspect=True),
        'validate-registry-entry': lambda args: cmd_registry(args, validate=True),
        'register-skill': cmd_registry,
        'merge-skill-hints': cmd_merge_skill_hints,
    }
    for action in ('prepare', 'status', 'mark-terminal', 'cleanup-owned', 'doctor-stale', 'integrate'):
        routes[f'execution-workspace-{action}'] = lambda args, action=action: cmd_execution_workspace(action, args)
    for command in ('evaluation-identity-freeze', 'evaluation-identity-complete', 'evaluation-identity-transition'):
        routes[command] = lambda args, command=command: _load_evaluation_identity().cmd_evaluation_identity(command, args)
    for command in ('stage-event-append', 'stage-event-query', 'stage-event-export'):
        routes[command] = lambda args, command=command: cmd_stage_events(command, args)
    for alias, canonical in COMMAND_ALIASES.items():
        routes[alias] = routes[canonical]
    for command, replacement in {**LEGACY_DEFECT_COMMANDS, **LEGACY_COMMAND_MIGRATIONS}.items():
        routes[command] = lambda args, command=command, replacement=replacement: cmd_legacy_command_removed(command, replacement)
    return routes


def _credential_set_operation(args):
    parser = WBArgumentParser(prog='wb.py credential-set-operation')
    for name in ('workspace-root', 'credential-id', 'target', 'expected-operation',
                 'operation', 'purpose', 'authorization-source'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--authorized', action='store_true')
    parsed = parser.parse_args(args)
    try:
        out(set_operation(Path(parsed.workspace_root), parsed.credential_id, parsed.target,
                          parsed.expected_operation, parsed.operation, parsed.authorized,
                          purpose=parsed.purpose, authorization_source=parsed.authorization_source))
        return 0
    except CredentialError as exc:
        out({'status': 'blocked', 'failure_code': str(exc)})
        return 1


def _credential_list(args):
    parser = WBArgumentParser(prog='wb.py credential-list')
    parser.add_argument('--workspace-root', required=True)
    parser.add_argument('--export-index', action='store_true', help='Explicitly regenerate the optional local credential metadata index.')
    parsed = parser.parse_args(args)
    try:
        if parsed.export_index:
            out(export_index(Path(parsed.workspace_root)))
        else:
            out([item.__dict__ for item in list_metadata(Path(parsed.workspace_root))])
        return 0
    except CredentialError as exc:
        out({'status': 'blocked', 'failure_code': str(exc)})
        return 1


def _cmd_guide(args, routes):
    parser = script_guide.build_guide_parser('wb')
    parsed = parser.parse_args(args)
    return script_guide.run_guide(
        'wb',
        parsed.target,
        fmt=parsed.format,
        all_surfaces=bool(getattr(parsed, 'all_surfaces', False)),
        active_routes=routes,
    )


class _SelectCommand(argparse.Action):
    def __init__(self, *args, routes, **kwargs):
        self.routes = routes
        super().__init__(*args, **kwargs)

    def __call__(self, parser, namespace, value, option_string=None):
        parser.command_selected = True
        report_command(value if value in self.routes else UNKNOWN_COMMAND)
        setattr(namespace, self.dest, value)


class _DispatchArgumentParser(argparse.ArgumentParser):
    command_selected = False
    guide_surface = 'wb'

    def _parse_optional(self, arg_string):
        result = super()._parse_optional(arg_string)
        if result is not None and all(option[0] is None for option in result):
            report_command(UNKNOWN_COMMAND)
        return result

    def error(self, message):
        absent = message == 'the following arguments are required: command'
        if not self.command_selected and not absent:
            report_command(UNKNOWN_COMMAND)
        is_unknown = (not absent) and (not self.command_selected or message.startswith('unknown command: '))
        code, safe_msg, stderr_hint = script_guide.diagnose_parser_error(
            self,
            message,
            command_absent=absent,
            unknown_command=is_unknown,
        )
        report_failure(code=code, message=safe_msg, code_safe=True, message_safe=True)
        if stderr_hint:
            self.print_usage(sys.stderr)
            self.exit(2, f'{self.prog}: error: {message}\n{stderr_hint}\n')
        return super().error(message)


def main() -> int:
    WBArgumentParser.begin_invocation()
    routes = command_routes()
    report_command(NO_COMMAND)
    if observation_active():
        try:
            report_workspace(find_workspace_root(Path.cwd()))
        except Exception:
            report_workspace(None)
    parser = _DispatchArgumentParser(
        prog='wb.py',
        description='Canonical work-bundle helper CLI.',
        formatter_class=argparse.RawTextHelpFormatter,
        epilog=CLI_HELP_EPILOG,
    )
    parser.add_argument('command', action=_SelectCommand, routes=routes,
                        help='Canonical command (retired legacy commands error with migration guidance).')
    parser.add_argument('args', nargs=argparse.REMAINDER)
    parsed = parser.parse_args()
    route = routes.get(parsed.command)
    if route is None:
        parser.error(f'unknown command: {parsed.command}')
    return route(parsed.args)


if __name__ == '__main__':
    raise SystemExit(main())
