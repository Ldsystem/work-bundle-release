"""Unilateral pre-commit delta sync engine with v4 checkout/worktree isolation and hardened secret exclusions."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import tarfile
from typing import Any, Callable, Sequence

sys.modules.setdefault("wb_remote_sync_engine", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
if str(_REMOTE_DIR) not in sys.path:
    sys.path.insert(0, str(_REMOTE_DIR))

import models as _models_init  # noqa: E402

models = _models_init.load_remote_module("models")
registry = models.load_remote_module("registry")
transport = models.load_remote_module("transport")

DEFAULT_EXCLUDES: tuple[str, ...] = (
    ".git",
    ".work-bundle",
    ".codegraph",
    "credentials",
    "credentials.yaml",
    ".env",
    ".env.*",
    ".env*",
    "*.secret",
    "*.p12",
    "*.pfx",
    "*.pem",
    "*.key",
    "*.ppk",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "node_modules",
    "__pycache__",
    ".venv",
    "target",
    "dist",
    ".DS_Store",
    "Thumbs.db",
)

_MIRROR_ABSENT_MARKER = "__SSH_REMOTE_MIRROR_ABSENT__"


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _normalize_exclude_patterns(extra_excludes: Sequence[str] = ()) -> tuple[str, ...]:
    patterns: list[str] = []
    seen: set[str] = set()
    for raw in (*DEFAULT_EXCLUDES, *extra_excludes):
        cleaned = raw.strip().replace("\\", "/")
        while cleaned.startswith("./"):
            cleaned = cleaned[2:]
        cleaned = cleaned.rstrip("/")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            patterns.append(cleaned)
    return tuple(patterns)


def _is_excluded(rel_posix: str, patterns: Sequence[str]) -> bool:
    """Return True if a POSIX relative path matches any exclusion pattern."""
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return True
    for pat in patterns:
        if "/" in pat:
            if rel_posix == pat or rel_posix.startswith(pat + "/") or fnmatch.fnmatch(rel_posix, pat):
                return True
        else:
            if any(fnmatch.fnmatch(part, pat) for part in parts):
                return True
    return False


def _validate_rel_posix(rel_path: str) -> str:
    """Ensure a relative POSIX path cannot escape the mirror root."""
    if not rel_path or "\x00" in rel_path or "\\" in rel_path or rel_path.startswith("/"):
        raise models.SshRemoteError("INVALID_SYNC_PATH", f"Unsafe relative sync path: {rel_path!r}")
    parts = PurePosixPath(rel_path).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise models.SshRemoteError("INVALID_SYNC_PATH", f"Unsafe relative sync path: {rel_path!r}")
    return "/".join(parts)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _list_candidate_paths(root: Path) -> tuple[list[str], bool]:
    """Return candidate POSIX relative paths via git ls-files or os.walk fallback."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        proc = None

    if proc is not None and proc.returncode == 0:
        raw_items = proc.stdout.split(b"\x00")
        paths: list[str] = []
        seen: set[str] = set()
        for item in raw_items:
            if not item:
                continue
            rel = item.decode("utf-8", errors="surrogateescape").replace("\\", "/")
            if rel and rel not in seen:
                seen.add(rel)
                paths.append(rel)
        return paths, True

    walked: list[str] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        rel_dir = Path(current).relative_to(root).as_posix()
        prefix = "" if rel_dir == "." else rel_dir
        dirs.sort()
        for name in sorted(files):
            walked.append(f"{prefix}/{name}" if prefix else name)
    return walked, False


