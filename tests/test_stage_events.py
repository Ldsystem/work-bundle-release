from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest


import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORK_BUNDLE_SCRIPTS = REPO_ROOT / "scripts" / "work-bundle"
if str(WORK_BUNDLE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(WORK_BUNDLE_SCRIPTS))

from stage_events import (  # noqa: E402
    COMPILED_CONTEXT_METRIC_FIELDS,
    StageEventError,
    StageEventV1,
    append_stage_event,
    export_stage_events,
    measure_task_brief_metrics,
    query_stage_events,
    redact_event_payload,
    validate_stage_event,
)


EVENT_TYPES = (
    "stage_started",
    "stage_completed",
    "finding_recorded",
    "work_returned",
    "reslice_recorded",
    "suite_started",
    "suite_reused",
    "suite_completed",
    "evidence_invalidated",
    "reviewer_mutation_denied",
    "control_plane_repaired",
    "binding_retained",
    "binding_released",
)
FINDING_CLASSES = (
    "specification_gap",
    "decomposition_gap",
    "allocation_gap",
    "implementation_defect",
    "validation_oracle_defect",
    "environment_failure",
    "advisory_enhancement",
)


def event(event_id: str = "event-001", **updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "event_id": event_id,
        "timestamp": "2026-09-05T01:02:03Z",
        "process_id": "process-001",
        "stage": "implementation",
        "attempt_id": "attempt-001",
        "event_type": "stage_started",
        "enforcement_mode": "bootstrap_policy",
        "join_ids": {
            "specification_id": "spec-001",
            "plan_id": "plan-001",
            "phase_id": "phase-b",
            "task_id": "task-b05",
            "review_id": None,
            "evaluation_id": None,
        },
        "clocks": {"wall_ms": 12, "active_ms": 8, "billed_ms": None},
        "finding_class": None,
        "return_reason": None,
        "owner": "task_owner",
        "identity": {
            "product_tree": "0" * 40,
            "artifact_digest": "1" * 64,
            "mutation_epoch": 0,
        },
        "privacy": "operational_metadata_only",
    }
    value.update(updates)
    return value


def store_path(workspace_root: Path) -> Path:
    return workspace_root / ".work-bundle" / "runtime" / "stage-events" / "events-v1.jsonl"


