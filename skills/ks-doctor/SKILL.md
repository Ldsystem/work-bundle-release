---
name: ks-doctor
description: 'Run read-only keep-summarizing boundary diagnostics or explicitly selected knowledge-store diagnostics, including legacy identity-reference migration findings.'
---

# ks-doctor

Run read-only keep-summarizing skill/rule boundary diagnostics or explicitly selected knowledge-store diagnostics. Never mutate, repair, rewrite, delete, archive, or generate artifacts.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; reference contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v2.md`. Run `ks.py guide doctor` for exact CLI flags.

## Knowledge-Store Diagnosis (when explicitly selected)

Run `"$work_bundle_root/scripts/ks.py" doctor --project <slug> --workspace-root <workspace-root>`.
- Native `migration-required` findings mean identity references are not yet migrated—not that note meaning, workflow, or GUI reading is rejected.
- Report other failures by their actual code: missing/invalid bound catalog data must not be silently replaced by a default or misreported as reference migration. Genuine file paths and absent historical versions alone are not migration findings.
- Report the affected note/evidence entry and optional `migrate-references` command; never apply migration without separate authorized repair intent. Perspective relocation recommendations remain separate from identity-reference conversion.

## Boundary Audit Scope

Audit read-only across:
- `skills/ks-*/SKILL.md`
- `rules/keep-summarizing/*.md`
- `references/assets/keep-summarizing/workflow.md`
- `tests/test_keep_summarizing_skill_rule_boundary.py`
- `bin/work-bundle-skill validate` output when available

Do not inspect `.work-bundle/knowledge/` note bodies or unrelated project files unless the user explicitly expands diagnosis scope.

## Consistency Checks

Verify:
1. Every `ks-*` skill in `workflow.md` has a matching `skills/ks-*/SKILL.md` whose front-matter `name` matches its directory name.
2. All `Runtime Rules` paths exist on disk and align with workflow citations.
3. Central `AGENTS.md` discovery/reuse and accepted-worker obligations are referenced without duplicating a local loading algorithm or rule-owned policy.
4. Activated skill links under the shared agent skill root resolve to this toolkit when applicable.

## Output

```text
Doctor result: passed|issues-found|blocked
Keep-summarizing consistency:
- <passed or issue summary>
Recommended repairs:
- <concrete repair action or none>
Files changed: none
```

Confirm diagnostics stayed read-only and no files changed; mechanical findings do not establish semantic trigger coverage.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
