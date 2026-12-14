---
id: execution-path-selection
applies_when:
  - a user requests implementation, a fix, a refactor, or another substantive change in a WorkBundle workspace
  - a controller starts new implementation work or materially changes its scope, dependencies, or uncertainty
  - an agent prepares to use a host-harness built-in plan mode, orchestration loop, or execution checklist for changes in a WorkBundle workspace
enforcement: mandatory
load: conditional
requires:
  - verification-evidence-before-claim
---

# Choose the Appropriate Execution Path

## Purpose

Keep WorkBundle artifacts first-class in WorkBundle workspaces while allowing tactical host-harness plan/orchestration aids inside WorkBundle contracts.

## Must

- Treat WorkBundle artifacts (`.work-bundle/semantic/` flows, curated knowledge, and `.work-bundle/orchestration/` specs, outlines, plans, task-plans, results, reviews, agendas) as the first-class authority for workspace purpose, scope, decisions, flows, and retained records.
- When a host harness provides a plan or orchestration mechanism (read-only plan mode, model tiering, checklists, or review hand-backs), evaluate whether it helps organize execution and decide whether to use it; keep concrete evidence collection, workspace probing, business/implementation flow construction, planning, verification, and execution strictly under WorkBundle Orchestration rules and restrictions.
- Assess settledness, uncertainty, dependencies, ownership, validation, and durability before modifying a workspace; agents choose the path, never scripts.
- Restrict unrecorded direct execution strictly to minor, routine bounded edits or in-scope iterations inside an accepted task or plan.
- Select one canonical lightweight `task-plan` for any settled bounded feature, refactor, cross-layer fix, or decision-bearing change; use full specification/plan orchestration when scope or dependencies exceed one packet, and an adaptive outline when future stages remain uncertain.
- When read-only host plan mode defers writes until handoff and the selected path requires a canonical artifact (`task-plan`, spec, plan, or outline), materialize and validate it via native scripts as the first execution step before mutating source files.
- State the selected WorkBundle path when planning or settling scope, honor explicit user choices, report material conflicts first, and reassess immediately if scope, ownership, uncertainty, or durability expands (workers consume carried packets).
- Follow Truth Basis evidence, probing boundaries, `verification-evidence-before-claim`, `ks-*` persistence, native execution-workspace lifecycles (no ad-hoc `--worktree`), non-gating optional agendas/sprints, and outcome recording + authorized local finalization across every path.

## Must Not

- Substitute host-harness plan handoffs, same-context `[plan review]` loops, chat summaries, or raw commits for WorkBundle orchestration artifacts, independent product review, Truth Basis evidence, probing boundaries, or durable knowledge.
- Default minor edits to full orchestration, classify by file count alone, add competing plans for in-scope iterations, or require orchestration for read-only questions.
- Mutate past unresolved scope/ownership conflicts, expand authority from a heavier path, let reviewer advice control acceptance, or manufacture retrospective plans or receipts after unrecorded edits.
