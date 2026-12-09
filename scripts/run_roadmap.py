#!/usr/bin/env python3
"""Antigravity Roadmap 自动推进器外部编排引擎（仅依赖 Python 3.10+ 标准库）。"""

from __future__ import annotations

import argparse
import ctypes
import dataclasses
import datetime
import errno
import fnmatch
import json
import os
import random
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Mapping

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
DEFAULT_SCHEMA_PATH = SKILL_ROOT / "schemas" / "stage_result.schema.json"
DEFAULT_PROMPT_TEMPLATE_PATH = SKILL_ROOT / "templates" / "stage_prompt.md"
DEFAULT_HANDOFF_TEMPLATE_PATH = SKILL_ROOT / "templates" / "handoff_template.md"

MAX_STAGES_HARD_LIMIT = 50
MIN_HANDOFF_BYTES = 100
TRANSIENT_BACKOFF_SECONDS = (30, 90, 240)
TRANSIENT_JITTER_MAX_SECONDS = 15
PROTECTED_BRANCHES = frozenset({"main", "master"})
MODES = ("accept-edits", "auto", "plan")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
DURATION_PART_RE = re.compile(r"(\d+)\s*([hms])", re.IGNORECASE)
DURATION_FULL_RE = re.compile(r"^(?:\d+\s*[hms]\s*)+$", re.IGNORECASE)
DURATION_UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}
RUNTIME_DEFAULTS = {
    "roadmap": "docs/Roadmap.md",
    "max_stages": 3,
    "timeout": 1200,
    "max_duration": None,
    "max_tokens": None,
    "mode": "accept-edits",
    "model": None,
    "effort": None,
}

SAFE_ENV_TEMPLATE_RE = re.compile(r"(^|/)\.env\.(example|sample|template)$", re.IGNORECASE)
SENSITIVE_PATTERNS = (
    re.compile(r"(^|/)\.env[^/]*$", re.IGNORECASE),
    re.compile(r"\.(pem|key|p12|pfx|crt)$", re.IGNORECASE),
    re.compile(
        r"(^|/)(id_rsa|id_ed25519|oauth_creds\.json|auth\.json|cookies\.txt)$",
        re.IGNORECASE,
    ),
)

TRANSIENT_HINTS = (
    "429",
    "rate limit",
    "too many requests",
    "resource_exhausted",
    "eof",
    "connection reset",
    "timed out",
    "temporarily unavailable",
    "service unavailable",
    "502",
    "503",
    "504",
    "econnreset",
    "network error",
)

TOOL_PERMISSION_DENIED_HINTS = (
    "permission denied",
    "tool permission denied",
    "denied by policy",
)

HOST_CONFIG_MAX_BYTES = 1024 * 1024
HOST_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
HOST_TURBO_VALUES = frozenset({
    "AGENT_PERMISSION_PRESET_TURBO",
    "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER",
    "always-proceed",
})
HOST_AUTO_VALUES = frozenset({
    "AGENT_PERMISSION_PRESET_AUTO",
    "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO",
    "auto",
})
REPORT_REPLACE_MAX_ATTEMPTS = 5

FATAL_AUTH_HINTS = (
    "401",
    "403",
    "unauthorized",
    "invalid api key",
    "quota exceeded",
    "authentication failed",
    "permission denied",
    "tool permission denied",
    "denied by policy",
    "not logged in",
)

STAGE_BLOCKED_RE = re.compile(
    r"^[ \t]*-[ \t]+\[!\][ \t]+\*\*(?P<id>[A-Za-z0-9_.-]+)\*\*[ \t]*(?P<desc>\S.*?)[ \t]*$",
    re.MULTILINE,
)
STAGE_PENDING_RE = re.compile(
    r"^[ \t]*-[ \t]+\[ \][ \t]+\*\*(?P<id>[A-Za-z0-9_.-]+)\*\*[ \t]+(?P<desc>\S.*?)[ \t]*$",
    re.MULTILINE,
)
STAGE_INACTIVE_RE = re.compile(
    r"^[ \t]*-[ \t]+\[[xX-]\][ \t]+\*\*(?P<id>[A-Za-z0-9_.-]+)\*\*(?:[ \t]|$)"
)
UNSUPPORTED_VERIFY_LABEL_RE = re.compile(
    r"(?<!默认)(?:验证|测试命令)\s*[：:]",
)
CHECKBOX_LINE_RE = re.compile(r"^(?P<indent>\s*)(?P<bullet>[-*+])\s+\[(?P<mark>.?)\](?P<rest>.*)$")
FENCE_OPEN_RE = re.compile(
    r"^(?P<prefix>[ \t]{0,3}(?:(?:[-*+]|\d+[.)])[ \t]+)?)(?P<marker>`{3,}|~{3,})(?P<info>.*)$"
)
BOLD_TOKEN_RE = re.compile(r"^\s*\*\*(?P<token>[^*]+)\*\*(?P<after>.*)$")
INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)")
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\([^)]*\)")
STAGE_FLAG_RE = re.compile(r"\[(plan|checkpoint)\]", re.IGNORECASE)
DEFAULT_VERIFY_LABEL_RE = re.compile(
    r"(?:默认验证命令|\bDefault\s+Verify(?:\s+Command)?)\s*[：:]",
    re.IGNORECASE,
)
DEFAULT_VERIFY_RE = re.compile(
    r"(?:默认验证命令|\bDefault\s+Verify(?:\s+Command)?)\s*[：:]\s*`([^`]+)`",
    re.IGNORECASE,
)
STAGE_VERIFY_LABEL_RE = re.compile(
    r"(?:验收|\bVerify)\s*[：:]",
    re.IGNORECASE,
)
STAGE_VERIFY_RE = re.compile(
    r"(?:验收|\bVerify)\s*[：:]\s*`([^`]+)`",
    re.IGNORECASE,
)
STAGE_SPEC_LABEL_RE = re.compile(
    r"\bSpec\s*[：:]",
    re.IGNORECASE,
)
STAGE_SPEC_LINK_RE = re.compile(
    r"\bSpec\s*[：:]\s*\[[^\]]*\]\(([^)]+)\)",
    re.IGNORECASE,
)
ARCH_LABEL_RE = re.compile(
    r"(?:全局契约|\bArchitecture(?:\s+Doc)?)\s*[：:]",
    re.IGNORECASE,
)
ARCH_LINK_RE = re.compile(
    r"(?:全局契约|\bArchitecture(?:\s+Doc)?)\s*[：:]\s*\[[^\]]*\]\(([^)]+)\)",
    re.IGNORECASE,
)
MANUAL_HINT_RE = re.compile(
    r"(?:手动|人工操作|人工点击|人工登录|人工确认|人工审批|肉眼|目测|截图核对|真机|实机|扫码|弹窗确认|点击界面|\bGUI\b|\bmanual(?:ly)?\b|\bhuman\s+approval\b)",
    re.IGNORECASE,
)


@dataclasses.dataclass
class LintIssue:
    severity: str  # "error" | "warning"
    code: str
    line: int  # 1-based; 0 表示文档级问题
    message: str
    snippet: str = ""


@dataclasses.dataclass
class StageInfo:
    state: str  # "pending" | "blocked_existing" | "all_done"
    stage_id: str = ""
    line: str = ""
    desc: str = ""
    spec_path: str = ""
    verify_cmd: str = ""
    is_plan: bool = False
    is_checkpoint: bool = False


@dataclasses.dataclass
class RoadmapMeta:
    default_verify_cmd: str = ""
    architecture_path: str = ""
    next_stage: StageInfo = dataclasses.field(default_factory=lambda: StageInfo(state="all_done"))


@dataclasses.dataclass
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_seconds: float = 0.0


def normalize_rel_path(path_str: str) -> str:
    cleaned = path_str.strip().strip('"').strip("'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def normalize_forbid_path(path_str: str) -> str | None:
    cleaned = normalize_rel_path(path_str)
    if not cleaned or cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        return None
    parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        process_query_limited_info = 0x1000
        still_active = 259
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(process_query_limited_info, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        handle = ctypes.c_void_p(handle)
        try:
            exit_code = ctypes.c_ulong()
            if kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == still_active
            return True
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


class RepoLock:
    """基于 .git/roadmap-runner.lock 的防并发文件锁（不进入 Git 追踪）。"""

    def __init__(self, git_dir: Path) -> None:
        self.lock_path = git_dir / "roadmap-runner.lock"
        self.pid = os.getpid()
        self.acquired = False

    @contextmanager
    def _gc_guard(self):
        path = self.lock_path.with_name(".roadmap-runner.lock.gc")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.time() - path.stat().st_mtime <= 10:
                raise RuntimeError(f"仓库锁正在维护：{path}")
            path.unlink()
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        try:
            yield
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    def _metadata(raw: bytes) -> dict:
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}

    def acquire(self) -> None:
        self.token = uuid.uuid4().hex
        payload = json.dumps({"pid": self.pid, "token": self.token,
                              "started_at": datetime.datetime.now().isoformat()})
        tmp = tempfile.NamedTemporaryFile(dir=self.lock_path.parent, delete=False)
        try:
            with tmp:
                tmp.write(payload.encode())
                tmp.flush()
            for _ in range(3):
                try:
                    try:
                        os.link(tmp.name, self.lock_path)
                    except OSError as exc:
                        if exc.errno not in (errno.ENOTSUP, errno.EPERM, errno.ENOSYS, errno.EXDEV) and getattr(exc, "winerror", 0) not in (1, 50):
                            raise
                        with self._gc_guard(), self.lock_path.open("x", encoding="utf-8") as handle:
                            handle.write(payload)
                    self.acquired = True
                    return
                except FileExistsError:
                    try:
                        raw = self.lock_path.read_bytes()
                        pid = self._metadata(raw).get("pid")
                        if type(pid) is int and is_pid_alive(pid):
                            raise RuntimeError(f"仓库已有存活的 roadmap-runner 进程 (PID={pid})")
                        with self._gc_guard():
                            if self.lock_path.read_bytes() == raw and not (
                                type(pid) is int and is_pid_alive(pid)
                            ):
                                self.lock_path.unlink()
                    except FileNotFoundError:
                        continue
            raise RuntimeError(f"无法获取仓库锁：{self.lock_path}")
        except OSError as exc:
            raise RuntimeError(f"无法获取仓库锁：{exc}") from exc
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def release(self) -> None:
        if not self.acquired:
            return
        try:
            data = self._metadata(self.lock_path.read_bytes())
            if (data["token"] == self.token if "token" in data else data.get("pid") == self.pid):
                self.lock_path.unlink()
        except FileNotFoundError:
            pass
        finally:
            self.acquired = False

    def __enter__(self) -> "RepoLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def decode_output(value: bytes | str | None) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def run_git(repo: Path, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    try:
        result = subprocess.run(cmd, cwd=repo, capture_output=True, timeout=timeout,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        return subprocess.CompletedProcess(cmd, result.returncode, decode_output(result.stdout),
                                           decode_output(result.stderr))
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(cmd, 124, decode_output(exc.stdout), decode_output(exc.stderr))


def get_git_toplevel(repo: Path) -> Path:
    proc = run_git(repo, ["rev-parse", "--show-toplevel"])
    if proc.returncode:
        raise RuntimeError(f"目标路径不是有效的 Git 仓库：{repo} ({proc.stderr.strip()})")
    return Path(proc.stdout.rstrip("\r\n")).resolve()


def get_head_commit(repo: Path) -> str:
    proc = run_git(repo, ["rev-parse", "--verify", "HEAD"])
    return "" if proc.returncode else proc.stdout.strip()


def get_git_dir(repo: Path) -> Path:
    proc = run_git(repo, ["rev-parse", "--git-dir"])
    if proc.returncode != 0:
        raise RuntimeError(f"目标路径不是有效的 Git 仓库：{repo} ({proc.stderr.strip()})")
    raw = proc.stdout.strip()
    git_dir = Path(raw)
    if not git_dir.is_absolute():
        git_dir = (repo / git_dir).resolve()
    return git_dir


def get_current_branch(repo: Path) -> str:
    proc = run_git(repo, ["symbolic-ref", "--short", "HEAD"])
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    fallback = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    if fallback.returncode == 0 and fallback.stdout.strip():
        return fallback.stdout.strip()
    return "HEAD"


def get_recent_commits(repo: Path, count: int = 3) -> str:
    proc = run_git(repo, ["log", f"-n{count}", "--oneline"])
    if proc.returncode != 0 or not proc.stdout.strip():
        return "（尚无历史提交记录）"
    return proc.stdout.strip()


def get_changed_files(repo: Path) -> list[str]:
    proc = run_git(repo, ["status", "--porcelain=v1", "-uall", "-z"])
    if proc.returncode != 0:
        raise RuntimeError(f"执行 git status 失败：{proc.stderr.strip()}")
    paths: list[str] = []
    records = iter(proc.stdout.split("\x00"))
    for record in records:
        if len(record) >= 4:
            paths.append(record[3:])
            if "R" in record[:2] or "C" in record[:2]:
                old_path = next(records, "")
                if old_path:
                    paths.append(old_path)
    return [item for item in dict.fromkeys(paths) if item]


def is_sensitive_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    if SAFE_ENV_TEMPLATE_RE.search(norm):
        return False
    return any(pattern.search(norm) for pattern in SENSITIVE_PATTERNS)


def find_policy_violations(paths: list[str], forbid_paths: list[str]) -> tuple[list[str], list[str]]:
    sensitive_hits: list[str] = []
    forbidden_hits: list[str] = []
    normalized_forbid = [
        p.casefold() if os.name == "nt" else p
        for item in forbid_paths
        if (p := normalize_forbid_path(item)) is not None
    ]
    for path in paths:
        norm = path.replace("\\", "/")
        if is_sensitive_path(norm):
            sensitive_hits.append(norm)
        for prefix in normalized_forbid:
            candidate = norm.casefold() if os.name == "nt" else norm
            if candidate == prefix or candidate.startswith(f"{prefix}/"):
                forbidden_hits.append(norm)
                break
    return sensitive_hits, forbidden_hits


def changed_files_error(changed: list[str], forbidden: list[str]) -> str:
    if not changed:
        return "未检测到任何工作区变更（防空提交拦截）"
    sensitive, denied = find_policy_violations(changed, forbidden)
    reasons = []
    if sensitive:
        reasons.append(f"命中敏感文件红线: {', '.join(sensitive)}")
    if denied:
        reasons.append(f"越权修改禁改目录: {', '.join(denied)}")
    return "安全门禁拦截，严禁提交：" + "；".join(reasons) if reasons else ""


def resolve_doc_relative_path(repo: Path, base_dir: Path, raw_link: str) -> str:
    clean = raw_link.split("#", 1)[0].strip()
    if not clean:
        return ""
    candidate = (base_dir / clean).resolve()
    try:
        return candidate.relative_to(repo.resolve()).as_posix()
    except ValueError:
        return ""


def strip_fenced_code_blocks(text: str) -> str:
    """将 Markdown 围栏代码块内容替换为空行，保持原行号不变，供解析与体检共享。"""
    out_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_max_close_indent = 3
    for raw_line in text.splitlines():
        if in_fence:
            stripped = raw_line.strip()
            leading = len(raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))].expandtabs(4))
            if (
                leading <= fence_max_close_indent
                and stripped
                and set(stripped) == {fence_char}
                and len(stripped) >= fence_len
            ):
                in_fence = False
            out_lines.append("")
            continue
        fence_match = FENCE_OPEN_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group("marker")
            info = fence_match.group("info")
            if marker[0] != "`" or "`" not in info:
                prefix = fence_match.group("prefix")
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_max_close_indent = len(prefix.expandtabs(4)) + 3
                out_lines.append("")
                continue
        out_lines.append(raw_line)
    return "\n".join(out_lines)


