from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WB_SCRIPTS = REPO_ROOT / 'scripts/work-bundle'
KS_SCRIPTS = REPO_ROOT / 'scripts/keep-summarizing'
sys.path.insert(0, str(WB_SCRIPTS))
import infrastructure


def _bootstrap_text(extra: str = '') -> str:
    return (
        'bootstrap_version: v1\n'
        'authority: canonical\n'
        f'work_bundle_root: {REPO_ROOT}\n'
        'project_registry: "$work_bundle_config_root/registry/projects.yaml"\n'
        'skill_registry: "$work_bundle_config_root/registry/skill-registry.yaml"\n'
        + extra
    )


def _workspace_metadata(knowledge: object = None, extra_yaml: str = '') -> str:
    doc: dict[str, object] = {
        'metadata_version': 4,
        'authority': 'canonical',
        'workspace': {'id': 'wb-lang-test', 'slug': 'lang-test', 'mode': 'multi-repository'},
        'control_plane': {
            'schema_version': 1,
            'repository': {'remote': 'https://example.invalid/control-plane.git'},
            'sync_policy': {'mode': 'manual'},
        },
        'source_repositories': [
            {
                'id': 'app',
                'role': 'source',
                'workspace_binding': {'type': 'member', 'name': 'app'},
                'default_branch': 'main',
                'materialization': {'required': True},
                'operation_policy': 'inherit',
                'remote': {'canonical': 'https://example.invalid/app.git', 'aliases': []},
            }
        ],
    }
    text = yaml.safe_dump(doc, sort_keys=False)
    if knowledge is not None:
        text += yaml.safe_dump({'knowledge': knowledge}, sort_keys=False)
    return text + extra_yaml


def _setup_workspace(tmp_path: Path, *, global_knowledge=None, workspace_knowledge=None) -> tuple[Path, Path]:
    home = tmp_path / 'home'
    config = home / '.work-bundle'
    workspace = tmp_path / 'workspace'
    (config / 'registry').mkdir(parents=True, exist_ok=True)
    (workspace / '.work-bundle').mkdir(parents=True, exist_ok=True)
    (workspace / 'app').mkdir(parents=True, exist_ok=True)
    extra = yaml.safe_dump({'knowledge': global_knowledge}, sort_keys=False) if global_knowledge is not None else ''
    (config / 'bootstrap.yaml').write_text(_bootstrap_text(extra), encoding='utf-8')
    (config / 'registry/projects.yaml').write_text(
        yaml.safe_dump(
            {
                'registry_schema_version': 1,
                'projects': [],
                'device_bindings': {
                    'wb-lang-test': {
                        'workspace_root': str(workspace.resolve()),
                        'repositories': {'app': {'project_root': str((workspace / 'app').resolve())}},
                    }
                },
            },
            sort_keys=False,
        ),
        encoding='utf-8',
    )
    (workspace / '.work-bundle/project.yaml').write_text(
        _workspace_metadata(workspace_knowledge), encoding='utf-8'
    )
    return config, workspace


def _run_ks(args: list[str], *, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os
    env = os.environ.copy()
    env['WORK_BUNDLE_INVOCATION_LOG'] = '0'
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / 'scripts/ks.py'), *args],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )


def _run_wb(args: list[str], *, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os
    env = os.environ.copy()
    env['WORK_BUNDLE_INVOCATION_LOG'] = '0'
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / 'scripts/wb.py'), *args],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )


def test_policy_loader_uses_exact_infrastructure_owner() -> None:
    spec = importlib.util.spec_from_file_location('knowledge_bound_infrastructure', WB_SCRIPTS / 'infrastructure.py')
    assert spec and spec.loader
    owner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = owner
    spec.loader.exec_module(owner)
    policy = owner.knowledge_policy_module()
    assert policy.InfrastructureError is owner.InfrastructureError
    assert policy is owner.knowledge_policy_module()
    assert policy is not infrastructure.knowledge_policy_module()


