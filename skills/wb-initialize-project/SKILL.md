---
name: wb-initialize-project
description: Initialize, validate, or doctor canonical WorkBundle containers with one or more direct source members, and explicitly migrate historical container metadata or legacy single layouts through current control-plane commands. Use for workspace creation, attachment, registry/device binding, or explicit historical metadata migration.
---

# Initialize a WorkBundle Workspace

Use the public `scripts/wb.py` entrypoint. It owns its maintained YAML and JSON Schema runtime; do not substitute release CI or direct module imports for the supported command.

## Current authority

- Resolve `work_bundle_config_root` as `~/.work-bundle/` and read its `bootstrap.yaml` before locating registries or toolkit assets.
- Treat `$workspace_root/.work-bundle/project.yaml` metadata v4 as portable project/topology authority for identity, repository topology, any declared canonical remote, branch policy, and operation policy.
- Treat the matching `device_bindings[workspace_id]` in the bootstrap-resolved project registry as local workspace/member path and observation authority.
- Keep `work_bundle_config_root`, `workspace_root`, and each selected member `project_root` distinct. A member selector must join to the selected workspace by workspace and repository IDs; never infer authority from a locator path.
- Use workspace-root `script/index.yaml` for utility discovery, separate from every source member. Discovery does not authorize execution.
- Discover project rules from `$workspace_root/.work-bundle/rules/index.yaml`.
- The root `rules/index.yaml` is legacy-only, so preserve it as a legacy artifact only during explicit migration.
- Follow central `AGENTS.md` index-first discovery and exact-context selected-body reuse; accepted workers consume carried task-local obligations.
- Never open or ingest `credentials/credentials.yaml`; validate only its protected structure and permissions.

## Public operations

Create current workspaces with:

The example uses the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

```text
python3 "$work_bundle_root/scripts/wb.py" init-workspace <workspace-root> --slug <slug> --repository <id[=remote]> --working-branch <id=abbreviation> --release-branch <id=release-target> --mode multi-repository [--protected-pattern <id=pattern>] [--remote-default-branch <id=branch>] [--remote-protected-pattern <id=pattern>] [--perspective-source <bundled|registry|override> --perspective-id <catalog-id>] (--dry-run|--apply)
```

Source remotes are optional. Use `--repository <id>` (or `<id>=`) to initialize an empty local Git member; `add-workspace-member` likewise omits `--remote`. No origin, staged files or initial commit is created. Use a supplied remote only when the user provides it or authorizes its creation; do not block local work on hosting. Local-only sources retain their manual locator/binding; empty HEAD means a verified unborn branch. `attach-workspace --materialize missing` can initialize a missing member.

Choose a suitable nonprotected workspace/repository abbreviation for the routine working branch; `default_branch` retains that role. Keep the intended release/PR target in optional `branch_policy` v1 (`release_branch`, `protected_patterns`). Local-only release fallback is `main` unless `master` is explicitly selected/established. Consume supplied actual remote default/protection facts when available and state unknown limits; no provider, token, repeated online check or invented unprotected claim is required. Omitted working choices for programmatic callers use a deterministic name abbreviation only as a guarded candidate, not an appropriateness verdict.

The shared guard protects conventional main/master/trunk, release namespaces/dashed lines, stable/support/maintenance and deployment branches, plus the declared release target and supplied additions. Do not duplicate its matcher or weaken it by omitting the extension. Remote-backed materialization may create the missing working branch from an existing selected release/remote-default head while preserving that ref. Native unborn capability is checked in preview and apply; do not substitute a seed commit.

`add-workspace-member --default-branch <working>` retains its existing working-role input and accepts scalar release/protection/known-hosting inputs. For selected existing-member adoption, preview `set-repository-branch-policy <workspace-root> --repository-id <id> --working-branch <abbreviation> [--release-branch <target>] [--protected-pattern <pattern>] [--remote-default-branch <branch>] [--remote-protected-pattern <pattern>] --dry-run`, then apply the same inputs with `--apply --accepted-proposal-id <returned-id>`. Preserve release/other refs, history, unknown metadata and unrelated memberships. Legacy protected defaults remain readable and may base isolated nonprotected work; adopt only before new in-place mutation or working integration targeting that default. Initialization/doctor/repair never gain staging, commit or integration authority.

For an unmaterialized canonical member, the same preview reports `checkout_state: unmaterialized`, null local Git/ref/checkout facts and `workspace_binding_present: true|false`. Policy-only apply changes selected portable metadata and preserves registry bytes, supporting absent new-device bindings or explicitly pending entries. Then normal `attach-workspace --materialize missing` creates the nonprotected branch from remote/release history and captures actual observations. Foreign mappings, stale prior checkouts, symlinks and store collisions refuse; do not force materialization or invent HEAD/unborn facts.

New materialization uses an independent bare store at `.work-bundle/git/<repository-id>.git` and a registered Git worktree at the direct member path. The store is ignored by the control-plane Git repository, not part of its history. Git worktrees are supported; filesystem symlinks/junctions are not a source-layout substitute. Existing ordinary checkouts remain readable and executable; doctor diagnoses their actual Git layout without converting them. New member publication requires the managed layout. For a user-selected ordinary direct member, use `migrate-control-plane <workspace-root> --managed-source <repository-id> --dry-run`, then the exact accepted proposal ID on `--apply`. It preserves source files, index, refs and configuration and refuses active execution or unsafe Git state. This is not permission to migrate any live workspace automatically.

