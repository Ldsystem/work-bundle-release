---
name: wb-initialize-project
description: Initialize, validate, or doctor canonical WorkBundle containers with one or more direct source members, and explicitly migrate historical container metadata or legacy single layouts through current control-plane commands. Use for workspace creation, attachment, registry/device binding, or explicit historical metadata migration.
---

# Initialize a WorkBundle Workspace

Use the public `scripts/wb.py` entrypoint (never direct module imports or manual registry/Git-config edits). Run `wb.py guide workspace-setup` (or `wb.py guide init-workspace` / `attach-workspace` / `add-workspace-member` / `set-repository-branch-policy` / `migrate-control-plane` / `doctor-workspace`) and `wb.py guide perspectives` for exact CLI flags and schemas.

## Current Authority

- Resolve `work_bundle_config_root` (`~/.work-bundle/`) and read `bootstrap.yaml` for `work_bundle_root`, `project_registry`, and `skill_registry`.
- `$workspace_root/.work-bundle/project.yaml` (metadata v4) owns portable identity, repository topology, canonical remotes, branch policy, and operation policy. Matching `device_bindings[workspace_id]` in `project_registry` owns local paths and observations.
- Keep `work_bundle_config_root`, `workspace_root` (nonsource container), and each direct named member `project_root` distinct; join members by workspace + repository IDs, never locator fallback.
- Project rules live at `$workspace_root/.work-bundle/rules/index.yaml`; workspace utilities at `$workspace_root/script/index.yaml` (discovery does not authorize execution); never read `$workspace_root/credentials/credentials.yaml` values.
- `init-project` and `initialize-project` are retired (`WB_CURRENT_INIT_COMMAND_RETIRED`); never create metadata v3.

## Workspace Creation, Branch Policy & Attachment

- **Create**: `wb.py init-workspace <workspace-root> ... (--dry-run|--apply)`. Remotes are optional (`--repository <id>` creates a local-only empty unborn Git member without inventing an origin or seed commit).
- **Working vs release branches**: choose a nonprotected abbreviation as `default_branch` (`--working-branch`); record the release/PR target in `branch_policy` v1 (`--release-branch`, `--protected-pattern`, plus known remote facts). The shared guard protects `main`/`master`/`trunk`, release/stable/support/maintenance/deployment lines, and declared targets.
- **Add / adopt / attach**: use `add-workspace-member`, `set-repository-branch-policy` (`--dry-run` then `--apply --accepted-proposal-id`), `attach-workspace <workspace_root> --materialize missing`, `show-project`, `validate-project`, and `doctor-workspace` / `doctor-project`. Legacy protected defaults stay readable and may base isolated work; adopt before new in-place mutation or working integration.
- **Managed source layout**: new materialization uses an independent ignored bare store (`.work-bundle/git/<repository-id>.git`) and a registered Git worktree at the direct member path (never symlinks/junctions). Existing ordinary checkouts stay readable; convert only when explicitly requested via `migrate-control-plane --managed-source <id>`.

## Perspective Choice & Historical Migration

- **Perspectives**: omit `--perspective-source`/`--perspective-id` for the unbound bundled `software-development` default. Explicit selection copies the complete catalog to `.work-bundle/perspective/catalog.yaml` with import provenance (no silent fallback if bound data is missing/tampered). Use `perspective-list` / `perspective-adopt` (`references/assets/keep-summarizing/perspectives.md`).
- **Explicit migration only**: use `wb.py migrate-control-plane <workspace-root> --dry-run` then `--apply --accepted-proposal-id <id>` for historical container upgrades or legacy single-layout conversion (supplying explicit `--member-name`, `--source-owned-entry`, `--retained-entry`, and `--execution-runtime-root`). Use `migrate-registered-projects` only on explicit selection—never silent sweeps.

## Mutation Boundary & Self-check

Validate schemas, containment, branch policy, remotes, and bindings before atomic/recoverable writes. Workspace-root `AGENTS.md` is wholly script-generated from template (put workspace rules in `.work-bundle/rules/`). Scripts report structural facts only; doctor success is not semantic acceptance.

- [ ] Emitted schema-valid metadata v4 + matching device binding with no local paths in portable metadata.
- [ ] Omitted remotes stayed local-only; canonical one-or-many direct-member layout used; unrelated files and credentials preserved.
- [ ] Workspace `AGENTS.md` refreshed via owner; omitted perspective stayed unbound/default and explicit selection copied locally.

## Runtime Rules

- `wb-project-context-preflight`: `rules/work-bundle/wb-project-context-preflight.md`
- `wb-project-registry`: `rules/work-bundle/wb-project-registry.md`
- `rule-work-bundle-security-exclusion`: `rules/security-exclusion.md`
