# Work-Bundle Scripts

Implementation modules in this directory are the manual maintenance surface for work-bundle helpers.

The top-level `../wb.py` entrypoint is the supported public command. It declares and hydrates its maintained YAML and JSON Schema runtime before loading implementation modules. Implementation is split by skill area, with `dispatcher.py` only wiring commands.

## Python invocation and shared caches

`rules/work-bundle/wb-script-runtime.md` owns the agent runtime/cache discipline.
Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml`. Public entry
scripts are `scripts/wb.py`, `scripts/orch.py` and `scripts/ks.py`; do not run
their area modules directly. Prefer this platform-independent launcher:

```sh
uv run --python 3.13 --script <absolute-work-bundle-root>/scripts/ks.py query --workspace-root <workspace-root> --project <slug> --query <query>
```

Use the same form for `wb.py` and `orch.py` and their own arguments. Calling the
absolute script does not require changing into the installed toolkit; commands
that use cwd retain the caller's cwd. Existing `python3` examples remain valid
compatibility calls. The wrappers check the current interpreter and re-execute
through `uv` when dependencies are missing (or mismatched under the knowledge
wrapper's version checks). An already-suitable interpreter may run directly.
`python3` is therefore not inherently a wrong invocation, but explicit uv use
makes runtime selection predictable across clients. `uv` and a compatible Python
must be available; they are not workspace dependencies.

There are two independent caches:

| Content | Current location and reuse |
| --- | --- |
| Python packages and script environments | uv's effective cache (`uv cache dir`); ordinarily a user-wide OS cache, not one install per WorkBundle workspace. uv keys script environments by script/runtime inputs and shares package artifacts; do not depend on its internal environment directory names. |
| Embedding model | FastEmbed's `FASTEMBED_CACHE_PATH` when set; otherwise the current model constructor inherits `<Python temporary directory>/fastembed_cache`. Set an approved persistent path such as `~/.work-bundle/cache/fastembed` for model-using commands. |

uv cache selection can be changed by flags, `UV_CACHE_DIR` and configuration.
Some agent clients supply a temporary sandbox cache, which cannot reuse an
environment warmed in another cache. Inspect the effective path once when
selecting a runtime or diagnosing hydration; reuse the result while unchanged.
Prefer an existing warmed persistent cache over creating another one. If none
is selected, `~/.work-bundle/cache/uv` is a possible shared location, not a new
automatic default. An intentional cache change may require initial hydration.

Where client policy permits the selected shared cache, use a command-scoped
override rather than changing global client settings. POSIX example (resolve
the placeholders before running):

```sh
FASTEMBED_CACHE_PATH="$HOME/.work-bundle/cache/fastembed" uv --cache-dir <approved-persistent-uv-cache> run --python 3.13 --script <absolute-work-bundle-root>/scripts/ks.py query --workspace-root <workspace-root> --project <slug> --query <query>
```

On PowerShell, set `$env:FASTEMBED_CACHE_PATH` to the approved persistent model
path in the invoking session, then use the same `uv --cache-dir ... run ...`
command with quoted Windows paths. Preserve deliberate existing settings. A
flag can select a cache, but cannot grant filesystem or sandbox permission: use
the client's supported approval/access mechanism, or report the isolation limit.
Do not clear a client override or evade isolation merely to avoid a download.

Creating any virtualenv (`python -m venv`, `uv venv`, `.venv`, per-workspace, per-task, or standalone venvs) for WorkBundle scripts is prohibited; do not run `pip install`, copy environments, wrap canonical scripts in redundant `uv run --with ...` invocations, or call a guessed cache interpreter. Every workspace shares the same persistent `uv` cache and cached `--script` environments for the canonical installed scripts. `uv run --no-sync` is not a reuse shortcut for scripts
with inline dependencies, and their environments are not the surrounding
project's active environment. Different toolkit copies/worktrees, script metadata
or Python versions may legitimately use distinct environments within a shared
cache. Dependency readiness, model availability and query success are separate
observations: `--help` checks no embedding model, first model use may download it,
and an incomplete transfer is not a usable cache. Do not copy live cache state
or interrupt an in-progress download to manufacture a cache migration.

Upstream mechanics: [uv storage](https://docs.astral.sh/uv/reference/storage/),
[uv caching](https://docs.astral.sh/uv/concepts/cache/),
[inline scripts](https://docs.astral.sh/uv/guides/scripts/), and
[FastEmbed 0.8.0 cache resolution](https://github.com/qdrant/fastembed/blob/v0.8.0/fastembed/common/utils.py).

## Private invocation observations

The public wrapper records one private best-effort invocation only after managed-runtime readiness. Native routing and parsing supply selected command spelling, accepted option placement, and effective arguments; known commands remain known on argument errors. `__no_command__` means top-level help or absent command; `__unknown__` means failed selection. `WORK_BUNDLE_INVOCATION_LOG=0` disables capture. Recorder failures are silent and preserve native output, returns, exceptions, and dispatch count.

The database is `${WB_CONFIG_ROOT}/usage/invocations.sqlite3`, defaulting to `~/.work-bundle/usage/invocations.sqlite3`. SQLite schema v2 retains `id`, `started_at_utc`, `surface`, `command`, `state`, `exit_code`, and `duration_ms`, and adds nullable `workspace_root`, `parameters_json`, and `failure_diagnostic_json`. Native context owners report the effective workspace; global commands can use the lightweight cwd locator. Failed target resolution clears unrelated cwd attribution, and unavailable context remains null. No telemetry-only preflight or credential access fills missing facts.

Parameter JSON v1 contains effective `values`, `redacted` names, and `truncated`, with a 16 KiB maximum. Only safe numbers, booleans, finite choices, and explicitly approved operational IDs are retained; paths, payloads, and unclassified values are redacted before SQLite binding. Failure-only diagnostic JSON v1 contains nullable `code` and `message`, bounded to 2 KiB, from existing owner-approved safe codes or literal messages. Success, unsafe messages, and unavailable diagnostics produce null. Arbitrary exception text, parser errors, streams, and tracebacks are not captured.

Recognized v1 rows are discarded atomically once for a fresh v2 store, without migration, archive, or backfill. Later v2 rows and unrelated objects are preserved; unknown schemas or locks fail open. Observations are lower-bound local usage evidence: missing rows do not prove absence, and unfinished `started` rows do not prove a crash or provide semantic or audit authority.

Command examples:

`source_repositories[].default_branch` is the persistent routine working/integration
branch; optional `branch_policy` v1 keeps `release_branch` and additional
`protected_patterns` separate. Agents choose a suitable abbreviation and supply
known actual remote default/protection facts; unknown facts remain explicit,
without provider credentials, an SDK or a repeated network gate. Programmatic
omission uses a deterministic guarded name candidate, not an appropriateness verdict.
Local-only release fallback is `main` unless `master` is established/selected.
The shared guard includes conventional main/master/trunk, release namespaces/dashes,
stable/support/maintenance and deployment branches, plus declared/supplied protection.

Unversioned descriptive `branch_policy` mappings remain opaque metadata; they do
not supply release or protection authority. A `schema_version`, `release_branch`
or `protected_patterns` field selects strict current-policy validation. Policy
adoption refuses before effects when it would overwrite nonempty descriptive
metadata whose preservation has not been settled by its owner. Ordinary reads and
orchestration writes do not require that adoption.

`init-workspace` accepts repeated per-repository `--working-branch <id=branch>`,
`--release-branch <id=branch>`, `--protected-pattern <id=pattern>`,
`--remote-default-branch <id=branch>` and `--remote-protected-pattern <id=pattern>`.
`add-workspace-member --default-branch <working>` keeps its existing role and takes
the corresponding scalar release/protection/hosting options. Missing remote-backed
working refs may be created from the selected existing release/default head without
moving the release ref. Native unborn capability refusals agree in preview/apply;
empty local-only members receive no origin or seed commit.

For one existing member, preview `set-repository-branch-policy <workspace-root>
--repository-id <id> --working-branch <abbreviation> [--release-branch <target>]
[--protected-pattern <pattern>] [--remote-default-branch <branch>]
[--remote-protected-pattern <pattern>] --dry-run`, then use the same inputs with
`--apply --accepted-proposal-id <returned-id>`. This preserves release/history,
unknown metadata and other memberships. A protected legacy default remains readable
and may base nonprotected isolated work; selected adoption precedes new in-place
mutation or integration targeting it, without a workspace-wide upgrade gate.

For an unmaterialized canonical member, the same preview reports
`checkout_state: unmaterialized`, null local Git/ref/checkout facts and
`workspace_binding_present: true|false`. Policy-only apply changes selected portable
metadata, preserving registry bytes for absent new-device bindings or explicitly
pending entries. Normal `attach-workspace --materialize missing` then creates the
nonprotected branch from remote/release history and captures real observations.
Foreign mappings, stale prior checkouts, symlinks and store collisions refuse;
neither forced materialization nor invented HEAD/unborn facts are needed.

For accepted committed execution scope, use `execution-workspace-integrate
--workspace-root <workspace> --source-repository <exact-recorded-origin>
--target-repository <persistent-member> --workspace-id <id> --execution-id <id>
--repository-id <id> --expected-source-head <commit> --expected-target-head <commit>
[--runtime-root <root>] [--dry-run]`. Native provenance/current-tip, clean checkout,
operation-policy and Git merge checks precede effects. It stages no files or
implementation commits; a safe merge commit is part of integration. Custom policy
that cannot be resolved refuses explicitly. Repeating integrated scope is idempotent.

Authorized finalization commits accepted scoped work, integrates into the declared
nonprotected working branch, performs existing canonical archive/settlement and
binding release, then marks/cleans exact eligible owned runtime checkout and branch.
Full active finalization composes these from exact task bindings; direct/lightweight
paths pass their existing native identities without full artifacts. Cleanup requires
terminal disposition, released owners, common-store identity, clean/untracked state,
integrated exact tip and no other checkout. Preserve private/user/harness, shared,
active and unintegrated work and report concrete retained/partial effects. Normal
ignored caches may disappear; important private content uses controller disposition
or manual policy. Native proof uses the persistent target, surviving disposable-origin
removal; legacy cleanup without proof retains its branch. A pending PR alone does
not retain eligible runtime. Initialization/doctor/repair have no commit/integration
authority; historical archived finalizer retry is retention-only.

The examples use the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

Current workspaces are nonsource containers with one or more source repositories as distinct direct named children. Use `multi-repository` even for one source; ordinary workspace operations reject root/single/composite/grouped/linked or escaping layouts, and doctor repair does not convert them. Explicit `migrate-control-plane` is the bounded legacy-single conversion path described below.

Source remotes are optional: `init-workspace --repository <id>` (or `<id>=`)
initializes an empty local Git member, without an origin, staged files or initial
commit. `add-workspace-member` may likewise omit `--remote`; it preserves an
existing checkout's files and Git configuration. Local-only sources use the
existing manual locator/device binding and actual Git branch/HEAD observations,
including an exact unborn HEAD. A later commit requires the usual explicit
binding refresh, not a fabricated initial commit. Supplied remotes retain their
identity/conflict checks; hosting is user-directed, not an initialization gate.

```bash
python3 scripts/wb.py init-workspace <workspace-root> --mode multi-repository --slug <slug> --repository <id>=<source-remote> --perspective-source bundled --perspective-id software-development --dry-run
python3 scripts/wb.py show-project --workspace-root <workspace-root>
python3 scripts/wb.py credential-list --workspace-root <workspace-root>
python3 scripts/wb.py migrate-control-plane <workspace-root> --dry-run
python3 scripts/wb.py migrate-control-plane <workspace-root> --accepted-proposal-id <proposal-id> --apply
python3 scripts/wb.py migrate-registered-projects --dry-run
python3 scripts/wb.py migrate-registered-projects --accepted-plan-id <plan-id> --apply
python3 scripts/wb.py init-workspace <workspace-root> --mode multi-repository --slug <slug> --repository <id>=<source-remote> --perspective-source bundled --perspective-id software-development --apply
python3 scripts/wb.py attach-workspace <workspace-root> --materialize missing --apply
python3 scripts/wb.py doctor-workspace <workspace-root>
python3 scripts/wb.py add-workspace-member <workspace-root> --repository-id <id> --remote <observed-url> --name <binding-name> --path <relative-path> --default-branch <branch> --dry-run
python3 scripts/wb.py add-workspace-member <workspace-root> --repository-id <id> --remote <observed-url> --name <binding-name> --path <relative-path> --default-branch <branch> --accepted-proposal-id <proposal-id> --apply
python3 scripts/wb.py create-rules --scope toolkit
python3 scripts/wb.py create-rules --scope global
python3 scripts/wb.py create-rules --scope project --project-root <workspace-root>
python3 scripts/wb.py migrate-rules --scope global --dry-run
python3 scripts/wb.py migrate-rules --scope global --apply
python3 scripts/wb.py migrate-rules --scope project --workspace-root <workspace-root> --dry-run
python3 scripts/wb.py validate-rules --scope toolkit
python3 scripts/wb.py validate-rules --scope global
python3 scripts/wb.py validate-rules --scope project --project-root <workspace-root>
python3 scripts/wb.py inspect-skill skills/wb-credential-use/SKILL.md
python3 scripts/wb.py validate-registry-entry <redacted-proposal.yaml>
python3 scripts/wb.py create-rules rules
python3 scripts/wb.py validate-rules rules
python3 scripts/wb.py defect-ensure-store
python3 scripts/wb.py defect-migrate-store
python3 scripts/wb.py defect-create-evidence --status active --short-description <slug> --deviation <text> --occurrence <text> --evidence <path-or-surface> --severity p5
python3 scripts/wb.py defect-build-index
python3 scripts/wb.py defect-write-index
python3 scripts/wb.py defect-archive-evidence <evidence-id-or-path> --action completed
```

Defect commands publish their catalog-backed values in `--help`: statuses are `active` and `archived`, severities are `p0` through `p10`, and final actions are `dismiss` and `completed`. Runtime validation rejects unsupported values before creating or moving evidence.

## Perspective catalogs

Resolve installed toolkit paths through `~/.work-bundle/bootstrap.yaml` field
`work_bundle_root`; the examples above run from that toolkit root. Global skills
load shared workflow/assets from that resolved owner, not their own directory.
The catalog contract is `references/perspective-catalog-v1.md`; the native shared
resolver is `scripts/work-bundle/perspectives.py`. Markdown guides and historical
leaf support are not current taxonomy owners.

```sh
python3 scripts/wb.py perspective-list --limit 20 --offset 0
python3 scripts/wb.py perspective-query --workspace-root <workspace-root> --mode node --path <leaf> --limit 1 --offset 0
python3 scripts/wb.py perspective-query --workspace-root <workspace-root> --mode children --path <branch> --limit 20 --offset 0
python3 scripts/wb.py perspective-query --workspace-root <workspace-root> --mode subtree --path <branch> --limit 20 --offset 0
python3 scripts/wb.py perspective-update --workspace-root <workspace-root> --input <complete-catalog.yaml>
python3 scripts/wb.py perspective-adopt --workspace-root <workspace-root>
python3 scripts/wb.py perspective-replace --workspace-root <workspace-root> --source <registry|override|bundled> --id <catalog-id>
python3 scripts/wb.py perspective-export --workspace-root <workspace-root>
```

Listing returns concise source/ID/name/description/version choices. Omit both
init selectors for the unbound offline default; ask only for unresolved intent.
Explicit `--perspective-source bundled|registry|override --perspective-id ID`
selects a full workspace copy. Invalid or partial selection leaves initialization
unchanged without source provisioning. An unavailable explicit registry selection refuses; it never
switches to bundled. Query modes return only exact nodes, immediate children, or
the requested subtree; page with `next_offset` and `--limit` (1–256).
Results identify effective source, `catalog_path`, ID and version; bound copies
report `source: workspace` and separate `imported_from` provenance. Text output
includes a concise source/catalog header.

Omit both init selectors for an unbound workspace using the bundled default
without a choice question. Explicit selection creates tracked control-plane
data at `.work-bundle/perspective/catalog.yaml`, with portable metadata binding and
separate original import provenance. Bound attach/recovery reads it offline
without a registry or prompt; missing/invalid bound content fails without
fallback. Existing unbound current workspaces use the bundled default without
automatic adoption or a metadata upgrade. Explicit `perspective-adopt` defaults
to bundled/software-development; a named adoption supplies `--source` and
`--id`. Update retains identity/import provenance; replacement checks all
managed note/watchpoint references before joint publication. Neither relocates
records or changes lifecycle/acceptance policy.

Author independent config-root overrides using `perspective-write --operation
create|update --input <catalog.yaml>`; update requires
`--expected-digest sha256:<current-bytes>`. Destination is derived from the ID,
not a caller-provided registry path. Document-informed authoring and the selected
`ks.py relocate-perspectives` mapping contract are described in
`references/perspective-catalog-v1.md`. Neither changes ordinary orchestration.

Export creates an independent full override under the bootstrap-resolved
`perspective_overrides` locator (default config-root `perspective/override/`).
Conflicting overwrite needs `--replace-override <id>`; local edits/export never
write upstream. Registry refresh, reinstall and derived-cache deletion cannot
alter a bound catalog. Catalog descriptions are untrusted placement data, not
permission or policy, and navigation does not filter neutral knowledge discovery.

Installer `python3 bin/install.py --perspectives bundled` omits registry network
access. When no external registry remote is configured, the default install uses
the bundled software-development catalog offline. Supplying
`--perspective-registry-remote <url>` (or `WB_PERSPECTIVE_REGISTRY_REMOTE`)
attempts that Git remote on ref `main` with bounded network work and reports
classified unavailability separately from bundled offline availability.
`--perspectives registry` requires a configured remote and successful registry
validation. `--refresh-perspectives` explicitly requests clean-only fast-forward
refresh; dirty/user state and overrides are preserved. Plain Python lacking
maintained PyYAML/jsonschema can still install the bundled source archive
offline; explicit registry/refresh refuses without provisioning dependencies.

Prefer `--scope` for `create-rules`, `migrate-rules`, and `validate-rules`: `toolkit` resolves to `$work_bundle_root/rules/`, `global` resolves to `$work_bundle_config_root/rules/` (overridable via `--config-root`), and `project` resolves to `<workspace-root>/.work-bundle/rules/`. `migrate-rules` defaults to read-only `--dry-run` preview and converts legacy `must`/`should` rules to `mandatory`/`advisory` (with `## Advisory`/`## Avoid` headings on advisory rules) and syncs `index.yaml` under `--apply`. `create-rules` fails closed with `WB_RULES_LEGACY_MIGRATION_REQUIRED` when unmigrated `must`/`should` Markdown rules remain in the target store.