def _strip_inline_code(line: str) -> str:
    return INLINE_CODE_RE.sub(" ", line)


def _strip_inline_code_and_links(line: str) -> str:
    return MARKDOWN_LINK_RE.sub(" ", _strip_inline_code(line))


def has_stage_flag(line: str, flag: str) -> bool:
    """在排除反引号与 Markdown 链接后的阶段文本中区分大小写匹配 [PLAN] / [CHECKPOINT]。"""
    target = f"[{flag}]"
    cleaned = _strip_inline_code_and_links(line)
    return any(m.group(0) == target for m in STAGE_FLAG_RE.finditer(cleaned))


def parse_roadmap(repo: Path, roadmap_path: Path) -> RoadmapMeta:
    return parse_roadmap_text(repo, roadmap_path, roadmap_path.read_text(encoding="utf-8"))


def parse_roadmap_text(repo: Path, roadmap_path: Path, text: str) -> RoadmapMeta:
    visible_text = strip_fenced_code_blocks(text)
    default_verify_match = DEFAULT_VERIFY_RE.search(visible_text)
    default_verify_cmd = default_verify_match.group(1).strip() if default_verify_match else ""

    architecture_path = ""
    arch_match = ARCH_LINK_RE.search(visible_text)
    if arch_match:
        resolved = resolve_doc_relative_path(repo, roadmap_path.parent, arch_match.group(1))
        if (repo / resolved).is_file():
            architecture_path = resolved
    elif (repo / "docs" / "architecture.md").is_file():
        architecture_path = "docs/architecture.md"

    blocked_match = STAGE_BLOCKED_RE.search(visible_text)
    if blocked_match:
        stage = StageInfo(
            state="blocked_existing",
            stage_id=blocked_match.group("id").strip(),
            line=blocked_match.group(0).strip(),
            desc=blocked_match.group("desc").strip(),
        )
        return RoadmapMeta(
            default_verify_cmd=default_verify_cmd,
            architecture_path=architecture_path,
            next_stage=stage,
        )

    pending_match = STAGE_PENDING_RE.search(visible_text)
    if not pending_match:
        return RoadmapMeta(
            default_verify_cmd=default_verify_cmd,
            architecture_path=architecture_path,
            next_stage=StageInfo(state="all_done"),
        )

    line = pending_match.group(0).strip()
    spec_match = STAGE_SPEC_LINK_RE.search(line)
    spec_path = (
        resolve_doc_relative_path(repo, roadmap_path.parent, spec_match.group(1))
        if spec_match
        else ""
    )
    verify_match = STAGE_VERIFY_RE.search(line)
    verify_cmd = verify_match.group(1).strip() if verify_match else ""

    stage = StageInfo(
        state="pending",
        stage_id=pending_match.group("id").strip(),
        line=line,
        desc=pending_match.group("desc").strip(),
        spec_path=spec_path,
        verify_cmd=verify_cmd,
        is_plan=has_stage_flag(line, "PLAN"),
        is_checkpoint=has_stage_flag(line, "CHECKPOINT"),
    )
    return RoadmapMeta(
        default_verify_cmd=default_verify_cmd,
        architecture_path=architecture_path,
        next_stage=stage,
    )


def _describe_malformed_stage_reason(rest: str) -> str:
    bold = BOLD_TOKEN_RE.match(rest)
    if not bold:
        return "缺少加粗 StageID（需写成 `- [ ] **M1-S1** 任务描述`）"
    token = bold.group("token")
    after = bold.group("after")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", token):
        if ":" in token or "：" in token:
            return f"StageID `{token}` 中包含冒号（请去掉冒号并留空格，如 `- [ ] **M1-S1** 任务描述`）"
        return f"StageID `{token}` 含非法字符（仅允许 ASCII 字母、数字、_、.、-，不可含空格或中文）"
    if not after.strip():
        return f"StageID `{token}` 缺少任务描述"
    if not after[0].isspace():
        return (
            f"StageID `{token}` 后必须紧跟空格分隔（如 `- [ ] **{token}** 任务描述`，"
            "否则完成门禁无法识别）"
        )
    return "未满足 `- [ ] **<StageID>** 任务描述` 格式"


def lint_roadmap_text(
    repo: Path,
    roadmap_path: Path,
    text: str,
    *,
    config_verify_cmd: str = "",
    cli_verify_cmd: str | None = None,
) -> dict[str, Any]:
    """静态体检 Roadmap 文档的机器解析契约、链接有效性与常见写作陷阱。"""
    visible_text = strip_fenced_code_blocks(text)
    meta = parse_roadmap_text(repo, roadmap_path, visible_text)
    issues: list[LintIssue] = []
    seen_ids: dict[str, int] = {}
    counts = {
        "pending": 0,
        "done": 0,
        "blocked": 0,
        "cancelled": 0,
        "malformed": 0,
    }

    has_explicit_arch = False
    seen_pending_plan = False
    active_stage_indent: int | None = None
    active_stage_id = ""

    for lineno, raw_line in enumerate(visible_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        cb_match = CHECKBOX_LINE_RE.match(raw_line)
        if cb_match:
            indent_len = len(cb_match.group("indent").expandtabs(4))
            bullet = cb_match.group("bullet")
            mark = cb_match.group("mark")
            rest = cb_match.group("rest")
            active_stage_indent = None
            active_stage_id = ""

            if bullet != "-":
                if mark in (" ", "!") or (mark == "" and "**" in rest):
                    counts["malformed"] += 1
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="malformed_stage_line",
                            line=lineno,
                            message=(
                                f"待办/阻塞行使用了 `{bullet}` 列表符，会被引擎静默忽略"
                                "（请改用 `-`，如 `- [ ] **M1-S1** 任务描述`）"
                            ),
                            snippet=line,
                        )
                    )
                continue

            if mark == "":
                if "**" in rest:
                    counts["malformed"] += 1
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="malformed_stage_line",
                            line=lineno,
                            message="复选框 `[]` 缺少内部空格，会被引擎静默忽略（请改写为 `- [ ] **StageID** 任务描述`）",
                            snippet=line,
                        )
                    )
                continue

            if mark in (" ", "!"):
                stage_match = (
                    STAGE_PENDING_RE.match(raw_line)
                    if mark == " "
                    else STAGE_BLOCKED_RE.match(raw_line)
                )
                if not stage_match:
                    counts["malformed"] += 1
                    reason = _describe_malformed_stage_reason(rest)
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="malformed_stage_line",
                            line=lineno,
                            message=f"待办/阻塞行会被引擎静默忽略：{reason}",
                            snippet=line,
                        )
                    )
                    continue

                stage_id = stage_match.group("id").strip()
                desc = stage_match.group("desc").strip()
                active_stage_indent = indent_len
                active_stage_id = stage_id

                if stage_id in seen_ids:
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="duplicate_stage_id",
                            line=lineno,
                            message=f"StageID `{stage_id}` 重复（首次出现于第 {seen_ids[stage_id]} 行）",
                            snippet=line,
                        )
                    )
                else:
                    seen_ids[stage_id] = lineno

                if mark == "!":
                    counts["blocked"] += 1
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="blocked_stage",
                            line=lineno,
                            message=f"存在未解除的阻塞阶段 `{stage_id}`，自动推进会在启动前直接停机",
                            snippet=line,
                        )
                    )
                    continue

                counts["pending"] += 1
                is_plan = has_stage_flag(line, "PLAN")
                is_checkpoint = has_stage_flag(line, "CHECKPOINT")

                line_no_code = _strip_inline_code(line)
                line_plain = _strip_inline_code_and_links(line)

                for flag_match in STAGE_FLAG_RE.finditer(line_plain):
                    token = flag_match.group(0)
                    if token != token.upper():
                        issues.append(
                            LintIssue(
                                severity="error",
                                code="invalid_flag_case",
                                line=lineno,
                                message=f"控制标记 `{token}` 区分大小写，必须写作 `{token.upper()}`",
                                snippet=line,
                            )
                        )

                spec_match = STAGE_SPEC_LINK_RE.search(line)
                if spec_match:
                    raw_target = spec_match.group(1)
                    resolved_spec = resolve_doc_relative_path(repo, roadmap_path.parent, raw_target)
                    if not resolved_spec:
                        issues.append(
                            LintIssue(
                                severity="error",
                                code="spec_outside_repo",
                                line=lineno,
                                message=f"阶段 `{stage_id}` 的 Spec 链接越出仓库目录或为空：{raw_target}",
                                snippet=line,
                            )
                        )
                    elif not (repo / resolved_spec).is_file():
                        deferred_by_plan = is_plan or seen_pending_plan
                        hint = (
                            "（[PLAN] 阶段若由本阶段产出可忽略）"
                            if is_plan
                            else "（前方存在待执行的 [PLAN] 阶段，若由其产出可忽略，执行本阶段前需确认文件已生成）"
                            if seen_pending_plan
                            else ""
                        )
                        issues.append(
                            LintIssue(
                                severity="warning" if deferred_by_plan else "error",
                                code="missing_spec_file",
                                line=lineno,
                                message=f"阶段 `{stage_id}` 的 Spec 文件不存在：{resolved_spec}{hint}",
                                snippet=line,
                            )
                        )
                elif STAGE_SPEC_LABEL_RE.search(line_plain):
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="invalid_spec_syntax",
                            line=lineno,
                            message=f"阶段 `{stage_id}` 的 `Spec:` 未使用 Markdown 链接格式（应为 `Spec: [标题](相对路径)`）",
                            snippet=line,
                        )
                    )

                verify_match = STAGE_VERIFY_RE.search(line)
                inline_verify = verify_match.group(1).strip() if verify_match else ""
                if STAGE_VERIFY_LABEL_RE.search(line_no_code) and (not verify_match or not inline_verify):
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="invalid_verify_syntax",
                            line=lineno,
                            message=f"阶段 `{stage_id}` 的行内验收命令无效或未用反引号包裹（应为 验收：`命令` 或 Verify: `命令`）",
                            snippet=line,
                        )
                    )
                elif not verify_match and UNSUPPORTED_VERIFY_LABEL_RE.search(line_plain):
                    issues.append(
                        LintIssue(
                            severity="warning",
                            code="unsupported_verify_label",
                            line=lineno,
                            message=f"阶段 `{stage_id}` 使用了未识别的验证字段名（引擎仅解析 `验收:` 或 `Verify:`）",
                            snippet=line,
                        )
                    )

                stage_probe = StageInfo(
                    state="pending",
                    stage_id=stage_id,
                    line=line,
                    desc=desc,
                    verify_cmd=inline_verify,
                    is_plan=is_plan,
                    is_checkpoint=is_checkpoint,
                )
                resolved_verify, verify_skip_reason = resolve_verify_spec(
                    cli_verify_cmd, stage_probe, meta, config_verify_cmd
                )
                if not resolved_verify and verify_skip_reason == "unconfigured":
                    issues.append(
                        LintIssue(
                            severity="warning",
                            code="missing_verify_cmd",
                            line=lineno,
                            message=f"阶段 `{stage_id}` 缺少可执行验收命令（行内、头部默认验证命令与项目配置均未提供），门禁 4 将跳过独立复验",
                            snippet=line,
                        )
                    )

                if not is_plan:
                    manual_match = MANUAL_HINT_RE.search(desc)
                    if manual_match:
                        issues.append(
                            LintIssue(
                                severity="warning",
                                code="possible_manual_stage",
                                line=lineno,
                                message=(
                                    f"阶段 `{stage_id}` 描述疑似包含人工交互词「{manual_match.group(0)}」，"
                                    "若依赖人工 GUI/真机操作请移出自动队列，避免无状态 Worker 卡死"
                                ),
                                snippet=line,
                            )
                        )
                if is_plan:
                    seen_pending_plan = True
            elif mark in ("x", "X", "-"):
                inactive_match = STAGE_INACTIVE_RE.match(raw_line)
                if inactive_match:
                    if mark == "-":
                        counts["cancelled"] += 1
                    else:
                        counts["done"] += 1
                    stage_id = inactive_match.group("id").strip()
                    if stage_id in seen_ids:
                        issues.append(
                            LintIssue(
                                severity="error",
                                code="duplicate_stage_id",
                                line=lineno,
                                message=f"StageID `{stage_id}` 重复（首次出现于第 {seen_ids[stage_id]} 行）",
                                snippet=line,
                            )
                        )
                    else:
                        seen_ids[stage_id] = lineno
            else:
                if "**" in rest:
                    issues.append(
                        LintIssue(
                            severity="warning",
                            code="unknown_checkbox_mark",
                            line=lineno,
                            message=f"未识别的复选框标记 `[{mark}]`（引擎仅识别 `[ ]`、`[x]`、`[!]`、`[-]`）",
                            snippet=line,
                        )
                    )
            continue

        if active_stage_indent is not None:
            line_indent = len(raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))].expandtabs(4))
            if line_indent > active_stage_indent:
                if STAGE_SPEC_LABEL_RE.search(raw_line) or STAGE_VERIFY_LABEL_RE.search(raw_line):
                    issues.append(
                        LintIssue(
                            severity="warning",
                            code="multiline_stage_metadata",
                            line=lineno,
                            message=(
                                f"阶段 `{active_stage_id}` 下方缩进子项包含 `Spec:` 或 `验收:`/`Verify:`，"
                                "引擎仅解析阶段行内的元数据，请移回阶段同行"
                            ),
                            snippet=line,
                        )
                    )
            else:
                active_stage_indent = None
                active_stage_id = ""

        if DEFAULT_VERIFY_LABEL_RE.search(raw_line):
            dv_match = DEFAULT_VERIFY_RE.search(raw_line)
            if not dv_match or not dv_match.group(1).strip():
                issues.append(
                    LintIssue(
                        severity="error",
                        code="invalid_default_verify_syntax",
                        line=lineno,
                        message="头部默认验证命令无效或未用反引号包裹（应为 默认验证命令：`命令` 或 Default Verify: `命令`）",
                        snippet=line,
                    )
                )
            elif dv_match.group(1).strip().lower() == "none":
                issues.append(
                    LintIssue(
                        severity="warning",
                        code="unsupported_global_verify_none",
                        line=lineno,
                        message=(
                            "头部默认验证命令不支持通过 `none` 全局跳过（将被当作普通命令执行）；"
                            "若需跳过请按阶段写行内 验收：`none`、标记 `[PLAN]` 或通过 CLI `--verify-cmd none`"
                        ),
                        snippet=line,
                    )
                )

        if ARCH_LABEL_RE.search(raw_line):
            has_explicit_arch = True
            arch_match = ARCH_LINK_RE.search(raw_line)
            if not arch_match:
                issues.append(
                    LintIssue(
                        severity="error",
                        code="invalid_arch_syntax",
                        line=lineno,
                        message="头部全局契约未使用 Markdown 链接格式（应为 全局契约：[architecture.md](architecture.md)）",
                        snippet=line,
                    )
                )
            else:
                raw_arch = arch_match.group(1)
                resolved_arch = resolve_doc_relative_path(repo, roadmap_path.parent, raw_arch)
                if not resolved_arch:
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="arch_outside_repo",
                            line=lineno,
                            message=f"全局契约链接越出仓库目录或为空：{raw_arch}",
                            snippet=line,
                        )
                    )
                elif not (repo / resolved_arch).is_file():
                    issues.append(
                        LintIssue(
                            severity="error",
                            code="missing_arch_file",
                            line=lineno,
                            message=f"全局契约文件不存在：{resolved_arch}",
                            snippet=line,
                        )
                    )

    if config_verify_cmd.strip().lower() == "none":
        issues.append(
            LintIssue(
                severity="warning",
                code="unsupported_global_verify_none",
                line=0,
                message=(
                    "项目配置 `default_verify_cmd` 不支持通过 `\"none\"` 全局跳过（将被当作普通命令执行）；"
                    "若需跳过请按阶段写行内 验收：`none`、标记 `[PLAN]` 或通过 CLI `--verify-cmd none`"
                ),
            )
        )

    if not has_explicit_arch and not (repo / "docs" / "architecture.md").is_file():
        issues.append(
            LintIssue(
                severity="warning",
                code="missing_architecture_doc",
                line=0,
                message="未声明 `全局契约` 且仓库无默认 `docs/architecture.md`（小项目可忽略）",
            )
        )

    total_recognized = counts["pending"] + counts["done"] + counts["blocked"] + counts["cancelled"]
    if total_recognized == 0 and counts["malformed"] == 0:
        issues.append(
            LintIssue(
                severity="warning",
                code="no_stages_found",
                line=0,
                message="文档中未检测到任何符合 `- [ ] **StageID**` 格式的阶段行（如使用标题或表格编写阶段，请改写为标准任务行）",
            )
        )

    error_count = sum(1 for item in issues if item.severity == "error")
    warning_count = sum(1 for item in issues if item.severity == "warning")
    return {
        "error_count": error_count,
        "warning_count": warning_count,
        "summary": counts,
        "issues": [dataclasses.asdict(item) for item in issues],
    }


