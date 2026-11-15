# Semantic flows v1

These contracts define agent-authored meaning and native structural mechanics. The
current catalog is `artifact-family-catalog-v15.yaml` (catalog schema 2), with
compatible native writers/readers and the public commands below. Released schemas
and historical records remain byte-preserved. This is the supported native
contract; GUI rendering/composition is owned separately.

| Family | Selected schema | Serialized version | Canonical record |
| --- | --- | --- | --- |
| semantic-model | semantic-model-v1 | 1 | `.work-bundle/semantic/models/{id}.semantic.yaml` |
| specification | specification-v3 | 2 | `.work-bundle/orchestration/spec/{state}/{id}.spec.yaml` |
| task-plan | task-plan-v3 | 2 | `.work-bundle/orchestration/plan/{state}/{id}.task-plan.yaml` |
| task | task-v5 | 2, 3, 4 | Existing task YAML location |

`semantic-flow-v1.schema.json` owns the reusable node, relation, context, I/O,
observation and gap definitions. `semantic-projection-v1.schema.json` owns the
scoped JSON response. Specification 3 and task-plan 3 select the new serialized
form, with explicit supported Markdown input retained through the same writers for compatibility, without a legacy flag or parallel authority. Catalog
15 declares each historical Markdown reader in `read_variants`; variants inherit
the family's anchor, identity, relationships, lifecycle and index policy and only
override schema, representation and locator. Scan all supported variants before
choosing a record. The same family/identity/namespace at two format or lifecycle
locations is ambiguous, even if its bytes or meaning appear equivalent. Reject
it; never prefer YAML or the active location silently. No implicit conversion is
part of reading. Outlines retain their existing contract and stage association.

## Identities and graph mechanics

An optional, independently browsable semantic model is a workspace-anchored slice of current authored architecture,
with ordinary Git history. Its catalog `current` state is a storage observation:
there is one location, no status field, transition, acceptance or review machine.
The index is `.work-bundle/semantic/index.jsonl`. Model ID and entity IDs remain
stable through rename, file move and containment changes. Never recycle an ID for
unrelated meaning. Repository → capability → component is the default zoom; all
three are semantic roles. A capability branch is a business branch. Repository
involvement describes scope and never grants source write permission. Components
shared across capabilities or repositories have one ID and typed relations.

A flow node ID identifies an occurrence, independently of an optional
`entity_ref: {model_id, node_id}`. The fixture's first and retry validation nodes
share one validator entity and have distinct occurrence IDs. Specification node IDs
are unique across both views. Relations are directed `source_id → target_id`;
`kind` describes the authored relation, and optional labels/conditions preserve
branches and loops. Flow cycles are valid. Containment uses optional `parent_id`
and must be acyclic; containment is independent of flow relations. Model node
kinds are repository, capability or component. Grouping nodes need only the
common ID, title, summary and repository involvement.

Scripts enforce schema, uniqueness, parent/endpoints, scoped references and
output resolution. JSON Schema alone cannot enforce unique IDs among differing
objects, cross-record resolution or containment acyclicity. Native validators
must check these before persistence and after canonical reads. The fixture's
`native_invalid_cases` specifies concrete duplicate-ID, dangling-reference,
containment-cycle and missing-output cases. Expected diagnostic codes identify
mechanics, not semantic verdicts. Build ID→node, parent→children and
endpoint→relations maps once for the loaded model; derive them in memory and
through existing indexes. No database service or additional SQLite cache is
introduced. UI coordinates and expansion state are disposable.

## Expected meaning, observations and authority

A specification retains its original user purpose, provisional requirement
breakdown, five-field Truth Basis, global scope/non-goals, execution policy and
knowledge disposition alongside its existing identity/qualification metadata.
The ordinary specification lifecycle, stage associations, qualification,
impact/freshness and historical acceptance rules still apply.

`business_flow` describes the selected expected behavior. Its `source_basis`
names an authored model or captured CodeGraph route, repositories, available
revision, query and typed evidence as applicable. A semantic-model basis must
name its `model_id`; a CodeGraph basis must retain its query and captured evidence
references. The retained node summaries, relations and local evidence make the
bounded target understandable without the current provider. CodeGraph structure
is evidence that an agent interprets into business meaning, and requires no
complete semantic model first. Each captured CodeGraph target carries optional
`source_refs` entries with kind, repository ID, opaque captured `source_node_id`
and an existing typed evidence reference; this source identity is distinct from
the stable business occurrence ID. Source-entry references reuse admitted repository
and file locators and existing typed evidence references; file/code content stays
on demand. Preserve available exact baselines. When the referenced history is
unavailable, retain that revision and report partial/unavailable basis; never
replace it silently with current source. There is no independent snapshot
lifecycle or full-workspace copy.

`semantic_state: proposed` marks new meaning overlaid on that selected target.
Unmarked model nodes describe authored current understanding, while a business
view's contracts remain expected behavior rather than proof of implementation.
An `observation` supplies a statement, exact node/relation/subflow targets and
its own available evidence basis. `gaps` are optional agent assessments, classified
as behavior-correction, redundancy-reduction or node-or-branch-addition. Unknown
or uninvestigated behavior is not proof of a defect or absence. An observation is
not automatically a gap; omit artificial gaps when none are assessed.

