from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from platform_runtime import (
    PathKind, atomic_replace_bytes, blocking_file_lock, classify_path,
    contains_link_like_component,
)


class CredentialError(Exception):
    """A stable, non-secret credential workflow failure."""


@dataclass(frozen=True)
class CredentialMetadata:
    id: str
    description: str
    severity: str
    operation: str
    kind: str
    targets: tuple[str, ...]


@dataclass(frozen=True)
class ConsumerAdapter:
    mechanism: str
    value_fields: tuple[str, ...]


_KINDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    'password_file': (frozenset({'path'}), frozenset()),
    'username_password': (frozenset({'username', 'password'}), frozenset()),
    'ssh_private_key': (frozenset({'private_key_path'}), frozenset({'passphrase'})),
    'passphrase': (frozenset({'passphrase'}), frozenset()),
    'environment_reference': (frozenset({'variable'}), frozenset()),
    'external_secret_reference': (frozenset({'provider', 'reference'}), frozenset()),
}
_ENTRY_REQUIRED = frozenset({'id', 'description', 'severity', 'operation', 'credential'})
_ENTRY_OPTIONAL = frozenset({'targets', 'scopes'})
_SEVERITIES = frozenset({'low', 'medium', 'high', 'critical'})
_OPERATIONS = frozenset({'read-only', 'read-write'})
_MECHANISMS = frozenset({
    'path-reference', 'stdin-json', 'stdin', 'child-environment', 'keychain', 'ssh-agent',
})
_SECRET_FIELDS = {
    'username_password': ('username', 'password'),
    'passphrase': ('passphrase',),
    'ssh_private_key': ('passphrase',),
}
_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')


def _fail(code: str) -> None:
    raise CredentialError(code)


def validate_store(workspace_root: Path) -> Path:
    directory = workspace_root / 'credentials'
    store = directory / 'credentials.yaml'
    if classify_path(directory) in {PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE}:
        _fail('WB_CREDENTIAL_LINK_LIKE')
    if classify_path(store) in {PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE}:
        _fail('WB_CREDENTIAL_LINK_LIKE')
    if not directory.is_dir() or not store.is_file():
        _fail('WB_CREDENTIAL_STORE_MISSING')
    if sorted(path.name for path in directory.iterdir()) != ['credentials.yaml']:
        _fail('WB_CREDENTIAL_EXTRA_FILE')
    if os.name == 'posix' and directory.stat().st_mode & 0o777 != 0o700:
        _fail('WB_CREDENTIAL_DIRECTORY_MODE')
    if os.name == 'posix' and store.stat().st_mode & 0o777 != 0o600:
        _fail('WB_CREDENTIAL_FILE_MODE')
    return store


