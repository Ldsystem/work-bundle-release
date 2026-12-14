---
id: agent-codegraph-first
applies_when:
  - task investigates, plans, reviews, changes, or traces programming source or source templates in a selected repository
  - task needs symbols, relationships, callers, dependencies, module boundaries, or impact context with CodeGraph extraction or capability assessment
  - task handles generated `.codegraph/` state, its Git tracking, or its presence in repository Git history
enforcement: mandatory
load: conditional
requires: []
---

# CodeGraph-First Source Exploration

## Purpose

Use supported CodeGraph structural context efficiently while separating baseline graph roots, execution checkout deltas, and generated `.codegraph/` Git hygiene.

## Must

- Resolve repository and permitted effects via preflight, checking `references/codegraph-compatibility-v2.yaml` (directory presence is readiness, not capability).
- For supported programming or source-template work in an authorized baseline checkout, ensure a current graph via `scripts/wb.py prepare-codegraph --project-root <baseline-root>` (missing markers are not exemptions), query via host MCP (`codegraph_explore`) when available or CLI `codegraph explore` before broad browsing, and reuse valid context while its basis holds.
- Carry baseline graph root, commit/current-state basis, query scope, and key relationships into task context, accounting for dirty/divergent baselines.
- Workers consume carried context and inspect their bound execution checkout (committed diff to base, staged/unstaged/untracked changes, renames/deletions, and affected callers/interfaces/dependencies/tests), expanding only the material frontier. Baseline/delta paths need no local worktree marker.
- Controllers select optional local worktree indexing (`prepare-codegraph --project-root <execution-root> --runtime-root <runtime-root> --workspace-id <id> --execution-id <id> --repository-id <id>`) only when bounded inspection cannot answer the structural question or sustained work justifies it; refresh after edits and query that root explicitly.
- Use graph context to pick the smallest direct-read frontier; use text search for exact literals or graph limitations, reading complete current source rather than changed lines alone.
- Report distribution/version, coverage/readiness, graph root, preparation result, and limitations separately from execution-root Git identity; fall back boundedly on unknown version, file-only coverage, missing tool, denied scope, lock, timeout, or parser failure unless required.
- Keep `.codegraph/` Git-ignored and excluded from manifests, authority, staging, and commits; preserve authored exclusions and `codegraph.json`, refusing tracked conflicts.
- If `.codegraph/` is tracked or in Git history, ask the user to keep or clean it with exact proposed effects (untracking, deletion, history rewrite, push) and perform only authorized effects; keeping never overrides tracked-conflict refusal.

## Must Not

- Run CodeGraph solely for Markdown, generic YAML, or durable knowledge; index unowned, frozen, workspace, or config roots; include credentials or unrelated members; or install tools/hooks/services implicitly.
- Skip an available graph, substitute MCP for safe `prepare-codegraph` preparation, present a baseline graph as worktree truth, force local indexing for a missing marker, or copy live `.codegraph/` DB/WAL/SHM/lock files into a worktree.
- Treat graph state or diff counts as acceptance, repeat preparation for a new task alone, or kill processes by stale PID.
