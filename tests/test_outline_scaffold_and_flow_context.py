"""Tests for carrier-mapped scaffolds, slim flow context, settled decisions, and carrier-aware review identity."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = ROOT / "scripts/orchestration"
if str(ORCHESTRATION) not in sys.path:
    sys.path.insert(0, str(ORCHESTRATION))

import artifact_store as store
import dispatcher
import flow_specs
import outlines
import plans
import review_identity
import scaffolds
import specs
from test_orchestration_outlines import _init_portable_workspace_metadata, _outline_v3_semantic
from test_orchestration_plans import _args, _create_tree, _write_yaml, workspace
from test_semantic_flow_authority import CATALOG, flow_spec, spec_input, write_spec


def _build_rich_flow_spec() -> dict:
    spec = copy.deepcopy(flow_spec())
    spec["obligations"] = [
        {"id": "REQ-001", "kind": "requirement", "text": "Root requirement for retry contract."},
        {"id": "REQ-088", "kind": "requirement", "text": "Sibling-only requirement."},
    ]
    spec["context"] = {
        "decisions": [
            {
                "id": "DEC-ROOT-MATCH",
                "title": "Root decision matching REQ-001",
                "rationale": "Applies whenever REQ-001 is allocated.",
                "obligation_ids": ["REQ-001"],
                "alternatives": ["Rejected root alternative"],
                "references": [{"type": "source_code", "path": "src/root.py", "relation": "observes"}],
            },
            {
                "id": "DEC-ROOT-UNSCOPED",
                "title": "Unscoped root decision",
                "rationale": "Should not leak when obligation_ids is empty at root.",
            },
            {
                "id": "DEC-ROOT-SIBLING",
                "title": "Sibling root decision",
                "rationale": "Only for REQ-088.",
                "obligation_ids": ["REQ-088"],
            },
        ],
        "questions": [
            {
                "id": "OQ-ROOT",
                "uncertainty": "Root uncertainty",
                "scope": "root",
                "source": "audit",
                "blocking": False,
                "required_resolution": "Confirm later",
                "advised_options": ["Defer"],
            }
        ],
    }

    bf_first = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-check-first")
    bf_first["obligations"] = [
        {"id": "IF-001", "kind": "interface", "text": "Node-authored IF-001 text."},
    ]
    bf_first["context"] = {
        "decisions": [
            {
                "id": "DEC-BT-UNSCOPED",
                "title": "Business target unscoped decision",
                "rationale": "Governs behavior-check-first directly.",
                "alternatives": ["Rejected BT alt"],
            },
            {
                "id": "DEC-BT-MATCH",
                "title": "Business target matched decision",
                "rationale": "Tied to IF-001 on business target.",
                "obligation_ids": ["IF-001"],
            },
            {
                "id": "DEC-BT-UNALLOCATED",
                "title": "Business target sibling decision",
                "rationale": "Tied only to REQ-088; must never leak.",
                "obligation_ids": ["REQ-088"],
            },
        ],
        "questions": [
            {
                "id": "OQ-BF",
                "uncertainty": "Should retry cache expire?",
                "scope": "behavior-check-first",
                "source": "audit",
                "blocking": False,
                "required_resolution": "Check TTL",
                "advised_options": ["Keep"],
            }
        ],
        "alternatives": ["Historical BF alternative"],
        "evidence": [{"reference": {"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"}, "role": "supporting", "summary": "Observed"}],
        "knowledge": [{"reference": {"type": "source_note", "id": "note-bg", "relation": "derives_from"}, "classification": "background", "role": "context"}],
        "references": [{"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"}],
    }

    bf_retry = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-check-retry")
    bf_retry["obligations"] = [
        {"id": "AC-001", "kind": "acceptance", "text": "Node-authored AC-001 text."},
    ]
    bf_retry["source_refs"] = [
        {
            "kind": "codegraph",
            "repository_id": "fulfillment",
            "source_node_id": "symbol:dispatch.ts:recheck",
            "reference": {"type": "source_code", "path": "fulfillment/src/dispatch.ts", "relation": "observes"},
        }
    ]

    bf_dispatch = next(n for n in spec["business_flow"]["nodes"] if n["id"] == "behavior-dispatch")
    bf_dispatch["obligations"] = [
        {"id": "REQ-002", "kind": "requirement", "text": "Dispatch node requirement."},
    ]
    bf_dispatch["context"] = {
        "decisions": [
            {
                "id": "DEC-OTHER-INTERSECT",
                "title": "Other flowchart node decision intersecting REQ-001",
                "rationale": "Cross-node decision referencing REQ-001.",
                "obligation_ids": ["REQ-001"],
            },
            {
                "id": "DEC-OTHER-UNSCOPED",
                "title": "Unrelated node unscoped decision",
                "rationale": "Must never leak from unselected node.",
            },
        ]
    }

    # Add external implementation producer with private obligation text (AUTH-002 leak guard)
    spec["implementation_flow"]["nodes"].insert(0, {
        "id": "action-upstream",
        "kind": "action",
        "title": "Upstream Producer Action",
        "summary": "Produces upstream contract payload.",
        "repository_ids": ["orders"],
        "obligations": [
            {"id": "CON-901", "kind": "constraint", "text": "PRIVATE UPSTREAM TEXT MUST NEVER LEAK"},
        ],
        "outputs": [
            {
                "id": "upstream-payload",
                "description": "Typed upstream payload",
                "obligation_ids": ["CON-901"],
            }
        ],
    })

    action_contract = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    action_contract["kind"] = "action"
    action_contract["business_target_ids"] = ["behavior-check-first", "behavior-retry"]
    action_contract["gap_ids"] = ["gap-retry"]
    action_contract["obligation_ids"] = ["REQ-001", "IF-001"]
    action_contract["inputs"] = [
        {
            "description": "Consume external upstream payload",
            "from": {"node_id": "action-upstream", "output_id": "upstream-payload"},
            "obligation_ids": ["CON-901"],
        }
    ]
    action_contract["outputs"] = [
        {
            "id": "retained-constraints",
            "description": "Immutable constraint payload for dispatch",
            "obligation_ids": ["IF-001", "REQ-001"],
        }
    ]
    action_contract["source_refs"] = [
        {
            "kind": "codegraph",
            "repository_id": "orders",
            "source_node_id": "symbol:validation.ts:retain",
            "reference": {"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"},
        }
    ]
    action_contract["context"] = {
        "decisions": [
            {
                "id": "DEC-NODE-DIRECT",
                "title": "Direct node unscoped decision",
                "rationale": "Carry constraint snapshot directly.",
                "alternatives": ["Rejected direct alt"],
                "references": [{"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"}],
            },
            {
                "id": "DEC-NODE-UNALLOCATED",
                "title": "Direct node sibling-scoped decision",
                "rationale": "Applies only to REQ-088; must not leak.",
                "obligation_ids": ["REQ-088"],
            },
        ],
        "questions": [
            {
                "id": "OQ-IF",
                "uncertainty": "Should payload be compressed?",
                "scope": "action-contract",
                "source": "audit",
                "blocking": False,
                "required_resolution": "Benchmark",
                "advised_options": ["Plain JSON"],
            }
        ],
        "alternatives": ["Historical node alternative"],
        "evidence": [{"reference": {"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"}, "role": "supporting", "summary": "Node evidence"}],
        "knowledge": [{"reference": {"type": "source_note", "id": "note-node", "relation": "derives_from"}, "classification": "background", "role": "context"}],
        "references": [{"type": "source_code", "path": "orders/src/validation.ts", "relation": "observes"}],
    }

    action_dispatch = next(n for n in spec["implementation_flow"]["nodes"] if n["id"] == "action-dispatch")
    action_dispatch["kind"] = "action"
    action_dispatch["inputs"] = [
        {
            "description": "Intra-flow retained constraints",
            "from": {"node_id": "action-contract", "output_id": "retained-constraints"},
            "obligation_ids": ["IF-001"],
        }
    ]
    action_dispatch["outputs"] = [
        {
            "id": "dispatch-result",
            "description": "Verified retry dispatch outcome",
            "obligation_ids": ["AC-001"],
        }
    ]
    spec["implementation_flow"]["relations"][0]["context"] = {
        "rationale": "Relation rationale that must be stripped.",
        "alternatives": ["Direct DB read"],
    }
    return spec


# ---------------------------------------------------------------------------
# 1. Carrier-mapped specification-v3 & task-v5 scaffold hydration
# ---------------------------------------------------------------------------


def test_spec_v3_scaffold_hydrates_outline_stage_seeds_and_preserves_non_outline_compatibility(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    ws = _init_portable_workspace_metadata(tmp_path_factory)
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: ws)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda _root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, _args: Path(path).relative_to(ws).as_posix())
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: ws)

    semantic = _outline_v3_semantic(
        open_questions=[
            {
                "id": "OUT-OQ-1",
                "uncertainty": "Keep single schema file?",
                "scope": "stage-first",
                "source": "review",
                "blocking": False,
                "required_resolution": "Confirm",
                "advised_options": ["Yes"],
            },
            {
                "id": "OUT-OQ-2",
                "uncertainty": "GUI badge color?",
                "scope": "stage-second",
                "source": "review",
                "blocking": False,
                "required_resolution": "Pick token",
                "advised_options": ["Slate"],
            },
        ]
    )
    semantic["stages"][0]["disposition"] = "proposed"
    semantic["stages"][0]["specification_id"] = "spec-core-stage"
    semantic["stages"][0]["execution_path"] = "full"
    outline_file = ws / "outline.yaml"
    outline_file.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-seeds", "--title", "Seeds Outline",
        "--purpose", "Verify carrier-mapped scaffolding", "--content-file", str(outline_file),
    ]))
    capsys.readouterr()

    # Non-outline specification-v4 scaffold remains 100% byte-compatible (test_semantic_flow_authority.py:109)
    plain_args = dispatcher.build_parser().parse_args(["scaffold", "--family", "specification-v4"])
    plain_shell = scaffolds.build_scaffold(plain_args)
    assert "outline_stage" not in plain_shell["resolved_context"]
    assert "outline_id" not in plain_shell["invocation_inputs"]
    assert "stage_id" not in plain_shell["invocation_inputs"]
    assert plain_shell["semantic_input"]["business_flow"] == "<agent-authored-business-flow>"
    assert plain_shell["semantic_input"]["implementation_flow"] == "<agent-authored-implementation-flow>"

    # Hydrated specification-v4 scaffold with outline_id + stage_id
    before = {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
    hydrated_args = argparse.Namespace(
        family="specification-v4",
        workspace_root=str(ws),
        project_root=None,
        outline_id="outline-seeds",
        stage_id="stage-first",
    )
    shell = scaffolds.build_scaffold(hydrated_args)
    assert before == {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
    assert shell["semantic_format"] == "yaml"
    assert "outline_id" not in shell["invocation_inputs"]
    assert "stage_id" not in shell["invocation_inputs"]
    assert shell["invocation_inputs"]["id"] == "spec-core-stage"
    assert shell["semantic_input"] == plain_shell["semantic_input"]

    stage_ctx = shell["resolved_context"]["outline_stage"]
    assert stage_ctx["outline_id"] == "outline-seeds"
    assert stage_ctx["stage_id"] == "stage-first"
    assert [f["id"] for f in stage_ctx["business_flow_seeds"]["flows"]] == ["FLOW-001"]
    assert [o["id"] for o in stage_ctx["business_flow_seeds"]["outcomes"]] == ["OUT-001"]
    assert [b["id"] for b in stage_ctx["business_flow_seeds"]["boundaries"]] == ["CON-001"]
    assert [m["id"] for m in stage_ctx["implementation_flow_seeds"]["modules"]] == ["MOD-store"]
    assert [c["id"] for c in stage_ctx["implementation_flow_seeds"]["produced_contracts"]] == ["CTR-001"]
    assert stage_ctx["implementation_flow_seeds"]["consumed_contracts"] == []
    assert stage_ctx["inherited_allocations"]["allocated_rules"] == [
        "wb-truth-basis-evidence",
        "bottom-up-composition-and-closure",
        "wb-script-runtime",
    ]
    assert stage_ctx["inherited_allocations"]["allocated_skills"] == [
        "orch-design-architecture",
        "dev-test-driven-development",
    ]
    assert [q["id"] for q in stage_ctx["open_questions"]] == ["OUT-OQ-1"]

    # Partial/blank flags, wrong family, and mismatched spec ID refuse before output
    with pytest.raises(SystemExit, match="both --outline-id and --stage-id"):
        scaffolds.build_scaffold(argparse.Namespace(family="specification-v4", outline_id="outline-seeds"))
    with pytest.raises(SystemExit, match="both --outline-id and --stage-id"):
        scaffolds.build_scaffold(argparse.Namespace(family="specification-v4", outline_id="", stage_id="stage-first"))
    with pytest.raises(SystemExit, match="Unsupported scaffold invocation binding"):
        scaffolds.build_scaffold(argparse.Namespace(family="plan-v2", outline_id="outline-seeds", stage_id="stage-first"))
    with pytest.raises(SystemExit, match="contradicts"):
        scaffolds.build_scaffold(argparse.Namespace(
            family="specification-v4", id="spec-different", outline_id="outline-seeds", stage_id="stage-first",
        ))


def test_task_v5_scaffold_hydrates_derived_sources_interfaces_repos_and_targets_from_source_node_ids(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plan_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    spec = _build_rich_flow_spec()
    spec["id"] = "spec-stage4"
    spec["project"] = "demo"
    spec["repository_ids"] = []
    spec["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "Test fixture"}
    (workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml").unlink()
    write_spec(workspace, spec_input(tmp_path / "rich.yaml", spec), spec, status="verified")
    monkeypatch.setattr(scaffolds, "resolve_workspace_root", lambda _args: workspace)

    # Single implementation_flow node without --source-id derives source_ids, source_obligations,
    # interfaces.{consumes,produces}, repository_ids, and resolved_context summaries/targets/gaps
    args = dispatcher.build_parser().parse_args([
        "scaffold", "--family", "task-v6", "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
        "--source-node-id", "action-contract",
    ])
    shell = scaffolds.build_scaffold(args)
    assert shell["semantic_input"]["source_node_ids"] == ["action-contract"]
    assert shell["semantic_input"]["source_ids"] == ["REQ-001", "IF-001"]
    assert [row["source_id"] for row in shell["semantic_input"]["source_obligations"]] == ["REQ-001", "IF-001"]
    assert shell["semantic_input"]["interfaces"] == {
        "consumes": ["action-upstream:upstream-payload"],
        "produces": ["action-contract:retained-constraints"],
        "external_targets": [],
    }
    assert shell["semantic_input"]["repository_ids"] == ["orders", "fulfillment"]
    assert [n["id"] for n in shell["resolved_context"]["source_nodes"]] == ["action-contract"]
    assert [t["id"] for t in shell["resolved_context"]["business_targets"]] == ["behavior-check-first", "behavior-retry"]
    assert [g["id"] for g in shell["resolved_context"]["target_gaps"]] == ["gap-retry"]
    assert shell["resolved_context"]["upstream_contracts"][0]["node_id"] == "action-upstream"
    assert "PRIVATE UPSTREAM TEXT MUST NEVER LEAK" not in json.dumps(shell)

    # Multi-node selection excludes intra-task edges from consumes and preserves explicit --source-id override
    multi_args = dispatcher.build_parser().parse_args([
        "scaffold", "--family", "task-v6", "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
        "--source-id", "REQ-001",
        "--source-node-id", "action-contract",
        "--source-node-id", "action-dispatch",
    ])
    multi_shell = scaffolds.build_scaffold(multi_args)
    assert multi_shell["semantic_input"]["source_ids"] == ["REQ-001"]
    assert multi_shell["semantic_input"]["interfaces"]["consumes"] == ["action-upstream:upstream-payload"]
    assert multi_shell["semantic_input"]["interfaces"]["produces"] == [
        "action-contract:retained-constraints",
        "action-dispatch:dispatch-result",
    ]


# ---------------------------------------------------------------------------
# 2. flow_specs.selected_context, obligation_origins, slice_settled_decisions
# ---------------------------------------------------------------------------


def test_selected_context_strips_all_context_and_source_refs_resolves_targets_and_guards_upstream() -> None:
    spec = _build_rich_flow_spec()
    ctx = flow_specs.selected_context(spec, ["action-contract"])

    assert ctx["role"] == "context"
    assert ctx["selected_node_ids"] == ["action-contract"]
    node = ctx["nodes"][0]
    assert "context" not in node
    assert "source_refs" not in node
    assert "obligations" not in node
    assert all("context" not in rel for rel in ctx["relations"])
    dumped = json.dumps(ctx)
    for forbidden in (
        "PRIVATE UPSTREAM TEXT MUST NEVER LEAK",
        "Direct node unscoped decision",
        "Historical node alternative",
        "Should payload be compressed?",
        "Relation rationale that must be stripped.",
        "symbol:validation.ts:retain",
    ):
        assert forbidden not in dumped

    assert ctx["business_targets"] == [
        {
            "id": "behavior-check-first",
            "kind": "behavior",
            "title": "Validate initial order",
            "summary": "Obtain the accepted constraints before first dispatch.",
        },
        {
            "id": "behavior-retry",
            "kind": "flow",
            "title": "Retry",
            "summary": "Recoverable failure",
        },
    ]
    assert ctx["target_gaps"] == [
        {
            "id": "gap-retry",
            "kind": "behavior-correction",
            "summary": "Retry must retain the original constraints.",
            "obligation_ids": ["REQ-001"],
        }
    ]
    assert ctx["upstream_contracts"] == [
        {
            "node_id": "action-upstream",
            "node_title": "Upstream Producer Action",
            "output_id": "upstream-payload",
            "description": "Typed upstream payload",
            "obligation_ids": ["CON-901"],
        }
    ]


def test_obligation_origins_and_slice_settled_decisions_respect_all_three_sources_and_guards() -> None:
    spec = _build_rich_flow_spec()
    origins = flow_specs.obligation_origins(spec)
    assert origins == {
        "REQ-001": None,
        "REQ-088": None,
        "IF-001": "behavior-check-first",
        "AC-001": "behavior-check-retry",
        "REQ-002": "behavior-dispatch",
        "CON-901": "action-upstream",
    }

    decisions = flow_specs.slice_settled_decisions(spec, ["action-contract"], ["REQ-001", "IF-001"])
    by_id = {d["id"]: d for d in decisions}
    assert set(by_id) == {
        "DEC-NODE-DIRECT",      # (a) direct source_node_id unscoped
        "DEC-BT-UNSCOPED",      # (b) referenced business_target_id unscoped
        "DEC-BT-MATCH",         # (b) referenced business_target_id matching IF-001
        "DEC-ROOT-MATCH",       # (c) root matching REQ-001
        "DEC-OTHER-INTERSECT",  # (c) other flowchart node intersecting REQ-001
    }
    # Excluded sibling/unscoped leaks:
    for leaked in ("DEC-NODE-UNALLOCATED", "DEC-BT-UNALLOCATED", "DEC-ROOT-UNSCOPED", "DEC-ROOT-SIBLING", "DEC-OTHER-UNSCOPED"):
        assert leaked not in by_id
    # Exact projection shape (no alternatives/references; optional obligation_ids & origin_node_id)
    assert by_id["DEC-ROOT-MATCH"] == {
        "id": "DEC-ROOT-MATCH",
        "title": "Root decision matching REQ-001",
        "rationale": "Applies whenever REQ-001 is allocated.",
        "obligation_ids": ["REQ-001"],
    }
    assert by_id["DEC-NODE-DIRECT"] == {
        "id": "DEC-NODE-DIRECT",
        "title": "Direct node unscoped decision",
        "rationale": "Carry constraint snapshot directly.",
        "origin_node_id": "action-contract",
    }
    assert by_id["DEC-BT-UNSCOPED"]["origin_node_id"] == "behavior-check-first"
    assert "obligation_ids" not in by_id["DEC-BT-UNSCOPED"]
    assert by_id["DEC-OTHER-INTERSECT"]["origin_node_id"] == "behavior-dispatch"
    assert flow_specs.slice_settled_decisions({"artifact_type": "specification", "schema_version": 1}, [], []) == []


# ---------------------------------------------------------------------------
# 3. Carrier-aware review_identity hashing & historical compatibility (CON-002)
# ---------------------------------------------------------------------------


def _setup_carrier_plan_tree(workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, dict, Path, Path]:
    _plan_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    old_task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    spec = _build_rich_flow_spec()
    spec["id"] = "spec-stage4"
    spec["project"] = "demo"
    spec["repository_ids"] = []
    spec["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "Test fixture"}
    # Preserve plan-stage4 source_coverage IDs (REQ-001A, AC-001) alongside REQ-001 and IF-001
    spec["obligations"].append({"id": "REQ-001A", "kind": "requirement", "text": "Retry stays observable."})
    (workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml").unlink()
    write_spec(workspace, spec_input(tmp_path / "carrier-spec.yaml", spec), spec, status="verified")

    # Write a task-v5 bound to action-contract with REQ-001A, AC-001, REQ-001, and IF-001
    records = flow_specs.source_records(spec)
    task_semantic = {key: value for key, value in old_task.items() if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS}
    task_semantic["source_ids"] = ["REQ-001A", "AC-001", "REQ-001", "IF-001"]
    task_semantic["source_obligations"] = [
        {"source_id": sid, "semantic": records[sid]} for sid in task_semantic["source_ids"]
    ]
    task_semantic["source_node_ids"] = ["action-contract"]
    task_semantic["interfaces"] = {
        "consumes": ["action-upstream:upstream-payload"],
        "produces": ["action-contract:retained-constraints", "CTR-001"],
        "external_targets": [],
    }
    task_semantic["target_files"] = ["src/contract.py"]
    task_input = _write_yaml(tmp_path / "carrier-task.yaml", task_semantic)
    plans.cmd_write_task(_args(
        workspace, task_id=old_task["id"], plan_id=old_task["plan_id"], phase_id=old_task["phase_id"],
        title=old_task["name"], status="planned", content_file=str(task_input),
    ))

    # Bind an active outline-v3 stage to spec-stage4
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda _root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, _args: Path(path).relative_to(workspace).as_posix())
    outline_sem = _outline_v3_semantic(project="demo", repository_ids=[])
    for mod in outline_sem["modules"]:
        mod.pop("repository_id", None)
    outline_sem["stages"][0].update(
        specification_id="spec-stage4", disposition="selected", execution_path="full",
    )
    outline_sem["contracts"].append({
        "id": "CTR-002",
        "kind": "schema",
        "owner_stage_id": "stage-second",
        "statement": "Unrelated stage-second contract.",
        "source_ids": ["OUT-001"],
    })
    outline_sem["stages"][1]["produces_contract_ids"] = ["CTR-002"]
    outline_file = _write_yaml(tmp_path / "carrier-outline.yaml", outline_sem)
    outlines.cmd_write_outline(dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-carrier", "--title", "Carrier Outline",
        "--purpose", "Test carrier-aware review identity", "--content-file", str(outline_file),
    ]))
    return spec, outline_sem, task_path, phase_path


def test_review_identity_hashes_outline_decisions_and_ports_while_preserving_history_and_ignoring_noise(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec, outline_sem, task_path, phase_path = _setup_carrier_plan_tree(workspace, tmp_path, monkeypatch)

    identities = review_identity._task_authority_identities(workspace, "plan-stage4", "task-stage4")
    current = identities[0]
    historical_prior = identities[-1]
    assert current == review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert current != historical_prior
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", current) is True
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", historical_prior) is True

    # 1. Presentation fields, historical questions/alternatives/evidence, unrelated outline stage,
    #    and unrelated concurrent sibling target_files (auto-derived sibling files.forbidden) MUST NOT change hash
    noisy_spec = copy.deepcopy(spec)
    noisy_spec["status"] = "verified"
    ac_node = next(n for n in noisy_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    ac_node["title"] = "Renamed Presentation Title"
    ac_node["summary"] = "Reworded presentation summary."
    ac_node["repository_ids"] = ["orders"]
    ac_node["source_refs"][0]["source_node_id"] = "symbol:validation.ts:renamed"
    ac_node["inputs"][0]["description"] = "Reworded input description"
    ac_node["context"]["alternatives"] = ["Different historical alternative"]
    ac_node["context"]["questions"][0]["uncertainty"] = "Edited historical question"
    ac_node["context"]["decisions"][0]["alternatives"] = ["Edited decision alternative"]
    ac_node["context"]["decisions"][1]["rationale"] = "Mutated unallocated sibling decision"
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, noisy_spec, state="active")

    noisy_outline = copy.deepcopy(outline_sem)
    noisy_outline["notes"] = "Updated presentation notes"
    noisy_outline["contracts"][1]["statement"] = "Mutated unrelated stage-second CTR-002"
    noisy_outline["stages"][1]["allocated_rules"] = ["unrelated-rule"]
    outline_file = _write_yaml(tmp_path / "noisy-outline.yaml", noisy_outline)
    outlines.cmd_write_outline(dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-carrier", "--title", "Renamed Outline Title",
        "--purpose", "Updated purpose", "--content-file", str(outline_file),
    ]))

    # Add an unrelated concurrent sibling task with disjoint target_files (would become sibling files.forbidden)
    base_task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    sibling = copy.deepcopy(base_task)
    sibling.update({
        "id": "task-sibling",
        "name": "Unrelated Sibling",
        "order": 2,
        "target_files": ["src/disjoint_sibling.py"],
        "interfaces": {"consumes": [], "produces": [], "external_targets": []},
        "source_node_ids": ["action-dispatch"],
    })
    store.write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, sibling,
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    phase_data = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    phase_data["task_index"].append({"id": "task-sibling", "order": 2})
    store.write_artifact(
        CATALOG, "phase", {"workspace_root": workspace}, phase_data,
        state="active", bindings={"plan": "plan-stage4"},
    )
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == current

    # 2. Mutating task-bound outline CTR-001 statement invalidates current hash (historical prior still retained)
    ctr_outline = copy.deepcopy(noisy_outline)
    ctr_outline["contracts"][0]["statement"] = "Changed binding CTR-001 statement!"
    outline_file.write_text(yaml.safe_dump(ctr_outline, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-carrier", "--title", "Renamed Outline Title",
        "--purpose", "Updated purpose", "--content-file", str(outline_file),
    ]))
    after_ctr = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_ctr != current
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", current) is False
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", historical_prior) is True

    # 3. Mutating inherited stage allocated_rules invalidates current hash
    rule_outline = copy.deepcopy(ctr_outline)
    rule_outline["stages"][0]["allocated_rules"] = ["wb-script-runtime", "new-governing-rule"]
    outline_file.write_text(yaml.safe_dump(rule_outline, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(dispatcher.build_parser().parse_args([
        "write-outline", "--id", "outline-carrier", "--title", "Renamed Outline Title",
        "--purpose", "Updated purpose", "--content-file", str(outline_file),
    ]))
    after_rule = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_rule != after_ctr

    # 4. Editorial settled-decision title stays stable while governing rationale invalidates current hash
    dec_title_spec = copy.deepcopy(noisy_spec)
    dec_title_node = next(n for n in dec_title_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    dec_title_node["context"]["decisions"][0]["title"] = "Reworded Editorial Decision Title"
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, dec_title_spec, state="active")
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == after_rule

    dec_spec = copy.deepcopy(dec_title_spec)
    dec_node = next(n for n in dec_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    dec_node["context"]["decisions"][0]["rationale"] = "Changed governing decision rationale."
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, dec_spec, state="active")
    after_dec = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_dec != after_rule

    # 5. Editorial outputs[].description stays stable while outputs[].id/obligation_ids invalidate current hash
    desc_spec = copy.deepcopy(dec_spec)
    desc_node = next(n for n in desc_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    desc_node["outputs"][0]["description"] = "Reworded editorial output description."
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, desc_spec, state="active")
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == after_dec

    port_spec = copy.deepcopy(desc_spec)
    port_node = next(n for n in port_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    port_node["outputs"][0]["obligation_ids"] = ["IF-001", "REQ-001", "AC-001"]
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, port_spec, state="active")
    after_port = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_port != after_dec
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", historical_prior) is True

    id_port_spec = copy.deepcopy(port_spec)
    id_port_node = next(n for n in id_port_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    id_port_node["outputs"][0]["id"] = "retained-constraints-v2"
    dispatch_node = next(n for n in id_port_spec["implementation_flow"]["nodes"] if n["id"] == "action-dispatch")
    dispatch_node["inputs"][0]["from"]["output_id"] = "retained-constraints-v2"
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, id_port_spec, state="active")
    after_port_id = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_port_id != after_port
    port_spec = id_port_spec
    after_port = after_port_id

    # 6. Mutating selected implementation_flow inputs[].from invalidates current hash
    input_spec = copy.deepcopy(port_spec)
    input_node = next(n for n in input_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    input_node["inputs"] = []
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, input_spec, state="active")
    after_input = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_input != after_port

    # 7. Adding a settled decision to a previously empty task invalidates its current carrier-aware identity,
    #    and reordering a settled decision's obligation_ids preserves hash stability.
    empty_spec = copy.deepcopy(input_spec)
    empty_spec.pop("context", None)
    for node in flow_specs.flow_nodes(empty_spec):
        node.pop("context", None)
        node.pop("inputs", None)
        node.pop("outputs", None)
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, empty_spec, state="active")
    before_added_dec = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    added_dec_spec = copy.deepcopy(empty_spec)
    added_node = next(n for n in added_dec_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    added_node["context"] = {
        "decisions": [{
            "id": "DEC-NEW",
            "title": "Newly added decision",
            "rationale": "Must invalidate current hash.",
            "obligation_ids": ["REQ-001", "IF-001"],
        }]
    }
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, added_dec_spec, state="active")
    after_added_dec = review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4")
    assert after_added_dec != before_added_dec
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", before_added_dec) is False
    assert review_identity.task_authority_identity_is_current(workspace, "plan-stage4", "task-stage4", historical_prior) is True

    reordered_dec_spec = copy.deepcopy(added_dec_spec)
    reordered_node = next(n for n in reordered_dec_spec["implementation_flow"]["nodes"] if n["id"] == "action-contract")
    reordered_node["context"]["decisions"][0]["obligation_ids"] = ["IF-001", "REQ-001"]
    store.write_artifact(CATALOG, "specification", {"workspace_root": workspace}, reordered_dec_spec, state="active")
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage4", "task-stage4") == after_added_dec