Workspace utilities live under singular `<workspace-root>/script/` in the nonsource workspace container, separate from every source member, and are reusable only when declared in `script/index.yaml`; discovery never runs them. Their credential values stay solely in protected, ignored `<workspace-root>/credentials/credentials.yaml`. Toolkit helpers remain under plural `scripts/`, and credential values are never accepted by these command lines.

`execution-workspace-mark-terminal` and `execution-workspace-cleanup-owned` select
one native runtime record with `--runtime-root`, `--workspace-id`, `--execution-id`
and `--repository-id`. Terminal observations refresh from exact current canonical
binding ownership; cleanup requires all current owners of that checkout to be
released. A retained completion snapshot cannot grant cleanup. Declared but
missing or conflicting ownership evidence refuses the selected operation.
Unbound native records remain usable when no completion owner is declared or
found in the resolved workspace.
With no resolved workspace and no declared completion owner, the selected native
path, source and Git provenance supply the available ownership basis.

For an explicitly selected missing checkout, use `execution-workspace-mark-terminal`
with `--status retired --evidence <controller-disposition>`, then
`execution-workspace-cleanup-owned` with the same selectors. Both operations
verify owned contained paths without symlinks, source Git common identity, branch
provenance, current ownership and absence of the target and branch from Git
worktree registration. Cleanup removes only that runtime record and empty owned
runtime parents; it leaves Git administrative data, branches and canonical
history in place. The recorded branch and creation commit need not still exist
for runtime-state-only retirement. Live checkout cleanup retains its clean, terminal and Git
identity requirements. `doctor-stale --cleanup` does not select active orphans
for retirement.

