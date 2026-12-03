---
id: bottom-up-composition-and-closure
applies_when:
  - an agent implements, integrates, or refactors code across modules, components, or contracts in orchestrated, lightweight, or standalone work
  - an agent executes an orchestration phase, task, or lightweight task plan against carried contracts and boundaries
  - an agent verifies multi-component integration or prepares to claim completion on multi-part work
enforcement: must
load: conditional
requires: []
---

# Bottom-Up Composition and Whole-Scope Closure

## Purpose

Respect frozen contracts during execution, prove real integration bottom-up across actual boundaries, and prevent premature local completion claims.

## Must

- Learn existing patterns, conventions, and contracts from verified as-is evidence before modifying code so changes fit the codebase cleanly.
- Strictly respect existing or frozen module and cross-stage contracts during execution rather than silently bending boundaries or shipping stubs and proxies.
- Stop local workarounds when runtime evidence exposes a real contract defect; report concrete failing evidence, affected consumers, and tradeoffs for bounded reconciliation before continuing.
- Verify composition bottom-up as slices land and at full assembly: unit invariants first, cross-module contract integration second, and end-to-end runtime flows across real boundaries third.
- Maintain whole-scope coverage closure: account explicitly for every requested top-level outcome as delivered, backed by a contracted seam, or deferred by user authorization before claiming completion.
- Reconcile settled cross-stage contract or seam changes back to the parent roadmap or specification when applicable.

## Must Not

- Defer integration checks until every isolated component is written, or treat unit passes and schema checks as end-to-end proof.
- Silently bend frozen contracts, bypass invariants, or hide unlabelled stubs behind passing local fixtures.
- Claim whole-feature completion while requested top-level scope remains unallocated or unverified.
- Fabricate integration confidence from mocked happy paths that skip real contract boundaries or error paths.
