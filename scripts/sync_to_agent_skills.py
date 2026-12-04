"""将 roadmap-runner 的运行时资产导出到 agent-skills 源仓库。"""

from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SKILL_FILES = (
    "SKILL.md",
    "schemas/stage_result.schema.json",
    "templates/stage_prompt.md",
    "templates/handoff_template.md",
    "scripts/run_roadmap.py",
)
HARDCODED_PATH = re.compile(r"(?<![A-Za-z0-9_/:])(?:[A-Za-z]:(?:\\{1,2}|/)[^\s\"'`]+|/(?:Users|home)/[^\s\"'`]+)")
INVENTORY_DESCRIPTION = (
    "基于磁盘状态与每阶段独立 `agy` 进程的长周期 Roadmap 自动推进器，"
    "内置五道提交前门禁、故障分级重试与项目级 `.roadmap-runner.json` 配置。"
)


def find_hardcoded_paths(text: str) -> list[str]:
    return HARDCODED_PATH.findall(text)


def collect_skill_files(source_root: Path) -> dict[str, bytes]:
    assets = {}
    source_root = source_root.resolve()
    for name in SKILL_FILES:
        path = source_root / name
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError(f"白名单源文件不是常规文件：{path}")
        assets[name] = path.read_bytes()
        matches = find_hardcoded_paths(assets[name].decode("utf-8"))
        if matches:
            raise ValueError(f"{name} 含硬编码个人路径：{', '.join(matches)}")
    return assets


def is_deployment_clone_path(path: Path, deployment_dir: Path | None = None) -> bool:
    clone = deployment_dir or Path.home() / ".agents" / "skills"
    path, clone = path.resolve(), clone.resolve()
    return path.is_relative_to(clone) or clone.is_relative_to(path)


def ensure_inventory_entry(text: str, skill_name: str) -> str:
    """返回登记后的索引内容；保留既有文本与换行风格。"""
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    lines = text.removeprefix(bom).splitlines(keepends=True)
    cutoff = len(lines)
    core = None
    prefix = f"- `{skill_name}` -"
    for i, line in enumerate(lines):
        heading = line.strip()
        if heading == "## Not Included By Default":
            cutoff = i
            break
        if heading.startswith(prefix):
            return text
        if heading == "## Core Workflow & Verification":
            core = i

    position = cutoff
    if core is not None:
        for i in range(core + 1, cutoff):
            if lines[i].startswith(("# ", "## ")):
                position = i
                break
    while position and not lines[position - 1].strip():
        position -= 1
    newline = "\r\n" if "\r\n" in text else "\n"
    before = "".join(lines[:position])
    if before and not before.endswith("\n"):
        before += newline
    after = "".join(lines[position:])
    if after.startswith("#"):
        after = newline + after
    return bom + before + f"{prefix} {INVENTORY_DESCRIPTION}{newline}" + after


def entry_kind(path: Path) -> str:
    """用 lstat 分类，遍历时不进入符号链接或 Windows junction。"""
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "junction" if stat.S_ISDIR(info.st_mode) else "link"
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    return "file" if stat.S_ISREG(info.st_mode) else "link"


def scan_tree(root: Path) -> dict[str, str]:
    entries = {}
    pending = [root]
    while pending:
        for child in sorted(pending.pop().iterdir()):
            kind = entry_kind(child)
            # Git 中大小写不同即为不同分发路径，即使在 Windows 上也应修复。
            entries[child.relative_to(root).as_posix()] = kind
            if kind == "dir":
                pending.append(child)
    return entries


def ensure_regular_ancestors(root: Path, rel_path: str) -> None:
    for parent in reversed(Path(rel_path).parents):
        cur = root / parent
        if os.path.lexists(cur) and entry_kind(cur) != "dir":
            raise ValueError(f"目标父路径不是常规目录：{cur}")


def remove_entries(root: Path, paths: list[str]) -> None:
    for name in paths:
        ensure_regular_ancestors(root, name)
        path = root / name
        if os.path.lexists(path):
            if entry_kind(path) in ("dir", "junction"):
                path.rmdir()
            else:
                path.unlink()


def replace_bytes(path: Path, data: bytes) -> None:
    # 整文件替换，不截断旧文件，也不写穿已有硬链接。
    fd, name = tempfile.mkstemp(dir=path.parent)
    pending = path.with_name(os.path.basename(name))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        if os.name != "nt":
            if os.path.lexists(path) and entry_kind(path) == "file":
                mode = stat.S_IMODE(path.lstat().st_mode)
            else:
                mask = os.umask(0o077)
                os.umask(mask)
                mode = 0o666 & ~mask
            os.chmod(pending, mode)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def inventory_delta(inventory: Path, skill_name: str) -> bytes | None:
    if entry_kind(inventory) != "file":
        raise ValueError(f"索引不是常规文件：{inventory}")
    original = inventory.read_bytes().decode("utf-8")
    updated = ensure_inventory_entry(original, skill_name)
    return updated.encode("utf-8") if updated != original else None


