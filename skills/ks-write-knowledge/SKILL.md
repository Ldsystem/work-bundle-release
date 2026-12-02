---
name: ks-write-knowledge
description: 'Create or update atomic durable notes when persistence is explicitly authorized and content, ownership, and lifecycle intent are settled. Excludes retrieval and draft-only requests.'
---

# ks-write-knowledge

Write or update atomic curated Markdown notes under `notes/<lifecycle-stage>/<leaf-perspective>/` after all persistence gates pass.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement guide: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`; reference contract: `$work_bundle_root/references/assets/keep-summarizing/contract/note-contract-v2.md`. Run `ks.py guide knowledge-mutation` or `ks.py guide mutate-knowledge` for exact CLI flags and request-file schema AST.

## Use / Do Not Use

- **Use when**: the user explicitly requests persistence, gave a strong persist signal, or an approved workflow already requires this bounded knowledge follow-up.
- **Do not use when**: `draft only` off-switch is active, the user only asked what exists (`ks-what-is-helpful`), or only weak approval exists without approved persistence intent.

## Required Inputs

Target leaf perspective path and title, note content/source, lifecycle status (when not `current`), and effective workspace catalog leaf description.

## Workflow

1. Run `ks-guard-scope` checks; stop on any failure.
2. Verify persistence authorization, structural value, sensitivity exclusions, and off-switches per `ks-persistence-and-scope`.
3. Query the effective workspace catalog (`ks.py guide knowledge-registry`) to confirm the target is a true leaf for current authoring (unrelated updates to existing historical records may retain unchanged perspective/lifecycle fields where the writer permits).
4. Enforce granularity (one durable question per note). Check duplicates/conflicts through `ks.py query` with neutral anchors—never by browsing JSONL indexes. Resolve authority before overwriting/deprecating a conflicting `current` note; prefer updating existing notes or linking a short stub over duplicating facts. Extract stable domain semantics from implementation-shaped material first.
5. Keep pending decisions/ideas/todos out of durable notes; route authorized tracking to `orch-manage-planning`.
6. Prepare a complete one-record `create` or `update` request per `ks.py guide mutate-knowledge` (`effect`, `kind: note`, knowledge-relative `path`, `expected_digest`, complete `record` front matter, exact Markdown `body`), authoring `title`, `summary`, `tags`, and `body` in the resolved knowledge language per `ks-persistence-and-scope`. Updates preserve identity, perspective, and status; status changes belong to `ks-manage-lifecycle`, and explicit perspective relocations use `ks.py relocate-perspectives`.
7. Cite stable artifact/note identities per `note-contract-v2.md` (protected paths only for genuine source files). Use native `migrate-references` only for explicitly selected legacy conversions.
8. Run `"$work_bundle_root/scripts/ks.py" mutate-knowledge --project <slug> --workspace-root <workspace-root> --request-file <request.yaml>` (`--dry-run` to preview). Never hand-edit canonical files or derived indexes.
9. Report canonical and projection outcomes separately. A successful rebuild needs no duplicate index run; if `canonical_status: replaced` and `projection_status: stale`, preserve the record and report/run the returned rebuild command.

## Stop Conditions

Return `Waiting for your direction` instead of writing when project/catalog resolution fails, a current target is a branch or missing leaf, lifecycle status is unclear, a conflict with a `current` note is unresolved, domain rules lack a semantic target, only weak approval exists, or a mixed request leaves persistence scope/content/intent unsettled.

## Return

Written/updated paths, leaf perspective and mapping reason, lifecycle status, canonical and index rebuild status, and any non-persisted open questions.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.

## Self-check

- [ ] Persistence intent and agent decisions are settled; no internal reasoning is serialized into the request.
- [ ] One-record request specifies exact `effect`, `path`, `expected_digest`, complete front matter, and current identity references.
- [ ] Mutation ran via `ks.py mutate-knowledge`; canonical and derived projection outcomes are reported separately.
