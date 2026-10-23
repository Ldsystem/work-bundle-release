from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest
import yaml

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts/work-bundle'
sys.path.insert(0, str(SCRIPTS))
import infrastructure


def settings(tmp_path, global_value=None, workspace_value=None):
    config, workspace = tmp_path / 'config', tmp_path / 'workspace'
    config.mkdir()
    (workspace / '.work-bundle').mkdir(parents=True)
    for path, value in [(config / 'bootstrap.yaml', global_value),
                        (workspace / '.work-bundle/project.yaml', workspace_value)]:
        payload = {'unrelated': {'preserved': True}}
        if value is not None:
            payload['sprint'] = value
        path.write_text(yaml.safe_dump(payload))
    return config, workspace


def test_policy_loader_uses_its_exact_infrastructure_owner(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('sprint_bound_infrastructure', SCRIPTS / 'infrastructure.py')
    owner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = owner
    spec.loader.exec_module(owner)
    policy = owner.sprint_policy_module()
    assert policy.InfrastructureError is owner.InfrastructureError
    assert policy is owner.sprint_policy_module()
    assert policy is not infrastructure.sprint_policy_module()


@pytest.mark.parametrize('global_value', [None, True, False])
@pytest.mark.parametrize('workspace_value', [None, True, False])
def test_policy_combinations_are_inert(tmp_path, global_value, workspace_value):
    block = lambda value: None if value is None else {'schema_version': 1, 'enabled': value}
    config, workspace = settings(tmp_path, block(global_value), block(workspace_value))
    before = {p: p.read_bytes() for p in tmp_path.rglob('*.yaml')}
    result = infrastructure.sprint_policy_module().effective_policy(workspace, config)
    assert result['enabled'] is (global_value is not False and workspace_value is not False)
    assert result['valid'] is True
    assert {p: p.read_bytes() for p in tmp_path.rglob('*.yaml')} == before
    assert not (workspace / '.work-bundle/runtime').exists()


@pytest.mark.parametrize('invalid', [{'schema_version': 2, 'enabled': True},
                                   {'schema_version': 1, 'enabled': 'false'},
                                   {'schema_version': 1, 'enabled': True, 'extra': 1}, None])
def test_invalid_policy_is_local_and_does_not_break_outer_metadata(tmp_path, invalid):
    config, workspace = settings(tmp_path)
    path = workspace / '.work-bundle/project.yaml'
    path.write_text(yaml.safe_dump({'sprint': invalid}))
    result = infrastructure.sprint_policy_module().effective_policy(workspace, config)
    assert result['enabled'] is False and result['valid'] is False
    assert result['workspace']['diagnostics']
    with pytest.raises(infrastructure.InfrastructureError):
        infrastructure.sprint_policy_module().require_enabled(workspace, config)


def test_setter_preserves_unrelated_text_and_is_idempotent(tmp_path, capsys):
    config, workspace = settings(tmp_path)
    path = config / 'bootstrap.yaml'
    original = '# custom\nbootstrap_version: v1\nauthority: canonical\nwork_bundle_root: /toolkit\nproject_registry: registry/projects.yaml\nskill_registry: registry/skills.yaml\nextra: "literal" # keep\n'
    path.write_text(original)
    module = infrastructure.sprint_policy_module()
    args = ['--scope', 'global', '--enabled', 'false', '--config-root', str(config)]
    assert module.cmd_set_sprint_enabled(args) == 0
    assert path.read_text().startswith(original)
    assert yaml.safe_load(path.read_text())['sprint'] == {'schema_version': 1, 'enabled': False}
    first = path.read_bytes()
    assert module.cmd_set_sprint_enabled(args) == 0
    assert path.read_bytes() == first
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['changed_files'] == []


def test_setter_refuses_intervening_write(tmp_path, monkeypatch):
    config, workspace = settings(tmp_path)
    path = config / 'bootstrap.yaml'
    path.write_text('bootstrap_version: v1\nauthority: canonical\nwork_bundle_root: /toolkit\nproject_registry: registry/projects.yaml\nskill_registry: registry/skills.yaml\n')
    module = infrastructure.sprint_policy_module()
    original = module._replace_settings
    def concurrent(text, value):
        path.write_text(text + 'external: changed\n')
        return original(text, value)
    monkeypatch.setattr(module, '_replace_settings', concurrent)
    with pytest.raises(infrastructure.InfrastructureError) as caught:
        module.cmd_set_sprint_enabled(['--scope', 'global', '--enabled', 'false', '--config-root', str(config)])
    assert caught.value.code == 'WB_SPRINT_SETTINGS_CHANGED'
    assert path.read_text().endswith('external: changed\n')
    assert 'sprint:' not in path.read_text()


@pytest.mark.parametrize('current', ['{schema_version: 1, enabled: true}', '\n  schema_version: 1\n  enabled: true'])
def test_setter_replaces_only_settings_value(tmp_path, capsys, current):
    config, _ = settings(tmp_path)
    path = config / 'bootstrap.yaml'
    prefix = 'bootstrap_version: v1\nauthority: canonical\nwork_bundle_root: /toolkit\nproject_registry: registry/projects.yaml\nskill_registry: registry/skills.yaml\n'
    suffix = '# retain this explanation\ncustom: "literal" # keep\n'
    path.write_text(prefix + 'sprint: ' + current + '\n' + suffix)
    infrastructure.sprint_policy_module().cmd_set_sprint_enabled([
        '--scope', 'global', '--enabled', 'false', '--config-root', str(config)])
    assert path.read_text().startswith(prefix)
    assert path.read_text().endswith(suffix)
    assert yaml.safe_load(path.read_text())['sprint']['enabled'] is False


def test_setter_does_not_reset_unknown_stored_version(tmp_path):
    config, _ = settings(tmp_path, {'schema_version': 99, 'enabled': False})
    path = config / 'bootstrap.yaml'
    before = path.read_bytes()
    with pytest.raises(infrastructure.InfrastructureError):
        infrastructure.sprint_policy_module().cmd_set_sprint_enabled([
            '--scope', 'global', '--enabled', 'true', '--config-root', str(config)])
    assert path.read_bytes() == before


def test_setter_refuses_shared_alias_instead_of_editing_another_field(tmp_path):
    config, _ = settings(tmp_path)
    path = config / 'bootstrap.yaml'
    path.write_text('bootstrap_version: v1\nauthority: canonical\nwork_bundle_root: /toolkit\nproject_registry: registry/projects.yaml\nskill_registry: registry/skills.yaml\nshared: &policy {schema_version: 1, enabled: true}\nsprint: *policy\n')
    before = path.read_bytes()
    with pytest.raises(infrastructure.InfrastructureError):
        infrastructure.sprint_policy_module().cmd_set_sprint_enabled([
            '--scope', 'global', '--enabled', 'false', '--config-root', str(config)])
    assert path.read_bytes() == before


@pytest.mark.parametrize('force', [False, True])
def test_bootstrap_refresh_preserves_nested_false(tmp_path, monkeypatch, force):
    import bootstrap_config
    config, _ = settings(tmp_path, {'schema_version': 1, 'enabled': False})
    monkeypatch.setattr(bootstrap_config, 'work_bundle_config_root', lambda: config)
    assert bootstrap_config.migrate_work_bundle_config(force=force)['status'] == 'ok'
    assert yaml.safe_load((config / 'bootstrap.yaml').read_text())['sprint'] == {'schema_version': 1, 'enabled': False}


def test_bootstrap_refresh_preserves_unknown_settings_without_using_them(tmp_path, monkeypatch):
    import bootstrap_config
    config, workspace = settings(tmp_path, {'schema_version': 99, 'enabled': False})
    monkeypatch.setattr(bootstrap_config, 'work_bundle_config_root', lambda: config)
    assert bootstrap_config.migrate_work_bundle_config(force=True)['status'] == 'ok'
    assert yaml.safe_load((config / 'bootstrap.yaml').read_text())['sprint'] == {'schema_version': 99, 'enabled': False}
    assert infrastructure.sprint_policy_module().effective_policy(workspace, config)['valid'] is False