def test_api_004_validates_closed_typed_event_and_public_schema() -> None:
    validated = validate_stage_event(event())

    assert isinstance(validated, StageEventV1)
    assert validated.to_dict() == event()
    schema = json.loads(
        (REPO_ROOT / "references/assets/orchestration/contract/stage-event-v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert schema["$ref"] == "#/$defs/stageEvent"
    assert schema["$defs"]["stageEvent"]["additionalProperties"] is False
    assert set(schema["$defs"]["stageEvent"]["required"]) == set(event())
    assert set(schema["$defs"]["eventType"]["enum"]) == set(EVENT_TYPES)
    assert set(schema["$defs"]["findingClass"]["enum"]) == set(FINDING_CLASSES)


@pytest.mark.parametrize("event_type", EVENT_TYPES)
def test_api_004_accepts_every_event_type(event_type: str) -> None:
    assert validate_stage_event(event(event_type=event_type)).event_type == event_type


@pytest.mark.parametrize("finding_class", FINDING_CLASSES)
def test_api_004_accepts_exact_finding_classes(finding_class: str) -> None:
    value = event(event_type="finding_recorded", finding_class=finding_class)
    assert validate_stage_event(value).finding_class == finding_class


def test_api_004_accepts_contract_valid_descriptive_operational_strings() -> None:
    value = event(
        stage="kernel convergence",
        owner="kernel convergence owner",
        return_reason="validation oracle unavailable",
    )

    validated = validate_stage_event(value)

    assert validated.stage == value["stage"]
    assert validated.owner == value["owner"]
    assert validated.return_reason == value["return_reason"]
    schema = json.loads(
        (REPO_ROOT / "references/assets/orchestration/contract/stage-event-v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    properties = schema["$defs"]["stageEvent"]["properties"]
    assert properties["stage"] == {"type": "string", "minLength": 1}
    for field in ("owner", "return_reason"):
        assert {"type": "string", "minLength": 1} in properties[field]["anyOf"]


@pytest.mark.parametrize(
    "mutation,code",
    [
        (lambda value: value.update(extra="no"), "WB_STAGE_EVENT_FIELDS_INVALID"),
        (lambda value: value["join_ids"].update(extra="no"), "WB_STAGE_EVENT_JOIN_IDS_INVALID"),
        (lambda value: value["clocks"].update(wall_ms=True), "WB_STAGE_EVENT_CLOCK_INVALID"),
        (lambda value: value["clocks"].update(active_ms=13), "WB_STAGE_EVENT_CLOCK_ORDER_INVALID"),
        (lambda value: value.update(enforcement_mode="advisory"), "WB_STAGE_EVENT_MODE_INVALID"),
        (lambda value: value.update(event_type=["stage_started"]), "WB_STAGE_EVENT_TYPE_INVALID"),
        (lambda value: value.update(timestamp="2026-09-05Z"), "WB_STAGE_EVENT_TIMESTAMP_INVALID"),
        (lambda value: value.update(finding_class="unknown"), "WB_STAGE_EVENT_FINDING_CLASS_INVALID"),
        (lambda value: value["identity"].update(mutation_epoch=-1), "WB_STAGE_EVENT_IDENTITY_INVALID"),
    ],
)
def test_api_004_rejects_open_or_invalid_contract_shapes(mutation, code: str) -> None:
    value = event()
    mutation(value)
    with pytest.raises(StageEventError, match=code):
        validate_stage_event(value)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.update(prompt="private user content"),
        lambda value: value.update(owner="/Users/private/credentials.yaml"),
        lambda value: value.update(return_reason="diff --git a/secret b/secret"),
        lambda value: value.update(stage="Bearer synthetic-secret-value"),
        lambda value: value.update(owner="synthetic-secret-value"),
        lambda value: value["join_ids"].update(token="synthetic-secret-value"),
    ],
)
def test_api_004_privacy_filter_fails_closed_without_echoing_content(mutation) -> None:
    value = event()
    mutation(value)
    rendered = json.dumps(value)

    with pytest.raises(StageEventError) as caught:
        redact_event_payload(value)

    assert "synthetic-secret-value" not in str(caught.value)
    assert rendered not in str(caught.value)


def test_api_004_append_is_prefix_preserving_unique_and_monotonic(tmp_path: Path) -> None:
    first = append_stage_event(tmp_path, event())
    path = store_path(tmp_path)
    prefix = path.read_bytes()
    second_event = event(
        "event-002",
        timestamp="2026-09-05T01:02:03.100000Z",
        clocks={"wall_ms": 13, "active_ms": 9, "billed_ms": None},
    )
    second = append_stage_event(tmp_path, second_event)

    assert first.event_id == "event-001"
    assert second.event_id == "event-002"
    assert path.read_bytes().startswith(prefix)
    before_rejection = path.read_bytes()
    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_DUPLICATE_ID"):
        append_stage_event(tmp_path, event())
    assert path.read_bytes() == before_rejection


def test_api_004_parses_timestamp_order_instead_of_comparing_text(tmp_path: Path) -> None:
    append_stage_event(tmp_path, event(timestamp="2026-09-05T01:02:03.9Z"))
    earlier = event(
        "event-002",
        timestamp="2026-09-05T01:02:03.10Z",
        clocks={"wall_ms": 13, "active_ms": 9, "billed_ms": None},
    )
    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_TIMESTAMP_ORDER_INVALID"):
        append_stage_event(tmp_path, earlier)


def test_api_004_malformed_history_blocks_append_without_mutation(tmp_path: Path) -> None:
    path = store_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"event_id":"truncated"')
    before = path.read_bytes()

    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_STORE_INVALID"):
        append_stage_event(tmp_path, event())

    assert path.read_bytes() == before


def test_api_004_semantically_nonmonotonic_history_is_invalid(tmp_path: Path) -> None:
    first = event(timestamp="2026-09-05T01:02:03.9Z", clocks={"wall_ms": 14, "active_ms": 9, "billed_ms": None})
    second = event(
        "event-002",
        timestamp="2026-09-05T01:02:03.10Z",
        clocks={"wall_ms": 13, "active_ms": 9, "billed_ms": None},
    )
    path = store_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(item) for item in (first, second)) + "\n", encoding="utf-8")

    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_STORE_INVALID"):
        query_stage_events(tmp_path)