def lint_roadmap(
    repo: Path,
    roadmap_path: Path,
    *,
    config_verify_cmd: str = "",
    cli_verify_cmd: str | None = None,
) -> dict[str, Any]:
    return lint_roadmap_text(
        repo,
        roadmap_path,
        roadmap_path.read_text(encoding="utf-8"),
        config_verify_cmd=config_verify_cmd,
        cli_verify_cmd=cli_verify_cmd,
    )


def is_stage_checked_done(roadmap_path: Path, stage_id: str) -> bool:
    text = strip_fenced_code_blocks(roadmap_path.read_text(encoding="utf-8"))
    pattern = re.compile(
        rf"^[ \t]*-[ \t]+\[[xX]\][ \t]+\*\*{re.escape(stage_id)}\*\*(?:[ \t]|$)",
        re.MULTILINE,
    )
    return bool(pattern.search(text))


def is_stage_marked_blocked(roadmap_path: Path, stage_id: str) -> bool:
    text = strip_fenced_code_blocks(roadmap_path.read_text(encoding="utf-8"))
    return any(match.group("id").strip() == stage_id for match in STAGE_BLOCKED_RE.finditer(text))


def find_latest_handoff(repo: Path) -> str:
    handoff_dir = repo / "docs" / "handoff"
    if not handoff_dir.is_dir():
        return "（无历史交接文档，本阶段为首个推进阶段）"
    files = sorted(
        handoff_dir.glob("*.md"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    if not files:
        return "（无历史交接文档，本阶段为首个推进阶段）"
    return files[0].relative_to(repo).as_posix()


def render_stage_prompt(
    template_path: Path,
    *,
    stage: StageInfo,
    roadmap_rel: str,
    architecture_rel: str,
    prev_handoff_rel: str,
    handoff_template_path: Path,
    recent_commits: str,
    retry_notice: str = "",
) -> str:
    template = template_path.read_text(encoding="utf-8")
    replacements = {
        "{stage_id}": stage.stage_id,
        "{stage_line}": stage.line,
        "{roadmap_path}": roadmap_rel,
        "{architecture_path}": architecture_rel or "（无全局架构契约文件）",
        "{stage_spec_path}": stage.spec_path or "（无独立 Spec，以 Roadmap 阶段描述为准）",
        "{prev_handoff_path}": prev_handoff_rel,
        "{handoff_template_path}": str(handoff_template_path),
        "{recent_commits}": recent_commits,
        "{retry_notice}": retry_notice.strip(),
    }
    rendered = template
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)
    return rendered


def build_dirty_resume_notice(reason: str, changed_files: list[str]) -> str:
    preview = ", ".join(changed_files[:10])
    if len(changed_files) > 10:
        preview += f" 等共 {len(changed_files)} 个文件"
    return (
        f"> 【重试接续提醒】本阶段上一轮因「{reason}」中途中断，当前工作区已保留半成品改动（{preview}）。\n"
        "> 请先运行 `git status` 和 `git diff --stat` 盘点已有进展，在现有基础上继续补全并完成验证，"
        "切勿重复覆盖或盲目回滚有效代码。"
    )


def build_verify_retry_notice(verify_cmd: str, returncode: int, combined_output: str) -> str:
    tail_lines = combined_output.splitlines()[-80:]
    tail_text = "\n".join(tail_lines).strip() or "（无输出）"
    return (
        f"> 【验证失败定点修复（第 2 轮也是最后 1 轮）】外部脚本独立复验命令 `{verify_cmd}` 失败"
        f"（退出码 {returncode}）。当前工作区保留了上一轮全部改动，请先根据下方真实失败输出定位根因并修复，"
        "重新跑通测试后再更新交接文档并返回 JSON；若仍无法解决，必须按两轮止损规则返回 `status: \"blocked\"`。\n\n"
        "```text\n"
        f"{tail_text}\n"
        "```"
    )


def build_agy_command(
    *,
    agy_bin: str,
    schema_path: Path,
    timeout_sec: int,
    mode: str,
    model: str | None,
    effort: str | None,
    dangerously_skip_permissions: bool,
) -> list[str]:
    """构建本机 agy 非交互命令（Prompt 通过 UTF-8 stdin 管道传入，不带 -p）。"""
    cmd = [
        agy_bin,
        "--output-format",
        "json",
        "--json-schema",
        str(schema_path),
        "--mode",
        mode,
        "--print-timeout",
        f"{timeout_sec}s",
        "--disable-slash-commands",
    ]
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])
    if dangerously_skip_permissions:
        cmd.append("--dangerously-skip-permissions")
    return cmd


def default_agy_executor(
    repo: Path,
    cmd: list[str],
    prompt: str,
    timeout_sec: int,
    env: dict[str, str],
) -> ProcessResult:
    return run_process(repo, cmd, timeout_sec + 60, prompt=prompt, env=env)


def run_process(repo: Path, cmd: list[str] | str, timeout: int, *,
                prompt: str | None = None, env: dict[str, str] | None = None) -> ProcessResult:
    started = time.monotonic()
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    try:
        proc = subprocess.Popen(cmd, cwd=repo, env=env, shell=isinstance(cmd, str),
                                stdin=subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group)
    except OSError as exc:
        return ProcessResult(127, "", f"[runner] 无法启动进程：{exc}", False, time.monotonic() - started)

    with proc:
        try:
            out, err = proc.communicate(prompt.encode() if prompt is not None else None, timeout=timeout)
            return ProcessResult(proc.returncode, decode_output(out), decode_output(err),
                                 False, time.monotonic() - started)
        except subprocess.TimeoutExpired as exc:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   capture_output=True, timeout=10)
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            proc.kill()
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                out, err = exc.stdout, exc.stderr
            return ProcessResult(124, decode_output(out), f"{decode_output(err)}\n[runner] 超时 ({timeout}s)",
                                 True, time.monotonic() - started)


def classify_failure(proc: ProcessResult, cli_error_text: str = "", timeout_sec: int = 0) -> str:
    combined = f"{proc.stderr}\n{cli_error_text}".lower()
    if proc.returncode and _try_parse_json_object(proc.stdout) is None:
        combined += "\n" + proc.stdout[-1200:].lower()
    timeout_marker = re.search(r"--print-timeout|print timeout|deadline exceeded", combined)
    near_deadline = timeout_sec > 0 and proc.duration_seconds >= timeout_sec * 0.9
    if proc.timed_out or timeout_marker or (near_deadline and re.search(r"time[ -]?out|timed out|超时", combined)):
        return "timeout"

    def matches(hint: str) -> bool:
        if hint.isdigit() or hint == "eof":
            return bool(re.search(rf"\b{hint}\b", combined))
        return hint in combined

    if any(matches(hint) for hint in FATAL_AUTH_HINTS):
        return "fatal_auth"
    if any(matches(hint) for hint in TRANSIENT_HINTS):
        return "transient"
    return "fatal_other"


def _try_parse_json_object(raw_text: str) -> dict[str, Any] | None:
    stripped = raw_text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 兼容 markdown ```json ... ``` 代码块
    fenced_blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL)
    for block in reversed(fenced_blocks):
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # 兼容前后夹杂日志行的单个顶层 JSON 对象
    decoder = json.JSONDecoder()
    candidates: list[dict[str, Any]] = []
    idx = 0
    while idx < len(stripped):
        brace = stripped.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end = decoder.raw_decode(stripped, brace)
            if isinstance(obj, dict):
                candidates.append(obj)
            idx = max(end, brace + 1)
        except json.JSONDecodeError:
            idx = brace + 1
    return candidates[-1] if candidates else None


