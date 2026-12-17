"""Parity, AST compilation, progressive CLI guide, and pre-strict diagnostic tests."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import script_guide


EXPECTED_CATEGORIES = {
    "wb": (
        "workspace-setup",
        "execution-workspaces",
        "rules-and-audit",
        "credentials-and-defects",
        "perspectives",
    ),
    "orch": (
        "specifications-and-outlines",
        "plans-and-tasks",
        "execution-and-review",
        "planning-and-sprints",
        "diagnostics-and-state",
    ),
    "ks": (
        "knowledge-retrieval",
        "knowledge-mutation",
        "knowledge-maintenance",
    ),
    "remote": (
        "setup-and-targets",
        "execution-and-jobs",
        "lifecycle",
    ),
}

FORBIDDEN_SEMANTIC_VERDICT_KEYS = frozenset({
    "semantic_verdict",
    "applicability_score",
    "confidence_score",
    "workflow_gate",
    "recommended_verdict",
    "auto_remediate",
})


def run_cli(tmp_path: Path, script_name: str, argv: list[str], *, log: bool = True) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    real_home = Path.home()
    config = tmp_path / "home" / ".work-bundle"
    config.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "USERPROFILE": str(tmp_path / "home"),
        "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR") or str(real_home / ".cache" / "uv"),
        "UV_PYTHON_INSTALL_DIR": os.environ.get("UV_PYTHON_INSTALL_DIR") or str(real_home / ".local" / "share" / "uv" / "python"),
        "UV_OFFLINE": os.environ.get("UV_OFFLINE", "1"),
        "WB_CONFIG_ROOT": str(config),
        "WB_WORK_BUNDLE_ROOT": str(ROOT),
        "WORK_BUNDLE_INVOCATION_LOG": "1" if log else "0",
    }
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / script_name), *argv],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    rows: list[dict] = []
    db = config / "usage" / "invocations.sqlite3"
    if db.exists():
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute("SELECT * FROM invocation ORDER BY id")]
    return result, rows


def _live_command_names(surface: str) -> set[str]:
    with script_guide._isolated_surface(surface) as surface_dir:
        disp = script_guide._load_module_file(f"_test_parity_{surface}", surface_dir / "dispatcher.py")
        if surface == "wb":
            return set(disp.command_routes().keys())
        parser = disp.build_parser()
        sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        return set(sub.choices.keys())


def _walk_keys(obj: object) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_walk_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.update(_walk_keys(item))
    return found


# ---------------------------------------------------------------------------
# 1. Registry Parity & Disjointness (REQ-003, AC-002, VAL-001)
# ---------------------------------------------------------------------------

def test_registry_invariants_and_exact_category_slugs():
    assert script_guide.validate_registry_invariants() == []
    for surface, expected_slugs in EXPECTED_CATEGORIES.items():
        actual_slugs = tuple(cat.slug for cat in script_guide.categories_for_surface(surface))
        assert actual_slugs == expected_slugs


@pytest.mark.parametrize("surface", ["wb", "orch", "ks", "remote"])
def test_100_percent_live_route_parity_and_disjoint_categories(surface: str):
    live_routes = _live_command_names(surface)
    canonical = set(script_guide.canonical_command_names(surface))
    aliases = {a.alias for a in script_guide.alias_specs(surface)}
    retired = {r.command for r in script_guide.retired_specs(surface)}
    categories = {c.slug for c in script_guide.categories_for_surface(surface)}

    # 100% live parity: every live route is classified once and only once
    classified = canonical | aliases | retired
    assert classified == live_routes, f"{surface} drift: missing={live_routes - classified}, extra={classified - live_routes}"
    assert canonical.isdisjoint(aliases)
    assert canonical.isdisjoint(retired)
    assert aliases.isdisjoint(retired)
    # Category slugs strictly disjoint from ALL canonical, aliased, and retired command names
    assert categories.isdisjoint(live_routes)


# ---------------------------------------------------------------------------
# 2. Level 0, Cross-Surface Level 0, Level 1, and Level 2 Reachability (API-001, DEC-005)
# ---------------------------------------------------------------------------

def test_level0_all_and_per_surface_reachability():
    all_data = script_guide.build_level0_all()
    assert all_data["level"] == 0
    assert all_data["scope"] == "all"
    assert [s["surface"] for s in all_data["surfaces"]] == ["wb", "orch", "ks", "remote"]

    total = 0
    for surf_entry in all_data["surfaces"]:
        surface = surf_entry["surface"]
        lvl0 = script_guide.build_level0(surface)
        assert lvl0 == surf_entry
        assert sum(c["command_count"] for c in lvl0["categories"]) == lvl0["canonical_command_count"]
        total += lvl0["canonical_command_count"]

        seen_in_level1: set[str] = set()
        aliases = {a.alias for a in script_guide.alias_specs(surface)}
        retired = {r.command for r in script_guide.retired_specs(surface)}
        for cat in lvl0["categories"]:
            lvl1 = script_guide.build_level1(surface, cat["slug"])
            assert lvl1["level"] == 1
            assert lvl1["command_count"] == cat["command_count"]
            names = {c["command"] for c in lvl1["commands"]}
            # Aliases and retired routes MUST stay hidden from Level 1
            assert names.isdisjoint(aliases)
            assert names.isdisjoint(retired)
            seen_in_level1.update(names)

        assert seen_in_level1 == set(script_guide.canonical_command_names(surface))
    assert all_data["total_canonical_commands"] == total


@pytest.mark.parametrize("surface", ["wb", "orch", "ks", "remote"])
def test_level2_compiles_every_canonical_command_bounded_and_pure_mechanics(surface: str):
    required_keys = {
        "level", "status", "surface", "script", "category", "command",
        "alias_of", "retired_replacement", "summary", "effect_kind",
        "workspace_resolution_flags", "cli_args", "payload_contract",
        "output_contract", "error_codes", "minimal_example",
    }
    for cmd_name in script_guide.canonical_command_names(surface):
        ast = script_guide.build_level2(surface, cmd_name)
        assert required_keys <= set(ast.keys())
        assert ast["level"] == 2
        assert ast["status"] == "canonical"
        assert ast["surface"] == surface
        assert ast["command"] == cmd_name
        assert ast["alias_of"] is None
        assert ast["retired_replacement"] is None
        assert ast["effect_kind"] in {"read", "write", "lifecycle", "diagnostic"}
        assert isinstance(ast["cli_args"], list)
        assert isinstance(ast["output_contract"], dict)
        assert "write_effect" in ast["output_contract"] and "index_effect" in ast["output_contract"]
        assert isinstance(ast["minimal_example"], dict) and "cli" in ast["minimal_example"]

        # Bounded serialized JSON size and compact rendering works cleanly
        serialized = json.dumps(ast, ensure_ascii=False)
        assert len(serialized.encode("utf-8")) < 128 * 1024, f"{surface} {cmd_name} AST exceeded 128 KiB"
        compact = script_guide.render_compact(ast)
        assert cmd_name in compact

        # CON-002: zero script-owned semantic verdict or applicability score fields
        assert _walk_keys(ast).isdisjoint(FORBIDDEN_SEMANTIC_VERDICT_KEYS)


def test_wb_live_parser_introspection_covers_all_handlers():
    """Verify wb.py handlers' real WBArgumentParser flags are introspected directly."""
    init_ast = script_guide.build_level2("wb", "init-workspace")
    init_flags = {f for arg in init_ast["cli_args"] for f in arg["flags"]}
    assert {"--slug", "--repository", "--mode", "--dry-run", "--apply"} <= init_flags
    # Mutually exclusive group captured cleanly
    dry_run = next(arg for arg in init_ast["cli_args"] if "--dry-run" in arg["flags"])
    apply_arg = next(arg for arg in init_ast["cli_args"] if "--apply" in arg["flags"])
    assert dry_run["mutex_group"] is not None and dry_run["mutex_group"] == apply_arg["mutex_group"]

    # Zero-arg route merge-skill-hints does not crash or print side-effect stdout
    hints_ast = script_guide.build_level2("wb", "merge-skill-hints")
    assert hints_ast["cli_args"] == []

    # evaluation-identity-freeze (ObservedArgumentParser in scripts/orchestration/evaluation_identity.py)
    eval_ast = script_guide.build_level2("wb", "evaluation-identity-freeze")
    assert len(eval_ast["cli_args"]) >= 10


