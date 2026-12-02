# `scripts/remote/` — WorkBundle SSH Remote Execution Runtime

Implementation modules for the 4th public WorkBundle CLI surface (`scripts/remote.py`, `surface: "remote"`).

## Module Boundaries

- **`models.py`**: Shared dataclasses (`MachineSpec`, `ResolvedTarget`, `SshRemoteError`), `$WB_CONFIG_ROOT/ssh-remote/` resolution, bundled Draft 2020-12 schema loading/validation, `_UniqueKeyLoader` YAML parsing, and locked atomic YAML/JSON persistence backed by `scripts/platform_runtime.py`.
- **`registry.py`**: Reusable machine CRUD (`machines.yaml`), portable `repository-remote-execution-v1` marker management on `.work-bundle/project.yaml`, device-local `(workspace_id, repository_id, environment)` bindings (`bindings.yaml`), legacy `workspace_root`-keyed binding migration (`migrate_legacy_bindings`), canonical v4 checkout & isolated execution worktree target resolution, and atomic attributed `resource-ledger.json` persistence.
- **`transport.py`**: Hardened SSH transport (`BatchMode=yes`, `StrictHostKeyChecking=yes`, `ForwardAgent=no`), uniform non-interactive macOS Keychain identity recovery (`ensure_macos_keychain_identities`, defaulting enabled across all SSH paths), unified ControlMaster socket management under `$WB_CONFIG_ROOT/ssh-remote/control-sockets/%C` (bounded short temp fallback when macOS 104-byte `SUN_LEN` with mux suffix would be exceeded, graceful `win32` skip), `ssh -O check`/`exit` tracking, and OS/tool capability probing.
- **`acl.py`**: 3-factor wrapper-unwrapping dangerous-command ACL (`evaluate_command_safety`) with zero mode or bypass flags.
- **`sync_engine.py`**: Canonical v4 member checkout and isolated execution worktree sync root resolution (`resolve_local_sync_root`), hardened secret exclusions (`credentials/`, `credentials.yaml`, `*.secret`, `*.p12`, `*.pfx`, `.env*`, private keys), deterministic `candidate_digest`, PAX tar streaming and optional Linux `rsync` with uniform Keychain recovery and ledger recording.
- **`jobs_tunnels.py`**: Client-assigned deterministic staged script paths recorded in `resource-ledger.json` before SSH (`stage_external_script`), attributed detached remote jobs with PID+StartTime verification and truthful `unknown` status on disconnect, and Windows-portable SSH local port-forwarding tunnels (cross-platform spawn, liveness, and termination without POSIX-only `SIGKILL`).
- **`lifecycle.py`**: `doctor`, scoped `finalize` (safe defaults, `--stop-jobs`/`--clean-mirrors` opt-ins, offline `pending-cleanup` tombstones), `prune` tombstone sweeping, `mirror-clean`, offline local workspace detach cleanup, and strictly read-only, offline, closed-allowlist redacted `status --json` validated against `remote-status-v1.schema.json`.
- **`dispatcher.py`**: Flat 1-level kebab-case `ObservedArgumentParser` CLI routed via `invocation_observation.py` and `script_guide.py`.

## Contracts

All JSON Schema Draft 2020-12 contracts live under:
- `references/assets/infrastructure/contract/repository-remote-execution-v1.schema.json`
- `references/assets/remote/contract/{acl-v1,machines-v1,bindings-v1,resource-ledger-v1,remote-status-v1}.schema.json`
- `references/assets/remote/contract/contracts.md`
