---
name: orch-execute-plan
description: Execute verified WorkBundle tasks within accepted scope and return factual results. Excludes product acceptance and creating new plans for routine iterations.
---

# Execute a WorkBundle Plan

Consume the bound task, flowchart-sliced slim v2 compiled brief, accepted dependencies, allocated rules, and methodology. Workers never retrieve durable knowledge or reconstruct controller history.

Run `orch.py guide execution-and-review` (e.g., `ready-wave`, `build-task-brief`, `set-task-progress`, `force-retire-task-binding`, `write-executor-result`, `finalize-reviewed-plan`), `wb.py guide execution-workspaces` (`execution-workspace-prepare`, `execution-workspace-integrate`, `execution-workspace-mark-terminal`, `execution-workspace-cleanup-owned`), `wb.py guide prepare-codegraph`, and `remote.py guide` for exact CLI flags and schema ASTs (`--content-file -` reads stdin on canonical writers).

## Wave Scheduling, Slim v2 Briefs & Admission

- **Advisory wave discovery**: controllers may run `orch.py ready-wave --plan-id <plan>` to inspect dependency-ready tasks with disjoint write scopes before subagent dispatch; `ready-wave` is zero-authority scheduling advice only (`orch-orchestration-boundary`).
- **Flowchart-sliced slim v2 brief**: `orch.py build-task-brief` compiles one self-contained `task-brief.yaml` (zero sidecars) sliced from `source_node_ids`: single-source obligations, single-home `task_brief.decisions[]`, `source_flow_context` (read-only `business_targets`, `target_gaps`, `upstream_contracts`, `relations`), `phase_id`, `target_symbols`, exact-pinned `accepted_dependencies`, inherited outline root → stage → phase → task rules and non-shadowing skills, and outline stage `CTR-*`/`MOD-*` fences. Treat `files.read` as non-blocking context and `files.forbidden` as strictly write-only negative fencing blocking this worker's writes to forbidden paths (combining concurrent non-ancestor sibling `target_files`, `spec.scope.forbidden`, outline `MOD-*.excludes`, and `task.forbidden_files`—reading those paths remains allowed; mutating them is refused).
- **Match admission to actual effects**: source preflight and Git execution binding (with execution-root path normalization across creation and renewal) govern source work. Workspace-artifact-only tasks omit source-binding flags on `build-task-brief`. For exact control-plane artifact reviews, freeze declared files using that checkout as `--source-root`, its HEAD as `--base-commit`, and relative `--changed-path` values. Mixed/external tasks keep their exact safeguards and cleanup boundaries.

## Task Execution

1. Confirm bindings, baseline, authorized writes/effects, and essential checks from the compiled brief. `build-task-brief` and `write-executor-result` sync advisory `task-progress.json`; runs may also call `orch.py set-task-progress --plan-id <plan> --task-id <task> --state in-progress|completed|blocked [--owner <name>] [--note <summary>]` without mutating `.task.yaml` or gating acceptance.
2. Follow `verification-evidence-before-claim` and `bottom-up-composition-and-closure`. When `task_brief` projects `remote_execution` or `interfaces.external_targets` selects `remote.<repository_id>.<env>`, keep edits in the local checkout/worktree, run `scripts/remote.py` (`sync`, `exec`, `run-script`, `job-*`, `tunnel-*`), capture `candidate_digest`, and run `scripts/remote.py finalize` before completion (`--stop-jobs` only when stopping running jobs). Fix in-scope fixtures in place without creating an attempt-level plan; report missing capable oracles to the controller rather than fabricating RED.
3. Escalate product/oracle defects, broken frozen contracts, unsafe effects, and material scope changes to the controller; obtain a scope amendment before writing additional paths (unaffected accepted work stays valid).
4. Freeze the commit or worktree with its path-sorted changed-path manifest and persist one factual `executor-result-v2` via `orch.py write-executor-result` (repair the same active identity; never hand-edit canonical files). Report facts only—no verdicts, repair advice, final-audit conclusions, or knowledge-write authorization; report `index_effect: stale` separately.

## Worktree, CodeGraph & Crashed-Binding Recovery

- Consume `execution_workspace` policy before dispatch (`required`: distinct checkout + branch; `preferred`: justified reuse; `existing`: deliberate reuse). Permanent worktree members are not feature isolation. Sequential tasks may share one checkout; concurrent source writers isolate or serialize. Worktrees never isolate databases, ports, or services.
- Collect baseline graph context via `wb.py prepare-codegraph --project-root <source-root>` (`references/codegraph-compatibility-v1.yaml`); report concrete fallback if unavailable.
- When isolating: controller runs `wb.py execution-workspace-prepare` and binds the task/brief to that exact execution identity and normalized execution-root paths before workers write or test there. Hydration never copies graphs or credentials. Inspect the bound checkout against its base (staged/unstaged/untracked changes and affected callers/tests).
- Same-owner active amendments reuse the existing binding via refreshed brief; released-task resumption requires fresh binding renewal. Optional execution-root `prepare-codegraph` stays outside authority.
- **Crashed-worker binding recovery**: when an abandoned or crashed worker leaves an unreleased binding and dirty worktree, the controller runs `orch.py force-retire-task-binding --plan-id <plan> --task-id <task> --controller-authorized --reason <text>` (syncing provenance and binding files to `released` with an audit history entry), marks the workspace discarded via `wb.py execution-workspace-mark-terminal --status discarded --evidence <text>`, and disposes of the discarded dirty worktree via gated `wb.py execution-workspace-cleanup-owned --discard-dirty` (default dirty-worktree protection remains enforced without `--discard-dirty` or on non-discarded workspaces).

## Controller Continuation & Finalization

- For user-authorized finalization (all paths): commit accepted scoped files via ordinary Git, then integrate into the member's declared nonprotected `default_branch` via `wb.py execution-workspace-integrate` (never stash/reset/rewrite accepted commits; protected legacy defaults need explicit policy adoption first).
- Full active `finalize-reviewed-plan` preflights bound resources, integrates before archive/settlement and binding release, cleans eligible owned checkouts/branches (preserving dirty, changed-tip, shared, user/harness, or unintegrated resources), and prunes released execution staging after standalone archive. Direct/lightweight paths follow the same order via `execution-workspace-mark-terminal --status integrated` and `execution-workspace-cleanup-owned`.
- Settle owned temporary/remote resources via their owning scripts (`rule-work-bundle-lifecycle-authority`; `scripts/remote.py finalize` / `prune`). Requested PRs publish the integrated working head; local finalization authorizes no push/PR or release merge.
- When `acceptance_review.required: true`, a distinct reviewer assesses the frozen candidate against task authority closure; controller owns repair, acceptance, and continuation.

## Runtime Rules

- `bottom-up-composition-and-closure`: `rules/bottom-up-composition-and-closure.md`
- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`

## Self-check

- [ ] Dispatched/executed within slim v2 brief scope (`files.read` non-blocking; `files.forbidden` write-only respected); checks and limits are explicit.
- [ ] Observations distinguish product from harness failure and remain current.
- [ ] Canonical `executor-result-v2` persisted via `write-executor-result` at one active identity.
- [ ] Required independent advice returned to controller judgment; no supporting ceremony issued a verdict.
