---
id: ks-open-question-policy
applies_when:
  - an unmigrated knowledge open-question record is read or reported as watch context
  - legacy knowledge watchpoints are explicitly selected for transfer to orchestration agendas
enforcement: must
load: conditional
requires: []
---

# Keep-Summarizing Open Question Policy

## Purpose

Preserve the meaning and read/selected-transfer boundary of legacy knowledge watchpoints. Current pending work is captured as optional orchestration agendas.

## Must

- Read unconverted `open-questions/` records as watch context, not facts, runtime rules or executable authority.
- Preserve source IDs/content/dates/state/context/note links through an explicitly selected native orchestration transfer; keep unselected records unchanged.
- Route new authorized tracking intent and post-transfer planning updates to the agenda owner. Questions raised during reasoning remain response content unless tracking was requested.

## Must Not

- Create, update or resolve knowledge watchpoints through ordinary knowledge writers.
- Treat a trigger match as resolution intent, silently convert watch context into durable knowledge, or require unrelated live migration before ordinary work.

## Validation

- Historical reads remain available; selected transfer preserves identity/data and reports canonical/projection outcomes separately.
- New planning is routed to orchestration and never inherits knowledge leaf or structural-value requirements.

## On Violation

Stop the affected unsupported write or authority inference; use the existing legacy reader or explicitly selected transfer, preserving unrelated work.
