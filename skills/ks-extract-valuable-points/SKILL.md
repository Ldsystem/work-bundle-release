---
name: ks-extract-valuable-points
description: 'Extract reusable knowledge candidates from a mixed conversation, implementation session, or review before persistence. Excludes existing-note lookup and settled explicit writes.'
---

# ks-extract-valuable-points

Extract durable, reusable engineering insights from a conversation, implementation session, or review, map them to leaf perspectives, and hand off approved writes to `ks-write-knowledge`.

Resolve `work_bundle_root` from `~/.work-bundle/bootstrap.yaml` and `workspace_root` from `.work-bundle/project.yaml`. Shared workflow: `$work_bundle_root/references/assets/keep-summarizing/workflow.md`. Run `ks.py guide knowledge-retrieval` or `ks.py guide knowledge-mutation` for exact CLI flags.

## Use / Do Not Use

- **Use when**: reviewing mixed chat, implementation notes, or reviews for insights worth persisting.
- **Do not use when**: searching existing knowledge (`ks-what-is-helpful`) or executing already-settled explicit write instructions (`ks-write-knowledge`).

## Required Inputs

Source material (conversation, PR, design excerpt), optional project slug/scope, and effective workspace catalog.

## Workflow

1. Apply structural-value, sensitivity, persistence-gate, and off-switch checks per `ks-persistence-and-scope`.
2. Query relevant leaves of the effective workspace catalog (`ks.py guide knowledge-registry`) before proposing targets.
3. Separate durable conclusions from temporary discussion. Split durable findings into atomic units (one durable question per note); do not output a generic summary or preserve raw conversation order.
4. Assign each point to the most specific leaf perspective path, proposing update-existing vs create-new. Extract stable domain semantics from implementation/interface-shaped material into domain/workflow/data targets.
5. Check duplicates/conflicts via `ks.py query` with neutral anchors (never broad JSONL browsing); mark duplicates as `duplicate-covered` or propose one canonical note plus a linked stub.
6. Decompose context-pack material into atomic notes per `ks-retrieval-and-authority`; do not preserve packs as durable units unless explicitly requested.
7. Keep pending decisions/ideas/todos separate from durable candidates; route authorized tracking to `orch-manage-planning` without a knowledge leaf or structural-value gate.
8. Persist approved durable points via `ks-write-knowledge` before ending when safe persistence is possible, consuming its canonical and vector-inclusive projection outcomes. Stop with `Waiting for your direction` when required direction is missing; if blocking questions cannot be asked mid-work, apply only authorized safe draft effects, report projection outcomes, then ask remaining questions.

## Return

- **Candidate table**: durable point summary, leaf perspective path and mapping reason, target path (`update-existing` vs `create-new`), suggested title, confidence, source evidence, and duplicate status.
- Non-durable points ignored, possible structural updates, written/updated paths when persisted, index rebuild status, and blocking questions when required.

## Runtime Rules

- `ks-persistence-and-scope`: `rules/keep-summarizing/ks-persistence-and-scope.md`
- `ks-retrieval-and-authority`: `rules/keep-summarizing/ks-retrieval-and-authority.md`

Central `AGENTS.md` owns indexed rule discovery and reuse; consume carried task-local obligations in worker packets.
