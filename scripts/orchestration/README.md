# Orchestration Scripts

Implementation modules in this directory are the manual maintenance surface for orchestration helpers.

The top-level `../orch.py` entrypoint is the public command surface. Implementation is split by current artifact area (`outlines.py`, `specs.py`, `plans.py`, `handoffs.py`, `review_runtime.py`, `documents.py`, `doctor.py`), with `dispatcher.py` only wiring commands. `handoffs.py` owns canonical `executor-result-v2` records.

Command examples:

The examples use the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

```bash
python3 scripts/orch.py write-spec --title "<title>" --purpose "<purpose>" --component "<component>" --content-file <file>
python3 scripts/orch.py write-outline --id outline-example --title "<title>" --purpose "<purpose>" --content-file <file>
python3 scripts/orch.py write-plan --source-spec-id spec-example --title "<title>" --purpose "<purpose>" --component "<component>" --content-file <file>
python3 scripts/orch.py validate-plan --plan-id plan-example
python3 scripts/orch.py ready-wave --plan-id plan-example
python3 scripts/orch.py write-executor-result --id <result-id> --plan-id <plan-id> --task-id <task-id> --content-file <file>
python3 scripts/orch.py build-task-brief --workspace-root <workspace> --task <canonical-task-path>
python3 scripts/orch.py write-implementation-review --id <review-id> --plan-id <plan-id> --task-id <task-id> --source-root <repository> --content-file <file>
python3 scripts/orch.py transition-implementation-review --id <review-id> --plan-id <plan-id> --current-state active --target-state superseded
python3 scripts/orch.py transition-accepted-task-result --id <accepted-id> --plan-id <plan-id> --task-id <task-id> --current-state active --target-state superseded
python3 scripts/orch.py write-final-workflow-review --id <final-id> --plan-id <plan-id> --content-file <file>
python3 scripts/orch.py build-implementation-review-candidate --source-root <repository> --kind commit --candidate-commit <40-character-commit> --changed-path <path>
python3 scripts/orch.py build-implementation-review-candidate --source-root <repository> --kind worktree --base-commit <40-character-baseline> --changed-path <path>
python3 scripts/orch.py doctor
python3 scripts/orch.py related --id plan-example --family root-plan
python3 scripts/orch.py state
python3 scripts/orch.py read-outline --id outline-example
python3 scripts/orch.py list-outlines
python3 scripts/orch.py finalize-reviewed-plan --plan-id plan-example --final-review-id final-example
python3 scripts/orch.py finalize-outline --id outline-example
python3 scripts/orch.py write-task-plan --title "Bounded work" --content-file /tmp/task-plan-input.yaml
python3 scripts/orch.py read-task-plan --id task-plan-example
python3 scripts/orch.py list-task-plans --state active
python3 scripts/orch.py archive-task-plan --id task-plan-example
python3 scripts/orch.py migrate-task-plans --all-registered --dry-run
python3 scripts/orch.py migrate-task-plans --all-registered --apply --input-file /tmp/task-plan-batch.yaml
```

Orchestration artifacts resolve from the containing `workspace_root`, including when invoked inside a nested member. Repository inspection, tests, preflight, commits, and CodeGraph remain scoped to each selected member `project_root`. Execution consumes carried specification, plan, and task context and never reads `.work-bundle/knowledge/` or credential values directly.

The brief example also supports workspace-artifact tasks without source mutation: omit the source execution selectors rather than inventing a source binding. `repository-preflight --task-file` resolves source-member targets, not general artifact/effect permission. For an artifact candidate, use the existing real control-plane Git checkout as `--source-root`, its actual HEAD as worktree `--base-commit` and exact paths relative to that checkout. Source/mixed work retains source safeguards; external effects require their own current task authority. See `skills/orch-execute-plan/SKILL.md`.