class _YamlParser:
    """Parse the bounded YAML subset used by the credential-store contract."""

    def __init__(self, text: str) -> None:
        self.lines: list[tuple[int, str]] = []
        self.line_numbers: list[int] = []
        self.mapping_lines: dict[int, dict[str, int]] = {}
        for number, raw in enumerate(text.splitlines()):
            if not raw.strip() or raw.lstrip().startswith('#'):
                continue
            if '\t' in raw:
                raise ValueError
            indent = len(raw) - len(raw.lstrip(' '))
            if indent % 2:
                raise ValueError
            self.lines.append((indent, raw.strip()))
            self.line_numbers.append(number)

    def parse(self) -> object:
        if not self.lines or self.lines[0][0] != 0:
            raise ValueError
        value, cursor = self._block(0, 0)
        if cursor != len(self.lines):
            raise ValueError
        return value

    def _block(self, cursor: int, indent: int) -> tuple[object, int]:
        if cursor >= len(self.lines) or self.lines[cursor][0] != indent:
            raise ValueError
        if self.lines[cursor][1] == '-' or self.lines[cursor][1].startswith('- '):
            return self._list(cursor, indent)
        return self._mapping(cursor, indent)

    def _mapping(self, cursor: int, indent: int) -> tuple[dict[str, object], int]:
        result: dict[str, object] = {}
        positions: dict[str, int] = {}
        self.mapping_lines[id(result)] = positions
        while cursor < len(self.lines) and self.lines[cursor][0] == indent:
            text = self.lines[cursor][1]
            if text == '-' or text.startswith('- '):
                break
            key, raw_value = self._pair(text)
            if key in result:
                raise ValueError
            positions[key] = self.line_numbers[cursor]
            cursor += 1
            if raw_value:
                result[key] = self._scalar(raw_value)
            else:
                if cursor >= len(self.lines) or self.lines[cursor][0] <= indent:
                    result[key] = None
                elif self.lines[cursor][0] != indent + 2:
                    raise ValueError
                else:
                    result[key], cursor = self._block(cursor, indent + 2)
        return result, cursor

    def _list(self, cursor: int, indent: int) -> tuple[list[object], int]:
        result: list[object] = []
        while cursor < len(self.lines) and self.lines[cursor][0] == indent:
            text = self.lines[cursor][1]
            if text != '-' and not text.startswith('- '):
                break
            item = text[1:].strip()
            item_line = self.line_numbers[cursor]
            cursor += 1
            if not item:
                if cursor >= len(self.lines) or self.lines[cursor][0] != indent + 2:
                    raise ValueError
                value, cursor = self._block(cursor, indent + 2)
                result.append(value)
                continue
            if ':' not in item:
                result.append(self._scalar(item))
                continue
            key, raw_value = self._pair(item)
            mapping: dict[str, object] = {}
            positions = {key: item_line}
            self.mapping_lines[id(mapping)] = positions
            mapping[key] = self._scalar(raw_value) if raw_value else None
            if cursor < len(self.lines) and self.lines[cursor][0] > indent:
                if self.lines[cursor][0] != indent + 2:
                    raise ValueError
                tail, cursor = self._mapping(cursor, indent + 2)
                if key in tail:
                    raise ValueError
                if mapping[key] is None and key in tail:
                    mapping[key] = tail.pop(key)
                mapping.update(tail)
                positions.update(self.mapping_lines[id(tail)])
            result.append(mapping)
        return result, cursor

    @staticmethod
    def _pair(text: str) -> tuple[str, str]:
        key, separator, value = text.partition(':')
        key = key.strip()
        if not separator or not _KEY.fullmatch(key):
            raise ValueError
        return key, value.strip()

    @staticmethod
    def _scalar(value: str) -> object:
        if value in {'[]', '{}'}:
            return [] if value == '[]' else {}
        if value.startswith('[') and value.endswith(']'):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return parsed
            except json.JSONDecodeError:
                pass
            body = value[1:-1].strip()
            if not body:
                return []
            if any(token in body for token in ('[', ']', '{', '}')):
                raise ValueError
            return [_YamlParser._scalar(item.strip()) for item in body.split(',')]
        if value in {'null', 'Null', 'NULL', '~'}:
            return None
        if value in {'true', 'True', 'TRUE'}:
            return True
        if value in {'false', 'False', 'FALSE'}:
            return False
        if re.fullmatch(r'-?(0|[1-9][0-9]*)', value):
            return int(value)
        if value.startswith(('{', '"')):
            return json.loads(value)
        if value.startswith("'") and value.endswith("'"):
            return value[1:-1].replace("''", "'")
        if any(token in value for token in (' #', '\r', '\n')):
            raise ValueError
        return value


def parse_credential_yaml(text: str) -> dict[str, object]:
    try:
        parsed = _YamlParser(text).parse()
    except Exception:
        _fail('WB_CREDENTIAL_YAML_INVALID')
    if not isinstance(parsed, dict):
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    return parsed


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: object, *, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list) or (not allow_empty and not value):
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    if any(not _nonempty(item) for item in value):
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    return tuple(str(item) for item in value)


def validate_credential_structure(credential: object) -> dict[str, object]:
    if not isinstance(credential, dict):
        _fail('WB_CREDENTIAL_VARIANT_INVALID')
    kind = credential.get('kind')
    if kind not in _KINDS:
        _fail('WB_CREDENTIAL_KIND_UNSUPPORTED')
    required, optional = _KINDS[str(kind)]
    allowed = required | optional | {'kind'}
    if not required.issubset(credential):
        _fail('WB_CREDENTIAL_VARIANT_INCOMPLETE')
    if not set(credential).issubset(allowed):
        _fail('WB_CREDENTIAL_VARIANT_FIELDS')
    return credential


