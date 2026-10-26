# WorkBundle Orchestration Workflow

WorkBundle separates semantic judgment from schema-owned mechanics. Agents interpret user purpose, accepted authority, product correctness, findings, qualification, and acceptance. Scripts validate schema, identity, bindings, canonical paths, scope safety, lifecycle transitions, stored bytes, and disposable index projections.

## Shared foundation

Resolve metadata-v4 workspace and repository authority before source work. Establish one Truth Basis containing purpose, as-is evidence, decision authority, expected delta, and conflict status. Use one bounded knowledge gateway before lightweight planning; execution consumes carried authority and does not retrieve durable knowledge.

Canonical artifacts are authority. Derived indexes are regenerable projections. Validate all necessary structural facts before authoritative mutation. After creation, perform only lightweight integrity/postcondition checks and truthfully report unavoidable partial effects.

For registered outline, specification, root-plan, phase, task, executor-result, implementation-review, accepted-result, and final-review families, use semantic payload → `scripts/orch.py write-outline`, `write-spec`, `write-plan`, `write-phase`, `write-task`, `write-executor-result`, `write-implementation-review`, `write-accepted-task-result`, or `write-final-workflow-review`; bounded task amendment uses `amend-task`. Apply the single `orch-artifact-authoring` policy: no direct canonical YAML/Markdown creation/editing, including malformed-active bootstrap repair. Target-affecting identity/path/lifecycle/binding/current-state conflicts refuse before mutation. An applied valid target with unrelated invalid siblings may report `index_effect: stale` and exact `index_diagnostics`; repair each sibling through its own writer and rebuild the family projection. This outcome does not issue a product verdict or authorize direct edits. Unregistered specialized reader documents retain their existing owner.

## Specification

The outline family uses `write-outline` under the same canonical writer policy.

The agent authors complete specification semantics. The schema-backed writer owns structural fields, canonical location, immutable family identity, lifecycle movement, and index projection. A distinct reviewer advises on user-purpose alignment, authority, requirement/constraint/interface/acceptance coverage, conflicts, open questions, and scope. The controller/orchestrator assesses that advice and owns specification qualification.

Initial specification qualification covers the complete candidate; material repair review covers the complete affected authority closure, expanding globally only when authority is global. The specification contract permits controller-assessed reuse of applicable advice for qualification-neutral publication/editorial updates, with explicit requalification after the writer's draft reset. Preserve historical acceptance and exact freshness bindings. Resolve material impacts and surfaced opportunities concisely in existing content and stable obligations; no separate YAML map, no-op opportunity report or duplicate convergence view is required.

Choose the lightest useful form from the accepted outcome: a lightweight task plan for bounded settled work, the ordinary full spec/plan flow for settled coordinated work, or optional adaptive grouping when later scope remains uncertain. An outline owns overall intent and a coarse revisable roadmap; each selected stage uses unchanged `specification-v1` with complete local obligations. Phases remain internal plan boundaries and need no independent delivery.

For grouped authoring, load `contract/outline-specification-v1.md`: write a draft outline with a proposed specification-ID reservation through `write-outline`, write the ordinary concrete spec, then select the stage and qualify both before planning. One independent assessment may cover this coherent pair. Plans bind only the concrete `source_spec_id`; future roadmap rows authorize neither tasks nor execution. Workers consume normal bound packets.

Explicit mixed grouping uses `outline-specification-v2` and its contract, preserving v1 producers/callers. The controller selects each stage's `execution_path` from current settledness and coordination needs. Both paths use ordinary stage specs. A light stage carries qualified context into one disposable development plan, receives direct product advice, and records the controller's compact outcome through `settle-lightweight-stage`. It adds no full plan tree, result/review records, repeated gateway, final auditor or Git-clean acceptance gate. A full stage keeps the ordinary flow below. Future selection stays provisional.

## Planning

The agent authors root-plan, phase, and task semantics from a verified specification. Each artifact cites exact source IDs. The plan assigns ownership, dependencies, write scopes, task-local methodology, validation capability, and completion criteria. Static admission may report structural and graph facts but cannot qualify the plan. A distinct reviewer advises on the accuracy, completeness, decomposition, and executability of the complete current tree for initial/global qualification or the complete affected authority closure for a bounded repair; the controller/orchestrator assesses that advice and owns qualification.

