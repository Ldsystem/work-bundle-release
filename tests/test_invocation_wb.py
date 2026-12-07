from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run_wb(tmp_path, argv, *, enabled=True, cwd=None, program=None):
    config = tmp_path / "home/.work-bundle"
    config.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home"),
                   "WB_CONFIG_ROOT": str(config),
                   "WORK_BUNDLE_INVOCATION_LOG": "1" if enabled else "0", "WB_WORK_BUNDLE_ROOT": str(ROOT)}
    entry = [sys.executable, "-c", program] if program else [sys.executable, str(ROOT / "scripts/wb.py")]
    result = subprocess.run([*entry, *argv],
                            cwd=cwd or tmp_path, env=environment, text=True, capture_output=True)
    rows = []
    database = config / "usage/invocations.sqlite3"
    if database.exists():
        with sqlite3.connect(database) as connection:
            connection.row_factory = sqlite3.Row
            rows = [dict(row) for row in connection.execute("SELECT * FROM invocation ORDER BY id")]
    return result, rows


@pytest.mark.parametrize("argv,command,code", [
    ([], "__no_command__", 2), (["--help"], "__no_command__", 0),
    (["bogus-canary"], "__unknown__", 2), (["doctor"], "doctor", 2),
    (["--unknown-canary"], "__unknown__", 2),
    (["--help=invalid-canary"], "__unknown__", 2),
    (["--", "doctor"], "doctor", 2),
    (["doctor", "--unknown-canary"], "doctor", 2),
    (["doctor", "--help"], "doctor", 0),
    (["validate-runtime-artifacts"], "validate-runtime-artifacts", 2),
    (["evaluation-identity-freeze"], "evaluation-identity-freeze", 2),
    (["inspect-repository-model"], "inspect-repository-model", 2),
    (["violation-ensure-store"], "violation-ensure-store", 2),
])
def test_native_selection_and_original_output(tmp_path, argv, command, code):
    enabled, rows = run_wb(tmp_path, argv)
    disabled, _ = run_wb(tmp_path, argv, enabled=False)
    assert enabled.returncode == disabled.returncode == code
    assert (enabled.stdout, enabled.stderr) == (disabled.stdout, disabled.stderr)
    assert len(rows) == 1 and rows[0]["command"] == command
    assert rows[0]["exit_code"] == code
    if command in {'inspect-repository-model', 'violation-ensure-store'}:
        assert json.loads(rows[0]['failure_diagnostic_json']) == {
            'version': 1, 'code': 'WB_LEGACY_COMMAND_REMOVED', 'message': None,
        }
    elif code == 0:
        assert rows[0]['failure_diagnostic_json'] is None
    else:
        diag = json.loads(rows[0]['failure_diagnostic_json'])
        assert diag['version'] == 1
        assert diag['code'] in {'CLI_COMMAND_REQUIRED', 'CLI_UNKNOWN_COMMAND', 'CLI_ARGUMENT_ERROR'}
        assert isinstance(diag['message'], str) and 'wb.py guide' in diag['message']
        assert 'canary' not in rows[0]['failure_diagnostic_json']
    for path in (tmp_path / "home/.work-bundle/usage").iterdir():
        assert b"canary" not in path.read_bytes()


def test_native_parameters_preserve_choices_and_redact_paths(tmp_path):
    result, rows = run_wb(tmp_path, ["init-workspace", str(tmp_path / "target"), "--slug", "example",
                                    "--perspective-source", "bundled", "--perspective-id", "software-development",
                                    "--mode", "multi-repository", "--repository", "source=https://example.com/source.git",
                                    "--dry-run"])
    assert result.returncode == 0, result.stderr
    parameters = json.loads(rows[0]["parameters_json"])
    assert parameters["values"]["mode"] == "multi-repository"
    assert parameters["values"]["dry_run"] is True
    assert parameters["values"]["slug"] == "example"
    assert parameters["values"]["repository"] == "<redacted>"
    assert parameters["values"]["workspace_root"] == "<redacted>"
    assert rows[0]["workspace_root"] == str(tmp_path / "target")


def test_failed_selector_clears_cwd_and_reports_safe_code(tmp_path):
    cwd = tmp_path / "cwd"
    (cwd / ".work-bundle").mkdir(parents=True)
    (cwd / ".work-bundle/project.yaml").write_text("locator only")
    result, rows = run_wb(tmp_path, ["show-project", "--workspace-root", str(tmp_path / "missing-canary")], cwd=cwd)
    assert result.returncode == 1
    assert rows[0]["workspace_root"] is None
    assert json.loads(rows[0]["failure_diagnostic_json"]) == {
        "version": 1, "code": "WB_INFRASTRUCTURE_READ_FAILED", "message": None,
    }
    for path in (tmp_path / "home/.work-bundle/usage").iterdir():
        assert b"missing-canary" not in path.read_bytes()