def validate_credential_variant(credential: object) -> dict[str, object]:
    credential = validate_credential_structure(credential)
    kind = str(credential['kind'])
    required, optional = _KINDS[kind]
    for field in required | (set(credential) & optional):
        if not _nonempty(credential[field]):
            _fail('WB_CREDENTIAL_REFERENCE_EMPTY')
    return credential


def _entries(workspace_root: Path, *, validate_values: bool = True) -> list[dict[str, object]]:
    try:
        data = parse_credential_yaml(validate_store(workspace_root).read_text(encoding='utf-8'))
    except CredentialError:
        raise
    except Exception:
        _fail('WB_CREDENTIAL_STORE_READ_FAILED')
    return _validated_entries(data, validate_values=validate_values)


def _validated_entries(data: dict[str, object], *, validate_values: bool) -> list[dict[str, object]]:
    if set(data) != {'version', 'credentials'} or data.get('version') != 1:
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    raw_entries = data.get('credentials')
    if not isinstance(raw_entries, list):
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    entries: list[dict[str, object]] = []
    identifiers: set[str] = set()
    for raw in raw_entries:
        if not isinstance(raw, dict):
            _fail('WB_CREDENTIAL_ENTRY_INVALID')
        if not _ENTRY_REQUIRED.issubset(raw) or not set(raw).issubset(_ENTRY_REQUIRED | _ENTRY_OPTIONAL):
            _fail('WB_CREDENTIAL_ENTRY_FIELDS')
        if not _nonempty(raw.get('id')) or not _nonempty(raw.get('description')):
            _fail('WB_CREDENTIAL_ENTRY_INVALID')
        identifier = str(raw['id'])
        if identifier in identifiers:
            _fail('WB_CREDENTIAL_DUPLICATE_ID')
        identifiers.add(identifier)
        if (not isinstance(raw.get('severity'), str) or raw['severity'] not in _SEVERITIES
                or not isinstance(raw.get('operation'), str) or raw['operation'] not in _OPERATIONS):
            _fail('WB_CREDENTIAL_ENTRY_INVALID')
        raw['targets'] = list(_string_list(raw.get('targets', [])))
        if 'scopes' in raw:
            raw['scopes'] = list(_string_list(raw['scopes']))
        validate_credential_structure(raw['credential'])
        if validate_values:
            validate_credential_variant(raw['credential'])
        entries.append(raw)
    return entries


