# Sprint history runtime v1

Explicit commands own disposable local history at
`.work-bundle/runtime/sprint/history.sqlite3`, outside Git and authority hashes.
No hooks, background capture or finalization cleanup exist. Core workflows
never depend on history. Disabled/invalid sprint policy rejects append before
store creation; retained reads and selected cleanup remain available.

SQLite `user_version=1`, application ID `0x57425348`, owns `metadata` (workspace,
generation, aggregate pruned/cleared counts) and indexed `entries` (recorded
sequence, ID, optional sprint, exact target key, UTC time, zlib-compressed
canonical JSON). Compression is lossless. Reads bound decompression and
revalidate against the same 32 KiB entry ceiling. No speculative older-format
migration or reset is implemented. Unknown/corrupt/locked/full stores report a
local failure and preserve retained data; they impose no ordinary-work gate.

Reads of an absent store create nothing. Pages are ascending recorded sequence,
default 100, maximum 500. Cursors bind workspace/filter and database generation;
mutation or filter mismatch refuses a cursor instead of silently skipping data.
Outputs include effective policy, filtered total/count/time range, retention
counts, and partial-history facts. Activity labels are display annotations;
the key identifies the activity filter. Later missing canonical references
remain explicit observations on selected entries.

Explicit append transactionally prunes oldest entries to at most 10,000 rows and
32 MiB compressed payload. Main database is bounded to 64 MiB by SQLite page
count. Rollback-journal DELETE mode uses a finite one-second lock wait; budget
another approximately 65 MiB for a temporary rollback journal (page headers
included). FULL auto-vacuum reclaims pages on pruning/clear commit. No compactor
or automatic summary is required. Aggregate eviction counts report lost
history, not summarized completeness.

`clear-sprint-history` requires exactly one selector: `--sprint-id`,
`--target-file` (a closed target object), or `--workspace`. Default/`--dry-run`
previews; `--apply` removes only matching history and reports removed counts.
An absent cleanup is inert. The empty database may remain so aggregate partial
history facts and cursor generations stay truthful. No per-entry tombstones,
receipts, canonical removals, or finalizer hooks are introduced.
