"""Unified knowledge language policy resolver and surgical settings writer."""
from __future__ import annotations

import json
from pathlib import Path
import re

import yaml

InfrastructureError = _infrastructure.InfrastructureError
WBArgumentParser = _infrastructure.WBArgumentParser
atomic_publish = _infrastructure.atomic_publish
parse_yaml_mapping = _infrastructure.parse_yaml_mapping
resolve_config_root = _infrastructure.resolve_config_root
validate_infrastructure_document = _infrastructure.validate_infrastructure_document

DEFAULT_KNOWLEDGE_LANGUAGE = 'en'
ACTIVE_EMBEDDING_MODEL = 'BAAI/bge-small-en-v1.5'
ACTIVE_FTS_TOKENIZER = 'unicode61'
LANGUAGE_TAG_PATTERN = re.compile(r'^[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?$')

LANGUAGE_PROFILES: dict[str, dict[str, object]] = {
    'en': {
        'profile': 'en',
        'embedding_model': 'BAAI/bge-small-en-v1.5',
        'embedding_model_version': 'v1.5',
        'dimensions': 384,
        'fts_tokenizer': 'unicode61',
    },
    'zh': {
        'profile': 'zh',
        'embedding_model': 'BAAI/bge-small-zh-v1.5',
        'embedding_model_version': 'v1.5',
        'dimensions': 512,
        'fts_tokenizer': 'trigram',
    },
    'ja-ko': {
        'profile': 'ja-ko',
        'embedding_model': 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2',
        'embedding_model_version': 'v2',
        'dimensions': 384,
        'fts_tokenizer': 'trigram',
    },
    'other': {
        'profile': 'other',
        'embedding_model': 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2',
        'embedding_model_version': 'v2',
        'dimensions': 384,
        'fts_tokenizer': 'unicode61',
    },
}


def is_valid_language_tag(value: object) -> bool:
    return isinstance(value, str) and bool(LANGUAGE_TAG_PATTERN.fullmatch(value))


def index_profile(language: str) -> dict[str, object]:
    primary = (language or DEFAULT_KNOWLEDGE_LANGUAGE).split('-', 1)[0].lower()
    if primary == 'en':
        key = 'en'
    elif primary == 'zh':
        key = 'zh'
    elif primary in {'ja', 'ko'}:
        key = 'ja-ko'
    else:
        key = 'other'
    return dict(LANGUAGE_PROFILES[key])


def index_compatibility(language: str) -> dict[str, object]:
    profile = index_profile(language)
    return {
        'status': 'compatible',
        'profile': profile['profile'],
        'embedding_model': profile['embedding_model'],
        'embedding_model_version': profile['embedding_model_version'],
        'dimensions': profile['dimensions'],
        'fts_tokenizer': profile['fts_tokenizer'],
        'warning': None,
    }


def _scope(path: Path | None) -> dict[str, object]:
    result: dict[str, object] = {
        'path': str(path) if path is not None else None,
        'present': False,
        'language': None,
        'valid': True,
        'diagnostics': [],
    }
    if path is None:
        return result
    try:
        if not path.exists():
            return result
        document = parse_yaml_mapping(path.read_text(encoding='utf-8'), source=str(path))
        if 'knowledge' not in document:
            return result
        result['present'] = True
        settings = validate_infrastructure_document(document['knowledge'], family='knowledge-settings')
        result['language'] = settings['language']
    except (InfrastructureError, OSError, UnicodeError) as exc:
        result.update(language=None, valid=False)
        result['diagnostics'].append({
            'code': getattr(exc, 'code', 'WB_KNOWLEDGE_SETTINGS_READ_FAILED'),
            'message': str(exc),
            'path': str(path),
        })
    return result


def effective_policy(workspace_root=None, config_root=None) -> dict[str, object]:
    global_scope = _scope(resolve_config_root(config_root) / 'bootstrap.yaml')
    workspace_path = (
        Path(workspace_root).expanduser().resolve() / '.work-bundle/project.yaml'
        if workspace_root is not None
        else None
    )
    workspace_scope = _scope(workspace_path)
    if workspace_scope['present'] and workspace_scope['valid'] and workspace_scope['language']:
        language = str(workspace_scope['language'])
        source = 'workspace'
    elif global_scope['present'] and global_scope['valid'] and global_scope['language']:
        language = str(global_scope['language'])
        source = 'global'
    else:
        language = DEFAULT_KNOWLEDGE_LANGUAGE
        source = 'default'
    return {
        'language': language,
        'source': source,
        'valid': bool(global_scope['valid'] and workspace_scope['valid']),
        'index_compatibility': index_compatibility(language),
        'global': global_scope,
        'workspace': workspace_scope,
        'diagnostics': list(global_scope['diagnostics']) + list(workspace_scope['diagnostics']),
    }


def redacted_summary(policy: dict[str, object]) -> dict[str, object]:
    """Return a path-free summary suitable for ks.py traces and mutation results."""
    return {
        'language': policy['language'],
        'source': policy['source'],
        'valid': policy['valid'],
        'index_compatibility': policy['index_compatibility'],
    }


def _content_end(node) -> int:
    # Block collection end marks consume following comments. Its final value
    # owns only its literal content, not comments preceding the next field.
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _content_end(node.value[-1][1])
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _content_end(node.value[-1])
    return node.end_mark.index