def test_global_command_uses_lightweight_cwd_locator(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / ".work-bundle").mkdir(parents=True)
    (workspace / ".work-bundle/project.yaml").write_text("not parsed")
    nested = workspace / "nested"
    nested.mkdir()
    result, rows = run_wb(tmp_path, ["merge-skill-hints"], cwd=nested)
    assert result.returncode == 0
    assert rows[0]["workspace_root"] == str(workspace)
    result, rows = run_wb(tmp_path, ["merge-skill-hints"])
    assert result.returncode == 0 and rows[1]["workspace_root"] is None


NATIVE_EXTENSION = f"""
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('wb_test_wrapper', {str(ROOT / 'scripts/wb.py')!r})
wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrapper)
dispatcher = wrapper._load_dispatcher()
from core import WBArgumentParser, out
def handler(argv):
    parser = WBArgumentParser(prog='wb.py native-alias')
    parser.add_argument('--id', observation_safe=True)
    parser.add_argument('--note')
    parser.add_argument('--number', type=int, observation_safe=False)
    parser.add_argument('--failure-code')
    parser.add_argument('--ok', action='store_true')
    args = parser.parse_args(argv)
    out({{'failure_code': args.failure_code, 'message': args.note, 'payload': args.note}})
    return 0 if args.ok else 1
original = dispatcher.command_routes
dispatcher.command_routes = lambda: {{**original(), 'native-alias': handler}}
wrapper._load_dispatcher = lambda: dispatcher
raise SystemExit(wrapper.main())
"""


def test_new_native_route_needs_no_observation_registration(tmp_path):
    result, rows = run_wb(tmp_path, ['native-alias', '--id', 'item-42', '--note', 'hidden-canary',
                                    '--number', '456', '--ok'], program=NATIVE_EXTENSION)
    assert result.returncode == 0, result.stderr
    assert len(rows) == 1 and rows[0]['command'] == 'native-alias'
    assert json.loads(result.stdout)['payload'] == 'hidden-canary'
    parameters = json.loads(rows[0]['parameters_json'])
    assert parameters['values']['id'] == 'item-42'
    assert parameters['values']['note'] == '<redacted>'
    assert parameters['values']['number'] == '<redacted>'
    assert parameters['values']['ok'] is True
    for path in (tmp_path / 'home/.work-bundle/usage').iterdir():
        assert b'hidden-canary' not in path.read_bytes()


@pytest.mark.parametrize('code,ok,expected', [
    ('WB_LEGACY_COMMAND_REMOVED', False, 'WB_LEGACY_COMMAND_REMOVED'),
    ('WB_LEGACY_COMMAND_REMOVED', True, None),
    ('WB_UNAPPROVED_canary', False, None),
])
def test_presenter_keeps_only_owner_approved_failure_codes(tmp_path, code, ok, expected):
    argv = ['native-alias', '--failure-code', code, '--note', 'message-canary']
    result, rows = run_wb(tmp_path, [*argv, *(['--ok'] if ok else [])], program=NATIVE_EXTENSION)
    assert result.returncode == (0 if ok else 1), result.stderr
    diagnostic = rows[0]['failure_diagnostic_json']
    assert (json.loads(diagnostic) if diagnostic else None) == (
        {'version': 1, 'code': expected, 'message': None} if expected else None)
    for path in (tmp_path / 'home/.work-bundle/usage').iterdir():
        assert b'canary' not in path.read_bytes()


def test_parameter_bound_comes_from_real_native_parser(tmp_path):
    result, rows = run_wb(tmp_path, ['native-alias', '--id', '汉' * 7000, '--ok'], program=NATIVE_EXTENSION)
    assert result.returncode == 0
    assert json.loads(rows[0]['parameters_json'])['truncated']
    assert len(rows[0]['parameters_json'].encode('utf-8')) <= 16384


def test_disabled_and_broken_store_preserve_native_dispatch(tmp_path):
    disabled, rows = run_wb(tmp_path, ['native-alias', '--ok'], enabled=False, program=NATIVE_EXTENSION)
    assert disabled.returncode == 0 and rows == []
    usage = tmp_path / 'home/.work-bundle/usage'
    assert not usage.exists()
    usage.write_text('blocked store')
    enabled, rows = run_wb(tmp_path, ['native-alias', '--ok'], program=NATIVE_EXTENSION)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert rows == []


