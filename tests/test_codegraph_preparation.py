from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Load the native source owner with its sibling core before the orchestration
# imports, which intentionally install their own core under the same name.
sys.path.insert(0, str(ROOT / 'scripts/work-bundle'))
loaded_core = sys.modules.get('core')
if loaded_core is not None and Path(getattr(loaded_core, '__file__', '')).parent != ROOT / 'scripts/work-bundle':
    sys.modules.pop('core', None)
import project as source_owner
sys.path.insert(0, str(ROOT / "scripts/orchestration"))
import execution_context as ec
import review_runtime
from test_orchestration_repository_preflight import (
    repository, write_workspace_metadata_v4, write_v4_registry, use_registry,
)
import repository_preflight as rp

sys.path.append(str(ROOT / 'scripts/work-bundle'))
import codegraph as cg


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def test_no_index_supported_source_is_not_marker_capability(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    root = repository(workspace, "repo-main")
    (root / "current.py").write_text("def current(): return 1\n")
    registry = tmp_path / "registry.yaml"
    write_workspace_metadata_v4(workspace)
    write_v4_registry(registry, workspace, root, observed_head=git(root, "rev-parse", "HEAD"))
    use_registry(monkeypatch, registry)
    monkeypatch.setattr(cg, 'installed_distribution', lambda: {'verified': True, 'distribution': '@colbymchenry/codegraph', 'version': '1.1.3', 'reason': ''})
    monkeypatch.setattr(rp, '_codegraph_module', lambda: cg)
    observation = rp._metadata_repository_entries(workspace)[0]["codegraph"]
    assert observation["supported"] is True
    assert observation["index_present"] is False


@pytest.mark.parametrize('kind', ['worktree', 'commit'])
def test_generated_cache_rejected_by_constructor_and_direct_native_writer(tmp_path, monkeypatch, kind):
    root = repository(tmp_path)
    cache = root / ".codegraph/cache.json"
    cache.parent.mkdir()
    cache.write_text("{}")
    if kind == 'commit':
        git(root, 'add', '.codegraph/cache.json')
        git(root, 'commit', '-qm', 'synthetic tracked cache conflict')
    base = git(root, "rev-parse", "HEAD")
    with pytest.raises(SystemExit, match="GENERATED_CODEGRAPH"):
        ec.build_implementation_review_candidate(source_root=root, kind=kind,
            changed_paths=[".codegraph/cache.json"], **({'base_commit': base} if kind == 'worktree' else {'candidate_commit': base}))
    item = {"path": ".codegraph/cache.json", "state": "present",
            "sha256": hashlib.sha256(cache.read_bytes()).hexdigest()}
    target = {"kind": kind, "base_commit": base, "manifest": [item],
              "sha256": hashlib.sha256(f"present {item['sha256']}  {item['path']}\n".encode()).hexdigest()}
    data = {"target": target, "reviewer": {"agent_id": "reviewer"}, "implementor_agent_id": "worker"}
    writes = []
    monkeypatch.setattr(review_runtime, "_semantic_input", lambda *_: data)
    monkeypatch.setattr(review_runtime, "_validate_review_authority", lambda *_: None)
    monkeypatch.setattr(review_runtime, "_write", lambda *args: writes.append(args) or {"applied": True})
    args = argparse.Namespace(source_root=str(root), plan_id="plan", task_id="task")
    with pytest.raises(SystemExit, match="GENERATED_CODEGRAPH"):
        review_runtime.write_implementation_review(args)
    assert writes == []
    data["target"] = ec.build_implementation_review_candidate(source_root=root,
        kind="worktree", changed_paths=["tracked.txt"], base_commit=base)
    assert review_runtime.write_implementation_review(args) == {"applied": True}
    assert len(writes) == 1


@pytest.fixture
def graph_case(tmp_path, monkeypatch):
    root = repository(tmp_path)
    (root / 'current.py').write_text('def current(): return 1\n')
    monkeypatch.setattr(cg, 'installed_distribution', lambda: {
        'verified': True, 'distribution': '@colbymchenry/codegraph', 'version': '1.1.3', 'reason': ''})
    monkeypatch.setattr(cg, '_authorize_root', lambda *_: object())
    published = []
    monkeypatch.setattr(cg, '_publish_observation', lambda _context, _execution, result: published.append(json.loads(json.dumps(result))))
    return root, published


@pytest.mark.parametrize('kind,extension,supported', [
    ('native', '.py', True), ('native', '.tsx', True), ('specialized', '.vue', True),
    ('file_only', '.yaml', False), ('file_only', '.xml', False), ('native', '.m', False)])
def test_profile_distinguishes_meaningful_and_limited_tracking(graph_case, kind, extension, supported):
    root, _ = graph_case
    (root / 'current.py').unlink()
    (root / ('item' + extension)).write_text('synthetic\n')
    measured = cg.inspect_codegraph(root)
    assert measured['supported'] is supported
    assert measured['coverage'][kind]


def test_mixed_coverage_and_override_are_disclosed(graph_case):
    root, _ = graph_case
    (root / 'foreign.ex').write_text('synthetic\n')
    measured = cg.inspect_codegraph(root)
    assert measured['supported'] and measured['coverage']['uncovered_extensions'] == ['.ex']
    (root / 'codegraph.json').write_text(json.dumps({'extensions': {'.ex': 'python'}}))
    measured = cg.inspect_codegraph(root)
    assert not measured['supported'] and measured['reason'] == 'project-config-unverified'


@pytest.mark.parametrize('reason', ['cli-unavailable', 'version-unverified', 'runtime-unverified', 'installation-unverified'])
def test_unverified_installation_never_invokes_tool(graph_case, monkeypatch, reason):
    root, published = graph_case
    monkeypatch.setattr(cg, 'installed_distribution', lambda: {'verified': False, 'reason': reason})
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: pytest.fail('tool must not run'))
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'skipped' and result['reason'] == reason
    assert not (root / '.codegraph').exists()
    assert published[-1]['reason'] == reason


