---
id: wb-script-runtime
applies_when:
  - an agent prepares to invoke WorkBundle scripts/wb.py, scripts/orch.py, scripts/ks.py, or scripts/remote.py
  - a WorkBundle command reports missing Python dependencies, package hydration, or an embedding-model download
  - an agent selects Python environments or dependency/model cache paths for WorkBundle commands
enforcement: mandatory
load: conditional
requires: []
---

# WorkBundle Script Runtime

## Purpose

Reuse the toolkit's declared Python runtime and persistent dependency/model caches across workspaces without bypassing client isolation.

## Must

- Resolve `work_bundle_root` via bootstrap and invoke public entry scripts (`scripts/wb.py`, `scripts/orch.py`, `scripts/ks.py`, `scripts/remote.py`) by absolute path, passing the workspace explicitly where supported and preserving meaningful `cwd`.
- Prefer `uv run --python 3.13 --script <absolute-entry-script> <arguments>` so workspaces share one persistent `uv` cache and one cached environment per canonical script. `python3` examples are compatibility wrappers re-executing via `uv` when required, not instructions to install into system Python or create workspace environments.
- Check `uv cache dir` and effective `UV_CACHE_DIR` when selecting the runtime or diagnosing hydration, reusing that authorized persistent shared `uv` cache while unchanged. Pass `uv --cache-dir <approved-cache> run ...` where permitted; otherwise report the isolation limit and use the allowed environment.
- Before model-using knowledge commands, set or reuse an approved persistent `FASTEMBED_CACHE_PATH` (preferably `~/.work-bundle/cache/fastembed`), keeping any deliberate persistent setting to avoid temporary-directory fallback; reuse completed caches instead of restarting downloads.
- Reuse canonical entry-script paths across workspaces, keep dependency/model caches out of source and control-plane repositories, and report package-environment readiness separately from embedding-model availability.
- Override the device-local config root via `--config-root <path>` or `WB_CONFIG_ROOT` (precedence: `--config-root` > `WB_CONFIG_ROOT` > `~/.work-bundle`). `wb.py` accepts `--config-root` before or after the subcommand (before `--`) and rejects conflicting repeated values.

## Must Not

- Create virtualenvs (`python -m venv`, `uv venv`, `.venv`, workspace, task, or standalone) for WorkBundle scripts, install toolkit dependencies into project venvs or system Python, bypass `--script` caching with redundant `uv run --with ...`, copy `uv` environments, call guessed cached interpreters, alter pinned dependencies, or persist client config to run a command.
- Execute internal area modules as public commands.
- Run inline-dependency scripts with `uv run --no-sync`, `--active`, or an unrelated `.venv`, or clear/disable caches to fix missing-cache hydration.
- Override client cache bindings, sandbox boundaries, or network policies without authorization, or silently switch writable caches after access denial.
- Treat cached dependencies as a cached embedding model, claim partial model downloads complete, or modify toolkit code to work around an inaccessible cache.
- Set `WORK_BUNDLE_CONFIG_ROOT` (unsupported alias); `resolve_config_root()` fails closed when it is non-empty without `--config-root` or `WB_CONFIG_ROOT`.