def _scan_manifest(
    checkout_root: Path | str,
    extra_excludes: Sequence[str] = (),
) -> tuple[dict[str, dict[str, Any]], int]:
    """Scan local checkout into a deterministic manifest and excluded entry count."""
    root = Path(checkout_root).resolve()
    if not root.is_dir():
        raise models.SshRemoteError(
            "CHECKOUT_NOT_FOUND",
            f"Local checkout root does not exist or is not a directory: {root}",
            {"local_checkout_root": str(root)},
        )

    patterns = _normalize_exclude_patterns(extra_excludes)
    excluded_count = 0
    manifest: dict[str, dict[str, Any]] = {}

    candidates, used_git = _list_candidate_paths(root)
    if used_git:
        for rel in candidates:
            if _is_excluded(rel, patterns):
                excluded_count += 1
                continue
            full = root / rel
            if full.is_symlink() or not full.is_file():
                continue
            st = full.stat()
            manifest[rel] = {
                "sha256": _sha256_file(full),
                "size": st.st_size,
                "mode": st.st_mode & 0o777,
            }
    else:
        for current, dirs, files in os.walk(root, followlinks=False):
            rel_dir = Path(current).relative_to(root).as_posix()
            prefix = "" if rel_dir == "." else rel_dir
            kept_dirs: list[str] = []
            for d in sorted(dirs):
                rel_d = f"{prefix}/{d}" if prefix else d
                if _is_excluded(rel_d, patterns):
                    excluded_count += 1
                else:
                    kept_dirs.append(d)
            dirs[:] = kept_dirs

            for name in sorted(files):
                rel_f = f"{prefix}/{name}" if prefix else name
                if _is_excluded(rel_f, patterns):
                    excluded_count += 1
                    continue
                full = root / rel_f
                if full.is_symlink() or not full.is_file():
                    continue
                st = full.stat()
                manifest[rel_f] = {
                    "sha256": _sha256_file(full),
                    "size": st.st_size,
                    "mode": st.st_mode & 0o777,
                }

    return dict(sorted(manifest.items())), excluded_count


def collect_manifest(
    checkout_root: Path | str,
    extra_excludes: Sequence[str] = (),
) -> dict[str, dict[str, Any]]:
    """Collect sorted POSIX relative path -> {sha256, size, mode} manifest."""
    manifest, _ = _scan_manifest(checkout_root, extra_excludes)
    return manifest