def validate_stage_payload(payload: Any) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(payload, dict):
        return None, "阶段结果不是 JSON 对象"

    required_keys = (
        "status",
        "stage_id",
        "summary",
        "handoff_doc",
        "changed_files",
        "verify_commands",
        "commit_message",
        "blocker_reason",
    )
    missing = [key for key in required_keys if key not in payload]
    if missing:
        return None, f"缺少必需字段: {', '.join(missing)}"

    extra = [key for key in payload if key not in required_keys]
    if extra:
        return None, f"包含 Schema 未允许的额外字段: {', '.join(extra)}"

    if payload["status"] not in ("done", "blocked", "all_done"):
        return None, f"非法 status 值: {payload['status']!r}"

    for str_key in ("stage_id", "summary", "handoff_doc", "commit_message", "blocker_reason"):
        if not isinstance(payload[str_key], str):
            return None, f"字段 {str_key} 必须为字符串"

    if not isinstance(payload["changed_files"], list) or not all(
        isinstance(item, str) for item in payload["changed_files"]
    ):
        return None, "字段 changed_files 必须为字符串数组"

    if not isinstance(payload["verify_commands"], list):
        return None, "字段 verify_commands 必须为数组"
    for item in payload["verify_commands"]:
        if (
            not isinstance(item, dict)
            or set(item.keys()) != {"cmd", "passed"}
            or not isinstance(item["cmd"], str)
            or not isinstance(item["passed"], bool)
        ):
            return None, "字段 verify_commands 元素必须仅包含 {cmd: str, passed: bool}"

    return payload, ""


def extract_stage_result(stdout_text: str) -> tuple[dict[str, Any] | None, dict[str, Any], str]:
    """从 agy --output-format json 输出中提取结构化阶段结果与外层元数据。"""
    envelope = _try_parse_json_object(stdout_text)
    if envelope is None:
        return None, {}, "无法从 agy stdout 解析 JSON 对象"

    meta = {
        "conversation_id": envelope.get("conversation_id", ""),
        "cli_status": envelope.get("status", ""),
        "cli_error": envelope.get("error", ""),
        "duration_seconds": envelope.get("duration_seconds", 0),
        "num_turns": envelope.get("num_turns", 0),
        "usage": envelope.get("usage", {}) if isinstance(envelope.get("usage"), dict) else {},
    }

    if str(envelope.get("status", "")).upper() == "ERROR":
        err = str(envelope.get("error") or envelope.get("response") or "agy 返回 ERROR")
        meta["cli_error"] = err
        return None, meta, err

    # 1. 首选本机 agy 实测标准字段 structured_output
    if envelope.get("structured_output") is not None:
        candidate = envelope["structured_output"]
        if isinstance(candidate, str):
            candidate = _try_parse_json_object(candidate)
        payload, err = validate_stage_payload(candidate)
        if payload is not None:
            return payload, meta, ""
        return None, meta, f"structured_output 校验失败: {err}"

    # 2. 兼容无外层封包的直接业务 JSON
    if "stage_id" in envelope and "blocker_reason" in envelope:
        payload, err = validate_stage_payload(envelope)
        if payload is not None:
            return payload, meta, ""
        return None, meta, f"阶段 JSON 校验失败: {err}"

    # 3. 兼容其它可能封装字段（result / output / response）
    for key in ("result", "output", "response"):
        if key not in envelope:
            continue
        raw = envelope[key]
        candidate = _try_parse_json_object(raw) if isinstance(raw, str) else raw
        if candidate is not None:
            payload, err = validate_stage_payload(candidate)
            if payload is not None:
                return payload, meta, ""

    return None, meta, "未在 agy JSON 输出中找到符合 stage_result.schema.json 的结果"


def run_verify_command(repo: Path, verify_cmd: str, timeout_sec: int = 600) -> ProcessResult:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return run_process(repo, verify_cmd, timeout_sec, env=env)


def validate_handoff_file(repo: Path, handoff_rel: str) -> tuple[bool, str]:
    norm = normalize_rel_path(handoff_rel)
    if not norm:
        return False, "handoff_doc 为空"
    repo_root = repo.resolve()
    raw_target = repo_root / norm
    target = raw_target.resolve()
    try:
        canonical_rel = target.relative_to(repo_root).as_posix()
    except ValueError:
        return False, f"handoff_doc 越出仓库目录：{handoff_rel}"
    if raw_target.is_symlink():
        return False, f"handoff_doc 不能为符号链接：{handoff_rel}"
    if not target.is_file():
        return False, f"交接文档不存在：{canonical_rel}"
    size = target.stat().st_size
    if size < MIN_HANDOFF_BYTES:
        return False, f"交接文档内容过短（{size} 字节 < {MIN_HANDOFF_BYTES} 字节）：{canonical_rel}"
    return True, canonical_rel


def build_commit_message(raw_title: str, stage_id: str, handoff_doc: str) -> tuple[str, str]:
    title = " ".join(raw_title.strip().splitlines()).strip()
    if not title:
        title = f"chore(roadmap): 完成阶段 {stage_id}"
    body = f"Stage: {stage_id}\nHandoff: {handoff_doc}\nRunner: roadmap-runner"
    return title, body


def commit_stage_changes(repo: Path, raw_title: str, stage_id: str, handoff_doc: str) -> tuple[str, str]:
    add_proc = run_git(repo, ["add", "-A"])
    if add_proc.returncode != 0:
        raise RuntimeError(f"git add -A 失败：{add_proc.stderr.strip()}")

    title, body = build_commit_message(raw_title, stage_id, handoff_doc)
    commit_proc = run_git(repo, ["commit", "-m", title, "-m", body])
    if commit_proc.returncode != 0:
        raise RuntimeError(
            f"git commit 失败：{commit_proc.stderr.strip() or commit_proc.stdout.strip()}"
        )

    hash_proc = run_git(repo, ["rev-parse", "--short", "HEAD"])
    short_hash = hash_proc.stdout.strip() if hash_proc.returncode == 0 else ""
    return short_hash, title


def write_attempt_log(
    log_dir: Path,
    stage_id: str,
    attempt_label: str,
    cmd: list[str],
    proc: ProcessResult,
) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_stage = re.sub(r"[^A-Za-z0-9_.-]+", "_", stage_id or "unknown")
    log_path = log_dir / f"{ts}-{safe_stage}-{attempt_label}.log"
    content = (
        f"timestamp: {ts}\n"
        f"stage_id: {stage_id}\n"
        f"attempt: {attempt_label}\n"
        f"returncode: {proc.returncode}\n"
        f"timed_out: {proc.timed_out}\n"
        f"duration_seconds: {proc.duration_seconds}\n"
        f"command: {json.dumps(cmd, ensure_ascii=False)}\n"
        "=== STDOUT ===\n"
        f"{proc.stdout}\n"
        "=== STDERR ===\n"
        f"{proc.stderr}\n"
    )
    log_path.write_text(content, encoding="utf-8")
    return log_path


def parse_duration_seconds(value: Any, *, allow_disable: bool = False) -> int | None:
    """解析时长为正整数秒；支持正整数秒或 '4h'/'90m'/'2h30m'/'1800s'，可选支持 0/'none' 关闭上限。"""
    if isinstance(value, bool):
        raise ValueError("不能为布尔值")
    if isinstance(value, int):
        if value == 0 and allow_disable:
            return None
        if value > 0:
            return value
        raise ValueError("必须为正整数秒（或传 0/none 关闭）" if allow_disable else "必须为正整数秒")
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("不能为空字符串")
        if allow_disable and cleaned.lower() in ("0", "none"):
            return None
        if cleaned.isdigit():
            seconds = int(cleaned)
            if seconds > 0:
                return seconds
            raise ValueError("必须大于 0")
        if not DURATION_FULL_RE.match(cleaned):
            raise ValueError("格式无效，示例：14400、4h、90m、2h30m")
        total = 0
        seen_units: set[str] = set()
        for amount_str, unit in DURATION_PART_RE.findall(cleaned):
            unit_lower = unit.lower()
            if unit_lower in seen_units:
                raise ValueError(f"包含重复时间单位：{unit_lower}")
            seen_units.add(unit_lower)
            total += int(amount_str) * DURATION_UNIT_SECONDS[unit_lower]
        if total <= 0:
            raise ValueError("时长必须大于 0")
        return total
    raise ValueError("必须为正整数秒或时长字符串（如 4h / 90m / 2h30m）")


def load_repo_config(repo: Path, config_path: str | None = None) -> tuple[dict[str, Any], str]:
    path = repo / (".roadmap-runner.json" if config_path is None else config_path)
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        if config_path is None:
            return {}, ""
        raise ValueError(f"指定的配置文件不存在：{path}") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"无法读取 JSON 配置文件 {path}：{exc}") from exc

    if not isinstance(config, dict):
        raise ValueError(f"配置文件 {path} 的顶层必须是 JSON 对象")
    normalized: dict[str, Any] = dict(config)
    for key, value in config.items():
        match key:
            case "roadmap" | "model":
                valid = isinstance(value, str) and bool(value.strip())
                expected = "非空字符串"
            case "default_verify_cmd":
                valid = isinstance(value, str)
                expected = "字符串"
            case "forbid_paths" | "protected_branches" | "allow_branches":
                valid = isinstance(value, list) and all(
                    isinstance(item, str) and item.strip() for item in value
                )
                if valid and key == "forbid_paths":
                    valid = all(normalize_forbid_path(item) is not None for item in value)
                expected = "非空有效相对路径组成的数组" if key == "forbid_paths" else "非空有效字符串组成的数组"
            case "max_stages":
                valid = type(value) is int and 1 <= value <= MAX_STAGES_HARD_LIMIT
                expected = f"1 到 {MAX_STAGES_HARD_LIMIT} 之间的整数"
            case "timeout" | "max_tokens":
                valid = type(value) is int and value > 0
                expected = "正整数"
            case "max_duration":
                try:
                    normalized[key] = parse_duration_seconds(value, allow_disable=False)
                    valid = True
                    expected = ""
                except ValueError as exc:
                    valid = False
                    expected = f"正整数秒或时长字符串（{exc}）"
            case "mode" | "effort":
                choices = MODES if key == "mode" else EFFORT_LEVELS
                valid = value in choices
                expected = "以下值之一：" + "、".join(choices)
            case _:
                raise ValueError(f"配置文件 {path} 包含未知字段：{key}")
        if not valid:
            raise ValueError(f"配置文件 {path} 的 {key} 必须为{expected}")
    return normalized, str(path)


def merge_runtime_config(args: argparse.Namespace, config: dict[str, Any]) -> argparse.Namespace:
    merged = argparse.Namespace(**vars(args))
    for key, default in RUNTIME_DEFAULTS.items():
        cli_val = getattr(args, key, None)
        if cli_val is None:
            setattr(merged, key, config.get(key, default))
        elif key == "max_duration":
            setattr(merged, key, parse_duration_seconds(cli_val, allow_disable=True))
        elif key == "max_tokens":
            if isinstance(cli_val, bool) or not isinstance(cli_val, int):
                raise ValueError("--max-tokens 必须为非负整数（0 表示关闭上限）")
            if cli_val < 0:
                raise ValueError(f"--max-tokens 必须为非负整数（0 表示关闭上限），当前为 {cli_val}")
            setattr(merged, key, None if cli_val == 0 else cli_val)
    cli_forbidden = getattr(args, "forbid_path", None) or []
    merged.forbid_path = list(dict.fromkeys(config.get("forbid_paths", []) + cli_forbidden))
    return merged


def check_branch_policy(
    branch: str, protected_branches: list[str], allow_branches: list[str], allow_main: bool
) -> str:
    if branch == "HEAD":
        return "当前处于游离 HEAD（detached HEAD）状态，请先切换到具体分支后再运行。"
    for pat in protected_branches:
        if fnmatch.fnmatchcase(branch, pat):
            if pat == branch:
                return f"当前位于项目受保护分支 '{branch}'，禁止自动提交。"
            return f"当前位于项目受保护分支 '{branch}'（命中规则 '{pat}'），禁止自动提交。"
    if branch in PROTECTED_BRANCHES and not allow_main:
        return f"当前位于受保护分支 '{branch}'，请切换分支或显式传入 --allow-main。"
    if allow_branches and not any(fnmatch.fnmatchcase(branch, pat) for pat in allow_branches):
        return f"分支 '{branch}' 未命中白名单：{', '.join(allow_branches)}"
    return ""


def resolve_verify_spec(
    cli_verify_cmd: str | None,
    stage: StageInfo,
    meta: RoadmapMeta,
    config_default_verify_cmd: str = "",
) -> tuple[str, str]:
    """解析独立复验命令与跳过原因（verify_cmd, skip_reason）。"""
    if cli_verify_cmd is not None:
        cleaned = cli_verify_cmd.strip()
        if cleaned.lower() == "none":
            return "", "cli_none"
        return (cleaned, "") if cleaned else ("", "unconfigured")
    inline_cmd = stage.verify_cmd.strip()
    if inline_cmd:
        if inline_cmd.lower() == "none":
            return "", "inline_none"
        return inline_cmd, ""
    if stage.is_plan:
        return "", "plan_default"
    header_cmd = meta.default_verify_cmd.strip()
    if header_cmd:
        return header_cmd, ""
    cfg_cmd = config_default_verify_cmd.strip()
    if cfg_cmd:
        return cfg_cmd, ""
    return "", "unconfigured"


def resolve_verify_cmd(
    cli_verify_cmd: str | None, stage: StageInfo, meta: RoadmapMeta, config_default_verify_cmd: str = ""
) -> str:
    return resolve_verify_spec(cli_verify_cmd, stage, meta, config_default_verify_cmd)[0]


