---
id: agent-facing-reference-maintenance
applies_when:
  - an agent creates, changes, or removes a capability exposed through agent tools, commands, skills, or workflows
  - an agent authors, migrates, syncs, or validates Markdown runtime rules under rules/ or rules/index.yaml across toolkit, global, or project stores
  - an agent authors or changes a capability-discovery rule, companion skill, or other agent usage instructions
  - an agent creates or updates contributor AGENTS.md guidance for a project with agent-facing capabilities
enforcement: mandatory
load: conditional
requires: []
---

# Maintain Agent-Facing References

## Purpose

Keep ordinary agent usage and runtime rules discoverable, single-owned, and accurate as capabilities change, without implementation archaeology or extra workflow machinery.

## Must

- Keep a compact reference map in the source project's contributor `AGENTS.md` (agent-facing entry points, paths for rules, skills, contracts, and setup/installation guidance, plus reconciliation guidance) without replacing managed workspace discovery.
- Keep awareness and source pointers in `AGENTS.md`, conditional policy in indexed rules, procedures and self-checks in skills, and structural mechanics in scripts/schemas. Reuse existing references; do not duplicate normative prose across layers.
- For each capability change, update only the affected mapped references in the same scoped work, including removed or renamed references. Describe supported behavior and real limitations without inferring cross-repository, installed-package, or client-refresh authority.
- For any unprompted or requested runtime rule creation, edit, migration, or validation, follow `skills/wb-create-rule/SKILL.md` and `references/wb-create-rule-validation.yaml`, migrate legacy `must`/`should` stores with `wb.py migrate-rules`, sync indexes with `wb.py create-rules`, and verify structure with `wb.py validate-rules`.
- Resolve rule-store scope before rule work: `toolkit` (`$work_bundle_root/rules/`), `global` (`$work_bundle_config_root/rules/`), `project` (`$workspace_root/.work-bundle/rules/` at the containing workspace, never a member root), or explicit-root checkout mode for an authorized toolkit-source checkout. Keep area directories (`work-bundle/`, `keep-summarizing/`, `orchestration/`) separate from store scope, never pass scope subdirectories to `create-rules`/`validate-rules`, and never create `.mdc` files or a `global/` area directory.
- Apply the Trigger Clarity Principle to rule `applies_when` and prose: name observable user- or workflow-visible signals before rule-lookup, selection, applicability, or application language. Agents judge semantic trigger quality; scripts validate structure only.

## Must Not

- Copy complete procedures into `AGENTS.md`, duplicate the same policy across rules and skills, or register documentation-only notes as enforceable rules.
- Add downstream synchronization receipts, acceptance-invalidation digests, reference ledgers, filesystem policing, or scripts that judge semantic completeness or `applies_when` meaning (derived per-rule freshness `checksum` values in `rules/index.yaml` are informational freshness signals only).
- Edit, migrate, or index an unrelated installed toolkit store from an application workspace, or silently repair another owner's source.
- Use vague-only `applies_when` phrasing (`when needed`, `when relevant`, `before rule selection`) without observable signals.
