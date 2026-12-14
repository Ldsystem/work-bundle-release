---
id: orch-review-completion
applies_when:
  - a frozen task or integrated implementation candidate receives independent advisory product review
  - the controller assesses implementation review advice for task acceptance, repair, or dependency continuation
  - a completed or blocked implementation plan receives final workflow audit, finalization, or archive assessment
  - a grouped stage is settled or amended, or its outline is completed, stopped, or archived
enforcement: mandatory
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
- Record full-task controller acceptance via `accepted-task-result-v4` with applicable identities and considered advice (preserving historical records unchanged; missing optional timestamps are unavailable observations, not gates); light stages use the outline row's inline settlement.
- Perform one compact full-workflow audit of coverage, advice, validation, material defects, repo facts (repo-less plans without active bindings may record `repositories: []`), knowledge disposition, required `semantic_model_disposition`, and archive readiness in `final-workflow-review-v3` without repeating code review or reconstructing transient evidence; final review owns approved heavy-workflow knowledge follow-up (deferred knowledge or semantic-model observations never veto grouped-stage release).
- When `.work-bundle/semantic/` is missing on coordinated closure, bootstrap via `orch.py write-semantic-model`; when existing models are affected, reconcile nodes/relations and `basis.repository_revisions` via `orch.py amend-semantic-model` at final closure or light settlement (`amended`, or `not-needed` only when unaffected).
- Declare closure via the existing lifecycle record and apply `rule-work-bundle-lifecycle-authority` (native archivers preserving history and pruning emptied active dirs/released staging; settled grouped records kept until outline closure) and `rule-work-bundle-repository-boundary` (scoped local commits/integration; separate authorization for remote publication, protected branches, or installation).

## Must Not

- Replay historical tests, reviews, or HEAD qualification solely for archival, or mechanically turn reviewer advice into acceptance.
- Let supporting-state ceremony control product acceptance, let a reviewer control scope or delivery, rewrite historical outcomes into successes, or delete retained specifications, plans, or evidence.
