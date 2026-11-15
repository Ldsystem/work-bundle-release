---
name: orch-create-specification
description: 'Create or repair WorkBundle implementation specifications, including optional adaptive outlines and concrete stage specifications, when scope or durable decisions must be settled before planning.'
---

# orch-create-specification

## Scope

Create a complete, nonredundant authoritative specification under `.work-bundle/orchestration/spec/active/`, with an optional outline under `.work-bundle/orchestration/outline/active/`. Preserve every load-bearing requirement, constraint, interface, acceptance criterion, validation target, and decision needed downstream; such authority must not be removed merely to make the artifact smaller. Reject duplicate prose that adds no authority. Do not implement source changes or provision execution workspaces.

Choose form from settledness and coordination needs: lightweight planning for bounded settled work, an ordinary full specification for settled coordinated work, or optional outline grouping for uncertain later scope. Load `references/assets/orchestration/contract/outline-specification-v1.md` for existing full-only grouping, or `outline-specification-v2.md` in that contract directory for explicitly adopted mixed stages. Ordinary specs use catalog 15 `specification-v3` semantic YAML (serialized 2), summarized by `specification-v1.md` and `semantic-flow-v1.md`; required `version`, `tags` (possibly empty) and `execution_workspace` remain. Outlines keep their existing representation and association owner.

## Adaptive authoring

For v2, choose each current stage's `execution_path` from settled scope and actual coordination needs; keep proposed future choice provisional. Full stages use ordinary planning. Lightweight stages carry their qualified ordinary spec context into `dev-create-task-plan`, without repeating retrieval or creating a full tree. Existing v1 workflows need no upgrade. Path rationale belongs in current stage scope, not a score or separate approval artifact.

Write the draft outline through `write-outline` with overall purpose/boundaries, coarse outcomes and provisional stages. Reserve the initial ordinary spec ID in a proposed row, create that spec through `write-spec`, then select the row and qualify both before planning. The initial concrete body reconciles applicable overall constraints, accepted starting capability and complete local requirements/interfaces/acceptance/validation. Later rows stay coarse until selected; they authorize no future tasks or execution. One distinct assessment may cover the coherent outline and initial spec, with the controller owning each qualification decision.

After a settled outcome, use accepted evidence and available feedback to revise unresolved roadmap rows and author the next concrete spec. Already-authorized continuation needs no extra approval artifact; material scope expansion returns to the user. The outline row alone owns its `specification_id`; plans never use an outline as `source_spec_id`.

Settled active work can be amended at its existing ordinary spec/plan identities or adjusted by explicitly owned current integration tasks. If an earlier completion claim materially changes, reopen only its row as selected/closure null before bounded repair, requalify the complete affected closure and refresh its final reference. Preserve unaffected acceptance and accurate observations. Follow the lifecycle binding owner for exact fresh renewal only when an old released task resumes.

## Workflow

