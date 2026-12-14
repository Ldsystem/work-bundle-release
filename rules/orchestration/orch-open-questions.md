---
id: orch-open-questions
applies_when:
  - a specification is created or repaired
  - an implementation plan is created from a specification
enforcement: mandatory
load: conditional
requires: []
---

# Material Uncertainty

## Purpose

Expose unresolved scope decisions before dependent planning without making labels or optional tracking into gates.

## Must

- Keep Open Questions in `specification-v4` (`business_flow`/`implementation_flow` node-local `questions` for node-scoped decisions, root `context.questions` strictly for global cross-cutting decisions) or `outline-specification-v4` (`open_questions`): record each material question's ID, source/scope, blocking impact, needed resolution and useful options, or an explicit none statement.
- For surfaced options in node-local `questions[].advised_options`, root `context.questions[].advised_options`, and outline `open_questions[].advised_options`, use closed typed objects (`label`, `tendency`, `summary`, optional `id`, `tradeoffs`, `recommended`; see `orch.py guide write-spec` / `orch.py guide write-outline`) and classify `tendency` (legacy string options stay valid):
  - `fundamental`: permanently resolves the root cause or contract with no deferred workaround.
  - `incremental-compromise`: bounds immediate risk or scope while leaving explicit follow-up debt.
  - `transitional-compromise`: introduces a temporary bridge or adapter to retire after migration.
  - `conservative-deferral`: postpones an unsettled area outside this slice to avoid premature commitment.
  - `convenience-tradeoff`: favors immediate speed or ergonomics at ongoing structural or maintenance cost.
- State what each option permanently resolves versus what debt or tradeoff remains.
- Retain resolved questions (node-local or root `context.questions`) with `status: resolved`, a concise `resolution`, and optional `decision_id` rather than deleting them.
- Assess relevant knowledge, contrary evidence and active defect reports against actual user purpose and accepted scope. Include material findings as source context or questions; classification, polarity and registry status alone do not establish a blocker.
- Block only work that depends on an unresolved decision affecting correctness, scope, interface, safety or capable qualification. Continue independent settled work; non-material uncertainty need not be resolved.
- Before dependent planning, inspect the current specification and resolve its blocking questions through user direction or applicable accepted evidence/authority, then repair it in place. Ask the user only when that decision cannot be resolved within existing authority.
- Keep specification questions distinct from optional agendas/sprints and supported legacy watch context. Tracking requires its own requested intent.

## Must Not

- Hide blocking uncertainty in assumptions, silently choose an unresolved alternative, downgrade a genuine blocker or convert unsettled evidence into requirements.
- Present a compromise, deferral, or convenience tradeoff as a fundamental fix, or omit remaining debt and tradeoffs on surfaced options.
- Automatically block a specification because an active defect, draft note or opposing view exists, or require agenda capture before planning.

## Validation

Check visible material uncertainty, evidence-backed blocking impact and resolution before its dependent tasks become executable. Preserve unrelated valid work.

## On Violation

Stop only the dependent work, expose the missing decision and resolve it at its owner before continuation.
