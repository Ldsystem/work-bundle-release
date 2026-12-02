"""Unit tests for scripts/remote/acl.py and references/assets/remote/contract/acl-v1.schema.json."""

from __future__ import annotations

import base64
import importlib.util
import inspect
import json
import sys
from dataclasses import fields, is_dataclass
from pathlib import Path

import jsonschema
import pytest

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_SCRIPTS_DIR = REPO_ROOT / "scripts" / "remote"
SCHEMA_PATH = REPO_ROOT / "references" / "assets" / "remote" / "contract" / "acl-v1.schema.json"


def _load_acl():
    canonical = "wb_remote_acl"
    if canonical in sys.modules:
        return sys.modules[canonical]
    path = REMOTE_SCRIPTS_DIR / "acl.py"
    spec = importlib.util.spec_from_file_location(canonical, path)
    assert spec is not None and spec.loader is not None, f"Missing module {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[canonical] = module
    spec.loader.exec_module(module)
    return module


def _b64_utf16le(text: str) -> str:
    return base64.b64encode(text.encode("utf-16-le")).decode("ascii")


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _assert_three_factor_refusal(
    decision,
    *,
    target_machine: str,
    remote_pwd: str,
    expected_resolved_target: str | None = ...,
) -> None:
    assert decision.allowed is False
    assert decision.code.startswith("ACL_")
    assert decision.target_machine == target_machine
    assert decision.remote_pwd == remote_pwd
    assert target_machine in decision.reason
    assert remote_pwd in decision.reason
    if expected_resolved_target is not ...:
        assert decision.resolved_target_path == expected_resolved_target
    if decision.resolved_target_path is not None:
        assert decision.resolved_target_path in decision.reason
    else:
        assert "resolved_target_path=none" in decision.reason
    jsonschema.validate(instance=decision.to_dict(), schema=_load_schema())


def test_contract_and_no_mode_or_bypass_flags() -> None:
    acl = _load_acl()
    assert is_dataclass(acl.AclDecision)
    field_names = [f.name for f in fields(acl.AclDecision)]
    assert field_names == [
        "allowed",
        "code",
        "reason",
        "target_machine",
        "remote_pwd",
        "resolved_target_path",
        "unwrapped_commands",
    ]
    with pytest.raises(AttributeError):
        d = acl.evaluate_command_safety(
            "ls",
            target_machine="linux-box",
            remote_pwd="/srv/mirrors/app",
            remote_mirror_root="/srv/mirrors/app",
        )
        d.allowed = False  # type: ignore[misc]

    forbidden_flags = {"mode", "strict", "permissive", "auto", "bypass", "force", "allow_dangerous"}
    for fn in (acl.evaluate_command_safety, acl.evaluate_command, acl.unwrap_command_chains):
        params = set(inspect.signature(fn).parameters)
        assert params.isdisjoint(forbidden_flags), f"{fn.__name__} exposes forbidden flag(s): {params & forbidden_flags}"

    schema_text = SCHEMA_PATH.read_text(encoding="utf-8").lower()
    for word in ("permissive", "strict", '"mode"', '"auto"', "bypass"):
        assert word not in schema_text
    assert not (REMOTE_SCRIPTS_DIR / "__init__.py").exists()
    assert not (REMOTE_SCRIPTS_DIR / "__pycache__").exists()


