"""Append-only, privacy-safe diagnostic telemetry.

Stage events report operational facts only. They never issue or reinterpret a
product-review verdict, artifact qualification, or lifecycle decision.
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence


SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from invocation_observation import report_workspace

from platform_runtime import blocking_file_lock, contains_link_like_component, is_link_like


EVENT_TYPES = frozenset(
    {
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
    }
)
ENFORCEMENT_MODES = frozenset({"bootstrap_policy", "native"})
FINDING_CLASSES = frozenset(
    {
        "specification_gap",
        "decomposition_gap",
        "allocation_gap",
        "implementation_defect",
        "validation_oracle_defect",
        "environment_failure",
        "advisory_enhancement",
    }
)
JOIN_ID_FIELDS = frozenset(
    {"specification_id", "plan_id", "phase_id", "task_id", "review_id", "evaluation_id"}
)
IDENTITY_FIELDS = frozenset({"product_tree", "artifact_digest", "mutation_epoch"})
CLOCK_FIELDS = frozenset({"wall_ms", "active_ms", "billed_ms"})
COMPILED_CONTEXT_METRIC_FIELDS = frozenset(
    {
        "task_brief_bytes",
        "semantic_authority_bytes",
        "allocated_rule_bytes",
        "allocated_skill_bytes",
        "capability_projection_bytes",
        "evidence_projection_bytes",
        "omitted_by_reference_bytes",
        "expansion_reason",
    }
)
PLANNING_ECONOMICS_FIELDS = frozenset(
    {
        "initial_cardinality",
        "plan_revisions",
        "plan_reviews",
        "scope_allocation_repairs",
        "task_review_repairs",
        "validation_reruns",
        "first_green_to_final_accept_ms",
    }
)
INITIAL_CARDINALITY_FIELDS = frozenset({"phases", "tasks"})
CONTEXT_EXPANSION_REASONS = frozenset(
    {None, "failed_validation", "ambiguity", "reviewer_request", "authority_gap"}
)
LEGACY_EVENT_FIELDS = frozenset(
    {
        "event_id",
        "timestamp",
        "process_id",
        "stage",
        "attempt_id",
        "event_type",
        "enforcement_mode",
        "join_ids",
        "clocks",
        "finding_class",
        "return_reason",
        "owner",
        "identity",
        "privacy",
    }
)
OPTIONAL_EVENT_FIELDS = frozenset({"compiled_context_metrics", "planning_economics"})
EVENT_FIELDS = LEGACY_EVENT_FIELDS | OPTIONAL_EVENT_FIELDS

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_OID_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_SENSITIVE_KEY_RE = re.compile(
    r"(?:prompt|secret|credential|password|token|private.?key|full.?diff|raw.?(?:response|trace|evidence)|"
    r"private.?user.?content|content|path|cwd)",
    re.IGNORECASE,
)
_SENSITIVE_VALUE_RE = re.compile(
    r"(?:^|\s)(?:/Users/|/home/|~/|[A-Za-z]:\\|\.\./|file://|diff --git|@@|Bearer\s+|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)|(?:secret|credential|password|token|private.?key|api.?key)",
    re.IGNORECASE,
)


class StageEventError(ValueError):
    """Stable, non-disclosing API-004 validation failure."""


@dataclass(frozen=True)
class StageEventV1:
    event_id: str
    timestamp: str
    process_id: str
    stage: str
    attempt_id: str
    event_type: str
    enforcement_mode: str
    join_ids: dict[str, str | None]
    clocks: dict[str, int | None]
    finding_class: str | None
    return_reason: str | None
    owner: str | None
    identity: dict[str, str | int | None]
    privacy: str
    compiled_context_metrics: dict[str, int | str | None] | None = None
    planning_economics: dict[str, int | dict[str, int] | None] | None = None

    def to_dict(self) -> dict[str, object]:
        result = asdict(self)
        if self.compiled_context_metrics is None:
            result.pop("compiled_context_metrics")
        if self.planning_economics is None:
            result.pop("planning_economics")
        return result


def _fail(code: str) -> None:
    raise StageEventError(code)


def _is_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID_RE.fullmatch(value))


def _is_nonnegative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _parse_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
        _fail("WB_STAGE_EVENT_TIMESTAMP_INVALID")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        _fail("WB_STAGE_EVENT_TIMESTAMP_INVALID")
    if parsed.utcoffset() is None:
        _fail("WB_STAGE_EVENT_TIMESTAMP_INVALID")
    return parsed


def _scan_for_sensitive_content(value: object, *, key: str | None = None) -> None:
    if key is not None and key != "compiled_context_metrics" and _SENSITIVE_KEY_RE.search(key):
        _fail("WB_STAGE_EVENT_PRIVACY_INVALID")
    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            if not isinstance(nested_key, str):
                _fail("WB_STAGE_EVENT_PRIVACY_INVALID")
            _scan_for_sensitive_content(nested_value, key=nested_key)
    elif isinstance(value, list):
        for nested_value in value:
            _scan_for_sensitive_content(nested_value)
    elif isinstance(value, str) and _SENSITIVE_VALUE_RE.search(value):
        _fail("WB_STAGE_EVENT_PRIVACY_INVALID")


def _validate_exact_fields(value: object, expected: frozenset[str], code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != expected:
        _fail(code)
    return value


def _validate_stage_event(
    payload: Mapping[str, object], *, allow_derived_economics: bool
) -> StageEventV1:
    """Validate one closed API-004 event without retaining caller-owned containers."""

    _scan_for_sensitive_content(payload)
    if not isinstance(payload, Mapping):
        _fail("WB_STAGE_EVENT_FIELDS_INVALID")
    fields = set(payload)
    if not LEGACY_EVENT_FIELDS.issubset(fields) or not fields.issubset(EVENT_FIELDS):
        _fail("WB_STAGE_EVENT_FIELDS_INVALID")
    value = payload
    for field in ("event_id", "process_id", "attempt_id"):
        if not _is_id(value[field]):
            _fail("WB_STAGE_EVENT_ID_INVALID")
    if not isinstance(value["stage"], str) or not value["stage"].strip():
        _fail("WB_STAGE_EVENT_OPERATIONAL_VALUE_INVALID")
    _parse_timestamp(value["timestamp"])
    if not isinstance(value["event_type"], str) or value["event_type"] not in EVENT_TYPES:
        _fail("WB_STAGE_EVENT_TYPE_INVALID")
    if not isinstance(value["enforcement_mode"], str) or value["enforcement_mode"] not in ENFORCEMENT_MODES:
        _fail("WB_STAGE_EVENT_MODE_INVALID")

    join_ids = _validate_exact_fields(value["join_ids"], JOIN_ID_FIELDS, "WB_STAGE_EVENT_JOIN_IDS_INVALID")
    if any(item is not None and not _is_id(item) for item in join_ids.values()):
        _fail("WB_STAGE_EVENT_JOIN_IDS_INVALID")

    clocks = _validate_exact_fields(value["clocks"], CLOCK_FIELDS, "WB_STAGE_EVENT_CLOCK_INVALID")
    if not _is_nonnegative_int(clocks["wall_ms"]) or not _is_nonnegative_int(clocks["active_ms"]):
        _fail("WB_STAGE_EVENT_CLOCK_INVALID")
    if clocks["billed_ms"] is not None and not _is_nonnegative_int(clocks["billed_ms"]):
        _fail("WB_STAGE_EVENT_CLOCK_INVALID")
    if clocks["active_ms"] > clocks["wall_ms"]:
        _fail("WB_STAGE_EVENT_CLOCK_ORDER_INVALID")

    finding_class = value["finding_class"]
    if finding_class is not None and (
        not isinstance(finding_class, str) or finding_class not in FINDING_CLASSES
    ):
        _fail("WB_STAGE_EVENT_FINDING_CLASS_INVALID")
    for field in ("return_reason", "owner"):
        if value[field] is not None and (
            not isinstance(value[field], str) or not value[field].strip()
        ):
            _fail("WB_STAGE_EVENT_OPERATIONAL_VALUE_INVALID")

    identity = _validate_exact_fields(value["identity"], IDENTITY_FIELDS, "WB_STAGE_EVENT_IDENTITY_INVALID")
    if identity["product_tree"] is not None and (
        not isinstance(identity["product_tree"], str) or not _OID_RE.fullmatch(identity["product_tree"])
    ):
        _fail("WB_STAGE_EVENT_IDENTITY_INVALID")
    if identity["artifact_digest"] is not None and (
        not isinstance(identity["artifact_digest"], str) or not _SHA_RE.fullmatch(identity["artifact_digest"])
    ):
        _fail("WB_STAGE_EVENT_IDENTITY_INVALID")
    if identity["mutation_epoch"] is not None and not _is_nonnegative_int(identity["mutation_epoch"]):
        _fail("WB_STAGE_EVENT_IDENTITY_INVALID")
    if value["privacy"] != "operational_metadata_only":
        _fail("WB_STAGE_EVENT_PRIVACY_INVALID")

    metrics_value = value.get("compiled_context_metrics")
    metrics: dict[str, int | str | None] | None = None
    if metrics_value is not None:
        checked = _validate_exact_fields(
            metrics_value,
            COMPILED_CONTEXT_METRIC_FIELDS,
            "WB_STAGE_EVENT_CONTEXT_METRICS_INVALID",
        )
        for field in COMPILED_CONTEXT_METRIC_FIELDS - {"expansion_reason"}:
            if not _is_nonnegative_int(checked[field]):
                _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        if checked["expansion_reason"] not in CONTEXT_EXPANSION_REASONS:
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        metrics = {field: checked[field] for field in sorted(COMPILED_CONTEXT_METRIC_FIELDS)}

    economics_value = value.get("planning_economics")
    economics: dict[str, int | dict[str, int] | None] | None = None
    if economics_value is not None:
        if not allow_derived_economics:
            _fail("WB_STAGE_EVENT_ECONOMICS_INVALID")
        checked = _validate_exact_fields(
            economics_value,
            PLANNING_ECONOMICS_FIELDS,
            "WB_STAGE_EVENT_ECONOMICS_INVALID",
        )
        cardinality = _validate_exact_fields(
            checked["initial_cardinality"],
            INITIAL_CARDINALITY_FIELDS,
            "WB_STAGE_EVENT_ECONOMICS_INVALID",
        )
        if any(not _is_nonnegative_int(cardinality[field]) for field in INITIAL_CARDINALITY_FIELDS):
            _fail("WB_STAGE_EVENT_ECONOMICS_INVALID")
        count_fields = PLANNING_ECONOMICS_FIELDS - {
            "initial_cardinality",
            "first_green_to_final_accept_ms",
        }
        if any(not _is_nonnegative_int(checked[field]) for field in count_fields):
            _fail("WB_STAGE_EVENT_ECONOMICS_INVALID")
        latency = checked["first_green_to_final_accept_ms"]
        if latency is not None and not _is_nonnegative_int(latency):
            _fail("WB_STAGE_EVENT_ECONOMICS_INVALID")
        economics = {
            "initial_cardinality": {
                field: cardinality[field] for field in sorted(INITIAL_CARDINALITY_FIELDS)
            },
            **{field: checked[field] for field in sorted(count_fields)},
            "first_green_to_final_accept_ms": latency,
        }

    return StageEventV1(
        event_id=str(value["event_id"]),
        timestamp=str(value["timestamp"]),
        process_id=str(value["process_id"]),
        stage=str(value["stage"]),
        attempt_id=str(value["attempt_id"]),
        event_type=str(value["event_type"]),
        enforcement_mode=str(value["enforcement_mode"]),
        join_ids={field: join_ids[field] for field in sorted(JOIN_ID_FIELDS)},
        clocks={field: clocks[field] for field in sorted(CLOCK_FIELDS)},
        finding_class=finding_class if isinstance(finding_class, str) else None,
        return_reason=value["return_reason"] if isinstance(value["return_reason"], str) else None,
        owner=value["owner"] if isinstance(value["owner"], str) else None,
        identity={field: identity[field] for field in sorted(IDENTITY_FIELDS)},
        privacy="operational_metadata_only",
        compiled_context_metrics=metrics,
        planning_economics=economics,
    )


def validate_stage_event(payload: Mapping[str, object]) -> StageEventV1:
    """Validate one event record, including a stored derived economics projection."""

    return _validate_stage_event(payload, allow_derived_economics=True)


def derive_planning_economics(
    records: Sequence[StageEventV1],
    *,
    process_id: str,
    plan_id: str,
) -> dict[str, int | dict[str, int] | None]:
    """Derive neutral observations from one process and its bound plan prefix."""

    if not _is_id(process_id) or not _is_id(plan_id):
        _fail("WB_STAGE_EVENT_ECONOMICS_SCOPE_INVALID")
    scoped = [
        item
        for item in records
        if item.process_id == process_id
        and item.join_ids["plan_id"] == plan_id
    ]

    revision_events = [
        item
        for item in scoped
        if item.event_type in {"reslice_recorded", "control_plane_repaired"}
        and item.owner == "plan_owner"
    ]
    first_revision_index = next(
        (
            index
            for index, item in enumerate(scoped)
            if item.event_type in {"reslice_recorded", "control_plane_repaired"}
            and item.owner == "plan_owner"
        ),
        len(scoped),
    )
    initial = scoped[:first_revision_index]
    initial_phases = {
        item.join_ids["phase_id"] for item in initial if item.join_ids["phase_id"] is not None
    }
    initial_tasks = {
        item.join_ids["task_id"] for item in initial if item.join_ids["task_id"] is not None
    }
    plan_reviews = {
        item.join_ids["review_id"]
        for item in scoped
        if item.stage == "plan"
        and item.event_type == "stage_completed"
        and item.join_ids["review_id"] is not None
    }
    scope_repairs = {
        (item.process_id, item.attempt_id)
        for item in scoped
        if item.event_type in {"work_returned", "reslice_recorded", "control_plane_repaired"}
        and item.finding_class in {"decomposition_gap", "allocation_gap"}
    }
    task_review_repairs = {
        (item.process_id, item.attempt_id)
        for item in scoped
        if item.event_type == "work_returned"
        and item.finding_class == "implementation_defect"
        and item.join_ids["task_id"] is not None
        and item.join_ids["review_id"] is not None
    }
    suite_starts: dict[tuple[str, ...], int] = {}
    for item in scoped:
        if item.event_type != "suite_started":
            continue
        evaluation_id = item.join_ids["evaluation_id"]
        key = (
            ("evaluation", evaluation_id)
            if evaluation_id is not None
            else (
                "scope",
                item.process_id,
                item.stage,
                item.join_ids["plan_id"] or "",
                item.join_ids["task_id"] or "",
            )
        )
        suite_starts[key] = suite_starts.get(key, 0) + 1
    validation_reruns = sum(max(0, count - 1) for count in suite_starts.values())

    first_green = min(
        (
            _parse_timestamp(item.timestamp)
            for item in scoped
            if item.event_type == "suite_completed"
            and item.finding_class is None
            and item.return_reason is None
        ),
        default=None,
    )
    final_accept = max(
        (
            _parse_timestamp(item.timestamp)
            for item in scoped
            if item.event_type == "stage_completed"
            and item.stage == "integrated_implementation"
            and item.join_ids["review_id"] is not None
            and item.finding_class is None
            and item.return_reason is None
        ),
        default=None,
    )
    latency = None
    if first_green is not None and final_accept is not None and final_accept >= first_green:
        latency = int((final_accept - first_green).total_seconds() * 1000)
    return {
        "initial_cardinality": {"phases": len(initial_phases), "tasks": len(initial_tasks)},
        "plan_revisions": len({(item.process_id, item.attempt_id) for item in revision_events}),
        "plan_reviews": len(plan_reviews),
        "scope_allocation_repairs": len(scope_repairs),
        "task_review_repairs": len(task_review_repairs),
        "validation_reruns": validation_reruns,
        "first_green_to_final_accept_ms": latency,
    }


def _plain_data(value: Any) -> Any:
    """Recursively normalize read-only mappings/sequences and date scalars for safe encoding."""
    if isinstance(value, Mapping):
        return {str(key): _plain_data(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_data(child) for child in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _encoded_json_bytes(value: Any) -> int:
    try:
        rendered = json.dumps(
            _plain_data(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    except (TypeError, ValueError):
        _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
    return len(rendered.encode("utf-8"))


def _yaml_safe_loader_without_timestamps(yaml_module: Any) -> type:
    base_loader = getattr(yaml_module, "CSafeLoader", yaml_module.SafeLoader)
    cached = getattr(yaml_module, "_wb_stage_events_loader", None)
    if cached is not None:
        return cached

    class _PlainScalarLoader(base_loader):
        """Safe YAML loader keeping ISO date/timestamp scalars as plain text."""

    _PlainScalarLoader.yaml_implicit_resolvers = copy.deepcopy(base_loader.yaml_implicit_resolvers)
    for key, resolvers in list(_PlainScalarLoader.yaml_implicit_resolvers.items()):
        _PlainScalarLoader.yaml_implicit_resolvers[key] = [
            resolver for resolver in resolvers if resolver[0] != "tag:yaml.org,2002:timestamp"
        ]
    setattr(yaml_module, "_wb_stage_events_loader", _PlainScalarLoader)
    return _PlainScalarLoader


def _is_v2_task_brief(task_brief: Mapping[str, Any]) -> bool:
    if task_brief.get("schema_version") == 2:
        return True
    if "obligations" in task_brief and not any(
        key in task_brief for key in ("semantic_authority", "requirements", "constraints")
    ):
        return True
    return False


def _collect_obligation_texts(
    task_brief: Mapping[str, Any],
    task_data: Mapping[str, Any],
) -> dict[str, str]:
    records: dict[str, str] = {}
    raw_source_obligations = task_data.get("source_obligations")
    if isinstance(raw_source_obligations, list):
        for item in raw_source_obligations:
            if not isinstance(item, Mapping):
                continue
            sid = item.get("source_id")
            semantic = item.get("semantic")
            if isinstance(sid, str) and sid.strip() and isinstance(semantic, str) and semantic.strip():
                records[sid.strip()] = semantic.strip()
    raw_obligations = task_brief.get("obligations")
    if isinstance(raw_obligations, list):
        for item in raw_obligations:
            if not isinstance(item, Mapping):
                continue
            sid = item.get("id")
            text = item.get("text")
            if (
                isinstance(sid, str)
                and sid.strip()
                and sid.strip() not in records
                and isinstance(text, str)
                and text.strip()
            ):
                records[sid.strip()] = text.strip()
    for field in ("requirements", "constraints"):
        entries = task_brief.get(field)
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, str) and ":" in entry:
                    sid, rest = entry.split(":", 1)
                    sid = sid.strip()
                    rest = rest.strip()
                    if sid and rest and sid not in records:
                        records[sid] = rest
    semantic_authority = task_brief.get("semantic_authority")
    if isinstance(semantic_authority, Mapping):
        for section in ("interface_semantics", "validation_semantics"):
            mapping = semantic_authority.get(section)
            if isinstance(mapping, Mapping):
                for sid, entry in mapping.items():
                    if (
                        isinstance(sid, str)
                        and sid.strip()
                        and sid.strip() not in records
                        and isinstance(entry, str)
                    ):
                        text = entry.removeprefix(f"{sid}:").strip()
                        if text:
                            records[sid.strip()] = text
    return records


def _compute_omitted_by_reference_bytes(
    task_brief: Mapping[str, Any],
    task_data: Mapping[str, Any] | None,
) -> int:
    if task_data is None:
        return 0
    if not isinstance(task_data, Mapping):
        _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
    raw_ids = task_brief.get("source_ids")
    if not isinstance(raw_ids, list):
        raw_ids = task_data.get("source_ids")
    source_ids: list[str] = []
    if isinstance(raw_ids, list):
        for item in raw_ids:
            if isinstance(item, str) and item.strip() and item.strip() not in source_ids:
                source_ids.append(item.strip())
    if not source_ids:
        return 0
    records = _collect_obligation_texts(task_brief, task_data)
    try:
        serialized_task = json.dumps(_plain_data(task_data), sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
    omitted = 0
    for identifier in source_ids:
        record_text = records.get(identifier)
        if not record_text:
            continue
        duplicate_references = max(0, serialized_task.count(identifier) - 1)
        omitted += duplicate_references * max(
            0, len(record_text.encode("utf-8")) - len(identifier.encode("utf-8"))
        )
    return omitted


def measure_task_brief_metrics(
    brief_or_path: Path | os.PathLike[str] | Mapping[str, Any],
    *,
    task_data: Mapping[str, Any] | None = None,
    evidence_projection: Any = None,
    expansion_reason: str | None = None,
) -> dict[str, int | str | None]:
    """Measure closed 8-key compiled context metrics on demand without sidecars.

    Accepts a compiled ``task-brief.yaml`` path or a wrapped/unwrapped brief
    mapping. Pure read-only: never writes sidecar files or mutates caller data.
    """
    if expansion_reason is not None and (
        not isinstance(expansion_reason, str) or expansion_reason not in CONTEXT_EXPANSION_REASONS
    ):
        _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")

    import yaml

    raw_bytes: bytes | None = None
    if isinstance(brief_or_path, (Path, os.PathLike)):
        path = Path(brief_or_path)
        if is_link_like(path) or not path.is_file():
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        try:
            raw_bytes = path.read_bytes()
            text = raw_bytes.decode("utf-8")
            parsed = yaml.load(text, Loader=_yaml_safe_loader_without_timestamps(yaml))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        if not isinstance(parsed, Mapping):
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
    elif isinstance(brief_or_path, Mapping):
        parsed = brief_or_path
    else:
        _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")

    if "task_brief" in parsed:
        inner = parsed["task_brief"]
        if not isinstance(inner, Mapping):
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        task_brief: Mapping[str, Any] = inner
        has_inline_metrics = "compiled_context_metrics" in parsed
    else:
        task_brief = parsed
        has_inline_metrics = False

    if raw_bytes is not None and not has_inline_metrics:
        task_brief_bytes = len(raw_bytes)
    else:
        try:
            rendered_yaml = yaml.safe_dump(
                {"task_brief": _plain_data(task_brief)},
                sort_keys=False,
                allow_unicode=True,
            )
        except (TypeError, ValueError, yaml.YAMLError):
            _fail("WB_STAGE_EVENT_CONTEXT_METRICS_INVALID")
        task_brief_bytes = len(rendered_yaml.encode("utf-8"))

    is_v2 = _is_v2_task_brief(task_brief)
    truth_basis = task_brief.get("truth_basis")
    decision_authority = (
        truth_basis.get("decision_authority", []) if isinstance(truth_basis, Mapping) else []
    )
    if is_v2:
        semantic_projection: dict[str, Any] = {
            "obligations": task_brief.get("obligations", []),
            "decisions": task_brief.get("decisions", []),
            "decision_authority": decision_authority,
        }
        capability_projection_bytes = 0
    else:
        semantic_projection = {
            "semantic_authority": task_brief.get("semantic_authority", {}),
            "requirements": task_brief.get("requirements", []),
            "constraints": task_brief.get("constraints", []),
            "decision_authority": decision_authority,
        }
        raw_cap = task_brief.get("capability_projection")
        capability_projection_bytes = (
            _encoded_json_bytes(raw_cap)
            if "capability_projection" in task_brief and raw_cap is not None
            else 0
        )

    methodology = task_brief.get("methodology")
    skills = methodology.get("skills", []) if isinstance(methodology, Mapping) else []

    return {
        "task_brief_bytes": task_brief_bytes,
        "semantic_authority_bytes": _encoded_json_bytes(semantic_projection),
        "allocated_rule_bytes": _encoded_json_bytes(task_brief.get("allocated_rules", [])),
        "allocated_skill_bytes": _encoded_json_bytes(skills),
        "capability_projection_bytes": capability_projection_bytes,
        "evidence_projection_bytes": _encoded_json_bytes(
            evidence_projection
            if evidence_projection is not None
            else task_brief.get("evidence_capability", {})
        ),
        "omitted_by_reference_bytes": _compute_omitted_by_reference_bytes(task_brief, task_data),
        "expansion_reason": expansion_reason,
    }


def redact_event_payload(payload: Mapping[str, object]) -> dict[str, object]:
    """Fail closed on non-operational content and return the closed public record."""

    return validate_stage_event(payload).to_dict()


def _event_store_path(workspace_root: Path, *, create_parent: bool) -> Path:
    if is_link_like(workspace_root.expanduser()):
        _fail("WB_STAGE_EVENT_STORE_BOUNDARY_INVALID")
    root = workspace_root.resolve(strict=True)
    path = root / ".work-bundle" / "runtime" / "stage-events" / "events-v1.jsonl"
    current = root
    for component in path.relative_to(root).parts[:-1]:
        current = current / component
        if is_link_like(current):
            _fail("WB_STAGE_EVENT_STORE_BOUNDARY_INVALID")
    if create_parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.exists() and (
        path.parent.resolve() != path.parent
        or contains_link_like_component(path.parent, anchor=root)
    ):
        _fail("WB_STAGE_EVENT_STORE_BOUNDARY_INVALID")
    if is_link_like(path):
        _fail("WB_STAGE_EVENT_STORE_BOUNDARY_INVALID")
    report_workspace(root)
    return path


def _load_locked(handle) -> list[StageEventV1]:
    handle.seek(0)
    raw = handle.read()
    if not raw:
        return []
    try:
        text = raw.decode("utf-8")
        if not text.endswith("\n"):
            _fail("WB_STAGE_EVENT_STORE_INVALID")
        records = [
            _validate_stage_event(json.loads(line), allow_derived_economics=True)
            for line in text.splitlines()
        ]
    except (UnicodeDecodeError, json.JSONDecodeError, StageEventError, TypeError):
        _fail("WB_STAGE_EVENT_STORE_INVALID")
    if len({record.event_id for record in records}) != len(records):
        _fail("WB_STAGE_EVENT_STORE_INVALID")
    previous_by_attempt: dict[tuple[str, str], tuple[datetime, int]] = {}
    for record in records:
        key = (record.process_id, record.attempt_id)
        current = (_parse_timestamp(record.timestamp), int(record.clocks["wall_ms"]))
        previous = previous_by_attempt.get(key)
        if previous is not None and (current[0] < previous[0] or current[1] < previous[1]):
            _fail("WB_STAGE_EVENT_STORE_INVALID")
        previous_by_attempt[key] = current
    return records


def append_stage_event(workspace_root: Path, payload: Mapping[str, object]) -> StageEventV1:
    """Append one event atomically after validating all existing history."""

    if "planning_economics" in payload:
        _fail("WB_STAGE_EVENT_ECONOMICS_INVALID")
    record = validate_stage_event(payload)
    path = _event_store_path(Path(workspace_root), create_parent=True)
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError:
        _fail("WB_STAGE_EVENT_STORE_BOUNDARY_INVALID")
    with os.fdopen(descriptor, "r+b") as handle:
        with blocking_file_lock(handle):
            existing = _load_locked(handle)
            if any(item.event_id == record.event_id for item in existing):
                _fail("WB_STAGE_EVENT_DUPLICATE_ID")
            same_attempt = [
                item
                for item in existing
                if item.process_id == record.process_id and item.attempt_id == record.attempt_id
            ]
            if same_attempt:
                previous = same_attempt[-1]
                if _parse_timestamp(record.timestamp) < _parse_timestamp(previous.timestamp):
                    _fail("WB_STAGE_EVENT_TIMESTAMP_ORDER_INVALID")
                if int(record.clocks["wall_ms"]) < int(previous.clocks["wall_ms"]):
                    _fail("WB_STAGE_EVENT_WALL_CLOCK_ORDER_INVALID")
            if record.event_type == "stage_completed" and record.stage == "integrated_implementation":
                derived = record.to_dict()
                derived["planning_economics"] = derive_planning_economics(
                    [*existing, record],
                    process_id=record.process_id,
                    plan_id=record.join_ids["plan_id"],
                )
                record = _validate_stage_event(derived, allow_derived_economics=True)
            encoded = (json.dumps(record.to_dict(), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            handle.seek(0, os.SEEK_END)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
    return record


def query_stage_events(
    workspace_root: Path,
    *,
    process_id: str | None = None,
    attempt_id: str | None = None,
    event_type: str | None = None,
) -> list[StageEventV1]:
    """Read validated events in append order with bounded operational filters."""

    for value in (process_id, attempt_id):
        if value is not None and not _is_id(value):
            _fail("WB_STAGE_EVENT_QUERY_INVALID")
    if event_type is not None and event_type not in EVENT_TYPES:
        _fail("WB_STAGE_EVENT_QUERY_INVALID")
    path = _event_store_path(Path(workspace_root), create_parent=False)
    if not path.exists():
        return []
    with path.open("rb") as handle:
        with blocking_file_lock(handle, shared=True):
            records = _load_locked(handle)
    return [
        record
        for record in records
        if (process_id is None or record.process_id == process_id)
        and (attempt_id is None or record.attempt_id == attempt_id)
        and (event_type is None or record.event_type == event_type)
    ]


def export_stage_events(workspace_root: Path) -> str:
    """Return the validated JSONL stream byte-for-byte without mutating it."""

    path = _event_store_path(Path(workspace_root), create_parent=False)
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        with blocking_file_lock(handle, shared=True):
            raw = handle.read()
            handle.seek(0)
            _load_locked(handle)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        _fail("WB_STAGE_EVENT_STORE_INVALID")


def cmd_stage_events(command: str, argv: list[str]) -> int:
    from infrastructure import WBArgumentParser

    parser = WBArgumentParser(prog=f"wb.py {command}")
    parser.add_argument("--workspace-root", required=True, type=Path)
    if command == "stage-event-append":
        parser.add_argument("--event-file", required=True, type=Path)
    elif command == "stage-event-query":
        parser.add_argument("--process-id", observation_safe=True)
        parser.add_argument("--attempt-id", observation_safe=True)
        parser.add_argument("--event-type")
    args = parser.parse_args(argv)
    try:
        if command == "stage-event-append":
            payload = json.loads(args.event_file.read_text(encoding="utf-8"))
            print(json.dumps(append_stage_event(args.workspace_root, payload).to_dict(), sort_keys=True))
        elif command == "stage-event-query":
            records = query_stage_events(
                args.workspace_root,
                process_id=args.process_id,
                attempt_id=args.attempt_id,
                event_type=args.event_type,
            )
            print(json.dumps([record.to_dict() for record in records], sort_keys=True))
        elif command == "stage-event-export":
            sys.stdout.write(export_stage_events(args.workspace_root))
        else:
            _fail("WB_STAGE_EVENT_COMMAND_INVALID")
    except (OSError, TypeError, json.JSONDecodeError, StageEventError):
        print(json.dumps({"status": "blocked", "failure_code": "WB_STAGE_EVENT_OPERATION_FAILED"}))
        return 1
    return 0