def test_api_004_query_and_export_preserve_order_and_do_not_mutate(tmp_path: Path) -> None:
    append_stage_event(tmp_path, event())
    append_stage_event(
        tmp_path,
        event(
            "event-002",
            process_id="process-002",
            attempt_id="attempt-002",
            event_type="suite_started",
            enforcement_mode="native",
        ),
    )
    before = store_path(tmp_path).read_bytes()

    assert [item.event_id for item in query_stage_events(tmp_path)] == ["event-001", "event-002"]
    assert [item.event_id for item in query_stage_events(tmp_path, process_id="process-002")] == ["event-002"]
    assert export_stage_events(tmp_path).encode() == before
    assert store_path(tmp_path).read_bytes() == before


def test_api_004_rejects_symlinked_store_boundary(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    runtime = tmp_path / ".work-bundle" / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "stage-events").symlink_to(outside, target_is_directory=True)

    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_STORE_BOUNDARY_INVALID"):
        append_stage_event(tmp_path, event())
    assert not (outside / "events-v1.jsonl").exists()


def test_dispatcher_exposes_stage_event_append_query_and_export(tmp_path: Path) -> None:
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event()), encoding="utf-8")
    commands = [
        ("stage-event-append", ["--workspace-root", str(tmp_path), "--event-file", str(event_file)]),
        ("stage-event-query", ["--workspace-root", str(tmp_path), "--process-id", "process-001"]),
        ("stage-event-export", ["--workspace-root", str(tmp_path)]),
    ]

    results = [
        subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "wb.py"), command, *args],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        for command, args in commands
    ]

    assert [result.returncode for result in results] == [0, 0, 0]
    assert json.loads(results[0].stdout)["event_id"] == "event-001"
    assert json.loads(results[1].stdout)[0]["process_id"] == "process-001"
    assert json.loads(results[2].stdout.splitlines()[0])["event_id"] == "event-001"


# ---------------------------------------------------------------------------
# On-demand read-only compiled task brief metrics (DEC-003, DEC-007, REQ-006)
# ---------------------------------------------------------------------------


