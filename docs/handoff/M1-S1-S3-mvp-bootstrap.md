# M1-S1-S3 阶段交接：核心闭环（MVP）初始化与实测收口

- 日期：2026-12-04
- 状态：DONE
- 关联阶段：Roadmap.md#M1-S1、M1-S2、M1-S3

## 1. 本阶段结果摘要

- 完成 `D:\WorkSapce\apps\roadmap-runner` 独立 Git 仓库与标准 Skill 结构搭建（`AGENTS.md`、`README.md`、`SKILL.md`、`schemas/`、`templates/`、`scripts/`、`tests/`、`docs/`）。
- 完成零第三方依赖核心编排引擎 `scripts/run_roadmap.py`，落地四态 Roadmap 解析、`[PLAN]`/`[CHECKPOINT]` 处理、五道提交前确定性门禁、429/EOF 指数退避重试与半成品盘点提醒、认证/超时 0 重试停机、防并发文件锁与 `%TEMP%` 日志隔离。
- 未做范围外内容：尚未实现目标仓库 `.roadmap-runner.json` 配置文件读取（留待 `M2-S1`）及 `agent-skills` 同步分发脚本（留待 `M2-S2`）。

## 2. 关键改动与接口契约

- `scripts/run_roadmap.py`：提供 `parse_roadmap()`、`render_stage_prompt()`、`build_agy_command()`、`extract_stage_result()`、`find_policy_violations()`、`RepoLock` 与核心入口 `run_roadmap_pipeline(args, *, agy_executor, verify_executor, sleep_fn, jitter_fn)`。
- `schemas/stage_result.schema.json`：定义 8 个必填字段（`additionalProperties: false`），与 `validate_stage_payload()` 严格对齐。
- `tests/test_run_roadmap.py`：提供 `TempGitRepoMixin` 与 14 个单测/临时 Git 仓故障演练用例。

## 3. 实证验证记录

- 全量单测：`python -m unittest discover -s tests -v` → `Ran 14 tests in 3.653s - OK`。
- 干跑验证：`python scripts/run_roadmap.py --repo . --dry-run` → 正确解析下一阶段 `M2-S1` 并拼装 Prompt。
- 本机 `agy` CLI 真实 Schema 冒烟（`gemini-4-hydrogen-low`，零文件修改）：`returncode=0`，耗时 `5.6s`，`structured_output` 通过全字段校验。

## 4. 交接给下一阶段（事实与注意点）

- 入口起点：`M2-S1` 从 `scripts/run_roadmap.py` 的 `run_roadmap_pipeline()` 前置解析与 `resolve_verify_cmd()` 接入 `.roadmap-runner.json` 加载逻辑，具体字段与优先级见 `docs/specs/M2-S1-repo-config.md`。
- 已知约束与踩坑：本机 `agy.exe` 走 stdin 管道必须省略 `-p`；所有 `git` 调用保持 `-c core.quotepath=false` 与 `-uall`；新增任何能力均须保持零第三方依赖与 `unittest` 确定性测试。
