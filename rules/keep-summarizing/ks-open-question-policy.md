---
id: ks-open-question-policy
applies_when:
  - an unmigrated knowledge open-question record is read or reported as watch context
  - legacy knowledge watchpoints are explicitly selected for transfer to orchestration agendas
enforcement: must
load: conditional
requires: []
---

# Legacy Knowledge Watchpoints

## Purpose

Preserve supported historical reads and selected transfer while current planning remains orchestration-owned.

## Must

- Treat unconverted open-questions/ records as watch context, never facts, rules or execution authority.
- Use the native selected orchestration transfer only when requested; preserve source identities, content, dates, state, context and note links, leaving unselected records unchanged.
- Route new authorized tracking and post-transfer updates to the agenda owner. Ordinary reasoning questions remain response content unless tracking was requested.

## Must Not

- Create, update or resolve knowledge watchpoints through ordinary knowledge writers.
- Treat a match as resolution intent or impose unrelated migration before ordinary work.

## Validation

Confirm the historical-read or selected-transfer role, exact effects and independent canonical/projection outcomes.

## On Violation

Stop the unsupported write or authority inference and use the supported reader or selected transfer.
