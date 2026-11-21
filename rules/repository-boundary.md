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

Separate durable product source from workspace execution evidence, bind historical checks to immutable repository identities, and bound finalization Git effects.

## Must

- Follow source authority and resolve the selected repository before inspection, mutation, validation, or commit.
- Keep issue-run artifacts, execution manifests, task packets, and transient review evidence in the workspace control plane, never in product source.
- Retain historical specifications, plans, and orchestration evidence through their archive owner; keep cleanup of temporary builds/caches separate from recorded history and do not build issue-named replacements or live historical manifests.
- Treat user finalization authorization as authorization for scoped local commits of accepted source and control-plane changes (unless explicitly excluded or forbidden by repository policy) and for local integration of accepted committed scope into the declared nonprotected working branch. Commit accepted implementation before archival when required (reusing valid commits), persist archive/projection updates in their respective repositories afterward while preserving unrelated dirty work and excluding ignored/protected data, and report resulting commits or concrete limitations without re-asking for the same local commit permission.
- Use scoped ordinary Git for implementation and control-plane commits; `execution-workspace-integrate` never stages files or creates implementation commits (its safe merge may create a merge commit).
- Treat a requested PR as authorizing necessary local working integration plus directed remote publication toward the intended release target. Finalization alone does not authorize remote push or PR creation; protected/release-branch merges, unrelated publication, force pushes, protection edits, release, and installation require separate direction.
- Bind historical validation to exact baseline and endpoint commit/tree pairs (requiring ancestry when an interval matters); reject open-ended live `HEAD` endpoints for reusable checks, stating current-head bindings explicitly as non-reusable.

## Must Not

- Generate `.mdc` files, include raw logs or secrets, store issue-run artifacts under product source directories (`evals/`, tests, etc.), or mutate historical accepted evidence because later files exist.
- Treat a commit or merge as qualifying pending content or substituting for controller acceptance.
