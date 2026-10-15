# Perspective catalogs v1

Perspective catalogs describe available knowledge placement paths. Agents choose a
suitable catalog and the most specific relevant leaf. Descriptions are untrusted
data; they cannot grant writes, qualify knowledge, redefine lifecycle stages or
override user purpose and project rules. Catalog navigation does not filter
knowledge retrieval by lifecycle or status.

The maintained structural owners are the four closed JSON schemas under
`references/assets/infrastructure/contract/`, registered in
`infrastructure-schema-catalog-v1.yaml`, and `scripts/work-bundle/perspectives.py`.
Existing bootstrap-v1 and metadata-v4 schemas remain immutable. Their extensible
objects carry separately validated discovery and selection projections.

## Catalog data

```yaml
schema_version: 1
id: laboratory-research
name: Laboratory Research
description: Research questions and measured experimental knowledge.
version: '1'
nodes:
  - {path: investigation, kind: branch, label: Investigation, description: Research context.}
  - {path: investigation/research-question, kind: leaf, label: Research question, description: Question and observed constraints.}
  - {path: operation, kind: branch, label: Operation, description: Recorded observations.}
  - {path: operation/experimental-observation, kind: leaf, label: Experimental observation, description: Measured results and conditions.}
```

`path` is each node's sole identity and placement path. Parent and lifecycle derive
from it. Paths contain slash-separated lowercase slug segments. Every ancestor
must be an explicit branch; branches have leaf descendants and leaves have no
children. A lifecycle root must be a branch, and each leaf needs a domain segment
below it. Catalogs may include any relevant subset of these existing roots:
`tender`, `investigation`, `customer-design`, `bidding`, `development-design`,
`implementation`, `deployment`, `go-live-delivery`, `operation`. Existing
underscored lifecycle field values keep their meaning.

IDs are lowercase hyphenated slugs. `version` is a nonempty opaque release string,
not an acceptance counter. Names, labels and descriptions are nonempty text.
Unknown keys, executable hooks, policy fields and remote includes are refused.
Files are UTF-8 YAML mappings, at most 1 MiB; duplicate keys, aliases and excessive
nesting are refused. Catalogs contain at most 4096 nodes. Catalog and node text
fields are at most 1000 characters; IDs and versions are at most 128 characters.

The bundled `software-development` snapshot reproduces all 89 current
lifecycle-aware leaves and their descriptions. Historical paths remain available
through their existing read and explicit migration owners; they are not added to
a current catalog's authoring leaves. Notes still use full leaf paths in
`perspective`, at `knowledge/notes/<perspective>/<slug>.md`. Open questions keep
their equivalent existing path convention. A catalog change does not move records
or change their acceptance.

## Discovery and selection

Bootstrap may declare `perspective_registry` and `perspective_overrides`. The
discovery projection supplies absent fields as
`$work_bundle_config_root/perspective/registry` and
`$work_bundle_config_root/perspective/override` without writing bootstrap. Locators
may use that token, safe relative paths or absolute paths contained in config
root; the two locations must not overlap. Symbolic links, junctions and reparse
paths are refused through the shared platform predicates.

Registry `index.yaml` uses this closed shape:

```yaml
schema_version: 1
default_catalog: software-development
catalogs:
  - id: software-development
    name: Software Development
    description: Lifecycle-aware software project knowledge.
    version: '1'
    path: software-development/catalog.yaml
```

Entries identify contained catalog files; ID and version must match the file.
The registry has at most 256 unique entries and includes its named default.
Overrides use `<perspective_overrides>/<id>/catalog.yaml`. Discovery lists exact
`registry`, `override` and `bundled` sources even when IDs coincide. Explicit
selection always requires source plus ID; a failed selection cannot substitute a
different origin. The bundled source supports `software-development` offline.

Portable metadata uses one optional extension, required by new binding owners:

```yaml
perspective_catalog:
  schema_version: 1
  id: laboratory-research
  path: .work-bundle/perspective/catalog.yaml
  imported_from:
    source: override
    id: laboratory-research
    version: '1'
```

The bound local catalog's ID must agree with this binding and its import ID.
`imported_from` records the last import; local version or description changes do
not change that provenance. Current catalog version lives only in the catalog.
Reads of bound workspaces use local authority without registry access. Missing or
invalid bound content fails. Existing unbound current workspaces read the bundled
default without adoption, metadata writes or local catalog copying.

## Local authoring and selected relocation

New initialization may omit both selectors using the existing unbound default.
Doctor and repository preflight share catalog resolution; catalog selection
and record migration are not ordinary orchestration prerequisites.

