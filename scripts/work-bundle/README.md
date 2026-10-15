# Work-Bundle Scripts

Implementation modules in this directory are the manual maintenance surface for work-bundle helpers.

The top-level `../wb.py` entrypoint is the supported public command. It declares and hydrates its maintained YAML and JSON Schema runtime before loading implementation modules. Implementation is split by skill area, with `dispatcher.py` only wiring commands.

## Private invocation observations

The public wrapper records one private best-effort invocation only after managed-runtime readiness. Native routing and parsing supply selected command spelling, accepted option placement, and effective arguments; known commands remain known on argument errors. `__no_command__` means top-level help or absent command; `__unknown__` means failed selection. `WORK_BUNDLE_INVOCATION_LOG=0` disables capture. Recorder failures are silent and preserve native output, returns, exceptions, and dispatch count.

The database is `${WB_CONFIG_ROOT}/usage/invocations.sqlite3`, defaulting to `~/.work-bundle/usage/invocations.sqlite3`. SQLite schema v2 retains `id`, `started_at_utc`, `surface`, `command`, `state`, `exit_code`, and `duration_ms`, and adds nullable `workspace_root`, `parameters_json`, and `failure_diagnostic_json`. Native context owners report the effective workspace; global commands can use the lightweight cwd locator. Failed target resolution clears unrelated cwd attribution, and unavailable context remains null. No telemetry-only preflight or credential access fills missing facts.

Parameter JSON v1 contains effective `values`, `redacted` names, and `truncated`, with a 16 KiB maximum. Only safe numbers, booleans, finite choices, and explicitly approved operational IDs are retained; paths, payloads, and unclassified values are redacted before SQLite binding. Failure-only diagnostic JSON v1 contains nullable `code` and `message`, bounded to 2 KiB, from existing owner-approved safe codes or literal messages. Success, unsafe messages, and unavailable diagnostics produce null. Arbitrary exception text, parser errors, streams, and tracebacks are not captured.

Recognized v1 rows are discarded atomically once for a fresh v2 store, without migration, archive, or backfill. Later v2 rows and unrelated objects are preserved; unknown schemas or locks fail open. Observations are lower-bound local usage evidence: missing rows do not prove absence, and unfinished `started` rows do not prove a crash or provide semantic or audit authority.

Command examples:

The examples use the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

Current workspaces are nonsource containers with one or more source repositories as distinct direct named children. Use `multi-repository` even for one source; ordinary workspace operations reject root/single/composite/grouped/linked or escaping layouts, and doctor repair does not convert them. Explicit `migrate-control-plane` is the bounded legacy-single conversion path described below.

