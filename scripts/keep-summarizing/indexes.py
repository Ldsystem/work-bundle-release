from core import *
from core import _infrastructure

from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

VECTOR_DIMENSIONS = 384
SQLITE_VEC_PACKAGE = "sqlite-vec"
SQLITE_VEC_IMPORT = "sqlite_vec"
EMBEDDING_PACKAGE = "fastembed"
EMBEDDING_PACKAGE_VERSION = "0.8.0"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_MODEL_VERSION = "v1.5"
VECTOR_INDEX_SCHEMA = "knowledge-chunk-vec-v3"
VECTOR_CHUNKING = "note-canonical-v2"
ALLOWED_FTS_TOKENIZERS = frozenset({"unicode61", "trigram"})
RETIRED_INDEX_FILES = ("document-registry.jsonl", "backlink-map.json")


def resolve_index_profile(
    root: Path | None = None,
    *,
    language: str | None = None,
    config_root: str | Path | None = None,
) -> dict[str, object]:
    kp = _infrastructure.knowledge_policy_module()
    if language is not None:
        resolved_language = str(language)
        language_source = "explicit"
    else:
        policy = effective_knowledge_language_policy(root, config_root=config_root)
        resolved_language = str(policy["language"])
        language_source = str(policy["source"])
    profile = kp.index_profile(resolved_language)
    return {
        "language": resolved_language,
        "language_source": language_source,
        "profile": str(profile["profile"]),
        "embedding_model": str(profile["embedding_model"]),
        "embedding_model_version": str(profile["embedding_model_version"]),
        "dimensions": int(profile["dimensions"]),
        "fts_tokenizer": str(profile["fts_tokenizer"]),
    }


def _dimensions_for_model(model_name: str) -> int:
    kp = _infrastructure.knowledge_policy_module()
    for profile in kp.LANGUAGE_PROFILES.values():
        if profile["embedding_model"] == model_name:
            return int(profile["dimensions"])
    return VECTOR_DIMENSIONS


def installed_embedding_package_version() -> str:
    try:
        return version(EMBEDDING_PACKAGE)
    except PackageNotFoundError:
        return EMBEDDING_PACKAGE_VERSION


def install_sqlite_vec() -> tuple[object | None, str | None]:
    try:
        return __import__(SQLITE_VEC_IMPORT), None
    except ImportError as exc:
        return None, f"sqlite-vec unavailable in the uv-managed environment: {exc}"


def sqlite_vec_availability_probe() -> dict[str, object]:
    """Probe import and extension loading independently from a production rebuild."""
    try:
        sqlite_vec = __import__(SQLITE_VEC_IMPORT)
    except ImportError:
        return {
            "status": "unavailable",
            "reason": "sqlite-vec probe unavailable: import failed",
        }
    conn = sqlite3.connect(":memory:")
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        return {"status": "available", "reason": None}
    except Exception:
        return {
            "status": "unavailable",
            "reason": "sqlite-vec probe unavailable: temporary load failed",
        }
    finally:
        try:
            conn.enable_load_extension(False)
        except Exception:
            pass
        conn.close()


def load_sqlite_vec(conn: sqlite3.Connection) -> tuple[object | None, str | None]:
    sqlite_vec, error = install_sqlite_vec()
    if sqlite_vec is None:
        return None, error
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        return sqlite_vec, None
    except Exception as exc:
        return None, f"sqlite-vec load failed: {exc}"
    finally:
        try:
            conn.enable_load_extension(False)
        except Exception:
            pass


@lru_cache(maxsize=8)
def embedding_model(model_name: str = EMBEDDING_MODEL) -> object:
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=model_name)


def embedding_backend_status(model_name: str = EMBEDDING_MODEL) -> tuple[object | None, str | None]:
    try:
        return embedding_model(model_name), None
    except Exception as exc:
        return None, f"FastEmbed model '{model_name}' unavailable in the local environment: {exc}"


def local_text_vector(
    text: str,
    *,
    query: bool = False,
    model_name: str = EMBEDDING_MODEL,
    dimensions: int | None = None,
) -> list[float]:
    expected_dims = int(dimensions) if dimensions is not None else _dimensions_for_model(model_name)
    model, error = embedding_backend_status(model_name)
    if model is None:
        raise RuntimeError(error or f"FastEmbed model '{model_name}' unavailable")
    embed = model.query_embed if query else model.passage_embed
    vector = list(next(iter(embed([text]))))
    if len(vector) != expected_dims:
        raise RuntimeError(
            f"FastEmbed model dimension mismatch: expected {expected_dims}, got {len(vector)}"
        )
    return [float(value) for value in vector]


