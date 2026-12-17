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

    # Cached hit spawns zero git subprocesses and returns an isolated copy; direct layout
    # validation (as called by join_workspace_binding) also reuses the layout cache.
    first["workspace"]["slug"] = "mutated-caller"
    second = infrastructure.load_workspace_metadata(ws)
    infrastructure.validate_current_workspace_layout(second, workspace_root=ws.resolve())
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
            "allocated_rules": [{"enforcement": "mandatory", "id": "wb-truth-basis-evidence", "requirement": "Verify evidence."}],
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
            "target_files": ["repo-client/src/server/registry.ts"],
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
            "target_files": ["repo-client/src/server/registry.ts"],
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


def test_carrier_authority_l1_and_l8_narrowing_with_protective_invalidations(tmp_path: Path) -> None:
    import flow_specs

    ws = tmp_path / "ws-l1-l8"
    anchors = {"workspace_root": ws}
    plan_id = "plan-l1-l8"
    spec_id = f"spec-{plan_id}"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[
            {
                "id": "task-1",
                "target_files": ["src/provider.py"],
                "interfaces": {"consumes": [], "produces": ["CTR-001: provider-api"], "external_targets": []},
                "source_node_ids": ["action-contract"],
            },
            {
                "id": "task-2",
                "target_files": ["src/sibling.py"],
                "interfaces": {"consumes": [], "produces": ["CTR-002: sibling-api"], "external_targets": []},
                "source_node_ids": ["action-dispatch"],
            },
        ],
    )

    spec = artifact_store.read_artifact(
        CATALOG, "specification", anchors, identity=spec_id, state="active",
    )["data"]
    ac_node = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    ac_node["outputs"] = [{
        "id": "out-constraints",
        "description": "Initial editorial output prose.",
        "obligation_ids": ["REQ-001"],
    }]
    ac_node["context"] = {
        "decisions": [{
            "id": "DEC-001",
            "title": "Initial Editorial Decision Title",
            "rationale": "Retain constraint set across retries.",
            "obligation_ids": ["REQ-001"],
        }],
    }
    artifact_store.write_artifact(CATALOG, "specification", anchors, spec, state="active")

    outline = {
        "artifact_type": "outline-specification",
        "schema_version": 4,
        "id": "outline-l1",
        "title": "L1 Outline",
        "purpose": "Verify L1 closure-scoped outline authority.",
        "project": "example",
        "status": "verified",
        "date_created": "2026-12-14",
        "last_updated": "2026-12-14",
        "repository_ids": [],
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Primary outcome."}],
        "boundaries": [{"id": "CON-001", "statement": "Boundary constraint."}],
        "modules": [
            {"id": "MOD-001", "title": "Producer", "responsibility": "Produces CTR-001", "owns": ["src/provider.py"], "excludes": []},
            {"id": "MOD-002", "title": "Consumer", "responsibility": "Consumes CTR-001", "owns": ["src/consumer.py"], "excludes": []},
        ],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "api",
                "owner_stage_id": "stage-1",
                "consumer_stage_ids": [],
                "producer_module_id": "MOD-001",
                "consumer_module_ids": [],
                "statement": "Provider API v1.",
                "source_ids": ["OUT-001"],
            },
            {
                "id": "CTR-002",
                "kind": "schema",
                "owner_stage_id": "stage-1",
                "consumer_stage_ids": [],
                "producer_module_id": "MOD-001",
                "consumer_module_ids": [],
                "statement": "Sibling same-stage contract.",
                "source_ids": ["OUT-001"],
            },
        ],
        "stages": [
            {
                "id": "stage-1",
                "title": "Stage 1",
                "intended_outcome": "Deliver stage 1",
                "source_ids": ["OUT-001"],
                "specification_id": spec_id,
                "disposition": "selected",
                "execution_path": "full",
                "closure": None,
                "reason": None,
                "produces_contract_ids": ["CTR-001", "CTR-002"],
                "consumes_contract_ids": [],
                "allocated_rules": ["wb-truth-basis-evidence"],
            },
            {
                "id": "stage-2",
                "title": "Stage 2",
                "intended_outcome": "Deliver stage 2",
                "source_ids": ["OUT-001"],
                "specification_id": None,
                "disposition": "proposed",
                "execution_path": "full",
                "closure": None,
                "reason": None,
                "produces_contract_ids": [],
                "consumes_contract_ids": [],
                "allocated_rules": [],
            },
        ],
        "completion": {"state": "open", "summary": None},
    }
    artifact_store.write_artifact(CATALOG, "outline-specification", anchors, outline, state="active")

    before = review_identity.canonical_task_authority_identity(ws, plan_id, "task-1")

    # L1 non-domino: adding downstream consumer stage/module on CTR-001 and mutating same-stage unbound CTR-002
    # must NOT invalidate task-1.
    outline_downstream = copy.deepcopy(outline)
    outline_downstream["contracts"][0]["consumer_stage_ids"] = ["stage-2"]
    outline_downstream["contracts"][0]["consumer_module_ids"] = ["MOD-002"]
    outline_downstream["stages"][1]["consumes_contract_ids"] = ["CTR-001"]
    outline_downstream["contracts"][1]["statement"] = "Mutated unbound sibling CTR-002 statement."
    artifact_store.write_artifact(CATALOG, "outline-specification", anchors, outline_downstream, state="active")
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") == before

    # L8a & L8b non-domino: rewording outputs[].description and settled decision title must NOT invalidate task-1,
    # while flow_specs.slice_settled_decisions MUST keep returning "title" for compiled briefs.
    spec_prose = copy.deepcopy(spec)
    ac_prose = next(n for n in spec_prose["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    ac_prose["outputs"][0]["description"] = "Reworded editorial output prose."
    ac_prose["context"]["decisions"][0]["title"] = "Reworded Editorial Decision Title"
    artifact_store.write_artifact(CATALOG, "specification", anchors, spec_prose, state="active")
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") == before
    sliced = flow_specs.slice_settled_decisions(spec_prose, ["action-contract"], ["REQ-001"])
    assert sliced == [{
        "id": "DEC-001",
        "title": "Reworded Editorial Decision Title",
        "rationale": "Retain constraint set across retries.",
        "obligation_ids": ["REQ-001"],
        "origin_node_id": "action-contract",
    }]

    # L1 protective invalidation: mutating bound CTR-001 statement/kind/owner_stage_id/producer_module_id/source_ids or own stage rules invalidates.
    def _transfer_ctr1_owner(o: dict) -> None:
        o["contracts"][0]["owner_stage_id"] = "stage-2"
        o["contracts"][0]["consumer_stage_ids"] = ["stage-1"]
        o["stages"][0]["produces_contract_ids"] = ["CTR-002"]
        o["stages"][0]["consumes_contract_ids"] = ["CTR-001"]
        o["stages"][1]["produces_contract_ids"] = ["CTR-001"]
        o["stages"][1]["consumes_contract_ids"] = []

    for mutator in (
        lambda o: o["contracts"][0].__setitem__("statement", "Provider API v2 breaking change."),
        lambda o: o["contracts"][0].__setitem__("kind", "event"),
        _transfer_ctr1_owner,
        lambda o: o["contracts"][0].__setitem__("producer_module_id", "MOD-002"),
        lambda o: o["contracts"][0].__setitem__("source_ids", ["OUT-001", "CON-001"]),
        lambda o: o["stages"][0].__setitem__("allocated_rules", ["wb-truth-basis-evidence", "test-value"]),
    ):
        mutated_outline = copy.deepcopy(outline_downstream)
        mutator(mutated_outline)
        artifact_store.write_artifact(CATALOG, "outline-specification", anchors, mutated_outline, state="active")
        assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") != before
    artifact_store.write_artifact(CATALOG, "outline-specification", anchors, outline_downstream, state="active")
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") == before

    # L8 protective invalidation: mutating outputs[].id, outputs[].obligation_ids, or decision rationale invalidates.
    for mutator in (
        lambda s: next(n for n in s["implementation_flow"]["nodes"] if n["id"] == "action-contract")["outputs"][0].__setitem__("id", "out-v2"),
        lambda s: next(n for n in s["implementation_flow"]["nodes"] if n["id"] == "action-contract")["outputs"][0].__setitem__("obligation_ids", ["REQ-001", "IF-001"]),
        lambda s: next(n for n in s["implementation_flow"]["nodes"] if n["id"] == "action-contract")["context"]["decisions"][0].__setitem__("rationale", "Changed normative rationale."),
    ):
        mutated_spec = copy.deepcopy(spec_prose)
        mutator(mutated_spec)
        artifact_store.write_artifact(CATALOG, "specification", anchors, mutated_spec, state="active")
        assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") != before


def test_authority_l4_barriers_validation_ids_prose_order_and_schema_version(tmp_path: Path) -> None:
    ws = tmp_path / "ws-l4"
    anchors = {"workspace_root": ws}
    plan_id = "plan-l4"
    spec_id = f"spec-{plan_id}"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[
            {"id": "task-1", "target_files": ["src/one.py"]},
            {"id": "task-2", "target_files": ["src/two.py"]},
            {"id": "task-3", "target_files": ["src/three.py"]},
        ],
    )

    # Give task-2 and task-3 distinct validation IDs and record shared source_coverage with validation_ids.
    for tid, vid in (("task-2", "VAL-002"), ("task-3", "VAL-003")):
        t = artifact_store.read_artifact(
            CATALOG, "task", anchors, identity=tid, state="active",
            bindings={"plan": plan_id, "phase": "phase-1"},
        )["data"]
        t["validation"][0]["id"] = vid
        t["evidence_capability"]["invariants"][0]["evidence_ids"] = [vid]
        t["evidence_capability"]["invariants"][0]["oracle"] = vid
        artifact_store.write_artifact(
            CATALOG, "task", anchors, t, state="active",
            bindings={"plan": plan_id, "phase": "phase-1"},
        )

    plan = artifact_store.read_artifact(
        CATALOG, "root-plan", anchors, identity=plan_id, state="active",
        bindings={"source_spec": spec_id},
    )["data"]
    plan["source_coverage"] = [{
        "source_id": "REQ-001",
        "obligation_kind": "requirement",
        "task_ids": ["task-1", "task-2"],
        "validation_ids": ["VAL-001", "VAL-002"],
    }]
    plan["validation_strategy"] = [
        {"id": "VAL-001", "kind": "process"},
        {"id": "VAL-002", "kind": "process"},
    ]
    plan["strategy"]["summary"] = "Initial strategy prose."
    artifact_store.write_artifact(
        CATALOG, "root-plan", anchors, plan, state="active", bindings={"source_spec": spec_id},
    )

    # Seed legacy phase schema_version=1 on disk (read-valid via phase-v2) to verify
    # compatible upgrade to schema_version=3 (plans.py:907).
    phase_record = artifact_store.read_artifact(
        CATALOG, "phase", anchors, identity="phase-1", state="active", bindings={"plan": plan_id},
    )
    phase = phase_record["data"]
    phase_v1 = {**phase, "schema_version": 1}
    phase_v1.pop("repository_ids", None)
    _bump_file_stat(Path(phase_record["path"]), yaml.safe_dump(phase_v1, sort_keys=False))

    before_t1 = review_identity.canonical_task_authority_identity(ws, plan_id, "task-1")

    # Non-domino L4 edits:
    # 1. Root non-brief prose, root completion_criteria, strategy.summary, phase_index[].order, sibling validation_ids
    plan_noisy = copy.deepcopy(plan)
    plan_noisy.update({
        "goal": "Reworded root goal",
        "purpose": "Reworded root purpose",
        "component": "renamed-component",
        "version": "2.0",
        "semantic_loop": {"status": "reopened", "note": "editorial"},
        "completion_criteria": ["Reworded root completion criteria."],
        "phase_index": [{"id": "phase-1", "order": 4}],
    })
    plan_noisy["strategy"]["summary"] = "Reworded strategy summary."
    plan_noisy["source_coverage"][0]["task_ids"].append("task-3")
    plan_noisy["source_coverage"][0]["validation_ids"].append("VAL-003")
    plan_noisy["validation_strategy"].append({"id": "VAL-003", "kind": "process"})
    artifact_store.write_artifact(
        CATALOG, "root-plan", anchors, plan_noisy, state="active", bindings={"source_spec": spec_id},
    )

    # 2. Phase schema_version upgrade (1 -> 3), phase.order, task_index[].order, unrelated barrier
    phase_noisy = copy.deepcopy(phase)
    phase_noisy.update({
        "schema_version": 3,
        "order": 4,
        "task_index": [
            {"id": "task-3", "order": 1},
            {"id": "task-2", "order": 2},
            {"id": "task-1", "order": 9},
        ],
        "barriers": [{
            "id": "bar-siblings-only",
            "participants": ["task-2"],
            "convergence_owner": "task-3",
        }],
    })
    artifact_store.write_artifact(
        CATALOG, "phase", anchors, phase_noisy, state="active", bindings={"plan": plan_id},
    )

    # 3. Task cosmetic order
    task1 = artifact_store.read_artifact(
        CATALOG, "task", anchors, identity="task-1", state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )["data"]
    task1_reordered = {**task1, "order": 9}
    artifact_store.write_artifact(
        CATALOG, "task", anchors, task1_reordered, state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )

    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") == before_t1

    # Protective invalidations RETAINED:
    # (a) Barrier touching closure task-1 invalidates task-1.
    phase_touching = copy.deepcopy(phase_noisy)
    phase_touching["barriers"].append({
        "id": "bar-touches-t1",
        "participants": ["task-1", "task-2"],
        "convergence_owner": "task-3",
    })
    artifact_store.write_artifact(
        CATALOG, "phase", anchors, phase_touching, state="active", bindings={"plan": plan_id},
    )
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") != before_t1

    # (b) Barrier whose after_phases touches closure phase_ids invalidates task-1.
    phase_after = copy.deepcopy(phase_noisy)
    phase_after["barriers"].append({
        "id": "bar-after-phase-1",
        "after_phases": ["phase-1"],
        "releases_tasks": ["task-3"],
    })
    artifact_store.write_artifact(
        CATALOG, "phase", anchors, phase_after, state="active", bindings={"plan": plan_id},
    )
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") != before_t1
    artifact_store.write_artifact(
        CATALOG, "phase", anchors, phase_noisy, state="active", bindings={"plan": plan_id},
    )
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") == before_t1

    # (c) Mutating task.completion_criteria STILL invalidates task-1 (only root completion_criteria excluded).
    task1_criteria = {**task1_reordered, "completion_criteria": ["Stricter task acceptance check."]}
    artifact_store.write_artifact(
        CATALOG, "task", anchors, task1_criteria, state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )
    assert review_identity.canonical_task_authority_identity(ws, plan_id, "task-1") != before_t1


def test_authority_l6_serialized_external_targets_and_unserialized_invalidation(tmp_path: Path) -> None:
    ws = tmp_path / "ws-l6"
    shared_target = {
        "target_id": "remote.dev.linux",
        "permitted_actions": ["run"],
        "purpose": "Execute remote integration suite",
    }
    base_tasks = [
        {
            "id": "task-1",
            "target_files": ["src/a.py"],
            "interfaces": {"consumes": [], "produces": [], "external_targets": [shared_target]},
        },
        {
            "id": "task-2",
            "depends_on": ["task-1"],
            "target_files": ["src/b.py"],
            "interfaces": {"consumes": [], "produces": [], "external_targets": []},
        },
    ]
    _seed_plan_with_tasks(ws, plan_id="plan-l6", task_rows=base_tasks)
    before_t1 = review_identity.canonical_task_authority_identity(ws, "plan-l6", "task-1")

    # Serialized successor sharing external_targets does NOT invalidate task-1.
    serialized_tasks = copy.deepcopy(base_tasks)
    serialized_tasks[1]["interfaces"]["external_targets"] = [copy.deepcopy(shared_target)]
    _seed_plan_with_tasks(ws, plan_id="plan-l6", task_rows=serialized_tasks)
    assert review_identity.canonical_task_authority_identity(ws, "plan-l6", "task-1") == before_t1
    assert review_identity.task_authority_identity_is_current(ws, "plan-l6", "task-1", before_t1) is True

    # Unserialized concurrent peer sharing external_targets MUST invalidate task-1.
    rogue_peer = {
        "id": "task-rogue",
        "depends_on": [],
        "target_files": ["src/c.py"],
        "interfaces": {"consumes": [], "produces": [], "external_targets": [copy.deepcopy(shared_target)]},
    }
    _seed_plan_with_tasks(ws, plan_id="plan-l6", task_rows=[*serialized_tasks, rogue_peer])
    assert review_identity.canonical_task_authority_identity(ws, "plan-l6", "task-1") != before_t1
    assert review_identity.task_authority_identity_is_current(ws, "plan-l6", "task-1", before_t1) is False


def test_plan_tree_identity_l2_narrowed_authority_and_prior_generation_compatibility(tmp_path: Path) -> None:
    ws = tmp_path / "ws-l2"
    anchors = {"workspace_root": ws}
    plan_id = "plan-l2"
    spec_id = f"spec-{plan_id}"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[
            {
                "id": "task-1",
                "target_files": ["src/one.py"],
                "source_ids": ["REQ-001", "AUTH-007"],
                "source_obligations": [
                    {"source_id": "REQ-001", "semantic": "REQ-001: Retry dispatch uses the originally accepted constraints."},
                    {"source_id": "AUTH-007", "semantic": "Accepted order constraints remain stable through dispatch retries."},
                ],
                "source_node_ids": ["action-contract"],
            },
        ],
    )

    spec = artifact_store.read_artifact(
        CATALOG, "specification", anchors, identity=spec_id, state="active",
    )["data"]
    ac_node = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    ac_node["outputs"] = [{
        "id": "out-constraints",
        "description": "Initial output description.",
        "obligation_ids": ["REQ-001"],
    }]
    ac_node["context"] = {
        "decisions": [{
            "id": "DEC-L2",
            "title": "Initial Decision Title",
            "rationale": "Keep retry constraints immutable.",
            "obligation_ids": ["REQ-001"],
        }],
        "alternatives": ["Initial alternative"],
    }
    artifact_store.write_artifact(CATALOG, "specification", anchors, spec, state="active")

    tree = review_identity.load_canonical_plan_tree(ws, plan_id)
    spec_rec = review_identity._canonical_specification_record(ws, spec_id)
    identities = review_identity.canonical_plan_tree_identities(
        ws, plan_id, plan_tree=tree, specification_record=spec_rec,
    )
    assert len(identities) == 2
    current_narrowed, prior_full_tree = identities
    assert current_narrowed == review_identity.canonical_plan_tree_identity(ws, plan_id)
    assert current_narrowed != prior_full_tree
    assert review_identity.plan_tree_identity_is_current(
        ws, plan_id, current_narrowed, state="active", finalization=False,
        plan_tree=tree, specification_record=spec_rec,
    ) is True
    assert review_identity.plan_tree_identity_is_current(
        ws, plan_id, prior_full_tree, state="active", finalization=False,
        plan_tree=tree, specification_record=spec_rec,
    ) is True
    assert review_identity.plan_tree_identity_is_current(
        ws, plan_id, {"id": plan_id, "sha256": "0" * 64},
    ) is False

    # Mutate all non-authority bookkeeping, editorial prose, shared-spec unrelated obligations/nodes,
    # plan.risks, plan.knowledge_base_update, non-brief root prose, cosmetic order, and schema_version.
    noisy_spec = copy.deepcopy(spec)
    noisy_spec["semantic_model_disposition"] = {"disposition": "amended", "rationale": "Updated model."}
    noisy_spec["knowledge_disposition"] = {"disposition": "required", "rationale": "Record follow-up note."}
    noisy_spec["related_handoffs"] = ["handoff-999"]
    noisy_spec["source_knowledge"][0]["path"] = ".work-bundle/knowledge/notes/moved-validation.md"
    noisy_spec["purpose"] = "Reworded spec purpose."
    noisy_spec["initial_user_purpose"] = "Reworded initial user purpose."
    noisy_spec["requirement_breakdown"] = ["Reworded breakdown item"]
    noisy_spec["truth_basis"]["purpose"] = "Reworded spec truth basis."
    noisy_spec["scope"]["non_goals"] = ["Expanded non-goal note"]
    noisy_spec["execution_workspace"]["profile"] = "updated-profile"
    noisy_spec["context"]["rationale"] = "Editorial spec rationale."
    noisy_spec["context"]["alternatives"] = ["Different rejected alternative"]
    noisy_spec["context"]["questions"][0]["uncertainty"] = "Edited question text."
    noisy_spec["business_flow"]["source_basis"]["summary"] = "Reworded basis summary."
    noisy_spec["business_flow"]["nodes"][0]["summary"] = "Reworded business node summary."
    noisy_spec["business_flow"]["observations"][0]["statement"] = "Reworded observation."
    noisy_spec["business_flow"]["gaps"][0]["summary"] = "Reworded gap summary."
    noisy_spec["obligations"].append({
        "id": "REQ-999", "kind": "requirement", "text": "Unrelated obligation for another plan on shared spec.",
    })
    noisy_spec["implementation_flow"]["nodes"].append({
        "id": "action-other-plan",
        "title": "Other plan node",
        "summary": "Owned by a separate plan sharing this spec.",
        "repository_ids": [],
        "obligation_ids": ["REQ-999"],
    })
    ac_noisy = next(n for n in noisy_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    ac_noisy["title"] = "Reworded action title"
    ac_noisy["summary"] = "Reworded action summary"
    ac_noisy["outputs"][0]["description"] = "Reworded output description"
    ac_noisy["context"]["decisions"][0]["title"] = "Reworded Decision Title"
    ac_noisy["context"]["alternatives"] = ["Reworded alternative"]
    artifact_store.write_artifact(CATALOG, "specification", anchors, noisy_spec, state="active")

    plan = artifact_store.read_artifact(
        CATALOG, "root-plan", anchors, identity=plan_id, state="active", bindings={"source_spec": spec_id},
    )["data"]
    plan_noisy = copy.deepcopy(plan)
    plan_noisy.update({
        "goal": "Reworded plan goal",
        "purpose": "Reworded plan purpose",
        "component": "renamed-plan-component",
        "version": "2.0",
        "semantic_loop": {"status": "reconciled"},
        "completion_criteria": ["Reworded plan completion criteria."],
        "knowledge_base_update": {"action": "update", "note": "Updated kb note"},
        "risks": [{"id": "RISK-1", "summary": "New editorial risk note."}],
        "phase_index": [{"id": "phase-1", "order": 7}],
    })
    plan_noisy["strategy"]["summary"] = "Reworded plan strategy summary."
    artifact_store.write_artifact(
        CATALOG, "root-plan", anchors, plan_noisy, state="active", bindings={"source_spec": spec_id},
    )

    phase_record = artifact_store.read_artifact(
        CATALOG, "phase", anchors, identity="phase-1", state="active", bindings={"plan": plan_id},
    )
    phase_noisy = {**phase_record["data"], "schema_version": 1, "order": 7, "task_index": [{"id": "task-1", "order": 7}]}
    phase_noisy.pop("repository_ids", None)
    _bump_file_stat(Path(phase_record["path"]), yaml.safe_dump(phase_noisy, sort_keys=False))

    task1 = artifact_store.read_artifact(
        CATALOG, "task", anchors, identity="task-1", state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )["data"]
    artifact_store.write_artifact(
        CATALOG, "task", anchors, {**task1, "order": 7}, state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )

    assert review_identity.canonical_plan_tree_identity(ws, plan_id) == current_narrowed
    assert review_identity.plan_tree_identity_is_current(ws, plan_id, current_narrowed) is True

    # Substantive protective invalidation: mutating allocated obligation, AUTH constraint,
    # decision rationale, or flow contract port invalidates plan-tree identity.
    for mutator in (
        lambda s: s["obligations"][0].__setitem__("text", "Changed normative REQ-001 behavior."),
        lambda s: s["source_knowledge"][0].__setitem__("constraint", "Changed AUTH-007 binding constraint."),
        lambda s: next(n for n in s["implementation_flow"]["nodes"] if n["id"] == "action-contract")["context"]["decisions"][0].__setitem__("rationale", "Changed normative rationale."),
        lambda s: next(n for n in s["implementation_flow"]["nodes"] if n["id"] == "action-contract")["outputs"][0].__setitem__("id", "out-breaking"),
    ):
        broken_spec = copy.deepcopy(noisy_spec)
        mutator(broken_spec)
        artifact_store.write_artifact(CATALOG, "specification", anchors, broken_spec, state="active")
        assert review_identity.canonical_plan_tree_identity(ws, plan_id) != current_narrowed
        assert review_identity.plan_tree_identity_is_current(ws, plan_id, current_narrowed) is False
        assert review_identity.plan_tree_identity_is_current(ws, plan_id, prior_full_tree) is False


def test_task_authority_identities_linear_four_generation_compatibility(tmp_path: Path) -> None:
    ws = tmp_path / "ws-4gen"
    anchors = {"workspace_root": ws}
    plan_id = "plan-4gen"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[
            {
                "id": "task-1",
                "target_files": ["src/shared.py"],
                "interfaces": {"consumes": [], "produces": ["CTR-001: shared-api"], "external_targets": []},
            },
            {
                "id": "task-2",
                "depends_on": ["task-1"],
                "target_files": ["src/shared.py"],
                "interfaces": {"consumes": ["Consumes CTR-001"], "produces": [], "external_targets": []},
            },
        ],
    )
    identities = review_identity._task_authority_identities(ws, plan_id, "task-1")
    # Linear 4-generation sequence: Gen 1 (serialized + unserialized pair = 2), Gen 2 (1), Gen 3 (1), Gen 4 (1) -> 5.
    assert len(identities) == 5
    assert len({item["sha256"] for item in identities}) == 5
    for recorded in identities:
        assert review_identity.task_authority_identity_is_current(ws, plan_id, "task-1", recorded) is True

    # Governing mutation invalidates all 4 generations.
    task1 = artifact_store.read_artifact(
        CATALOG, "task", anchors, identity="task-1", state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )["data"]
    task1["steps"].append("Added governing implementation step.")
    artifact_store.write_artifact(
        CATALOG, "task", anchors, task1, state="active",
        bindings={"plan": plan_id, "phase": "phase-1"},
    )
    for recorded in identities:
        assert review_identity.task_authority_identity_is_current(ws, plan_id, "task-1", recorded) is False


