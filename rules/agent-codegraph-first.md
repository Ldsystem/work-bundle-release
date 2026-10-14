---
id: agent-codegraph-first
applies_when:
  - task investigates, plans, reviews, changes, or traces programming source or source templates in a selected repository
  - task needs symbols, relationships, callers, dependencies, module boundaries, or impact context with meaningful CodeGraph extraction or bounded capability assessment
  - task handles generated `.codegraph/` state, its current Git tracking, or its presence in repository Git history
enforcement: must
load: conditional
requires: []
---

# CodeGraph-First Source Exploration

## Purpose

Use available supported structural context efficiently while keeping the queried graph root and actual execution checkout distinct.

## Must

- Resolve the selected repository and permitted effects through repository preflight. Use the maintained distribution/version/language profile in `references/codegraph-compatibility-v1.yaml`; directory presence is readiness evidence, not capability.
- For supported programming/source-template investigation in an authorized baseline checkout, ensure a current graph through `scripts/wb.py prepare-codegraph --project-root <baseline-root>`, then query relevant symbols/relationships before broad source browsing. A missing marker alone is not an exemption. Reuse current preparation and query context while its relevant basis remains applicable.
- Carry the actual baseline graph root, known commit/current-state basis, query scope and useful relationships into the existing task context. Account explicitly for dirty/divergent baseline content; later live source queries describe their then-current basis.
- Workers consume carried context and inspect their actual bound execution checkout: committed comparison to the named base, staged/unstaged changes, relevant untracked paths, renames/deletions, and complete affected implementation/callers/interfaces/dependencies/tests. Expand only the material frontier. A missing baseline edge does not establish absence of a worktree-only caller.
- Keep a valid baseline/delta execution path usable without a local graph marker. The controller selects local indexing when bounded current-source inspection cannot reliably answer the structural question or sustained work justifies its cost; no score, diff-size threshold or workflow form decides this.
- For selected local preparation, use `prepare-codegraph --project-root <execution-root> --runtime-root <runtime-root> --workspace-id <id> --execution-id <id> --repository-id <id>`. Refresh after relevant edits and query that root explicitly before relying on its graph. Worktree preparation itself does no indexing.
- Use graph-derived context to select the smallest useful direct-read frontier. Text search may verify exact literals or cover a concrete graph limitation; inspect current source rather than changed lines alone.
- Report actual distribution/version, coverage/readiness, graph root, preparation operation/result and concrete limitations separately from execution-root/Git identity. Unknown version/config, unsupported/file-only coverage, missing tool, denied scope, lock, timeout or parser failure permits bounded fallback unless the task expressly requires that graph feature.
- Keep generated graph state ignored and outside candidate manifests, task/control-plane authority, staging and commits. Preserve authored exclusions and refuse tracked conflicts. Existing owned-worktree terminal/integration/cleanliness policy owns cleanup.
- The controller owns Git exclusion of generated `.codegraph/` state. If it is already tracked or present in repository Git history, the controller must explicitly ask the user whether to keep it or clean it, stating the exact proposed cleanup effects and scope. Perform only the untracking, deletion, history rewriting or push of rewritten history explicitly authorized in that decision; do not infer those effects from a generic cleanup answer. A keep choice preserves existing user-owned state and does not override preparation's tracked-conflict refusal. Authored `codegraph.json` remains normal source configuration.

## Must Not

- Do not prepare or query a graph solely for Markdown guidance, generic YAML file tracking or durable knowledge; generated-state Git handling applies independently.
- Do not initialize or synchronize unowned/frozen roots, recursively index workspace/config roots, include credentials or unrelated members, install/upgrade tools, or create hooks, client configuration or services implicitly.
- Do not silently skip an available relevant graph, present the source graph as current worktree truth, or force a local index merely because isolation lacks a marker.
- Do not copy live graph directories, shared database handles, WAL/SHM state, links, locks or processes into a worktree. Seeding is outside the default path and requires separately scoped evidence and authority.
- Do not make graph success, file/diff counts, tests or an index into semantic acceptance. Controller judgment owns adequacy, scope and review; optional navigation failure does not block unrelated core work.
- Do not repeat preparation/query work solely because another task begins, or stop another operation's process by a stale PID.

## Validation

- Confirm preparation/query evidence belongs to the declared graph root and basis; source drift is accounted for.
- Confirm the actual execution frontier includes relevant unfinished and newly added relationships, with complete current source inspected.
- Confirm unsupported/unavailable/denied preparation reports a concrete bounded fallback, while supported authorized marker absence uses the preparation owner.
- Confirm local indexing was controller-selected, effects/exclusions stayed bounded, and cache changes did not enter product/task/control-plane authority.
- Confirm generated state with current or historical Git presence received the user's explicit keep-or-clean decision before cleanup, with each cleanup effect inside its approved scope; authored configuration was not treated as generated state.
- Reuse observations while their relevant source/oracle/basis remains current; recheck changed public relationships through the selected current graph or the documented capable fallback.

## On Violation

Stop the affected ungrounded exploration or unauthorized graph effect, resolve the root/basis/scope conflict, and resume through native preparation or the concrete bounded fallback. Preserve unrelated work and return material adequacy or authority gaps to the controller.