Repair current plan content at the existing canonical plan, phase, and task identities. Do not create active copies for intermediate review revisions. Return a verified plan to draft before child-content repair. A bounded task repair refreshes only the amended task's compiled brief, preserves unaffected qualified regions and briefs, and reviews the complete affected authority closure against its allocated specification obligations and bounded source evidence. A textual-delta-only check cannot qualify repaired content; a global root-plan or cross-plan-authority repair still requires complete-tree review.

Apply `orch-artifact-authoring` for bounded execution packets, phase boundaries, stable parallel seams, and the smallest sufficient development runtime. One production owner may have several ordered tasks; ownership alone does not determine packet size. Allocate essential validation and applicable methodology to each packet. Under `verification-evidence-before-claim`, account for setup, build/signing, startup, diagnosis, cleanup, and review cost; optional work does not become an acceptance obligation. Keep necessary expensive observations and strict dependency/accepted-predecessor ordering for overlapping writes.

Disposable task briefs and lightweight development plans compile accepted authority for execution. They are not durable semantic authority.

## Execution and executor results

Use the native worktree/navigation procedure in `skills/orch-execute-plan/SKILL.md` for both full and lightweight execution. Supported authorized source baseline preparation and carried graph context are separate from the bound execution checkout and its complete current Git/source frontier. Exact provenance admits configured external runtime roots; local indexing remains controller-selected, and existing owned-worktree policy governs cleanup.

The controller states the actual execution checkout in existing context before dispatch. A permanent member worktree is not feature isolation: `required` uses a separate checkout/branch; `preferred` permits justified reuse. Sequential tasks may share that environment; concurrent writers isolate or serialize. Preparation does not rebind task packets, and no extra isolation artifact or acceptance step is needed.

Before serial dispatch into a shared checkout, stop the predecessor's executor. Admission can retain an accepted ancestor's binding unchanged when the same-plan dependency acceptance matches its current authority and binding start, with no outstanding repair/review owner or later ownership transition. This does not release ownership or authorize an old executor to resume over its successor; unrelated, unaccepted or stale same-path writers still refuse.

For an active same-owner task amendment, current qualified canonical task scope governs execution; regenerate its brief before dispatch. The runtime binding's `write_scope`/`forbidden_scope` are initial capture snapshots, not competing scope authority. Retain the binding, original baseline and ownership when the task, owner, repository and execution identity stay unchanged and the amended scope is qualified and safe. Do not renew, relocate or patch the binding merely to synchronize those snapshots. Released-task resumption remains a different operation requiring the existing explicit fresh-binding renewal. Completion and acceptance use current task authority and actual task-caused changes, preserving unaffected predecessor work.

Executors consume accepted task authority and use its essential checks, scope, and stopping conditions under `verification-evidence-before-claim`. Methodology follows the actual change and capable oracle. In-scope fixture iteration stays in that task; product/oracle or effect-scope changes return to the controller. Executors report facts, not acceptance.

After execution, create one canonical `executor-result-v2` under the catalog-selected result location. It records implemented scope, changed paths, focused validation observations, unresolved product blockers, task fit, repository/CodeGraph facts, delegation, and knowledge disposition. Necessary structural and binding checks occur before mutation. Repair the active result at the same identity; do not retain intermediate revision copies.

## Direct implementation review

Freeze an exact commit or worktree candidate using a path-sorted changed-path manifest. For a task review, a distinct reviewer compares the actual candidate with the complete current task authority closure—named specification requirements/decisions, applicable root/phase authority, complete task/dependencies, accepted dependency results, connected ownership/interfaces, edge/failure behavior, and capable focused observations. An integrated review compares the exact candidate with every planned feature and acceptance obligation in the complete plan tree.

`build-implementation-review-candidate --kind commit` requires `--candidate-commit` (`candidate_commit` in the builder API) to identify the reviewed commit bytes. `--kind worktree` requires `--base-commit` (`base_commit` in the API) for the real worktree baseline and deleted-path admission. Supply exactly the input for the selected kind; the baseline option is not a commit-mode alias. Supported persisted v2/v3 targets retain `target.base_commit`: it stores the candidate commit in commit mode and the baseline in worktree mode. Current readers select the corresponding builder argument without rewriting active records.