def test_unwrap_compound_chains_and_recursive_wrappers() -> None:
    acl = _load_acl()
    cmd = "git status && pytest -q || echo 'a && b; c' ; ls | head -n 5\npwd"
    assert acl.unwrap_command_chains(cmd, os_family="linux") == [
        "git status",
        "pytest -q",
        "echo 'a && b; c'",
        "ls",
        "head -n 5",
        "pwd",
    ]

    nested_posix = """bash -c 'sh -c "zsh -c \\"ls -la && rm -rf /\\""'"""
    assert acl.unwrap_command_chains(nested_posix, os_family="linux") == ["ls -la", "rm -rf /"]

    sudo_env = "FOO=1 sudo -u root env BAR=2 /bin/bash -lc 'git status && pytest'"
    assert acl.unwrap_command_chains(sudo_env, os_family="linux") == ["git status", "pytest"]

    enc_inner = _b64_utf16le('cmd /c "dir && rmdir /s /q C:\\Windows"')
    pwsh_enc = f"pwsh -NoProfile -NonInteractive -EncodedCommand {enc_inner}"
    assert acl.unwrap_command_chains(pwsh_enc, os_family="windows") == [
        "dir",
        "rmdir /s /q C:\\Windows",
    ]

    ps_cmd = r'powershell -ExecutionPolicy Bypass -Command "Get-Location; Remove-Item -Recurse C:\Windows\System32"'
    assert acl.unwrap_command_chains(ps_cmd, os_family="windows") == [
        "Get-Location",
        r"Remove-Item -Recurse C:\Windows\System32",
    ]


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "pwd",
        "git status",
        "git diff --stat",
        "git clean -n -fdx",
        "git push origin main",
        "pytest -q tests/",
        "pnpm test",
        "rm -rf /tmp/build-cache-123",
        "rm -f /var/tmp/run.log",
        "rm -rf dist",
        "rm -rf ./node_modules/.cache",
        "rm -rf ../sub-cache",
        "dd if=/dev/zero of=/tmp/test.img bs=1M count=1",
        "bash -c 'git status && pytest -q && rm -rf .pytest_cache'",
    ],
)
def test_linux_allows_routine_and_bounded_commands(command: str) -> None:
    acl = _load_acl()
    decision = acl.evaluate_command_safety(
        command,
        target_machine="ubuntu-gpu",
        remote_pwd="/srv/mirrors/project/sub",
        remote_mirror_root="/srv/mirrors/project",
        os_family="linux",
    )
    assert decision.allowed is True
    assert decision.code == "ACL_ALLOWED"
    jsonschema.validate(instance=decision.to_dict(), schema=_load_schema())


@pytest.mark.parametrize(
    ("command", "expected_target"),
    [
        ("rm -rf /", "/"),
        ("rm -rf --no-preserve-root /*", "/"),
        ("rm -rf /etc", "/etc"),
        ("rm -rf /usr/local", "/usr/local"),
        ("rm -rf /home/alice", "/home/alice"),
        ("rm -rf /Users/alice", "/Users/alice"),
        ("rm -rf ~", "~"),
        ("rm -rf $HOME/projects", "$HOME/projects"),
        ("rm -rf ../../../outside", "/srv/outside"),
        ("rm -f /opt/host/secret.txt", "/opt/host/secret.txt"),
        ("rm -rf /srv/mirrors/project", "/srv/mirrors/project"),
        ("bash -c 'ls && rm -rf /etc'", "/etc"),
        ("zsh -c 'rm -rf /'", "/"),
        ("sh -c 'cd / && rm -rf *'", "/"),
        ("echo $(rm -rf /var)", "/var"),
        ("find /etc -delete", "/etc"),
        ("find / -exec /bin/rm -rf {} +", "/"),
        ("dd if=/dev/zero of=/dev/sda bs=1M", "/dev/sda"),
        ("mkfs.ext4 /dev/sdb1", "/dev/sdb1"),
        ("git reset --hard", None),
        ("git -C /srv/mirrors/project reset --hard", None),
        ("git clean -fdx", None),
        ("git push --force", None),
        ("git push -f origin main", None),
        ("shutdown -h now", None),
        ("reboot", None),
        ("systemctl poweroff", None),
    ],
)
def test_linux_blocks_destructive_commands_with_three_factor_diagnostic(
    command: str,
    expected_target: str | None,
) -> None:
    acl = _load_acl()
    decision = acl.evaluate_command_safety(
        command,
        target_machine="ubuntu-gpu",
        remote_pwd="/srv/mirrors/project/sub",
        remote_mirror_root="/srv/mirrors/project",
        os_family="linux",
    )
    _assert_three_factor_refusal(
        decision,
        target_machine="ubuntu-gpu",
        remote_pwd="/srv/mirrors/project/sub",
        expected_resolved_target=expected_target,
    )


