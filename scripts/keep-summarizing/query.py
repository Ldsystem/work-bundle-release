import unicodedata

from core import *
from indexes import (
    EMBEDDING_MODEL,
    VECTOR_DIMENSIONS,
    cmd_index,
    expected_vector_metadata,
    inspect_index_freshness,
    load_sqlite_vec,
    local_text_vector,
    resolve_index_profile,
)


RRF_K = 60
MAX_VECTOR_DISTANCE = 1.0


def clean_query_terms(query: str) -> list[str]:
    text = query or ""
    chars: list[str] = []
    n = len(text)
    for idx, ch in enumerate(text):
        cat = unicodedata.category(ch)
        if ch.isspace() or cat.startswith("Z"):
            chars.append(" ")
        elif ch in {"_", "-", "."}:
            prev_ok = idx > 0 and text[idx - 1].isalnum()
            next_ok = idx + 1 < n and text[idx + 1].isalnum()
            chars.append(ch if (prev_ok and next_ok) else " ")
        elif cat.startswith(("P", "S", "C")):
            chars.append(" ")
        else:
            chars.append(ch)
    seen: set[str] = set()
    terms: list[str] = []
    for token in "".join(chars).split():
        if any(c.isalnum() for c in token) and token not in seen:
            seen.add(token)
            terms.append(token)
    return terms


def fts_literal_query(query: str) -> str:
    terms = clean_query_terms(query)
    if not terms:
        return ""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def query_anchors(query: str) -> list[str]:
    seen: set[str] = set()
    anchors: list[str] = []
    for term in clean_query_terms(query):
        anchor = term.lower()
        if anchor and anchor not in seen:
            seen.add(anchor)
            anchors.append(anchor)
    return anchors


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _trigram_like_fallback(
    conn: sqlite3.Connection,
    short_terms: list[str],
    limit: int,
) -> list[sqlite3.Row | dict[str, object]]:
    if not short_terms:
        return []
    score_exprs: list[str] = []
    where_clauses: list[str] = []
    score_params: list[object] = []
    where_params: list[object] = []
    for term in short_terms:
        pattern = f"%{_escape_like(term.lower())}%"
        score_exprs.append(
            "(CASE WHEN lower(n.title) LIKE ? ESCAPE '\\' THEN -3.0 ELSE 0.0 END"
            " + CASE WHEN lower(n.summary) LIKE ? ESCAPE '\\' THEN -2.0 ELSE 0.0 END"
            " + CASE WHEN lower(n.tags) LIKE ? ESCAPE '\\' THEN -1.5 ELSE 0.0 END"
            " + CASE WHEN lower(n.body) LIKE ? ESCAPE '\\' THEN -1.0 ELSE 0.0 END)"
        )
        score_params.extend([pattern, pattern, pattern, pattern])
        where_clauses.append(
            "(lower(n.title) LIKE ? ESCAPE '\\'"
            " OR lower(n.summary) LIKE ? ESCAPE '\\'"
            " OR lower(n.body) LIKE ? ESCAPE '\\'"
            " OR lower(n.tags) LIKE ? ESCAPE '\\')"
        )
        where_params.extend([pattern, pattern, pattern, pattern])
    sql = f"""
        SELECT n.*, ({' + '.join(score_exprs)}) AS rank
        FROM knowledge_note n
        WHERE {' OR '.join(where_clauses)}
        ORDER BY rank ASC, n.id ASC
        LIMIT ?
    """
    return list(conn.execute(sql, [*score_params, *where_params, limit]))


def _merge_lexical_rows(
    fts_rows: list[sqlite3.Row | dict[str, object]],
    like_rows: list[sqlite3.Row | dict[str, object]],
    limit: int,
) -> list[dict[str, object]]:
    if not like_rows:
        return [dict(row) for row in fts_rows[:limit]]
    if not fts_rows:
        return [dict(row) for row in like_rows[:limit]]
    merged: dict[str, dict[str, object]] = {}
    order: list[str] = []
    for row in fts_rows:
        record = dict(row)
        cid = str(record.get("id") or "")
        if cid and cid not in merged:
            merged[cid] = record
            order.append(cid)
    for row in like_rows:
        record = dict(row)
        cid = str(record.get("id") or "")
        if cid and cid not in merged:
            merged[cid] = record
            order.append(cid)
    return [merged[cid] for cid in order[:limit]]


