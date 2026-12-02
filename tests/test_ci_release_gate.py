from __future__ import annotations

import runpy
import subprocess
from pathlib import Path

import yaml
import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
CI_ENTRY = REPO_ROOT / "bin" / "work-bundle-ci"


def _gate_api():
    return runpy.run_path(str(CI_ENTRY))["run_release_gate"]


def _gate_namespace():
    return runpy.run_path(str(CI_ENTRY))


def test_workflow_selects_pr_validation_and_optional_full_matrix() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    # PyYAML's YAML1.1 resolver reads the Actions key `on` as a boolean.
    triggers = workflow[True]
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    assert triggers["pull_request"]["branches"] == ["main"]
    assert triggers["workflow_dispatch"]["inputs"]["full_matrix"]["default"] is False
    assert workflow["jobs"]["deterministic"]["env"]["WB_CI_PROFILE"] == (
        "${{ (matrix.os == 'ubuntu-latest' || inputs.full_matrix) && 'full' || 'native' }}"
    )


def test_native_profile_runs_integration_modules_once_and_full_discovers_new_tests(tmp_path) -> None:
    namespace = _gate_namespace()
    tests = tmp_path / "tests"
    tests.mkdir()
    for name in (*namespace["NATIVE_MODULES"], "test_new_policy.py"):
        (tests / name).write_text("")
    commands = []
    result = namespace["run_release_gate"](
        tmp_path, python_executable="/python", profile="native",
        run_command=lambda command, **kwargs: (
            commands.append(command) or subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        ), emit=lambda _line: None,
    )
    modules = result["modules"]
    assert "tests/test_new_policy.py" not in modules
    for name in (
        "platform_runtime",
        "control_plane_v4",
        "workspace_credentials",
        "keep_summarizing_query",
        "remote_acl",
        "remote_cli_lifecycle",
        "remote_core_integration",
        "remote_registry_transport",
        "remote_sync_jobs_tunnels",
    ):
        assert f"tests/test_{name}.py" in modules
    assert len(commands) == len(set(modules)) + 1
    assert tests / "test_new_policy.py" in namespace["_selected_test_files"](tmp_path, "full")
    (tests / "test_platform_runtime.py").unlink()
    with pytest.raises(ValueError, match="test_platform_runtime.py"):
        namespace["run_release_gate"](
            tmp_path, python_executable="/python", profile="native",
            run_command=lambda *_args, **_kwargs: pytest.fail("must refuse before execution"),
        )


def test_profile_selection_survives_pinned_bootstrap_and_internal_dispatch(monkeypatch) -> None:
    namespace = _gate_namespace()
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: (
        commands.append(command) or subprocess.CompletedProcess(command, 0)
    ))
    assert namespace["main"](["--profile", "native"]) == 0
    assert commands[0][-3:] == ["--internal", "--profile", "native"]
    observed = []
    namespace["main"].__globals__["run_release_gate"] = lambda root, **kwargs: (
        observed.append(kwargs) or {"exit_code": 1}
    )
    assert namespace["main"](["--internal", "--profile", "native"]) == 1
    assert observed[0]["profile"] == "native"
    with pytest.raises(SystemExit) as raised:
        namespace["main"](["--profile", "typo"])
    assert raised.value.code == 2


def test_release_gate_reports_start_before_running_each_module() -> None:
    events = []

    def run(command, **kwargs):
        events.append(("run", str(command[-1])))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    _gate_api()(REPO_ROOT, python_executable="/python",
                test_files=[Path("tests/test_a.py")], run_command=run,
                emit=lambda line: events.append(("output", line)))

    assert events.index(("output", "WB_CI_MODULE START tests/test_a.py")) < events.index(("run", "tests/test_a.py"))


