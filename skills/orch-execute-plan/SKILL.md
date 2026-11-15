---
name: orch-execute-plan
description: Execute verified WorkBundle tasks within accepted scope and return factual results. Excludes product acceptance and creating new plans for routine iterations.
---

# Execute a WorkBundle Plan

Consume the bound task, compiled Truth Basis, accepted dependencies, allocated rules, and applicable methodology. Workers do not retrieve durable knowledge or reconstruct controller history.

## Match admission to actual effects

Source-repository preflight and applicable Git execution binding serve actual source work. A full plan may also contain workspace-artifact tasks without a source write owner. For those tasks, use `build-task-brief --workspace-root <workspace> --task <canonical-task>` without `--workspace-id`, `--execution-id`, `--repository-id` or `--execution-runtime-root`; those optional selectors create a source execution binding. Keep the canonical task scope, prerequisites, factual result writers, required advice and controller acceptance. An absent source binding is not missing permission, and does not supply permission either.

For exact artifact review, the existing worktree candidate can freeze declared files under a real control-plane Git checkout: use that checkout as `--source-root`, its actual HEAD as `--base-commit`, and `--changed-path` values relative to it. Ignored runtime files can be included. This identifies file bytes, not source execution or external-runtime proof; never invent a repository, baseline or binding to fit the route.

Mixed source/artifact tasks retain source safeguards. External processes, services and guest writes retain their exact task-specific authorization, ownership and cleanup boundaries. A source-preflight refusal is not a general prohibition on artifact work; resolve its applicability against the actual task rather than bypassing a required source check.

## Execution

1. Confirm task/repository bindings, baseline, authorized writes/effects, and essential checks from existing validation/completion criteria.
2. Use `verification-evidence-before-claim` for check selection, failure handling, reuse, and stopping. Correct an in-scope fixture in this task and rerun its affected observation; add no attempt-level plan or approval lifecycle. If the allocated method lacks a capable oracle, report it to the controller rather than manufacturing RED or silently changing required validation.
3. Return product/oracle defects, unsafe effects, and material scope changes to the controller. Before writing an additional path, obtain the owning task's scope amendment; unaffected accepted work remains valid.
4. Freeze the resulting commit or worktree with its path-sorted changed-path manifest and write one current factual `executor-result-v2` through `scripts/orch.py write-executor-result`. Include implemented scope, changed paths, focused observations, blockers, task fit, repository facts, delegation, and knowledge disposition. Repair the same active identity, not revision copies.

Apply `orch-artifact-authoring`: never directly edit canonical YAML/Markdown, including malformed-active bootstrap repair. Report an applied target with `index_effect: stale` separately; the controller routes unrelated siblings through their writers and the existing index rebuild.

## Worktree and navigation context

For source execution, consume the existing `execution_workspace` policy before dispatch and name the actual checkout/branch, source/base, ownership, hydration and cleanup in the existing task context (or lightweight plan). A permanent source member may itself be a Git worktree; that is not feature isolation. `required` needs a distinct execution checkout and branch; `preferred` allows a justified existing checkout; `existing` deliberately reuses it. Sequential tasks may share one environment; concurrent source writers isolate or serialize. No new selection form, per-task worktree or repeated discovery is needed. Worktrees do not isolate databases, ports or services; assess those effects only when relevant.

Before choosing isolation, collect relevant baseline graph context through `wb.py prepare-codegraph --project-root <source-root>` and a bounded query. The maintained distribution/version/language/runtime profile is `references/codegraph-compatibility-v1.yaml`; use native preparation, not CLI `init`, database copies or table duplication. Unsupported/unverified/unavailable/denied preparation reports a concrete bounded fallback.

When isolation is chosen, the controller uses `wb.py execution-workspace-prepare --workspace-root <workspace> --source-repository <source-root> --workspace-id <id> --execution-id <id> --repository-id <id> --branch <branch> --created-for <task> [--runtime-root <root>] [--profile <name>]`. The default worktree kind requires a branch; registering an existing tree retains its declared harness/user ownership and does not itself establish isolation. Bind the task/compiled packet to that exact execution identity before workers write or test there; preparation alone does not change their target. Use `execution-workspace-status` and the existing terminal/integration/cleanliness/owned-cleanup policy. Hydration never copies a graph or credentials; external runtime roots are admitted through exact provenance, not location alone. Preserve active bindings and historical acceptance; do not relocate ongoing work merely to adopt a new layout.

