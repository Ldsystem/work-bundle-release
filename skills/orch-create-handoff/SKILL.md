---
name: orch-create-handoff
description: Create or repair a current factual executor result after task execution for WorkBundle continuation. Excludes product acceptance.
---

# Create an Executor Result

Use this skill after task execution or when a current executor result must be repaired. The current machine boundary is `executor-result-v2`. Run `orch.py guide write-executor-result` for exact CLI flags and schema AST.

## Workflow

1. Confirm the exact plan/task bindings, identity, lifecycle operation, and canonical catalog location.
2. Summarize only factual implemented scope, changed paths, validation observations, unresolved product blockers, task fit, repository/CodeGraph observations, delegation provenance, and task-local knowledge disposition. When a task executed remote sync or validation via `scripts/remote.py`, record the observed `candidate_digest` (with repository/environment target and `scripts/remote.py finalize` outcome, including any retained running jobs or offline pending-cleanup tombstones) inside `repository_observations` without changing the `executor-result-v2` schema.
3. Validate the full semantic input, bindings, identity, canonical path, and requested transition before mutation.
4. Supply semantic input to `scripts/orch.py write-executor-result` to create or repair the active YAML artifact atomically at the same canonical identity. Allocate a new identity only for a genuinely distinct executor result; a transitioned result is not rewritten. Treat the derived index as a regenerable projection.
5. Apply `orch-artifact-authoring`: do not directly create or edit canonical YAML/Markdown under `.work-bundle/orchestration/`, including bootstrap repair. The writer handles malformed-active repair; target-affecting conflicts still reject before mutation.
6. After the write, perform only lightweight integrity checks. Report `write_effect: applied` with `index_effect: stale` and unrelated sibling diagnostics truthfully; repair each sibling through its own family writer, then use the existing index command.

A malformed or missing executor result blocks only continuation that requires it. An independent reviewer may still judge an exact reviewable product candidate from the verified specification/plan, frozen implementation identity, and focused observations.

## Self-check

- [ ] Actual creation/active repair used `scripts/orch.py write-executor-result`; no direct canonical or bootstrap edit occurred.
- [ ] The artifact is at the catalog-selected path and bound to the exact plan/task.
- [ ] The content is factual and contains no verdict, acceptance, final-audit, repair-advice, or knowledge-write fields.
- [ ] Necessary structural validation completed before mutation; active repair retained the canonical identity and did not create a revision copy.
- [ ] Post-write work was limited to integrity and index projection checks.
- [ ] Any partial effect, remote `candidate_digest` / finalization status (when remote execution ran), or separate supporting-state defect is reported without changing product meaning.