def test_level2_alias_and_retired_resolution():
    for alias in script_guide.alias_specs("wb"):
        ast = script_guide.build_level2("wb", alias.alias)
        assert ast["status"] == "alias"
        assert ast["command"] == alias.canonical
        assert ast["alias_of"] == alias.canonical
        assert ast["requested_alias"] == alias.alias
        assert ast["retired_replacement"] is None
        assert "Alias:" in script_guide.render_compact(ast)

    for retired in script_guide.retired_specs("wb"):
        ast = script_guide.build_level2("wb", retired.command)
        assert ast["status"] == "retired"
        assert ast["command"] == retired.command
        assert ast["retired_replacement"] == retired.replacement
        assert ast["error_code"] == retired.error_code
        assert retired.replacement in ast["next"]
        compact = script_guide.render_compact(ast)
        assert "[RETIRED]" in compact and retired.replacement in compact


# ---------------------------------------------------------------------------
# 3. Contract & Schema AST Compilation Across ALL Authoritative Sources (REQ-004, AC-003)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "command,expected_schema,expected_caller_keys,expected_script_owned",
    [
        ("write-spec", "specification-v4", {"truth_basis", "scope", "business_flow", "implementation_flow", "knowledge_disposition", "semantic_model_disposition"}, {"artifact_type", "id", "title", "status"}),
        ("write-plan", "plan-v2", {"source_coverage", "strategy", "phase_index", "completion_criteria"}, {"artifact_type", "id", "source_spec_id"}),
        ("write-phase", "phase-v4", {"order", "source_ids", "task_index", "completion_criteria"}, {"artifact_type", "id", "plan_id"}),
        ("write-task", "task-v6", {"order", "task_type", "truth_basis", "source_obligations", "steps", "completion_criteria"}, {"artifact_type", "id", "plan_id", "phase_id"}),
        ("write-task-plan", "task-plan-v4", {"goal", "methodology", "scope", "steps", "essential_checks"}, {"artifact_type", "id", "title"}),
        ("write-executor-result", "executor-result-v2", {"result_state", "summary", "changes", "validation_observations"}, {"artifact_type", "id", "plan_id", "task_id"}),
        ("write-implementation-review", "implementation-review-v4", {"scope", "target", "verdict", "findings"}, {"artifact_type", "id", "plan_id"}),
        ("write-accepted-task-result", "accepted-task-result-v4", {"product_identity", "executor_result", "implementation_review", "validation_outcomes"}, {"artifact_type", "id", "plan_id", "task_id", "authority_identity"}),
        ("write-final-workflow-review", "final-workflow-review-v3", {"specification_id", "plan_identity", "verdict", "archive_ready", "semantic_model_disposition"}, {"artifact_type", "id", "plan_id", "stage_binding"}),
        ("write-outline", "outline-specification-v4", {"project", "outcomes", "boundaries", "stages", "completion", "business_flow_outline", "modules", "contracts"}, {"artifact_type", "id", "title"}),
        ("write-agenda", "agenda-v1", {"title", "kind", "status", "description"}, {"artifact_type", "id", "workspace_id"}),
        ("write-sprint", "sprint-v1", {"title", "goal", "status", "members"}, {"artifact_type", "id", "workspace_id"}),
        ("write-semantic-model", "semantic-model-v2", {"title", "summary", "partitions", "relations_present"}, {"artifact_type", "schema_version", "id", "workspace_id"}),
    ],
)
def test_orchestration_catalog_v15_ast_compilation(command, expected_schema, expected_caller_keys, expected_script_owned):
    ast = script_guide.build_level2("orch", command)
    pc = ast["payload_contract"]
    assert pc["schema_id"] == expected_schema
    caller_fields = pc["caller_fields"]
    script_owned = set(pc["script_owned_fields"])

    assert expected_caller_keys <= set(caller_fields.keys())
    assert expected_script_owned <= script_owned
    # Strict separation: no script-owned field appears in caller_fields or minimal_example payload
    assert set(caller_fields.keys()).isdisjoint(script_owned)
    payload_example = ast["minimal_example"].get("payload")
    assert isinstance(payload_example, dict)
    assert set(payload_example.keys()).isdisjoint(script_owned)


