---
name: ks-write-knowledge
description: 'Create or update atomic durable notes when persistence is explicitly authorized and content, ownership, and lifecycle intent are settled. Excludes retrieval and draft-only requests.'
---

# ks-write-knowledge

## Scope

Write or update atomic durable knowledge notes after all persistence gates pass.

## Workflow Reference

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from the selected workspace's `.work-bundle/project.yaml` (walk upward from a member cwd). Read `$work_bundle_root/references/assets/keep-summarizing/workflow.md` as the shared workflow authority. All `scripts/`, `rules/`, and `references/` pointers below are toolkit-root paths, never relative to this globally installed skill. Invoke helpers by their resolved toolkit path and pass `--workspace-root <workspace-root>` for workspace knowledge; an explicitly selected historical root retains its existing read/migration role.

## Intent

Write or update curated Markdown notes under `notes/<lifecycle-stage>/<leaf-perspective>/`.

## Trigger phrases

- persist this
- save as current
- write a note
- update the knowledge base

## Use when

The user explicitly requests persistence, gave a strong persist signal, or the approved workflow already requires this bounded knowledge follow-up.

## Do not use when

- Draft only (`draft only` off-switch).
- User only asked what exists (`ks-what-is-helpful`).
- Weak approval only, with no existing approved persistence intent (see confirmation strength in Runtime Rules).

## Required inputs

- Target perspective path and title.
- Note content or source to extract from.
- Lifecycle status when not `current`.
- Effective workspace catalog and the selected leaf's description; use the shared workflow's bounded query.

## Workflow

1. Run `ks-guard-scope` checks. Stop on any failure.
2. Apply the Mandatory Persistence Gate from `workflow.md` and `ks-persistence-gate`.
3. Query the effective workspace catalog for the candidate leaf and, when needed, its bounded children/subtree through the shared workflow. The placement guide explains usage, not the allowed taxonomy.
4. For current authoring, validate that the target is a true leaf, not a branch. An unrelated update to an existing historical record may retain its unchanged perspective/lifecycle fields only where the existing writer permits it; this does not authorize new historical-path notes or require migration.
5. Validate granularity: one durable question per note.
6. Check duplicates or conflicts through the approved query surface using neutral artifact, feature, functionality, component, file, API, schema, workflow, or explicit-name anchors. Do not browse JSONL indexes as the exploration path; JSONL remains a derived compatibility index.
7. Resolve authority before overwriting, replacing, or deprecating a conflicting `current` note; ask only when that decision is not already explicitly authorized.
8. If the point duplicates an existing durable fact, choose or ask for one canonical note; use a short linked stub in secondary perspectives when useful.
9. If source is implementation- or interface-shaped but contains stable domain semantics, extract into domain/workflow/data/validation/source-of-truth notes first.
10. Decide structural value, relevance, authority, conflict disposition, sensitivity meaning, lifecycle intent, and evidence sufficiency before requesting persistence. Existing explicit persistence or approved workflow follow-up supplies intent within its scope; ask only for unresolved decisions.
11. Prepare the complete one-record `create` or `update` request from the shared workflow: `effect`, `kind: note`, canonical knowledge-relative `path`, `expected_digest`, complete `record` front matter, and exact Markdown `body`. Use `null` digest for an absent create target; otherwise use `sha256:<digest>` of current canonical bytes. An update preserves identity, perspective, and status; a status change belongs to `ks-manage-lifecycle`.
12. Invoke `python3 "$work_bundle_root/scripts/ks.py" mutate-knowledge --project <slug> --workspace-root <workspace-root> --request-file <request.yaml>`; use `--dry-run` when an effect preview is useful. Do not perform ad hoc canonical file or index mutations.
    Use the current note reference contract (`$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v2.md`): catalog family/ID/bindings for artifacts, note ID for `source_note`, protected paths only for genuine files. Add/alter/remove means the complete resulting evidence array. For an explicitly selected legacy conversion use native `migrate-references`, not path patching; unresolved conversion leaves the entire note unchanged.