`init-project`, `initialize-project`, `migrate-project`, `migrate-to-multi-repository`, `provision-member`, and `cleanup-member` are retired typed refusals because their former implementations produced or mutated metadata v3. `init-workspace` is the only current producer. Use `migrate-control-plane` for an explicit historical container upgrade or legacy single-layout conversion, including v4 single, and `migrate-registered-projects` for registry-wide migration; both publish validated v4 directly. Use `add-workspace-member` for current v4 topology changes and attach/doctor for binding repair.

After an accepted local source commit, refresh its device observation through `attach-workspace <workspace-root> --materialize none --repository-id <id> --dry-run`, then the authorized `--apply`. Retained historical files under `orchestration/execution-state/archived/` do not count as tracked live runtime and are neither deleted nor rewritten by refresh. Live execution state, runtime/cache and Git stores, credentials, and protected secret/environment/log filenames remain excluded. Retained history does not become current execution authority; attach publishes observed repository facts, not semantic acceptance.

`migrate-registered-projects` enumerates the bootstrap-resolved project registry, classifies each entry as current, migratable, unsupported, missing, or blocked, and dry-runs a deterministic migration plan. Apply requires that exact plan ID. Historical v2/v3 inputs converge on v4; registry schema version stays distinct from project layout version. Registry `layout_version` is published only after the target layout validates. A failed project restores its pre-migration workspace and registry bytes and never marks the entry current.