def test_default_ci_output_flushes_immediately(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr("builtins.print", lambda *args, **kwargs: calls.append((args, kwargs)))
    _gate_api()(REPO_ROOT, python_executable="/python", test_files=[],
                run_command=lambda command, **kwargs: subprocess.CompletedProcess(command, 0, stdout="", stderr=""))
    assert calls
    assert all(kwargs.get("flush") is True for _args, kwargs in calls)


def test_workflow_cache_uses_pinned_dependency_owner() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    job = workflow["jobs"]["deterministic"]
    assert job["strategy"]["matrix"]["os"] == [
        "ubuntu-latest",
        "macos-latest",
        "windows-latest",
    ]
    python_setup = next(
        step for step in job["steps"] if step.get("uses", "").startswith("actions/setup-python@")
    )
    assert python_setup["with"]["python-version"] == "3.13"
    setup = next(step for step in job["steps"] if step.get("uses", "").startswith("astral-sh/setup-uv@"))
    assert setup["with"]["enable-cache"] is True
    assert setup["with"]["cache-dependency-glob"] == "bin/work-bundle-ci"


def test_windows_source_root_is_exported_from_step_runtime_context() -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["deterministic"]
    steps = job["steps"]
    source_root = next(step for step in steps if step.get("name") == "Select Windows source root")
    archive = next(step for step in steps if step.get("name") == "Create readable source archive")

    assert job["env"]["WB_CI_SOURCE_ROOT"] == "${{ github.workspace }}"
    assert source_root["if"] == "runner.os == 'Windows'"
    assert source_root["shell"] == "pwsh"
    assert "${{ runner.temp }}" in source_root["run"]
    assert "WB_CI_SOURCE_ROOT=" in source_root["run"]
    assert "GITHUB_ENV" in source_root["run"]
    assert steps.index(source_root) < steps.index(archive)
    assert "$env:WB_CI_SOURCE_ROOT" in archive["run"]
    assert "${{ env.WB_CI_SOURCE_ROOT }}" not in archive["run"]


def test_release_gate_continues_after_early_module_failure() -> None:
    commands: list[list[str]] = []
    output: list[str] = []

    def fake_run(command, **kwargs):
        argv = [str(item) for item in command]
        commands.append(argv)
        failed = argv[-1] == "tests/test_a.py"
        return subprocess.CompletedProcess(argv, 1 if failed else 0, stdout="early failure" if failed else "", stderr="")

    result = _gate_api()(
        REPO_ROOT,
        python_executable="/python",
        test_files=[Path("tests/test_a.py"), Path("tests/test_b.py"), Path("tests/test_c.py")],
        run_command=fake_run,
        emit=output.append,
    )

    assert [command[-1] for command in commands[:3]] == [
        "tests/test_a.py",
        "tests/test_b.py",
        "tests/test_c.py",
    ]
    assert commands[3][-1] == "validate"
    assert commands[3][:2] == ["/python", str(REPO_ROOT / "bin" / "work-bundle-skill")]
    assert result["exit_code"] == 1
    assert result["failed_modules"] == ["tests/test_a.py"]
    assert "WB_CI_MODULE PASS tests/test_c.py" in output


def test_release_gate_discovers_eligible_tests_and_tracked_helpers() -> None:
    git_checkout = (REPO_ROOT / ".git").exists()
    if git_checkout:
        eligible = subprocess.run(
            [
                "git", "ls-files", "--cached", "--others", "--exclude-standard",
                "tests/test_*.py",
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        discovered = sorted(path for path in eligible if (REPO_ROOT / path).is_file())
    else:
        discovered = sorted(
            path.relative_to(REPO_ROOT).as_posix()
            for path in (REPO_ROOT / "tests").glob("test_*.py")
            if path.is_file()
        )

    observed = _gate_api()(
        REPO_ROOT,
        python_executable="/python",
        run_command=lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, stdout="", stderr=""
        ),
        emit=lambda _line: None,
    )
    assert observed["modules"] == discovered
    if git_checkout:
        tracked_inputs = [
            CI_ENTRY,
            REPO_ROOT / "bin" / "work-bundle-skill",
            REPO_ROOT / ".github" / "workflows" / "ci.yml",
        ]
        for path in tracked_inputs:
            subprocess.run(
                ["git", "ls-files", "--error-unmatch", path.relative_to(REPO_ROOT).as_posix()],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )


def test_release_gate_discovers_tests_from_readable_source_archive(tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_b.py").write_text("", encoding="utf-8")
    (tests / "test_a.py").write_text("", encoding="utf-8")
    (tests / "helper.py").write_text("", encoding="utf-8")

    discovered = _gate_namespace()["_discovered_test_files"](tmp_path)

    assert discovered == [tests / "test_a.py", tests / "test_b.py"]


def test_release_gate_collects_test_and_skill_failures() -> None:
    commands: list[list[str]] = []
    output: list[str] = []

    def fake_run(command, **kwargs):
        argv = [str(item) for item in command]
        commands.append(argv)
        is_skill = argv[-1] == "validate"
        return subprocess.CompletedProcess(
            argv,
            2 if is_skill else 1,
            stdout="skill failure" if is_skill else "test failure",
            stderr="",
        )

    result = _gate_api()(
        REPO_ROOT,
        python_executable="/python",
        test_files=[Path("tests/test_failure.py")],
        run_command=fake_run,
        emit=output.append,
    )

    assert len(commands) == 2
    assert result == {
        "exit_code": 1,
        "modules": ["tests/test_failure.py"],
        "failed_modules": ["tests/test_failure.py"],
        "skills": "failed",
    }
    assert "WB_CI_MODULE FAIL tests/test_failure.py" in output
    assert "WB_CI_SKILLS FAIL" in output
    assert "WB_CI_RESULT FAIL" in output


def test_workflow_delegates_to_canonical_release_gate() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    entry = CI_ENTRY.read_text(encoding="utf-8")
    parsed = yaml.safe_load(workflow)
    job = parsed["jobs"]["deterministic"]
    posix = next(
        step for step in job["steps"] if step.get("name") == "Run canonical release gate (POSIX)"
    )
    windows = next(
        step for step in job["steps"] if step.get("name") == "Run canonical release gate (Windows)"
    )

    assert posix["if"] == "runner.os != 'Windows'"
    assert posix["shell"] == "bash"
    assert posix["run"] == 'python "$WB_CI_SOURCE_ROOT/bin/work-bundle-ci" --profile "$WB_CI_PROFILE"'
    assert windows["if"] == "runner.os == 'Windows'"
    assert windows["shell"] == "pwsh"
    assert windows["run"] == 'python "$env:WB_CI_SOURCE_ROOT/bin/work-bundle-ci" --profile "$env:WB_CI_PROFILE"'
    assert job["env"]["WB_CI_SOURCE_ROOT"] == "${{ github.workspace }}"
    assert "${{ env.WB_CI_SOURCE_ROOT }}" not in workflow
    for pin in [
        '"3.13"',
        '"pytest==9.1.1"',
        '"pyyaml==6.0.3"',
        '"sqlite-vec==0.1.9"',
        '"fastembed==0.8.0"',
    ]:
        assert pin in entry


def test_workflow_windows_archive_job_is_native_and_python_owned() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deterministic"]["steps"]
    archive = next(step for step in steps if step.get("name") == "Create readable source archive")
    install = next(step for step in steps if step.get("name") == "Install native Windows archive")

    assert archive["if"] == "runner.os == 'Windows'"
    assert archive["shell"] == "pwsh"
    assert "git archive" in archive["run"]
    assert "Expand-Archive" in archive["run"]

    assert install["if"] == "runner.os == 'Windows'"
    assert install["shell"] == "pwsh"
    assert install["run"].count("bin/install.py") == 2
    assert "is_junction" in install["run"]
    assert "bootstrap.yaml" in install["run"]
    assert "bash" not in install["run"].lower()
    assert "wsl" not in install["run"].lower()
    assert "git " not in install["run"].lower()
    assert "uv" not in install["run"].lower()


def test_release_gate_parallel_workers_preserve_atomic_events_and_sorted_failures() -> None:
    events: list[str] = []

    def fake_run(command, **kwargs):
        module = str(command[-1])
        failed = module in {"tests/test_c.py", "tests/test_a.py"}
        return subprocess.CompletedProcess(
            command,
            1 if failed else 0,
            stdout=f"detail-{module}" if failed else "",
            stderr="",
        )

    result = _gate_api()(
        REPO_ROOT,
        python_executable="/python",
        test_files=[Path("tests/test_c.py"), Path("tests/test_a.py"), Path("tests/test_b.py")],
        run_command=fake_run,
        emit=events.append,
        workers=3,
    )

    assert result["exit_code"] == 1
    assert result["modules"] == ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
    assert result["failed_modules"] == ["tests/test_a.py", "tests/test_c.py"]
    for mod in result["modules"]:
        start_idx = events.index(f"WB_CI_MODULE START {mod}")
        status = "FAIL" if mod in result["failed_modules"] else "PASS"
        end_idx = events.index(f"WB_CI_MODULE {status} {mod}")
        assert start_idx < end_idx
    for mod in result["failed_modules"]:
        begin_idx = events.index(f"WB_CI_FAILURE_BEGIN {mod}")
        assert events[begin_idx + 1] == f"detail-{mod}"
        assert events[begin_idx + 2] == f"WB_CI_FAILURE_END {mod}"


def test_workflow_includes_remote_cli_smoke_steps() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["deterministic"]["steps"]
    posix_smoke = next(step for step in steps if step.get("name") == "Exercise POSIX remote CLI smoke")
    win_runtime = next(step for step in steps if step.get("name") == "Exercise Windows public runtime")
    assert posix_smoke["if"] == "runner.os != 'Windows'"
    assert "scripts/remote.py" in posix_smoke["run"] and "status --json" in posix_smoke["run"]
    assert "scripts/remote.py" in win_runtime["run"] and "status --json" in win_runtime["run"]
