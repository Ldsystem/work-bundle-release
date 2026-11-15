# Specification authoring: current YAML and supported v1 history

New ordinary and stage specifications use catalog 15 `specification-v3` (serialized 2) at `.work-bundle/orchestration/spec/{state}/{id}.spec.yaml`. The reusable graph/authority contract and representative data are [Semantic flows](semantic-flow-v1.md) and `semantic-flow-example.yaml`. Released v1/v2 schemas and stored Markdown remain unchanged and readable.

Use `scaffold --family specification-v3` for editable semantic YAML, then `write-spec --title <title> --purpose <purpose> --component <component> --content-file <input> [--id <id>]`. The native writer owns artifact type/version, ID, qualification, dates, canonical location, atomic persistence and indexes. Capture original `initial_user_purpose` and provisional `requirement_breakdown` immediately; write the draft as soon as its required meaningful semantics exist. Never invent nodes or persist scaffold placeholders to satisfy the schema. Bounded evidence revises that same draft input and canonical identity.

Retain five-field `truth_basis`, global `scope`/non-goals, execution policy and `knowledge_disposition`. Define load-bearing requirements, constraints, interfaces, acceptance and validation once as supported stable `obligations` with full text. Accepted `source_knowledge` uses explicit stable `{id: AUTH-NNN, path, constraint}`; preserve classification/polarity for non-authority evidence in optional context. Material unknowns retain scope, source, blocking judgment, required resolution and advised options; no new question lifecycle follows.

Author `business_flow` as expected behavior over a bounded authored-model or captured CodeGraph basis, with retained source-node identity, available observations and optional agent-assessed gaps. Author `implementation_flow` as the linked solution approach, not a task schedule. Entity IDs and occurrence IDs differ; directed branches/loops are valid while containment is acyclic. A live model/provider is optional and cannot enlarge accepted authority. Optional meaningful context, I/O and exact producer-output references need no empty sections or duplicate normative text. Task links/products remain in their task/result or lightweight owners.

Existing controller qualification, independent advice, affected-closure repair, execution-workspace, archive/consumer protection and historical acceptance rules below still govern. YAML qualification is the controller's `set-spec-status --status verified` decision; do not add unsupported quality-gate/semantic-loop keys to the closed payload. Keep concise convergence reasoning in existing authoring context. A passing writer, graph or index establishes no semantic verdict or model completeness.

## Explicit historical Markdown compatibility

The following v1 front matter/body guidance applies only when a caller explicitly supplies supported Markdown, including existing active repair. Use the same `write-spec`; there is no legacy flag, forced conversion or parallel family authority. Its path remains `.spec.md` and list-order AUTH aliases retain their historical behavior. Never store both formats at one family/ID/namespace. Body headings and optional examples below are not mandatory sections for new YAML. Scripts do not turn headings into semantic nodes. Selected `convert-flow-artifacts --input-file <mapping> --dry-run|--apply` requires agent-authored mapping, exact source basis and existing pin/collision guards; keep pinned or archived history in its supported form.

