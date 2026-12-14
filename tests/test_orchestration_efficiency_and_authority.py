"""Behavioral and regression tests for orchestration caching and authority closure."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORCH_DIR = ROOT / "scripts" / "orchestration"
WB_DIR = ROOT / "scripts" / "work-bundle"
KS_DIR = ROOT / "scripts" / "keep-summarizing"

if str(ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(ORCH_DIR))

import artifact_store  # noqa: E402
import core as orch_core  # noqa: E402
import review_identity  # noqa: E402

infrastructure = orch_core._infrastructure

CONTRACT = ROOT / "references/assets/orchestration/contract"
CATALOG = artifact_store.CURRENT_CATALOG_PATH


def _load_ks_core():
    name = "_test_ks_core_efficiency"
    spec = importlib.util.spec_from_file_location(name, KS_DIR / "core.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_temp_ref_catalog(tmp_path: Path) -> tuple[Path, Path, Path]:
    schemas = tmp_path / "schemas"
    schemas.mkdir(parents=True, exist_ok=True)
    shared_path = schemas / "shared-v1.schema.json"
    shared_path.write_text(
        json.dumps({
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "shared-v1",
            "$defs": {
                "valueText": {
                    "type": "string",
                    "minLength": 2,
                }
            },
        }),
        encoding="utf-8",
    )
    root_path = schemas / "item-v1.schema.json"
    root_path.write_text(
        json.dumps({
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "item-v1",
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "parent_id", "value"],
            "properties": {
                "id": {"type": "string", "minLength": 1},
                "parent_id": {"type": "string", "minLength": 1},
                "value": {"$ref": "shared-v1.schema.json#/$defs/valueText"},
            },
        }),
        encoding="utf-8",
    )
    catalog_path = tmp_path / "catalog.yaml"
    catalog_path.write_text(
        yaml.safe_dump({
            "schema_version": 1,
            "catalog_id": "test-ref-cache-v1",
            "families": [{
                "name": "item",
                "anchor": "workspace_root",
                "representation": "yaml",
                "schema": {"id": "item-v1", "path": "schemas/item-v1.schema.json"},
                "identity": {"field": "id", "pattern": "^item-[0-9]+$"},
                "lifecycle": {
                    "authority": "location",
                    "states": ["active", "archived"],
                    "transitions": {"active": ["archived"], "archived": []},
                },
                "locator": {
                    "template": "items/{state}/{parent}/{id}.item.yaml",
                    "variables": ["state", "parent", "id"],
                },
                "relationships": {
                    "bindings": [{"name": "parent", "field": "parent_id", "required": True}]
                },
                "index": {"policy": "none"},
            }],
        }),
        encoding="utf-8",
    )
    return catalog_path, root_path, shared_path


def _bump_file_stat(path: Path, text: str) -> None:
    before = path.stat()
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))


def test_artifact_validator_preregisters_transitive_refs_without_runtime_retrieve() -> None:
    catalog = artifact_store.load_catalog(CATALOG)
    policy = artifact_store.family_policy(catalog, "specification")
    example = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text(encoding="utf-8"))
    spec_data = copy.deepcopy(example["specification"])
    spec_data["schema_version"] = 3
    spec_data["repository_ids"] = []
    spec_data["semantic_model_disposition"] = {
        "disposition": "not-needed",
        "rationale": "Validator test fixture.",
    }
    selected = artifact_store.select_artifact_policy(policy, spec_data, catalog_path=CATALOG)
    validator = artifact_store._artifact_validator(CATALOG, selected)

    # All transitive toolkit-local $ref contracts are pre-registered and tracked in dep_stats.
    schema_path = artifact_store._schema_path(CATALOG.resolve(), selected)
    dep_stats, _ = artifact_store._ARTIFACT_VALIDATOR_CACHE[(schema_path, False, artifact_store._ASSETS_ROOT.resolve())]
    tracked_names = {path.name for path in dep_stats}
    assert "specification-v4.schema.json" in tracked_names
    assert "specification-v2.schema.json" in tracked_names
    assert "semantic-flow-v1.schema.json" in tracked_names
    assert "task-v3.schema.json" in tracked_names

    # Runtime validation resolves every cross-file $ref directly from the crawled Registry.
    retrieve_calls: list[str] = []
    spied_registry = validator._resolver._registry
    orig_retrieve = spied_registry._retrieve

    def _fail_retrieve(uri: str):
        retrieve_calls.append(uri)
        return orig_retrieve(uri)

    assert spied_registry._retrieve is not None
    spied_validator = artifact_store.jsonschema.Draft202012Validator(
        validator.schema,
        format_checker=validator.format_checker,
        registry=artifact_store.Registry(retrieve=_fail_retrieve).with_resources(
            [(uri, spied_registry[uri]) for uri in spied_registry]
        ).crawl(),
    )
    assert list(spied_validator.iter_errors(dict(spec_data))) == []
    assert retrieve_calls == []


def test_transitive_schema_edit_invalidates_validator_and_stored_read_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog_path, _root_schema, shared_path = _write_temp_ref_catalog(tmp_path)
    monkeypatch.setattr(artifact_store, "_ASSETS_ROOT", tmp_path / "schemas")
    anchors = {"workspace_root": tmp_path}
    bindings = {"parent": "parent-001"}

    written = artifact_store.write_artifact(
        catalog_path,
        "item",
        anchors,
        {"id": "item-001", "parent_id": "parent-001", "value": "ok"},
        state="active",
        bindings=bindings,
    )
    assert written["write_effect"] == "applied"

    first = artifact_store.read_artifact(
        catalog_path, "item", anchors, identity="item-001", state="active", bindings=bindings,
    )
    assert first["data"]["value"] == "ok"
    # Mutating caller-returned dict must not corrupt cached reads.
    first["data"]["value"] = "mutated-by-caller"
    second = artifact_store.read_artifact(
        catalog_path, "item", anchors, identity="item-001", state="active", bindings=bindings,
    )
    assert second["data"]["value"] == "ok"

    # Binding mismatch must still be rejected even when schema validation hits cache.
    policy = artifact_store.family_policy(artifact_store.load_catalog(catalog_path), "item")
    with pytest.raises(artifact_store.ArtifactError) as bad_binding:
        artifact_store._read_stored(
            catalog_path, policy, Path(written["path"]),
            bindings={"parent": "parent-wrong"},
        )
    assert bad_binding.value.diagnostic["code"] == "binding.mismatch"

    # Tightening the transitive referenced schema invalidates both validator and stored-read caches.
    tightened = json.loads(shared_path.read_text(encoding="utf-8"))
    tightened["$defs"]["valueText"]["minLength"] = 5
    _bump_file_stat(shared_path, json.dumps(tightened))
    with pytest.raises(artifact_store.ArtifactError):
        artifact_store.read_artifact(
            catalog_path, "item", anchors, identity="item-001", state="active", bindings=bindings,
        )


def test_stored_read_cache_invalidates_when_artifact_file_changes_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog_path, _root_schema, _shared_path = _write_temp_ref_catalog(tmp_path)
    monkeypatch.setattr(artifact_store, "_ASSETS_ROOT", tmp_path / "schemas")
    anchors = {"workspace_root": tmp_path}
    bindings = {"parent": "parent-001"}

    written = artifact_store.write_artifact(
        catalog_path,
        "item",
        anchors,
        {"id": "item-002", "parent_id": "parent-001", "value": "valid"},
        state="active",
        bindings=bindings,
    )
    record_path = Path(written["path"])
    assert artifact_store.read_artifact(
        catalog_path, "item", anchors, identity="item-002", state="active", bindings=bindings,
    )["data"]["value"] == "valid"

    # Corrupt file on disk -> next read must fail immediately instead of returning cached data.
    _bump_file_stat(record_path, yaml.safe_dump({"id": "item-002", "parent_id": "parent-001", "value": "x"}))
    with pytest.raises(artifact_store.ArtifactError):
        artifact_store.read_artifact(
            catalog_path, "item", anchors, identity="item-002", state="active", bindings=bindings,
        )


def _git_init(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)


def _create_v4_workspace(root: Path) -> Path:
    control = root / ".work-bundle"
    _git_init(control)
    _git_init(root / "repo-a")
    _git_init(root / "repo-b")
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-cache-test", "slug": "cache-test", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": "repo-a",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/repo-a.git"},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "repo-a", "path": "repo-a"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            },
            {
                "id": "repo-b",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/repo-b.git"},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "repo-b", "path": "repo-b"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            },
        ],
    }
    (control / "project.yaml").write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    return root


def test_load_workspace_metadata_caches_layout_and_invalidates_on_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_v4_workspace(tmp_path / "ws")
    git_calls: list[list[str]] = []
    real_run = infrastructure.subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        git_calls.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(infrastructure.subprocess, "run", _spy_run)

    first = infrastructure.load_workspace_metadata(ws)
    assert len(git_calls) > 0
    first_call_count = len(git_calls)

    # Cached hit spawns zero git subprocesses and returns an isolated copy.
    first["workspace"]["slug"] = "mutated-caller"
    second = infrastructure.load_workspace_metadata(ws)
    assert len(git_calls) == first_call_count
    assert second["workspace"]["slug"] == "cache-test"

    # Mutating project.yaml invalidates cache and reloads.
    project_yaml = ws / ".work-bundle/project.yaml"
    updated = copy.deepcopy(second)
    updated["workspace"]["slug"] = "cache-test-v2"
    _bump_file_stat(project_yaml, yaml.safe_dump(updated, sort_keys=False))
    third = infrastructure.load_workspace_metadata(ws)
    assert third["workspace"]["slug"] == "cache-test-v2"
    assert len(git_calls) > first_call_count
    after_yaml_calls = len(git_calls)

    # GIT_* environment changes (including GIT_CEILING_DIRECTORIES) invalidate the cache.
    monkeypatch.setenv("GIT_DIR", str(ws / ".work-bundle/.git"))
    with pytest.raises(infrastructure.InfrastructureError) as env_err:
        infrastructure.load_workspace_metadata(ws)
    assert env_err.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"
    assert len(git_calls) > after_yaml_calls
    monkeypatch.delenv("GIT_DIR")

    # GIT_CEILING_DIRECTORIES change forces revalidation when an ancestor .git exists.
    parent_git_root = tmp_path / "parent-git"
    _git_init(parent_git_root)
    nested_ws = _create_v4_workspace(parent_git_root / "nested-ws")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(parent_git_root))
    assert infrastructure.load_workspace_metadata(nested_ws)["workspace"]["slug"] == "cache-test"
    monkeypatch.delenv("GIT_CEILING_DIRECTORIES")
    with pytest.raises(infrastructure.InfrastructureError) as ceiling_err:
        infrastructure.load_workspace_metadata(nested_ws)
    assert ceiling_err.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"

    # Replacing a gitfile target directory with a symlink to control plane's .git invalidates cache.
    wt_ws = _create_v4_workspace(tmp_path / "gitfile-ws")
    external_gitdir = tmp_path / "external-gitdir"
    _git_init(external_gitdir)
    real_gitdir = external_gitdir / ".git"
    member_a = wt_ws / "repo-a"
    import shutil
    shutil.rmtree(member_a / ".git")
    (member_a / ".git").write_text(f"gitdir: {real_gitdir}\n", encoding="utf-8")
    assert infrastructure.load_workspace_metadata(wt_ws)["workspace"]["slug"] == "cache-test"
    shutil.rmtree(real_gitdir)
    try:
        real_gitdir.symlink_to(wt_ws / ".work-bundle/.git", target_is_directory=True)
    except OSError:
        pytest.skip("Symlink check requires filesystem symlink capability")
    with pytest.raises(infrastructure.InfrastructureError) as gitdir_err:
        infrastructure.load_workspace_metadata(wt_ws)
    assert gitdir_err.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"

    # Replacing a member directory with a symlink immediately invalidates and refuses.
    external = tmp_path / "external-repo"
    _git_init(external)
    repo_b = ws / "repo-b"
    shutil.rmtree(repo_b)
    try:
        repo_b.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink check requires filesystem symlink capability")
    with pytest.raises(infrastructure.InfrastructureError) as link_err:
        infrastructure.load_workspace_metadata(ws)
    assert link_err.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"
    repo_b.unlink()
    _git_init(repo_b)
    assert infrastructure.load_workspace_metadata(ws)["workspace"]["slug"] == "cache-test-v2"

    # Adding .git to the container root immediately invalidates and refuses.
    _git_init(ws)
    with pytest.raises(infrastructure.InfrastructureError) as root_git_err:
        infrastructure.load_workspace_metadata(ws)
    assert root_git_err.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"


def test_csafeloader_preserves_duplicate_key_rejection_and_string_dates() -> None:
    ks_core = _load_ks_core()

    infra_parsed = infrastructure.parse_yaml_mapping("date: 2026-12-14\nname: ok\n", source="test.yaml")
    assert infra_parsed["date"] == "2026-12-14"
    assert isinstance(infra_parsed["date"], str)
    with pytest.raises(infrastructure.InfrastructureError):
        infrastructure.parse_yaml_mapping("dup: 1\ndup: 2\n", source="test.yaml")

    ks_parsed, body = ks_core.parse_front_matter("---\nupdated_at: 2026-12-14\ntitle: ok\n---\nBody\n")
    assert ks_parsed["updated_at"] == "2026-12-14"
    assert isinstance(ks_parsed["updated_at"], str)
    assert body == "Body\n"
    with pytest.raises(ValueError, match="Duplicate YAML mapping key"):
        ks_core.parse_front_matter("---\ndup: 1\ndup: 2\n---\nBody\n")


def _seed_plan_with_tasks(ws: Path, *, plan_id: str, task_rows: list[dict]) -> None:
    spec_id = f"spec-{plan_id}"
    phase_id = "phase-1"
    anchors = {"workspace_root": ws}
    example = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text(encoding="utf-8"))
    spec_data = copy.deepcopy(example["specification"])
    spec_data["id"] = spec_id
    spec_data["status"] = "verified"
    spec_data["schema_version"] = 3
    spec_data["repository_ids"] = []
    spec_data["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "Test fixture."}
    artifact_store.write_artifact(CATALOG, "specification", anchors, spec_data, state="active")

    task_ids = [row["id"] for row in task_rows]
    plan_data = {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": plan_id,
        "goal": "Verify narrow closure",
        "purpose": "Verify narrow closure",
        "component": "orchestration",
        "version": "1.0",
        "source_spec_id": spec_id,
        "status": "verified",
        "date_created": "2026-12-14",
        "last_updated": "2026-12-14",
        "source_coverage": [{"source_id": "REQ-001", "obligation_kind": "requirement", "task_ids": task_ids}],
        "authority": {"spec": spec_id},
        "strategy": {"method": "direct"},
        "phase_index": [{"id": phase_id, "order": 1}],
        "dependency_graph": {},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["All tasks accepted."],
        "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"status": "closed"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    artifact_store.write_artifact(
        CATALOG, "root-plan", anchors, plan_data, state="active", bindings={"source_spec": spec_id},
    )

    phase_data = {
        "artifact_type": "phase",
        "schema_version": 3,
        "id": phase_id,
        "plan_id": plan_id,
        "name": "Phase 1",
        "status": "planned",
        "order": 1,
        "date_created": "2026-12-14",
        "last_updated": "2026-12-14",
        "source_ids": ["REQ-001"],
        "depends_on": [],
        "task_index": [{"id": row["id"], "order": idx + 1} for idx, row in enumerate(task_rows)],
        "barriers": [],
        "validation": [{}],
        "completion_criteria": ["All tasks accepted."],
        "allocated_rules": [],
        "allocated_skills": [],
    }
    artifact_store.write_artifact(
        CATALOG, "phase", anchors, phase_data, state="active", bindings={"plan": plan_id},
    )

    for idx, row in enumerate(task_rows, start=1):
        tid = row["id"]
        task_payload = {
            "artifact_type": "task",
            "schema_version": 5,
            "id": tid,
            "plan_id": plan_id,
            "phase_id": phase_id,
            "name": f"Task {tid}",
            "status": "planned",
            "order": idx,
            "task_type": "implementation",
            "date_created": "2026-12-14",
            "last_updated": "2026-12-14",
            "source_ids": row.get("source_ids", ["REQ-001"]),
            "source_obligations": row.get(
                "source_obligations",
                [{"source_id": "REQ-001", "semantic": "REQ-001: Retry dispatch uses the originally accepted constraints."}],
            ),
            "source_node_ids": row.get("source_node_ids", ["action-contract"]),
            "depends_on": row.get("depends_on", []),
            "truth_basis": {
                "purpose": f"Execute {tid}.",
                "as_is_evidence": ["Fixture baseline."],
                "decision_authority": ["REQ-001"],
                "expected_delta": [f"Deliver {tid}."],
                "conflict_status": "clear",
            },
            "source_files": [],
            "target_files": row["target_files"],
            "target_symbols": ["_task_authority_identities"],
            "interfaces": row.get("interfaces", {"consumes": [], "produces": [], "external_targets": []}),
            "steps": [f"Implement {tid}."],
            "validation": [{
                "id": "VAL-001",
                "kind": "process",
                "invariant_ids": ["INV-001"],
                "proves": ["REQ-001"],
                "capability_reason": "Run pytest directly.",
                "expected": {"returncode": 0},
                "process": {
                    "argv": ["python3", "-m", "pytest", "-q"],
                    "repository_id": "work-bundle-main",
                    "working_directory": ".",
                    "timeout_seconds": 300,
                },
            }],
            "evidence_capability": {
                "result": "mapped",
                "reason": "Direct test oracle.",
                "invariants": [{
                    "id": "INV-001",
                    "task_id": tid,
                    "boundary": "integration",
                    "capability_reason": "Verified by pytest.",
                    "closure_result": "pending",
                    "evidence_ids": ["VAL-001"],
                    "freshness": "current-head",
                    "invariant": "Closure stays narrow.",
                    "oracle": "VAL-001",
                    "source_ids": ["REQ-001"],
                }],
            },
            "completion_criteria": ["Check passes."],
            "methodology": {"primary": "dev-test-driven-development", "skills": ["dev-test-driven-development"]},
            "executor_profile": {"capability": "judgment", "context_mode": "compiled-task-brief", "review_capability": "judgment"},
            "acceptance_review": {"required": True, "reviewer_role": "Reviewer"},
            "allocated_rules": [{"enforcement": "must", "id": "wb-truth-basis-evidence", "requirement": "Verify evidence."}],
            "allocated_skills": [{"name": "orch-execute-plan", "purpose": "Execute task."}],
            "handoff_contract": "executor-result-v2",
        }
        artifact_store.write_artifact(
            CATALOG, "task", anchors, task_payload,
            state="active", bindings={"plan": plan_id, "phase": phase_id},
        )


def test_review_identity_repair_successor_preserves_cross_repo_and_upstream_producer(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    base_tasks = [
        {
            "id": "task-1",
            "target_files": ["work-bundle-main/scripts/orchestration/artifact_store.py"],
            "interfaces": {"consumes": [], "produces": ["CTR-001: catalog-v17"], "external_targets": []},
        },
        {
            "id": "task-4",
            "depends_on": ["task-1"],
            "target_files": ["work-bundle-main/scripts/orchestration/task_plans.py"],
            "interfaces": {
                "consumes": ["Consumes CTR-001"],
                "produces": ["CTR-002: task-plan-v4"],
                "external_targets": [],
            },
        },
        {
            "id": "task-5",
            "depends_on": ["task-1"],
            "target_files": ["work-bundle-gui/src/server/registry.ts"],
            "interfaces": {"consumes": ["Consumes CTR-001"], "produces": [], "external_targets": []},
        },
    ]
    _seed_plan_with_tasks(ws, plan_id="plan-narrow", task_rows=base_tasks)

    before_t1 = review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-1")
    before_t4 = review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-4")
    before_t5 = review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-5")

    # Add serialized repair task-8 in work-bundle-main depending on task-4 (transitively task-1),
    # touching task-1/task-4 files and consuming CTR-001 & CTR-002 without producing contracts.
    repair_task = {
        "id": "task-8",
        "depends_on": ["task-4"],
        "target_files": [
            "work-bundle-main/scripts/orchestration/artifact_store.py",
            "work-bundle-main/scripts/orchestration/task_plans.py",
        ],
        "interfaces": {
            "consumes": ["Consumes CTR-001 and CTR-002"],
            "produces": [],
            "external_targets": [],
        },
    }
    _seed_plan_with_tasks(ws, plan_id="plan-narrow", task_rows=[*base_tasks, repair_task])

    assert review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-1") == before_t1
    assert review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-4") == before_t4
    assert review_identity.canonical_task_authority_identity(ws, "plan-narrow", "task-5") == before_t5
    assert review_identity.task_authority_identity_is_current(ws, "plan-narrow", "task-4", before_t4) is True
    assert review_identity.task_authority_identity_is_current(ws, "plan-narrow", "task-5", before_t5) is True

    # Independent pre-fix untagged v1 legacy hash check: capture the untagged pre-repair
    # identity on a single-task plan (empty shared_authority_records, no shared_authority_scope),
    # prove it is distinct from owner-scoped canonical_task_authority_identity, stays accepted
    # when governing inputs are unchanged, and becomes stale when governing task steps change.
    ws_legacy = tmp_path / "ws-legacy"
    solo = [{
        "id": "task-1",
        "target_files": ["work-bundle-main/scripts/orchestration/artifact_store.py"],
        "interfaces": {"consumes": [], "produces": ["CTR-001: catalog-v17"], "external_targets": []},
    }]
    _seed_plan_with_tasks(ws_legacy, plan_id="plan-legacy", task_rows=solo)
    tree = review_identity.load_canonical_plan_tree(ws_legacy, "plan-legacy")
    spec_rec = review_identity._canonical_specification_record(ws_legacy, "spec-plan-legacy")
    import flow_specs
    import hashlib
    spec_sources = flow_specs.source_records(spec_rec["data"], str(spec_rec.get("body") or ""))
    legacy_payload = {
        "projection_schema": review_identity.CANONICAL_TASK_AUTHORITY_PROJECTION_SCHEMA,
        "members": [
            {
                "family": "specification",
                "id": "spec-plan-legacy",
                "sources": [{
                    "source_id": "REQ-001",
                    "semantic": spec_sources["REQ-001"],
                }],
            },
            {
                "family": "root-plan",
                "id": "plan-legacy",
                "value": review_identity._root_authority_projection(
                    tree["root"],
                    source_ids={"REQ-001"},
                    task_ids={"task-1"},
                    phase_ids={"phase-1"},
                    validation_ids={"VAL-001"},
                ),
            },
            {
                "family": "phase",
                "id": "phase-1",
                "value": review_identity._phase_authority_projection(
                    tree["phases"]["phase-1"],
                    source_ids={"REQ-001"},
                    task_ids={"task-1"},
                    validation_ids={"VAL-001"},
                ),
            },
            {
                "family": "task",
                "id": "task-1",
                "value": review_identity.canonical_yaml_plan_value(tree["tasks"]["task-1"]),
            },
        ],
        "accepted_dependencies": [],
        "shared_authority_records": [],
    }
    independent_legacy_id = {
        "id": "task-1",
        "sha256": hashlib.sha256(
            json.dumps(legacy_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    scoped_id = review_identity.canonical_task_authority_identity(ws_legacy, "plan-legacy", "task-1")
    assert scoped_id != independent_legacy_id
    assert review_identity.task_authority_identity_is_current(ws_legacy, "plan-legacy", "task-1", independent_legacy_id) is True

    # Governing mutation invalidates BOTH owner-scoped and independent legacy hashes.
    mutated = copy.deepcopy(tree["tasks"]["task-1"])
    mutated["steps"].append("Materially altered obligation step.")
    artifact_store.write_artifact(
        CATALOG, "task", {"workspace_root": ws_legacy}, mutated,
        state="active", bindings={"plan": "plan-legacy", "phase": "phase-1"},
    )
    assert review_identity.task_authority_identity_is_current(ws_legacy, "plan-legacy", "task-1", scoped_id) is False
    assert review_identity.task_authority_identity_is_current(ws_legacy, "plan-legacy", "task-1", independent_legacy_id) is False


def test_review_identity_invalidates_on_unserialized_overlap_and_competing_producer(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    base_tasks = [
        {
            "id": "task-1",
            "target_files": ["work-bundle-main/scripts/orchestration/artifact_store.py"],
            "interfaces": {"consumes": [], "produces": ["CTR-001: catalog-v17"], "external_targets": []},
        },
        {
            "id": "task-4",
            "depends_on": ["task-1"],
            "target_files": ["work-bundle-main/scripts/orchestration/task_plans.py"],
            "interfaces": {
                "consumes": ["Consumes CTR-001"],
                "produces": ["CTR-002: task-plan-v4"],
                "external_targets": [],
            },
        },
        {
            "id": "task-5",
            "depends_on": ["task-1"],
            "target_files": ["work-bundle-gui/src/server/registry.ts"],
            "interfaces": {"consumes": ["Reads CTR-001 in GUI"], "produces": [], "external_targets": []},
        },
    ]
    _seed_plan_with_tasks(ws, plan_id="plan-conflict", task_rows=base_tasks)
    before_t1 = review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-1")
    before_t4 = review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-4")
    before_t5 = review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-5")

    # 1. Unserialized concurrent write overlapping task-1 invalidates task-1, task-4, and task-5
    # via the real runtime oracle task_authority_identity_is_current.
    rogue_write = {
        "id": "task-rogue",
        "depends_on": [],
        "target_files": ["work-bundle-main/scripts/orchestration/artifact_store.py"],
        "interfaces": {"consumes": [], "produces": [], "external_targets": []},
    }
    _seed_plan_with_tasks(ws, plan_id="plan-conflict", task_rows=[*base_tasks, rogue_write])
    assert review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-1") != before_t1
    assert review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-4") != before_t4
    assert review_identity.canonical_task_authority_identity(ws, "plan-conflict", "task-5") != before_t5
    assert review_identity.task_authority_identity_is_current(ws, "plan-conflict", "task-1", before_t1) is False
    assert review_identity.task_authority_identity_is_current(ws, "plan-conflict", "task-4", before_t4) is False
    assert review_identity.task_authority_identity_is_current(ws, "plan-conflict", "task-5", before_t5) is False

    # 2. Competing producer of CTR-001 (even serialized downstream and with non-exact prose)
    # invalidates task-1, task-4, and task-5 via task_authority_identity_is_current (no collision with exact_shared_records).
    ws2 = tmp_path / "ws2"
    _seed_plan_with_tasks(ws2, plan_id="plan-competing", task_rows=base_tasks)
    b1 = review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-1")
    b4 = review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-4")
    b5 = review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-5")
    competing_producer = {
        "id": "task-competing",
        "depends_on": ["task-4"],
        "target_files": ["work-bundle-main/scripts/orchestration/other.py"],
        "interfaces": {"consumes": [], "produces": ["CTR-001: redefined catalog"], "external_targets": []},
    }
    _seed_plan_with_tasks(ws2, plan_id="plan-competing", task_rows=[*base_tasks, competing_producer])
    assert review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-1") != b1
    assert review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-4") != b4
    assert review_identity.canonical_task_authority_identity(ws2, "plan-competing", "task-5") != b5
    assert review_identity.task_authority_identity_is_current(ws2, "plan-competing", "task-1", b1) is False
    assert review_identity.task_authority_identity_is_current(ws2, "plan-competing", "task-4", b4) is False
    assert review_identity.task_authority_identity_is_current(ws2, "plan-competing", "task-5", b5) is False

    # 3. Unserialized concurrent consumer of CTR-002 (with non-exact prose) invalidates task-4
    # via task_authority_identity_is_current.
    ws3 = tmp_path / "ws3"
    _seed_plan_with_tasks(ws3, plan_id="plan-concurrent-consumer", task_rows=base_tasks)
    b4_cc = review_identity.canonical_task_authority_identity(ws3, "plan-concurrent-consumer", "task-4")
    concurrent_consumer = {
        "id": "task-concurrent",
        "depends_on": [],
        "target_files": ["work-bundle-main/scripts/orchestration/consumer.py"],
        "interfaces": {"consumes": ["Uses CTR-002 concurrently"], "produces": [], "external_targets": []},
    }
    _seed_plan_with_tasks(ws3, plan_id="plan-concurrent-consumer", task_rows=[*base_tasks, concurrent_consumer])
    assert review_identity.canonical_task_authority_identity(ws3, "plan-concurrent-consumer", "task-4") != b4_cc
    assert review_identity.task_authority_identity_is_current(ws3, "plan-concurrent-consumer", "task-4", b4_cc) is False