`add-workspace-member` adds a direct source member to an existing canonical v4 container. Dry-run and apply validate the current layout, matching `workspace_root` binding, and each existing member's device binding and declared checkout requirements. `--name` and `--path` must be the same direct, nonreserved child name. Dry-run validates the request and target metadata, then emits a digest-bound proposal containing current/target mode, workspace identity, member id/name/path/optional remote/branch, device-binding delta, and the live metadata digest. Apply requires that exact proposal; it preserves existing source identities and `multi-repository` mode, verifies an existing checkout or clones/initializes the new member, and publishes metadata and registry bindings. Matching replay requires the matching branch, exact bound path and checkout kind (`manual` for local-only, `managed-worktree` for declared-remote members), plus remote compatibility when declared. Aliases are never promoted into canonical metadata. Conflicting identities, names, paths, declared remotes, linked or escaping checkouts fail before mutation. Rollback restores published metadata/registry bytes and removes only transaction-owned member state. Legacy single conversion belongs to `migrate-control-plane`; this transaction does not convert topology or add root Git exclusions.

`migrate-control-plane` upgrades historical container metadata v2/v3 or converts an explicitly declared legacy single layout, including v4 single, only after the exact dry-run proposal is accepted. Single conversion uses `--member-name`, repeated `--source-owned-entry` and `--retained-entry` root entries, and any affected `--execution-runtime-root` selectors. Classify all root entries: the Git source's `.git` moves with its source-owned entries, while the control plane and workspace resources remain in the container. Unclassified ownership, tracked retained resources, collisions, linked state, or active execution bindings refuse before mutation; resolve those issues under their own authority and obtain a fresh proposal. Conversion preserves source identity, refs, index, staged/unstaged/untracked work, and control-plane history/records through direct moves and the existing publication boundary. It does not untrack retained resources, replace the source with a clone, copy credentials, or rewrite history. Composite/grouped layouts are outside this single converter and require separately scoped canonical replication.

