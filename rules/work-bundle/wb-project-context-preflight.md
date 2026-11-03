---
id: wb-project-context-preflight
applies_when:
  - a user request starts WorkBundle-guided work for a project repository
  - task requires source-code browsing, inspection, review, planning, repair, refactor, migration, or editing in a WorkBundle-registered project
  - task requires resolving workspace structure, member source repositories, work directories, project metadata, or repository structure before acting
  - orchestration workflow resolves project metadata before specification evidence, implementation planning, execution, review, or project scope updates
  - repository preflight evaluates metadata-v4 portable repositories together with device-local bindings
  - agent checks branch baseline, commit baseline, registry locator, or CodeGraph support for a source repository
  - agent sends instructions to another task or thread that could authorize repository or worktree mutation
  - agent imports, accepts, or merges source changes produced by another task or thread
enforcement: must
load: conditional
requires: []
---

# Project Context Preflight

## Purpose

Require agents to resolve the containing `workspace_root`, portable topology, and version-appropriate local repository authority before using repository evidence or mutating source, while escalating only material repository conflicts.

## Must

- Resolve `work_bundle_config_root` as `~/.work-bundle/`.
- Read `$work_bundle_config_root/bootstrap.yaml` before resolving registry paths.
- Resolve the project registry path from `$work_bundle_config_root/bootstrap.yaml` field `project_registry` when registry access is required.
- Resolve an explicit `--workspace-root` first, or an explicit `--project-root` to its containing workspace; otherwise walk upward from cwd for `.work-bundle/project.yaml`. Do not use a registry locator as a workspace-authority fallback.
- Ordinary work requires a nonsource workspace container with `.work-bundle/` and one or more distinct direct named source members. Reject root/single/composite/grouped/escaping or overlapping topology through the shared current-layout owner; source-internal directories and explicitly bound execution trees are not portable members.
- For metadata v4, treat `$workspace_root/.work-bundle/project.yaml` as portable project/topology authority for stable workspace identity, mode, source-repository identity, canonical remotes, direct-member topology, materialization requirements, and portable operation policy.
- For metadata v4, resolve device-local workspace root, control-plane checkout observations, member `project_root` paths, checkout kinds, observed branch/HEAD/time, and Git common directories only from `device_bindings` in the bootstrap-resolved `project_registry`.
- Admit metadata v2/v3 only as explicit migration input; ordinary inspection, planning, execution, and review require metadata v4.
- Establish a compact workspace/member map from v4 portable metadata plus its matching device binding before source inspection, planning, or edits.
- Use `scripts/orch.py repository-preflight` at work entry to refresh the containing workspace's script-owned `AGENTS.md` against the installed template and report exact effects. Re-read refreshed instructions and reassess rule applicability before substantive continuation. `scripts/wb.py doctor-workspace`/`doctor-project` inspect the same freshness; `--repair` applies the refresh. Workspace rules belong in `.work-bundle/rules/`; never hand-edit workspace `AGENTS.md` or replace a member's contributor instructions with the workspace template.
- Treat metadata v2/v3 as migration input only. Legacy `working_branch`, `last_commit_id`, and other local checkout fields are migration evidence, not current authority. Do not silently relocate legacy metadata, infer topology, or create/move worktrees without explicit migration apply authority.
- New creation uses `multi-repository`/member representation even for one source. Released schemas remain readable for explicit historical migration; legacy single layout, including v4 single, is converter input only. Composite/grouped layouts require separately authorized canonical replication, not that converter.
- Inspect the selected `source_repositories[]` entry before source work. Inspect additional members only when current topology or task evidence shows they can materially change scope, an accepted interface, validation, safety, or the implementation outcome.
- Treat each v4 portable repository joined to its device binding as a separate `project_root` source boundary for preflight, CodeGraph checks, edits, validation, and delegation.
- For Git-backed repositories that participate in the requested change or candidate review, compare live Git evidence with portable v4 branch policy and device-local observations.
- `source_repositories[].default_branch` is the persistent routine working/integration branch. The optional versioned `branch_policy` supplies the intended release target and additional protection patterns; hosted default/protection evidence and observed checkout are separate facts. Apply the shared conventional guard to new mutating bindings. Unknown hosting facts remain explicit without an online/SDK gate.
- A legacy protected default remains readable and may be a read-only base for a nonprotected isolated branch. Before new in-place mutation or integration targeting it, use `set-repository-branch-policy` to preview/apply a nonprotected working policy for that selected member only. Do not requalify historical acceptance or require unrelated-member adoption.
- Carry the material repository structure, branch/HEAD, baseline, and CodeGraph facts into the as-is evidence of the current Truth Basis. If portable topology, device-local observations, live Git, or expected delta conflict materially, stop through the existing repository- or decision-blocked route before source edits.
- For an understood selected-member HEAD observation change, use `scripts/wb.py attach-workspace <workspace> --materialize none --repository-id <id> --dry-run`, then authorized `--apply`. It verifies the existing member/common Git identity and working branch and updates only that observation. This does not refresh pinned execution/review baselines, approve unexplained drift or require unrelated members to be healthy.
- Ordinary source members and their Git stores obey canonical workspace containment. Execution trees may use the configured external runtime root only through exact native workspace/execution/repository provenance, Git common-dir identity and current task binding; an unrelated checkout is refused. Origin paths remain read-only locators.
- Block on a branch or baseline mismatch, missing required repository metadata, inaccessible repository, or unexplained dirty state only when it overlaps the authorized scope, makes candidate identity ambiguous, invalidates accepted dependency evidence, or otherwise creates a material safety or correctness risk. Record unrelated dirt without treating its mere presence as a semantic verdict.
- Preserve accepted-handoff baseline semantics: only accepted executor-result handoffs with validated bindings may explain expected dirty worktree changes during plan execution.
- Treat source changes produced by another task as an untrusted proposal until the current owning workflow verifies its exact repository, worktree, write scope, diff, and validation evidence.
- Before asking another task to mutate source, verify that it already owns the exact repository/worktree and write scope through its accepted task binding or an explicit user-authorized ownership handoff. Otherwise keep mutation authority with the current owning workflow; cross-task communication may request status, read-only evidence, or continuation of already-owned work only.
- For programming/source-template investigation, assess declared support separately from marker/readiness through the maintained CodeGraph profile and native `prepare-codegraph` owner. Apply `agent-codegraph-first` for authorized supported baseline preparation/use and actual execution delta inspection; a carried baseline path needs no local worktree marker.

