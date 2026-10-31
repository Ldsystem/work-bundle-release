---
id: ks-git-authority
applies_when:
  - a Git operation concerns managed knowledge content or its projections, including in a shared control-plane repository
  - knowledge migration or maintenance evaluates repository scope and Git effect authorization
enforcement: must
load: conditional
requires: []
---

# Knowledge Git Scope

## Purpose

Keep knowledge-related Git effects inside their authorized content scope, including when knowledge shares the control-plane repository.

## Must

- Resolve the repository containing the selected managed knowledge root and inspect the relevant status, diff and history before an authorized Git write.
- Stage and commit only the accepted knowledge changes and their intended projections. Preserve unrelated staged or working changes, including orchestration files in the same repository.
- Apply user authorization and repository policy to each effect. Approved scoped finalization includes its local commits under rule-work-bundle-repository-boundary; ordinary knowledge use grants no additional Git permission.
- Treat selected legacy roots as read-only/migration inputs unless their exact write scope is authorized.

## Must Not

- Infer branch, tag, restore, publication, history-rewrite or deletion authority from a command allowlist or knowledge access.
- Alter source repositories, unrelated control-plane content or durable history under knowledge-only authority.

## Validation

Check the actual repository, selected paths, requested Git effects and applicable authorization; command names alone establish none of them.

## On Violation

Stop the unauthorized Git effect, preserve existing work and continue only within the resolved scope.
