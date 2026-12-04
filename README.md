# Antigravity Roadmap 自动推进器 (`roadmap-runner`)

基于「**磁盘存状态 + 每阶段独立干净 `agy` 进程 + 外部 Python 确定性门禁与本地提交**」的长周期 AI 编程任务自动推进器。

- **当前进度**：M1 + M2 全部完成：核心编排、项目级配置与分发工具均已就绪，详见 [docs/Roadmap.md](docs/Roadmap.md)。
- **双形态兼容**：本仓库独立维护工程、测试与规划文档；分发时只导出 5 个运行时文件，按相同目录布局在 `agent-skills` 中独立运行。

## 核心特性

- **零上下文漂移**：每个阶段拉起全新无状态 `agy` 进程，通过 `Roadmap.md` + `architecture.md` + 当前阶段 `spec` + 上一阶段 `handoff` + 最近 3 条 `git log` 传递最小必要事实。
- **强制结构化返回**：使用本机 `agy` 原生 `--output-format json --json-schema schemas/stage_result.schema.json`（stdin 管道输入，不传 `-p`），并自动兼容 `structured_output` / `response` 多层封装提取。
- **五道提交前确定性门禁**：
  1. JSON 状态与字段完整性校验（`status == "done"`、`stage_id` 一致且 `blocker_reason == ""`）；
  2. 变更非空、敏感文件红线（`.env*` / 私钥 / 凭证缓存，豁免 `.env.example`/`.sample`/`.template`）与项目禁改路径扫描；
  3. 产物完整性校验（交接文档真实存在且 `>= 100` 字节、`Roadmap.md` 目标阶段已勾选 `- [x]`）；
  4. 按 CLI、阶段、Roadmap、项目配置的优先级选择命令，独立复验；
  5. 正式运行前及本地提交前均检查分支保护与项目白名单；不执行 `git push` / `rebase` / `reset --hard` / `clean -fd`。
- **故障分级与半成品续跑**：
  - 瞬态网络 / `429` / `EOF` / `502-504`：指数退避重试（`30s -> 90s -> 240s` + 随机抖动，上限 3 次），重试前自动检测脏工作区并注入「先盘点半成品再续写」提醒；
  - 独立验证命令失败：允许 1 次带失败输出末尾 80 行的定点修复重试，仍失败触发两轮止损硬停机；
  - 认证失效 / 额度耗尽 / 非交互权限拒绝 / 单阶段超时：0 重试立刻硬停机，保留工作区现场供人工排障；
  - 支持 `[PLAN]` 自动细化阶段与 `[CHECKPOINT]` 里程碑人工验收停机点。
- **零第三方依赖**：仅依赖 Python 3.10+ 标准库、`git` 与 `agy` CLI。

## 文档与资产导航

| 路径 | 职责说明 |
| :--- | :--- |
| [AGENTS.md](AGENTS.md) | AI 协作基座（验证命令、加速导航、隐形地雷与自主边界） |
| [SKILL.md](SKILL.md) | `roadmap-runner` Skill 主定义（主会话 3 步触发流程与战报格式） |
| [docs/Roadmap.md](docs/Roadmap.md) | 本仓库唯一进度真相源（四态进度、当前焦点与下一步指针） |
| [docs/architecture.md](docs/architecture.md) | 架构契约、本机 `agy` CLI 实测协议与五道门禁数据流 |
| [M2-S1 施工图](docs/specs/M2-S1-repo-config.md) / [交接](docs/handoff/M2-S1-repo-config.md) | 项目配置契约与验证记录 |
| [M2-S2 施工图](docs/specs/M2-S2-distribution-and-rules.md) / [交接](docs/handoff/M2-S2-distribution-and-rules.md) | 分发契约、验收记录与部署边界 |
| [docs/handoff/M1-S1-S3-mvp-bootstrap.md](docs/handoff/M1-S1-S3-mvp-bootstrap.md) | M1 核心闭环收口交接文档（含实测结果与接续入口） |
| [schemas/stage_result.schema.json](schemas/stage_result.schema.json) | 强制 Worker 返回的结构化 JSON Schema |
| [templates/stage_prompt.md](templates/stage_prompt.md) | 外部脚本固定拼装的 Worker Prompt 模板 |
| [templates/handoff_template.md](templates/handoff_template.md) | 阶段交接文档标准模板 |
| [scripts/run_roadmap.py](scripts/run_roadmap.py) | 零第三方依赖 Python 编排引擎 |
| [tests/test_run_roadmap.py](tests/test_run_roadmap.py) | 标准库 `unittest` 单元测试与临时 Git 仓故障演练套件 |
| [scripts/sync_to_agent_skills.py](scripts/sync_to_agent_skills.py) | 白名单导出、索引登记与只读漂移检查 |
| [tests/test_sync_to_agent_skills.py](tests/test_sync_to_agent_skills.py) | 临时目录分发测试与导出后的独立运行验证 |

