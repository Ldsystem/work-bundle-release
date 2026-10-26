from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
WB = REPO_ROOT / "scripts" / "wb.py"
CATALOG = (REPO_ROOT / "references" / "wb-defect-evidence.yaml").read_text(encoding="utf-8")


def prepare_cwd(tmp_path: Path, catalog: str = CATALOG) -> Path:
    cwd = tmp_path / "cwd"
    (cwd / "references").mkdir(parents=True, exist_ok=True)
    (cwd / "references" / "wb-defect-evidence.yaml").write_text(catalog, encoding="utf-8")
    return cwd


def run_wb(tmp_path: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["USERPROFILE"] = str(tmp_path)
    return subprocess.run(
        [sys.executable, str(WB), *args],
        cwd=cwd or prepare_cwd(tmp_path),
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def create_active(tmp_path: Path, slug: str = "contract-conflict", *evidence: str) -> dict[str, object]:
    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "active",
        "--short-description",
        slug,
        "--deviation",
        "Planning contract asks for executor-result forbidden fields.",
        "--occurrence",
        "Observed while executing a work-bundle task.",
        "--severity",
        "p3",
        *(item for value in (evidence or ("visible runtime surface",)) for item in ("--evidence", value)),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def evidence_id(slug: str) -> str:
    return f"evidence-{datetime.now().strftime('%Y%m%d')}-{slug}"


def test_defect_ensure_store_creates_directories(tmp_path: Path) -> None:
    result = run_wb(tmp_path, "defect-ensure-store")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert Path(payload["active"]).is_dir()
    assert Path(payload["archived"]).is_dir()
    assert Path(payload["root"]) == tmp_path / ".work-bundle" / "defect"
    assert not (Path.home() / ".work-bundle" / "defect" / "active" / "__pytest_marker__").exists()


def test_defect_catalog_is_cwd_independent(tmp_path: Path) -> None:
    external_cwd = tmp_path / "external-cwd"
    external_cwd.mkdir()

    result = run_wb(tmp_path, "defect-build-index", cwd=external_cwd)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "active:" in result.stdout
    assert "archived:" in result.stdout


def test_defect_create_evidence_writes_active_record_with_supplied_evidence_only(tmp_path: Path) -> None:
    cwd = prepare_cwd(tmp_path)
    supplied = cwd / "visible.txt"
    supplied.write_text("visible", encoding="utf-8")
    (cwd / "not-supplied.txt").write_text("should not be discovered", encoding="utf-8")

    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "active",
        "--short-description",
        "visible-only",
        "--deviation",
        "Only supplied evidence should be recorded.",
        "--occurrence",
        "A visible file was provided explicitly.",
        "--evidence",
        "visible.txt",
        "--evidence",
        "runtime output already visible",
        "--severity",
        "p2",
        cwd=cwd,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["changed"] is True
    text = Path(payload["path"]).read_text(encoding="utf-8")
    assert 'path: "visible.txt"' in text
    assert 'surface: "runtime output already visible"' in text
    assert "not-supplied.txt" not in text


def test_defect_create_evidence_preserves_long_literal_and_normalizes_real_files(tmp_path: Path) -> None:
    cwd = prepare_cwd(tmp_path)
    supplied = cwd / "visible.txt"
    supplied.write_text("visible", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    literal = "  " + "Observed long prose remains supplied evidence. " * 30 + "Trailing text.  "

    created = create_active(tmp_path, "long-literal", literal, str(supplied), str(outside))

    record = yaml.safe_load(Path(created["path"]).read_text(encoding="utf-8"))
    assert record["evidence"] == [
        {"surface": literal, "role": "first-evidence"},
        {"path": "visible.txt", "role": "first-evidence"},
        {"path": str(outside.resolve()), "role": "first-evidence"},
    ]


def test_long_multiline_literals_roundtrip_through_index_and_archive(tmp_path: Path) -> None:
    literal = "  " + "Observed long prose. " * 30 + '\n"Quoted" C:\\temp\\new\\report; literal \\n\t尾部🙂\r\n'
    literal += "Other line separators: \u0085\u2028\u2029End.  "
    deviation = 'A "quoted" deviation\nwith C:\\temp\\new and literal \\n.  '
    occurrence = "  First line.\r\nSecond line.\t尾部🙂  "
    result = run_wb(
        tmp_path, "defect-create-evidence", "--status", "active", "--short-description", "multiline",
        "--deviation", deviation, "--occurrence", occurrence, "--evidence", literal, "--severity", "p3",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    created = json.loads(result.stdout)
    active = Path(created["path"])
    expected = {"deviation": deviation, "occurrence": occurrence,
                "evidence": [{"surface": literal, "role": "first-evidence"}],
                "status": "active", "action": None, "severity": "p3"}
    assert yaml.safe_load(active.read_text(encoding="utf-8")) == expected
    before = active.read_bytes()
    index = run_wb(tmp_path, "defect-write-index")
    assert index.returncode == 0, index.stdout + index.stderr
    indexed = yaml.safe_load(Path(json.loads(index.stdout)["path"]).read_text(encoding="utf-8"))
    assert indexed["active"][created["id"]]["deviation"] == deviation
    assert active.read_bytes() == before
    archived = run_wb(tmp_path, "defect-archive-evidence", created["id"], "--action", "completed")
    assert archived.returncode == 0, archived.stdout + archived.stderr
    archive = Path(json.loads(archived.stdout)["archived_path"])
    assert not active.exists()
    assert yaml.safe_load(archive.read_text(encoding="utf-8")) == {**expected, "status": "archived", "action": "completed"}
    built = run_wb(tmp_path, "defect-build-index")
    assert built.returncode == 0, built.stdout + built.stderr
    assert yaml.safe_load(built.stdout)["archived"][created["id"]]["deviation"] == deviation
    before = archive.read_bytes()
    retry = run_wb(tmp_path, "defect-archive-evidence", created["id"], "--action", "completed")
    assert retry.returncode == 0 and json.loads(retry.stdout)["changed"] is False
    assert archive.read_bytes() == before


def test_native_historical_quotes_and_backslashes_keep_semantics(tmp_path: Path) -> None:
    created = create_active(tmp_path, "historical-quotes")
    active = Path(created["path"])
    # Exact single-line scalar spelling emitted by the previous native writer.
    historical = r'''deviation: "A \"quoted\" deviation at C:\\work\\new."
occurrence: "Literal \\n and \\t stay text; <TAB>café🙂."
evidence:
  - surface: "A backslash \\ followed by \"quote\"; \\\\server\\share."
    role: "first-evidence"
status: active
action: null
severity: p3
'''.replace("<TAB>", "\t")
    active.write_text(historical, encoding="utf-8")
    expected = yaml.safe_load(historical)
    index = run_wb(tmp_path, "defect-build-index")
    assert index.returncode == 0, index.stdout + index.stderr
    assert yaml.safe_load(index.stdout)["active"][created["id"]]["deviation"] == expected["deviation"]
    assert active.read_text(encoding="utf-8") == historical
    archived = run_wb(tmp_path, "defect-archive-evidence", created["id"], "--action", "completed")
    assert archived.returncode == 0, archived.stdout + archived.stderr
    archive = Path(json.loads(archived.stdout)["archived_path"])
    assert yaml.safe_load(archive.read_text(encoding="utf-8")) == {**expected, "status": "archived", "action": "completed"}


@pytest.mark.parametrize("probe_errno", [errno.ENAMETOOLONG, errno.EACCES])
def test_evidence_path_probe_oserror_remains_exact_literal(tmp_path: Path, probe_errno: int) -> None:
    literal = "  An explicitly supplied observation.  "
    code = """import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from defects import _evidence_item
def failed_probe(self):
    raise OSError(int(sys.argv[2]), 'synthetic path probe failure')
Path.is_file = failed_probe
print(json.dumps(_evidence_item(sys.argv[3])))
"""
    observed = subprocess.run(
        [sys.executable, "-c", code, str(REPO_ROOT / "scripts/work-bundle"), str(probe_errno), literal],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert observed.returncode == 0, observed.stdout + observed.stderr
    assert json.loads(observed.stdout) == {"surface": literal, "role": "first-evidence"}


def test_invalid_long_literal_record_preserves_existing_store_bytes(tmp_path: Path) -> None:
    create_active(tmp_path, "retained-evidence")
    index = run_wb(tmp_path, "defect-write-index")
    assert index.returncode == 0, index.stdout + index.stderr
    store = tmp_path / ".work-bundle/defect"
    before = {path.relative_to(store): path.read_bytes() for path in store.rglob("*") if path.is_file()}
    result = run_wb(
        tmp_path, "defect-create-evidence", "--status", "active", "--short-description", "invalid-long-literal",
        "--deviation", "Invalid severity.", "--occurrence", "Pre-write observation.",
        "--evidence", "Long supplied prose. " * 30, "--severity", "p11",
    )
    assert result.returncode == 1
    assert "invalid severity: p11" in json.loads(result.stdout)["error"]
    assert {path.relative_to(store): path.read_bytes() for path in store.rglob("*") if path.is_file()} == before


def test_defect_create_evidence_rejects_invalid_severity(tmp_path: Path) -> None:
    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "active",
        "--short-description",
        "bad-severity",
        "--deviation",
        "Invalid severity is rejected.",
        "--occurrence",
        "Shape validation.",
        "--evidence",
        "visible",
        "--severity",
        "p11",
    )

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert "invalid severity: p11" in payload["error"]
    assert not (tmp_path / ".work-bundle" / "defect").exists()


def test_defect_create_evidence_rejects_archived_without_action(tmp_path: Path) -> None:
    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "archived",
        "--short-description",
        "missing-action",
        "--deviation",
        "Archived records require action.",
        "--occurrence",
        "Shape validation.",
        "--evidence",
        "visible",
        "--severity",
        "p3",
    )

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert "archived evidence requires --action" in payload["error"]


def test_defect_create_evidence_rejects_status_directory_mismatch(tmp_path: Path) -> None:
    create_active(tmp_path, "status-mismatch")
    path = tmp_path / ".work-bundle" / "defect" / "active" / f"{evidence_id('status-mismatch')}.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("status: active", "status: archived"), encoding="utf-8")

    result = run_wb(tmp_path, "defect-build-index")

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert "status archived does not match directory active" in payload["error"]


def test_defect_build_index_outputs_active_and_archived_maps(tmp_path: Path) -> None:
    create_active(tmp_path, "active-contract")
    archived = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "archived",
        "--short-description",
        "archived-contract",
        "--deviation",
        "Archived work-bundle defect.",
        "--occurrence",
        "Created as archived.",
        "--evidence",
        "visible",
        "--severity",
        "p7",
        "--action",
        "dismiss",
    )
    assert archived.returncode == 0, archived.stdout + archived.stderr

    result = run_wb(tmp_path, "defect-build-index")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{evidence_id('active-contract')}:" in result.stdout
    assert f"{evidence_id('archived-contract')}:" in result.stdout
    assert 'deviation: "Planning contract asks for executor-result forbidden fields."' in result.stdout
    assert 'deviation: "Archived work-bundle defect."' in result.stdout
    assert "action: dismiss" in result.stdout


def test_defect_write_index_writes_deterministic_index(tmp_path: Path) -> None:
    create_active(tmp_path, "write-index")
    built = run_wb(tmp_path, "defect-build-index")
    assert built.returncode == 0, built.stdout + built.stderr

    result = run_wb(tmp_path, "defect-write-index")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["active"] == 1
    assert payload["archived"] == 0
    assert Path(payload["path"]).read_text(encoding="utf-8") == built.stdout


def test_defect_archive_evidence_moves_record(tmp_path: Path) -> None:
    created = create_active(tmp_path, "archive-me")

    result = run_wb(tmp_path, "defect-archive-evidence", str(created["id"]), "--action", "completed")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["action"] == "completed"
    assert payload["changed"] is True
    assert not Path(str(payload["source_path"])).exists()
    archived = Path(payload["archived_path"])
    assert archived.exists()
    text = archived.read_text(encoding="utf-8")
    assert "status: archived" in text
    assert "action: completed" in text


def test_defect_duplicate_identical_create_reports_changed_false(tmp_path: Path) -> None:
    first = create_active(tmp_path, "duplicate")
    second = create_active(tmp_path, "duplicate")

    assert first["path"] == second["path"]
    assert first["changed"] is True
    assert second["changed"] is False


def test_defect_conflicting_duplicate_fails_without_overwrite(tmp_path: Path) -> None:
    first = create_active(tmp_path, "collision")
    original = Path(str(first["path"])).read_text(encoding="utf-8")

    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "active",
        "--short-description",
        "collision",
        "--deviation",
        "Different deviation.",
        "--occurrence",
        "Same id should collide.",
        "--evidence",
        "visible runtime surface",
        "--severity",
        "p3",
    )

    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert "evidence file collision" in payload["error"]
    assert Path(str(first["path"])).read_text(encoding="utf-8") == original


def test_defect_dispatcher_routes_all_commands_and_command_help(tmp_path: Path) -> None:
    for command in [
        "defect-ensure-store",
        "defect-create-evidence",
        "defect-build-index",
        "defect-write-index",
        "defect-archive-evidence",
        "defect-migrate-store",
    ]:
        result = run_wb(tmp_path, command, "--help")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"usage: wb.py {command}" in result.stdout


def test_defect_help_publishes_supported_values_before_invocation(tmp_path: Path) -> None:
    created = run_wb(tmp_path, "defect-create-evidence", "--help")

    assert created.returncode == 0, created.stdout + created.stderr
    assert "--status {active,archived}" in created.stdout
    assert "--severity {p0,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10}" in created.stdout
    assert "--action {dismiss,completed}" in created.stdout

    archived = run_wb(tmp_path, "defect-archive-evidence", "--help")

    assert archived.returncode == 0, archived.stdout + archived.stderr
    assert "--action {dismiss,completed}" in archived.stdout
    assert not (tmp_path / ".work-bundle" / "defect").exists()


def test_defect_catalog_ignores_cwd_shadow(tmp_path: Path) -> None:
    custom_catalog = CATALOG.replace("  - p3\n", "")
    cwd = prepare_cwd(tmp_path, custom_catalog)

    result = run_wb(
        tmp_path,
        "defect-create-evidence",
        "--status",
        "active",
        "--short-description",
        "catalog-severity",
        "--deviation",
        "Catalog controls severity.",
        "--occurrence",
        "The reference catalog omits p3.",
        "--evidence",
        "visible",
        "--severity",
        "p3",
        cwd=cwd,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
