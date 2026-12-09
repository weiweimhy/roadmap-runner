"""roadmap-runner 单元测试与真实临时 Git 仓库故障演练测试。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stdout
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import run_roadmap as rr  # noqa: E402


def _make_valid_payload(
    stage_id: str,
    handoff_doc: str,
    *,
    status: str = "done",
    commit_message: str = "feat(core): 完成阶段实现",
    blocker_reason: str = "",
) -> dict[str, object]:
    return {
        "status": status,
        "stage_id": stage_id,
        "summary": f"已完成 {stage_id} 并通过验证。",
        "handoff_doc": handoff_doc,
        "changed_files": ["src/app.py", handoff_doc, "docs/Roadmap.md"],
        "verify_commands": [{"cmd": "python -c \"print('ok')\"", "passed": True}],
        "commit_message": commit_message,
        "blocker_reason": blocker_reason,
    }


def _wrap_agy_envelope(payload: dict[str, object], total_tokens: int = 1234) -> str:
    return json.dumps(
        {
            "conversation_id": "conv-test-001",
            "status": "SUCCESS",
            "response": "done",
            "duration_seconds": 1.5,
            "num_turns": 2,
            "structured_output": payload,
            "usage": {"input_tokens": 1000, "output_tokens": 234, "total_tokens": total_tokens},
        },
        ensure_ascii=False,
    )


def _sample_handoff_text(stage_id: str) -> str:
    return (
        f"# {stage_id} 阶段交接：功能实现\n\n"
        "- 日期：2026-12-04\n"
        "- 状态：DONE\n\n"
        "## 1. 本阶段结果摘要\n"
        "- 已完成本阶段核心功能与配套测试验证，无未验证假设。\n\n"
        "## 2. 交接给下一阶段\n"
        "- 下一阶段可直接沿用当前接口继续扩展。\n"
    )


class TempGitRepoMixin:
    def create_temp_repo(
        self, roadmap_content: str, branch: str = "feat/auto", *, config: dict | None = None
    ) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)

        self._git(repo, "init", "-b", "main")
        self._git(repo, "config", "user.name", "Roadmap Tester")
        self._git(repo, "config", "user.email", "tester@example.com")

        (repo / "docs" / "specs").mkdir(parents=True, exist_ok=True)
        (repo / "docs" / "architecture.md").write_text("# 架构契约\n\n- 仅标准库\n", encoding="utf-8")
        (repo / "docs" / "specs" / "M1-S1-init.md").write_text("# M1-S1 Spec\n", encoding="utf-8")
        (repo / "docs" / "Roadmap.md").write_text(roadmap_content, encoding="utf-8")
        (repo / "src").mkdir(exist_ok=True)
        (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        if config is not None:
            (repo / ".roadmap-runner.json").write_text(json.dumps(config), encoding="utf-8")

        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-m", "chore: 初始化测试仓库")
        if branch != "main":
            self._git(repo, "checkout", "-b", branch)
        return repo

    def _git(self, repo: Path, *args: str) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return proc.stdout.strip()

    def build_args(self, repo: Path, **overrides: object) -> rr.argparse.Namespace:
        parser = rr.build_arg_parser()
        cli_args = ["--repo", str(repo)]
        args = parser.parse_args(cli_args)
        for key, value in overrides.items():
            setattr(args, key, value)
        return args


class TestParsersAndPolicies(unittest.TestCase):
    def test_parse_roadmap_skips_done_and_cancelled_and_parses_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "docs").mkdir()
            (repo / "docs" / "architecture.md").write_text("# arch\n", encoding="utf-8")
            roadmap = repo / "docs" / "Roadmap.md"
            roadmap.write_text(
                "# Roadmap\n\n"
                "- 全局契约：[architecture.md](architecture.md)\n"
                "- 默认验证命令：`python -m unittest`\n\n"
                "- [x] **M1-S1** 已完成阶段\n"
                "- [-] **M1-S2** 已取消阶段\n"
                "- [ ] **M1-S3** 核心业务 [CHECKPOINT] | Spec：[M1-S3](specs/M1-S3.md) | 验收：`python -c \"assert 1\"`\n",
                encoding="utf-8",
            )
            meta = rr.parse_roadmap(repo, roadmap)
            self.assertEqual(meta.default_verify_cmd, "python -m unittest")
            self.assertEqual(meta.architecture_path, "docs/architecture.md")
            self.assertEqual(meta.next_stage.state, "pending")
            self.assertEqual(meta.next_stage.stage_id, "M1-S3")
            self.assertTrue(meta.next_stage.is_checkpoint)
            self.assertFalse(meta.next_stage.is_plan)
            self.assertEqual(meta.next_stage.spec_path, "docs/specs/M1-S3.md")
            self.assertEqual(meta.next_stage.verify_cmd, 'python -c "assert 1"')

    def test_parse_roadmap_supports_english_keywords(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "docs" / "specs").mkdir(parents=True)
            (repo / "docs" / "arch.md").write_text("# Architecture\n", encoding="utf-8")
            roadmap = repo / "docs" / "Roadmap.md"
            roadmap.write_text(
                "# Project Roadmap\n\n"
                "- Architecture: [arch.md](arch.md)\n"
                "- Default Verify: `pytest -q`\n\n"
                "- [x] **M1-S1** Bootstrap\n"
                "- [ ] **M1-S2** [PLAN] Draft M2 specs | spec: [M1-S2](specs/M1-S2.md) | Verify: `python -m unittest`\n",
                encoding="utf-8",
            )
            meta = rr.parse_roadmap(repo, roadmap)
            self.assertEqual(meta.default_verify_cmd, "pytest -q")
            self.assertEqual(meta.architecture_path, "docs/arch.md")
            self.assertEqual(meta.next_stage.state, "pending")
            self.assertEqual(meta.next_stage.stage_id, "M1-S2")
            self.assertTrue(meta.next_stage.is_plan)
            self.assertFalse(meta.next_stage.is_checkpoint)
            self.assertEqual(meta.next_stage.spec_path, "docs/specs/M1-S2.md")
            self.assertEqual(meta.next_stage.verify_cmd, "python -m unittest")

    def test_parse_roadmap_stops_on_existing_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "docs").mkdir()
            roadmap = repo / "docs" / "Roadmap.md"
            roadmap.write_text(
                "- [!] **M1-S1** 存在歧义阻塞\n"
                "- [ ] **M1-S2** 下一阶段\n",
                encoding="utf-8",
            )
            meta = rr.parse_roadmap(repo, roadmap)
            self.assertEqual(meta.next_stage.state, "blocked_existing")
            self.assertEqual(meta.next_stage.stage_id, "M1-S1")

    def test_is_stage_checked_done_handles_exact_id_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            roadmap = Path(tmp) / "Roadmap.md"
            roadmap.write_text(
                "- [x] **M1-S10** 第十阶段\n"
                "- [ ] **M1-S1** 第一阶段\n",
                encoding="utf-8",
            )
            self.assertTrue(rr.is_stage_checked_done(roadmap, "M1-S10"))
            self.assertFalse(rr.is_stage_checked_done(roadmap, "M1-S1"))

    def test_sensitive_and_forbidden_path_checks(self) -> None:
        paths = [
            ".env",
            "backend/.env.local",
            ".env.example",
            "config/.env.template",
            "certs/server.key",
            "secrets/oauth_creds.json",
            "deploy/prod.yaml",
            "src/main.py",
        ]
        sensitive, forbidden = rr.find_policy_violations(paths, ["deploy/"])
        self.assertEqual(
            sensitive,
            [".env", "backend/.env.local", "certs/server.key", "secrets/oauth_creds.json"],
        )
        self.assertEqual(forbidden, ["deploy/prod.yaml"])

    def test_extract_stage_result_supports_envelope_and_rejects_extra_fields(self) -> None:
        payload = _make_valid_payload("M1-S1", "docs/handoff/M1-S1.md")
        raw = _wrap_agy_envelope(payload, total_tokens=4567)
        parsed, meta, err = rr.extract_stage_result(raw)
        self.assertEqual(err, "")
        self.assertEqual(parsed, payload)
        self.assertEqual(meta["conversation_id"], "conv-test-001")
        self.assertEqual(meta["usage"]["total_tokens"], 4567)

        bad_payload = dict(payload)
        bad_payload["unexpected"] = True
        bad_parsed, _, bad_err = rr.extract_stage_result(_wrap_agy_envelope(bad_payload))
        self.assertIsNone(bad_parsed)
        self.assertIn("额外字段", bad_err)

    def test_build_agy_command_omits_dash_p_for_stdin_mode(self) -> None:
        cmd = rr.build_agy_command(
            agy_bin="agy",
            schema_path=Path("schema.json"),
            timeout_sec=900,
            mode="accept-edits",
            model="gemini-4-hydrogen-low",
            effort="high",
            dangerously_skip_permissions=False,
        )
        self.assertNotIn("-p", cmd)
        self.assertNotIn("--print", cmd)
        self.assertIn("--output-format", cmd)
        self.assertIn("--json-schema", cmd)
        self.assertIn("--disable-slash-commands", cmd)


class TestRepoConfig(TempGitRepoMixin, unittest.TestCase):
    ROADMAP = "- [ ] **M1-S1** 初始阶段\n- [ ] **M1-S2** 后续阶段\n"
    CONFIG = {
        "max_stages": 1, "timeout": 47, "mode": "auto", "model": "test-model", "effort": "high",
        "default_verify_cmd": "repo-check", "forbid_paths": ["deploy/", "migrations/"],
        "protected_branches": ["release"], "allow_branches": ["feat/*", "chore/*"],
    }

    def finish_stage(self, repo: Path, *_args: object) -> rr.ProcessResult:
        roadmap = repo / "docs" / "Roadmap.md"
        roadmap.write_text(self.ROADMAP.replace("[ ]", "[x]", 1), encoding="utf-8")
        handoff = "docs/handoff/M1-S1.md"
        (repo / handoff).parent.mkdir()
        (repo / handoff).write_text(_sample_handoff_text("M1-S1"), encoding="utf-8")
        return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload("M1-S1", handoff)), "")

    def test_runtime_uses_config_without_cli(self) -> None:
        repo = self.create_temp_repo(self.ROADMAP, config=self.CONFIG)
        args = self.build_args(repo)
        del args.config  # 旧调用方构造的 Namespace 不含新参数

        def worker(repo, cmd, prompt, timeout, env):
            self.assertEqual(timeout, 47)
            for flag, expected in [
                ("--mode", "auto"), ("--model", "test-model"), ("--effort", "high"),
                ("--print-timeout", "47s"),
            ]:
                self.assertEqual(cmd[cmd.index(flag) + 1], expected)
            return self.finish_stage(repo)

        verify_calls = []

        def verify(_repo, cmd, timeout):
            verify_calls.append((cmd, timeout))
            return rr.ProcessResult(0, "", "")

        code, report = rr.run_roadmap_pipeline(args, agy_executor=worker, verify_executor=verify)
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual(report["overall_status"], "max_stages_reached")
        self.assertEqual(len(report["stages_committed"]), 1)
        self.assertEqual(verify_calls, [("repo-check", 47)])
        self.assertEqual(Path(report["config_path"]), repo / ".roadmap-runner.json")

    def test_explicit_cli_overrides_and_forbidden_union(self) -> None:
        args = rr.build_arg_parser().parse_args([
            "--roadmap", "cli.md", "--max-stages", "50", "--timeout", "1200",
            "--max-duration", "2h30m", "--max-tokens", "500000", "--mode", "plan",
            "--model", "cli-model", "--effort", "low", "--forbid-path", "deploy/",
            "--forbid-path", "tools/",
        ])
        merged = rr.merge_runtime_config(
            args,
            {**self.CONFIG, "roadmap": "repo.md", "max_duration": 600, "max_tokens": 1000},
        )
        self.assertEqual((merged.roadmap, merged.max_stages, merged.timeout), ("cli.md", 50, 1200))
        self.assertEqual((merged.max_duration, merged.max_tokens), (9000, 500000))
        self.assertEqual((merged.mode, merged.model, merged.effort), ("plan", "cli-model", "low"))
        self.assertEqual(merged.forbid_path, ["deploy/", "migrations/", "tools/"])

        disable_args = rr.build_arg_parser().parse_args(["--max-duration", "none", "--max-tokens", "0"])
        disabled = rr.merge_runtime_config(disable_args, {"max_duration": 3600, "max_tokens": 5000})
        self.assertIsNone(disabled.max_duration)
        self.assertIsNone(disabled.max_tokens)

    def test_parse_duration_seconds(self) -> None:
        self.assertEqual(rr.parse_duration_seconds(3600), 3600)
        self.assertEqual(rr.parse_duration_seconds("14400"), 14400)
        self.assertEqual(rr.parse_duration_seconds("4h"), 14400)
        self.assertEqual(rr.parse_duration_seconds("90m"), 5400)
        self.assertEqual(rr.parse_duration_seconds("2h30m15s"), 9015)
        self.assertIsNone(rr.parse_duration_seconds("none", allow_disable=True))
        self.assertIsNone(rr.parse_duration_seconds(0, allow_disable=True))
        for bad in (0, -10, True, "", "abc", "1h2h", "0h"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rr.parse_duration_seconds(bad)

    def test_verify_cmd_precedence(self) -> None:
        meta = rr.RoadmapMeta(default_verify_cmd="header")
        stage = rr.StageInfo("pending", verify_cmd="inline")
        self.assertEqual(rr.resolve_verify_cmd("none", stage, meta, "config"), "")
        self.assertEqual(rr.resolve_verify_cmd("cli", stage, meta, "config"), "cli")
        self.assertEqual(rr.resolve_verify_cmd(None, stage, meta, "config"), "inline")
        stage.verify_cmd = ""
        self.assertEqual(rr.resolve_verify_cmd(None, stage, meta, "config"), "header")

    def test_dry_run_config_sources_and_display(self) -> None:
        repo = self.create_temp_repo(self.ROADMAP)
        (repo / "tasks.md").write_text("- [ ] **X1** 配置指定的阶段\n", encoding="utf-8")
        config = {"roadmap": "tasks.md", "default_verify_cmd": "repo-check"}
        default_path = repo / ".roadmap-runner.json"
        custom_path = repo / "docs" / "custom.json"
        for path in (default_path, custom_path):
            path.write_text(json.dumps(config), encoding="utf-8")
        for option, expected in [(None, default_path), ("docs/custom.json", custom_path),
                                 (str(custom_path), custom_path)]:
            with self.subTest(option=option):
                args = self.build_args(repo, dry_run=True, config=option)
                code, report = rr.run_roadmap_pipeline(args)
                self.assertEqual(code, 0, report["stopped_reason"])
                self.assertEqual(Path(report["config_path"]), expected)
                self.assertEqual(report["roadmap"], "tasks.md")
                self.assertEqual(report["next_stage"]["stage_id"], "X1")
                self.assertEqual(report["resolved_verify_cmd"], "repo-check")
                output = io.StringIO()
                with redirect_stdout(output):
                    rr.print_summary(report)
                self.assertIn("tasks.md", output.getvalue())
                self.assertIn("repo-check", output.getvalue())

    def test_max_duration_stops_gracefully_between_stages(self) -> None:
        repo = self.create_temp_repo(self.ROADMAP, config={"max_stages": 10, "max_duration": "1h"})
        now = [100.0]

        def clock() -> float:
            return now[0]

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            now[0] += 3650.0
            return self.finish_stage(repo_path)

        code, report = rr.run_roadmap_pipeline(
            self.build_args(repo), agy_executor=worker, clock_fn=clock
        )
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual(report["overall_status"], "max_duration_reached")
        self.assertEqual(report["stopped_stage_id"], "M1-S2")
        self.assertEqual(len(report["stages_committed"]), 1)
        self.assertGreaterEqual(report["elapsed_seconds"], 3650.0)

    def test_max_tokens_stops_gracefully_and_prefers_all_done(self) -> None:
        repo = self.create_temp_repo(self.ROADMAP, config={"max_stages": 10, "max_tokens": 1000})
        code, report = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=self.finish_stage)
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual(report["overall_status"], "max_tokens_reached")
        self.assertEqual(report["stopped_stage_id"], "M1-S2")
        self.assertEqual(len(report["stages_committed"]), 1)

        # 仅剩 1 阶段且跑完后恰好全部完成时，应报 all_done 而非 max_tokens_reached
        single_repo = self.create_temp_repo(
            "- [ ] **M1-S1** 唯一阶段\n", config={"max_stages": 5, "max_tokens": 500}
        )

        def finish_single(repo_path: Path, *_args: object) -> rr.ProcessResult:
            (repo_path / "docs" / "Roadmap.md").write_text("- [x] **M1-S1** 唯一阶段\n", encoding="utf-8")
            handoff = "docs/handoff/M1-S1.md"
            (repo_path / handoff).parent.mkdir(exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text("M1-S1"), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload("M1-S1", handoff), 1200), "")

        code2, report2 = rr.run_roadmap_pipeline(self.build_args(single_repo), agy_executor=finish_single)
        self.assertEqual(code2, 0, report2["stopped_reason"])
        self.assertEqual(report2["overall_status"], "all_done")

    def test_cli_budget_disable_overrides_repo_config(self) -> None:
        repo = self.create_temp_repo(
            self.ROADMAP, config={"max_stages": 1, "max_duration": 10, "max_tokens": 100}
        )
        now = [0.0]

        def clock() -> float:
            return now[0]

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            now[0] += 500.0
            roadmap = repo_path / "docs" / "Roadmap.md"
            text = roadmap.read_text(encoding="utf-8")
            stage_id = "M1-S1" if "- [ ] **M1-S1**" in text else "M1-S2"
            roadmap.write_text(text.replace(f"- [ ] **{stage_id}**", f"- [x] **{stage_id}**", 1), encoding="utf-8")
            handoff = f"docs/handoff/{stage_id}.md"
            (repo_path / handoff).parent.mkdir(exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text(stage_id), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(stage_id, handoff), 2000), "")

        args = self.build_args(repo, max_stages=10, max_duration="none", max_tokens=0)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=worker, clock_fn=clock)
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual(report["overall_status"], "all_done")
        self.assertEqual(len(report["stages_committed"]), 2)

    def test_invalid_config_fails_preflight_even_in_dry_run(self) -> None:
        repo = self.create_temp_repo(self.ROADMAP)
        path = repo / ".roadmap-runner.json"
        self.assertEqual(rr.load_repo_config(repo), ({}, ""))
        args = self.build_args(repo, dry_run=True, config=".roadmap-runner.json")
        code, report = rr.run_roadmap_pipeline(args)
        self.assertEqual(code, 1)
        self.assertIn("配置文件不存在", report["stopped_reason"])
        args.config = None
        for raw, reason in [
            ("{", "JSON"), ("[]", "顶层"), ('{"typo": true}', "未知字段"),
            ('{"max_stages": true}', "max_stages"), ('{"max_stages": 51}', "max_stages"),
            ('{"timeout": false}', "timeout"), ('{"timeout": 0}', "timeout"),
            ('{"max_duration": 0}', "max_duration"), ('{"max_duration": false}', "max_duration"),
            ('{"max_duration": "bad"}', "max_duration"), ('{"max_duration": "1h2h"}', "max_duration"),
            ('{"max_tokens": 0}', "max_tokens"), ('{"max_tokens": true}', "max_tokens"),
            ('{"max_tokens": -5}', "max_tokens"),
            ('{"forbid_paths": "deploy/"}', "forbid_paths"), ('{"allow_branches": [""]}', "allow_branches"),
            ('{"protected_branches": [1]}', "protected_branches"), ('{"mode": []}', "mode"),
            ('{"effort": "fast"}', "effort"), ('{"default_verify_cmd": null}', "default_verify_cmd"),
            ('{"roadmap": ""}', "roadmap"), ('{"model": " "}', "model"),
        ]:
            with self.subTest(raw=raw):
                path.write_text(raw, encoding="utf-8")
                code, report = rr.run_roadmap_pipeline(args)
                self.assertEqual(code, 1)
                self.assertIn(reason, report["stopped_reason"])
                self.assertEqual(report["log_files"], [])

    def test_branch_policy_rechecked_before_commit(self) -> None:
        for target, reason in [("release", "受保护分支"), ("Feat/new", "feat/*, chore/*"),
                               ("main", "白名单")]:
            with self.subTest(target=target):
                repo = self.create_temp_repo(self.ROADMAP, branch="chore/start", config=self.CONFIG)
                head = self._git(repo, "rev-parse", "HEAD")
                args = self.build_args(repo, allow_main=True)

                def switch_branch(_repo, _cmd, _timeout):
                    if target == "main":
                        self._git(repo, "switch", target)
                    else:
                        self._git(repo, "switch", "-c", target)
                    return rr.ProcessResult(0, "", "")

                code, report = rr.run_roadmap_pipeline(
                    args, agy_executor=self.finish_stage, verify_executor=switch_branch
                )
                self.assertEqual(code, 1)
                self.assertIn("提交前门禁", report["stopped_reason"])
                self.assertIn(reason, report["stopped_reason"])
                self.assertEqual(self._git(repo, "rev-parse", "HEAD"), head)

                # 同一分支再次启动，必须在调用 worker 之前因同一策略拦截。
                code, report = rr.run_roadmap_pipeline(args, agy_executor=self.fail)
                self.assertEqual(code, 1)
                self.assertIn(reason, report["stopped_reason"])
                self.assertEqual(report["log_files"], [])


class TestPipelineAndFailureDrills(TempGitRepoMixin, unittest.TestCase):
    STANDARD_ROADMAP = (
        "# 测试项目 Roadmap\n\n"
        "- 全局契约：[architecture.md](architecture.md)\n"
        "- 默认验证命令：`python -c \"import sys; sys.exit(0)\"`\n\n"
        "- [ ] **M1-S1** 基础模块实现 | Spec：[M1-S1](specs/M1-S1-init.md)\n"
        "- [ ] **M1-S2** 核心闭环 [CHECKPOINT] | 验收：`python -c \"print('ok')\"`\n"
        "- [ ] **M1-S3** 后续打磨\n"
    )

    def test_dry_run_renders_prompt_without_calling_agy(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)
        called = False

        def fake_agy(*_args: object) -> rr.ProcessResult:
            nonlocal called
            called = True
            raise AssertionError("dry-run 不得调用 agy")

        args = self.build_args(repo, dry_run=True)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=fake_agy)
        self.assertEqual(code, 0)
        self.assertFalse(called)
        self.assertEqual(report["overall_status"], "dry_run")
        self.assertIn("M1-S1", report["rendered_prompt"])
        self.assertIn("docs/specs/M1-S1-init.md", report["rendered_prompt"])

    def test_happy_path_commits_and_pauses_at_checkpoint(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)
        seen_envs: list[str] = []

        def fake_agy(
            work_repo: Path,
            _cmd: list[str],
            prompt: str,
            _timeout: int,
            env: dict[str, str],
        ) -> rr.ProcessResult:
            seen_envs.append(env.get("ROADMAP_RUNNER_ACTIVE", ""))
            stage_id = "M1-S1" if "阶段编号：M1-S1" in prompt else "M1-S2"
            handoff_rel = f"docs/handoff/{stage_id}-done.md"
            (work_repo / handoff_rel).parent.mkdir(parents=True, exist_ok=True)
            (work_repo / handoff_rel).write_text(_sample_handoff_text(stage_id), encoding="utf-8")
            (work_repo / "src" / f"{stage_id}.py").write_text("OK = True\n", encoding="utf-8")

            roadmap_file = work_repo / "docs" / "Roadmap.md"
            content = roadmap_file.read_text(encoding="utf-8")
            roadmap_file.write_text(
                content.replace(f"- [ ] **{stage_id}**", f"- [x] **{stage_id}**"),
                encoding="utf-8",
            )
            payload = _make_valid_payload(
                stage_id,
                handoff_rel,
                commit_message=f"feat(stage): 完成 {stage_id}",
            )
            return rr.ProcessResult(returncode=0, stdout=_wrap_agy_envelope(payload), stderr="")

        args = self.build_args(repo, max_stages=5)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=fake_agy)
        self.assertEqual(code, 0)
        self.assertEqual(report["overall_status"], "checkpoint_paused")
        self.assertEqual(len(report["stages_committed"]), 2)
        self.assertEqual(seen_envs, ["1", "1"])
        self.assertEqual(rr.get_changed_files(repo), [])

        last_commit_msg = self._git(repo, "log", "-1", "--pretty=%B")
        self.assertIn("feat(stage): 完成 M1-S2", last_commit_msg)
        self.assertIn("Stage: M1-S2", last_commit_msg)
        self.assertIn("Handoff: docs/handoff/M1-S2-done.md", last_commit_msg)
        self.assertIn("Runner: roadmap-runner", last_commit_msg)

        # 确认锁文件已清理
        self.assertFalse((rr.get_git_dir(repo) / "roadmap-runner.lock").exists())

    def test_drill_1_verify_failure_retries_once_then_stops_without_commit(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)
        prompts_received: list[str] = []

        def fake_agy(
            work_repo: Path,
            _cmd: list[str],
            prompt: str,
            _timeout: int,
            _env: dict[str, str],
        ) -> rr.ProcessResult:
            prompts_received.append(prompt)
            handoff_rel = "docs/handoff/M1-S1-init.md"
            (work_repo / handoff_rel).parent.mkdir(parents=True, exist_ok=True)
            (work_repo / handoff_rel).write_text(_sample_handoff_text("M1-S1"), encoding="utf-8")
            (work_repo / "src" / "broken.py").write_text("BROKEN = True\n", encoding="utf-8")
            roadmap_file = work_repo / "docs" / "Roadmap.md"
            roadmap_file.write_text(
                roadmap_file.read_text(encoding="utf-8").replace("- [ ] **M1-S1**", "- [x] **M1-S1**"),
                encoding="utf-8",
            )
            payload = _make_valid_payload("M1-S1", handoff_rel)
            return rr.ProcessResult(returncode=0, stdout=_wrap_agy_envelope(payload), stderr="")

        def always_fail_verify(_repo: Path, _cmd: str, _timeout: int) -> rr.ProcessResult:
            return rr.ProcessResult(returncode=1, stdout="", stderr="AssertionError: expected 2 got 1")

        before_head = self._git(repo, "rev-parse", "HEAD")
        args = self.build_args(repo, max_stages=1)
        code, report = rr.run_roadmap_pipeline(
            args,
            agy_executor=fake_agy,
            verify_executor=always_fail_verify,
        )
        self.assertEqual(code, 1)
        self.assertEqual(len(prompts_received), 2)
        self.assertIn("AssertionError: expected 2 got 1", prompts_received[1])
        self.assertIn("两轮止损", report["stopped_reason"])
        # 严禁提交，改动必须保留在工作区
        self.assertEqual(self._git(repo, "rev-parse", "HEAD"), before_head)
        self.assertTrue(rr.get_changed_files(repo))

    def test_drill_2_existing_blocked_stage_refuses_to_advance(self) -> None:
        blocked_roadmap = (
            "# Roadmap\n\n"
            "- [!] **M1-S1** 存在人工决策阻塞\n"
            "- [ ] **M1-S2** 下一阶段\n"
        )
        repo = self.create_temp_repo(blocked_roadmap)
        args = self.build_args(repo, max_stages=2)
        code, report = rr.run_roadmap_pipeline(
            args,
            agy_executor=lambda *_a: (_ for _ in ()).throw(AssertionError("存在阻塞时不得调用 agy")),
        )
        self.assertEqual(code, 2)
        self.assertEqual(report["overall_status"], "blocked_existing")

    def test_drill_3_sensitive_file_blocks_commit(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)

        def fake_agy_with_secret(
            work_repo: Path,
            _cmd: list[str],
            _prompt: str,
            _timeout: int,
            _env: dict[str, str],
        ) -> rr.ProcessResult:
            handoff_rel = "docs/handoff/M1-S1-init.md"
            (work_repo / handoff_rel).parent.mkdir(parents=True, exist_ok=True)
            (work_repo / handoff_rel).write_text(_sample_handoff_text("M1-S1"), encoding="utf-8")
            # 故意在子目录写入敏感文件，验证 -uall 能抓到
            (work_repo / "nested").mkdir(exist_ok=True)
            (work_repo / "nested" / ".env.local").write_text("SECRET=123\n", encoding="utf-8")
            roadmap_file = work_repo / "docs" / "Roadmap.md"
            roadmap_file.write_text(
                roadmap_file.read_text(encoding="utf-8").replace("- [ ] **M1-S1**", "- [x] **M1-S1**"),
                encoding="utf-8",
            )
            payload = _make_valid_payload("M1-S1", handoff_rel)
            return rr.ProcessResult(returncode=0, stdout=_wrap_agy_envelope(payload), stderr="")

        before_head = self._git(repo, "rev-parse", "HEAD")
        args = self.build_args(repo, max_stages=1)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=fake_agy_with_secret)
        self.assertEqual(code, 1)
        self.assertIn("敏感文件红线", report["stopped_reason"])
        self.assertIn("nested/.env.local", report["stopped_reason"])
        self.assertEqual(self._git(repo, "rev-parse", "HEAD"), before_head)

    def test_drill_4_transient_429_retries_with_dirty_workspace_notice(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)
        sleep_calls: list[float] = []
        prompts: list[str] = []

        def flaky_agy(
            work_repo: Path,
            _cmd: list[str],
            prompt: str,
            _timeout: int,
            _env: dict[str, str],
        ) -> rr.ProcessResult:
            prompts.append(prompt)
            if len(prompts) == 1:
                # 模拟跑到一半写下半成品后遇到 429
                (work_repo / "src" / "partial.py").write_text("# half written\n", encoding="utf-8")
                return rr.ProcessResult(returncode=1, stdout="", stderr="HTTP 429 Too Many Requests")

            handoff_rel = "docs/handoff/M1-S1-init.md"
            (work_repo / handoff_rel).parent.mkdir(parents=True, exist_ok=True)
            (work_repo / handoff_rel).write_text(_sample_handoff_text("M1-S1"), encoding="utf-8")
            (work_repo / "src" / "partial.py").write_text("COMPLETED = True\n", encoding="utf-8")
            roadmap_file = work_repo / "docs" / "Roadmap.md"
            roadmap_file.write_text(
                roadmap_file.read_text(encoding="utf-8").replace("- [ ] **M1-S1**", "- [x] **M1-S1**"),
                encoding="utf-8",
            )
            payload = _make_valid_payload("M1-S1", handoff_rel)
            return rr.ProcessResult(returncode=0, stdout=_wrap_agy_envelope(payload), stderr="")

        args = self.build_args(repo, max_stages=1)
        code, report = rr.run_roadmap_pipeline(
            args,
            agy_executor=flaky_agy,
            sleep_fn=sleep_calls.append,
            jitter_fn=lambda: 0.0,
        )
        self.assertEqual(code, 0)
        self.assertEqual(sleep_calls, [30.0])
        self.assertEqual(len(prompts), 2)
        self.assertIn("重试接续提醒", prompts[1])
        self.assertIn("src/partial.py", prompts[1])
        self.assertEqual(len(report["stages_committed"]), 1)

    def test_drill_5_fatal_auth_and_timeout_do_not_retry(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP)
        calls = 0

        def auth_fail_agy(*_a: object) -> rr.ProcessResult:
            nonlocal calls
            calls += 1
            return rr.ProcessResult(returncode=1, stdout="", stderr="401 Unauthorized: token expired")

        args = self.build_args(repo, max_stages=1)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=auth_fail_agy)
        self.assertEqual(code, 1)
        self.assertEqual(calls, 1)
        self.assertIn("0 重试硬停机", report["stopped_reason"])

        timeout_calls = 0

        def timeout_agy(*_a: object) -> rr.ProcessResult:
            nonlocal timeout_calls
            timeout_calls += 1
            return rr.ProcessResult(returncode=124, stdout="", stderr="timed out", timed_out=True)

        code2, report2 = rr.run_roadmap_pipeline(args, agy_executor=timeout_agy)
        self.assertEqual(code2, 1)
        self.assertEqual(timeout_calls, 1)
        self.assertIn("超时", report2["stopped_reason"])

    def test_protected_branch_and_repo_lock(self) -> None:
        repo = self.create_temp_repo(self.STANDARD_ROADMAP, branch="main")
        args = self.build_args(repo, max_stages=1, allow_main=False)
        code, report = rr.run_roadmap_pipeline(args)
        self.assertEqual(code, 1)
        self.assertIn("受保护分支", report["stopped_reason"])

        # 并发锁测试：存活 PID 拒绝，陈旧 PID 自动清理接管
        git_dir = rr.get_git_dir(repo)
        lock1 = rr.RepoLock(git_dir)
        lock1.acquire()
        try:
            lock2 = rr.RepoLock(git_dir)
            with self.assertRaises(RuntimeError):
                lock2.acquire()
        finally:
            lock1.release()

        # 写入一个不存在的死 PID，验证自动接管
        (git_dir / "roadmap-runner.lock").write_text(
            json.dumps({"pid": 99999999, "started_at": "2020-01-01T00:00:00"}),
            encoding="utf-8",
        )
        lock3 = rr.RepoLock(git_dir)
        with lock3:
            self.assertTrue((git_dir / "roadmap-runner.lock").exists())
        self.assertFalse((git_dir / "roadmap-runner.lock").exists())


class TestBatchOne(TempGitRepoMixin, unittest.TestCase):
    ROADMAP = "- [ ] **A** first\n- [ ] **B** second\n"

    def finish(self, repo, stage="A"):
        roadmap = repo / "docs/Roadmap.md"
        roadmap.write_text(roadmap.read_text(encoding="utf-8").replace(
            f"[ ] **{stage}**", f"[x] **{stage}**"), encoding="utf-8")
        handoff = f"docs/handoff/{stage}.md"
        (repo / handoff).parent.mkdir(exist_ok=True)
        (repo / handoff).write_text(_sample_handoff_text(stage), encoding="utf-8")
        return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(stage, handoff)), "")

    def test_resume_reconciles_preview_and_execution(self):
        repo = self.create_temp_repo(self.ROADMAP)
        result = self.finish(repo)
        args = self.build_args(repo, dry_run=True, max_stages=1)
        code, preview = rr.run_roadmap_pipeline(args)
        self.assertEqual((code, preview["next_stage"]["stage_id"]), (0, "A"))
        self.assertIn("已提前勾选但尚未提交", preview["rendered_prompt"])
        args.dry_run, args.resume_dirty = False, True
        worker = mock.Mock(return_value=result)
        code, report = rr.run_roadmap_pipeline(args, agy_executor=worker)
        self.assertEqual(code, 0, report)
        self.assertIn("已提前勾选但尚未提交", worker.call_args.args[2])
        record, = report["stages_committed"]
        self.assertIsNone(record["verify_passed"])
        self.assertEqual(record["verify_status"], "skipped")

    def test_verify_side_effects_rechecked_before_commit(self):
        for action, expected in (("secret", "敏感文件"), ("handoff", "过短"), ("uncheck", "尚未勾选"),
                                 ("extra", "越界勾选"), ("branch", "启动分支"), ("head", "HEAD"),
                                 ("forbidden", "禁改目录")):
            with self.subTest(action=action):
                repo = self.create_temp_repo(self.ROADMAP)
                args = self.build_args(repo, verify_cmd="check", forbid_path=["deploy"])
                def verify(*_args):
                    roadmap = repo / "docs/Roadmap.md"
                    if action == "secret":
                        (repo / ".envrc").touch()
                    elif action == "handoff":
                        (repo / "docs/handoff/A.md").write_bytes(b"")
                    elif action == "uncheck":
                        roadmap.write_text(self.ROADMAP, encoding="utf-8")
                    elif action == "extra":
                        roadmap.write_text(self.ROADMAP.replace("[ ]", "[x]"), encoding="utf-8")
                    elif action == "branch":
                        self._git(repo, "switch", "-c", "other")
                    elif action == "head":
                        self._git(repo, "commit", "--allow-empty", "-m", "unexpected")
                    else:
                        (repo / "deploy").touch()
                    return rr.ProcessResult(0, "", "")
                code, report = rr.run_roadmap_pipeline(args, agy_executor=lambda *_: self.finish(repo),
                                                       verify_executor=verify)
                self.assertEqual(code, 1)
                self.assertIn(expected, report["stopped_reason"])
                self.assertEqual(report["stages_committed"], [])

    def test_worker_cannot_finish_other_stages_or_reuse_handoff(self):
        for action, expected in (("all_done", "all_done"), ("extra", "越界勾选"),
                                 ("old", "不属于本阶段"), ("commit", "HEAD")):
            with self.subTest(action=action):
                repo = self.create_temp_repo(self.ROADMAP)
                old = repo / "docs/old.md"
                old.write_text(_sample_handoff_text("old"), encoding="utf-8")
                self._git(repo, "add", ".")
                self._git(repo, "commit", "-m", "previous handoff")
                def worker(*_args):
                    self.finish(repo)
                    if action == "commit":
                        self._git(repo, "commit", "--allow-empty", "-m", "worker")
                    if action == "extra":
                        self.finish(repo, "B")
                    handoff = "docs/old.md" if action == "old" else "docs/handoff/A.md"
                    status = "all_done" if action == "all_done" else "done"
                    return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(
                        "A", handoff, status=status)), "")
                code, report = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=worker)
                self.assertEqual(code, 1)
                self.assertIn(expected, report["stopped_reason"])

    def test_initial_commands_and_previous_committed_handoff(self):
        roadmap = "默认验证命令：`original`\n" + self.ROADMAP.replace("second", "second 验收：`inline`")
        repo = self.create_temp_repo(roadmap)
        def worker(repo, _cmd, prompt, *_args):
            path = repo / "docs/Roadmap.md"
            if "[x] **A**" not in path.read_text(encoding="utf-8"):
                path.write_text(roadmap.replace("original", "changed").replace("inline", "changed")
                                + "- [ ] **C** third\n", encoding="utf-8")
                result = self.finish(repo)
                decoy = repo / "docs/handoff/newest.md"
                decoy.touch()
                os.utime(decoy, (2000000000, 2000000000))
                return result
            if "[x] **B**" not in path.read_text(encoding="utf-8"):
                self.assertIn("docs/handoff/A.md", prompt)
                self.assertNotIn("docs/handoff/newest.md", prompt)
                return self.finish(repo, "B")
            return self.finish(repo, "C")
        verify = mock.Mock(return_value=rr.ProcessResult(0, "", ""))
        code, report = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=worker, verify_executor=verify)
        self.assertEqual(code, 0, report)
        self.assertEqual([c.args[1] for c in verify.call_args_list], ["original", "inline", "original"])
        self.assertTrue(all(r["verify_status"] == "passed" for r in report["stages_committed"]))

    def test_last_stage_reports_existing_block(self):
        repo = self.create_temp_repo(self.ROADMAP)
        def worker(*_args):
            result = self.finish(repo)
            path = repo / "docs/Roadmap.md"
            path.write_text(path.read_text(encoding="utf-8").replace("[ ]", "[!]"), encoding="utf-8")
            return result
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, max_stages=1), agy_executor=worker)
        self.assertEqual((code, report["overall_status"], report["stopped_stage_id"]), (2, "blocked_existing", "B"))

    def test_repair_evidence_and_stage_retry_budget(self):
        repo = self.create_temp_repo(self.ROADMAP)
        prompts = []
        def worker(_repo, _cmd, prompt, *_args):
            prompts.append(prompt)
            if len(prompts) == 3:
                return self.finish(repo)
            return rr.ProcessResult(1, "", "429")
        sleep = mock.Mock()
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, verify_cmd="check"), agy_executor=worker,
            verify_executor=lambda *_: rr.ProcessResult(1, "", "original stderr"), sleep_fn=sleep, jitter_fn=lambda: 0)
        self.assertEqual(code, 1)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [30, 90, 240])
        self.assertEqual(len(prompts), 5)
        self.assertIn("original stderr", prompts[-1])
        self.assertIn("429", prompts[-1])

    def test_failure_classification(self):
        for stdout, stderr, duration, expected in [
            ('{"usage":403,"response":"429"}', "", 0, "fatal_other"), ("", "14032 valueof", 0, "fatal_other"),
            ("HTTP 502", "", 0, "transient"), ("", "eof", 0, "transient"), ("", "401", 0, "fatal_auth"),
            ("", "timed out", 9, "timeout"), ("", "deadline exceeded", 0, "timeout"),
            ("", "--print-timeout expired", 0, "timeout"), ("", "timed out", 1, "transient"),
        ]:
            with self.subTest(stderr=stderr, stdout=stdout):
                proc = rr.ProcessResult(1, stdout, stderr, duration_seconds=duration)
                self.assertEqual(rr.classify_failure(proc, timeout_sec=10), expected)

    def test_preflight_and_path_policy(self):
        repo = self.create_temp_repo(self.ROADMAP)
        for path, options, reason in [(repo / "docs", {}, "仓库根目录"), (repo, {"timeout": 0}, "--timeout"),
                                      (repo, {"roadmap": "../outside"}, "越出仓库")]:
            code, report = rr.run_roadmap_pipeline(self.build_args(path, dry_run=True, **options))
            self.assertEqual(code, 1)
            self.assertIn(reason, report["stopped_reason"])
        self.assertEqual(rr.resolve_doc_relative_path(repo, repo, "../outside"), "")
        self.assertIn("项目受保护", rr.check_branch_policy("main", ["main"], [], True))
        for prefix in [".", "./", "/"]:
            (repo / ".roadmap-runner.json").write_text(json.dumps({"forbid_paths": [prefix]}))
            with self.assertRaisesRegex(ValueError, "forbid_paths"):
                rr.load_repo_config(repo)
        for filename in [".envrc", "sub/.env_prod", ".ENV"]:
            self.assertTrue(rr.is_sensitive_path(filename))
        self.assertFalse(rr.is_sensitive_path(".env.template"))
        with mock.patch.object(rr.os, "name", "nt"):
            self.assertEqual(rr.find_policy_violations(["DePloy/a"], ["deploy", ".", "/"]), ([], ["DePloy/a"]))

    def test_git_status_nul_and_timeout(self):
        output = "R  dest -> new\x00source \x00??  nested\nfile \x00"
        with mock.patch.object(rr, "run_git", return_value=subprocess.CompletedProcess([], 0, output, "")) as git:
            self.assertEqual(rr.get_changed_files(ROOT_DIR), ["dest -> new", "source ", " nested\nfile "])
            self.assertIn("-z", git.call_args.args[1])
        exc = subprocess.TimeoutExpired(["git"], 1, output=b"out", stderr=b"err")
        with mock.patch.object(rr.subprocess, "run", side_effect=exc) as run:
            result = rr.run_git(ROOT_DIR, ["status"])
            self.assertEqual((result.returncode, result.stdout, result.stderr), (124, "out", "err"))
            self.assertEqual(run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def test_lock_owner_and_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = rr.RepoLock(Path(directory))
            with mock.patch.object(os, "link", side_effect=OSError(rr.errno.ENOTSUP, "unsupported")):
                lock.acquire()
            data = json.loads(lock.lock_path.read_bytes())
            self.assertEqual(data["token"], lock.token)
            data["token"] = "another-acquisition"
            lock.lock_path.write_text(json.dumps(data))
            lock.release()
            self.assertTrue(lock.lock_path.exists())
            lock.lock_path.write_text('{"pid":0}')
            gc = lock.lock_path.with_name(".roadmap-runner.lock.gc")
            gc.touch()
            with self.assertRaises(RuntimeError):
                lock.acquire()
            os.utime(gc, (1, 1))
            with lock:
                self.assertEqual(json.loads(lock.lock_path.read_bytes())["pid"], os.getpid())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_pid_access_denied(self):
        with mock.patch.object(os, "name", "posix"), mock.patch.object(os, "kill", side_effect=PermissionError):
            self.assertTrue(rr.is_pid_alive(42))
        kernel = mock.Mock()
        kernel.OpenProcess.return_value = 0
        with mock.patch.object(os, "name", "nt"), mock.patch.object(rr.ctypes, "WinDLL", create=True, return_value=kernel), mock.patch.object(rr.ctypes, "get_last_error", create=True, return_value=5):
            self.assertTrue(rr.is_pid_alive(42))

    def test_process_tree_timeout(self):
        child = mock.MagicMock(pid=42)
        child.communicate.side_effect = [subprocess.TimeoutExpired("cmd", 1), (b"partial", b"error")]
        with mock.patch.object(subprocess, "Popen", return_value=child) as popen, mock.patch.object(
            subprocess, "run") as killtree, mock.patch.object(os, "killpg", create=True) as killpg:
            result = rr.run_verify_command(ROOT_DIR, "check", 1)
            self.assertTrue(result.timed_out)
            self.assertEqual(result.stdout, "partial")
            self.assertIn("error", result.stderr)
            if os.name == "nt":
                self.assertEqual(popen.call_args.kwargs["creationflags"], subprocess.CREATE_NEW_PROCESS_GROUP)
                self.assertIn("/T", killtree.call_args.args[0])
            else:
                self.assertTrue(popen.call_args.kwargs["start_new_session"])
                killpg.assert_called_once_with(42, rr.signal.SIGKILL)
            child.kill.assert_called_once()

    def test_missing_agy_writes_report(self):
        repo = self.create_temp_repo(self.ROADMAP)
        report_path = repo / "report.json"
        with redirect_stdout(io.StringIO()):
            code = rr.main(["--repo", str(repo), "--agy-bin", str(repo / "missing-executable"),
                            "--report-json", str(report_path)])
        report = json.loads(report_path.read_bytes())
        self.assertEqual(code, 1)
        self.assertIn("无法启动进程", report["stopped_reason"])
        self.assertIn("returncode: 127", Path(report["log_files"][0]).read_text(encoding="utf-8"))

    def test_commit_failure_returns_report_instead_of_crashing(self):
        repo = self.create_temp_repo(self.ROADMAP)
        report_path = repo / "out-report.json"
        orig_commit = rr.commit_stage_changes
        calls = 0

        def flaky_commit(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("git commit 失败：pre-commit hook rejected")
            return orig_commit(*args, **kwargs)

        def fake_run_process(work_repo, _cmd, _timeout, *, prompt=None, env=None):
            stage = "A" if "阶段编号：A" in (prompt or "") else "B"
            return self.finish(work_repo, stage)

        with (
            mock.patch.object(rr, "run_process", side_effect=fake_run_process),
            mock.patch.object(rr, "commit_stage_changes", side_effect=flaky_commit),
            redirect_stdout(io.StringIO()),
        ):
            code = rr.main(["--repo", str(repo), "--max-stages", "2", "--report-json", str(report_path)])
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(code, 1)
        self.assertEqual(report["overall_status"], "failed")
        self.assertEqual(len(report["stages_committed"]), 1)
        self.assertEqual(report["stages_committed"][0]["stage_id"], "A")
        self.assertEqual(report["stopped_stage_id"], "B")
        self.assertIn("pre-commit hook rejected", report["stopped_reason"])

    def test_verify_command_injects_utf8_io_encoding(self):
        repo = self.create_temp_repo(self.ROADMAP)
        clean_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        cmd = f'"{sys.executable}" -c "print(\'中文验证输出\')"'
        with mock.patch.dict(os.environ, clean_env, clear=True):
            result = rr.run_verify_command(repo, cmd, timeout_sec=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("中文验证输出", result.stdout)
        self.assertNotIn("\ufffd", result.stdout)

    def test_forbid_paths_reject_leading_slash_and_traversal(self):
        repo = self.create_temp_repo(self.ROADMAP)
        for bad in ("/deploy/", "../outside", "deploy/../secret", "C:/deploy"):
            with self.subTest(bad=bad):
                (repo / ".roadmap-runner.json").write_text(json.dumps({"forbid_paths": [bad]}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "forbid_paths"):
                    rr.load_repo_config(repo)
                (repo / ".roadmap-runner.json").unlink()
                code, report = rr.run_roadmap_pipeline(self.build_args(repo, dry_run=True, forbid_path=[bad]))
                self.assertEqual(code, 1)
                self.assertIn("--forbid-path", report["stopped_reason"])
        self.assertEqual(
            rr.find_policy_violations(["deploy/sub/a.yaml"], ["./deploy//sub/"]),
            ([], ["deploy/sub/a.yaml"]),
        )

    def test_handoff_path_canonicalized_and_rejects_symlink(self):
        repo = self.create_temp_repo(self.ROADMAP)

        def worker(work_repo, *_args):
            self.finish(work_repo, "A")
            payload = _make_valid_payload("A", "docs//handoff/../handoff/A.md")
            return rr.ProcessResult(0, _wrap_agy_envelope(payload), "")

        code, report = rr.run_roadmap_pipeline(self.build_args(repo, max_stages=1), agy_executor=worker)
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual(report["stages_committed"][0]["handoff_doc"], "docs/handoff/A.md")

        with mock.patch.object(Path, "is_symlink", return_value=True):
            ok, msg = rr.validate_handoff_file(repo, "docs/handoff/A.md")
        self.assertFalse(ok)
        self.assertIn("符号链接", msg)

    def test_extract_stage_result_error_response_and_null_structured_output(self):
        valid = _make_valid_payload("A", "docs/handoff/A.md")
        null_env = json.dumps({"status": "SUCCESS", "structured_output": None, "response": json.dumps(valid)})
        parsed, _, err = rr.extract_stage_result(null_env)
        self.assertEqual(err, "")
        self.assertEqual(parsed, valid)

        repo = self.create_temp_repo(self.ROADMAP)
        calls = 0

        def auth_error_in_response(*_args):
            nonlocal calls
            calls += 1
            return rr.ProcessResult(0, json.dumps({"status": "ERROR", "response": "401 Unauthorized"}), "")

        code, report = rr.run_roadmap_pipeline(self.build_args(repo, max_stages=1), agy_executor=auth_error_in_response)
        self.assertEqual(code, 1)
        self.assertEqual(calls, 1)
        self.assertIn("0 重试硬停机", report["stopped_reason"])

        calls = 0

        def generic_error_exit_zero(*_args):
            nonlocal calls
            calls += 1
            return rr.ProcessResult(0, json.dumps({"status": "ERROR", "error": "internal runtime error"}), "")

        code2, report2 = rr.run_roadmap_pipeline(self.build_args(repo, max_stages=1), agy_executor=generic_error_exit_zero)
        self.assertEqual(code2, 1)
        self.assertEqual(calls, 1)
        self.assertIn("fatal_other", report2["stopped_reason"])

    def test_resume_dirty_locks_verify_baseline_from_head_and_blocks_detached_head(self):
        roadmap = "默认验证命令：`orig-default`\n- [ ] **A** first | 验收：`orig-a`\n- [ ] **B** second | 验收：`orig-b`\n"
        repo = self.create_temp_repo(roadmap)
        # 模拟上一轮脏工作区篡改默认和行内验证命令（但未提交）
        (repo / "docs/Roadmap.md").write_text(
            "默认验证命令：`tampered`\n- [ ] **A** first | 验收：`tampered-a`\n- [ ] **B** second | 验收：`tampered-b`\n",
            encoding="utf-8",
        )
        verify = mock.Mock(return_value=rr.ProcessResult(0, "", ""))

        def worker(work_repo, _cmd, prompt, *_args):
            stage = "A" if "阶段编号：A" in prompt else "B"
            return self.finish(work_repo, stage)

        code, report = rr.run_roadmap_pipeline(
            self.build_args(repo, resume_dirty=True, max_stages=2),
            agy_executor=worker,
            verify_executor=verify,
        )
        self.assertEqual(code, 0, report["stopped_reason"])
        self.assertEqual([c.args[1] for c in verify.call_args_list], ["orig-a", "orig-b"])

        # detached HEAD 必须被拦截
        self._git(repo, "checkout", "--detach", "HEAD")
        code2, report2 = rr.run_roadmap_pipeline(self.build_args(repo, max_stages=1), agy_executor=self.fail)
        self.assertEqual(code2, 1)
        self.assertIn("detached HEAD", report2["stopped_reason"])


class TestRoadmapLint(TempGitRepoMixin, unittest.TestCase):
    def test_lint_passes_valid_roadmap_and_ignores_fenced_code_blocks(self) -> None:
        roadmap = (
            "# 项目演进 Roadmap\n\n"
            "- 全局契约：[architecture.md](architecture.md)\n"
            "- 默认验证命令：`python -m unittest discover -s tests -v`\n\n"
            "```markdown\n"
            "- [ ] M0-BAD 代码块内的示例不应误报\n"
            "```\n\n"
            "- [x] **M1-S1** 已完成初始化 | 交接：[M1-S1](handoff/M1-S1.md)\n"
            "- [ ] **M1-S2** 核心实现 | Spec：[M1-S1](specs/M1-S1-init.md) | 验收：`python -c \"assert 1\"`\n"
            "- [ ] **M1-S3** [CHECKPOINT] 完成集成测试并等待人工验收\n"
            "- [ ] **M2-P0** [PLAN] 细化 M2 施工图\n"
        )
        repo = self.create_temp_repo(roadmap, branch="main")
        # 即便在 main 分支且工作区有未提交修改，--lint 也必须允许只读运行
        (repo / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = rr.main(["--repo", str(repo), "--lint"])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("0 个错误，0 个警告（通过）", buf.getvalue())

    def test_lint_reports_hard_errors_with_accurate_line_numbers(self) -> None:
        roadmap = (
            "# Roadmap\n"
            "- 全局契约：[missing.md](missing.md)\n"
            "- 默认验证命令：pytest -q\n"
            "- [x] **M1-S1** 已完成\n"
            "- [ ] M1-S2 漏加粗\n"
            "- [ ] **M1-S3:** 冒号在星号内\n"
            "- [ ] **阶段四** 中文 ID\n"
            "- [ ] **M1-S1** 与已完成重复的 ID | [checkpoint] | Spec: docs/specs/a.md | 验收: pytest\n"
            "- [ ] **M1-S5** 断链 Spec | Spec：[nope](specs/nope.md) | 验收：`pytest`\n"
            "- [ ] **M1-S6** 越界 Spec | Spec：[out](../../outside.md) | 验收：`pytest`\n"
            "- [!] **M1-S7** 阻塞任务\n"
        )
        repo = self.create_temp_repo(roadmap)
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 1)
        self.assertEqual(report["overall_status"], "lint_failed")
        issues = report["lint"]["issues"]
        by_code = {(item["code"], item["line"]): item["severity"] for item in issues}

        self.assertEqual(by_code[("missing_arch_file", 2)], "error")
        self.assertEqual(by_code[("invalid_default_verify_syntax", 3)], "error")
        self.assertEqual(by_code[("malformed_stage_line", 5)], "error")
        self.assertEqual(by_code[("malformed_stage_line", 6)], "error")
        self.assertEqual(by_code[("malformed_stage_line", 7)], "error")
        self.assertEqual(by_code[("duplicate_stage_id", 8)], "error")
        self.assertEqual(by_code[("invalid_flag_case", 8)], "error")
        self.assertEqual(by_code[("invalid_spec_syntax", 8)], "error")
        self.assertEqual(by_code[("invalid_verify_syntax", 8)], "error")
        self.assertEqual(by_code[("missing_spec_file", 9)], "error")
        self.assertEqual(by_code[("spec_outside_repo", 10)], "error")
        self.assertEqual(by_code[("blocked_stage", 11)], "error")
        self.assertEqual(report["lint"]["summary"]["malformed"], 3)
        self.assertEqual(report["lint"]["summary"]["blocked"], 1)

    def test_lint_reports_warnings_and_respects_config_verify_cmd(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- [ ] **M1-S1** 实现表单并在真机截图核对 | 验证：`pytest`\n"
            "  - Spec: [M1-S1](specs/M1-S1-init.md)\n"
            "  - 验收：`pytest`\n"
            "- [~] **M1-S2** 未知标记\n"
        )
        repo = self.create_temp_repo(roadmap)
        (repo / "docs" / "architecture.md").unlink()
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 0)
        self.assertEqual(report["overall_status"], "lint_passed")
        codes = {item["code"] for item in report["lint"]["issues"]}
        self.assertIn("unsupported_verify_label", codes)
        self.assertIn("missing_verify_cmd", codes)
        self.assertIn("possible_manual_stage", codes)
        self.assertIn("multiline_stage_metadata", codes)
        self.assertIn("unknown_checkbox_mark", codes)
        self.assertIn("missing_architecture_doc", codes)

        # 配置项目默认验证命令后，missing_verify_cmd 告警自动消失
        (repo / ".roadmap-runner.json").write_text(
            json.dumps({"default_verify_cmd": "pytest -q"}),
            encoding="utf-8",
        )
        code2, report2 = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code2, 0)
        codes2 = {item["code"] for item in report2["lint"]["issues"]}
        self.assertNotIn("missing_verify_cmd", codes2)

    def test_lint_warns_when_no_stages_found(self) -> None:
        roadmap = "# Roadmap\n\n## M1 初始化\n\n1. 先写代码\n2. 再写测试\n"
        repo = self.create_temp_repo(roadmap)
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 0)
        codes = {item["code"] for item in report["lint"]["issues"]}
        self.assertIn("no_stages_found", codes)

    def test_dry_run_surfaces_lint_errors_even_when_falling_back_to_all_done(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest`\n\n"
            "- [ ] M1-S1 漏加粗导致被静默忽略\n"
        )
        repo = self.create_temp_repo(roadmap)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = rr.main(["--repo", str(repo), "--dry-run"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("status=all_done", out)
        self.assertIn("[LINT-ERROR]", out)
        self.assertIn("malformed_stage_line", out)

    def test_dry_run_prints_lint_warnings_alongside_prompt_preview(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- [ ] **M1-S1** 缺少验证命令且子项写了验收\n"
            "  - 验收：`pytest`\n"
        )
        repo = self.create_temp_repo(roadmap)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = rr.main(["--repo", str(repo), "--dry-run"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("[DRY-RUN] 下一阶段: M1-S1", out)
        self.assertIn("[LINT-WARN]", out)
        self.assertIn("multiline_stage_metadata", out)

    def test_fenced_code_blocks_ignored_consistently_across_parser_gate_and_lint(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "```markdown\n"
            "- 默认验证命令：`fake-cmd`\n"
            "- [!] **BLOCKED-EX** 代码块里的阻塞示例不应生效\n"
            "- [ ] **EXAMPLE** 代码块里的待办示例不应被调度\n"
            "- [x] **M1-S1** 代码块里的已完成示例不应骗过门禁\n"
            "```\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **M1-S1** 真实待办阶段\n"
        )
        repo = self.create_temp_repo(roadmap)
        roadmap_path = repo / "docs" / "Roadmap.md"

        meta = rr.parse_roadmap(repo, roadmap_path)
        self.assertEqual(meta.default_verify_cmd, "pytest -q")
        self.assertEqual(meta.next_stage.state, "pending")
        self.assertEqual(meta.next_stage.stage_id, "M1-S1")
        self.assertFalse(rr.is_stage_checked_done(roadmap_path, "M1-S1"))

        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 0, report)
        self.assertEqual(report["lint"]["error_count"], 0)
        self.assertEqual(report["lint"]["summary"]["pending"], 1)
        self.assertEqual(report["lint"]["summary"]["blocked"], 0)

    def test_lint_and_parser_reject_missing_space_trailing_whitespace_and_alt_bullets(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`   `\n"
            "- [x] **S0** 已完成\n"
            "- [ ] **S1**: 冒号紧贴无空格\n"
            "- [ ] **S2**   \n"
            "* [ ] **S3** 使用星号列表符\n"
            "+ [!] **S4** 使用加号列表符\n"
            "- [ ] **S5** 空白反引号 | 验收：`   `\n"
        )
        repo = self.create_temp_repo(roadmap)
        roadmap_path = repo / "docs" / "Roadmap.md"

        meta = rr.parse_roadmap(repo, roadmap_path)
        self.assertEqual(meta.next_stage.stage_id, "S5")

        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 1)
        by_code_line = {
            (item["code"], item["line"]): item["message"]
            for item in report["lint"]["issues"]
            if item["severity"] == "error"
        }
        self.assertIn(("invalid_default_verify_syntax", 3), by_code_line)
        self.assertIn(("malformed_stage_line", 5), by_code_line)
        self.assertIn("空格", by_code_line[("malformed_stage_line", 5)])
        self.assertIn(("malformed_stage_line", 6), by_code_line)
        self.assertIn("缺少任务描述", by_code_line[("malformed_stage_line", 6)])
        self.assertIn(("malformed_stage_line", 7), by_code_line)
        self.assertIn(("malformed_stage_line", 8), by_code_line)
        self.assertIn(("invalid_verify_syntax", 9), by_code_line)

    def test_prior_pending_plan_downgrades_future_missing_spec_to_warning(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **M2-P0** [PLAN] 细化 M2 施工图\n"
            "- [ ] **M2-S1** 实现功能 | Spec：[M2-S1](specs/future-M2-S1.md)\n"
        )
        repo = self.create_temp_repo(roadmap)
        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 0, report)
        self.assertEqual(report["lint"]["error_count"], 0)
        warnings = [i for i in report["lint"]["issues"] if i["code"] == "missing_spec_file"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["severity"], "warning")

    def test_flag_detection_ignores_markdown_links_and_inline_code(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **M1-S1** 实现功能 | Spec：[plan](specs/M1-S1-init.md) | 验收：`pytest -k \"[plan] or [checkpoint]\"`\n"
        )
        repo = self.create_temp_repo(roadmap)
        roadmap_path = repo / "docs" / "Roadmap.md"

        meta = rr.parse_roadmap(repo, roadmap_path)
        self.assertFalse(meta.next_stage.is_plan)
        self.assertFalse(meta.next_stage.is_checkpoint)

        code, report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(code, 0, report)
        self.assertEqual(report["lint"]["error_count"], 0)
        self.assertEqual(report["lint"]["warning_count"], 0)

    def test_blocked_colon_checkpoint_punctuation_list_fence_and_edge_cases(self) -> None:
        # 1. 阻塞行冒号紧贴 **HOLD**：仍必须触发 blocked_existing（不跳过）
        blocked_roadmap = (
            "# Roadmap\n\n"
            "- [!] **HOLD**：等待批准\n"
            "- [ ] **M1-S1** 正常待办 | 验收：`pytest`\n"
        )
        repo_b = self.create_temp_repo(blocked_roadmap)
        meta_b = rr.parse_roadmap(repo_b, repo_b / "docs" / "Roadmap.md")
        self.assertEqual(meta_b.next_stage.state, "blocked_existing")
        self.assertEqual(meta_b.next_stage.stage_id, "HOLD")

        # 2. [CHECKPOINT] 紧邻标点保留停机语义；双反引号内 [CHECKPOINT] 与命令内 Spec: 不误判
        cp_roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **A** [CHECKPOINT]：等待评审\n"
            "- [ ] **B** 文档提到 `` ` [CHECKPOINT] ` `` | 验收：`git grep 'Spec:'`\n"
        )
        repo_cp = self.create_temp_repo(cp_roadmap)
        meta_cp = rr.parse_roadmap(repo_cp, repo_cp / "docs" / "Roadmap.md")
        self.assertTrue(meta_cp.next_stage.is_checkpoint)
        self.assertFalse(rr.has_stage_flag("- [ ] **B** 文档提到 `` ` [CHECKPOINT] ` ``", "CHECKPOINT"))
        code_cp, report_cp = rr.run_roadmap_pipeline(self.build_args(repo_cp, lint=True))
        self.assertEqual(code_cp, 0, report_cp)
        self.assertEqual(report_cp["lint"]["error_count"], 0)

        # 3. 列表项行首直接开围栏 `- ```markdown` 不吞后续真实阶段
        list_fence_roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- ```markdown\n"
            "  - [ ] **EXAMPLE** 示例\n"
            "  ```\n"
            "- [ ] **REAL** 真实阶段\n"
        )
        repo_lf = self.create_temp_repo(list_fence_roadmap)
        meta_lf = rr.parse_roadmap(repo_lf, repo_lf / "docs" / "Roadmap.md")
        self.assertEqual(meta_lf.next_stage.stage_id, "REAL")
        code_lf, report_lf = rr.run_roadmap_pipeline(self.build_args(repo_lf, lint=True))
        self.assertEqual(code_lf, 0, report_lf)
        self.assertEqual(report_lf["lint"]["summary"]["pending"], 1)

        # 4. 空复选框 `- [] **B**` 报 malformed_stage_line；普通 `- [x] note` 不抑制 no_stages_found
        edge_roadmap = (
            "# Roadmap\n\n"
            "- [x] 普通备忘项而非阶段\n"
            "- [] **B** 漏写空格的复选框\n"
        )
        repo_e = self.create_temp_repo(edge_roadmap)
        code_e, report_e = rr.run_roadmap_pipeline(self.build_args(repo_e, lint=True))
        self.assertEqual(code_e, 1)
        self.assertEqual(report_e["lint"]["summary"]["done"], 0)
        self.assertEqual(report_e["lint"]["summary"]["malformed"], 1)

        only_note_roadmap = "# Roadmap\n\n- [x] 普通备忘项\n"
        repo_n = self.create_temp_repo(only_note_roadmap)
        code_n, report_n = rr.run_roadmap_pipeline(self.build_args(repo_n, lint=True))
        self.assertEqual(code_n, 0)
        self.assertIn("no_stages_found", {i["code"] for i in report_n["lint"]["issues"]})

    def test_recursion_env_guards_block_execution_but_allow_lint(self) -> None:
        roadmap = "# Roadmap\n\n- 默认验证命令：`pytest -q`\n- [ ] **S1** 初始阶段\n"
        repo = self.create_temp_repo(roadmap)

        with mock.patch.dict(os.environ, {"ROADMAP_RUNNER_ACTIVE": "1"}, clear=False):
            code_run, report_run = rr.run_roadmap_pipeline(self.build_args(repo, dry_run=True))
            self.assertEqual(code_run, 1)
            self.assertIn("ROADMAP_RUNNER_ACTIVE=1", report_run["stopped_reason"])
            code_lint, report_lint = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
            self.assertEqual(code_lint, 0, report_lint)

        with mock.patch.dict(os.environ, {"CROSS_AGENT_DEPTH": "1"}, clear=False):
            code_cross, report_cross = rr.run_roadmap_pipeline(self.build_args(repo, dry_run=True))
            self.assertEqual(code_cross, 1)
            self.assertIn("CROSS_AGENT_DEPTH=1", report_cross["stopped_reason"])

        with mock.patch.dict(os.environ, {"CROSS_AGENT_DEPTH": "invalid"}, clear=False):
            code_bad, report_bad = rr.run_roadmap_pipeline(self.build_args(repo, dry_run=True))
            self.assertEqual(code_bad, 1)
            self.assertIn("CROSS_AGENT_DEPTH=invalid", report_bad["stopped_reason"])


class TestM3S1BranchPlanAndAlignment(TempGitRepoMixin, unittest.TestCase):
    def test_protected_branches_wildcard_case_sensitive_and_keywords(self) -> None:
        reason = rr.check_branch_policy("release/1.0", ["release/*", "prod/*"], [], allow_main=True)
        self.assertIn("项目受保护", reason)
        self.assertIn("受保护分支", reason)
        self.assertIn("release/*", reason)

        self.assertEqual(
            rr.check_branch_policy("Release/1.0", ["release/*"], [], allow_main=False),
            "",
        )
        exact_reason = rr.check_branch_policy("release", ["release"], [], allow_main=True)
        self.assertIn("项目受保护分支 'release'", exact_reason)

    def test_dry_run_reports_branch_and_policy_warning_without_blocking(self) -> None:
        roadmap = "# Roadmap\n\n- 默认验证命令：`pytest -q`\n- [ ] **S1** 初始阶段\n"
        repo_main = self.create_temp_repo(roadmap, branch="main")
        code_main, report_main = rr.run_roadmap_pipeline(self.build_args(repo_main, dry_run=True))
        self.assertEqual(code_main, 0, report_main)
        self.assertEqual(report_main["overall_status"], "dry_run")
        self.assertEqual(report_main["branch"], "main")
        self.assertIn("受保护分支", report_main["branch_policy_warning"])

        buf_main = io.StringIO()
        with redirect_stdout(buf_main):
            rr.print_summary(report_main)
        self.assertIn("分支: main [受保护，正式运行需切分支或 --allow-main]", buf_main.getvalue())

        repo_rel = self.create_temp_repo(
            roadmap, branch="release/2.0", config={"protected_branches": ["release/*"]}
        )
        code_rel, report_rel = rr.run_roadmap_pipeline(self.build_args(repo_rel, dry_run=True))
        self.assertEqual(code_rel, 0, report_rel)
        self.assertEqual(report_rel["branch"], "release/2.0")
        self.assertIn("release/*", report_rel["branch_policy_warning"])

        repo_ok = self.create_temp_repo(roadmap, branch="feat/ok")
        code_ok, report_ok = rr.run_roadmap_pipeline(self.build_args(repo_ok, dry_run=True))
        self.assertEqual(code_ok, 0, report_ok)
        self.assertEqual(report_ok["branch"], "feat/ok")
        self.assertEqual(report_ok["branch_policy_warning"], "")

    def test_inline_verify_none_skips_gate4_and_passes_lint(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **S1** 文档整理 | 验收：`NONE`\n"
        )
        repo = self.create_temp_repo(roadmap)

        lint_code, lint_report = rr.run_roadmap_pipeline(self.build_args(repo, lint=True))
        self.assertEqual(lint_code, 0, lint_report)
        self.assertEqual(lint_report["lint"]["error_count"], 0)
        self.assertNotIn("missing_verify_cmd", {i["code"] for i in lint_report["lint"]["issues"]})

        verify_calls: list[str] = []

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            rm.write_text(rm.read_text(encoding="utf-8").replace("[ ]", "[x]", 1), encoding="utf-8")
            handoff = "docs/handoff/S1.md"
            (repo_path / handoff).parent.mkdir(parents=True, exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text("S1"), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload("S1", handoff)), "")

        def verify(_repo: Path, cmd: str, _timeout: int) -> rr.ProcessResult:
            verify_calls.append(cmd)
            return rr.ProcessResult(0, "", "")

        code, report = rr.run_roadmap_pipeline(
            self.build_args(repo), agy_executor=worker, verify_executor=verify
        )
        self.assertEqual(code, 0, report)
        self.assertEqual(verify_calls, [])
        self.assertEqual(report["stages_committed"][0]["verify_status"], "skipped")
        self.assertEqual(report["stages_committed"][0]["verify_skip_reason"], "inline_none")

    def test_lint_warns_on_unsupported_global_verify_none(self) -> None:
        roadmap_hdr = "# Roadmap\n\n- 默认验证命令：`none`\n- [ ] **S1** 阶段\n"
        repo_hdr = self.create_temp_repo(roadmap_hdr)
        code_hdr, report_hdr = rr.run_roadmap_pipeline(self.build_args(repo_hdr, lint=True))
        self.assertEqual(code_hdr, 0, report_hdr)
        self.assertIn(
            "unsupported_global_verify_none",
            {i["code"] for i in report_hdr["lint"]["issues"] if i["severity"] == "warning"},
        )

        roadmap_cfg = "# Roadmap\n\n- [ ] **S1** 阶段\n"
        repo_cfg = self.create_temp_repo(roadmap_cfg, config={"default_verify_cmd": "NONE"})
        code_cfg, report_cfg = rr.run_roadmap_pipeline(self.build_args(repo_cfg, lint=True))
        self.assertEqual(code_cfg, 0, report_cfg)
        self.assertIn(
            "unsupported_global_verify_none",
            {i["code"] for i in report_cfg["lint"]["issues"] if i["severity"] == "warning"},
        )

    def test_plan_stage_skips_global_verify_by_default_but_honors_inline_and_cli(self) -> None:
        meta = rr.RoadmapMeta(default_verify_cmd="global-cmd")
        plan_stage = rr.StageInfo(state="pending", stage_id="P1", is_plan=True, verify_cmd="")
        self.assertEqual(rr.resolve_verify_spec(None, plan_stage, meta, "cfg-cmd"), ("", "plan_default"))
        self.assertEqual(rr.resolve_verify_spec("cli-cmd", plan_stage, meta, "cfg-cmd"), ("cli-cmd", ""))
        plan_with_inline = rr.StageInfo(
            state="pending", stage_id="P1", is_plan=True, verify_cmd="inline-check"
        )
        self.assertEqual(
            rr.resolve_verify_spec(None, plan_with_inline, meta, "cfg-cmd"), ("inline-check", "")
        )

        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`pytest -q`\n"
            "- [ ] **P1** [PLAN] 细化设计\n"
            "- [ ] **P2** [PLAN] 带显式校验的规划 | 验收：`python -c \"print(1)\"`\n"
        )
        repo = self.create_temp_repo(roadmap)
        verify_calls: list[str] = []

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            text = rm.read_text(encoding="utf-8")
            stage_id = "P1" if "- [ ] **P1**" in text else "P2"
            rm.write_text(text.replace(f"- [ ] **{stage_id}**", f"- [x] **{stage_id}**", 1), encoding="utf-8")
            handoff = f"docs/handoff/{stage_id}.md"
            (repo_path / handoff).parent.mkdir(parents=True, exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text(stage_id), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(stage_id, handoff)), "")

        def verify(_repo: Path, cmd: str, _timeout: int) -> rr.ProcessResult:
            verify_calls.append(cmd)
            return rr.ProcessResult(0, "", "")

        code, report = rr.run_roadmap_pipeline(
            self.build_args(repo, max_stages=3), agy_executor=worker, verify_executor=verify
        )
        self.assertEqual(code, 0, report)
        self.assertEqual(verify_calls, ['python -c "print(1)"'])
        self.assertEqual(report["stages_committed"][0]["verify_status"], "skipped")
        self.assertEqual(report["stages_committed"][0]["verify_skip_reason"], "plan_default")
        self.assertEqual(report["stages_committed"][1]["verify_status"], "passed")
        self.assertEqual(report["stages_committed"][1]["verify_skip_reason"], "")

    def test_initial_plan_flags_baseline_blocks_tampering_by_prior_stage(self) -> None:
        roadmap = (
            "# Roadmap\n\n"
            "- 默认验证命令：`real-verify`\n"
            "- [ ] **S1** 第一阶段\n"
            "- [ ] **S2** 第二阶段编码实现\n"
        )
        repo = self.create_temp_repo(roadmap)
        verify_calls: list[str] = []

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            text = rm.read_text(encoding="utf-8")
            if "- [ ] **S1**" in text:
                # 模拟异常 Worker 在完成 S1 时偷偷给 S2 注入 [PLAN] 企图绕过门禁 4
                tampered = text.replace("- [ ] **S1**", "- [x] **S1**", 1).replace(
                    "- [ ] **S2** 第二阶段编码实现", "- [ ] **S2** [PLAN] 第二阶段编码实现", 1
                )
                rm.write_text(tampered, encoding="utf-8")
                handoff = "docs/handoff/S1.md"
                stage_id = "S1"
            else:
                rm.write_text(text.replace("- [ ] **S2**", "- [x] **S2**", 1), encoding="utf-8")
                handoff = "docs/handoff/S2.md"
                stage_id = "S2"
            (repo_path / handoff).parent.mkdir(parents=True, exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text(stage_id), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(stage_id, handoff)), "")

        def verify(_repo: Path, cmd: str, _timeout: int) -> rr.ProcessResult:
            verify_calls.append(cmd)
            return rr.ProcessResult(0, "", "")

        code, report = rr.run_roadmap_pipeline(
            self.build_args(repo, max_stages=3), agy_executor=worker, verify_executor=verify
        )
        self.assertEqual(code, 0, report)
        self.assertEqual(verify_calls, ["real-verify", "real-verify"])
        self.assertEqual(report["stages_committed"][1]["verify_status"], "passed")


class TestM3S2HostPermissionsAndObservability(TempGitRepoMixin, unittest.TestCase):
    def _write_json(self, path: Path, data: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _finish_stage_worker(self, stage_id: str):
        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            text = rm.read_text(encoding="utf-8")
            rm.write_text(text.replace(f"- [ ] **{stage_id}**", f"- [x] **{stage_id}**", 1), encoding="utf-8")
            handoff = f"docs/handoff/{stage_id}.md"
            (repo_path / handoff).parent.mkdir(parents=True, exist_ok=True)
            (repo_path / handoff).write_text(_sample_handoff_text(stage_id), encoding="utf-8")
            return rr.ProcessResult(0, _wrap_agy_envelope(_make_valid_payload(stage_id, handoff)), "")
        return worker

    def test_atomic_permission_precedence_prevents_turbo_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as host_tmp:
            host_dir = Path(host_tmp)
            self._write_json(
                host_dir / "config" / "config.json",
                {"userSettings": {"permissionPreset": "AGENT_PERMISSION_PRESET_TURBO"}},
            )
            roadmap = "# Roadmap\n\n- [ ] **S1** 测试权限\n"

            # 1. 手动不传 --inherit-host-permissions：保持 100% 旧默认
            repo_default = self.create_temp_repo(roadmap)
            code, report = rr.run_roadmap_pipeline(
                self.build_args(repo_default, dry_run=True),
                host_config_dir=host_dir,
                host_env={},
            )
            self.assertEqual(code, 0, report)
            self.assertEqual(
                report["resolved_permissions"],
                {"mode": "accept-edits", "dangerously_skip_permissions": False, "source": "default"},
            )

            # 2. CLI --mode auto + --inherit-host-permissions（宿主 Turbo）：绝不泄露 skip=True
            code2, report2 = rr.run_roadmap_pipeline(
                self.build_args(repo_default, dry_run=True, mode="auto", inherit_host_permissions=True),
                host_config_dir=host_dir,
                host_env={},
            )
            self.assertEqual(code2, 0, report2)
            self.assertEqual(
                report2["resolved_permissions"],
                {"mode": "auto", "dangerously_skip_permissions": False, "source": "cli"},
            )

            # 3. 仓库配置 mode=accept-edits + --inherit-host-permissions（宿主 Turbo）：彻底跳过宿主继承
            repo_cfg = self.create_temp_repo(roadmap, config={"mode": "accept-edits"})
            code3, report3 = rr.run_roadmap_pipeline(
                self.build_args(repo_cfg, dry_run=True, inherit_host_permissions=True),
                host_config_dir=host_dir,
                host_env={},
            )
            self.assertEqual(code3, 0, report3)
            self.assertEqual(
                report3["resolved_permissions"],
                {"mode": "accept-edits", "dangerously_skip_permissions": False, "source": "repo_config"},
            )

            # 4. 仅传 CLI --dangerously-skip-permissions：遵循配置 mode，不走宿主继承
            repo_auto_cfg = self.create_temp_repo(roadmap, config={"mode": "auto"})
            code4, report4 = rr.run_roadmap_pipeline(
                self.build_args(
                    repo_auto_cfg,
                    dry_run=True,
                    dangerously_skip_permissions=True,
                    inherit_host_permissions=True,
                ),
                host_config_dir=host_dir,
                host_env={},
            )
            self.assertEqual(code4, 0, report4)
            self.assertEqual(
                report4["resolved_permissions"],
                {"mode": "auto", "dangerously_skip_permissions": True, "source": "cli"},
            )

            # 5. 开启 --inherit-host-permissions 且无 CLI/配置 mode：继承 Turbo 并在 dry-run 输出醒目提示
            code5, report5 = rr.run_roadmap_pipeline(
                self.build_args(repo_default, dry_run=True, inherit_host_permissions=True),
                host_config_dir=host_dir,
                host_env={},
            )
            self.assertEqual(code5, 0, report5)
            self.assertEqual(
                report5["resolved_permissions"],
                {"mode": "auto", "dangerously_skip_permissions": True, "source": "host_app"},
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rr.print_summary(report5)
            self.assertIn("dangerously_skip_permissions=True", buf.getvalue())
            self.assertIn("host_app", buf.getvalue())

    def test_host_permission_probe_chain_and_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as host_tmp:
            host_dir = Path(host_tmp)
            # 全局 Turbo
            self._write_json(
                host_dir / "config" / "config.json",
                {"userSettings": {"permissionPreset": "AGENT_PERMISSION_PRESET_TURBO"}},
            )

            # 1. 项目级 REQUEST_REVIEW 阻断全局 Turbo（不穿透）
            self._write_json(
                host_dir / "config" / "projects" / "proj-safe.json",
                {"settings": {"permissionPreset": "AGENT_PERMISSION_PRESET_REQUEST_REVIEW"}},
            )
            self.assertEqual(
                rr.detect_host_permissions(
                    host_config_dir=host_dir, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-safe"}
                ),
                ("accept-edits", False, "host_project"),
            )

            # 2. 项目级未知/对抗枚举（NON_TURBO / NO_AUTO）严禁子串匹配且阻断全局 Turbo
            for bad_val in ("NON_TURBO", "NO_AUTO", "strict", 12345):
                self._write_json(
                    host_dir / "config" / "projects" / "proj-bad.json",
                    {"settings": {"permissionPreset": bad_val}},
                )
                self.assertEqual(
                    rr.detect_host_permissions(
                        host_config_dir=host_dir, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-bad"}
                    ),
                    ("accept-edits", False, "host_project"),
                    f"failed for {bad_val!r}",
                )

            # 3. ANTIGRAVITY_PROJECT_ID 路径穿越被拦截回退安全默认（不穿透到全局 Turbo）
            for traversal in ("../config", "..", ".", "a/b", r"a\b"):
                self.assertEqual(
                    rr.detect_host_permissions(
                        host_config_dir=host_dir, host_env={"ANTIGRAVITY_PROJECT_ID": traversal}
                    ),
                    ("accept-edits", False, "host_fallback"),
                    f"failed for {traversal!r}",
                )

            # 4. 损坏 JSON / 超大文件（>1MB）均 fail-closed 回退
            (host_dir / "config" / "projects" / "proj-corrupt.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(
                rr.detect_host_permissions(
                    host_config_dir=host_dir, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-corrupt"}
                ),
                ("accept-edits", False, "host_fallback"),
            )
            big_path = host_dir / "config" / "projects" / "proj-big.json"
            big_path.write_text('{"settings": {"permissionPreset": "' + "A" * (1024 * 1024 + 10) + '"}}', encoding="utf-8")
            self.assertEqual(
                rr.detect_host_permissions(
                    host_config_dir=host_dir, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-big"}
                ),
                ("accept-edits", False, "host_fallback"),
            )

        # 5. 纯 CLI 回退：always-proceed 与 auto 正常生效
        with tempfile.TemporaryDirectory() as cli_tmp:
            cli_host = Path(cli_tmp)
            self._write_json(
                cli_host / "antigravity-cli" / "settings.json",
                {"toolPermission": "always-proceed"},
            )
            self.assertEqual(
                rr.detect_host_permissions(host_config_dir=cli_host, host_env={}),
                ("auto", True, "host_cli"),
            )
            self._write_json(
                cli_host / "antigravity-cli" / "settings.json",
                {"agentMode": "auto"},
            )
            self.assertEqual(
                rr.detect_host_permissions(host_config_dir=cli_host, host_env={}),
                ("auto", False, "host_cli"),
            )

        # 6. autoExecutionPolicy 映射与 permissionPreset 优先级（不穿透 EAGER）
        with tempfile.TemporaryDirectory() as policy_tmp:
            policy_host = Path(policy_tmp)
            self._write_json(
                policy_host / "config" / "config.json",
                {"userSettings": {"autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER"}},
            )
            self.assertEqual(
                rr.detect_host_permissions(host_config_dir=policy_host, host_env={}),
                ("auto", True, "host_app"),
            )
            self._write_json(
                policy_host / "config" / "projects" / "proj-pref.json",
                {
                    "settings": {
                        "permissionPreset": "AGENT_PERMISSION_PRESET_REQUEST_REVIEW",
                        "autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER",
                    }
                },
            )
            self.assertEqual(
                rr.detect_host_permissions(
                    host_config_dir=policy_host, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-pref"}
                ),
                ("accept-edits", False, "host_project"),
            )
            self._write_json(
                policy_host / "config" / "projects" / "proj-auto-exec.json",
                {"settings": {"autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO"}},
            )
            self.assertEqual(
                rr.detect_host_permissions(
                    host_config_dir=policy_host, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-auto-exec"}
                ),
                ("auto", False, "host_project"),
            )

            # 7. 符号链接项目配置文件 fail-closed 回退（不穿透全局 EAGER）
            fake_link_stat = mock.Mock(st_mode=rr.stat.S_IFLNK | 0o777, st_size=16, st_file_attributes=0)
            proj_link = policy_host / "config" / "projects" / "proj-link.json"
            real_lstat = Path.lstat

            def lstat_with_symlink(path_self: Path):
                if path_self == proj_link:
                    return fake_link_stat
                return real_lstat(path_self)

            with mock.patch.object(Path, "lstat", lstat_with_symlink):
                self.assertEqual(
                    rr.detect_host_permissions(
                        host_config_dir=policy_host, host_env={"ANTIGRAVITY_PROJECT_ID": "proj-link"}
                    ),
                    ("accept-edits", False, "host_fallback"),
                )

        # 8. Path.home() 不可用时 fail-closed 回退
        with mock.patch.object(Path, "home", side_effect=RuntimeError("no home")):
            self.assertEqual(
                rr.detect_host_permissions(host_config_dir=None, host_env={}),
                ("accept-edits", False, "host_fallback"),
            )

    def test_fatal_auth_tool_permission_denied_suggests_mode_or_inherit(self) -> None:
        repo = self.create_temp_repo("# Roadmap\n\n- [ ] **S1** 权限测试\n")

        def denied_worker(*_args: object) -> rr.ProcessResult:
            return rr.ProcessResult(1, "", "Error: tool permission denied by policy")

        code, report = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=denied_worker)
        self.assertEqual(code, 1)
        self.assertEqual(report["overall_status"], "failed")
        self.assertIn("--mode auto", report["stopped_reason"])
        self.assertIn("--inherit-host-permissions", report["stopped_reason"])

        # 非 JSON stdout 输出权限拒绝且 stderr 为普通无关行时，同样应给出引导提示
        def stdout_denied_worker(*_args: object) -> rr.ProcessResult:
            return rr.ProcessResult(1, "fatal: tool permission denied while executing shell", "exit status 1")

        code2, report2 = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=stdout_denied_worker)
        self.assertEqual(code2, 1)
        self.assertEqual(report2["overall_status"], "failed")
        self.assertIn("--mode auto", report2["stopped_reason"])
        self.assertIn("--inherit-host-permissions", report2["stopped_reason"])

    def test_incremental_report_outside_repo_and_midrun_failure_preserves_committed(self) -> None:
        roadmap = "# Roadmap\n\n- [ ] **S1** 第一阶段\n- [ ] **S2** 第二阶段\n"
        repo = self.create_temp_repo(roadmap)
        with tempfile.TemporaryDirectory() as out_dir:
            report_path = Path(out_dir) / "report.json"
            observed_snapshots: list[tuple[str, int]] = []

            def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
                snap = json.loads(report_path.read_text(encoding="utf-8"))
                observed_snapshots.append((snap["overall_status"], len(snap["stages_committed"])))
                text = (repo_path / "docs" / "Roadmap.md").read_text(encoding="utf-8")
                if "- [ ] **S1**" in text:
                    return self._finish_stage_worker("S1")(repo_path)
                # 第 2 阶段模拟致命失败，验证最终报告标记 failed 且保留第 1 阶段已提交记录
                return rr.ProcessResult(1, "", "HTTP 401 unauthorized")

            code, report = rr.run_roadmap_pipeline(
                self.build_args(repo, max_stages=2, report_json=str(report_path)),
                agy_executor=worker,
            )
            self.assertEqual(code, 1)
            self.assertEqual(report["overall_status"], "failed")
            self.assertEqual(observed_snapshots, [("running", 0), ("running", 1)])
            final_disk = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(final_disk["overall_status"], "failed")
            self.assertEqual(len(final_disk["stages_committed"]), 1)
            self.assertEqual(final_disk["stages_committed"][0]["stage_id"], "S1")

    def test_in_repo_report_path_disables_incremental_write_and_never_pollutes_commits(self) -> None:
        roadmap = "# Roadmap\n\n- [ ] **S1** 第一阶段\n- [ ] **S2** 第二阶段\n"
        repo = self.create_temp_repo(roadmap)
        in_repo_report = repo / "last-report.json"

        def worker(repo_path: Path, *_args: object) -> rr.ProcessResult:
            # 增量刷写必须禁用：执行期间仓内报告文件绝不能提前出现
            self.assertFalse(in_repo_report.exists())
            text = (repo_path / "docs" / "Roadmap.md").read_text(encoding="utf-8")
            stage_id = "S1" if "- [ ] **S1**" in text else "S2"
            return self._finish_stage_worker(stage_id)(repo_path)

        stderr_buf = io.StringIO()
        with mock.patch("sys.stderr", stderr_buf):
            code, report = rr.run_roadmap_pipeline(
                self.build_args(repo, max_stages=2, report_json=str(in_repo_report)),
                agy_executor=worker,
            )
        self.assertEqual(code, 0, report)
        self.assertEqual(report["overall_status"], "all_done")
        self.assertEqual(len(report["stages_committed"]), 2)
        self.assertFalse(in_repo_report.exists())
        self.assertIn("已禁用增量刷写", stderr_buf.getvalue())
        tracked = self._git(repo, "ls-files")
        self.assertNotIn("last-report.json", tracked)

    def test_atomic_write_json_retries_permission_error_and_degrades_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "rep.json"
            sleeps: list[float] = []
            real_replace = os.replace
            calls = {"n": 0}

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise PermissionError("locked by antivirus")
                return real_replace(src, dst)

            with mock.patch("os.replace", side_effect=flaky_replace):
                rr.atomic_write_json(target, {"ok": True}, sleep_fn=sleeps.append)
            self.assertEqual(calls["n"], 3)
            self.assertEqual(len(sleeps), 2)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["rep.json"])

        # 持续 PermissionError 时增量刷写降级为 stderr 告警，绝不中断主流程
        repo = self.create_temp_repo("# Roadmap\n\n- [ ] **S1** 阶段\n")
        with tempfile.TemporaryDirectory() as out_dir:
            report_path = Path(out_dir) / "locked.json"
            stderr_buf = io.StringIO()
            with (
                mock.patch("os.replace", side_effect=PermissionError("always locked")),
                mock.patch("sys.stderr", stderr_buf),
            ):
                code, report = rr.run_roadmap_pipeline(
                    self.build_args(repo, report_json=str(report_path)),
                    agy_executor=self._finish_stage_worker("S1"),
                    sleep_fn=lambda _s: None,
                )
            self.assertEqual(code, 0, report)
            self.assertEqual(report["overall_status"], "all_done")
            self.assertEqual(len(report["stages_committed"]), 1)
            self.assertIn("增量写入战报失败", stderr_buf.getvalue())
            # 临时文件全部被 finally 清理干净
            self.assertEqual(list(Path(out_dir).iterdir()), [])

    def test_blocked_readonly_verification_detects_missing_and_wrong_mark(self) -> None:
        roadmap = "# Roadmap\n\n- [ ] **S1** 需决策阶段\n"

        # 1. Worker 返回 blocked 但未标 - [!]
        repo1 = self.create_temp_repo(roadmap)

        def blocked_unmarked(_repo: Path, *_args: object) -> rr.ProcessResult:
            payload = _make_valid_payload("S1", "", status="blocked", blocker_reason="存在架构歧义")
            return rr.ProcessResult(0, _wrap_agy_envelope(payload), "")

        code1, report1 = rr.run_roadmap_pipeline(self.build_args(repo1), agy_executor=blocked_unmarked)
        self.assertEqual(code1, 2)
        self.assertEqual(report1["overall_status"], "blocked")
        self.assertIs(report1["roadmap_marked_blocked"], False)
        self.assertIn("尚未标为 - [!]", report1["stopped_reason"])
        # 引擎严禁改写文件
        self.assertEqual((repo1 / "docs" / "Roadmap.md").read_text(encoding="utf-8"), roadmap)

        # 2. Worker 返回 blocked 但误勾为 - [x]
        repo2 = self.create_temp_repo(roadmap)

        def blocked_marked_done(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            rm.write_text(roadmap.replace("[ ]", "[x]", 1), encoding="utf-8")
            payload = _make_valid_payload("S1", "", status="blocked", blocker_reason="两轮止损")
            return rr.ProcessResult(0, _wrap_agy_envelope(payload), "")

        code2, report2 = rr.run_roadmap_pipeline(self.build_args(repo2), agy_executor=blocked_marked_done)
        self.assertEqual(code2, 2)
        self.assertIs(report2["roadmap_marked_blocked"], False)
        self.assertIn("误勾为 - [x]", report2["stopped_reason"])

        # 3. Worker 正确标为 - [!]
        repo3 = self.create_temp_repo(roadmap)

        def blocked_marked_ok(repo_path: Path, *_args: object) -> rr.ProcessResult:
            rm = repo_path / "docs" / "Roadmap.md"
            rm.write_text(roadmap.replace("[ ]", "[!]", 1), encoding="utf-8")
            payload = _make_valid_payload("S1", "", status="blocked", blocker_reason="需人工拍板")
            return rr.ProcessResult(0, _wrap_agy_envelope(payload), "")

        code3, report3 = rr.run_roadmap_pipeline(self.build_args(repo3), agy_executor=blocked_marked_ok)
        self.assertEqual(code3, 2)
        self.assertIs(report3["roadmap_marked_blocked"], True)
        self.assertNotIn("核验提醒", report3["stopped_reason"])

    def test_main_degrades_report_write_failure_and_preserves_exit_code_and_summary(self) -> None:
        fake_report = {
            "overall_status": "all_done",
            "branch": "feat/auto",
            "stages_committed": [],
            "total_tokens": 0,
            "resolved_permissions": {
                "mode": "accept-edits",
                "dangerously_skip_permissions": False,
                "source": "default",
            },
        }
        with tempfile.TemporaryDirectory() as out_dir:
            report_path = Path(out_dir) / "locked.json"
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                mock.patch("run_roadmap.run_roadmap_pipeline", return_value=(0, fake_report)),
                mock.patch("os.replace", side_effect=PermissionError("always locked")),
                mock.patch("run_roadmap.time.sleep", return_value=None),
                redirect_stdout(stdout_buf),
                mock.patch("sys.stderr", stderr_buf),
            ):
                exit_code = rr.main(["--repo", ".", "--report-json", str(report_path)])
            self.assertEqual(exit_code, 0)
            self.assertIn("[SUMMARY] status=all_done", stdout_buf.getvalue())
            self.assertIn("写入战报失败", stderr_buf.getvalue())
            self.assertEqual(list(Path(out_dir).iterdir()), [])

    def test_gate1_and_gate2_failures_set_overall_status_failed_after_running(self) -> None:
        roadmap = "# Roadmap\n\n- [ ] **S1** 阶段\n"
        repo = self.create_temp_repo(roadmap)

        def worker_all_done(_repo: Path, *_args: object) -> rr.ProcessResult:
            payload = _make_valid_payload("S1", "", status="all_done")
            return rr.ProcessResult(0, _wrap_agy_envelope(payload), "")

        code, report = rr.run_roadmap_pipeline(self.build_args(repo), agy_executor=worker_all_done)
        self.assertEqual(code, 1)
        self.assertEqual(report["overall_status"], "failed")


if __name__ == "__main__":
    unittest.main()
