---
name: roadmap-runner
description: Run multi-stage Roadmap automation in a Git repository by launching a fresh stateless agy CLI worker per stage, enforcing deterministic verification and sensitive-file gates, and creating local commits without pushing; also lint, audit, or adapt a project's Roadmap.md to match the roadmap-runner parsing contract. Use when the user asks to auto-advance a project Roadmap, run stages unattended, execute a multi-stage implementation plan via external orchestration, or check/fix/format Roadmap.md for roadmap-runner compatibility.
---

# Roadmap Runner（Antigravity 自动推进器）

通过外部 Python 编排脚本逐阶段拉起全新无状态 `agy` 进程，基于磁盘交接文档与确定性门禁自动推进目标仓库的 `Roadmap.md`，避免主会话长程压缩漂移与 Token 阶梯税；同时内置静态体检（`--lint`）与格式适配流程，用于在开跑前把目标仓库的 `Roadmap.md` 校对或改造成可安全自动推进的契约格式。

## 防递归硬规则（最高优先级）

- 若当前进程环境变量 `ROADMAP_RUNNER_ACTIVE=1`，**严禁**执行本 Skill 或再次启动 `run_roadmap.py`，必须直接按单阶段 Worker 指令完成当前阶段任务。

## 执行模式路由（按用户意图二选一）

- **模式 A（Roadmap 体检 / 适配修复）**：当用户要求检查、校验、审查、修复或改造 `Roadmap.md` 以适配自动推进时执行，**严禁**顺手启动多阶段自动推进。
- **模式 B（多阶段自动推进）**：当用户明确要求开始自动推进、执行多个阶段或无人值守跑 Roadmap 时执行，**严禁**把多阶段代码改动拉回主会话亲自执行。

---

## 模式 A：Roadmap 体检与适配修复

### 1. 运行确定性静态体检

在目标仓库执行只读 `--lint`（不启动 `agy`、不改文件、不要求工作区干净，也不受分支保护拦截）：

```powershell
python "<skill-root>\scripts\run_roadmap.py" --repo "<repo-abs-path>" --lint
```

### 2. 结合仓库实情做语义审计

除脚本报出的带行号 `[ERROR]` / `[WARN]` 外，对照下方「Roadmap 格式与串联契约」检查静态正则无法完全判定的语义风险：

1. 是否将依赖人工 GUI 操作、真机/实机交互、外部审批的事项混写成了 `- [ ] **ID**`；
2. 涉及未授权新依赖、持久化 Schema 迁移或互斥架构选型的大阶段，是否缺少前置 `[PLAN] [CHECKPOINT]`；
3. 单阶段粒度是否过大（预计超过 10–15 分钟 / `1200s`），需要按垂直切片拆分并将细节下沉到 `docs/specs/`；
4. 头部 `全局契约`、`默认验证命令` 与行内 `Spec:` / `验收:` 是否与当前仓库 `AGENTS.md`、真实文件及可执行测试命令一致。

### 3. 按用户授权收口

- **仅要求检查 / 诊断**：严守只读，按「硬错误（带行号）/ 语义风险 / 建议改动」简洁输出清单，**不修改任何文件**。
- **要求修复 / 改造**：仅基于仓库真实事实就地修改 `Roadmap.md`（不捏造不存在的 Spec 文件或未实测的验收命令），修改后必须复跑 `--lint` 与 `--dry-run`，确认 **0 Error** 且下一阶段解析与 `resolved_verify_cmd` 符合预期，再向用户汇报 diff 并等待其决定是否启动自动推进。

---

## 模式 B：多阶段自动推进（严格 3 步）

主会话触发本模式时**只负责前置检查、启动外部脚本、汇报精简战报**，严禁把多阶段代码改动拉回主会话亲自执行。

### 第 1 步：前置检查

在目标 Git 仓库内快速确认：

1. 确认项目配置来源（默认可选的 `.roadmap-runner.json`；`--config` 可指定相对目标仓库的路径或绝对路径）。按 `--roadmap` > 配置的 `roadmap` > `docs/Roadmap.md` 找到 Roadmap，确认不含未解除的 `- [!]` 阻塞阶段；
2. 检查 `git status --porcelain` 工作区干净（若存在上次中断留下的半成品改动，先向用户确认清理还是传入 `--resume-dirty`）；
3. 检查当前分支是否受保护、是否匹配项目配置中的非空 `allow_branches` 白名单。若检测到当前位于 `main`/`master` 且工作区干净，**优先提议执行 `git switch -c auto/<stage-id>` 切短命分支**（绝不主动诱导 `--allow-main`）；`--allow-main` 仅在用户明确要求时传入，只豁免内置主分支保护，不豁免白名单或自定义受保护分支；
4. 运行参数以显式 CLI 为先，其次为项目配置：如 `max_stages`（内置默认 `3`，硬上限 `50`）、`timeout`、`max_duration`（整批总墙钟时长上限，如 `4h`/`90m`/`14400`，CLI 传 `0`/`none` 可覆盖关闭配置上限）、`max_tokens`（整批总 Token 预算上限，CLI 传 `0` 可覆盖关闭）、`mode`、`model`、`effort`。权限方面默认通过 `--inherit-host-permissions` 原子继承宿主持久化预设（仓库 `.roadmap-runner.json` 显式配置的 `mode` 优先级高于宿主继承）；仅当用户在会话中显式指定权限（如“用 auto 跑”、“用 turbo 跑”、“用 accept-edits 跑”）时，改传显式 `--mode` / `--dangerously-skip-permissions` 且不传 `--inherit-host-permissions`。验收命令按 CLI > 阶段行内 > `[PLAN]` 默认跳过 > Roadmap 头部 > 项目配置解析；`--forbid-path` 仅追加禁区。

