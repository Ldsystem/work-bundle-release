---
id: pattern-first-composition
applies_when:
  - a user requests a software feature, implementation, repair, refactor or business-flow change in a WorkBundle workspace
  - an agent designs, plans, implements or materially refactors software capabilities or business flows in a WorkBundle workspace
  - an agent reviews development changes for capability boundaries, reuse, composition or architectural coherence
enforcement: must
load: conditional
requires:
  - wb-truth-basis-evidence
---

# Pattern-First, Composition-Driven Development

## Purpose

Recognize top-down; compose bottom-up. Minimize unnecessary complexity while preserving clear responsibilities and architectural coherence—not maximizing reuse or abstraction.

## Must

- Load this rule and its Truth Basis dependency before the first substantive development probe or design/implementation decision, not only during final review. Bootstrap needed to locate metadata and indexes may precede loading.
- Before choosing an implementation, recognize the underlying problem and consider applicable patterns at two levels: business/system patterns (product categories, business capabilities and reference architectures), and software design patterns (proven structures for individual capabilities). Choose by fit to demonstrated requirements and change/failure boundaries, not familiarity or textbook resemblance.
- Establish the smallest coherent architectural direction, capability boundaries and relationships for the authorized outcome. Consider surrounding system obligations without expanding scope; current architecture is evidence, not correctness authority.
- Discover existing capabilities, interfaces and suitable mature solutions before building equivalents. Reuse or extend only where responsibility, semantics and coupling fit; keep discovery bounded to decisions it can change.
- Fill genuine gaps with cohesive capabilities and explicit contracts. Atomicity means focused responsibility, not minimal code size; use existing interfaces when sufficient and avoid speculative generality.
- Compose capabilities into clear business flows. Distinguish reusable mechanisms from business-specific decisions and coordination at genuine seams, without manufacturing layers or orchestration frameworks.
- Verify capability correctness, composition behavior and architectural coherence through the bounded checks and agent assessment owned by `verification-evidence-before-claim`. Tests alone do not establish architectural fitness.
- Controllers carry the applicable rule and relevant problem recognition, capability boundaries and reuse decisions in existing worker task context. Workers consume that context before coding and return material conflicts to the controller; routine repairs need no repeated system-wide design or discovery.

## Must Not

- Translate an isolated feature request directly into accumulated code without recognizing its problem class and applicable solutions; force a named pattern, reuse target or abstraction when a simpler coherent implementation fits.
- Duplicate capabilities, combine unrelated responsibilities, fragment work into trivial units, introduce unjustified coupling, or redesign unrelated architecture.
- Turn these judgment prompts into mandatory inventories, design documents, scores, script verdicts or additional review gates.

## Validation

Check that loading preceded development decisions, delegated context carries the applicable reasoning, and problem/pattern fit, semantic reuse and justified complexity agree with user purpose. Scale the reasoning and reuse existing context and capable observations; no separate proof artifact is required.

## On Violation

Pause only the affected design or implementation. Correct its first owning boundary, preserve unaffected valid work, and continue within authorized scope without adding recovery ceremony.
