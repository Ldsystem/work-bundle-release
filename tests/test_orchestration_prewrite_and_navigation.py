from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
loaded_core = sys.modules.get("core")
loaded_core_path = Path(getattr(loaded_core, "__file__", "")) if loaded_core is not None else None
if loaded_core_path is not None and ORCHESTRATION not in loaded_core_path.parents:
    sys.modules.pop("core", None)
sys.path.insert(0, str(ORCHESTRATION))

import core  # noqa: E402
import documents  # noqa: E402
import doctor  # noqa: E402
import evaluation_identity  # noqa: E402
import plans  # noqa: E402
import specs  # noqa: E402
from test_orchestration_stage5_current_path import _write_finalization_case, workspace  # noqa: E402


def _args(workspace: Path, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "workspace_root": str(workspace),
        "project_root": None,
        "id": "plan-prewrite",
        "title": "Pre-write boundary",
        "purpose": "Reject invalid content without workspace mutation",
        "component": "orchestration",
        "version": "1.0",
        "content_file": "",
        "status": "draft",
        "filename": None,
        "source_spec_id": "spec-prewrite",
        "plan_id": None,
        "task_id": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _bind_clean_workspace(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, *modules: object
) -> None:
    for module in modules:
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: workspace)
        if hasattr(module, "resolve_working_workspace"):
            monkeypatch.setattr(module, "resolve_working_workspace", lambda _root: None)
        if hasattr(module, "orchestration_root"):
            monkeypatch.setattr(
                module,
                "orchestration_root",
                lambda _args: workspace / ".work-bundle/orchestration",
            )
        if hasattr(module, "rel"):
            monkeypatch.setattr(
                module,
                "rel",
                lambda path, _args: Path(path).resolve().relative_to(workspace).as_posix(),
            )


def test_invalid_specification_and_plan_inputs_do_not_mutate_clean_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _bind_clean_workspace(monkeypatch, workspace, core, specs, plans)

    invalid_spec = tmp_path / "invalid-spec.yaml"
    invalid_spec.write_text("id: caller-owned\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="structural field override"):
        specs.cmd_write_spec(
            _args(workspace, id="spec-prewrite", content_file=str(invalid_spec))
        )
    assert not (workspace / ".work-bundle").exists()

    invalid_plan = tmp_path / "invalid-plan.yaml"
    invalid_plan.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        plans,
        "read_artifact",
        lambda *_args, **_kwargs: {"data": {"status": "verified"}},
    )
    with pytest.raises(SystemExit, match="schema validation failed"):
        plans.cmd_write_plan(_args(workspace, content_file=str(invalid_plan)))
    assert not (workspace / ".work-bundle").exists()


def test_initialization_creates_canonical_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(
        core,
        "orchestration_root",
        lambda _args: workspace / ".work-bundle/orchestration",
    )

    core.init_dirs(_args(workspace))

    root = workspace / ".work-bundle/orchestration"
    for current in (
        "spec/active",
        "plan/active",
        "result/executor/active",
        "result/accepted/active",
        "review/implementation/active",
        "review/final/active",
    ):
        assert (root / current).is_dir()