Pass `--config-root <directory>` before or after the subcommand to select an alternate WorkBundle configuration and project registry, for example `orch.py --config-root <directory> --workspace-root <workspace> list-agendas`. Workspace/member resolution and sprint policy/history use that same selector; omission keeps the existing `~/.work-bundle` default. Clients do not need to rewrite `HOME` or access runtime stores directly.

## Optional execution observations

`execution-inventory --workspace-root <workspace> --repository-id <source-id> [--detail summary|owners] [--execution-id <id>] [--response-version 1|2]` defaults to the released v1 JSON response for existing consumers. Select v2 for the diagnostic context defined by `references/execution-inventory-v2.schema.json`. Both workspace and repository selectors are required. The workspace and source member must match portable v4 metadata and the device registry. A fixed, bounded local `git rev-parse` checks the member's current repository identity; this command does not refresh registration or inspect live branches, worktrees, status, history or files. Git runs without inherited credential or Git-redirection settings. There is no arbitrary runtime-root or Git-command input.

V2 diagnostics may carry `source: {root: workspace|runtime, path: <relative-path>}` for the rejected candidate and `field` for a known structural field; they never expose record bodies or exception text. Invalid candidates retain partial coverage. Source is a bounded location within the already admitted root, not authority to open arbitrary files. A compatible consumer can select v2 when the exact installed toolkit supplies its schema; otherwise it keeps v1, with one native invocation. The v1 schema remains unchanged.

The default `summary` observes only matching native sidecars and task bindings under the configured runtime root and roots admitted by those bindings. Owner and accepted-result collections are explicitly `not-loaded`. `owners` resolves canonical task ancestors and exact stored result/review references with an operation-local read context. It returns references and provenance, never artifact bodies, manifests, free-text runtime evidence or exception output. A retained binding can supply task links after its sidecar is removed; missing native owner/lifecycle facts remain unknown. A historical full branch ref is recorded association, not proof of current branch ownership.

Known acceptance commits require an exact accepted-result → task review reference/digest and matching commit product identity. A worktree review's baseline, creation HEAD or manifest cannot supply one. Historical acceptance is observed without replaying current authority validation. Actual UTC acceptance/transition instants carry their source; legacy dates stay dates. Unknown facts and partial/unavailable collections remain distinct from complete empty observations. Counts describe only the observed subset; invalid candidates include unusable native records and selected or unclassifiable bindings. Well-formed foreign binding selectors are outside this query. Unregistered custom runtime roots are outside discovery coverage.

The reader creates no workspace/runtime files, locks, indexes, bindings or repairs, and introduces no workflow or acceptance gate. It bounds file count, bytes, Git time/output and response size. Record snapshots require single-link regular files admitted through a no-follow/nonblocking descriptor where supported, with descriptor/path identity checks before bytes and lightweight integrity checks afterward; links, FIFOs, multiply linked aliases and conflicting candidates reduce coverage with closed safe diagnostic codes. Existing managed writer behavior is unchanged. Existing fail-open CLI usage telemetry remains separate from this read-only observation.

## Private invocation observations

After managed-runtime readiness, the public wrapper records one local best-effort invocation. Native routing supplies the selected spelling, including aliases and accepted selector placement; known commands remain known on argument errors. `__no_command__` denotes top-level help or absent command, and `__unknown__` denotes failed selection. Set `WORK_BUNDLE_INVOCATION_LOG=0` to disable capture. Recorder failures are silent and do not change native output, returns, exceptions, or dispatch count.

SQLite schema v2 at `${WB_CONFIG_ROOT}/usage/invocations.sqlite3` (default `~/.work-bundle/usage/invocations.sqlite3`) retains `id`, `started_at_utc`, `surface`, `command`, `state`, `exit_code`, and `duration_ms`; it adds nullable `workspace_root`, `parameters_json`, and `failure_diagnostic_json`. Workspace facts come from native resolution or the lightweight cwd locator. Failed explicit selectors clear unrelated cwd attribution; unresolved context is null. Parameter JSON v1 contains bounded effective `values`, `redacted` names, and `truncated` (16 KiB maximum). Safe numbers, booleans, finite choices, and explicitly approved operational IDs may be retained; paths, content, and unclassified values are redacted before binding.

