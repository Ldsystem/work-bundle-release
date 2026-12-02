# Keep-Summarizing Scripts

Implementation modules in this directory are the manual maintenance surface for keep-summarizing helpers.

The top-level `../ks.py` entrypoint is the supported public command and owns its maintained runtime. Implementation is split by maintenance area (`core.py`, `registry.py`, `project.py`, `notes.py`, `indexes.py`, `questions.py`, `query.py`, `migration.py`, `doctor.py`), with `dispatcher.py` only wiring commands.

Command examples:

The examples use the macOS/Linux `python3` launcher. On Windows, use `py -3.13` or a resolved `python` executable instead.

```bash
python3 "$work_bundle_root/scripts/ks.py" language-policy --workspace-root <workspace-root>
python3 "$work_bundle_root/scripts/ks.py" breakdown-design --project <slug> --workspace-root <workspace-root> --input <file> --parts <comma-separated-leaf-paths>
python3 "$work_bundle_root/scripts/ks.py" index --project <slug> --workspace-root <workspace-root>
python3 "$work_bundle_root/scripts/ks.py" query --project <slug> --workspace-root <workspace-root> --target implementation_plan --query "<query>" --include-background
```

`language-policy` reads the effective knowledge language (`workspace > global > default en`) and FTS5/FastEmbed compatibility without mutating files; `wb.py set-knowledge-language --scope global|workspace (--language <tag> | --clear)` updates `~/.work-bundle/bootstrap.yaml` or `.work-bundle/project.yaml` per `references/assets/infrastructure/contract/knowledge-settings-v1.md`. `breakdown-design --language` defaults to the resolved effective knowledge language.

Starting from a nested member resolves the containing `workspace_root`; durable knowledge remains under `<workspace-root>/.work-bundle/knowledge/` while source operations remain member-`project_root` scoped. The protected workspace credential store is excluded from retrieval and indexing.

Resolve `work_bundle_root` through `~/.work-bundle/bootstrap.yaml` before using
the examples. Installed skills load the shared workflow at
`$work_bundle_root/references/assets/keep-summarizing/workflow.md` and current
note contract under that asset directory; no sibling skill assets are required.
Current authoring, doctor, indexing, source-note references and question filtering
share the workspace catalog resolver in `scripts/work-bundle/perspectives.py`.
Use native `wb.py perspective-query --workspace-root <workspace-root> --mode
node|children|subtree --path <path> --limit 20 --offset 0` for bounded placement
navigation, not a Markdown tree or Python leaf constant. See
`references/perspective-catalog-v1.md` for the data contract.

Bound workspaces read their tracked local catalog offline; invalid/missing bound
data fails without fallback. Existing unbound current workspaces retain bundled
software-development behavior without adoption. Historical read/update and
explicit migration remain supported separately from new authoring. Neutral
discovery does not exclude historical or non-authority candidates merely because
their leaves differ from the current catalog; agents classify their authority.
When software scaffold defaults are absent, `breakdown-design --parts` requires
explicitly selected existing leaves and does not infer replacements.

Catalog descriptions cannot alter persistence, lifecycle, evidence, sensitivity
or acceptance. Note writes remain declared single-record `mutate-knowledge`
requests. Unconverted watchpoints retain legacy list/match/index support; ordinary
knowledge watchpoint writes are unavailable. Explicitly selected
`orch.py migrate-watchpoints` transfers them to agendas with identity/data/link
preservation. New pending work uses `orch-manage-planning`, without knowledge
placement or maturity gates. Consume canonical/projection outcomes separately.

For an explicitly selected classification change, use `relocate-perspectives
--project <slug> --workspace-root <workspace> --request-file <request.yaml>
[--dry-run]`. The closed mapping request and optional joint catalog selection
are documented in `references/perspective-catalog-v1.md`. Preserve IDs/status,
unselected historical records and ordinary writer behavior; canonical effects
and the subsequent once-only index rebuild are separate outcomes.

## Private invocation observations

The public `ks.py` wrapper records one best-effort local invocation after its managed runtime is ready, including after a runtime re-exec. Native parsing supplies the selected command spelling, including new routes or aliases; `__no_command__` means top-level help or no command, and `__unknown__` means selection failed. A known command remains known when its arguments fail. Set `WORK_BUNDLE_INVOCATION_LOG=0` to disable recording. Store failures are silent and preserve native output, dispatch, returns, and exceptions.

The private database is `${WB_CONFIG_ROOT}/usage/invocations.sqlite3`, or `~/.work-bundle/usage/invocations.sqlite3` when that environment variable is unset. SQLite schema v2 retains `id`, `started_at_utc`, `surface`, `command`, `state`, `exit_code`, and `duration_ms`, and adds nullable `workspace_root`, `parameters_json`, and `failure_diagnostic_json`. The native context owner supplies the effective workspace from cwd, `--cwd`, `--workspace-root`, or `--project-root`; failed or unavailable resolution is null. While observation is active, commands without explicit context selectors can use the existing lightweight cwd locator, including global `list-projects`. Explicit selectors clear that fallback until native resolution supplies its outcome. When native knowledge resolution selects an explicit standalone `--knowledge-root`, its workspace is null rather than attributed to the cwd workspace. Observation does not perform another context preflight or read knowledge to fill missing fields.

Parameter JSON v1 contains `values`, `redacted` names, and `truncated`, bounded to 16 KiB. Effective numbers, booleans, finite parser choices, and the explicitly approved project slug remain useful; free text, paths, Git arguments, and other unclassified values are redacted before SQLite binding. Failure-only diagnostic JSON v1 has nullable `code` and `message`, bounded to 2 KiB. Only an existing owner-approved safe code or literal message may be retained; unsafe or unavailable diagnostics remain null. Parser errors and arbitrary exception text, output streams, and tracebacks are not captured. Successful invocations always have a null failure diagnostic.

Recognized v1 observation data is discarded atomically once when v2 is first opened; old rows are not migrated, archived, or backfilled. Later v2 rows and unrelated database objects are preserved. Unknown schemas and locked stores fail open. These observations are private lower-bound usage evidence: missing rows do not prove no invocation occurred, and a `started` row alone does not prove a crash or supply workflow authority.