The reviewer issues an advisory `accept`, `repair`, or `blocked` assessment from product correctness. Passing tests cannot hide missing behavior. Missing or defective executor results, indexes, knowledge state, or controller ceremony are separate supporting-state defects unless they make the product ambiguous, unsafe, inaccessible, or impossible to review. Store new or repaired advice in the current canonical `implementation-review-v3`; task review freshness uses a source-addressed task authority closure—referenced specification semantics, applicable root/phase authority, complete task/dependencies and accepted dependency results, and connected ownership/interfaces—while integrated review freshness uses the complete plan tree. Unrelated specification prose, source records, plan allocation, or phase membership do not invalidate a task review. The current reader admits already-active v2 reviews without rewriting or replaying them so unrelated accepted work remains usable. Its `verdict` field is a recommendation, not orchestration authority. Product/oracle repairs receive complete affected-closure review at the same identity; routine fixture/state progress does not itself reopen acceptance. Canonical freshness still applies.

Reviewer execution may use read-only workspace isolation and transient provider diagnostics. Those operational facts do not become semantic or lifecycle authority and are not replayed by downstream consumers.

## Accepted continuation

After assessing the implementation review advice, the controller/orchestrator either routes repair/blocking or creates one canonical `accepted-task-result-v3`. It references the exact executor result, implementation review advice when required, current task-authority identity, validation outcomes, product identity, unresolved material defects, and knowledge disposition. Repair its active identity in place. Dependencies and final review consume this compact controller decision without redispatching the executor or reconstructing review history. The current reader admits already-active v1/v2 results unchanged; all new or repaired results use v3.

Optional writer-owned UTC `started_at` and `accepted_at` observations support a wall-clock estimate from binding creation to acceptance. Missing observations are unavailable and never an acceptance gate. Unchanged-product bookkeeping preserves the recorded acceptance instant. Only the v3 semantic accepted-dependency projection excludes these timing observations; v1/v2 dependency identity computation remains unchanged, and exact canonical references still use stored-record byte digests.

## Final workflow review

A distinct final auditor performs one compact advisory pass over plan/task coverage, controller-accepted implementation decisions, relevant current tests, unresolved material defects, final knowledge disposition/return, repository finalization facts, and truthful archive readiness. The auditor does not reread source for code quality or repeat implementation review. The controller/orchestrator assesses that advice and owns the closure decision.

Store or repair the controller/orchestrator closure decision at one active canonical `final-workflow-review-v2` identity. Its explicit final-v1 schema branch preserves supported existing reads. Deterministic finalization carries that supplied decision; standalone archive retains current baseline, archive-ready and knowledge-return requirements. Mechanical failure cannot manufacture or reinterpret a semantic decision.

The plan-bound final workflow record's `accepted_reviews` references exact task reviews carried by accepted task results. Its writer also attaches current integrated implementation reviews matching the same plan and final candidate, validating those references before storage. An integrated review remains plan-scoped, never masquerades as a task review, and does not change the plan's semantic identity or create an acceptance gate.

Complete standalone finalization with `finalize-reviewed-plan`: archive the source specification, complete plan tree and all canonical plan-bound results/reviews, including superseded or unaccepted evidence. Retain a specification still consumed by another active plan. Scripts own exact membership, destination checks, byte-preserving movement and index rebuilding; agents decide closure and assess observations. Under `rule-work-bundle-lifecycle-authority`, cleanup never deletes specifications, plans or orchestration evidence, including existing archives. Temporary worktree/build/cache cleanup is separate from record retention.

For an explicitly superseded standalone predecessor, use `set-plan-status --id <plan-id> --status archived` to retain its complete tree and evidence without requiring completed task acceptance or a final review. This leaves its specification active. Archive superseded predecessors before `set-spec-status --id <spec-id> --status archived`; the active-consumer guard remains binding. Grouped records retain the outline lifecycle. Retrying `finalize-reviewed-plan` with both its plan and final review already archived performs retention only: preserve historical acceptance, do not replay current source/specification freshness, and leave the specification to its current owner.

Before direct standalone specification archival, the controller settles its disposition: `verified` retains qualification of completed scope; `superseded` records explicitly retired intent. A direct draft archive refuses and asks the caller to settle the status first; it never infers implementation completion. Full/group closure uses its existing accepted/stopped/omitted decisions and preserves unfinished descendant fields. To record a later explicit supersession, `set-spec-status --id <id> --status superseded` may update an already-archived spec’s status/update metadata in place, preserving location, body, other field values and historical outcomes/acceptance. It neither reopens execution nor permits archived content edits or requalification.

Lightweight work retains its one runtime plan through `archive-task-plan --path <exact-workspace-relative-plan.md>` after completion; it gains no result/review artifacts or acceptance gate. Any completed standalone ordinary spec uses `set-spec-status --status archived`; grouped scope uses the outline finalizer below.

