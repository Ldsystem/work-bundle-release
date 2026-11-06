from __future__ import annotations

import json
import shutil
import subprocess
import re
import tempfile
from pathlib import Path

from workspace import WorkspaceTransaction
from branch_policy import require_nonprotected_working_branch


class ProvisionMemberError(RuntimeError):
    def __init__(self, code: str, result: dict[str, object]) -> None:
        super().__init__(code)
        self.code = code
        self.result = result


def _git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(['git', *args], cwd=cwd, text=True, encoding='utf-8',
                            errors='surrogateescape', capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'WB_GIT_FAILED')
    return result.stdout.strip()


def _inside(root: Path, candidate: Path) -> bool:
    root, candidate = root.resolve(), candidate.resolve()
    return candidate == root or root in candidate.parents


def verify_git_control_scope(workspace_root: Path, project_root: Path) -> dict[str, str | bool]:
    common = Path(_git('-C', str(project_root), 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    valid = _inside(workspace_root, project_root) and _inside(workspace_root, common)
    return {'valid': valid, 'project_root': str(project_root.resolve()), 'git_common_dir': str(common.resolve())}


def _link_like(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def source_store(workspace_root: Path, repository_id: str) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', repository_id) or repository_id in {'.', '..'}:
        raise ValueError('WB_REPOSITORY_ID_INVALID')
    root = workspace_root.absolute()
    store = root / '.work-bundle' / 'git' / f'{repository_id}.git'
    if any(_link_like(path) for path in (root, store.parent.parent, store.parent, store)):
        raise ValueError('WB_MANAGED_SOURCE_PATH_LINKED')
    return store


def managed_source_layout(workspace_root: Path, member: Path, repository_id: str) -> dict[str, object]:
    store = source_store(workspace_root, repository_id)
    result: dict[str, object] = {'valid': False, 'repository_id': repository_id,
                                'member': str(member), 'expected_git_common_dir': str(store)}
    if _link_like(member) or member.resolve().parent != workspace_root.resolve():
        return result
    try:
        common = Path(_git('-C', str(member), 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()
        result['actual_git_common_dir'] = str(common)
        result['valid'] = (
            common == store.resolve() and (member / '.git').is_file()
            and not _link_like(member / '.git')
            and _git('--git-dir', str(store), 'rev-parse', '--is-bare-repository') == 'true'
            and any(Path(entry[9:]).resolve() == member.resolve()
                    for entry in _git('--git-dir', str(store), 'worktree', 'list', '--porcelain', '-z').split('\0')
                    if entry.startswith('worktree ') and Path(entry[9:]).is_absolute())
        )
    except (OSError, RuntimeError):
        pass
    return result


def discard_materialized_source(workspace_root: Path, member: Path, repository_id: str) -> None:
    """Rollback only a member/store pair the calling transaction just created."""
    store = source_store(workspace_root, repository_id)
    if store.is_dir() and member.exists():
        observed = subprocess.run(['git', '-C', str(member), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                  capture_output=True, text=True, check=False)
        if observed.returncode == 0 and Path(observed.stdout.strip()).resolve() == store.resolve():
            _git('--git-dir', str(store), 'worktree', 'remove', '--force', str(member))
    if store.is_dir():
        shutil.rmtree(store)


def native_unborn_supported() -> bool:
    # `worktree add -h` needs repository context even though it only prints help.
    # A disposable bare store works for source installs and packaged toolkits.
    with tempfile.TemporaryDirectory(prefix='wb-git-capability-') as temporary:
        initialized = subprocess.run(['git', 'init', '--bare', '--quiet', temporary],
                                     capture_output=True, text=True)
        if initialized.returncode:
            return False
        result = subprocess.run(['git', '--git-dir', temporary, 'worktree', 'add', '-h'],
                                capture_output=True, text=True)
        return '--orphan' in result.stdout + result.stderr


def preflight_materialize_source(remote: str, branch: str, *, release_branch: str = 'main', protected_patterns=()) -> str:
    branch = require_nonprotected_working_branch(branch, release_branch=release_branch, protected_patterns=protected_patterns)
    _git('check-ref-format', '--branch', release_branch)
    if not remote and not native_unborn_supported():
        raise ValueError('WB_MANAGED_SOURCE_UNBORN_UNSUPPORTED')
    return branch


def materialize_source(workspace_root: Path, member: Path, repository_id: str, remote: str, branch: str,
                       *, release_branch: str = 'main', protected_patterns=()) -> None:
    """Create the independent source store and its permanent member, without commits."""
    store = source_store(workspace_root, repository_id)
    if member.resolve().parent != workspace_root.resolve() or _link_like(member):
        raise ValueError('WB_MANAGED_SOURCE_PATH_INVALID')
    if member.exists() or store.exists():
        raise ValueError('WB_MANAGED_SOURCE_COLLISION')
    branch = preflight_materialize_source(remote, branch, release_branch=release_branch, protected_patterns=protected_patterns)
    _git('check-ref-format', '--branch', branch)
    store.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation establishes this invocation's rollback scope. A failed
    # reservation is outside the cleanup block and owns no existing store.
    store.mkdir()
    try:
        if remote:
            _git('clone', '--bare', '--no-hardlinks', '--', remote, str(store))
            _git('--git-dir', str(store), 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*')
        else:
            _git('init', '--bare', '--initial-branch', branch, str(store))
        selected = subprocess.run(['git', '--git-dir', str(store), 'show-ref', '--verify', '--quiet', f'refs/heads/{branch}']).returncode == 0
        if selected:
            if remote:
                _git('--git-dir', str(store), 'update-ref', f'refs/remotes/origin/{branch}', f'refs/heads/{branch}')
                _git('--git-dir', str(store), 'config', f'branch.{branch}.remote', 'origin')
                _git('--git-dir', str(store), 'config', f'branch.{branch}.merge', f'refs/heads/{branch}')
            _git('--git-dir', str(store), 'worktree', 'add', str(member), branch)
        else:
            if _git('--git-dir', str(store), 'for-each-ref', '--format=%(refname)'):
                # Resolve only concrete existing local heads; never reset the release.
                observed_default = _git('--git-dir', str(store), 'symbolic-ref', '--short', 'HEAD')
                base = None
                for name in dict.fromkeys((release_branch, observed_default)):
                    _git('check-ref-format', '--branch', name)
                    head = subprocess.run(['git', '--git-dir', str(store), 'rev-parse', '--verify', f'refs/heads/{name}^{{commit}}'], capture_output=True, text=True)
                    if head.returncode == 0:
                        base = head.stdout.strip()
                        break
                if base is None:
                    raise ValueError('WB_MANAGED_SOURCE_BRANCH_MISSING')
                _git('--git-dir', str(store), 'worktree', 'add', '-b', branch, str(member), base)
            else:
                if not native_unborn_supported():
                    raise ValueError('WB_MANAGED_SOURCE_UNBORN_UNSUPPORTED')
                _git('--git-dir', str(store), 'worktree', 'add', '--orphan', '-b', branch, str(member))
        if not managed_source_layout(workspace_root, member, repository_id)['valid']:
            raise ValueError('WB_MANAGED_SOURCE_IDENTITY_INVALID')
    except (OSError, RuntimeError, ValueError):
        discard_materialized_source(workspace_root, member, repository_id)
        raise


def convert_source_store(workspace_root: Path, member: Path, repository_id: str, branch: str, publish) -> None:
    """Move an ordinary Git directory, keeping source files/index untouched.

    The caller preflights the selected source and publishes its existing atomic
    device-binding transaction inside this operation so a failure restores Git too.
    """
    store = source_store(workspace_root, repository_id)
    original = member / '.git'
    if store.exists() or _link_like(original) or not original.is_dir():
        raise ValueError('WB_MANAGED_SOURCE_CONVERSION_UNSUPPORTED')
    config = (original / 'config').read_bytes()
    store.parent.mkdir(parents=True, exist_ok=True)
    administrative: Path | None = None
    original.rename(store)
    try:
        _git('--git-dir', str(store), 'config', 'core.bare', 'true')
        with tempfile.TemporaryDirectory(prefix='.source-conversion-', dir=store.parent) as temporary:
            checkout = Path(temporary) / 'checkout'
            _git('--git-dir', str(store), 'worktree', 'add', '--no-checkout', str(checkout), branch)
            administrative = Path(_git('-C', str(checkout), 'rev-parse', '--absolute-git-dir'))
            if (store / 'index').exists():
                (store / 'index').replace(administrative / 'index')
            if (store / 'logs/HEAD').exists():
                (administrative / 'logs').mkdir(exist_ok=True)
                (store / 'logs/HEAD').replace(administrative / 'logs/HEAD')
            (checkout / '.git').replace(original)
            _git('--git-dir', str(store), 'worktree', 'repair', str(member))
            if not managed_source_layout(workspace_root, member, repository_id)['valid']:
                raise ValueError('WB_MANAGED_SOURCE_IDENTITY_INVALID')
        publish()
    except BaseException:
        if original.is_file() and not _link_like(original):
            original.unlink()
        if administrative is not None:
            if (administrative / 'index').exists():
                (administrative / 'index').replace(store / 'index')
            if (administrative / 'logs/HEAD').exists():
                (store / 'logs').mkdir(exist_ok=True)
                (administrative / 'logs/HEAD').replace(store / 'logs/HEAD')
            shutil.rmtree(administrative)
        (store / 'config').write_bytes(config)
        store.rename(original)
        raise


def _remove_created_member(
    control: Path,
    target: Path,
    branch: str,
    *,
    keep_control: bool,
    keep_target: bool,
    delete_branch: bool,
) -> dict[str, object]:
    if control.exists() and target.exists():
        subprocess.run(
            ['git', '--git-dir', str(control), 'worktree', 'remove', '--force', str(target)],
            text=True,
            capture_output=True,
            check=False,
        )
    if target.exists():
        shutil.rmtree(target)
    if keep_target:
        target.mkdir(parents=True, exist_ok=True)
    if control.exists() and keep_control and delete_branch:
        subprocess.run(
            ['git', '--git-dir', str(control), 'branch', '-D', branch],
            text=True,
            capture_output=True,
            check=False,
        )
    if control.exists() and not keep_control:
        shutil.rmtree(control)
    return {
        'state': 'completed',
        'control_preserved': keep_control,
        'target_preserved': keep_target,
    }


def _provision_failure(
    transaction: WorkspaceTransaction,
    workspace_root: Path,
    repository_id: str,
    code: str,
    rollback: dict[str, object],
) -> ProvisionMemberError:
    result = transaction.fail(code)
    result.update({
        'registry_status': 'unchanged',
        'metadata_status': 'unchanged',
        'rollback': rollback,
    })
    recovery = workspace_root / '.work-bundle' / 'transactions' / f'provision-{repository_id}.json'
    transaction.own(recovery)
    recovery.parent.mkdir(parents=True, exist_ok=True)
    recovery.write_text(
        json.dumps(
            {
                'id': transaction.transaction_id,
                'state': 'failed',
                'failure_code': code,
                'registry_status': 'unchanged',
                'metadata_status': 'unchanged',
                'rollback': rollback,
            },
            sort_keys=True,
        ) + '\n',
        encoding='utf-8',
    )
    result['owned_paths'] = [str(path) for path in sorted(transaction.changed_paths)]
    result['recovery_record'] = str(recovery)
    return ProvisionMemberError(code, result)


def provision_member(workspace_root: Path, origin: Path, repository_id: str, branch: str, base_ref: str = 'HEAD') -> dict[str, object]:
    workspace_root = workspace_root.resolve()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', repository_id):
        raise ValueError('WB_REPOSITORY_ID_INVALID')
    control = workspace_root / '.work-bundle' / 'git' / f'{repository_id}.git'
    target = workspace_root / repository_id
    transaction = WorkspaceTransaction(workspace_root, f'provision-{repository_id}')
    transaction.own(control)
    transaction.own(target)
    if target.exists() and any(target.iterdir()):
        raise ValueError('WB_WORKTREE_TARGET_COLLISION')
    control_preexisting = control.exists()
    target_preexisting = target.exists()
    attempted_add = False
    try:
        control.parent.mkdir(parents=True, exist_ok=True)
        if not control_preexisting:
            _git('clone', '--bare', '--no-hardlinks', str(origin.resolve()), str(control))
        branches = _git('--git-dir', str(control), 'worktree', 'list', '--porcelain')
        if f'branch refs/heads/{branch}' in branches:
            raise RuntimeError('WB_WORKTREE_BRANCH_CONFLICT')
        attempted_add = True
        _git('--git-dir', str(control), 'worktree', 'add', '-b', branch, str(target), base_ref)
        verification = verify_git_control_scope(workspace_root, target)
        if not verification['valid']:
            raise RuntimeError('WB_GIT_CONTROL_SCOPE_EXTERNAL')
    except (OSError, RuntimeError) as exc:
        code = str(exc) or 'WB_GIT_FAILED'
        rollback = _remove_created_member(
            control,
            target,
            branch,
            keep_control=control_preexisting,
            keep_target=target_preexisting,
            delete_branch=attempted_add,
        )
        raise _provision_failure(transaction, workspace_root, repository_id, code, rollback) from exc
    transaction.state = 'verified'
    recovery = workspace_root / '.work-bundle' / 'transactions' / f'provision-{repository_id}.json'
    recovery.unlink(missing_ok=True)
    transaction_result = transaction.result()
    transaction_result.update({'registry_status': 'pending', 'metadata_status': 'pending'})
    return {
        'repository_id': repository_id,
        'project_root': str(target),
        'git_control_root': str(control),
        'branch': branch,
        'base_ref': base_ref,
        'verification': verification,
        'transaction': transaction_result,
        'git_actions': [],
    }
