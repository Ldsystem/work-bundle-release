---
name: ks-maintain-indexes
description: 'Rebuild derived knowledge indexes after canonical changes or on an explicit stale, missing, or deleted projection recovery request. A successful mutation rebuild needs no duplicate run.'
---

# ks-maintain-indexes

Regenerate derived keep-summarizing indexes from canonical curated Markdown when projection recovery is needed or explicitly requested.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`. Run `ks.py guide knowledge-maintenance` or `ks.py guide index` for exact CLI flags.

## Use / Do Not Use

- **Use when**: a mutation reported `projection_status: stale`, or the user explicitly requests rebuilding stale/missing/deleted indexes.
- **Do not use when**: a mutation command already reported `projection_status: rebuilt` and no regeneration was requested.

## Workflow

1. Inspect any prior mutation outcome first (`canonical_status: replaced` with `projection_status: stale` preserves valid Markdown and supplies a `rebuild_command`).
2. Run the returned rebuild command, or `"$work_bundle_root/scripts/ks.py" index` / `index-open-questions` with `--project <slug> --workspace-root <workspace-root>`.
3. Report commands run, derived index status (document registry, chunk registry, SQLite FTS, vector status `rebuilt|unavailable|skipped|failed`, embedding manifest/chunk hashes, open-question registry), and any mechanical issues (duplicates, broken links, missing metadata, vector unavailability, failed rebuilds) before claiming completion.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
