from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/work-bundle'))

import credential as credential_module
from credential import CredentialError, inject_secret, list_metadata, parse_credential_yaml
from platform_runtime import PathKind


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _toolkit_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('WB_WORK_BUNDLE_ROOT', str(ROOT))


def _canary() -> str:
    return f"wb-test-{uuid.uuid4().hex}"


def _yaml_entry(kind: str, fields: dict[str, str], *, operation: str = 'read-only') -> str:
    credential = '\n'.join(f"      {key}: {json.dumps(value)}" for key, value in fields.items())
    return (
        "version: 1\n"
        "credentials:\n"
        "  - id: synthetic\n"
        "    description: synthetic test only\n"
        "    severity: high\n"
        f"    operation: {operation}\n"
        "    targets: [local]\n"
        "    scopes: [test]\n"
        "    credential:\n"
        f"      kind: {kind}\n"
        f"{credential}\n"
    )


def _store(root: Path, yaml_text: str) -> Path:
    directory = root / 'credentials'
    directory.mkdir(parents=True)
    directory.chmod(0o700)
    path = directory / 'credentials.yaml'
    path.write_bytes(yaml_text.encode('utf-8'))
    path.chmod(0o600)
    return path


def _consumer_for(mechanism: str) -> list[str]:
    snippets = {
        'path-reference': 'import os,pathlib; pathlib.Path(os.environ["WB_CREDENTIAL_PATH"]).exists(); print("hidden")',
        'stdin-json': 'import json,sys; value=json.load(sys.stdin); assert set(value)=={"username","password"}; print("hidden")',
        'stdin': 'import sys; sys.stdin.read(); print("hidden")',
        'child-environment': 'import os; os.environ["WB_CREDENTIAL_VALUE"]; print("hidden")',
        'keychain': 'import os; os.environ["WB_CREDENTIAL_REFERENCE"]; print("hidden")',
        'ssh-agent': 'import os; os.environ["SSH_AUTH_SOCK"]; os.environ["WB_CREDENTIAL_REFERENCE"]; print("hidden")',
    }
    return [sys.executable, '-c', snippets[mechanism]]


def test_set_operation_changes_only_named_metadata_and_preserves_secret_bytes(tmp_path: Path, capsys) -> None:
    marker = _canary()
    text = _yaml_entry('username_password', {'username': 'synthetic-user', 'password': marker})
    text += text.split('credentials:\n', 1)[1].replace('id: synthetic', 'id: untouched')
    store = _store(tmp_path, text)
    result = credential_module.set_operation(
        tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
        purpose='synthetic deployment', authorization_source='explicit synthetic request',
    )
    assert store.read_bytes() == text.replace('operation: read-only', 'operation: read-write', 1).encode()
    if os.name == 'posix':
        assert store.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in store.parent.iterdir()) == ['credentials.yaml']
    assert result == {'credential_id': 'synthetic', 'previous_operation': 'read-only',
                      'operation': 'read-write', 'status': 'updated'}
    assert marker not in json.dumps(result) + str(capsys.readouterr())
    assert [item.operation for item in list_metadata(tmp_path)] == ['read-write', 'read-only']
    assert inject_secret(tmp_path, 'synthetic', 'local', 'read-write', True,
                         _consumer_for('stdin-json'))['result'] == 'passed'


@pytest.mark.parametrize(('identifier', 'target', 'expected', 'operation', 'authorized', 'code'), [
    ('synthetic', 'local', 'read-only', 'read-write', False, 'WB_CREDENTIAL_AUTHORITY_REQUIRED'),
    ('synthetic', 'other', 'read-only', 'read-write', True, 'WB_CREDENTIAL_TARGET_MISMATCH'),
    ('missing', 'local', 'read-only', 'read-write', True, 'WB_CREDENTIAL_NOT_FOUND'),
    ('synthetic', 'local', 'read-write', 'read-only', True, 'WB_CREDENTIAL_OPERATION_CHANGED'),
    ('synthetic', 'local', 'read-only', 'admin', True, 'WB_CREDENTIAL_OPERATION_INVALID'),
])
def test_set_operation_refuses_without_effects(tmp_path, identifier, target, expected, operation, authorized, code):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    before = store.read_bytes()
    with pytest.raises(CredentialError, match='^' + code + '$'):
        credential_module.set_operation(tmp_path, identifier, target, expected, operation, authorized,
                                        purpose='synthetic purpose', authorization_source='synthetic request')
    assert store.read_bytes() == before


