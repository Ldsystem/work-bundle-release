---
id: orch-artifact-authoring
applies_when:
  - an orchestration artifact is created or validated
  - a specification, plan, phase, task, executor result, implementation review, accepted task result, final workflow review, or orchestration document is authored or repaired
  - an outline roadmap or concrete stage specification is authored, qualified, selected, or amended
enforcement: must
load: conditional
requires: []
---

# Orchestration Artifact Authoring

## Purpose

Keep orchestration artifacts canonical, executable, and proportionate while scripts own structure and agents own meaning.

## Must

- Load the family's Catalog v17 contract (`orch.py catalog-info`, `orch.py guide <command>`, `references/assets/orchestration/contract/semantic-flow-v1.md`). Author current families (`outline-specification-v4`, `specification-v4`, `task-plan-v4`, `plan-v2`, `phase-v4`, `task-v6`, results, reviews, `semantic-model-v2`) in YAML via `write-*` (`--content-file -` reads stdin); legacy Markdown stays read-only via `read_variants`.
- Pass semantic input to `write-*` writers (scaffolds are editable inputs, not canonical copies). Repair active records in place preserving identity; lifecycle owners manage archived metadata.
- Handle `write_effect` and `index_effect` separately: stale indexes or malformed siblings never undo writes, allow direct edits, or decide acceptance; repair siblings via their writer before rebuilding indexes.
- Author `specification-v4` `business_flow` (top-down breakdown) and `implementation_flow` (bottom-up composition), anchoring local obligations, decisions, and questions on nodes and reserving root for global items, with required `semantic_model_disposition`. When `.work-bundle/semantic/` is missing on substantive work, bootstrap via `orch.py write-semantic-model`.
- Keep `outline-specification-v4` single-source and coarse (hydrate via `--outline-id`/`--stage-id`, never duplicating outline fields into specs); light stages may bind via `stage.task_plan_id`. Future stages stay nonexecutable; cite IDs downstream without repeating prose.
- Give full tasks Truth Basis, portable `project.yaml`-prefixed paths/symbols, capable oracles, completion criteria, and `source_node_ids` (`write-task` derives omitted obligations/interfaces/repos; light steps cite them only with `source_spec_id`). Resolve `decision_authority` from spec `source_knowledge` aliases or `none-relevant`.
- Plan bounded packets with full coverage and one write owner per path, splitting at dependency, validation, review, or repair seams (`implementation_flow` `inputs[].from`), with minimal phases and early probes (no task-count targets).
- Enforce `orch.py validate-plan`, DAG/source allocation, typed `phase-v4` barriers, and write-only fences (`files.read` non-blocking; `files.forbidden` blocks this worker's writes—never reads—across sibling `target_files`, `spec.scope.forbidden`, `MOD-*.excludes`, `task.forbidden_files`); serialize overlapping writes after accepted predecessors and keep unsettled interfaces sequential.
- Bind freshness to applicable authority closure (presentation/status, append-only evidence, unrelated sections, and sibling fences never invalidate qualification). Obtain distinct controller-assessed advice initially and after repair.

## Must Not

- Hand-author canonical files, keep repair copies, emit sidecars/receipts, pass Markdown to `write-*`, or treat search hits, parsers, `validate-plan`, or post-write checks as verdicts.
- Duplicate outline fields into specs, repeat node-local items at root, expand scope from scaffolds/advice/counts/deltas, or use globs/device-local paths.
- Embed plans in specs, allocate tasks to knowledge writes, gate on agendas/sprints/history, or require full-tree requalification for local repairs.