def expected_vector_metadata(
    root: Path | None = None,
    *,
    language: str | None = None,
    config_root: str | Path | None = None,
) -> dict[str, object]:
    if root is None and language is None:
        profile = resolve_index_profile(language="en")
    else:
        profile = resolve_index_profile(root, language=language, config_root=config_root)
    return {
        "language": profile["language"],
        "embedding_model": profile["embedding_model"],
        "embedding_model_version": profile["embedding_model_version"],
        "embedding_package": EMBEDDING_PACKAGE,
        "embedding_package_version": installed_embedding_package_version(),
        "dimensions": int(profile["dimensions"]),
        "fts_tokenizer": profile["fts_tokenizer"],
        "chunking": VECTOR_CHUNKING,
        "index_schema": VECTOR_INDEX_SCHEMA,
    }


def canonical_embedding_text(doc: dict[str, object]) -> str:
    tags = doc.get("tags", [])
    if isinstance(tags, str):
        tags_text = tags
    elif isinstance(tags, list):
        tags_text = json.dumps(tags, ensure_ascii=False)
    else:
        tags_text = "[]"
    return "\n".join(
        (
            str(doc.get("title") or ""),
            str(doc.get("summary") or ""),
            str(doc.get("body") or ""),
            tags_text,
        )
    )


def canonical_text_hash(source_text: str) -> str:
    return "sha256:" + hashlib.sha256(source_text.encode("utf-8")).hexdigest()


def markdown_files(root: Path) -> list[Path]:
    notes_dir = root / "notes"
    packs_dir = root / "context-packs"
    candidates: list[Path] = []
    if notes_dir.exists():
        candidates.extend(notes_dir.glob("**/*.md"))
    if packs_dir.exists():
        candidates.extend(packs_dir.glob("*.md"))
    return sorted(path for path in candidates if path.is_file())


def note_markdown_files(root: Path) -> list[Path]:
    notes_dir = root / "notes"
    if not notes_dir.exists():
        return []
    return sorted(path for path in notes_dir.glob("**/*.md") if path.is_file())


def open_question_files(root: Path) -> list[Path]:
    base = root / "open-questions"
    if not base.exists():
        return []
    return sorted(path for path in base.glob("**/*.md") if path.is_file() and path.name != "index.md")


def v3_note_issues(root: Path, path: Path, fm: dict[str, object], *, catalog=None) -> list[str]:
    rel = path.relative_to(root).as_posix()
    issues: list[str] = []
    schema_version = fm.get("schema_version", 1)
    if type(schema_version) is not int or schema_version not in {1, 2, 3}:
        issues.append(f"unsupported schema_version: {rel}")
    elif schema_version in {2, 3}:
        from references import validate_note_schema
        try:
            validate_note_schema(fm)
        except ValueError as exc:
            issues.append(f"{exc}: {rel}")
    for key in ["id", "title", "lifecycle_stage", "perspective", "status", "source_type"]:
        if key not in fm:
            issues.append(f"missing {key}: {rel}")
    lifecycle_stage = str(fm.get("lifecycle_stage", ""))
    perspective = str(fm.get("perspective", ""))
    current_leaves = (catalog or perspective_catalog(root)).leaves
    status = str(fm.get("status", ""))
    source_type = str(fm.get("source_type", ""))
    if lifecycle_stage and lifecycle_stage not in LIFECYCLE_PATH_SEGMENTS:
        issues.append(f"invalid lifecycle_stage {lifecycle_stage}: {rel}")
    if perspective and perspective not in current_leaves | V3_LEAF_PERSPECTIVES | LEAF_PERSPECTIVES:
        issues.append(f"invalid perspective {perspective}: {rel}")
    if lifecycle_stage and perspective and perspective in current_leaves | V3_LEAF_PERSPECTIVES:
        expected_segment = lifecycle_to_path_segment(lifecycle_stage)
        if not perspective.startswith(f"{expected_segment}/"):
            issues.append(f"lifecycle/perspective mismatch: {rel}")
        if rel.startswith("notes/") and path.parent.relative_to(root).as_posix() != f"notes/{perspective}":
            issues.append(f"perspective/path mismatch: {rel}")
    if status and status not in DEFAULT_STATUSES:
        issues.append(f"invalid status {status}: {rel}")
    if source_type and source_type not in SOURCE_TYPES:
        issues.append(f"invalid source_type {source_type}: {rel}")
    if "truth_level" in fm:
        issues.append(f"forbidden truth_level: {rel}")
    if status == "implemented" and not has_frontmatter_list(fm, "evidence"):
        issues.append(f"missing evidence for implemented note: {rel}")
    return issues