@pytest.mark.parametrize('selector', ['member', 'workspace', 'equals'])
def test_real_anchor_context_survives_nested_native_parser(tmp_path, selector):
    from test_infrastructure_metadata import write_context
    config, workspace, member = write_context(tmp_path)
    shutil.copytree(config, tmp_path / 'home/.work-bundle')
    argv = (['--project-root', str(member)] if selector == 'member' else
            [f'--workspace-root={workspace}'] if selector == 'equals' else ['--workspace-root', str(workspace)])
    result, rows = run_wb(tmp_path, ['show-project', *argv])
    assert result.returncode in (0, 1), result.stderr
    assert json.loads(result.stdout)['command'] == 'show-project'
    assert len(rows) == 1
    assert rows[0]['workspace_root'] == str(workspace)
    parameters = json.loads(rows[0]['parameters_json'])
    assert parameters['values']['workspace_root'] == '<redacted>'


@pytest.mark.parametrize('command', ['stage-event-query', 'stage-event-export'])
def test_stage_event_path_owner_reports_accepted_workspace(tmp_path, command):
    target = tmp_path / 'accepted-target'
    target.mkdir()
    cwd = tmp_path / 'unrelated-cwd'
    (cwd / '.work-bundle').mkdir(parents=True)
    (cwd / '.work-bundle/project.yaml').write_text('locator only')
    selector = str(target / '..' / target.name)
    argv = [command, '--workspace-root', selector]
    enabled, rows = run_wb(tmp_path, argv, cwd=cwd)
    disabled, _ = run_wb(tmp_path, argv, cwd=cwd, enabled=False)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert enabled.returncode == 0
    assert len(rows) == 1 and rows[0]['command'] == command
    assert rows[0]['workspace_root'] == str(target.resolve())
    assert json.loads(rows[0]['parameters_json'])['values']['workspace_root'] == '<redacted>'


def test_missing_execution_binding_cannot_inherit_unrelated_cwd(tmp_path):
    cwd = tmp_path / 'unrelated-cwd'
    (cwd / '.work-bundle').mkdir(parents=True)
    (cwd / '.work-bundle/project.yaml').write_text('locator only')
    argv = ['execution-workspace-status', '--runtime-root', str(tmp_path / 'external-runtime'),
            '--workspace-id', 'external-workspace', '--execution-id', 'missing-execution', '--repository-id', 'source']
    enabled, rows = run_wb(tmp_path, argv, cwd=cwd)
    disabled, _ = run_wb(tmp_path, argv, cwd=cwd, enabled=False)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert enabled.returncode == 1
    assert json.loads(enabled.stdout)['failure_code'] == 'WB_EXECUTION_PROVENANCE_MISSING'
    assert len(rows) == 1 and rows[0]['command'] == 'execution-workspace-status'
    assert rows[0]['workspace_root'] is None


def test_execution_preparation_reports_accepted_authority_root(tmp_path):
    import yaml
    workspace, source = control_plane_context(tmp_path)
    metadata = workspace / '.work-bundle/project.yaml'
    document = yaml.safe_load(metadata.read_text())
    document['execution_workspace_profiles'] = {'default': {'hydrate': []}}
    metadata.write_text(yaml.safe_dump(document))
    argv = ['execution-workspace-prepare', '--workspace-root', str(workspace), '--source-repository', str(source),
            '--runtime-root', str(tmp_path / 'external-runtime'), '--workspace-id', 'wb-example',
            '--execution-id', 'execution-1', '--repository-id', 'source', '--branch', 'fixture/execution-1',
            '--created-for', 'task-fixture']
    result, rows = run_wb(tmp_path, argv)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['status'] == 'prepared'
    assert len(rows) == 1
    assert rows[0]['workspace_root'] == str(workspace.resolve())


def control_plane_context(tmp_path):
    from test_infrastructure_metadata import load_infrastructure, write_context
    config, workspace, member = write_context(tmp_path)
    load_infrastructure().sync_workspace_agents(
        workspace, (ROOT / "references/assets/template/AGENTS.md").read_text())
    subprocess.run(['git', '-C', str(member), 'remote', 'add', 'origin', 'ssh://git@example.test/source'], check=True)
    shutil.copytree(config, tmp_path / 'home/.work-bundle')
    return workspace, member