def test_current_specification_and_plan_writes_create_only_canonical_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _bind_clean_workspace(monkeypatch, workspace, core, specs, plans)
    spec_input = tmp_path / "spec.yaml"
    spec_input.write_text(
        yaml.safe_dump({
            "project": "demo", "source_knowledge": [], "related_handoffs": [],
            "tags": ["current"],
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
            "initial_user_purpose": "Current specification",
            "requirement_breakdown": ["REQ-001"],
            "truth_basis": {
                "purpose": "Current specification", "as_is_evidence": ["Fixture"],
                "decision_authority": ["none-relevant"], "expected_delta": ["Stored"],
                "conflict_status": "clear",
            },
            "scope": {"read": ["scripts/"], "write": ["scripts/"], "effects": ["Fixture"]},
            "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Store current plan."}],
            "business_flow": {
                "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
                "nodes": [{"id": "bf-pre", "title": "Pre", "summary": "Pre", "repository_ids": []}],
            },
            "implementation_flow": {
                "nodes": [{"id": "if-pre", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-pre"]}],
            },
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        }, sort_keys=False),
        encoding="utf-8",
    )
    specs.cmd_write_spec(
        _args(
            workspace,
            id="spec-prewrite",
            content_file=str(spec_input),
            status="verified",
        )
    )
    plan_input = tmp_path / "plan.yaml"
    plan_input.write_text(
        yaml.safe_dump(
            {
                "source_coverage": [
                    {
                        "source_id": "REQ-001",
                        "obligation_kind": "requirement",
                        "phase_ids": ["phase-prewrite"],
                    }
                ],
                "authority": {"decision": "source specification"},
                "strategy": {"summary": "one phase"},
                "phase_index": [{"id": "phase-prewrite", "order": 1}],
                "dependency_graph": {},
                "risks": [],
                "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
                "completion_criteria": ["The current plan is stored."],
                "knowledge_base_update": {"action": "none"},
                "semantic_loop": {"result": "converged"},
                "execution_workspace": {
                    "isolation": "existing",
                    "profile": "default",
                    "cleanup": "manual",
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input)))

    root = workspace / ".work-bundle/orchestration"
    assert (root / "spec/active/spec-prewrite.spec.yaml").is_file()
    assert (root / "plan/active/plan-prewrite.plan.yaml").is_file()


def test_initialization_manifest_provisions_current_stores_only() -> None:
    manifest = yaml.safe_load(
        (REPO_ROOT / "references/wb-initialize-project-default-work-bundle-tree.yaml").read_text(
            encoding="utf-8"
        )
    )
    roots = set(manifest["roots"])
    for current in (
        ".work-bundle/orchestration/result/executor/active",
        ".work-bundle/orchestration/result/accepted/active",
        ".work-bundle/orchestration/review/implementation/active",
        ".work-bundle/orchestration/review/final/active",
    ):
        assert current in roots


def test_doctor_policies_match_runtime_writers_and_navigation() -> None:
    current = doctor.load_catalog(doctor.CATALOG)
    planning = plans.load_catalog(plans.CATALOG_PATH)
    navigation = documents.load_catalog(documents.CATALOG)
    for family in plans.PLAN_FAMILIES:
        assert doctor.family_policy(current, family) == plans.family_policy(planning, family)
    assert current["families"] == navigation["families"]


def test_knowledge_migration_command_is_public() -> None:
    help_result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/ks.py"), "--help"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "relocate-perspectives" in help_result.stdout


def test_evaluation_observation_exclusions_use_current_result_and_review_stores() -> None:
    roots = set(evaluation_identity.OBSERVATION_ARTIFACT_ROOTS)
    assert ".work-bundle/orchestration/result/" in roots
    assert ".work-bundle/orchestration/review/" in roots


def test_orchestration_rules_match_required_structure_and_index_metadata() -> None:
    import hashlib

    rule_ids = (
        "orch-handoff-required",
        "orch-orchestration-boundary",
        "orch-review-completion",
    )
    index = yaml.safe_load((REPO_ROOT / "rules/index.yaml").read_text(encoding="utf-8"))
    entries = {entry["id"]: entry for entry in index["rules"]}
    for rule_id in rule_ids:
        path = REPO_ROOT / "rules/orchestration" / f"{rule_id}.md"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n")
        end = text.index("\n---\n", 4)
        front_matter = yaml.safe_load(text[4:end])
        assert front_matter["enforcement"] == "mandatory"
        for section in ("Purpose", "Must", "Must Not"):
            assert f"## {section}" in text
        expected_checksum = hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()[:12]
        assert entries[rule_id] == {
            "id": rule_id,
            "path": f"orchestration/{rule_id}.md",
            "applies_when": front_matter["applies_when"],
            "enforcement": front_matter["enforcement"],
            "load": front_matter["load"],
            "requires": front_matter["requires"],
            "checksum": expected_checksum,
        }


def test_public_navigation_uses_current_executor_result_names_and_fields(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    _write_finalization_case(workspace)
    _bind_clean_workspace(monkeypatch, workspace, core, documents)

    documents.cmd_state(_args(workspace))
    state = json.loads(capsys.readouterr().out)
    assert state["executor_results"] == {"implemented": 1}
    result = next(row for row in state["artifacts"] if row["family"] == "executor-result")
    assert result["id"] == "result-stage5"
    assert result["state"] == "active"
    assert result["relationship_state"] == "resolved"

    documents.cmd_next_action_candidates(_args(workspace))
    actions = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [action for action in actions if action["action"] == "review-executor-result"] == [{
        "action": "review-executor-result",
        "executor_result_id": "result-stage5",
        "reason": "active executor result exists",
    }]
