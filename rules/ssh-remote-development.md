---
id: ssh-remote-development
applies_when:
  - an agent executes commands, builds, tests, or local scripts on a remote Linux or Windows host over SSH
  - an agent configures or resolves repository remote_execution markers, SSH machine registries, bindings, pre-commit sync mirrors, detached remote jobs, SSH tunnels, or remote resource finalization
  - a user asks to run project workflows remotely across macOS, Linux/amd64, or Windows OpenSSH
enforcement: mandatory
load: conditional
requires: []
---

# SSH Remote Development

## Purpose

Make remote execution on Linux and Windows OpenSSH hosts behave like local execution while keeping the local checkout as the sole writable source authority and tracking and finalizing every remote resource safely.

## Must

- Keep the local checkout (canonical v4 member checkout or bound isolated execution worktree) as the sole writable source and Git authority; sync changes unilaterally via `scripts/remote.py` pre-commit deltas and record the resulting `candidate_digest`.
- Keep WorkBundle repository registration unchanged: declare portable per-repository markers (`source_repositories[].remote_execution`: `mode`, named environments, `default_environment`, zero hostnames, IPs, SSH aliases, or device-local paths) in `.work-bundle/project.yaml`, and store device-local machines, `(workspace_id, repository_id, environment)` bindings, resource ledger, and ControlMaster sockets under `$WB_CONFIG_ROOT/ssh-remote/` (preserving explicit `--machine` overrides and standalone Git checkouts).
- Authenticate exclusively via configured SSH aliases and public-key/agent identities with `BatchMode=yes`, `StrictHostKeyChecking=yes`, and `ForwardAgent=no`; follow `macos-ssh-public-key-keychain-authentication` when keys are missing on macOS.
- Dispatch remote operations through `scripts/remote.py` flat 1-level commands (`sync`, `exec`, `run-script`, `job-*`, `tunnel-*`, `doctor`, `finalize`, `prune`, `status`, `guide`), unwrapping shell wrappers (`sh`, `bash`, `zsh`, `pwsh`/`powershell` including `-EncodedCommand`, `cmd /c`) and enforcing the 3-factor danger ACL (`target_machine`, remote `$PWD`, resolved `target_path`) before sync or SSH execution.
- Record staged external script paths in the local resource ledger before SSH execution, propagate literal exit codes, stdout, and stderr transparently, and report job status truthfully (`unknown` when unreachable after PID and start-time checks).
- Finalize tracked remote resources (temp files, finished job artifacts, tunnels, owned execution mirrors, unused ControlMaster connections) via `scripts/remote.py finalize` before task completion or closure, stopping running jobs only with `--stop-jobs` and sweeping offline pending-cleanup tombstones with `scripts/remote.py prune`.

## Must Not

- Edit remote mirror source files directly, run bidirectional source sync or remote Git write/auth operations, treat an origin locator as writable authority, or walk nonsource workspace container roots.
- Create parallel target files (such as `.work-bundle/remote-targets.yaml`) or commit hostnames, IP literals, SSH aliases, or device-local paths in `.work-bundle/project.yaml`.
- Disable `StrictHostKeyChecking`, enable `ForwardAgent`, read, print, or script SSH passphrases, or sync/expose `$workspace_root/credentials/credentials.yaml`, `credentials/`, `.env*`, or key/secret files.
- Add ACL bypass or mode flags (`strict`, `permissive`, `auto`), or assume a dropped SSH connection or local timeout stopped a remote job.
