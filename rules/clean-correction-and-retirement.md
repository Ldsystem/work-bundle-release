---
id: clean-correction-and-retirement
applies_when:
  - a user requests correction of unintended content or retirement of a capability
  - an agent discovers accidental, unnecessary or out-of-scope content in work it owns
  - an agent replaces or retires code, instructions, configuration or another supported surface
enforcement: must
load: conditional
requires: []
---

# Clean Correction and Retirement

## Purpose

Make the repository express the intended current product, without preserving discarded mistakes or retired capabilities as explanatory residue.

## Must

- Correct the first owning layer within authorized scope. Remove dependent code, instructions, examples, tests and metadata whose only purpose was the discarded behavior; preserve independently useful behavior and capable tests.
- Describe enduring requirements positively in domain language. The current product must be understandable without knowing the correction or retirement history.
- Keep an explanation in product files only for a lasting non-obvious constraint, required compatibility, safety/legal obligation or expressly requested audit trail.
- Report material effects to the user outside the corrected product. Record a durable decision in the knowledge base only when it is necessary for future choices, within authorized persistence and the existing knowledge lifecycle; do not copy transient logs or add a mandatory note for every change.
- Preserve required historical records through their existing archive owner. Product cleanup does not authorize deleting orchestration history, rewriting Git history or discarding unrelated work.

## Must Not

- Add removal logs, historical inventories, tombstone tests, negative examples or comments whose only purpose is to prove that discarded content once existed or is now absent.
- Keep dead branches, aliases, compatibility shims or migration machinery without a current accepted consumer or requirement.
- Turn a retired capability's absence into a feature, prominent label or additional verification gate.
- Conceal material consequences where release, migration, security, legal or user-authorized audit requirements genuinely require disclosure.

## Validation

- Assess current behavior, references and necessary compatibility against accepted purpose; retain only independently justified content.
- Confirm remaining explanations serve a lasting requirement, and any knowledge write captures a useful decision rather than a removal checklist.
- Use the existing capable checks for affected behavior; do not create a ceremony to demonstrate absence.

## On Violation

Remove the residue at its owner, restate lasting constraints directly, and recheck only affected behavior while preserving required history and unrelated valid work.
