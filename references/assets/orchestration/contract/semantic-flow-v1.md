# Semantic flows v1

These contracts define agent-authored meaning and native structural mechanics. The
current catalog is `artifact-family-catalog-v15.yaml` (catalog schema 2), with
compatible native writers/readers and the public commands below. Released schemas
and historical records remain byte-preserved. This is the supported native
contract; GUI rendering/composition is owned separately.

| Family | Selected schema | Serialized version | Canonical record |
| --- | --- | --- | --- |
| semantic-model | semantic-model-v2 (historical v1 readable) | 2 (historical 1) | `.work-bundle/semantic/models/{id}.semantic.yaml` |
| specification | specification-v3 | 2 | `.work-bundle/orchestration/spec/{state}/{id}.spec.yaml` |
| task-plan | task-plan-v3 | 2 | `.work-bundle/orchestration/plan/{state}/{id}.task-plan.yaml` |
| task | task-v5 | 2, 3, 4 | Existing task YAML location |

`semantic-flow-v1.schema.json` owns the reusable node, relation, context, I/O,
observation and gap definitions. `semantic-projection-v2.schema.json` owns the
bounded response; released projection v1 remains unchanged. Specification 3 and task-plan 3 select the new serialized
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
mechanics, not semantic verdicts. Index model nodes, parent/ancestor containment,
endpoint/ancestor relationship incidence and repository membership once in the
rebuildable local SQLite graph projection. Summary, detail and context payloads
are independently retrievable. This cache runs without a database service and
carries no authority. UI coordinates and expansion state are disposable.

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

Task backlinks remain task/embedded-step owned. Specification roots leave task
coverage unloaded. Selected-node task-link pages distinguish direct and descendant
links; loaded zero is distinct from unloaded. Counts never prove fulfillment.
Exact links include artifact bindings (plan/phase for tasks) and optional step ID;
opening a link rechecks current canonical admission rather than trusting a cached
file list. Historical orchestration identities and acceptance remain unchanged.

## Partitioned workspace model storage

New model writes use a schema-owned manifest at the existing model path. Only
workspace models are partitioned; specifications and lightweight plans retain
their canonical forms. Manifest schema 2 lists descriptors with model-owned paths,
SHA-256 digests, byte/count bounds and declared repository/capability grouping.
Partition schema 1 reuses the released node/relation/context shapes. A partition
contains at most 128 node/relation records and 262144 UTF-8 bytes. Large groups
split mechanically; placement does not define containment. An indivisible oversized
record/root context refuses before canonical mutation rather than losing content.
Node/relation array order is presentation-neutral; graph IDs, meaning and payloads
survive. The manifest retains whether optional relations were present.

Parts live at `.work-bundle/semantic/parts/{model-id}/{sha256}.yaml` and are
immutable. Writers validate complete structural closure, stage all required parts,
then atomically replace exactly one manifest. Interrupted publication leaves the
old or new complete generation readable. Admitted readers hold the shared storage
lock through full materialization or the selected SQLite snapshot; competing
writers use the same existing cross-platform file-lock primitive. After publication,
only exact previous-generation owned parts absent from the new manifest are removed;
Git retains committed history. Failed invocations remove only their own unreachable
new parts. Unverifiable ownership is retained, and no directory/fleet sweep occurs.
Paths are canonical and contained without links; model/path/digest/count/group
mismatches and existing immutable-content collisions refuse.

Selected amendments replace supplied node/relation records, delete explicit IDs,
or change supplied title/summary/basis/context. They require the exact current
manifest digest. Duplicate/conflicting IDs, missing removals, dangling references,
I/O resolution and containment cycles are checked before mutation. Unaffected
partitions retain their exact bytes; changed grouping moves affected records.
Full replacement writes preserve historical v1 form until explicit migration.

Migration names exactly one v1 model. Dry-run reports exact source/target digests
and partition/count observations without canonical writes. Apply requires that
source digest, rechecks identity/containment/collisions and publishes at the same
path. No reading, installation or fleet operation implicitly migrates canonical
records. References, IDs, archived orchestration bytes and historical acceptance
remain unchanged.

One derived graph cache lives at ignored workspace runtime path
`.work-bundle/runtime/semantic/graph.sqlite3`. It indexes summaries, parent/ancestor
membership, endpoint/type and ancestor relationship incidence, and repositories.
Node detail/context payloads are separate. Canonical files remain authority. Warm
reads inspect manifest/partition file identities, size, mtime and ctime without
decoding the full model. Changed observations rebuild against exact canonical
digests; uncommitted out-of-band partition edits refuse. Deleting, corrupting or
version-invalidating the cache permits reconstruction. Busy/read-only/I/O failures
report unavailable without deleting an in-use cache. Canonical publication and
index failure remain separate observable effects; index errors never undo source.

## Frozen CLI projection interface

Public operations use `scripts/orch.py` with `--workspace-root <workspace>` and
ordinary configuration. `semantic-projection-v2.schema.json` owns bounded responses;
`semantic-scale-example.yaml` contains independent manifest/partition, continuation,
detail, task-link, exact-link, node-view and refusal examples. Released v1 schemas
and examples remain historical.

