"""TDD regressions for phase-to-task allocation inheritance, upstream flow contracts, and guarded peer matching."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = ROOT / "scripts/orchestration"
loaded_core = sys.modules.get("core")
loaded_core_path = Path(getattr(loaded_core, "__file__", "")) if loaded_core is not None else None
if loaded_core_path is not None and ORCHESTRATION not in loaded_core_path.parents:
    sys.modules.pop("core", None)
sys.path.insert(0, str(ORCHESTRATION))

import execution_context  # noqa: E402
import flow_specs  # noqa: E402
import plans  # noqa: E402
import review_identity  # noqa: E402
from artifact_store import write_artifact  # noqa: E402
from test_orchestration_plans import _args, _create_tree, _write_yaml, workspace  # noqa: E402
from test_semantic_flow_authority import CATALOG, _flow_tree, flow_spec  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Phase-to-task rule/skill inheritance and non-shadowing merge (REQ-4)
# ---------------------------------------------------------------------------


def test_brief_inherits_phase_rules_and_skills_and_task_overrides_requirement(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plan_path, task_path, _spec = _flow_tree(workspace, tmp_path)
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)

    phase_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml"
    phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    phase["allocated_rules"] = [
        "phase-only-rule",
        {"id": "shared-rule", "requirement": "Phase shared requirement"},
        {"id": "phase-preserved-rule", "requirement": "Keep phase requirement when task repeats bare ID"},
    ]
    phase["allocated_skills"] = [
        "phase-str-skill",
        {"name": "phase-name-skill"},
        {"id": "phase-id-skill"},
        "shared-skill",
    ]
    write_artifact(CATALOG, "phase", {"workspace_root": workspace}, phase, state="active", bindings={"plan": "plan-stage4"})

    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task["allocated_rules"] = [
        {"id": "shared-rule", "requirement": "Task override requirement"},
        "phase-preserved-rule",
        {"name": "task-name-rule", "requirement": "Task named requirement"},
        "task-bare-rule",
    ]
    task["allocated_skills"] = [
        "task-str-skill",
        {"name": "task-name-skill"},
        {"id": "task-id-skill"},
        "shared-skill",
    ]
    task["methodology"] = {
        "primary": "tdd",
        "skills": ["meth-skill", "shared-skill"],
        "required_skills": ["meth-required-skill"],
    }
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, task,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    brief = execution_context.static_task_brief(workspace, task_path)
    assert brief["allocated_rules"] == [
        {"id": "phase-only-rule", "requirement": "Apply this allocated rule."},
        {"id": "shared-rule", "requirement": "Task override requirement"},
        {"id": "phase-preserved-rule", "requirement": "Keep phase requirement when task repeats bare ID"},
        {"id": "task-name-rule", "requirement": "Task named requirement"},
        {"id": "task-bare-rule", "requirement": "Apply this allocated rule."},
    ]
    assert brief["capability_projection"]["rules"] == [
        {"id": row["id"], "reason": row["requirement"]} for row in brief["allocated_rules"]
    ]
    expected_skills = [
        "meth-skill",
        "shared-skill",
        "meth-required-skill",
        "phase-str-skill",
        "phase-name-skill",
        "phase-id-skill",
        "task-str-skill",
        "task-name-skill",
        "task-id-skill",
    ]
    assert brief["methodology"]["skills"] == expected_skills
    assert [row["id"] for row in brief["capability_projection"]["skills"]] == expected_skills


@pytest.mark.parametrize("owner", ["phase", "task"])
@pytest.mark.parametrize("bad_entry", ["", "   ", {}, {"id": ""}, {"id": "   "}, {"requirement": "missing id"}, 123, None])
def test_brief_fails_fast_on_malformed_or_empty_allocated_rules(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner: str, bad_entry: object,
) -> None:
    _plan_path, task_path, _spec = _flow_tree(workspace, tmp_path)
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    if owner == "phase":
        phase_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml"
        phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
        phase["allocated_rules"] = [bad_entry]
        write_artifact(CATALOG, "phase", {"workspace_root": workspace}, phase, state="active", bindings={"plan": "plan-stage4"})
    else:
        task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
        task["allocated_rules"] = [bad_entry]
        write_artifact(
            CATALOG, "task", {"workspace_root": workspace}, task,
            state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
        )
    with pytest.raises(SystemExit, match="Invalid allocated_rules entry"):
        execution_context.static_task_brief(workspace, task_path)


# ---------------------------------------------------------------------------
# 2. flow_specs.selected_context() external upstream_contracts & relations (REQ-5)
# ---------------------------------------------------------------------------


def test_selected_context_emits_external_upstream_contracts_and_touching_relations_ids_only() -> None:
    spec = flow_spec()
    # Add an external upstream node with inline obligation text that must NOT leak
    spec["business_flow"]["nodes"].append({
        "id": "bf-external-upstream",
        "kind": "capability",
        "title": "External Upstream Producer",
        "summary": "Produces a contract consumed downstream.",
        "semantic_state": "proposed",
        "obligations": [
            {"id": "CON-901", "kind": "constraint", "text": "SECRET UPSTREAM OBLIGATION TEXT"},
        ],
        "outputs": [
            {
                "id": "upstream-bundle",
                "description": "Typed upstream contract bundle",
                "obligation_ids": ["CON-901"],
            }
        ],
    })
    # Add an unrelated node and relation that must NOT appear
    spec["business_flow"]["nodes"].append({
        "id": "bf-unrelated-other",
        "kind": "capability",
        "title": "Unrelated Node",
        "summary": "Unrelated branch.",
        "semantic_state": "existing",
    })
    spec["business_flow"]["relations"].append({
        "id": "rel-unrelated",
        "source_id": "bf-external-upstream",
        "target_id": "bf-unrelated-other",
        "kind": "depends-on",
    })
    spec["business_flow"]["relations"].append({
        "id": "rel-touching-bf",
        "source_id": "bf-external-upstream",
        "target_id": "behavior-check-retry",
        "kind": "triggers",
    })
    # Selected nodes: behavior-check-retry + action-contract
    # Both consume bf-external-upstream:upstream-bundle (must deduplicate),
    # and action-contract also consumes behavior-check-retry's output (intra-selected, must exclude)
    retry = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-check-retry")
    retry["inputs"] = [{
        "description": "Upstream bundle into retry",
        "from": {"node_id": "bf-external-upstream", "output_id": "upstream-bundle"},
        "obligation_ids": ["CON-901"],
    }]
    retry["outputs"] = [{
        "id": "retry-internal-out",
        "description": "Internal selected output",
        "obligation_ids": ["REQ-001A"],
    }]
    action = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    action["inputs"] = [
        {
            "description": "Duplicate ref to external upstream bundle",
            "from": {"node_id": "bf-external-upstream", "output_id": "upstream-bundle"},
        },
        {
            "description": "Intra-selected ref should not appear in upstream_contracts",
            "from": {"node_id": "behavior-check-retry", "output_id": "retry-internal-out"},
        },
    ]
    spec["implementation_flow"]["relations"].append({
        "id": "rel-touching-if",
        "source_id": "action-contract",
        "target_id": "bf-external-upstream",
        "kind": "implements",
    })

    ctx = flow_specs.selected_context(spec, ["behavior-check-retry", "action-contract"])
    assert ctx["role"] == "context"
    assert ctx["upstream_contracts"] == [{
        "node_id": "bf-external-upstream",
        "node_title": "External Upstream Producer",
        "output_id": "upstream-bundle",
        "description": "Typed upstream contract bundle",
        "obligation_ids": ["CON-901"],
    }]
    assert "SECRET UPSTREAM OBLIGATION TEXT" not in json.dumps(ctx)
    relation_ids = {rel["id"] for rel in ctx["relations"]}
    assert "rel-touching-bf" in relation_ids
    assert "rel-touching-if" in relation_ids
    assert "rel-unrelated" not in relation_ids


# ---------------------------------------------------------------------------
# 3. Guarded contract-token extraction, plans._mechanically_affected_tasks,
#    and review_identity backward-compatible projection (REQ-5, CON-5, API-2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("if-wb-outline-v3-contract-and-store:outline-v3-contract-and-runtime", {"if-wb-outline-v3-contract-and-store:outline-v3-contract-and-runtime"}),
    ("Consumes bf-core:api-schema and API-2.", {"bf-core:api-schema", "API-2"}),
    ("Produces CTR-001 (v3 outline contract)", {"CTR-001"}),
    ("Implements IFACE-store-1 and CON-5", {"IFACE-store-1", "CON-5"}),
    ("https://example.com/api/v1", set()),
    ("http://localhost:8080/health", set()),
    ("ssh://git@github.com/org/repo", set()),
    ("file:///tmp/schema.yaml", set()),
    ("localhost:8080", set()),
    ("db.internal:5432", set()),
    ("127.0.0.1:3000", set()),
    ("label: text", set()),
    ("Note: consumes upstream schema", set()),
    ("mailto:ops@example.com", set()),
    ("urn:example:animal", set()),
    ("git@github.com:org/repo.git", set()),
    ("src/app.py:42", set()),
    ("MYAPI-1 and foo-CTR-1", set()),
])
def test_extract_interface_contract_tokens_positive_and_negative_guards(text: str, expected: set[str]) -> None:
    assert review_identity.extract_interface_contract_tokens(text) == expected


def test_interface_contract_tokens_ignores_external_targets_and_non_strings() -> None:
    interfaces = {
        "consumes": ["Consumes CTR-001", {"non_string": "API-999"}],
        "produces": ["node-a:out-1"],
        "external_targets": [
            {"target": "remote.dev.linux", "note": "CTR-999 node-z:out-z API-777"},
            "CTR-888 node-y:out-y",
        ],
    }
    assert review_identity.interface_contract_tokens(interfaces) == {"CTR-001", "node-a:out-1"}


def _write_two_peer_tasks_plan(
    workspace: Path,
    tmp_path: Path,
    *,
    task_specs: list[dict],
) -> Path:
    plan_path, base_task_path, _spec = _flow_tree(workspace, tmp_path)
    base_task = yaml.safe_load(base_task_path.read_text(encoding="utf-8"))
    phase_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml"
    phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    base_task_path.unlink()

    phase["task_index"] = []
    for order, spec_row in enumerate(task_specs, 1):
        row = copy.deepcopy(base_task)
        row.update({
            "id": spec_row["id"],
            "name": spec_row.get("name", spec_row["id"]),
            "order": order,
            "depends_on": list(spec_row.get("depends_on", [])),
            "source_ids": list(spec_row.get("source_ids", base_task["source_ids"])),
            "source_obligations": list(spec_row.get("source_obligations", base_task["source_obligations"])),
            "target_files": list(spec_row.get("target_files", [f"src/{spec_row['id']}.py"])),
            "interfaces": copy.deepcopy(spec_row["interfaces"]),
        })
        write_artifact(
            CATALOG, "task", {"workspace_root": workspace}, row,
            state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
        )
        phase["task_index"].append({"id": row["id"], "order": order})
    write_artifact(
        CATALOG, "phase", {"workspace_root": workspace}, phase,
        state="active", bindings={"plan": "plan-stage4"},
    )
    return plan_path


def test_mechanically_affected_tasks_matches_canonical_tokens_and_rejects_false_positives(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    _write_two_peer_tasks_plan(
        workspace,
        tmp_path,
        task_specs=[
            {
                "id": "task-alpha",
                "source_ids": ["REQ-001"],
                "source_obligations": [{"source_id": "REQ-001", "semantic": "REQ-001: Keep semantic flow canonical"}],
                "interfaces": {
                    "consumes": [],
                    "produces": ["if-core:outline-bundle (v3)", "CTR-001: outline schema"],
                    "external_targets": [],
                },
            },
            {
                "id": "task-beta",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["Consumes if-core:outline-bundle"],
                    "produces": [],
                    "external_targets": [],
                },
            },
            {
                "id": "task-gamma",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["CTR-001"],
                    "produces": [],
                    "external_targets": [],
                },
            },
            {
                "id": "task-noise-a",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["http://localhost:8080/a", "label: text one"],
                    "produces": ["db-host:5432"],
                    "external_targets": [{
                        "target_id": "remote.dev.a",
                        "permitted_actions": ["run"],
                        "purpose": "Check CTR-001 if-core:outline-bundle on host A",
                    }],
                },
            },
            {
                "id": "task-noise-b",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["http://localhost:8080/b", "label: text two"],
                    "produces": ["db-host:5433"],
                    "external_targets": [{
                        "target_id": "remote.dev.b",
                        "permitted_actions": ["run"],
                        "purpose": "Check CTR-001 if-core:outline-bundle on host B",
                    }],
                },
            },
        ],
    )
    tasks = plans._current_plan_tasks(_args(workspace), "plan-stage4")
    affected_alpha = plans._mechanically_affected_tasks(_args(workspace), tasks["task-alpha"])
    assert affected_alpha == ["task-alpha", "task-beta", "task-gamma"]

    # Noise tasks do NOT match task-alpha or each other via URLs/ports/prose/external_targets
    affected_noise = plans._mechanically_affected_tasks(_args(workspace), tasks["task-noise-a"])
    assert "task-alpha" not in affected_noise
    assert "task-noise-a" in affected_noise


def test_review_identity_token_matching_and_historical_exact_string_hash_retention(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_two_peer_tasks_plan(
        workspace,
        tmp_path,
        task_specs=[
            {
                "id": "task-producer",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": [],
                    "produces": ["CTR-001: pure-YAML outline contract"],
                    "external_targets": [],
                },
            },
            {
                "id": "task-consumer",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["Consumes CTR-001 from producer"],
                    "produces": [],
                    "external_targets": [],
                },
            },
            {
                "id": "task-unrelated",
                "source_ids": ["REQ-001A"],
                "source_obligations": [{"source_id": "REQ-001A", "semantic": "REQ-001A: Retry stays observable"}],
                "interfaces": {
                    "consumes": ["http://localhost:8080/status", "label: text"],
                    "produces": [],
                    "external_targets": [{
                        "target_id": "remote.dev.a",
                        "permitted_actions": ["run"],
                        "purpose": "Inspect CTR-001 remotely",
                    }],
                },
            },
        ],
    )
    identities = review_identity._task_authority_identities(workspace, "plan-stage4", "task-producer")
    current_token_id = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-producer")
    assert identities[0] == current_token_id
    # Token-aware projection differs from exact-string-only prior projection, and BOTH are retained
    assert len(identities) >= 3
    prior_exact_id = identities[-1]
    assert prior_exact_id != current_token_id
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-producer", current_token_id) is True
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-producer", prior_exact_id) is True
    assert review_identity.task_authority_identity_is_current(
        workspace, "plan-stage4", "task-producer", {"id": "task-producer", "sha256": "0" * 64},
    ) is False

    # Mutating the token-matched peer consumer changes the token-aware identity
    # while leaving the pre-Task-2 exact-string-only identity unchanged!
    consumer_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-consumer.task.yaml"
    consumer = yaml.safe_load(consumer_path.read_text(encoding="utf-8"))
    consumer["interfaces"]["consumes"] = ["Consumes CTR-001 updated"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, consumer,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    updated_token_id = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-producer")
    assert updated_token_id != current_token_id
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-producer", prior_exact_id) is True

    # Mutating task-unrelated (only shares external_targets dict mention of CTR-001) does NOT change task-producer identity
    unrelated_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-unrelated.task.yaml"
    unrelated = yaml.safe_load(unrelated_path.read_text(encoding="utf-8"))
    unrelated["interfaces"]["external_targets"] = [{
        "target_id": "remote.dev.a",
        "permitted_actions": ["run"],
        "purpose": "Inspect CTR-001 remotely updated",
    }]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, unrelated,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-producer") == updated_token_id