def test_orchestration_reader_schemas_and_cross_file_ref_resolution():
    # Catalog v17 primary + read_variants schemas exposed in reader_compatible_schemas
    plan_ast = script_guide.build_level2("orch", "write-plan")
    assert set(plan_ast["payload_contract"]["reader_compatible_schemas"]) == {"plan-v2"}

    phase_ast = script_guide.build_level2("orch", "write-phase")
    assert {"phase-v3", "phase-v4"} <= set(phase_ast["payload_contract"]["reader_compatible_schemas"])
    assert phase_ast["payload_contract"]["schema_id"] == "phase-v4"
    assert "delivery" not in phase_ast["payload_contract"]["caller_fields"]
    assert "delivery" not in (phase_ast["minimal_example"].get("payload") or {})
    rendered_phase = script_guide.render_compact(phase_ast)
    assert "delivery:" not in rendered_phase

    # Cross-file $ref resolution in specification-v4 (specification-v2 + task-v3 + semantic-flow-v1)
    outline_ast = script_guide.build_level2("orch", "write-outline")
    assert {"outline-specification-v2", "outline-specification-v3", "outline-specification-v4"} <= set(outline_ast["payload_contract"]["reader_compatible_schemas"])
    spec_ast = script_guide.build_level2("orch", "write-spec")
    cf = spec_ast["payload_contract"]["caller_fields"]
    assert "fields" in cf["truth_basis"]
    assert {"purpose", "as_is_evidence", "decision_authority", "expected_delta", "conflict_status"} <= set(cf["truth_basis"]["fields"].keys())
    assert "fields" in cf["scope"]
    assert "fields" in cf["business_flow"]
    assert "fields" in cf["implementation_flow"]
    assert "fields" in cf["knowledge_disposition"]