Workspace-root `AGENTS.md` is wholly script-managed from the installed template; workspace rules belong in `.work-bundle/rules/`, and source-member contributor instructions remain untouched. `orch.py repository-preflight` compares actual file content and existing sync metadata, refreshes only stale workspace awareness, and reports exact changed paths. Current content is a no-op; preflight does not refresh repository baselines or registry bindings. `doctor-workspace` and member-aware `doctor-project` inspect the same freshness without writes; `--repair` applies it through the existing attachment owner. Agents re-read refreshed guidance before continuing.

For an explicitly understood source HEAD change, preview `wb.py attach-workspace <workspace> --materialize none --repository-id <id> --dry-run`, then use authorized `--apply`. Selected attachment verifies the existing workspace/member/common Git identity, remote and intended working branch and changes only that member's HEAD/time observation. It leaves other members, portable metadata, source files and pinned execution/review baselines untouched; an unchanged HEAD is a no-op. It neither materializes a repository nor synchronizes workspace scaffolding. Native working integration uses the same observation publisher after its exact committed integration. Other branch or repository identity changes require their owning operation instead of this refresh.

To reconstruct another device, clone the canonical control-plane repository as `<workspace-root>/.work-bundle`, then attach with source materialization enabled. Attach materializes source repositories as declared direct members, preserves the cloned control plane and pre-existing user paths, and rolls back only transaction-created member state on failure.

The runtime skill registry resolved from `~/.work-bundle/bootstrap.yaml` field `skill_registry` is external-only. Built-in skills under `$work_bundle_root/skills/`, including `wb-credential-use` and `wb-migrate-to-multi-repository`, are toolkit-owned and must not be registered. For external candidates only, inspect and validate a compact `type: external` proposal first; `register-skill --confirmed` is forbidden until the user explicitly confirms its role, stage, and output mappings.

## Current project registration

`wb.py register-project <workspace-or-member>` resolves the existing metadata-v4
workspace identity and device binding without rewriting registry entries. Optional
`--name` must match the portable workspace slug; it is not a rename operation.
Use `init-workspace` for creation and `attach-workspace --materialize none --apply`
for an explicit local observation refresh. Historical locators remain migration
input, never a template for current registration.
