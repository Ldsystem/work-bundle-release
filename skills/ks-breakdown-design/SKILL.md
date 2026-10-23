---
name: ks-breakdown-design
description: 'Propose local perspective catalogs from selected documents or decompose a supplied design into perspective-aligned note candidates. Excludes existing-note lookup and reader-facing reports.'
---

# ks-breakdown-design

## Scope

Decompose design files into perspective-aligned durable knowledge notes.

## Workflow Reference

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from the selected workspace's `.work-bundle/project.yaml` (walk upward from a member cwd). Read `$work_bundle_root/references/assets/keep-summarizing/workflow.md` as the shared workflow authority. All `scripts/`, `rules/`, and `references/` pointers below are toolkit-root paths, never relative to this globally installed skill. Invoke helpers by their resolved toolkit path and pass `--workspace-root <workspace-root>` for workspace knowledge; an explicitly selected historical root retains its existing read/migration role.

## Intent

Break down a design file into desired parts and target knowledge locations while preserving every meaningful source point.

This is an agent reasoning workflow, not a mechanical parser. User-provided design files may be brainstorms, incomplete outlines, mixed conversations, or poorly structured drafts. Understand and restructure content before any persistence script is used.

## Trigger phrases

- break down this design
- split design into knowledge notes
- design file to notes

## Use when

The user has a design file (messy or structured) to map into durable knowledge notes.

## Do not use when

The user only wants to find existing knowledge (`ks-what-is-helpful`) or generate a reader-facing doc (`orch-create-document`).

## Key parameters

- `input_file`
- `desired_parts`
- `output_language`
- `target_project`
- `target_mode`: plan-only, draft-notes, or apply-updates
- `granularity`: chapter, section, or atomic-note
- `preserve_original_order`
- `include_traceability`
- `perspective_reference`: effective workspace catalog via the shared workflow's native bounded queries

## Workflow

For a requested custom catalog, analyze the selected documents for reusable
classification needs, distinguish durable themes from incidental headings, and
propose branches, leaves and descriptions within existing lifecycle partitions.
Agents judge fit and unresolved meaning; do not use scores or script classifiers.
Use the placement guide's native `perspective-write` procedure for agreed local
reuse. It writes only a named config-root override, never the official registry.
Catalog authoring does not select a workspace catalog, ingest documents, or
promote notes. Stop after the requested result; ordinary decomposition below
does not require authoring a catalog.

1. Read the full design file before proposing a breakdown.
2. Query relevant branches/leaves of the effective workspace catalog through the shared workflow; use their descriptions for mapping.
3. Identify design intent even if headings are weak, duplicated, or missing.
4. Separate durable conclusions from brainstorming, rejected options, and non-persisted open questions.
5. Infer themes and group by requested `desired_parts`.
6. Compare with existing notes before proposing new files; prefer updates over duplicates.

Run breakdown mapping, coverage, and persistence per **Coverage Constraints (skill-owned)**.

Apply loaded Runtime Rules:

- Perspective fit, leaf path, granularity, and domain routing: follow `ks-perspective-routing`
- Structural-value gate: follow `ks-structural-value`
- Persistence gates: follow `ks-persistence-gate`
- Sensitivity exclusions: follow `ks-sensitivity-filter`
- Index maintenance: follow `ks-index-maintenance`
- Off-switches: follow `ks-off-switches`

Use scripts only after the breakdown plan exists and persistence is approved.

The native `breakdown-design` helper accepts `--parts <comma-separated-leaf-paths>`.
When the selected catalog lacks software scaffold defaults, supply explicitly
selected existing leaves through `--parts`; do not infer substitutes or add
software leaves. Scaffolding does not authorize canonical record persistence.

## Strict Coverage Rules

Apply loaded Runtime Rules per **Workflow** pointer list.

### Must Not (skill-owned)

- Do not skip meaningful uncertain points; map to `draft` candidates.
- Do not copy the design file as a standalone knowledge file.

## Return

- inferred design themes; breakdown table; target files or proposed note IDs
- target leaf perspective and granularity reason per durable point
- coverage report (mandatory); non-persisted open questions; conflicts
- persistence plan; suggested script commands when applying
- waiting status and next actions when not applying immediately
- written or updated note paths and index status when persistence was safe

For catalog-only work return its proposed or written override ID/path and any
unresolved classification question; do not manufacture a note coverage report.

## Runtime Rules

- `ks-knowledge-boundary`: `rules/keep-summarizing/ks-knowledge-boundary.md`
- `ks-persistence-gate`: `rules/keep-summarizing/ks-persistence-gate.md`
- `ks-structural-value`: `rules/keep-summarizing/ks-structural-value.md`
- `ks-perspective-routing`: `rules/keep-summarizing/ks-perspective-routing.md`
- `ks-sensitivity-filter`: `rules/keep-summarizing/ks-sensitivity-filter.md`
- `ks-index-maintenance`: `rules/keep-summarizing/ks-index-maintenance.md`
- `ks-off-switches`: `rules/keep-summarizing/ks-off-switches.md`

Central `AGENTS.md` owns indexed rule discovery and exact-context body reuse. Consume carried task-local obligations in an accepted worker packet; these Runtime Rules are procedural pointers, not a separate loading algorithm.

## Coverage Constraints (skill-owned)

### Breakdown mapping

- Preserve every meaningful source point as an atomic note or update candidate; unsettled points become `draft` candidates.
- Map each point to the most specific leaf perspective path per loaded `ks-perspective-routing`.
- Enforce granularity: one source point or durable question per proposed note.
- Preserve traceability to source file, heading path, point order, and excerpt.

### Coverage report and breakdown map

- Return a coverage report mapping every source point to a note or update candidate.
- Add a breakdown map linking source sections to note IDs for semantic recovery.
- Every coverage row includes: source heading/path, point order, target leaf perspective, target candidate, disposition.
- Dispositions: `new-note`, `update-existing`, `duplicate-covered`, `draft-candidate`, or `open-question-candidate`.
- If any meaningful point cannot be mapped, stop with `Waiting for your direction`.

### target_mode handling

- Persist approved durable points before ending unless `target_mode` is `plan-only` or `draft only`.
- Return a plan first only when `target_mode` is `plan-only`, confidence is low, or a safety gate blocks persistence.

### Persistence handoff

- When applying updates, use `ks-write-knowledge` for durable notes. Pending decisions/ideas/todos stay response candidates unless tracking is authorized, then use `orch-manage-planning` without a knowledge perspective or structural-value gate. Consume note transaction projection outcomes; invoke `ks-maintain-indexes` only for requested or unresolved recovery.
- If blocking questions cannot be asked mid-work, apply authorized safe points and eligible draft effects through those record commands, report their actual index outcomes, then ask remaining questions.

## Scripts

Use `"$work_bundle_root/scripts/ks.py"` when deterministic helper behavior is needed.

## Additional References

- `$work_bundle_root/references/assets/keep-summarizing/perspectives.md`

## Self-check

- Did I distinguish catalog authoring from note decomposition or ingestion?
- For requested reusable taxonomy, did agents choose meaning while the native writer touched only its config-root override?
- Did I preserve original documents, current lifecycle rules and unrelated records, without implicit workspace selection or official-registry writes?
- Did ordinary decomposition remain usable without catalog creation or migration?

## Boundary

Durable knowledge boundary: follow `ks-knowledge-boundary` (`rules/keep-summarizing/ks-knowledge-boundary.md`).
