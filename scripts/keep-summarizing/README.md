# Keep-Summarizing Scripts

Implementation modules in this directory are the manual maintenance surface for keep-summarizing helpers.

The top-level `../ks.py` entrypoint remains for compatibility with existing agent instructions. Implementation is split by maintenance area (`core.py`, `registry.py`, `project.py`, `notes.py`, `indexes.py`, `questions.py`, `query.py`, `migration.py`, `doctor.py`), with `dispatcher.py` only wiring commands.

Command examples:

The examples use the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

```bash
python3 scripts/ks.py breakdown-design --project <slug> --input <file>
python3 scripts/ks.py index --project <slug>
python3 scripts/ks.py query --project <slug> --target implementation_plan --query "<query>"
```

Starting from a nested member resolves the containing `workspace_root`; durable knowledge remains under `<workspace-root>/.work-bundle/knowledge/` while source operations remain member-`project_root` scoped. The protected workspace credential store is excluded from retrieval and indexing.

## Private invocation observations

The public `ks.py` wrapper records one best-effort local invocation after its managed runtime is ready, including after a runtime re-exec. Native parsing supplies the selected command spelling, including new routes or aliases; `__no_command__` means top-level help or no command, and `__unknown__` means selection failed. A known command remains known when its arguments fail. Set `WORK_BUNDLE_INVOCATION_LOG=0` to disable recording. Store failures are silent and preserve native output, dispatch, returns, and exceptions.

The private database is `${WB_CONFIG_ROOT}/usage/invocations.sqlite3`, or `~/.work-bundle/usage/invocations.sqlite3` when that environment variable is unset. SQLite schema v2 retains `id`, `started_at_utc`, `surface`, `command`, `state`, `exit_code`, and `duration_ms`, and adds nullable `workspace_root`, `parameters_json`, and `failure_diagnostic_json`. The native context owner supplies the effective workspace from cwd, `--cwd`, or `--project-root`; failed or unavailable resolution is null. While observation is active, commands without explicit context selectors can use the existing lightweight cwd locator, including global `list-projects`. Explicit selectors clear that fallback until native resolution supplies its outcome. When native knowledge resolution selects an explicit standalone `--knowledge-root`, its workspace is null rather than attributed to the cwd workspace. Observation does not perform another context preflight or read knowledge to fill missing fields.

Parameter JSON v1 contains `values`, `redacted` names, and `truncated`, bounded to 16 KiB. Effective numbers, booleans, finite parser choices, and the explicitly approved project slug remain useful; free text, paths, Git arguments, and other unclassified values are redacted before SQLite binding. Failure-only diagnostic JSON v1 has nullable `code` and `message`, bounded to 2 KiB. Only an existing owner-approved safe code or literal message may be retained; unsafe or unavailable diagnostics remain null. Parser errors and arbitrary exception text, output streams, and tracebacks are not captured. Successful invocations always have a null failure diagnostic.

Recognized v1 observation data is discarded atomically once when v2 is first opened; old rows are not migrated, archived, or backfilled. Later v2 rows and unrelated database objects are preserved. Unknown schemas and locked stores fail open. These observations are private lower-bound usage evidence: missing rows do not prove no invocation occurred, and a `started` row alone does not prove a crash or supply workflow authority.
