"""Explicit selected conversion, pinned authority and transactional recovery."""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest
import yaml

from test_orchestration_plans import workspace, _args, _write_yaml, _plan_semantics
import plans
import flow_migration
from artifact_store import atomic_write_bytes, canonical_artifact_path, family_policy, family_variants, load_catalog, read_artifact, serialize_artifact, write_artifact
from flow_specs import source_records

CATALOG = flow_migration.CATALOG
LEGACY_CATALOG_V16 = Path(__file__).resolve().parents[1] / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v16.yaml"


def _seed_legacy_markdown(root: Path, family: str, data: dict, body: str, *, state: str = "active", bindings: dict | None = None) -> dict:
    policy = family_policy(load_catalog(LEGACY_CATALOG_V16), family)
    variant = next(v for v in family_variants(policy) if v["representation"] == "markdown-front-matter")
    path = canonical_artifact_path(variant, {"workspace_root": root}, identity=data["id"], state=state, bindings=bindings)
    atomic_write_bytes(path, serialize_artifact(variant, data, body))
    return read_artifact(CATALOG, family, {"workspace_root": root}, identity=data["id"], state=state, bindings=bindings)


@pytest.fixture(autouse=True)
def legacy_markdown_spec_stage4(workspace: Path) -> None:
    yaml_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    if yaml_path.exists():
        stored = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        yaml_path.unlink()
        legacy = {
            "artifact_type": "specification", "schema_version": 1, "id": stored["id"],
            "title": stored["title"], "project": stored["project"], "status": stored["status"],
            "date_created": stored["date_created"], "last_updated": stored["last_updated"],
            "purpose": stored["purpose"], "component": stored["component"], "version": stored["version"],
            "source_knowledge": stored["source_knowledge"], "related_handoffs": stored["related_handoffs"],
            "tags": stored["tags"], "execution_workspace": stored["execution_workspace"],
        }
        body = (
            "# Stage 4 source\n\n"
            "- **REQ-001A:** Preserve exact specification authority in the compiled task.\n"
            "- **AC-001:** The canonical YAML task compiles from structured plan authority.\n"
        )
        _seed_legacy_markdown(workspace, "specification", legacy, body)
        from artifact_store import rebuild_index
        rebuild_index(CATALOG, "specification", {"workspace_root": workspace})


def selected_request(root: Path) -> dict:
    record = read_artifact(CATALOG, "specification", {"workspace_root": root}, identity="spec-stage4", state="active")
    records = source_records(record["data"], record["body"])
    semantic = {
        "initial_user_purpose": "Preserve the selected legacy scope.",
        "requirement_breakdown": ["Retain supplied obligations in two explicit views"],
        "truth_basis": {"purpose": "Preserve scope", "as_is_evidence": ["Selected legacy source"],
                        "decision_authority": ["Supplied request"], "expected_delta": ["YAML representation"], "conflict_status": "clear"},
        "scope": {"read": [], "write": [], "effects": []},
        "obligations": [{"id": key, "kind": "acceptance" if key.startswith("AC-") else "requirement", "text": value}
                        for key, value in records.items()],
        "source_knowledge": [],
        "business_flow": {"source_basis": {"kind": "semantic-model", "model_id": "model-unavailable",
            "availability": "unavailable", "repository_ids": [], "summary": "Agent-mapped selected context; model history unavailable."},
            "nodes": [{"id": "behavior-selected", "title": "Selected behavior", "summary": "Preserve the supplied scope.",
                       "repository_ids": [], "obligation_ids": list(records)}]},
        "implementation_flow": {"nodes": [{"id": "action-selected", "title": "Selected solution", "summary": "Deliver the supplied behavior.",
            "repository_ids": [], "business_target_ids": ["behavior-selected"]}]},
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Existing scope is retained."},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Existing scope is retained."},
    }
    return {"items": [{"family": "specification", "id": "spec-stage4", "source_sha256": record["digest"],
                       "semantic": semantic, "obligation_mapping": {key: key for key in records}}]}


def paths(root):
    return (root / ".work-bundle/orchestration/spec/active/spec-stage4.spec.md",
            root / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml",
            root / ".work-bundle/orchestration/spec/index.jsonl")


@pytest.fixture(autouse=True)
def isolated_conversion_admission(monkeypatch):
    monkeypatch.setattr(flow_migration, "resolve_working_workspace", lambda _root: None)


