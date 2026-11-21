---
name: wb-create-script
description: Design, create, or refactor WorkBundle helpers and reusable workspace utilities with explicit responsibility, safe effects, and testable contracts. Not needed merely to run an existing command or interpret its output.
---

# Create a Qualified Script

Scripts implement defined mechanics; they never decide what the user's work ought to mean. Automate repeatable computation, transformation, checks, and authorized transitions, leaving requirements interpretation, evidence sufficiency, and remediation choices to the responsible agent or caller.

## Establish the Contract

1. Identify the intended result, existing owning component, inputs, observable outputs, permitted effects, and source of policy; resolve only ambiguities that change behavior or authority (carry small contracts in existing task context).
2. **Stage-relative determinacy**: before delegating a new automated workflow conclusion, gate, or transition to code—or relying on existing script output for workflow progression—verify that the current lifecycle stage, named obligations, available facts, and supplied policy fully determine the conclusion (`rules/script-stage-determinacy.md`). If not, return bounded observations to the agent/controller rather than importing later-stage burdens.
3. Separate three responsibilities:
   - **Facts & mechanics**: compute, parse, compare identities, check explicit constraints, report outcomes.
   - **Supplied policy**: enforce a documented contract or caller-supplied decision with explicit source and effect.
   - **Judgment (agent-only)**: never approximate intent alignment, evidence sufficiency, or remediation with keywords, scores, incidental metadata, or unrelated passing checks.

## Shape the Implementation

- Place logic in its existing owner; separate CLI routing from reusable operations without duplicating lifecycle policy or building speculative frameworks.
- Use maintained versioned schemas and artifact-family catalogs for persisted/exchanged authoritative records (released schemas are immutable; incompatible changes bump version). Keep structural ownership mechanical (schema selection, identity, canonical path, parent bindings, parsing, validation, atomic writes, derived indexes); callers own semantic payloads.
- Parse via maintained format implementations—never infer structural or semantic authority from regexes, headings, substrings, broad globs, or filenames. Treat search/index hits as candidates until the canonical reader validates them.
- Return actionable outputs and refusals (measured result, affected scope, partial effects); exit code 0 never means product acceptance, and refusals never invent product verdicts.
- Validate effect-bearing inputs before writes, preserve unrelated bytes, make non-repeatable effects explicit, and avoid reconstructing historical activity unnecessarily.
- For workspace utilities or utility-index/discovery changes, read [Workspace integration](references/workspace-integration.md).

## Verify & Hand Off

- Exercise observable behavior proportional to risk: normal path, meaningful invalid input, mutation/retry boundaries, and partial-failure reporting.
- Inspect the decision boundary as an agent (what each check actually establishes and where policy comes from); repair crossed boundaries in the first owner rather than adding a second checker.
- Return the implemented contract, changed files, actual validation results, and remaining limitations.

## Runtime Rules

- `script-stage-determinacy`: `rules/script-stage-determinacy.md` (when adding or relying on automated workflow conclusions, gates, or transitions)

## Self-check

- [ ] Script implements facts, supplied policy, or authorized mechanics only—zero semantic verdicts or proxy scores.
- [ ] Persisted/exchanged records use one real versioned schema/catalog/parser path with pre-write validation and atomic mutation.
- [ ] Indeterminate workflow paths return bounded observations; behavioral tests verify observable contracts, not prescribed wording.
