---
name: wb-create-rule
description: 'Create, edit, migrate, or validate Markdown runtime rules in a selected toolkit-source, global-user, or workspace-project store using the index-first contract.'
---

# wb-create-rule

Primary agent authority for creating, editing, migrating, or validating Markdown runtime rules.

Run `wb.py guide rules-and-audit` (or `wb.py guide create-rules` / `validate-rules`) for exact CLI flags. Mechanical catalogs live in `references/wb-create-rule-validation.yaml`.

## Authority & Rule Store Scopes

Toolkit-source contributions first follow the selected checkout's contributor `AGENTS.md` repository protection; verify registered repository identity and authorization before mutating toolkit source (path equality alone is not permission). Authority is limited to this skill, the selected rule store, `references/wb-create-rule-validation.yaml`, and `scripts/wb.py`:

| Scope | Rules root | Use |
| --- | --- | --- |
| `toolkit` | `$work_bundle_root/rules/` (or verified toolkit-source checkout `rules/`) | Built-in WorkBundle rules |
| `global` | `$work_bundle_config_root/rules/` | User global rules |
| `project` | `$workspace_root/.work-bundle/rules/` | Workspace project-scope rules (never a member root) |
| `explicit` | user-supplied `<rules-root>` | Direct-root compatibility |

## Layout & Contract

Place scoped rules by ID prefix (`wb-` → `work-bundle/`, `ks-` → `keep-summarizing/`, `orch-` → `orchestration/`) and cross-cutting rules directly under `<rules-root>/` (never create a `global/` area directory). Never pass area subdirectories to `create-rules` or `validate-rules`.

- **Required front matter**: `id`, `applies_when` (non-empty list of concrete conditions), `enforcement` (`must` | `should`), `load` (`always` | `conditional` | `manual`), `requires` (`[]` or list of rule IDs). Drop legacy fields (`scope`, `type`, `blocks`, `severity`, `status`, `source_authority`).
- **Required body sections**: `# <Title>`, `## Purpose`, `## Must`, `## Must Not`. (`## Validation` and `## On Violation` are optional when non-additive.)
- Keep each rule concise (target `<= 450W`, hard limit `< 500` lines), one enforceable contract per file, and no `.mdc` files or documentation-only notes. Prefer `load: conditional`.
- `enforcement: must` blocks on violation; `enforcement: should` requires explicitly reporting material deviations.
- Every rule must be registered in its store's `index.yaml` with metadata mirroring front matter.

## Workflow

1. Resolve rule-store scope and verify authorization (including toolkit-source protection when `toolkit`).
2. Author or migrate the rule Markdown at the canonical scoped/root path. For legacy YAML migration, map `applies_when`/`enable_when`, `enforcement`/`severity`, `required_behavior` → `## Must`, `prohibited_behavior` → `## Must Not`, drop legacy front matter, and remove the `.yaml` after verification.
3. **Agent semantic validation (`applies_when` & Trigger Clarity)**: scripts check mechanics only; agents own semantic trigger quality. Reject vague tokens (`when relevant`, `if needed`, `as appropriate`, `when applicable`, `for general use`) and circular triggers (`before rule selection`, `when selecting rules`). Every `applies_when` entry must name a concrete user-visible or workflow-visible signal before any rule lookup/application prose.
4. Sync the store index with `wb.py create-rules` and verify mechanics with `wb.py validate-rules` (use `--scope <toolkit|global|project>` or explicit `<rules-root>`).

## Promotion & Graduation

Promote a `project` rule to `global` (or an explicitly authorized `toolkit` checkout) only when proven reusable beyond one workspace: strip project-specific paths or assumptions, keep one canonical owner (remove the lower-scope duplicate because duplicate rule IDs across enabled scopes block rule loading), and run `wb.py create-rules` + `wb.py validate-rules` on both source and destination stores.

## Runtime Rules

- `agent-facing-reference-maintenance`: `rules/agent-facing-reference-maintenance.md`
- `wb-project-context-preflight`: `rules/work-bundle/wb-project-context-preflight.md`
- `rule-work-bundle-security-exclusion`: `rules/security-exclusion.md` (when touching credential surfaces)

## Self-check

- [ ] Smallest enforceable contract at canonical path with no prohibited legacy fields, mirror-rule duplication, or `.mdc` files.
- [ ] Every `applies_when` condition starts from an observable signal (no vague or circular triggers).
- [ ] `index.yaml` mirrors front matter and `wb.py validate-rules` passed on the canonical rules root (and both stores after any promotion).