def test_initialization_preserves_authored_ignores_and_reports_sdk_result(graph_case, monkeypatch):
    root, published = graph_case
    (root / '.gitignore').write_text('authored/\n')
    exclude = root / '.git/info/exclude'
    original = exclude.read_bytes()
    def run(root, _distribution, operation, _timeout):
        assert operation == 'init'
        assert git(root, 'check-ignore', '.codegraph/codegraph.db') == '.codegraph/codegraph.db'
        (root / '.codegraph').mkdir()
        (root / '.codegraph/codegraph.db').write_text('fixture database')
        return {'root': str(root), 'exit_code': 0, 'tool_result': {'success': True, 'errors': []}}
    monkeypatch.setattr(cg, '_run_sdk', run)
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'init' and result['status'] == 'ready'
    assert result['tool_result']['tool_result']['success'] is True
    assert exclude.read_bytes().startswith(original)
    assert (root / '.gitignore').read_text() == 'authored/\n'
    assert '.codegraph' not in git(root, 'status', '--porcelain', '--untracked-files=all')
    assert published[-1]['effects']['index_path_present']


@pytest.mark.parametrize('case,reason', [
    ('lock', 'index-lock-unavailable'), ('parser', 'indexing-errors'),
    ('invalid', 'tool-failed'), ('timeout', 'tool-timeout'), ('failure', 'actual-tool-failure')])
def test_tool_failure_preserves_measured_partial_effects(graph_case, monkeypatch, case, reason):
    root, published = graph_case
    if case == 'lock':
        (root / '.codegraph').mkdir()
        (root / '.codegraph/codegraph.db').write_text('fixture')
    def run(root, _distribution, operation, _timeout):
        if not (root / '.codegraph').exists():
            (root / '.codegraph').mkdir()
        if case == 'timeout':
            raise subprocess.TimeoutExpired(['sdk'], 1)
        tool = ({'filesChecked': 0, 'durationMs': 0, 'filesAdded': 0, 'filesModified': 0,
                 'filesRemoved': 0, 'nodesUpdated': 0} if case == 'lock' else
                {'success': True, 'errors': [{'severity': 'error', 'message': 'parser failed'}]})
        if case == 'invalid':
            tool = {}
        return {'root': str(root), 'exit_code': 1 if case == 'failure' else 0,
                'error': 'actual-tool-failure' if case == 'failure' else '', 'tool_result': tool}
    monkeypatch.setattr(cg, '_run_sdk', run)
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'failed' and result['reason'] == reason
    assert result['effects']['index_path_present']
    assert published[-1]['operation'] == 'failed'