Carry graph root, known commit/current-state basis, query scope and relevant relationships in existing context. Read/write/test the actual bound execution checkout, comparing it to that base and including staged/unstaged/untracked source, renames/deletions and complete affected callers/interfaces/tests. Later source graph queries describe their current basis; a missing earlier edge does not negate a new worktree caller.

For a qualified active same-owner scope amendment, use the refreshed brief and the existing binding/baseline under `references/assets/orchestration/workflow.md`'s execution authority distinction. Its initial scope snapshot does not require synchronization or fresh-checkout renewal; released-task resumption still does.

Baseline/delta execution needs no local marker. The controller selects local indexing for an actual structural need or sustained cost benefit: `wb.py prepare-codegraph --project-root <execution-root> --runtime-root <root> --workspace-id <id> --execution-id <id> --repository-id <id>`; refresh relevant edits and query that root explicitly. Generated graph state stays outside candidate/task/control-plane authority. Optional navigation failure and worktree success are separate observations; no new workflow gate is added.

## Controller continuation

For user-authorized finalization on direct, lightweight, full or selected outline-stage work, the controller commits accepted scoped implementation/control-plane files through ordinary Git, reusing valid commits. Integrate committed execution scope into the persistent member's declared nonprotected `default_branch`; keep its release/PR target separate. New in-place mutation or integration into a legacy protected default first requires selected-member policy adoption, while isolated nonprotected work may use it as a read-only base.

Use `wb.py execution-workspace-integrate --workspace-root <workspace> --source-repository <exact-recorded-origin> --target-repository <persistent-member> --workspace-id <id> --execution-id <id> --repository-id <id> --runtime-root <root> --expected-source-head <commit> --expected-target-head <commit> [--dry-run]`. It checks exact provenance, current tips, clean source/target, branch/operation policy and native merge safety; it stages no files and creates no implementation commit. A safe merge commit is part of integration. Unknown custom operation policy is an explicit unresolved refusal. Assess actual/partial effects before retry; do not stash, reset or rewrite accepted commits.

Full active `finalize-reviewed-plan` preflights exact bound resources, integrates before canonical archive/settlement and binding release, then marks and cleans eligible owned checkouts and integrated branches. On direct/lightweight paths, perform the same dependency order with existing archive/settlement/release owners when present, then `execution-workspace-mark-terminal --status integrated --evidence <reference>` and `execution-workspace-cleanup-owned` using the already-owned exact identity. No full task/result/review or new knowledge receipt is needed solely for cleanup. Commit remaining owned control-plane archive/projection changes afterward.

Cleanup consumes native integration proof and the persistent target/common Git store, so removing a disposable origin does not strand its child. Preserve dirty/untracked, changed-tip, shared/active, user/harness or unintegrated resources; report concrete retained/partial outcomes. Normal ignored caches may be removed with an eligible checkout; controller disposition/manual policy handles known important private content. A legacy cleanup without native proof retains its branch, and a pending PR does not require retaining an otherwise disposable integrated checkout/branch. Archived historical finalizer retry remains retention-only.

Settle the work's other temporary resources during the same finalization under `rule-work-bundle-lifecycle-authority`: secure unique output, then use the owning scripts to remove consumed staging/intermediates/package copies and completed containers. Native `finalize-reviewed-plan` cleans eligible bound worktrees; it does not discover or prune arbitrary files, deployment backups or Docker resources. The controller invokes their existing owners for exact scoped removal and deployment backup rotation after confirmed stability. Report actual removed/retained resources and reasons in the existing outcome; an unavailable cleanup target leaves that scoped follow-up explicit without reopening product acceptance.

A requested PR uses the integrated working head against the intended release target and authorizes its necessary directed head publication. Local finalization alone authorizes no push/PR; protected/release merges and unrelated remote actions retain separate explicit authority.

When task review is required, a distinct reviewer receives the exact candidate, complete current task authority closure, and capable observations. Every plan/specification obligation belongs only to integrated review. The controller assesses advice and owns repair, acceptance, and continuation.

A bounded allocation defect is amended by its plan owner; refresh only the affected brief and authority closure. Routine setup progress does not reopen the plan. Executor results report facts, not product verdicts, repair recommendations, final-audit conclusions, or knowledge-write authorization.

## Self-check

- [ ] Actual work and effects match accepted authority; essential checks and limits are explicit.
- [ ] Observations distinguish product from harness failure and remain current for their claims.
- [ ] The canonical result used its writer and retained one active identity.
- [ ] Required independent advice returns to controller judgment; no supporting ceremony issued a verdict.
