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

1. 确认项目配置来源（默认可选的 `.roadmap-runner.json`；`--config` 可指定相对目标仓库的路径或绝对路径）。按 `--roadmap` > 配置的 `roadmap` > `docs/Roadmap.md` 找到 Roadmap，确认不含未解除的 `- [!]` 阻塞阶段；
2. 检查 `git status --porcelain` 工作区干净（若存在上次中断留下的半成品改动，先向用户确认清理还是传入 `--resume-dirty`）；
3. 检查当前分支是否受保护、是否匹配项目配置中的非空 `allow_branches` 白名单。`--allow-main` 仅在用户明确要求时传入，只豁免内置主分支保护，不豁免白名单或自定义受保护分支；
4. 运行参数以显式 CLI 为先，其次为项目配置：如 `max_stages`（内置默认 `3`，硬上限 `8`）、`timeout`、`mode`、`model`、`effort`。验收命令按 CLI > 阶段行内 > Roadmap 头部 > 项目配置解析；`--forbid-path` 仅追加禁区。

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

- **总体状态**：`all_done` / `checkpoint_paused` / `max_stages_reached` / `blocked_existing` / `blocked` / `failed`（干跑为 `dry_run`）
- **已提交阶段清单**：阶段 ID、commit 短哈希、commit message、交接文档相对路径
- **验证摘要**：每阶段独立复验命令与状态（执行通过为 `passed`，未执行为 `skipped`）
- **停机 / 阻塞说明**（如有）：明确列出停机原因、日志路径、保留在工作区的 `git diff` 提示，以及需要人工决策的具体选项

## Roadmap 格式与串联契约

编写、评审或改造目标仓库的 `Roadmap.md` 以适配本 Skill 时，必须满足以下解析与调度规则（与 `scripts/run_roadmap.py` 一致）：

- **头部元数据**：建议写明 `全局契约：[architecture.md](architecture.md)` 与 `默认验证命令：\`...\``（也支持英文 `Architecture Doc:` / `Default Verify Command:`）。
- **可执行阶段行格式**：严格使用 `- [ ] **<StageID>** [PLAN] [CHECKPOINT] 任务描述 | Spec: [文件名](相对路径) | 验收: \`命令\``（`<StageID>` 仅含 `A-Za-z0-9_.-`；`Spec:` 与 `验收:`/`Verify:` 写在阶段行内才会被解析）。
- **纯人工项隔离**：依赖人工 GUI 操作、外部实机安装或人工审批的核验项，**严禁**以 `- [ ] **ID**` 混入自动队列（否则无状态 Worker 会卡死），应独立成表或放在里程碑 `[CHECKPOINT]` 之后。
- **前置 `[PLAN]` 与 `[CHECKPOINT]`**：大阶段涉及未授权新依赖、持久化 Schema 迁移或互斥架构选型时，前置 `[PLAN] [CHECKPOINT]` 阶段先冻结契约并停机由人工拍板，避免编码 Worker 触发越权红线阻塞。
- **粒度与交接同步**：单阶段拆分为 10–15 分钟（`< 1200s`）内可自证闭环的垂直切片，模块级细节下沉至 `docs/specs/`；跨大阶段衔接前确保 `docs/handoff/` 最新交接文档与真实代码同步，防改目录（如自动生成产物）建议配入 `.roadmap-runner.json` 的 `forbid_paths`。

## 内置资源

- Schema：`schemas/stage_result.schema.json`
- Prompt 模板：`templates/stage_prompt.md`
- 交接模板：`templates/handoff_template.md`
- 编排脚本：`scripts/run_roadmap.py`