### 第 2 步：启动外部 Python 编排引擎

先用 `--dry-run` 核对下一阶段解析、分支策略提示、附带体检提示与 Prompt 指针无误，再正式运行（若 `--dry-run` 报出 `[LINT-ERROR]` 或存在被静默忽略的待办行，必须先停下提醒用户按模式 A 修复，切勿盲跑）。**注意**：多阶段正式推进属于长耗时后台任务，主会话应以后台任务方式启动并等待通知，避免同步阻塞或误判卡死：

```powershell
# 1. 干跑核验（与正式推进传完全一致的权限参数；同步附带分支策略、解析权限与 Roadmap 体检提示）
python "<skill-root>\scripts\run_roadmap.py" --repo "<repo-abs-path>" --inherit-host-permissions --dry-run

# 2. 正式推进（默认原子继承宿主权限；完整过程日志落盘至 %TEMP%\roadmap-runner-logs\<repo-name>\，战报按仓库名隔离并增量刷新）
python "<skill-root>\scripts\run_roadmap.py" `
  --repo "<repo-abs-path>" `
  --max-stages 4 `
  --inherit-host-permissions `
  --report-json "$env:TEMP\roadmap-runner-logs\<repo-name>\last-report.json"
```

> 若用户明确要求特定权限模式（例如“用 auto 跑”、“用 turbo 跑”、“用 accept-edits 跑”），请去掉 `--inherit-host-permissions`，改为在干跑与正式命令中同步显式传入 `--mode <mode>`（以及按需 `--dangerously-skip-permissions`）。完整 `agy` stdout/stderr 日志由脚本自动写入系统临时目录（`%TEMP%\roadmap-runner-logs\<repo-name>\`），**绝不写入目标仓库**，也不得全量打印回主会话上下文。

### 第 3 步：输出精简汇总战报

脚本退出后，读取其终端摘要或 `--report-json` 结果，仅向用户输出紧凑战报：

- **总体状态**：`all_done` / `checkpoint_paused` / `max_stages_reached` / `max_duration_reached` / `max_tokens_reached` / `blocked_existing` / `blocked` / `failed`（干跑为 `dry_run`，体检为 `lint_passed` / `lint_failed`）
- **已提交阶段清单**：阶段 ID、commit 短哈希、commit message、交接文档相对路径
- **验证摘要**：每阶段独立复验命令与状态（执行通过为 `passed`，未执行为 `skipped`）
- **停机 / 阻塞说明**（如有）：明确列出停机原因、日志路径、保留在工作区的 `git diff` 提示，以及需要人工决策的具体选项

---

## Roadmap 格式与串联契约

编写、评审或改造目标仓库的 `Roadmap.md` 以适配本 Skill 时，必须满足以下解析与调度规则（与 `scripts/run_roadmap.py` 一致）：

- **头部元数据**：建议写明 `全局契约：[architecture.md](architecture.md)` 与 `默认验证命令：\`...\``（也支持英文 `Architecture Doc:` / `Default Verify Command:`）；命令必须用反引号包裹，契约链接指向真实本地文件。
- **可执行阶段行格式**：严格使用 `- [ ] **<StageID>** [PLAN] [CHECKPOINT] 任务描述 | Spec: [文件名](相对路径) | 验收: \`命令\``（`<StageID>` 仅含 `A-Za-z0-9_.-` 且全文档唯一，冒号不得写进 `**...**` 内；`[PLAN]`/`[CHECKPOINT]` 区分大小写；`Spec:` 与 `验收:`/`Verify:` 必须写在阶段同行内才会被解析）。
- **纯人工项隔离**：依赖人工 GUI 操作、外部实机安装或人工审批的核验项，**严禁**以 `- [ ] **ID**` 混入自动队列（否则无状态 Worker 会卡死），应独立成表或放在里程碑 `[CHECKPOINT]` 之后。
- **前置 `[PLAN]` 与 `[CHECKPOINT]`**：大阶段涉及未授权新依赖、持久化 Schema 迁移或互斥架构选型时，前置 `[PLAN] [CHECKPOINT]` 阶段先冻结契约并停机由人工拍板，避免编码 Worker 触发越权红线阻塞。
- **粒度与交接同步**：单阶段拆分为 10–15 分钟（`< 1200s`）内可自证闭环的垂直切片，模块级细节下沉至 `docs/specs/`；跨大阶段衔接前确保 `docs/handoff/` 最新交接文档与真实代码同步，防改目录（如自动生成产物）建议配入 `.roadmap-runner.json` 的 `forbid_paths`。

## 内置资源

- Schema：`schemas/stage_result.schema.json`
- Prompt 模板：`templates/stage_prompt.md`
- 交接模板：`templates/handoff_template.md`
- 编排与体检脚本：`scripts/run_roadmap.py`
