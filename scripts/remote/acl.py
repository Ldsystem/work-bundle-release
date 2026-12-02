"""Concise 3-factor danger ACL with recursive shell-wrapper unwrapping (zero mode/bypass flags)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import base64
import binascii
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
import re
from typing import Any

sys.modules.setdefault("wb_remote_acl", sys.modules[__name__])

_MAX_UNWRAP_DEPTH = 16

_POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ash", "ksh"})
_PWSH_SHELLS = frozenset({"pwsh", "powershell"})
_CMD_SHELLS = frozenset({"cmd"})

_TRANSPARENT_WRAPPERS = frozenset({"sudo", "env", "command", "nohup", "nice", "timeout"})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_ENV_VAR_REF_RE = re.compile(r"(?:\$[A-Za-z_{]|\$env:|%[A-Za-z_][A-Za-z0-9_]*%)", re.IGNORECASE)
_PWD_VAR_PREFIX_RE = re.compile(r"^(?:\$\{PWD\}|\$PWD)(?=$|[/\\])")
_DRIVE_ONLY_RE = re.compile(r"^[A-Za-z]:$")

_POSIX_BOUNDED_TEMP_ROOTS = ("/tmp", "/var/tmp", "/private/tmp")
_WINDOWS_BOUNDED_TEMP_ROOTS = ("c:\\temp", "c:\\windows\\temp")

_POSIX_SYSTEM_ROOTS = (
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/lib",
    "/lib64",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/tmp",
    "/usr",
    "/var",
    "/var/tmp",
    "/private",
    "/private/tmp",
    "/System",
    "/Library",
    "/Applications",
    "/Users",
)

_WINDOWS_SYSTEM_ROOTS = (
    "windows",
    "windows\\system32",
    "windows\\syswow64",
    "program files",
    "program files (x86)",
    "programdata",
    "users",
    "system volume information",
    "recovery",
)

_MKFS_RE = re.compile(r"^(?:mkfs(?:\.[a-z0-9_+.-]+)?|mke2fs|wipefs|fdisk|parted|sfdisk|gdisk|blkdiscard)$")
_POWER_BINARIES = frozenset({"shutdown", "reboot", "poweroff", "halt", "stop-computer", "restart-computer"})
_WINDOWS_DISK_CMDLETS = frozenset({"format-volume", "clear-disk", "initialize-disk", "remove-partition", "diskpart"})


@dataclass(frozen=True)
class AclDecision:
    """Result of evaluating a command against the 3-factor danger ACL."""

    allowed: bool
    code: str
    reason: str
    target_machine: str
    remote_pwd: str
    resolved_target_path: str | None
    unwrapped_commands: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize decision into a JSON-schema-compatible dictionary."""
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "target_machine": self.target_machine,
            "remote_pwd": self.remote_pwd,
            "resolved_target_path": self.resolved_target_path,
            "unwrapped_commands": list(self.unwrapped_commands),
        }


def _validate_os_family(os_family: str) -> str:
    norm = os_family.strip().lower()
    if norm not in ("linux", "windows"):
        raise ValueError(f"Unsupported os_family: {os_family!r} (expected 'linux' or 'windows')")
    return norm