def test_set_operation_unchanged_and_closed_write_failure(tmp_path, monkeypatch):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    before = store.read_bytes()
    args = (tmp_path, 'synthetic', 'local', 'read-only')
    kwargs = {'purpose': 'synthetic purpose', 'authorization_source': 'synthetic request'}
    assert credential_module.set_operation(*args, 'read-only', True, **kwargs)['status'] == 'unchanged'
    def reject_write(*args, **kwargs):
        raise OSError('must-not-be-visible')
    monkeypatch.setattr(credential_module, 'atomic_replace_bytes', reject_write)
    with pytest.raises(CredentialError, match='^WB_CREDENTIAL_OPERATION_WRITE_FAILED$'):
        credential_module.set_operation(*args, 'read-write', True, **kwargs)
    assert store.read_bytes() == before


def test_set_operation_does_not_lock_the_replaced_payload(tmp_path, monkeypatch):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    locked = []
    lock_resources = []
    read_bytes = Path.read_bytes
    replace = credential_module.atomic_replace_bytes

    @contextmanager
    def mandatory_lock(target):
        path = Path(target.name) if hasattr(target, 'fileno') else Path(target)
        lock_resources.append(path)
        locked.append(path)
        try:
            yield
        finally:
            locked.pop()

    def read_unlocked(path):
        if path in locked:
            raise PermissionError('Windows mandatory lock prevents a second payload handle')
        return read_bytes(path)

    def replace_unlocked(path, *args, **kwargs):
        if path in locked:
            raise PermissionError('Windows cannot replace the locked payload')
        return replace(path, *args, **kwargs)

    monkeypatch.setattr(credential_module, 'blocking_file_lock', mandatory_lock)
    monkeypatch.setattr(Path, 'read_bytes', read_unlocked)
    monkeypatch.setattr(credential_module, 'atomic_replace_bytes', replace_unlocked)
    result = credential_module.set_operation(
        tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
        purpose='synthetic purpose', authorization_source='synthetic request',
    )
    assert result['status'] == 'updated'
    assert lock_resources and store not in lock_resources
    assert list_metadata(tmp_path)[0].operation == 'read-write'


def test_set_operation_rejects_replaced_store_without_overwriting_it(tmp_path, monkeypatch):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    before = store.read_bytes()
    validate = credential_module._validated_entries
    def replace_during_validation(*args, **kwargs):
        entries = validate(*args, **kwargs)
        credential_module.atomic_replace_bytes(store, before, mode=0o600)
        return entries
    monkeypatch.setattr(credential_module, '_validated_entries', replace_during_validation)
    with pytest.raises(CredentialError, match='^WB_CREDENTIAL_OPERATION_CHANGED$'):
        credential_module.set_operation(tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
                                        purpose='synthetic purpose', authorization_source='synthetic request')
    assert store.read_bytes() == before


def test_set_operation_cli_never_emits_secret_and_requires_authority(tmp_path):
    marker = _canary()
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': marker}))
    command = [sys.executable, str(ROOT / 'scripts/wb.py'), 'credential-set-operation',
               '--workspace-root', str(tmp_path), '--credential-id', 'synthetic', '--target', 'local',
               '--expected-operation', 'read-only', '--operation', 'read-write',
               '--purpose', 'synthetic deployment', '--authorization-source', 'synthetic request']
    refused = subprocess.run(command, capture_output=True, text=True)
    assert refused.returncode == 1
    assert json.loads(refused.stdout)['failure_code'] == 'WB_CREDENTIAL_AUTHORITY_REQUIRED'
    applied = subprocess.run(command + ['--authorized'], capture_output=True, text=True)
    assert applied.returncode == 0
    assert json.loads(applied.stdout)['status'] == 'updated'
    assert marker not in refused.stdout + refused.stderr + applied.stdout + applied.stderr
    assert marker in store.read_text()


@pytest.mark.parametrize('replacement', ['severity: [high]', 'operation: [read-only]', 'kind: [passphrase]'])
def test_set_operation_closes_malformed_metadata_types(tmp_path, replacement):
    original = {'severity': 'severity: high', 'operation': 'operation: read-only', 'kind': 'kind: passphrase'}
    key = replacement.partition(':')[0]
    text = _yaml_entry('passphrase', {'passphrase': _canary()}).replace(original[key], replacement)
    store = _store(tmp_path, text)
    with pytest.raises(CredentialError):
        credential_module.set_operation(tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
                                        purpose='synthetic purpose', authorization_source='synthetic request')
    assert store.read_text() == text


def test_set_operation_preserves_trailing_whitespace_and_crlf(tmp_path):
    text = _yaml_entry('passphrase', {'passphrase': _canary()}).replace(
        'operation: read-only\n', 'operation: read-only   \n').replace('\n', '\r\n')
    store = _store(tmp_path, text)
    credential_module.set_operation(tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
                                    purpose='synthetic purpose', authorization_source='synthetic request')
    assert store.read_bytes() == text.replace('operation: read-only', 'operation: read-write').encode()


