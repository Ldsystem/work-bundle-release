---
id: rule-work-bundle-lifecycle-authority
applies_when:
  - an orchestration task result is accepted, released as a dependency, resumed, finalized, or archived
  - accepted execution authority or its freshness binding is validated for lifecycle progression
  - an accepted grouped stage is settled, reopened for amendment, or consumed by outline archive
enforcement: must
load: conditional
requires: []
---

# Lifecycle Authority

## Purpose

Keep accepted execution authority compact and scoped so later lifecycle consumers rely on the applicable accepted result instead of replaying the evidence that originally established it.

## Must

- Follow current source authority and exact execution bindings.
- For full tasks, strongly validate the bound task result, required review, ownership, repository identity, and harness observations before materializing one compact accepted result.
- Bind the full-task compact accepted result to plan, task, source scope, subagent ownership, validation, review, commit, and tree identities. A v2 lightweight stage instead uses its supplied inline settlement, with exact ordinary scope association and necessary pre-write ownership/transition checks; it needs no full-task identity, Git-clean gate or runtime-plan reference.
- Make dependency release, phase/plan progression, finalization, resume, and archive consume the compact accepted result plus any current harness observation required by freshness policy.
- Invalidate acceptance only when a bound authority, source, scope, ownership, validation, review, commit/tree, or freshness identity materially changes.
- Keep runtime files compact.
- Distinguish settled-retained stage records from runnable tasks and archived records. Settlement releases bindings; it does not make active ordinary specifications/plans or product source immutable. Future roadmap and closure-only edits do not invalidate unaffected concrete acceptance.
- When an earlier completion claim materially changes, reopen only its stage row as selected/closure null before bounded in-place amendment. Reassess its complete affected authority closure and refresh its full reference or inline light settlement; preserve unaffected siblings and accurate historical observations.
- Renew only the exact resumed task's released binding under current controller-authorized repair scope, qualified authority, fresh ownership/workspace/baseline and normal safety checks. Do not revive old execution identity or renew siblings; an active foreign binding returns to its owner.
- Make outline archive consume latest exact terminal references and canonical group membership, including superseded/unaccepted descendants. Later live source HEAD does not invalidate a settled observation at its earlier boundary.

## Must Not

- Do not generate `.mdc` files.
- Do not include raw logs or secrets.
- Do not replay transient acceptance evidence after the compact accepted result exists.
- Do not make status-only lifecycle progression or append-only evidence records create new plan authority, repeat acceptance, or rerun an otherwise current terminal validation.
- Do not require old worktrees, revision copies, a new acceptance ledger or whole-roadmap requalification for settled-stage continuation, amendment or archive.

## Validation

- Required fields exist and the accepted result is bound to the current source and execution identities.
- Downstream consumers resolve the accepted result directly and reject stale or mismatched authority without reconstructing history.
- Scope is WorkBundle.

## On Violation

- Stop the operation, report the violated rule, and make the minimal correction before continuing.