def test_successful_sync_unchanged_is_not_empty_watcher_state(graph_case, monkeypatch):
    root, _ = graph_case
    (root / '.codegraph').mkdir()
    (root / '.codegraph/codegraph.db').write_text('fixture')
    tool = {'filesChecked': 1, 'durationMs': 1, 'filesAdded': 0, 'filesModified': 0, 'filesRemoved': 0, 'nodesUpdated': 0}
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: {'root': str(root), 'exit_code': 0, 'tool_result': tool})
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'unchanged' and result['tool_result']['tool_result'] == tool


@pytest.mark.parametrize('conflict', ['tracked-cache', 'tracked-protected', 'unignored-protected', 'linked-root', 'linked-index', 'index-collision', 'linked-source', 'nested-repo', 'custom-dir'])
def test_effects_refused_before_any_write(graph_case, monkeypatch, conflict, tmp_path):
    root, published = graph_case
    selected = root
    if conflict.startswith('tracked') or conflict == 'unignored-protected':
        relative = '.codegraph/item.py' if conflict == 'tracked-cache' else 'credentials/synthetic.py'
        path = root / relative
        path.parent.mkdir()
        path.write_text('SYNTHETIC_DO_NOT_READ\n')
        if conflict.startswith('tracked'):
            git(root, 'add', relative)
    elif conflict == 'linked-root':
        selected = tmp_path / 'link'
        selected.symlink_to(root, target_is_directory=True)
    elif conflict == 'linked-index':
        (root / '.codegraph').symlink_to(tmp_path / 'missing')
    elif conflict == 'index-collision':
        (root / '.codegraph').mkdir()
    elif conflict == 'linked-source':
        (root / 'linked.py').symlink_to(tmp_path / 'missing')
    elif conflict == 'nested-repo':
        nested = root / 'nested'
        nested.mkdir()
        git(nested, 'init', '-q')
    else:
        monkeypatch.setenv('CODEGRAPH_DIR', '.other-cache')
    before = git(root, 'status', '--porcelain', '--untracked-files=all')
    exclude = (root / '.git/info/exclude').read_bytes()
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: pytest.fail('must refuse pre-write'))
    result = cg.prepare_codegraph(selected)
    assert result['operation'] == 'skipped' and result['reason']
    assert published == []
    assert (root / '.git/info/exclude').read_bytes() == exclude
    assert git(root, 'status', '--porcelain', '--untracked-files=all') == before
    assert 'SYNTHETIC_DO_NOT_READ' not in json.dumps(result)


def test_sdk_adapter_uses_public_no_hook_no_watch_entrypoint():
    assert 'CodeGraph.init(root, {index:false})' in cg.SDK_SCRIPT
    assert 'graph.indexAll()' in cg.SDK_SCRIPT and 'graph.sync()' in cg.SDK_SCRIPT
    assert 'graph.close()' in cg.SDK_SCRIPT
    assert '.watch(' not in cg.SDK_SCRIPT and 'fileLock' not in cg.SDK_SCRIPT


def test_sampled_names_do_not_make_supported_large_root_unsupported(graph_case, monkeypatch):
    root, _ = graph_case
    monkeypatch.setattr(cg, '_git', lambda *_: 'current.py\0' + '\0'.join(f'file-{index}.txt' for index in range(4200)))
    result = cg.inspect_codegraph(root)
    assert result['supported'] and result['coverage']['uncovered_unknown']
    assert result['coverage']['bounded'] is False


def test_authored_safe_exclusions_preserve_tracked_vendor_and_protected_paths(graph_case, monkeypatch):
    root, _ = graph_case
    for directory in ('vendor', 'credentials'):
        path = root / directory / 'synthetic.py'
        path.parent.mkdir()
        path.write_text('SYNTHETIC_DO_NOT_READ\n')
        git(root, 'add', str(path.relative_to(root)))
    configuration = json.dumps({'exclude': ['vendor/**', 'credentials/**']})
    (root / 'codegraph.json').write_text(configuration)
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: {'root': str(root), 'exit_code': 0,
                                                 'tool_result': {'success': True, 'errors': []}})
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'init'
    assert (root / 'codegraph.json').read_text() == configuration
    assert 'SYNTHETIC_DO_NOT_READ' not in json.dumps(result)