`implementation_flow` describes the proposed solution approach. Its nodes link
many-to-many to `business_target_ids` and/or `gap_ids`; the latter resolve against
business gaps. Business target IDs resolve to business node, relation or subflow
root IDs. The two flows need not have the same shape or node count. Solution
relations describe design dependencies or behavior, not task scheduling. Planning
owns concrete tasks and order.

Define normative meaning once in `obligations` at the relevant root or node.
Each obligation has a stable supported source ID, kind and full `text`. Preserve
existing requirement, constraint, interface, acceptance and validation IDs/text.
`source_knowledge` preserves accepted authority as explicit stable
`{id: AUTH-NNN, path, constraint}` entries; `constraint` is that authority's full
normative text and is not duplicated in `obligations`. Reordering never renumbers
AUTH IDs. This is the accepted-knowledge obligation variant used by the normalized
source reader. Global and node-local IDs share one specification authority
namespace. References in `obligation_ids` resolve there. A node's descriptions,
relations and I/O reference the applicable obligation IDs rather than introducing
additional unallocated normative constraints. Applicable global obligations,
including accepted knowledge authority, accompany bounded node/subtree reads.
A live model may provide context but cannot expand an accepted specification.

`context` is optional: evidence with supporting/contradicting/context role,
knowledge with authority/candidate/background/blocked classification, decisions
and rationale/alternatives, questions and existing typed references. A knowledge
attachment does not grant authority; an authority-classified attachment must
reference an already-defined accepted obligation. Material unresolved questions
retain ID, uncertainty, scope, source, blocking judgment, required resolution and
advised options. These fields introduce no question lifecycle. Material decision,
relation and I/O constraints must be represented in allocated obligations before
execution. Agents decide semantic compatibility, sufficiency and fulfillment;
scripts do not classify gaps or infer acceptance from graph differences.

Outputs have stable node-local IDs and meaningful descriptions. An input's
optional `from: {node_id, output_id}` resolves to exactly one output in the same
specification, including the other view when relevant. No duplicate data relation
is required. I/O describes expected contracts, not availability, completion or
acceptance. Actual products stay in task/results or the light plan's outcome and
presentation fields. Specifications have no task backlinks or completion receipts.

## Task and lightweight links

Task schema 5 preserves the exact serialized 2/3 shapes via task schema 4. Its
new serialized 4 branch adds required `source_node_ids` alongside `source_ids`;
the root plan supplies the exact source specification binding. Node links do not
broaden source obligation allocation. Display/layout metadata, repository labels,
trace-only links and derived maps do not change semantic authority identity;
normative changes retain existing impact/freshness behavior. Historical review
hashes and acceptance are not rewritten.

A YAML lightweight plan remains one record with goal, Truth Basis, selected
method/capabilities, read/write/effect scope, interfaces when used, essential
checks, optional diagnostics, stopping conditions, outcome and knowledge
disposition. Ordered embedded steps have stable local IDs and summaries.
Under an exact non-null `source_spec_id`, steps may carry `source_node_ids` and
`source_ids`; standalone work carries neither. Steps are not task artifacts and
have no mandatory status, timestamps or acceptance fields. Existing terminal
outcome conditions and optional products/related-artifact definitions are reused.
Linked plans consume the specification's two views without copying them.
Standalone plans remain independently discoverable at specification level.

Build one `(specification ID, node ID) → task/embedded-step references` map from
loaded full tasks and linked light plans. Direct links and descendant aggregation
remain separate. Cache it for the loaded input set and rebuild only when those
inputs change. Unloaded coverage differs from loaded zero. Counts and matching
output names never prove fulfillment. Exact product navigation follows the task
or light plan reference through existing artifact viewers.

## Frozen CLI projection interface

The native CLI owns these operations; the GUI consumes the same JSON shapes.
Commands are invoked through the existing public `scripts/orch.py` entry point
with `--workspace-root <workspace>` (and ordinary configuration options).

| Operation | Arguments | Result |
| --- | --- | --- |
| `write-semantic-model` | `--content-file <semantic-yaml> [--id <model-id>]` | Existing artifact-store write/index effects separately |
| `list-semantic-models` | No orchestration binding | Validated JSONL model rows; discovery diagnostics use stderr and nonzero exit |
| `read-semantic-model` | `--id <model-id> --scope roots\|children\|neighbors\|detail\|subtree [--node-id <id>] [--depth <n>] [--limit <n>] [--cursor <cursor>]` | semantic-projection-v1, `view: model` |
| `read-spec-flow` | `--id <spec-id> --view business\|implementation --scope roots\|children\|neighbors\|detail\|subtree [--node-id <id>] [--depth <n>] [--limit <n>] [--cursor <cursor>]` | semantic-projection-v1, exact spec/view binding |