1. Capture the initial shell before extended evidence gathering with `scaffold --family specification-v3`: preserve `initial_user_purpose` and provisional `requirement_breakdown` from the request and supplied artifacts. The scaffold is editable YAML input, never a canonical file to copy. As soon as the required draft semantics are meaningful, persist through `scripts/orch.py write-spec`; do not invent nodes or decisions merely to satisfy the closed schema. Unresolved choices remain classified questions until bounded evidence resolves them.
2. Run project metadata preflight. Record each target repository, expected and actual branch/commit, cleanliness trust, and CodeGraph index or `no-index` state. Repository blockers limit source inspection but do not stop bounded knowledge-gateway classification when it remains accessible.
3. Through `ks-what-is-helpful`, discover with polarity-neutral and stage/perspective/status-neutral query anchors. `implementation_spec` is classification and output-grouping intent, not a discovery-stage lifecycle filter.
4. Classify results as authority, candidate, background, or blocked. Only authority shapes requirements and only accepted authority enters YAML `source_knowledge` as explicit stable `id: AUTH-NNN`, provenance `path` and the full already-reconciled `constraint`; keep candidate, background, blocked, superseded, supporting, opposing, constraining, unresolved/open-question, obsolete, and irrelevant-with-reason evidence in schema-owned `context` when material (historical Markdown: Source Context). Downstream planning uses those explicit AUTH IDs so reordering does not renumber authority and execution needs no `.work-bundle/knowledge/` reads. Supported historical Markdown keeps its established list-order alias behavior.
5. Build one bounded impact basis from the requested surface, material producers/dependencies, consumers, validation and relevant dirty work. A relation is material when its disposition could change an obligation, interface, outcome, architectural boundary, quality/validation target or scope. In the existing schema-owned context or relevant obligation (historical Markdown: Source Context), concisely resolve each material relation as included, excluded with evidence, or blocking through Open Questions. Connect included effects to stable obligation IDs; use concise existing fields without a second impact register or duplicate projection map. Normal typed flow relations still have their own stable IDs; this does not prohibit schema-owned YAML. User omission alone does not justify exclusion. Keep a brief searched boundary and stopping reason; do not inventory irrelevant relations.
6. Stop when further exploration could change none of those surfaces and record the reason. Escalate to targeted Git history, prior work artifacts, execution evidence, or durable knowledge only when current-state evidence is contradictory, ownership is unresolved, regression or causality is material, or a governing legacy decision is suspected. Do not require full-history archaeology or broad knowledge retrieval by default. For WorkBundle scope, include related active defects by ID, severity, deviation, scope, required resolution, and expected review closure. Exact-current-work conflicts may remain specification-owned.
7. Consider evidence-backed improvements while resolving the design; surface only options that could materially change those same authority surfaces. For a surfaced option, retain enough evidence, user value, cost/risk and disposition to explain the decision in existing context. Unanswered options remain deferred; only accepted options become stable authoritative obligations. Unaccepted proposals stay outside plans, executor briefs and acceptance. Omit non-material ideas; no opportunity means no separate applicability/no-op report. Do not add a universal excellence checklist or exploration round. An unresolved safety/authority conflict still follows Open Questions.
8. Ask Design Interrogation questions only for unresolved intent that changes requirements, architecture, workflow, API, persistence, validation, execution safety, or user purpose. Evidence class alone does not make an open question blocking.
9. Normalize stable obligations with supported IDs/kinds/full text once at the relevant root or node. Author both views: `business_flow` retains bounded model-origin or captured CodeGraph-origin targets, expected behavior, available observations and optional agent-classified gaps; `implementation_flow` links the solution approach to business targets/gaps without becoming a task schedule. A reusable entity and its flow occurrences have distinct IDs. Optional containment is acyclic; directed branches/loops retain conditions. Use optional meaningful I/O, exact producer-output references and context only where useful; grouping nodes need no invented I/O/ADR/question. Preserve knowledge polarity/classification, unresolved questions, global scope and knowledge disposition. Material relation/decision/I-O constraints must enter allocated obligations; attachments and model updates cannot expand authority.
10. Decide execution-workspace policy without provisioning it:

```yaml
execution_workspace:
  isolation: required | preferred | existing
  profile: default | <named-profile>
  cleanup: after_integration | manual
```

Use `existing` for small/manual work, `preferred` for autonomous multi-task work, and `required` for risky large features or migrations unless evidence supports another choice.

Specification repair remains pre-execution authoring: plan and specification revisions do not consume post-execution review rounds. A residual specification created for forced closure preserves unresolved claims and clean source-baseline identities; it does not reopen the exhausted flow or authorize another review round.

11. Materialize the current artifact through `scripts/orch.py write-spec`. Supply semantic YAML; the specification family schema owns structural fields, canonical `.work-bundle/orchestration/spec/active/<id>.spec.yaml` location, parsing, atomic writes, and the derived index. A caller explicitly supplying supported Markdown retains that representation for compatibility through the same writer; no flag or forced conversion is needed. Never create both forms for one identity. Repair the active specification at the same canonical identity and return it to `draft`; allocate a new identity only for a genuinely distinct specification, never for an intermediate review revision. Do not select a filename or copy a legacy specification path.

Apply `orch-artifact-authoring` for creation and malformed-active repair. Do not directly create or edit canonical YAML/Markdown under `.work-bundle/orchestration/`, including bootstrap repair. Supply corrected semantic input to `write-spec`; target-affecting conflicts remain prewrite refusals. If the target is applied with `index_effect: stale`, report the unrelated sibling diagnostics and repair each sibling through its own writer before the existing family index rebuild.

## Independent semantic review

For initial qualification, give the exact candidate, original user purpose, accepted authority, and current workspace evidence to a distinct reviewer agent. The reviewer provides an advisory assessment of whether the specification:

- matches the user purpose and accepted authority;
- covers all requirements, constraints, interfaces, acceptance criteria, validation targets, and open questions;
- resolves material conflicts without promoting non-authority evidence;
- uses the current specification family and workspace-root anchor; and
- stays within scope without absorbing later implementation stages.

The controller/orchestrator assesses the advice and owns qualification, repair routing and continuation. For a repair, assess what authority actually changed. A material change needs distinct advice on the complete affected authority closure: the corrected obligations, applicable purpose/decisions, interfaces, acceptance/validation and affected consumers. Global changes expand that closure to the complete specification. A textual-delta-only check cannot qualify changed meaning; unaffected advice and historical acceptance remain valid.

For editorial correction, mechanical publication or recording unchanged accepted content, the controller may reuse still-applicable advice after comparing the exact current candidate and relevant evidence with what was assessed. Record the brief impact/reuse rationale in existing context, not a new record. If semantic equivalence or coverage is uncertain, obtain affected-closure advice. Native `write-spec` still returns content updates to `draft`; the controller explicitly requalifies through `set-spec-status` when the current semantics and required advice support it. A draft reset alone neither requires another review call nor invalidates historical acceptance. Do not rewrite old reviews or rebind stale freshness identities.