def _json_bytes(value: object) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _sample_v2_task_brief(*, include_remote: bool = False, include_decisions: bool = True) -> dict[str, object]:
    brief: dict[str, object] = {
        "schema_version": 2,
        "plan_id": "plan-focus",
        "phase_id": "phase-1-foundation",
        "task_id": "task-1-schemas",
        "depends_on": [],
        "accepted_dependencies": [],
        "source_ids": ["IFACE-001", "REQ-006"],
        "goal": "Author slim v2 contracts",
        "steps": ["Author schema.", "Add unit tests."],
        "completion_criteria": ["Pytest passes."],
        "truth_basis": {
            "purpose": "Slim brief contract",
            "as_is_evidence": ["No v2 schema exists."],
            "decision_authority": ["AUTH-001: Standalone work-bundle-main."],
            "expected_delta": ["Slim v2 schema and stage_events metrics."],
            "conflict_status": "clear",
        },
        "obligations": [
            {
                "id": "IFACE-001",
                "kind": "interface",
                "text": "Define canonical compiled-task-brief-v2 schema.",
                "digest": "a" * 64,
            },
            {
                "id": "REQ-006",
                "kind": "requirement",
                "text": "Harden compiled task brief and compute metrics on demand.",
                "digest": "b" * 64,
                "origin_node_id": "if-schemas",
            },
        ],
        "interfaces": {"consumes": ["IFACE-001"], "produces": [], "external_targets": []},
        "files": {
            "path_base": "execution_root",
            "read": ["scripts/work-bundle/stage_events.py"],
            "write": ["scripts/work-bundle/stage_events.py"],
            "forbidden": [],
        },
        "target_symbols": ["stage_events.measure_task_brief_metrics"],
        "methodology": {
            "primary": "dev-test-driven-development",
            "skills": ["orch-execute-plan", "dev-test-driven-development"],
        },
        "allocated_rules": [
            {"id": "wb-truth-basis-evidence", "requirement": "Verify with pytest."}
        ],
        "executor_profile": {
            "capability": "standard",
            "context_mode": "compiled-brief",
            "review_capability": "judgment",
        },
        "evidence_applicability": {
            "metadata": {"required": False, "reasons": []},
            "repository": {"required": True, "reasons": ["source-editing"]},
            "codegraph": {"required": True, "reasons": ["source-analysis"]},
        },
        "workspace": {"root": "/workspace/demo"},
        "runtime_context": {
            "authority": "compiled",
            "histories": "runtime_lazy",
            "executor_retrieval": "forbidden",
        },
        "validation": [{"kind": "inspection", "mechanism": "Review diff."}],
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct unit tests.",
            "invariants": [],
        },
        "handoff_contract": "executor-result-v2",
        "review_required": True,
    }
    if include_decisions:
        brief["decisions"] = [
            {
                "id": "DEC-003",
                "title": "On-demand brief metrics",
                "rationale": "Compute closed 8-key metrics without sidecar files.",
                "obligation_ids": ["REQ-006"],
                "origin_node_id": "if-schemas",
            }
        ]
    if include_remote:
        brief["remote_execution"] = {
            "selected_targets": [
                {
                    "target_id": "remote.work-bundle-main.linux_dev",
                    "repository_id": "work-bundle-main",
                    "environment": "linux_dev",
                    "selection": "explicit",
                    "machine_id": "ubuntu-vm",
                    "os_family": "linux",
                    "mirror_slug": "work-bundle-main--linux_dev",
                    "preferred_sync": "rsync",
                }
            ],
            "repositories": {
                "work-bundle-main": {
                    "mode": "preferred",
                    "default_environment": "linux_dev",
                    "environments": {
                        "linux_dev": {
                            "os_family": "linux",
                            "preferred_sync": "rsync",
                            "bound": True,
                            "machine_id": "ubuntu-vm",
                            "mirror_slug": "work-bundle-main--linux_dev",
                        }
                    },
                }
            },
        }
    return brief


def _sample_v1_task_brief() -> dict[str, object]:
    return {
        "task_id": "task-legacy",
        "plan_id": "plan-legacy",
        "depends_on": [],
        "source_ids": ["REQ-001", "CON-001"],
        "goal": "Legacy brief",
        "steps": ["Step 1"],
        "completion_criteria": ["Done"],
        "truth_basis": {
            "purpose": "Legacy purpose",
            "as_is_evidence": ["Evidence"],
            "decision_authority": ["AUTH-001: Keep standalone."],
            "expected_delta": ["Delta"],
            "conflict_status": "clear",
        },
        "semantic_authority": {
            "records": {
                "REQ-001": {"canonical_field": "requirements", "digest": "a" * 64},
                "CON-001": {"canonical_field": "constraints", "digest": "b" * 64},
            },
            "interface_semantics": {},
            "validation_semantics": {},
        },
        "requirements": ["REQ-001: Implement feature cleanly."],
        "constraints": ["CON-001: Zero runtime sidecars."],
        "methodology": {"primary": "direct", "skills": ["orch-execute-plan"]},
        "allocated_rules": [{"id": "wb-truth-basis-evidence", "requirement": "Verify."}],
        "capability_projection": {
            "executor": {"capability": "standard", "reason": "task executor_profile allocation"},
            "rules": [{"id": "wb-truth-basis-evidence", "reason": "Verify."}],
            "skills": [{"id": "orch-execute-plan", "reason": "task methodology allocation"}],
            "traversal": "runtime_only",
        },
        "evidence_capability": {"result": "mapped", "reason": "Pytest", "invariants": []},
    }


