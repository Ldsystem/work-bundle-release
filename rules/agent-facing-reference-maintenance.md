---
id: agent-facing-reference-maintenance
applies_when:
  - an agent creates, changes or removes a capability exposed through agent tools, commands, skills or workflows
  - an agent authors or changes a capability-discovery rule, companion skill or other agent usage instructions
  - an agent creates or updates contributor AGENTS.md guidance for a project with agent-facing capabilities
enforcement: must
load: conditional
requires: []
---

# Maintain Agent-Facing References

## Purpose

Keep ordinary agent usage discoverable and accurate as functionality changes, without requiring implementation archaeology or additional workflow machinery.

## Must

- Keep a compact reference map in the source project's contributor `AGENTS.md`: identify its existing agent-facing entry points and the source paths for applicable rules, skills, contracts and setup/installation guidance. Include the instruction to reconcile affected references when functionality changes. Preserve other project instructions; do not replace the managed workspace discovery entry.
- For each change, assess which mapped references are affected by the accepted capability, triggers, exclusions, tool/command inputs and outputs, permissions, lifecycle or installation behavior. Update only those affected references in the same scoped work, including removed or renamed references. Rule and skill creators apply this to the behavior their instructions expose.
- Keep awareness and source pointers in `AGENTS.md`, conditional policy in rules, and usage procedures and self-checks in skills. Reuse existing references; a capability does not require a new rule, skill or catalog merely to satisfy this policy.
- Describe supported behavior and actual limitations. Tool discovery establishes current callable names and schemas; source edits or documentation do not prove that an installed package or connected client has been refreshed.
- Keep source guidance with its owning project. Route an affected reference in another repository to its owner and report any unresolved discrepancy; do not infer cross-repository or global installation authority from reference maintenance.
- Use existing structural owners for affected indexes and package placement. Agents judge reference completeness and meaning; scripts check declared structure and perform authorized mechanical effects.

## Must Not

- Require every edit to rewrite all guidance, enumerate unrelated references, create a new reference ledger, or repeat unaffected product checks.
- Copy complete procedures into `AGENTS.md` or duplicate the same policy across rules and skills.
- Add synchronization receipts, digests, filesystem policing, new acceptance gates or scripts that infer semantic guidance completeness.
- Treat guidance visibility as tool availability, authentication, action permission or product acceptance; silently repair another owner's source or an installed customization.

## Validation

- Assess a concrete capability change against its local reference map: agents can discover the intended operation, required rights and current outcome without reading implementation code for ordinary use.
- Check positive purpose triggers, adjacent exclusions, exact reference paths and any changed examples. Unchanged supported behavior needs no cosmetic guidance edit or extra test.
- Report source changes and any authorized installation effects separately; disclose known stale installed guidance or unavailable client tools without inventing success.

## On Violation

Repair the affected guidance or route it to its owner before claiming that the changed agent-facing capability is documented. Preserve valid implementation progress and unaffected observations; add no recovery ceremony.
