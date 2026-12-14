---
id: wb-project-context-preflight
applies_when:
  - a user starts WorkBundle-guided work, source inspection, planning, repair, refactor, or review in a project repository
  - a task resolves workspace structure, member repositories, metadata-v4 topology, device bindings, remote_execution markers, branch/commit baselines, or CodeGraph support
  - a user creates a metadata-v4 workspace, adds a member, runs historical metadata migration or legacy single conversion, or names the retired single-to-multi producer
  - an agent sends cross-task mutation instructions or imports/merges changes from another task
enforcement: must
load: conditional
requires: []
---

# Project Context Preflight and Workspace Topology

## Purpose

Resolve `workspace_root`, metadata-v4 portable topology, and device-local authority before inspecting or mutating source; escalate only material conflicts.

## Must

- Resolve `~/.work-bundle/bootstrap.yaml` for `project_registry` when needed. Use `--workspace-root`/`--project-root`, else walk upward for `.work-bundle/project.yaml`; never fall back to registry locators.
- Require a nonsource container with `.work-bundle/` and direct named members. `project.yaml` owns v4 portable authority (IDs, mode, remotes, topology, policy, `remote_execution`); `project_registry` `device_bindings` owns local checkouts; `$WB_CONFIG_ROOT/ssh-remote/` owns local SSH machines/bindings.
- Route topology changes to v4 transactions: `init-workspace --mode multi-repository` (1-or-many sources), `add-workspace-member`, and proposal-bound `migrate-control-plane` (preserving history). Refuse retired `migrate-to-multi-repository`, `provision-member`, `cleanup-member`; admit v2/v3 only as migration input.
- Run `orch.py repository-preflight` (or `doctor-workspace`/`doctor-project --repair`) to refresh managed `AGENTS.md`; probe via WorkBundle scripts and local files without hand-editing it. When `knowledge_indexes` reports `requires_rebuild`, `orch.py repository-preflight` delegates non-blockingly to `ks.py index` (offline-safe FTS5 fallback) and reports `rebuild_effect`.
- Map members (`project_root`), `source_repositories[].remote_execution`, `doctor-workspace` `execution_readiness`, CodeGraph freshness (`fresh`|`stale`|`unknown`|`not-indexed` via `synced_commit_id`), and non-blocking `semantic_models` (`missing`|`current`|`drifted`). Inspect `.work-bundle/semantic/` (`list-semantic-models`/`read-semantic-model`); bootstrap when `missing` via `scaffold --family semantic-model-v2` and `write-semantic-model`. Expand beyond `source_repositories[]` only for material scope, interface, or safety.
- Compare Git state against `default_branch`, `branch_policy`, and device observations; refresh HEADs via `attach-workspace --materialize none --repository-id <id>` (`--dry-run` then `--apply`) and update protected defaults via `set-repository-branch-policy` before mutating.
- Carry topology, branch/HEAD, baseline, `remote_execution`, and CodeGraph/semantic-model facts into Truth Basis. Block only on overlapping conflicts, ambiguous identity, or invalidated evidence (accepted handoffs explain dirt).
- Isolate checkouts via execution-workspace commands, not ad-hoc `--worktree` flags. Keep members and Git stores inside `workspace_root`; allow external runtime trees only via native provenance/binding.
- Treat cross-task changes as proposals until owner audits repo, worktree, scope, diff, and validation; require prior ownership or user handoff before mutation.

## Must Not

- Infer workspaces from memory, store local paths/remote bindings/observations in `project.yaml`, write registry state under `work_bundle_root`/`project_root`, or apply v3 authority to v4.
- Publish v3, invoke retired producers, infer bindings from locators, or run destructive Git (`reset`, `stash`, `clean`, force push) during preflight.
- Load knowledge solely for structure awareness, infer commit authority from preflight/migration, or grant mutation/merge authority via cross-task messages.