def test_set_operation_reports_committed_write_when_directory_sync_fails(tmp_path, monkeypatch):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    replace = credential_module.atomic_replace_bytes
    def commit_then_fail(*args, **kwargs):
        replace(*args, **kwargs)
        raise OSError('synthetic fsync failure')
    monkeypatch.setattr(credential_module, 'atomic_replace_bytes', commit_then_fail)
    result = credential_module.set_operation(tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
                                            purpose='synthetic purpose', authorization_source='synthetic request')
    assert result['status'] == 'updated-durability-uncertain'
    assert list_metadata(tmp_path)[0].operation == 'read-write'


def test_set_operation_reports_unknown_when_commit_reconciliation_is_unreadable(tmp_path, monkeypatch):
    store = _store(tmp_path, _yaml_entry('passphrase', {'passphrase': _canary()}))
    replace = credential_module.atomic_replace_bytes
    read = Path.read_bytes
    def commit_then_lose_readback(*args, **kwargs):
        replace(*args, **kwargs)
        def unavailable(path):
            if path == store:
                raise OSError('synthetic readback failure')
            return read(path)
        monkeypatch.setattr(Path, 'read_bytes', unavailable)
        raise OSError('synthetic fsync failure')
    monkeypatch.setattr(credential_module, 'atomic_replace_bytes', commit_then_lose_readback)
    with pytest.raises(CredentialError, match='^WB_CREDENTIAL_OPERATION_WRITE_STATE_UNKNOWN$'):
        credential_module.set_operation(tmp_path, 'synthetic', 'local', 'read-only', 'read-write', True,
                                        purpose='synthetic purpose', authorization_source='synthetic request')


def _git_surface(root: Path) -> str:
    if not (root / '.git').exists():
        return ''
    return subprocess.check_output(['git', 'diff', '--', *TASK_TARGETS], cwd=root, text=True)


def test_credential_canary_git_surface_is_empty_outside_checkout(tmp_path: Path) -> None:
    assert _git_surface(tmp_path) == ''


@pytest.mark.parametrize(
    ('kind', 'mechanism'),
    [
        ('password_file', 'path-reference'),
        ('username_password', 'stdin-json'),
        ('ssh_private_key', 'path-reference'),
        ('passphrase', 'stdin'),
        ('environment_reference', 'child-environment'),
        ('external_secret_reference', 'keychain'),
        ('external_secret_reference', 'ssh-agent'),
    ],
)
def test_canonical_yaml_six_form_adapter_matrix_has_zero_visible_leakage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, mechanism: str
) -> None:
    marker = _canary()
    referenced_file = tmp_path / 'protected-input'
    referenced_file.write_text(marker, encoding='utf-8')
    referenced_file.chmod(0o600)
    fields = {
        'password_file': {'path': str(referenced_file)},
        'username_password': {'username': 'synthetic-user', 'password': marker},
        'ssh_private_key': {'private_key_path': str(referenced_file)},
        'passphrase': {'passphrase': marker},
        'environment_reference': {'variable': 'WB_SYNTHETIC_CREDENTIAL'},
        'external_secret_reference': {'provider': mechanism, 'reference': marker},
    }[kind]
    if kind == 'environment_reference':
        monkeypatch.setenv('WB_SYNTHETIC_CREDENTIAL', marker)
    if mechanism == 'ssh-agent':
        monkeypatch.setenv('SSH_AUTH_SOCK', str(tmp_path / 'synthetic-agent.sock'))
    _store(tmp_path, _yaml_entry(kind, fields))
    parent_before = dict(os.environ)

    metadata = list_metadata(tmp_path)
    result = inject_secret(
        tmp_path, 'synthetic', 'local', 'read-only', True,
        _consumer_for(mechanism), mechanism=mechanism, purpose='synthetic adapter test',
    )

    assert result == {
        'credential_id': 'synthetic',
        'target': 'local',
        'requested_operation': 'read-only',
        'effective_operation': 'read-only',
        'injection_mechanism': mechanism,
        'result': 'passed',
        'redacted_failure_code': None,
    }
    assert metadata[0].kind == kind
    assert dict(os.environ) == parent_before
    audit = (tmp_path / '.work-bundle/orchestration/execution-state/credential-use.jsonl').read_text(encoding='utf-8')
    handoff_fixture = json.dumps({'credential_id': result['credential_id'], 'result': result['result']})
    index_fixture = json.dumps([item.__dict__ for item in metadata])
    git_surface = _git_surface(ROOT)
    visible = json.dumps(result) + repr(metadata) + audit + handoff_fixture + index_fixture + git_surface
    assert marker not in visible


