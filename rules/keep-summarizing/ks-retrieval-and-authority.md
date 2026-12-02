---
id: ks-retrieval-and-authority
applies_when:
  - managed durable project knowledge is retrieved, read, or assessed for authority, lifecycle state, or conflicts
  - an unmigrated knowledge open-question record is read as watch context or explicitly selected for transfer to orchestration agendas
  - context packs are explicitly requested, refreshed, migrated, or decomposed
  - a user restricts, pauses, stops, or reauthorizes knowledge persistence, including draft-only requests
enforcement: must
load: conditional
requires: []
---

# Knowledge Retrieval, Authority, and Off-Switches

## Purpose

Keep durable knowledge discovery neutral, bounded, and agent-assessed while separating qualified authority from watch context, temporary packs, and user persistence restrictions.

## Must

- Resolve managed knowledge under `$workspace_root/.work-bundle/knowledge`; read an external legacy root only when explicitly selected for read-only intake or migration (selection grants no ordinary write authority).
- Form bounded neutral queries from the requested artifact, component, file, API, schema, or workflow via the approved query surface, loading only candidate bodies that can materially affect the task. Express `ks.py query` anchors in the resolved knowledge language (`ks.py language-policy`, default `en`) regardless of conversation language so lexical and vector retrieval match the corpus. Narrow lifecycle, status, or perspective partitions only when they are the explicit subject or visibility scope.
- Assess relevance, lifecycle state (`current`/`implemented` vs `draft`/`superseded`/`deprecated`), accepted decisions, supersession, conflicts, and materiality as an agent; script ranks, similarity scores, policy hints, and passing parsers supply evidence only.
- Separate qualified authority from candidate, background, blocked, or watch context. Surface material supporting, opposing, constraining, or unresolved evidence, resolving non-authority evidence before promoting it into requirements.
- Respect sensitivity and visibility before loading or returning content; retrieval grants no persistence permission.
- Treat unconverted `open-questions/` records as watch context, never facts, rules, or execution authority. Use native selected transfer to orchestration agendas only when requested (preserving IDs, content, dates, state, context, and note links while leaving unselected records untouched); route new tracking and post-transfer updates to agendas.
- Load, build, refresh, migrate, or decompose context packs only on an explicit pack request; keep packs as temporary scaffolding traceable to canonical notes, refreshing or decomposing still-useful packs after 30 days or source changes.
- Honor the meaning and scope of user off-switches (`draft only`, `do not persist`, `pause`, `stop`) without exact wording: halt restricted note, index, and knowledge Git writes while continuing permitted reads, drafting, and unrelated work. Earlier workflow approval never overrides a later restriction; resume only after clear reauthorization.

## Must Not

- Hide contrary or unsettled evidence via status, rank, or perspective filters, or scan the entire corpus to prove discovery completeness.
- Treat `current` status, recency, similarity scores, parser passes, or context packs as proof of correctness or controlling authority.
- Store orchestration artifacts as knowledge, use `orchestration/` as a knowledge root, or create/update/resolve watchpoints via ordinary knowledge writers.
- Treat draft-only output as persistence permission, emit incidental index/commit writes under a restriction, or block permitted reads/execution.