def test_precedence_standalone_and_mixed_invalid_scopes(tmp_path: Path) -> None:
    kp = infrastructure.knowledge_policy_module()

    # Fallback default en when both scopes omit knowledge
    config, workspace = _setup_workspace(tmp_path / 'default')
    res = kp.effective_policy(workspace, config)
    assert (res['language'], res['source'], res['valid']) == ('en', 'default', True)
    assert res['index_compatibility']['status'] == 'compatible'
    assert res['index_compatibility']['warning'] is None

    # Global en-US applies when workspace omits knowledge
    config, workspace = _setup_workspace(tmp_path / 'global', global_knowledge={'schema_version': 1, 'language': 'en-US'})
    res = kp.effective_policy(workspace, config)
    assert (res['language'], res['source'], res['valid']) == ('en-US', 'global', True)
    assert res['index_compatibility']['status'] == 'compatible'

    # Workspace override wins over global and resolves language-keyed compatible profile
    config, workspace = _setup_workspace(
        tmp_path / 'ws-override',
        global_knowledge={'schema_version': 1, 'language': 'en'},
        workspace_knowledge={'schema_version': 1, 'language': 'zh-CN'},
    )
    res = kp.effective_policy(workspace, config)
    assert (res['language'], res['source'], res['valid']) == ('zh-CN', 'workspace', True)
    assert res['index_compatibility']['status'] == 'compatible'
    assert res['index_compatibility']['embedding_model'] == 'BAAI/bge-small-zh-v1.5'
    assert res['index_compatibility']['dimensions'] == 512
    assert res['index_compatibility']['fts_tokenizer'] == 'trigram'
    assert res['index_compatibility']['warning'] is None

    # Standalone workspace_root=None treats workspace scope as absent
    standalone = kp.effective_policy(None, config)
    assert (standalone['language'], standalone['source'], standalone['valid']) == ('en', 'global', True)
    assert standalone['workspace']['present'] is False and standalone['workspace']['path'] is None

    # Workspace invalid while global is valid -> resolves to global valid scope with valid=False
    config, workspace = _setup_workspace(
        tmp_path / 'ws-invalid',
        global_knowledge={'schema_version': 1, 'language': 'fr'},
        workspace_knowledge={'schema_version': 1, 'language': 'en-us'},  # non-canonical casing rejected
    )
    res = kp.effective_policy(workspace, config)
    assert (res['language'], res['source'], res['valid']) == ('fr', 'global', False)
    assert res['workspace']['valid'] is False and res['global']['valid'] is True
    assert res['workspace']['diagnostics']

    # Global invalid while workspace is valid -> resolves to workspace valid scope with valid=False
    config, workspace = _setup_workspace(
        tmp_path / 'global-invalid',
        global_knowledge={'schema_version': 99, 'language': 'en'},
        workspace_knowledge={'schema_version': 1, 'language': 'de'},
    )
    res = kp.effective_policy(workspace, config)
    assert (res['language'], res['source'], res['valid']) == ('de', 'workspace', False)
    assert res['global']['valid'] is False and res['workspace']['valid'] is True
    assert res['global']['diagnostics']


@pytest.mark.parametrize('bad_tag', ['EN', 'en-us', 'zh_CN', 'english', '', '123', 'en-US;rm', 'en\n'])
def test_schema_rejects_noncanonical_and_redacts_invalid_values(bad_tag: str) -> None:
    with pytest.raises(infrastructure.InfrastructureError) as exc:
        infrastructure.validate_infrastructure_document(
            {'schema_version': 1, 'language': bad_tag},
            family='knowledge-settings',
        )
    assert exc.value.code == 'WB_INFRASTRUCTURE_SCHEMA_INVALID'
    if bad_tag.strip():
        assert bad_tag.strip() not in str(exc.value) or bad_tag == 'en\n'
        assert bad_tag not in str(exc.value)