Failure diagnostic JSON v1 contains nullable `code` and `message` (2 KiB maximum), only from an existing owner-approved safe code or literal message. It is null on success or when safe diagnostics are unavailable. Arbitrary errors, parser messages, streams, and tracebacks are not captured. Recognized v1 rows are discarded atomically once for a fresh v2 start, without migration, archive, or backfill; later v2 data and unrelated objects are preserved. Unknown schemas and locks fail open. Missing or unfinished `started` rows are lower-bound usage evidence, never crash proof, audit completeness, or orchestration authority.

Current canonical outputs are stored by family:

- executor results: `.work-bundle/orchestration/result/executor/`
- accepted task results: `.work-bundle/orchestration/result/accepted/`
- implementation reviews: `.work-bundle/orchestration/review/implementation/`
- final workflow reviews: `.work-bundle/orchestration/review/final/`

Writers enforce schema, identity, bindings, and canonical location before mutation. The controller's semantic decision after independent advisory review owns product acceptance; indexes and doctor output are regenerable structural observations.

Use `build-implementation-review-candidate`, `write-implementation-review`, `write-accepted-task-result`, and `write-final-workflow-review` for the direct review path. Use `finalize-reviewed-plan` only after the required canonical review artifacts exist. Current final writes/scaffolds use v2; the reader's explicit v1 branch preserves supported existing records.

Finalization retains workflow history. Standalone finalization archives its source specification, complete plan tree and all plan-bound results/reviews, including superseded/unaccepted evidence; a spec still used by another active plan stays active. Group archive remains `finalize-outline`. Lightweight `task-plan-v1` records use `archive-task-plan --id <id>` for byte-preserving canonical archive movement, without full workflow artifacts. Standalone spec finalization preflights/archives terminal light plans first and preserves nonterminal/full consumer protection; grouped light plans stay retained until the exact outline finalizer. Actual plans/outcomes are included in authorized scoped control-plane commits; only runtime projections/caches remain disposable. Old dev-plans locations are migration inputs, not ordinary producers. Cleanup may release eligible temporary workspaces/builds/caches, never delete specifications, plans, evidence or their archives. Controllers choose the scope’s final disposition; scripts check existing family-specific closure and own safe movement/projection rebuilding. Direct draft spec archive refuses until disposition is settled; `set-spec-status --status superseded` also supports an explicitly selected archived spec without reopening execution or changing its content/history. Retained planned/partial/blocked descendants are not rewritten into accepted states. See the specification lifecycle contract.

User-authorized finalization includes scoped local source/control-plane commits and necessary integration into the persistent nonprotected working branch, unless explicitly excluded or forbidden by repository policy. The controller commits accepted implementation through normal scoped Git before integration where required, then persists archive/projection changes. Native integration stages no files or implementation commits; its safe Git merge may create a merge commit. Report commits and concrete retained/partial limits. A requested PR includes directed publication of the integrated working head toward its intended release target. Local finalization alone authorizes no push/PR; protected/release merges, unrelated publication, force pushes, protection edits, release and installation remain separately directed.

Full active `finalize-reviewed-plan` preflights exact bound resources, integrates committed scope into the selected persistent working member, performs canonical archive/settlement and binding release, then marks/cleans eligible owned runtime checkout and integrated branch. `default_branch` is the working role; optional `branch_policy` separates release/protection. Direct/lightweight and selected light-stage paths use the same dependency order through existing resource identities and lifecycle owners, without full records merely for cleanup; see `skills/orch-execute-plan/SKILL.md` for the native `execution-workspace-integrate` procedure. Legacy protected defaults can base nonprotected isolated work; selected-member policy adoption precedes new in-place mutation or integration targeting them.