def vector_index_status(root: Path) -> dict[str, object]:
    path = root / "indexes" / VECTOR_INDEX_STATUS_FILE
    if not path.exists():
        return {"status": "unavailable", "reason": "missing vector index status", "fallback": "sqlite_fts"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"status": "failed", "reason": "invalid vector index status", "fallback": "sqlite_fts"}


def vector_compatibility(status: dict[str, object], root: Path | None = None) -> tuple[str, str | None]:
    state = str(status.get("status", "unavailable"))
    if state != "rebuilt":
        return state if state in {"unavailable", "failed"} else "unavailable", str(
            status.get("reason") or "vector index is not rebuilt"
        )
    expected = expected_vector_metadata(root)
    mismatches = [
        key
        for key in (
            "embedding_model",
            "embedding_model_version",
            "embedding_package",
            "dimensions",
            "chunking",
            "index_schema",
        )
        if status.get(key) != expected[key]
    ]
    if mismatches:
        return "failed", f"vector index requires rebuild: incompatible {', '.join(mismatches)}"
    return "rebuilt", None


def candidate_record(
    row: sqlite3.Row | dict[str, object],
    anchors: list[str],
    policy_hint: str | None,
    fusion_rank: int,
    *,
    from_fts: bool,
    from_vector: bool,
) -> dict[str, object]:
    result = dict(row)
    tags = result.get("tags", "[]")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except json.JSONDecodeError:
            tags = []
    return {
        "id": result.get("id", ""),
        "path": result.get("path", ""),
        "title": result.get("title", ""),
        "lifecycle_stage": result.get("lifecycle_stage", ""),
        "perspective": result.get("perspective", ""),
        "status": result.get("status", ""),
        "source_type": result.get("source_type", ""),
        "updated_at": result.get("updated_at", ""),
        "summary": result.get("summary", ""),
        "tags": tags if isinstance(tags, list) else [],
        "mechanical_sources": {
            "fts": from_fts,
            "vector": from_vector,
        },
        "mechanical_scores": {
            "fts_rank": result.get("rank") if from_fts else None,
            "vector_distance": result.get("vector_distance") if from_vector else None,
            "fusion_rank": fusion_rank,
        },
        "trace": {
            "query_anchors": anchors,
        },
        "policy_hint": policy_hint,
    }


def reciprocal_rank_fusion(
    fts_rows: list[sqlite3.Row | dict[str, object]],
    vector_rows: list[sqlite3.Row | dict[str, object]],
    limit: int,
) -> list[tuple[dict[str, object], bool, bool]]:
    merged: dict[str, dict[str, object]] = {}
    scores: dict[str, float] = {}
    best_rank: dict[str, int] = {}
    sources: dict[str, set[str]] = {}
    for source, rows in (("fts", fts_rows), ("vector", vector_rows)):
        for rank, row in enumerate(rows, start=1):
            record = dict(row)
            candidate_id = str(record.get("id") or record.get("document_id") or "")
            if not candidate_id:
                continue
            merged.setdefault(candidate_id, record)
            if source == "vector":
                merged[candidate_id]["vector_distance"] = record.get("vector_distance")
            elif merged[candidate_id].get("rank") is None:
                merged[candidate_id]["rank"] = record.get("rank")
            scores[candidate_id] = scores.get(candidate_id, 0.0) + 1.0 / (RRF_K + rank)
            best_rank[candidate_id] = min(best_rank.get(candidate_id, rank), rank)
            sources.setdefault(candidate_id, set()).add(source)
    ordered = sorted(merged, key=lambda item: (-scores[item], best_rank[item], item))[:limit]
    return [
        (merged[item], "fts" in sources[item], "vector" in sources[item])
        for item in ordered
    ]


