# Outline Specification v2

Extends [Outline specification v1](outline-specification-v1.md) with per-stage `execution_path` (`null` | `lightweight` | `full`) while preserving v1 reads and producers unchanged. Controllers select each stage's path from settled scope and coordination needs; roadmaps carry no future execution authority or cross-stage DAG.

Run `orch.py guide write-outline`, `orch.py guide settle-lightweight-stage`, or `orch.py guide specifications-and-outlines` for exact CLI flags and `outline-specification-v2` schema AST.

## Path Selection & Mixed Stage Settlement

- Adopt explicitly via `write-outline --schema-version 2` (in-place upgrade preserves accepted full associations). Proposed rows may leave `execution_path: null` and reserve absent child spec IDs; selected/accepted rows require an explicit path and existing canonical child spec.
- **Full stages**: keep ordinary full planning, review, settlement (`{plan_id, final_review: {id, sha256}}`), and finalization unchanged.
- **Lightweight stages**: execute via one retained canonical `task-plan-v3` carrying qualified stage context, without full result/review records or a Git-clean gate. Settle via `orch.py settle-lightweight-stage` supplying `{outcome: accepted|stopped, reason, closure}` (accepted requires safe `delivery`; stopped requires `reason` and may use `delivery: null`). Writes only the target row and lifecycle date, preserving unrelated rows and outline qualification; exact unchanged retries report unchanged without product replay.
- **Amendments & escalation**: reopen materially changed completion claims as `selected`/closure `null` and repair in place while preserving unaffected acceptance. Lightweight stages may escalate to `full` after scope settles (retaining observations without fabricating task acceptance); an active full execution owner blocks switching to `lightweight`.
- **`finalize-outline`**: archives ordinary specs, full descendants, canonical task-plans bound to those specs, and inline light facts without replaying old evidence or adding a group review.