def test_measure_task_brief_metrics_v2_wrapped_unwrapped_path_and_remote_execution(tmp_path: Path) -> None:
    tb = _sample_v2_task_brief(include_remote=False, include_decisions=True)
    tb_snapshot = deepcopy(tb)

    unwrapped = measure_task_brief_metrics(tb)
    wrapped = measure_task_brief_metrics({"task_brief": tb})
    assert tb == tb_snapshot  # read-only, never mutates caller dict
    assert unwrapped == wrapped
    assert set(unwrapped) == COMPILED_CONTEXT_METRIC_FIELDS
    assert unwrapped["capability_projection_bytes"] == 0
    assert unwrapped["omitted_by_reference_bytes"] == 0
    assert unwrapped["expansion_reason"] is None

    expected_semantic = _json_bytes(
        {
            "obligations": tb["obligations"],
            "decisions": tb["decisions"],
            "decision_authority": tb["truth_basis"]["decision_authority"],
        }
    )
    assert unwrapped["semantic_authority_bytes"] == expected_semantic
    assert unwrapped["allocated_rule_bytes"] == _json_bytes(tb["allocated_rules"])
    assert unwrapped["allocated_skill_bytes"] == _json_bytes(tb["methodology"]["skills"])
    assert unwrapped["evidence_projection_bytes"] == _json_bytes(tb["evidence_capability"])

    # Decisions affect v2 semantic_authority_bytes.
    no_decisions = measure_task_brief_metrics(_sample_v2_task_brief(include_decisions=False))
    assert no_decisions["semantic_authority_bytes"] < unwrapped["semantic_authority_bytes"]

    # Adding remote_execution increases task_brief_bytes (both in-memory and on-disk Path).
    tb_remote = _sample_v2_task_brief(include_remote=True, include_decisions=True)
    remote_dict_metrics = measure_task_brief_metrics({"task_brief": tb_remote})
    assert remote_dict_metrics["task_brief_bytes"] > wrapped["task_brief_bytes"]

    brief_path = tmp_path / "task-brief.yaml"
    brief_path.write_text(yaml.safe_dump({"task_brief": tb}, sort_keys=False), encoding="utf-8")
    before_files = sorted(p.name for p in tmp_path.iterdir())
    before_bytes = brief_path.read_bytes()
    path_metrics = measure_task_brief_metrics(brief_path)
    assert path_metrics["task_brief_bytes"] == len(before_bytes)
    assert sorted(p.name for p in tmp_path.iterdir()) == before_files  # zero sidecars written!
    assert brief_path.read_bytes() == before_bytes

    remote_path = tmp_path / "task-brief-remote.yaml"
    remote_path.write_text(yaml.safe_dump({"task_brief": tb_remote}, sort_keys=False), encoding="utf-8")
    remote_path_metrics = measure_task_brief_metrics(remote_path)
    assert remote_path_metrics["task_brief_bytes"] == len(remote_path.read_bytes())
    assert remote_path_metrics["task_brief_bytes"] > path_metrics["task_brief_bytes"]


def test_measure_task_brief_metrics_computes_omitted_by_reference_and_evidence_override() -> None:
    tb = _sample_v2_task_brief()
    task_data = {
        "id": "task-1-schemas",
        "date_created": yaml.safe_load("2026-12-12"),  # datetime.date resilience check
        "source_ids": ["IFACE-001", "REQ-006"],
        "source_obligations": [
            {"source_id": "IFACE-001", "semantic": "Define canonical compiled-task-brief-v2 schema."},
            {"source_id": "REQ-006", "semantic": "Harden compiled task brief and compute metrics on demand."},
        ],
        "steps": ["Satisfy IFACE-001 and REQ-006."],
        "interfaces": {"consumes": ["IFACE-001"]},
    }
    custom_evidence = [{"id": "VAL-001", "kind": "process"}]

    metrics = measure_task_brief_metrics(
        tb,
        task_data=task_data,
        evidence_projection=custom_evidence,
        expansion_reason="authority_gap",
    )
    assert metrics["omitted_by_reference_bytes"] > 0
    assert metrics["evidence_projection_bytes"] == _json_bytes(custom_evidence)
    assert metrics["expansion_reason"] == "authority_gap"

    # Without task_data, omitted_by_reference_bytes is 0.
    brief_only = measure_task_brief_metrics(tb)
    assert brief_only["omitted_by_reference_bytes"] == 0


