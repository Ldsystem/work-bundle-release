"""TDD regressions for phase-to-task allocation inheritance, upstream flow contracts, and guarded peer matching."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

import jsonschema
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
    assert brief["schema_version"] == 2
    assert brief["phase_id"] == "phase-stage4"
    assert brief["target_symbols"] == ["_task_context"]
    for removed in ("capability_projection", "semantic_authority", "requirements", "constraints"):
        assert removed not in brief
    assert brief["allocated_rules"] == [
        {"id": "phase-only-rule", "requirement": "Apply this allocated rule."},
        {"id": "shared-rule", "requirement": "Task override requirement"},
        {"id": "phase-preserved-rule", "requirement": "Keep phase requirement when task repeats bare ID"},
        {"id": "task-name-rule", "requirement": "Task named requirement"},
        {"id": "task-bare-rule", "requirement": "Apply this allocated rule."},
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
        ev_cap = row.get("evidence_capability")
        if isinstance(ev_cap, dict):
            for inv in ev_cap.get("invariants", []):
                if isinstance(inv, dict):
                    inv["task_id"] = row["id"]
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


# ---------------------------------------------------------------------------
# 4. Outline projection, exact-pinned accepted_dependencies, write-only
#    fencing, and credential guards across all v2 projected fields
# ---------------------------------------------------------------------------


_BRIEF_V2_SCHEMA = json.loads(
    (ROOT / "references/assets/orchestration/contract/compiled-task-brief-v2.schema.json").read_text(encoding="utf-8")
)


def _assert_v2_schema(envelope: dict) -> None:
    jsonschema.Draft202012Validator(_BRIEF_V2_SCHEMA).validate(envelope)


def _bind_portable_v4_workspace(workspace: Path, repo_ids: list[str]) -> None:
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-brief-test", "slug": "brief-test", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": rid,
                "role": "source",
                "remote": {"canonical": f"https://example.invalid/{rid}.git"},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": rid},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
            for rid in repo_ids
        ],
    }
    (workspace / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    for rid in repo_ids:
        (workspace / rid).mkdir(parents=True, exist_ok=True)


def test_brief_inherits_outline_root_stage_phase_task_allocations_and_outline_context(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plan_path, task_path, _spec = _flow_tree(workspace, tmp_path)
    _bind_portable_v4_workspace(workspace, ["repo-main", "repo-other"])
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)

    outline_doc = {
        "artifact_type": "outline-specification",
        "schema_version": 3,
        "id": "outline-focus",
        "title": "Focus Outline",
        "purpose": "Verify outline inheritance into compiled v2 briefs.",
        "project": "demo",
        "status": "verified",
        "date_created": "2026-12-12",
        "last_updated": "2026-12-12",
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Emit slim v2 task briefs."}],
        "boundaries": [{"id": "CON-001", "statement": "Keep runtime sidecar-free."}],
        "allocated_rules": ["outline-root-rule", "shared-rule"],
        "allocated_skills": ["outline-root-skill", "shared-skill"],
        "business_flow_outline": [
            {
                "id": "FLOW-001",
                "title": "Compile slim brief",
                "kind": "primary",
                "steps": ["Resolve outline stage", "Emit v2 brief"],
                "stage_ids": ["stage-first"],
            }
        ],
        "modules": [
            {
                "id": "MOD-compiler",
                "title": "Brief Compiler",
                "responsibility": "Own execution_context brief compilation.",
                "owns": ["scripts/orchestration/execution_context.py"],
                "excludes": [
                    "scripts/orchestration/outlines.py",
                    "cross-stage task scheduling",
                    "repo-other/src/ui.ts",
                ],
                "repository_id": "repo-main",
            },
            {
                "id": "MOD-gui",
                "title": "GUI Adapter",
                "responsibility": "Render v2 brief read-only.",
                "owns": ["src/components/StructuredYamlView.tsx"],
                "excludes": ["server/legacy.ts"],
                "repository_id": "repo-other",
            },
        ],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "schema",
                "owner_stage_id": "stage-first",
                "consumer_stage_ids": ["stage-second"],
                "producer_module_id": "MOD-compiler",
                "consumer_module_ids": ["MOD-gui"],
                "statement": "task-brief.yaml adheres to compiled-task-brief-v2.",
                "source_ids": ["OUT-001"],
            }
        ],
        "stages": [
            {
                "id": "stage-first",
                "title": "Compiler Stage",
                "intended_outcome": "Compile slim v2 briefs.",
                "source_ids": ["OUT-001", "CON-001"],
                "disposition": "selected",
                "reason": None,
                "specification_id": "spec-stage4",
                "execution_path": "full",
                "closure": None,
                "produces_contract_ids": ["CTR-001"],
                "consumes_contract_ids": [],
                "allocated_rules": ["outline-stage-rule"],
                "allocated_skills": ["outline-stage-skill"],
            },
            {
                "id": "stage-second",
                "title": "GUI Stage",
                "intended_outcome": "Render v2 briefs.",
                "source_ids": ["OUT-001"],
                "disposition": "proposed",
                "reason": None,
                "specification_id": None,
                "execution_path": "full",
                "closure": None,
                "produces_contract_ids": [],
                "consumes_contract_ids": ["CTR-001"],
                "allocated_rules": ["stage-two-only-rule"],
                "allocated_skills": ["stage-two-only-skill"],
            },
        ],
        "completion": {"state": "open", "summary": None},
    }
    write_artifact(CATALOG, "outline-specification", {"workspace_root": workspace}, outline_doc, state="active")

    phase_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml"
    phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    phase["allocated_rules"] = [{"id": "shared-rule", "requirement": "Phase refined shared rule."}]
    phase["allocated_skills"] = ["phase-skill"]
    write_artifact(CATALOG, "phase", {"workspace_root": workspace}, phase, state="active", bindings={"plan": "plan-stage4"})

    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task["source_files"] = ["repo-main/scripts/orchestration/execution_context.py"]
    task["target_files"] = ["repo-main/scripts/orchestration/execution_context.py"]
    task["validation"][0]["process"]["repository_id"] = "repo-main"
    task["allocated_rules"] = [{"id": "task-rule", "requirement": "Task explicit requirement."}]
    task["allocated_skills"] = ["task-skill", "shared-skill"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, task,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    brief_path = execution_context.build_task_brief(
        argparse.Namespace(workspace_root=str(workspace), task=str(task_path), _resolved_root=str(workspace))
    )
    loaded = yaml.safe_load(brief_path.read_text(encoding="utf-8"))
    _assert_v2_schema(loaded)
    tb = loaded["task_brief"]

    assert [r["id"] for r in tb["allocated_rules"]] == [
        "outline-root-rule",
        "shared-rule",
        "outline-stage-rule",
        "task-rule",
    ]
    assert next(r for r in tb["allocated_rules"] if r["id"] == "shared-rule")["requirement"] == "Phase refined shared rule."
    assert "stage-two-only-rule" not in {r["id"] for r in tb["allocated_rules"]}
    assert tb["methodology"]["skills"] == [
        "outline-root-skill",
        "shared-skill",
        "outline-stage-skill",
        "dev-test-driven-development",
        "phase-skill",
        "task-skill",
    ]
    assert "stage-two-only-skill" not in tb["methodology"]["skills"]

    oc = tb["outline_context"]
    assert oc["outline_id"] == "outline-focus"
    assert oc["stage_id"] == "stage-first"
    assert oc["contracts"][0]["id"] == "CTR-001"
    assert oc["contracts"][0]["role"] == "produces"
    assert oc["contracts"][0]["statement"] == "task-brief.yaml adheres to compiled-task-brief-v2."
    assert [m["id"] for m in oc["modules"]] == ["MOD-compiler"]
    assert oc["modules"][0]["owns"] == ["scripts/orchestration/execution_context.py"]
    assert "scripts/orchestration/outlines.py" in oc["modules"][0]["excludes"]
    # Valid repo-local MOD-*.excludes enters files.forbidden; prose and other-repo paths are filtered out.
    assert "repo-main/scripts/orchestration/outlines.py" in tb["files"]["forbidden"]
    assert not any("scheduling" in p for p in tb["files"]["forbidden"])
    assert not any("repo-other" in p or "legacy.ts" in p for p in tb["files"]["forbidden"])


def test_brief_exact_pinned_accepted_dependencies_and_graceful_fallback(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    _write_two_peer_tasks_plan(
        workspace,
        tmp_path,
        task_specs=[
            {
                "id": "task-dep-pinned",
                "interfaces": {"consumes": [], "produces": ["CTR-001"], "external_targets": []},
                "target_files": ["src/dep_pinned.py"],
            },
            {
                "id": "task-dep-tampered",
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
                "target_files": ["src/dep_tampered.py"],
            },
            {
                "id": "task-dep-missing",
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
                "target_files": ["src/dep_missing.py"],
            },
            {
                "id": "task-dep-archived-only",
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
                "target_files": ["src/dep_archived.py"],
            },
            {
                "id": "task-consumer",
                "depends_on": ["task-dep-pinned", "task-dep-tampered", "task-dep-missing", "task-dep-archived-only"],
                "interfaces": {"consumes": ["CTR-001"], "produces": [], "external_targets": []},
                "target_files": ["src/consumer.py"],
            },
        ],
    )

    def _exec_result_payload(tid: str, rid: str, summary: str, change_path: str) -> dict:
        return {
            "artifact_type": "executor-result",
            "schema_version": 2,
            "id": rid,
            "plan_id": "plan-stage4",
            "phase_id": "phase-stage4",
            "task_id": tid,
            "result_state": "implemented",
            "summary": summary,
            "changes": [{"path": change_path, "summary": f"Updated {change_path}"}],
            "validation_observations": [{"id": "VAL-001", "result": "passed", "summary": "ok"}],
            "unresolved_product_blockers": [],
            "task_fit": {"status": "complete", "summary": "Fits task"},
            "repository_observations": {},
            "codegraph_observations": {},
            "delegation": {},
            "knowledge_disposition": {"action": "none", "reason": "No note update"},
            "date_created": "2026-12-12",
            "last_updated": "2026-12-12",
        }

    pinned_exec = write_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace},
        _exec_result_payload("task-dep-pinned", "result-pinned", "Exact pinned summary.", "src/dep_pinned.py"),
        state="reviewed", bindings={"plan": "plan-stage4", "task": "task-dep-pinned"},
    )
    tampered_exec = write_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace},
        _exec_result_payload("task-dep-tampered", "result-tampered", "Original summary.", "src/dep_tampered.py"),
        state="reviewed", bindings={"plan": "plan-stage4", "task": "task-dep-tampered"},
    )
    # Tamper with on-disk file AFTER pinning its digest so sha256 mismatches!
    Path(tampered_exec["path"]).write_text(
        Path(tampered_exec["path"]).read_text(encoding="utf-8").replace("Original summary.", "Tampered unpinned summary."),
        encoding="utf-8",
    )

    def _write_accepted(tid: str, acc_id: str, exec_id: str, exec_sha: str, state: str = "active") -> None:
        write_artifact(
            CATALOG, "accepted-task-result", {"workspace_root": workspace},
            {
                "artifact_type": "accepted-task-result",
                "schema_version": 3,
                "id": acc_id,
                "plan_id": "plan-stage4",
                "task_id": tid,
                "authority_identity": {"id": tid, "sha256": "1" * 64},
                "product_identity": {"kind": "commit", "sha256": "2" * 64},
                "product_sha256": "2" * 64,
                "executor_result": {"id": exec_id, "sha256": exec_sha},
                "implementation_review": None,
                "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Verified"}],
                "unresolved_material_defects": [],
                "knowledge_disposition": {"action": "none", "reason": "No delta"},
                "knowledge_action": "none",
                "accepted_at": "2026-12-12T10:00:00Z",
                "date_created": "2026-12-12",
                "last_updated": "2026-12-12",
            },
            state=state, bindings={"plan": "plan-stage4", "task": tid},
        )

    _write_accepted("task-dep-pinned", "accepted-pinned", "result-pinned", pinned_exec["digest"])
    _write_accepted("task-dep-tampered", "accepted-tampered", "result-tampered", tampered_exec["digest"])
    _write_accepted("task-dep-missing", "accepted-missing", "result-missing", "3" * 64)
    _write_accepted("task-dep-archived-only", "accepted-retired", "result-retired", "4" * 64, state="archived")

    consumer_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-consumer.task.yaml"
    brief_path = execution_context.build_task_brief(
        argparse.Namespace(workspace_root=str(workspace), task=str(consumer_path), _resolved_root=str(workspace))
    )
    loaded = yaml.safe_load(brief_path.read_text(encoding="utf-8"))
    _assert_v2_schema(loaded)
    deps = {row["task_id"]: row for row in loaded["task_brief"]["accepted_dependencies"]}
    assert list(deps.keys()) == ["task-dep-pinned", "task-dep-tampered", "task-dep-missing"]
    assert "task-dep-archived-only" not in deps

    assert deps["task-dep-pinned"]["summary"] == "Exact pinned summary."
    assert deps["task-dep-pinned"]["changes"] == [{"path": "src/dep_pinned.py", "summary": "Updated src/dep_pinned.py"}]
    assert deps["task-dep-pinned"]["product_sha256"] == "2" * 64
    assert deps["task-dep-pinned"]["accepted_at"] == "2026-12-12T10:00:00Z"

    # Mismatched sha256 and missing executor-result fall back gracefully without leaking tampered prose.
    assert deps["task-dep-tampered"]["summary"] is None
    assert deps["task-dep-tampered"]["changes"] == []
    assert "Tampered unpinned summary." not in brief_path.read_text(encoding="utf-8")

    assert deps["task-dep-missing"]["summary"] is None
    assert deps["task-dep-missing"]["changes"] == []


def test_brief_write_only_forbidden_auto_fencing_and_non_blocking_read(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    _write_two_peer_tasks_plan(
        workspace,
        tmp_path,
        task_specs=[
            {
                "id": "task-ancestor",
                "depends_on": [],
                "target_files": ["repo-main/src/ancestor.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
            {
                "id": "task-focus",
                "depends_on": ["task-ancestor"],
                "target_files": ["repo-main/src/focus.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
            {
                "id": "task-dependent",
                "depends_on": ["task-focus"],
                "target_files": ["repo-main/src/dependent.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
            {
                "id": "task-sibling-same-repo",
                "depends_on": [],
                "target_files": ["repo-main/src/sibling.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
            {
                "id": "task-sibling-other-repo",
                "depends_on": [],
                "target_files": ["repo-other/src/other_sibling.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
        ],
    )
    _bind_portable_v4_workspace(workspace, ["repo-main", "repo-other"])
    # Add spec.scope.forbidden containing prose, out-of-repo broad globs, own-write overlap, and valid repo-local fences.
    spec_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    spec_doc = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    spec_doc["scope"]["forbidden"] = [
        "Do not edit production configs or legacy scripts",
        "execution-flow/**",
        "repo-other/**",
        "repo-main/**",
        "../outside/**",
        "repo-main/src/focus.py",
        "repo-main/references/frozen.schema.json",
        "repo-main/legacy/**",
    ]
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, spec_doc, state="active")

    # Add explicit task.forbidden_files AND cross-repo + sibling files in files.read (non-blocking!).
    focus_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-focus.task.yaml"
    focus_task = yaml.safe_load(focus_path.read_text(encoding="utf-8"))
    focus_task["source_files"] = [
        "repo-main/src/sibling.py",
        "repo-main/references/frozen.schema.json",
        "repo-other/contracts/frozen.json",
    ]
    focus_task["forbidden_files"] = [
        "repo-main/src/explicit_fence.py",
        "repo-main/src/focus.py",  # own-write overlap must be filtered out
        "external-repo/**",        # out-of-repo broad glob must be filtered out
    ]
    focus_task["validation"][0]["process"]["repository_id"] = "repo-main"
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, focus_task,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    brief = execution_context.static_task_brief(workspace, focus_path)
    _assert_v2_schema({"task_brief": execution_context._plain_brief_for_validation(brief)})
    assert brief["files"]["path_base"] == "workspace_root"
    assert brief["files"]["forbidden"] == [
        "repo-main/src/explicit_fence.py",
        "repo-main/references/frozen.schema.json",
        "repo-main/legacy/**",
        "repo-main/src/sibling.py",
    ]
    # Non-blocking read frontier retains sibling and cross-repo files untouched!
    assert brief["files"]["read"] == [
        "repo-main/src/sibling.py",
        "repo-main/references/frozen.schema.json",
        "repo-other/contracts/frozen.json",
    ]


@pytest.mark.parametrize("field", ["obligation", "decision", "target_symbols", "accepted_dependency", "outline_contract"])
def test_brief_blocks_credential_values_across_all_projected_v2_fields(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str,
) -> None:
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    secret_payload = "api_key=sk-live-secret999"

    if field == "accepted_dependency":
        _write_two_peer_tasks_plan(
            workspace,
            tmp_path,
            task_specs=[
                {"id": "task-dep", "interfaces": {"consumes": [], "produces": [], "external_targets": []}},
                {"id": "task-stage4", "depends_on": ["task-dep"], "interfaces": {"consumes": [], "produces": [], "external_targets": []}},
            ],
        )
        task_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-stage4.task.yaml"
        exec_rec = write_artifact(
            CATALOG, "executor-result", {"workspace_root": workspace},
            {
                "artifact_type": "executor-result", "schema_version": 2, "id": "result-dep",
                "plan_id": "plan-stage4", "phase_id": "phase-stage4", "task_id": "task-dep",
                "result_state": "implemented", "summary": f"Leaked {secret_payload}",
                "changes": [{"path": "src/dep.py", "summary": "Updated"}],
                "validation_observations": [{"id": "VAL-001", "result": "passed", "summary": "ok"}],
                "unresolved_product_blockers": [],
                "task_fit": {"status": "complete", "summary": "ok"},
                "repository_observations": {}, "codegraph_observations": {}, "delegation": {},
                "knowledge_disposition": {"action": "none", "reason": "none"},
                "date_created": "2026-12-12", "last_updated": "2026-12-12",
            },
            state="reviewed", bindings={"plan": "plan-stage4", "task": "task-dep"},
        )
        write_artifact(
            CATALOG, "accepted-task-result", {"workspace_root": workspace},
            {
                "artifact_type": "accepted-task-result", "schema_version": 3, "id": "accepted-dep",
                "plan_id": "plan-stage4", "task_id": "task-dep",
                "authority_identity": {"id": "task-dep", "sha256": "1" * 64},
                "product_identity": {"kind": "commit", "sha256": "2" * 64},
                "product_sha256": "2" * 64,
                "executor_result": {"id": "result-dep", "sha256": exec_rec["digest"]},
                "implementation_review": None,
                "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "ok"}],
                "unresolved_material_defects": [],
                "knowledge_disposition": {"action": "none", "reason": "none"},
                "knowledge_action": "none",
                "date_created": "2026-12-12", "last_updated": "2026-12-12",
            },
            state="active", bindings={"plan": "plan-stage4", "task": "task-dep"},
        )
    else:
        _plan_path, task_path, spec_data = _flow_tree(workspace, tmp_path)
        if field == "obligation":
            spec_data["obligations"][0]["text"] = f"Use {secret_payload}"
            spec_data["status"] = "verified"
            write_artifact(CATALOG, "specification", {"workspace_root": workspace}, spec_data, state="active")
            task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
            task["source_obligations"][0]["semantic"] = f"Use {secret_payload}"
            write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
        elif field == "decision":
            spec_data["context"] = {
                "decisions": [{
                    "id": "DEC-LEAK",
                    "title": "Leaked decision",
                    "rationale": f"Connect with {secret_payload}",
                    "obligation_ids": ["REQ-001A"],
                }]
            }
            spec_data["status"] = "verified"
            write_artifact(CATALOG, "specification", {"workspace_root": workspace}, spec_data, state="active")
        elif field == "target_symbols":
            task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
            task["target_symbols"] = [secret_payload]
            write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
        elif field == "outline_contract":
            write_artifact(
                CATALOG, "outline-specification", {"workspace_root": workspace},
                {
                    "artifact_type": "outline-specification", "schema_version": 3, "id": "outline-leak",
                    "title": "Leak Outline", "purpose": "Test credential guard", "project": "demo",
                    "status": "verified", "date_created": "2026-12-12", "last_updated": "2026-12-12",
                    "source_knowledge": [],
                    "outcomes": [{"id": "OUT-001", "statement": "Outcome"}],
                    "boundaries": [{"id": "CON-001", "statement": "Boundary"}],
                    "contracts": [{
                        "id": "CTR-001", "kind": "schema", "owner_stage_id": "stage-first",
                        "statement": f"Contract leaking {secret_payload}",
                    }],
                    "stages": [{
                        "id": "stage-first", "title": "First", "intended_outcome": "Out",
                        "source_ids": ["OUT-001"], "disposition": "selected", "reason": None,
                        "specification_id": "spec-stage4", "execution_path": "full", "closure": None,
                        "produces_contract_ids": ["CTR-001"],
                    }],
                    "completion": {"state": "open", "summary": None},
                },
                state="active",
            )

    with pytest.raises(SystemExit, match="Blocked credential-like value"):
        execution_context.static_task_brief(workspace, task_path)


def test_brief_forbidden_handles_distinct_repo_id_and_member_name_aliases(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)
    _write_two_peer_tasks_plan(
        workspace,
        tmp_path,
        task_specs=[
            {
                "id": "task-focus",
                "depends_on": [],
                "target_files": ["repo-main/src/focus.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
            {
                "id": "task-sibling",
                "depends_on": [],
                "target_files": ["repo-main/src/sibling.py"],
                "interfaces": {"consumes": [], "produces": [], "external_targets": []},
            },
        ],
    )
    # Portable project.yaml where repository.id ("repo-main") != workspace_binding.name ("main-checkout").
    _bind_portable_v4_workspace(workspace, ["repo-main", "repo-other"])
    meta_path = workspace / ".work-bundle/project.yaml"
    metadata = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    metadata["source_repositories"][0]["workspace_binding"]["name"] = "main-checkout"
    metadata["source_repositories"][1]["workspace_binding"]["name"] = "other-checkout"
    meta_path.write_text(yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8")
    (workspace / "main-checkout").mkdir(exist_ok=True)
    (workspace / "other-checkout").mkdir(exist_ok=True)

    # Spec uses repo-id prefix; outline MOD-*.excludes uses unprefixed paths including own-write overlap.
    spec_path = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    spec_doc = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    spec_doc["scope"]["forbidden"] = [
        "repo-main/references/spec_fence.json",
        "main-checkout/src/focus.py",  # alias own-write overlap must be filtered out
        "repo-other/src/foreign.py",   # foreign repo must be filtered out
        "repo-main/**",                # root-wide repo glob must be filtered out
    ]
    write_artifact(CATALOG, "specification", {"workspace_root": workspace}, spec_doc, state="active")

    write_artifact(
        CATALOG,
        "outline-specification",
        {"workspace_root": workspace},
        {
            "artifact_type": "outline-specification",
            "schema_version": 3,
            "id": "outline-alias",
            "title": "Alias Outline",
            "purpose": "Verify repo-id vs member-name alias fencing.",
            "project": "demo",
            "status": "verified",
            "date_created": "2026-12-12",
            "last_updated": "2026-12-12",
            "source_knowledge": [],
            "outcomes": [{"id": "OUT-001", "statement": "Keep alias fencing accurate."}],
            "boundaries": [{"id": "CON-001", "statement": "Avoid write/forbidden overlap."}],
            "modules": [
                {
                    "id": "MOD-main",
                    "responsibility": "Own main module.",
                    "owns": ["src/focus.py"],
                    "excludes": ["src/focus.py", "src/mod_excluded.py"],
                    "repository_id": "repo-main",
                }
            ],
            "stages": [
                {
                    "id": "stage-first",
                    "title": "First",
                    "intended_outcome": "Alias test",
                    "source_ids": ["OUT-001"],
                    "disposition": "selected",
                    "reason": None,
                    "specification_id": "spec-stage4",
                    "execution_path": "full",
                    "closure": None,
                }
            ],
            "completion": {"state": "open", "summary": None},
        },
        state="active",
    )

    focus_path = workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-focus.task.yaml"
    focus_task = yaml.safe_load(focus_path.read_text(encoding="utf-8"))
    focus_task["forbidden_files"] = ["repo-main/src/explicit_id_fence.py"]
    focus_task["validation"][0]["process"]["repository_id"] = "repo-main"
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, focus_task,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    brief = execution_context.static_task_brief(workspace, focus_path)
    _assert_v2_schema({"task_brief": execution_context._plain_brief_for_validation(brief)})
    assert brief["files"]["forbidden"] == [
        "repo-main/src/explicit_id_fence.py",
        "repo-main/references/spec_fence.json",
        "main-checkout/src/mod_excluded.py",
        "repo-main/src/sibling.py",
    ]
    assert not any(path.endswith("src/focus.py") for path in brief["files"]["forbidden"])
    assert not any("repo-other" in path or "foreign.py" in path for path in brief["files"]["forbidden"])