def test_write_spec_ast_emits_untruncated_advised_options_tendency_within_cap(tmp_path: Path):
    spec_ast = script_guide.build_level2("orch", "write-spec")
    serialized = json.dumps(spec_ast, ensure_ascii=False).encode("utf-8")
    assert len(serialized) < 128 * 1024, f"write-spec AST exceeded 128 KiB: {len(serialized)} bytes"

    advised = (
        spec_ast["payload_contract"]["caller_fields"]["context"]["fields"]["questions"]["items"]["fields"][
            "advised_options"
        ]
    )
    items = advised["items"]
    assert items.get("combinator") == "oneOf"
    variants = items["variants"]
    assert len(variants) == 2

    str_variant = next(v for v in variants if v.get("type") == "string")
    assert str_variant.get("min_length") == 1

    obj_variant = next(v for v in variants if v.get("type") == "object")
    assert not obj_variant.get("truncated"), f"advised_options object variant was truncated: {obj_variant}"
    assert obj_variant.get("additional_properties") is False
    fields = obj_variant["fields"]
    assert set(fields.keys()) == {"id", "label", "tendency", "summary", "tradeoffs", "recommended"}
    for req_field in ("label", "tendency", "summary"):
        assert fields[req_field]["required"] is True
        assert not fields[req_field].get("truncated")
    for opt_field in ("id", "tradeoffs", "recommended"):
        assert fields[opt_field]["required"] is False
        assert not fields[opt_field].get("truncated")

    assert fields["tendency"]["enum"] == [
        "fundamental",
        "incremental-compromise",
        "transitional-compromise",
        "conservative-deferral",
        "convenience-tradeoff",
    ]

    # Cycle safety remains intact through transparent combinator/array wrappers.
    cyclic_schema = tmp_path / "cyclic.schema.json"
    cyclic_schema.write_text(
        json.dumps(
            {
                "$defs": {
                    "node": {
                        "type": "array",
                        "items": {"oneOf": [{"type": "string"}, {"$ref": "#/$defs/node"}]},
                    }
                },
                "$ref": "#/$defs/node",
            }
        ),
        encoding="utf-8",
    )
    compiler = script_guide._SchemaCompiler()
    compiled = compiler.compile_node(compiler.load_schema(cyclic_schema), cyclic_schema)
    assert compiled["items"]["variants"][1] == {"ref_cycle": "#/$defs/node"}


def test_standalone_orchestration_request_schemas():
    # watchpoint-migration-request-v1
    wp = script_guide.build_level2("orch", "migrate-watchpoints")
    assert wp["payload_contract"]["schema_id"] == "watchpoint-migration-request-v1"
    assert {"schema_version", "watchpoints", "references"} <= set(wp["payload_contract"]["caller_fields"].keys())

    # task-plan-migration-v2
    tpm = script_guide.build_level2("orch", "migrate-task-plans")
    assert tpm["payload_contract"]["schema_id"] == "task-plan-migration-v2"
    assert {"schema_version", "items"} <= set(tpm["payload_contract"]["caller_fields"].keys())
    item_fields = tpm["payload_contract"]["caller_fields"]["items"]["items"]["fields"]
    assert "classification" in item_fields and "plan" in item_fields

    # sprint-entry-v1 with script-owned fields separated
    se = script_guide.build_level2("orch", "append-sprint-entry")
    assert se["payload_contract"]["schema_id"] == "sprint-entry-v1"
    assert set(se["payload_contract"]["script_owned_fields"]) == {"id", "recorded_at", "schema_version", "workspace_id"}
    assert {"kind", "text", "target"} <= set(se["payload_contract"]["caller_fields"].keys())
    assert set(se["payload_contract"]["caller_fields"]).isdisjoint({"id", "recorded_at", "schema_version", "workspace_id"})


