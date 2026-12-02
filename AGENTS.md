# WorkBundle toolkit contributors

This repository is the WorkBundle toolkit source, not an installed workspace entry point. The script-managed workspace `AGENTS.md` file comes only from `references/assets/template/AGENTS.md`; workspace-scoped rules belong in `.work-bundle/rules/`.

## Repository protection

- Before an agent creates, updates, deletes, migrates or regenerates toolkit source artifacts—including rules, skills, scripts, contracts, templates, indexes and contributor instructions—verify that the selected checkout is the registered toolkit source member of a managed workspace with its own `.work-bundle/project.yaml`, or that member's explicitly bound managed execution worktree. Verify the repository identity, owning controller and exact authorized write scope; physical containment, the bootstrap toolkit pointer or a matching repository name alone is not permission.
- Without that verified workspace/control-plane binding, treat this toolkit checkout as read-only. Stop the affected write and report the missing context; do not fabricate metadata or initialize a workspace merely to bypass this protection. Workspace creation requires its own authorization and existing initialization procedure.
- Reading and using an installed toolkit remains permitted. This protection concerns mutations to toolkit source, not authorized artifacts in another workspace or the global user store; those retain their own contracts and permissions. Application work does not authorize rewriting its installed toolkit.

## Contribution discipline

- Keep changes small and in the existing owner. Remove obsolete paths when replacing behavior; do not add speculative compatibility or recovery layers.
- Ground meaning in the user purpose and accepted decisions. Current code, tests, indexes, and helper output are evidence, not semantic authority. Agents judge product correctness and acceptance; scripts and schemas enforce declared mechanics.
- Check necessary constraints before an authoritative write. Afterward, use light integrity checks and focused behavior tests. Review the actual product against its obligations before claiming completion.
- Preserve unrelated source and user content. Do not rewrite another task's files or treat another task's source changes as accepted merely because it reports success.
- Follow the applicable indexed toolkit, global user, and workspace rules for the operation. Resolve toolkit and registry paths through `~/.work-bundle/bootstrap.yaml`; locate a managed workspace from its `.work-bundle/project.yaml` and select the member repository before source work.
- Never inspect or expose a workspace credential store. A credential requirement goes through `wb-credential-use` with a credential ID and non-secret context.

## Agent-facing references

Follow the indexed `agent-facing-reference-maintenance` rule when changing agent-facing functionality or instructions. Keep this local map current; update affected usage guidance in the same scoped work, without copying procedures here.

- Semantic YAML authoring, optional workspace models and scoped flow reads: `references/assets/orchestration/contract/semantic-flow-v1.md`, `specification-v1.md`, `task-plan-v1.md` and `task-v3.md` in that contract directory; public commands remain in `scripts/orch.py`. Catalog 15 owns new YAML and supported historical Markdown variants. Agents author repository/capability/component meaning and gaps; scripts own declared mechanics. Model coverage, graph navigation and task links grant no authority or acceptance.
- Built-in commands and artifact behavior: `scripts/` and `bin/`; run `wb.py guide --all` or `<script> guide [category|command] [--format compact|json]` (`wb.py`, `orch.py`, `ks.py`) for live CLI flags and contract/schema ASTs alongside maintained contracts under `references/`, applicable `rules/` bodies, and matching `skills/<name>/SKILL.md` procedures.
- Partitioned workspace models use `semantic-model-v2.schema.json` and `semantic-partition-v1.schema.json`; `semantic-projection-v2.schema.json` and `semantic-scale-example.yaml` freeze the bounded GUI/native interface. `semantic_store.py` owns immutable publication and `semantic_index.py` owns the ignored local SQLite projection; `semantic_queries.py` bounds indexed graph pages and `semantic_task_links.py` owns derived selected task incidence. Historical v1 models remain readable; selected migration is explicit through `migrate-semantic-model` dry-run/apply.
- Before selecting a Python launcher/cache, installing dependencies or diagnosing installation failures, read `rules/work-bundle/wb-script-runtime.md` and `scripts/work-bundle/README.md`. Exact application package pins live in the inline dependency headers of `scripts/wb.py`, `scripts/orch.py` and `scripts/ks.py`; `bin/work-bundle-ci` owns the validation runtime pins. Use those declarations rather than guessed environments or global packages; do not assume a `python3` executable exists on Windows.
- Execution-path choice and all-path completion: `rules/execution-path-selection.md` and `rules/verification-evidence-before-claim.md`; use the existing `ks-*` owners for approved durable knowledge.
- Independent repository-owner coordination: `rules/workspace-owner-coordination.md`; use bounded inspection and issue-specific coordination while preserving module authority and caller-owned worker obligations.
- Optional planning: `skills/orch-manage-planning/SKILL.md`, `scripts/orchestration/README.md` and agenda/sprint/history contracts under `references/assets/orchestration/contract/`. Shared availability uses `sprint-policy` and `wb.py set-sprint-enabled`; settings contract: `references/assets/infrastructure/contract/sprint-settings-v1.md`. Ready work needs no agenda or sprint predecessor.
- Knowledge language policy: `ks.py language-policy` and `wb.py set-knowledge-language`; settings contract: `references/assets/infrastructure/contract/knowledge-settings-v1.md` (default `en` in `~/.work-bundle/bootstrap.yaml` with optional `.work-bundle/project.yaml` override).
- Rule authoring and discovery: `rules/index.yaml`, `skills/wb-create-rule/SKILL.md`, and `references/wb-create-rule-validation.yaml` (`Validation` and `On Violation` headings are optional when non-additive; knowledge policy lives in `ks-retrieval-and-authority` / `ks-persistence-and-scope` and defect policy in `wb-defect-handling`).
- Built-in skill authoring: `skills/wb-create-skill/SKILL.md` and the affected skill's own references and registration.
- Workspace topology/migration and execution: `skills/wb-initialize-project/SKILL.md`, `skills/wb-migrate-to-multi-repository/SKILL.md`, and `skills/orch-execute-plan/SKILL.md`. Canonical containers have direct source members; graph preparation/profile and baseline/delta policy are discoverable through `rules/agent-codegraph-first.md` and `references/codegraph-compatibility-v1.yaml`.
- Installed workspace awareness and placement: `references/assets/template/AGENTS.md` and the existing installation owners. This contributor file is not that template.

Package-owned companions and discovery rules in other source repositories remain those repositories' responsibility; request changes from their owners rather than copying them into the toolkit.

## Validation

`python bin/work-bundle-ci` runs the full discovered suite in the pinned runtime, one process per module, and validates skills. `--profile native` runs the native filesystem, Git/workspace, installation, CLI, locking, credentials and extension integration modules listed in that command; update that selection when adding a platform seam. Module durations are observations, not timing gates. CI runs the full suite on Linux and native integration on macOS/Windows for PRs targeting main. Manual dispatch can select the full matrix for changes with broader platform risk. Repository administration owns enforcement of PR-only merges to main.