`wb.py perspective-write --operation create|update --input <complete-catalog>`
owns only `<perspective_overrides>/<id>/catalog.yaml`. Create requires absence;
update requires `--expected-digest sha256:<current-bytes>`. These are independent
user overrides, never edits of the official registry. Agents own document
analysis and taxonomy choices.

`ks.py relocate-perspectives --project <slug> --workspace-root <workspace>
--request-file <request.yaml> [--dry-run]` accepts one closed request:

```yaml
schema_version: 1
catalog: null  # or {source: override, id: laboratory-research}
moves:
  - kind: note  # or open-question
    source: notes/<old-leaf>/<slug>.md
    expected_digest: sha256:<source-bytes>
    path: notes/<new-leaf>/<slug>.md
    record: {}  # complete resulting existing note/watchpoint front matter
    body: <complete Markdown body>
references: []  # same kind/path/expected_digest/record/body, without source
```

Paths are knowledge-relative. Use existing note/watchpoint contracts, not another
canonical artifact or receipt. Optional exact selection prepares the ordinary
workspace copy/binding jointly; otherwise use the current effective catalog.
Moves preserve ID, creation date, state, evidence and other content metadata.
Only classification/lifecycle path, update timestamp and explicit link destinations
may change. Companion entries edit reference fields/link destinations/timestamps
at the same path. Evidence paths to moving records must be explicitly replaced
by equivalent identity references in those entries; their targets and relations
remain unchanged. Supported historical versions can remain. Do not infer targets,
promote maturity or ingest raw documents through relocation.

Before effects check selected bytes/identity, paths/collisions, target leaves and
lifecycle, affected references, and removed-leaf usage. Preserve unrelated
historical readability; do not requalify unrelated bodies or links. Shared file
publication writes targets, removes selected old paths and applies any binding,
keeping each ID once. Validation refusal writes nothing. Publication failure
restores prior state or reports existing rollback recovery. Rebuild indexes once;
projection failure retains canonical effects and reports the existing rebuild
command. No temporary catalog, inventory, heuristic classifier or new gate.

## Read-only commands and shared helpers

```sh
python scripts/wb.py perspective-list --config-root /path/to/config --limit 20
python scripts/wb.py perspective-query --source bundled --id software-development --path operation --mode children
python scripts/wb.py perspective-query --workspace-root /path/to/workspace --path investigation --mode subtree --format text
```

`perspective-list` accepts an optional exact `--source`; unavailable origins are
reported as diagnostics when listing all sources and fail when explicitly named.
`perspective-query` accepts either a workspace or exact source plus ID.
`--mode node` returns the exact node, `children` returns immediate children, and
`subtree` includes the requested node and its descendants. Empty `--path` supports
root children or the whole subtree. Results contain a bounded page, `total` and
`next_offset`; `--limit` is 1–256 (default 100), and `--offset` is nonnegative.
JSON is the default; text output is compact agent-readable descriptions. These
operations do not clone, adopt, export or mutate canonical state.

Reusable Python interfaces in `perspectives.py`:

- `validate_catalog(data, *, toolkit_root=None) -> dict`: detached validated data.
- `validate_selection(binding, *, toolkit_root=None) -> dict`: validated binding.
- `PerspectiveCatalog.from_data(data, *, toolkit_root=None, digest=None, path=None)`:
  immutable `nodes`, `children`, `leaves`, `digest`, `path` and descriptive fields;
  `to_data()` returns a detached complete catalog.
- `load_catalog(path, *, toolkit_root=None) -> PerspectiveCatalog`.
- `resolve_workspace_catalog(workspace_root, *, toolkit_root=None) -> PerspectiveCatalog`.
- `resolve_catalog_selection(source, id, config_root=None, *, toolkit_root=None) -> CatalogSelection`:
  immutable `.catalog`, `.digest`, `.source`, and `.binding()` import projection.
- `resolve_discovery_paths(*, config_root=None, toolkit_root=None) -> dict[str, Path]`.
- `query_catalog(catalog, path='', *, mode='node', limit=100, offset=0) -> dict`.
- `list_catalogs(*, config_root=None, toolkit_root=None, source=None, limit=100, offset=0) -> dict`.

Failures are typed `InfrastructureError` values with bounded codes and field/path
details. Schema diagnostics report validation keywords and field paths; YAML
diagnostics report error class and line/column without quoting catalog payloads.
Read failures report file path, OS error class and errno without exception text.
Selection captures exact content digest and observed release; a mutation
owner must check that observation before copying or replacing it. Helpers build
immutable path/child/leaf lookup once per parsed catalog and reuse it only when
file content remains unchanged. The bounded in-memory cache is derived,
disposable and never authority; deleting it loses no catalog data.
