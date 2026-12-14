---
name: ks-write-knowledge
description: 'Extract durable insights, assess structural value, guard scope/sensitivity, resolve conflicts, apply create/update/lifecycle mutations, and recover stale indexes via ks.py. Excludes retrieval and draft-only requests.'
---

# ks-write-knowledge

Extract durable insights, enforce scope/sensitivity gates, resolve conflicts, mutate notes under `notes/<lifecycle-stage>/<leaf-perspective>/`, and rebuild stale derived indexes when needed.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`; contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v3.md`. Run `ks.py guide knowledge-mutation` or `ks.py guide knowledge-maintenance` for CLI flags and schema ASTs.

## Use / Do Not Use

- **Use when**: extracting durable conclusions from chats/sessions/reviews, evaluating structural value, resolving conflicting/duplicate notes, applying authorized `create`/`update`/`transition`/`supersede`/`deprecate` mutations, or recovering stale/requested derived indexes.
- **Do not use when**: `draft only` blocks writes, only retrieval is requested (`ks-what-is-helpful`), decomposing a design file or authoring a catalog (`ks-breakdown-design`), or running read-only diagnostics (`ks-doctor`).

## Workflow

1. **Extract & judge value**: split mixed input into atomic durable conclusions (one durable question per note; decompose context packs; extract domain semantics from implementation notes). Assign disposition (`save` | `draft-only` | `do-not-save` | `ask-user`) per `ks-persistence-and-scope`. Route authorized pending decisions/ideas/todos to `orch-manage-planning`.
2. **Guard scope & sensitivity**: verify `.work-bundle/knowledge/` root, off-switches, write authorization, valid `visibility`/`sensitivity`/`embedding.include`, watchpoint read/transfer-only boundary, and authorized knowledge-repo Git scope (never source-repo Git). Confirm target is a true leaf in the effective catalog (`wb.py guide perspectives`; redirect reader-facing docs to `orch-create-document`). Stop on failure.
3. **Check duplicates & resolve conflicts**: query existing notes via neutral `ks.py query` (never browse JSONL). For overlap/contradiction, choose `merge`, `replace`, `create-new`, or `ask-user`; never silently overwrite contradictory `current` notes. Create/update replacement notes before separate supersession/deprecation requests (one record per command).
4. **Author one-record transaction**: prepare a complete `ks.py mutate-knowledge` request (`effect: create | update | transition | supersede | deprecate`, `kind: note`, knowledge-relative `path`, `expected_digest`, `schema_version: 3` record per `note-contract-v3.md`, exact `body`) in the resolved knowledge language (`ks.py language-policy`). `update` keeps `id`, `perspective`, `created_at`, and `status`; `supersede` requires existing `superseded_by` notes while `deprecate` allows `superseded_by: []` without replacement; `implemented`/`current` requires front-matter `evidence`. Use `ks.py relocate-perspectives` for explicit moves and `ks.py migrate-references` only for selected legacy reference conversions.
5. **Execute & recover projections**: run `"$work_bundle_root/scripts/ks.py" mutate-knowledge --workspace-root <workspace-root> --request-file <request.yaml>` (`--dry-run` to preview). Never hand-edit notes or indexes. Report `canonical_status` and `projection_status` separately. Do not repeat a successful rebuild; when `projection_status: stale` or recovery is requested, run `ks.py index` (or `index-open-questions`) and report SQLite FTS, chunk registry, vector status (`rebuilt` | `unavailable` | `skipped` | `failed`), and manifest outcomes.

## Stop Conditions

Return `Waiting for your direction` if catalog resolution fails, target is a branch/missing leaf, status or write intent is unclear, a conflict with a `current` note is unresolved, or only weak approval exists for `current`.

## Return

Disposition/conflict decision, written/updated paths, leaf perspective, `old_status`/`status`, `canonical_status`, `projection_status`/vector status, and non-persisted open questions.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.

## Self-check

- [ ] Value, scope, sensitivity, conflicts, and lifecycle intent were settled without serializing reasoning.
- [ ] Each `mutate-knowledge` request targets one record with current `expected_digest`, `schema_version: 3`, and stable identity references.
- [ ] Canonical and projection outcomes are reported separately without repeating a successful rebuild.
