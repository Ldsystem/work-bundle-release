---
name: ks-manage-lifecycle
description: 'Decide and request an identified durable note status transition, supersession, or deprecation from accepted evidence. Excludes content-only updates and unresolved conflict diagnosis.'
---

# ks-manage-lifecycle

Move durable notes between v3 statuses (`draft`, `proposed`, `confirmed`, `implemented`, `current`, `superseded`, `deprecated`, `rejected`) using valid evidence.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement guide: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`; reference contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v2.md`. Run `ks.py guide mutate-knowledge` for exact CLI flags and request-file schema AST.

## Use / Do Not Use

- **Use when**: lifecycle status should change with a documented reason.
- **Do not use when**: content changes without a status change (`ks-write-knowledge`) or unresolved conflicts need ownership resolution first (`ks-resolve-conflicts`).

## Workflow

1. Complete agent decision preconditions per `ks-persistence-and-scope` and `project.yaml` status rules. Choose exact target status, documented reason, and replacement links (`superseded_by` must reference already-existing replacement notes). Require front-matter evidence when promoting to `implemented` or promoting `current` from `implemented`.
2. Prepare one complete `kind: note` request (`effect: transition | supersede | deprecate`, canonical `path`, current `expected_digest`, complete `record`, and `body`). Identity, perspective, and creation date remain unchanged.
3. Follow `note-contract-v2.md` for added/replaced evidence (exact artifact/note identities, not mutable artifact paths; unchanged references need no unrelated repair).
4. Run `"$work_bundle_root/scripts/ks.py" mutate-knowledge --project <slug> --workspace-root <workspace-root> --request-file <request.yaml>` (`--dry-run` to preview). Never hand-edit front matter, move files, or patch indexes.
5. Report affected paths, `old_status`, `status`, reason recorded, `canonical_status`, and `projection_status` separately (use the returned rebuild command if stale).

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.

## Self-check

- [ ] Agent settled value, authority, conflicts, sensitivity, evidence, and lifecycle intent before mutation.
- [ ] One-record request uses current digest, existing replacement links, and stable identity references.
- [ ] Canonical and projection outcomes are reported independently.
