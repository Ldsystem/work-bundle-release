---
id: verification-evidence-before-claim
applies_when:
  - an agent selects, runs, or repeats tests, diagnostics, or completion checks for a WorkBundle-guided task
  - an agent is about to state that code, a task, a workflow, a review, an archive, or a knowledge update is complete, fixed, passing, clean, validated, or resolved
  - an agent settles or materially changes a design decision, architectural boundary, or reusable project constraint during WorkBundle-guided work
enforcement: mandatory
load: always
requires: []
---

# Bounded Verification and Claims

## Purpose

Obtain enough independent evidence for the accepted outcome, then stop. Agents judge meaning; scripts report determinate facts.

## Must

- Name essential checks, optional diagnostics, and stopping conditions from the task's accepted scope, validation, and completion criteria before running checks; never relabel essential product or safety obligations as optional.
- Choose the lightest oracle capable of independently exposing the relevant failure (counting build, startup, diagnosis, and cleanup cost). Run optional checks only for a concrete uncovered risk or explicit user request.
- Repair setup or isolation failures at their harness owner within authorized scope and rerun the affected observation; harness failure proves nothing about the product. Reassess the affected claim if an oracle changed or an earlier pass was false, preserving unrelated valid evidence.
- Reuse observations while their claim-relevant source, oracle, assumptions, and freshness bindings remain current (coordination-file or lifecycle-label edits alone do not justify replay). Report actual identity mismatches without silently rebinding stale review or acceptance.
- Keep pre-execution scope, credential, process-ownership, and effect checks; reassess before acting on new targets, unapproved effects, or uncertain live resources.
- Stop once essential checks support the scoped outcome, material defects are resolved, and required advice is assessed. State only supported claims and remaining limits (a unit pass does not prove an unobserved installed workflow).
- At completion of direct, lightweight, or full work, assess under `ks-persistence-and-scope` whether the accepted outcome introduced or changed a durable decision, architectural boundary, constraint, or reusable conclusion. Record one brief knowledge disposition in the completion response or workflow record; for qualifying conclusions, reconcile or create one atomic note via the `ks-*` owner within approved scope (`none` needs no separate artifact or gate).

## Must Not

- Add duplicate tests, self-validating oracles, proof receipts, or checksum chains that cannot independently detect the claimed failure.
- Expand verification for polish or unspecified confidence, force a new plan/review for routine in-scope fixture repair, or manufacture a causal RED.
- Bypass safety, claim completion without a capable observation, or let tests, schemas, indexes, reviewer advice, or supporting-state defects decide product acceptance.
- Omit durable knowledge solely because work was direct, or require a separate ADR, retrospective, plan, review, or note for every routine change.