TASK_TARGETS = [
    'references/assets/template/credentials.yaml',
    'references/wb-credential-use-contract.yaml',
    'scripts/work-bundle/credential.py',
    'scripts/work-bundle/dispatcher.py',
    'skills/wb-credential-use/SKILL.md',
    'skills/wb-credential-use/agents/openai.yaml',
    'rules/security-exclusion.md',
    'rules/work-bundle/wb-credential-use.md',
    'tests/test_workspace_credentials.py',
    'tests/test_rule_contracts.py',
]


@pytest.mark.parametrize(
    ('yaml_text', 'code'),
    [
        ('version: 1\ncredentials:\n  - not-a-mapping\n', 'ENTRY_INVALID'),
        ('version: 1\ncredentials: []\nunknown: field\n', 'SCHEMA_INVALID'),
        (
            'version: 1\ncredentials:\n'
            '  - id: repeated\n    description: one\n    severity: low\n    operation: read-only\n    credential:\n      kind: passphrase\n      passphrase: one\n'
            '  - id: repeated\n    description: two\n    severity: low\n    operation: read-only\n    credential:\n      kind: passphrase\n      passphrase: two\n',
            'DUPLICATE_ID',
        ),
        (
            'version: 1\ncredentials:\n  - id: one\n    description: test\n    severity: low\n    operation: read-only\n    unknown: field\n    credential:\n      kind: passphrase\n      passphrase: value\n',
            'ENTRY_FIELDS',
        ),
        (
            'version: 1\ncredentials:\n  - id: one\n    description: test\n    severity: low\n    operation: read-only\n    credential:\n      kind: username_password\n      username: user\n',
            'VARIANT_INCOMPLETE',
        ),
        (
            'version: 1\ncredentials:\n  - id: one\n    description: test\n    severity: low\n    operation: read-only\n    credential:\n      kind: passphrase\n      passphrase: ""\n',
            'REFERENCE_EMPTY',
        ),
    ],
)
def test_malformed_yaml_and_closed_schema_fail_with_non_secret_codes(tmp_path: Path, yaml_text: str, code: str) -> None:
    _store(tmp_path, yaml_text)
    with pytest.raises(CredentialError) as captured:
        list_metadata(tmp_path)
    assert code in str(captured.value)
    assert yaml_text not in str(captured.value)


def test_duplicate_yaml_mapping_key_is_rejected_without_value_diagnostic() -> None:
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_YAML_INVALID'):
        parse_credential_yaml('version: 1\nversion: 2\ncredentials: []\n')


def test_authority_operation_and_adapter_gates_block_before_consumer(tmp_path: Path) -> None:
    marker = _canary()
    _store(tmp_path, _yaml_entry('passphrase', {'passphrase': marker}))
    invoked = tmp_path / 'invoked'
    command = [sys.executable, '-c', f'import pathlib; pathlib.Path({str(invoked)!r}).write_text("x")']
    attempts = [
        ('other', 'read-only', True, 'stdin', 'TARGET_MISMATCH'),
        ('local', 'read-write', True, 'stdin', 'OPERATION_MISMATCH'),
        ('local', 'read-only', False, 'stdin', 'AUTHORITY_REQUIRED'),
        ('local', 'read-only', True, 'child-environment', 'ADAPTER_UNSUPPORTED'),
        ('local', 'read-only', True, 'command-line', 'ADAPTER_UNSUPPORTED'),
    ]
    for target, operation, authority, mechanism, code in attempts:
        with pytest.raises(CredentialError, match=code) as captured:
            inject_secret(tmp_path, 'synthetic', target, operation, authority, command, mechanism=mechanism)
        assert marker not in str(captured.value)
        assert not invoked.exists()


