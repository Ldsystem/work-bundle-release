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

- Load only the family's contract via catalog v16 (`orch.py guide <command>` and `references/assets/orchestration/contract/semantic-flow-v1.md`). Author new specs, outlines (`outline-specification-v3`), and lightweight plans in semantic YAML via `write-*` writers (Markdown spec/outline/light input stays compatibility input without forced conversion; full plans, phases, tasks, results, and reviews stay schema-owned YAML).
- Pass semantic input to `write-*` or amendment commands (scaffolds are editable inputs, not canonical copies). Repair active artifacts in place via their owning writer, preserving identity and history; use lifecycle owners for archived metadata.
- Consume `write_effect` and `index_effect` separately: a stale projection or malformed sibling never undoes an applied target, authorizes direct YAML edits, or decides acceptance; repair siblings via their writer or rebuild route.
- Give full tasks their five-field Truth Basis, exact files/symbols, validation, completion criteria, and `source_node_ids` (linked light steps may carry them; derive reverse maps without spec backlinks). Resolve decision authority from spec `source_knowledge` aliases (distinct from source IDs) or explicitly none-relevant, carrying constraints into packets.
- Author business targets, observations, gaps, and solution actions as agent-owned semantics (never script-inferred). Keep workspace semantic models optional, browsable, and free of completeness or per-node gates.
- Cite obligation IDs downstream instead of repeating prose. Keep ordinary specs concrete, outlines coarse with stage associations, and future stages nonexecutable; pick each stage's light/full path independently.
- Plan coherent bounded packets with capable oracles, full obligation coverage, and one owner per authoritative path, splitting at dependency, validation, review, or repair seams. Use minimal phases/runtime and early falsification probes without task-count targets or snapshots.
- Enforce static admission, DAG/source allocation, parallel barrier/convergence metadata, and forbidden peer validation; order overlapping writes to consume predecessors' accepted results and keep unsettled interfaces sequential.
- Bind freshness to applicable semantic authority closure (status-only fields, append-only evidence, and unrelated spec sections never invalidate qualification). Obtain distinct controller-assessed advice for initial/global qualification and complete affected closure after material local repair.

## Must Not

- Hand-author canonical files, keep repair copies, add sidecars/proof receipts, or treat search hits, parsers, or post-write checks as verdicts.
- Expand scope from scaffolds, reviewer advice, file counts, or state deltas, or replace exact targets with broad globs.
- Embed plans in specs, allocate production tasks to knowledge writes, gate execution on agendas/sprints/history, or require full-tree requalification for local repairs.