def set_operation(
    workspace_root: Path, credential_id: str, target: str, expected_operation: str,
    operation: str, authorized: bool, *, purpose: str, authorization_source: str,
) -> dict[str, object]:
    """Change only one operation scalar; never return or reserialize credential values."""
    if not authorized or not _nonempty(purpose) or not _nonempty(authorization_source):
        _fail('WB_CREDENTIAL_AUTHORITY_REQUIRED')
    if operation not in _OPERATIONS or expected_operation not in _OPERATIONS:
        _fail('WB_CREDENTIAL_OPERATION_INVALID')
    if not _nonempty(credential_id) or not _nonempty(target):
        _fail('WB_CREDENTIAL_TARGET_MISMATCH')
    store = validate_store(workspace_root)
    durability_uncertain = False
    try:
        # Lock a stable non-secret resource, not the payload inode that is replaced.
        lock = workspace_root / '.work-bundle/runtime/locks/credential-operation.lock'
        if contains_link_like_component(lock, anchor=workspace_root):
            _fail('WB_CREDENTIAL_LINK_LIKE')
        lock.parent.mkdir(parents=True, exist_ok=True)
        with blocking_file_lock(lock):
            store = validate_store(workspace_root)
            with store.open('rb') as stream:
                before = stream.read()
                identity = os.fstat(stream.fileno())
            text = before.decode('utf-8')
            parser = _YamlParser(text)
            data = parser.parse()
            if not isinstance(data, dict):
                _fail('WB_CREDENTIAL_SCHEMA_INVALID')
            entries = _validated_entries(data, validate_values=False)
            entry = next((item for item in entries if item['id'] == credential_id), None)
            if entry is None:
                _fail('WB_CREDENTIAL_NOT_FOUND')
            if target not in entry['targets']:
                _fail('WB_CREDENTIAL_TARGET_MISMATCH')
            if entry['operation'] != expected_operation:
                _fail('WB_CREDENTIAL_OPERATION_CHANGED')
            current = validate_store(workspace_root).stat()
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino) or store.read_bytes() != before:
                _fail('WB_CREDENTIAL_OPERATION_CHANGED')
            if operation != expected_operation:
                lines = text.splitlines(keepends=True)
                number = parser.mapping_lines[id(entry)]['operation']
                line = lines[number]
                prefix, _, value = line.partition(':')
                ending = '\r\n' if line.endswith('\r\n') else '\n' if line.endswith('\n') else ''
                padding = value[:len(value) - len(value.lstrip(' '))]
                body = value[:-len(ending)] if ending else value
                trailing = body[len(body.rstrip(' ')):]
                lines[number] = prefix + ':' + padding + operation + trailing + ending
                after = ''.join(lines).encode('utf-8')
                try:
                    atomic_replace_bytes(store, after, mode=0o600)
                except OSError:
                    # The rename can commit before directory fsync fails. Do not claim no write.
                    try:
                        observed = validate_store(workspace_root).read_bytes()
                    except (OSError, CredentialError):
                        _fail('WB_CREDENTIAL_OPERATION_WRITE_STATE_UNKNOWN')
                    if observed == after:
                        durability_uncertain = True
                    elif observed == before:
                        _fail('WB_CREDENTIAL_OPERATION_WRITE_FAILED')
                    else:
                        _fail('WB_CREDENTIAL_OPERATION_WRITE_STATE_UNKNOWN')
    except CredentialError:
        raise
    except (ValueError, UnicodeError, KeyError, TypeError):
        _fail('WB_CREDENTIAL_SCHEMA_INVALID')
    except OSError:
        _fail('WB_CREDENTIAL_OPERATION_WRITE_FAILED')
    status = 'updated' if operation != expected_operation else 'unchanged'
    return {'credential_id': credential_id, 'previous_operation': expected_operation,
            'operation': operation, 'status': 'updated-durability-uncertain' if durability_uncertain else status}


def list_metadata(workspace_root: Path) -> list[CredentialMetadata]:
    return [
        CredentialMetadata(
            id=str(entry['id']),
            description=str(entry['description']),
            severity=str(entry['severity']),
            operation=str(entry['operation']),
            kind=str(entry['credential']['kind']),  # type: ignore[index]
            targets=tuple(str(item) for item in entry['targets']),
        )
        for entry in _entries(workspace_root)
    ]


INDEX_LOCATOR = Path('.work-bundle/credential-index.yaml')
INDEX_SCHEMA = Path(__file__).resolve().parents[2] / 'references/credential-index-v1.schema.json'