def test_windows_subprocess_seam_sends_one_exact_utf8_json_object_without_disclosure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    username = 'synthetic-用户'
    password = _canary()
    _store(tmp_path, _yaml_entry('username_password', {'username': username, 'password': password}))
    monkeypatch.setenv(f'WB_{password}_KEY', 'ordinary')
    monkeypatch.setenv('WB_SYNTHETIC_PASSWORD_VALUE', f'prefix-{password}-suffix')
    monkeypatch.setenv('WB_SYNTHETIC_USERNAME_VALUE', f'prefix-{username}-suffix')
    parent_before = dict(os.environ)
    observed: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> object:
        observed['command'] = command
        observed.update(kwargs)
        return type('Completed', (), {'returncode': 0})()

    monkeypatch.setattr(credential_module.subprocess, 'run', fake_run)
    command = ['synthetic-consumer', '--bounded']

    result = inject_secret(
        tmp_path, 'synthetic', 'local', 'read-only', True, command,
        mechanism='stdin-json', purpose='synthetic adapter test',
    )

    expected = json.dumps(
        {'username': username, 'password': password},
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    assert observed['input'] == expected
    assert observed['command'] == command
    assert observed['stdout'] is subprocess.DEVNULL
    assert observed['stderr'] is subprocess.DEVNULL
    assert 'pass_fds' not in observed
    assert 'text' not in observed
    assert password not in json.dumps(observed['command'])
    assert password not in json.dumps(observed['env'])
    assert username not in json.dumps(observed['env'], ensure_ascii=False)
    assert password not in json.dumps(result)
    assert dict(os.environ) == parent_before


@pytest.mark.parametrize(
    ('command', 'mechanism', 'code'),
    [
        ([], 'stdin-json', 'CONSUMER_INVALID'),
        (['synthetic-consumer'], 'protected-fd', 'ADAPTER_UNSUPPORTED'),
    ],
)
def test_command_and_mechanism_fail_before_credential_store_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
    mechanism: str,
    code: str,
) -> None:
    store_read = False

    def forbidden_read(workspace_root: Path) -> list[dict[str, object]]:
        nonlocal store_read
        store_read = True
        raise AssertionError(f'unexpected credential read from {workspace_root}')

    monkeypatch.setattr(credential_module, '_entries', forbidden_read)

    with pytest.raises(CredentialError, match=code):
        inject_secret(
            tmp_path, 'synthetic', 'local', 'read-only', True, command,
            mechanism=mechanism, purpose='synthetic validation test',
        )
    assert not store_read


def test_supported_form_mismatch_fails_before_secret_value_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MetadataOnlyCredential(dict[str, object]):
        def __getitem__(self, key: str) -> object:
            if key in {'username', 'password'}:
                raise AssertionError(f'secret field accessed: {key}')
            return super().__getitem__(key)

        def get(self, key: str, default: object = None) -> object:
            if key in {'username', 'password'}:
                raise AssertionError(f'secret field accessed: {key}')
            return super().get(key, default)

    credential = MetadataOnlyCredential(
        kind='username_password', username='synthetic-user', password=_canary(),
    )
    _store(tmp_path, 'version: 1\ncredentials: []\n')
    monkeypatch.setattr(
        credential_module,
        'parse_credential_yaml',
        lambda text: {'version': 1, 'credentials': [{
            'id': 'synthetic',
            'description': 'synthetic test only',
            'severity': 'high',
            'operation': 'read-only',
            'targets': ['local'],
            'credential': credential,
        }]},
    )

    with pytest.raises(CredentialError, match='WB_CREDENTIAL_ADAPTER_UNSUPPORTED'):
        inject_secret(
            tmp_path, 'synthetic', 'local', 'read-only', True,
            ['synthetic-consumer'], mechanism='stdin', purpose='synthetic mismatch test',
        )


def test_non_secret_adapter_fields_remain_permitted_in_command_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    referenced_file = tmp_path / 'synthetic-reference'
    referenced_file.write_text('synthetic', encoding='utf-8')
    referenced_file.chmod(0o600)
    monkeypatch.setenv('WB_SYNTHETIC_REFERENCE', 'synthetic-environment-value')
    monkeypatch.setattr(
        credential_module.subprocess,
        'run',
        lambda *args, **kwargs: type('Completed', (), {'returncode': 0})(),
    )
    cases = [
        ('password_file', {'path': str(referenced_file)}, 'path-reference', str(referenced_file)),
        ('environment_reference', {'variable': 'WB_SYNTHETIC_REFERENCE'}, 'child-environment', 'WB_SYNTHETIC_REFERENCE'),
        ('external_secret_reference', {'provider': 'keychain', 'reference': 'synthetic-reference'}, 'keychain', 'synthetic-reference'),
    ]

    for kind, fields, mechanism, argument in cases:
        root = tmp_path / kind
        _store(root, _yaml_entry(kind, fields))
        result = inject_secret(
            root, 'synthetic', 'local', 'read-only', True,
            ['synthetic-consumer', argument], mechanism=mechanism, purpose='synthetic compatibility test',
        )
        assert result['result'] == 'passed'


