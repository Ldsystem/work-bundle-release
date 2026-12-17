---
id: wb-project-context-preflight
applies_when:
  - a user starts WorkBundle-guided work, source inspection, planning, repair, refactor, or review in a project repository
  - a task resolves workspace structure, member repositories, metadata-v4 topology, device bindings, remote_execution markers, branch/commit baselines, or CodeGraph support
  - a user creates a metadata-v4 workspace, adds a member, runs historical metadata migration or legacy single conversion, or names the retired single-to-multi producer
  - an agent sends cross-task mutation instructions or imports/merges changes from another task
enforcement: mandatory
load: always
requires: []
---

# Project Context Preflight and Workspace Topology

## Purpose

Resolve `workspace_root`, metadata-v4 portable topology, and device-local authority before inspecting or mutating source; escalate only material conflicts.

## Must

- Use `--workspace-root`/`--project-root`, else walk upward for `.work-bundle/project.yaml`; never fall back to registry locators (`wb-project-registry` owns the portable/registry/device-binding split).
- Require a nonsource container with `.work-bundle/` and direct named members (`project.yaml` owns portable v4 topology and `remote_execution`; `$WB_CONFIG_ROOT/ssh-remote/` owns local SSH machines/bindings).
- Route topology changes to `init-workspace --mode multi-repository`, `add-workspace-member`, or proposal-bound `migrate-control-plane` (admit v2/v3 only as migration input; refuse retired v3 producers).
- Run `orch.py repository-preflight` (or `doctor-workspace`/`doctor-project --repair`) to refresh managed `AGENTS.md` and trigger non-blocking `ks.py index` rebuilds when stale.
- Map members (`project_root`), `source_repositories[].remote_execution`, `doctor-workspace` `execution_readiness`, CodeGraph freshness (`synced_commit_id`), and non-blocking `semantic_models` (`missing`|`current`|`drifted`); inspect `.work-bundle/semantic/` (`list-semantic-models`/`read-semantic-model`). Expand beyond `source_repositories[]` only for material scope, interface, or safety.
- Compare Git state against `default_branch`, `branch_policy`, and device observations; refresh HEADs via `attach-workspace <workspace_root> --materialize none --repository-id <id>` (`--dry-run` then `--apply`) and update protected defaults via `set-repository-branch-policy` before mutating.
- Carry topology, branch/HEAD, baseline, `remote_execution`, and CodeGraph/semantic-model facts into Truth Basis. Block only on overlapping conflicts, ambiguous identity, or invalidated evidence (accepted handoffs explain dirt).
- Isolate checkouts via execution-workspace commands, not ad-hoc `--worktree` flags. Keep members and Git stores inside `workspace_root`; allow external runtime trees only via native provenance/binding.
- Treat cross-task changes as proposals until owner audits repo, worktree, scope, diff, and validation; require prior ownership or user handoff before mutation.

## Must Not

- Infer workspaces from memory, put device-local paths or observations in `project.yaml`, or apply v3 authority to v4.
- Publish v3, invoke retired producers, infer bindings from locators, or run destructive Git (`reset`, `stash`, `clean`, force push) during preflight.
- Load knowledge solely for structure awareness, infer commit authority from preflight/migration, or grant mutation/merge authority via cross-task messages.