def _index_paths(workspace_root: Path) -> tuple[Path, Path, Path]:
    """Validate the fixed local projection boundary before protected-store access."""
    if '..' in workspace_root.parts:
        _fail('WB_CREDENTIAL_INDEX_DESTINATION_INVALID')
    root = Path(os.path.abspath(workspace_root.expanduser()))
    control = root / '.work-bundle'
    index, ignore, metadata = root / INDEX_LOCATOR, control / '.gitignore', control / 'project.yaml'
    for path in (root, control, index, ignore, metadata):
        if classify_path(path) in {PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE}:
            _fail('WB_CREDENTIAL_INDEX_LINK_LIKE')
    if not root.is_dir() or not control.is_dir() or not metadata.is_file():
        _fail('WB_CREDENTIAL_INDEX_DESTINATION_INVALID')
    if root.resolve() != root or index.resolve().parent != control.resolve():
        _fail('WB_CREDENTIAL_INDEX_DESTINATION_INVALID')
    for path in (index, ignore):
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            _fail('WB_CREDENTIAL_INDEX_DESTINATION_INVALID')
    if os.name == 'posix':
        if control.stat().st_mode & 0o022:
            _fail('WB_CREDENTIAL_INDEX_DIRECTORY_MODE')
        if index.exists() and index.stat().st_mode & 0o777 != 0o600:
            _fail('WB_CREDENTIAL_INDEX_FILE_MODE')
    repository = subprocess.run(
        ['git', '-C', str(control), 'rev-parse', '--is-inside-work-tree'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    if repository.returncode == 0:
        tracked = subprocess.run(
            ['git', '-C', str(control), 'ls-files', '--error-unmatch', '--', index.name],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if tracked.returncode == 0:
            _fail('WB_CREDENTIAL_INDEX_TRACKED')
        if tracked.returncode != 1:
            _fail('WB_CREDENTIAL_INDEX_IGNORE_CHECK_FAILED')
    elif repository.returncode != 128:
        _fail('WB_CREDENTIAL_INDEX_IGNORE_CHECK_FAILED')
    return root, index, ignore


def _index_projection(workspace_id: str, metadata: list[CredentialMetadata]) -> dict[str, object]:
    return {
        'schema_version': 1,
        'workspace_id': workspace_id,
        'generated_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
        'entries': [{
            'id': item.id, 'severity': item.severity, 'operation': item.operation,
            'credential_kind': item.kind,
        } for item in metadata],
    }


_INDEX_VALIDATOR_CACHE: tuple[Path, int, int, Any] | None = None


def _validate_index(data: dict[str, object]) -> None:
    global _INDEX_VALIDATOR_CACHE
    import jsonschema
    try:
        schema_path = INDEX_SCHEMA.resolve()
        st = schema_path.stat()
        cached = _INDEX_VALIDATOR_CACHE
        if cached is not None and cached[:3] == (schema_path, st.st_mtime_ns, st.st_size):
            validator = cached[3]
        else:
            schema = json.loads(schema_path.read_text(encoding='utf-8'))
            jsonschema.Draft202012Validator.check_schema(schema)
            validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
            _INDEX_VALIDATOR_CACHE = (schema_path, st.st_mtime_ns, st.st_size, validator)
        validator.validate(data)
        # JSON Schema date-time format support may be absent in a minimal runtime.
        # The maintained schema still supplies the UTC lexical boundary.
        datetime.fromisoformat(str(data['generated_at']).removesuffix('Z') + '+00:00')
        identifiers = [entry['id'] for entry in data['entries']]
        if len(identifiers) != len(set(identifiers)):
            _fail('WB_CREDENTIAL_INDEX_SCHEMA_INVALID')
    except Exception:
        raise CredentialError('WB_CREDENTIAL_INDEX_SCHEMA_INVALID') from None


def export_index(workspace_root: Path) -> dict[str, object]:
    """Explicitly regenerate optional metadata; never authorize credential use."""
    from control_plane import ControlPlaneError, _atomic_publish, _merged_local_only_gitignore
    from infrastructure import InfrastructureError, dump_canonical_yaml, load_workspace_metadata

    try:
        root, index, ignore = _index_paths(workspace_root)
        try:
            workspace_id = load_workspace_metadata(root)['workspace']['id']
        except Exception:
            raise CredentialError('WB_CREDENTIAL_INDEX_WORKSPACE_INVALID') from None
        try:
            metadata = list_metadata(root)
        except CredentialError:
            raise
        except Exception:
            raise CredentialError('WB_CREDENTIAL_INDEX_SOURCE_INVALID') from None
        data = _index_projection(workspace_id, metadata)
        _validate_index(data)
        # The owning policy merge preserves user text. Last exclusions also defeat
        # earlier user negations for this explicitly requested local projection.
        ignored = _merged_local_only_gitignore(ignore.read_text(encoding='utf-8') if ignore.exists() else '')
        exclusions = '/credential-index.yaml\n/.credential-index.yaml.*\n'
        if not ignored.endswith(exclusions):
            ignored += '\n# Optional local credential metadata projection\n' + exclusions
        rendered = dump_canonical_yaml(data)
        _index_paths(root)
        _atomic_publish({ignore: ignored, index: rendered})
        return {'status': 'exported', 'path': INDEX_LOCATOR.as_posix(), 'entry_count': len(data['entries'])}
    except CredentialError:
        raise
    except ControlPlaneError as error:
        code = ('WB_CREDENTIAL_INDEX_RECOVERY_REQUIRED'
                if error.code == 'WB_CONTROL_PLANE_TRANSACTION_RECOVERY_REQUIRED'
                else 'WB_CREDENTIAL_INDEX_WRITE_FAILED')
        raise CredentialError(code) from None
    except (OSError, UnicodeError, InfrastructureError):
        raise CredentialError('WB_CREDENTIAL_INDEX_WRITE_FAILED') from None


def authorize_operation(metadata: CredentialMetadata, target: str, requested: str, authorized: bool) -> None:
    if requested not in _OPERATIONS:
        _fail('WB_CREDENTIAL_OPERATION_INVALID')
    if not target or target not in metadata.targets:
        _fail('WB_CREDENTIAL_TARGET_MISMATCH')
    if requested == 'read-write' and metadata.operation != 'read-write':
        _fail('WB_CREDENTIAL_OPERATION_MISMATCH')
    if (metadata.severity in {'high', 'critical'} or requested == 'read-write') and not authorized:
        _fail('WB_CREDENTIAL_AUTHORITY_REQUIRED')


def select_consumer_adapter(credential: dict[str, object], requested_mechanism: str | None = None) -> ConsumerAdapter:
    kind = str(credential['kind'])
    adapters = {
        'password_file': ConsumerAdapter('path-reference', ('path',)),
        'username_password': ConsumerAdapter('stdin-json', ('username', 'password')),
        'ssh_private_key': ConsumerAdapter('path-reference', ('private_key_path',)),
        'passphrase': ConsumerAdapter('stdin', ('passphrase',)),
        'environment_reference': ConsumerAdapter('child-environment', ('variable',)),
        'external_secret_reference': ConsumerAdapter('keychain', ('provider', 'reference')),
    }
    adapter = adapters[kind]
    if kind == 'ssh_private_key' and 'passphrase' in credential:
        _fail('WB_CREDENTIAL_ADAPTER_UNSUPPORTED')
    if kind == 'external_secret_reference':
        provider = credential.get('provider')
        if provider not in {'keychain', 'ssh-agent'}:
            _fail('WB_CREDENTIAL_ADAPTER_UNSUPPORTED')
        adapter = ConsumerAdapter(str(provider), ('provider', 'reference'))
    if requested_mechanism is not None and requested_mechanism != adapter.mechanism:
        _fail('WB_CREDENTIAL_ADAPTER_UNSUPPORTED')
    return adapter


def _validate_consumer_inputs(command: list[str], mechanism: str | None) -> None:
    if not command or any(not isinstance(part, str) or not part for part in command):
        _fail('WB_CREDENTIAL_CONSUMER_INVALID')
    if mechanism is not None and mechanism not in _MECHANISMS:
        _fail('WB_CREDENTIAL_ADAPTER_UNSUPPORTED')


def _without_secret_values(
    environment: dict[str, str], credential: dict[str, object],
) -> dict[str, str]:
    secret_values = _secret_values(credential)
    if not secret_values:
        return environment
    return {
        key: value
        for key, value in environment.items()
        if not any(secret in key or secret in value for secret in secret_values)
    }


def _secret_values(credential: dict[str, object]) -> tuple[str, ...]:
    fields = _SECRET_FIELDS.get(str(credential['kind']), ())
    return tuple(
        str(credential[field])
        for field in fields
        if field in credential and _nonempty(credential[field])
    )


def _run_consumer(command: list[str], credential: dict[str, object], adapter: ConsumerAdapter) -> int:
    _validate_consumer_inputs(command, adapter.mechanism)
    if any(
        secret in part
        for secret in _secret_values(credential)
        for part in command
    ):
        _fail('WB_CREDENTIAL_CONSUMER_INVALID')
    kind = str(credential['kind'])
    child_environment = os.environ.copy()
    if adapter.mechanism == 'path-reference':
        field = 'path' if kind == 'password_file' else 'private_key_path'
        path = Path(str(credential[field])).expanduser()
        if classify_path(path) is not PathKind.ORDINARY or not path.is_file():
            _fail('WB_CREDENTIAL_REFERENCE_INVALID')
        child_environment['WB_CREDENTIAL_PATH'] = str(path)
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment, check=False)
        return process.returncode
    if adapter.mechanism == 'stdin-json':
        child_environment = _without_secret_values(child_environment, credential)
        try:
            payload = json.dumps(
                {'username': credential['username'], 'password': credential['password']},
                ensure_ascii=False,
                separators=(',', ':'),
            ).encode('utf-8')
        except UnicodeEncodeError:
            _fail('WB_CREDENTIAL_VALUE_ENCODING')
        process = subprocess.run(
            command, input=payload, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=child_environment, check=False,
        )
        return process.returncode
    if adapter.mechanism == 'stdin':
        process = subprocess.run(command, input=str(credential['passphrase']), text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment, check=False)
        return process.returncode
    if adapter.mechanism == 'child-environment':
        variable = str(credential['variable'])
        if variable not in os.environ or not os.environ[variable]:
            _fail('WB_CREDENTIAL_REFERENCE_INVALID')
        child_environment['WB_CREDENTIAL_VALUE'] = os.environ[variable]
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment, check=False)
        return process.returncode
    if adapter.mechanism == 'keychain':
        child_environment['WB_CREDENTIAL_PROVIDER'] = str(credential['provider'])
        child_environment['WB_CREDENTIAL_REFERENCE'] = str(credential['reference'])
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment, check=False)
        return process.returncode
    if adapter.mechanism == 'ssh-agent':
        if not child_environment.get('SSH_AUTH_SOCK'):
            _fail('WB_CREDENTIAL_REFERENCE_INVALID')
        child_environment['WB_CREDENTIAL_REFERENCE'] = str(credential['reference'])
        process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment, check=False)
        return process.returncode
    _fail('WB_CREDENTIAL_ADAPTER_UNSUPPORTED')
    return 1