| Operation | Arguments | Result |
| --- | --- | --- |
| `write-semantic-model` | `--content-file <semantic-yaml> [--id <model-id>]` | Canonical write/index effects separately |
| `amend-semantic-model` | `--id <model-id> --content-file <selected-amendment> --expected-digest <sha256>` | Selected exact-basis mutation |
| `migrate-semantic-model` | `--id <model-id> --dry-run`, then `--apply --expected-digest <source-digest>` | Explicit selected migration |
| `index-semantic-model` | `--id <model-id> [--rebuild]` | Cache readiness and generation |
| `list-semantic-models` | No orchestration binding | Observational JSONL model rows; diagnostics on stderr |
| `read-semantic-model` | `--id <model-id> --scope roots\|children\|neighbors\|detail\|subtree [--node-id <id>] [--depth <n>] [--limit <n>] [--cursor <cursor>]` | Scoped model projection |
| `read-spec-flow` | `--id <spec-id> --view business\|implementation --scope roots\|children\|neighbors\|detail\|subtree\|task-links\|resolve-link [--node-id <id>] [--link-mode direct\|descendant] [--link-id <opaque-id>] [--limit <n>] [--cursor <cursor>]` | Scoped spec/view projection and applicable global authority |
| `read-spec-flow --scope node-view` | `--id <spec-id> --node-id <id>` (omit view) | One exact business/implementation view or typed refusal |

Model content supplies title, summary, nodes and optional relations/basis/context.
Writers own type/version, identity, workspace anchor, canonical location and
persistence; structural overrides refuse. Existing spec/task/light writers and
historical readers retain their authority. Authoring requires neither model nor
GUI nor CodeGraph. An absent model or unsupported legacy flow reports unavailable
coverage rather than a verified empty architecture.

Roots return parentless summaries; children immediate children; neighbors immediate
directional neighbors; subtree the selected root/descendants up to supplied depth
(0–64); detail the exact selected payload. Relations retain actual endpoint IDs,
labels/conditions and represented endpoint summaries. Cross-boundary endpoints
carry `boundary: true`, including edges attached to collapsed descendants. Boundary
summaries never expand child traversal; file/code bodies stay on demand.

The required opaque `generation` identifies the exact selected input basis;
task-link generations also bind task/plan inputs. One opaque `next_cursor` tracks
the complete primary-node/deferred-edge page and binds generation, scope and limits.
Edge-only continuation includes endpoint summaries. Changed tasks/canonical source
invalidate continuation; silent rebases and mixed-generation pages are forbidden.
Warm freshness may stream contributor file metadata under a finite work budget
to detect external edits. This metadata cost grows with contributor count, without
loading task bodies or a full in-memory inventory; unverified freshness refuses.

`scope.limit` (1–256) targets primary summaries/task entries. Required hard `limits`
declare `max_nodes` (2–256, including all boundary endpoints), `max_relations`
(1–256), and `max_bytes` (1024–262144, actual serialized UTF-8 response bytes).
A primary target of one still permits one edge with two endpoints. Queries apply
row/work bounds before fetching and decoding. Warm branch and direct-incidence reads use indexed selected adjacency; the native fixed SQL instruction budget also stops expensive scans with a typed refusal. Oversized indivisible detail/global
authority refuses as `semantic.item-too-large`; exhausted database-work budget as
`semantic.work-limit`. Consumers receive neither oversized output nor false complete.

The CLI defaults are `--limit 50`, `--depth 1`, `--max-nodes 128`,
`--max-relations 128`, `--max-bytes 65536`, and `--link-mode direct`.
`--max-nodes` accepts 2–256; `--max-relations` 1–256; `--max-bytes`
1024–262144; `--depth` 0–64. UTF-8 byte limits include the exact emitted JSON whitespace and terminating newline. Omit `--view` only for `node-view`; every
other specification operation requires it. `--link-id` selects one exact link
for `resolve-link`. These flags never broaden canonical or content authority.

Selected pages expose `task_links: {mode, entries}`; each entry has opaque `link_id`,
source `node_id` and exact bound task/step `reference`. `resolve-link` accepts that
ID and returns one `resolved_link: {link_id, reference}` after current admission.
`node-view` returns `node_view: {node_id, view}` or refuses missing/ambiguous IDs.
There is no exhaustive root task map or embedded product-file enumeration.

Every response retains scope, basis, nodes, relations and explicit observations/
children/relations/tasks coverage. Complete means the selected operation; partial
means a known subset; unloaded means uninspected; unavailable means unprovided.
Specification global authority accompanies every bounded page once. Refusals retain
the envelope and add `diagnostic: {code, message, retryable}` from the closed v2
code set for stale cursor/source, missing/ambiguous selections, invalid scope,
unavailable index/link, oversized items and database-work bounds. A diagnostic is
a mechanical observation, never semantic acceptance or permission.

Typed scoped operational refusals return this valid v2 envelope on stdout with
exit 0, meaning that the operation was observed. Consumers inspect `diagnostic`
and never infer result success from exit status alone. Malformed CLI arguments
retain ordinary nonzero exit status and stderr diagnostics.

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
