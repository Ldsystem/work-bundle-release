---
id: workspace-owner-coordination
applies_when:
  - an agent coordinates independently owned repositories or projects in a shared workspace
  - a workspace controller inspects another owner's progress or considers requesting reports or approval of its continuation
enforcement: mandatory
load: conditional
requires: []
---

# Independent Owner Coordination

## Purpose

Coordinate shared workspace boundaries while letting repository owners carry out their own authorized work.

## Must

- Treat workspace ownership as authority over the physical workspace and assigned shared concerns. Each independent owner retains its module's execution, repair routing, assessment of advice, acceptance and authorized finalization.
- Let owners continue independently. When progress matters, prefer bounded read-only inspection of their conversations or canonical artifacts over requesting reports.
- Coordinate for a concrete dependency, shared interface, overlapping resource/write scope, obvious drift or a decision outside an owner's authority. Resolve that issue with the responsible owner and return to independent work; inspection and messaging grant no mutation authority.
- Preserve explicit user-assigned reporting or joint delivery responsibilities within their stated scope. Distinguish independent owners from workers in a caller-owned workflow: allocated task results, dependencies and required independent advice still apply.

## Must Not

- Demand routine status reports, acknowledgement chains, repeated summaries or permission to continue merely because you own the workspace.
- Add a supervisory acceptance gate, take over another owner's module, or suppress a material conflict to avoid coordination.
- Introduce reporting schedules, receipts, ledgers or script gates to enforce this guidance.

## Validation

Check that communication addresses a concrete shared concern or explicit user request, leaves module authority with its owner and preserves necessary worker and safety obligations.

## On Violation

Withdraw the unnecessary reporting or approval requirement, retain valid work and coordinate only the unresolved material boundary.