@pytest.mark.parametrize("command", ["write-note", "mutate-knowledge"])
def test_ks_note_contract_and_request_envelope_ast_and_valid_example(command: str):
    ast = script_guide.build_level2("ks", command)
    pc = ast["payload_contract"]
    assert pc["schema_id"] == "note-contract-v3"
    envelope = pc["request_envelope"]
    assert set(envelope["required_fields"]) == {"effect", "kind", "path", "expected_digest", "record", "body"}
    assert set(envelope["effects"]) == {"create", "update", "transition", "supersede", "deprecate"}

    # $ref #/$defs/evidence resolved into oneOf variants
    evidence_items = pc["caller_fields"]["evidence"]["items"]
    assert evidence_items["combinator"] == "oneOf"
    assert len(evidence_items["variants"]) == 2

    # First-attempt valid authoring check: minimal_example["payload"]["record"] validates directly against note-contract-v3.schema.json!
    payload = ast["minimal_example"]["payload"]
    assert set(payload.keys()) == {"effect", "kind", "path", "expected_digest", "record", "body"}
    schema = json.loads((ROOT / "references/assets/keep-summarizing/contract/note-contract-v3.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(payload["record"])


def test_infrastructure_catalog_and_work_bundle_schemas():
    infra_catalog = yaml.safe_load((ROOT / "references/assets/infrastructure/contract/infrastructure-schema-catalog-v2.yaml").read_text(encoding="utf-8"))
    covered_infra_families: set[str] = set()
    for surface in ("wb", "orch", "ks", "remote"):
        for cmd in script_guide.commands_for_surface(surface):
            if cmd.contract.kind == "infrastructure-catalog" and cmd.contract.family:
                covered_infra_families.add(cmd.contract.family)
                ast = script_guide.build_level2(surface, cmd.command)
                assert ast["payload_contract"]["family"] == cmd.contract.family
                assert ast["payload_contract"]["caller_fields"]
    # All 11 families in infrastructure-schema-catalog-v2.yaml are bound and compiled!
    assert covered_infra_families == set(infra_catalog["families"].keys())

    # repository-remote-execution bound on remote.py repo-mark
    repo_mark_ast = script_guide.build_level2("remote", "repo-mark")
    assert repo_mark_ast["payload_contract"]["family"] == "repository-remote-execution"
    assert {"schema_version", "mode", "default_environment", "environments"} <= set(
        repo_mark_ast["payload_contract"]["caller_fields"].keys()
    )

    # remote-status-v1 bound on remote.py status
    status_ast = script_guide.build_level2("remote", "status")
    assert status_ast["payload_contract"]["family"] == "remote-status"
    assert {"schema_version", "scope", "data_freshness", "summary", "machines"} <= set(
        status_ast["payload_contract"]["caller_fields"].keys()
    )

    # deferred-remote-v1.schema.json
    defer_ast = script_guide.build_level2("wb", "defer-workspace-member")
    assert defer_ast["payload_contract"]["family"] == "deferred-remote"
    assert {"member_id", "repository_id", "materialization", "device_binding"} <= set(defer_ast["payload_contract"]["caller_fields"].keys())

    # stage-event-v1.schema.json (top-level $ref resolution)
    event_ast = script_guide.build_level2("wb", "stage-event-append")
    assert event_ast["payload_contract"]["family"] == "stage-event"
    assert {"event_id", "event_type", "timestamp", "join_ids"} <= set(event_ast["payload_contract"]["caller_fields"].keys())


# ---------------------------------------------------------------------------
# 4. Live CLI Guide, Top-Level --help, and Pre-Strict Error Diagnostics (REQ-005, AC-004, VAL-003)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("script_name,surface", [("wb.py", "wb"), ("orch.py", "orch"), ("ks.py", "ks"), ("remote.py", "remote")])
def test_top_level_help_includes_level0_categories_and_guide_pointer(tmp_path: Path, script_name: str, surface: str):
    res, rows = run_cli(tmp_path, script_name, ["--help"])
    assert res.returncode == 0, res.stderr
    for slug in EXPECTED_CATEGORIES[surface]:
        assert slug in res.stdout
    assert f"{script_name} guide <category|command>" in res.stdout
    assert rows[0]["failure_diagnostic_json"] is None


def test_live_cli_guide_commands_compact_and_json(tmp_path: Path):
    # wb.py guide --all
    res_all, _ = run_cli(tmp_path, "wb.py", ["guide", "--all", "--format", "json"])
    assert res_all.returncode == 0, res_all.stderr
    data_all = json.loads(res_all.stdout)
    assert data_all["scope"] == "all" and len(data_all["surfaces"]) == 4

    # orch.py guide write-spec --format json
    res_spec, _ = run_cli(tmp_path, "orch.py", ["guide", "write-spec", "--format", "json"])
    assert res_spec.returncode == 0, res_spec.stderr
    spec_ast = json.loads(res_spec.stdout)
    assert spec_ast["command"] == "write-spec" and spec_ast["payload_contract"]["schema_id"] == "specification-v4"

    # ks.py guide write-note --format compact
    res_note, _ = run_cli(tmp_path, "ks.py", ["guide", "write-note", "--format", "compact"])
    assert res_note.returncode == 0, res_note.stderr
    assert "note-contract-v3" in res_note.stdout and "expected_digest" in res_note.stdout

    # remote.py guide repo-mark --format json
    res_remote, _ = run_cli(tmp_path, "remote.py", ["guide", "repo-mark", "--format", "json"])
    assert res_remote.returncode == 0, res_remote.stderr
    remote_ast = json.loads(res_remote.stdout)
    assert remote_ast["command"] == "repo-mark" and remote_ast["payload_contract"]["family"] == "repository-remote-execution"

    # wb.py guide init-project (retired migration pointer)
    res_ret, _ = run_cli(tmp_path, "wb.py", ["guide", "init-project", "--format", "json"])
    assert res_ret.returncode == 0, res_ret.stderr
    ret_data = json.loads(res_ret.stdout)
    assert ret_data["status"] == "retired" and ret_data["retired_replacement"] == "init-workspace"

    # wb.py guide validate-runtime-artifacts (alias -> doctor)
    res_alias, _ = run_cli(tmp_path, "wb.py", ["guide", "validate-runtime-artifacts", "--format", "json"])
    assert res_alias.returncode == 0, res_alias.stderr
    alias_data = json.loads(res_alias.stdout)
    assert alias_data["status"] == "alias" and alias_data["alias_of"] == "doctor"


@pytest.mark.parametrize(
    "script_name,argv,expected_code,expected_stderr_sub,expected_diag_sub",
    [
        ("ks.py", ["search"], "CLI_UNKNOWN_COMMAND", "ks.py guide", "ks.py guide"),
        ("orch.py", ["write-specs"], "CLI_UNKNOWN_COMMAND", "Did you mean 'write-spec'", "orch.py guide write-spec"),
        ("wb.py", ["init-workspac"], "CLI_UNKNOWN_COMMAND", "Did you mean 'init-workspace'", "wb.py guide init-workspace"),
        ("wb.py", ["bogus-secret-canary"], "CLI_UNKNOWN_COMMAND", "wb.py guide", "wb.py guide"),
        ("remote.py", ["repo-marks"], "CLI_UNKNOWN_COMMAND", "Did you mean 'repo-mark'", "remote.py guide repo-mark"),
        ("orch.py", ["write-spec"], "CLI_ARGUMENT_ERROR", "orch.py guide write-spec", "--content-file"),
        ("ks.py", ["write-note", "--unknown-secret-canary"], "CLI_ARGUMENT_ERROR", "ks.py guide write-note", "ks.py guide write-note"),
        ("wb.py", ["doctor", "--unknown-secret-canary"], "CLI_ARGUMENT_ERROR", "wb.py guide doctor", "wb.py guide doctor"),
        ("remote.py", ["repo-bind", "--unknown-secret-canary"], "CLI_ARGUMENT_ERROR", "remote.py guide repo-bind", "remote.py guide repo-bind"),
        ("wb.py", ["guide", "nonexistent-secret-canary"], "CLI_GUIDE_UNKNOWN_TARGET", "wb.py guide", "wb.py guide"),
        ("orch.py", ["guide", "write-specs"], "CLI_GUIDE_UNKNOWN_TARGET", "Did you mean 'write-spec'", "orch.py guide write-spec"),
        ("remote.py", ["guide", "nonexistent-secret-canary"], "CLI_GUIDE_UNKNOWN_TARGET", "remote.py guide", "remote.py guide"),
    ],
)
def test_prestrict_cli_error_diagnostics_and_zero_canary_leakage(
    tmp_path: Path,
    script_name: str,
    argv: list[str],
    expected_code: str,
    expected_stderr_sub: str,
    expected_diag_sub: str,
):
    enabled, rows = run_cli(tmp_path, script_name, argv, log=True)
    disabled, _ = run_cli(tmp_path, script_name, argv, log=False)
    assert enabled.returncode == disabled.returncode == 2
    assert (enabled.stdout, enabled.stderr) == (disabled.stdout, disabled.stderr)
    assert expected_stderr_sub in enabled.stderr

    assert len(rows) == 1
    raw_diag = rows[0]["failure_diagnostic_json"]
    assert raw_diag is not None
    assert len(raw_diag.encode("utf-8")) <= 2048
    diag = json.loads(raw_diag)
    assert set(diag.keys()) == {"version", "code", "message"}
    assert diag["version"] == 1
    assert diag["code"] == expected_code
    assert isinstance(diag["message"], str) and expected_diag_sub in diag["message"]

    # Zero canary persistence anywhere in SQLite usage files
    for path in (tmp_path / "home" / ".work-bundle" / "usage").iterdir():
        assert b"canary" not in path.read_bytes()


def test_all_payload_accepting_minimal_examples_validate_against_json_schemas():
    """Every payload-accepting command's synthesized minimal_example['payload'] MUST validate cleanly."""
    resources = []
    for sp in (ROOT / "references" / "assets").rglob("*.schema.json"):
        doc = json.loads(sp.read_text(encoding="utf-8"))
        res = Resource.from_contents(doc)
        resources.append((sp.resolve().as_uri(), res))
        if isinstance(doc.get("$id"), str):
            resources.append((doc["$id"], res))
        resources.append((sp.name, res))
    registry = Registry().with_resources(resources)
    compiler = script_guide._SchemaCompiler()

    checked = 0
    failures: list[str] = []
    for surf in script_guide.SURFACES:
        for spec in script_guide.commands_for_surface(surf):
            ast = script_guide.build_level2(surf, spec.command)
            pc = ast.get("payload_contract")
            ex = (ast.get("minimal_example") or {}).get("payload")
            if not pc or not pc.get("accepts_payload_file"):
                assert ex is None, f"{surf}.{spec.command} does not accept a payload file but emitted minimal_example['payload']"
                continue
            assert isinstance(ex, dict), f"{surf}.{spec.command} accepts a payload file but emitted no minimal_example['payload']"
            checked += 1
            if not pc.get("schema_path"):
                continue
            schema_path = (ROOT / pc["schema_path"]).resolve()
            schema_doc = json.loads(schema_path.read_text(encoding="utf-8"))
            doc_with_base = {**schema_doc, "$id": schema_path.as_uri()}
            if spec.contract.kind == "ks-mutation":
                full_doc = dict(ex["record"])
            else:
                full_compiled = compiler.compile_node(schema_doc, schema_path)
                full_fields = script_guide._extract_root_fields(full_compiled, variant_index=spec.contract.variant_index)
                script_owned = set(pc.get("script_owned_fields") or [])
                injected = {
                    k: script_guide.synthesize_example_from_ast(f_ast)
                    for k, f_ast in full_fields.items()
                    if k in script_owned and f_ast.get("required")
                }
                if pc["schema_id"] in ("implementation-review-v3", "accepted-task-result-v3"):
                    injected["schema_version"] = 3
                if pc["schema_id"] in ("implementation-review-v4", "accepted-task-result-v4"):
                    injected["schema_version"] = 4
                if pc["schema_id"] in ("task-plan-v3", "task-plan-v4"):
                    injected["source_spec_id"] = None
                full_doc = {**injected, **ex}
            validator = jsonschema.Draft202012Validator(doc_with_base, registry=registry)
            for err in validator.iter_errors(full_doc):
                path = "/".join(str(p) for p in err.absolute_path) or "/"
                failures.append(f"{surf}.{spec.command} [{pc['schema_id']}] {path} [{err.validator}]: {err.message}")
    assert checked >= 20
    assert failures == [], "\n".join(failures)


def test_read_and_index_commands_label_referenced_schema_not_caller_fields():
    for surface, command in (
        ("orch", "index-specs"),
        ("orch", "index-plans"),
        ("orch", "settle-lightweight-stage"),
        ("orch", "read-spec-flow"),
        ("orch", "read-semantic-model"),
        ("remote", "status"),
    ):
        ast = script_guide.build_level2(surface, command)
        pc = ast.get("payload_contract")
        if pc is not None:
            assert pc["accepts_payload_file"] is False
        assert "payload" not in ast["minimal_example"]
        compact = script_guide.render_compact(ast)
        assert "Caller Fields:" not in compact
        if pc is not None:
            assert "Referenced Schema:" in compact


def test_compact_renderer_preserves_full_choices_cardinality_variants_and_read_spec_flow_cli():
    scaffold_compact = script_guide.render_compact(script_guide.build_level2("orch", "scaffold"))
    for family in ("agenda-v1", "plan-v2", "phase-v4", "task-v6", "final-workflow-review-v3"):
        assert family in scaffold_compact

    spec_compact = script_guide.render_compact(script_guide.build_level2("orch", "write-spec"))
    assert "minItems=1" in spec_compact
    assert "array[" in spec_compact
    assert "[oneOf #1]:" in spec_compact
    assert "tendency" in spec_compact

    rsf_ast = script_guide.build_level2("orch", "read-spec-flow")
    assert "--view business" in rsf_ast["minimal_example"]["cli"]
    assert rsf_ast["payload_contract"]["preconditions"]


def test_guide_ergonomics_multi_target_all_workspace_flags_and_cross_surface_hints(tmp_path: Path):
    # Multi-target guide works in both compact and json modes
    res_multi, _ = run_cli(tmp_path, "orch.py", ["guide", "write-phase", "write-task"])
    assert res_multi.returncode == 0, res_multi.stderr
    assert "orch.py write-phase" in res_multi.stdout and "orch.py write-task" in res_multi.stdout
    res_multi_json, _ = run_cli(tmp_path, "orch.py", ["guide", "write-phase", "write-task", "--format", "json"])
    assert res_multi_json.returncode == 0, res_multi_json.stderr
    multi_data = json.loads(res_multi_json.stdout)
    assert multi_data["level"] == "multi"
    assert [item["command"] for item in multi_data["items"]] == ["write-phase", "write-task"]

    # --all works across all four surfaces
    for script_name in ("wb.py", "orch.py", "ks.py", "remote.py"):
        res_all, _ = run_cli(tmp_path, script_name, ["guide", "--all", "--format", "json"])
        assert res_all.returncode == 0, res_all.stderr
        assert json.loads(res_all.stdout)["scope"] == "all"

    # Workspace selector flags are accepted harmlessly on guide
    for script_name, target in (
        ("orch.py", "write-spec"),
        ("ks.py", "query"),
        ("wb.py", "doctor"),
        ("remote.py", "status"),
    ):
        res_ws, _ = run_cli(tmp_path, script_name, ["guide", target, "--workspace-root", str(tmp_path)])
        assert res_ws.returncode == 0, res_ws.stderr
        assert target in res_ws.stdout

    # Cross-surface and synonym hints work without canary leakage or 'guide guide'
    for script_name, argv, expected_hint in (
        ("wb.py", ["guide", "write-spec"], "orch.py guide write-spec"),
        ("ks.py", ["guide", "perspective-query"], "wb.py guide perspective-query"),
        ("ks.py", ["guide", "perspectives"], "wb.py guide perspectives"),
        ("ks.py", ["search"], "ks.py guide query"),
        ("orch.py", ["guide", "write-final-review"], "orch.py guide write-final-workflow-review"),
        ("orch.py", ["guide", "--unknown-secret-canary"], "orch.py guide"),
    ):
        res, rows = run_cli(tmp_path, script_name, argv)
        assert res.returncode == 2
        assert expected_hint in res.stderr
        assert "guide guide" not in res.stderr
        diag = json.loads(rows[-1]["failure_diagnostic_json"])
        assert expected_hint in diag["message"]
        assert "guide guide" not in diag["message"]
    for path in (tmp_path / "home" / ".work-bundle" / "usage").iterdir():
        assert b"canary" not in path.read_bytes()


def test_orch_validate_plan_ready_wave_and_scaffold_guide_parity(tmp_path: Path):
    vp_ast = script_guide.build_level2("orch", "validate-plan")
    assert vp_ast["category"] == "plans-and-tasks"
    assert vp_ast["output_contract"]["write_effect"] == "read_only"
    vp_flags = {opt["flags"][0]: opt for opt in vp_ast["cli_args"] if opt.get("flags")}
    assert "--plan-id" in vp_flags and vp_flags["--plan-id"]["required"] is True

    rw_ast = script_guide.build_level2("orch", "ready-wave")
    assert rw_ast["category"] == "execution-and-review"
    assert rw_ast["output_contract"]["write_effect"] == "read_only"
    rw_flags = {opt["flags"][0]: opt for opt in rw_ast["cli_args"] if opt.get("flags")}
    assert "--plan-id" in rw_flags and rw_flags["--plan-id"]["required"] is True

    sc_ast = script_guide.build_level2("orch", "scaffold")
    sc_flags = {flag for opt in sc_ast["cli_args"] for flag in opt.get("flags", [])}
    assert {"--outline-id", "--stage-id", "--source-node-id"} <= sc_flags
    preconditions_text = " ".join(sc_ast["payload_contract"]["preconditions"])
    assert "--outline-id" in preconditions_text and "--stage-id" in preconditions_text
    assert "--source-node-id" in preconditions_text

    res, _ = run_cli(tmp_path, "orch.py", ["guide", "validate-plan", "ready-wave", "--format", "json"])
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert [item["command"] for item in payload["items"]] == ["validate-plan", "ready-wave"]


def test_amend_semantic_model_and_clarified_command_guides():
    amend_ast = script_guide.build_level2("orch", "amend-semantic-model")
    pc = amend_ast["payload_contract"]
    assert pc["schema_id"] == "semantic-model-amendment"
    assert pc["schema_path"] is None
    assert set(pc["caller_fields"]) == {
        "nodes", "relations", "remove_node_ids", "remove_relation_ids",
        "title", "summary", "basis", "context",
    }
    assert all(not field.get("required") for field in pc["caller_fields"].values())
    assert {"partitions", "relations_present"} <= set(pc["script_owned_fields"])
    example = amend_ast["minimal_example"]["payload"]
    assert isinstance(example, dict) and set(example) <= set(pc["caller_fields"])
    assert "partitions" not in example and "relations_present" not in example
    assert "semantic.structural-override" in script_guide.render_compact(amend_ast)

    integ_ast = script_guide.build_level2("wb", "execution-workspace-integrate")
    src_flag = next(opt for opt in integ_ast["cli_args"] if "--source-repository" in (opt.get("flags") or ()))
    assert "persistent member checkout" in (src_flag.get("help") or src_flag.get("description") or "").lower()
    assert any("persistent member checkout" in line.lower() for line in integ_ast["payload_contract"]["preconditions"])
    assert "WB_EXECUTION_GIT_IDENTITY_MISMATCH" in integ_ast["error_codes"]

    attach_ast = script_guide.build_level2("wb", "attach-workspace")
    assert any("positional" in line.lower() and "--workspace-root" in line for line in attach_ast["payload_contract"]["preconditions"])

    detach_ast = script_guide.build_level2("wb", "detach-workspace")
    assert "WB_INFRASTRUCTURE_SCHEMA_INVALID" in detach_ast["error_codes"]

    cand_ast = script_guide.build_level2("orch", "build-implementation-review-candidate")
    cand_pre = " ".join(cand_ast["payload_contract"]["preconditions"])
    assert "immediate parent(s)" in cand_pre and "--diff-filter=ACMR to git diff" in cand_pre