def cmd_query(args: argparse.Namespace) -> None:
    root = project_dir(args.project, args)
    db_path = root / "indexes" / "knowledge.sqlite"
    if not db_path.exists():
        cmd_index(args)
    policy_hint = getattr(args, "target", None)
    if policy_hint and policy_hint not in RETRIEVAL_POLICY_HINTS:
        raise SystemExit(f"Unknown retrieval policy hint: {policy_hint}")
    freshness = inspect_index_freshness(root)
    profile = resolve_index_profile(root)
    built_tokenizer = str(freshness["built"].get("fts_tokenizer") or profile["fts_tokenizer"] or "unicode61")  # type: ignore[union-attr]
    cleaned_terms = clean_query_terms(args.query)
    anchors = query_anchors(args.query)
    sql = """
        SELECT n.*, bm25(knowledge_note_fts) AS rank
        FROM knowledge_note n
        JOIN knowledge_note_fts ON knowledge_note_fts.rowid = n.rowid
        WHERE knowledge_note_fts MATCH ?
        ORDER BY rank
        LIMIT ?
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        vector_status = vector_index_status(root)
        vector_state, vector_reason = vector_compatibility(vector_status, root)
        vector_rows: list[sqlite3.Row | dict[str, object]] = []
        if vector_state == "rebuilt":
            sqlite_vec, load_error = load_sqlite_vec(conn)
            if sqlite_vec is None:
                vector_state = "unavailable"
                vector_reason = load_error or "sqlite-vec unavailable"
            else:
                try:
                    model_name = str(profile["embedding_model"])
                    dims = int(profile["dimensions"])
                    if model_name == EMBEDDING_MODEL and dims == VECTOR_DIMENSIONS:
                        query_vector = local_text_vector(args.query, query=True)
                    else:
                        query_vector = local_text_vector(
                            args.query,
                            query=True,
                            model_name=model_name,
                            dimensions=dims,
                        )
                    vector_sql = """
                        SELECT n.*, v.distance AS vector_distance
                        FROM knowledge_chunk_vec v
                        JOIN knowledge_note n ON n.id = v.document_id
                        WHERE v.embedding MATCH ? AND k = ?
                        ORDER BY v.distance
                    """
                    vector_rows = [
                        row
                        for row in conn.execute(
                            vector_sql,
                            [sqlite_vec.serialize_float32(query_vector), max(args.limit * 4, 20)],
                        )
                        if float(dict(row).get("vector_distance", float("inf"))) <= MAX_VECTOR_DISTANCE
                    ]
                    vector_state = "queried"
                except (ImportError, OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
                    vector_state = "failed"
                    vector_reason = f"vector query failed: {exc}"
                    vector_rows = []
        lexical_limit = max(args.limit * 4, 20)
        fts_rows: list[sqlite3.Row | dict[str, object]] = []
        like_rows: list[sqlite3.Row | dict[str, object]] = []
        if not cleaned_terms:
            fts_state = "skipped"
        elif built_tokenizer == "trigram":
            long_terms = [term for term in cleaned_terms if len(term) >= 3]
            short_terms = [term for term in cleaned_terms if len(term) < 3]
            if long_terms:
                fts_match = " OR ".join('"' + term.replace('"', '""') + '"' for term in long_terms)
                fts_rows = list(conn.execute(sql, [fts_match, lexical_limit]))
            if short_terms:
                like_rows = _trigram_like_fallback(conn, short_terms, lexical_limit)
            fts_state = "queried"
        else:
            fts_match = fts_literal_query(args.query)
            if fts_match:
                fts_rows = list(conn.execute(sql, [fts_match, lexical_limit]))
                fts_state = "queried"
            else:
                fts_state = "skipped"
        lexical_rows = _merge_lexical_rows(fts_rows, like_rows, lexical_limit)
        reported_index_status = "fresh" if freshness["index_status"] == "fresh" else "stale"
        trace: dict[str, object] = {
            "policy_hint": policy_hint,
            "query_anchors": anchors,
            "knowledge_language": redacted_knowledge_language(root),
            "index_status": reported_index_status,
            "stale_reason": freshness["stale_reason"],
            "sources": {
                "fts": fts_state,
                "vector": vector_state,
            },
        }
        if vector_reason:
            trace["source_details"] = {"vector": {"reason": vector_reason}}
        print(
            json.dumps(
                {
                    "query_trace": trace
                },
                ensure_ascii=False,
            )
        )
        for fusion_rank, (row, from_fts, from_vector) in enumerate(
            reciprocal_rank_fusion(lexical_rows, vector_rows, args.limit), start=1
        ):
            print(
                json.dumps(
                    candidate_record(
                        row,
                        anchors,
                        policy_hint,
                        fusion_rank,
                        from_fts=from_fts,
                        from_vector=from_vector,
                    ),
                    ensure_ascii=False,
                )
            )
    finally:
        conn.close()