@pytest.mark.parametrize('case', ['passed', 'checkout-missing', 'root-conflict', 'root-absent', 'invalid-portable'])
def test_doctor_workspace_native_context_and_product_failures(tmp_path, case):
    import yaml
    workspace, member = control_plane_context(tmp_path)
    if case == 'checkout-missing':
        member.rename(tmp_path / 'saved-member')
    elif case in {'root-conflict', 'root-absent'}:
        registry = tmp_path / 'home/.work-bundle/registry/projects.yaml'
        document = yaml.safe_load(registry.read_text())
        if case == 'root-conflict':
            document['device_bindings']['wb-example']['workspace_root'] = str(tmp_path / 'other-root')
        else:
            document['device_bindings']['wb-example'].pop('workspace_root')
        registry.write_text(yaml.safe_dump(document))
    elif case == 'invalid-portable':
        (workspace / '.work-bundle/project.yaml').write_text('metadata_version: 999\n')
    argv = ['doctor-workspace', str(workspace)]
    enabled, rows = run_wb(tmp_path, argv, cwd=workspace)
    disabled, _ = run_wb(tmp_path, argv, enabled=False, cwd=workspace)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert enabled.returncode == (0 if case in {'passed', 'root-absent'} else 1), enabled.stdout + enabled.stderr
    assert len(rows) == 1
    assert rows[0]['workspace_root'] == (str(workspace) if case in {'passed', 'checkout-missing'} else None)


@pytest.mark.parametrize('mode', ['--dry-run', '--apply'])
def test_attach_reports_existing_matching_root_at_native_owner(tmp_path, mode):
    workspace, _ = control_plane_context(tmp_path)
    result, rows = run_wb(tmp_path, ['attach-workspace', str(workspace), '--materialize', 'none', mode])
    assert result.returncode == 0, result.stdout + result.stderr
    assert rows[0]['workspace_root'] == str(workspace)


def test_anchor_rejects_stale_member_without_retaining_provisional_join(tmp_path):
    import yaml
    workspace, member = control_plane_context(tmp_path)
    registry = tmp_path / 'home/.work-bundle/registry/projects.yaml'
    document = yaml.safe_load(registry.read_text())
    document['device_bindings']['wb-example']['repositories']['source']['observed_head'] = '0' * 40
    registry.write_text(yaml.safe_dump(document))
    result, rows = run_wb(tmp_path, ['show-project', '--project-root', str(member)])
    assert result.returncode == 1
    assert json.loads(result.stdout)['failure_code'] == 'WB_INFRASTRUCTURE_OBSERVATION_STALE'
    assert rows[0]['workspace_root'] is None


@pytest.mark.parametrize('command', ['execution-workspace-doctor-stale', 'migrate-registered-projects'])
def test_multi_workspace_batches_do_not_inherit_scalar_cwd(tmp_path, command):
    workspace, _ = control_plane_context(tmp_path)
    argv = ([command, '--runtime-root', str(tmp_path / 'external-runtime')] if command.startswith('execution') else
            [command, '--dry-run'])
    enabled, rows = run_wb(tmp_path, argv, cwd=workspace)
    disabled, _ = run_wb(tmp_path, argv, enabled=False, cwd=workspace)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert enabled.returncode == 0, enabled.stdout + enabled.stderr
    assert len(rows) == 1 and rows[0]['workspace_root'] is None


@pytest.mark.parametrize('command', ['execution-workspace-doctor-stale', 'migrate-registered-projects'])
def test_batch_final_null_survives_nested_native_context(tmp_path, command):
    workspace, _ = control_plane_context(tmp_path)
    nested = f"""
import infrastructure, execution_workspace, registry_layout
original_scan = execution_workspace._state_records
def scan(root):
    infrastructure.resolve_anchor_context(workspace_root=Path({str(workspace)!r}))
    return original_scan(root)
execution_workspace._state_records = scan
original_inspect = registry_layout.inspect_registered_projects
def inspect(**kwargs):
    infrastructure.resolve_anchor_context(workspace_root=Path({str(workspace)!r}))
    return original_inspect(**kwargs)
registry_layout.inspect_registered_projects = inspect
"""
    program = NATIVE_EXTENSION.replace('raise SystemExit(wrapper.main())', nested + '\nraise SystemExit(wrapper.main())')
    argv = ([command, '--runtime-root', str(tmp_path / 'external-runtime')] if command.startswith('execution') else
            [command, '--dry-run'])
    result, rows = run_wb(tmp_path, argv, program=program, cwd=workspace)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(rows) == 1 and rows[0]['workspace_root'] is None