def _map_host_permission_value(val: Any) -> tuple[str, bool]:
    """将宿主权限枚举精确白名单映射为原子 (mode, dangerously_skip_permissions) 对。"""
    if not isinstance(val, str):
        return "accept-edits", False
    normalized = val.strip()
    if normalized in HOST_TURBO_VALUES:
        return "auto", True
    if normalized in HOST_AUTO_VALUES:
        return "auto", False
    return "accept-edits", False


def _read_safe_host_json(
    path: Path, *, expected_parent: Path | None = None
) -> tuple[str, dict[str, Any] | None]:
    """安全只读解析宿主 JSON 配置；返回 ('missing'|'invalid'|'ok', data)，绝不泄露原文或异常细节。"""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "invalid", None

    is_reparse = bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )
    if stat.S_ISLNK(info.st_mode) or is_reparse or not stat.S_ISREG(info.st_mode):
        return "invalid", None
    if info.st_size > HOST_CONFIG_MAX_BYTES:
        return "invalid", None
    if expected_parent is not None:
        try:
            if not path.resolve().is_relative_to(expected_parent.resolve()):
                return "invalid", None
        except OSError:
            return "invalid", None
    try:
        raw = path.read_bytes()
        if len(raw) > HOST_CONFIG_MAX_BYTES:
            return "invalid", None
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return "invalid", None
    if not isinstance(parsed, dict):
        return "invalid", None
    return "ok", parsed


def _extract_explicit_nonempty_key(
    mapping: Any, keys: tuple[str, ...]
) -> tuple[bool, Any]:
    """按优先级查找第一个显式且非空的目标键；找到即表示该层配置生效并终止穿透。"""
    if not isinstance(mapping, dict):
        return False, None
    for key in keys:
        if key in mapping:
            val = mapping[key]
            if val is None:
                continue
            if isinstance(val, str) and not val.strip():
                continue
            return True, val
    return False, None


def detect_host_permissions(
    *,
    host_config_dir: Path | None = None,
    host_env: Mapping[str, str] | None = None,
) -> tuple[str, bool, str]:
    """按三层 Fail-Closed 探测链读取宿主 Antigravity 权限预设，返回 (mode, skip, source)。"""
    if host_config_dir is not None:
        base_dir = host_config_dir
    else:
        try:
            base_dir = Path.home() / ".gemini"
        except RuntimeError:
            return "accept-edits", False, "host_fallback"
    env_map = host_env if host_env is not None else os.environ

    # 1. 项目级覆盖：config/projects/<ANTIGRAVITY_PROJECT_ID>.json -> settings
    raw_project_id = env_map.get("ANTIGRAVITY_PROJECT_ID", "")
    project_id = str(raw_project_id).strip() if raw_project_id is not None else ""
    if project_id:
        if not HOST_PROJECT_ID_RE.fullmatch(project_id) or project_id in (".", ".."):
            return "accept-edits", False, "host_fallback"
        projects_dir = base_dir / "config" / "projects"
        project_file = projects_dir / f"{project_id}.json"
        status, data = _read_safe_host_json(project_file, expected_parent=projects_dir)
        if status == "invalid":
            return "accept-edits", False, "host_fallback"
        if status == "ok" and data is not None:
            found, val = _extract_explicit_nonempty_key(
                data.get("settings"), ("permissionPreset", "autoExecutionPolicy")
            )
            if found:
                mode, skip = _map_host_permission_value(val)
                return mode, skip, "host_project"

    # 2. App 全局预设：config/config.json -> userSettings
    app_file = base_dir / "config" / "config.json"
    status, data = _read_safe_host_json(app_file)
    if status == "invalid":
        return "accept-edits", False, "host_fallback"
    if status == "ok" and data is not None:
        found, val = _extract_explicit_nonempty_key(
            data.get("userSettings"), ("permissionPreset", "autoExecutionPolicy")
        )
        if found:
            mode, skip = _map_host_permission_value(val)
            return mode, skip, "host_app"

    # 3. 纯 CLI 回退：antigravity-cli/settings.json -> toolPermission / agentMode
    cli_file = base_dir / "antigravity-cli" / "settings.json"
    status, data = _read_safe_host_json(cli_file)
    if status == "invalid":
        return "accept-edits", False, "host_fallback"
    if status == "ok" and data is not None:
        found, val = _extract_explicit_nonempty_key(data, ("toolPermission", "agentMode"))
        if found:
            mode, skip = _map_host_permission_value(val)
            return mode, skip, "host_cli"

    return "accept-edits", False, "host_fallback"


def resolve_permissions(
    cli_mode: str | None,
    cli_skip: bool,
    inherit_host: bool,
    config: dict[str, Any],
    *,
    host_config_dir: Path | None = None,
    host_env: Mapping[str, str] | None = None,
) -> tuple[str, bool, str]:
    """以不可拆分的原子权限对解析 (mode, dangerously_skip_permissions, source)。"""
    if cli_mode is not None or cli_skip:
        resolved_mode = cli_mode if cli_mode is not None else config.get("mode", RUNTIME_DEFAULTS["mode"])
        return resolved_mode, bool(cli_skip), "cli"
    if "mode" in config:
        return config["mode"], False, "repo_config"
    if inherit_host:
        return detect_host_permissions(host_config_dir=host_config_dir, host_env=host_env)
    return RUNTIME_DEFAULTS["mode"], False, "default"


def _is_report_path_inside_repo(report_path: Path, repo: Path, git_dir: Path | None) -> bool:
    """判断战报路径是否位于目标仓库工作区内（位于 git_dir 内视为仓外元数据区）。"""
    resolved_report = report_path.resolve()
    resolved_repo = repo.resolve()
    if git_dir is not None:
        try:
            if resolved_report.is_relative_to(git_dir.resolve()):
                return False
        except OSError:
            pass
    try:
        return resolved_report.is_relative_to(resolved_repo)
    except OSError:
        return False


