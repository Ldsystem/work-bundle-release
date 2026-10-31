---
id: ks-off-switches
applies_when:
  - a user restricts, pauses, stops or reauthorizes knowledge persistence, including draft-only requests
enforcement: must
load: conditional
requires: []
---

# Knowledge Persistence Preferences

## Purpose

Honor the user's persistence restrictions without stopping unrelated work.

## Must

- Honor the meaning and stated scope of requests such as draft only, do not persist, pause or stop keep-summarizing; exact command wording is not required.
- Stop the restricted note, index or knowledge Git effects before they occur. Continue permitted investigation, drafting and other work.
- Resume a restricted effect only when the user clearly reauthorizes it. Earlier workflow approval does not override a later restriction.
- Briefly acknowledge a changed preference in the existing response; no separate mode record is needed.

## Must Not

- Treat draft-only output as permission to persist it, or add incidental persistence through indexes or commits.
- Turn a restriction on writes into a blanket ban on explicitly requested reading or unrelated execution.

## Validation

Check the user's actual restriction against the proposed effects and any later authorization.

## On Violation

Stop the restricted effect and continue the authorized remainder; explain any actual unintended effect without exposing sensitive content.
