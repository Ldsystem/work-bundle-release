---
id: rule-work-bundle-repository-boundary
applies_when:
  - an orchestration task stores execution evidence or source changes in a repository or workspace control plane
  - historical source validation is bound to repository commits or trees
  - a user authorizes finalization of WorkBundle work
enforcement: must
load: conditional
requires: []
---

# Repository Boundary

## Purpose

Separate durable product source from workspace execution evidence and bind historical checks to immutable repository identities.

## Must

- Follow source authority and resolve the selected repository before inspection, mutation, validation, or commit.
- Keep issue-run artifacts, execution manifests, task packets, and transient review evidence in the workspace control plane, never in product source.
- Retain historical specifications, plans and orchestration evidence through their archive owner. Cleanup of obsolete executable paths or temporary builds/caches is separate from recorded history; do not create issue-named replacements or a historical manifest as a live inventory.
- Treat a user's authorization to finalize as authorization for scoped local commits of the accepted source work and its control-plane changes, unless the user explicitly excludes commits or the repository's operation policy forbids them. After script-owned archival and projection updates, persist those changes in their respective repositories; preserve unrelated dirty work and exclude ignored runtime, local-only projections and protected data. Report the resulting commits or a concrete limitation, without requesting the same local commit permission again.
- Where an existing full-workflow finalizer requires a committed baseline, commit accepted implementation before archival, reusing valid existing commits. Persist archive and projection changes afterward; do not add per-artifact readiness states or repeat product acceptance.
- User-authorized finalization also authorizes necessary local integration of accepted committed scope into the declared nonprotected working branch. The controller uses scoped ordinary Git for implementation/control-plane commits; `execution-workspace-integrate` never stages files or creates implementation commits. Its safe Git merge may create a merge commit.
- A requested PR includes necessary local working integration and directed remote publication of that integrated working head toward the intended release target. Finalization alone does not authorize remote push or PR creation. Protected/release-branch merges, unrelated publication, force pushes, protection edits, release and installation require separate direction. A commit or merge does not qualify pending content or substitute for controller acceptance.
- Bind historical validation to an exact baseline and endpoint commit/tree pair and require ancestry when the contract depends on a repository interval.
- Reject an open-ended live `HEAD` endpoint for reusable historical validation; current-head checks must state that current binding explicitly and remain non-reusable across source changes.
- Keep runtime files compact.

## Must Not

- Do not generate `.mdc` files.
- Do not include raw logs or secrets.
- Do not store issue-run artifacts under source `evals/`, source tests, or another product directory.
- Do not mutate historical accepted evidence merely because later repository files exist.

## Validation

- Required fields exist and source/runtime placement follows the repository boundary.
- Historical checks name the exact baseline and endpoint; reusable checks contain no live `HEAD` endpoint.
- Source contains no newly created issue-run artifacts.

## On Violation

- Stop the operation, report the violated rule, and make the minimal correction before continuing.