def test_persistent_scan_cache_readonly_invalidation_and_corrupt_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import sqlite3
    from types import SimpleNamespace
    if sys.modules.get("doctor") is not None and Path(getattr(sys.modules["doctor"], "__file__", "")).resolve().parent != ORCH_DIR:
        monkeypatch.delitem(sys.modules, "doctor")
    monkeypatch.syspath_prepend(str(ORCH_DIR))
    import doctor as orch_doctor

    catalog_path, _root_schema, shared_path = _write_temp_ref_catalog(tmp_path)
    cat_doc = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    cat_doc["families"][0]["index"] = {
        "format": "jsonl",
        "path": ".work-bundle/orchestration/item-index.jsonl",
        "source_states": ["active", "archived"],
        "projection": ["id", "parent_id", "value"],
    }
    _bump_file_stat(catalog_path, yaml.safe_dump(cat_doc))
    monkeypatch.setattr(artifact_store, "_ASSETS_ROOT", tmp_path / "schemas")

    ws = tmp_path / "ws"
    (ws / ".work-bundle").mkdir(parents=True)
    anchors = {"workspace_root": ws}
    bindings = {"parent": "parent-001"}
    policy = artifact_store.family_policy(artifact_store.load_catalog(catalog_path), "item")

    written = artifact_store.write_artifact(
        catalog_path,
        "item",
        anchors,
        {"id": "item-001", "parent_id": "parent-001", "value": "ok"},
        state="active",
        bindings=bindings,
        rebuild=False,
    )
    record_path = Path(written["path"])
    cache_path = ws / artifact_store._SCAN_CACHE_RELPATH

    # Read-only scan creates zero files when cache is absent.
    obs = artifact_store._scan_candidates(catalog_path, policy, anchors, ["active"], readonly=True)
    assert len(obs) == 1 and "diagnostic" not in obs[0]
    assert not (ws / ".work-bundle/runtime").exists()

    # rebuild_index populates the persistent scan cache and index.jsonl.
    rebuilt = artifact_store.rebuild_index(catalog_path, "item", anchors)
    assert rebuilt["count"] == 1
    assert cache_path.is_file()
    if os.name != "nt":
        assert (cache_path.stat().st_mode & 0o777) == 0o600

    # Clear in-memory caches: warm rebuild_index hits persistent cache without reparsing YAML.
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_DIGEST_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    parse_calls = 0
    orig_yaml_load = artifact_store.yaml.load

    def _counting_yaml_load(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_yaml_load(*args, **kwargs)

    monkeypatch.setattr(artifact_store.yaml, "load", _counting_yaml_load)
    rebuilt_warm = artifact_store.rebuild_index(catalog_path, "item", anchors)
    assert rebuilt_warm["digest"] == rebuilt["digest"]
    assert parse_calls == 0
    monkeypatch.setattr(artifact_store.yaml, "load", orig_yaml_load)

    # Editing the artifact file invalidates the persistent cache immediately.
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    _bump_file_stat(record_path, yaml.safe_dump({"id": "item-001", "parent_id": "parent-001", "value": "x"}))
    with pytest.raises(artifact_store.ArtifactError):
        artifact_store.rebuild_index(catalog_path, "item", anchors)

    # Restore valid file, warm cache, then verify symlink replacement is rejected before cache hit.
    _bump_file_stat(record_path, yaml.safe_dump({"id": "item-001", "parent_id": "parent-001", "value": "ok"}))
    assert artifact_store.rebuild_index(catalog_path, "item", anchors)["count"] == 1
    external_target = tmp_path / "external-item.yaml"
    external_target.write_bytes(record_path.read_bytes())
    record_path.unlink()
    try:
        record_path.symlink_to(external_target)
    except OSError:
        record_path.write_bytes(external_target.read_bytes())
    else:
        sym_obs = artifact_store._scan_candidates(
            catalog_path, policy, anchors, ["active"], readonly=True, include_data=False,
        )
        assert sym_obs[0]["diagnostic"]["code"] == "location.noncanonical"
        record_path.unlink()
        record_path.write_bytes(external_target.read_bytes())
        assert artifact_store.rebuild_index(catalog_path, "item", anchors)["count"] == 1

    # Tightening a transitive referenced schema invalidates the persistent cache across cold in-memory caches.
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    tightened = json.loads(shared_path.read_text(encoding="utf-8"))
    tightened["$defs"]["valueText"]["minLength"] = 5
    _bump_file_stat(shared_path, json.dumps(tightened))
    with pytest.raises(artifact_store.ArtifactError):
        artifact_store.rebuild_index(catalog_path, "item", anchors)

    # Restore schema and verify type-mismatched and corrupt persistent cache fail open cleanly.
    tightened["$defs"]["valueText"]["minLength"] = 2
    _bump_file_stat(shared_path, json.dumps(tightened))
    assert artifact_store.rebuild_index(catalog_path, "item", anchors)["count"] == 1
    with sqlite3.connect(cache_path) as conn:
        conn.execute("UPDATE scan_cache SET size = 'not-an-int'")
        conn.commit()
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    bad_row_obs = artifact_store._scan_candidates(
        catalog_path, policy, anchors, ["active"], readonly=True, include_data=False,
    )
    assert len(bad_row_obs) == 1 and "diagnostic" not in bad_row_obs[0]
    cache_path.write_bytes(b"corrupt-not-sqlite")
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    recovered_obs = artifact_store._scan_candidates(
        catalog_path, policy, anchors, ["active"], readonly=True, include_data=False,
    )
    assert len(recovered_obs) == 1 and "diagnostic" not in recovered_obs[0]
    assert cache_path.read_bytes() == b"corrupt-not-sqlite"  # read-only never mutates or deletes it
    assert artifact_store.rebuild_index(catalog_path, "item", anchors)["count"] == 1
    assert not cache_path.exists()
    assert artifact_store.rebuild_index(catalog_path, "item", anchors)["count"] == 1
    assert cache_path.is_file()

    # agenda and sprint families are excluded from the persistent cache.
    real_catalog = artifact_store.load_catalog(CATALOG)
    for excluded in ("agenda", "sprint"):
        assert artifact_store._scan_cache_path(ws, artifact_store.family_policy(real_catalog, excluded)) is None
    with sqlite3.connect(cache_path) as conn:
        families = {row[0] for row in conn.execute("SELECT DISTINCT family FROM scan_cache")}
        assert families == {"item"}

    # Read-only doctor writes zero files when cache is absent and matches warm-cache JSON output.
    monkeypatch.setattr(artifact_store, "_ASSETS_ROOT", ROOT / "references/assets")
    doc_ws = _create_v4_workspace(tmp_path / "doc-ws")
    _seed_plan_with_tasks(
        doc_ws,
        plan_id="plan-doc",
        task_rows=[{"id": "task-1", "target_files": ["repo-a/a.py"]}],
    )
    doc_runtime = doc_ws / ".work-bundle/runtime"
    doc_cache = doc_ws / artifact_store._SCAN_CACHE_RELPATH
    if doc_cache.exists():
        doc_cache.unlink()
    if doc_runtime.exists() and not any(doc_runtime.iterdir()):
        doc_runtime.rmdir()
    doc_args = SimpleNamespace(workspace_root=str(doc_ws), project_root=None, config_root=None, json_output=True)
    try:
        orch_doctor.cmd_doctor(doc_args)
        cold_rc = 0
    except SystemExit as exc:
        cold_rc = exc.code
    cold_out = capsys.readouterr().out
    assert not doc_cache.exists()
    artifact_store.rebuild_index(CATALOG, "task", {"workspace_root": doc_ws})
    assert doc_cache.is_file()
    artifact_store._STORED_PARSE_CACHE.clear()
    artifact_store._STORED_SCHEMA_VALID_CACHE.clear()
    try:
        orch_doctor.cmd_doctor(doc_args)
        warm_rc = 0
    except SystemExit as exc:
        warm_rc = exc.code
    warm_out = capsys.readouterr().out
    assert cold_rc == warm_rc
    assert json.loads(cold_out) == json.loads(warm_out)


def test_active_plan_reads_and_set_plan_status_do_not_rebuild_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    import plans

    ws = _create_v4_workspace(tmp_path / "ws-norebuild")
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: ws)
    plan_id = "plan-norebuild"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[{"id": "task-1", "target_files": ["src/a.py"]}],
    )
    anchors = {"workspace_root": ws}
    root_plan = artifact_store.read_artifact(
        CATALOG, "root-plan", anchors, identity=plan_id, state="active", bindings={"source_spec": f"spec-{plan_id}"},
    )["data"]
    root_plan["status"] = "draft"
    artifact_store.write_artifact(
        CATALOG, "root-plan", anchors, root_plan, state="active", bindings={"source_spec": f"spec-{plan_id}"},
    )

    catalog = artifact_store.load_catalog(CATALOG)
    index_paths = [
        ws / artifact_store.family_policy(catalog, fam)["index"]["path"]
        for fam in ("root-plan", "phase", "task")
    ]
    past_ns = 1_700_000_000_000_000_000
    before = {}
    for p in index_paths:
        assert p.is_file()
        os.utime(p, ns=(past_ns, past_ns))
        st = p.stat()
        before[p] = (st.st_ino, st.st_mtime_ns)

    args = SimpleNamespace(workspace_root=str(ws), project_root=None, config_root=None, id=plan_id, status="draft", kind=None)
    tasks = plans._current_plan_tasks(args, plan_id)
    assert set(tasks) == {"task-1"}
    plans._validate_complete_plan_candidate(args, root_plan, tasks)
    plans.cmd_set_plan_status(args)

    for p in index_paths:
        st = p.stat()
        assert (st.st_ino, st.st_mtime_ns) == before[p], f"{p.name} was unexpectedly rewritten"


