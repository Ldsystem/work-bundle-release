"""Optional native acceptance observations and successor-only dependency identity."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_stage5_current_path import (
    REPO_ROOT, _args, _executor_semantics, _set_primary_dependencies,
    _task_authority, _write_peer_task, _write_stage5_plan_tree, _write_yaml, workspace,
)
from artifact_store import CURRENT_CATALOG_PATH, read_artifact, write_artifact
import documents
import execution_context
import handoffs
import review_runtime


CURRENT = CURRENT_CATALOG_PATH
LEGACY_V12 = REPO_ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v12.yaml"
LEGACY = REPO_ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v9.yaml"
START = "2026-10-10T08:00:00Z"
ACCEPT = "2026-10-10T10:00:00Z"
BINDINGS = {"plan": "plan-stage5", "task": "task-stage5"}


def _native_input(root: Path):
    _write_stage5_plan_tree(root, review_required=False)
    executor = handoffs.write_executor_result(_args(
        root, id="result-stage5", plan_id="plan-stage5", task_id="task-stage5",
        content_file=str(_write_yaml(root, "executor-input.yaml", _executor_semantics())),
    ))
    semantic = {
        "product_identity": {"kind": "worktree", "sha256": "a" * 64},
        "executor_result": {"id": "result-stage5", "sha256": executor["digest"]},
        "implementation_review": None, "validation_outcomes": [],
        "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."},
    }
    return _args(root, id="accepted-stage5", plan_id="plan-stage5", task_id="task-stage5",
                 content_file=str(_write_yaml(root, "accepted-input.yaml", semantic)))


def _stored(root: Path):
    return read_artifact(CURRENT, "accepted-task-result", {"workspace_root": root},
                         identity="accepted-stage5", state="active", bindings=BINDINGS)


def _binding(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provenance = execution_context._completion_provenance_module()
    monkeypatch.setattr(provenance, "_now_text", lambda: START)
    ownership = provenance.execution_binding_ownership(
        root / ".work-bundle/runtime/completion-provenance",
        binding_id="binding:plan-stage5:task-stage5", target_kind="git_backed", owner="task-stage5",
    )
    execution_context._persist_binding({
        "plan_id": "plan-stage5", "task_id": "task-stage5", "workspace_id": "wb-test",
        "execution_id": "run-test", "repository_id": "source", "runtime_root": str(root / "runtime"),
        "execution_path": str(root), "state_path": str(root / "state.json"),
        "git_identity": {}, "ownership": ownership,
    }, root)


def test_native_acceptance_captures_binding_creation_and_acceptance_clock(
    workspace: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = _native_input(workspace)
    _binding(workspace, monkeypatch)
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: ACCEPT, raising=False)
    review_runtime.write_accepted_task_result(args)
    stored = _stored(workspace)["data"]
    assert stored["schema_version"] == 4
    assert stored["started_at"] == START
    assert stored["accepted_at"] == ACCEPT
    assert stored["authority_identity"] == _task_authority(workspace)


def test_missing_binding_does_not_prevent_acceptance(
    workspace: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = _native_input(workspace)
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: ACCEPT, raising=False)
    review_runtime.write_accepted_task_result(args)
    assert _stored(workspace)["data"]["started_at"] is None
    assert _stored(workspace)["data"]["accepted_at"] == ACCEPT
    assert not (workspace / ".work-bundle/runtime").exists()


@pytest.mark.parametrize("timestamp", [None, "bad-clock", "2026-10-10Z", "2026-10-10T08:00:00+08:00"])
def test_unusable_binding_start_is_unavailable_without_a_gate(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, timestamp: str | None,
) -> None:
    args = _native_input(workspace)
    _binding(workspace, monkeypatch)
    path = execution_context._binding_path(workspace, "plan-stage5", "task-stage5")
    binding = json.loads(path.read_text())
    binding["ownership"]["history"][0]["timestamp"] = timestamp
    execution_context._write_binding(path, binding)
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: ACCEPT, raising=False)
    review_runtime.write_accepted_task_result(args)
    assert _stored(workspace)["data"]["started_at"] is None


def test_native_utc_clock_is_bounded_by_real_utc_time() -> None:
    import datetime as dt
    before = dt.datetime.now(dt.timezone.utc)
    timestamp = review_runtime._utc_now()
    after = dt.datetime.now(dt.timezone.utc)
    assert timestamp.endswith("Z")
    assert before <= dt.datetime.fromisoformat(timestamp) <= after


def test_bookkeeping_preserves_first_instant_and_changed_product_advances_it(
    workspace: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = _native_input(workspace)
    _binding(workspace, monkeypatch)
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: ACCEPT, raising=False)
    review_runtime.write_accepted_task_result(args)
    original = _stored(workspace)["data"]
    later = "2026-10-11T14:30:00+00:00"
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: later, raising=False)
    content = yaml.safe_load(Path(args.content_file).read_text())
    content["knowledge_disposition"]["reason"] = "Bookkeeping clarified."
    _write_yaml(workspace, "accepted-input.yaml", content)
    review_runtime.write_accepted_task_result(args)
    bookkeeping = _stored(workspace)["data"]
    assert bookkeeping["accepted_at"] == original["accepted_at"]
    assert bookkeeping["started_at"] == original["started_at"]
    content["product_identity"]["sha256"] = "b" * 64
    _write_yaml(workspace, "accepted-input.yaml", content)
    review_runtime.write_accepted_task_result(args)
    assert _stored(workspace)["data"]["accepted_at"] == later


@pytest.mark.parametrize("version", [1, 2, 3])
def test_same_product_unknown_observations_are_not_backfilled(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, version: int,
) -> None:
    args = _native_input(workspace)
    _binding(workspace, monkeypatch)
    content = yaml.safe_load(Path(args.content_file).read_text())
    old = {
        **content, "artifact_type": "accepted-task-result", "schema_version": version,
        "id": args.id, "plan_id": args.plan_id, "task_id": args.task_id,
        "product_sha256": content["product_identity"]["sha256"], "knowledge_action": "none",
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    if version >= 2:
        old["authority_identity"] = _task_authority(workspace)
    write_artifact(LEGACY_V12, "accepted-task-result", {"workspace_root": workspace},
                   old, state="active", bindings=BINDINGS)
    monkeypatch.setattr(review_runtime, "_utc_now", lambda: ACCEPT, raising=False)
    review_runtime.write_accepted_task_result(args)
    assert _stored(workspace)["data"].get("started_at") is None
    assert _stored(workspace)["data"].get("accepted_at") is None


def test_successor_native_navigation_preserves_exact_bindings(workspace: Path) -> None:
    args = _native_input(workspace)
    review_runtime.write_accepted_task_result(args)
    graph = documents.canonical_graph(args, root=workspace)
    records = [row for row in graph["artifacts"] if row["family"] == "accepted-task-result"]
    assert len(records) == 1
    assert records[0]["schema_version"] == 4
    assert records[0]["plan_id"] == BINDINGS["plan"]
    assert records[0]["task_id"] == BINDINGS["task"]
    assert records[0]["relationship_state"] == "resolved"
    assert not graph["diagnostics"]


def test_successor_accepted_result_settles_through_native_full_stage(
    workspace: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_orchestration_stage_lifecycle import _group, _semantic
    import outlines
    import plans
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)
    final = _group(workspace, version=2)
    accepted = _stored(workspace)["data"]
    semantic = {key: value for key, value in accepted.items()
                if key not in review_runtime.CURRENT_STRUCTURAL_FIELDS | review_runtime.ACCEPTED_STRUCTURAL_FIELDS}
    observed = review_runtime.write_accepted_task_result(_args(
        workspace, id="accepted-observed", plan_id="plan-stage5", task_id="task-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "observed-acceptance.yaml", semantic)),
    ))
    current = _semantic(final)
    current["accepted_results"] = [{"id": "accepted-observed", "task_id": "task-stage5", "sha256": observed["digest"]}]
    review_runtime.write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_write_yaml(workspace / ".work-bundle", "observed-final.yaml", current)),
    ))
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert json.loads(capsys.readouterr().out)["status"] == "settled-retained"
    parent = outlines._located_record(workspace, "outline-specification", "outline-program")
    assert parent["data"]["stages"][0]["disposition"] == "accepted"
    stored = read_artifact(CURRENT, "accepted-task-result", {"workspace_root": workspace},
                           identity="accepted-observed", state="active", bindings=BINDINGS)
    assert stored["data"]["schema_version"] == 4
    assert stored["data"]["accepted_at"] is not None


@pytest.mark.parametrize("field", ["started_at", "accepted_at"])
def test_observation_override_is_rejected_before_write(
    workspace: Path, field: str,
) -> None:
    args = _native_input(workspace)
    content = yaml.safe_load(Path(args.content_file).read_text())
    content[field] = ACCEPT
    _write_yaml(workspace, "accepted-input.yaml", content)
    with pytest.raises(SystemExit, match="structural field override"):
        review_runtime.write_accepted_task_result(args)
    assert not list(workspace.rglob("*.accepted-task-result.yaml"))


def _dependency_record(version: int):
    accepted = {
        "artifact_type": "accepted-task-result", "schema_version": version,
        "id": "accepted-peer", "plan_id": "plan-stage5", "task_id": "task-peer",
        "product_identity": {"kind": "worktree", "sha256": "1" * 64}, "product_sha256": "1" * 64,
        "executor_result": {"id": "result-peer", "sha256": "2" * 64}, "implementation_review": None,
        "validation_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."}, "knowledge_action": "none",
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    if version >= 2:
        accepted["authority_identity"] = {"id": "task-peer", "sha256": "3" * 64}
    return accepted


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_reads_are_unchanged_and_dependency_identity_is_preserved(
    workspace: Path, version: int,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    _set_primary_dependencies(workspace, ["task-peer"])
    accepted = _dependency_record(version)
    bindings = {"plan": "plan-stage5", "task": "task-peer"}
    written = write_artifact(LEGACY, "accepted-task-result", {"workspace_root": workspace},
                             accepted, state="active", bindings=bindings)
    path = Path(written["path"])
    before = path.read_bytes()
    stored = read_artifact(CURRENT, "accepted-task-result", {"workspace_root": workspace},
                           identity="accepted-peer", state="active", bindings=bindings)
    assert stored["data"] == accepted
    assert stored["digest"] == hashlib.sha256(before).hexdigest()
    assert path.read_bytes() == before
    # Captured from the unchanged v1/v2 byte-digest path before the v3 cutover.
    legacy_expected = {
        1: "ef3e6f74362a0fb61a5a6a891919b8f18bc67a0febc7992b04d55f287bbd734a",
        2: "45e30632999258016b158734e46c8df85ee78ccb9031f9a65fda490f6dfaa707",
    }[version]
    prior_carrier_expected = {
        1: "1e239c481a5fee167b069a958c91f6124fbbd7f98ecdbee8b4d04750b77b8466",
        2: "703b94ef20f294142a17bffe0d8c1ea370b72f9eb79efa478df5ad334d97307e",
    }[version]
    prior_owner_scoped_expected = {
        1: "43e2a9bc02ff67ca34ffe0deaa03e7da57bf11f96dd559b118c5034db8eb8957",
        2: "d8f872a6ec4a9156a5ade8a110fcee5e6fc6a218047c3d87f71423d280598226",
    }[version]
    assert review_runtime.task_authority_identity_is_current(
        workspace, "plan-stage5", "task-stage5", {"id": "task-stage5", "sha256": legacy_expected}
    )
    assert review_runtime.task_authority_identity_is_current(
        workspace, "plan-stage5", "task-stage5", {"id": "task-stage5", "sha256": prior_carrier_expected}
    )
    assert review_runtime.task_authority_identity_is_current(
        workspace, "plan-stage5", "task-stage5", {"id": "task-stage5", "sha256": prior_owner_scoped_expected}
    )
    current = _task_authority(workspace)
    assert current["sha256"] not in {legacy_expected, prior_carrier_expected, prior_owner_scoped_expected}
    assert review_runtime.task_authority_identity_is_current(workspace, "plan-stage5", "task-stage5", current)


def test_successor_timing_only_changes_exact_reference_not_dependency_authority(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    _set_primary_dependencies(workspace, ["task-peer"])
    accepted = {**_dependency_record(4), "started_at": START, "accepted_at": ACCEPT}
    accepted.pop("product_sha256", None)
    accepted.pop("knowledge_action", None)
    bindings = {"plan": "plan-stage5", "task": "task-peer"}
    first = write_artifact(CURRENT, "accepted-task-result", {"workspace_root": workspace},
                           accepted, state="active", bindings=bindings)
    authority = _task_authority(workspace)
    accepted.update(
        started_at="2026-10-09T01:00:00Z",
        accepted_at="2026-10-12T12:00:00Z",
        date_created="2026-10-01",
        last_updated="2026-10-12",
        knowledge_disposition={"action": "update", "reason": "Bookkeeping knowledge note."},
        semantic_model_disposition={"disposition": "amended", "rationale": "Synced model."},
    )
    second = write_artifact(CURRENT, "accepted-task-result", {"workspace_root": workspace},
                            accepted, state="active", bindings=bindings)
    assert first["digest"] != second["digest"]
    assert _task_authority(workspace) == authority
    assert review_runtime.task_authority_identity_is_current(workspace, "plan-stage5", "task-stage5", authority)
    # Product-bearing predecessor changes still invalidate downstream task authority.
    accepted["product_identity"]["sha256"] = "9" * 64
    write_artifact(CURRENT, "accepted-task-result", {"workspace_root": workspace},
                   accepted, state="active", bindings=bindings)
    assert _task_authority(workspace) != authority
    assert not review_runtime.task_authority_identity_is_current(workspace, "plan-stage5", "task-stage5", authority)
