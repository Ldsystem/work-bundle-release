---
name: ks-doctor
description: 'Run read-only keep-summarizing boundary or knowledge-store diagnostics (index freshness and legacy reference findings), or run explicitly requested derived-index recovery via ks.py index.'
---

# ks-doctor

Run read-only keep-summarizing skill/rule boundary diagnostics or explicitly selected knowledge-store diagnostics, and handle explicitly requested derived-index recovery (`ks.py index` / `index-open-questions`). Diagnostics stay strictly read-only: never mutate canonical notes, rewrite files, or auto-repair during diagnosis.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; reference contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v3.md`. Run `ks.py guide doctor` or `ks.py guide index` for exact CLI flags.

## Knowledge-Store Diagnosis (read-only, when explicitly selected)

Run `"$work_bundle_root/scripts/ks.py" doctor --workspace-root <workspace-root>` (add `--project <slug>` only outside workspace metadata).
- Index freshness findings come from shared `inspect_index_freshness` (missing/stale notes or language/model/tokenizer mismatch against `knowledge_meta` and `embedding-manifest.json`); recommend `ks.py index` without running it unless recovery was explicitly requested.
- Native `migration-required` findings mean legacy identity references are not yet converted—not that note meaning, workflow, or GUI reading is rejected.
- Report other failures by actual code: missing/invalid bound catalog data must not be silently replaced or misreported as reference migration. Genuine file paths and absent historical versions alone are not migration findings.
- Report affected note/evidence entries and optional `ks.py migrate-references` (`--note` / `--notes` / `--all`, optional `--allow-partial` only when explicitly chosen); never apply migration without separate authorized repair intent. Perspective relocations stay separate from reference conversion.

## Derived Index Recovery (when explicitly requested)

Run only when a prior mutation reported `projection_status: stale` or the user explicitly requests rebuilding stale/missing/deleted derived indexes—never repeat a rebuild after a mutation already reported `projection_status: rebuilt`.
1. Inspect any prior mutation outcome first (`canonical_status: replaced` with `projection_status: stale` preserves valid Markdown and supplies a `rebuild_command`).
2. Run the returned rebuild command, or `"$work_bundle_root/scripts/ks.py" index` / `index-open-questions` with `--workspace-root <workspace-root>`. Never modify canonical notes.
3. Report commands run, SQLite FTS, chunk registry, vector status (`rebuilt` | `unavailable` | `skipped` | `failed`), embedding manifest/chunk hashes, open-question registry, and any mechanical issues before claiming completion.

## Boundary Audit Scope (read-only)

Audit across `skills/ks-*/SKILL.md` (the 4 canonical skills: `ks-what-is-helpful`, `ks-write-knowledge`, `ks-breakdown-design`, `ks-doctor`), `rules/keep-summarizing/*.md`, `references/assets/keep-summarizing/workflow.md`, `tests/test_keep_summarizing_skill_rule_boundary.py`, and `bin/work-bundle-skill validate`. Do not inspect `.work-bundle/knowledge/` note bodies unless explicitly requested.

Verify: every `ks-*` skill in `workflow.md` matches a `skills/ks-*/SKILL.md` whose front-matter `name` matches its folder; all `Runtime Rules` paths exist and align with workflow citations; central `AGENTS.md` discovery/reuse is referenced without duplicating rule policy; activated skill links resolve to this toolkit when applicable.

## Output

```text
Doctor result: passed|issues-found|blocked
Keep-summarizing consistency:
- <passed or issue summary>
Recommended repairs:
- <concrete repair action or none>
Files changed: none (or derived index paths when explicit recovery ran)
```

Confirm diagnostics stayed read-only; mechanical findings do not establish semantic trigger coverage.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