def strip_non_retrieval_sections(body: str) -> str:
    lines = body.splitlines()
    kept: list[str] = []
    skip = False
    for line in lines:
        if re.match(r"^##\s+(Version History|Accepted Open Questions|Open Questions|Superseded Theory)\s*$", line, flags=re.IGNORECASE):
            skip = True
            continue
        if skip and line.startswith("## "):
            skip = False
        if not skip:
            kept.append(line)
    return "\n".join(kept).strip()


def _ensure_embedding_cache_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_embedding_cache (
          text_hash TEXT NOT NULL,
          embedding_model TEXT NOT NULL,
          dimensions INTEGER NOT NULL,
          vector BLOB NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (text_hash, embedding_model, dimensions)
        )
        """
    )


def build_sqlite_index(
    root: Path,
    docs: list[dict[str, object]],
    *,
    profile: dict[str, object] | None = None,
) -> dict[str, object]:
    resolved = profile or resolve_index_profile(root)
    fts_tokenizer = str(resolved["fts_tokenizer"])
    if fts_tokenizer not in ALLOWED_FTS_TOKENIZERS:
        raise ValueError(f"Unsupported FTS5 tokenizer: {fts_tokenizer}")
    indexes_dir = root / "indexes"
    indexes_dir.mkdir(parents=True, exist_ok=True)
    db_path = indexes_dir / "knowledge.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            f"""
            DROP TABLE IF EXISTS knowledge_note_fts;
            DROP TABLE IF EXISTS knowledge_note_relation;
            DROP TABLE IF EXISTS knowledge_note;
            CREATE TABLE IF NOT EXISTS knowledge_meta (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            );
            CREATE TABLE knowledge_note (
              rowid INTEGER PRIMARY KEY,
              id TEXT NOT NULL UNIQUE,
              path TEXT NOT NULL UNIQUE,
              title TEXT NOT NULL,
              lifecycle_stage TEXT NOT NULL,
              perspective TEXT NOT NULL,
              status TEXT NOT NULL,
              source_type TEXT NOT NULL,
              updated_at TEXT,
              summary TEXT,
              tags TEXT,
              body TEXT NOT NULL
            );
            CREATE TABLE knowledge_note_relation (
              note_id TEXT NOT NULL,
              related_note_id TEXT NOT NULL,
              relation_type TEXT NOT NULL,
              PRIMARY KEY (note_id, related_note_id, relation_type),
              FOREIGN KEY (note_id) REFERENCES knowledge_note(id) ON DELETE CASCADE
            );
            CREATE VIRTUAL TABLE knowledge_note_fts USING fts5(
              title,
              summary,
              body,
              tags,
              content='knowledge_note',
              content_rowid='rowid',
              tokenize='{fts_tokenizer}'
            );
            """
        )
        _ensure_embedding_cache_table(conn)
        note_count = 0
        for doc in docs:
            if not doc.get("sqlite_include"):
                continue
            note_count += 1
            tags_json = json.dumps(doc.get("tags", []), ensure_ascii=False)
            cursor = conn.execute(
                """
                INSERT INTO knowledge_note(id, path, title, lifecycle_stage, perspective, status, source_type, updated_at, summary, tags, body)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc["id"],
                    doc["path"],
                    doc["title"],
                    doc.get("lifecycle_stage", ""),
                    doc.get("perspective", ""),
                    doc.get("status", ""),
                    doc.get("source_type", ""),
                    doc.get("updated_at", ""),
                    doc.get("summary", ""),
                    tags_json,
                    doc.get("body", ""),
                ),
            )
            conn.execute(
                "INSERT INTO knowledge_note_fts(rowid, title, summary, body, tags) VALUES (?, ?, ?, ?, ?)",
                (cursor.lastrowid, doc["title"], doc.get("summary", ""), doc.get("body", ""), tags_json),
            )
        meta_rows = {
            "language": str(resolved["language"]),
            "profile": str(resolved["profile"]),
            "embedding_model": str(resolved["embedding_model"]),
            "embedding_model_version": str(resolved["embedding_model_version"]),
            "dimensions": str(int(resolved["dimensions"])),
            "fts_tokenizer": fts_tokenizer,
            "index_schema": VECTOR_INDEX_SCHEMA,
            "chunking": VECTOR_CHUNKING,
            "generated_at": now_ts(),
            "note_count": str(note_count),
        }
        conn.execute("DELETE FROM knowledge_meta")
        conn.executemany(
            "INSERT INTO knowledge_meta(key, value) VALUES (?, ?)",
            sorted(meta_rows.items()),
        )
        conn.commit()
        return meta_rows
    finally:
        conn.close()


