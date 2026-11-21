---
id: wb-project-context-preflight
applies_when:
  - a user starts WorkBundle-guided work, source inspection, planning, repair, refactor, or review in a project repository
  - a task resolves workspace structure, member repositories, metadata-v4 topology, device bindings, branch/commit baselines, or CodeGraph support
  - a user creates a metadata-v4 workspace, adds a member, runs historical metadata migration or legacy single conversion, or names the retired single-to-multi producer
  - an agent sends cross-task mutation instructions or imports/merges changes from another task
enforcement: must
load: conditional
requires: []
---

# Project Context Preflight and Workspace Topology

## Purpose

Resolve `workspace_root`, metadata-v4 portable topology, and device-local repository authority before inspecting or mutating source, escalating only material conflicts.

## Must

- Resolve `work_bundle_config_root` (`~/.work-bundle/`) and `bootstrap.yaml` for `project_registry` when needed. Resolve explicit `--workspace-root`/`--project-root`, else walk upward for `.work-bundle/project.yaml`; never use a registry locator as workspace fallback.
- Require a nonsource container with `.work-bundle/` and direct named source members. Use `$workspace_root/.work-bundle/project.yaml` as metadata-v4 portable authority (IDs, mode, remotes, topology, policy) and `device_bindings` in `project_registry` as device-local authority (paths, checkout kinds, observed branch/HEAD/time, Git common dirs).
- Route topology changes to v4 transactions: `init-workspace --mode multi-repository` (1-or-many sources), `add-workspace-member`, and proposal-bound `migrate-control-plane` for explicit v2/v3/v4-single conversion (preserving Git work and control-plane history). Treat `migrate-to-multi-repository`, `provision-member`, and `cleanup-member` as retired refusals; admit v2/v3 only as migration input.
- Run `scripts/orch.py repository-preflight` at entry to refresh managed `AGENTS.md` (or `doctor-workspace`/`doctor-project --repair`) and re-read it; never hand-edit workspace `AGENTS.md` or overwrite member contributor `AGENTS.md`.
- Build a compact workspace/member map before source work (each member is a separate `project_root`); expand beyond selected `source_repositories[]` only for material scope, interface, validation, or safety reasons.
- Compare live Git state against v4 `default_branch`, `branch_policy`, and device observations; refresh understood HEAD observations via `attach-workspace --materialize none --repository-id <id>` (`--dry-run` then `--apply`), and update protected defaults via `set-repository-branch-policy` before mutating.
- Carry structure, branch/HEAD, baseline, and CodeGraph facts (`prepare-codegraph`/`agent-codegraph-first`) into Truth Basis. Block only on conflicts overlapping scope, making identity ambiguous, or invalidating accepted evidence (only accepted executor-result handoffs explain expected dirt).
- Keep ordinary members/Git stores inside `workspace_root`; permit external runtime trees only via native provenance and task binding.
- Treat another task's changes as proposals until the owner audits repo, worktree, scope, diff, and validation; require pre-existing ownership or explicit user handoff before requesting cross-task mutation.

## Must Not

- Infer workspaces from memory, put v4 local paths/observations in `project.yaml`, write registry state under `work_bundle_root`/`project_root`, or apply v3 authority to v4.
- Publish v3, invoke retired producers, infer bindings from locators, or run destructive Git (`reset`, `stash`, `clean`, force push) for preflight.
- Load knowledge solely for structure awareness, infer commit authority from preflight/migration, or grant mutation/merge authority via cross-task messages.