def test_later_exclusion_negation_is_unverified_scope_not_unsupported_source(graph_case, monkeypatch):
    root, published = graph_case
    path = root / 'credentials/synthetic.py'
    path.parent.mkdir()
    path.write_text('SYNTHETIC_DO_NOT_READ\n')
    git(root, 'add', 'credentials/synthetic.py')
    config = json.dumps({'exclude': ['credentials/**', '!credentials/**']})
    (root / 'codegraph.json').write_text(config)
    before = (root / '.git/info/exclude').read_bytes()
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: pytest.fail('negated protection must refuse before SDK'))
    result = cg.prepare_codegraph(root)
    assert result['supported'] is True and result['operation'] == 'skipped'
    assert result['reason'] == 'exclusion-semantics-unverified' and result['status'] == 'not-ready'
    assert not (root / '.codegraph').exists() and published == []
    assert (root / '.git/info/exclude').read_bytes() == before
    assert (root / 'codegraph.json').read_text() == config
    assert 'SYNTHETIC_DO_NOT_READ' not in json.dumps(result)


def test_authored_cache_reinclusion_refuses_before_ignore_or_tool_effect(graph_case, monkeypatch):
    root, _ = graph_case
    (root / '.gitignore').write_text('!.codegraph/\n')
    before = (root / '.git/info/exclude').read_bytes()
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: pytest.fail('no tool effect'))
    result = cg.prepare_codegraph(root)
    assert result['reason'] == 'generated-state-not-ignored'
    assert (root / '.git/info/exclude').read_bytes() == before
    assert not (root / '.codegraph').exists()


def test_source_owner_capability_and_legacy_no_index_shape(graph_case):
    root, _ = graph_case
    state = source_owner._source_repository_state(root)
    assert state['codegraph']['supported']
    assert not state['codegraph']['index_present']
    assert state['codegraph']['status'] == 'not-indexed'


@pytest.mark.parametrize('form', ['bundled', 'package-bin'])
@pytest.mark.parametrize('version,major,verified,compat,reason,has_warning', [
    ('1.1.2', 22, False, 'unverified', 'version-unverified', False),
    ('1.1.3', 22, True, 'verified', '', False),
    ('1.2.0', 22, True, 'compatible', '', True),
    ('2.0.0', 22, False, 'unverified', 'version-unverified', False),
    ('1.2.0-rc.1', 22, False, 'unverified', 'version-unverified', False),
    ('1.1.3', 25, False, 'unverified', 'runtime-unverified', False),
    ('1.2.0', 25, False, 'unverified', 'runtime-unverified', False),
])
def test_supported_installation_forms_and_runtime_follow_profile(
    tmp_path, monkeypatch, form, version, major, verified, compat, reason, has_warning
):
    package = tmp_path / 'release/lib'
    (package / 'dist/bin').mkdir(parents=True)
    (package / 'package.json').write_text(json.dumps({'name': '@colbymchenry/codegraph', 'version': version, 'main': 'dist/index.js'}))
    (package / 'dist/index.js').write_text('synthetic public main')
    node = tmp_path / 'release/node'
    node.write_text('synthetic executable fixture; never invoked')
    cli = tmp_path / 'release/bin/codegraph' if form == 'bundled' else package / 'dist/bin/codegraph.js'
    cli.parent.mkdir(exist_ok=True)
    cli.write_text('synthetic package launcher; never invoked')
    monkeypatch.setattr(cg.shutil, 'which', lambda name: str(cli if name == 'codegraph' else node))
    monkeypatch.setattr(cg.subprocess, 'run', lambda argv, **_: subprocess.CompletedProcess(argv, 0, f'v{major}.0.0\n', ''))
    measured = cg.installed_distribution()
    assert measured['verified'] is verified
    assert measured['compatibility'] == compat
    assert measured['reason'] == reason
    assert bool(measured.get('warning')) is has_warning
    assert measured['package_root'] == str(package)