Cleanup checks terminal disposition, released current owners, common-store identity, clean/untracked state, exact integrated tip and no other checkout. Preserve permanent source/store, working/release refs, private/user/harness, active/shared and unintegrated work. Normal ignored caches may disappear with an eligible checkout; important private content uses controller disposition/manual policy. Persistent-target proof survives disposable-origin removal; legacy cleanup without proof retains its branch. A pending PR alone does not require runtime retention. Already-archived finalizer retry remains retention-only and never integrates new work or requalifies historical acceptance.

Standalone archival may retain unrelated edits in a permanent in-place member when its exact HEAD, native binding and registered Git identity match, and existing review manifests prove unchanged, committed source paths. Current integrated source coverage may supply current bytes without rewriting earlier reviews. Its candidate commit must resolve uniquely in the already-known Git stores; an explicitly scoped control-plane artifact task needs no source binding. Worktree and staged conflicts on reviewed paths still refuse. Missing or ambiguous source-root proof retains the clean-baseline requirement; controllers must not substitute a fabricated baseline or alter unrelated files. This exception performs only canonical archival/binding release and retains the permanent checkout; Git integration and disposable-resource cleanup keep their whole-clean safeguards.

`migrate-task-plans --all-registered` resolves the current registry through bootstrap, accounts device bindings and legacy aliases, and inspects only direct runtime dev-plan Markdown locations. Discovery supplies metadata; one controller input supplies exact classification, original content and native mappings. Dry-run with that input preflights the whole batch; apply preserves native canonical content before retiring each exact source. Unavailable/ambiguous/unmapped entries remain incomplete, collisions or changed sources refuse before effects, and partial IO reports exact progress for retry. An unavailable source checkout alone does not block an admitted local control plane. See `references/assets/orchestration/contract/task-plan-migration-v1.md` and its ordinary input schema. This command neither repairs registrations nor migrates other families or grants installation authority.

Current accepted-result writes/scaffolds use `accepted-task-result-v3`; supported v1/v2 reads and their dependency identities remain unchanged. Optional writer-owned UTC `started_at`/`accepted_at` observations support a wall-clock estimate; missing observations are unavailable and never gate acceptance. The v3 semantic accepted-dependency projection excludes timing, while exact canonical references retain stored-record byte digests.

Task authority follows prerequisite direction: later dependent write-path allocation alone does not govern its predecessor. Applicable shared interfaces, selected `implementation_flow` `inputs[].from`/`outputs[]` ports, slice-relevant settled decisions, task-bound outline `CTR-*`/stage rules, and independent peer ownership remain represented while presentation edits and auto-derived sibling write-only `files.forbidden` do not invalidate review identity. Retained reviews/acceptance can match either the current projection or exact supported prior projections of current governing input, without rewriting hashes or reconstructing old plans. Neither match waives a changed governing obligation; final convergence retains its existing exact-current integrated-advice route when historical task hashes cannot supply current coverage.