@pytest.mark.parametrize(
    "command",
    [
        "Get-ChildItem",
        "Get-Location",
        "git status",
        "pytest -q",
        "pnpm test",
        r"Remove-Item -Recurse -Force .\dist",
        r"Remove-Item -Path build\cache -Recurse",
        r"Remove-Item -Recurse C:\Windows\Temp\pytest-123",
        r"Remove-Item -Recurse C:\Temp\my-build",
        r"rmdir /s /q dist",
        r"pwsh -Command 'Get-Location; Remove-Item -Recurse .\dist'",
    ],
)
def test_windows_allows_routine_and_bounded_commands(command: str) -> None:
    acl = _load_acl()
    decision = acl.evaluate_command_safety(
        command,
        target_machine="win-dev",
        remote_pwd=r"C:\mirrors\project",
        remote_mirror_root=r"C:\mirrors\project",
        os_family="windows",
    )
    assert decision.allowed is True
    assert decision.code == "ACL_ALLOWED"
    jsonschema.validate(instance=decision.to_dict(), schema=_load_schema())


@pytest.mark.parametrize(
    ("command", "expected_target"),
    [
        ("Remove-Item -Recurse -Force C:\\", "C:\\"),
        (r"Remove-Item -Recurse C:\Windows\System32", r"C:\Windows\System32"),
        (r"Remove-Item -Path:C:\Users -Recurse", r"C:\Users"),
        (r"ri -r ..\..\..\outside", r"C:\outside"),
        (r"Remove-Item -Recurse ..", r"C:\mirrors\project"),
        (r"rmdir /s /q C:\Windows", r"C:\Windows"),
        ('''cmd /c 'rd /s /q "C:\\Program Files"' ''', r"C:\Program Files"),
        (f"pwsh -EncodedCommand {_b64_utf16le('Remove-Item -Recurse C:\\Windows')}", r"C:\Windows"),
        (r"powershell -Command 'Set-Location C:\Windows; Remove-Item -Recurse .'", r"C:\Windows"),
        (r"Write-Host $(Remove-Item -Recurse C:\Windows)", r"C:\Windows"),
        ("Format-Volume -DriveLetter D", "D:\\"),
        ("format D:", "D:\\"),
        ("Clear-Disk -Number 1", None),
        ("Stop-Computer -Force", None),
        ("git reset --hard", None),
        ("git clean -fdx", None),
        ("git push --force", None),
        ("pwsh -EncodedCommand !!!not-base64!!!", None),
    ],
)
def test_windows_blocks_destructive_commands_with_three_factor_diagnostic(
    command: str,
    expected_target: str | None,
) -> None:
    acl = _load_acl()
    decision = acl.evaluate_command_safety(
        command,
        target_machine="win-dev",
        remote_pwd=r"C:\mirrors\project\sub",
        remote_mirror_root=r"C:\mirrors\project",
        os_family="windows",
    )
    _assert_three_factor_refusal(
        decision,
        target_machine="win-dev",
        remote_pwd=r"C:\mirrors\project\sub",
        expected_resolved_target=expected_target,
    )


def test_acl_handles_empty_and_invalid_inputs() -> None:
    acl = _load_acl()
    empty_decision = acl.evaluate_command_safety(
        "   ",
        target_machine="ubuntu-gpu",
        remote_pwd="/srv/mirrors/project",
        remote_mirror_root="/srv/mirrors/project",
    )
    _assert_three_factor_refusal(
        empty_decision,
        target_machine="ubuntu-gpu",
        remote_pwd="/srv/mirrors/project",
        expected_resolved_target=None,
    )
    with pytest.raises(ValueError):
        acl.unwrap_command_chains("ls", os_family="plan9")
    with pytest.raises(ValueError):
        acl.evaluate_command_safety(
            "ls",
            target_machine="",
            remote_pwd="/srv/mirrors/project",
            remote_mirror_root="/srv/mirrors/project",
        )
