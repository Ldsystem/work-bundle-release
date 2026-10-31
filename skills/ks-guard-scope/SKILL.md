---
name: ks-guard-scope
description: 'Check managed knowledge write, index-export, or knowledge-repository Git scope and sensitivity before the declared operation. Excludes source-repository Git work.'
---

# ks-guard-scope

## Scope

Enforce knowledge write scope, sensitivity, and safety boundaries.

## Workflow Reference

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from the selected workspace's `.work-bundle/project.yaml` (walk upward from a member cwd). Read `$work_bundle_root/references/assets/keep-summarizing/workflow.md` as the shared workflow authority. All `scripts/`, `rules/`, and `references/` pointers below are toolkit-root paths, never relative to this globally installed skill. Invoke helpers by their resolved toolkit path and pass `--workspace-root <workspace-root>` for workspace knowledge; an explicitly selected historical root retains its existing read/migration role.

## Intent

Enforce project knowledge boundaries, sensitivity metadata, and embedding exclusions.

## Trigger phrases

- check knowledge scope
- sensitivity check
- is this path allowed

## Use when

Before any write, index export, or Git operation in the knowledge repo.

## Workflow

Run preflight checks per **Preflight Constraints (skill-owned)**.

Apply loaded Runtime Rules:

- Knowledge root and path scope: follow `ks-knowledge-boundary`
- Sensitivity and metadata: follow `ks-sensitivity-filter`
- Persistence gates: follow `ks-persistence-gate`
- Off-switches: follow `ks-off-switches`
- Git repository, path scope and effect authorization: follow `ks-git-authority`

Reader-facing documents: redirect to `orch-create-document` and inherit source sensitivity there.

## Return

- pass or fail per check
- blocking issues and required user action

## Runtime Rules

- `ks-knowledge-boundary`: `rules/keep-summarizing/ks-knowledge-boundary.md`
- `ks-persistence-gate`: `rules/keep-summarizing/ks-persistence-gate.md`
- `ks-sensitivity-filter`: `rules/keep-summarizing/ks-sensitivity-filter.md`
- `ks-off-switches`: `rules/keep-summarizing/ks-off-switches.md`
- `ks-git-authority`: `rules/keep-summarizing/ks-git-authority.md`

Central `AGENTS.md` owns indexed rule discovery and exact-context body reuse. Consume carried task-local obligations in an accepted worker packet; these Runtime Rules are procedural pointers, not a separate loading algorithm.

## Preflight Constraints (skill-owned)

### Registry resolution

When registry data is used:

- Read `~/.work-bundle/bootstrap.yaml` and resolve project data through its `project_registry` path.
- Treat registry data as local runtime state, not durable knowledge.

### Embedding-export exclusions

- Exclude blocked statuses and sensitivities from embedding export per loaded `ks-sensitivity-filter` and `ks-persistence-gate` rules.

### Per-check pass/fail matrix

| Check | Pass | Fail |
| --- | --- | --- |
| Knowledge root | Selected project resolves to `.work-bundle/knowledge/` or an explicitly selected external legacy root for migration/read-only intake | Selected root is invalid or unresolved |
| Target path scope | Target path is inside the selected knowledge repo | Target is under `.work-bundle/orchestration/` or outside the selected knowledge repo |
| Note path | Current authoring targets a true leaf in the effective workspace catalog under `notes/<full-leaf-path>/`; permitted unrelated historical updates retain existing fields | Wrong path, branch, missing current leaf, or invalid bound catalog |
| Legacy watchpoints | Existing records retain supported read/explicitly selected native-transfer roles | Ordinary knowledge-watchpoint creation, update or resolution |
| Knowledge root write | — | Write would create Markdown at the knowledge root |
| Git scope | The actual repository, selected knowledge paths and requested effect are authorized under `ks-git-authority` | Unrelated paths or an unauthorized effect, including in a shared control-plane repository |
| Note metadata | Note has `visibility` and `sensitivity` per `ks-sensitivity-filter` | Missing or invalid metadata |
| Sensitivity/content | Passes `ks-sensitivity-filter` | Excluded material would be persisted |
| Persistence gates | Passes `ks-persistence-gate` | Gate blocks the operation |
| Off-switches | Passes `ks-off-switches` | Switch blocks the operation |
| Embedding export | Blocked statuses and sensitivities excluded | Blocked content would be exported |
| Reader-facing docs | Redirect to `orch-create-document` | — |

## Scripts

Use `"$work_bundle_root/scripts/ks.py"` when deterministic helper behavior is needed.

## Additional References

- `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`

## Boundary

Durable knowledge boundary: follow `ks-knowledge-boundary` (`rules/keep-summarizing/ks-knowledge-boundary.md`).