def test_secret_command_argument_and_non_utf8_username_password_fail_redacted_before_spawn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    spawned = False

    def forbidden_spawn(*args: object, **kwargs: object) -> object:
        nonlocal spawned
        spawned = True
        raise AssertionError('consumer must not spawn')

    monkeypatch.setattr(credential_module.subprocess, 'run', forbidden_spawn)
    marker = _canary()
    passphrase_root = tmp_path / 'passphrase'
    _store(passphrase_root, _yaml_entry('passphrase', {'passphrase': marker}))
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_CONSUMER_INVALID') as argument_error:
        inject_secret(
            passphrase_root, 'synthetic', 'local', 'read-only', True,
            ['synthetic-consumer', f'prefix-{marker}-suffix'], mechanism='stdin',
            purpose='synthetic containment test',
        )
    assert marker not in str(argument_error.value)

    surrogate = '\ud800'
    credential = {'kind': 'username_password', 'username': surrogate, 'password': marker}
    monkeypatch.setattr(
        credential_module,
        '_entries',
        lambda workspace_root, **kwargs: [{
            'id': 'synthetic',
            'description': 'synthetic test only',
            'severity': 'high',
            'operation': 'read-only',
            'targets': ['local'],
            'credential': credential,
        }],
    )
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_VALUE_ENCODING') as encoding_error:
        inject_secret(
            tmp_path, 'synthetic', 'local', 'read-only', True,
            ['synthetic-consumer'], mechanism='stdin-json', purpose='synthetic encoding test',
        )
    captured = capsys.readouterr()
    visible = str(encoding_error.value) + captured.out + captured.err
    assert marker not in visible
    assert surrogate not in visible
    assert not spawned


def test_passphrase_protected_ssh_key_and_unsafe_external_provider_block(tmp_path: Path) -> None:
    marker = _canary()
    key = tmp_path / 'synthetic-key'
    key.write_text(marker, encoding='utf-8')
    key.chmod(0o600)
    cases = [
        _yaml_entry('ssh_private_key', {'private_key_path': str(key), 'passphrase': marker}),
        _yaml_entry('external_secret_reference', {'provider': 'unsupported-provider', 'reference': marker}),
    ]
    for yaml_text in cases:
        root = tmp_path / uuid.uuid4().hex
        _store(root, yaml_text)
        with pytest.raises(CredentialError, match='ADAPTER_UNSUPPORTED') as captured:
            inject_secret(root, 'synthetic', 'local', 'read-only', True, [sys.executable, '-c', 'raise SystemExit(99)'])
        assert marker not in str(captured.value)
        assert not (root / '.work-bundle').exists()


def test_permissions_extra_files_and_symlink_fail_closed(tmp_path: Path) -> None:
    _store(tmp_path, 'version: 1\ncredentials: []\n')
    (tmp_path / 'credentials/extra').write_text('x', encoding='utf-8')
    with pytest.raises(CredentialError, match='EXTRA_FILE'):
        list_metadata(tmp_path)


@pytest.mark.parametrize('kind', [PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE])
def test_credential_store_rejects_every_link_like_boundary_before_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: PathKind
) -> None:
    store = _store(tmp_path, 'version: 1\ncredentials: []\n')
    original_classifier = credential_module.classify_path
    monkeypatch.setattr(
        credential_module,
        'classify_path',
        lambda path: kind if Path(path) == store else original_classifier(path),
    )

    with pytest.raises(CredentialError, match='WB_CREDENTIAL_LINK_LIKE'):
        list_metadata(tmp_path)


@pytest.mark.parametrize('kind', [PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE])
def test_path_reference_rejects_every_link_like_kind_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: PathKind
) -> None:
    marker = _canary()
    referenced_file = tmp_path / 'synthetic-reference'
    referenced_file.write_text(marker, encoding='utf-8')
    _store(tmp_path, _yaml_entry('password_file', {'path': str(referenced_file)}))
    original_classifier = credential_module.classify_path
    monkeypatch.setattr(
        credential_module,
        'classify_path',
        lambda path: kind if Path(path) == referenced_file else original_classifier(path),
    )
    spawned = False

    def forbidden_spawn(*args: object, **kwargs: object) -> object:
        nonlocal spawned
        spawned = True
        raise AssertionError('consumer must not spawn')

    monkeypatch.setattr(credential_module.subprocess, 'run', forbidden_spawn)

    with pytest.raises(CredentialError, match='WB_CREDENTIAL_REFERENCE_INVALID') as captured:
        inject_secret(
            tmp_path, 'synthetic', 'local', 'read-only', True,
            ['synthetic-consumer'], mechanism='path-reference', purpose='synthetic path test',
        )
    assert marker not in str(captured.value)
    assert not spawned


