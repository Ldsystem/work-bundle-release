---
name: wb-migrate-to-multi-repository
description: Route canonical one-or-many-source workspace creation, explicit historical container upgrade or legacy single-layout conversion, and repository addition through current transactions. The former v3 producer is retired.
---

# Route Multi-Repository Migration

Do not run the former `migrate-to-multi-repository` implementation. The public command returns `WB_TOPOLOGY_MIGRATION_COMMAND_RETIRED` because it produced metadata v3, which is no longer a current format.

Choose the current v4 owner from the user's purpose:

- For a new canonical container with one or several direct source members, use `init-workspace <workspace-root> --mode multi-repository --slug <slug> --repository <id=remote> ...` with dry-run before apply.
- For historical container metadata or explicitly declared legacy single layout (including v4 single), use `migrate-control-plane <workspace-root> --dry-run`, then apply only the exact accepted proposal ID and target authority. Single conversion requires exact `--member-name`, repeated `--source-owned-entry`/`--retained-entry` ownership and affected runtime roots; it relocates the source while retaining the control plane/resources and Git/index/dirty/untracked state. Track conflicts refuse; no automatic untracking or credential access.
- For registry-wide historical migration, use `migrate-registered-projects` with its exact accepted plan ID.
- For adding a repository to an existing current workspace, use the v4 `add-workspace-member` proposal/apply transaction.

Composite/grouped/other invalid layouts are outside this single converter; doctor reports their structure and any canonical replication is separately scoped. Preserve source repositories and unrelated workspace files. Never use the historical Python migration module as a public producer, never publish an intermediate metadata v3 document, and never treat a repository locator as a device binding.

## Self-check

- Did the selected command emit or preserve schema-valid metadata v4 only?
- Was historical input admitted explicitly, with canonical current output and single-only conversion preserving Git/manual state? Did composite/grouped and tracked-resource conflicts refuse without effects?
- Are portable topology and device-local paths still separated and joined by stable IDs?
- Did I avoid staging, committing, deleting, or mutating source state outside the chosen v4 transaction?

## Runtime rules

- `wb-project-context-preflight`
- `wb-project-registry`
- `rule-work-bundle-security-exclusion`
