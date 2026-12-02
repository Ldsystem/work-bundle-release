---
name: ks-breakdown-design
description: 'Propose local perspective catalogs from selected documents or decompose a supplied design into perspective-aligned note candidates. Excludes existing-note lookup and reader-facing reports.'
---

# ks-breakdown-design

Decompose a design file (brainstorm, outline, or draft) into perspective-aligned atomic note candidates while preserving every meaningful source point, or propose a reusable local perspective catalog override.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`; placement guide: `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`. Run `ks.py guide knowledge-mutation` or `ks.py guide breakdown-design` for exact CLI flags.

## Use / Do Not Use

- **Use when**: mapping a design file into durable knowledge notes or authoring a requested local perspective catalog override.
- **Do not use when**: searching existing knowledge (`ks-what-is-helpful`) or creating reader-facing docs (`orch-create-document`).

## Key Parameters

`input_file`, `desired_parts`, `output_language` (defaults to resolved `ks.py language-policy` per `ks-persistence-and-scope`), `target_project`, `target_mode` (`plan-only` | `draft-notes` | `apply-updates`), `granularity` (`chapter` | `section` | `atomic-note`), `preserve_original_order`, `include_traceability`, and effective workspace catalog.

## Workflow

### Optional: Custom Perspective Catalog

When asked for a custom catalog, analyze selected documents for reusable themes, propose branches, leaves, and descriptions within existing lifecycle partitions (agents judge fit; no script classifiers), and write only a named config-root override via native `perspective-write` (`wb.py guide perspectives`). Catalog authoring does not select a workspace catalog, ingest documents, or promote notes; stop after returning the override ID/path and any unresolved questions.

### Design Decomposition

1. Read the full design file and query relevant branches/leaves of the effective workspace catalog (`ks.py guide knowledge-registry`).
2. Identify design intent even when headings are weak or duplicated; separate durable conclusions from brainstorming, rejected options, and non-persisted open questions.
3. Group by `desired_parts`, compare against existing notes via `ks.py query`, and prefer updates over duplicates.
4. Preserve every meaningful source point as an atomic note or update candidate (one durable question per note; unsettled points become `draft-candidate`). Never copy the raw design file as a standalone note or skip uncertain points.
5. Build a **coverage report** and **breakdown map** linking source heading/path, point order, excerpt, target leaf perspective, target candidate, and disposition (`new-note`, `update-existing`, `duplicate-covered`, `draft-candidate`, `open-question-candidate`). If any meaningful point cannot be mapped, stop with `Waiting for your direction`.
6. Use scripts only after the plan exists and persistence is approved. Pass explicit `--parts <leaf-paths>` to `ks.py breakdown-design` when the catalog lacks software defaults; scaffolding does not authorize canonical persistence.
7. Persist approved durable points via `ks-write-knowledge` unless `target_mode` is `plan-only`, `draft only` is active, confidence is low, or a gate blocks persistence. Route authorized pending decisions/ideas/todos to `orch-manage-planning`. If blocking questions cannot be asked mid-work, apply authorized safe points/drafts first, report actual index outcomes, then ask remaining questions.

## Return

Inferred themes, breakdown table, target leaf perspectives with granularity reasons, mandatory coverage report, non-persisted open questions, conflicts, persistence plan/written paths, and index status (or catalog override ID/path for catalog-only work).

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.

## Self-check

- [ ] Catalog authoring remained separate from decomposition/ingestion and touched only its config-root override.
- [ ] Every meaningful source point appears in the coverage report with an explicit disposition and leaf perspective.
- [ ] Approved writes went through `ks-write-knowledge` with actual canonical and projection outcomes reported.
