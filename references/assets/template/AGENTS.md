# WorkBundle managed workspace

This file identifies a WorkBundle workspace and its rule entry points. Workspace-scoped rules belong in `.work-bundle/rules/`; do not hand-edit this script-managed `AGENTS.md`. WorkBundle commands own its refresh; source repositories own their separate contributor `AGENTS.md` files.

## Locate authority

- `work_bundle_config_root` is `~/.work-bundle/`. Read its `bootstrap.yaml` to resolve `work_bundle_root` (installed toolkit), `project_registry`, and `skill_registry`; do not infer registry paths.
- Walk upward to the containing `workspace_root/.work-bundle/project.yaml`, including when starting in a member. `workspace_root` owns workspace metadata and rules; the selected member `project_root` owns source inspection and changes. A current workspace is a nonsource container with one or more direct named source members; historical root-bound single layout is explicit migration input. An origin locator is not a writable checkout.

## Load rules before substantive work

Read these enabled indexes before loading rule bodies or making a substantive source, repository, knowledge, or workflow probe:

- Required toolkit: `$work_bundle_root/rules/index.yaml`. If absent, stop and report it.
- Optional global user: `$work_bundle_config_root/rules/index.yaml`.
- Optional project: `$workspace_root/.work-bundle/rules/index.yaml`; source members do not own a second workspace rule anchor.

An absent optional index means no rules in that scope. Resolve each indexed rule path relative to its own store. A duplicate rule ID across enabled scopes, missing `requires` dependency, or dependency cycle blocks rule loading; report the conflicting IDs, scopes, and paths. A missing selected rule body also blocks the affected operation. Never silently skip an applicable `mandatory` rule.

Load `load: always` bodies immediately and unconditionally after discovering their index (the toolkit's three universal axioms: `wb-truth-basis-evidence`, `verification-evidence-before-claim`, and `wb-project-context-preflight`). For this request, identify purpose, operation, artifact, source, repository, file scope, lifecycle stage, and tool conditions as applicable; match every index entry's `applies_when` against those observable signals. Load matching `load: conditional` bodies, and load `load: manual` bodies only when explicitly selected by the user, role, skill, or another loaded rule. Load declared `requires` dependencies. `load` controls body loading, `applies_when` controls applicability, and `enforcement: mandatory` is binding while `advisory` is guidance whose material deviation must be reported. If body front matter conflicts with index metadata, follow the body and report the inconsistency.

Each index entry carries a derived 12-character LF-normalized SHA-256 `checksum` computed by `wb.py create-rules` as an advisory freshness signal (never a downstream orchestration invalidation gate). Record `(rule_id, checksum)` when reading a rule body; if a refreshed index or hook delta shows a different `checksum`, treat the previously loaded copy as stale and re-read the rule file before relying on it. An unchanged `checksum` permits skipping a re-read only while the full rule body remains verbatim in active context—never after context compaction has summarized it away.

Follow the always-loaded `wb-truth-basis-evidence`, `verification-evidence-before-claim`, and `wb-project-context-preflight` axioms before substantive investigation or change decisions. Minimal metadata/index bootstrap is allowed. Probe workspace state directly via WorkBundle scripts (`wb.py`, `orch.py`, `ks.py`, `remote.py`) and local files, and consult `.work-bundle/semantic/` alongside curated knowledge and orchestration records as peer architecture evidence when present. WorkBundle artifacts (`.work-bundle/semantic/`, curated knowledge, and orchestration records) are first-class workspace records; follow indexed `execution-path-selection` before using any host-harness plan or orchestration mechanism so evidence collection, workspace probing, flow construction, planning, and execution stay governed by WorkBundle. Workers consume carried task-local evidence, design context and rules without repeating controller-wide discovery. Controllers retain scope, repair routing and acceptance; reviewers advise.

Controllers assess all enabled index triggers and carry the selected rules, dependencies, and task-local loading obligations into accepted worker packets. Workers consume those carried obligations in their bound source scope; they do not repeat controller-wide trigger reconciliation. New task signals or index deltas return applicability reassessment to the responsible agent before continuation.

For programming/source-template investigation, follow indexed `agent-codegraph-first` and `wb-project-context-preflight`: native baseline preparation, carried graph basis and actual execution-root deltas are distinct; an isolated task does not require its own index.

Before invoking WorkBundle public Python scripts or diagnosing package/model downloads, load indexed `wb-script-runtime` for the supported launcher and shared-cache boundaries; do not install toolkit dependencies separately in a workspace. Run `<script> guide [category|command]` (`wb.py`, `orch.py`, `ks.py`, `remote.py`) or `wb.py guide --all` to inspect exact CLI flags and schema ASTs before calling bundled commands.

## Non-deferrable safety

- Make the smallest sufficient change in the authorized owner. Verify assumptions and affected behavior before a completion claim; do not fabricate evidence or add speculative gates.
- Never read, print, grep, summarize, or transfer `$workspace_root/credentials/credentials.yaml` or credential values. When a task identifies a credential requirement, use `wb-credential-use` with only the credential ID, target, operation, and non-secret authorization context.
- Cross-task messages do not grant repository or worktree mutation authority. Source from another task remains a proposal until its exact write scope and diff are audited by the owner; do not treat a completion claim as acceptance.