User-authorized finalization includes scoped local commits under `rule-work-bundle-repository-boundary`, unless explicitly excluded or forbidden by repository policy. Reuse valid implementation commits; commit accepted implementation first only where existing finalizer baseline checks require it. After archive movement and projection updates, commit the remaining owned changes, preserving unrelated work and excluding ignored runtime/protected/local-only data. Report commits or a concrete limitation. Finalization alone does not authorize push, PR, merge, release or installation. Readiness belongs to the controller's existing closure decision, not new states on each artifact.

For full grouped settlement, load `contract/final-workflow-review-v2.md`. The controller supplies accepted/stopped scope and safe delivery instructions; `finalize-reviewed-plan` releases bindings, records the exact final reference and reports `settled-retained`. A light stage instead stores its supplied accepted/stopped outcome and safe delivery in the existing row. Canonical grouped records stay active. Pending/blocked approved knowledge return does not veto product acceptance, safe release or authorized continuation. Existing cleanup policy may release temporary worktrees.

Accepted milestones remain amendable while active. Choose the current first owner: an integration task may adjust earlier source, or a demonstrated earlier defect may need ordinary in-place spec/plan repair. If the completion claim changes, reopen only that stage row as selected/closure null, reassess the affected closure and refresh its final reference. Only an old task that actually resumes requires exact released-binding fresh renewal; unaffected siblings retain acceptance.

The controller adjusts unresolved roadmap rows from accepted outcomes and available feedback, then authors the next concrete spec. At overall completed/stopped closure, `finalize-outline` archives exact grouped descendants, including unaccepted/superseded results and reviews, using latest terminal references and explicit omissions. It does not replay historical source HEAD, old task reviews or tests. No whole-program DAG, phase snapshot, bridge, runner or extra acceptance receipt is required.

## Knowledge disposition

Each meaningful validated move records `none`, `update`, `supersede`, or `reclassify`. Approved persistence is delegated to the appropriate `ks-*` owner. Orchestration never writes durable knowledge directly, and supporting knowledge state does not determine product qualification.

## Current command surface

- `scaffold`
- `write-outline`, `read-outline`, `list-outlines`, `set-outline-status`, `index-outlines`
- `build-task-brief`
- `write-executor-result`, `list-executor-results`, `transition-executor-result`, `index-executor-results`
- `build-implementation-review-candidate`
- `write-implementation-review`, `list-implementation-reviews`
- `write-accepted-task-result`, `list-accepted-task-results`
- `write-final-workflow-review`, `list-final-workflow-reviews`
- `finalize-reviewed-plan`
- `archive-task-plan`
- `finalize-outline`, `settle-lightweight-stage`
- `related --id <id> [--family <family>] [--plan-id <id>] [--phase-id <id>]`, `state`

The current catalog accepts result/review ID shapes `result-[a-z0-9][a-z0-9-]*`, `review-[a-z0-9][a-z0-9-]*`, `accepted-[a-z0-9][a-z0-9-]*`, and `final-[a-z0-9][a-z0-9-]*`. After the family prefix, use a lowercase letter or digit followed by zero or more lowercase letters, digits, or hyphens; dates and revision suffixes are optional.

`scaffold --family <family>` emits a read-only semantic-input envelope for precisely `outline-specification-v1`, `outline-specification-v2`, `specification-v1`, `plan-v1`, `phase-v1`, `task-v3`, `executor-result-v2`, `implementation-review-v3`, `accepted-task-result-v3`, and `final-workflow-review-v2`. Supply canonical parent bindings (`--source-spec-id` for a new root plan, `--plan-id` for descendants/reviews/results, `--phase-id` for a task, and an existing `--task-id` for task-bound results/reviews). For example, `scaffold --family task-v3 --plan-id plan-example --phase-id phase-example --task-id task-new --source-id REQ-001` resolves that named unit from the plan's active verified specification.

`related` and `state` derive their graph from canonical structured relationships, with artifact schema/version, reader schema, path/location, grouping and lifecycle facts. `related` returns artifacts, relationships, unresolved and diagnostics; `state` embeds that graph with counts and lifecycle. They do not read or write JSONL projections. Existing slim family indexes remain disposable; outline read/list/index envelopes add schema, path, location, group and roadmap facts without a new GUI ledger.

