---
id: rule-work-bundle-lifecycle-authority
applies_when:
  - an orchestration task result is accepted, released as a dependency, resumed, finalized, or archived
  - accepted execution authority or its freshness binding is validated for lifecycle progression
  - an accepted grouped stage is settled, reopened for amendment, or consumed by outline archive
  - an agent finalizes or cleans up orchestration specifications, plans, evidence, or archive directories
  - an agent finalizes direct, lightweight, full or staged work with temporary files, builds, packages, deployment backups or containers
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
- Before archival, the controller declares the scope’s final disposition through its existing status or closure record. Scripts check the family-specific declaration; they neither infer completion nor force retained descendants into terminal-looking labels. Planned tasks and partial/blocked results remain truthful historical evidence.
- Direct standalone specification archive requires `verified` or explicitly declared `superseded`; a draft refuses with guidance to settle its disposition first. Qualification alone does not establish implementation completion. Full/group finalizers consume their existing explicit closure and preserve unfinished descendants without new readiness states or reviews.
- An explicitly selected archived specification may be marked `superseded` through `set-spec-status`, changing only status and update metadata while retaining its location, body and other field values. This does not reopen execution, alter historical acceptance or authorize content edits/requalification; scripts rebuild the existing projection.
- Retain specifications, plan trees and orchestration evidence after completion, stopping, deprecation or supersession. The controller declares closure; scripts resolve exact membership, preflight destinations, move records to archives without rewriting their bytes, and rebuild disposable indexes.
- Use `finalize-reviewed-plan` for standalone specification/plan/evidence archive and `finalize-outline` for whole-group archive. Settled grouped stages remain retained until outline closure. A specification still used by another active plan remains active. Archive a completed lightweight task-plan file through `archive-task-plan`; archive any standalone ordinary specification through its lifecycle command.
- Finalization includes disposition of the completed work's owned temporary resources on every execution path. Remove resources when their consumer finishes; finalization settles what remains. Retention needs a concrete continuing purpose, not speculative future debugging. Archived workflow history remains available.
- Preserve canonical source/Git stores, workspace metadata, rules, knowledge and orchestration records; business data, credentials and authoritative installed state retain their own recovery policies. Secure unique accepted deliverables and necessary evidence in one authoritative retained location before removing their temporary copies. A commit or digest cannot replace unavailable signed bytes or required evidence.
- Remove consumed staging, rebuildable build intermediates, extracted/unsigned package inputs, redundant local package/transfer copies and eligible disposable checkouts through their resource-owning scripts. Keep active dependencies and reusable shared caches under their existing bounded policies; no cache purge is required for each task.
- For a deployment the controller confirms qualified and stable, retain the current installation and at most one usable previous deployment per target/platform, unless an explicit decision selects no rollback copy. Rotate older binary backups and remove consumed staging. An unresolved deployment retains its exact rollback/recovery material until its owner settles deployment finalization; source-only work gains no deployment qualification requirement.
- Remove owned completed test/build containers and obsolete deployment containers after preserving required data. Keep the selected rollback image/package and shared referenced layers. Volumes, databases, business-data backups and unresolved recovery journals have separate retention; a stopped container or a reclaimable-space estimate is not deletion authority.
- Agents decide stability, uniqueness, scope and retained purpose from existing acceptance/qualification. Scripts enforce supplied exact targets, ownership, active references and safe removal; use the owning deployment/container tool and harness cleanup for harness roots. Finalization authorizes scoped owned temporary-resource cleanup, not shared-engine pruning, another owner's work or business-data deletion. Briefly report actual cleanup and any retained resource/purpose or unavailable target in the existing outcome; no new inventory, receipt, approval round or review gate. Retention or a cleanup failure alone does not invalidate product acceptance.
- On authorized finalization, integrate accepted committed source into its declared nonprotected working branch before canonical archive/settlement and binding release; remove eligible exact owned runtime checkouts and integrated execution branches only afterward. Full active finalization composes these effects through exact bound resources. Direct/lightweight paths use their already-owned identities and existing lifecycle owners without adding full artifacts, reviews or receipts.
- Cleanup requires terminal disposition, released current owners, matching common Git identity, clean/untracked state, exact integrated tip and no other checkout of that branch. Preserve permanent source/store, working/release refs, user/harness roots, active/shared or unintegrated work. Normal ignored caches may disappear with the checkout; the controller settles known important private content through existing disposition/manual policy. Report retained, blocked or partial resources concretely; a pending PR alone does not require runtime retention.
- Retrying an already-archived plan and final review is retention/safe release only. It does not integrate new source or requalify historical acceptance against later HEAD. Legacy checkout cleanup without native integration proof reports its retained branch; name, age, terminal status or equivalent patches do not authorize branch deletion.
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
- Do not delete specifications, plan files or orchestration evidence, including already-archived records, to clean the control plane. Do not manually move canonical records or lightweight plan files; use their script-owned archive operation.

## Validation

- Required fields exist and the accepted result is bound to the current source and execution identities.
- Downstream consumers resolve the accepted result directly and reject stale or mismatched authority without reconstructing history.
- Scope is WorkBundle.
- Completed scope's owned temporary resources were removed or have a concrete reported retention/cleanup limit; canonical history, unique output, live/shared resources and data recovery remain protected.

## On Violation

- Stop the operation, report the violated rule, and make the minimal correction before continuing.
