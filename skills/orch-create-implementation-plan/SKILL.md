---
name: orch-create-implementation-plan
description: 'Create executable WorkBundle plans, phases, and tasks from a verified specification when implementation needs dependency, scope, validation, methodology, or delegation structure.'
---

# orch-create-implementation-plan

## Entry gate

Use this skill when a verified specification needs an executable WorkBundle plan tree. Plan only from one canonical active `verified` specification with converged semantics, stable source IDs, resolved material conflicts, explicit knowledge disposition, and coherent current repository evidence. Repair missing specification authority before planning. Do not use this skill for lightweight coding plans or post-execution review/finalization.

Compile only verified authoritative scope. Do not allocate `EXC-*` proposal IDs or rejected, deferred, or not-material excellence proposals as `source_ids`, task scope, or executor briefs. Accepted excellence work enters planning only through the stable requirement, constraint, interface, acceptance-criterion, or validation-target IDs it projected to.

For an outline-selected full stage, plan from its ordinary qualified specification only (new semantic YAML or an explicitly supported historical representation). A v2 row explicitly selected as lightweight instead uses `dev-create-task-plan`; do not build a shadow full tree. The outline's exact row supplies grouping provenance, never `source_spec_id`, a cross-stage dependency graph or future execution authority. Workers receive normal bounded task packets. Phases remain useful internal boundaries; stage delivery does not require phase snapshots, bridge artifacts, runners or independently runnable phases.

For genuine earlier-stage amendment, repair the affected ordinary spec/plan in place and review its complete affected authority closure. The controller reopens only a materially changed completion claim and preserves unaffected siblings. An integration task may coherently own changed earlier source instead; exact released-binding renewal is needed only when an old task actually resumes.

## Canonical output

Author semantic YAML for the `root-plan`, `phase`, and `task` families. Invoke `write-plan`, `write-phase`, and `write-task`; the shared store injects family/schema identity, IDs, qualification/status, dates, and parent bindings and selects `.plan.yaml`, `.phase.yaml`, and `.task.yaml` canonical locations. Do not choose filenames, embed structural overrides, infer parents from directories, or create Markdown compatibility copies.

Use `scripts/orch.py write-plan`, `scripts/orch.py write-phase`, and `scripts/orch.py write-task`, or focused `scripts/orch.py amend-task` for the bounded repair. Apply `orch-artifact-authoring`: do not directly create or edit canonical YAML/Markdown under `.work-bundle/orchestration/`, including bootstrap repair. A malformed active target is repaired through its own writer; target-affecting conflicts still reject before mutation. Report an applied target with `index_effect: stale` separately, repair each diagnosed unrelated sibling through its family writer, then use the existing family index command.

The root plan binds `source_spec_id`. For a flow specification, use `scaffold --family task-v5` and allocate concrete `source_node_ids` beside supported `source_ids`. Nodes may map many-to-many, but links do not add obligations. Native `read-spec-flow` roots leave tasks unloaded. Read selected `--scope task-links --node-id <id> --link-mode direct|descendant` pages; use the opaque `--link-id` with `--scope resolve-link` to recheck one current reference. Never write task backlinks into the spec. Carry selected node context as reference-only descriptions and preserve the complete allocated/applicable global authority once through existing packet owners. Model context and graph links cannot decide new applicability. Display/layout, repository labels and trace-only links do not change semantic identity; normative changes keep current freshness rules. Every phase binds `plan_id`. Every task binds both `plan_id` and `phase_id`. Use one explicit default phase when no dependency, contract-stabilization, convergence, or coherent capability boundary justifies a split.

## Planning workflow

