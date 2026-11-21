# Task Semantic Contract

Schema-owned YAML authored via `orch.py write-task` (catalog 15 selects `task-v5`, keeping v2/v3/v4 records readable). The store injects structural identity, parent bindings, timestamps, and canonical `.task.yaml` path.

Run `orch.py guide write-task` or `orch.py guide plans-and-tasks` for exact CLI flags, `task-v5` schema AST, and required/script-owned fields.

## Semantic Allocation & Authority Boundaries

- **`source_obligations`**: binds every `source_ids` entry exactly once to its complete allocated meaning (preserving exact suffixed IDs like `REQ-001A`). The compiler consumes this task-local snapshot without reparsing the spec body; authors remain responsible for semantic completeness.
- **`decision_authority`**: semantically distinct from `source_ids`. Use `none-relevant` only when the verified spec carries no accepted authority; otherwise allocate `AUTH-NNN` aliases (compiler resolves `AUTH-NNN: <carried constraint>`). `conflict_status: escalate` routes `decision-blocked`. Never admit `EXC-*`, rejected, deferred, candidate, background, blocked, or superseded authority into executor briefs.
- **Validation & external effects**: `kind: process` validations use an argument vector `argv` (never shell text) bound to repository, working directory, and timeout. `interfaces.external_targets` is the sole task authority for effects outside the declared repository (`configure` | `start` | `readiness` | `stop` | `run`). Use `no_validation_bearing_obligation` only with a concrete reason and no invariants.
- **Packet coherence & authority closure**: each task is a coherent bounded execution packet verifiable without unfinished sibling work. Overlapping target files require strict dependency order and the predecessor's accepted result before successor execution. Task authority follows the task and its directed dependency closure (explicit task selectors precede phase/source/validation fallback; connected peers contribute only overlapping write paths and shared interfaces, never private paths). Compiler checks are structural only; distinct reviewers advise on coherence and controller owns qualification. Optional `repository_ids` follow [Artifact presentation metadata](artifact-presentation-v1.md).