def test_dispatcher_lists_metadata_only_from_canonical_yaml(tmp_path: Path) -> None:
    marker = _canary()
    _store(tmp_path, _yaml_entry('passphrase', {'passphrase': marker}))
    result = subprocess.run(
        [sys.executable, 'scripts/wb.py', 'credential-list', '--workspace-root', str(tmp_path)],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0
    assert marker not in result.stdout + result.stderr
    assert 'synthetic' in result.stdout and 'passphrase' in result.stdout
    assert json.loads(result.stdout) == [{
        'id': 'synthetic', 'description': 'synthetic test only', 'severity': 'high',
        'operation': 'read-only', 'kind': 'passphrase', 'targets': ['local'],
    }]
    assert not (tmp_path / '.work-bundle/credential-index.yaml').exists()


def _index_workspace(root: Path) -> Path:
    control = root / '.work-bundle'
    control.mkdir()
    metadata = {
        'metadata_version': 4, 'authority': 'canonical',
        'workspace': {'id': 'wb-synthetic', 'slug': 'synthetic', 'mode': 'multi-repository'},
        'control_plane': {'schema_version': 1, 'repository': {'remote': ''}, 'sync_policy': {'mode': 'manual'}},
        'source_repositories': [{
            'id': 'synthetic', 'role': 'source', 'default_branch': 'main',
            'locator': {'type': 'local', 'value': 'synthetic'},
            'workspace_binding': {'type': 'member', 'name': 'synthetic'},
            'materialization': {'required': True}, 'operation_policy': 'inherit',
        }],
    }
    (control / 'project.yaml').write_text(yaml.safe_dump(metadata), encoding='utf-8')
    return control / 'credential-index.yaml'


@pytest.mark.parametrize('kind', [
    'password_file', 'username_password', 'ssh_private_key', 'passphrase',
    'environment_reference', 'external_secret_reference',
])
def test_explicit_index_export_is_closed_and_excludes_all_private_fields(tmp_path: Path, kind: str) -> None:
    marker = _canary()
    fields = {
        'password_file': {'path': marker},
        'username_password': {'username': marker, 'password': marker},
        'ssh_private_key': {'private_key_path': marker, 'passphrase': marker},
        'passphrase': {'passphrase': marker},
        'environment_reference': {'variable': marker},
        'external_secret_reference': {'provider': marker, 'reference': marker},
    }[kind]
    store = _store(tmp_path, _yaml_entry(kind, fields))
    index = _index_workspace(tmp_path)
    (index.parent / '.gitignore').write_text('!credential-index.yaml\n# user text\n', encoding='utf-8')
    before = store.read_bytes()
    result = subprocess.run(
        [sys.executable, 'scripts/wb.py', 'credential-list', '--workspace-root', str(tmp_path), '--export-index'],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    document = yaml.safe_load(index.read_text(encoding='utf-8'))
    assert set(document) == {'schema_version', 'workspace_id', 'generated_at', 'entries'}
    assert document['schema_version'] == 1 and document['workspace_id'] == 'wb-synthetic'
    assert document['generated_at'].endswith('Z')
    assert document['entries'] == [{
        'id': 'synthetic', 'severity': 'high', 'operation': 'read-only', 'credential_kind': kind,
    }]
    assert marker not in index.read_text() + result.stdout + result.stderr
    assert 'synthetic test only' not in index.read_text() + result.stdout
    assert store.read_bytes() == before
    assert '# user text' in (index.parent / '.gitignore').read_text()
    if os.name == 'posix':
        assert index.stat().st_mode & 0o777 == 0o600
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    ignored = subprocess.run(['git', '-C', str(tmp_path), 'check-ignore', '-q', str(index)], check=False)
    assert ignored.returncode == 0


def test_explicit_empty_index_is_distinct_from_missing(tmp_path: Path) -> None:
    index = _index_workspace(tmp_path)
    _store(tmp_path, 'version: 1\ncredentials: []\n')
    assert not index.exists()
    result = credential_module.export_index(tmp_path)
    assert result['entry_count'] == 0
    assert yaml.safe_load(index.read_text())['entries'] == []


@pytest.mark.parametrize('invalid', ['extra-field', 'duplicate-id', 'unknown-kind', 'bad-clock'])
def test_invalid_index_projection_preserves_existing_index_and_ignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid: str,
) -> None:
    index = _index_workspace(tmp_path)
    index.write_text('previous index\n')
    index.chmod(0o600)
    ignore = index.parent / '.gitignore'
    ignore.write_text('# previous policy\n')
    _store(tmp_path, 'version: 1\ncredentials: []\n')
    projection = {
        'schema_version': 1, 'workspace_id': 'wb-synthetic', 'generated_at': '2026-10-10T00:00:00Z',
        'entries': [{'id': 'synthetic', 'severity': 'low', 'operation': 'read-only', 'credential_kind': 'passphrase'}],
    }
    if invalid == 'extra-field':
        projection['entries'][0]['description'] = _canary()
    elif invalid == 'duplicate-id':
        projection['entries'].append(dict(projection['entries'][0]))
    elif invalid == 'unknown-kind':
        projection['entries'][0]['credential_kind'] = 'unsafe'
    else:
        projection['generated_at'] = '2026-99-99T00:00:00Z'
    monkeypatch.setattr(credential_module, '_index_projection', lambda *args: projection)
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_SCHEMA_INVALID'):
        credential_module.export_index(tmp_path)
    assert index.read_text() == 'previous index\n'
    assert ignore.read_text() == '# previous policy\n'


@pytest.mark.parametrize('kind', [PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE])
@pytest.mark.parametrize('component', ['.work-bundle', 'credential-index.yaml', '.gitignore', 'project.yaml'])
def test_index_link_like_destinations_refuse_before_store_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: PathKind, component: str,
) -> None:
    index = _index_workspace(tmp_path)
    original = credential_module.classify_path
    target = index.parent if component == '.work-bundle' else index.parent / component
    monkeypatch.setattr(credential_module, 'classify_path', lambda path: kind if Path(path) == target else original(path))
    monkeypatch.setattr(credential_module, 'list_metadata', lambda *args: pytest.fail('protected store was read'))
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_LINK_LIKE'):
        credential_module.export_index(tmp_path)
    assert not index.exists()


