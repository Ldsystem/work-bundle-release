---
id: wb-migrate-to-multi-repository
applies_when:
  - a user requests creation of a metadata-v4 multi-repository workspace
  - explicit historical container metadata upgrade or legacy single-layout conversion, including metadata v4 single, needs the current proposal-bound transaction
  - a repository is added to an existing metadata-v4 workspace
  - a request names the retired single-to-multi topology producer and needs routing to its current v4 owner
enforcement: must
load: conditional
requires:
  - wb-project-context-preflight
  - wb-project-registry
  - rule-work-bundle-security-exclusion
---

# Migrate To Multi-Repository Workspace

## Purpose

Route single-to-multi requests through current metadata-v4 transactions without reviving the retired metadata-v3 topology producer.

## Must

- Treat `migrate-to-multi-repository` as a retired typed refusal and follow its v4 guidance.
- For a new workspace with one or several sources, use the canonical container/direct-member `init-workspace --mode multi-repository`; validate portable metadata and matching device bindings before publication.
- For explicit historical container upgrades or legacy single-layout conversion (v2/v3/v4), use `migrate-control-plane` and its exact accepted proposal before apply; registry-wide selection uses the existing accepted plan owner. Resolve exact moved/retained ownership before proposing single conversion. Preserve Git refs/index/dirty/untracked source work and control-plane history/records; publish only after target identity/layout validates.
- For an existing metadata-v4 workspace, use the proposal-bound `add-workspace-member` transaction.
- Preserve source repositories and unrelated workspace files, and keep portable topology separate from device-local paths and observations.
- Publish metadata v4 directly and validate the portable/device-binding join by stable workspace and repository IDs.

## Must Not

- Do not invoke the historical topology migration module or publish metadata v3 as a current state.
- Do not use `provision-member` or `cleanup-member`; both are retired v3-mutating routes.
- Do not infer a device binding from a locator or permit ordinary member/Git-store paths to escape the canonical workspace. Runtime execution roots use the exact provenance exception in preflight.
- Do not commit, clean, stash, reset, delete, deregister or silently replace source work. Relocation is permitted only by explicitly authorized exact-proposal single conversion. Refuse tracked retained-resource conflicts; never auto-untrack, copy protected stores or rewrite history.
- Do not copy, print, index, delegate, or archive credential material.

## Validation

- Verify the selected v4 command, its dry-run/apply identity when applicable, schema-valid metadata v4, matching device bindings, and source preservation.
- Verify historical input is admitted only by explicit migration; legitimate container upgrades remain, single conversion includes v4 single, and no composite/grouped converter or intermediate v3 current state is published.
- Verify member and Git common-directory paths remain inside `workspace_root` and observations match live Git state before use.

## On Violation

Stop publication, preserve the source unchanged, and route to the matching v4 initialization, migration, member-add, attach, or doctor command.
