---
name: ks-detect-structural-update
description: 'Decide whether a candidate insight belongs in durable knowledge before persistence. Excludes an already authorized, settled note write.'
---

# ks-detect-structural-update

## Scope

Decide whether material passes the structural-value gate for durable knowledge.

## Workflow Reference

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from the selected workspace's `.work-bundle/project.yaml` (walk upward from a member cwd). Read `$work_bundle_root/references/assets/keep-summarizing/workflow.md` as the shared workflow authority. All `scripts/`, `rules/`, and `references/` pointers below are toolkit-root paths, never relative to this globally installed skill. Invoke helpers by their resolved toolkit path and pass `--workspace-root <workspace-root>` for workspace knowledge; an explicitly selected historical root retains its existing read/migration role.

## Intent

Decide whether a result is important enough to update the project knowledge repo.

## Trigger phrases

- should we save this
- is this worth documenting
- structural update

## Use when

Before persisting or when the user asks whether something belongs in the knowledge base.

## Do not use when

The user already gave a strong persist signal and details are clear (`write-knowledge` / `ks-write-knowledge`).

## Required inputs

- Candidate knowledge or change description.
- Source context.
- Candidate target leaf path from the effective workspace catalog.

## Workflow

1. Run the structural-value test from `workflow.md` and `ks-structural-value`.
2. Query the relevant effective-catalog nodes through the shared workflow and judge perspective fit before deciding.
3. Apply perspective routing, granularity, and domain-semantics checks per loaded `ks-perspective-routing`.
4. Check for duplicate durable facts already stored in another perspective per loaded `ks-perspective-routing`.
5. Treat context-pack material as a source to decompose, not as canonical durable knowledge.
6. Assess risk of premature or wrong knowledge.
7. Package the decision per **Structural Update Constraints (skill-owned)**.

## Decision Rules

Apply loaded Runtime Rules:

- Structural-value gate: follow `ks-structural-value`
- Perspective fit, leaf path, granularity, and domain routing: follow `ks-perspective-routing`
- Sensitivity exclusions: follow `ks-sensitivity-filter`

## Return

- save, draft-only, do-not-save, or ask-user
- reason
- target leaf perspective path (or `none` if do not save)
- suggested update
- risk of saving wrong or premature knowledge

## Runtime Rules

- `ks-perspective-routing`: `rules/keep-summarizing/ks-perspective-routing.md`
- `ks-structural-value`: `rules/keep-summarizing/ks-structural-value.md`
- `ks-sensitivity-filter`: `rules/keep-summarizing/ks-sensitivity-filter.md`

Central `AGENTS.md` owns indexed rule discovery and exact-context body reuse. Consume carried task-local obligations in an accepted worker packet; these Runtime Rules are procedural pointers, not a separate loading algorithm.

## Structural Update Constraints (skill-owned)

- Return `save` only when all loaded Runtime Rules pass and durable persistence is warranted.
- Return `draft-only` when the point may matter later but is not accepted as current truth.
- Return `do-not-save` when loaded rules block persistence or the candidate fails structural-value review.
- Return `ask-user` if the target would overwrite or contradict a `current` note.
- Return `ask-user` if the candidate duplicates another `current` note unless canonical ownership is already clear.
- If the candidate comes from a context pack, return `save` only for decomposed atomic perspective notes.
- Weak approval is not enough for `current`.

## Scripts

Use `"$work_bundle_root/scripts/ks.py"` when deterministic helper behavior is needed.

## Boundary

Durable knowledge boundary: follow `ks-knowledge-boundary` (`rules/keep-summarizing/ks-knowledge-boundary.md`).
