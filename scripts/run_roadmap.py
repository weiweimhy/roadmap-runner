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
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
DEFAULT_SCHEMA_PATH = SKILL_ROOT / "schemas" / "stage_result.schema.json"
DEFAULT_PROMPT_TEMPLATE_PATH = SKILL_ROOT / "templates" / "stage_prompt.md"
DEFAULT_HANDOFF_TEMPLATE_PATH = SKILL_ROOT / "templates" / "handoff_template.md"

MAX_STAGES_HARD_LIMIT = 8
MIN_HANDOFF_BYTES = 100
TRANSIENT_BACKOFF_SECONDS = (30, 90, 240)
TRANSIENT_JITTER_MAX_SECONDS = 15
PROTECTED_BRANCHES = frozenset({"main", "master"})
MODES = ("accept-edits", "auto", "plan")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
RUNTIME_DEFAULTS = {
    "roadmap": "docs/Roadmap.md",
    "max_stages": 3,
    "timeout": 1200,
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
    r"^\s*-\s+\[!\]\s+\*\*(?P<id>[A-Za-z0-9_.-]+)\*\*\s*(?P<desc>.+?)\s*$",
    re.MULTILINE,
)
STAGE_PENDING_RE = re.compile(
    r"^\s*-\s+\[ \]\s+\*\*(?P<id>[A-Za-z0-9_.-]+)\*\*\s*(?P<desc>.+?)\s*$",
    re.MULTILINE,
)
DEFAULT_VERIFY_RE = re.compile(
    r"(?:默认验证命令|\bDefault\s+Verify(?:\s+Command)?)\s*[：:]\s*`([^`]+)`",
    re.IGNORECASE,
)
STAGE_VERIFY_RE = re.compile(
    r"(?:验收|\bVerify)\s*[：:]\s*`([^`]+)`",
    re.IGNORECASE,
)
STAGE_SPEC_LINK_RE = re.compile(
    r"\bSpec\s*[：:]\s*\[[^\]]*\]\(([^)]+)\)",
    re.IGNORECASE,
)
ARCH_LINK_RE = re.compile(
    r"(?:全局契约|\bArchitecture(?:\s+Doc)?)\s*[：:]\s*\[[^\]]*\]\(([^)]+)\)",
    re.IGNORECASE,
)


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


def parse_roadmap(repo: Path, roadmap_path: Path) -> RoadmapMeta:
    return parse_roadmap_text(repo, roadmap_path, roadmap_path.read_text(encoding="utf-8"))


def parse_roadmap_text(repo: Path, roadmap_path: Path, text: str) -> RoadmapMeta:
    default_verify_match = DEFAULT_VERIFY_RE.search(text)
    default_verify_cmd = default_verify_match.group(1).strip() if default_verify_match else ""

    architecture_path = ""
    arch_match = ARCH_LINK_RE.search(text)
    if arch_match:
        resolved = resolve_doc_relative_path(repo, roadmap_path.parent, arch_match.group(1))
        if (repo / resolved).is_file():
            architecture_path = resolved
    elif (repo / "docs" / "architecture.md").is_file():
        architecture_path = "docs/architecture.md"

    blocked_match = STAGE_BLOCKED_RE.search(text)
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

    pending_match = STAGE_PENDING_RE.search(text)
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
        is_plan="[PLAN]" in line,
        is_checkpoint="[CHECKPOINT]" in line,
    )
    return RoadmapMeta(
        default_verify_cmd=default_verify_cmd,
        architecture_path=architecture_path,
        next_stage=stage,
    )


def is_stage_checked_done(roadmap_path: Path, stage_id: str) -> bool:
    text = roadmap_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^\s*-\s+\[[xX]\]\s+\*\*{re.escape(stage_id)}\*\*(?:\s|$)",
        re.MULTILINE,
    )
    return bool(pattern.search(text))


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
            case "timeout":
                valid = type(value) is int and value > 0
                expected = "正整数"
            case "mode" | "effort":
                choices = MODES if key == "mode" else EFFORT_LEVELS
                valid = value in choices
                expected = "以下值之一：" + "、".join(choices)
            case _:
                raise ValueError(f"配置文件 {path} 包含未知字段：{key}")
        if not valid:
            raise ValueError(f"配置文件 {path} 的 {key} 必须为{expected}")
    return config, str(path)


