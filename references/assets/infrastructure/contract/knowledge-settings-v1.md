# Knowledge language settings v1

Bootstrap v1 (`~/.work-bundle/bootstrap.yaml`) and workspace metadata v4
(`.work-bundle/project.yaml`) may contain a top-level `knowledge` block:

```yaml
knowledge:
  schema_version: 1
  language: en
```

The independent `knowledge-settings` schema owns this closed subdocument and is
the sole authority for knowledge store language (superseding any unused legacy
`primary_languages` metadata). `language` requires canonical BCP-47 casing
(`en`, `en-US`, `zh`, `zh-Hans`, `zh-CN`); non-canonical casing is rejected by
schema validation rather than normalized silently.

Each scope validates independently (`valid = global.valid and workspace.valid`).
Effective language selects the highest-precedence valid scope: workspace
(`.work-bundle/project.yaml`) > global (`~/.work-bundle/bootstrap.yaml`) >
fallback `en`. Standalone `--knowledge-root` stores without a containing
workspace treat the workspace scope as absent and resolve `global > default en`.
Invalid or unknown settings report local diagnostics without turning into an
ordinary workspace, specification, or execution gate.

The retrieval backend selects the local embedding model, vector dimensions, and
SQLite FTS5 tokenizer from the resolved primary language subtag:

| Primary subtag | Embedding model | Dimensions | FTS5 tokenizer |
| --- | --- | --- | --- |
| `en` | `BAAI/bge-small-en-v1.5` | `384` | `unicode61` |
| `zh` | `BAAI/bge-small-zh-v1.5` | `512` | `trigram` |
| `ja`, `ko` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | `384` | `trigram` |
| other BCP-47 | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | `384` | `unicode61` |

All valid BCP-47 language tags report `index_compatibility.status: compatible`
together with their selected `profile`, `embedding_model`,
`embedding_model_version`, `dimensions`, and `fts_tokenizer`. When an uncached
local embedding model is unavailable offline, indexing and querying degrade
cleanly to SQLite FTS5 lexical recall with explicit diagnostic status.

`wb.py set-knowledge-language --scope global|workspace (--language <tag> | --clear)`
updates or clears only the selected top-level `knowledge` mapping, preserves
unrelated YAML and comments, compares captured bytes before atomic publication,
refuses `--scope global --clear`, refuses overwriting unknown stored schema
versions, and treats an absent workspace override on `--clear` as an idempotent
no-op. `ks.py language-policy` reads the effective policy without mutating files.
Bootstrap template rendering, `migrate-work-bundle-config`, `bin/install.py
--force`, and control-plane migration preserve existing `knowledge` blocks.
