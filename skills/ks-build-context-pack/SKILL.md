---
name: ks-build-context-pack
description: 'Build or refresh explicitly requested temporary agent context scaffolding from canonical notes. Excludes one-off reading lists and executor results.'
---

# ks-build-context-pack

Build or refresh compact, temporary agent context packs under `context-packs/` derived from canonical durable notes.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`. Run `ks.py guide knowledge-retrieval` for query helpers.

## Use / Do Not Use

- **Use when**: the user explicitly requests temporary agent scaffolding derived from durable notes.
- **Do not use when**: the user wants a one-off reading list (`ks-what-is-helpful`) or an execution handoff (`orch-create-handoff`).

## Workflow

1. Gather current goal, stable assumptions, flows, architecture, conventions, decisions, non-goals, and risks from canonical curated notes (filtered by requested perspective scope and `ks-persistence-and-scope` sensitivity rules).
2. Write or refresh `context-packs/current.md` (or a named pack) following `ks-retrieval-and-authority`:
   - Atomic perspective notes remain authoritative; never make a context pack the sole home for any durable rule.
   - Summarize and link to canonical notes instead of duplicating large bodies; extract any new durable facts into canonical notes first.
   - Exclude raw logs, excessive history, temporary debugging, and stale assumptions.
   - Include expiry metadata or a visible review note indicating when to refresh.
3. Return the pack path, what was included/excluded, and whether indexes need rebuild.

## Runtime Rules

- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`
- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
