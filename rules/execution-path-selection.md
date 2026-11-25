---
id: execution-path-selection
applies_when:
  - a user requests implementation, a fix, a refactor, or another substantive change in a WorkBundle workspace
  - a controller starts new implementation work or materially changes its scope, dependencies, or uncertainty
  - an agent prepares to use a host-harness built-in plan mode or execution loop for changes in a WorkBundle workspace
enforcement: must
load: conditional
requires:
  - verification-evidence-before-claim
---

# Choose the Appropriate Execution Path

## Purpose

Keep substantive decisions and modifications traceable in WorkBundle notes, artifacts, and orchestration records while selecting the smallest sufficient WorkBundle path.

## Must

- Assess settledness, uncertainty, dependencies, ownership, validation, and durability before modifying a workspace; agents choose the path, never scripts.
- Keep WorkBundle orchestration as the authority for general purpose, scope, decisions, and retained records; use host-harness built-in plan modes only for minor updates or concrete execution inside a selected WorkBundle path.
- Restrict unrecorded direct execution strictly to minor, routine, clearly bounded edits or in-scope iterations inside an existing accepted task or plan.
- Select one canonical lightweight `task-plan` for any settled bounded feature, refactor, cross-layer fix, or decision-bearing change; use full specification/plan orchestration when scope or dependencies exceed one packet, and an adaptive outline when future stages cannot yet be planned reliably.
- State the selected WorkBundle path and brief reason when planning or settling scope; honor explicit user path choices and report material conflicts before proposing another path.
- Reassess immediately if a minor direct edit or host-planned task expands in scope, ownership, uncertainty, or durability; workers consume the controller's accepted packet rather than repeat selection.
- Respect WorkBundle Truth Basis evidence, run `verification-evidence-before-claim`, persist durable decisions and knowledge via `ks-*`, and record execution outcomes in the owning WorkBundle artifact even during minor updates or host-harness plan execution.
- Use WorkBundle execution-workspace lifecycle commands for isolated checkouts instead of ad-hoc host-harness worktree flags (`--worktree` or unrecorded checkouts).
- Capture agendas or sprint history only for authorized tracking intent; optional sprints never gate ready execution, while specification-local Open Questions retain scope authority.
- Complete authorized finalization on every path: scoped commits, local integration into the nonprotected working branch, canonical archive/settlement, binding release, and eligible cleanup.

## Must Not

- Treat host-harness plan mode, chat summaries, or raw Git commits as substitutes for WorkBundle orchestration records, Truth Basis evidence, or durable knowledge persistence.
- Default minor routine edits to full orchestration, classify by file count alone, add competing plans for in-scope iterations, or require orchestration for read-only questions.
- Start changes with unresolved material scope or ownership conflicts, expand authority from a heavier path, or let reviewer advice control acceptance.
- Manufacture retrospective plans, reviews, receipts, or orchestration records after unrecorded direct work; select the WorkBundle path before mutating and persist durable conclusions through `ks-*`.