def _split_command_chain(command: str, os_family: str) -> list[str]:
    """Split compound commands on unquoted &&, ||, |&, ;, |, &, and newlines."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    paren_depth = 0
    i = 0
    n = len(command)

    def flush() -> None:
        text = "".join(buf).strip()
        buf.clear()
        if text:
            segments.append(text)

    while i < n:
        ch = command[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue

        if quote == '"':
            if os_family == "linux" and ch == "\\" and i + 1 < n:
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            if os_family == "windows" and ch == "`" and i + 1 < n:
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                quote = None
            i += 1
            continue

        if os_family == "linux" and ch == "\\" and i + 1 < n:
            if command[i + 1] == "\n":
                i += 2
                continue
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
            continue

        if os_family == "windows" and ch in ("^", "`") and i + 1 < n:
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
            continue

        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue

        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            i += 1
            continue

        if ch == ")":
            if paren_depth > 0:
                paren_depth -= 1
            buf.append(ch)
            i += 1
            continue

        if paren_depth == 0:
            two = command[i : i + 2]
            if two in ("&&", "||", "|&"):
                flush()
                i += 2
                continue
            if ch in (";", "|", "\n", "\r"):
                flush()
                if ch == "\r" and i + 1 < n and command[i + 1] == "\n":
                    i += 2
                else:
                    i += 1
                continue
            if ch == "&":
                prev_non_ws = ""
                for c in reversed(buf):
                    if not c.isspace():
                        prev_non_ws = c
                        break
                next_ch = command[i + 1] if i + 1 < n else ""
                is_redirect = prev_non_ws in (">", "<") or next_ch == ">"
                is_ps_call = not "".join(buf).strip()
                if not is_redirect and not is_ps_call:
                    flush()
                    i += 1
                    continue

        buf.append(ch)
        i += 1

    flush()
    return segments


def _tokenize_command(segment: str, os_family: str) -> list[str]:
    """Tokenize a single command segment without destroying Windows backslashes."""
    tokens: list[str] = []
    buf: list[str] = []
    has_token = False
    quote: str | None = None
    i = 0
    n = len(segment)

    while i < n:
        ch = segment[i]
        if quote == "'":
            if ch == "'":
                if os_family == "windows" and i + 1 < n and segment[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                quote = None
            else:
                buf.append(ch)
            i += 1
            continue

        if quote == '"':
            if os_family == "linux" and ch == "\\" and i + 1 < n:
                nxt = segment[i + 1]
                if nxt in ('"', "\\", "$", "`", "\n"):
                    if nxt != "\n":
                        buf.append(nxt)
                    i += 2
                    continue
            elif os_family == "windows":
                if ch == "`" and i + 1 < n:
                    buf.append(segment[i + 1])
                    i += 2
                    continue
                if ch == '"' and i + 1 < n and segment[i + 1] == '"':
                    buf.append('"')
                    i += 2
                    continue
            if ch == '"':
                quote = None
            else:
                buf.append(ch)
            i += 1
            continue

        if ch.isspace():
            if has_token:
                tokens.append("".join(buf))
                buf.clear()
                has_token = False
            i += 1
            continue

        has_token = True
        if os_family == "linux" and ch == "\\" and i + 1 < n:
            nxt = segment[i + 1]
            if nxt != "\n":
                buf.append(nxt)
            i += 2
            continue

        if os_family == "windows" and ch in ("^", "`") and i + 1 < n:
            buf.append(segment[i + 1])
            i += 2
            continue

        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue

        buf.append(ch)
        i += 1

    if has_token:
        tokens.append("".join(buf))
    return tokens


def _exec_basename(token: str) -> str:
    """Extract lowercased executable stem from a POSIX or Windows path token."""
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name.endswith(".exe") or name.endswith(".com"):
        name = name[:-4]
    return name


def _skip_transparent_prefixes(tokens: list[str]) -> int:
    """Return index of the underlying executable after VAR=val, env, sudo, etc."""
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if _ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        base = _exec_basename(tok)
        if base not in _TRANSPARENT_WRAPPERS:
            break
        idx += 1
        if base == "sudo":
            while idx < n and tokens[idx].startswith("-"):
                flag = tokens[idx]
                idx += 1
                if flag in ("-u", "-g", "-h", "-p", "-r", "-t", "-C", "-D", "-R", "-T") and idx < n:
                    idx += 1
        elif base == "env":
            while idx < n:
                if _ENV_ASSIGN_RE.match(tokens[idx]):
                    idx += 1
                elif tokens[idx].startswith("-"):
                    flag = tokens[idx]
                    idx += 1
                    if flag in ("-u", "-C", "-S", "--unset", "--chdir") and idx < n:
                        idx += 1
                else:
                    break
        elif base == "command":
            while idx < n and tokens[idx] in ("-p", "-v", "-V"):
                idx += 1
        elif base == "nice":
            if idx < n and tokens[idx] == "-n":
                idx += 2
            elif idx < n and tokens[idx].startswith("-n"):
                idx += 1
        elif base == "timeout":
            while idx < n and tokens[idx].startswith("-"):
                flag = tokens[idx]
                idx += 1
                if flag in ("-k", "-s", "--kill-after", "--signal") and idx < n:
                    idx += 1
            if idx < n:
                idx += 1
    return idx


def _decode_pwsh_encoded(payload: str) -> str | None:
    """Decode PowerShell -EncodedCommand base64 UTF-16LE string."""
    cleaned = re.sub(r"\s+", "", payload)
    if not cleaned:
        return None
    pad = (-len(cleaned)) % 4
    if pad:
        cleaned += "=" * pad
    try:
        raw = base64.b64decode(cleaned, validate=True)
        return raw.decode("utf-16-le")
    except (binascii.Error, UnicodeDecodeError):
        return None


def _extract_posix_shell_inner(tokens: list[str], start_idx: int) -> str | None:
    i = start_idx + 1
    n = len(tokens)
    while i < n:
        arg = tokens[i]
        if arg == "--":
            return None
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
            j = i + 1
            if j < n and tokens[j] == "--":
                j += 1
            return tokens[j] if j < n else ""
        if not arg.startswith("-") and not arg.startswith("+"):
            return None
        i += 1
    return None


def _extract_pwsh_inner(tokens: list[str], start_idx: int) -> tuple[str | None, bool]:
    """Return (inner_command, invalid_encoded) for pwsh/powershell wrappers."""
    i = start_idx + 1
    n = len(tokens)
    value_flags = {
        "-executionpolicy",
        "-ep",
        "-windowstyle",
        "-w",
        "-inputformat",
        "-if",
        "-outputformat",
        "-of",
        "-configurationname",
        "-workingdirectory",
        "-wd",
        "-settingsfile",
    }
    while i < n:
        low = tokens[i].lower()
        if low in value_flags:
            i += 2
            continue
        if low in ("-encodedcommand", "-enc", "-e"):
            if i + 1 >= n:
                return None, True
            decoded = _decode_pwsh_encoded(tokens[i + 1])
            if decoded is None:
                return None, True
            return decoded, False
        if low in ("-command", "-c", "-cmd"):
            if i + 1 >= n:
                return "", False
            return " ".join(tokens[i + 1 :]), False
        if low.startswith("-"):
            i += 1
            continue
        return None, False
    return None, False


def _extract_cmd_inner(tokens: list[str], start_idx: int) -> str | None:
    i = start_idx + 1
    n = len(tokens)
    while i < n:
        arg = tokens[i]
        low = arg.lower()
        if low in ("/c", "/k"):
            return " ".join(tokens[i + 1 :])
        if low.startswith(("/c", "/k")) and len(arg) > 2:
            rest = [arg[2:]] + tokens[i + 1 :]
            return " ".join(rest)
        if low.startswith("/"):
            i += 1
            continue
        return None
    return None


def _has_outer_parens(segment: str, os_family: str) -> bool:
    if not (segment.startswith("(") and segment.endswith(")")):
        return False
    quote: str | None = None
    depth = 0
    n = len(segment)
    i = 0
    while i < n:
        ch = segment[i]
        if quote == "'":
            if ch == "'":
                quote = None
        elif quote == '"':
            if os_family == "linux" and ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
        else:
            if os_family == "linux" and ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch in ("'", '"'):
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < n - 1:
                    return False
        i += 1
    return depth == 0


def _unwrap_recursive(command: str, os_family: str, depth: int) -> list[str]:
    if depth >= _MAX_UNWRAP_DEPTH:
        stripped = command.strip()
        return [stripped] if stripped else []

    out: list[str] = []
    for segment in _split_command_chain(command, os_family):
        if _has_outer_parens(segment, os_family):
            out.extend(_unwrap_recursive(segment[1:-1], os_family, depth + 1))
            continue

        tokens = _tokenize_command(segment, os_family)
        if not tokens:
            continue
        exec_idx = _skip_transparent_prefixes(tokens)
        if exec_idx >= len(tokens):
            out.append(segment)
            continue

        base = _exec_basename(tokens[exec_idx])
        if base in _POSIX_SHELLS:
            inner = _extract_posix_shell_inner(tokens, exec_idx)
            if inner is not None:
                out.extend(_unwrap_recursive(inner, "linux", depth + 1))
                continue
        elif base in _PWSH_SHELLS:
            inner, invalid_enc = _extract_pwsh_inner(tokens, exec_idx)
            if inner is not None and not invalid_enc:
                out.extend(_unwrap_recursive(inner, "windows", depth + 1))
                continue
        elif base in _CMD_SHELLS:
            inner = _extract_cmd_inner(tokens, exec_idx)
            if inner is not None:
                out.extend(_unwrap_recursive(inner, "windows", depth + 1))
                continue

        out.append(segment)
    return out


def unwrap_command_chains(command: str, os_family: str = "linux") -> list[str]:
    """Recursively unwrap shell wrappers and split compound command chains."""
    norm_os = _validate_os_family(os_family)
    if not command or not command.strip():
        return []
    return _unwrap_recursive(command, norm_os, 0)


def _normalize_path(path_str: str, os_family: str) -> str:
    if os_family == "linux":
        p = PurePosixPath(path_str)
        parts: list[str] = []
        anchored = p.is_absolute()
        for part in p.parts:
            if part in ("", ".", "/"):
                continue
            if part == "..":
                if parts and parts[-1] != "..":
                    parts.pop()
                elif not anchored:
                    parts.append("..")
            else:
                parts.append(part)
        if anchored:
            return "/" + "/".join(parts)
        return "/".join(parts) if parts else "."

    p = PureWindowsPath(path_str)
    anchor = p.anchor
    body = p.parts[1:] if anchor else p.parts
    anchored = bool(p.root)
    parts = []
    for part in body:
        if part in ("", "."):
            continue
        if part == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            elif not anchored:
                parts.append("..")
        else:
            parts.append(part)
    if anchor:
        norm_anchor = anchor.replace("/", "\\")
        if p.drive and p.root and not norm_anchor.endswith("\\"):
            norm_anchor += "\\"
        return norm_anchor + "\\".join(parts)
    return "\\".join(parts) if parts else "."


def _path_parts(norm_path: str, os_family: str) -> tuple[str, ...]:
    if os_family == "linux":
        return PurePosixPath(norm_path).parts
    return tuple(part.lower() for part in PureWindowsPath(norm_path).parts)


def _is_strict_subpath(target: str, root: str, os_family: str) -> bool:
    t_parts = _path_parts(target, os_family)
    r_parts = _path_parts(root, os_family)
    return len(t_parts) > len(r_parts) and t_parts[: len(r_parts)] == r_parts


def _resolve_target_path(raw_target: str, current_pwd: str, os_family: str) -> tuple[str, bool]:
    """Return (resolved_path, is_ambiguous_or_home)."""
    target = raw_target.strip()
    if not target:
        return current_pwd, False

    if target == "~" or target.startswith("~/") or target.startswith("~\\"):
        return target, True

    if _PWD_VAR_PREFIX_RE.match(target):
        suffix = _PWD_VAR_PREFIX_RE.sub("", target)
        target = f"{current_pwd}{suffix}" if suffix else current_pwd

    if _ENV_VAR_REF_RE.search(target):
        return target, True

    if os_family == "linux":
        if target in ("*", "/*", ".*"):
            target = "/" if target.startswith("/") else "."
        elif target.endswith("/*") or target.endswith("/**"):
            target = target.rsplit("/", 1)[0] or "/"
        joined = str(PurePosixPath(current_pwd) / PurePosixPath(target))
        return _normalize_path(joined, "linux"), False

    if target in ("*", "\\*", "/*"):
        target = "\\" if target.startswith(("\\", "/")) else "."
    elif re.search(r"[/\\]\*\*?$", target):
        target = re.split(r"[/\\]\*\*?$", target, maxsplit=1)[0] or "\\"
    if _DRIVE_ONLY_RE.match(target):
        return f"{target.upper()}\\", False
    joined = str(PureWindowsPath(current_pwd) / PureWindowsPath(target))
    return _normalize_path(joined, "windows"), False


def _is_system_or_root_path(resolved: str, os_family: str) -> bool:
    if os_family == "linux":
        norm = _normalize_path(resolved, "linux")
        if norm in _POSIX_SYSTEM_ROOTS:
            return True
        if norm.startswith("/home/") and len(PurePosixPath(norm).parts) <= 3:
            return True
        if norm.startswith("/Users/") and len(PurePosixPath(norm).parts) <= 3:
            return True
        if norm.startswith("/dev/") or norm == "/dev":
            return True
        return False

    norm = _normalize_path(resolved, "windows")
    p = PureWindowsPath(norm)
    if p.drive and len(p.parts) <= 1:
        return True
    rel_lower = "\\".join(part.lower() for part in p.parts[1:]) if p.anchor else norm.lower()
    if rel_lower in _WINDOWS_SYSTEM_ROOTS:
        return True
    if any(rel_lower.startswith(sys_root + "\\") for sys_root in _WINDOWS_SYSTEM_ROOTS):
        if _is_strict_subpath(norm, "C:\\Windows\\Temp", "windows"):
            return False
        return True
    return False


def _is_bounded_safe_delete(resolved: str, norm_mirror: str, os_family: str) -> bool:
    if _is_strict_subpath(resolved, norm_mirror, os_family):
        return True
    temp_roots = _POSIX_BOUNDED_TEMP_ROOTS if os_family == "linux" else _WINDOWS_BOUNDED_TEMP_ROOTS
    return any(_is_strict_subpath(resolved, tmp_root, os_family) for tmp_root in temp_roots)


def _format_refusal(
    *,
    code: str,
    summary: str,
    target_machine: str,
    remote_pwd: str,
    resolved_target_path: str | None,
    unwrapped: tuple[str, ...],
) -> AclDecision:
    cited_target = resolved_target_path if resolved_target_path is not None else "none"
    reason = (
        f"{summary} "
        f"(target_machine={target_machine}, remote_pwd={remote_pwd}, "
        f"resolved_target_path={cited_target})"
    )
    return AclDecision(
        allowed=False,
        code=code,
        reason=reason,
        target_machine=target_machine,
        remote_pwd=remote_pwd,
        resolved_target_path=resolved_target_path,
        unwrapped_commands=unwrapped,
    )


def _extract_substitutions(segment: str, os_family: str) -> list[str]:
    """Extract $(...) and backtick command substitutions outside literal single quotes."""
    subs: list[str] = []
    quote: str | None = None
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if os_family == "linux" and ch == "\\" and i + 1 < n:
            i += 2
            continue
        if os_family == "windows" and ch == "`" and i + 1 < n:
            i += 2
            continue
        if ch == '"':
            quote = None if quote == '"' else '"'
            i += 1
            continue
        if ch == "$" and i + 1 < n and segment[i + 1] == "(":
            depth = 1
            j = i + 2
            inner_quote: str | None = None
            while j < n and depth > 0:
                c = segment[j]
                if inner_quote == "'":
                    if c == "'":
                        inner_quote = None
                elif inner_quote == '"':
                    if os_family == "linux" and c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if os_family == "windows" and c == "`" and j + 1 < n:
                        j += 2
                        continue
                    if c == '"':
                        inner_quote = None
                else:
                    if os_family == "linux" and c == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if os_family == "windows" and c == "`" and j + 1 < n:
                        j += 2
                        continue
                    if c in ("'", '"'):
                        inner_quote = c
                    elif c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                        if depth == 0:
                            break
                j += 1
            if depth == 0:
                subs.append(segment[i + 2 : j])
                i = j + 1
                continue
        if os_family == "linux" and ch == "`":
            j = i + 1
            while j < n and segment[j] != "`":
                if segment[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                j += 1
            if j < n:
                subs.append(segment[i + 1 : j])
                i = j + 1
                continue
        i += 1
    return subs


def _check_delete_targets(
    targets: list[str],
    *,
    recursive: bool,
    cmd_label: str,
    target_machine: str,
    norm_pwd: str,
    current_pwd: str,
    norm_mirror: str,
    os_family: str,
    unwrapped: tuple[str, ...],
) -> tuple[AclDecision | None, str | None]:
    last_resolved: str | None = None
    for raw in targets:
        resolved, ambiguous = _resolve_target_path(raw, current_pwd, os_family)
        last_resolved = resolved
        if ambiguous:
            return (
                _format_refusal(
                    code="ACL_DANGEROUS_DELETE",
                    summary=f"Blocked {cmd_label} targeting unexpanded/home path {raw!r}.",
                    target_machine=target_machine,
                    remote_pwd=norm_pwd,
                    resolved_target_path=resolved,
                    unwrapped=unwrapped,
                ),
                last_resolved,
            )
        if _is_bounded_safe_delete(resolved, norm_mirror, os_family):
            continue
        if _is_system_or_root_path(resolved, os_family):
            return (
                _format_refusal(
                    code="ACL_DANGEROUS_DELETE",
                    summary=f"Blocked {'recursive ' if recursive else ''}{cmd_label} on system/root path.",
                    target_machine=target_machine,
                    remote_pwd=norm_pwd,
                    resolved_target_path=resolved,
                    unwrapped=unwrapped,
                ),
                last_resolved,
            )
        if _path_parts(resolved, os_family) == _path_parts(norm_mirror, os_family):
            return (
                _format_refusal(
                    code="ACL_MIRROR_ROOT_DELETE",
                    summary=f"Blocked {cmd_label} targeting remote_mirror_root itself; target a subpath inside the mirror.",
                    target_machine=target_machine,
                    remote_pwd=norm_pwd,
                    resolved_target_path=resolved,
                    unwrapped=unwrapped,
                ),
                last_resolved,
            )
        return (
            _format_refusal(
                code="ACL_PATH_ESCAPE",
                summary=f"Blocked {cmd_label} escaping remote_mirror_root onto host path.",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=resolved,
                unwrapped=unwrapped,
            ),
            last_resolved,
        )
    return None, last_resolved


def _parse_posix_rm(args: list[str]) -> tuple[bool, list[str]]:
    recursive = False
    targets: list[str] = []
    after_double_dash = False
    for arg in args:
        if not after_double_dash and arg == "--":
            after_double_dash = True
            continue
        if not after_double_dash and arg.startswith("-") and len(arg) > 1:
            if arg == "--recursive":
                recursive = True
            elif not arg.startswith("--") and any(c in ("r", "R") for c in arg[1:]):
                recursive = True
            continue
        targets.append(arg)
    return recursive, targets


def _parse_windows_remove_item(args: list[str], base: str) -> tuple[bool, list[str]]:
    recursive = base in ("rmdir", "rd")
    targets: list[str] = []
    i = 0
    n = len(args)
    while i < n:
        arg = args[i]
        low = arg.lower()
        if base in ("rmdir", "rd", "del", "erase") and low.startswith("/"):
            if low.startswith("/s"):
                recursive = True
            i += 1
            continue
        if low.startswith("-"):
            if low.startswith(("-path:", "-literalpath:")):
                val = arg.split(":", 1)[1]
                targets.extend(part.strip() for part in val.split(",") if part.strip())
                i += 1
                continue
            if low in ("-r", "-rec", "-recurse") or ("-recurse".startswith(low) and len(low) >= 2):
                recursive = True
            elif low in ("-path", "-literalpath") and i + 1 < n:
                targets.extend(part.strip() for part in args[i + 1].split(",") if part.strip())
                i += 2
                continue
            elif low in ("-filter", "-include", "-exclude") and i + 1 < n:
                i += 2
                continue
            i += 1
            continue
        targets.append(arg)
        i += 1
    return recursive, targets


def _evaluate_git(
    args: list[str],
    *,
    target_machine: str,
    norm_pwd: str,
    unwrapped: tuple[str, ...],
) -> AclDecision | None:
    i = 0
    n = len(args)
    value_globals = {"-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path", "--config-env"}
    while i < n:
        tok = args[i]
        if tok == "-C" or tok.lower() in value_globals:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        break
    if i >= n:
        return None
    subcmd = args[i].lower()
    rest = args[i + 1 :]

    if subcmd == "reset" and "--hard" in rest:
        return _format_refusal(
            code="ACL_DANGEROUS_GIT",
            summary="Blocked destructive git command (git reset --hard).",
            target_machine=target_machine,
            remote_pwd=norm_pwd,
            resolved_target_path=None,
            unwrapped=unwrapped,
        )

    if subcmd == "clean":
        has_dry_run = any(a == "--dry-run" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:]) for a in rest)
        has_force = any(a == "--force" or (a.startswith("-") and not a.startswith("--") and "f" in a[1:]) for a in rest)
        if has_force and not has_dry_run:
            return _format_refusal(
                code="ACL_DANGEROUS_GIT",
                summary="Blocked destructive git command (git clean -f/-fdx).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=None,
                unwrapped=unwrapped,
            )

    if subcmd == "push":
        has_force = any(a in ("--force", "-f") or (a.startswith("-") and not a.startswith("--") and "f" in a[1:]) for a in rest)
        if has_force:
            return _format_refusal(
                code="ACL_DANGEROUS_GIT",
                summary="Blocked destructive git command (git push --force).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=None,
                unwrapped=unwrapped,
            )

    return None


def _update_cwd(base: str, args: list[str], current_pwd: str, os_family: str) -> str:
    if base in ("cd", "chdir", "pushd"):
        non_flags = [a for a in args if a != "--" and not (os_family == "windows" and a.lower() == "/d")]
        if not non_flags:
            return "~"
        target = non_flags[0]
        if target == "-":
            return current_pwd
        resolved, ambiguous = _resolve_target_path(target, current_pwd, os_family)
        return "~" if ambiguous and target.startswith("~") else resolved
    if base in ("set-location", "sl"):
        target = None
        i = 0
        while i < len(args):
            low = args[i].lower()
            if low in ("-path", "-literalpath") and i + 1 < len(args):
                target = args[i + 1]
                break
            if not low.startswith("-"):
                target = args[i]
                break
            i += 1
        if not target:
            return current_pwd
        resolved, ambiguous = _resolve_target_path(target, current_pwd, os_family)
        return "~" if ambiguous and target.startswith("~") else resolved
    return current_pwd


def _evaluate_leaf_segment(
    segment: str,
    *,
    target_machine: str,
    norm_pwd: str,
    current_pwd: str,
    norm_mirror: str,
    os_family: str,
    unwrapped: tuple[str, ...],
) -> tuple[AclDecision | None, str, str | None]:
    tokens = _tokenize_command(segment, os_family)
    if not tokens:
        return None, current_pwd, None

    exec_idx = _skip_transparent_prefixes(tokens)
    if exec_idx >= len(tokens):
        return None, current_pwd, None

    raw_cmd = tokens[exec_idx]
    base = _exec_basename(raw_cmd)
    if "\\" in raw_cmd and os_family == "windows":
        base = raw_cmd.rsplit("\\", 1)[-1].lower()
    args = tokens[exec_idx + 1 :]

    if base in _PWSH_SHELLS:
        _, invalid_enc = _extract_pwsh_inner(tokens, exec_idx)
        if invalid_enc:
            return (
                _format_refusal(
                    code="ACL_INVALID_ENCODED_COMMAND",
                    summary="Blocked undecodable PowerShell -EncodedCommand payload.",
                    target_machine=target_machine,
                    remote_pwd=norm_pwd,
                    resolved_target_path=None,
                    unwrapped=unwrapped,
                ),
                current_pwd,
                None,
            )

    if base in ("cd", "chdir", "pushd", "set-location", "sl"):
        return None, _update_cwd(base, args, current_pwd, os_family), None

    if base == "git":
        refusal = _evaluate_git(args, target_machine=target_machine, norm_pwd=norm_pwd, unwrapped=unwrapped)
        return refusal, current_pwd, None

    if base in _POWER_BINARIES:
        return (
            _format_refusal(
                code="ACL_DANGEROUS_POWER_OP",
                summary=f"Blocked host power command ({base}).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=None,
                unwrapped=unwrapped,
            ),
            current_pwd,
            None,
        )

    if base == "systemctl" and any(a.lower() in ("poweroff", "reboot", "halt", "kexec") for a in args):
        return (
            _format_refusal(
                code="ACL_DANGEROUS_POWER_OP",
                summary="Blocked host power command (systemctl).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=None,
                unwrapped=unwrapped,
            ),
            current_pwd,
            None,
        )

    if base in ("init", "telinit") and any(a in ("0", "6") for a in args):
        return (
            _format_refusal(
                code="ACL_DANGEROUS_POWER_OP",
                summary=f"Blocked host power command ({base}).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=None,
                unwrapped=unwrapped,
            ),
            current_pwd,
            None,
        )

    if _MKFS_RE.match(base):
        path_arg = next((a for a in args if not a.startswith("-")), None)
        resolved = _resolve_target_path(path_arg, current_pwd, os_family)[0] if path_arg else None
        return (
            _format_refusal(
                code="ACL_DANGEROUS_DISK_OP",
                summary=f"Blocked destructive disk/filesystem command ({base}).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=resolved,
                unwrapped=unwrapped,
            ),
            current_pwd,
            resolved,
        )

    if base in _WINDOWS_DISK_CMDLETS or (base == "format" and os_family == "windows"):
        drive_target: str | None = None
        for idx, a in enumerate(args):
            low = a.lower()
            if low == "-driveletter" and idx + 1 < len(args):
                letter = args[idx + 1].rstrip(":").upper()
                drive_target = f"{letter}:\\"
                break
            if low == "-path" and idx + 1 < len(args):
                drive_target = _resolve_target_path(args[idx + 1], current_pwd, "windows")[0]
                break
            if _DRIVE_ONLY_RE.match(a):
                drive_target = f"{a.upper()}\\"
                break
        return (
            _format_refusal(
                code="ACL_DANGEROUS_DISK_OP",
                summary=f"Blocked destructive volume/disk command ({raw_cmd}).",
                target_machine=target_machine,
                remote_pwd=norm_pwd,
                resolved_target_path=drive_target,
                unwrapped=unwrapped,
            ),
            current_pwd,
            drive_target,
        )

    if base == "dd":
        for a in args:
            if a.lower().startswith("of="):
                dest = a[3:]
                if dest == "/dev/null":
                    continue
                if dest.startswith("/dev/") or dest.startswith("\\\\.\\") or dest.startswith("\\\\?\\"):
                    return (
                        _format_refusal(
                            code="ACL_DANGEROUS_DISK_OP",
                            summary="Blocked destructive raw device write (dd).",
                            target_machine=target_machine,
                            remote_pwd=norm_pwd,
                            resolved_target_path=dest,
                            unwrapped=unwrapped,
                        ),
                        current_pwd,
                        dest,
                    )
                resolved, ambiguous = _resolve_target_path(dest, current_pwd, os_family)
                if ambiguous or not _is_bounded_safe_delete(resolved, norm_mirror, os_family):
                    return (
                        _format_refusal(
                            code="ACL_DANGEROUS_DISK_OP",
                            summary="Blocked dd write outside remote_mirror_root.",
                            target_machine=target_machine,
                            remote_pwd=norm_pwd,
                            resolved_target_path=resolved,
                            unwrapped=unwrapped,
                        ),
                        current_pwd,
                        resolved,
                    )

    if base in ("rm", "unlink", "shred") and os_family == "linux":
        recursive, targets = _parse_posix_rm(args)
        if not targets:
            return None, current_pwd, None
        refusal, last_resolved = _check_delete_targets(
            targets,
            recursive=recursive,
            cmd_label=base,
            target_machine=target_machine,
            norm_pwd=norm_pwd,
            current_pwd=current_pwd,
            norm_mirror=norm_mirror,
            os_family=os_family,
            unwrapped=unwrapped,
        )
        return refusal, current_pwd, last_resolved

    if base == "rmdir" and os_family == "linux":
        targets = [a for a in args if not a.startswith("-")]
        refusal, last_resolved = _check_delete_targets(
            targets,
            recursive=False,
            cmd_label="rmdir",
            target_machine=target_machine,
            norm_pwd=norm_pwd,
            current_pwd=current_pwd,
            norm_mirror=norm_mirror,
            os_family=os_family,
            unwrapped=unwrapped,
        )
        return refusal, current_pwd, last_resolved

    if base == "find":
        has_delete = "-delete" in args or (
            any(a in ("-exec", "-execdir") for a in args)
            and any(_exec_basename(a) in ("rm", "unlink", "shred") for a in args)
        )
        if has_delete:
            roots: list[str] = []
            for a in args:
                if a.startswith("-") or a in ("!", "(", ")"):
                    break
                roots.append(a)
            find_targets = roots or ["."]
            refusal, last_resolved = _check_delete_targets(
                find_targets,
                recursive=True,
                cmd_label="find -delete",
                target_machine=target_machine,
                norm_pwd=norm_pwd,
                current_pwd=current_pwd,
                norm_mirror=norm_mirror,
                os_family=os_family,
                unwrapped=unwrapped,
            )
            return refusal, current_pwd, last_resolved

    if base in ("remove-item", "ri", "rm", "del", "erase", "rmdir", "rd") and os_family == "windows":
        recursive, targets = _parse_windows_remove_item(args, base)
        if not targets:
            return None, current_pwd, None
        refusal, last_resolved = _check_delete_targets(
            targets,
            recursive=recursive,
            cmd_label=raw_cmd,
            target_machine=target_machine,
            norm_pwd=norm_pwd,
            current_pwd=current_pwd,
            norm_mirror=norm_mirror,
            os_family=os_family,
            unwrapped=unwrapped,
        )
        return refusal, current_pwd, last_resolved

    if base in ("remove-item", "ri") and os_family == "linux":
        recursive, targets = _parse_windows_remove_item(args, base)
        if targets:
            refusal, last_resolved = _check_delete_targets(
                targets,
                recursive=recursive,
                cmd_label=raw_cmd,
                target_machine=target_machine,
                norm_pwd=norm_pwd,
                current_pwd=current_pwd,
                norm_mirror=norm_mirror,
                os_family="windows",
                unwrapped=unwrapped,
            )
            return refusal, current_pwd, last_resolved

    if base in ("chmod", "chown") and any(a in ("-R", "--recursive") for a in args):
        path_args = [a for a in args if not a.startswith("-")][1:]
        for p in path_args:
            resolved, ambiguous = _resolve_target_path(p, current_pwd, os_family)
            if ambiguous or (
                not _is_bounded_safe_delete(resolved, norm_mirror, os_family)
                and _is_system_or_root_path(resolved, os_family)
            ):
                return (
                    _format_refusal(
                        code="ACL_DANGEROUS_HOST_MUTATION",
                        summary=f"Blocked recursive {base} on system/root path.",
                        target_machine=target_machine,
                        remote_pwd=norm_pwd,
                        resolved_target_path=resolved,
                        unwrapped=unwrapped,
                    ),
                    current_pwd,
                    resolved,
                )

    return None, current_pwd, None


def evaluate_command_safety(
    command: str,
    *,
    target_machine: str,
    remote_pwd: str,
    remote_mirror_root: str,
    os_family: str = "linux",
) -> AclDecision:
    """Evaluate a command against the concise 3-factor danger ACL (zero bypass/mode flags)."""
    norm_os = _validate_os_family(os_family)
    if not target_machine or not target_machine.strip():
        raise ValueError("target_machine must be non-empty")
    if not remote_pwd or not remote_pwd.strip():
        raise ValueError("remote_pwd must be non-empty")
    if not remote_mirror_root or not remote_mirror_root.strip():
        raise ValueError("remote_mirror_root must be non-empty")

    norm_pwd = _normalize_path(remote_pwd, norm_os)
    norm_mirror = _normalize_path(remote_mirror_root, norm_os)
    unwrapped = tuple(unwrap_command_chains(command, os_family=norm_os))

    if not unwrapped:
        return _format_refusal(
            code="ACL_EMPTY_COMMAND",
            summary="Blocked empty command.",
            target_machine=target_machine,
            remote_pwd=norm_pwd,
            resolved_target_path=None,
            unwrapped=unwrapped,
        )

    current_pwd = norm_pwd
    last_target_path: str | None = None

    for segment in unwrapped:
        for sub_cmd in _extract_substitutions(segment, norm_os):
            sub_decision = evaluate_command_safety(
                sub_cmd,
                target_machine=target_machine,
                remote_pwd=current_pwd,
                remote_mirror_root=norm_mirror,
                os_family=norm_os,
            )
            if not sub_decision.allowed:
                return AclDecision(
                    allowed=False,
                    code=sub_decision.code,
                    reason=sub_decision.reason,
                    target_machine=target_machine,
                    remote_pwd=norm_pwd,
                    resolved_target_path=sub_decision.resolved_target_path,
                    unwrapped_commands=unwrapped,
                )

        refusal, current_pwd, seg_target = _evaluate_leaf_segment(
            segment,
            target_machine=target_machine,
            norm_pwd=norm_pwd,
            current_pwd=current_pwd,
            norm_mirror=norm_mirror,
            os_family=norm_os,
            unwrapped=unwrapped,
        )
        if refusal is not None:
            return refusal
        if seg_target is not None:
            last_target_path = seg_target

    return AclDecision(
        allowed=True,
        code="ACL_ALLOWED",
        reason=f"Allowed command on target_machine={target_machine}, remote_pwd={norm_pwd}.",
        target_machine=target_machine,
        remote_pwd=norm_pwd,
        resolved_target_path=last_target_path,
        unwrapped_commands=unwrapped,
    )


# Alias for backward compatibility with internal callers.
evaluate_command = evaluate_command_safety
