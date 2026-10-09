---
name: dev-systematic-debugging
description: Diagnose a concrete unexplained failure before fixing it. Excludes already-understood setup corrections and routine verification progress.
---

# Systematic Debugging

Consume the accepted Truth Basis and task scope; do not rebuild controller context for each attempt.

1. Locate the first failing boundary using the smallest reproduction or existing failure evidence and permitted diagnostics. Separate product behavior from setup, syntax, isolation, or observation failure.
2. State one falsifiable cause and use the cheapest observation or one-variable experiment that can distinguish it. Stop probing once the owning cause is established.
3. Repair that owner within authorized writes/effects. Select TDD only when its regression oracle is useful; otherwise use the applicable focused check. A harness correction reruns its affected observation, not the whole workflow.
4. Follow `verification-evidence-before-claim` for essential checks, evidence reuse, stopping, and supported claims. Report unresolved uncertainty rather than inventing a failing test.

Amend the existing task/plan before additional writes when the same bounded outcome needs another owned file. New authority, interfaces, source owners, repositories, or external effects return to the controller; do not expand silently. Do not patch before diagnosis except bounded temporary containment needed to prevent immediate harm; keep its limits explicit.

## Self-check

- [ ] Evidence distinguishes the actual failing boundary; setup failure is not product RED.
- [ ] The repair addresses the first owner within authorized scope.
- [ ] The essential observation is capable, current, and sufficient for the stated claim.