def merge_runtime_config(args: argparse.Namespace, config: dict[str, Any]) -> argparse.Namespace:
    merged = argparse.Namespace(**vars(args))
    for key, default in RUNTIME_DEFAULTS.items():
        if getattr(args, key, None) is None:
            setattr(merged, key, config.get(key, default))
    cli_forbidden = getattr(args, "forbid_path", None) or []
    merged.forbid_path = list(dict.fromkeys(config.get("forbid_paths", []) + cli_forbidden))
    return merged


def check_branch_policy(
    branch: str, protected_branches: list[str], allow_branches: list[str], allow_main: bool
) -> str:
    if branch == "HEAD":
        return "当前处于游离 HEAD（detached HEAD）状态，请先切换到具体分支后再运行。"
    if branch in protected_branches:
        return f"当前位于项目受保护分支 '{branch}'，禁止自动提交。"
    if branch in PROTECTED_BRANCHES and not allow_main:
        return f"当前位于受保护分支 '{branch}'，请切换分支或显式传入 --allow-main。"
    if allow_branches and not any(fnmatch.fnmatchcase(branch, pat) for pat in allow_branches):
        return f"分支 '{branch}' 未命中白名单：{', '.join(allow_branches)}"
    return ""


def resolve_verify_cmd(
    cli_verify_cmd: str | None, stage: StageInfo, meta: RoadmapMeta, config_default_verify_cmd: str = ""
) -> str:
    if cli_verify_cmd is not None:
        cleaned = cli_verify_cmd.strip()
        return "" if cleaned.lower() == "none" else cleaned
    return stage.verify_cmd or meta.default_verify_cmd or config_default_verify_cmd