def test_setter_surgical_update_clear_idempotency_and_guards(tmp_path: Path, capsys, monkeypatch) -> None:
    kp = infrastructure.knowledge_policy_module()
    config, workspace = _setup_workspace(tmp_path)
    bootstrap = config / 'bootstrap.yaml'
    prefix = '# header comment\n' + _bootstrap_text()
    suffix = '# trailing comment\ncustom: "keep"\n'
    bootstrap.write_text(prefix + suffix, encoding='utf-8')

    # Global set appends cleanly and is idempotent
    assert kp.cmd_set_knowledge_language(['--scope', 'global', '--language', 'en', '--config-root', str(config)]) == 0
    assert bootstrap.read_text().startswith(prefix + suffix)
    assert yaml.safe_load(bootstrap.read_text())['knowledge'] == {'schema_version': 1, 'language': 'en'}
    first_bytes = bootstrap.read_bytes()
    assert kp.cmd_set_knowledge_language(['--scope', 'global', '--language', 'en', '--config-root', str(config)]) == 0
    assert bootstrap.read_bytes() == first_bytes
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['changed_files'] == []

    # Global --clear is refused
    with pytest.raises(infrastructure.InfrastructureError) as exc:
        kp.cmd_set_knowledge_language(['--scope', 'global', '--clear', '--config-root', str(config)])
    assert exc.value.code == 'WB_KNOWLEDGE_SETTINGS_INVALID_SCOPE'

    # Workspace --clear when absent is an idempotent no-op
    project_yaml = workspace / '.work-bundle/project.yaml'
    ws_before = project_yaml.read_bytes()
    assert kp.cmd_set_knowledge_language(['--scope', 'workspace', '--clear', '--workspace-root', str(workspace)]) == 0
    assert project_yaml.read_bytes() == ws_before
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['changed_files'] == []

    # Workspace block/flow replacement and removal at top, middle, and end preserve adjacent comments
    for position in ('top', 'middle', 'end'):
        for style in ('block', 'flow'):
            block = 'knowledge:\n  schema_version: 1\n  language: ja\n' if style == 'block' else 'knowledge: {schema_version: 1, language: ja} # inline\n'
            base = _workspace_metadata()
            if position == 'top':
                content = block + '# keep comment\n' + base
            elif position == 'middle':
                lines = base.splitlines(keepends=True)
                content = ''.join(lines[:2]) + block + '# keep comment\n' + ''.join(lines[2:])
            else:
                content = base + '# keep comment\n' + block
            project_yaml.write_text(content, encoding='utf-8')
            assert kp.cmd_set_knowledge_language(['--scope', 'workspace', '--language', 'fr', '--workspace-root', str(workspace)]) == 0
            updated = project_yaml.read_text(encoding='utf-8')
            assert '# keep comment\n' in updated
            assert yaml.safe_load(updated)['knowledge'] == {'schema_version': 1, 'language': 'fr'}
            assert kp.cmd_set_knowledge_language(['--scope', 'workspace', '--clear', '--workspace-root', str(workspace)]) == 0
            cleared = project_yaml.read_text(encoding='utf-8')
            assert '# keep comment\n' in cleared
            assert 'knowledge' not in yaml.safe_load(cleared)

    # CAS check refuses concurrent intervening write
    project_yaml.write_text(_workspace_metadata(), encoding='utf-8')
    orig_replace = kp._replace_settings
    def concurrent_write(text, settings_obj):
        project_yaml.write_text(text + 'external_marker: true\n', encoding='utf-8')
        return orig_replace(text, settings_obj)
    monkeypatch.setattr(kp, '_replace_settings', concurrent_write)
    with pytest.raises(infrastructure.InfrastructureError) as exc:
        kp.cmd_set_knowledge_language(['--scope', 'workspace', '--language', 'de', '--workspace-root', str(workspace)])
    assert exc.value.code == 'WB_KNOWLEDGE_SETTINGS_CHANGED'
    monkeypatch.setattr(kp, '_replace_settings', orig_replace)

    # Refuses overwriting or clearing unknown stored schema_version
    project_yaml.write_text(_workspace_metadata({'schema_version': 99, 'language': 'en'}), encoding='utf-8')
    before_unknown = project_yaml.read_bytes()
    with pytest.raises(infrastructure.InfrastructureError):
        kp.cmd_set_knowledge_language(['--scope', 'workspace', '--language', 'en', '--workspace-root', str(workspace)])
    with pytest.raises(infrastructure.InfrastructureError):
        kp.cmd_set_knowledge_language(['--scope', 'workspace', '--clear', '--workspace-root', str(workspace)])
    assert project_yaml.read_bytes() == before_unknown

    # Refuses YAML alias
    bootstrap.write_text(
        _bootstrap_text('shared: &lang {schema_version: 1, language: en}\nknowledge: *lang\n'),
        encoding='utf-8',
    )
    before_alias = bootstrap.read_bytes()
    with pytest.raises(infrastructure.InfrastructureError) as exc:
        kp.cmd_set_knowledge_language(['--scope', 'global', '--language', 'fr', '--config-root', str(config)])
    assert exc.value.code == 'WB_KNOWLEDGE_SETTINGS_PATH_INVALID'
    assert bootstrap.read_bytes() == before_alias


