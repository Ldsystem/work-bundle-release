---
id: orch-open-questions
applies_when:
  - a specification is created or repaired
  - an implementation plan is created from a specification
enforcement: must
load: conditional
requires: []
---

# Material Uncertainty

## Purpose

Expose unresolved scope decisions before dependent planning without making labels or optional tracking into gates.

## Must

- Keep Open Questions in the specification: record each material question's ID, source/scope, blocking impact, needed resolution and useful options, or an explicit none statement.
- When an open question is resolved, retain it in `context.questions` with `status: resolved`, a concise `resolution` summary, and optional `decision_id` linking to the settled decision rather than deleting it.
- Assess relevant knowledge, contrary evidence and active defect reports against actual user purpose and accepted scope. Include material findings as source context or questions; classification, polarity and registry status alone do not establish a blocker.
- Block only work that depends on an unresolved decision affecting correctness, scope, interface, safety or capable qualification. Continue independent settled work; non-material uncertainty need not be resolved.
- Before dependent planning, inspect the current specification and resolve its blocking questions through user direction or applicable accepted evidence/authority, then repair it in place. Ask the user only when that decision cannot be resolved within existing authority.
- Keep specification questions distinct from optional agendas/sprints and supported legacy watch context. Tracking requires its own requested intent.

## Must Not

- Hide blocking uncertainty in assumptions, silently choose an unresolved alternative, downgrade a genuine blocker or convert unsettled evidence into requirements.
- Automatically block a specification because an active defect, draft note or opposing view exists, or require agenda capture before planning.

## Validation

Check visible material uncertainty, evidence-backed blocking impact and resolution before its dependent tasks become executable. Preserve unrelated valid work.

## On Violation

Stop only the dependent work, expose the missing decision and resolve it at its owner before continuation.