The output keeps writer CLI options in `invocation_inputs`, editable keys/placeholders in `semantic_input`, canonical source facts/prose in read-only `resolved_context`, and the actual reader's structural restrictions in `script_owned_fields`. Explicitly fill each placeholder and send only the semantic payload to the named writer; specification front matter also uses the filled `semantic_body`. Scripts validate identities and reference existence before output. Known task source obligations are copied into editable input. Scripts do not choose allocation, decomposition, verdicts, qualification or acceptance, and scaffolding never writes canonical artifacts or automatically supports new catalog families.

Use `scaffold --family implementation-review-v3 --plan-id plan-example --task-id task-example` to retrieve the task authority closure, or omit `--task-id` for the integrated plan tree identity. The scaffold publishes the exact canonical `authority_identity: {id, sha256}` in `resolved_context` and semantic input, and fills the known `scope` and `specification_id`. The review writer consumes those values; unknown or ambiguous canonical targets refuse before output. This authority identity covers canonical instructions and is distinct from the source-candidate `target`.

An implementation-review scaffold exposes the persisted target's `kind`, `base_commit`, `manifest`, and `sha256` as semantic input placeholders. The agent supplies the exact candidate target and authors the review; the scaffold does not build the target or generate product review or acceptance.

## Optional planning records

Agendas capture explicitly requested decisions, ideas and todos; sprints optionally group agendas and specifications. Neither is required before direct, lightweight or full execution. Specifications remain execution roots. Closing or archiving a planning record never accepts or archives its linked work.

`skills/orch-manage-planning/SKILL.md` owns the concise capture/group/history procedure. An early idea needs no knowledge leaf, structural-value argument or formal specification. Spec-local Open Questions stay local; an agenda may link a draft/verified spec or resolve without implementation. Separately authorized durable conclusions remain knowledge-owned.

Use `orch.py scaffold --family agenda-v1` or `--family sprint-v1` for editable semantic input, then `write-agenda` / `write-sprint --content-file <input>`. Creation may allocate an ID; updates require `--id` and the current `--expected-digest` returned by `get-agenda` / `get-sprint`. `list-agendas` / `list-sprints` support state/status and bounded offset/limit filters; agendas additionally support kind/tag and sprints support member-id. Reads return current reference observations, including unavailable links, from canonical records rather than indexes.

After the caller supplies terminal status (`resolved|dismissed` for agenda; `closed` for sprint), `archive-agenda` / `archive-sprint --id <id> --expected-digest <digest>` moves only that record. `index-agendas` / `index-sprints` rebuild disposable projections. Canonical contracts are `agenda-v1.md` and `sprint-v1.md` under the orchestration contract directory. No planning command chooses semantic readiness, priority or acceptance.

`migrate-watchpoints --request-file <request>` previews selected legacy knowledge watchpoint transfer; authorized `--apply` preserves exact oq identities/data and reconciles explicitly declared companion-note references. Unselected records are untouched. Use the agenda owner after transfer; knowledge writers curate notes.

## Optional disposable history and shared availability

`sprint-policy` returns shared availability without opening history. Missing settings mean available without automatic capture; global or workspace false disables new grouping writes and history append only. Retained reads/archive/selected cleanup, agendas and ordinary execution remain usable. Explicit `wb.py set-sprint-enabled --scope global|workspace --enabled true|false` changes only the requested mapping; its owner protects concurrent unrelated edits without a separate user digest-fetch step.

`append-sprint-entry --content-file <input>` records supplied comment, summary or progress prose for a workspace, exact artifact/outline stage or free activity, optionally grouped by sprint. `list-sprint-entries` returns bounded chronological pages and retention limitations. These authored annotations, display status and observation times never replace canonical progress, task start times or acceptance. Read `sprint-entry-v1.md` and `sprint-history-v1.md` for input/resource contracts.

`clear-sprint-history` previews an exact `--sprint-id`, `--target-file` or `--workspace` selection; `--apply` is for explicitly authorized cleanup. It removes only disposable history. Pruning and empty responses cannot establish complete historical coverage; no automatic summary, canonical archive or finalization cleanup follows. Local unavailable/disabled/partial history does not block core workflows.

For requested visual presentation, use the GUI owner's current read/present integration and report its actual live delivery outcome. An MCP update to the existing browser is sufficient; a duplicate page, Canvas, HTML export or conversation embed is unnecessary. Missing clients and failed acknowledgments remain truthful non-delivery outcomes.