@pytest.mark.parametrize('force', [False, True])
def test_bootstrap_refresh_preserves_custom_and_unknown_knowledge_without_duplicate_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force: bool
) -> None:
    import bootstrap_config

    config, workspace = _setup_workspace(
        tmp_path,
        global_knowledge={'schema_version': 1, 'language': 'zh-CN'},
    )
    (config / 'bootstrap.yaml').write_text(
        (config / 'bootstrap.yaml').read_text(encoding='utf-8')
        + 'sprint:\n  schema_version: 1\n  enabled: false\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(bootstrap_config, 'work_bundle_config_root', lambda: config)
    res = bootstrap_config.migrate_work_bundle_config(force=force)
    assert res['status'] == 'ok'
    parsed = infrastructure.parse_yaml_mapping(
        (config / 'bootstrap.yaml').read_text(encoding='utf-8'),
        source='bootstrap.yaml',
    )
    assert parsed['knowledge'] == {'schema_version': 1, 'language': 'zh-CN'}
    assert parsed['sprint'] == {'schema_version': 1, 'enabled': False}

    # Unknown future version is also preserved without duplicate keys
    (config / 'bootstrap.yaml').write_text(
        _bootstrap_text('knowledge:\n  schema_version: 99\n  language: custom\n'),
        encoding='utf-8',
    )
    assert bootstrap_config.migrate_work_bundle_config(force=True)['status'] == 'ok'
    parsed_unknown = infrastructure.parse_yaml_mapping(
        (config / 'bootstrap.yaml').read_text(encoding='utf-8'),
        source='bootstrap.yaml',
    )
    assert parsed_unknown['knowledge'] == {'schema_version': 99, 'language': 'custom'}
    assert infrastructure.knowledge_policy_module().effective_policy(workspace, config)['valid'] is False


def test_install_force_preserves_knowledge_and_sprint_without_duplicate_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = importlib.util.spec_from_file_location('wb_installer_lang_test', REPO_ROOT / 'bin/install.py')
    assert spec and spec.loader
    installer = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = installer
    spec.loader.exec_module(installer)

    home = tmp_path / 'home'
    config = home / '.work-bundle'
    config.mkdir(parents=True)
    bootstrap_path = config / 'bootstrap.yaml'
    bootstrap_path.write_text(
        installer._bootstrap_content(
            (REPO_ROOT / 'references/assets/template/bootstrap.yaml').read_bytes()
        ).decode('utf-8').replace('language: en', 'language: ja')
        + 'sprint:\n  schema_version: 1\n  enabled: false\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(Path, 'home', staticmethod(lambda: home))
    monkeypatch.setattr(installer, '_run_skill_preview', lambda *a, **k: installer.SkillEffect((), ()))
    args = installer.build_parser().parse_args(['--force', '--perspectives', 'bundled'])
    plan = installer.build_effect_plan(args)
    bootstrap_effect = next(e for e in plan.effects if isinstance(e, installer.FileEffect) and e.path == bootstrap_path)
    parsed = infrastructure.parse_yaml_mapping(bootstrap_effect.content.decode('utf-8'), source='bootstrap.yaml')
    assert parsed['knowledge'] == {'schema_version': 1, 'language': 'ja'}
    assert parsed['sprint'] == {'schema_version': 1, 'enabled': False}


def test_ks_cli_language_policy_query_mutate_doctor_and_breakdown(tmp_path: Path) -> None:
    config, workspace = _setup_workspace(
        tmp_path,
        global_knowledge={'schema_version': 1, 'language': 'en'},
        workspace_knowledge={'schema_version': 1, 'language': 'zh-CN'},
    )
    knowledge_root = workspace / '.work-bundle/knowledge'
    (knowledge_root / 'notes/development-design/architecture/decisions').mkdir(parents=True)
    (knowledge_root / 'indexes').mkdir(parents=True)

    app_dir = workspace / 'app'
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(app_dir)], check=True)
    subprocess.run(['git', '-C', str(app_dir), 'config', 'user.email', 'test@example.invalid'], check=True)
    subprocess.run(['git', '-C', str(app_dir), 'config', 'user.name', 'Test'], check=True)
    (app_dir / 'README.md').write_text('fixture\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(app_dir), 'add', 'README.md'], check=True)
    subprocess.run(['git', '-C', str(app_dir), 'commit', '-q', '-m', 'init'], check=True)
    head = subprocess.run(['git', '-C', str(app_dir), 'rev-parse', 'HEAD'], text=True, capture_output=True, check=True).stdout.strip()
    common_dir = str((app_dir / '.git').resolve())
    (config / 'registry/projects.yaml').write_text(
        yaml.safe_dump(
            {
                'registry_schema_version': 1,
                'projects': [],
                'device_bindings': {
                    'wb-lang-test': {
                        'slug': 'lang-test',
                        'workspace_root': str(workspace.resolve()),
                        'control_plane_path': str((workspace / '.work-bundle').resolve()),
                        'control_plane_remote': '',
                        'observed_control_plane_head': '',
                        'repositories': {
                            'app': {
                                'project_root': str(app_dir.resolve()),
                                'checkout_kind': 'managed-worktree',
                                'observed_branch': 'main',
                                'observed_head': head,
                                'observed_at': '2026-12-02T00:00:00Z',
                                'git_common_dir': common_dir,
                            }
                        },
                    }
                },
            },
            sort_keys=False,
        ),
        encoding='utf-8',
    )
    home_env = {'HOME': str(config.parent), 'USERPROFILE': str(config.parent)}

    # wb.py CLI set-knowledge-language works end-to-end
    wb_res = _run_wb(
        ['set-knowledge-language', '--scope', 'workspace', '--language', 'zh-CN', '--workspace-root', str(workspace)],
        env_extra=home_env,
    )
    assert wb_res.returncode == 0, wb_res.stderr
    assert json.loads(wb_res.stdout)['settings'] == {'schema_version': 1, 'language': 'zh-CN'}

    # ks.py language-policy reads effective policy cleanly without --project
    pol_res = _run_ks(
        ['language-policy', '--workspace-root', str(workspace), '--config-root', str(config)],
        env_extra=home_env,
    )
    assert pol_res.returncode == 0, pol_res.stderr
    policy = json.loads(pol_res.stdout)
    assert policy['language'] == 'zh-CN'
    assert policy['source'] == 'workspace'
    assert policy['valid'] is True
    assert policy['index_compatibility']['status'] == 'compatible'
    assert policy['index_compatibility']['embedding_model'] == 'BAAI/bge-small-zh-v1.5'
    assert policy['index_compatibility']['dimensions'] == 512
    assert policy['index_compatibility']['fts_tokenizer'] == 'trigram'

    # ks.py mutate-knowledge dry-run surfaces redacted knowledge_language (no paths)
    req_file = tmp_path / 'note-req.yaml'
    req_file.write_text(
        yaml.safe_dump(
            {
                'effect': 'create',
                'kind': 'note',
                'path': 'notes/development-design/architecture/decisions/sample-decision.md',
                'expected_digest': None,
                'record': {
                    'schema_version': 3,
                    'id': 'ks-development-design-architecture-decisions-sample-decision',
                    'title': 'Sample Decision',
                    'lifecycle_stage': 'development_design',
                    'perspective': 'development-design/architecture/decisions',
                    'status': 'draft',
                    'source_type': 'design_doc',
                    'summary': 'Sample decision summary.',
                    'tags': ['sample'],
                    'created_at': '2026-12-02',
                    'updated_at': '2026-12-02',
                    'evidence': [],
                    'related_notes': [],
                    'supersedes': [],
                    'superseded_by': [],
                    'owner': 'keep-summarizing',
                    'visibility': 'private',
                    'sensitivity': 'normal',
                    'embedding': {'include': True},
                },
                'body': '# Sample Decision\n\n## Summary\n\nDecision text.\n',
            },
            sort_keys=False,
        ),
        encoding='utf-8',
    )
    mut_res = _run_ks(
        [
            'mutate-knowledge',
            '--project',
            'lang-test',
            '--workspace-root',
            str(workspace),
            '--request-file',
            str(req_file),
            '--dry-run',
        ],
        env_extra=home_env,
    )
    assert mut_res.returncode == 0, mut_res.stderr
    mut_json = json.loads(mut_res.stdout)
    assert mut_json['knowledge_language']['language'] == 'zh-CN'
    assert mut_json['knowledge_language']['source'] == 'workspace'
    assert 'path' not in mut_json['knowledge_language']

    # ks.py breakdown-design defaults to effective language and validates explicit --language
    design_doc = tmp_path / 'design.md'
    design_doc.write_text('# Architecture\n\n- Keep retrieval unified.\n', encoding='utf-8')
    bd_res = _run_ks(
        [
            'breakdown-design',
            '--project',
            'lang-test',
            '--workspace-root',
            str(workspace),
            '--input',
            str(design_doc),
            '--parts',
            'development-design/architecture/decisions',
        ],
        env_extra=home_env,
    )
    assert bd_res.returncode == 0, bd_res.stderr
    assert 'Target knowledge language: zh-CN (source: workspace)' in bd_res.stdout

    bd_bad = _run_ks(
        [
            'breakdown-design',
            '--project',
            'lang-test',
            '--workspace-root',
            str(workspace),
            '--input',
            str(design_doc),
            '--parts',
            'development-design/architecture/decisions',
            '--language',
            'not_a_tag',
        ],
        env_extra=home_env,
    )
    assert bd_bad.returncode != 0

    # ks.py doctor exits 0 with "ok" for valid non-English policy
    doc_ok = _run_ks(
        ['doctor', '--project', 'lang-test', '--workspace-root', str(workspace)],
        env_extra=home_env,
    )
    assert doc_ok.returncode == 0, doc_ok.stdout + doc_ok.stderr
    assert doc_ok.stdout.strip() == 'ok'

    # ks.py doctor fails (exit 1) when knowledge policy is invalid
    (workspace / '.work-bundle/project.yaml').write_text(
        _workspace_metadata({'schema_version': 1, 'language': 'BAD_TAG'}),
        encoding='utf-8',
    )
    doc_bad = _run_ks(
        ['doctor', '--project', 'lang-test', '--workspace-root', str(workspace)],
        env_extra=home_env,
    )
    assert doc_bad.returncode == 1
    assert 'invalid knowledge language settings' in doc_bad.stdout
