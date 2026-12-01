---
id: orch-review-completion
applies_when:
  - a frozen task or integrated implementation candidate receives independent advisory product review
  - the controller assesses implementation review advice for task acceptance, repair, or dependency continuation
  - a completed or blocked implementation plan receives final workflow audit, finalization, or archive assessment
  - a grouped stage is settled or amended, or its outline is completed, stopped, or archived
enforcement: must
load: conditional
requires: []
---

# Review and Closure

## Purpose

Obtain independent product advice, explicit controller acceptance, and factual closure without recursive review.

## Must

- Use a distinct reviewer for the exact product and applicable obligations (complete current task authority closure for task review, or full spec/plan coverage for integrated review). Lightweight stage advice covers its complete product/scope without full review records or separate plan/final passes.
- Have reviewers give concrete advisory findings and an `accept`/`repair`/`blocked` assessment; the controller assesses advice and owns qualification, repair, scope, and continuation (green tests do not excuse missing behavior).
- Reassess product or oracle changes through their complete affected authority closure while preserving unaffected acceptance. Routine fixture/bookkeeping edits do not reopen review; a false prior pass invalidates its affected claim.
- Keep supporting-state defects outside the product verdict unless they make the candidate ambiguous, unsafe, inaccessible, or unreviewable, applying `verification-evidence-before-claim` for bounded checks and reuse.
- Record full-task controller acceptance via the accepted-result owner with applicable identities and considered advice (preserving historical records unchanged; missing optional timestamps are unavailable observations, not gates); lightweight stages use the outline row's inline settlement.
- Perform one compact full-workflow audit of coverage, advice, validation, material defects, repository facts, knowledge disposition, semantic-model disposition, and archive readiness without repeating code review or reconstructing transient evidence; final review owns approved heavy-workflow knowledge follow-up (a deferred knowledge return or pending semantic-model observation does not veto grouped-stage acceptance or release).
- When `.work-bundle/semantic/` models exist and accepted work adds, materially alters, or retires a modeled capability, component, or boundary, reconcile affected nodes/relations and `basis.repository_revisions` via `orch.py amend-semantic-model` at final closure or lightweight settlement, recording `semantic_model_disposition`; workspaces without semantic models record `not-needed` without creating one.
- Declare closure via the existing lifecycle record and apply `rule-work-bundle-lifecycle-authority` (native archivers preserving planned/partial/blocked history; settled grouped records kept until outline closure) and `rule-work-bundle-repository-boundary` (scoped finalization commits and local integration; separate authorization for remote publication, protected branches, or installation).

## Must Not

- Replay historical tests, reviews, or HEAD qualification solely for archival, or mechanically turn reviewer advice into acceptance.
- Let supporting-state ceremony control product acceptance, let a reviewer control scope or delivery, rewrite historical outcomes into successes, or delete retained specifications, plans, or evidence.
