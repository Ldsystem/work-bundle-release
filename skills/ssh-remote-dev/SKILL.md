---
name: ssh-remote-dev
description: Manage reusable SSH machine registries, portable repository remote_execution markers, device-local bindings, unilateral pre-commit delta sync, guarded remote commands and local scripts, detached jobs, SSH port-forwarding tunnels, and remote resource finalization across Linux and Windows OpenSSH.
---

# SSH Remote Development

Execute commands, tests, local scripts, detached jobs, and SSH tunnels on remote Linux and Windows OpenSSH hosts while keeping the local checkout as the sole writable source and Git authority.

Run `scripts/remote.py guide [category|command]` (via `uv run --python 3.13 --script <work_bundle_root>/scripts/remote.py guide`) for exact CLI flags and schema ASTs. Contract schemas and runtime details live in `references/assets/remote/contract/contracts.md` and `references/assets/infrastructure/contract/repository-remote-execution-v1.schema.json`.

## Portable Marker & Device-Local Layers

WorkBundle keeps local repository registration unchanged:

1. **Portable repository marker** (`.work-bundle/project.yaml` -> `source_repositories[].remote_execution`): closed optional `repository-remote-execution-v1` block declaring `mode` (`required` | `preferred`), 1+ named environments (keys matching `^[a-z0-9][a-z0-9_-]*$`, `os_family: linux | windows`, optional `arch`, `purpose`, `preferred_sync`, `sync_excludes`), and `default_environment`. Never commit hostnames, IP literals, SSH aliases, or device-local paths.
2. **Device-local state** (`$WB_CONFIG_ROOT/ssh-remote/`, default `~/.work-bundle/ssh-remote/`):
   - `machines.yaml`: reusable SSH machine aliases, OS/shell defaults, mirror roots, and cached capability probes.
   - `bindings.yaml`: device-local `(workspace_id, repository_id, environment) -> (machine_id, remote_mirror_root)` bindings.
   - `resource-ledger.json`, `sync-state/`, and `control-sockets/`: tracked mirrors, staged temp files, detached jobs, tunnels, ControlMaster connections, and offline pending-cleanup tombstones.
3. **Standalone & ad-hoc fallback**: explicit `--machine <id>` works without repository bindings, including in non-WorkBundle Git checkouts.

## Workflow

Invoke `scripts/remote.py` flat 1-level kebab-case commands (check `remote.py guide` for exact flags):

1. **Machines**: `machine-add`, `machine-probe`, `machine-list`, `machine-show`, `machine-remove`. Every SSH transport enforces `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ForwardAgent=no`, and non-interactive macOS Keychain recovery (`ssh-add --apple-load-keychain`).
2. **Repository markers & bindings**: `repo-mark`, `repo-unmark`, `repo-bind`, `repo-unbind`, `repo-list`, `repo-show`, plus `migrate-bindings` to upgrade legacy workspace-root bindings.
3. **Unilateral sync & guarded execution**: `sync`, `exec`, `run-script`. Sync resolves local roots strictly from canonical v4 member checkouts or active isolated execution worktrees (using isolated per-execution remote mirrors and excluding `.git`, `.work-bundle`, `.codegraph`, `credentials/`, `credentials.yaml`, `.env*`, and keys/secrets), enforces the wrapper-unwrapping 3-factor danger ACL (`target_machine`, remote `$PWD`, resolved `target_path`) before sync/SSH, pre-records deterministic staged external script paths in the ledger before SSH execution, emits `candidate_digest`, and propagates literal exit code, stdout, and stderr.
4. **Detached jobs & tunnels**: `job-start`, `job-list`, `job-status`, `job-logs`, `job-stop`, `tunnel-open`, `tunnel-list`, `tunnel-close`. Check PID + start time before stopping/retrying and treat unreachable status truthfully as `unknown`.
5. **Diagnostics, read-only status & finalization**: `doctor`, `status --json` (offline, read-only, closed-allowlist redacted), `mirror-clean`, `finalize` (cleans tracked temp files, finished job artifacts, tunnels, owned execution mirrors, and unused ControlMaster connections; stops running jobs only with `--stop-jobs`; cleans bound canonical mirrors only with `--clean-mirrors`; records offline tombstones when unreachable), and `prune` (sweeps pending tombstones once reachable).

## Runtime Rules

- `ssh-remote-development`: `rules/ssh-remote-development.md`
- `macos-ssh-public-key-keychain-authentication`: `rules/macos-ssh-public-key-keychain-authentication.md`
- `wb-script-runtime`: `rules/work-bundle/wb-script-runtime.md`

## Self-check

- [ ] Local checkout remained sole edit and Git authority; no secrets/credentials synced and no hostnames, aliases, or local paths written to `project.yaml`.
- [ ] All remote operations ran through `scripts/remote.py` under SSH key/alias auth (`BatchMode=yes`, `StrictHostKeyChecking=yes`, `ForwardAgent=no`) and the 3-factor danger ACL.
- [ ] `candidate_digest` was captured for remote observations, and `scripts/remote.py finalize` (plus `prune` when tombstones exist) settled tracked remote resources before completion.