Model content input supplies title, summary, nodes and relevant optional basis
and context. Writers own artifact type/version, ID, workspace anchor, canonical
location, validation, atomic persistence and index maintenance. Existing public
spec/task-plan/task writers consume the corresponding semantic payloads; there
is no parallel authoring path. Supplied structural overrides refuse through the
existing writer contract. New ordinary authoring uses `scaffold --family specification-v3`, `task-plan-v3` and `task-v5` with the existing `write-spec`, `write-task-plan` and `write-task` commands. Explicit supported Markdown input and old scaffolds remain compatibility inputs; no implicit conversion occurs.

Specification root reads include one task map from selected-spec indexes and exact loaded plan/phase/task/light inputs. In-process reuse checks those loaded inputs; node reads omit the map and report tasks unloaded so clients can retain their matching root context. Missing/invalid inputs or unsupported legacy step mappings report unavailable/partial, never complete zero. Listing models is observational and does not rebuild the index; valid exact model reads remain independent of unrelated bad records.

`roots` returns only nodes without a parent in the selected view. `children`
returns immediate children of the selected node. `neighbors` returns immediate
incoming/outgoing relation neighbors and their connecting relations. `detail`
returns the selected summary and `selected_detail` with its local context/I/O,
observations/gaps when loaded, and cross-view links. `subtree` returns the selected
node and descendants bounded by the supplied `depth` (zero means selected only).
All non-roots operations require `--node-id`; depth is meaningful for subtree.
Roots has no node selector. Unknown node IDs produce a bounded diagnostic rather
than an empty verified slice. Limits/cursors bound the selected operation, with
an opaque `next_cursor` only when more selected results remain. A cursor is tied
to the exact source basis and scope and must not silently continue against changed
inputs. File/code bodies are never embedded merely because an endpoint is shown.

Relations touching selected nodes preserve external endpoint summaries with
`boundary: true`, so collapsed navigation retains direction and cross-boundary
meaning. Do not duplicate/relabel an entity into a new identity to summarize it.
Both endpoints of returned relations must be represented in `nodes`; boundary
summaries do not expand child traversal. Preserve labels and conditions for linear,
keyboard and rendered navigation. Build scoped results using the loaded model's
maps and bounded task map; avoid traversing/serializing the whole workspace for
each request. Loading the selected canonical model once is distinct from a
whole-workspace scan disguised as per-node pagination.

Every response declares exact `scope`, available `basis` and coverage for
observations, children, relations and tasks. `complete` means all declared items
for this operation's scope were loaded, not a complete architecture or fulfilled
behavior. `partial` means a known bounded subset; `unloaded` means not inspected;
`unavailable` means the source cannot provide it. `task_map.coverage` uses the same
meaning, with separate direct/descendant lists. Omit detail or maps not loaded.
Global applicable authority accompanies all bounded specification reads through
`global_authority`, even when local detail is omitted. Scope/source-kind/view must
agree. Selected detail ID must equal scope node ID. Global authority remains
separate from node descriptions so it is carried once.

Without an authored model, the workspace route uses the fixture's
`unavailable_model` envelope (`basis.availability: unavailable`); it is not an
empty verified architecture. The GUI can obtain models with `list-semantic-models`
without selecting/creating any orchestration record. A missing exact model can
return the same unavailable basis with the requested source ID. A legacy spec
without declared flows reports unavailable instead of inventing nodes from
headings. Core authoring and planning work without GUI, a renderer or CodeGraph.

The example's `model_children` response illustrates the node/relation content of
`read-semantic-model --id model-ordering --scope children --node-id entity-intake`.
Its cross-boundary dispatch endpoint remains visible. `business_detail` is a
representative `read-spec-flow --id spec-ordering --view business --scope detail
--node-id behavior-check-retry` response illustrating one bounded shape. Current native detail reads include relevant declared observations/gaps, report task coverage unloaded and omit the task map; roots supply the map for client reuse. It contains the applicable global authority once. The model,
specification, linked light plan and native-invalid cases in the same YAML file
are independent test fixtures, not canonical orchestration records. Equivalent
bounded Markdown/YAML examples must be compared by consumers for token cost;
serialization alone makes no economy guarantee.

## Compatibility and validation boundary

Selected conversion is a script-owned dry-run/apply operation with explicit IDs,
agent-authored node mappings, exact source basis, identity and obligation mapping,
reference validation and safe destination. It reuses artifact-store atomicity,
collision/recovery and separate write/index effects. It does not infer business
nodes from headings, drop unmatched meaning, rewrite archived bytes or force
records pinned by current execution authority through reacceptance. Preserve the
supported legacy form where conversion would change such pinned identity/bytes.
There is no fleet migration or install-time rewrite.

Focused JSON Schema/YAML tests establish representative shape, closed fields,
version compatibility and reference-schema composition. Cross-contract references resolve from the real
schema file/base URI, remain within the resolved toolkit `references/assets`
tree, and never fetch arbitrary files or network resources. The shared store
consumer supplies this bounded resolution for existing typed-reference schemas.
Native reader/writer
checks own declared graph uniqueness, containment and resolution. Agent review
owns material coverage, semantic compatibility and task fit. Neither a passing
schema nor a projection is acceptance, content-access or source-mutation authority.