def run_roadmap_pipeline(
    args: argparse.Namespace,
    *,
    agy_executor: Callable[[Path, list[str], str, int, dict[str, str]], ProcessResult] = default_agy_executor,
    verify_executor: Callable[[Path, str, int], ProcessResult] = run_verify_command,
    sleep_fn: Callable[[float], None] = time.sleep,
    jitter_fn: Callable[[], float] | None = None,
) -> tuple[int, dict[str, Any]]:
    repo = Path(args.repo).resolve()
    schema_path = Path(args.schema).resolve()
    prompt_template_path = Path(args.prompt_template).resolve()
    handoff_template_path = Path(args.handoff_template).resolve()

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
    }

    if not repo.is_dir():
        report["stopped_reason"] = f"目标仓库目录不存在：{repo}"
        return 1, report

    try:
        toplevel = get_git_toplevel(repo)
        if repo != toplevel:
            raise ValueError(f"请传入仓库根目录：{toplevel}")
        config, report["config_path"] = load_repo_config(repo, getattr(args, "config", None))
    except (RuntimeError, ValueError) as exc:
        report["stopped_reason"] = str(exc)
        return 1, report

    args = merge_runtime_config(args, config)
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
    for raw_forbid in args.forbid_path or []:
        if normalize_forbid_path(raw_forbid) is None:
            report["stopped_reason"] = f"--forbid-path 必须为仓库内有效相对路径：{raw_forbid}"
            return 1, report

    if not roadmap_path.is_file():
        report["stopped_reason"] = f"未找到 Roadmap 文件：{roadmap_path}"
        return 1, report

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

    if not args.dry_run:
        reason = check_branch_policy(branch, protected_branches, allow_branches, args.allow_main)
        if reason:
            report["stopped_reason"] = reason
            return 1, report

    try:
        initial_changed = get_changed_files(repo)
    except RuntimeError as exc:
        report["stopped_reason"] = str(exc)
        return 1, report
    if initial_changed and not args.dry_run and not args.resume_dirty:
        report["stopped_reason"] = (
            f"启动前工作区不干净（检测到 {len(initial_changed)} 个未提交文件：{', '.join(initial_changed[:5])}）。"
            "请先人工清理/提交，或显式传入 --resume-dirty 续跑半成品。"
        )
        return 1, report

    def reconcile_dirty(meta: RoadmapMeta) -> tuple[str, str]:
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

    if args.dry_run:
        try:
            meta = parse_roadmap(repo, roadmap_path)
            resume_reason, _ = reconcile_dirty(meta) if initial_changed else ("", "")
        except (RuntimeError, OSError, UnicodeDecodeError) as exc:
            report["stopped_reason"] = str(exc)
            return 1, report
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
        verify_cmd = resolve_verify_cmd(args.verify_cmd, stage, meta, config_verify)
        report["overall_status"] = "dry_run"
        report["next_stage"] = dataclasses.asdict(stage)
        report["resolved_verify_cmd"] = verify_cmd
        report["rendered_prompt"] = prompt
        return 0, report

    safe_repo_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", repo.name) or "repo"
    log_dir = Path(tempfile.gettempdir()) / "roadmap-runner-logs" / safe_repo_name
    jitter = jitter_fn or (lambda: random.uniform(0, TRANSIENT_JITTER_MAX_SECONDS))

    try:
        lock = RepoLock(git_dir)
        lock.acquire()
    except RuntimeError as exc:
        report["stopped_reason"] = str(exc)
        return 1, report

    current_stage_id = ""
    try:
        first_stage_dirty_resume = bool(initial_changed and args.resume_dirty)

        initial_text = roadmap_path.read_text(encoding="utf-8")
        if first_stage_dirty_resume:
            head_snapshot = run_git(repo, ["show", f"HEAD:{roadmap_rel}"])
            if head_snapshot.returncode == 0:
                initial_text = head_snapshot.stdout
            elif head_snapshot.returncode == 124:
                raise RuntimeError("读取 HEAD Roadmap 超时")
        initial_default_verify_cmd = parse_roadmap_text(repo, roadmap_path, initial_text).default_verify_cmd
        initial_commands = {}
        for match in STAGE_PENDING_RE.finditer(initial_text):
            inline = STAGE_VERIFY_RE.search(match.group(0))
            initial_commands[match["id"]] = inline.group(1).strip() if inline else ""
        last_committed_handoff = ""
        for stage_index in range(args.max_stages):
            current_stage_id = ""
            stage_start_head = get_head_commit(repo)
            roadmap_before_text = roadmap_path.read_text(encoding="utf-8")
            meta = parse_roadmap_text(repo, roadmap_path, roadmap_before_text)
            resume_reason, head_roadmap_text = reconcile_dirty(meta) if first_stage_dirty_resume else ("", "")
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

            # 若非首个允许脏续跑的阶段，开始新阶段前工作区必须干净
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
                {m["id"] for m in STAGE_PENDING_RE.finditer(roadmap_before_text)}
                | {m["id"] for m in STAGE_PENDING_RE.finditer(head_roadmap_text)}
            ) - {stage.stage_id}
            if not resume_reason:
                stage.verify_cmd = initial_commands.get(stage.stage_id, stage.verify_cmd)
                meta.default_verify_cmd = initial_default_verify_cmd
            verify_cmd = resolve_verify_cmd(args.verify_cmd, stage, meta, config_verify)
            repair_notice = ""
            if first_stage_dirty_resume:
                repair_notice = build_dirty_resume_notice(resume_reason or "上次中断残留半成品（--resume-dirty）", initial_changed)
                first_stage_dirty_resume = False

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
                    dangerously_skip_permissions=args.dangerously_skip_permissions,
                )
                env = os.environ.copy()
                env["ROADMAP_RUNNER_ACTIVE"] = "1"
                env["PYTHONIOENCODING"] = "utf-8"

                payload: dict[str, Any] | None = None
                cli_meta: dict[str, Any] = {}
                last_error = ""

                # 瞬态网络/429 重试循环（最多 1 次首跑 + 3 次重试）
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

                    attempt_tag = (
                        f"repair-try{transient_try + 1}"
                        if verify_repair_used
                        else f"try{transient_try + 1}"
                    )
                    proc = agy_executor(repo, cmd, prompt, args.timeout, env)
                    log_path = write_attempt_log(log_dir, stage.stage_id, attempt_tag, cmd, proc)
                    report["log_files"].append(str(log_path))

                    parsed_payload, parsed_meta, parse_err = extract_stage_result(proc.stdout)
                    cli_meta = parsed_meta
                    usage = cli_meta.get("usage", {})
                    if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int):
                        report["total_tokens"] += usage["total_tokens"]

                    if proc.returncode == 0 and parsed_payload is not None and not proc.timed_out:
                        payload = parsed_payload
                        break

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
                            f"[{stage.stage_id}] 命中瞬态网络/限流故障（{err_summary}），"
                            f"{wait_seconds:.1f}s 后进行第 {transient_retries_used}/{len(TRANSIENT_BACKOFF_SECONDS)} 次重试...",
                            file=sys.stderr,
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
                        return 1, report

                    if failure_kind == "fatal_auth":
                        report["overall_status"] = "failed"
                        report["stopped_stage_id"] = stage.stage_id
                        report["stopped_reason"] = (
                            f"阶段 {stage.stage_id} 命中认证/配额/权限拒绝错误（0 重试硬停机）：{err_summary}。日志：{log_path}"
                        )
                        return 1, report

                    # JSON 解析或普通执行失败：若尚未使用定点修复重试机会，给予 1 次修复机会
                    cli_is_error = str(cli_meta.get("cli_status", "")).upper() == "ERROR"
                    if not verify_repair_used and proc.returncode == 0 and parsed_payload is None and not cli_is_error:
                        verify_repair_used = True
                        repair_notice = build_verify_retry_notice(
                            "JSON Schema 结构校验",
                            1,
                            f"{parse_err}\n请严格按 stage_result.schema.json 返回有效 JSON。",
                        )
                        break

                    report["overall_status"] = "failed"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = (
                        f"阶段 {stage.stage_id} 执行失败（{failure_kind}）：{err_summary}。日志：{log_path}"
                    )
                    return 1, report

                if payload is None:
                    # 触发了 JSON 校验定点修复循环，继续下一轮 while
                    continue

                # ===== 提交前门禁 1：状态与阶段一致性门禁 =====
                if get_head_commit(repo) != stage_start_head:
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = "Worker 移动了阶段起始 HEAD，禁止提交。"
                    return 1, report
                if payload["status"] == "all_done":
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = f"外层已分配待办阶段 {stage.stage_id}，Worker 不得越权宣告 all_done。"
                    return 1, report

                if payload["status"] == "blocked":
                    report["overall_status"] = "blocked"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = (
                        payload["blocker_reason"].strip()
                        or payload["summary"].strip()
                        or "Worker 上报 blocked 但未填写 blocker_reason"
                    )
                    return 2, report

                if payload["blocker_reason"].strip():
                    report["overall_status"] = "blocked"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = (
                        f"Worker 返回 status=done 但 blocker_reason 非空：{payload['blocker_reason']}"
                    )
                    return 2, report

                if payload["stage_id"].strip() != stage.stage_id:
                    report["overall_status"] = "failed"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = (
                        f"阶段编号不匹配：期望 {stage.stage_id}，Worker 返回 {payload['stage_id']!r}"
                    )
                    return 1, report

                # ===== 提交前门禁 2：变更非空与安全红线门禁 =====
                changed_files = get_changed_files(repo)
                policy_error = changed_files_error(changed_files, args.forbid_path or [])
                if policy_error:
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = policy_error
                    return 1, report

                # 门禁 3：产物必须属于本阶段，不得代勾后续阶段。
                def check_artifacts(changed: list[str]) -> tuple[str, str]:
                    ok, handoff = validate_handoff_file(repo, payload["handoff_doc"])
                    if not ok:
                        return "", handoff
                    if handoff not in changed:
                        return "", f"交接文档不属于本阶段变更：{handoff}"
                    if not roadmap_path.is_file():
                        return "", f"{roadmap_rel} 中 {stage.stage_id} 尚未勾选为 - [x]"
                    try:
                        if not is_stage_checked_done(roadmap_path, stage.stage_id):
                            return "", f"{roadmap_rel} 中 {stage.stage_id} 尚未勾选为 - [x]"
                        for other_id in sorted(other_pending_before):
                            if is_stage_checked_done(roadmap_path, other_id):
                                return "", f"越界勾选阶段：{other_id}"
                    except (OSError, UnicodeDecodeError) as exc:
                        return "", f"无法读取 {roadmap_rel}：{exc}"
                    return handoff, ""

                handoff_info, gate_msg = check_artifacts(changed_files)
                if gate_msg:
                    if not verify_repair_used:
                        verify_repair_used = True
                        repair_notice = build_verify_retry_notice("产物完整性门禁", 1, gate_msg)
                        continue
                    report["overall_status"] = "failed"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = f"产物完整性门禁连续失败：{gate_msg}"
                    return 1, report

                # ===== 提交前门禁 4：独立验证命令门禁 =====
                verify_passed = True if verify_cmd else None
                if verify_cmd:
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
                                f"[{stage.stage_id}] 独立复验失败（退出码 {verify_proc.returncode}），"
                                "注入错误输出进行唯一一次定点修复重试...",
                                file=sys.stderr,
                            )
                            continue
                        report["overall_status"] = "failed"
                        report["stopped_stage_id"] = stage.stage_id
                        report["stopped_reason"] = (
                            f"独立验证命令 `{verify_cmd}` 连续 2 轮失败（退出码 {verify_proc.returncode}），"
                            f"触发两轮止损停机且不提交。日志：{verify_log}"
                        )
                        return 1, report

                # ===== 提交前门禁 5：分支保护与本地提交 =====
                cur_branch = get_current_branch(repo)
                reason = check_branch_policy(
                    cur_branch, protected_branches, allow_branches, args.allow_main
                )
                if not reason and cur_branch != initial_branch:
                    reason = f"分支已从启动分支 '{initial_branch}' 切换为 '{cur_branch}'，禁止提交。"
                if not reason and get_head_commit(repo) != stage_start_head:
                    reason = "阶段起始 HEAD 已改变，禁止提交。"
                if not reason:
                    final_changed = get_changed_files(repo)
                    reason = changed_files_error(final_changed, args.forbid_path or [])
                    if not reason:
                        handoff_info, reason = check_artifacts(final_changed)
                if reason:
                    report["overall_status"] = "failed"
                    report["stopped_stage_id"] = stage.stage_id
                    report["stopped_reason"] = f"提交前门禁：{reason}"
                    return 1, report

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
                    "changed_count": len(final_changed),
                    "conversation_id": cli_meta.get("conversation_id", ""),
                }
                report["stages_committed"].append(stage_record)
                print(
                    f"[DONE] {stage.stage_id} -> {short_hash} | {final_title} | handoff: {handoff_info}"
                )
                last_committed_handoff = handoff_info
                stage_committed = True

            if stage.is_checkpoint:
                report["overall_status"] = "checkpoint_paused"
                report["stopped_stage_id"] = stage.stage_id
                report["stopped_reason"] = (
                    f"已完成带 [CHECKPOINT] 标记的阶段 {stage.stage_id}，正常停机等待人工验收。"
                )
                return 0, report

        # 跑满 max_stages 后检查是否恰好全部完成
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
        lock.release()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Antigravity Roadmap 自动推进器：逐阶段拉起全新 agy 进程并在门禁校验后本地提交。"
    )
    parser.add_argument("--repo", default=".", help="目标 Git 仓库路径（默认当前目录）")
    parser.add_argument("--config", default=None, help="项目配置路径，相对目标仓库（默认 .roadmap-runner.json）")
    parser.add_argument("--roadmap", default=None, help="Roadmap 相对路径（默认 docs/Roadmap.md）")
    parser.add_argument("--max-stages", type=int, default=None, help="单次最多推进阶段数（1–8，默认 3）")
    parser.add_argument("--timeout", type=int, default=None, help="单阶段超时秒数（默认 1200）")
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
    parser.add_argument("--dry-run", action="store_true", help="仅解析下一阶段并打印拼装好的 Prompt")
    return parser


def print_summary(report: dict[str, Any]) -> None:
    status = report.get("overall_status", "unknown")
    if status == "dry_run":
        stage = report.get("next_stage", {})
        print(f"[DRY-RUN] 下一阶段: {stage.get('stage_id')} | Roadmap: {report['roadmap']} | "
              f"独立复验: {report.get('resolved_verify_cmd') or '（无）'}")
        print("--- 拼装 Prompt 预览 ---")
        print(report.get("rendered_prompt", ""))
        return

    print(
        f"[SUMMARY] status={status} | branch={report.get('branch')} | "
        f"committed={len(report.get('stages_committed', []))} | total_tokens={report.get('total_tokens', 0)}"
    )
    for item in report.get("stages_committed", []):
        print(
            f"  - {item['stage_id']}: {item['commit_hash']} {item['commit_message']} "
            f"(handoff: {item['handoff_doc']})"
        )
    if report.get("stopped_reason"):
        print(f"[STOP] {report['stopped_reason']}")


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    exit_code, report = run_roadmap_pipeline(args)
    if args.report_json:
        report_path = Path(args.report_json)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_summary(report)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
