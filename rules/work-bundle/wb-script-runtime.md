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

- Resolve `work_bundle_root` through bootstrap and invoke the public entry script (`scripts/wb.py`, `scripts/orch.py`, `scripts/ks.py`, `scripts/remote.py`) by absolute path, passing the intended workspace explicitly where supported and keeping cwd when it has command meaning.
- Prefer `uv run --python 3.13 --script <absolute-entry-script> <arguments>` for the declared runtime so all workspaces share one persistent `uv` cache and reuse one cached script environment per canonical script. Existing `python3` examples are compatibility calls whose wrappers re-execute through `uv` when required, not instructions to install packages into system Python or create a workspace environment.
- Use an authorized persistent shared uv cache: check `uv cache dir` and effective `UV_CACHE_DIR` when choosing the runtime or diagnosing hydration, reusing that choice while unchanged. Pass `uv --cache-dir <approved-cache> run ...` where permitted; otherwise report the isolation limit and use the allowed environment.
- Before model-using knowledge commands, set or reuse an approved persistent `FASTEMBED_CACHE_PATH` (preferably `~/.work-bundle/cache/fastembed`), respecting an existing deliberate persistent setting so FastEmbed does not fall back to a temporary directory. Reuse completed caches rather than restarting downloads.
- Reuse the canonical entry-script path across workspaces, keep source and control-plane repositories free of dependency/model caches, and report package-environment readiness separately from embedding-model availability.
- Override the device-local WorkBundle configuration root using `--config-root <path>` or `WB_CONFIG_ROOT` (precedence: `--config-root` > `WB_CONFIG_ROOT` > `~/.work-bundle`). `wb.py` accepts `--config-root` before or after the subcommand (before `--`) and rejects conflicting repeated values.

## Must Not

- Create any virtualenv (`python -m venv`, `uv venv`, `.venv`, per-workspace, per-task, or standalone venvs) for WorkBundle scripts, install toolkit dependencies into project virtualenvs or system Python, bypass the canonical `--script` cache with redundant `uv run --with ...` invocations, copy `uv` environments, call a guessed cached interpreter, alter pinned dependencies, or persist client config merely to run a command.
- Execute internal area modules as public commands.
- Use `uv run --no-sync`, `--active`, or an unrelated `.venv` to run inline-dependency scripts, or clear/disable caches to fix missing-cache hydration.
- Override client cache bindings, sandbox boundaries, or network policies without authorization, or silently switch to another writable cache after access denial.
- Treat cached dependencies as a cached embedding model, claim a partial model download is complete, or modify toolkit code as a workaround for an inaccessible cache.
- Set `WORK_BUNDLE_CONFIG_ROOT` as a configuration-root override; it is not a supported alias, and `resolve_config_root()` fails closed when it is non-empty without `--config-root` or `WB_CONFIG_ROOT`.
