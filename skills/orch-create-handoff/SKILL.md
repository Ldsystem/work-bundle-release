---
name: orch-create-handoff
description: Create or repair a current factual executor result after task execution for WorkBundle continuation. Excludes product acceptance.
---

# Create an Executor Result

Use this skill after task execution or when a current executor result must be repaired. The current machine boundary is `executor-result-v2`. Run `orch.py guide write-executor-result` for exact CLI flags and schema AST.

## Workflow

1. Confirm the exact plan/task bindings, identity, lifecycle operation, and canonical catalog location.
2. Summarize only factual implemented scope, changed paths, delivered `implementation_flow` outputs and contract seams (`node_id:output_id` shapes/symbols that downstream tasks will pin in `accepted_dependencies`), validation observations, unresolved product blockers, task fit, repository/CodeGraph observations, delegation provenance, and task-local knowledge disposition. Keep the summary compact so downstream compiled briefs can consume exact-pinned `accepted_dependencies` without upstream spec or history reconstruction. When a task executed remote sync or validation via `scripts/remote.py`, record the observed `candidate_digest` (with repository/environment target and `scripts/remote.py finalize` outcome, including retained running jobs or offline pending-cleanup tombstones) inside `repository_observations` without changing the `executor-result-v2` schema.
3. Validate the full semantic input, bindings, identity, canonical path, and requested transition before mutation.
4. Supply semantic input to `scripts/orch.py write-executor-result` to create or repair the active YAML artifact atomically at the same canonical identity. Allocate a new identity only for a genuinely distinct executor result; a transitioned result is not rewritten. Treat the derived index as a regenerable projection.
5. Apply `orch-artifact-authoring` (`rules/orchestration/orch-artifact-authoring.md`): never hand-edit canonical files under `.work-bundle/orchestration/`, including bootstrap repair. The writer handles malformed-active repair; target-affecting conflicts still reject before mutation.
6. After the write, perform only lightweight integrity checks. Report `write_effect: applied` with `index_effect: stale` and unrelated sibling diagnostics truthfully; repair each sibling through its own family writer before rebuilding indexes.

A malformed or missing executor result blocks only continuation that requires it. An independent reviewer may still judge an exact reviewable product candidate from the verified specification/plan, frozen implementation identity, and focused observations.

## Self-check

- [ ] Creation/active repair used `scripts/orch.py write-executor-result` at the catalog-selected path and exact plan/task identity; no direct canonical edits or revision copies.
- [ ] Content is compact, factual, tied to delivered `implementation_flow` outputs/seams for exact-pinned `accepted_dependencies`, and omits verdict, acceptance, final-audit, repair-advice, or knowledge-write fields.
- [ ] Pre-write structural validation completed; post-write work stayed limited to lightweight integrity and index projection checks.
- [ ] Any partial effect, remote `candidate_digest`/finalization status (when remote execution ran), or separate supporting-state defect is reported truthfully.
