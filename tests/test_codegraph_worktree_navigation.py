from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/orchestration'))
import repository_preflight as rp
import execution_context as ec
from test_orchestration_repository_preflight import repository, write_workspace_metadata_v4, write_v4_registry


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def test_real_baseline_delta_and_selected_local_navigation(tmp_path, monkeypatch):
    cli = shutil.which('codegraph')
    if cli is None:
        pytest.skip('Real CodeGraph navigation requires the optional installed CLI')
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setenv('CODEGRAPH_NO_WATCH', '1')
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    monkeypatch.setenv('CODEGRAPH_TELEMETRY', '0')
    monkeypatch.delenv('CODEGRAPH_DIR', raising=False)
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    source = repository(workspace, 'repo-main')
    (source / 'library.py').write_text('def library():\n    return 10\n')
    (source / 'current.py').write_text('from library import library\ndef current():\n    return library()\n')
    (source / 'renamed.py').write_text('def rename_me(): return 1\n')
    (source / 'gone.py').write_text('def gone(): return 2\n')
    for directory in ('vendor', 'credentials'):
        path = source / directory / 'synthetic.py'
        path.parent.mkdir()
        path.write_text('SYNTHETIC_EXCLUDED_NOT_SOURCE\n')
    (source / 'codegraph.json').write_text(json.dumps({'exclude': ['vendor/**', 'credentials/**']}))
    git(source, 'add', '.')
    git(source, 'commit', '-qm', 'supported source baseline')
    baseline_head = git(source, 'rev-parse', 'HEAD')
    write_workspace_metadata_v4(workspace)
    metadata = (workspace / '.work-bundle/project.yaml').read_bytes()
    config = home / '.work-bundle'
    config.mkdir()
    registry = config / 'projects.yaml'
    write_v4_registry(registry, workspace, source, observed_head=baseline_head)
    before_registry = rp._infrastructure.parse_yaml_mapping(registry.read_text(), source=str(registry))
    (config / 'bootstrap.yaml').write_text(yaml.safe_dump({
        'bootstrap_version': 'v1', 'authority': 'canonical', 'work_bundle_root': str(ROOT),
        'project_registry': str(registry), 'skill_registry': str(config / 'skills.yaml')}))
    hooks = source / '.git/hooks'
    before_hooks = {path.name: path.read_bytes() for path in hooks.iterdir()}
    def prepare(root, *extra, ready=True):
        run = subprocess.run([sys.executable, str(ROOT / 'scripts/wb.py'), 'prepare-codegraph',
                              '--project-root', str(root), *extra], capture_output=True, text=True, timeout=150)
        assert run.returncode == (0 if ready else 1), run.stdout + run.stderr
        result = json.loads(run.stdout)
        assert result['version'] == '1.1.3', result
        if ready:
            assert result['status'] == 'ready', result
        return result
    baseline = prepare(source)
    assert baseline['operation'] == 'init' and baseline['tool_result']['tool_result']['success']
    assert baseline['tool_result']['root'] == str(source)
    assert baseline['tool_result']['stats']['fileCount'] == 4
    assert baseline['synced_commit_id'] == baseline_head
    assert baseline['last_synced_at']
    assert 'SYNTHETIC_EXCLUDED_NOT_SOURCE' not in json.dumps(baseline)
    after_registry = rp._infrastructure.parse_yaml_mapping(registry.read_text(), source=str(registry))
    stored = after_registry['device_bindings']['wb-test']['repositories']['repo-main'].pop('codegraph')
    assert after_registry == before_registry
    assert stored['operation'] == 'init'
    assert stored['synced_commit_id'] == baseline_head
    assert stored['last_synced_at'] == baseline['last_synced_at']
    cg = rp._codegraph_module()
    assert cg.inspect_codegraph(source, last_preparation=stored)['status'] == 'fresh'
    assert cg.inspect_codegraph(source)['status'] == 'unknown'
    def explore(root, query):
        run = subprocess.run([cli, 'explore', query, '--path', str(root)], cwd=root,
            capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stdout + run.stderr
        return run.stdout
    carried_baseline_context = explore(source, 'current library')
    assert 'current' in carried_baseline_context and 'library' in carried_baseline_context
    source_basis = rp.capture_repository_evidence(source)
    ew = ec._execution_workspace_module()
    runtime = tmp_path / 'external-runtime'
    prepared = ew.prepare_worktree(source, workspace_id='wb-test', execution_id='nav',
        repository_id='repo-main', branch='work/navigation', created_for='navigation-task', runtime_root=runtime)
    target = Path(prepared['execution_workspace_state']['path'])
    assert not (target / '.codegraph').exists()
    worktree_basis = rp.capture_repository_evidence(target)
    (target / 'committed.py').write_text('def committed_only(): return 3\n')
    git(target, 'add', 'committed.py')
    git(target, 'commit', '-qm', 'synthetic committed delta')
    (target / 'current.py').write_text('from library import library\ndef current():\n    return library() + 1\n')
    git(target, 'add', 'current.py')
    (target / 'current.py').write_text('from library import library\ndef current():\n    return library() + 2\n')
    (target / 'newcall.py').write_text('from current import current\ndef worktree_only():\n    return current()\n')
    git(target, 'mv', 'renamed.py', 'moved.py')
    (target / 'gone.py').unlink()
    terminal = rp.capture_repository_evidence(target)
    frontier = rp.task_caused_paths(worktree_basis, terminal, target)
    assert set(frontier) >= {'committed.py', 'current.py', 'newcall.py', 'renamed.py', 'moved.py', 'gone.py'}
    complete_current_files = {path: (target / path).read_text() for path in frontier if (target / path).is_file()}
    assert 'return current()' in complete_current_files['newcall.py']
    assert 'library() + 2' in complete_current_files['current.py']
    assert 'worktree_only' not in carried_baseline_context
    assert not (target / '.codegraph').exists()
    # Concurrent source drift is observed against the saved named source basis,
    # not silently incorporated into the earlier carried graph context.
    (source / 'library.py').write_text('def library():\n    return 99\n')
    drift = rp.task_caused_paths(source_basis, rp.capture_repository_evidence(source), source)
    assert drift == ['library.py'] and baseline_head == worktree_basis['head']
    assert 'return 10' in (target / 'library.py').read_text()
    local_args = ['--runtime-root', str(runtime), '--workspace-id', 'wb-test',
                  '--execution-id', 'nav', '--repository-id', 'repo-main']
    local = prepare(target, *local_args, ready=False)
    assert local['operation'] == 'failed' and local['reason'] == 'indexing-errors'
    assert local['tool_result']['tool_result']['success'] is True
    assert any(error['filePath'] == 'gone.py' and error['code'] == 'read_error'
               for error in local['tool_result']['tool_result']['errors'])
    assert local['effects']['index_path_present'] and local['root'] == str(target)
    # Preserve the real SDK deletion limitation above. Retry the same owned
    # partial index after explicitly staging this synthetic deleted path.
    git(target, 'add', '-u', 'gone.py')
    retried = prepare(target, *local_args)
    assert retried['attempted_operation'] == 'sync'
    local_context = explore(target, 'worktree_only current')
    assert 'worktree_only' in local_context and 'return current()' in local_context
    (target / 'newcall.py').write_text('from current import current\ndef local_revision_only():\n    return current() + 5\n')
    synced = prepare(target, *local_args)
    assert synced['operation'] == 'sync' and synced['tool_result']['tool_result']['filesModified'] >= 1
    assert 'local_revision_only' in explore(target, 'local_revision_only')
    assert '.codegraph' not in git(target, 'status', '--porcelain', '--untracked-files=all')
    assert '.codegraph' not in git(target, 'diff', '--cached', '--name-only')
    assert (workspace / '.work-bundle/project.yaml').read_bytes() == metadata
    assert {path.name: path.read_bytes() for path in hooks.iterdir()} == before_hooks
    assert not (home / '.codegraph').exists()
    state = ew.load_state(runtime, 'wb-test', 'nav', 'repo-main')
    assert state['git_identity'] == prepared['git_identity']
    assert state['execution_workspace_state']['codegraph']['operation'] == 'sync'
    assert (source / '.codegraph').is_dir()
    # The existing terminal/clean/ownership guard includes this local cache;
    # there is no graph-specific deletion owner or deletion of the source index.
    ew.mark_terminal(runtime, 'wb-test', 'nav', 'repo-main', lifecycle_status='discarded',
                     evidence='synthetic fixture lifecycle settled')
    try:
        ew.cleanup_owned(runtime, 'wb-test', 'nav', 'repo-main')
    except ew.ExecutionWorkspaceError as error:
        assert error.code == 'WB_EXECUTION_WORKSPACE_DIRTY'
    else:
        raise AssertionError('dirty work must not be cleaned')
    git(target, 'add', '-A')
    git(target, 'commit', '-qm', 'settled synthetic current changes')
    ew.cleanup_owned(runtime, 'wb-test', 'nav', 'repo-main')
    assert not target.exists() and (source / '.codegraph/codegraph.db').is_file()
    # Advancing baseline HEAD makes the stored observation stale until re-synced.
    git(source, 'add', 'library.py')
    git(source, 'commit', '-qm', 'advance baseline head')
    stale_obs = cg.inspect_codegraph(source, last_preparation=stored)
    assert stale_obs['status'] == 'stale' and stale_obs['reason'] == 'commit-drifted'
    assert stale_obs['synced_commit_id'] == baseline_head


def test_real_prepare_allows_tracked_vendor_without_exclude(tmp_path, monkeypatch):
    cli = shutil.which('codegraph')
    if cli is None:
        pytest.skip('Real CodeGraph navigation requires the optional installed CLI')
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setenv('CODEGRAPH_NO_WATCH', '1')
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    monkeypatch.setenv('CODEGRAPH_TELEMETRY', '0')
    monkeypatch.delenv('CODEGRAPH_DIR', raising=False)
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    source = repository(workspace, 'repo-main')
    (source / 'app.py').write_text('def main():\n    return 1\n')
    vendor_file = source / 'vendor/dep.py'
    vendor_file.parent.mkdir()
    vendor_file.write_text('def vendored():\n    return 2\n')
    git(source, 'add', '.')
    git(source, 'commit', '-qm', 'baseline with tracked vendor')
    head = git(source, 'rev-parse', 'HEAD')
    write_workspace_metadata_v4(workspace)
    config = home / '.work-bundle'
    config.mkdir()
    registry = config / 'projects.yaml'
    write_v4_registry(registry, workspace, source, observed_head=head)
    (config / 'bootstrap.yaml').write_text(yaml.safe_dump({
        'bootstrap_version': 'v1', 'authority': 'canonical', 'work_bundle_root': str(ROOT),
        'project_registry': str(registry), 'skill_registry': str(config / 'skills.yaml')}))
    run = subprocess.run([sys.executable, str(ROOT / 'scripts/wb.py'), 'prepare-codegraph',
                          '--project-root', str(source)], capture_output=True, text=True, timeout=150)
    assert run.returncode == 0, run.stdout + run.stderr
    result = json.loads(run.stdout)
    assert result['operation'] == 'init' and result['status'] == 'ready'
    assert result['synced_commit_id'] == head
    assert result['last_synced_at']
