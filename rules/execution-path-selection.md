---
id: execution-path-selection
applies_when:
  - a user requests implementation, a fix, a refactor or another substantive change in a WorkBundle workspace
  - a controller starts new implementation work or materially changes its scope, dependencies or uncertainty
enforcement: must
load: conditional
requires:
  - verification-evidence-before-claim
---

# Choose the Appropriate Execution Path

## Purpose

Use the smallest sufficient execution path without waiting for the user to request orchestration.

## Must

- Before new implementation, assess settledness, uncertainty, dependencies, ownership, validation and coordination. Agents choose the path; scripts do not score the work or make that decision.
- Execute routine, clearly bounded work directly when its target and capable check are clear and no new plan is needed. No selection form, separate announcement or orchestration artifact is required for such work.
- Capture agendas or authored history only for authorized tracking intent. Optional sprint grouping, availability and history do not precede or gate direct, lightweight or full execution; specification-local Open Questions retain their current scope authority.
- Continue an existing accepted task or plan for ordinary implementation, repair and verification iterations; do not create a competing workflow.
- Use one lightweight task plan for settled bounded work needing an execution plan. Use the full specification/plan flow when scope settlement or coordinated execution needs a specification and dependency structure beyond one bounded packet. Use an adaptive outline when future stages cannot yet be planned reliably; select each concrete stage's path independently.
- For work needing planning or a material scope decision, state the selected path and brief reason in existing task context or a progress update. Honor an explicit user path choice; report material conflicts before proposing a different path.
- Reassess only when scope, authority, uncertainty or coordination changes materially. Workers consume the controller's accepted packet rather than repeat controller-wide path selection.
- Apply `verification-evidence-before-claim` for capable checks and knowledge closure on every path, including direct work. A durable decision alone does not require a full orchestration lifecycle.
- Complete user-authorized finalization on every path: scoped accepted source/control-plane commits, local integration into the declared nonprotected working branch, existing canonical archive/settlement and binding release, then eligible exact owned checkout/branch cleanup. Reuse current commits and observations, report concrete retained limitations, and add no full artifacts or review merely for direct/lightweight cleanup. Use `orch-execute-plan` for the native integration/resource procedure when an execution identity exists.

## Must Not

- Default every change to full orchestration, classify by file count or elapsed time alone, or add plans for routine iterations. Read-only questions, inspection and presentation require no implementation workflow.
- Start changes with unresolved material scope or ownership conflicts, expand authority because a heavier path was selected, or let reviewer advice control acceptance.
- Manufacture retrospective plans, reviews, receipts or orchestration records merely because work was direct. Preserve useful conclusions through their knowledge owner instead.

## Validation

Confirm the path fits actual uncertainty and coordination, existing accepted work is reused, and direct work receives proportionate validation and knowledge closure without new ceremony.

## On Violation

Correct the affected path or scope from current accepted authority, preserve valid work, and continue without backdating artifacts or adding recovery ceremony.