def test_selected_conversion_dry_run_and_apply_preserve_identity_and_obligations(workspace):
    request = selected_request(workspace)
    source, target, index = paths(workspace)
    before = source.read_bytes(), index.read_bytes()
    preview = flow_migration.convert_selected(workspace, request)
    assert preview["dry_run"] is True and preview["items"][0]["status"] == "ready"
    assert (source.read_bytes(), index.read_bytes()) == before and not target.exists()
    applied = flow_migration.convert_selected(workspace, request, apply=True)
    assert applied["items"][0]["status"] == "converted"
    assert applied["items"][0]["write_effect"] == "applied"
    assert applied["items"][0]["index_effect"] == "rebuilt"
    assert target.exists() and not source.exists()
    record = read_artifact(CATALOG, "specification", {"workspace_root": workspace}, identity="spec-stage4", state="active")
    assert record["data"]["id"] == "spec-stage4" and record["data"]["status"] == "draft"
    assert set(source_records(record["data"])) == set(request["items"][0]["obligation_mapping"])
    assert not list(target.parent.glob(".*.flow-backup"))


@pytest.mark.parametrize("change", ["source", "mapping", "text", "destination", "duplicate-selection"])
def test_conversion_changed_inputs_and_collisions_refuse_before_mutation(workspace, change):
    request = selected_request(workspace)
    source, target, index = paths(workspace)
    if change == "source":
        source.write_bytes(source.read_bytes() + b"\nChanged after preview\n")
    elif change == "mapping":
        request["items"][0]["obligation_mapping"].pop("REQ-001A")
    elif change == "text":
        request["items"][0]["semantic"]["obligations"][0]["text"] += " Changed meaning."
    elif change == "destination":
        target.write_text("Occupied unrelated destination\n")
    else:
        request["items"].append(copy.deepcopy(request["items"][0]))
    before = source.read_bytes(), index.read_bytes(), target.read_bytes() if target.exists() else None
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert any(item["status"] == "blocked" for item in result["items"])
    assert (source.read_bytes(), index.read_bytes(), target.read_bytes() if target.exists() else None) == before


def test_declared_consumer_pins_legacy_bytes_without_forcing_reacceptance(workspace, tmp_path):
    request = selected_request(workspace)
    plan_input = _write_yaml(tmp_path / "plan.yaml", _plan_semantics())
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input)))
    source, target, _index = paths(workspace)
    before = source.read_bytes()
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["diagnostic"]["code"] == "conversion.pinned"
    assert source.read_bytes() == before and not target.exists()


@pytest.mark.parametrize("family,relative", [
    ("root-plan", "plan/active/plan-retained.plan.yaml"),
    ("task-plan", "plan/archived/task-plan-retained.task-plan.yaml"),
    ("outline-specification", "outline/active/outline-retained.outline.md"),
])
def test_unreadable_potential_consumer_refuses_only_selected_conversion(workspace, family, relative):
    request = selected_request(workspace)
    consumer = workspace / ".work-bundle/orchestration" / relative
    consumer.parent.mkdir(parents=True, exist_ok=True)
    consumer.write_text("unreadable: [\n")
    source, target, index = paths(workspace)
    before = source.read_bytes(), index.read_bytes(), consumer.read_bytes()
    result = flow_migration.convert_selected(workspace, request, apply=True)
    row = result["items"][0]
    assert row["status"] == "blocked"
    assert row["diagnostic"] == {"code": "conversion.reference-unavailable", "path": str(consumer), "family": family}
    assert (source.read_bytes(), index.read_bytes(), consumer.read_bytes()) == before
    assert not target.exists() and not list(source.parent.glob(".*.flow-backup"))


@pytest.mark.parametrize("family,relative,payload", [
    ("root-plan", "plan/active/plan-unrelated.plan.yaml", {"source_spec_id": "spec-unrelated"}),
    ("task-plan", "plan/active/task-plan-unrelated.task-plan.yaml", {"source_spec_id": None}),
    ("outline-specification", "outline/active/outline-unrelated.outline.md",
     {"stages": [{"specification_id": "spec-unrelated", "closure": {"retained": True}}]}),
])
def test_parsed_unrelated_binding_does_not_require_repair(workspace, family, relative, payload):
    request = selected_request(workspace)
    consumer = workspace / ".work-bundle/orchestration" / relative
    consumer.parent.mkdir(parents=True, exist_ok=True)
    content = yaml.safe_dump(payload)
    consumer.write_text("---\n" + content + "---\n" if family == "outline-specification" else content)
    before = consumer.read_bytes()
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["status"] == "converted"
    assert consumer.read_bytes() == before