1. Use the specification and bounded repository evidence. Add upstream/downstream or validation scope only when current evidence proves it.
2. Apply `orch-artifact-authoring` for bounded packet decomposition and the smallest sufficient development runtime. One production owner may have ordered independently verifiable packets; use parallel work only across a stable boundary and keep inseparable work together. Choose boundaries from actual source neighborhoods, dependencies, validation/review loops, and repair frontiers—not task counts or common ownership alone. Include preparation, build/signing, startup, diagnosis, cleanup, coordination, and review in expected cost. Retain necessary expensive work; omit optional burdens that add no capable observation. Use the cheapest discriminating probe before costly integration, without inventing an optional interface or lifecycle.
3. Give every task exact source IDs, a five-field Truth Basis, scope, interfaces, dependencies, steps, evidence, methodology, allocated rules/skills, executor profile, and review requirement. Allocate every accepted validation-bearing obligation to a stable `evidence_capability` invariant and the lightest capable task-local oracle. Each entry records source IDs, boundary, oracle, capability reason, freshness, task owner, validation evidence IDs, and initializes `closure_result: pending`. Use `no_validation_bearing_obligation + reason` only when no accepted validation-bearing obligation or design decision exists; never infer it from WOR-61 `none_relevant`.
4. Carry the native worktree/navigation procedure from `skills/orch-execute-plan/SKILL.md`: distinguish the permanent member from the actual execution checkout, consume the specification's isolation policy, and name source/base/branch/runtime provenance, ownership, hydration/cleanup and baseline graph context in existing task context. `required` means separate execution checkout/branch, not simply a member that is already a Git worktree; `preferred` permits justified reuse. Sequential tasks may share one environment. Mutating siblings on the same execution path isolate or serialize even when write scopes are disjoint. Overlapping writes need strict dependency order and the predecessor's accepted result. No separate isolation record or per-task checkout is required; local indexing remains controller-selected.
5. At a genuine stable parallel seam, use the existing common contract or a task-produced common contract group. Contract-decoupled participants depend on that boundary and accepted prior handoffs, not sibling in-progress implementation output. Consider local contract tests for each side when they give capable oracles. Create a phase around an evidenced dependency, contract-stabilization, convergence, or coherent capability boundary, with concrete completion criteria and validation ownership; place joint validation at the boundary where the participating components are available. Work sequentially while the interface is unsettled. A stable contract permits parallel work but does not require it.
6. In existing validation/steps/completion criteria, identify essential checks, optional diagnostics, and stopping conditions under `verification-evidence-before-claim`. Routine in-scope fixture iteration uses that packet, not a new plan or approval lifecycle. Require a compact `executor-result-v2`; default `acceptance_review.required: false` and require task review only when explicitly true.
7. When a consequential simplification or compatibility assumption exists, make the earliest ordinary task cheaply falsify it before broad edits. Do not add a risk score, checkpoint phase, or parallel lifecycle.
8. When execution proves a task materially under-decomposed, return to the plan and reslice only the affected unaccepted authority region around the newly evidenced seam. Preserve the original binding, baseline, and accepted unaffected regions; do not repeatedly enlarge the task.
9. Use the canonical semantic plan projection for review identity and freshness; status-only or append-only evidence changes do not require plan review or reslicing, while authority, scope, dependency, acceptance, decomposition, or validation-allocation changes do.
10. Before initial semantic review, invoke canonical static task admission for every task through the task compiler. After a bounded phase or task repair, rerun admission for the repaired task and any mechanically affected dependency or ownership closure, plus the applicable global collision and graph invariants; do not regenerate unaffected task briefs. Treat schema, family, canonical placement, parent binding, dependency, scope, authority-alias, and validation-shape results as structural facts only. Do not duplicate its predicates in the planner or let it decide semantic completeness.
11. For initial qualification and global root-plan repair, give a distinct reviewer the verified specification, complete canonical plan tree, and bounded current source evidence so coverage, ownership, dependencies, validation, authority, scope, packet coherence, boundedness, genuine separability, and executability are judged directly. For a bounded phase or task repair, the controller/orchestrator identifies the affected semantic authority closure and preserves unaffected qualification. Give the reviewer each complete repaired artifact, applicable root/phase authority, dependency closure, affected interfaces, allocated specification obligations, and bounded source evidence. The reviewer provides advisory `accept`, `repair`, or `blocked` findings within the existing full-plan or affected-closure review; no extra per-task review invocation is required. A textual-delta-only check is insufficient, but unrelated plan regions are not rereviewed merely because one artifact changed. The controller/orchestrator assesses that advice and owns impact classification, plan qualification, repair routing, blocking, and continuation. Tests, doctors, indexes, receipts, handoffs, evidence volume, and reviewer advice alone do not issue the qualification decision.
12. Keep planning qualification (`draft`, `verified`, `superseded`) separate from execution state and finalization. Phase/task execution states, handoff/review receipt gates, plan completion, and archive/finalization belong to the downstream execution/review stage.
13. For a bounded existing-task repair, use `amend-task` after returning the root plan to draft. Treat its mechanically affected set as evidence only; the controller/orchestrator decides whether interfaces, ownership, obligation allocation, or shared authority expand the semantic review closure.

Current plan and specification revisions do not consume post-execution review rounds.

For a candidate packet boundary, ask whether a likely change or failure stays within that packet and whether its result is verifiable without unfinished sibling work. Consider separating independently changing policy and adapters only when current evidence shows that change axis. If an interface is consequentially uncertain, a small walking vertical slice with an observable result and capable local test may settle it at reasonable cost; otherwise use the existing oracle and keep the coherent work together. Choose a design pattern only when it contains a demonstrated change or failure boundary. These are optional controller judgment prompts expressed through existing source IDs, interfaces, dependencies, validation, and task briefs, not a pattern checklist, score, compulsory contract artifact, or new qualification gate.

## Methodology allocation

```text
semantic artifact              -> dev-semantic-convergence
unexpected behavior            -> dev-systematic-debugging
behavior with useful regression -> dev-test-driven-development
setup/configuration corrections -> direct with focused checks
behavior-preserving refactor    -> loop-coding with green characterization baseline
configuration/generated/docs   -> direct with deterministic checks
optional task review (required true) -> dev-code-review
```

