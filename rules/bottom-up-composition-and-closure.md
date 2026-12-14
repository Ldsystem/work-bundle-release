---
id: bottom-up-composition-and-closure
applies_when:
  - an agent implements, integrates, or refactors code across modules, components, or contracts in orchestrated, lightweight, or standalone work
  - an agent executes an orchestration phase, task, or lightweight task plan against carried contracts and boundaries
  - an agent verifies bottom-up composition, multi-component integration, or whole-scope closure before claiming completion
enforcement: mandatory
load: conditional
requires: []
---

# Bottom-Up Composition and Whole-Scope Closure

## Purpose

Compose and verify changes bottom-up across real boundaries against frozen contracts, closing whole-scope outcomes proportionately across direct, lightweight, and full work.

## Must

- Ground edits in verified as-is patterns and respect frozen module/cross-stage contracts instead of bending boundaries or shipping unlabelled stubs.
- Stop local workarounds when runtime evidence exposes a contract defect; report failing evidence, affected consumers, and tradeoffs for bounded reconciliation first.
- Verify bottom-up as slices land and at assembly: unit invariants first, cross-module contract integration second, and end-to-end runtime flows across real boundaries third.
- In full orchestration, use `implementation_flow` (`outputs[]`, `inputs[].from`) as the bottom-up composition carrier for wave slicing, compiled briefs, and pinned handoffs, closing integrated review against `business_flow` targets and gaps; reconcile settled cross-stage `CTR-*` changes to `outline-specification-v4` when grouped.
- Keep universal bottom-up verification proportionate in direct and lightweight work without requiring compiled briefs, wave scheduling, or multi-stage outline machinery (`orch-design-architecture`).
- Close whole-scope coverage: account for every requested top-level outcome as delivered, backed by a contracted seam, or explicitly deferred by user authorization.

## Must Not

- Impose full compiled-brief or wave mechanics on direct or lightweight work.
- Defer integration checks until isolated components finish, or treat unit passes, mocks, or schema validity as end-to-end proof.
- Silently bend frozen contracts, hide stubs behind local fixtures, or claim completion with unverified outcomes.