def test_index_atomic_write_failure_restores_old_index_and_ignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import control_plane
    index = _index_workspace(tmp_path)
    index.write_text('old index\n')
    index.chmod(0o600)
    ignore = index.parent / '.gitignore'
    ignore.write_text('# old policy\n')
    _store(tmp_path, 'version: 1\ncredentials: []\n')
    original = control_plane._atomic_write
    def failing_write(path: Path, text: str) -> bool:
        if path == index:
            raise OSError('synthetic failure')
        return original(path, text)
    monkeypatch.setattr(control_plane, '_atomic_write', failing_write)
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_WRITE_FAILED'):
        credential_module.export_index(tmp_path)
    assert index.read_text() == 'old index\n'
    assert ignore.read_text() == '# old policy\n'


def test_index_export_refuses_tracked_destination_and_unsafe_permissions_before_store_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = _index_workspace(tmp_path)
    index.write_text('tracked\n')
    index.chmod(0o600)
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(tmp_path), 'add', str(index)], check=True, capture_output=True)
    monkeypatch.setattr(credential_module, 'list_metadata', lambda *args: pytest.fail('protected store was read'))
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_TRACKED'):
        credential_module.export_index(tmp_path)
    if os.name == 'posix':
        index.chmod(0o644)
        with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_FILE_MODE'):
            credential_module.export_index(tmp_path)


@pytest.mark.parametrize('malformed', ['unknown-field', 'non-scalar-enum'])
def test_invalid_synthetic_store_export_has_safe_failure_and_no_partial_effect(
    tmp_path: Path, malformed: str,
) -> None:
    marker = _canary()
    text = _yaml_entry('passphrase', {'passphrase': marker})
    if malformed == 'unknown-field':
        text += '    unknown: ' + marker + '\n'
    else:
        text = text.replace('severity: high', 'severity: [high]')
    store = _store(tmp_path, text)
    index = _index_workspace(tmp_path)
    index.write_text('old index\n')
    index.chmod(0o600)
    result = subprocess.run(
        [sys.executable, 'scripts/wb.py', 'credential-list', '--workspace-root', str(tmp_path), '--export-index'],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert set(payload) == {'status', 'failure_code'} and payload['status'] == 'blocked'
    assert payload['failure_code'].startswith('WB_CREDENTIAL_')
    assert marker not in result.stdout + result.stderr
    assert result.stderr == ''
    assert store.read_text() == text
    assert index.read_text() == 'old index\n'
    assert not (index.parent / '.gitignore').exists()


def test_index_actual_symlink_and_hardlink_do_not_replace_external_data(tmp_path: Path) -> None:
    index = _index_workspace(tmp_path)
    external = tmp_path / 'outside-index'
    external.write_text('outside data\n')
    external.chmod(0o600)
    index.symlink_to(external)
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_LINK_LIKE'):
        credential_module.export_index(tmp_path)
    assert external.read_text() == 'outside data\n'
    index.unlink()
    os.link(external, index)
    with pytest.raises(CredentialError, match='WB_CREDENTIAL_INDEX_DESTINATION_INVALID'):
        credential_module.export_index(tmp_path)
    assert external.read_text() == 'outside data\n'
