"""Optional sprint availability and selected metadata mutation; no history access."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

InfrastructureError = _infrastructure.InfrastructureError
WBArgumentParser = _infrastructure.WBArgumentParser
atomic_publish = _infrastructure.atomic_publish
parse_yaml_mapping = _infrastructure.parse_yaml_mapping
resolve_config_root = _infrastructure.resolve_config_root
validate_infrastructure_document = _infrastructure.validate_infrastructure_document


def _scope(path: Path) -> dict:
    result = {'path': str(path), 'present': False, 'enabled': True, 'valid': True, 'diagnostics': []}
    try:
        if not path.exists():
            return result
        document = parse_yaml_mapping(path.read_text(encoding='utf-8'), source=str(path))
        if 'sprint' not in document:
            return result
        result['present'] = True
        settings = validate_infrastructure_document(document['sprint'], family='sprint-settings')
        result['enabled'] = settings['enabled']
    except (InfrastructureError, OSError, UnicodeError) as exc:
        result.update(enabled=False, valid=False)
        result['diagnostics'].append({'code': getattr(exc, 'code', 'WB_SPRINT_SETTINGS_READ_FAILED'),
                                      'message': str(exc), 'path': str(path)})
    return result


def effective_policy(workspace_root, config_root=None) -> dict:
    global_scope = _scope(resolve_config_root(config_root) / 'bootstrap.yaml')
    workspace_scope = _scope(Path(workspace_root).expanduser().resolve() / '.work-bundle/project.yaml')
    return {'enabled': global_scope['enabled'] and workspace_scope['enabled'],
            'valid': global_scope['valid'] and workspace_scope['valid'],
            'global': global_scope, 'workspace': workspace_scope,
            'diagnostics': global_scope['diagnostics'] + workspace_scope['diagnostics']}


def require_enabled(workspace_root, config_root=None) -> dict:
    policy = effective_policy(workspace_root, config_root)
    if not policy['enabled']:
        raise InfrastructureError('WB_SPRINT_UNAVAILABLE', 'Optional sprint grouping/history is unavailable.',
                                  details={'policy': policy})
    return policy


def _replace_settings(text: str, settings: dict) -> str:
    """Replace only the selected YAML value; keep unrelated literals/comments."""
    tree = yaml.compose(text)
    pair = next(((key, value) for key, value in tree.value if key.value == 'sprint'), None)
    rendered = '{schema_version: 1, enabled: ' + ('true' if settings['enabled'] else 'false') + '}'
    if pair is None:
        return text + ('' if text.endswith('\n') else '\n') + 'sprint: ' + rendered + '\n'
    key, value = pair
    if value.start_mark.index < key.end_mark.index:
        raise InfrastructureError('WB_SPRINT_SETTINGS_PATH_INVALID', 'Aliased settings cannot be updated independently.')
    def content_end(node):
        # Block collection end marks consume following comments. Its final value
        # owns only its literal content, not comments preceding the next field.
        if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
            return content_end(node.value[-1][1])
        if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
            return content_end(node.value[-1])
        return node.end_mark.index
    start, end = value.start_mark.index, content_end(value)
    return text[:start] + rendered + text[end:]


def cmd_set_sprint_enabled(args: list[str]) -> int:
    parser = WBArgumentParser(prog='wb.py set-sprint-enabled')
    parser.add_argument('--scope', required=True, choices=['global', 'workspace'])
    parser.add_argument('--enabled', required=True, choices=['true', 'false'])
    parser.add_argument('--workspace-root')
    parser.add_argument('--config-root')
    parsed = parser.parse_args(args)
    if parsed.scope == 'workspace' and not parsed.workspace_root:
        parser.error('--workspace-root is required for workspace scope')
    path = (resolve_config_root(parsed.config_root) / 'bootstrap.yaml' if parsed.scope == 'global'
            else Path(parsed.workspace_root).expanduser().resolve() / '.work-bundle/project.yaml')
    if path.is_symlink() or path.parent.is_symlink():
        raise InfrastructureError('WB_SPRINT_SETTINGS_PATH_INVALID', 'Settings target/control directory must not be a symlink.')
    try:
        before = path.read_bytes()
        text = before.decode('utf-8')
    except (OSError, UnicodeError) as exc:
        raise InfrastructureError('WB_SPRINT_SETTINGS_READ_FAILED', 'Cannot read settings target.') from exc
    document = parse_yaml_mapping(text, source=str(path))
    family = 'bootstrap-config' if parsed.scope == 'global' else 'workspace-project-metadata'
    validate_infrastructure_document(document, family=family)
    if 'sprint' in document:
        validate_infrastructure_document(document['sprint'], family='sprint-settings')
    settings = {'schema_version': 1, 'enabled': parsed.enabled == 'true'}
    validate_infrastructure_document(settings, family='sprint-settings')
    rendered = text if document.get('sprint') == settings else _replace_settings(text, settings)
    prospective = parse_yaml_mapping(rendered, source=str(path))
    validate_infrastructure_document(prospective, family=family)
    validate_infrastructure_document(prospective['sprint'], family='sprint-settings')
    if path.read_bytes() != before:
        raise InfrastructureError('WB_SPRINT_SETTINGS_CHANGED', 'Settings changed before publication.')
    changed = atomic_publish({path: rendered})
    print(json.dumps({'status': 'ok', 'scope': parsed.scope, 'settings': settings, 'changed_files': changed}))
    return 0
