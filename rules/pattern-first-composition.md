---
id: pattern-first-composition
applies_when:
  - a user requests a software feature, implementation, repair, refactor, or business-flow change in a WorkBundle workspace
  - an agent designs, plans, implements, or materially refactors software capabilities or business flows in a WorkBundle workspace
  - an agent reviews development changes for capability boundaries, reuse, composition, or architectural coherence
enforcement: must
load: conditional
requires:
  - wb-truth-basis-evidence
---

# Pattern-First, Composition-Driven Development

## Purpose

Recognize top-down; compose bottom-up. Minimize unnecessary complexity while preserving clear responsibilities and architectural coherence—not maximizing reuse or abstraction.

## Must

- Load this rule and `wb-truth-basis-evidence` before the first substantive development probe or design/implementation decision (only minimal metadata/index bootstrap may precede loading).
- Recognize the underlying problem before choosing an implementation, considering both business/system patterns (product categories, capabilities, reference architectures) and software design patterns by fit to demonstrated requirements and change/failure boundaries rather than familiarity.
- Establish the smallest coherent architectural direction, capability boundaries, and relationships for the authorized outcome; consider surrounding obligations without expanding scope, treating current architecture as evidence rather than correctness authority.
- Discover existing capabilities, interfaces, and mature solutions before building equivalents; reuse or extend only where responsibility, semantics, and coupling fit, keeping discovery bounded to decisions it can change.
- Fill genuine gaps with cohesive capabilities and explicit contracts (atomicity means focused responsibility, not minimal code size), composing capabilities into clear business flows that separate reusable mechanisms from business-specific decisions without manufacturing speculative layers.
- Verify capability correctness, composition behavior, and architectural coherence via `verification-evidence-before-claim` (tests alone do not prove architectural fitness).
- Have controllers carry relevant problem recognition, capability boundaries, and reuse decisions in delegated worker context; workers consume that context and return material conflicts to the controller, while routine repairs skip repeated system-wide design discovery.

## Must Not

- Translate isolated requests directly into accumulated code without recognizing problem class and fit, or force a named pattern, reuse target, or abstraction when a simpler coherent design fits.
- Duplicate capabilities, combine unrelated responsibilities, fragment work into trivial units, introduce unjustified coupling, or redesign unrelated architecture.
- Turn these judgments into mandatory inventories, design documents, scores, script verdicts, or extra review gates.