Pre-review static admission runs via `orch.py validate-plan --plan-id <plan>` (checking DAG and determinate cross-task `implementation_flow` `inputs[].from` edges, canonical contract tokens, write-scope overlap, and portable `project.yaml` prefixes without reading local `bindings.yaml` or CodeGraph). Advisory wave scheduling runs via `orch.py ready-wave --plan-id <plan>` (reporting dependency-ready tasks with disjoint write scopes). Both commands are zero-authority structural helpers: neither qualifies a plan, dispatches workers, mutates state, or issues acceptance. `build-task-brief` emits one sidecar-free slim v2 `task-brief.yaml` with single-source obligations, single-home `decisions[]`, `source_flow_context` (read-only `business_targets`/`target_gaps`, `upstream_contracts`, `relations`), `phase_id`, `target_symbols`, exact-pinned `accepted_dependencies`, automatic outline root → stage → phase → task allocation inheritance and stage `CTR-*`/`MOD-*` fences, non-blocking `files.read` vs write-only negative `files.forbidden` (blocking this worker's writes—never reads—across concurrent non-ancestor sibling `target_files`, `spec.scope.forbidden`, outline `MOD-*.excludes`, and `task.forbidden_files`), and normalized execution-root paths.

A retained digest that matches neither available projection remains stale or unverifiable; serial admission names that authority limit separately from concurrent execution. A hash cannot recover missing earlier authority input. Preserve the record and let the controller assess the current affected scope using existing procedures; there is no automatic re-review, ledger, hash-subset search or historical rewrite.

For optional outline grouping, reserve a normal spec ID in a proposed draft row, write the ordinary semantic YAML specification, then select/qualify before planning. Plans bind the concrete `source_spec_id` only. Stage settlement records safe delivery and releases bindings with `settled-retained`, leaving canonical group records active. Pending/blocked approved knowledge follow-up does not veto product acceptance or authorized continuation. `finalize-outline` archives exact grouped descendants and latest terminal references after controller-declared completion/stopping, without historical HEAD, review or test replay. Standalone archive prerequisites remain unchanged. Contract details live in `references/assets/orchestration/contract/outline-specification-v1.md` and `final-workflow-review-v2.md`.

## Exact navigation

Mixed stages use pure-YAML `outline-specification-v3` (`.outline.yaml`, default for YAML
input) or compatibility Markdown `outline-specification-v2` (`write-outline --schema-version 2`).
Each row carries the controller's path choice. Light stages reuse qualified ordinary scope and
one retained canonical task-plan, then `settle-lightweight-stage --outline-id … --stage-id …
--content-file …` records compact inline facts. Full stages retain their current pipeline.
Existing v1/v2 writer/scaffold calls remain valid; no installation or edit automatically
upgrades them. See `references/assets/orchestration/contract/outline-specification-v3.md` and
`skills/orch-design-architecture/SKILL.md` for single-source multi-stage outline authoring.

`related --id <id> [--family <family>] [--plan-id <id>] [--phase-id <id>]` resolves canonical structured relationships and returns a graph envelope with `artifacts`, `relationships`, `unresolved` and `diagnostics`. Qualify ambiguous identities with family/parent selectors. Artifact entries distinguish persisted `schema`/`schema_version` from `reader_schema`, and expose canonical path/location, qualification, grouping, roadmap and settlement facts. Orphan/partial relationships remain unresolved; substring hits, stray files and newest-file order establish no membership.

`state` embeds this source-derived graph with counts and lifecycle facts. Neither command reads/writes JSONL. Existing slim family indexes remain unchanged disposable projections. Outline read/list/index envelopes add schema/path/location/group/roadmap facts; `index-outlines` uses the normal projection owner and enriches its output, with no persisted GUI ledger. Rebuilding deleted projections cannot change canonical group membership. Generic discovery excludes credential stores, runtime secrets and ignored navigation caches.

Commit mode requires `--candidate-commit` (`candidate_commit` in the builder API) and hashes that commit's bytes even when the worktree differs. Worktree mode requires `--base-commit` (`base_commit` in the API), hashes current files, and uses the baseline to admit deleted paths. These inputs are mutually exclusive; `--base-commit` is unsupported as a commit-mode alias. The existing persisted `target.base_commit` field remains the selected commit for commit mode or the baseline for worktree mode, preserving supported active v2/v3 review reads.

Result/review `--id` values follow the current catalog shapes: `result-[a-z0-9][a-z0-9-]*`, `review-[a-z0-9][a-z0-9-]*`, `accepted-[a-z0-9][a-z0-9-]*`, and `final-[a-z0-9][a-z0-9-]*`. These are regular expressions: the prefix is followed by a lowercase letter or digit, then zero or more lowercase letters, digits, or hyphens. For example, `result-1`, `review-task`, `accepted-task`, and `final-plan` are valid; no date or revision suffix is required.

## Semantic-input scaffolds

`scaffold` prints JSON to stdout without writing canonical artifacts or rebuilding indexes:

```bash
python3 scripts/orch.py scaffold --family task-v5 --plan-id plan-example --phase-id phase-example --task-id task-new --source-node-id if-example
python3 scripts/orch.py scaffold --family plan-v1 --source-spec-id spec-example
python3 scripts/orch.py scaffold --family task-plan-v3 --source-spec-id spec-example
python3 scripts/orch.py scaffold --family phase-v1 --plan-id plan-example --phase-id phase-new
python3 scripts/orch.py scaffold --family implementation-review-v3 --plan-id plan-example --task-id task-example
python3 scripts/orch.py scaffold --family implementation-review-v3 --plan-id plan-example
python3 scripts/orch.py scaffold --family specification-v3 --outline-id outline-example --stage-id stage-1
python3 scripts/orch.py scaffold --family outline-specification-v3
python3 scripts/orch.py scaffold --family final-workflow-review-v2 --plan-id plan-example
```

The explicit supported scope is `agenda-v1`, `sprint-v1`, `outline-specification-v1`, `outline-specification-v2`, `outline-specification-v3`, `specification-v1` (explicit Markdown compatibility), `specification-v3`, `plan-v1`, `plan-v2`, `phase-v1`, `phase-v3`, `task-v3`, `task-v5`, `task-plan-v1`, `task-plan-v3`, `executor-result-v2`, `implementation-review-v3`, `accepted-task-result-v3`, and `final-workflow-review-v2`. Catalog additions do not expand it automatically.

The envelope separates `invocation_inputs` (options for `writer_command`), `semantic_input` (the writer's editable payload), `resolved_context` (read-only canonical reference facts and verified specification source prose), and `script_owned_fields` (fields rejected by that writer's semantic reader). Passing `--outline-id` and `--stage-id` to `scaffold --family specification-v3` hydrates `resolved_context.outline_stage` read-only into `business_flow_seeds`, `implementation_flow_seeds`, `inherited_allocations`, and `open_questions` without duplicating outline fields onto `specification-v3`. Passing `--source-node-id` to `scaffold --family task-v5` seeds task input from `implementation_flow`; `write-task` derives omitted `source_ids`, `source_obligations`, `interfaces`, and `repository_ids` from `source_node_ids` (preserving explicit overrides and rejecting partial `source_obligations`), while draft `plan-v2`/`phase-v3` permit empty child indexes and `task-v5` declares portable `source_files`, `target_files`, and optional write-only `forbidden_files`. Fill every `<agent-authored-...>` placeholder explicitly, including placeholders for complete arrays/objects, verdicts, and acceptance decisions. Use only the filled `semantic_input` as the writer's JSON/YAML content file. New outline-specification-v3/specification-v3/task-plan-v3 inputs are semantic YAML with no body; explicit supported Markdown compatibility inputs use their filled front matter and `semantic_body`. Do not pass the envelope or resolved context as semantic input.

For implementation reviews, the scaffold resolves the current canonical `authority_identity: {id, sha256}` into both `resolved_context` and editable semantic input, and fills the known `scope` and `specification_id`. Include `--task-id` for the task authority closure; omit it for the integrated plan tree identity. These are the exact identities consumed by the review writer. Unknown or ambiguous canonical bindings refuse before output.

The implementation-review scaffold exposes the unchanged `target` shape with editable `kind`, `base_commit`, `manifest`, and `sha256` placeholders. The authority identity covers canonical instructions; `target` separately identifies the reviewed source candidate. Supply the exact candidate target; scaffolding does not compute it or generate a product review verdict or acceptance decision.

Planning and result/review shells require an active canonical parent plan; a new plan requires an active verified `--source-spec-id`. A task also requires its existing parent `--phase-id`. Executor and accepted-result shells require an existing canonical `--task-id`; implementation-review accepts one for task review or omits it for integrated review. IDs supplied for new target artifacts are validated mechanically and may otherwise remain placeholders. Phase/task writers use `--phase-id`/`--task-id`, and their names come through `--title`. Repeat `--source-id` to resolve selected named units from the verified source specification. Unknown source IDs, conflicting/unsafe parent or target bindings, and options unsupported by the selected writer refuse before output. Known source obligations are copied into editable task input; the agent chooses allocation, decomposition, qualification, review verdicts and acceptance. Ordinary phases use `phase-v1`; released phase-v2 schemas remain readers for stored records.

## Optional planning records

Agendas capture explicitly requested decisions, ideas and todos; sprints optionally group agendas and specifications. Neither is required before direct, lightweight or full execution. Specifications remain execution roots. Closing or archiving a planning record never accepts or archives its linked work.

Use `orch.py scaffold --family agenda-v1` or `--family sprint-v1` for editable semantic input, then `write-agenda` / `write-sprint --content-file <input>`. Creation may allocate an ID; updates require `--id` and the current `--expected-digest` returned by `get-agenda` / `get-sprint`. `list-agendas` / `list-sprints` support state/status and bounded offset/limit filters; agendas additionally support kind/tag and sprints support member-id. Reads return current reference observations, including unavailable links, from canonical records rather than indexes.

After the caller supplies terminal status (`resolved|dismissed` for agenda; `closed` for sprint), `archive-agenda` / `archive-sprint --id <id> --expected-digest <digest>` moves only that record. `index-agendas` / `index-sprints` rebuild disposable projections. Canonical contracts are `agenda-v1.md` and `sprint-v1.md` under the orchestration contract directory. No planning command chooses semantic readiness, priority or acceptance.

`sprint-policy` reads optional global/workspace availability without accessing history. `wb.py set-sprint-enabled --scope global|workspace --enabled true|false` changes the selected setting; either scope can disable sprint writes and history append. Agendas, ordinary execution, retained reads, archive and selected cleanup remain available. Missing settings enable availability, not automatic recording.

For explicitly requested commentary, `append-sprint-entry --content-file <input>` accepts a supplied comment, summary or progress annotation with a workspace, artifact, outline-stage or activity target. `list-sprint-entries` reads bounded history (`--sprint-id`, `--target-file`, `--limit`, `--cursor`). `clear-sprint-history` requires an exact `--sprint-id`, `--target-file` or `--workspace` selection; it previews by default and applies only with `--apply`. History is bounded, losslessly compressed disposable runtime data, not acceptance or freshness authority; pruning and partial retention are reported. Canonical artifacts are never removed by history cleanup. Input and retention contracts are `sprint-entry-v1.md` and `sprint-history-v1.md`.

## Artifact presentation metadata

Current catalog 16 retains optional `repository_ids` to outlines/specs/full plan members/lightweight plans and optional `related_artifacts` and `products` to task-plans. Use the existing semantic-input writers; scaffolds list optional fields without inventing involvement. Omission preserves authored metadata during repairs; explicit empty lists clear it. These fields describe navigation, not execution authority or acceptance. Missing historical metadata needs no backfill. See `references/assets/orchestration/contract/artifact-presentation-v1.md` for exact typed links, current versus commit products, and compatible schema revisions. Retained task-plans are presented alongside specification-level roots without a shadow full workflow.

## Semantic YAML and scoped flows

Catalog 16 now supports new outline-specification-v3, specification-v3 and task-plan-v3 semantic YAML (serialized 3/2/2), task-v5 forward links (serialized 4), and an optional independent semantic-model-v2. Follow [Semantic flows](../../references/assets/orchestration/contract/semantic-flow-v1.md) for exact shapes. Use existing native writers, with YAML as the ordinary authoring/scaffold choice. Explicit supported Markdown outline/spec/light input stays compatibility in the same family/ID namespace, without a legacy flag or forced conversion. Duplicate formats/lifecycle locations refuse; active/archive/outline/qualification and historical authority owners remain unchanged.

Agents author repository roles/relations, capabilities/business branches and component responsibilities, plus `specification-v3`'s two required flowchart carriers—`business_flow` (top-down general pattern breakdown: expected behavior, observations, classified gaps) and `implementation_flow` (bottom-up composition: solution actions, `outputs[]`, `inputs[].from` seams)—anchoring local obligations, settled decisions, and open questions on the relevant flowchart nodes while reserving specification root strictly for global cross-cutting items. All three model levels are semantic; no symbols/headings-to-business-role inference or model-completeness gate follows. A captured CodeGraph route needs no model or live provider. Retain source-node identity and the available exact basis rather than substituting latest source. Meaningful I/O/context is optional; normative constraints remain once in stable obligations, with explicit YAML AUTH IDs and applicable global authority preserved once. Task-only `source_node_ids` and selected indexed reverse links give navigation, not broader authority, spec backlinks or fulfillment.

```bash
uv run scripts/orch.py write-semantic-model --content-file <semantic-input.yaml> --id model-example
uv run scripts/orch.py list-semantic-models
uv run scripts/orch.py read-semantic-model --id model-example --scope children --node-id <entity-id>
uv run scripts/orch.py read-spec-flow --id spec-example --view business --scope roots
uv run scripts/orch.py read-spec-flow --id spec-example --view implementation --scope detail --node-id <action-id>
uv run scripts/orch.py convert-flow-artifacts --input-file <selected-agent-mapping.yaml> --dry-run
```

Readers return one semantic-projection JSON (model list uses JSONL), preserving true boundary endpoints, direction, branches/loops, conditions and on-demand detail. Scope/coverage distinguishes complete, partial, unloaded and unavailable. Spec roots leave task coverage unloaded; selected task-link pages and exact link resolution avoid loading a full task map or linked file bodies. Absence is unavailable, not verified empty architecture. CLI authoring/planning needs no GUI/renderer/CodeGraph. A projection grants no content access, source writes or acceptance.

Conversion applies only explicit agent-authored mappings and exact source basis through `convert-flow-artifacts --dry-run|--apply`; no heading-derived nodes, fleet migration, archive rewrite or reacceptance of pinned records. Keep pinned legacy records supported. Lightweight work remains one compact record with embedded steps and actual outcome, no synthetic spec/model/full tree or per-step gate.

Scoped graph reads use `semantic-projection-v2` and the ignored workspace SQLite
index. Normal reads decode selected summaries/detail only. Cold or stale indexes
rebuild from canonical files; no source migration is implied. Defaults are
`--limit 50`, subtree `--depth 1`, `--max-nodes 128`, `--max-relations 128`, and
`--max-bytes 65536`. Supported ranges are limit 1–256, depth 0–64, nodes 2–256,
relations 1–256, and bytes 1024–262144. Hard node bounds include boundary stubs;
bytes count the exact UTF-8 JSON output including whitespace and newline. Follow
one `next_cursor` until absent, including deferred edge-only pages. SQL work is
finite; indivisible authority/detail or exhausted work returns a typed diagnostic
with unavailable coverage. Scoped operational refusals are JSON on stdout with
exit zero; malformed selectors remain nonzero CLI errors.

Specification roots leave task coverage unloaded. Use
`read-spec-flow --id <spec> --view <business|implementation> --scope task-links
--node-id <node> [--link-mode direct|descendant]` for selected pages. Resolve one
admitted reference using `--scope resolve-link --node-id <node> --link-id <opaque>`;
resolve a unique view with `--scope node-view --node-id <node>` and omit `--view`.
Task cursors bind specification, admitting indexes, root plans, phases, tasks and
lightweight plans, including task-only edits. Graph and task generations are
separate opaque input identities; authored basis revision retains its own meaning.
Warm freshness streams contributor file metadata under a finite work budget to
detect external edits. Its cost grows with contributor count; an exhausted budget
refuses explicitly. It does not load task bodies or a full in-memory inventory.
