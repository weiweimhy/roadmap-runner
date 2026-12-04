---
name: roadmap-runner
description: Run multi-stage Roadmap automation in a Git repository by launching a fresh stateless agy CLI worker per stage, enforcing deterministic verification and sensitive-file gates, and creating local commits without pushing. Use when the user asks to auto-advance a project Roadmap, run stages unattended, or execute a multi-stage implementation plan via external orchestration.
---

# Roadmap Runner（Antigravity 自动推进器）

通过外部 Python 编排脚本逐阶段拉起全新无状态 `agy` 进程，基于磁盘交接文档与确定性门禁自动推进目标仓库的 `Roadmap.md`，避免主会话长程压缩漂移与 Token 阶梯税。

## 防递归硬规则（最高优先级）

- 若当前进程环境变量 `ROADMAP_RUNNER_ACTIVE=1`，**严禁**执行本 Skill 或再次启动 `run_roadmap.py`，必须直接按单阶段 Worker 指令完成当前阶段任务。

## 主会话执行流程（严格 3 步）

主会话触发本 Skill 时**只负责前置检查、启动外部脚本、汇报精简战报**，严禁把多阶段代码改动拉回主会话亲自执行。

### 第 1 步：前置检查

在目标 Git 仓库内快速确认：

1. Roadmap 文件存在（默认 `docs/Roadmap.md`，可通过 `--roadmap` 指定），且不含未解除的 `- [!]` 阻塞阶段；
2. 检查 `git status --porcelain` 工作区干净（若存在上次中断留下的半成品改动，先向用户确认清理还是传入 `--resume-dirty`）；
3. 检查当前 Git 分支：默认不在 `main` / `master` 分支直接自动提交（建议切功能分支；若用户明确要求在主分支本地提交，再传 `--allow-main`）；
4. 确认本次推进参数：`--max-stages`（默认 `3`，单批硬上限 `8`）、`--model` / `--effort`、以及是否需要显式覆写 `--verify-cmd` 或 `--forbid-path`。

### 第 2 步：启动外部 Python 编排引擎

先用 `--dry-run` 核对下一阶段解析与 Prompt 指针无误，再正式运行：

```powershell
# 1. 干跑核验
python "<skill-root>\scripts\run_roadmap.py" --repo "<repo-abs-path>" --dry-run

# 2. 正式推进（完整过程日志自动落盘至 %TEMP%\roadmap-runner-logs\，终端仅输出阶段摘要）
python "<skill-root>\scripts\run_roadmap.py" `
  --repo "<repo-abs-path>" `
  --max-stages 4 `
  --mode accept-edits `
  --report-json "$env:TEMP\roadmap-runner-last-report.json"
```

> 完整 `agy` stdout/stderr 日志由脚本自动写入系统临时目录（`%TEMP%\roadmap-runner-logs\<repo-name>\`），**绝不写入目标仓库**，也不得全量打印回主会话上下文。

### 第 3 步：输出精简汇总战报

脚本退出后，读取其终端摘要或 `--report-json` 结果，仅向用户输出紧凑战报：

- **总体状态**：`completed` / `checkpoint_paused` / `max_stages_reached` / `blocked` / `failed`
- **已提交阶段清单**：阶段 ID、commit 短哈希、commit message、交接文档相对路径
- **验证摘要**：每阶段独立复验命令与通过状态
- **停机 / 阻塞说明**（如有）：明确列出停机原因、日志路径、保留在工作区的 `git diff` 提示，以及需要人工决策的具体选项

## 内置资源

- Schema：`schemas/stage_result.schema.json`
- Prompt 模板：`templates/stage_prompt.md`
- 交接模板：`templates/handoff_template.md`
- 编排脚本：`scripts/run_roadmap.py`
