---
name: ks-guard-scope
description: 'Check managed knowledge write, index-export, or knowledge-repository Git scope and sensitivity before the declared operation. Excludes source-repository Git work.'
---

# ks-guard-scope

Enforce managed knowledge write scope, sensitivity metadata, embedding exclusions, and knowledge-repository Git boundaries before any knowledge write, index export, or Git operation.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement guide: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`. Run `ks.py guide knowledge-maintenance` for diagnostic/scope commands.

## Preflight Checks

When registry data is used, resolve `project_registry` from `~/.work-bundle/bootstrap.yaml` and treat it as local runtime state, not durable knowledge. Apply `ks-persistence-and-scope` across every check below; stop on any failure:

| Check | Pass | Fail |
| --- | --- | --- |
| Knowledge root | Resolves to `.work-bundle/knowledge/` or explicitly selected external legacy root for migration/read-only intake | Unresolved or invalid root |
| Target path scope | Inside selected knowledge repo; never creates Markdown at knowledge root | Under `.work-bundle/orchestration/`, outside knowledge repo, or at knowledge root |
| Note path | True leaf in effective workspace catalog under `notes/<full-leaf-path>/` (permitted unrelated historical updates keep existing fields) | Branch, missing leaf, wrong path, or invalid bound catalog |
| Legacy watchpoints | Existing records retain read / explicit native-transfer roles only | Ordinary watchpoint creation, update, or resolution |
| Git scope | Actual repository, knowledge paths, and requested effect are authorized | Unrelated paths or unauthorized effect (including shared control-plane repo) |
| Metadata & sensitivity | Valid `visibility`/`sensitivity`; passes sensitivity, persistence-gate, and off-switch checks | Missing metadata, excluded material, or blocked by gate/off-switch |
| Embedding export | Blocked statuses and sensitivities excluded | Blocked content would be exported |
| Reader-facing docs | Redirect to `orch-create-document` (inheriting source sensitivity) | — |

## Return

Pass/fail per check, blocking issues, and required user action.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