Supporting evidence supplies observations, not the semantic decision. Missing ceremony is not a finding unless it makes authority ambiguous, unsafe, unreadable or impossible to assess.

## Semantic convergence

Use `dev-semantic-convergence` with these lenses:

- user-purpose coverage;
- authority and evidence support;
- requirement, constraint, and open-question consistency;
- impact radius;
- material impact coverage and traceability to stable obligations;
- surfaced options' dispositions, accepted obligations and unaccepted-scope exclusion, when present;
- Knowledge Base Update disposition;
- execution-workspace policy when applicable.
- outline role, current-stage completeness and explicit future uncertainty when grouped;
- affected-stage amendment, settlement and knowledge timing when grouped.

Repair only discovered defects and view again. Keep concise convergence/impact reasoning in existing authoring context, outside the closed canonical YAML payload; no separate report or verbose per-round transcript is needed.

Compare existing content through these lenses; do not create separate views, empty sections or duplicate decision maps merely for convergence. Repository traversal stays with the caller, outside `dev-semantic-convergence`.

## Completion gate

Planning may proceed only after the controller qualifies the canonical specification `verified`, with converged semantics, resolved blocking questions, stable IDs and explicit `knowledge_disposition`. Record concise convergence/impact reasoning in existing authoring context; the closed YAML schema has no extra Quality Gate or semantic-loop payload field. Explicit historical Markdown keeps its supported body guidance. Set that disposition to `required` when the work establishes durable reusable decisions; specification authors do not write durable knowledge directly.

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-knowledge-gateway`: `rules/orchestration/orch-knowledge-gateway.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` when authoring or validating a residual specification for forced closure

Central `AGENTS.md` owns rule discovery and loading. Load the runtime rules above when their indexed conditions apply.

## Boundary

Follow `orch-orchestration-boundary`.

## Optional workspace semantic context

An independently authored workspace model is optional; it is not a prerequisite to a specification. Probe accepted purpose, contracts and selected evidence, then author repository roles/relations, capabilities/business branches and component responsibilities. Use `write-semantic-model --content-file <input> [--id <model-id>]`; inspect with `list-semantic-models` / `read-semantic-model`. Scoped graph reads return bounded v2 pages; follow the single `next_cursor` through deferred relation pages and retain graph/task generations separately. Specification roots leave tasks unloaded; request selected `read-spec-flow --scope task-links --view business|implementation --node-id <id>` pages when needed. `--scope node-view --node-id <id>` omits `--view` and resolves a unique declared view. Shared components keep one entity ID and cross-links. Captured CodeGraph evidence can source a spec directly without a model or live provider. Do not mirror symbol graphs, require full-workspace reconstruction, add per-node review or infer accepted architecture from extraction.

## Descriptive repository and product links

Declare optional `repository_ids` when the involved portable source members are known; absence means undeclared and `[]` explicitly means none. This describes involvement, not write authority or execution binding. Use existing semantic-input writers and the exact contract at `references/assets/orchestration/contract/artifact-presentation-v1.md`; do not infer links from prose, add justification forms or backfill historical records. Ordinary repairs retain omitted existing metadata; explicit empty lists clear it.

## Self-check

- [ ] Canonical draft persistence and active repair used `scripts/orch.py write-spec`, with no direct canonical file edit, including bootstrap repair.
- [ ] Applied target and stale sibling projection outcomes are distinguished; sibling repairs use their canonical writers.
- [ ] The specification preserves the user purpose and only accepted authority shapes requirements.
- [ ] Requirements, constraints, interfaces, acceptance criteria, validation targets, conflicts, scope boundaries, and open questions are complete and mutually consistent.
- [ ] New ordinary authoring uses the canonical `.spec.yaml` family path; explicit historical Markdown remains supported, and the artifact contains no caller-authored structural override or filename.
- [ ] Repairs retained the canonical specification identity, returned its qualification to `draft`, and did not create intermediate revision copies.
- [ ] Initial or materially changed authority received distinct advice on the complete relevant scope; the controller assessed its sufficiency. Qualification-neutral reuse has a current evidence-backed rationale, with no stale rebinding or rewritten history.
- [ ] Material relations and surfaced options are resolved and traceable to obligations without redundant forms or no-op reports.
- [ ] The quality gate, semantic loop, execution-workspace policy, and Knowledge Base Update disposition agree.
- [ ] Optional grouping reserves then creates/selects an ordinary spec; future roadmap rows contain no executable task DAG, phase-delivery requirement or whole-outline freshness gate.
- [ ] A mixed stage's controller-chosen path consumes the same ordinary scope; light execution imports no full-plan ceremony and v1 remains unchanged.