def inject_secret(
    workspace_root: Path,
    credential_id: str,
    target: str,
    requested: str,
    authorized: bool,
    command: list[str],
    *,
    mechanism: str | None = None,
    purpose: str = 'current-task',
    authorization_source: str = 'current-task',
) -> dict[str, object]:
    _validate_consumer_inputs(command, mechanism)
    if requested not in _OPERATIONS:
        _fail('WB_CREDENTIAL_OPERATION_INVALID')
    if not _nonempty(credential_id) or not _nonempty(target):
        _fail('WB_CREDENTIAL_TARGET_MISMATCH')
    if not _nonempty(purpose) or not _nonempty(authorization_source):
        _fail('WB_CREDENTIAL_AUTHORITY_REQUIRED')
    entries = _entries(workspace_root, validate_values=False)
    entry = next((candidate for candidate in entries if candidate['id'] == credential_id), None)
    if entry is None:
        _fail('WB_CREDENTIAL_NOT_FOUND')
    credential = entry['credential']
    assert isinstance(credential, dict)
    metadata = CredentialMetadata(
        id=str(entry['id']), description=str(entry['description']), severity=str(entry['severity']),
        operation=str(entry['operation']), kind=str(credential['kind']), targets=tuple(entry['targets']),
    )
    authorize_operation(metadata, target, requested, authorized)
    adapter = select_consumer_adapter(credential, mechanism)
    validate_credential_variant(credential)
    returncode = _run_consumer(command, credential, adapter)
    result_state = 'passed' if returncode == 0 else 'failed'
    result = {
        'credential_id': credential_id,
        'target': target,
        'requested_operation': requested,
        'effective_operation': requested,
        'injection_mechanism': adapter.mechanism,
        'result': result_state,
        'redacted_failure_code': None if returncode == 0 else 'WB_CREDENTIAL_CONSUMER_FAILED',
    }
    write_audit_evidence(workspace_root, credential_id, target, requested, result_state, authorization_source, result['redacted_failure_code'])
    return result


def write_audit_evidence(
    workspace_root: Path,
    credential_id: str,
    target: str,
    operation: str,
    result: str,
    authorization_source: str = 'current-task',
    failure_code: object = None,
) -> None:
    path = workspace_root / '.work-bundle/orchestration/execution-state/credential-use.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'credential_id': credential_id,
        'target': target,
        'requested_operation': operation,
        'effective_operation': operation,
        'invoking_skill_or_script_id': 'wb-credential-use',
        'authorization_source': authorization_source,
        'result': result,
        'redacted_failure_code': failure_code,
    }
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, sort_keys=True) + '\n')