def test_canonical_graph_outline_family_scope_matches_full_graph(tmp_path: Path) -> None:
    from types import SimpleNamespace
    import documents
    import outlines

    ws = tmp_path / "ws-outline-scope"
    plan_id = "plan-scoped"
    _seed_plan_with_tasks(
        ws,
        plan_id=plan_id,
        task_rows=[{"id": "task-1", "target_files": ["src/a.py"]}],
    )
    outline = {
        "artifact_type": "outline-specification",
        "schema_version": 4,
        "id": "outline-scoped",
        "title": "Scoped Outline",
        "purpose": "Verify outline family scoping parity.",
        "project": "example",
        "status": "verified",
        "date_created": "2026-12-17",
        "last_updated": "2026-12-17",
        "repository_ids": [],
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Primary outcome."}],
        "boundaries": [{"id": "CON-001", "statement": "Boundary constraint."}],
        "modules": [{
            "id": "MOD-001",
            "title": "Core",
            "responsibility": "Core logic.",
            "owns": ["src/**"],
            "excludes": [],
        }],
        "contracts": [],
        "stages": [{
            "id": "stage-1",
            "title": "Stage 1",
            "intended_outcome": "Deliver stage 1",
            "source_ids": ["OUT-001"],
            "specification_id": f"spec-{plan_id}",
            "disposition": "selected",
            "execution_path": "full",
            "closure": None,
            "reason": None,
            "produces_contract_ids": [],
            "consumes_contract_ids": [],
            "allocated_rules": [],
        }],
        "completion": {"state": "open", "summary": None},
    }
    artifact_store.write_artifact(CATALOG, "outline-specification", {"workspace_root": ws}, outline, state="active")
    args = SimpleNamespace(workspace_root=str(ws), project_root=None, config_root=None)
    full = documents.canonical_graph(args, root=ws)
    scoped = documents.canonical_graph(args, root=ws, families=outlines._OUTLINE_GRAPH_FAMILIES)
    full_outlines = [row for row in full["artifacts"] if row["family"] == "outline-specification"]
    scoped_outlines = [row for row in scoped["artifacts"] if row["family"] == "outline-specification"]
    assert scoped_outlines == full_outlines
    assert len(scoped_outlines) == 1
    assert scoped["unresolved"] == []
