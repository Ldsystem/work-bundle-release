---
name: dev-create-task-plan
description: Create one lightweight plan for settled bounded work without an accepted execution packet, including a selected lightweight outline stage. Excludes routine task iterations.
---

# Create Task Plan

Use an accepted task packet when it already covers scope and validation; never create a competing plan or repeat its knowledge gateway. Lightweight planning requires settled purpose, authority, expected delta, and bounded impact. Apply `pattern-first-composition` and `bottom-up-composition-and-closure` proportionately: frame expected outcome and boundaries top-down, then verify real integration bottom-up without full two-flowchart specs, compiled briefs, or wave scheduling. Escalate to full orchestration (`orch-create-specification` / `orch-create-implementation-plan`, plus `orch-design-architecture` for multi-module or multi-stage contract seams) if unresolved decisions, wider owners, cross-module contracts, unauthorized migrations, or parallel barriers emerge.

Run `orch.py guide plans-and-tasks` (or `write-task-plan` / `archive-task-plan` / `settle-lightweight-stage`) for exact CLI flags and `task-plan-v4` schema AST (`--content-file -` reads stdin). Contracts: `references/assets/orchestration/contract/{task-plan-v1.md,semantic-flow-v1.md,artifact-presentation-v1.md}`.

## Grounding & Authoring

1. **Truth Basis**: after `orch.py repository-preflight`, establish five-field Truth Basis (`purpose`, `as_is_evidence`, `decision_authority`, `expected_delta`, `conflict_status`). For a new unbound plan, run one bounded `ks-what-is-helpful` query (carry reconciled authority or `none relevant`); an outline-selected lightweight stage reuses its outline stage context (and optional qualified spec) instead. Material conflicts stop affected work.
2. **Materialize**: scaffold editable YAML via `orch.py scaffold --family task-plan-v4 [--outline-id <id> --stage-id <id>]`, then persist via `orch.py write-task-plan --title <title> --content-file <input> [--source-spec-id <exact-spec-id>]` (never hand-edit canonical files or invent a spec ID for unbound work). Lightweight `outline-specification-v4` stages may bind directly via `stage.task_plan_id` without forcing a separate full specification. Preserve the returned ID for active repairs. Choose one method (`tdd` only with a useful regression oracle, `systematic-debugging`, `direct`, or `loop-coding`), exact `scope` (`read`/`write`/`effects`), bounded `steps` (optional `depends_on`), `essential_checks`, `stopping_conditions`, and `knowledge_disposition`.
3. **Traceability & presentation**: under an exact `source_spec_id`, steps may cite `source_node_ids` and `source_ids` (never for unbound work). Declare optional `repository_ids`, `related_artifacts`, and `products` per `artifact-presentation-v1.md`.
4. **Isolation**: when isolating source execution, follow `orch-execute-plan`'s native worktree/CodeGraph procedure (baseline once, inspect full worktree/Git deltas, existing provenance/cleanup mechanics).

## Scope Control, Completion & Finalization

- **Write envelope**: amend this canonical plan via `write-task-plan` with exact additional `scope.write` paths and evidence **before writing them** when purpose/authority/owner/validation stay unchanged; material scope or contract changes escalate to full orchestration.
- **Verification**: follow `verification-evidence-before-claim`. Record actual changes, capable observations (including failed/blocked/not-run truths), limitations, `controller_assessment`, `knowledge_disposition`, and optional `semantic_model_disposition` via `write-task-plan --id <id> --status completed|stopped|superseded`.
- **Lightweight outline stage**: obtain distinct product advice against the stage product and context, bootstrap/reconcile `.work-bundle/semantic/` when modeled architecture changes, and run `orch.py settle-lightweight-stage` (retains canonical plan and observations; no full review records or Git-clean gate).
- **Knowledge, semantic model & archive**: resolve final knowledge disposition once (`none` needs no writer; approved writes use `ks-*`). When `.work-bundle/semantic/` is missing on substantive work, bootstrap a baseline via `orch.py write-semantic-model`; when existing models are affected, reconcile via `orch.py amend-semantic-model`. Archive terminal standalone plans via `orch.py archive-task-plan --id <id>` (grouped plans stay until `finalize-outline`) and standalone specs via `orch.py set-spec-status --id <id> --status archived` (never delete records).
- **Local finalization**: integrate committed isolated work into the working branch (`orch-execute-plan`), clean eligible owned checkouts/branches and temporary resources (`rule-work-bundle-lifecycle-authority`), and commit scoped changes locally. Remote pushes/PRs/release merges need separate authorization.

## Self-check

- [ ] Authority and expected delta are settled (or escalated to full orchestration / `orch-design-architecture`); writes stayed within `scope.write`.
- [ ] Top-down boundaries and bottom-up observations support the completion claim and knowledge disposition.
- [ ] Terminal standalone plan archived via script; grouped light work used inline settlement without shadow full-plan ceremony.