def test_measure_task_brief_metrics_v1_fallback_matches_legacy_semantics(tmp_path: Path) -> None:
    v1 = _sample_v1_task_brief()
    expected_semantic = _json_bytes(
        {
            "semantic_authority": v1["semantic_authority"],
            "requirements": v1["requirements"],
            "constraints": v1["constraints"],
            "decision_authority": v1["truth_basis"]["decision_authority"],
        }
    )
    expected_cap = _json_bytes(v1["capability_projection"])

    dict_metrics = measure_task_brief_metrics(v1)
    assert dict_metrics["semantic_authority_bytes"] == expected_semantic
    assert dict_metrics["capability_projection_bytes"] == expected_cap
    assert dict_metrics["capability_projection_bytes"] > 0

    # Legacy on-disk brief with inline compiled_context_metrics ignores the inline wrapper for task_brief_bytes.
    legacy_path = tmp_path / "legacy-task-brief.yaml"
    legacy_path.write_text(
        yaml.safe_dump({"task_brief": v1, "compiled_context_metrics": dict_metrics}, sort_keys=False),
        encoding="utf-8",
    )
    path_metrics = measure_task_brief_metrics(legacy_path)
    assert path_metrics == dict_metrics


@pytest.mark.parametrize(
    "reason",
    [None, "failed_validation", "ambiguity", "reviewer_request", "authority_gap"],
)
def test_measure_task_brief_metrics_accepts_all_valid_expansion_reasons(reason: str | None) -> None:
    metrics = measure_task_brief_metrics(_sample_v2_task_brief(), expansion_reason=reason)
    assert metrics["expansion_reason"] == reason


@pytest.mark.parametrize("bad_reason", ["", "unknown", 123, ["ambiguity"]])
def test_measure_task_brief_metrics_rejects_invalid_expansion_reason(bad_reason: object) -> None:
    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
        measure_task_brief_metrics(_sample_v2_task_brief(), expansion_reason=bad_reason)  # type: ignore[arg-type]


def test_measure_task_brief_metrics_rejects_invalid_inputs_and_symlinks(tmp_path: Path) -> None:
    for bad_input in ("raw-string", 42, ["not", "a", "mapping"], None, {"task_brief": "not-a-dict"}):
        with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
            measure_task_brief_metrics(bad_input)  # type: ignore[arg-type]

    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
        measure_task_brief_metrics(tmp_path / "missing-brief.yaml")

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("- list-not-mapping\n", encoding="utf-8")
    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
        measure_task_brief_metrics(bad_yaml)

    real_brief = tmp_path / "real-brief.yaml"
    real_brief.write_text(yaml.safe_dump({"task_brief": _sample_v2_task_brief()}, sort_keys=False), encoding="utf-8")
    symlink_brief = tmp_path / "link-brief.yaml"
    symlink_brief.symlink_to(real_brief)
    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
        measure_task_brief_metrics(symlink_brief)

    with pytest.raises(StageEventError, match="WB_STAGE_EVENT_CONTEXT_METRICS_INVALID"):
        measure_task_brief_metrics(_sample_v2_task_brief(), task_data="not-a-mapping")  # type: ignore[arg-type]


def test_measured_brief_metrics_integrate_with_stage_events_and_preserve_historical_jsonl(tmp_path: Path) -> None:
    # 1. Historical event without compiled_context_metrics appends and reads cleanly.
    historical = append_stage_event(tmp_path, event("event-001"))
    assert historical.compiled_context_metrics is None

    # 2. New event with measured v2 brief metrics validates, appends, queries, and exports cleanly.
    brief_path = tmp_path / "task-brief.yaml"
    brief_path.write_text(
        yaml.safe_dump({"task_brief": _sample_v2_task_brief(include_remote=True)}, sort_keys=False),
        encoding="utf-8",
    )
    metrics = measure_task_brief_metrics(brief_path)
    measured_event = event(
        "event-002",
        timestamp="2026-09-05T01:02:04Z",
        clocks={"wall_ms": 20, "active_ms": 10, "billed_ms": None},
        compiled_context_metrics=metrics,
    )
    appended = append_stage_event(tmp_path, measured_event)
    assert appended.compiled_context_metrics == metrics

    records = query_stage_events(tmp_path)
    assert [r.event_id for r in records] == ["event-001", "event-002"]
    assert records[0].compiled_context_metrics is None
    assert records[1].compiled_context_metrics == metrics
    exported = [json.loads(line) for line in export_stage_events(tmp_path).splitlines()]
    assert "compiled_context_metrics" not in exported[0]
    assert exported[1]["compiled_context_metrics"] == metrics