```bash
python3 scripts/wb.py init-workspace <workspace-root> --mode multi-repository --slug <slug> --repository <id>=<source-remote> --dry-run
python3 scripts/wb.py show-project --workspace-root <workspace-root>
python3 scripts/wb.py credential-list --workspace-root <workspace-root>
python3 scripts/wb.py migrate-control-plane <workspace-root> --dry-run
python3 scripts/wb.py migrate-control-plane <workspace-root> --accepted-proposal-id <proposal-id> --apply
python3 scripts/wb.py migrate-registered-projects --dry-run
python3 scripts/wb.py migrate-registered-projects --accepted-plan-id <plan-id> --apply
python3 scripts/wb.py init-workspace <workspace-root> --mode multi-repository --slug <slug> --repository <id>=<source-remote> --apply
python3 scripts/wb.py attach-workspace <workspace-root> --materialize missing --apply
python3 scripts/wb.py doctor-workspace <workspace-root>
python3 scripts/wb.py add-workspace-member <workspace-root> --repository-id <id> --remote <observed-url> --name <binding-name> --path <relative-path> --default-branch <branch> --dry-run
python3 scripts/wb.py add-workspace-member <workspace-root> --repository-id <id> --remote <observed-url> --name <binding-name> --path <relative-path> --default-branch <branch> --accepted-proposal-id <proposal-id> --apply
python3 scripts/wb.py create-rules --scope toolkit
python3 scripts/wb.py create-rules --scope global
python3 scripts/wb.py create-rules --scope project --project-root <workspace-root>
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

Prefer `--scope` for `create-rules` and `validate-rules`: `toolkit` resolves to `$work_bundle_root/rules/`, `global` resolves to `$work_bundle_config_root/rules/`, and `project` resolves to `<workspace-root>/.work-bundle/rules/`.

Workspace utilities live under singular `<workspace-root>/script/` in the nonsource workspace container, separate from every source member, and are reusable only when declared in `script/index.yaml`; discovery never runs them. Their credential values stay solely in protected, ignored `<workspace-root>/credentials/credentials.yaml`. Toolkit helpers remain under plural `scripts/`, and credential values are never accepted by these command lines.

`init-project`, `initialize-project`, `migrate-project`, `migrate-to-multi-repository`, `provision-member`, and `cleanup-member` are retired typed refusals because their former implementations produced or mutated metadata v3. `init-workspace` is the only current producer. Use `migrate-control-plane` for an explicit historical container upgrade or legacy single-layout conversion, including v4 single, and `migrate-registered-projects` for registry-wide migration; both publish validated v4 directly. Use `add-workspace-member` for current v4 topology changes and attach/doctor for binding repair.

After an accepted local source commit, refresh device observations through `attach-workspace <workspace-root> --materialize none --dry-run`, then the authorized `--apply`. Retained historical files under `orchestration/execution-state/archived/` do not count as tracked live runtime and are neither deleted nor rewritten by refresh. Live execution state, runtime/cache and Git stores, credentials, and protected secret/environment/log filenames remain excluded. Retained history does not become current execution authority; attach publishes observed repository facts, not semantic acceptance.

`migrate-registered-projects` enumerates the bootstrap-resolved project registry, classifies each entry as current, migratable, unsupported, missing, or blocked, and dry-runs a deterministic migration plan. Apply requires that exact plan ID. Historical v2/v3 inputs converge on v4; registry schema version stays distinct from project layout version. Registry `layout_version` is published only after the target layout validates. A failed project restores its pre-migration workspace and registry bytes and never marks the entry current.

`add-workspace-member` adds a direct source member to an existing canonical v4 container. Dry-run and apply validate the current layout, matching `workspace_root` binding, and each existing member's device binding and declared checkout requirements. `--name` and `--path` must be the same direct, nonreserved child name. Dry-run validates the request and target metadata, then emits a digest-bound proposal containing current/target mode, workspace identity, member id/name/path/remote/branch, device-binding delta, and the live metadata digest. Apply requires that exact proposal; it preserves existing source identities and `multi-repository` mode, verifies or clones the new member, and publishes metadata and registry bindings. Matching replay is a no-op only when the member checkout has a declared remote and matching branch and its registry binding points at the exact path with `checkout_kind: managed-worktree`; otherwise attach/doctor remain the repair path. Aliases are never promoted into canonical metadata. Conflicting identities, names, paths, undeclared remotes, linked or escaping checkouts fail before mutation. Rollback restores published metadata/registry bytes and removes only transaction-owned member state. Legacy single conversion belongs to `migrate-control-plane`; this transaction does not convert topology or add root Git exclusions.

`migrate-control-plane` upgrades historical container metadata v2/v3 or converts an explicitly declared legacy single layout, including v4 single, only after the exact dry-run proposal is accepted. Single conversion uses `--member-name`, repeated `--source-owned-entry` and `--retained-entry` root entries, and any affected `--execution-runtime-root` selectors. Classify all root entries: the Git source's `.git` moves with its source-owned entries, while the control plane and workspace resources remain in the container. Unclassified ownership, tracked retained resources, collisions, linked state, or active execution bindings refuse before mutation; resolve those issues under their own authority and obtain a fresh proposal. Conversion preserves source identity, refs, index, staged/unstaged/untracked work, and control-plane history/records through direct moves and the existing publication boundary. It does not untrack retained resources, replace the source with a clone, copy credentials, or rewrite history. Composite/grouped layouts are outside this single converter and require separately scoped canonical replication.

Workspace-root `AGENTS.md` is wholly script-managed from the installed template; workspace rules belong in `.work-bundle/rules/`, and source-member contributor instructions remain untouched. SessionStart and `orch.py repository-preflight` compare actual file content and existing sync metadata, refresh only stale workspace awareness, and report exact changed paths. Current content is a no-op; preflight does not refresh repository baselines or registry bindings. `doctor-workspace` and member-aware `doctor-project` inspect the same freshness without writes; `--repair` applies it through the existing attachment owner. Agents re-read refreshed guidance before continuing.

To reconstruct another device, clone the canonical control-plane repository as `<workspace-root>/.work-bundle`, then attach with source materialization enabled. Attach materializes source repositories as declared direct members, preserves the cloned control plane and pre-existing user paths, and rolls back only transaction-created member state on failure.

The runtime skill registry resolved from `~/.work-bundle/bootstrap.yaml` field `skill_registry` is external-only. Built-in skills under `$work_bundle_root/skills/`, including `wb-credential-use` and `wb-migrate-to-multi-repository`, are toolkit-owned and must not be registered. For external candidates only, inspect and validate a compact `type: external` proposal first; `register-skill --confirmed` is forbidden until the user explicitly confirms its role, stage, and output mappings.