## 快速开始

### 1. 干跑检查（不调用 `agy`，仅解析下一阶段与拼装 Prompt）

```powershell
python D:\WorkSapce\apps\roadmap-runner\scripts\run_roadmap.py `
  --repo D:\path\to\target-repo `
  --dry-run
```

### 2. 推进目标仓库（默认推进最多 3 个阶段）

```powershell
python D:\WorkSapce\apps\roadmap-runner\scripts\run_roadmap.py `
  --repo D:\path\to\target-repo `
  --max-stages 4 `
  --model gemini-4-neon-high `
  --mode accept-edits
```

### 3. 常用 CLI 参数

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--repo` | 当前工作目录 | 目标 Git 仓库路径 |
| `--config` | `.roadmap-runner.json`（可选） | 指定配置文件；相对路径以目标仓库为基准，也可传绝对路径 |
| `--roadmap` | `docs/Roadmap.md` | Roadmap 相对路径 |
| `--max-stages` | `3` | 单次运行最多连续推进的阶段数（硬上限 `8`） |
| `--timeout` | `1200` | 单阶段超时秒数（同时传给 `--print-timeout`） |
| `--model` | 不传（用 CLI 默认） | 透传给 `agy --model` |
| `--effort` | 不传 | 透传给 `agy --effort`（`low`/`medium`/`high`/`xhigh`/`max`） |
| `--mode` | `accept-edits` | 透传给 `agy --mode`（`accept-edits`/`auto`/`plan`） |
| `--verify-cmd` | 自动解析 | 显式覆写提交前独立复验命令（传 `none` 可跳过阶段复验） |
| `--forbid-path` | 空（可重复） | 额外禁止自动改动的相对路径前缀（如 `deploy/`、`migrations/`） |
| `--allow-main` | `false` | 显式允许在 `main`/`master` 分支本地自动 commit |
| `--resume-dirty` | `false` | 允许在脏工作区续跑，并向首轮 Worker 注入半成品盘点提醒 |
| `--dangerously-skip-permissions` | `false` | 透传给 `agy`（仅在完全信任的沙箱/测试仓谨慎启用） |
| `--agy-bin` | `agy` | 自定义 `agy` 可执行文件路径（测试或自定义环境用） |
| `--report-json` | 不落盘 | 将结构化运行战报写入指定 JSON 文件路径 |
| `--dry-run` | `false` | 仅解析并打印拼装好的 Prompt 与上下文指针 |

### 4. 运行自测

```powershell
python -m unittest discover -s tests -v
```

## 项目配置：`.roadmap-runner.json`

在目标仓库根目录创建以下 JSON 文件即可设置默认值；所有字段均可省略。未找到默认文件时沿用内置默认值；显式指定的 `--config` 不存在、JSON 无效、字段未知或取值不合法时，即使是 `--dry-run` 也会以退出码 `1` 停止。

```json
{
  "roadmap": "docs/Roadmap.md",
  "default_verify_cmd": "python -m unittest discover -s tests -v",
  "forbid_paths": ["deploy/", "migrations/"],
  "protected_branches": ["release"],
  "allow_branches": ["feat/*", "chore/*"],
  "max_stages": 4,
  "timeout": 900,
  "mode": "accept-edits",
  "model": "gemini-4-neon-high",
  "effort": "high"
}
```

- **运行参数**：显式 CLI 值 > 项目配置 > 上表内置默认值。`max_stages` 为 1–8 的整数，`timeout` 为正整数。
- **独立复验**：`--verify-cmd` > 阶段行内「验收」 > Roadmap 头部「默认验证命令」 > `default_verify_cmd`。全部未设置则不执行；显式 `--verify-cmd none` 跳过复验。
- **禁改路径**：`forbid_paths` 与可重复的 `--forbid-path` 取并集；内置敏感文件规则始终生效。
- **分支**：`protected_branches` 按完整分支名匹配；`--allow-main` 仅可豁免内置的 `main` / `master` 保护。非空 `allow_branches` 按区分大小写的通配符匹配，必须命中至少一项，`--allow-main` 也不能绕过。上例中即使传入该开关，`main` 仍不在白名单内。

## 全局规则配置指引

建议将以下两条写入 `~/.agents/global-rules` 的共享规则源文件 `common.md`，不要手改宿主生成的规则文件：

1. **Worker 守卫**：当 `ROADMAP_RUNNER_ACTIVE=1` 时，只执行当前阶段；不得再次调用 `roadmap-runner` 或其他外层编排，不得自行 `git commit` / `git push`、跨 Agent 委派或输出主会话收尾提醒。触发两轮止损或遇到需确认的红线时，直接返回 `blocked` 并填写 `blocker_reason`，由外层编排处理。
2. **长期 Roadmap 三层骨架**：索引层用 `docs/Roadmap.md` 记录唯一阶段 ID（如 `**M1-S1**`）、四态复选框与下一步；契约层用 `docs/architecture.md` 记录全局不变量；阶段层用 `docs/specs/` 放施工图、`docs/handoff/` 放交接与实测结果。阶段完成时勾选索引并链接交接。不需要拆分的小项目可保留薄 Roadmap，格式见 [架构契约](docs/architecture.md)。

从规则源目录运行 `pwsh -NoProfile -File ./Sync-GlobalRules.ps1` 同步，再用 `pwsh -NoProfile -File ./Sync-GlobalRules.ps1 -Check` 检查生成文件是否一致。分发脚本不会修改全局规则。

## 接入 `agent-skills` 分发与多机部署

1. 在本工程根目录指定 **agent-skills 源仓库**，不要指向部署克隆 `~/.agents/skills`。依次预览、同步、核对；每步成功后再继续。

   ```powershell
   $env:AGENT_SKILLS_REPO = '<agent-skills-repo>'
   python scripts/sync_to_agent_skills.py --dry-run
   python scripts/sync_to_agent_skills.py
   python scripts/sync_to_agent_skills.py --check
   ```

   也可用 `--target-repo` 显式指定源仓。目标 Skill 子目录会被整理为白名单镜像，多余文件及空目录将删除；其他技能不变。目标已有 `SKILLS.md` 时自动登记，`--skip-inventory` 可跳过。只读的 `--check` 返回 `0` 表示无漂移，`1` 表示有差异或错误。

2. 在 **agent-skills 源仓**运行仓库校验。审阅 `git status` 与变更后，仅在批准发布时提交并推送本次分发内容：

   ```powershell
   Set-Location -LiteralPath $env:AGENT_SKILLS_REPO
   pwsh -NoProfile -File ./scripts/validate-skills.ps1
   git status --short
   git add -- roadmap-runner
   if (Test-Path SKILLS.md) { git add -- SKILLS.md }
   git diff --cached
   git commit -m "feat(skills): 分发 roadmap-runner"
   git push
   ```

3. 在有独立源仓和部署克隆的机器上，从已推送且干净的源仓运行 `pwsh -NoProfile -File ./scripts/sync-deployment.ps1`，快进更新 `~/.agents/skills`。其他仅有部署克隆的机器可在克隆目录运行 `pwsh -NoProfile -File ./scripts/sync-machine.ps1`。不要将步骤 1 改为向部署克隆导出；Python 分发脚本不执行提交、推送或部署。