@pytest.mark.parametrize('non_source_dir', ['vendor', 'dist', 'build', 'node_modules'])
def test_tracked_non_source_dirs_allow_preparation_while_excluded_from_extension_sampling(
    graph_case, monkeypatch, non_source_dir
):
    root, published = graph_case
    tracked_dep = root / non_source_dir / 'dep.go'
    tracked_dep.parent.mkdir(parents=True)
    tracked_dep.write_text('package dep\n')
    git(root, 'add', str(tracked_dep.relative_to(root)))
    git(root, 'commit', '-qm', f'track {non_source_dir}')

    observed = cg.inspect_codegraph(root)
    assert observed['supported'] is True
    assert 'python' in observed['coverage']['native']
    assert 'go' not in observed['coverage']['native']

    def run(target, _distribution, operation, _timeout):
        assert operation == 'init'
        (target / '.codegraph').mkdir()
        (target / '.codegraph/codegraph.db').write_text('fixture database')
        return {'root': str(target), 'exit_code': 0, 'tool_result': {'success': True, 'errors': []}}

    monkeypatch.setattr(cg, '_run_sdk', run)
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'init' and result['status'] == 'ready'
    assert published[-1]['operation'] == 'init'


def test_only_non_source_dir_files_do_not_claim_meaningful_coverage(graph_case):
    root, _ = graph_case
    (root / 'current.py').unlink()
    vendor_py = root / 'vendor/lib.py'
    vendor_py.parent.mkdir()
    vendor_py.write_text('def vendored(): return 1\n')
    git(root, 'add', 'vendor/lib.py')
    observed = cg.inspect_codegraph(root)
    assert observed['supported'] is False
    assert observed['coverage']['native'] == []
    assert observed['reason'] == 'no-meaningful-source-coverage'


@pytest.mark.parametrize('secret_rel', [
    '.work-bundle/state.py',
    'secrets/token.py',
    '.env',
    '.env.local',
    'certs/dev.pem',
])
def test_protected_secret_paths_remain_blocked_before_write(graph_case, monkeypatch, secret_rel):
    root, published = graph_case
    secret = root / secret_rel
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text('SYNTHETIC_SECRET_VALUE\n')
    git(root, 'add', secret_rel)
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: pytest.fail('protected secret must block SDK'))
    result = cg.prepare_codegraph(root)
    assert result['operation'] == 'skipped'
    assert result['reason'] == 'protected-or-generated-git-visible-path'
    assert published == []
    assert not (root / '.codegraph').exists()


def test_prepare_and_inspect_synced_commit_freshness_lifecycle(graph_case, monkeypatch):
    root, published = graph_case
    head_initial = git(root, 'rev-parse', 'HEAD')

    def run_init(target, _distribution, operation, _timeout):
        assert operation == 'init'
        (target / '.codegraph').mkdir()
        (target / '.codegraph/codegraph.db').write_text('fixture database')
        return {'root': str(target), 'exit_code': 0, 'tool_result': {'success': True, 'errors': []}}

    monkeypatch.setattr(cg, '_run_sdk', run_init)
    prepared = cg.prepare_codegraph(root)
    assert prepared['operation'] == 'init' and prepared['status'] == 'ready'
    assert prepared['synced_commit_id'] == head_initial
    assert prepared['last_synced_at']
    assert published[-1]['synced_commit_id'] == head_initial
    assert published[-1]['last_synced_at'] == prepared['last_synced_at']

    # No stored preparation -> unknown (synced-commit-unrecorded)
    unknown = cg.inspect_codegraph(root)
    assert unknown['index_present'] is True
    assert unknown['status'] == 'unknown'
    assert unknown['reason'] == 'synced-commit-unrecorded'
    assert unknown['synced_commit_id'] == ''

    # Legacy stored preparation without synced_commit_id -> unknown
    legacy_unknown = cg.inspect_codegraph(root, last_preparation={'operation': 'init', 'status': 'ready'})
    assert legacy_unknown['status'] == 'unknown'
    assert legacy_unknown['reason'] == 'synced-commit-unrecorded'

    # Matching HEAD -> fresh
    fresh = cg.inspect_codegraph(root, last_preparation=published[-1])
    assert fresh['index_present'] is True
    assert fresh['status'] == 'fresh'
    assert fresh['reason'] == ''
    assert fresh['synced_commit_id'] == head_initial
    assert fresh['last_synced_at'] == prepared['last_synced_at']

    # Advance HEAD -> stale (commit-drifted)
    (root / 'next.py').write_text('def next_fn(): return 2\n')
    git(root, 'add', 'next.py')
    git(root, 'commit', '-qm', 'advance head')
    head_next = git(root, 'rev-parse', 'HEAD')
    assert head_next != head_initial

    stale = cg.inspect_codegraph(root, last_preparation=published[-1])
    assert stale['index_present'] is True
    assert stale['status'] == 'stale'
    assert stale['reason'] == 'commit-drifted'
    assert stale['synced_commit_id'] == head_initial
    assert stale['last_synced_at'] == prepared['last_synced_at']

    # Sync at new HEAD -> records new synced_commit_id -> fresh again
    tool = {'filesChecked': 2, 'durationMs': 5, 'filesAdded': 1, 'filesModified': 0, 'filesRemoved': 0, 'nodesUpdated': 1}
    monkeypatch.setattr(cg, '_run_sdk', lambda *_: {'root': str(root), 'exit_code': 0, 'tool_result': tool})
    synced = cg.prepare_codegraph(root)
    assert synced['operation'] == 'sync' and synced['status'] == 'ready'
    assert synced['synced_commit_id'] == head_next
    refreshed = cg.inspect_codegraph(root, last_preparation=published[-1])
    assert refreshed['status'] == 'fresh'
    assert refreshed['reason'] == ''
    assert refreshed['synced_commit_id'] == head_next


