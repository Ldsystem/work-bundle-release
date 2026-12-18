---
name: wb-create-rule
description: 'Create, edit, migrate, or validate Markdown runtime rules in a selected toolkit-source, global-user, or workspace-project store using the index-first contract.'
---

# wb-create-rule

Primary agent authority for creating, editing, migrating, or validating Markdown runtime rules.

Run `wb.py guide rules-and-audit` (or `wb.py guide create-rules` / `migrate-rules` / `validate-rules`) for exact CLI flags. Mechanical catalogs live in `references/wb-create-rule-validation.yaml`.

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

- **Required front matter**: `id`, `applies_when` (non-empty concrete conditions), `enforcement` (`mandatory` | `advisory`), `load` (`always` | `conditional` | `manual`), `requires` (`[]` or rule IDs). Drop legacy fields (`scope`, `type`, `blocks`, `severity`, `status`, `source_authority`).
- **Required body sections**: `# <Title>`, `## Purpose`, plus `## Must` / `## Must Not` for `mandatory`, or `## Advisory` / `## Avoid` for `advisory` (never retain `## Must`/`## Must Not` on canonical `advisory`). `## Validation` and `## On Violation` are optional when non-additive.
- Keep each rule concise (`<= 450W`, `< 500` lines), one contract per file, no `.mdc` files or doc-only notes. Prefer `load: conditional` (`load: always` is reserved for universal axioms).
- `mandatory` blocks on violation; `advisory` requires reporting material deviations. Every rule mirrors its front matter in `index.yaml` plus a derived 12-char LF-normalized SHA-256 `checksum` (computed by `wb.py create-rules`; never hand-authored).

## Workflow

1. Resolve rule-store scope and verify authorization (including toolkit-source protection when `toolkit`).
2. Author or migrate the rule Markdown at its canonical path. For legacy YAML, map `applies_when`/`enable_when`, `enforcement`/`severity` (`must` → `mandatory`, `should`/`warning` → `advisory`), `required_behavior` → `## Must`/`## Advisory`, `prohibited_behavior` → `## Must Not`/`## Avoid`, drop legacy fields, and remove the `.yaml`. For legacy `must`/`should` Markdown stores, preview with `wb.py migrate-rules --dry-run` and apply with `--apply` before `create-rules` (which blocks with `WB_RULES_LEGACY_MIGRATION_REQUIRED` on unmigrated stores).
3. **Agent semantic validation (`applies_when` & Trigger Clarity)**: scripts check mechanics only; agents own trigger quality. Reject vague (`when relevant`, `if needed`, `as appropriate`, `when applicable`, `for general use`) or circular (`before rule selection`, `when selecting rules`) triggers; start every entry with an observable user- or workflow-visible signal.
4. Sync `index.yaml` via `wb.py create-rules` (recomputes all rule `checksum` digests from disk) and verify via `wb.py validate-rules` (`--scope <toolkit|global|project>` or `<rules-root>`). Read-only `validate-rules` warns on legacy `must`/`should` rules or missing checksums without mutating files, and fails on `checksum_mismatch`.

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
