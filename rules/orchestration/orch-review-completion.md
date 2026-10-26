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

# Direct Review and Completion

## Purpose

Keep independent product review advisory, keep controller/orchestrator acceptance authoritative, and keep final workflow closure compact, factual, and non-recursive.

## Must

- Require a distinct task implementation reviewer to compare the exact frozen candidate with every obligation in the complete current task authority closure plus capable focused observations. Require every verified specification and plan obligation only for an integrated implementation review. For a v2 lightweight stage, direct advice covers the complete current stage product and ordinary scope, without separate plan/final review passes or full review records.
- Let the reviewer issue an advisory `accept`, `repair`, or `blocked` assessment with concrete findings. Green tests cannot hide missing behavior.
- Require the controller/orchestrator to assess the review advice against user purpose, accepted authority, and the product before deciding acceptance, repair, blocking, or continuation. Reviewer advice is not an automatic veto or acceptance.
- The controller assesses product/oracle changes through their complete affected authority closure, preserves unaffected valid acceptance, and requests user authority for material scope expansion. Routine fixture or bookkeeping corrections alone do not reopen product review; a false prior pass does affect its claim.
- Supporting-state defects remain outside the product decision unless the product is ambiguous, unsafe, inaccessible, or unreviewable. Apply `verification-evidence-before-claim` for bounded checks and truthful reuse.
- Carry full-task controller/orchestrator decisions through canonical `accepted-task-result-v3` records, preserving the exact current task-authority identity and review advice considered; admit already-active v1/v2 records unchanged for non-mutating continuity. Optional writer-owned UTC `started_at`/`accepted_at` observations are unavailable when missing and never gate acceptance. Carry lightweight stage decisions through the existing outline row; scripts record supplied outcomes rather than deciding product or validation sufficiency.
- Apply `orch-artifact-authoring` for current implementation-review, accepted-result, and final-review creation or repair; their writer outcomes do not issue the controller's semantic decision.
- For full workflow closure, use one compact final audit for coverage, review advice, current tests, material defects, knowledge disposition/return, repository facts, and archive readiness; the controller/orchestrator assesses that advice and owns the final workflow decision.
- At the heavy workflow's completion boundary, have final orchestration review own the approved durable-knowledge persistence follow-up; task executors return task-local evidence only.
- For grouped stages, require safe observable delivery for accepted scope and truthful accepted/missing coverage for stopped scope. Settlement releases bindings and retains grouped records; pending/blocked approved knowledge return does not veto acceptance, safe release or authorized continuation. Group closure assesses knowledge once through its existing owner with completed/not-needed return or truthful deferred disposition.
- Settle the scope’s disposition through its existing lifecycle authority before archival. Preserve historical planned/partial/blocked descendants; do not fabricate accepted/fixed states or add per-record reviews. Explicit archived-spec supersession is metadata maintenance through its status owner, not a new product review.
- Keep finalization mechanical and controller-directed: canonical references, lifecycle, safe destinations, indexes and binding release. Standalone archive retains current baseline and knowledge requirements. Group archive consumes exact terminal references and all canonical descendants, including superseded/unaccepted records, without replaying historical HEAD, product review or tests. Apply `rule-work-bundle-repository-boundary`: user-authorized finalization includes scoped local source/control-plane commits; remote push, PR, merge, release and installation remain separately authorized.
- Apply `rule-work-bundle-lifecycle-authority` retention during finalization and cleanup: scripts archive records and preserve historical bytes; accepted-chain references are not the complete evidence archive membership.

## Must Not

- Do not repeat code review during final audit, reconstruct history, replay transient evidence, let helpers infer semantic sufficiency, mechanically promote a reviewer recommendation into acceptance or rejection, or let a reviewer take control of scope, workers, continuation, or delivery.

## Validation

- Confirm exact candidate identity, distinct reviewers, complete closure-scoped task coverage or complete-tree integrated coverage as applicable, explicit controller/orchestrator assessment, compact accepted results, a non-recursive final audit, and explicit authority for any delivery action.

## On Violation

- Report the unmet review or closure condition to the controller/orchestrator, which decides whether to accept, repair, block, or request distinct rereview.
