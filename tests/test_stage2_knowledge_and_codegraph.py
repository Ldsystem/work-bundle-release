"""Stage 2 Task 2 behavioral regressions: language-keyed indexing, O(delta) cache,
FTS/CJK recall, stdlib freshness, note-contract-v3, dead-field retirement, and Batch A recovery.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
KS_SCRIPTS = REPO_ROOT / "scripts" / "keep-summarizing"
WB_SCRIPTS = REPO_ROOT / "scripts" / "work-bundle"

from test_knowledge_transactions import digest, note_request, snapshot, write_existing


@pytest.fixture
def ks_modules(monkeypatch):
    names = (
        "core",
        "indexes",
        "references",
        "doctor",
        "transactions",
        "notes",
        "questions",
        "project",
        "migration",
        "query",
        "dispatcher",
    )
    previous = {name: sys.modules.pop(name, None) for name in names}
    monkeypatch.syspath_prepend(str(KS_SCRIPTS))
    try:
        loaded = {name: importlib.import_module(name) for name in names}
        yield loaded
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if previous[name] is not None:
                sys.modules[name] = previous[name]


def _setup_workspace_with_language(tmp_path: Path, language: str) -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    control = workspace / ".work-bundle"
    control.mkdir(parents=True, exist_ok=True)
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-stage2-test", "slug": "stage2-test", "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.invalid/control-plane.git"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "work-bundle-main",
                "role": "source",
                "workspace_binding": {"type": "member", "name": "work-bundle-main"},
                "default_branch": "main",
                "materialization": {"required": True},
                "operation_policy": "inherit",
                "remote": {"canonical": "https://example.invalid/main.git", "aliases": []},
            }
        ],
        "knowledge": {"schema_version": 1, "language": language},
    }
    (control / "project.yaml").write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    knowledge = control / "knowledge"
    knowledge.mkdir(parents=True, exist_ok=True)
    return workspace, knowledge


class _CountingFakeEmbedder:
    """Deterministic local embedder double recording batch calls and vector dimensions."""

    def __init__(self, dims: int):
        self.dims = dims
        self.passage_batches: list[list[str]] = []
        self.query_batches: list[list[str]] = []

    def _vec(self, text: str) -> list[float]:
        digest_bytes = hashlib.sha256(text.encode("utf-8")).digest()
        base = [((digest_bytes[i % len(digest_bytes)] / 255.0) - 0.5) for i in range(self.dims)]
        norm = sum(v * v for v in base) ** 0.5 or 1.0
        return [v / norm for v in base]

    def passage_embed(self, texts: list[str]):
        batch = list(texts)
        self.passage_batches.append(batch)
        return [self._vec(t) for t in batch]

    def query_embed(self, texts: list[str]):
        batch = list(texts)
        self.query_batches.append(batch)
        return [self._vec(t) for t in batch]


# ---------------------------------------------------------------------------
# REQ-004 / DEC-001 / CON-004: Language-keyed profiles, dynamic vec0, offline FTS5 fallback
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "language,expected_profile,expected_model,expected_dims,expected_tokenizer",
    [
        ("en", "en", "BAAI/bge-small-en-v1.5", 384, "unicode61"),
        ("en-US", "en", "BAAI/bge-small-en-v1.5", 384, "unicode61"),
        ("zh", "zh", "BAAI/bge-small-zh-v1.5", 512, "trigram"),
        ("zh-CN", "zh", "BAAI/bge-small-zh-v1.5", 512, "trigram"),
        ("zh-Hans", "zh", "BAAI/bge-small-zh-v1.5", 512, "trigram"),
        ("ja", "ja-ko", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", 384, "trigram"),
        ("ko-KR", "ja-ko", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", 384, "trigram"),
        ("fr", "other", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", 384, "unicode61"),
        ("de-DE", "other", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", 384, "unicode61"),
    ],
)
def test_language_profiles_and_compatibility(
    ks_modules,
    language: str,
    expected_profile: str,
    expected_model: str,
    expected_dims: int,
    expected_tokenizer: str,
) -> None:
    kp = ks_modules["core"]._infrastructure.knowledge_policy_module()
    profile = kp.index_profile(language)
    assert profile["profile"] == expected_profile
    assert profile["embedding_model"] == expected_model
    assert profile["dimensions"] == expected_dims
    assert profile["fts_tokenizer"] == expected_tokenizer

    compat = kp.index_compatibility(language)
    assert compat["status"] == "compatible"
    assert compat["warning"] is None
    assert compat["embedding_model"] == expected_model
    assert compat["dimensions"] == expected_dims
    assert compat["fts_tokenizer"] == expected_tokenizer


def test_zh_512d_vec0_dynamic_sizing_knowledge_meta_and_relaxed_package_version(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexes = ks_modules["indexes"]
    query = ks_modules["query"]
    probe = indexes.sqlite_vec_availability_probe()
    if probe["status"] != "available":
        pytest.skip(str(probe["reason"]))

    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "zh-CN")
    req = note_request("ZhNote", status="current")
    req["record"]["title"] = "知识库缓存与索引策略"
    req["record"]["summary"] = "中文知识库使用512维向量与trigram分词。"
    req["record"]["tags"] = ["缓存", "索引"]
    req["body"] = "# 知识库缓存与索引策略\n\n采用增量缓存机制避免全量重算，支持短词猫和缓存检索。\n"
    write_existing(knowledge, req)

    fake_zh = _CountingFakeEmbedder(512)
    monkeypatch.setattr(indexes, "embedding_model", lambda model_name=indexes.EMBEDDING_MODEL: fake_zh)
    # Relaxed runtime package version check: non-0.8.0 version must NOT cause refusal
    monkeypatch.setattr(indexes, "version", lambda _pkg: "0.9.5")

    result = indexes.rebuild_indexes(knowledge, "stage2-test")
    vs = result["vector_status"]
    assert vs["status"] == "rebuilt"
    assert vs["embedding_model"] == "BAAI/bge-small-zh-v1.5"
    assert vs["dimensions"] == 512
    assert vs["fts_tokenizer"] == "trigram"
    assert vs["embedding_package_version"] == "0.9.5"
    assert vs["chunks_embedded"] == 1
    assert vs["chunks_cached"] == 0

    # Verify knowledge_meta persisted in knowledge.sqlite
    with sqlite3.connect(knowledge / "indexes/knowledge.sqlite") as conn:
        meta = dict(conn.execute("SELECT key, value FROM knowledge_meta").fetchall())
        fts_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='knowledge_note_fts'"
        ).fetchone()[0]
    assert meta["language"] == "zh-CN"
    assert meta["embedding_model"] == "BAAI/bge-small-zh-v1.5"
    assert meta["dimensions"] == "512"
    assert meta["fts_tokenizer"] == "trigram"
    assert meta["index_schema"] == indexes.VECTOR_INDEX_SCHEMA
    assert "tokenize='trigram'" in fts_sql

    # vector_compatibility accepts different embedding_package_version cleanly
    state, reason = query.vector_compatibility(
        {**vs, "embedding_package_version": "0.7.99"},
        knowledge,
    )
    assert state == "rebuilt" and reason is None


def test_offline_uncached_non_english_model_degrades_cleanly_to_fts5(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexes = ks_modules["indexes"]
    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "zh-CN")
    req = note_request("OfflineZh", status="current")
    req["record"]["title"] = "离线降级策略"
    req["body"] = "# 离线降级策略\n\n未缓存模型时自动降级到FTS5。\n"
    write_existing(knowledge, req)

    def fail_offline(model_name=indexes.EMBEDDING_MODEL):
        raise RuntimeError(f"HF_HUB_OFFLINE=1: model {model_name} not found in local cache")

    monkeypatch.setattr(indexes, "embedding_model", fail_offline)
    result = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert result["index_status"]["sqlite_fts"] == "rebuilt"
    assert result["vector_status"]["status"] == "unavailable"
    assert result["vector_status"]["fallback"] == "sqlite_fts"
    assert "BAAI/bge-small-zh-v1.5" in str(result["vector_status"]["reason"])

    # Freshness stays fresh (no infinite rebuild loop on offline unavailable vectors)
    freshness = indexes.inspect_index_freshness(knowledge)
    assert freshness["index_status"] == "fresh"
    assert freshness["needs_rebuild"] is False
    assert freshness["built"]["vector_status"] == "unavailable"


# ---------------------------------------------------------------------------
# REQ-005: FTS punctuation cleanup & 1-2 char CJK trigram LIKE fallback
# ---------------------------------------------------------------------------

def test_fts_punctuation_cleanup_and_short_cjk_trigram_like_fallback(
    ks_modules, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    indexes = ks_modules["indexes"]
    query = ks_modules["query"]
    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "zh-CN")

    req_cache = note_request("CacheNote", status="current")
    req_cache["record"]["id"] = "note-zh-cache"
    req_cache["record"]["title"] = "缓存机制"
    req_cache["record"]["summary"] = "向量增量缓存设计。"
    req_cache["record"]["tags"] = ["缓存", "向量"]
    req_cache["body"] = "# 缓存机制\n\n知识库按正文哈希做增量缓存，包含单字猫示例。\n"
    write_existing(knowledge, req_cache)

    req_other = note_request("OtherNote", status="current")
    req_other["record"]["id"] = "note-zh-other"
    req_other["record"]["title"] = "部署流水线"
    req_other["record"]["summary"] = "发布环境配置。"
    req_other["record"]["tags"] = ["部署"]
    req_other["body"] = "# 部署流水线\n\n与存储无关。\n"
    write_existing(knowledge, req_other)

    monkeypatch.setattr(
        indexes,
        "embedding_backend_status",
        lambda _model=indexes.EMBEDDING_MODEL: (None, "offline test"),
    )
    indexes.rebuild_indexes(knowledge, "stage2-test")

    # Punctuation-only query skips FTS cleanly without SQLite syntax errors
    assert query.fts_literal_query("?!...（），。") == ""
    args_base = dict(
        project="stage2-test",
        target=None,
        limit=10,
        include_background=False,
        knowledge_root=str(knowledge),
        project_root=None,
        cwd=None,
    )
    query.cmd_query(argparse.Namespace(query="?!...（），。", **args_base))
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0]["query_trace"]["sources"]["fts"] == "skipped"
    assert rows[1:] == []

    # 2-char CJK query under trigram recalls via parameterized LIKE fallback
    query.cmd_query(argparse.Namespace(query="缓存？", **args_base))
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0]["query_trace"]["sources"]["fts"] == "queried"
    assert rows[0]["query_trace"]["index_status"] == "fresh"
    assert [r["id"] for r in rows[1:]] == ["note-zh-cache"]
    assert rows[1]["mechanical_sources"] == {"fts": True, "vector": False}

    # 1-char CJK query under trigram recalls via parameterized LIKE fallback
    query.cmd_query(argparse.Namespace(query="猫！", **args_base))
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["id"] for r in rows[1:]] == ["note-zh-cache"]

    # Mixed 3-char FTS + 2-char LIKE merges cleanly without duplicates
    query.cmd_query(argparse.Namespace(query="知识库：缓存、向量！", **args_base))
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    ids = [r["id"] for r in rows[1:]]
    assert ids == ["note-zh-cache"]
    assert len(ids) == len(set(ids))


# ---------------------------------------------------------------------------
# REQ-006: Stdlib inspect_index_freshness, query_trace, doctor deduplication
# ---------------------------------------------------------------------------

def test_inspect_index_freshness_tracks_add_modify_delete_and_language_switch(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    indexes = ks_modules["indexes"]
    query = ks_modules["query"]
    doctor = ks_modules["doctor"]
    workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")

    # Empty store -> missing, needs_rebuild=False
    empty = indexes.inspect_index_freshness(knowledge)
    assert empty["index_status"] == "missing"
    assert empty["needs_rebuild"] is False
    assert empty["note_count"] == 0

    req1 = note_request("Alpha", status="current")
    req1["record"]["evidence"] = [{"type": "source_code", "path": "README.md", "relation": "implements"}]
    (workspace / "README.md").write_text("hi\n", encoding="utf-8")
    p1 = write_existing(knowledge, req1)

    # Note exists, no index yet -> missing, needs_rebuild=True
    missing = indexes.inspect_index_freshness(knowledge)
    assert missing["index_status"] == "missing"
    assert missing["needs_rebuild"] is True
    assert missing["note_count"] == 1
    assert missing["added_notes"] == [req1["path"]]

    fake_en = _CountingFakeEmbedder(384)
    monkeypatch.setattr(indexes, "embedding_model", lambda model_name=indexes.EMBEDDING_MODEL: fake_en)
    indexes.rebuild_indexes(knowledge, "stage2-test")

    fresh = indexes.inspect_index_freshness(knowledge)
    assert fresh["index_status"] == "fresh"
    assert fresh["needs_rebuild"] is False
    assert fresh["stale_reason"] is None

    # Modify note -> stale
    p1.write_text(p1.read_text(encoding="utf-8") + "\nExtra durable line.\n", encoding="utf-8")
    modified = indexes.inspect_index_freshness(knowledge)
    assert modified["index_status"] == "stale"
    assert modified["needs_rebuild"] is True
    assert modified["modified_notes"] == [req1["path"]]

    # query_trace surfaces stale status and reason
    query.cmd_query(
        argparse.Namespace(
            project="stage2-test",
            target=None,
            query="Alpha",
            limit=5,
            include_background=False,
            knowledge_root=str(knowledge),
            project_root=None,
            cwd=None,
        )
    )
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0]["query_trace"]["index_status"] == "stale"
    assert "modified notes" in str(rows[0]["query_trace"]["stale_reason"])

    # Add second note -> stale with added_notes
    indexes.rebuild_indexes(knowledge, "stage2-test")
    req2 = note_request("Beta", status="draft")
    p2 = write_existing(knowledge, req2)
    added = indexes.inspect_index_freshness(knowledge)
    assert added["index_status"] == "stale"
    assert added["added_notes"] == [req2["path"]]

    # Delete second note after rebuild -> stale with deleted_notes
    indexes.rebuild_indexes(knowledge, "stage2-test")
    p2.unlink()
    deleted = indexes.inspect_index_freshness(knowledge)
    assert deleted["index_status"] == "stale"
    assert deleted["deleted_notes"] == [req2["path"]]

    # Language switch en -> zh marks index stale with language/model/dimensions/tokenizer mismatch
    indexes.rebuild_indexes(knowledge, "stage2-test")
    project_yaml = workspace / ".work-bundle/project.yaml"
    project_yaml.write_text(project_yaml.read_text(encoding="utf-8").replace("language: en", "language: zh-CN"), encoding="utf-8")
    switched = indexes.inspect_index_freshness(knowledge)
    assert switched["index_status"] == "stale"
    assert switched["needs_rebuild"] is True
    assert any("language mismatch" in r for r in switched["stale_reasons"])
    assert any("embedding_model mismatch" in r for r in switched["stale_reasons"])
    assert any("fts_tokenizer mismatch" in r for r in switched["stale_reasons"])

    # doctor reports misplaced perspective/path mismatch ONCE (no duplicate reporting)
    project_yaml.write_text(project_yaml.read_text(encoding="utf-8").replace("language: zh-CN", "language: en"), encoding="utf-8")
    misplaced = knowledge / "notes/wrong-dir/misplaced.md"
    misplaced.parent.mkdir(parents=True, exist_ok=True)
    misplaced.write_text(p1.read_text(encoding="utf-8").replace("note-alpha", "note-misplaced"), encoding="utf-8")
    indexes.rebuild_indexes(knowledge, "stage2-test")
    toolkit = tmp_path / "empty-toolkit"
    toolkit.mkdir()
    monkeypatch.setattr(doctor, "skill_root", lambda: toolkit)
    monkeypatch.setattr(doctor, "_anchor_context", lambda **_: None)
    args = ks_modules["dispatcher"].build_parser().parse_args(
        ["doctor", "--project", "stage2-test", "--knowledge-root", str(knowledge)]
    )
    with pytest.raises(SystemExit) as exc:
        doctor.cmd_doctor(args)
    assert exc.value.code == 1
    out_lines = [line for line in capsys.readouterr().out.splitlines() if "perspective/path mismatch" in line]
    assert len(out_lines) == 1


# ---------------------------------------------------------------------------
# REQ-007 & REQ-008: O(delta) vector cache, exclusions, retired artifacts, note-contract-v3
# ---------------------------------------------------------------------------

def test_odelta_vector_cache_exclusions_and_retired_artifact_cleanup(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexes = ks_modules["indexes"]
    probe = indexes.sqlite_vec_availability_probe()
    if probe["status"] != "available":
        pytest.skip(str(probe["reason"]))

    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")
    n1 = note_request("One", status="current")
    n2 = note_request("Two", status="current")
    n_excluded = note_request("NoEmbed", status="current")
    n_excluded["record"]["embedding"] = {"include": False}
    p1 = write_existing(knowledge, n1)
    p2 = write_existing(knowledge, n2)
    write_existing(knowledge, n_excluded)

    # Context pack must be excluded from both SQLite knowledge_note and vector chunks
    cp = knowledge / "context-packs/current.md"
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(
        "---\nid: ks-context-current\ntitle: Current Pack\nstatus: current\nembedding:\n  include: true\n---\nPack body.\n",
        encoding="utf-8",
    )

    # Seed stale retired files that rebuild_indexes must actively delete
    indexes_dir = knowledge / "indexes"
    indexes_dir.mkdir(parents=True, exist_ok=True)
    (indexes_dir / "backlink-map.json").write_text("{}\n", encoding="utf-8")
    (indexes_dir / "document-registry.jsonl").write_text("{}\n", encoding="utf-8")

    fake_en = _CountingFakeEmbedder(384)
    monkeypatch.setattr(indexes, "embedding_model", lambda model_name=indexes.EMBEDDING_MODEL: fake_en)

    # Build 1: embeds only n1 & n2 in ONE batch (excludes n_excluded and context pack)
    res1 = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert res1["vector_status"]["chunks_indexed"] == 2
    assert res1["vector_status"]["chunks_embedded"] == 2
    assert res1["vector_status"]["chunks_cached"] == 0
    assert len(fake_en.passage_batches) == 1
    assert len(fake_en.passage_batches[0]) == 2
    assert not (indexes_dir / "backlink-map.json").exists()
    assert not (indexes_dir / "document-registry.jsonl").exists()
    vec_jsonl = (indexes_dir / "vector-index.jsonl").read_text(encoding="utf-8")
    assert "note-noembed" not in vec_jsonl
    assert "ks-context-current" not in vec_jsonl

    with sqlite3.connect(indexes_dir / "knowledge.sqlite") as conn:
        note_ids = {r[0] for r in conn.execute("SELECT id FROM knowledge_note")}
        assert note_ids == {"note-one", "note-two", "note-noembed"}
        assert "ks-context-current" not in note_ids
        assert conn.execute("SELECT count(*) FROM knowledge_embedding_cache").fetchone()[0] == 2

    # Build 2 (warm, no changes): 0 embedded, 2 cached, 0 passage_embed calls!
    res2 = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert res2["vector_status"]["chunks_embedded"] == 0
    assert res2["vector_status"]["chunks_cached"] == 2
    assert len(fake_en.passage_batches) == 1

    # Build 3 (stripped ## Version History change only): still 0 embedded!
    p1.write_text(p1.read_text(encoding="utf-8") + "\n## Version History\n\n- v1\n", encoding="utf-8")
    res3 = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert res3["vector_status"]["chunks_embedded"] == 0
    assert res3["vector_status"]["chunks_cached"] == 2

    # Build 4 (tags change on n1): re-embeds ONLY n1 (O(delta)) and prunes old hash!
    n1_changed = copy.deepcopy(n1)
    n1_changed["record"]["tags"] = ["delta-tag"]
    write_existing(knowledge, n1_changed)
    res4 = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert res4["vector_status"]["chunks_embedded"] == 1
    assert res4["vector_status"]["chunks_cached"] == 1
    assert len(fake_en.passage_batches) == 2
    assert len(fake_en.passage_batches[1]) == 1
    with sqlite3.connect(indexes_dir / "knowledge.sqlite") as conn:
        assert conn.execute("SELECT count(*) FROM knowledge_embedding_cache").fetchone()[0] == 2

    # Build 5 (delete n2): prunes n2 from knowledge_embedding_cache
    p2.unlink()
    res5 = indexes.rebuild_indexes(knowledge, "stage2-test")
    assert res5["vector_status"]["chunks_indexed"] == 1
    assert res5["vector_status"]["chunks_cached"] == 1
    assert res5["vector_status"]["chunks_embedded"] == 0
    with sqlite3.connect(indexes_dir / "knowledge.sqlite") as conn:
        assert conn.execute("SELECT count(*) FROM knowledge_embedding_cache").fetchone()[0] == 1


def test_note_contract_v3_immutable_v2_and_chunk_strategy_rejection(ks_modules, tmp_path: Path) -> None:
    v2 = json.loads(
        (REPO_ROOT / "references/assets/keep-summarizing/contract/note-contract-v2.schema.json").read_text(encoding="utf-8")
    )
    v3 = json.loads(
        (REPO_ROOT / "references/assets/keep-summarizing/contract/note-contract-v3.schema.json").read_text(encoding="utf-8")
    )
    assert v2["properties"]["schema_version"]["const"] == 2
    assert "chunk_strategy" in v2["properties"]["embedding"]["required"]
    assert v3["properties"]["schema_version"]["const"] == 3
    assert v3["properties"]["embedding"]["required"] == ["include"]
    assert "chunk_strategy" not in v3["properties"]["embedding"]["properties"]

    tx = ks_modules["transactions"]
    bad = note_request("ChunkStrategyRejected")
    bad["record"]["embedding"] = {"include": True, "chunk_strategy": "heading"}
    with pytest.raises(tx.KnowledgeError) as exc:
        tx.mutate_record(tmp_path, "fixture", bad, dry_run=True)
    assert exc.value.code == "KS_INVALID_RECORD"


# ---------------------------------------------------------------------------
# REQ-009, REQ-010, REQ-011 / DEC-006: All 3 Batch A Recovery Fixes
# ---------------------------------------------------------------------------

def test_batch_a_fix1_relocate_misplaced_source_with_empty_list_backfill(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tx = ks_modules["transactions"]
    mig = ks_modules["migration"]
    indexes = ks_modules["indexes"]
    monkeypatch.setattr(indexes, "build_vector_index_status", lambda *_args: {"status": "rebuilt"})

    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")
    # Legacy misplaced note: lives under notes/misplaced/dir/ while frontmatter perspective differs
    # AND lacks optional empty-list fields (related_notes, supersedes, superseded_by, tags, evidence)
    legacy_record = {
        "schema_version": 1,
        "id": "note-misplaced-legacy",
        "title": "Misplaced Legacy Note",
        "lifecycle_stage": "development_design",
        "perspective": "development-design/architecture/decisions",
        "status": "draft",
        "source_type": "design_doc",
        "summary": "Legacy note in wrong directory.",
        "owner": "keep-summarizing",
        "created_at": "2026-06-01",
        "updated_at": "2026-06-01",
        "visibility": "private",
        "sensitivity": "normal",
        "embedding": {"include": True, "chunk_strategy": "heading"},
    }
    body = "# Misplaced Legacy Note\n\nPreserved legacy prose.\n"
    source_rel = "notes/wrong-folder/misplaced-legacy.md"
    source = knowledge / source_rel
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("---\n" + yaml.safe_dump(legacy_record, sort_keys=False) + "---\n" + body, encoding="utf-8")

    target_rel = "notes/development-design/architecture/decisions/misplaced-legacy.md"
    target_record = {
        **legacy_record,
        "related_notes": [],
        "supersedes": [],
        "superseded_by": [],
        "tags": [],
        "evidence": [],
    }
    request = {
        "schema_version": 1,
        "catalog": None,
        "moves": [
            {
                "kind": "note",
                "source": source_rel,
                "path": target_rel,
                "expected_digest": digest(source),
                "record": target_record,
                "body": body,
            }
        ],
        "references": [],
    }
    res = mig.relocate_records(knowledge, "stage2-test", request)
    assert res["canonical_status"] == "relocated"
    assert not source.exists()
    assert (knowledge / target_rel).is_file()
    saved_fm, saved_body = ks_modules["core"].read_front_matter(knowledge / target_rel)
    assert saved_fm["id"] == "note-misplaced-legacy"
    assert saved_fm["related_notes"] == []
    assert saved_body == body

    # Destination MUST still strictly enforce canonical record_path
    bad_dest = copy.deepcopy(request)
    bad_dest["moves"][0]["source"] = target_rel
    bad_dest["moves"][0]["path"] = "notes/wrong-folder/still-wrong.md"
    bad_dest["moves"][0]["expected_digest"] = digest(knowledge / target_rel)
    with pytest.raises(tx.KnowledgeError) as exc:
        mig.relocate_records(knowledge, "stage2-test", bad_dest)
    assert exc.value.code == "KS_INVALID_PATH"


def test_batch_a_fix2_deprecate_permits_empty_superseded_by_while_supersede_requires_it(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tx = ks_modules["transactions"]
    indexes = ks_modules["indexes"]
    monkeypatch.setattr(indexes, "build_vector_index_status", lambda *_args: {"status": "rebuilt"})

    req = note_request("Retiring", status="current")
    path = write_existing(tmp_path, req)

    # deprecate with superseded_by: [] MUST succeed
    dep = copy.deepcopy(req)
    dep.update(effect="deprecate", expected_digest=digest(path))
    dep["record"]["status"] = "deprecated"
    dep["record"]["superseded_by"] = []
    res = tx.mutate_record(tmp_path, "fixture", dep)
    assert res["canonical_status"] == "replaced"
    assert res["status"] == "deprecated"
    assert ks_modules["core"].read_front_matter(path)[0]["superseded_by"] == []

    # supersede with superseded_by: [] MUST still fail closed with KS_INVALID_LINK
    req2 = note_request("Superseding", status="current")
    path2 = write_existing(tmp_path, req2)
    sup = copy.deepcopy(req2)
    sup.update(effect="supersede", expected_digest=digest(path2))
    sup["record"]["status"] = "superseded"
    sup["record"]["superseded_by"] = []
    with pytest.raises(tx.KnowledgeError) as exc:
        tx.mutate_record(tmp_path, "fixture", sup)
    assert exc.value.code == "KS_INVALID_LINK"


def test_batch_a_fix3_migrate_references_full_historical_recovery_allow_partial_and_batch_rebuild(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tx = ks_modules["transactions"]
    indexes = ks_modules["indexes"]
    workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")

    # 1. Pre-catalog archived spec (.md, referenced via /active/ path!)
    archived_spec = workspace / ".work-bundle/orchestration/spec/archived/spec-legacy-20260628.md"
    archived_spec.parent.mkdir(parents=True, exist_ok=True)
    archived_spec.write_text(
        "---\nid: spec-legacy-20260628\ntitle: Legacy Spec\nstatus: archived\n---\nBody.\n",
        encoding="utf-8",
    )

    # 2. Pre-catalog archived handoff (.yaml with related.plan & task=null)
    archived_handoff = workspace / ".work-bundle/orchestration/handoff/executor/archived/handoff-exec-20260628-028.yaml"
    archived_handoff.parent.mkdir(parents=True, exist_ok=True)
    archived_handoff.write_text(
        yaml.safe_dump(
            {
                "id": "handoff-exec-20260628-028",
                "type": "executor-result",
                "status": "archived",
                "related": {"plan": "plan-20260628-003", "task": None},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    # 3. Member source/test/rule files referenced via legacy pre-multi-repo relative paths
    member_test = workspace / "work-bundle-main/tests/test_sample.py"
    member_test.parent.mkdir(parents=True, exist_ok=True)
    member_test.write_text("assert True\n", encoding="utf-8")
    member_rule = workspace / "work-bundle-main/rules/sample-rule.md"
    member_rule.parent.mkdir(parents=True, exist_ok=True)
    member_rule.write_text("# Rule\n", encoding="utf-8")
    member_script = workspace / "work-bundle-main/scripts/helper.py"
    member_script.parent.mkdir(parents=True, exist_ok=True)
    member_script.write_text("x = 1\n", encoding="utf-8")

    # Note A: 100% convertible legacy references (v0 {path,reason}, /active/->/archived/, pre-catalog handoff, legacy test/rule/script)
    note_a = note_request("HistoricalA", status="current")
    note_a["record"]["schema_version"] = 1
    note_a["record"]["embedding"] = {"include": True, "chunk_strategy": "heading"}
    note_a["record"]["evidence"] = [
        {"path": ".work-bundle/orchestration/spec/active/spec-legacy-20260628.md", "reason": "v0 spec ref"},
        {"type": "handoff", "path": ".work-bundle/orchestration/handoff/executor/active/handoff-exec-20260628-028.yaml", "relation": "validates"},
        {"type": "test", "path": "tests/test_sample.py", "relation": "validates"},
        {"type": "rule", "path": "rules/sample-rule.md", "relation": "enforces"},
        {"path": "scripts/helper.py", "reason": "v0 script ref"},
    ]
    path_a = write_existing(knowledge, note_a)

    # Note B: mix of convertible ref + external pull_request URL (unconvertible -> KS_REFERENCE_EXTERNAL_URL)
    note_b = note_request("HistoricalB", status="current")
    note_b["record"]["schema_version"] = 1
    note_b["record"]["embedding"] = {"include": True, "chunk_strategy": "heading"}
    note_b["record"]["evidence"] = [
        {"type": "specification", "path": ".work-bundle/orchestration/spec/active/spec-legacy-20260628.md", "relation": "confirms"},
        {"type": "pull_request", "path": "https://github.com/example/repo/pull/16", "relation": "implements"},
    ]
    path_b = write_existing(knowledge, note_b)

    rebuild_calls: list[str] = []

    def counting_rebuild(root: Path, project: str):
        rebuild_calls.append(project)
        return {"index_status": {"sqlite_fts": "rebuilt"}, "vector_status": {"status": "rebuilt"}}

    monkeypatch.setattr(tx, "rebuild_projections", counting_rebuild)

    # Strict default on Note B fails closed without modifying file and reports KS_REFERENCE_EXTERNAL_URL
    before_b = path_b.read_bytes()
    strict_b = tx.migrate_note_references(knowledge, "stage2-test", note_b["path"], digest(path_b))
    assert strict_b["canonical_status"] == "unchanged"
    assert strict_b["unresolved"] == [{"index": 1, "code": "KS_REFERENCE_EXTERNAL_URL"}]
    assert len(strict_b["convertible"]) == 1
    assert path_b.read_bytes() == before_b
    assert rebuild_calls == []

    # Batch mode (--all) with --allow-partial migrates BOTH notes and rebuilds indexes EXACTLY ONCE!
    batch_res = tx.migrate_references(
        knowledge,
        "stage2-test",
        select_all=True,
        allow_partial=True,
    )
    assert batch_res["mode"] == "batch"
    assert batch_res["notes_selected"] == 2
    assert batch_res["notes_migrated"] == 2
    assert batch_res["unresolved_count"] == 1
    assert batch_res["projection_status"] == "rebuilt"
    assert len(rebuild_calls) == 1

    # Verify Note A upgraded cleanly to sv=3 without chunk_strategy
    saved_a, _ = ks_modules["core"].read_front_matter(path_a)
    assert saved_a["schema_version"] == 3
    assert saved_a["embedding"] == {"include": True}
    assert saved_a["evidence"] == [
        {"type": "specification", "id": "spec-legacy-20260628", "relation": "confirms"},
        {"type": "executor-result", "id": "handoff-exec-20260628-028", "relation": "validates", "bindings": {"plan": "plan-20260628-003"}},
        {"type": "source_code", "path": "work-bundle-main/tests/test_sample.py", "relation": "validates"},
        {"type": "source_code", "path": "work-bundle-main/rules/sample-rule.md", "relation": "implements"},
        {"type": "source_code", "path": "work-bundle-main/scripts/helper.py", "relation": "confirms"},
    ]

    # Verify Note B converted the archived spec while preserving the external URL verbatim
    saved_b, _ = ks_modules["core"].read_front_matter(path_b)
    assert saved_b["evidence"][0] == {"type": "specification", "id": "spec-legacy-20260628", "relation": "confirms"}
    assert saved_b["evidence"][1] == {"type": "pull_request", "path": "https://github.com/example/repo/pull/16", "relation": "implements"}
    assert saved_b["schema_version"] == 1  # Does not falsely claim sv=3 while legacy URL entry remains


def test_batch_migrate_references_prevalidation_and_midbatch_error_isolation(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tx = ks_modules["transactions"]
    dispatcher = ks_modules["dispatcher"]
    workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")

    archived_spec = workspace / ".work-bundle/orchestration/spec/archived/spec-iso-20260628.md"
    archived_spec.parent.mkdir(parents=True, exist_ok=True)
    archived_spec.write_text(
        "---\nid: spec-iso-20260628\ntitle: Isolation Spec\nstatus: archived\n---\nBody.\n",
        encoding="utf-8",
    )

    valid_note = note_request("ValidBatch", status="current")
    valid_note["record"]["schema_version"] = 1
    valid_note["record"]["embedding"] = {"include": True, "chunk_strategy": "heading"}
    valid_note["record"]["evidence"] = [
        {"type": "specification", "path": ".work-bundle/orchestration/spec/active/spec-iso-20260628.md", "relation": "confirms"},
    ]
    valid_path = write_existing(knowledge, valid_note)

    broken_note = note_request("BrokenLink", status="current")
    broken_note["record"]["schema_version"] = 1
    broken_note["record"]["embedding"] = {"include": True, "chunk_strategy": "heading"}
    broken_note["record"]["related_notes"] = ["note-does-not-exist"]
    broken_note["record"]["evidence"] = [
        {"type": "specification", "path": ".work-bundle/orchestration/spec/active/spec-iso-20260628.md", "relation": "confirms"},
    ]
    broken_path = write_existing(knowledge, broken_note)

    rebuild_calls: list[str] = []

    def counting_rebuild(_root: Path, project: str):
        rebuild_calls.append(project)
        return {"index_status": {"sqlite_fts": "rebuilt"}, "vector_status": {"status": "rebuilt"}}

    monkeypatch.setattr(tx, "rebuild_projections", counting_rebuild)

    # (a) Pre-validation: missing second path fails BEFORE modifying valid first note
    before = snapshot(workspace)
    parser = dispatcher.build_parser()
    missing_args = parser.parse_args(
        [
            "migrate-references",
            "--project",
            "stage2-test",
            "--knowledge-root",
            str(knowledge),
            "--notes",
            valid_note["path"],
            "notes/development-design/architecture/decisions/missing.md",
        ]
    )
    with pytest.raises(SystemExit) as exc_missing:
        missing_args.func(missing_args)
    assert exc_missing.value.code == 2
    payload_missing = json.loads(capsys.readouterr().out)
    assert payload_missing["code"] == "KS_RECORD_NOT_FOUND"
    assert payload_missing["canonical_status"] == "unchanged"
    assert snapshot(workspace) == before
    assert rebuild_calls == []

    # (b) Mid-batch KnowledgeError isolation: valid note migrates, broken_note error isolated,
    # single post-batch projection rebuild runs, canonical_status is truthful "replaced" (never "unchanged")
    before_broken = broken_path.read_bytes()
    iso_args = parser.parse_args(
        [
            "migrate-references",
            "--project",
            "stage2-test",
            "--knowledge-root",
            str(knowledge),
            "--notes",
            valid_note["path"],
            broken_note["path"],
        ]
    )
    with pytest.raises(SystemExit) as exc_iso:
        iso_args.func(iso_args)
    assert exc_iso.value.code == 1
    payload_iso = json.loads(capsys.readouterr().out)
    assert payload_iso["canonical_status"] == "replaced"
    assert payload_iso["projection_status"] == "rebuilt"
    assert payload_iso["notes_selected"] == 2
    assert payload_iso["notes_migrated"] == 1
    assert payload_iso["notes_failed"] == 1
    assert len(payload_iso["errors"]) == 1
    assert payload_iso["errors"][0]["path"] == broken_note["path"]
    assert payload_iso["errors"][0]["code"] == "KS_INVALID_LINK"
    assert len(rebuild_calls) == 1

    saved_valid, _ = ks_modules["core"].read_front_matter(valid_path)
    assert saved_valid["schema_version"] == 3
    assert saved_valid["evidence"] == [{"type": "specification", "id": "spec-iso-20260628", "relation": "confirms"}]
    assert broken_path.read_bytes() == before_broken


def test_legacy_carries_refines_relations_and_toplevel_precatalog_root_plan_scan(
    ks_modules, tmp_path: Path
) -> None:
    refs = ks_modules["references"]
    workspace, knowledge = _setup_workspace_with_language(tmp_path, "en")

    archived_plan = workspace / ".work-bundle/orchestration/plan/archived/plan-legacy-20260628.md"
    archived_plan.parent.mkdir(parents=True, exist_ok=True)
    archived_plan.write_text("---\nid: plan-legacy-20260628\ngoal: Legacy Plan\nstatus: Completed\n---\nBody.\n", encoding="utf-8")

    # Nested phase/task YAML under plan/archived/<plan>/ must NOT interfere with top-level root-plan resolution
    nested_task = workspace / ".work-bundle/orchestration/plan/archived/plan-legacy-20260628/phase-1/task-1.yaml"
    nested_task.parent.mkdir(parents=True, exist_ok=True)
    nested_task.write_text("id: plan-legacy-20260628\n", encoding="utf-8")

    archived_spec = workspace / ".work-bundle/orchestration/spec/archived/spec-refines-20260628.md"
    archived_spec.parent.mkdir(parents=True, exist_ok=True)
    archived_spec.write_text("---\nid: spec-refines-20260628\ntitle: Refines Spec\nstatus: archived\n---\nBody.\n", encoding="utf-8")

    converted_plan, err_plan = refs.convert_legacy_reference(
        knowledge,
        {"type": "plan", "path": ".work-bundle/orchestration/plan/archived/plan-legacy-20260628.md", "relation": "carries"},
    )
    assert err_plan is None
    assert converted_plan == {"type": "root-plan", "id": "plan-legacy-20260628", "relation": "implements"}

    converted_spec, err_spec = refs.convert_legacy_reference(
        knowledge,
        {"type": "specification", "path": ".work-bundle/orchestration/spec/archived/spec-refines-20260628.md", "relation": "refines"},
    )
    assert err_spec is None
    assert converted_spec == {"type": "specification", "id": "spec-refines-20260628", "relation": "derives_from"}

    # Nested reviews/archived/ and review/final/archived/<plan_id>/ pre-catalog files MUST resolve recursively
    nested_impl_review = workspace / ".work-bundle/orchestration/reviews/archived/review-legacy-20260906.json"
    nested_impl_review.parent.mkdir(parents=True, exist_ok=True)
    nested_impl_review.write_text(
        json.dumps({"id": "review-legacy-20260906", "plan_id": "plan-legacy-20260628"}),
        encoding="utf-8",
    )
    converted_impl_rev, err_impl_rev = refs.convert_legacy_reference(
        knowledge,
        {"type": "plan_review", "path": ".work-bundle/orchestration/reviews/archived/review-legacy-20260906.json", "relation": "validates"},
    )
    assert err_impl_rev is None
    assert converted_impl_rev == {
        "type": "implementation-review",
        "id": "review-legacy-20260906",
        "bindings": {"plan": "plan-legacy-20260628"},
        "relation": "validates",
    }

    nested_final_review = workspace / ".work-bundle/orchestration/review/final/archived/plan-legacy-20260628/final-legacy-20260628.yaml"
    nested_final_review.parent.mkdir(parents=True, exist_ok=True)
    nested_final_review.write_text(
        yaml.safe_dump({"id": "final-legacy-20260628", "plan_id": "plan-legacy-20260628"}, sort_keys=False),
        encoding="utf-8",
    )
    converted_final_rev, err_final_rev = refs.convert_legacy_reference(
        knowledge,
        {"type": "plan_review", "path": ".work-bundle/orchestration/review/final/active/plan-legacy-20260628/final-legacy-20260628.yaml", "relation": "validates"},
    )
    assert err_final_rev is None
    assert converted_final_rev == {
        "type": "final-workflow-review",
        "id": "final-legacy-20260628",
        "bindings": {"plan": "plan-legacy-20260628"},
        "relation": "validates",
    }


def test_trigram_like_fallback_escapes_sql_wildcards_literally(
    ks_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexes = ks_modules["indexes"]
    query = ks_modules["query"]
    _workspace, knowledge = _setup_workspace_with_language(tmp_path, "zh-CN")

    n_literal = note_request("LiteralWild", status="current")
    n_literal["record"]["id"] = "note-literal-wild"
    n_literal["record"]["title"] = "字面下划线 a_ 与百分号 %x"
    n_literal["record"]["summary"] = "包含字面量 a_ 和 %x。"
    n_literal["body"] = "# 字面量\n\n仅匹配字面量 a_ 与 %x。\n"
    write_existing(knowledge, n_literal)

    n_other = note_request("OtherWild", status="current")
    n_other["record"]["id"] = "note-other-wild"
    n_other["record"]["title"] = "普通文本 ab 与 yx"
    n_other["record"]["summary"] = "不包含下划线或百分号，只有 ab 和 yx。"
    n_other["body"] = "# 普通文本\n\n只有 ab 和 yx。\n"
    write_existing(knowledge, n_other)

    monkeypatch.setattr(
        indexes,
        "embedding_backend_status",
        lambda _model=indexes.EMBEDDING_MODEL: (None, "offline test"),
    )
    indexes.rebuild_indexes(knowledge, "stage2-test")

    with sqlite3.connect(knowledge / "indexes/knowledge.sqlite") as conn:
        conn.row_factory = sqlite3.Row
        rows_underscore = query._trigram_like_fallback(conn, ["a_"], 10)
        assert [dict(r)["id"] for r in rows_underscore] == ["note-literal-wild"]
        rows_percent = query._trigram_like_fallback(conn, ["%x"], 10)
        assert [dict(r)["id"] for r in rows_percent] == ["note-literal-wild"]
        rows_only_wildcard = query._trigram_like_fallback(conn, ["_"], 10)
        assert [dict(r)["id"] for r in rows_only_wildcard] == ["note-literal-wild"]
        rows_only_percent = query._trigram_like_fallback(conn, ["%"], 10)
        assert [dict(r)["id"] for r in rows_only_percent] == ["note-literal-wild"]