---
artifact_type: specification
schema_version: 1
id: spec-YYYYMMDD-001
title: [Concise Title Describing the Specification's Focus]
project: <project-slug>
status: draft
date_created: [YYYY-MM-DD]
last_updated: [YYYY-MM-DD]
purpose: [Concise implementation purpose]
component: [Owning component or bounded surface]
source_knowledge:
  - path: .work-bundle/knowledge/notes/...
    constraint: [task-relevant accepted decision or constraint]
related_handoffs: []
version: [String or number, e.g., "1"]
tags: [] # Required array; may be empty
execution_workspace:
  isolation: required|preferred|existing
  profile: default
  cleanup: after_integration|manual
---

The immutable `specification-v1` schema owns this structural front matter. The agent supplies the human-readable semantic body and semantic metadata, while `scripts/orch.py write-spec` owns family, schema version, identity, qualification, timestamps, canonical `.work-bundle/orchestration/spec/{state}/{id}.spec.md` location, atomic write, lifecycle movement, and index projection. Caller-authored structural overrides and filenames are invalid.

Every displayed front-matter key is required, including `last_updated`, `version`, `tags` and `execution_workspace`. Empty `tags`, `source_knowledge` and `related_handoffs` arrays are valid. A stage specification uses this same contract unchanged; its sole outline association is the outline row's `specification_id`, not child metadata. Load `outline-specification-v1.md` only for grouped authoring.

`write-spec` updates an existing active specification at its canonical identity and conservatively returns content updates to `draft`. Allocate a new identity only for a genuinely distinct specification. Initial qualification requires distinct advisory review of the complete current specification against user purpose, accepted authority and workspace evidence; the controller owns qualification.

For material repairs, the controller identifies the complete affected authority closure: corrected obligations, applicable purpose/decisions, interfaces, acceptance/validation and affected consumers. Distinct advice assesses that closure, not merely changed passages. Global changes require complete-specification coverage; unaffected advice and historical acceptance remain valid. For editorial/mechanical updates or recording unchanged accepted content, the controller may reuse applicable advice after comparing the exact current candidate and relevant evidence with the assessed authority. Record a brief impact/reuse rationale in existing context; uncertainty requires affected-closure advice. Then explicitly requalify through `set-spec-status` when supported. Scripts do not decide semantic equivalence, and a draft reset alone does not require another review. Old reviews, freshness bindings and historical acceptance are not rewritten.

Archive location is separate from qualification and implementation outcome. The controller declares closure; direct `set-spec-status --id <id> --status archived` requires `verified` or `superseded` and no active consumer. A draft refuses with guidance to settle disposition first, without choosing it. Full/group finalizers retain their existing explicit closure and may preserve incomplete descendants. For a later explicit retirement decision, `set-spec-status --id <id> --status superseded` also works at the archived location: only status and `last_updated` change, the body and other field values remain intact, and the existing index is rebuilt. Retry is idempotent; index failure reports the applied metadata effect separately. Archived content authoring, requalification and reopening remain forbidden; historical acceptance is not rewritten or replayed.

The front-matter `source_knowledge` contains accepted authority only, as established by bounded retrieval and Source Context reconciliation. Each accepted entry carries a provenance `path` and the already-reconciled task-relevant `constraint`. Candidate, background, blocked, and superseded knowledge remains classified in Source Context or Open Questions and must not appear in this carried-authority list. Downstream planning allocates deterministic `AUTH-NNN` aliases by list order so executor packets remain traceable without exposing knowledge paths. The compiler resolves each allocated alias to `AUTH-NNN: <carried constraint>` in the task brief and review package.

# Introduction

[A short concise introduction to the specification and the goal it is intended to achieve.]

## 1. Purpose & Scope

[Provide a clear, concise description of the specification's purpose and the scope of its application. State the intended audience and any assumptions.]

## 2. Definitions

[List and define all acronyms, abbreviations, and domain-specific terms used in this specification.]

## 3. Initial Shell

Before any long evidence gathering, create the specification shell with front matter and these required placeholders:

- `Initial User Purpose Evidence`
- `Draft Requirement Breakdown`

`Initial User Purpose Evidence` must be derived only from the current user request and visible supplied artifacts. `Draft Requirement Breakdown` is provisional and must be revised after bounded evidence gathering; it must not be silently replaced.

## 3.1 Project Metadata Preflight

After the initial shell exists and before broad repository evidence gathering, record project metadata preflight for each target source repository that can affect the specification.

Required evidence:

- `.work-bundle/project.yaml` availability and `metadata_version`.
- Source repository `id`, device-bound project root, Git capability, portable default branch, device-observed branch/HEAD, live branch/HEAD, and accepted-baseline status when Git-backed.
- Registry locator consistency when the bootstrap-resolved project registry is used.
- CodeGraph support, `.codegraph/` marker presence, index status, synced commit when available, and `no-index` or `not-indexed` fallback when absent.

If metadata is missing, inaccessible, contradictory, stale in a way that affects evidence trust, branch mismatched, or CodeGraph metadata is inconsistent, add a blocking open question before collecting extended repository evidence.

Metadata blockers may block source inspection, impact traversal, planning, or execution trust. They must not block bounded durable-knowledge gateway retrieval when the knowledge base and gateway tooling are accessible; record that retrieval as classification-only until repository trust is restored.

## 4. Source Context

[Record the evidence used before drafting. Include durable knowledge gateway results grouped by `authority`, `candidate`, `background`, and `blocked`, plus current repository evidence with path, role, and relevance. Durable knowledge discovery for specification creation must be neutral and cross-stage: record neutral query anchors, candidate sources or retrieval gaps, and the active retrieval policy as classification/output intent rather than a discovery-stage filter. Only `authority` durable knowledge may shape requirements, constraints, acceptance criteria, or downstream tasks.]

Source Context must include project metadata preflight evidence or a blocking open question that explains why metadata preflight could not establish a trustworthy branch, commit, registry, and CodeGraph baseline.

For WorkBundle project specifications, Source Context must include related active defect registry evidence when the current scope matches active defects. Each included defect records ID, severity, deviation summary, related scope, required resolution, and expected review closure. Exact-current-work conflicts may be specification-owned instead of requiring separate new defect evidence.

When no supporting authority note exists for the user purpose, record the retrieval gap and analyze the purpose from user input and repository evidence. Use Design Interrogation only for unresolved design intent that cannot be answered from current evidence.

When material non-authority evidence appears, record agent-owned polarity and materiality classification as supporting, opposing, constraining, unresolved/open-question, obsolete/replaced, or irrelevant-with-reason evidence. Candidate, background, blocked, opposing, stale, draft, or proposed evidence must remain non-shaping unless resolved by the user or promoted by accepted authority. Blocking status depends on unresolved impact to requirements, architecture, workflow, policy, API, persistence, validation, execution behavior, or user-purpose safety.

### 4.1 Design Interrogation

[Required when user intent is under-specified, repository evidence conflicts, or no supporting note exists and the purpose cannot be resolved from current evidence.]

- **Trigger**: no-supporting-note|under-specified-purpose|repository-evidence-conflict|none
- **Question**: Ask one design question at a time.
- **Recommended answer**: Provide the advised answer and rationale.
- **User resolution**: Record accepted answer or unresolved.
- **Evidence conclusion**: Record any accepted conclusion as specification evidence.

### 4.2 Impact Decisions

Before verification, establish one bounded current-state impact basis covering the requested surface, material producers/dependencies, consumers, validation and relevant dirty work. A relation is material only when its disposition could change an obligation, interface, user-visible/contractual outcome, architectural boundary, quality/validation target or scope.

Resolve each material relation in existing Source Context, requirements or a compact table: include its effect in stable authoritative obligation IDs, exclude it with evidence and reason, or raise a blocking Open Question. User omission alone is not an exclusion reason. A concise reference to the applicable requirement or criterion is sufficient; separate relation IDs, YAML `impact_decisions` and `projects_to` maps are optional representations, not extra obligations. Existing records need no conversion.

Keep a brief searched boundary and stopping reason in existing context, even when no material relation is found; do not create an empty relation inventory. Stop when more exploration cannot change those surfaces. Use targeted history or additional knowledge only for contradictory evidence, unresolved ownership, material regression/causality or a suspected governing legacy decision.

### 4.3 Excellence Applicability

Consider evidenced improvements during ordinary design. Surface only options that could materially change the authority surfaces above. Keep enough evidence, user value, cost/risk and disposition to explain each surfaced decision in existing context; prose or a table is sufficient. Unanswered options remain deferred. Accepted options must become stable authoritative obligations with a clear connection to the decision. Unaccepted proposals remain traceable but cannot enter plans, executor briefs or acceptance obligations; proposal IDs such as `EXC-*` are not executable authority.

Omit non-material ideas. When no material opportunity exists, omit the applicability report, empty section or no-op result. Existing structured proposals remain readable without conversion. Do not add a universal checklist, separate exploration/review round or lifecycle stage. Optional proposals do not block, except where an unresolved safety/authority conflict independently requires resolution under Open Questions. Agents judge materiality and sufficiency; scripts do not.

## 5. Requirements, Constraints & Guidelines

[Explicitly list all requirements, constraints, rules, and guidelines. Use bullet points or tables for clarity.]

- **REQ-001**: Requirement 1
- **SEC-001**: Security Requirement 1
- **[3 LETTERS]-001**: Other Requirement 1
- **CON-001**: Constraint 1
- **GUD-001**: Guideline 1
- **PAT-001**: Pattern to follow 1
- **REQ-SHELL-001**: Create the specification shell before extended evidence gathering, and keep `Initial User Purpose Evidence` and `Draft Requirement Breakdown` visible in the generated artifact.
- **REQ-SHELL-002**: Derive initial user-purpose evidence only from the current user request and visible supplied artifacts.
- **REQ-SHELL-003**: Revise draft requirements after bounded evidence gathering instead of silently replacing them.
- **REQ-META-001**: Run project metadata preflight after shell creation and before broad repository evidence gathering; block on missing metadata, branch mismatch, stale baseline affecting evidence trust, registry contradiction, or inconsistent CodeGraph state.
- **REQ-KG-001**: Run bounded durable-knowledge gateway retrieval for material new findings or requests even when repository metadata blockers prevent source inspection, provided the gateway is accessible.
- **REQ-DEF-001**: For WorkBundle project scopes, inspect related active defect registry evidence and carry matching defects into Source Context or Open Questions with review closure expectations.

## 6. Interfaces & Data Contracts

[Describe the interfaces, APIs, data contracts, or integration points. Use tables or code blocks for schemas and examples.]

## 7. Acceptance Criteria

[Define clear, testable acceptance criteria for each requirement using Given-When-Then format where appropriate.]

- **AC-001**: Given [context], When [action], Then [expected outcome]
- **AC-002**: The system shall [specific behavior] when [condition]
- **AC-003**: [Additional acceptance criteria as needed]
- **AC-SHELL-001**: Given a new specification request, when the artifact is created, then the shell exists first with front matter plus `Initial User Purpose Evidence` and `Draft Requirement Breakdown`.
- **AC-SHELL-002**: Given bounded evidence gathering completes, when the draft is updated, then the original draft requirement breakdown is revised rather than erased without trace.

## 8. Test Automation Strategy

[Define the testing approach, frameworks, and automation requirements.]

- **Test Levels**: Unit, Integration, End-to-End
- **Frameworks**: MSTest, FluentAssertions, Moq (for .NET applications)
- **Test Data Management**: [approach for test data creation and cleanup]
- **CI/CD Integration**: [automated testing in GitHub Actions pipelines]
- **Coverage Requirements**: [minimum code coverage thresholds]
- **Performance Testing**: [approach for load and performance testing]

## 9. Rationale & Context

[Explain the reasoning behind the requirements, constraints, and guidelines. Provide context for design decisions.]

## 10. Dependencies & External Integrations

[Define the external systems, services, and architectural dependencies required for this specification. Focus on **what** is needed rather than **how** it's implemented. Avoid specific package or library versions unless they represent architectural constraints.]

### External Systems
- **EXT-001**: [External system name] - [Purpose and integration type]

### Third-Party Services
- **SVC-001**: [Service name] - [Required capabilities and SLA requirements]

### Infrastructure Dependencies
- **INF-001**: [Infrastructure component] - [Requirements and constraints]

### Data Dependencies
- **DAT-001**: [External data source] - [Format, frequency, and access requirements]

### Technology Platform Dependencies
- **PLT-001**: [Platform/runtime requirement] - [Version constraints and rationale]

### Compliance Dependencies
- **COM-001**: [Regulatory or compliance requirement] - [Impact on implementation]

**Note**: This section should focus on architectural and business dependencies, not specific package implementations. For example, specify "OAuth 2.0 authentication library" rather than "Microsoft.AspNetCore.Authentication.JwtBearer v6.0.1".

### 10.1 Execution Workspace Policy

Choose policy only; specification creation does not provision a worktree.

- `existing` for small or manual work that can safely use the accepted checkout.
- `preferred` for multi-task autonomous work that benefits from isolation.
- `required` for risky large features or migrations.
- Name the hydration profile and cleanup policy. Planning carries them into task and executor context; execution owns selection, preparation, hydration, and provenance.

These policies describe execution, not the permanent source member's Git shape.
`required` binds a distinct checkout and branch; a permanent linked worktree is
not enough. Name the controller's actual choice in existing context, reuse one
environment for coherent sequential tasks, and isolate or serialize concurrent
writers. No additional artifact or per-task checkout follows from the policy.

Specification authoring and repair are pre-execution activities: plan and specification revisions do not consume post-execution review rounds. A forced-closure residual specification records unresolved product claims and portable clean source-baseline identities; it remains active blocker evidence and does not authorize reconciliation, executor repair, or another review round for the exhausted flow.

## 11. Open Questions

[List unresolved decisions, uncertainty, conflicts, and material non-authority evidence that affects requirements, architecture, workflow, API, persistence, validation, execution behavior, or user purpose.]

Every open question must include:

| Field | Required |
| --- | --- |
| ID | yes |
| Question or uncertainty | yes |
| Related scope | yes |
| Source | yes |
| Blocking | yes |
| Required resolution | yes |
| Advised options | yes |

Candidate, background, blocked, draft, proposed, stale, opposing, or otherwise non-authority durable knowledge must not become accepted requirement text without resolution. Record material evidence as rationale, traceability, conflict evidence or Open Questions. Assess related active defects against actual scope and accepted decisions; their registry status alone does not establish a blocker. Block only dependent work whose unresolved decision affects correctness, scope, interface, safety or capable qualification; continue independent settled work.

## 12. Knowledge Base Update

[Record whether this specification is expected to produce durable project knowledge without instructing agents to write durable notes directly.]

- **Disposition**: required|not-needed|blocked
- **Expected durable conclusions**:
  - [List candidate durable conclusions or `None for this specification scope.`]
- **Evidence sources**:
  - [List expected implementation, validation, handoff, or source evidence.]
- **Responsible follow-up**: [Record the approved follow-up path or `none`.]
- **Blocks review/archive**: yes|no
- **Rationale**: [Explain why the disposition applies.]

Set disposition to `required` when accepted Design Interrogation conclusions establish new durable orchestration policy, workflow design, or reusable process behavior.

Do not instruct specification authors or executors to write durable knowledge directly. Standalone archive keeps its existing knowledge-return requirements. For a grouped stage, the closure controller owns approved follow-up; pending or blocked knowledge does not veto product acceptance, safe binding release or already-authorized continuation. Group closure records completed/not-needed return or a truthful deferred disposition through that owner.

## 13. Examples & Edge Cases

    ```code
    // Code snippet or data example demonstrating the correct application of the guidelines, including edge cases
    ```

## 14. Validation Criteria

[List the criteria or tests that must be satisfied for compliance with this specification.]

- The generated specification includes front matter and a shell created before extended evidence gathering.
- The generated specification includes `Initial User Purpose Evidence` sourced from the current user request and visible supplied artifacts only.
- The generated specification includes `Draft Requirement Breakdown` and revises it after bounded evidence gathering.
- The specification remains self-contained and does not require broad repository exploration before the shell exists.
- The source context records neutral cross-stage retrieval anchors or a retrieval gap, and any named retrieval policy is used only for classification/output grouping.
- The specification carries accepted authority context forward so downstream planning and execution do not need to read `.work-bundle/knowledge/`.
- The specification records metadata-v4 portable topology, device-local branch/HEAD observations, live branch/HEAD, accepted-baseline status, and CodeGraph no-index fallback when applicable.
- Initial qualification receives distinct advice on the complete specification; material repairs receive complete affected-authority assessment. The controller compares qualification-neutral updates with prior assessed authority before reusing advice and requalifying. Required evidence and freshness bindings remain current.
- Supporting evidence, tests, doctors, indexes, handoffs, receipts, and knowledge state provide evidence but do not issue the semantic verdict.
- The specification does not encode artifact-version counting as post-execution review policy; any residual forced-closure specification preserves unresolved claims without reopening product work.
- WorkBundle project specifications record related active defects and expected review closure when applicable.
- Material non-authority or opposing evidence is visible without shaping requirements unless resolved by user decision or accepted authority.

## 15. Quality Gate

Quality gate: verified|blocked

Checked:

- user purpose coverage
- durable knowledge classification
- current repository contract coverage
- affected-file coverage
- assumptions and alternatives
- open questions

Semantic convergence lenses:

- user-purpose coverage
- authority and evidence support
- requirement, constraint, and open-question consistency
- impact radius
- material impact decisions and traceability to stable obligations
- surfaced options' dispositions and exclusion from authority until accepted, when present
- Knowledge Base Update disposition
- execution-workspace policy when applicable

```yaml
semantic_loop:
  result: converged | blocked
  rounds: 2
  repaired:
    - missing or contradictory item
```

Use `dev-semantic-convergence` on existing content: repair only discovered defects and view again. An unchanged view converges; a blocking question keeps the quality gate `blocked`. Lenses do not require separate reports, empty sections or duplicate decision maps.

## 16. Related Specifications / Further Reading

[Link to related spec 1]
[Link to relevant external documentation]

Optional `repository_ids` describe involved source members; see [Artifact presentation metadata](artifact-presentation-v1.md). Current compatible extension schemas preserve existing serialized versions and do not require historical backfill.