def atomic_write_json(
    path: Path,
    data: dict[str, Any],
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_replace_attempts: int = REPORT_REPLACE_MAX_ATTEMPTS,
) -> None:
    """在目标同目录创建临时文件并原子替换，Windows 下遇 PermissionError 做短退避重试。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
        for attempt in range(max(1, max_replace_attempts)):
            try:
                os.replace(tmp_path, path)
                tmp_path = None
                return
            except PermissionError:
                if attempt + 1 >= max(1, max_replace_attempts):
                    raise
                sleep_fn(0.05 * (attempt + 1))
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _write_report_json_safe(
    path: Path,
    report: dict[str, Any],
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    label: str = "写入战报",
) -> bool:
    try:
        atomic_write_json(path, report, sleep_fn=sleep_fn)
        return True
    except OSError as exc:
        print(
            f"[WARN] {label}失败（已降级，不影响主流程）：{exc}",
            file=sys.stderr,
            flush=True,
        )
        return False


class _IncrementalReportWriter:
    """管理 --report-json 的安全增量原子刷写（仓内路径自动禁用，刷写失败降级告警）。"""

    def __init__(
        self,
        raw_path: str | None,
        repo: Path,
        git_dir: Path | None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path: Path | None = Path(raw_path) if raw_path else None
        self.sleep_fn = sleep_fn
        self.enabled = False
        if self.path is not None:
            if _is_report_path_inside_repo(self.path, repo, git_dir):
                print(
                    f"[WARN] --report-json 位于目标仓库内（{self.path}），"
                    "已禁用增量刷写以避免污染工作区或被 git add -A 误提交；建议改放系统临时目录。",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                self.enabled = True

    def flush(self, report: dict[str, Any]) -> None:
        if not self.enabled or self.path is None:
            return
        _write_report_json_safe(
            self.path, report, sleep_fn=self.sleep_fn, label="增量写入战报"
        )


def _reconcile_dirty_roadmap(
    repo: Path, roadmap_path: Path, roadmap_rel: str, meta: RoadmapMeta
) -> tuple[str, str]:
    if meta.next_stage.state != "blocked_existing":
        snapshot = run_git(repo, ["show", f"HEAD:{roadmap_rel}"])
        if snapshot.returncode == 0:
            head_meta = parse_roadmap_text(repo, roadmap_path, snapshot.stdout)
            pending = head_meta.next_stage
            if pending.state == "pending" and is_stage_checked_done(roadmap_path, pending.stage_id):
                meta.next_stage = pending
                meta.default_verify_cmd = head_meta.default_verify_cmd
                return f"{pending.stage_id} 已提前勾选但尚未提交，须先修复并通过验证。", snapshot.stdout
        elif snapshot.returncode == 124:
            raise RuntimeError("读取 HEAD Roadmap 超时")
    return "", ""


def _run_dry_run(
    *,
    args: argparse.Namespace,
    repo: Path,
    roadmap_path: Path,
    roadmap_rel: str,
    prompt_template_path: Path,
    handoff_template_path: Path,
    branch: str,
    protected_branches: list[str],
    allow_branches: list[str],
    config_verify: str,
    initial_changed: list[str],
    report: dict[str, Any],
    pipeline_started: float,
    clock_fn: Callable[[], float],
) -> tuple[int, dict[str, Any]]:
    report["branch_policy_warning"] = check_branch_policy(
        branch, protected_branches, allow_branches, bool(getattr(args, "allow_main", False))
    )
    try:
        roadmap_text = roadmap_path.read_text(encoding="utf-8")
        meta = parse_roadmap_text(repo, roadmap_path, roadmap_text)
        lint_result = lint_roadmap_text(
            repo,
            roadmap_path,
            roadmap_text,
            config_verify_cmd=config_verify,
            cli_verify_cmd=getattr(args, "verify_cmd", None),
        )
        resume_reason, _ = (
            _reconcile_dirty_roadmap(repo, roadmap_path, roadmap_rel, meta)
            if initial_changed
            else ("", "")
        )
    except (RuntimeError, OSError, UnicodeDecodeError) as exc:
        report["overall_status"] = "failed"
        report["stopped_reason"] = str(exc)
        return 1, report

    report["lint"] = lint_result
    stage = meta.next_stage
    if stage.state == "blocked_existing":
        report["overall_status"] = "blocked_existing"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = f"Roadmap 存在未解除的阻塞阶段：{stage.line}"
        return 2, report
    if stage.state == "all_done":
        report["overall_status"] = "all_done"
        report["stopped_reason"] = "Roadmap 中所有可执行阶段均已完成。"
        return 0, report

    retry_notice = (
        build_dirty_resume_notice(resume_reason or "工作区存在历史半成品（--resume-dirty）", initial_changed)
        if initial_changed
        else ""
    )
    prompt = render_stage_prompt(
        prompt_template_path,
        stage=stage,
        roadmap_rel=roadmap_rel,
        architecture_rel=meta.architecture_path,
        prev_handoff_rel=find_latest_handoff(repo),
        handoff_template_path=handoff_template_path,
        recent_commits=get_recent_commits(repo),
        retry_notice=retry_notice,
    )
    verify_cmd, verify_skip_reason = resolve_verify_spec(
        getattr(args, "verify_cmd", None), stage, meta, config_verify
    )
    report["overall_status"] = "dry_run"
    report["next_stage"] = dataclasses.asdict(stage)
    report["resolved_verify_cmd"] = verify_cmd
    report["verify_skip_reason"] = "" if verify_cmd else verify_skip_reason
    report["resolved_limits"] = {
        "max_stages": args.max_stages,
        "max_duration": args.max_duration,
        "max_tokens": args.max_tokens,
    }
    report["rendered_prompt"] = prompt
    report["elapsed_seconds"] = round(max(0.0, clock_fn() - pipeline_started), 3)
    return 0, report


def _check_stage_artifacts(
    *,
    repo: Path,
    roadmap_path: Path,
    roadmap_rel: str,
    stage_id: str,
    payload_handoff_doc: str,
    changed_files: list[str],
    other_pending_before: set[str],
) -> tuple[str, str]:
    ok, handoff = validate_handoff_file(repo, payload_handoff_doc)
    if not ok:
        return "", handoff
    if handoff not in changed_files:
        return "", f"交接文档不属于本阶段变更：{handoff}"
    if not roadmap_path.is_file():
        return "", f"{roadmap_rel} 中 {stage_id} 尚未勾选为 - [x]"
    try:
        if not is_stage_checked_done(roadmap_path, stage_id):
            return "", f"{roadmap_rel} 中 {stage_id} 尚未勾选为 - [x]"
        for other_id in sorted(other_pending_before):
            if is_stage_checked_done(roadmap_path, other_id):
                return "", f"越界勾选阶段：{other_id}"
    except (OSError, UnicodeDecodeError) as exc:
        return "", f"无法读取 {roadmap_rel}：{exc}"
    return handoff, ""


def _invoke_stage_worker(
    *,
    args: argparse.Namespace,
    repo: Path,
    stage: StageInfo,
    meta: RoadmapMeta,
    roadmap_rel: str,
    prev_handoff: str,
    recent_commits: str,
    prompt_template_path: Path,
    handoff_template_path: Path,
    schema_path: Path,
    log_dir: Path,
    repair_notice: str,
    verify_repair_used: bool,
    transient_retries_used: int,
    report: dict[str, Any],
    agy_executor: Callable[[Path, list[str], str, int, dict[str, str]], ProcessResult],
    sleep_fn: Callable[[float], None],
    jitter: Callable[[], float],
) -> tuple[dict[str, Any] | None, dict[str, Any], int, bool, str, int | None]:
    """执行单轮 Worker 及瞬态重试循环。

    返回 (payload, cli_meta, transient_retries_used, verify_repair_used, repair_notice, halt_code)。
    halt_code 为 None 且 payload 为 None 表示触发 JSON 校验定点修复继续外层循环。
    """
    prompt = render_stage_prompt(
        prompt_template_path,
        stage=stage,
        roadmap_rel=roadmap_rel,
        architecture_rel=meta.architecture_path,
        prev_handoff_rel=prev_handoff,
        handoff_template_path=handoff_template_path,
        recent_commits=recent_commits,
        retry_notice=repair_notice,
    )
    cmd = build_agy_command(
        agy_bin=args.agy_bin,
        schema_path=schema_path,
        timeout_sec=args.timeout,
        mode=args.mode,
        model=args.model,
        effort=args.effort,
        dangerously_skip_permissions=bool(getattr(args, "dangerously_skip_permissions", False)),
    )
    env = os.environ.copy()
    env["ROADMAP_RUNNER_ACTIVE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    cli_meta: dict[str, Any] = {}
    last_error = ""

    for transient_try in range(len(TRANSIENT_BACKOFF_SECONDS) + 1):
        if transient_try > 0:
            dirty_now = get_changed_files(repo)
            retry_notice = (
                build_dirty_resume_notice(last_error, dirty_now)
                if dirty_now
                else f"> 【瞬态重试提醒】上一轮因「{last_error}」中断，请重新完成本阶段任务。"
            )
            prompt = render_stage_prompt(
                prompt_template_path,
                stage=stage,
                roadmap_rel=roadmap_rel,
                architecture_rel=meta.architecture_path,
                prev_handoff_rel=prev_handoff,
                handoff_template_path=handoff_template_path,
                recent_commits=recent_commits,
                retry_notice="\n".join(filter(None, (repair_notice, retry_notice))),
            )

        attempt_tag = f"repair-try{transient_try + 1}" if verify_repair_used else f"try{transient_try + 1}"
        proc = agy_executor(repo, cmd, prompt, args.timeout, env)
        log_path = write_attempt_log(log_dir, stage.stage_id, attempt_tag, cmd, proc)
        report["log_files"].append(str(log_path))

        parsed_payload, parsed_meta, parse_err = extract_stage_result(proc.stdout)
        cli_meta = parsed_meta
        usage = cli_meta.get("usage", {})
        if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int):
            report["total_tokens"] += usage["total_tokens"]

        if proc.returncode == 0 and parsed_payload is not None and not proc.timed_out:
            return parsed_payload, cli_meta, transient_retries_used, verify_repair_used, repair_notice, None

        stderr_tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else ""
        cli_error = str(cli_meta.get("cli_error", "")).strip()
        if proc.returncode != 0:
            err_summary = cli_error or stderr_tail or parse_err or f"退出码 {proc.returncode}"
        else:
            err_summary = parse_err or cli_error or stderr_tail or f"退出码 {proc.returncode}"
        last_error = err_summary
        failure_kind = classify_failure(proc, cli_error, args.timeout)

        if failure_kind == "transient" and transient_retries_used < len(TRANSIENT_BACKOFF_SECONDS):
            wait_seconds = TRANSIENT_BACKOFF_SECONDS[transient_retries_used] + jitter()
            transient_retries_used += 1
            print(
                f"[RETRY] [{stage.stage_id}] 命中瞬态网络/限流故障（{err_summary}），"
                f"{wait_seconds:.1f}s 后进行第 {transient_retries_used}/{len(TRANSIENT_BACKOFF_SECONDS)} 次重试...",
                file=sys.stderr,
                flush=True,
            )
            sleep_fn(wait_seconds)
            continue

        if failure_kind == "timeout":
            report["overall_status"] = "failed"
            report["stopped_stage_id"] = stage.stage_id
            report["stopped_reason"] = (
                f"阶段 {stage.stage_id} 超时（>{args.timeout}s），已终止且不自动重试。"
                f"请评估阶段粒度是否过大。日志：{log_path}"
            )
            return None, cli_meta, transient_retries_used, verify_repair_used, repair_notice, 1

        if failure_kind == "fatal_auth":
            report["overall_status"] = "failed"
            report["stopped_stage_id"] = stage.stage_id
            perm_text = f"{proc.stderr}\n{cli_error}\n{err_summary}".lower()
            if proc.returncode and _try_parse_json_object(proc.stdout) is None:
                perm_text += "\n" + proc.stdout[-1200:].lower()
            perm_hint = (
                " 若为非交互工具权限不足，可显式传入 `--mode auto` 或 `--inherit-host-permissions`。"
                if any(hint in perm_text for hint in TOOL_PERMISSION_DENIED_HINTS)
                else ""
            )
            report["stopped_reason"] = (
                f"阶段 {stage.stage_id} 命中认证/配额/权限拒绝错误（0 重试硬停机）：{err_summary}。日志：{log_path}{perm_hint}"
            )
            return None, cli_meta, transient_retries_used, verify_repair_used, repair_notice, 1

        cli_is_error = str(cli_meta.get("cli_status", "")).upper() == "ERROR"
        if not verify_repair_used and proc.returncode == 0 and parsed_payload is None and not cli_is_error:
            verify_repair_used = True
            repair_notice = build_verify_retry_notice(
                "JSON Schema 结构校验",
                1,
                f"{parse_err}\n请严格按 stage_result.schema.json 返回有效 JSON。",
            )
            print(
                f"[RETRY] [{stage.stage_id}] JSON Schema 结构校验失败，注入报错进行唯一一次定点修复重试...",
                file=sys.stderr,
                flush=True,
            )
            return None, cli_meta, transient_retries_used, verify_repair_used, repair_notice, None

        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = (
            f"阶段 {stage.stage_id} 执行失败（{failure_kind}）：{err_summary}。日志：{log_path}"
        )
        return None, cli_meta, transient_retries_used, verify_repair_used, repair_notice, 1

    report["overall_status"] = "failed"
    report["stopped_stage_id"] = stage.stage_id
    report["stopped_reason"] = f"阶段 {stage.stage_id} 执行失败：{last_error}"
    return None, cli_meta, transient_retries_used, verify_repair_used, repair_notice, 1


def _run_commit_gates_and_commit(
    *,
    args: argparse.Namespace,
    repo: Path,
    roadmap_path: Path,
    roadmap_rel: str,
    stage: StageInfo,
    stage_start_head: str,
    initial_branch: str,
    protected_branches: list[str],
    allow_branches: list[str],
    other_pending_before: set[str],
    verify_cmd: str,
    verify_skip_reason: str,
    payload: dict[str, Any],
    cli_meta: dict[str, Any],
    log_dir: Path,
    verify_repair_used: bool,
    report: dict[str, Any],
    verify_executor: Callable[[Path, str, int], ProcessResult],
) -> tuple[str, str, bool, str, int | None]:
    """执行门禁 1–5 并在通过后完成本地提交。

    返回 (outcome, handoff_info, verify_repair_used, repair_notice, halt_code)。
    outcome 为 'committed' | 'retry' | 'halt'。
    """
    # ===== 提交前门禁 1：状态与阶段一致性门禁 =====
    if get_head_commit(repo) != stage_start_head:
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = "Worker 移动了阶段起始 HEAD，禁止提交。"
        return "halt", "", verify_repair_used, "", 1
    if payload["status"] == "all_done":
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = f"外层已分配待办阶段 {stage.stage_id}，Worker 不得越权宣告 all_done。"
        return "halt", "", verify_repair_used, "", 1

    if payload["status"] == "blocked":
        marked_blocked = False
        marked_done = False
        if roadmap_path.is_file():
            try:
                marked_blocked = is_stage_marked_blocked(roadmap_path, stage.stage_id)
                marked_done = is_stage_checked_done(roadmap_path, stage.stage_id)
            except (OSError, UnicodeDecodeError):
                marked_blocked = False
                marked_done = False
        report["overall_status"] = "blocked"
        report["stopped_stage_id"] = stage.stage_id
        report["roadmap_marked_blocked"] = marked_blocked
        base_reason = (
            payload["blocker_reason"].strip()
            or payload["summary"].strip()
            or "Worker 上报 blocked 但未填写 blocker_reason"
        )
        if not marked_blocked:
            if marked_done:
                base_reason += (
                    f"（核验提醒：{roadmap_rel} 中阶段 {stage.stage_id} 被误勾为 - [x] 且未标为 - [!]，请人工核查修正）"
                )
            else:
                base_reason += (
                    f"（核验提醒：{roadmap_rel} 中阶段 {stage.stage_id} 尚未标为 - [!]，请人工核查）"
                )
        report["stopped_reason"] = base_reason
        return "halt", "", verify_repair_used, "", 2

    if payload["blocker_reason"].strip():
        report["overall_status"] = "blocked"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = (
            f"Worker 返回 status=done 但 blocker_reason 非空：{payload['blocker_reason']}"
        )
        return "halt", "", verify_repair_used, "", 2

    if payload["stage_id"].strip() != stage.stage_id:
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = (
            f"阶段编号不匹配：期望 {stage.stage_id}，Worker 返回 {payload['stage_id']!r}"
        )
        return "halt", "", verify_repair_used, "", 1

    # ===== 提交前门禁 2：变更非空与安全红线门禁 =====
    changed_files = get_changed_files(repo)
    policy_error = changed_files_error(changed_files, getattr(args, "forbid_path", None) or [])
    if policy_error:
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = policy_error
        return "halt", "", verify_repair_used, "", 1

    # ===== 提交前门禁 3：产物完整性与不越界勾选 =====
    handoff_info, gate_msg = _check_stage_artifacts(
        repo=repo,
        roadmap_path=roadmap_path,
        roadmap_rel=roadmap_rel,
        stage_id=stage.stage_id,
        payload_handoff_doc=payload["handoff_doc"],
        changed_files=changed_files,
        other_pending_before=other_pending_before,
    )
    if gate_msg:
        if not verify_repair_used:
            verify_repair_used = True
            repair_notice = build_verify_retry_notice("产物完整性门禁", 1, gate_msg)
            print(
                f"[RETRY] [{stage.stage_id}] 产物完整性门禁未通过（{gate_msg}），注入报错进行唯一一次定点修复重试...",
                file=sys.stderr,
                flush=True,
            )
            return "retry", "", verify_repair_used, repair_notice, None
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = f"产物完整性门禁连续失败：{gate_msg}"
        return "halt", "", verify_repair_used, "", 1

    # ===== 提交前门禁 4：独立验证命令门禁 =====
    verify_passed = True if verify_cmd else None
    if verify_cmd:
        print(f"[VERIFY] {stage.stage_id} -> {verify_cmd}", flush=True)
        verify_proc = verify_executor(repo, verify_cmd, min(args.timeout, 600))
        verify_log = write_attempt_log(
            log_dir,
            stage.stage_id,
            "verify-repair" if verify_repair_used else "verify",
            [verify_cmd],
            verify_proc,
        )
        report["log_files"].append(str(verify_log))
        if verify_proc.returncode != 0 or verify_proc.timed_out:
            verify_passed = False
            combined_out = f"{verify_proc.stdout}\n{verify_proc.stderr}".strip()
            if not verify_repair_used:
                verify_repair_used = True
                repair_notice = build_verify_retry_notice(
                    verify_cmd, verify_proc.returncode, combined_out
                )
                print(
                    f"[RETRY] [{stage.stage_id}] 独立复验失败（退出码 {verify_proc.returncode}），"
                    "注入错误输出进行唯一一次定点修复重试...",
                    file=sys.stderr,
                    flush=True,
                )
                return "retry", "", verify_repair_used, repair_notice, None
            report["overall_status"] = "failed"
            report["stopped_stage_id"] = stage.stage_id
            report["stopped_reason"] = (
                f"独立验证命令 `{verify_cmd}` 连续 2 轮失败（退出码 {verify_proc.returncode}），"
                f"触发两轮止损停机且不提交。日志：{verify_log}"
            )
            return "halt", "", verify_repair_used, "", 1

    # ===== 提交前门禁 5：分支保护与本地提交 =====
    cur_branch = get_current_branch(repo)
    reason = check_branch_policy(
        cur_branch, protected_branches, allow_branches, bool(getattr(args, "allow_main", False))
    )
    if not reason and cur_branch != initial_branch:
        reason = f"分支已从启动分支 '{initial_branch}' 切换为 '{cur_branch}'，禁止提交。"
    if not reason and get_head_commit(repo) != stage_start_head:
        reason = "阶段起始 HEAD 已改变，禁止提交。"
    final_changed: list[str] = []
    if not reason:
        final_changed = get_changed_files(repo)
        reason = changed_files_error(final_changed, getattr(args, "forbid_path", None) or [])
        if not reason:
            handoff_info, reason = _check_stage_artifacts(
                repo=repo,
                roadmap_path=roadmap_path,
                roadmap_rel=roadmap_rel,
                stage_id=stage.stage_id,
                payload_handoff_doc=payload["handoff_doc"],
                changed_files=final_changed,
                other_pending_before=other_pending_before,
            )
    if reason:
        report["overall_status"] = "failed"
        report["stopped_stage_id"] = stage.stage_id
        report["stopped_reason"] = f"提交前门禁：{reason}"
        return "halt", "", verify_repair_used, "", 1

    short_hash, final_title = commit_stage_changes(
        repo,
        payload["commit_message"],
        stage.stage_id,
        handoff_info,
    )
    stage_record = {
        "stage_id": stage.stage_id,
        "commit_hash": short_hash,
        "commit_message": final_title,
        "handoff_doc": handoff_info,
        "summary": payload["summary"],
        "verify_cmd": verify_cmd,
        "verify_passed": verify_passed,
        "verify_status": "passed" if verify_passed else "skipped",
        "verify_skip_reason": "" if verify_cmd else verify_skip_reason,
        "changed_count": len(final_changed),
        "conversation_id": cli_meta.get("conversation_id", ""),
    }
    report["stages_committed"].append(stage_record)
    print(
        f"[DONE] {stage.stage_id} -> {short_hash} | {final_title} | handoff: {handoff_info}",
        flush=True,
    )
    return "committed", handoff_info, verify_repair_used, "", None


def run_roadmap_pipeline(
    args: argparse.Namespace,
    *,
    agy_executor: Callable[[Path, list[str], str, int, dict[str, str]], ProcessResult] = default_agy_executor,
    verify_executor: Callable[[Path, str, int], ProcessResult] = run_verify_command,
    sleep_fn: Callable[[float], None] = time.sleep,
    jitter_fn: Callable[[], float] | None = None,
    clock_fn: Callable[[], float] = time.monotonic,
    host_config_dir: Path | None = None,
    host_env: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    repo = Path(args.repo).resolve()
    schema_path = Path(args.schema).resolve()
    prompt_template_path = Path(args.prompt_template).resolve()
    handoff_template_path = Path(args.handoff_template).resolve()
    pipeline_started = clock_fn()

    report: dict[str, Any] = {
        "overall_status": "failed",
        "repo": str(repo),
        "roadmap": "",
        "config_path": "",
        "branch": "",
        "stages_committed": [],
        "stopped_stage_id": "",
        "stopped_reason": "",
        "log_files": [],
        "total_tokens": 0,
        "elapsed_seconds": 0.0,
    }

    if not getattr(args, "lint", False):
        if os.environ.get("ROADMAP_RUNNER_ACTIVE") == "1":
            report["stopped_reason"] = (
                "防递归拦截：检测到 ROADMAP_RUNNER_ACTIVE=1，严禁在自动推进 Worker 内再次启动 roadmap-runner。"
            )
            return 1, report
        raw_cross_depth = os.environ.get("CROSS_AGENT_DEPTH", "").strip()
        if raw_cross_depth:
            try:
                cross_depth = int(raw_cross_depth)
            except ValueError:
                cross_depth = 1
            if cross_depth >= 1:
                report["stopped_reason"] = (
                    f"防递归拦截：检测到 CROSS_AGENT_DEPTH={raw_cross_depth}，严禁被跨 Agent 委派的 Worker 启动 roadmap-runner。"
                )
                return 1, report

    if not repo.is_dir():
        report["stopped_reason"] = f"目标仓库目录不存在：{repo}"
        return 1, report

    raw_cli_mode = getattr(args, "mode", None)
    raw_cli_skip = bool(getattr(args, "dangerously_skip_permissions", False))
    inherit_host = bool(getattr(args, "inherit_host_permissions", False))

    try:
        toplevel = get_git_toplevel(repo)
        if repo != toplevel:
            raise ValueError(f"请传入仓库根目录：{toplevel}")
        config, report["config_path"] = load_repo_config(repo, getattr(args, "config", None))
        args = merge_runtime_config(args, config)
    except (RuntimeError, ValueError) as exc:
        report["stopped_reason"] = str(exc)
        return 1, report

    resolved_mode, resolved_skip, perm_source = resolve_permissions(
        raw_cli_mode,
        raw_cli_skip,
        inherit_host,
        config,
        host_config_dir=host_config_dir,
        host_env=host_env,
    )
    args.mode = resolved_mode
    args.dangerously_skip_permissions = resolved_skip
    report["resolved_permissions"] = {
        "mode": resolved_mode,
        "dangerously_skip_permissions": resolved_skip,
        "source": perm_source,
    }

    protected_branches = config.get("protected_branches", [])
    allow_branches = config.get("allow_branches", [])
    config_verify = config.get("default_verify_cmd", "")
    roadmap_rel = normalize_rel_path(args.roadmap)
    roadmap_path = (repo / roadmap_rel).resolve()
    try:
        roadmap_rel = roadmap_path.relative_to(repo).as_posix()
    except ValueError:
        report["stopped_reason"] = f"Roadmap 越出仓库目录：{roadmap_path}"
        return 1, report
    report["roadmap"] = roadmap_rel
    if args.timeout <= 0:
        report["stopped_reason"] = "--timeout 必须为正整数"
        return 1, report
    if args.max_stages < 1 or args.max_stages > MAX_STAGES_HARD_LIMIT:
        report["stopped_reason"] = (
            f"--max-stages 必须在 1 到 {MAX_STAGES_HARD_LIMIT} 之间，当前为 {args.max_stages}"
        )
        return 1, report
    for raw_forbid in getattr(args, "forbid_path", None) or []:
        if normalize_forbid_path(raw_forbid) is None:
            report["stopped_reason"] = f"--forbid-path 必须为仓库内有效相对路径：{raw_forbid}"
            return 1, report

    if not roadmap_path.is_file():
        report["stopped_reason"] = f"未找到 Roadmap 文件：{roadmap_path}"
        return 1, report

    if getattr(args, "lint", False):
        report["branch"] = get_current_branch(repo)
        try:
            lint_result = lint_roadmap(
                repo,
                roadmap_path,
                config_verify_cmd=config_verify,
                cli_verify_cmd=getattr(args, "verify_cmd", None),
            )
        except (RuntimeError, OSError, UnicodeDecodeError) as exc:
            report["stopped_reason"] = str(exc)
            return 1, report
        report["lint"] = lint_result
        if lint_result["error_count"] > 0:
            report["overall_status"] = "lint_failed"
            report["stopped_reason"] = (
                f"Roadmap 静态体检未通过：{lint_result['error_count']} 个错误，"
                f"{lint_result['warning_count']} 个警告。"
            )
            return 1, report
        report["overall_status"] = "lint_passed"
        return 0, report

    for req_file, label in (
        (schema_path, "JSON Schema"),
        (prompt_template_path, "Prompt 模板"),
        (handoff_template_path, "交接模板"),
    ):
        if not req_file.is_file():
            report["stopped_reason"] = f"缺少内置{label}文件：{req_file}"
            return 1, report

    try:
        git_dir = get_git_dir(repo)
    except RuntimeError as exc:
        report["stopped_reason"] = str(exc)
        return 1, report

    branch = get_current_branch(repo)
    initial_branch = branch
    report["branch"] = branch
    dry_run = bool(getattr(args, "dry_run", False))
    allow_main = bool(getattr(args, "allow_main", False))
    resume_dirty = bool(getattr(args, "resume_dirty", False))

    if not dry_run:
        reason = check_branch_policy(branch, protected_branches, allow_branches, allow_main)
        if reason:
            report["stopped_reason"] = reason
            return 1, report

    try:
        initial_changed = get_changed_files(repo)
    except RuntimeError as exc:
        report["stopped_reason"] = str(exc)
        return 1, report
    if initial_changed and not dry_run and not resume_dirty:
        report["stopped_reason"] = (
            f"启动前工作区不干净（检测到 {len(initial_changed)} 个未提交文件：{', '.join(initial_changed[:5])}）。"
            "请先人工清理/提交，或显式传入 --resume-dirty 续跑半成品。"
        )
        return 1, report

    if dry_run:
        return _run_dry_run(
            args=args,
            repo=repo,
            roadmap_path=roadmap_path,
            roadmap_rel=roadmap_rel,
            prompt_template_path=prompt_template_path,
            handoff_template_path=handoff_template_path,
            branch=branch,
            protected_branches=protected_branches,
            allow_branches=allow_branches,
            config_verify=config_verify,
            initial_changed=initial_changed,
            report=report,
            pipeline_started=pipeline_started,
            clock_fn=clock_fn,
        )

    safe_repo_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", repo.name) or "repo"
    log_dir = Path(tempfile.gettempdir()) / "roadmap-runner-logs" / safe_repo_name
    jitter = jitter_fn or (lambda: random.uniform(0, TRANSIENT_JITTER_MAX_SECONDS))
    report_writer = _IncrementalReportWriter(
        getattr(args, "report_json", None), repo, git_dir, sleep_fn=sleep_fn
    )

    try:
        lock = RepoLock(git_dir)
        lock.acquire()
    except RuntimeError as exc:
        report["stopped_reason"] = str(exc)
        return 1, report

    current_stage_id = ""
    try:
        print(
            f"[START-RUN] branch={branch} | mode={args.mode} | "
            f"skip_permissions={args.dangerously_skip_permissions} | perm_source={perm_source}",
            flush=True,
        )
        first_stage_dirty_resume = bool(initial_changed and resume_dirty)

        initial_text = roadmap_path.read_text(encoding="utf-8")
        if first_stage_dirty_resume:
            head_snapshot = run_git(repo, ["show", f"HEAD:{roadmap_rel}"])
            if head_snapshot.returncode == 0:
                initial_text = head_snapshot.stdout
            elif head_snapshot.returncode == 124:
                raise RuntimeError("读取 HEAD Roadmap 超时")
        initial_visible_text = strip_fenced_code_blocks(initial_text)
        initial_default_verify_cmd = parse_roadmap_text(
            repo, roadmap_path, initial_visible_text
        ).default_verify_cmd
        initial_commands: dict[str, str] = {}
        initial_plan_flags: dict[str, bool] = {}
        for match in STAGE_PENDING_RE.finditer(initial_visible_text):
            line_text = match.group(0).strip()
            inline = STAGE_VERIFY_RE.search(line_text)
            initial_commands[match["id"]] = inline.group(1).strip() if inline else ""
            initial_plan_flags[match["id"]] = has_stage_flag(line_text, "PLAN")

        last_committed_handoff = ""
        for stage_index in range(args.max_stages):
            current_stage_id = ""
            stage_start_head = get_head_commit(repo)
            roadmap_before_text = roadmap_path.read_text(encoding="utf-8")
            meta = parse_roadmap_text(repo, roadmap_path, roadmap_before_text)
            resume_reason, head_roadmap_text = (
                _reconcile_dirty_roadmap(repo, roadmap_path, roadmap_rel, meta)
                if first_stage_dirty_resume
                else ("", "")
            )
            stage = meta.next_stage
            current_stage_id = stage.stage_id

            if stage.state == "blocked_existing":
                report["overall_status"] = "blocked_existing"
                report["stopped_stage_id"] = stage.stage_id
                report["stopped_reason"] = f"检测到未解除的阻塞阶段：{stage.line}"
                return 2, report

            if stage.state == "all_done":
                report["overall_status"] = "all_done"
                return 0, report

            if stage_index > 0:
                pre_changed = get_changed_files(repo)
                if pre_changed:
                    report["overall_status"] = "failed"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = (
                        f"进入阶段 {stage.stage_id} 前工作区意外残留未提交变更：{', '.join(pre_changed[:5])}"
                    )
                    return 1, report

            other_pending_before = (
                {m["id"] for m in STAGE_PENDING_RE.finditer(strip_fenced_code_blocks(roadmap_before_text))}
                | {m["id"] for m in STAGE_PENDING_RE.finditer(strip_fenced_code_blocks(head_roadmap_text))}
            ) - {stage.stage_id}
            if not resume_reason:
                stage.verify_cmd = initial_commands.get(stage.stage_id, stage.verify_cmd)
                stage.is_plan = initial_plan_flags.get(stage.stage_id, stage.is_plan)
                meta.default_verify_cmd = initial_default_verify_cmd
            verify_cmd, verify_skip_reason = resolve_verify_spec(
                getattr(args, "verify_cmd", None), stage, meta, config_verify
            )
            repair_notice = ""
            if first_stage_dirty_resume:
                repair_notice = build_dirty_resume_notice(
                    resume_reason or "上次中断残留半成品（--resume-dirty）", initial_changed
                )
                first_stage_dirty_resume = False

            report["overall_status"] = "running"
            report["elapsed_seconds"] = round(max(0.0, clock_fn() - pipeline_started), 3)
            report_writer.flush(report)
            verify_label = verify_cmd or f"skipped({verify_skip_reason})"
            print(
                f"[START] {stage.stage_id} ({stage_index + 1}/{args.max_stages}) | verify={verify_label}",
                flush=True,
            )

            transient_retries_used = 0
            verify_repair_used = False
            stage_committed = False

            while not stage_committed:
                prev_handoff = (
                    last_committed_handoff
                    if last_committed_handoff and (repo / last_committed_handoff).is_file()
                    else find_latest_handoff(repo)
                )
                recent_commits = get_recent_commits(repo)
                (
                    payload,
                    cli_meta,
                    transient_retries_used,
                    verify_repair_used,
                    repair_notice,
                    worker_halt_code,
                ) = _invoke_stage_worker(
                    args=args,
                    repo=repo,
                    stage=stage,
                    meta=meta,
                    roadmap_rel=roadmap_rel,
                    prev_handoff=prev_handoff,
                    recent_commits=recent_commits,
                    prompt_template_path=prompt_template_path,
                    handoff_template_path=handoff_template_path,
                    schema_path=schema_path,
                    log_dir=log_dir,
                    repair_notice=repair_notice,
                    verify_repair_used=verify_repair_used,
                    transient_retries_used=transient_retries_used,
                    report=report,
                    agy_executor=agy_executor,
                    sleep_fn=sleep_fn,
                    jitter=jitter,
                )
                if worker_halt_code is not None:
                    return worker_halt_code, report
                if payload is None:
                    continue

                (
                    outcome,
                    handoff_info,
                    verify_repair_used,
                    gate_repair_notice,
                    gate_halt_code,
                ) = _run_commit_gates_and_commit(
                    args=args,
                    repo=repo,
                    roadmap_path=roadmap_path,
                    roadmap_rel=roadmap_rel,
                    stage=stage,
                    stage_start_head=stage_start_head,
                    initial_branch=initial_branch,
                    protected_branches=protected_branches,
                    allow_branches=allow_branches,
                    other_pending_before=other_pending_before,
                    verify_cmd=verify_cmd,
                    verify_skip_reason=verify_skip_reason,
                    payload=payload,
                    cli_meta=cli_meta,
                    log_dir=log_dir,
                    verify_repair_used=verify_repair_used,
                    report=report,
                    verify_executor=verify_executor,
                )
                if outcome == "retry":
                    repair_notice = gate_repair_notice
                    continue
                if outcome == "halt":
                    return gate_halt_code if gate_halt_code is not None else 1, report

                last_committed_handoff = handoff_info
                stage_committed = True
                report["elapsed_seconds"] = round(max(0.0, clock_fn() - pipeline_started), 3)
                report_writer.flush(report)

            if stage.is_checkpoint:
                report["overall_status"] = "checkpoint_paused"
                report["stopped_stage_id"] = stage.stage_id
                report["stopped_reason"] = (
                    f"已完成带 [CHECKPOINT] 标记的阶段 {stage.stage_id}，正常停机等待人工验收。"
                )
                return 0, report

            elapsed_now = max(0.0, clock_fn() - pipeline_started)
            report["elapsed_seconds"] = round(elapsed_now, 3)
            duration_hit = args.max_duration is not None and elapsed_now >= args.max_duration
            tokens_hit = args.max_tokens is not None and report["total_tokens"] >= args.max_tokens
            if (duration_hit or tokens_hit) and stage_index + 1 < args.max_stages:
                budget_meta = parse_roadmap(repo, roadmap_path)
                if budget_meta.next_stage.state == "blocked_existing":
                    report["overall_status"] = "blocked_existing"
                    report["stopped_stage_id"] = budget_meta.next_stage.stage_id
                    report["stopped_reason"] = f"检测到未解除的阻塞阶段：{budget_meta.next_stage.line}"
                    return 2, report
                if budget_meta.next_stage.state == "all_done":
                    report["overall_status"] = "all_done"
                    return 0, report
                report["stopped_stage_id"] = budget_meta.next_stage.stage_id
                if duration_hit:
                    report["overall_status"] = "max_duration_reached"
                    report["stopped_reason"] = (
                        f"已达到总时长上限 --max-duration={args.max_duration}s（已用 {elapsed_now:.1f}s），"
                        f"下一待执行阶段为 {budget_meta.next_stage.stage_id}。"
                    )
                else:
                    report["overall_status"] = "max_tokens_reached"
                    report["stopped_reason"] = (
                        f"已达到总 Token 预算上限 --max-tokens={args.max_tokens}（已累计 {report['total_tokens']}），"
                        f"下一待执行阶段为 {budget_meta.next_stage.stage_id}。"
                    )
                return 0, report

        current_stage_id = ""
        final_meta = parse_roadmap(repo, roadmap_path)
        if final_meta.next_stage.state == "blocked_existing":
            report["overall_status"] = "blocked_existing"
            report["stopped_stage_id"] = final_meta.next_stage.stage_id
            report["stopped_reason"] = f"检测到未解除的阻塞阶段：{final_meta.next_stage.line}"
            return 2, report
        if final_meta.next_stage.state == "all_done":
            report["overall_status"] = "all_done"
        else:
            report["overall_status"] = "max_stages_reached"
            report["stopped_reason"] = (
                f"已达到单批上限 --max-stages={args.max_stages}，下一待执行阶段为 "
                f"{final_meta.next_stage.stage_id}。"
            )
        return 0, report
    except (RuntimeError, OSError, UnicodeDecodeError) as exc:
        report["overall_status"] = "failed"
        if current_stage_id:
            report["stopped_stage_id"] = current_stage_id
        report["stopped_reason"] = str(exc)
        return 1, report
    finally:
        report["elapsed_seconds"] = round(max(0.0, clock_fn() - pipeline_started), 3)
        if report.get("overall_status") == "running":
            report["overall_status"] = "failed"
        report_writer.flush(report)
        lock.release()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Antigravity Roadmap 自动推进器：逐阶段拉起全新 agy 进程并在门禁校验后本地提交。"
    )
    parser.add_argument("--repo", default=".", help="目标 Git 仓库路径（默认当前目录）")
    parser.add_argument("--config", default=None, help="项目配置路径，相对目标仓库（默认 .roadmap-runner.json）")
    parser.add_argument("--roadmap", default=None, help="Roadmap 相对路径（默认 docs/Roadmap.md）")
    parser.add_argument(
        "--max-stages",
        type=int,
        default=None,
        help=f"单次最多推进阶段数（1–{MAX_STAGES_HARD_LIMIT}，默认 3）",
    )
    parser.add_argument("--timeout", type=int, default=None, help="单阶段超时秒数（默认 1200）")
    parser.add_argument(
        "--max-duration",
        default=None,
        help="整批总墙钟时长上限（如 4h / 90m / 14400；传 0 或 none 可覆盖关闭配置上限，优先级最高）",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="整批累计 Token 预算上限（正整数；传 0 可覆盖关闭配置上限，优先级最高）",
    )
    parser.add_argument("--model", default=None, help="透传给 agy --model 的模型 ID")
    parser.add_argument(
        "--effort",
        default=None,
        choices=EFFORT_LEVELS,
        help="透传给 agy --effort 的思考档位",
    )
    parser.add_argument(
        "--mode",
        default=None,
        choices=MODES,
        help="透传给 agy --mode 的执行模式（默认 accept-edits）",
    )
    parser.add_argument(
        "--verify-cmd",
        default=None,
        help="显式覆写提交前独立复验命令（传 none 可跳过阶段复验）",
    )
    parser.add_argument(
        "--forbid-path",
        action="append",
        default=[],
        help="禁止自动改动的仓库内相对路径前缀（可重复传入）",
    )
    parser.add_argument(
        "--allow-main",
        action="store_true",
        help="显式允许在 main / master 分支执行本地自动提交",
    )
    parser.add_argument(
        "--resume-dirty",
        action="store_true",
        help="允许在脏工作区续跑，并自动向首轮 Worker 注入半成品盘点提醒",
    )
    parser.add_argument(
        "--dangerously-skip-permissions",
        action="store_true",
        help="透传给 agy（仅在受控沙箱或测试仓库谨慎启用）",
    )
    parser.add_argument(
        "--inherit-host-permissions",
        action="store_true",
        help="未显式指定 CLI 权限且项目配置未设 mode 时，从宿主持久化配置原子继承权限预设",
    )
    parser.add_argument("--agy-bin", default="agy", help="agy 可执行文件路径（默认 agy）")
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA_PATH), help="JSON Schema 路径")
    parser.add_argument(
        "--prompt-template",
        default=str(DEFAULT_PROMPT_TEMPLATE_PATH),
        help="Prompt 模板路径",
    )
    parser.add_argument(
        "--handoff-template",
        default=str(DEFAULT_HANDOFF_TEMPLATE_PATH),
        help="交接文档模板路径",
    )
    parser.add_argument("--report-json", default=None, help="将结构化战报写入指定 JSON 文件")
    parser.add_argument("--lint", action="store_true", help="仅静态体检 Roadmap 格式、链接与解析契约（不调用 agy、不改文件）")
    parser.add_argument("--dry-run", action="store_true", help="仅解析下一阶段并打印拼装好的 Prompt")
    return parser


def _print_lint_issues(roadmap_rel: str, lint_result: dict[str, Any], *, prefix: str = "") -> None:
    for item in lint_result.get("issues", []):
        level = "ERROR" if item.get("severity") == "error" else "WARN"
        tag = f"[{prefix}{level}]"
        line_no = item.get("line", 0)
        loc = f"{roadmap_rel}:{line_no}" if line_no else roadmap_rel
        code = item.get("code", "")
        code_part = f" ({code})" if code else ""
        print(f"{tag:<12} {loc}{code_part} {item.get('message', '')}")


def print_summary(report: dict[str, Any]) -> None:
    status = report.get("overall_status", "unknown")
    lint_result = report.get("lint")
    roadmap_rel = report.get("roadmap", "docs/Roadmap.md")

    if status in ("lint_passed", "lint_failed"):
        summary = (lint_result or {}).get("summary", {})
        print(
            f"[LINT] Roadmap: {roadmap_rel} | "
            f"pending={summary.get('pending', 0)}, done={summary.get('done', 0)}, "
            f"blocked={summary.get('blocked', 0)}, cancelled={summary.get('cancelled', 0)}, "
            f"malformed={summary.get('malformed', 0)}"
        )
        if lint_result:
            _print_lint_issues(roadmap_rel, lint_result)
            errs = lint_result.get("error_count", 0)
            warns = lint_result.get("warning_count", 0)
            verdict = "通过" if errs == 0 else "未通过"
            print(f"[LINT] 结果：{errs} 个错误，{warns} 个警告（{verdict}）")
        return

    if status == "dry_run":
        stage = report.get("next_stage", {})
        limits = report.get("resolved_limits") or {}
        limit_parts = []
        if limits.get("max_stages") is not None:
            limit_parts.append(f"max_stages={limits['max_stages']}")
        if limits.get("max_duration") is not None:
            limit_parts.append(f"max_duration={limits['max_duration']}s")
        if limits.get("max_tokens") is not None:
            limit_parts.append(f"max_tokens={limits['max_tokens']}")
        limit_str = f" | 预算上限: {', '.join(limit_parts)}" if limit_parts else ""
        branch_name = report.get("branch", "")
        branch_warn = report.get("branch_policy_warning", "")
        if branch_warn:
            if branch_name in PROTECTED_BRANCHES and "--allow-main" in branch_warn:
                branch_display = f"{branch_name} [受保护，正式运行需切分支或 --allow-main]"
            else:
                branch_display = f"{branch_name} [受保护/策略提示：{branch_warn}]"
        else:
            branch_display = branch_name
        verify_display = report.get("resolved_verify_cmd") or (
            f"（跳过：{report['verify_skip_reason']}）" if report.get("verify_skip_reason") else "（无）"
        )
        perms = report.get("resolved_permissions") or {}
        perm_str = (
            f" | 权限: {perms.get('mode', 'accept-edits')}"
            f"(skip={bool(perms.get('dangerously_skip_permissions', False))}, "
            f"source={perms.get('source', 'default')})"
            if perms
            else ""
        )
        print(
            f"[DRY-RUN] 下一阶段: {stage.get('stage_id')} | 分支: {branch_display} | "
            f"Roadmap: {roadmap_rel} | 独立复验: {verify_display}{perm_str}{limit_str}"
        )
        if perms.get("dangerously_skip_permissions"):
            print(
                f"[DRY-RUN] [WARN] 当前已解析为 dangerously_skip_permissions=True"
                f"（source={perms.get('source', 'unknown')}），正式运行将跳过工具确认，请确认目标仓库可信。"
            )
        if lint_result and (lint_result.get("error_count", 0) or lint_result.get("warning_count", 0)):
            print(
                f"[DRY-RUN] 附带体检提示：{lint_result['error_count']} 个错误，"
                f"{lint_result['warning_count']} 个警告（建议先运行 --lint 排查）"
            )
            _print_lint_issues(roadmap_rel, lint_result, prefix="LINT-")
        print("--- 拼装 Prompt 预览 ---")
        print(report.get("rendered_prompt", ""))
        return

    perms = report.get("resolved_permissions") or {}
    perm_summary = (
        f" | mode={perms.get('mode')}(skip={bool(perms.get('dangerously_skip_permissions', False))}, "
        f"source={perms.get('source')})"
        if perms
        else ""
    )
    print(
        f"[SUMMARY] status={status} | branch={report.get('branch')}{perm_summary} | "
        f"committed={len(report.get('stages_committed', []))} | total_tokens={report.get('total_tokens', 0)}"
    )
    if report.get("branch_policy_warning"):
        print(f"[BRANCH] 策略提示：{report['branch_policy_warning']}")
    for item in report.get("stages_committed", []):
        skip_note = (
            f" [verify: skipped ({item['verify_skip_reason']})]"
            if item.get("verify_status") == "skipped" and item.get("verify_skip_reason")
            else ""
        )
        print(
            f"  - {item['stage_id']}: {item['commit_hash']} {item['commit_message']} "
            f"(handoff: {item['handoff_doc']}){skip_note}"
        )
    if report.get("stopped_reason"):
        print(f"[STOP] {report['stopped_reason']}")
    if status == "blocked" and report.get("roadmap_marked_blocked") is False:
        print(
            f"[BLOCKED-CHECK] 人工核查提醒：{roadmap_rel} 中阶段 {report.get('stopped_stage_id')} "
            "尚未标为 `- [!]`，请核对 Roadmap 状态后再恢复推进。"
        )
    if lint_result and (lint_result.get("error_count", 0) or lint_result.get("warning_count", 0)):
        print(
            f"[LINT] 检测到格式体检问题：{lint_result['error_count']} 个错误，"
            f"{lint_result['warning_count']} 个警告"
        )
        _print_lint_issues(roadmap_rel, lint_result, prefix="LINT-")


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    exit_code, report = run_roadmap_pipeline(args)
    if args.report_json:
        _write_report_json_safe(Path(args.report_json), report)
    print_summary(report)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
