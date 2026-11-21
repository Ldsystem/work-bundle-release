---
name: orch-manage-planning
description: Capture or update explicitly requested agendas, optional sprint groups and authored sprint history; read planning state, set requested availability, or transfer selected legacy watchpoints. Excludes ready implementation, specification-local questions and durable knowledge curation.
---

# Manage optional planning

Resolve `work_bundle_root` through `~/.work-bundle/bootstrap.yaml` and the containing
`workspace_root` through `.work-bundle/project.yaml`. Use the resolved absolute
public scripts with explicit `--workspace-root`; follow `wb-script-runtime`.
Toolkit-relative contracts and procedures live at
`$work_bundle_root/references/assets/orchestration/workflow.md` and
`$work_bundle_root/scripts/orchestration/README.md`, not beside this installed skill.
Run `orch.py guide planning-and-sprints` for exact CLI flags and agenda/sprint schema ASTs.

Capture only the tracking or annotation the user requested. An idea needs a title
and description, not a knowledge perspective, structural-value argument, sprint or
specification. A ready change goes directly to its appropriate existing execution
path; do not capture a planning predecessor automatically. Specification-local Open
Questions stay with that specification. Durable reusable conclusions use the
separately authorized knowledge owner.

## Canonical agendas and optional groups

- Use `orch.py scaffold --family agenda-v1`, then `write-agenda --content-file`
  with supplied kind, status, description, tags, links and resolution. Follow
  `$work_bundle_root/references/assets/orchestration/contract/agenda-v1.md`.
- Use `get-agenda`/`list-agendas` for current records. Update the same ID with
  its returned expected digest. Terminal resolution/dismissal is supplied by the
  user/agent; the command does not decide readiness or acceptance.
- Sprint membership is optional. `write-sprint`, `get-sprint`, `list-sprints`
  and its scaffold follow
  `$work_bundle_root/references/assets/orchestration/contract/sprint-v1.md`.
  Dates and empty membership are allowed; canonical member order is preserved.
- Archive only the explicitly selected terminal planning record with its current
  digest. Group closure/archive never accepts, dispatches or archives linked work.
  Report canonical effects separately from stale disposable projections.

## Disposable authored history and availability

`orch.py sprint-policy` reads shared global/workspace availability without
opening history. Missing settings mean available, not automatic capture. Either
scope's false disables new sprint writes/history append; retained reads, archive,
selected cleanup, agendas and ordinary execution remain available.
For an explicitly requested preference, use
`wb.py set-sprint-enabled --scope global|workspace --enabled true|false`;
no separate digest-fetch step is required.

`append-sprint-entry --content-file` records supplied comment, summary or progress
prose. Read its closed input/target contract at
`$work_bundle_root/references/assets/orchestration/contract/sprint-entry-v1.md`.
An ungrouped activity or exact outline stage needs no new canonical planning
record. Author labels, display status, observation time and prose are annotations,
not authentication, task start/acceptance times or completion verdicts.
`list-sprint-entries` provides bounded pages and truthful retention limitations;
follow the returned cursor and report local unavailable/stale-cursor outcomes.

`clear-sprint-history` requires an exact sprint, target or workspace selection.
Preview first; use `--apply` only for authorized cleanup. It removes selected
disposable history, never canonical records. Pruning/empty results cannot prove
complete historical coverage. Do not append automatically, require a summary
before pruning, or use a finalization hook to clear history.

## Selected legacy transfer and presentation

Unconverted knowledge watchpoints remain readable with legacy list/match/index
commands. To change their planning state, explicitly select
`orch.py migrate-watchpoints --request-file <request>` (preview by default,
`--apply` for authorized transfer), then use the agenda owner. Preserve oq IDs
and exact source/digest, data and note links through the closed request schema at
`$work_bundle_root/references/assets/orchestration/contract/watchpoint-migration-request-v1.schema.json`.
Do not revive knowledge watchpoint writers or sweep live data.

For requested GUI presentation, use the GUI owner's available read/present tools
and report the actual client delivery outcome. Updating its existing live browser
through MCP is sufficient; no duplicate page, Canvas, export or conversation embed
is required. A missing client or failed acknowledgment is not a successful update.
