---
id: wb-script-runtime
applies_when:
  - an agent prepares to invoke WorkBundle scripts/wb.py, scripts/orch.py or scripts/ks.py
  - a WorkBundle command reports missing Python dependencies, package hydration or an embedding-model download
  - an agent selects Python environments or dependency/model cache paths for WorkBundle commands
enforcement: must
load: conditional
requires: []
---

# WorkBundle Script Runtime

## Purpose

Reuse the toolkit's declared runtime and persistent caches across workspaces and agent clients without bypassing client isolation.

## Must

- Resolve `work_bundle_root` through bootstrap and invoke the public entry script by its absolute path; pass the intended workspace explicitly where supported. Keep the caller's working directory when it has command meaning. Do not execute area implementation modules as public commands.
- Prefer `uv run --python 3.13 --script <absolute-entry-script> <arguments>` for the current declared runtime. Existing `python3` examples are supported compatibility calls, not instructions to install packages into system Python or each workspace: wrappers re-execute through `uv` when their dependency checks require it.
- Use an authorized persistent shared uv cache. Check `uv cache dir` and any effective `UV_CACHE_DIR` when choosing the runtime or diagnosing unexpected hydration; reuse that choice while unchanged. A client-specific temporary cache is not the warmed global cache. Where permitted, select the existing persistent cache explicitly with `uv --cache-dir <approved-cache> run ...`; otherwise report the isolation limit and use the allowed environment. Cache access never grants permission to bypass a sandbox.
- Before model-using knowledge commands, set or reuse an approved persistent `FASTEMBED_CACHE_PATH`, preferably `~/.work-bundle/cache/fastembed`, in the command/session environment. Respect an existing deliberate persistent setting. The current embedding implementation otherwise inherits FastEmbed's temporary-directory default; dependency caching does not cache model files. First hydration/download may need network access; reuse completed caches rather than restarting slow transfers.
- Reuse the canonical entry-script path across workspaces. uv manages separate compatible script environments and shares package downloads; different entry scripts, paths, dependency metadata or Python versions may legitimately need another environment. Keep source and control-plane repositories free of dependency/model caches.

## Must Not

- Install toolkit dependencies into project virtual environments or system Python, copy uv environment directories, call a guessed cached interpreter, alter pinned dependencies, or persist client configuration merely to run a command.
- Treat `uv run --no-sync`, `--active` or an unrelated project's `.venv` as a way to reuse an inline-dependency script's runtime. Do not disable or clear caches to fix ordinary missing-cache hydration.
- Override a client cache binding, sandbox restriction or network policy without authorization, or silently select another writable cache after access is denied.
- Treat cached dependencies as a cached embedding model, claim a partial model download is complete, or repeat downloads/diagnostics without a concrete reason.

## Validation

Confirm the resolved public script, selected compatible runtime, intended workspace and permitted persistent cache paths. Report package-environment readiness separately from model availability; a successful help command does not prove a model-using query. Recheck only changed runtime/cache inputs, not every task iteration.

## On Violation

Correct the invocation or selected cache within existing permissions. If a persistent cache is inaccessible, report the exact limitation and request the client's supported access route when needed; do not modify toolkit behavior or another repository as a workaround.