def test_compatible_minor_version_prepares_with_advisory_warning(graph_case, monkeypatch):
    root, published = graph_case
    warning = 'CodeGraph 1.2.0 is compatible (>=1.1.3 <2.0.0) but not the exact verified version (1.1.3)'
    monkeypatch.setattr(cg, 'installed_distribution', lambda: {
        'verified': True,
        'compatibility': 'compatible',
        'warning': warning,
        'distribution': '@colbymchenry/codegraph',
        'version': '1.2.0',
        'node_major': 22,
        'reason': '',
    })
    inspected = cg.inspect_codegraph(root)
    assert inspected['supported'] is True
    assert inspected['compatibility'] == 'compatible'
    assert inspected['compatibility_warning'] == warning

    def run(target, _distribution, operation, _timeout):
        (target / '.codegraph').mkdir()
        (target / '.codegraph/codegraph.db').write_text('fixture database')
        return {'root': str(target), 'exit_code': 0, 'tool_result': {'success': True, 'errors': []}}

    monkeypatch.setattr(cg, '_run_sdk', run)
    prepared = cg.prepare_codegraph(root)
    assert prepared['operation'] == 'init' and prepared['status'] == 'ready'
    assert prepared['compatibility'] == 'compatible'
    assert prepared['compatibility_warning'] == warning
    assert published[-1]['compatibility'] == 'compatible'
    assert published[-1]['compatibility_warning'] == warning


def test_compatibility_profile_uses_immutable_v2_and_preserves_v1():
    import jsonschema
    import yaml

    profile = cg.compatibility_profile()
    assert profile['schema_version'] == 2
    assert profile['verified_version'] == '1.1.3'
    assert profile['version_range'] == {'minimum': '1.1.3', 'maximum_exclusive': '2.0.0'}

    v1_profile = yaml.safe_load((ROOT / 'references/codegraph-compatibility-v1.yaml').read_text())
    v1_schema = json.loads((ROOT / 'references/codegraph-compatibility-v1.schema.json').read_text())
    jsonschema.Draft202012Validator(v1_schema).validate(v1_profile)
    assert v1_profile['schema_version'] == 1 and v1_profile['version'] == '1.1.3'


def test_codegraph_docs_reference_v2_and_host_mcp():
    rule_text = (ROOT / 'rules/agent-codegraph-first.md').read_text(encoding='utf-8')
    assert 'references/codegraph-compatibility-v2.yaml' in rule_text
    assert 'codegraph-compatibility-v1.yaml' not in rule_text
    assert 'codegraph_explore' in rule_text
    assert len(rule_text.split()) <= 450

    skill_text = (ROOT / 'skills/orch-execute-plan/SKILL.md').read_text(encoding='utf-8')
    assert 'references/codegraph-compatibility-v2.yaml' in skill_text
    assert 'codegraph-compatibility-v1.yaml' not in skill_text

    agents_text = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
    assert 'references/codegraph-compatibility-v2.yaml' in agents_text
    assert 'codegraph-compatibility-v1.yaml' not in agents_text
