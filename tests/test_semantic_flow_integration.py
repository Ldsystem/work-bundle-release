"""Composed CLI/guidance frontier; accepted native/GUI boundaries have other owners."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context
from test_semantic_models import example
from test_semantic_flow_contracts import CONTRACT, validate
from flow_specs import source_records
import specs
import task_plans

REPO = Path(__file__).resolve().parents[1]


def cli(root, command, *flags):
    result = subprocess.run([sys.executable, str(REPO / "scripts/orch.py"), command,
        "--workspace-root", str(root), *flags], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def semantic_file(path, record, owned):
    path.write_text(yaml.safe_dump({key: value for key, value in record.items() if key not in owned}, sort_keys=False))
    return str(path)


def test_public_cli_composes_new_spec_linked_light_and_independent_model(tmp_path, example):
    for family in ("specification-v4", "task-plan-v4"):
        shell = json.loads(cli(tmp_path, "scaffold", "--family", family))
        assert shell["semantic_format"] == "yaml" and "semantic_body" not in shell
    spec = {
        **example["specification"],
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
    }
    path = semantic_file(tmp_path / "spec-input.yaml", spec, specs.STRUCTURAL_INPUT_FIELDS)
    written = cli(tmp_path, "write-spec", "--id", spec["id"], "--title", spec["title"],
        "--purpose", spec["purpose"], "--component", spec["component"], "--content-file", path)
    assert written.strip().endswith("spec-ordering.spec.yaml")
    # This is a supplied fixture qualification, not a test-generated semantic verdict.
    cli(tmp_path, "set-spec-status", "--id", spec["id"], "--status", "verified")
    light = example["light_plan"]
    path = semantic_file(tmp_path / "light-input.yaml", light, task_plans.STRUCTURAL_FIELDS)
    cli(tmp_path, "write-task-plan", "--id", light["id"], "--title", light["title"],
        "--source-spec-id", spec["id"], "--content-file", path)
    for view in ("business", "implementation"):
        value = json.loads(cli(tmp_path, "read-spec-flow", "--id", spec["id"], "--view", view, "--scope", "roots"))
        validate("semantic-projection-v2", value)
        assert value["coverage"]["tasks"] == "unloaded" and "task_map" not in value
        assert value["global_authority"][-1]["id"] == "AUTH-007"
    detail = json.loads(cli(tmp_path, "read-spec-flow", "--id", spec["id"], "--view", "business",
        "--scope", "detail", "--node-id", "behavior-check-retry"))
    assert detail["selected_detail"]["inputs"][0]["from"]["output_id"] == "constraints"
    assert detail["cross_view_links"] and detail["coverage"]["tasks"] == "unloaded" and "task_map" not in detail
    model = example["model"]
    path = semantic_file(tmp_path / "model-input.yaml", model, {"artifact_type", "schema_version", "id", "workspace_id"})
    written = json.loads(cli(tmp_path, "write-semantic-model", "--id", model["id"], "--content-file", path))
    assert written["write_effect"] == "applied" and written["index_effect"] == "rebuilt"
    assert json.loads(cli(tmp_path, "list-semantic-models"))["id"] == model["id"]
    value = json.loads(cli(tmp_path, "read-semantic-model", "--id", model["id"], "--scope", "children", "--node-id", "entity-intake"))
    validate("semantic-projection-v2", value)
    assert {edge["id"] for edge in value["relations"]} == {"rel-shared"}


def test_public_standalone_light_needs_no_spec_model_or_full_tree(tmp_path, example):
    light = copy.deepcopy(example["light_plan"])
    light["source_spec_id"] = None
    for step in light["steps"]:
        step.pop("source_ids")
        step.pop("source_node_ids")
    path = semantic_file(tmp_path / "standalone.yaml", light, task_plans.STRUCTURAL_FIELDS)
    cli(tmp_path, "write-task-plan", "--id", light["id"], "--title", light["title"], "--content-file", path)
    record = json.loads(cli(tmp_path, "read-task-plan", "--id", light["id"]))
    assert record["data"]["source_spec_id"] is None and len(record["data"]["steps"]) == 2
    assert not (tmp_path / ".work-bundle/orchestration/spec").exists()
    assert not (tmp_path / ".work-bundle/semantic").exists()
    assert not list((tmp_path / ".work-bundle/orchestration/plan").rglob("*.task.yaml"))


def test_guidance_structure_links_and_ci_selection_match_current_parser(tmp_path):
    from dispatcher import build_parser
    import scaffolds
    versioned_families = {name for name in scaffolds.SUPPORTED_FAMILIES if re.search(r"-v[1-9][0-9]*$", name)}
    for document in ("scripts/orchestration/README.md", "references/assets/orchestration/workflow.md"):
        text = (REPO / document).read_text()
        assert versioned_families <= set(re.findall(r"[a-z][a-z-]*-v[1-9][0-9]*", text))
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if not target.startswith(("http:", "https:", "#")):
                assert (REPO / document).parent.joinpath(target).resolve().exists(), target
    for command in ("write-semantic-model", "list-semantic-models", "read-semantic-model", "read-spec-flow", "convert-flow-artifacts"):
        parser = build_parser()
        with pytest.raises(SystemExit) as result:
            parser.parse_args([command, "--help"])
        assert result.value.code == 0
    assert cli(tmp_path, "doctor").strip() == "ok"
    cases = json.loads((REPO / "references/evals/semantic-flow/evals.json").read_text())["evals"]
    assert cases and len({case["id"] for case in cases}) == len(cases)
    assert all(case["prompt"] and case["expected_output"] and isinstance(case["files"], list) for case in cases)
    selected = runpy.run_path(str(REPO / "bin/work-bundle-ci"))["_selected_test_files"](REPO, "native")
    assert {REPO / "tests" / name for name in ("test_semantic_flow_store.py", "test_semantic_flow_authority.py", "test_semantic_flow_migration.py",
        "test_semantic_models.py", "test_semantic_projection.py", "test_semantic_flow_integration.py")} <= set(selected)


@pytest.mark.parametrize("branching", [False, True], ids=["small", "branching"])
def test_equivalent_bounded_views_retain_material_obligations_and_measure_size(branching, capsys):
    """Measure real strings; lexical units are a proxy, not model tokenizer output."""
    spec = yaml.safe_load((CONTRACT / "semantic-flow-example.yaml").read_text())["specification"]
    spec = json.loads(json.dumps(spec).replace("AUTH-007", "AUTH-001"))
    if not branching:
        spec["obligations"] = [spec["obligations"][0], spec["obligations"][2]]
        spec["business_flow"]["nodes"] = [spec["business_flow"]["nodes"][1]]
        spec["business_flow"]["nodes"][0].pop("parent_id")
        spec["business_flow"]["relations"] = []
        spec["business_flow"].pop("observations")
        spec["business_flow"].pop("gaps")
        action = spec["implementation_flow"]["nodes"][0]
        action["business_target_ids"] = ["behavior-check-first"]
        action.pop("gap_ids")
        spec["implementation_flow"] = {"nodes": [action]}
    # Equivalent bounded read-context excerpts, excluding the shared native envelope.
    fields = ("source_knowledge", "obligations", "business_flow", "implementation_flow")
    yaml_text = yaml.safe_dump({key: spec[key] for key in fields}, sort_keys=False)
    lines = ["# Selected behavior and solution"]
    for view in ("business_flow", "implementation_flow"):
        lines.append("## " + view)
        for field, value in spec[view].items():
            if isinstance(value, list):
                lines.extend("- " + field + ": " + json.dumps(item, ensure_ascii=False) for item in value)
            else:
                lines.append(field + ": " + json.dumps(value, ensure_ascii=False))
    # Historical normalized reader extracts obligations, not semantic nodes from headings.
    lines += ["## Obligations", *["- " + item["id"] + ": " + item["text"] for item in spec["obligations"]]]
    markdown_body = "\n".join(lines) + "\n"
    old_knowledge = [{key: value for key, value in item.items() if key != "id"} for item in spec["source_knowledge"]]
    markdown_text = "---\n" + yaml.safe_dump({"source_knowledge": old_knowledge}, sort_keys=False) + "---\n" + markdown_body
    old = source_records({"schema_version": 1, "source_knowledge": old_knowledge}, markdown_body)
    new = source_records(spec)
    assert old == new
    material = [item["text"] for item in spec["obligations"]] + [item["constraint"] for item in spec["source_knowledge"]]
    for text in material:
        assert " ".join(markdown_text.split()).count(text) == " ".join(yaml_text.split()).count(text) == 1
    # Every non-obligation flow/context field is present, unchanged, in the Markdown view.
    for view in ("business_flow", "implementation_flow"):
        for field, value in spec[view].items():
            for item in value if isinstance(value, list) else [value]:
                assert json.dumps(item, ensure_ascii=False) in markdown_text
    def counts(text):
        return {"characters": len(text), "utf8_bytes": len(text.encode()), "lexical_proxy": len(re.findall(r"\w+|[^\w\s]", text))}
    report = {"example": "branching" if branching else "small", "material_obligations": len(new),
              "markdown": counts(markdown_text), "yaml": counts(yaml_text),
              "measurement": "characters/UTF-8 bytes and regex lexical units; not LLM tokens, pricing or semantic acceptance"}
    with capsys.disabled():
        print("SEMANTIC_CONTEXT_SIZE " + json.dumps(report, sort_keys=True))