13. Consume the actual canonical and projection outcomes. A successful rebuild needs no duplicate index run; if `canonical_status: replaced` and `projection_status: stale`, preserve the record and report/regenerate the index using the returned rebuild command.

Apply loaded Runtime Rules:

- Off-switches: follow `ks-off-switches`
- Knowledge root and path scope: follow `ks-knowledge-boundary`
- Sensitivity exclusions: follow `ks-sensitivity-filter`
- Pending decisions/ideas/todos belong to `orch-manage-planning` only on authorized tracking intent; knowledge curation owns settled reusable conclusions.
- Index completion: follow `ks-index-maintenance`

Operational rules (skill-owned):

- preserve required front matter; one concept per note
- prefer updating existing notes over duplicates
- cite stable artifact/note identities; paths only for genuine source/files

## Stop Conditions

For an explicitly requested perspective relocation, use the placement guide's
`ks.py relocate-perspectives` request instead of changing perspective through
an ordinary update or hand-moving files. Supply exact mappings and any required
companion reference edits; optional catalog selection publishes with those moves.
This does not promote notes or require unrelated historical migration.

Return `Waiting for your direction` instead of writing when:

- project resolution fails
- a current authoring target is a branch or absent from the effective catalog, or bound catalog resolution fails
- lifecycle status is unclear
- source contradicts or duplicates a `current` note without resolution
- implementation-shaped material contains domain rules but no semantic target is selected

Weak approval and mixed-artifact stop conditions: follow **Write Constraints (skill-owned)**.

## Return

- paths written or updated
- leaf perspective path and mapping reason
- lifecycle status
- index rebuild status
- any non-persisted open questions

## Runtime Rules

- `ks-knowledge-boundary`: `rules/keep-summarizing/ks-knowledge-boundary.md`
- `ks-persistence-gate`: `rules/keep-summarizing/ks-persistence-gate.md`
- `ks-structural-value`: `rules/keep-summarizing/ks-structural-value.md`
- `ks-perspective-routing`: `rules/keep-summarizing/ks-perspective-routing.md`
- `ks-sensitivity-filter`: `rules/keep-summarizing/ks-sensitivity-filter.md`
- `ks-index-maintenance`: `rules/keep-summarizing/ks-index-maintenance.md`
- `ks-git-authority`: `rules/keep-summarizing/ks-git-authority.md`
- `ks-note-state-authority`: `rules/keep-summarizing/ks-note-state-authority.md`
- `ks-off-switches`: `rules/keep-summarizing/ks-off-switches.md`

Central `AGENTS.md` owns indexed rule discovery and exact-context body reuse. Consume carried task-local obligations in an accepted worker packet; these Runtime Rules are procedural pointers, not a separate loading algorithm.

## Write Constraints (skill-owned)

Return `Waiting for your direction` instead of writing when:

- the user gave only weak approval and no approved workflow supplies persistence intent
- a mixed knowledge/output, handoff, plan, or specification request leaves the persistence scope, content, or intent unsettled; mixed artifact labels alone do not block an already approved bounded workflow follow-up

## Scripts

Use `"$work_bundle_root/scripts/ks.py"` when deterministic helper behavior is needed.

## Additional References

- `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`

## Boundary

Durable knowledge boundary: follow `ks-knowledge-boundary` (`rules/keep-summarizing/ks-knowledge-boundary.md`).

## Self-check

- [ ] Agent decisions and authorized intent are settled; no internal reasoning is serialized into the request.
- [ ] The request names one exact record, complete content/front matter, effect, path, and current digest.
- [ ] The declared command performed the mutation; no direct canonical edit or manual index patch was used.
- [ ] New/changed evidence uses the current identity contract; unchanged unavailable evidence does not trigger unrelated repair, and archival needs no typed-reference rewrite.
- [ ] Canonical replacement and derived projection status are reported separately, without a semantic verdict from command success.
