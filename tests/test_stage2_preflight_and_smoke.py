"""End-to-end real-CLI Stage 2 smoke tests (VAL-001 / VAL-T3-SMOKE).

Invokes actual scripts/orch.py (in a pyyaml+jsonschema-only Python environment
with zero fastembed/sqlite-vec imports), scripts/ks.py (via uv PEP 723), and
scripts/wb.py across every Stage 2 deliverable.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
ORCH_SCRIPT = SCRIPTS / "orch.py"
KS_SCRIPT = SCRIPTS / "ks.py"
WB_SCRIPT = SCRIPTS / "wb.py"
DEFAULT_FASTEMBED_CACHE = Path.home() / ".work-bundle" / "cache" / "fastembed"


def _clean_env(
    config_root: Path,
    *,
    fastembed_cache: Path | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ)
    for proxy_key in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        env.pop(proxy_key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["WB_CONFIG_ROOT"] = str(config_root)
    env["HF_HUB_OFFLINE"] = "1"
    if fastembed_cache is not None:
        env["FASTEMBED_CACHE_PATH"] = str(fastembed_cache)
    elif "FASTEMBED_CACHE_PATH" not in env and DEFAULT_FASTEMBED_CACHE.is_dir():
        env["FASTEMBED_CACHE_PATH"] = str(DEFAULT_FASTEMBED_CACHE)
    if extra:
        env.update(extra)
    return env


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _run_checked(cmd: list[str], *, env: dict[str, str], check: bool, timeout: int) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if check and completed.returncode != 0:
        raise AssertionError(
            f"Command failed (rc={completed.returncode}): {cmd}\n"
            f"--- stdout ---\n{completed.stdout}\n"
            f"--- stderr ---\n{completed.stderr}"
        )
    return completed


def _run_orch(args: list[str], *, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run_checked([sys.executable, str(ORCH_SCRIPT), *args], env=env, check=check, timeout=180)


def _run_wb(args: list[str], *, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run_checked([sys.executable, str(WB_SCRIPT), *args], env=env, check=check, timeout=120)


def _run_ks(args: list[str], *, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to invoke scripts/ks.py PEP 723 environment"
    return _run_checked(
        [uv, "run", "--python", "3.13", "--script", str(KS_SCRIPT), *args],
        env=env,
        check=check,
        timeout=180,
    )


def _parse_ks_query(stdout: str) -> tuple[dict[str, object], list[dict[str, object]]]:
    lines = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    assert lines and "query_trace" in lines[0], f"Unexpected ks.py query output: {stdout}"
    return lines[0]["query_trace"], lines[1:]


def _v3_record(
    *,
    note_id: str,
    title: str,
    summary: str,
    status: str = "current",
    include_embedding: bool = True,
    tags: list[str] | None = None,
    evidence: list[dict[str, object]] | None = None,
    perspective: str = "development-design/architecture/decisions",
    lifecycle_stage: str = "development_design",
) -> dict[str, object]:
    return {
        "schema_version": 3,
        "id": note_id,
        "title": title,
        "lifecycle_stage": lifecycle_stage,
        "perspective": perspective,
        "status": status,
        "source_type": "design_doc",
        "summary": summary,
        "tags": list(tags or []),
        "created_at": "2026-12-14",
        "updated_at": "2026-12-14",
        "evidence": list(evidence) if evidence is not None else [{"type": "source_code", "path": "repo-main/src/app.py", "relation": "implements"}],
        "related_notes": [],
        "supersedes": [],
        "superseded_by": [],
        "owner": "keep-summarizing",
        "visibility": "private",
        "sensitivity": "normal",
        "embedding": {"include": include_embedding},
    }


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _setup_workspace(
    tmp_path: Path,
    *,
    language: str = "en",
    with_vendor: bool = False,
) -> tuple[Path, Path, Path, Path]:
    """Create an isolated config root, v4 workspace, git repo member, and registry binding."""
    config_root = tmp_path / "wb-config"
    config_root.mkdir(parents=True, exist_ok=True)
    registry_path = config_root / "projects.yaml"
    skill_registry_path = config_root / "skills.yaml"
    skill_registry_path.write_text("schema_version: 1\nskills: []\n", encoding="utf-8")
    (config_root / "bootstrap.yaml").write_text(
        yaml.safe_dump(
            {
                "bootstrap_version": "v1",
                "authority": "canonical",
                "work_bundle_root": str(REPO_ROOT),
                "project_registry": str(registry_path),
                "skill_registry": str(skill_registry_path),
                "knowledge": {"schema_version": 1, "language": "en"},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    repo = workspace / "repo-main"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "smoke@example.com")
    _git(repo, "config", "user.name", "Stage2 Smoke")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text(
        "def compute_total(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    if with_vendor:
        (repo / "vendor").mkdir()
        (repo / "vendor" / "third_party.py").write_text("VALUE = 42\n", encoding="utf-8")
        (repo / "dist").mkdir()
        (repo / "dist" / "bundle.js").write_text("export const x = 1;\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "initial commit")
    head = _git(repo, "rev-parse", "HEAD")

    wb_dir = workspace / ".work-bundle"
    wb_dir.mkdir(parents=True, exist_ok=True)
    project_doc = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-stage2-smoke", "slug": "stage2-smoke", "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": ""},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "repo-main",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/repo-main.git"},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "repo-main"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
        "knowledge": {"schema_version": 1, "language": language},
    }
    (wb_dir / "project.yaml").write_text(yaml.safe_dump(project_doc, sort_keys=False), encoding="utf-8")

    knowledge = wb_dir / "knowledge"
    knowledge.mkdir(parents=True, exist_ok=True)

    registry_doc = {
        "registry_schema_version": 1,
        "projects": [],
        "device_bindings": {
            "wb-stage2-smoke": {
                "slug": "stage2-smoke",
                "workspace_root": str(workspace.resolve()),
                "repositories": {
                    "repo-main": {
                        "project_root": str(repo.resolve()),
                        "checkout_kind": "managed-worktree",
                        "git_common_dir": str((repo / ".git").resolve()),
                        "observed_at": "2026-12-14T00:00:00Z",
                        "observed_branch": "main",
                        "observed_head": head,
                    }
                },
            }
        },
    }
    registry_path.write_text(yaml.safe_dump(registry_doc, sort_keys=False), encoding="utf-8")
    return config_root, workspace, repo, knowledge


def _create_fake_codegraph_bin(tmp_path: Path, *, version: str = "1.2.0") -> Path:
    """Create a minimal compatible @colbymchenry/codegraph shim for offline semver v2 CLI smoke."""
    bin_dir = tmp_path / f"fake-cg-{version}"
    lib_dir = bin_dir / "lib"
    lib_dir.mkdir(parents=True)
    node_path = shutil.which("node")
    assert node_path is not None, "node is required for CodeGraph SDK smoke"
    (bin_dir / "node").symlink_to(node_path)
    (lib_dir / "package.json").write_text(
        json.dumps({"name": "@colbymchenry/codegraph", "version": version, "main": "index.js"}),
        encoding="utf-8",
    )
    (lib_dir / "index.js").write_text(
        "const fs = require('fs');\n"
        "const path = require('path');\n"
        "class CodeGraph {\n"
        "  constructor(root) { this.root = root; }\n"
        "  static async init(root) {\n"
        "    const dir = path.join(root, '.codegraph');\n"
        "    fs.mkdirSync(dir, { recursive: true });\n"
        "    fs.writeFileSync(path.join(dir, 'codegraph.db'), 'smoke-db');\n"
        "    return new CodeGraph(root);\n"
        "  }\n"
        "  static async open(root) { return new CodeGraph(root); }\n"
        "  getProjectRoot() { return this.root; }\n"
        "  async indexAll() { return { success: true, errors: [] }; }\n"
        "  async sync() { return { filesChecked: 1, durationMs: 2, filesAdded: 0, filesModified: 1, filesRemoved: 0, nodesUpdated: 1 }; }\n"
        "  async getStats() { return { files: 1, nodes: 2 }; }\n"
        "  async getIndexBuildInfo() { return { version: '" + version + "' }; }\n"
        "  async isIndexStale() { return false; }\n"
        "  async getChangedFiles() { return []; }\n"
        "  async getLastIndexedAt() { return new Date().toISOString(); }\n"
        "  async close() {}\n"
        "}\n"
        "module.exports = { CodeGraph, setLogger() {}, silentLogger: {} };\n",
        encoding="utf-8",
    )
    launcher = bin_dir / "codegraph"
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    return bin_dir


def test_orch_script_has_zero_vector_dependencies_in_pep723_header() -> None:
    header = ORCH_SCRIPT.read_text(encoding="utf-8")
    assert "fastembed" not in header
    assert "sqlite-vec" not in header
    assert "sqlite_vec" not in header


def test_smoke_ks_index_query_delta_cache_exclusions_sv3_and_retired_files(tmp_path: Path) -> None:
    config_root, workspace, _repo, knowledge = _setup_workspace(tmp_path, language="en")
    env = _clean_env(config_root)

    # Create a note-contract-v3 (sv=3) note via real ks.py mutate-knowledge
    req1 = tmp_path / "req-create-v3.yaml"
    note1_rel = "notes/development-design/architecture/decisions/cache-policy.md"
    req1.write_text(
        yaml.safe_dump(
            {
                "effect": "create",
                "kind": "note",
                "path": note1_rel,
                "expected_digest": None,
                "record": _v3_record(
                    note_id="ks-cache-policy",
                    title="Incremental Vector Cache Policy",
                    summary="Cache passage embeddings by canonical source_text hash.",
                    tags=["cache", "embedding", "v3"],
                    include_embedding=True,
                ),
                "body": "Incremental vector cache reuses passage vectors across rebuilds.\n",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    created1 = json.loads(_run_ks(["mutate-knowledge", "--workspace-root", str(workspace), "--request-file", str(req1)], env=env).stdout)
    assert created1["canonical_status"] == "replaced"
    assert (knowledge / note1_rel).is_file()
    note1_text = (knowledge / note1_rel).read_text(encoding="utf-8")
    assert "schema_version: 3" in note1_text
    assert "chunk_strategy" not in note1_text

    # Create a second sv=3 note with embedding.include=false
    req2 = tmp_path / "req-no-embed.yaml"
    note2_rel = "notes/development-design/architecture/decisions/no-embed-note.md"
    req2.write_text(
        yaml.safe_dump(
            {
                "effect": "create",
                "kind": "note",
                "path": note2_rel,
                "expected_digest": None,
                "record": _v3_record(
                    note_id="ks-no-embed",
                    title="Excluded Embedding Secret-Free Operational Note",
                    summary="Opted out of vector embedding via embedding.include=false.",
                    tags=["opt-out"],
                    include_embedding=False,
                ),
                "body": "This lexicalonlytoken note stays in FTS5 but not in vector chunks.\n",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    created2 = json.loads(_run_ks(["mutate-knowledge", "--workspace-root", str(workspace), "--request-file", str(req2)], env=env).stdout)
    assert created2["canonical_status"] == "replaced"

    # Place historical sv=1 (unversioned) and sv=2 notes plus a context pack and stale retired index files
    decisions_dir = knowledge / "notes" / "development-design" / "architecture" / "decisions"
    (decisions_dir / "legacy-v1.md").write_text(
        "---\n"
        "id: ks-legacy-v1\n"
        "title: Legacy V1 Note\n"
        "lifecycle_stage: development-design\n"
        "perspective: development-design/architecture/decisions\n"
        "status: confirmed\n"
        "source_type: decision\n"
        "summary: Historical v1 note readable without rewrite.\n"
        "---\n\nHistorical v1 content.\n",
        encoding="utf-8",
    )
    (decisions_dir / "legacy-v2.md").write_text(
        "---\n"
        "schema_version: 2\n"
        "id: ks-legacy-v2\n"
        "title: Legacy V2 Note\n"
        "lifecycle_stage: development-design\n"
        "perspective: development-design/architecture/decisions\n"
        "status: confirmed\n"
        "source_type: decision\n"
        "summary: Historical v2 note readable without rewrite.\n"
        "---\n\nHistorical v2 content.\n",
        encoding="utf-8",
    )
    (knowledge / "context-packs").mkdir(parents=True, exist_ok=True)
    (knowledge / "context-packs" / "current.md").write_text(
        "---\nid: ks-pack-current\ntitle: Startup Pack\nstatus: current\nembedding:\n  include: true\n---\nPack body.\n",
        encoding="utf-8",
    )
    indexes_dir = knowledge / "indexes"
    indexes_dir.mkdir(parents=True, exist_ok=True)
    (indexes_dir / "backlink-map.json").write_text("{}\n", encoding="utf-8")
    (indexes_dir / "document-registry.jsonl").write_text("{}\n", encoding="utf-8")

    # Full rebuild via real ks.py index
    idx1 = json.loads(_run_ks(["index", "--workspace-root", str(workspace)], env=env).stdout)
    assert idx1["index_status"]["sqlite_fts"] == "rebuilt"
    assert not (indexes_dir / "backlink-map.json").exists()
    assert not (indexes_dir / "document-registry.jsonl").exists()

    # Verify sv=1, sv=2, sv=3 notes all indexed in SQLite while context-pack & embedding.include=false excluded from vectors
    conn = sqlite3.connect(indexes_dir / "knowledge.sqlite")
    try:
        note_ids = {row[0] for row in conn.execute("SELECT id FROM knowledge_note")}
        meta = dict(conn.execute("SELECT key, value FROM knowledge_meta"))
    finally:
        conn.close()
    assert {"ks-cache-policy", "ks-no-embed", "ks-legacy-v1", "ks-legacy-v2"} == note_ids
    assert "ks-pack-current" not in note_ids
    assert meta["language"] == "en"
    assert meta["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert meta["fts_tokenizer"] == "unicode61"

    chunk_ids = {
        json.loads(line)["document_id"]
        for line in (indexes_dir / "chunk-registry.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert chunk_ids == {"ks-cache-policy", "ks-legacy-v1", "ks-legacy-v2"}
    assert "ks-no-embed" not in chunk_ids
    assert "ks-pack-current" not in chunk_ids

    # Check directly whether the local English FastEmbed cache is present (non-self-weakening oracle)
    resolved_cache = Path(env["FASTEMBED_CACHE_PATH"]) if "FASTEMBED_CACHE_PATH" in env else None
    en_model_cached = bool(resolved_cache and (resolved_cache / "models--qdrant--bge-small-en-v1.5-onnx-q").is_dir())
    if en_model_cached:
        assert idx1["vector_status"]["status"] == "rebuilt"
        assert idx1["vector_status"]["chunks_indexed"] == 3
        # Second rebuild with no edits -> 100% cache hit, 0 embedded
        idx2 = json.loads(_run_ks(["index", "--workspace-root", str(workspace)], env=env).stdout)
        assert idx2["vector_status"]["status"] == "rebuilt"
        assert idx2["vector_status"]["chunks_cached"] == 3
        assert idx2["vector_status"]["chunks_embedded"] == 0

        # Edit 1 note -> only 1 chunk re-embedded, 2 cached
        (decisions_dir / "legacy-v1.md").write_text(
            "---\n"
            "id: ks-legacy-v1\n"
            "title: Legacy V1 Note Updated\n"
            "lifecycle_stage: development-design\n"
            "perspective: development-design/architecture/decisions\n"
            "status: confirmed\n"
            "source_type: decision\n"
            "summary: Updated historical v1 note.\n"
            "---\n\nUpdated v1 content for delta miss.\n",
            encoding="utf-8",
        )
        idx3 = json.loads(_run_ks(["index", "--workspace-root", str(workspace)], env=env).stdout)
        assert idx3["vector_status"]["status"] == "rebuilt"
        assert idx3["vector_status"]["chunks_cached"] == 2
        assert idx3["vector_status"]["chunks_embedded"] == 1
    else:
        assert idx1["vector_status"]["status"] == "unavailable"
        assert idx1["vector_status"]["fallback"] == "sqlite_fts"

    # Query with punctuation -> no FTS syntax error, fresh trace, zero dead bfs fields
    trace, results_fresh = _parse_ks_query(
        _run_ks(
            ["query", "--workspace-root", str(workspace), "--query", "Incremental? (cache): [policy]!"],
            env=env,
        ).stdout
    )
    assert trace["index_status"] == "fresh"
    assert trace["stale_reason"] is None
    for dead_key in ("bfs_used", "bfs_hits", "bfs_expanded", "bfs_depth"):
        assert dead_key not in trace
    assert any(item["id"] == "ks-cache-policy" for item in results_fresh)

    # Embedding-excluded note is still lexically searchable via SQLite FTS5
    _trace_lex, results_lex = _parse_ks_query(
        _run_ks(["query", "--workspace-root", str(workspace), "--query", "lexicalonlytoken"], env=env).stdout
    )
    assert any(item["id"] == "ks-no-embed" for item in results_lex)

    # Mutate a note file directly -> ks.py query surfaces stale index_status & stale_reason
    (decisions_dir / "legacy-v2.md").write_text(
        (decisions_dir / "legacy-v2.md").read_text(encoding="utf-8") + "\nDrifted line.\n",
        encoding="utf-8",
    )
    trace_stale, _results_stale = _parse_ks_query(
        _run_ks(["query", "--workspace-root", str(workspace), "--query", "Incremental cache"], env=env).stdout
    )
    assert trace_stale["index_status"] == "stale"
    assert "modified notes" in str(trace_stale["stale_reason"])


def test_smoke_zh_trigram_like_recall_and_offline_fts5_degradation(tmp_path: Path) -> None:
    config_root, workspace, _repo, knowledge = _setup_workspace(tmp_path, language="zh")
    empty_cache = tmp_path / "empty-fastembed-cache"
    empty_cache.mkdir()
    env = _clean_env(config_root, fastembed_cache=empty_cache)

    note_dir = knowledge / "notes" / "development-design" / "architecture" / "decisions"
    note_dir.mkdir(parents=True, exist_ok=True)
    (note_dir / "zh-cache.md").write_text(
        "---\n"
        "schema_version: 3\n"
        "id: ks-zh-cache\n"
        "title: 增量缓存与检索策略\n"
        "lifecycle_stage: development-design\n"
        "perspective: development-design/architecture/decisions\n"
        "status: current\n"
        "source_type: decision\n"
        "summary: 中文知识库使用 trigram 分词与离线降级。\n"
        "tags: [缓存, 检索]\n"
        "visibility: private\n"
        "sensitivity: normal\n"
        "embedding:\n"
        "  include: true\n"
        "---\n\n"
        "当离线缓存缺失中文向量模型时，自动降级为 SQLite FTS5 trigram 词法检索。\n",
        encoding="utf-8",
    )

    # Real ks.py index offline with uncached zh model -> clean FTS5 fallback, never crashes/hangs
    idx = json.loads(_run_ks(["index", "--workspace-root", str(workspace)], env=env).stdout)
    assert idx["index_status"]["sqlite_fts"] == "rebuilt"
    assert idx["language_profile"]["language"] == "zh"
    assert idx["language_profile"]["embedding_model"] == "BAAI/bge-small-zh-v1.5"
    assert idx["language_profile"]["dimensions"] == 512
    assert idx["language_profile"]["fts_tokenizer"] == "trigram"
    assert idx["vector_status"]["status"] == "unavailable"
    assert idx["vector_status"]["fallback"] == "sqlite_fts"

    # 2-char CJK query under trigram exercises LIKE fallback; 3+ char CJK uses FTS5 trigram
    _t_short, r_short = _parse_ks_query(
        _run_ks(["query", "--workspace-root", str(workspace), "--query", "缓存"], env=env).stdout
    )
    assert any(item["id"] == "ks-zh-cache" for item in r_short)

    _t_long, r_long = _parse_ks_query(
        _run_ks(["query", "--workspace-root", str(workspace), "--query", "增量缓存"], env=env).stdout
    )
    assert any(item["id"] == "ks-zh-cache" for item in r_long)


def test_smoke_orch_preflight_codegraph_freshness_vendor_semver_and_auto_rebuild(tmp_path: Path) -> None:
    config_root, workspace, repo, knowledge = _setup_workspace(tmp_path, language="en", with_vendor=True)
    env = _clean_env(config_root)

    # Add a note without building indexes -> orch.py repository-preflight auto-rebuilds via ks.py index
    note_dir = knowledge / "notes" / "development-design" / "architecture" / "decisions"
    note_dir.mkdir(parents=True, exist_ok=True)
    (note_dir / "preflight-note.md").write_text(
        "---\n"
        "schema_version: 3\n"
        "id: ks-preflight-note\n"
        "title: Preflight Auto Rebuild Verification\n"
        "lifecycle_stage: development-design\n"
        "perspective: development-design/architecture/decisions\n"
        "status: current\n"
        "source_type: decision\n"
        "summary: Verified by real orch.py repository-preflight.\n"
        "---\n\nPreflight triggers offline-safe ks.py index delegation.\n",
        encoding="utf-8",
    )

    # 1) First real orch.py repository-preflight (pyyaml+jsonschema only) detects missing index & auto-rebuilds
    pre1 = json.loads(_run_orch(["repository-preflight", "--workspace-root", str(workspace)], env=env).stdout)
    pf1 = pre1["repository_preflight"]
    assert pf1["status"] == "passed"
    ki1 = pf1["knowledge_indexes"]
    assert ki1["status"] == "fresh"
    assert ki1["requires_rebuild"] is False
    assert ki1["rebuild_effect"]["attempted"] is True
    assert ki1["rebuild_effect"]["status"] == "rebuilt"
    assert (knowledge / "indexes" / "knowledge.sqlite").is_file()

    # 2) Second preflight sees fresh index -> no duplicate rebuild
    pre2 = json.loads(_run_orch(["repository-preflight", "--workspace-root", str(workspace)], env=env).stdout)
    ki2 = pre2["repository_preflight"]["knowledge_indexes"]
    assert ki2["status"] == "fresh"
    assert ki2["rebuild_effect"]["attempted"] is False
    assert ki2["rebuild_effect"]["status"] == "not-needed"

    # 3) Switch configured language en -> zh with uncached zh model -> preflight auto-rebuilds offline-safely
    project_yaml = workspace / ".work-bundle" / "project.yaml"
    project_doc = yaml.safe_load(project_yaml.read_text(encoding="utf-8"))
    project_doc["knowledge"]["language"] = "zh"
    project_yaml.write_text(yaml.safe_dump(project_doc, sort_keys=False), encoding="utf-8")

    empty_cache = tmp_path / "empty-zh-cache"
    empty_cache.mkdir()
    env_zh_offline = _clean_env(config_root, fastembed_cache=empty_cache)
    pre3 = json.loads(
        _run_orch(["repository-preflight", "--workspace-root", str(workspace)], env=env_zh_offline).stdout
    )
    pf3 = pre3["repository_preflight"]
    assert pf3["status"] == "passed"
    ki3 = pf3["knowledge_indexes"]
    assert ki3["rebuild_effect"]["attempted"] is True
    assert ki3["rebuild_effect"]["status"] == "rebuilt"
    assert ki3["rebuild_effect"]["vector_status"] == "unavailable"
    assert ki3["configured"]["language"] == "zh"
    assert ki3["built"]["fts_tokenizer"] == "trigram"
    assert ki3["status"] == "fresh"

    # 4) CodeGraph prepare with tracked vendor/ + dist/ AND semver v2 (1.2.0 compatible warning)
    fake_cg_bin = _create_fake_codegraph_bin(tmp_path, version="1.2.0")
    env_cg = _clean_env(config_root, extra={"PATH": f"{fake_cg_bin}{os.pathsep}{os.environ.get('PATH', '')}"})
    head1 = _git(repo, "rev-parse", "HEAD")

    prepared = json.loads(_run_wb(["prepare-codegraph", "--project-root", str(repo)], env=env_cg).stdout)
    assert prepared["operation"] == "init"
    assert prepared["status"] == "ready"
    assert prepared["synced_commit_id"] == head1
    assert prepared["compatibility"] == "compatible"
    assert "1.2.0" in prepared["compatibility_warning"]

    # 5) Real orch.py repository-preflight reports CodeGraph fresh at HEAD
    pre_cg_fresh = json.loads(
        _run_orch(["repository-preflight", "--workspace-root", str(workspace)], env=env_cg).stdout
    )
    cg_fresh = pre_cg_fresh["repository_preflight"]["repositories"][0]["metadata"]["codegraph"]
    assert cg_fresh["status"] == "fresh"
    assert cg_fresh["synced_commit_id"] == head1
    assert cg_fresh["compatibility"] == "compatible"

    # 6) Advance repo HEAD + refresh device observation -> preflight reports CodeGraph stale (commit-drifted)
    (repo / "src" / "app.py").write_text(
        "def compute_total(a: int, b: int) -> int:\n    return a + b + 1\n",
        encoding="utf-8",
    )
    _git(repo, "commit", "-am", "advance app")
    head2 = _git(repo, "rev-parse", "HEAD")
    registry_path = config_root / "projects.yaml"
    reg_doc = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    reg_doc["device_bindings"]["wb-stage2-smoke"]["repositories"]["repo-main"]["observed_head"] = head2
    registry_path.write_text(yaml.safe_dump(reg_doc, sort_keys=False), encoding="utf-8")

    pre_cg_stale = json.loads(
        _run_orch(["repository-preflight", "--workspace-root", str(workspace)], env=env_cg).stdout
    )
    cg_stale = pre_cg_stale["repository_preflight"]["repositories"][0]["metadata"]["codegraph"]
    assert cg_stale["status"] == "stale"
    assert cg_stale["reason"] == "commit-drifted"
    assert cg_stale["synced_commit_id"] == head1


def test_smoke_batch_a_relocate_deprecate_without_replacement_and_migrate_references(tmp_path: Path) -> None:
    config_root, workspace, _repo, knowledge = _setup_workspace(tmp_path, language="en")
    env = _clean_env(config_root)

    # 1) relocate-perspectives on misplaced managed note under notes/
    misplaced_rel = "notes/wrong-folder/misplaced-concept.md"
    misplaced = knowledge / misplaced_rel
    misplaced.parent.mkdir(parents=True, exist_ok=True)
    misplaced_record = {
        "schema_version": 1,
        "id": "ks-misplaced-concept",
        "title": "Misplaced Legacy Concept",
        "lifecycle_stage": "development_design",
        "perspective": "development-design/architecture/decisions",
        "status": "draft",
        "source_type": "design_doc",
        "summary": "Stored at legacy path under notes/.",
        "owner": "keep-summarizing",
        "created_at": "2026-12-14",
        "updated_at": "2026-12-14",
        "visibility": "private",
        "sensitivity": "normal",
        "embedding": {"include": True, "chunk_strategy": "heading"},
    }
    misplaced_body = "Concept body.\n"
    misplaced.write_text(
        "---\n" + yaml.safe_dump(misplaced_record, sort_keys=False) + "---\n" + misplaced_body,
        encoding="utf-8",
    )
    reloc_req = tmp_path / "relocate.yaml"
    target_rel = "notes/development-design/architecture/decisions/misplaced-concept.md"
    target_record = {
        **misplaced_record,
        "related_notes": [],
        "supersedes": [],
        "superseded_by": [],
        "tags": [],
        "evidence": [],
    }
    reloc_req.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "catalog": None,
                "moves": [
                    {
                        "kind": "note",
                        "source": misplaced_rel,
                        "path": target_rel,
                        "expected_digest": _sha256_file(misplaced),
                        "record": target_record,
                        "body": misplaced_body,
                    }
                ],
                "references": [],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    relocated = json.loads(
        _run_ks(["relocate-perspectives", "--workspace-root", str(workspace), "--request-file", str(reloc_req)], env=env).stdout
    )
    assert relocated["canonical_status"] == "relocated"
    assert not misplaced.exists()
    assert (knowledge / target_rel).is_file()

    # 2) deprecate without replacement (superseded_by: [])
    dep_req = tmp_path / "deprecate.yaml"
    dep_target = knowledge / target_rel
    dep_req.write_text(
        yaml.safe_dump(
            {
                "effect": "deprecate",
                "kind": "note",
                "path": target_rel,
                "expected_digest": _sha256_file(dep_target),
                "record": _v3_record(
                    note_id="ks-misplaced-concept",
                    title="Misplaced Legacy Concept",
                    summary="Deprecated cleanly without replacement.",
                    status="deprecated",
                    evidence=[],
                ),
                "body": "Concept body.\n",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    deprecated = json.loads(
        _run_ks(["mutate-knowledge", "--workspace-root", str(workspace), "--request-file", str(dep_req)], env=env).stdout
    )
    assert deprecated["canonical_status"] == "replaced"
    assert deprecated["status"] == "deprecated"

    # 3) migrate-references historical /active/ -> /archived/ recovery + strict vs --allow-partial
    archived_spec = workspace / ".work-bundle" / "orchestration" / "spec" / "archived" / "spec-legacy-smoke.md"
    archived_spec.parent.mkdir(parents=True, exist_ok=True)
    archived_spec.write_text(
        "---\nid: spec-legacy-smoke\ntitle: Legacy Archived Spec\nstatus: archived\n---\nBody.\n",
        encoding="utf-8",
    )
    legacy_ref_note_rel = "notes/development-design/architecture/decisions/legacy-refs.md"
    legacy_ref_note = knowledge / legacy_ref_note_rel
    legacy_ref_record = {
        **_v3_record(
            note_id="ks-legacy-refs",
            title="Note With Historical References",
            summary="Contains one archived spec ref and one external PR URL.",
            status="current",
            evidence=[],
        ),
        "schema_version": 1,
        "embedding": {"include": True, "chunk_strategy": "heading"},
        "evidence": [
            {
                "type": "specification",
                "path": ".work-bundle/orchestration/spec/active/spec-legacy-smoke.md",
                "relation": "confirms",
            },
            {
                "type": "pull_request",
                "path": "https://github.com/example/repo/pull/99",
                "relation": "implements",
            },
        ],
    }
    legacy_ref_note.write_text(
        "---\n" + yaml.safe_dump(legacy_ref_record, sort_keys=False) + "---\nLegacy refs body.\n",
        encoding="utf-8",
    )
    before_bytes = legacy_ref_note.read_bytes()

    # Strict default leaves note unchanged when an unconvertible reference exists
    strict_res = _run_ks(["migrate-references", "--workspace-root", str(workspace), "--all"], env=env, check=False)
    strict_out = json.loads(strict_res.stdout)
    assert strict_out["notes_migrated"] == 0
    assert strict_out["unresolved_count"] == 1
    assert legacy_ref_note.read_bytes() == before_bytes

    # Opt-in --allow-partial converts the archived spec reference and keeps unresolved entry
    partial_res = _run_ks(
        ["migrate-references", "--workspace-root", str(workspace), "--all", "--allow-partial"],
        env=env,
        check=True,
    )
    partial_out = json.loads(partial_res.stdout)
    assert partial_out["notes_migrated"] == 1
    assert partial_out["unresolved_count"] == 1
    assert partial_out["projection_status"] == "rebuilt"
    migrated_fm = yaml.safe_load(legacy_ref_note.read_text(encoding="utf-8").split("---\n", 2)[1])
    assert migrated_fm["evidence"][0] == {
        "type": "specification",
        "id": "spec-legacy-smoke",
        "relation": "confirms",
    }
    assert migrated_fm["evidence"][1] == {
        "type": "pull_request",
        "path": "https://github.com/example/repo/pull/99",
        "relation": "implements",
    }
