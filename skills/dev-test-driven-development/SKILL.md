---
name: dev-test-driven-development
description: Implement a behavior change through a useful regression that can independently distinguish the missing behavior. Excludes prose, setup corrections, and changes without a meaningful failing oracle.
---

# Test-Driven Development

Choose this method for a named behavior with an independently capable regression oracle, not merely because executable files changed. Prefer an existing useful regression. Configuration, generated/prose work, and behavior-preserving refactors may use direct checks or characterization instead.

## Environment Selection

For repositories declaring `remote_execution` (`mode: required | preferred`), run RED/GREEN cycles on the environment(s) selected by the task plan (`interfaces.external_targets` `remote.<repository_id>.<env>`, or local-only when platform-agnostic unit checks suffice) rather than running every test on every declared host. When testing remotely, keep all edits in the local checkout, run regressions through `scripts/remote.py` (`exec` / `run-script`), record the verified `candidate_digest`, and run `scripts/remote.py finalize` before completion.

## Cycle

1. **GROUND** — reconcile accepted purpose, current evidence, authority, expected delta, and scope.
2. **RED / verify RED** — run the smallest useful regression and establish that it fails for the intended behavior, not setup, syntax, or unrelated breakage.
3. **GREEN / verify GREEN** — make the smallest owning change and rerun that regression.
4. **REFACTOR** — simplify within scope, then run the essential affected checks under `verification-evidence-before-claim`.

An unexpected RED pass calls for checking the oracle or limiting the claim, not manufacturing failure. For an intermittent fault without a discriminating reproduction, use grounded diagnosis and the necessary real-workflow observation; compatibility passes alone cannot prove the fault fixed. Do not weaken an accepted assertion to obtain GREEN.

## Self-check

- [ ] The regression can fail independently of the implementation's assumptions.
- [ ] Observed RED and GREEN concern the intended behavior.
- [ ] Validation stopped at the accepted scope with uncertainty reported honestly.
