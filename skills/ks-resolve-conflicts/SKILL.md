---
name: ks-resolve-conflicts
description: 'Resolve identified contradictory or duplicate durable notes and choose canonical ownership before requesting record effects. Excludes straightforward updates with no identified conflict.'
---

# ks-resolve-conflicts

Resolve overlap or contradiction between curated notes with explicit canonical ownership before requesting record mutations.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement guide: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`; reference contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v2.md`. Run `ks.py guide mutate-knowledge` for exact CLI flags and request-file schema AST.

## Use / Do Not Use

- **Use when**: two or more notes disagree or duplicate the same concept.
- **Do not use when**: no conflict is identified (`ks-write-knowledge`).

## Workflow

1. Compare conflicting note paths/IDs, content, front matter, and any known user preference.
2. Complete agent decision preconditions per `ks-persistence-and-scope` and choose one resolution path: `merge`, `replace`, `create-new`, or `ask-user`. Never silently overwrite contradictory `current` notes; scripts never decide which note wins.
3. Author exact replacement content and links: create/update any replacement note via `ks-write-knowledge` first, then run `ks-manage-lifecycle` for each separately authorized supersession/deprecation. Each request mutates one record and references existing replacements (never claim multi-record atomicity).
4. Execute via `"$work_bundle_root/scripts/ks.py" mutate-knowledge` using complete `effect/kind/path/expected_digest/record/body` requests without serializing internal conflict reasoning. Follow `note-contract-v2.md` for evidence edits (use native `migrate-references` only when explicitly selected).
5. Return decision taken/recommended, affected paths, whether user confirmation is required, and actual canonical/projection outcomes.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.

## Self-check

- [ ] Canonical owner, evidence, sensitivity, and authorized resolution were settled by the agent.
- [ ] Replacement notes exist before any supersede/deprecate request; each command mutated one record with current digest.
- [ ] Actual written paths and canonical/projection statuses are reported separately.