## Must Not

- Do not infer active workspaces or source repositories from conversation memory when workspace metadata or the bootstrap-resolved registry is available.
- Do not treat the shell working directory as the full project boundary when project metadata lists additional source repositories.
- Do not inspect broad source trees before reading project metadata and establishing the compact project-structure map, and do not expand from that map into unrelated repositories without a material relation.
- Do not store metadata-v4 local checkout paths or observations in portable `project.yaml`; store them only in the matching bootstrap-resolved `device_bindings` entry.
- Do not apply the metadata-v3 project-local authority model to metadata v4.
- Do not write project registry state under `work_bundle_root` or `project_root`.
- Do not load durable knowledge files solely to satisfy project-structure awareness.
- Do not run destructive Git operations such as cleanup, reset, stash, or force push to satisfy preflight.
- Do not create navigation state outside authorized supported scope or treat a missing execution marker as failure of a qualified baseline/delta path. Record unsupported/unverified/unavailable/denied fallback concretely.
- Do not infer lifecycle Git stage or commit authority from initialization, doctor, repair, migration, or validation authority.
- Do not use cross-task or cross-thread messaging to grant new repository/worktree mutation authority, bypass task ownership, or turn an unrelated project controller into a toolkit repair owner.
- Do not treat another task's completion claim as merge acceptance; audit its exact proposed changes in the repository owner before integration.

## Validation

- Confirm metadata v4 portable topology was read from `$workspace_root/.work-bundle/project.yaml` and local paths/observations were read from the matching bootstrap-resolved `device_bindings` entry before repository evidence collection, planning, execution, or review of participating repositories.
- Confirm the Truth Basis cites verified portable topology and device-local observations without moving local fields into v4 project metadata.
- Confirm registry access, when needed, used the bootstrap-resolved `project_registry` path.
- Confirm the active workspace, mode, participating portable repositories, local member project roots, and repository boundaries were identified from the correct authority for the active metadata version.
- Confirm participating Git-backed repositories recorded the branch, commit, status, and accepted-baseline facts needed to identify the candidate, and that any additional repository expansion has a material reason.
- Confirm CodeGraph evidence separates capability, actual root/readiness and operation/fallback; authorized supported baseline marker absence uses native preparation, while local execution indexing remains controller-selected.
- Confirm any bypass or fallback records the concrete reason in the task, phase, review, or executor-result handoff.
- Confirm every cross-task source contribution had pre-existing bound ownership or remained proposal-only until the repository owner audited and integrated it.

## On Violation

Stop the affected source investigation, file modification, delegation, review archive, or project metadata update. Report the material metadata, registry, structure, baseline, dirty-state, access, or CodeGraph conflict, then rerun only the affected preflight after repair.