def _write_vector_status(indexes: Path, status: dict[str, object]) -> dict[str, object]:
    (indexes / VECTOR_INDEX_STATUS_FILE).write_text(
        json.dumps(status, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return status


def build_vector_index_status(
    root: Path,
    chunks: list[dict[str, object]],
    project: str,
    *,
    install_missing: bool = True,
    profile: dict[str, object] | None = None,
) -> dict[str, object]:
    resolved = profile or resolve_index_profile(root)
    model_name = str(resolved["embedding_model"])
    dims = int(resolved["dimensions"])
    vector_meta = expected_vector_metadata(root, language=str(resolved["language"]))
    indexes = root / "indexes"
    indexes.mkdir(parents=True, exist_ok=True)
    artifact_path = indexes / VECTOR_INDEX_ARTIFACT_FILE
    db_path = indexes / "knowledge.sqlite"
    base_status = {
        "generated_at": now_ts(),
        "project": project,
        "artifact": VECTOR_INDEX_ARTIFACT_FILE,
        "chunks_considered": len(chunks),
        "backend": "sqlite-vec",
    }

    if not install_missing:
        status = {
            **base_status,
            "status": "unavailable",
            "chunks_indexed": 0,
            "chunks_cached": 0,
            "chunks_embedded": 0,
            "reason": "sqlite-vec install disabled",
            "fallback": "sqlite_fts",
            **vector_meta,
        }
        artifact_path.write_text("", encoding="utf-8")
        return _write_vector_status(indexes, status)

    conn = sqlite3.connect(db_path)
    try:
        sqlite_vec, error = load_sqlite_vec(conn)
        if sqlite_vec is None:
            status = {
                **base_status,
                "status": "unavailable",
                "chunks_indexed": 0,
                "chunks_cached": 0,
                "chunks_embedded": 0,
                "reason": error or "sqlite-vec unavailable",
                "fallback": "sqlite_fts",
                **vector_meta,
            }
            artifact_path.write_text("", encoding="utf-8")
            return _write_vector_status(indexes, status)

        _ensure_embedding_cache_table(conn)
        prepared: list[dict[str, object]] = []
        for chunk in chunks:
            if "source_text" in chunk and isinstance(chunk["source_text"], str):
                source_text = chunk["source_text"]
            else:
                note = conn.execute(
                    "SELECT title, summary, body, tags FROM knowledge_note WHERE id = ?",
                    [chunk["document_id"]],
                ).fetchone()
                if note is None:
                    source_text = ""
                else:
                    source_text = canonical_embedding_text(
                        {
                            "title": note[0],
                            "summary": note[1],
                            "body": note[2],
                            "tags": note[3],
                        }
                    )
            text_hash = str(chunk.get("text_hash") or canonical_text_hash(source_text))
            prepared.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "document_id": chunk["document_id"],
                    "path": chunk["path"],
                    "source_text": source_text,
                    "text_hash": text_hash,
                }
            )

        expected_blob_len = dims * 4
        cached_blobs: dict[str, bytes] = {}
        unique_hashes = sorted({str(item["text_hash"]) for item in prepared})
        if unique_hashes:
            placeholders = ",".join("?" for _ in unique_hashes)
            for row_hash, blob in conn.execute(
                f"""
                SELECT text_hash, vector
                FROM knowledge_embedding_cache
                WHERE embedding_model = ? AND dimensions = ? AND text_hash IN ({placeholders})
                """,
                [model_name, dims, *unique_hashes],
            ):
                if isinstance(blob, (bytes, bytearray)) and len(blob) == expected_blob_len:
                    cached_blobs[str(row_hash)] = bytes(blob)

        unique_misses: list[tuple[str, str]] = []
        seen_misses: set[str] = set()
        chunks_cached = 0
        chunks_embedded = 0
        for item in prepared:
            th = str(item["text_hash"])
            if th in cached_blobs:
                chunks_cached += 1
            else:
                chunks_embedded += 1
                if th not in seen_misses:
                    seen_misses.add(th)
                    unique_misses.append((th, str(item["source_text"])))

        if unique_misses:
            model, model_error = embedding_backend_status(model_name)
            if model is None:
                conn.execute("DROP TABLE IF EXISTS knowledge_chunk_vec")
                conn.commit()
                status = {
                    **base_status,
                    "status": "unavailable",
                    "chunks_indexed": 0,
                    "chunks_cached": 0,
                    "chunks_embedded": 0,
                    "reason": model_error or f"FastEmbed model '{model_name}' unavailable",
                    "fallback": "sqlite_fts",
                    **vector_meta,
                }
                artifact_path.write_text("", encoding="utf-8")
                return _write_vector_status(indexes, status)
            try:
                miss_texts = [text for _, text in unique_misses]
                raw_vectors = list(model.passage_embed(miss_texts))
                if len(raw_vectors) != len(unique_misses):
                    raise RuntimeError(
                        f"FastEmbed returned {len(raw_vectors)} vectors for {len(unique_misses)} passages"
                    )
                ts = now_ts()
                cache_inserts: list[tuple[str, str, int, bytes, str]] = []
                for (th, _), raw_vec in zip(unique_misses, raw_vectors):
                    vec = [float(value) for value in raw_vec]
                    if len(vec) != dims:
                        raise RuntimeError(
                            f"FastEmbed model dimension mismatch: expected {dims}, got {len(vec)}"
                        )
                    blob = bytes(sqlite_vec.serialize_float32(vec))
                    cached_blobs[th] = blob
                    cache_inserts.append((th, model_name, dims, blob, ts))
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO knowledge_embedding_cache(
                      text_hash, embedding_model, dimensions, vector, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    cache_inserts,
                )
            except Exception as exc:
                conn.execute("DROP TABLE IF EXISTS knowledge_chunk_vec")
                conn.commit()
                status = {
                    **base_status,
                    "status": "unavailable",
                    "chunks_indexed": 0,
                    "chunks_cached": 0,
                    "chunks_embedded": 0,
                    "reason": f"FastEmbed embedding failed for '{model_name}': {exc}",
                    "fallback": "sqlite_fts",
                    **vector_meta,
                }
                artifact_path.write_text("", encoding="utf-8")
                return _write_vector_status(indexes, status)

        # Prune stale cache entries so the cache tracks only active chunks for the active model/dims.
        if unique_hashes:
            placeholders = ",".join("?" for _ in unique_hashes)
            conn.execute(
                f"""
                DELETE FROM knowledge_embedding_cache
                WHERE embedding_model != ? OR dimensions != ? OR text_hash NOT IN ({placeholders})
                """,
                [model_name, dims, *unique_hashes],
            )
        else:
            conn.execute("DELETE FROM knowledge_embedding_cache")

        conn.execute("DROP TABLE IF EXISTS knowledge_chunk_vec")
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE knowledge_chunk_vec USING vec0(
              chunk_id TEXT,
              document_id TEXT,
              path TEXT,
              embedding FLOAT[{dims}]
            )
            """
        )
        rows: list[dict[str, object]] = []
        for item in prepared:
            blob = cached_blobs[str(item["text_hash"])]
            conn.execute(
                "INSERT INTO knowledge_chunk_vec(chunk_id, document_id, path, embedding) VALUES (?, ?, ?, ?)",
                (
                    item["chunk_id"],
                    item["document_id"],
                    item["path"],
                    blob,
                ),
            )
            rows.append(
                {
                    "chunk_id": item["chunk_id"],
                    "document_id": item["document_id"],
                    "path": item["path"],
                    "text_hash": item["text_hash"],
                    "backend": "sqlite-vec",
                    "dimensions": dims,
                    "embedding_model": model_name,
                }
            )
        conn.commit()
        artifact_path.write_text(
            "\n".join(json.dumps(item, ensure_ascii=False) for item in rows) + ("\n" if rows else ""),
            encoding="utf-8",
        )
        vec_version = conn.execute("SELECT vec_version()").fetchone()[0]
        status = {
            **base_status,
            "status": "rebuilt",
            "chunks_indexed": len(rows),
            "chunks_cached": chunks_cached,
            "chunks_embedded": chunks_embedded,
            "extension": "sqlite-vec",
            "extension_version": vec_version,
            "table": "knowledge_chunk_vec",
            **vector_meta,
        }
        return _write_vector_status(indexes, status)
    finally:
        conn.close()


def inspect_index_freshness(
    root: Path,
    *,
    config_root: str | Path | None = None,
) -> dict[str, object]:
    """Strictly stdlib-only (+ core/yaml/jsonschema) index freshness & metadata check.

    Never imports fastembed or sqlite_vec so orch.py / repository_preflight.py can call it
    directly in a pyyaml+jsonschema-only environment.
    """
    root = Path(root).resolve()
    profile = resolve_index_profile(root, config_root=config_root)
    configured = {
        "language": str(profile["language"]),
        "profile": str(profile["profile"]),
        "embedding_model": str(profile["embedding_model"]),
        "dimensions": int(profile["dimensions"]),
        "fts_tokenizer": str(profile["fts_tokenizer"]),
        "index_schema": VECTOR_INDEX_SCHEMA,
        "chunking": VECTOR_CHUNKING,
    }

    current_notes: dict[str, str] = {}
    for path in note_markdown_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        current_notes[rel] = "sha256:" + hashlib.sha256(raw).hexdigest()
    note_count = len(current_notes)

    indexes_dir = root / "indexes"
    db_path = indexes_dir / "knowledge.sqlite"
    manifest_path = indexes_dir / "embedding-manifest.json"
    vector_status_path = indexes_dir / VECTOR_INDEX_STATUS_FILE

    sqlite_present = db_path.is_file()
    manifest_present = manifest_path.is_file()
    vector_status_present = vector_status_path.is_file()

    built_meta: dict[str, str] = {}
    sqlite_note_paths: set[str] | None = None
    sqlite_error: str | None = None
    if sqlite_present:
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "knowledge_meta" in tables:
                built_meta = {
                    str(k): str(v)
                    for k, v in conn.execute("SELECT key, value FROM knowledge_meta")
                }
            if "knowledge_note" in tables:
                sqlite_note_paths = {
                    str(row[0])
                    for row in conn.execute("SELECT path FROM knowledge_note")
                }
        except sqlite3.Error as exc:
            sqlite_error = str(exc)
        finally:
            if conn is not None:
                conn.close()

    manifest_data: dict[str, object] | None = None
    manifest_error: str | None = None
    if manifest_present:
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest_data = loaded
            else:
                manifest_error = "invalid embedding-manifest.json"
        except (OSError, json.JSONDecodeError):
            manifest_error = "invalid embedding-manifest.json"

    vector_status_data: dict[str, object] | None = None
    vector_status_error: str | None = None
    if vector_status_present:
        try:
            loaded = json.loads(vector_status_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                vector_status_data = loaded
            else:
                vector_status_error = "invalid vector-index-status.json"
        except (OSError, json.JSONDecodeError):
            vector_status_error = "invalid vector-index-status.json"

    built_dimensions: int | None = None
    raw_dims = built_meta.get("dimensions")
    if raw_dims is not None:
        try:
            built_dimensions = int(raw_dims)
        except ValueError:
            built_dimensions = None
    elif isinstance(manifest_data, dict) and isinstance(manifest_data.get("dimensions"), int):
        built_dimensions = int(manifest_data["dimensions"])

    built = {
        "sqlite_present": sqlite_present,
        "manifest_present": manifest_present,
        "vector_status_present": vector_status_present,
        "language": built_meta.get("language") or (str(manifest_data["language"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("language"), str) else None),
        "embedding_model": built_meta.get("embedding_model") or (str(manifest_data["embedding_model"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("embedding_model"), str) else None),
        "dimensions": built_dimensions,
        "fts_tokenizer": built_meta.get("fts_tokenizer") or (str(manifest_data["fts_tokenizer"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("fts_tokenizer"), str) else None),
        "index_schema": built_meta.get("index_schema") or (str(manifest_data["index_schema"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("index_schema"), str) else None),
        "chunking": built_meta.get("chunking") or (str(manifest_data["chunking"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("chunking"), str) else None),
        "vector_status": str(vector_status_data.get("status")) if isinstance(vector_status_data, dict) and isinstance(vector_status_data.get("status"), str) else None,
        "generated_at": built_meta.get("generated_at") or (str(manifest_data["generated_at"]) if isinstance(manifest_data, dict) and isinstance(manifest_data.get("generated_at"), str) else None),
    }

    stale_reasons: list[str] = []
    added_notes: list[str] = []
    modified_notes: list[str] = []
    deleted_notes: list[str] = []

    if not sqlite_present:
        stale_reasons.append("missing knowledge.sqlite")
        added_notes = sorted(current_notes)
        return {
            "index_status": "missing",
            "needs_rebuild": note_count > 0,
            "stale_reason": "; ".join(stale_reasons),
            "stale_reasons": stale_reasons,
            "note_count": note_count,
            "added_notes": added_notes,
            "modified_notes": modified_notes,
            "deleted_notes": deleted_notes,
            "configured": configured,
            "built": built,
        }

    if sqlite_error:
        stale_reasons.append(f"unreadable knowledge.sqlite: {sqlite_error}")
    elif not built_meta:
        stale_reasons.append("missing knowledge_meta metadata")
    else:
        for key in ("language", "embedding_model", "dimensions", "fts_tokenizer", "index_schema", "chunking"):
            if built[key] != configured[key]:
                stale_reasons.append(
                    f"{key} mismatch (built={built[key]}, configured={configured[key]})"
                )

    if not manifest_present:
        stale_reasons.append("missing embedding-manifest.json")
    elif manifest_error:
        stale_reasons.append(manifest_error)
    elif manifest_data is not None:
        manifest_notes: dict[str, str | None] = {}
        if isinstance(manifest_data.get("notes"), list):
            for entry in manifest_data["notes"]:
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    c_hash = entry.get("content_hash")
                    manifest_notes[entry["path"]] = str(c_hash) if isinstance(c_hash, str) else None
        elif isinstance(manifest_data.get("documents"), list):
            for entry in manifest_data["documents"]:
                if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                    manifest_notes[entry["path"]] = None
            if sqlite_note_paths is not None:
                for p in sqlite_note_paths:
                    manifest_notes.setdefault(p, None)

        added_notes = sorted(set(current_notes) - set(manifest_notes))
        deleted_notes = sorted(set(manifest_notes) - set(current_notes))
        manifest_mtime = manifest_path.stat().st_mtime
        for rel in sorted(set(current_notes) & set(manifest_notes)):
            recorded_hash = manifest_notes[rel]
            if recorded_hash is not None:
                if recorded_hash != current_notes[rel]:
                    modified_notes.append(rel)
            else:
                try:
                    if (root / rel).stat().st_mtime > manifest_mtime:
                        modified_notes.append(rel)
                except OSError:
                    modified_notes.append(rel)
        if added_notes:
            stale_reasons.append(f"added notes ({len(added_notes)})")
        if modified_notes:
            stale_reasons.append(f"modified notes ({len(modified_notes)})")
        if deleted_notes:
            stale_reasons.append(f"deleted notes ({len(deleted_notes)})")

    if note_count > 0:
        if not vector_status_present:
            stale_reasons.append("missing vector-index-status.json")
        elif vector_status_error:
            stale_reasons.append(vector_status_error)
        elif vector_status_data is not None:
            v_state = vector_status_data.get("status")
            if v_state not in {"rebuilt", "unavailable", "failed"}:
                stale_reasons.append("invalid vector-index-status.json status")
            elif v_state == "rebuilt":
                for key in ("embedding_model", "dimensions", "index_schema", "chunking"):
                    if vector_status_data.get(key) != configured[key]:
                        stale_reasons.append(
                            f"vector {key} mismatch (built={vector_status_data.get(key)}, configured={configured[key]})"
                        )

    is_stale = bool(stale_reasons)
    return {
        "index_status": "stale" if is_stale else "fresh",
        "needs_rebuild": is_stale and (note_count > 0 or bool(deleted_notes)),
        "stale_reason": "; ".join(stale_reasons) if stale_reasons else None,
        "stale_reasons": stale_reasons,
        "note_count": note_count,
        "added_notes": added_notes,
        "modified_notes": modified_notes,
        "deleted_notes": deleted_notes,
        "configured": configured,
        "built": built,
    }


def rebuild_indexes(root: Path, project: str) -> dict[str, object]:
    perspective_catalog(root)  # Validate bound authority, never filter discovered records.
    config = project_config(root)
    profile = resolve_index_profile(root)
    indexes = root / "indexes"
    indexes.mkdir(parents=True, exist_ok=True)
    docs: list[dict[str, object]] = []
    registry_chunks: list[dict[str, object]] = []
    vector_chunks: list[dict[str, object]] = []
    manifest: dict[str, object] = {
        "generated_at": now_ts(),
        "project": project,
        "language": profile["language"],
        "embedding_model": profile["embedding_model"],
        "dimensions": int(profile["dimensions"]),
        "fts_tokenizer": profile["fts_tokenizer"],
        "index_schema": VECTOR_INDEX_SCHEMA,
        "chunking": VECTOR_CHUNKING,
        "notes": [],
        "documents": [],
    }
    for path in markdown_files(root):
        rel = path.relative_to(root).as_posix()
        raw_bytes = path.read_bytes()
        fm, body = parse_front_matter(raw_bytes.decode("utf-8"))
        if not fm:
            continue
        status = str(fm.get("status", "draft"))
        sensitivity = str(fm.get("sensitivity", "normal"))
        sqlite_include = rel.startswith("notes/")
        embedding_cfg = fm.get("embedding")
        embedding_flag = True
        if isinstance(embedding_cfg, dict) and isinstance(embedding_cfg.get("include"), bool):
            embedding_flag = embedding_cfg["include"]
        # Discovery is authority-neutral: lifecycle status is evaluated only after
        # retrieval, while sensitivity, embedding.include, and note scope bound vector indexing.
        include = sqlite_include and (sensitivity not in config["exclude_sensitivity"]) and embedding_flag
        stripped_body = strip_non_retrieval_sections(body)
        doc = {
            "id": fm.get("id", rel),
            "schema_version": fm.get("schema_version", 1),
            "path": rel,
            "title": fm.get("title", path.stem),
            "lifecycle_stage": fm.get("lifecycle_stage", ""),
            "perspective": fm.get("perspective", ""),
            "status": status,
            "source_type": fm.get("source_type", ""),
            "summary": fm.get("summary", ""),
            "sensitivity": sensitivity,
            "include": include,
            "updated_at": fm.get("updated_at", ""),
            "tags": fm.get("tags", []),
            "evidence": fm.get("evidence", []),
            "body": stripped_body,
            "sqlite_include": sqlite_include,
        }
        docs.append(doc)
        source_text = canonical_embedding_text(doc)
        text_hash = canonical_text_hash(source_text)
        content_hash = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        if sqlite_include:
            manifest["notes"].append(  # type: ignore[union-attr]
                {
                    "id": doc["id"],
                    "path": rel,
                    "content_hash": content_hash,
                    "text_hash": text_hash,
                    "vector_include": include,
                }
            )
        if include:
            chunk_entry = {
                "chunk_id": f"{doc['id']}#body",
                "document_id": doc["id"],
                "path": rel,
                "heading": "Body",
                "text_hash": text_hash,
                "tags": fm.get("tags", []),
            }
            registry_chunks.append(chunk_entry)
            vector_chunks.append({**chunk_entry, "source_text": source_text})
            manifest["documents"].append(  # type: ignore[union-attr]
                {"id": doc["id"], "path": rel, "text_hash": text_hash}
            )

    for retired_name in RETIRED_INDEX_FILES:
        retired_path = indexes / retired_name
        if retired_path.exists() and not retired_path.is_symlink():
            retired_path.unlink()

    (indexes / "chunk-registry.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in registry_chunks)
        + ("\n" if registry_chunks else ""),
        encoding="utf-8",
    )
    (indexes / "embedding-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    build_sqlite_index(root, docs, profile=profile)
    vector_status = build_vector_index_status(root, vector_chunks, project)
    open_questions = build_open_question_index(root, project)
    index_status = {
        "index_status": {
            "chunk_registry": "rebuilt",
            "sqlite_fts": "rebuilt",
            "vector_index": vector_status["status"],
            "open_question_registry": "rebuilt",
            "blockers": [],
        },
        "counts": {
            "documents": len(docs),
            "notes": len(manifest["notes"]),  # type: ignore[arg-type]
            "chunks": len(registry_chunks),
            "open_questions": len(open_questions),
        },
        "language_profile": profile,
        "vector_status": vector_status,
    }
    return index_status


def cmd_index(args: argparse.Namespace) -> None:
    slug, root = resolve_project_and_dir(args)
    print(json.dumps(rebuild_indexes(root, slug), ensure_ascii=False))


def build_open_question_index(root: Path, project: str) -> list[dict[str, object]]:
    perspective_catalog(root)
    indexes = root / "indexes"
    indexes.mkdir(parents=True, exist_ok=True)
    open_questions = root / "open-questions"
    open_questions.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    by_perspective: dict[str, list[dict[str, object]]] = {}
    for path in open_question_files(root):
        fm, _ = read_front_matter(path)
        if not fm:
            continue
        rel = path.relative_to(root).as_posix()
        status = str(fm.get("status", "open"))
        row = {
            "id": fm.get("id", rel),
            "title": fm.get("title", path.stem),
            "path": rel,
            "perspective": fm.get("perspective", ""),
            "status": status,
            "trigger_terms": fm.get("trigger_terms", []),
            "updated_at": fm.get("updated_at", ""),
            "resolved_by_note_id": fm.get("resolved_by_note_id", ""),
        }
        rows.append(row)
        by_perspective.setdefault(str(row["perspective"]), []).append(row)
    (indexes / "open-question-registry.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in rows) + ("\n" if rows else ""),
        encoding="utf-8",
    )
    index_lines = ["# Open Questions", "", "Generated from standalone open-question notes.", ""]
    for row in rows:
        index_lines.append(f"- [{row['status']}] {row['id']} - {row['title']} ({row['path']})")
    (open_questions / "index.md").write_text("\n".join(index_lines).rstrip() + "\n", encoding="utf-8")
    for perspective, items in by_perspective.items():
        if not perspective:
            continue
        perspective_dir = open_questions / perspective
        perspective_dir.mkdir(parents=True, exist_ok=True)
        lines = [f"# {perspective} Open Questions", "", "Generated from standalone open-question notes.", ""]
        for row in items:
            lines.append(f"- [{row['status']}] {row['id']} - {row['title']} ({row['path']})")
        (perspective_dir / "index.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    for summary in open_questions.glob("**/index.md"):
        if summary.parent == open_questions:
            continue
        relative = summary.parent.relative_to(open_questions).as_posix()
        if relative not in by_perspective and not summary.is_symlink():
            summary.unlink()
    return rows


def cmd_index_open_questions(args: argparse.Namespace) -> None:
    slug, root = resolve_project_and_dir(args)
    rows = build_open_question_index(root, slug)
    print(f"indexed {len(rows)} open questions")