def update_inventory(inventory: Path, skill_name: str) -> None:
    lock = inventory.with_name(".sync-skills.lock")
    deadline = time.monotonic() + 31
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            try:
                if time.time() - lock.lstat().st_mtime > 30:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待索引锁超时：{lock}")
            time.sleep(0.05)
    try:
        data = inventory_delta(inventory, skill_name)
        if data is not None:
            replace_bytes(inventory, data)
    finally:
        os.close(fd)
        lock.unlink(missing_ok=True)


def sync_skill_to_repo(
    target_repo: Path,
    skill_name: str = "roadmap-runner",
    *,
    source_root: Path = SKILL_ROOT,
    deployment_dir: Path | None = None,
    allow_deployment_dir: bool = False,
    dry_run: bool = False,
    check: bool = False,
    skip_inventory: bool = False,
    validate: bool = False,
) -> int:
    target_repo = target_repo.expanduser().resolve()
    if (not skill_name or skill_name.startswith(".") or skill_name.endswith((".", " "))
            or re.search(r'[\x00-\x1f<>:"/\\|?*`]', skill_name)):
        raise ValueError("--skill-name 必须是单个非隐藏子目录名")
    root = target_repo / skill_name
    if not allow_deployment_dir and is_deployment_clone_path(root, deployment_dir):
        raise ValueError("目标位于部署克隆目录；请指定 agent-skills 源仓库")
    if not target_repo.is_dir():
        raise ValueError(f"目标源仓库目录不存在：{target_repo}")
    if os.path.lexists(root) and entry_kind(root) != "dir":
        raise ValueError(f"目标 Skill 目录不是常规目录：{root}")
    if any((source_root.resolve() / name).is_relative_to(root) for name in SKILL_FILES):
        raise ValueError(f"目标与导出源文件重叠：{root}")

    existing = scan_tree(root) if root.exists() else {}
    if existing and not any(name.casefold() == "skill.md" and kind == "file"
                            for name, kind in existing.items()):
        raise ValueError(f"目标目录已存在且不是受管理的 Skill 目录（缺少 SKILL.md）：{root}")
    assets = collect_skill_files(source_root)
    expected = {p.as_posix(): "dir" for name in assets for p in Path(name).parents if p != Path(".")}
    expected.update(dict.fromkeys(assets, "file"))
    remove = [path for path, kind in existing.items() if kind != expected.get(path)]
    # 子项先于父目录删除；文件与目录互换类型时先删后建。
    remove.sort(key=lambda path: (-path.count("/"), path))
    folded = {name.casefold() for name in expected}
    conflicts = {name for name in remove if name in expected
                 or (os.name == "nt" and name.casefold() in folded)}
    pre_remove = []
    post_remove = []
    for name in remove:
        conflict = name in conflicts or any(p.as_posix() in conflicts for p in Path(name).parents)
        (pre_remove if conflict else post_remove).append(name)
    write = {}
    for path, data in assets.items():
        if existing.get(path) != "file" or (root / path).read_bytes() != data:
            write[path] = data

    inventory = target_repo / "SKILLS.md"
    inventory_update = None
    if not skip_inventory and os.path.lexists(inventory):
        inventory_update = inventory_delta(inventory, skill_name)

    for path in remove:
        print(f"DELETE {skill_name}/{path}")
    for path in write:
        action = "UPDATE" if existing.get(path) == "file" else "ADD"
        print(f"{action} {skill_name}/{path}")
    if inventory_update is not None:
        print(f"UPDATE SKILLS.md (+ {skill_name})")
    changed = bool(remove or write or inventory_update is not None)
    if not changed:
        print("已同步，无漂移。")
    if check or dry_run:
        return int(check and changed)

    remove_entries(root, pre_remove)
    for path, data in write.items():
        dest = root / path
        ensure_regular_ancestors(root, path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        ensure_regular_ancestors(root, path)
        replace_bytes(dest, data)
    remove_entries(root, post_remove)
    if inventory_update is not None:
        update_inventory(inventory, skill_name)
    validator = target_repo / "scripts" / "validate-skills.ps1"
    if validate:
        if not os.path.lexists(validator) or entry_kind(validator) != "file":
            raise ValueError(f"未找到目标仓库校验脚本：{validator}")
        result = subprocess.run(["pwsh", "-NoProfile", "-File", str(validator)], cwd=target_repo)
        return int(result.returncode != 0)
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-repo", default=os.getenv("AGENT_SKILLS_REPO"),
                        help="agent-skills 源仓库目录（缺省读取 AGENT_SKILLS_REPO）")
    parser.add_argument("--skill-name", default="roadmap-runner", help="目标 Skill 子目录名")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只读检查，存在漂移时返回 1")
    mode.add_argument("--dry-run", action="store_true", help="仅预览文件与索引变更")
    parser.add_argument("--skip-inventory", action="store_true", help="忽略 SKILLS.md 索引")
    parser.add_argument("--allow-deployment-dir", action="store_true", help="显式允许写入部署克隆")
    parser.add_argument("--validate", action="store_true", help="同步后运行目标仓库的 PowerShell 校验脚本；脚本缺失时报错")
    return parser


def main(argv: list[str] | None = None) -> int:
    options = vars(build_arg_parser().parse_args(argv))
    target = options.pop("target_repo")
    try:
        if not target:
            raise ValueError("请传入 --target-repo 或设置 AGENT_SKILLS_REPO")
        return sync_skill_to_repo(Path(target), **options)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"分发失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
