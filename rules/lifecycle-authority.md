---
id: rule-work-bundle-lifecycle-authority
applies_when:
  - an orchestration task result is accepted, released as a dependency, resumed, finalized, or archived
  - accepted execution authority or its freshness binding is validated for lifecycle progression
  - an accepted grouped stage is settled, reopened for amendment, or consumed by outline archive
  - an agent finalizes or cleans up orchestration records, archive directories, or owned temporary build, package, deployment, or container resources
enforcement: mandatory
load: conditional
requires: []
---

# Lifecycle Authority, Archive Retention, and Cleanup

## Purpose

Keep accepted execution authority compact and scoped, retain canonical archives byte-intact, and clean up only owned temporary resources on finalization.

## Must

- Bind full-task accepted results to plan, task, source scope, ownership, validation, review, commit, and tree identities after validation. Consume that compact result plus freshness observations for progression, dependency release, finalization, resume, and archive; invalidate only on material bound-identity change.
- Use inline settlement with scope association and ownership/transition checks for lightweight stages (`task-plan-v4` / `outline-specification-v4`, with no full-task identity, Git-clean gate, or runtime-plan ref).
- Declare final disposition before archival; scripts enforce declarations without inferring completion or relabeling planned/partial/blocked descendants. Standalone spec archive needs `verified` or `superseded`; archived specs may become `superseded` via `set-spec-status` without changing body or historical acceptance.
- Retain specs, plans, and evidence after completion, stopping, deprecation, or supersession; move them byte-intact via native archivers (`finalize-reviewed-plan`, `finalize-outline`, `archive-task-plan`, standalone spec archive) and rebuild indexes. Keep specs shared with another active plan active and settled grouped stages until outline closure.
- Reopen a settled stage row (`selected`, closure null) only on material claim change, refreshing affected authority closure without touching siblings; renew only the resumed task's released binding without reviving old execution IDs.
- On authorized finalization across every path, integrate accepted committed source into its nonprotected working branch before archival/settlement and release, then clean up eligible owned temporary resources: staging, build intermediates, unsigned inputs, redundant copies, owned containers (keeping volumes/databases/business data), and eligible checkouts/integrated branches.
- Gate checkout/branch cleanup on terminal disposition, released owners, matching Git identity, clean/untracked state, integrated tip, and no other checkout. For stable deployments, keep current install plus at most one rollback copy (unless omitted); retain recovery material for unresolved deployments.
- Protect canonical stores, metadata, rules, knowledge, archives, dependencies, and shared caches; secure unique deliverables before deleting copies. Report cleanup and limits concisely without receipts; retrying an archived plan only releases safely.

## Must Not

- Replay transient evidence once a compact accepted result exists.
- Delete or manually move specs, plans, lightweight task-plan files, or orchestration evidence (including archives).
- Let status updates or append-only evidence repeat acceptance, or require old worktrees, revision copies, or whole-roadmap requalification.
- Prune shared engines, delete other owners' work or business data, or delete unintegrated/legacy branches without integration proof.
