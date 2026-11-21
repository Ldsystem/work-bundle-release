---
id: execution-path-selection
applies_when:
  - a user requests implementation, a fix, a refactor, or another substantive change in a WorkBundle workspace
  - a controller starts new implementation work or materially changes its scope, dependencies, or uncertainty
enforcement: must
load: conditional
requires:
  - verification-evidence-before-claim
---

# Choose the Appropriate Execution Path

## Purpose

Use the smallest sufficient execution path without waiting for the user to request orchestration.

## Must

- Assess settledness, uncertainty, dependencies, ownership, validation, and coordination before new implementation; agents choose the path, never scripts.
- Execute routine, clearly bounded work directly when its target and capable check are clear; no selection form, announcement, or orchestration artifact is needed.
- Capture agendas or authored history only for authorized tracking intent; optional sprint grouping, availability, and history never precede or gate ready execution, while specification-local Open Questions retain scope authority.
- Continue an existing accepted task or plan for ordinary implementation, repair, and verification iterations instead of creating a competing workflow.
- Use one lightweight task plan for settled bounded work needing a plan, full specification/plan orchestration when scope settlement or dependency structure exceeds one bounded packet, and an adaptive outline when future stages cannot yet be planned reliably (choosing each stage's path independently).
- State the selected path and brief reason in existing context when planning or settling material scope; honor explicit user path choices and report material conflicts before proposing another path.
- Reassess only when scope, authority, uncertainty, or coordination changes materially; workers consume the controller's accepted packet rather than repeat path selection.
- When governed WorkBundle tasks or plans require checkout isolation, use WorkBundle execution-workspace lifecycle commands instead of ad-hoc host-harness worktree flags (`--worktree` or unrecorded branch/share checkouts).
- Apply `verification-evidence-before-claim` on every path (including direct work); a durable decision alone does not require full orchestration.
- Complete user-authorized finalization on every path: scoped accepted commits, local integration into the declared nonprotected working branch, canonical archive/settlement and binding release, then eligible owned checkout/branch cleanup (using `orch-execute-plan` when an execution identity exists), without adding full artifacts or reviews merely for direct/lightweight cleanup.

## Must Not

- Default every change to full orchestration, classify by file count or elapsed time alone, add plans for routine iterations, or require implementation workflows for read-only questions or inspection.
- Start changes with unresolved material scope or ownership conflicts, expand authority because a heavier path was chosen, or let reviewer advice control acceptance.
- Manufacture retrospective plans, reviews, receipts, or orchestration records merely because work was direct; preserve durable conclusions through their knowledge owner instead.