def _find_top_level_pair(tree, key_name: str):
    if not isinstance(tree, yaml.MappingNode):
        raise InfrastructureError('WB_KNOWLEDGE_SETTINGS_PATH_INVALID', 'Settings target must be a YAML mapping.')
    pair = next(((key, value) for key, value in tree.value if key.value == key_name), None)
    if pair is None:
        return None
    key, value = pair
    if value.start_mark.index < key.end_mark.index or any(
        other_value is value for other_key, other_value in tree.value if other_key is not key
    ):
        raise InfrastructureError(
            'WB_KNOWLEDGE_SETTINGS_PATH_INVALID',
            'Aliased settings cannot be updated independently.',
        )
    return key, value


def _replace_settings(text: str, settings: dict[str, object]) -> str:
    """Replace only the selected YAML value; keep unrelated literals/comments."""
    tree = yaml.compose(text)
    pair = _find_top_level_pair(tree, 'knowledge')
    rendered = '{schema_version: 1, language: ' + str(settings['language']) + '}'
    if pair is None:
        return text + ('' if text.endswith('\n') else '\n') + 'knowledge: ' + rendered + '\n'
    _key, value = pair
    start, end = value.start_mark.index, _content_end(value)
    return text[:start] + rendered + text[end:]


def remove_top_level_block(text: str, key_name: str) -> str:
    """Remove a top-level YAML key/value entry while preserving adjacent comments."""
    tree = yaml.compose(text)
    pair = _find_top_level_pair(tree, key_name)
    if pair is None:
        return text
    key, value = pair
    start = key.start_mark.index
    end = _content_end(value)
    # Consume trailing horizontal whitespace, optional inline comment on the
    # final content line, and the terminating newline of that line only.
    tail = text[end:]
    match = re.match(r'[ \t]*(?:#[^\r\n]*)?(?:\r?\n|$)', tail)
    remove_end = end + (match.end() if match else 0)
    prefix = text[:start]
    suffix = text[remove_end:]
    if prefix and not prefix.endswith('\n') and suffix:
        return prefix + '\n' + suffix
    return prefix + suffix


def _remove_settings(text: str) -> str:
    return remove_top_level_block(text, 'knowledge')


def cmd_set_knowledge_language(args: list[str]) -> int:
    parser = WBArgumentParser(prog='wb.py set-knowledge-language')
    parser.add_argument('--scope', required=True, choices=['global', 'workspace'])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--language', help='Canonical BCP-47 language tag (e.g., en, en-US, zh-CN)')
    group.add_argument('--clear', action='store_true', help='Clear workspace override to inherit global default')
    parser.add_argument('--workspace-root')
    parser.add_argument('--config-root')
    parsed = parser.parse_args(args)
    if parsed.scope == 'workspace' and not parsed.workspace_root:
        parser.error('--workspace-root is required for workspace scope')
    if parsed.scope == 'global' and parsed.clear:
        raise InfrastructureError(
            'WB_KNOWLEDGE_SETTINGS_INVALID_SCOPE',
            'Global knowledge language cannot be cleared; specify --language instead.',
        )
    path = (
        resolve_config_root(parsed.config_root) / 'bootstrap.yaml'
        if parsed.scope == 'global'
        else Path(parsed.workspace_root).expanduser().resolve() / '.work-bundle/project.yaml'
    )
    if path.is_symlink() or path.parent.is_symlink():
        raise InfrastructureError(
            'WB_KNOWLEDGE_SETTINGS_PATH_INVALID',
            'Settings target/control directory must not be a symlink.',
        )
    try:
        before = path.read_bytes()
        text = before.decode('utf-8')
    except (OSError, UnicodeError) as exc:
        raise InfrastructureError('WB_KNOWLEDGE_SETTINGS_READ_FAILED', 'Cannot read settings target.') from exc
    document = parse_yaml_mapping(text, source=str(path))
    family = 'bootstrap-config' if parsed.scope == 'global' else 'workspace-project-metadata'
    validate_infrastructure_document(document, family=family)
    if 'knowledge' in document:
        validate_infrastructure_document(document['knowledge'], family='knowledge-settings')

    if parsed.clear:
        if 'knowledge' not in document:
            print(json.dumps({'status': 'ok', 'scope': parsed.scope, 'settings': None, 'changed_files': []}))
            return 0
        rendered = _remove_settings(text)
        prospective = parse_yaml_mapping(rendered, source=str(path))
        validate_infrastructure_document(prospective, family=family)
        if 'knowledge' in prospective:
            raise InfrastructureError('WB_KNOWLEDGE_SETTINGS_PATH_INVALID', 'Unable to clear knowledge settings cleanly.')
        if path.read_bytes() != before:
            raise InfrastructureError('WB_KNOWLEDGE_SETTINGS_CHANGED', 'Settings changed before publication.')
        changed = atomic_publish({path: rendered})
        print(json.dumps({'status': 'ok', 'scope': parsed.scope, 'settings': None, 'changed_files': changed}))
        return 0

    settings: dict[str, object] = {'schema_version': 1, 'language': parsed.language}
    validate_infrastructure_document(settings, family='knowledge-settings')
    rendered = text if document.get('knowledge') == settings else _replace_settings(text, settings)
    prospective = parse_yaml_mapping(rendered, source=str(path))
    validate_infrastructure_document(prospective, family=family)
    validate_infrastructure_document(prospective['knowledge'], family='knowledge-settings')
    if path.read_bytes() != before:
        raise InfrastructureError('WB_KNOWLEDGE_SETTINGS_CHANGED', 'Settings changed before publication.')
    changed = atomic_publish({path: rendered})
    print(json.dumps({'status': 'ok', 'scope': parsed.scope, 'settings': settings, 'changed_files': changed}))
    return 0
