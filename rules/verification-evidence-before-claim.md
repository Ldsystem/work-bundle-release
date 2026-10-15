---
id: verification-evidence-before-claim
applies_when:
  - an agent selects, runs, or repeats tests, diagnostics, or completion checks for a WorkBundle-guided task
  - an agent is about to state that code, a task, a workflow, a review, an archive, or a knowledge update is complete, fixed, passing, clean, validated, or resolved
  - an agent settles or materially changes a design decision, architectural boundary or reusable project constraint during WorkBundle-guided work
enforcement: must
load: conditional
requires: []
---

# Bounded Verification and Claims

## Purpose

Obtain enough independent evidence for the accepted outcome, then stop. Agents judge meaning; scripts report determinate facts.

## Must

- Use the accepted task's existing scope, validation, and completion criteria to name essential checks, optional diagnostics, and stopping conditions before running checks. Essential product and safety obligations cannot be relabeled optional.
- Choose the lightest oracle capable of independently exposing the relevant failure. Include preparation, build/signing, startup, diagnosis, and cleanup in its cost. Run optional checks only for a concrete uncovered risk or explicit user request.
- Repair a setup or isolation failure at its harness owner within authorized scope and rerun the affected observation. It proves nothing about the product. If the oracle changed or an earlier pass was false, reassess the affected claim; preserve unrelated valid evidence.
- Reuse observations while their claim-relevant source, oracle, execution assumptions, and required freshness bindings remain current. Coordination-file or lifecycle-label changes alone do not justify replay. Report actual identity mismatches; do not silently rebind stale review or acceptance.
- Keep necessary pre-execution scope, credential, process-ownership, and effect checks. New targets, unapproved effects, or uncertain live resources require reassessment before acting, not an ordinary retry.
- Stop when essential checks support the scoped outcome, relevant material defects are resolved, and required advice has been assessed. State only supported claims and remaining limits; a unit pass does not prove an unobserved installed workflow.
- At completion of direct, lightweight or full work, assess whether the accepted outcome introduced or changed an important decision, architectural boundary, stable constraint or reusable conclusion that affects future work. Apply `ks-structural-value`; routine changes without durable value need no note.
- Record one brief knowledge disposition in the existing completion response or workflow record. For a qualifying conclusion, reconcile its existing canonical note or create one atomic note through the `ks-*` owner within approved scope; approved workflow follow-up needs no repeated permission question. Agents decide significance, content and authority; scripts own declared validation, persistence, relationships and indexes. A `none` disposition needs no separate artifact; knowledge bookkeeping is neither a product verdict nor a per-iteration gate.

## Must Not

- Add duplicate tests, self-validating oracles, proof receipts, or checksum chains that cannot independently detect the claimed failure. Necessary identity and transport-integrity checks remain mechanics, not semantic proof.
- Expand verification for polish or unspecified confidence, force a new plan/review for routine in-scope fixture repair, or manufacture a causal RED.
- Bypass safety, claim completion without a capable observation, or let tests, schemas, indexes, reviewer advice, or supporting-state defects decide product acceptance.
- Omit durable knowledge solely because work was direct, or require a separate ADR, retrospective document, plan, review or note for every change. Preserve useful accepted decisions, not raw logs or transient mistakes.

## Validation

Confirm the checks and claims match accepted obligations; required identity/safety is intact; unaffected valid work is preserved; optional verification stopped at the defined boundary.

## On Violation

Withdraw the unsupported claim or unnecessary check, repair its first owner within scope, and report any unresolved product or authority limit.