def compute_candidate_digest(manifest: dict[str, dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 candidate digest for a manifest."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def resolve_local_sync_root(
    *,
    workspace_root: str | Path | None = None,
    workspace_id: str | None = None,
    repository_id: str | None = None,
    environment: str | None = None,
    execution_id: str | None = None,
    machine_id: str | None = None,
    local: bool = False,
    cwd: str | Path | None = None,
    config_root: str | Path | None = None,
    worktrees_root: str | Path | None = None,
) -> tuple[Path, models.ResolvedTarget]:
    """Resolve the exact canonical v4 checkout or active execution worktree root plus ResolvedTarget."""
    target = registry.resolve_target(
        workspace_root=workspace_root,
        workspace_id=workspace_id,
        repository_id=repository_id,
        environment=environment,
        execution_id=execution_id,
        machine_id=machine_id,
        local=local,
        cwd=cwd,
        config_root=config_root,
        worktrees_root=worktrees_root,
    )
    checkout_root = Path(target.local_checkout_root).resolve()
    if not checkout_root.is_dir():
        raise models.SshRemoteError(
            "CHECKOUT_NOT_FOUND",
            f"Resolved sync root does not exist or is not a directory: {checkout_root}",
            {"local_checkout_root": str(checkout_root)},
        )
    # Guard against accidental sync of a nonsource v4 container root.
    if target.workspace_root is not None and checkout_root == Path(target.workspace_root).resolve():
        raise models.SshRemoteError(
            "CONTAINER_ROOT_SYNC_FORBIDDEN",
            "Refusing to sync a nonsource WorkBundle container root; select a member repository or execution worktree.",
            {"workspace_id": target.workspace_id},
        )
    return checkout_root, target


def _mirror_id_and_state_file(target: models.ResolvedTarget) -> tuple[str, str]:
    machine_id = target.machine.machine_id if target.machine is not None else "local"
    key_material = json.dumps(
        {
            "machine_id": machine_id,
            "workspace_id": target.workspace_id,
            "repository_id": target.repository_id,
            "environment": target.environment,
            "execution_id": target.execution_id,
            "remote_mirror_root": target.remote_mirror_root or "",
        },
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(key_material).hexdigest()[:16]
    mirror_id = f"mir-{digest}"
    return mirror_id, f"{mirror_id}.json"


def _sync_state_path(state_file: str, config_root: Path | str | None = None) -> Path:
    return models.resolve_remote_state_dir(config_root) / "sync-state" / state_file


def _load_sync_state(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return models.load_json_object(path)
    except models.SshRemoteError:
        return None


def _unwrap_result(result: Any) -> tuple[int, str, str]:
    if isinstance(result, dict):
        rc = int(result.get("returncode", 0))
        out = result.get("stdout", "")
        err = result.get("stderr", "")
    else:
        rc = int(getattr(result, "returncode", 0))
        out = getattr(result, "stdout", "")
        err = getattr(result, "stderr", "")
    if isinstance(out, bytes):
        out = out.decode("utf-8", errors="replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", errors="replace")
    return rc, out or "", err or ""


def _build_remote_probe_command(os_family: str, mirror_root: str) -> str:
    if os_family == "windows":
        q_mirror = _ps_quote(mirror_root)
        return (
            f"$m = {q_mirror}; "
            f"if (-not (Test-Path -LiteralPath $m -PathType Container)) {{ Write-Output '{_MIRROR_ABSENT_MARKER}'; exit 0 }}; "
            "$r = (Resolve-Path -LiteralPath $m).Path.TrimEnd('\\','/'); "
            "Get-ChildItem -LiteralPath $r -Recurse -File -Force | ForEach-Object { "
            "$rel = $_.FullName.Substring($r.Length + 1).Replace('\\','/'); "
            "$h = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(); "
            'Write-Output "$h`t$rel" '
            "}"
        )

    q_mirror = shlex.quote(mirror_root)
    py_probe = (
        "import hashlib,os,sys;"
        "root=os.path.abspath(sys.argv[1]);"
        "\nfor cur,dirs,files in os.walk(root):"
        "\n for fn in sorted(files):"
        "\n  p=os.path.join(cur,fn)"
        "\n  if os.path.islink(p): continue"
        "\n  rel=os.path.relpath(p,root).replace(os.sep,'/')"
        "\n  h=hashlib.sha256()"
        "\n  with open(p,'rb') as f:"
        "\n   for c in iter(lambda:f.read(65536),b''): h.update(c)"
        "\n  print(f'{h.hexdigest()}\\t{rel}')"
    )
    return (
        f"if [ ! -d {q_mirror} ]; then printf '%s\\n' '{_MIRROR_ABSENT_MARKER}'; exit 0; fi; "
        f"if command -v python3 >/dev/null 2>&1; then "
        f"python3 -c {shlex.quote(py_probe)} {q_mirror}; "
        f"else "
        f"cd {q_mirror} && find . -type f | LC_ALL=C sort | while IFS= read -r f; do "
        'rel=${f#./}; h=$(sha256sum "$f" | awk \'{print $1}\'); printf \'%s\\t%s\\n\' "$h" "$rel"; '
        "done; fi"
    )


def _parse_remote_probe(stdout: str, exclude_patterns: Sequence[str]) -> dict[str, str] | None:
    lines = [line.rstrip("\r") for line in stdout.splitlines() if line.strip()]
    if lines == [_MIRROR_ABSENT_MARKER]:
        return None
    if _MIRROR_ABSENT_MARKER in lines and len(lines) == 1:
        return None

    remote_hashes: dict[str, str] = {}
    for line in lines:
        if line == _MIRROR_ABSENT_MARKER:
            return None
        if "\t" not in line:
            continue
        sha, rel = line.split("\t", 1)
        rel_norm = rel.strip().replace("\\", "/")
        while rel_norm.startswith("./"):
            rel_norm = rel_norm[2:]
        if not rel_norm or _is_excluded(rel_norm, exclude_patterns):
            continue
        remote_hashes[rel_norm] = sha.strip().lower()
    return remote_hashes


def _probe_remote_manifest(
    target: models.ResolvedTarget,
    exclude_patterns: Sequence[str],
    *,
    config_root: Path | str | None = None,
    check_keychain: bool = True,
    runner: Callable[..., Any] | None = None,
) -> dict[str, str] | None:
    assert target.machine is not None
    assert target.remote_mirror_root is not None
    cmd = _build_remote_probe_command(target.machine.os_family, target.remote_mirror_root)
    res = transport.run_remote_command(
        target.machine,
        None,
        cmd,
        check_keychain=check_keychain,
        config_root=config_root,
        attribution=target.attribution(),
        runner=runner,
    )
    rc, out, err = _unwrap_result(res)
    if rc != 0:
        raise models.SshRemoteError(
            "SYNC_PROBE_FAILED",
            f"Failed to inspect remote mirror '{target.remote_mirror_root}' on {target.machine.machine_id}: {err.strip() or f'exit {rc}'}",
            {"machine_id": target.machine.machine_id, "returncode": rc},
        )
    return _parse_remote_probe(out, exclude_patterns)


def _build_pax_tar_bytes(checkout_root: Path, rel_paths: Sequence[str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for rel in rel_paths:
            _validate_rel_posix(rel)
            tf.add(checkout_root / rel, arcname=rel, recursive=False)
    return buf.getvalue()


def _transfer_via_tar(
    target: models.ResolvedTarget,
    checkout_root: Path,
    to_upload: Sequence[str],
    to_delete: Sequence[str],
    *,
    config_root: Path | str | None = None,
    check_keychain: bool = True,
    runner: Callable[..., Any] | None = None,
) -> None:
    assert target.machine is not None
    assert target.remote_mirror_root is not None
    mirror = target.remote_mirror_root
    os_family = target.machine.os_family

    if to_upload:
        tar_bytes = _build_pax_tar_bytes(checkout_root, to_upload)
        if os_family == "windows":
            q_mirror = _ps_quote(mirror)
            cmd = f"New-Item -ItemType Directory -Force -Path {q_mirror} | Out-Null; & tar.exe -xf - -C {q_mirror}"
        else:
            q_mirror = shlex.quote(mirror)
            cmd = f"mkdir -p {q_mirror} && tar -xf - -C {q_mirror}"

        res = transport.run_remote_command(
            target.machine,
            None,
            cmd,
            stdin_data=tar_bytes,
            check_keychain=check_keychain,
            config_root=config_root,
            attribution=target.attribution(),
            runner=runner,
        )
        rc, _, err = _unwrap_result(res)
        if rc != 0:
            raise models.SshRemoteError(
                "SYNC_TRANSFER_FAILED",
                f"tar upload to {target.machine.machine_id}:{mirror} failed: {err.strip() or f'exit {rc}'}",
                {"machine_id": target.machine.machine_id, "returncode": rc},
            )
    else:
        if os_family == "windows":
            cmd = f"New-Item -ItemType Directory -Force -Path {_ps_quote(mirror)} | Out-Null"
        else:
            cmd = f"mkdir -p {shlex.quote(mirror)}"
        res = transport.run_remote_command(
            target.machine,
            None,
            cmd,
            check_keychain=check_keychain,
            config_root=config_root,
            attribution=target.attribution(),
            runner=runner,
        )
        rc, _, err = _unwrap_result(res)
        if rc != 0:
            raise models.SshRemoteError(
                "SYNC_MKDIR_FAILED",
                f"Failed to prepare remote mirror {mirror}: {err.strip() or f'exit {rc}'}",
                {"machine_id": target.machine.machine_id, "returncode": rc},
            )

    if to_delete:
        validated = [_validate_rel_posix(p) for p in to_delete]
        chunk_size = 100
        for idx in range(0, len(validated), chunk_size):
            batch = validated[idx : idx + chunk_size]
            if os_family == "windows":
                q_mirror = _ps_quote(mirror)
                arr = ", ".join(_ps_quote(p.replace("/", "\\")) for p in batch)
                cmd = (
                    f"$m = {q_mirror}; "
                    f"foreach ($rel in @({arr})) {{ "
                    "$p = Join-Path $m $rel; "
                    "if (Test-Path -LiteralPath $p -PathType Leaf) { Remove-Item -LiteralPath $p -Force } "
                    "}"
                )
            else:
                q_mirror = shlex.quote(mirror)
                quoted_files = " ".join(shlex.quote(p) for p in batch)
                cmd = f"cd {q_mirror} && rm -f -- {quoted_files}"

            res = transport.run_remote_command(
                target.machine,
                None,
                cmd,
                check_keychain=check_keychain,
                config_root=config_root,
                attribution=target.attribution(),
                runner=runner,
            )
            rc, _, err = _unwrap_result(res)
            if rc != 0:
                raise models.SshRemoteError(
                    "SYNC_DELETE_FAILED",
                    f"Failed to delete removed files on {target.machine.machine_id}: {err.strip() or f'exit {rc}'}",
                    {"machine_id": target.machine.machine_id, "returncode": rc},
                )


def _transfer_via_rsync(
    target: models.ResolvedTarget,
    checkout_root: Path,
    exclude_patterns: Sequence[str],
    *,
    config_root: Path | str | None = None,
    check_keychain: bool = True,
    runner: Callable[..., Any] | None = None,
) -> None:
    assert target.machine is not None
    assert target.remote_mirror_root is not None
    run = runner or subprocess.run

    if check_keychain and sys.platform == "darwin":
        transport.ensure_macos_keychain_identities(target.machine.ssh_alias, runner=run)

    cm_path, uses_fallback = transport.control_master_path(config_root=config_root, ensure_dir=True)
    ssh_args = transport.build_ssh_base_args(
        target.machine,
        control_master=cm_path is not None,
        control_path=cm_path,
        config_root=config_root,
        ensure_socket_dir=False,
    )
    ssh_cmd = " ".join(shlex.quote(arg) for arg in ssh_args)

    mirror = target.remote_mirror_root.rstrip("/") + "/"
    src = str(checkout_root).rstrip("/") + "/"
    cmd = ["rsync", "-az", "--delete", "-e", ssh_cmd]
    cmd.append(f"--rsync-path=mkdir -p {shlex.quote(target.remote_mirror_root)} && rsync")
    for pat in exclude_patterns:
        cmd.extend(["--exclude", pat])
    cmd.extend([src, f"{target.machine.ssh_alias}:{mirror}"])

    res = run(cmd, capture_output=True, text=True, timeout=300)
    rc, _, err = _unwrap_result(res)
    if rc != 0:
        raise models.SshRemoteError(
            "SYNC_RSYNC_FAILED",
            f"rsync failed for {target.machine.machine_id}:{target.remote_mirror_root}: {err.strip() or f'exit {rc}'}",
            {"machine_id": target.machine.machine_id, "returncode": rc},
        )
    if cm_path is not None:
        try:
            transport.record_control_master_connection(
                target.machine,
                cm_path,
                uses_short_fallback=uses_fallback,
                state="active",
                config_root=config_root,
                attribution=target.attribution(),
            )
        except models.SshRemoteError:
            pass


def _select_transport(target: models.ResolvedTarget) -> str:
    assert target.machine is not None
    pref = target.preferred_sync or "auto"
    if pref not in models.VALID_SYNC_MODES:
        raise models.SshRemoteError(
            "INVALID_SYNC_MODE",
            f"Unsupported preferred_sync mode: {pref!r}",
            {"preferred_sync": pref},
        )
    has_rsync = bool((target.machine.probe or {}).get("has_rsync"))
    if pref == "rsync":
        if target.machine.os_family != "linux" or not has_rsync:
            raise models.SshRemoteError(
                "RSYNC_UNAVAILABLE",
                f"rsync transport requested for {target.machine.machine_id}, but host is {target.machine.os_family} with has_rsync={has_rsync}",
                {"machine_id": target.machine.machine_id, "os_family": target.machine.os_family, "has_rsync": has_rsync},
            )
        return "rsync"
    if pref == "auto" and target.machine.os_family == "linux" and has_rsync:
        return "rsync"
    return "tar"


def _record_mirror_in_ledger(
    *,
    mirror_id: str,
    state_file: str,
    target: models.ResolvedTarget,
    checkout_root: Path,
    candidate_digest: str,
    transport_used: str,
    file_count: int,
    total_bytes: int,
    config_root: Path | str | None,
) -> None:
    now = models.utc_now_rfc3339()
    machine_id = target.machine.machine_id if target.machine is not None else "local"

    def _mutate(ledger: dict[str, Any]) -> None:
        existing = ledger["mirrors"].get(mirror_id) or {}
        ledger["mirrors"][mirror_id] = {
            "mirror_id": mirror_id,
            "workspace_id": target.workspace_id,
            "repository_id": target.repository_id,
            "environment": target.environment,
            "execution_id": target.execution_id,
            "machine_id": machine_id,
            "mirror_slug": target.mirror_slug or models.compute_mirror_slug(
                repository_id=target.repository_id,
                environment=target.environment,
                execution_id=target.execution_id,
                fallback_name=checkout_root.name or "mirror",
            ),
            "remote_mirror_root": str(target.remote_mirror_root or checkout_root),
            "local_checkout_root": str(checkout_root),
            "sync_state_file": state_file,
            "is_execution_mirror": bool(target.is_execution_mirror),
            "transport_used": transport_used,
            "candidate_digest": candidate_digest,
            "file_count": int(file_count),
            "total_bytes": int(total_bytes),
            "state": "active",
            "created_at": existing.get("created_at") or now,
            "last_synced_at": now,
            "updated_at": now,
        }

    registry.mutate_ledger(_mutate, config_root=config_root)


def sync_repository(
    target: models.ResolvedTarget,
    *,
    force: bool = False,
    check_keychain: bool = True,
    runner: Callable[..., Any] | None = None,
    config_root: Path | str | None = None,
) -> dict[str, Any]:
    """Unilaterally sync local checkout/worktree deltas to the owned remote mirror and update ledger."""
    checkout_root = Path(target.local_checkout_root).resolve()
    exclude_patterns = _normalize_exclude_patterns(target.sync_excludes)
    local_manifest, excluded_count = _scan_manifest(checkout_root, target.sync_excludes)
    candidate_digest = compute_candidate_digest(local_manifest)
    file_count = len(local_manifest)
    total_bytes = sum(int(meta.get("size", 0)) for meta in local_manifest.values())

    mirror_id, state_file = _mirror_id_and_state_file(target)
    state_path = _sync_state_path(state_file, config_root)
    now = models.utc_now_rfc3339()

    if target.is_local:
        machine_id = target.machine.machine_id if target.machine is not None else "local"
        models.atomic_write_json(
            state_path,
            {
                "schema_version": 1,
                "mirror_id": mirror_id,
                "target_name": target.target_name,
                "machine_id": machine_id,
                "workspace_id": target.workspace_id,
                "repository_id": target.repository_id,
                "environment": target.environment,
                "execution_id": target.execution_id,
                "local_checkout_root": str(checkout_root),
                "remote_mirror_root": target.remote_mirror_root,
                "candidate_digest": candidate_digest,
                "transport_used": "local",
                "updated_at": now,
                "manifest": local_manifest,
            },
        )
        _record_mirror_in_ledger(
            mirror_id=mirror_id,
            state_file=state_file,
            target=target,
            checkout_root=checkout_root,
            candidate_digest=candidate_digest,
            transport_used="local",
            file_count=file_count,
            total_bytes=total_bytes,
            config_root=config_root,
        )
        return {
            "mirror_id": mirror_id,
            "mirror_slug": target.mirror_slug,
            "candidate_digest": candidate_digest,
            "transport_used": "local",
            "uploaded_count": 0,
            "deleted_count": 0,
            "unchanged_count": file_count,
            "excluded_count": excluded_count,
            "file_count": file_count,
            "total_bytes": total_bytes,
        }

    if target.machine is None:
        raise models.SshRemoteError(
            "REMOTE_MACHINE_REQUIRED",
            f"Target '{target.target_name}' requires a remote MachineSpec",
            {"target_name": target.target_name},
        )
    if not target.remote_mirror_root:
        raise models.SshRemoteError(
            "MIRROR_ROOT_MISSING",
            f"Target '{target.target_name}' has no remote_mirror_root configured.",
            {"target_name": target.target_name, "machine_id": target.machine.machine_id},
        )

    last_state = _load_sync_state(state_path)
    last_manifest: dict[str, dict[str, Any]] | None = (
        last_state.get("manifest") if isinstance(last_state, dict) and isinstance(last_state.get("manifest"), dict) else None
    )

    remote_hashes = _probe_remote_manifest(
        target,
        exclude_patterns,
        config_root=config_root,
        check_keychain=check_keychain,
        runner=runner,
    )

    if not force and remote_hashes is not None:
        expected = last_manifest if last_manifest is not None else local_manifest
        modified_on_remote = sorted(
            p for p, r_sha in remote_hashes.items() if p in expected and expected[p].get("sha256") != r_sha
        )
        unexpected_on_remote = sorted(p for p in remote_hashes if p not in expected)
        if modified_on_remote or unexpected_on_remote:
            raise models.SshRemoteError(
                "REMOTE_DRIFT_DETECTED",
                (
                    f"Unexpected remote mirror drift detected on {target.machine.machine_id}:{target.remote_mirror_root} "
                    f"({len(modified_on_remote)} modified, {len(unexpected_on_remote)} unexpected). Re-run with --force to overwrite."
                ),
                {
                    "machine_id": target.machine.machine_id,
                    "modified": modified_on_remote[:20],
                    "unexpected": unexpected_on_remote[:20],
                },
            )

    if remote_hashes is None:
        to_upload = sorted(local_manifest.keys())
        to_delete: list[str] = []
    else:
        to_upload = sorted(
            p
            for p, meta in local_manifest.items()
            if remote_hashes.get(p) != meta["sha256"]
            or (last_manifest is not None and (last_manifest.get(p) or {}).get("mode") != meta["mode"])
        )
        to_delete = sorted(p for p in remote_hashes if p not in local_manifest)

    unchanged_count = len(local_manifest) - len(to_upload)
    transport_used = _select_transport(target)

    if transport_used == "rsync":
        _transfer_via_rsync(
            target,
            checkout_root,
            exclude_patterns,
            config_root=config_root,
            check_keychain=check_keychain,
            runner=runner,
        )
    else:
        _transfer_via_tar(
            target,
            checkout_root,
            to_upload,
            to_delete,
            config_root=config_root,
            check_keychain=check_keychain,
            runner=runner,
        )

    models.atomic_write_json(
        state_path,
        {
            "schema_version": 1,
            "mirror_id": mirror_id,
            "target_name": target.target_name,
            "machine_id": target.machine.machine_id,
            "workspace_id": target.workspace_id,
            "repository_id": target.repository_id,
            "environment": target.environment,
            "execution_id": target.execution_id,
            "is_execution_mirror": bool(target.is_execution_mirror),
            "local_checkout_root": str(checkout_root),
            "remote_mirror_root": target.remote_mirror_root,
            "candidate_digest": candidate_digest,
            "transport_used": transport_used,
            "updated_at": now,
            "manifest": local_manifest,
        },
    )
    _record_mirror_in_ledger(
        mirror_id=mirror_id,
        state_file=state_file,
        target=target,
        checkout_root=checkout_root,
        candidate_digest=candidate_digest,
        transport_used=transport_used,
        file_count=file_count,
        total_bytes=total_bytes,
        config_root=config_root,
    )

    return {
        "mirror_id": mirror_id,
        "mirror_slug": target.mirror_slug,
        "candidate_digest": candidate_digest,
        "transport_used": transport_used,
        "uploaded_count": len(to_upload),
        "deleted_count": len(to_delete),
        "unchanged_count": unchanged_count,
        "excluded_count": excluded_count,
        "file_count": file_count,
        "total_bytes": total_bytes,
    }


sync_to_remote = sync_repository