@pytest.mark.parametrize('case', ['accepted', 'missing-target', 'protected-target', 'remote-missing'])
def test_publish_reports_native_accepted_target_before_later_product_failure(tmp_path, case):
    workspace, _ = control_plane_context(tmp_path)
    target = workspace
    if case == 'missing-target':
        target = tmp_path / 'missing-target'
    elif case == 'protected-target':
        control = workspace / '.work-bundle'
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(control)], check=True)
        (control / 'runtime').mkdir()
        (control / 'runtime/protected.log').write_text('fixture')
        subprocess.run(['git', '-C', str(control), 'add', 'runtime/protected.log'], check=True)
    remote = '' if case == 'remote-missing' else 'https://example.test/control-plane.git'
    argv = ['publish-control-plane', str(target), '--remote', remote, '--dry-run']
    enabled, rows = run_wb(tmp_path, argv, cwd=workspace)
    disabled, _ = run_wb(tmp_path, argv, enabled=False, cwd=workspace)
    assert (enabled.returncode, enabled.stdout, enabled.stderr) == (disabled.returncode, disabled.stdout, disabled.stderr)
    assert enabled.returncode == (0 if case == 'accepted' else 1), enabled.stdout + enabled.stderr
    assert len(rows) == 1 and rows[0]['command'] == 'publish-control-plane'
    assert rows[0]['workspace_root'] == (str(workspace) if case in {'accepted', 'remote-missing'} else None)


def test_doctor_and_render_doctor_report_delegate_v4_workspace_and_accept_selector_flags(tmp_path):
    workspace, member = control_plane_context(tmp_path)
    for argv in (
        ['doctor', str(workspace)],
        ['doctor', '--workspace-root', str(workspace)],
        ['doctor', '--project-root', str(member)],
    ):
        result, rows = run_wb(tmp_path, argv)
        assert result.returncode == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert payload['status'] == 'passed'
        assert rows[-1]['workspace_root'] == str(workspace)

    report, _ = run_wb(tmp_path, ['render-doctor-report', '--workspace-root', str(workspace)])
    assert report.returncode == 0, report.stdout + report.stderr
    assert '# Doctor Report' in report.stdout and 'passed' in report.stdout


def test_validate_rules_and_create_rules_accept_workspace_root(tmp_path):
    workspace, _ = control_plane_context(tmp_path)
    rules_dir = workspace / '.work-bundle/rules'
    rules_dir.mkdir(parents=True)
    res_create, _ = run_wb(tmp_path, ['create-rules', '--scope', 'project', '--workspace-root', str(workspace)])
    assert res_create.returncode == 0, res_create.stdout + res_create.stderr
    res_val, _ = run_wb(tmp_path, ['validate-rules', '--scope', 'project', '--workspace-root', str(workspace)])
    assert res_val.returncode == 0, res_val.stdout + res_val.stderr
    res_conflict, _ = run_wb(
        tmp_path,
        ['validate-rules', '--scope', 'project', '--workspace-root', str(workspace), '--project-root', str(tmp_path)],
    )
    assert res_conflict.returncode == 1
    assert 'workspace_root_and_project_root_conflict' in json.loads(res_conflict.stdout)['failures']


def test_execution_workspace_status_missing_records_approved_failure_code(tmp_path):
    argv = ['execution-workspace-status', '--runtime-root', str(tmp_path / 'external-runtime'),
            '--workspace-id', 'external-workspace', '--execution-id', 'missing-execution', '--repository-id', 'source']
    result, rows = run_wb(tmp_path, argv)
    assert result.returncode == 1
    assert json.loads(rows[0]['failure_diagnostic_json']) == {
        'version': 1, 'code': 'WB_EXECUTION_PROVENANCE_MISSING', 'message': None,
    }


def test_inspect_project_initialization_and_metadata_profile_cli_ergonomics(tmp_path):
    workspace, _ = control_plane_context(tmp_path)
    res_init, _ = run_wb(tmp_path, ['inspect-project-initialization', '--project-root', str(workspace)])
    assert res_init.returncode == 0, res_init.stdout + res_init.stderr
    init_payload = json.loads(res_init.stdout)
    assert init_payload['command'] == 'inspect-project-initialization'
    assert str(workspace.resolve()) in res_init.stdout

    res_prof, rows_prof = run_wb(tmp_path, ['validate-project-metadata-profile', '--unknown-secret-canary'])
    assert res_prof.returncode == 2
    assert 'wb.py validate-project-metadata-profile' in res_prof.stderr
    assert 'wb.py guide validate-project-metadata-profile' in json.loads(rows_prof[-1]['failure_diagnostic_json'])['message']
