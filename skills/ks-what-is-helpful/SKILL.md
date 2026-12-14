---
name: ks-what-is-helpful
description: 'Retrieve useful durable project knowledge for a concrete task or build/refresh an explicitly requested temporary context pack without writing canonical notes.'
---

# ks-what-is-helpful

Retrieve curated project knowledge for a concrete task or orchestration gateway policy, or build/refresh an explicitly requested temporary context pack, without persisting canonical notes or generating reader-facing documents.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`. Run `ks.py guide knowledge-retrieval` or `ks.py guide query` for exact CLI flags.

## Use / Do Not Use

- **Use when**: the user asks what durable knowledge exists for a task/goal, wants an explained shortlist of atomic notes/watchpoints, orchestration invokes the knowledge gateway with a `retrieval_policy` (`implementation_spec`, `implementation_plan`, `execution`, `customer_spec`, `bidding`, `deployment`, `operation`), or the user explicitly requests temporary agent scaffolding under `context-packs/`.
- **Do not use when**: extracting, evaluating, or persisting canonical notes (`ks-write-knowledge`, `ks-breakdown-design`), writing reader-facing docs (`orch-create-document`), or writing handoffs (`orch-create-handoff`). `orch-execute-plan` is a no-retrieval stage and must not invoke this gateway.

## Required Inputs

Task goal (ask one clarifying question if vague), success criteria, and optional scope, output preference, constraints, or gateway `retrieval_policy`.

## Retrieval Workflow

1. **Clarify & anchor**: restate goal and success criteria. Form neutral query anchors in the resolved knowledge language (`ks.py language-policy` / `ks-retrieval-and-authority`, default `en`) from the requested artifact, feature, component, file, API, schema, workflow, or explicit name. Do not add lifecycle stage, perspective, status, polarity, or policy words unless those words are the subject being changed.
2. **Mechanical candidate matching**: run `"$work_bundle_root/scripts/ks.py" query` (see `ks.py guide query`). Inspect `query_trace.index_status` (`fresh` | `stale`) and `stale_reason`; rebuild `indexes/knowledge.sqlite` via `ks.py index` if stale or missing. Do not browse JSONL registries as the exploration surface, and do not pre-exclude candidates by lifecycle stage, status, policy target, vector distance, or FTS rank.
3. **Minimum necessary loading**: inspect script trace, `project.yaml`, and only material candidate bodies; apply context-pack, visibility, and sensitivity rules.
4. **Classify and rank**: per `ks-retrieval-and-authority`, agents own relevance, authority, polarity, materiality, conflict, blocker status, and actionability. Treat script scores, `--target` (`policy_hint`), vector status, and trace fields as mechanics only. Flag domain rules trapped in implementation notes as extraction gaps; open questions remain watch context, not facts.
5. **Surface gaps & return**: distinguish "no note found" from weak evidence; route authorized pending-work capture to `orch-manage-planning`. Return task summary, ranked recommendations (path, summary, why useful, agent classification, mechanical trace summary, status), related watchpoints, gaps, and 2–4 next options.

### Gateway Mode

When called by orchestration with a `retrieval_policy`: pass `--target <retrieval-policy>` only as `policy_hint`, never as a discovery filter. Return policy hint, neutral query, mechanical trace summary, agent-grouped results (`authority`, `candidate`, `background`, `blocked`, `supporting`, `opposing`, `constraining`, `irrelevant-with-reason`, `watch`), material omitted/blocked rationale, and watchpoints. Label material non-authority evidence for traceability/conflict/open-question input; mark non-material unsettled results non-blocking. Never convert non-authority results into requirements, tasks, decisions, or review conclusions.

### Context Pack Mode (explicit request only)

When explicitly asked for temporary startup scaffolding under `context-packs/` (e.g. `context-packs/current.md`): gather relevant facts from canonical notes respecting `ks-persistence-and-scope` sensitivity rules; summarize and link rather than duplicating bodies; never make a pack the sole home for durable rules (extract durable facts via `ks-write-knowledge` first); exclude raw logs/stale assumptions; include expiry/refresh guidance; and return pack path, inclusions/exclusions, and index status (context packs are excluded from vector chunks).

## Runtime Rules

- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`
- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md` (sensitivity/boundary exclusions)

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
