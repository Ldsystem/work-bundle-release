---
name: dev-create-task-plan
description: Create one lightweight plan for settled bounded work without an accepted execution packet, including a selected lightweight outline stage. Excludes routine task iterations.
---

# Create Task Plan

Use an accepted task packet when it already covers scope and validation; do not create another plan or repeat its knowledge gateway. Lightweight planning requires settled purpose, authority, expected delta, and bounded impact. Unresolved architecture/API/data-model/workflow decisions, wider owners/repositories, unauthorized migration/deployment, or parallel barriers require full planning (`orch-create-specification` / `orch-create-implementation-plan`).

Run `orch.py guide plans-and-tasks` (or `orch.py guide write-task-plan` / `archive-task-plan` / `settle-lightweight-stage`) for exact CLI flags and `task-plan-v3` schema AST. Semantic contracts: `references/assets/orchestration/contract/{task-plan-v1.md,semantic-flow-v1.md,artifact-presentation-v1.md}`.

## Grounding & Authoring

1. **Truth Basis**: after repository preflight, establish the five-field Truth Basis (`purpose`, `as_is_evidence`, `decision_authority`, `expected_delta`, `conflict_status`). For a new unbound plan, run one bounded `ks-what-is-helpful` query (carry reconciled authority or evidence-backed `none relevant`); an outline-selected lightweight stage reuses its qualified ordinary spec's carried context instead. Material conflicts stop affected work.
2. **Materialize**: scaffold editable YAML via `orch.py scaffold --family task-plan-v3`, then persist via `orch.py write-task-plan --title <title> --content-file <input> [--source-spec-id <exact-spec-id>]` (never hand-edit canonical files or invent a spec ID for unbound work). Preserve the returned ID for active repairs. Choose one method (`tdd` only with a useful regression oracle, `systematic-debugging`, `direct`, or `loop-coding`), exact `scope` (`read`/`write`/`effects`), bounded `steps`, `essential_checks`, `stopping_conditions`, and `knowledge_disposition`.
3. **Traceability & presentation**: under an exact `source_spec_id`, steps may cite `source_node_ids` and `source_ids` (never for unbound work). Declare optional `repository_ids`, `related_artifacts`, and `products` when known per `artifact-presentation-v1.md`.
4. **Isolation**: when isolating source execution, follow `orch-execute-plan`'s native worktree/CodeGraph procedure (baseline once, inspect full worktree/Git deltas, existing provenance/cleanup mechanics).

## Scope Control, Completion & Finalization

- **Write envelope**: `scope.write` is the write envelope. Amend this canonical plan via `write-task-plan` with exact additional paths and evidence **before writing them** when purpose/authority/owner/validation stay unchanged; material scope/authority changes escalate to full orchestration.
- **Verification**: follow `verification-evidence-before-claim`. Record actual changes, capable observations (including failed/blocked/not-run truths), limitations, `controller_assessment`, `knowledge_disposition`, and optional `semantic_model_disposition` via `write-task-plan --id <id> --status completed|stopped|superseded`.
- **v2 lightweight outline stage**: obtain distinct product advice against the stage product and ordinary spec, assess acceptance as controller, reconcile any affected `.work-bundle/semantic/` model, and run `orch.py settle-lightweight-stage` (retains canonical plan and observations; no full result/review artifacts or Git-clean gate).
- **Knowledge, semantic model & archive**: resolve final knowledge disposition once (`none` needs no writer; approved writes use `ks-*`). When `.work-bundle/semantic/` exists and accepted work alters modeled capabilities, components, or boundaries, reconcile via `orch.py amend-semantic-model` (and update `basis.repository_revisions`). Archive terminal standalone plans via `orch.py archive-task-plan --id <id>` (grouped plans stay retained until `finalize-outline`). Standalone ordinary specs archive via `orch.py set-spec-status --id <id> --status archived` after controller closure (preflights/archives terminal light plans first; never delete canonical records).
- **Local finalization**: integrate committed isolated work into the persistent working branch (`orch-execute-plan`), clean eligible owned checkouts/branches and temporary resources (`rule-work-bundle-lifecycle-authority`), and commit scoped source/control-plane changes locally. Remote pushes/PRs/release merges require separate authorization.

## Self-check

- [ ] Authority and expected delta are settled; writes/effects stayed within declared `scope.write`.
- [ ] Method, essential checks, stopping conditions, and actual observations support the claim and knowledge disposition.
- [ ] Terminal standalone plan archived via script; grouped light work used inline settlement without shadow full-plan ceremony.