Attach local materializations with `attach-workspace`, inspect with `show-project`, validate with `validate-project`, and diagnose with `doctor-workspace` or `doctor-project`. These operations consume the same metadata-v4/device-binding join. The root is a nonsource container; source members are distinct direct named children, including the one-source case. Root/single/composite/grouped, filesystem-linked or escaping layouts fail; doctor repair does not convert source layout or create a migration gate for ongoing execution.

`init-project` and `initialize-project` are retired and return `WB_CURRENT_INIT_COMMAND_RETIRED`; they must not create metadata v3 or act as producer aliases.

### Perspective choice

Omit both selectors for an unbound workspace using the bundled software-development
default when knowledge tools need it. No choice question, registry lookup or
migration is required. For a requested customization, use `perspective-list`
to show concise named choices, or the placement guide's document-informed local
authoring procedure. Ask only when intent is unresolved. Honor an explicit source/ID;
partial or invalid selectors refuse before effects and never substitute a default.

Explicit selection copies the complete selected catalog to
`.work-bundle/perspective/catalog.yaml` and records its workspace-relative binding
and import provenance in portable metadata through the same staged transaction.
Track/recover this control-plane data with metadata. Bound attachment uses that
local copy without another prompt or registry checkout; missing/tampered bound
data reports a catalog failure without fallback. Registry refresh or reinstall
does not change a bound workspace.

Existing unbound current workspaces retain the bundled default on reads and
attachment without adoption. Only explicit `perspective-adopt --workspace-root
<workspace-root>` binds the default; optional exact `--source` plus `--id`
selects a named catalog. Local full-catalog update, identity replacement and
override export use the native perspective commands documented in
`$work_bundle_root/references/assets/keep-summarizing/perspectives.md`.
They preserve reference protection, historical read/migration roles and original
import provenance where applicable; no automatic note rewrite, format upgrade,
upstream write or new acceptance gate follows.

Historical metadata and legacy single layout are explicit migration inputs only:

- Use `migrate-control-plane <workspace-root> --dry-run` for a legitimate historical container upgrade or legacy single-layout conversion, including v4 single. For single conversion supply settled `--member-name`, repeated `--source-owned-entry` and `--retained-entry` root entries, and any affected `--execution-runtime-root` selectors. The proposal names exact moved/retained ownership; ambiguity refuses rather than guessing.
- Apply only with the exact accepted proposal ID; publish validated metadata v4 directly without installing an intermediate current v3.
- Use `migrate-registered-projects` for explicit registry selection through its existing accepted plan. It does not authorize a silent sweep or recreate current single mode.
- Preserve historical bytes/unknown portable fields where the migration contract allows them. Unsupported versions, composite/grouped layouts, unsafe active bindings, collisions/links and tracked retained-resource conflicts fail before mutation. The single converter relocates Git/manual source entries while keeping the control plane/resources in place; it preserves refs/index/staged/unstaged/untracked work and control-plane history/records. No auto-untracking, replacement clone, credential copying or history rewrite.

Agents do not edit the project registry directly and do not change an external repository's Git config. Supply semantic inputs such as `--repository <id[=remote]>` to the owning public transaction.

## Mutation boundary

Validate schemas, workspace/member containment, branch policy, canonical remotes, device-binding joins, and effect-bearing inputs before writes. Publish project metadata and registry/device bindings atomically or through the existing recoverable transaction. Preserve unrelated registry entries, templates, rules, knowledge, orchestration artifacts, and source-member contributor instructions.

The workspace-root `AGENTS.md` is wholly generated from the installed template. Put workspace rules in `.work-bundle/rules/`, not hand-written additions to that file. Native repository preflight refreshes it when stale; doctor inspects freshness read-only and `--repair` refreshes it. Consume reported changes and re-read refreshed awareness before continuing; freshness is not semantic acceptance.

In the workspace container, create or preserve `$workspace_root/script/index.yaml` and the protected `$workspace_root/credentials/credentials.yaml`; never read credential values. Source-internal folders and exact runtime execution trees are not portable workspace members.

Scripts report structural facts and failures only. The acting agent determines whether the created or migrated workspace fulfills the user's purpose; doctor success is not semantic acceptance.

## Self-check

- Did ordinary creation emit only schema-valid metadata v4 and a matching device binding, with no local path or observation in portable metadata?
- Did an omitted remote remain local-only without a hosting question, invented origin or commit, while supplied remote checks and existing Git configuration stayed intact?
- Does creation use the canonical one-or-many direct-member container, with retired topology refusing? Are historical container upgrades and v2/v3/v4 single conversion admitted only explicitly, preserving source/control-plane state?
- Did config, workspace, and selected member roots remain distinct, and did every member join by stable IDs without locator/path fallback?
- Were maintained YAML/schema validation and all effect-bearing checks completed before atomic or recoverable mutation?
- Did I preserve unrelated files and avoid credential values, Git staging/commit, utility execution, and semantic acceptance claims?
- Did workspace awareness refresh through its script owner while member instructions and workspace rule bodies remained intact?
- Did omitted selection stay unbound/default and explicit selection preserve its self-contained local copy, without another choice question or automatic adoption?

## Runtime rules

- `wb-project-context-preflight`
- `wb-project-registry`
- `rule-work-bundle-security-exclusion`
