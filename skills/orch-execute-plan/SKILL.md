---
name: orch-execute-plan
description: Execute verified WorkBundle tasks within accepted scope and return factual results. Excludes product acceptance and creating new plans for routine iterations.
---

# Execute a WorkBundle Plan

Consume the bound task, compiled Truth Basis, accepted dependencies, allocated rules, and applicable methodology. Workers do not retrieve durable knowledge or reconstruct controller history.

Run `orch.py guide execution-and-review` (e.g., `build-task-brief`, `set-task-progress`, `write-executor-result`, `finalize-reviewed-plan`), `wb.py guide execution-workspaces` (e.g., `prepare-codegraph`, `execution-workspace-prepare`, `execution-workspace-integrate`, `execution-workspace-mark-terminal`, `execution-workspace-cleanup-owned`), and `remote.py guide` (when executing remotely) for exact CLI flags and schema ASTs.

## Match Admission to Actual Effects

- Source preflight and Git execution binding govern actual source work. For workspace-artifact-only tasks without a source write owner, run `orch.py build-task-brief --workspace-root <workspace> --task <canonical-task>` without source-binding flags (`--workspace-id`, `--execution-id`, `--repository-id`, `--execution-runtime-root`). Keep canonical task scope, factual result writers, required advice, and controller acceptance.
- For exact artifact review under a control-plane Git checkout, freeze declared files using that checkout as `--source-root`, its HEAD as `--base-commit`, and relative `--changed-path` values; never invent a repository or baseline.
- Mixed source/artifact tasks retain source safeguards; external processes/services/guest writes keep their exact task-specific authorization and cleanup boundaries.

## Task Execution

1. Confirm task/repository bindings, baseline, authorized writes/effects, and essential checks from task validation/completion criteria. `orch.py build-task-brief` and `write-executor-result` automatically sync advisory runtime task progress (`task-progress.json`); direct or parallel runs may also call `orch.py set-task-progress --plan-id <plan> --task-id <task> --state in-progress|completed|blocked [--owner <name>] [--note <summary>]` without mutating `.task.yaml` or gating acceptance.
2. Follow `verification-evidence-before-claim` for check selection, failure handling, reuse, and stopping. When the compiled `task_brief` projects `remote_execution` context or `interfaces.external_targets` selects `remote.<repository_id>.<env>`, keep edits in the local checkout/execution worktree, run remote sync/validation via `scripts/remote.py` (`sync`, `exec`, `run-script`, `job-*`, `tunnel-*`), capture the observed `candidate_digest`, and run `scripts/remote.py finalize` before completion (stopping running jobs only with `--stop-jobs`). Fix in-scope fixtures in this task and rerun affected observations without creating an attempt-level plan. Report missing capable oracles to the controller rather than manufacturing RED or altering required validation.
3. Return product/oracle defects, unsafe effects, and material scope changes to the controller; obtain a scope amendment before writing additional paths (unaffected accepted work remains valid).
4. Freeze the commit or worktree with its path-sorted changed-path manifest and persist one factual `executor-result-v2` via `orch.py write-executor-result` (repair the same active identity; never hand-edit canonical files). Report facts only—no product verdicts, repair recommendations, final-audit conclusions, or knowledge-write authorization. If `index_effect: stale`, report it separately so the controller routes sibling repairs.

## Worktree & CodeGraph Context

- Consume `execution_workspace` policy before dispatch (`required`: distinct execution checkout + branch; `preferred`: justified reuse allowed; `existing`: deliberate reuse). A permanent member that happens to be a Git worktree is not feature isolation. Sequential tasks may share one checkout; concurrent source writers isolate or serialize. Worktrees do not isolate databases, ports, or services.
- Collect baseline graph context via `wb.py prepare-codegraph --project-root <source-root>` (profile: `references/codegraph-compatibility-v1.yaml`) and bounded queries; report concrete fallback if unavailable.
- When isolating: controller runs `wb.py execution-workspace-prepare` (see `wb.py guide execution-workspace-prepare`) and binds the task/compiled brief to that exact execution identity before workers write or test there. Hydration never copies graphs or credentials. Read/write/test the bound execution checkout against its base (including staged/unstaged/untracked changes and affected callers/tests).
- Same-owner active scope amendments reuse the existing binding/baseline via refreshed brief; released-task resumption requires fresh binding renewal. Controller optionally enables local execution-root indexing via `wb.py prepare-codegraph` with execution selectors; generated graph state stays outside authority.

## Controller Continuation & Finalization

- For user-authorized finalization (direct, lightweight, full, or outline stage): commit accepted scoped implementation/control-plane files via ordinary Git, then integrate committed scope into the persistent member's declared nonprotected `default_branch` via `wb.py execution-workspace-integrate` (checks provenance, tips, cleanliness, branch policy, merge safety; never stash/reset/rewrite accepted commits). Legacy protected default branches require explicit policy adoption before in-place mutation/integration.
- Full active `finalize-reviewed-plan` preflights bound resources, integrates before canonical archive/settlement and binding release, then cleans eligible owned checkouts/branches (preserving dirty, changed-tip, shared, user/harness, or unintegrated resources). Direct/lightweight paths follow the same order using `execution-workspace-mark-terminal --status integrated` and `execution-workspace-cleanup-owned`, then commit remaining control-plane changes.
- Settle other owned temporary resources (staging/intermediates/containers/backups) via their owning scripts under `rule-work-bundle-lifecycle-authority`; for remote execution, `scripts/remote.py finalize` and `wb.py execution-workspace-cleanup-owned` clean tracked remote resources (recording offline pending-cleanup tombstones for `scripts/remote.py prune` if unreachable). Report removed/retained items without reopening acceptance.
- A requested PR publishes the integrated working head toward its release target; local finalization alone authorizes no push/PR or release merge.
- When `acceptance_review.required: true`, a distinct reviewer assesses the frozen candidate against complete task authority closure; plan/spec obligations belong to integrated review. Controller owns repair, acceptance, and continuation.

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`

## Self-check

- [ ] Work and effects match accepted authority; essential checks and limits are explicit.
- [ ] Observations distinguish product from harness failure and remain current.
- [ ] Canonical `executor-result-v2` persisted via `write-executor-result` at one active identity.
- [ ] Required independent advice returned to controller judgment; no supporting ceremony issued a verdict.