## Executor profile

- `mechanical`: one or two files, exact contracts and commands, little judgment.
- `standard`: multi-file coordination, pattern matching, debugging, or integration.
- `judgment`: architecture, concurrency, ambiguous tradeoffs, or high-risk review.

Durable tasks cite `source_ids` and set `context_mode: compiled-brief`; the compiler may duplicate resolved values. Keep provider names out of durable contracts.

## Required task concepts

```yaml
methodology:
  primary: tdd | systematic-debugging | direct | loop-coding
  required_skills: []
executor_profile:
  capability: mechanical | standard | judgment
  context_mode: compiled-brief
  review_capability: standard | judgment
  escalation:
    after_failed_repairs: 2
    next_capability: standard | judgment
acceptance_review:
  required: false
  reviewer_independent: false
  verdict: pending | accept | repair | blocked
  reviewed_head: ""
  findings: []
truth_basis:
  purpose: <bounded outcome>
  as_is_evidence: []
  decision_authority: [none-relevant | <AUTH-NNN alias allocated from verified specification source_knowledge>]
  expected_delta: []
  conflict_status: clear | escalate
```

The compiler resolves each allocated `AUTH-NNN` alias to `AUTH-NNN: <carried constraint>` from verified specification `source_knowledge` without exposing knowledge paths.

Each mapped invariant carries `source_ids`, `boundary`, `oracle`, `capability_reason`, `freshness`, `task_id`, and `evidence_ids`. Task validation entries carry stable `id`, `invariant_ids`, and their own `capability_reason`.

## Semantic convergence

Use `dev-semantic-convergence` with these lenses:

- source-ID coverage;
- non-authoritative excellence exclusion;
- dependencies, task boundaries, and write scopes;
- responsibility ownership versus coherent single, ordered, or contract-decoupled parallel execution packets;
- validation ownership;
- rule, skill, and methodology allocation;
- parallel barrier and convergence safety;
- executor-context completeness.
- evidence-capability completeness, stable source projection, task-local filtering, and lightest-capable boundary selection.

Repair generated drift in the same turn and record compact `semantic_loop` result, round count, and repaired defects. If a source requirement or decision is missing, stop for specification repair.

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` when planning or repairing an existing post-execution flow

Central `AGENTS.md` owns rule discovery and loading. Load the runtime rules above when their indexed conditions apply.

## Boundary

Follow `orch-orchestration-boundary`. Do not read durable knowledge directly during downstream execution.

## Descriptive repository and product links

Declare optional `repository_ids` when the involved portable source members are known; absence means undeclared and `[]` explicitly means none. This describes involvement, not write authority or execution binding. Use existing semantic-input writers and the exact contract at `references/assets/orchestration/contract/artifact-presentation-v1.md`; do not infer links from prose, add justification forms or backfill historical records. Ordinary repairs retain omitted existing metadata; explicit empty lists clear it.

## Self-check

Before returning a plan candidate, confirm from the stored YAML and compiler output that:

- [ ] Creation and active repair used the actual canonical `write-plan`/`write-phase`/`write-task` or focused `amend-task` commands, never a direct canonical file edit or bootstrap patch.
- [ ] Target-affecting refusals and applied-target/stale-sibling projections are reported accurately with writer-based sibling repair.
- [ ] Every included burden traces to a current named obligation or improves its capable local oracle, while every necessary component and step remains included.
- [ ] Essential checks, optional diagnostics, writes/effects, and stopping conditions are explicit; method selection follows the actual change and oracle.
- [ ] The cheapest capable early probe precedes costly compile, startup, or integration work when it can falsify a consequential assumption.
- the root plan binds exactly one canonical active verified specification and every phase/task has exact canonical parent bindings;
- repairs updated the current canonical identities in place, the root returned to `draft` before child-content changes, and no intermediate repair copies were retained;
- every accepted specification obligation has explicit phase/task ownership and validation IDs where validation-bearing;
- every authoritative production path has one production owner, while each task is a coherent bounded execution packet with exact files/symbols, dependencies, steps, methodology, rules/skills, capable oracle, and measurable completion criteria;
- every phase has an evidenced dependency, contract-stabilization, convergence, or coherent capability boundary with capable validation, or the tree uses one explicit default phase;
- static admission uses the normalized supported Markdown/YAML source reader, exact catalog variants and bindings, without fallback filenames, broad scans or a second persisted combined index;
- a distinct reviewer directly assessed the complete current tree for initial/global qualification or the complete affected authority closure for a bounded repair, and the controller/orchestrator evaluated that advice; no textual-delta-only or automatic reviewer verdict qualifies repaired content, while unaffected qualified regions remain valid;
- no task/phase completion, handoff review, receipt, finalization, or archive semantics were added during planning.
