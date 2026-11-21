---
name: ks-detect-structural-update
description: 'Decide whether a candidate insight belongs in durable knowledge before persistence. Excludes an already authorized, settled note write.'
---

# ks-detect-structural-update

Decide whether a candidate insight passes the structural-value gate for durable project knowledge before persistence.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`. Run `ks.py guide knowledge-registry` or `ks.py guide knowledge-retrieval` for catalog and duplicate checks.

## Use / Do Not Use

- **Use when**: evaluating before persistence or when the user asks whether something belongs in the knowledge base.
- **Do not use when**: the user already gave a strong persist signal with settled details (`ks-write-knowledge`).

## Workflow

1. Evaluate structural value, sensitivity exclusions, perspective routing, granularity, and domain-semantics extraction per `ks-persistence-and-scope`.
2. Query relevant nodes of the effective workspace catalog and check for duplicate/conflicting durable facts via `ks.py query`.
3. Treat context-pack material as a source to decompose into atomic perspective notes, never as canonical durable knowledge.
4. Assess the risk of premature or wrong knowledge and return one disposition:
   - `save`: all rules pass, durable persistence is warranted, and any context-pack source is decomposed into atomic notes.
   - `draft-only`: may matter later but is not accepted as current truth (weak approval is never enough for `current`).
   - `do-not-save`: blocked by rules or fails structural-value review.
   - `ask-user`: would overwrite/contradict a `current` note, or duplicates a `current` note without clear canonical ownership.

## Return

Disposition (`save` | `draft-only` | `do-not-save` | `ask-user`), reason, target leaf perspective path (or `none`), suggested update, and risk of saving wrong/premature knowledge.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
