"""分发脚本测试：所有目标、部署克隆和运行用 Git 仓均在临时目录。"""

from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import sync_to_agent_skills as sync


EXPECTED = {
    "SKILL.md", "schemas/stage_result.schema.json", "templates/stage_prompt.md",
    "templates/handoff_template.md", "scripts/run_roadmap.py",
}


def snapshot(root: Path) -> dict:
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in (root, *root.rglob("*"))}


class TestSkillDistribution(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "agent-skills"
        self.repo.mkdir()
        self.skill = self.repo / "roadmap-runner"
        self.inventory = self.repo / "SKILLS.md"
        self.output = io.StringIO()
        captures = ExitStack()
        self.addCleanup(captures.close)
        captures.enter_context(redirect_stdout(self.output))
        captures.enter_context(redirect_stderr(self.output))

    def run_cli(self, *args: str) -> int:
        return sync.main(["--target-repo", str(self.repo), *args])

    def test_exact_export_and_standalone_dry_run(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual({p.relative_to(self.skill).as_posix()
                          for p in self.skill.rglob("*") if p.is_file()}, EXPECTED)
        for name in EXPECTED:
            self.assertEqual((self.skill / name).read_bytes(), (sync.SKILL_ROOT / name).read_bytes())

        project = self.base / "target-project"
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        (project / "docs").mkdir()
        (project / "docs/Roadmap.md").write_text("- [ ] **M1-S1** standalone\n", encoding="utf-8")
        # 只有使用导出目录中的模板才会出现这个标记。
        with (self.skill / "templates/stage_prompt.md").open("a", encoding="utf-8") as stream:
            stream.write("\nstandalone-template-probe\n")
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(self.skill / "scripts/run_roadmap.py"),
             "--repo", str(project), "--dry-run"],
            cwd=self.base, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("M1-S1", proc.stdout)
        self.assertIn("standalone-template-probe", proc.stdout)

    def test_check_detects_and_sync_repairs_drift(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        for name, change in [("SKILL.md", "update"), ("templates/stage_prompt.md", "remove"),
                             ("scripts/__pycache__/old.pyc", "extra"), ("obsolete/empty", "empty")]:
            with self.subTest(change=change):
                path = self.skill / name
                if change == "remove":
                    path.unlink()
                elif change == "empty":
                    path.mkdir(parents=True)
                else:
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(b"drift")
                before = snapshot(self.repo)
                self.assertEqual(self.run_cli("--check"), 1)
                self.assertEqual(snapshot(self.repo), before)
                self.assertEqual(self.run_cli(), 0)
                self.assertEqual(self.run_cli("--check"), 0)
                self.assertFalse((self.skill / "scripts/__pycache__").exists())
                self.assertFalse((self.skill / "obsolete").exists())

    def test_inventory_section_and_idempotence(self) -> None:
        original = ("# Skills\r\n\r\n## Core Workflow & Verification\r\n\r\n- `other` - Old\r\n"
                    "\r\n## Other group\r\n\r\n## Not Included By Default\r\n- `custom` - Optional\r\n")
        self.inventory.write_bytes(original.encode(encoding="utf-8"))
        args = ("--skill-name", "custom")
        self.assertEqual(self.run_cli(*args, "--skip-inventory"), 0)
        self.assertEqual(self.run_cli(*args, "--skip-inventory", "--check"), 0)
        self.assertEqual(self.run_cli(*args, "--check"), 1)
        self.assertEqual(self.inventory.read_bytes(), original.encode(encoding="utf-8"))
        self.assertEqual(self.run_cli(*args), 0)
        expected = original.replace("- `other` - Old\r\n", "- `other` - Old\r\n"
                                    f"- `custom` - {sync.INVENTORY_DESCRIPTION}\r\n")
        self.assertEqual(self.inventory.read_bytes(), expected.encode(encoding="utf-8"))
        before = snapshot(self.repo)
        self.assertEqual(self.run_cli(*args), 0)
        self.assertEqual(self.run_cli(*args, "--check"), 0)
        self.assertEqual(snapshot(self.repo), before)

    def test_inventory_fallback_and_missing_index(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        self.assertFalse(self.inventory.exists())
        self.inventory.write_text("\ufeff## Not Included By Default\n", encoding="utf-8")
        self.assertEqual(self.run_cli(), 0)
        text = self.inventory.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("\ufeff- `roadmap-runner` -"))
        self.assertLess(text.index("- `roadmap-runner` -"), text.index("## Not Included"))

    def test_dry_run_previews_all_actions_without_writes(self) -> None:
        self.inventory.write_text("# Skills\n", encoding="utf-8")
        before = snapshot(self.repo)
        self.assertEqual(self.run_cli("--dry-run"), 0)
        self.assertEqual(snapshot(self.repo), before)
        self.skill.mkdir()
        (self.skill / "SKILL.md").write_bytes(b"old")
        (self.skill / "stale").touch()
        before = snapshot(self.repo)
        self.output.seek(0)
        self.output.truncate()
        self.assertEqual(self.run_cli("--dry-run"), 0)
        self.assertEqual(snapshot(self.repo), before)
        for line in ("ADD roadmap-runner/scripts/run_roadmap.py", "UPDATE roadmap-runner/SKILL.md",
                     "DELETE roadmap-runner/stale", "UPDATE SKILLS.md"):
            self.assertIn(line, self.output.getvalue())

    def test_deployment_protection_and_override(self) -> None:
        clone = self.base / ".agents" / "skills"
        clone.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "部署克隆"):
            sync.sync_skill_to_repo(clone, deployment_dir=clone)
        with patch.object(Path, "home", return_value=self.base):
            self.assertEqual(sync.main(["--target-repo", str(clone)]), 1)
            self.assertEqual(list(clone.iterdir()), [])
            self.assertEqual(sync.main(["--target-repo", str(clone), "--allow-deployment-dir"]), 0)

    def test_hardcoded_paths_fail_before_any_changes(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        before = snapshot(self.skill)
        for sample in (r"C:\private\file", r"D:\\escaped", "C:/Users/alice/file", "/Users/alice/file", "/home/bob/file"):
            with self.subTest(sample=sample):
                (self.skill / "SKILL.md").write_text(f"path: `{sample}`", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "硬编码"):
                    sync.sync_skill_to_repo(self.repo, "another", source_root=self.skill)
                self.assertFalse((self.repo / "another").exists())
        self.assertEqual(sync.find_hardcoded_paths("<skill-root>/scripts ~/.agents/skills"), [])
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual((self.skill / "SKILL.md").read_bytes(), before[Path("SKILL.md")][1])
        (self.skill / "templates/stage_prompt.md").write_text("C:/Users/alice/file", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "templates/stage_prompt.md 含硬编码"):
            sync.sync_skill_to_repo(self.repo, "another", source_root=self.skill)
        self.assertFalse((self.repo / "another").exists())
        self.assertEqual(sync.find_hardcoded_paths("https://example.com"), [])

    def test_unmanaged_target_refused_in_all_modes(self) -> None:
        scripts = self.repo / "scripts"
        scripts.mkdir()
        validator = scripts / "validate-skills.ps1"
        validator.write_bytes(b"keep")
        before = snapshot(self.repo)
        for mode in ([], ["--check"], ["--dry-run"]):
            self.assertEqual(self.run_cli("--skill-name", "scripts", *mode), 1)
            self.assertIn("缺少 SKILL.md", self.output.getvalue())
            self.assertEqual(snapshot(self.repo), before)
        validator.unlink()
        self.assertEqual(self.run_cli("--skill-name", "scripts"), 0)
        (scripts / "SKILL.md").rename(scripts / "skill.md")
        self.assertEqual(self.run_cli("--skill-name", "scripts"), 0)
        self.assertIn("SKILL.md", [p.name for p in scripts.iterdir()])

    def test_deep_asset_ancestors_remain_managed(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        name = "deep/nested/assets/prompt.md"
        source = self.skill / name
        source.parent.mkdir(parents=True)
        source.write_bytes(b"prompt")
        with patch.object(sync, "SKILL_FILES", (*sync.SKILL_FILES, name)):
            self.assertEqual(sync.sync_skill_to_repo(self.repo, "copy", source_root=self.skill), 0)
            self.assertEqual(sync.sync_skill_to_repo(self.repo, "copy", source_root=self.skill, check=True), 0)
        self.assertEqual((self.repo / "copy" / name).read_bytes(), b"prompt")

    def test_replace_bytes_posix_modes(self) -> None:
        dest = self.repo / "asset"
        with patch.object(os, "name", "posix"), patch.object(os, "chmod") as chmod:
            with patch.object(os, "umask", return_value=0o027) as umask:
                sync.replace_bytes(dest, b"new")
                self.assertEqual(chmod.call_args.args[1], 0o640)
                self.assertEqual(umask.call_args.args, (0o027,))
            mode = stat.S_IMODE(dest.lstat().st_mode)
            sync.replace_bytes(dest, b"changed")
            self.assertEqual(chmod.call_args.args[1], mode)

    def test_asset_write_failure_preserves_obsolete_files(self) -> None:
        self.skill.mkdir()
        (self.skill / "SKILL.md").touch()
        stale = self.skill / "stale"
        stale.write_bytes(b"keep")
        conflict = self.skill / "scripts/run_roadmap.py/child"
        conflict.mkdir(parents=True)
        with patch.object(sync, "replace_bytes", side_effect=OSError("write failed")):
            self.assertEqual(self.run_cli(), 1)
        self.assertFalse(conflict.exists())
        self.assertEqual(stale.read_bytes(), b"keep")

    def test_inventory_reloads_under_lock_and_releases_after_failure(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        self.inventory.touch()
        lock = self.repo / ".sync-skills.lock"
        lock.touch()
        os.utime(lock, (1, 1))
        other = "- `other` - concurrent\n"
        original_delta = sync.inventory_delta
        def concurrent_delta(path, name):
            delta = original_delta(path, name)
            if not self.inventory.read_bytes():
                self.inventory.write_bytes(other.encode())
            else:
                self.assertTrue(lock.is_file())
            return delta

        with patch.object(sync, "inventory_delta", side_effect=concurrent_delta):
            self.assertEqual(self.run_cli(), 0)
        self.assertIn(other, self.inventory.read_text(encoding="utf-8"))
        self.assertIn("- `roadmap-runner` -", self.inventory.read_text(encoding="utf-8"))
        self.assertFalse(lock.exists())
        self.inventory.write_bytes(b"")
        with patch.object(sync, "replace_bytes", side_effect=OSError("index failed")):
            self.assertEqual(self.run_cli(), 1)
        self.assertFalse(lock.exists())

    def test_parent_rechecked_between_mkdir_and_write(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        dest = self.skill / "templates/stage_prompt.md"
        dest.write_bytes(b"unchanged")
        real_kind = sync.entry_kind
        swapped = False
        real_mkdir = Path.mkdir

        def mkdir(path, *args, **kwargs):
            nonlocal swapped
            real_mkdir(path, *args, **kwargs)
            swapped = path == dest.parent

        def kind(path):
            return "junction" if swapped and path == dest.parent else real_kind(path)

        with patch.object(Path, "mkdir", mkdir), patch.object(sync, "entry_kind", side_effect=kind):
            self.assertEqual(self.run_cli(), 1)
        self.assertIn("不是常规目录", self.output.getvalue())
        self.assertEqual(dest.read_bytes(), b"unchanged")

    def test_target_selection_and_invalid_skill_names(self) -> None:
        with patch.dict(os.environ, {"AGENT_SKILLS_REPO": ""}):
            self.assertEqual(sync.main([]), 1)
        with patch.dict(os.environ, {"AGENT_SKILLS_REPO": str(self.repo)}):
            self.assertEqual(sync.main(["--skill-name", "custom"]), 0)
        self.assertTrue((self.repo / "custom/SKILL.md").is_file())
        before = snapshot(self.base)
        for name in ("..", "../outside", ".git", str(self.base)):
            self.assertEqual(self.run_cli("--skill-name", name), 1)
        self.assertEqual(snapshot(self.base), before)

    def test_repairs_type_conflicts_without_writing_through_hardlinks(self) -> None:
        self.skill.mkdir()
        outside = self.base / "keep"
        outside.write_bytes(b"keep")
        os.link(outside, self.skill / "SKILL.md")
        (self.skill / "templates").touch()
        (self.skill / "scripts/run_roadmap.py").mkdir(parents=True)
        self.assertEqual(self.run_cli("--check"), 1)
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli("--check"), 0)
        self.assertEqual(outside.read_bytes(), b"keep")

    def test_directory_case_matches_portable_layout(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        (self.skill / "scripts").rename(self.skill / "Scripts")
        self.assertEqual(self.run_cli("--check"), 1)
        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli("--check"), 0)
        self.assertIn("scripts", [p.name for p in self.skill.iterdir()])

    def test_case_collision_removes_before_write_cross_platform(self) -> None:
        self.assertEqual(self.run_cli(), 0)
        (self.skill / "scripts").rename(self.skill / "Scripts")
        (self.skill / "SKILL.md").rename(self.skill / "skill.md")
        events: list[str] = []
        orig_remove = sync.remove_entries
        orig_replace = sync.replace_bytes

        def track_remove(root: Path, paths: list[str]) -> None:
            if paths:
                events.append(f"remove:{','.join(paths)}")
            orig_remove(root, paths)

        def track_replace(path: Path, data: bytes) -> None:
            events.append(f"write:{path.relative_to(self.skill).as_posix()}")
            orig_replace(path, data)

        with (
            patch.object(sync, "remove_entries", side_effect=track_remove),
            patch.object(sync, "replace_bytes", side_effect=track_replace),
        ):
            self.assertEqual(self.run_cli(), 0)
        self.assertEqual(self.run_cli("--check"), 0)
        self.assertTrue((self.skill / "scripts" / "run_roadmap.py").is_file())
        self.assertTrue((self.skill / "SKILL.md").is_file())
        first_write = next(i for i, item in enumerate(events) if item.startswith("write:"))
        remove_indices = [i for i, item in enumerate(events) if item.startswith("remove:")]
        self.assertTrue(remove_indices)
        self.assertTrue(all(i < first_write for i in remove_indices), events)

    def test_validator_runs_only_after_sync_and_propagates_failure(self) -> None:
        validator = self.repo / "scripts/validate-skills.ps1"
        with patch.object(subprocess, "run") as run:
            self.assertEqual(self.run_cli("--validate"), 1)
            self.assertIn(f"未找到目标仓库校验脚本：{validator}", self.output.getvalue())
            validator.parent.mkdir()
            validator.touch()
            self.assertEqual(self.run_cli("--validate", "--dry-run"), 0)
            self.assertEqual(self.run_cli("--validate", "--check"), 0)
            run.assert_not_called()
            run.return_value.returncode = 3
            self.assertEqual(self.run_cli("--validate"), 1)
            run.assert_called_once_with(["pwsh", "-NoProfile", "-File", str(validator)], cwd=self.repo)


if __name__ == "__main__":
    unittest.main()
