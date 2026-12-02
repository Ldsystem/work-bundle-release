# WorkBundle SSH Remote Execution Contracts

## Portable vs. Device-Local Boundary

WorkBundle keeps local repository registration and checkout ownership completely unchanged:

- **Portable per-repository marker**: Optional closed `remote_execution` block on `source_repositories[]` in `<workspace_root>/.work-bundle/project.yaml`, conforming to [repository-remote-execution-v1.schema.json](../../infrastructure/contract/repository-remote-execution-v1.schema.json).
  - Fields: `schema_version: 1`, `mode: required | preferred`, `environments` (1+ keys matching `^[a-z0-9][a-z0-9_-]*$`, each declaring `os_family: linux | windows` plus optional `arch`, `purpose`, `preferred_sync: auto | tar | rsync`, `sync_excludes`), and `default_environment` referencing a declared environment key.
  - Strictly portable: forbids hostnames, IP literals, SSH aliases, `user@host`, `ssh://` URIs, machine IDs, and absolute or `..`-traversing paths.
  - Task-v5 `interfaces.external_targets` encodes selected remote validation environments as `remote.<repository_id>.<env>`.
- **Device-local state**: All machine definitions, bindings, sync manifests, resource ledger entries, and ControlMaster sockets live under `$WB_CONFIG_ROOT/ssh-remote/` (default `~/.work-bundle/ssh-remote/`), persisted via `platform_runtime.py` atomic/locked I/O and parsed with `_UniqueKeyLoader`:

| Artifact | Purpose | Schema |
| --- | --- | --- |
| `machines.yaml` | Reusable SSH machine definitions and cached capability probes | [machines-v1.schema.json](./machines-v1.schema.json) |
| `bindings.yaml` | Device-local `(workspace_id, repository_id, environment) -> (machine_id, remote_mirror_root, preferred_sync?, sync_excludes?)` | [bindings-v1.schema.json](./bindings-v1.schema.json) |
| `resource-ledger.json` | Attributed local ledger of mirrors, staged temp files, detached jobs, SSH tunnels, ControlMaster connections, and offline pending-cleanup tombstones | [resource-ledger-v1.schema.json](./resource-ledger-v1.schema.json) |
| `sync-state/<file>.json` | Per-mirror SHA-256/size/mode manifest snapshots for unilateral delta sync | Internal state |
| `control-sockets/%C` | SSH `ControlMaster` Unix domain sockets (bounded short fallback when macOS 104-byte `SUN_LEN` would be exceeded; skipped on `win32`) | Runtime sockets |

## CLI Topology (`scripts/remote.py`)

`scripts/remote.py` is the 4th public WorkBundle script family (`surface: "remote"`), exposing flat 1-level kebab-case commands routed through `invocation_observation.py` and `script_guide.py`:

- Machines: `machine-add`, `machine-list`, `machine-show`, `machine-probe`, `machine-remove`
- Repository markers & bindings: `repo-mark`, `repo-unmark`, `repo-bind`, `repo-unbind`, `repo-list`, `repo-show`
- Sync & execution: `sync`, `exec`, `run-script`
- Detached jobs: `job-start`, `job-list`, `job-status`, `job-logs`, `job-stop`
- SSH tunnels: `tunnel-open`, `tunnel-list`, `tunnel-close`
- Lifecycle & read-only status: `mirror-clean`, `doctor`, `finalize`, `prune`, `migrate-bindings`, `status`, `guide`

Explicit `--machine <id>` preserves standalone ad-hoc overrides and non-WorkBundle Git checkout execution.

## Transport, Keychain, ControlMaster & Tunnel Portability

- Every `ssh` / `rsync` / tunnel command enforces `-o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no`.
- Non-interactive macOS Keychain identity recovery (`ssh -G`, `ssh-add -l`, `ssh-add --apple-load-keychain` with `stdin=DEVNULL`) defaults enabled uniformly across every SSH transport path (`probe`, `sync`, `exec`, `run-script`, `job-*`, `tunnel-open`, `rsync`, `finalize`, `prune`). Passphrases are never read, printed, or scripted.
- ControlMaster sockets live under `$WB_CONFIG_ROOT/ssh-remote/control-sockets/%C` (falling back to a bounded config-isolated temp directory when macOS 104-byte `SUN_LEN` with OpenSSH mux suffix would be exceeded, and skipping ControlMaster on `sys.platform == "win32"`), tracked by opaque hashed `conn_id` (`cm-<16-hex>`) and managed via `ssh -O check` / `ssh -O exit`.
- Local SSH tunnels use Windows-portable detached spawn (`CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS` on Windows, `start_new_session=True` on POSIX), liveness probes, and termination (no POSIX-only `SIGKILL` crash on Windows).

## 3-Factor Danger ACL (`acl-v1.schema.json`)

- Zero mode or bypass flags (`mode`, `strict`, `permissive`, `auto` do not exist).
- Recursively unwraps POSIX (`sh`/`bash`/`zsh`), PowerShell (`pwsh`/`powershell` including Base64 UTF-16LE `-EncodedCommand`), and `cmd /c` wrappers, command chains, and `$(...)`/backtick substitutions.
- Evaluates `(target_machine, remote_pwd, resolved_target_path)` against `remote_mirror_root` and OS system/root paths; blocks destructive deletes, path escapes, mirror-root wipes, destructive git commands, disk formatters, and host power operations before sync or SSH execution.

## Sync Hardening, Staged Scripts, Finalization & Redacted Status

- Local sync roots resolve strictly from canonical v4 member checkouts (`device_bindings[workspace_id].repositories[repository_id].project_root`) or active isolated execution worktrees (`~/.work-bundle/worktrees/<workspace_id>/<execution_id>/<repository_id>`) with isolated per-execution remote mirror paths, never walking the nonsource container root.
- Default sync exclusions always exclude `.git`, `.work-bundle`, `.codegraph`, `credentials`, `credentials.yaml`, `.env`, `.env.*`, `.env*`, `*.secret`, `*.p12`, `*.pfx`, `*.pem`, `*.key`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`, `*.ppk`, `node_modules`, `__pycache__`, `.venv`, `target`, `dist`, `.DS_Store`, `Thumbs.db`.
- External scripts (`run-script`) assign deterministic client-generated paths under the remote state directory and record them in `resource-ledger.json` **before** SSH execution.
- `finalize` removes tracked temp files and finished job artifacts, closes tracked tunnels and unused ControlMaster connections, cleans owned execution mirrors (and bound mirrors only with `--clean-mirrors`), stops running jobs only with `--stop-jobs` (reporting still-running jobs truthfully otherwise), and writes `pending-cleanup` tombstones when a host is unreachable so `prune` sweeps them once reachable.
- `status --json` is strictly read-only and local-only (zero SSH calls, zero writes), conforms to [remote-status-v1.schema.json](./remote-status-v1.schema.json), and exposes only closed-allowlist redacted fields (`mirror_slug`, `state_rel_path`, `basename`, opaque `conn_id`, screened machine capabilities; zero `workspace_root`, `local_checkout_root`, local `$HOME`/`$WB_CONFIG_ROOT` paths, absolute remote home paths, `probe.home_dir`, raw probe overflow, raw job command arguments, or log tails).
