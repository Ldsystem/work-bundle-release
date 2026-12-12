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

- Load the family's catalog v16 contract (`orch.py guide <command>`, `references/assets/orchestration/contract/semantic-flow-v1.md`). Author specs, `outline-specification-v3`, and light plans in YAML via `write-*` (Markdown stays compatibility input; plans, phases, tasks, results, and reviews stay YAML).
- Pass semantic input to `write-*`/amendment writers (scaffolds are editable inputs, not canonical copies). Repair active records in place preserving identity/history; lifecycle owners manage archived metadata.
- Handle `write_effect` and `index_effect` separately: stale projections or malformed siblings never undo writes, authorize direct edits, or decide acceptance; repair siblings via their writer before index rebuild.
- Author `specification-v3` `business_flow` (top-down breakdown) and `implementation_flow` (bottom-up composition) as agent semantics, anchoring local obligations, decisions, and open questions on flowchart nodes while reserving root for global items. Semantic models stay optional without completeness gates.
- Keep `outline-specification-v3` single-source and coarse (hydrate spec scaffolds via `--outline-id`/`--stage-id`, never duplicating outline fields into specs); future stages stay nonexecutable and pick each stage's path independently. Cite obligation IDs downstream without repeating prose.
- Give full tasks Truth Basis, portable `project.yaml`-prefixed `source_files`/`target_files`/symbols, capable oracles, completion criteria, and `source_node_ids` (`write-task` derives omitted obligations/interfaces/repos; light steps may cite them without spec backlinks). Resolve `decision_authority` from spec `source_knowledge` aliases or `none-relevant`.
- Plan bounded packets with full coverage and one write owner per path, splitting at dependency, validation, review, or repair seams (`implementation_flow` `inputs[].from`), with minimal phases/runtime and early probes (no task-count targets or snapshots).
- Enforce static admission (`orch.py validate-plan`), DAG/source allocation, barriers, and write-only negative fences (`files.read` non-blocking; `files.forbidden` blocks this worker's writes—never reads—across sibling `target_files`, `spec.scope.forbidden`, `MOD-*.excludes`, `task.forbidden_files`); serialize overlapping writes after accepted predecessors and keep unsettled interfaces sequential.
- Bind freshness to applicable authority closure (presentation/status fields, append-only evidence, unrelated spec sections, and sibling fences never invalidate qualification). Obtain distinct controller-assessed advice for initial qualification and affected closure after repair.

## Must Not

- Hand-author canonical files, keep repair copies, emit sidecars/receipts, or treat search hits, parsers, `validate-plan`, or post-write checks as verdicts.
- Duplicate outline fields into specs, repeat node-local items at root, expand scope from scaffolds/advice/counts/deltas, or use globs or device-local paths.
- Embed plans in specs, allocate tasks to knowledge writes, gate on agendas/sprints/history, or require full-tree requalification for local repairs.