def test_unavailable_matching_outline_stage_cannot_rule_out_retained_closure(workspace):
    request = selected_request(workspace)
    outline = workspace / ".work-bundle/orchestration/outline/active/outline-retained.outline.md"
    outline.parent.mkdir(parents=True, exist_ok=True)
    outline.write_text("---\nstages:\n- specification_id: spec-stage4\n---\n")
    source, target, index = paths(workspace)
    before = source.read_bytes(), index.read_bytes()
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["diagnostic"]["code"] == "conversion.reference-unavailable"
    assert (source.read_bytes(), index.read_bytes()) == before and not target.exists()


def test_interrupted_unapplied_write_restores_original_bytes(workspace, monkeypatch):
    request = selected_request(workspace)
    source, target, index = paths(workspace)
    before = source.read_bytes(), index.read_bytes()
    def interrupt(*args, **kwargs):
        raise RuntimeError("Injected writer interruption")
    monkeypatch.setattr(flow_migration, "write_artifact", interrupt)
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["status"] == "blocked"
    assert (source.read_bytes(), index.read_bytes()) == before and not target.exists()
    assert not list(source.parent.glob(".*.flow-backup"))


def test_cross_date_recovery_recognizes_completed_target_without_rewriting_it(workspace, monkeypatch):
    request = selected_request(workspace)
    source, target, _index = paths(workspace)
    original = source.read_bytes()
    writer = flow_migration.write_artifact
    monkeypatch.setattr(flow_migration, "now_date", lambda: "2026-11-15")
    def interrupt_after_apply(*args, **kwargs):
        writer(*args, **kwargs)
        raise RuntimeError("Interrupted after applied write, before backup cleanup")
    monkeypatch.setattr(flow_migration, "write_artifact", interrupt_after_apply)
    partial = flow_migration.convert_selected(workspace, request, apply=True)
    row = partial["items"][0]
    assert (row["status"], row["write_effect"]) == ("partial", "applied")
    backup = Path(row["recovery_source"])
    assert backup.read_bytes() == original and not source.exists()
    completed = target.read_bytes()
    monkeypatch.setattr(flow_migration, "now_date", lambda: "2026-11-16")
    monkeypatch.setattr(flow_migration, "write_artifact", writer)
    recovered = flow_migration.convert_selected(workspace, request, apply=True)
    assert recovered["items"][0]["status"] == "converted"
    assert recovered["items"][0]["write_effect"] == "already-applied"
    assert target.read_bytes() == completed and not backup.exists()


def test_index_failure_reports_applied_conversion_separately(workspace):
    request = selected_request(workspace)
    source, target, _index = paths(workspace)
    (source.parent / "spec-invalid.spec.md").write_text("Malformed unrelated candidate\n")
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["status"] == "converted"
    assert result["items"][0]["write_effect"] == "applied"
    assert result["items"][0]["index_effect"] == "stale"
    assert target.exists() and not source.exists()


def test_standalone_light_conversion_keeps_one_compact_record(workspace):
    data = {"artifact_type": "task-plan", "schema_version": 1, "id": "task-plan-small", "project": "demo",
            "title": "Bounded work", "source_spec_id": None, "status": "draft", "date_created": "2026-11-15",
            "last_updated": "2026-11-15", "outcome": None}
    old = _seed_legacy_markdown(workspace, "task-plan", data, "# Bounded work\n")
    spec_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.md"
    spec_before = spec_path.read_bytes()
    semantic = {"goal": "Bounded work", "truth_basis": {"purpose": "Bounded work", "as_is_evidence": ["Selected record"],
        "decision_authority": ["Supplied request"], "expected_delta": ["Retained YAML"], "conflict_status": "clear"},
        "methodology": {"method": "direct", "capabilities": []}, "scope": {"read": [], "write": [], "effects": []},
        "steps": [{"id": "step-one", "summary": "Perform the bounded change."}], "essential_checks": [],
        "stopping_conditions": ["Bounded outcome observed"], "knowledge_disposition": {"disposition": "not-needed", "rationale": "No new durable conclusion."}}
    request = {"items": [{"family": "task-plan", "id": data["id"], "source_sha256": old["digest"],
                           "semantic": semantic, "obligation_mapping": {}}]}
    result = flow_migration.convert_selected(workspace, request, apply=True)
    assert result["items"][0]["status"] == "converted"
    light = read_artifact(CATALOG, "task-plan", {"workspace_root": workspace}, identity=data["id"], state="active")
    assert light["data"]["source_spec_id"] is None and light["data"]["steps"] == semantic["steps"]
    assert spec_path.read_bytes() == spec_before
    assert not list((workspace / ".work-bundle/orchestration/plan").glob("**/*.task.yaml"))
