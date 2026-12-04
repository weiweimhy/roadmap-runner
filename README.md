# Antigravity Roadmap 自动推进器 (`roadmap-runner`)

**中文** | [English](README_EN.md) · 协议：[MIT License](LICENSE)

基于「**磁盘存状态 + 每阶段独立干净 `agy` 进程 + 外部 Python 确定性门禁与本地提交**」的长周期 AI 编程任务自动推进器。

- **当前状态**：M1 + M2 全部完成（核心编排引擎、项目级配置与 Skill 白名单分发均已就绪），详见 [docs/Roadmap.md](docs/Roadmap.md)。
- **零第三方依赖**：仅依赖 Python 3.10+ 标准库、`git` 与 `agy` CLI（Antigravity CLI）。
- **双形态兼容**：本仓库完整维护工程代码、测试与演进文档；作为 Agent Skill 分发时仅导出 5 个运行时核心文件，开箱独立运行。

---

## 为什么需要 `roadmap-runner`（痛点与场景）

使用 AI Coding Agent 连续推进多阶段研发任务时，单会话手动驱动或简单 `while` 脚本往往会遇到以下典型痛点：

| 痛点场景 | 传统单会话 / 简易循环脚本的问题 | `roadmap-runner` 的解法 |
| :--- | :--- | :--- |
| **长会话上下文腐烂与 Token 阶梯税** | 连续做 4–10 个功能阶段后，会话反复压缩导致遗忘架构约束、改坏旧模块，且每轮都要重付超长历史上下文费用。 | **每阶段拉起全新无状态 `agy` 进程**：仅按最小必要事实拼装上下文（`Roadmap.md` + `architecture.md` + 当前 `spec` + 上一阶段 `handoff` + 最近 3 条 `git log`），不预读未来阶段。 |
| **AI 口头宣称完成，实则漏测或漏写文档** | 纯靠 Prompt 约束不可靠，Agent 可能跳过测试、未勾选进度或编造通过结果。 | **五道提交前确定性门禁**：外部脚本独立校验结构化 JSON、非空变更与敏感文件、交接文档（`>= 100` 字节）与 Roadmap 勾选，并**独立重跑验收命令**后才允许提交。 |
| **无人值守遇限流 / 断网 / 报错直接中断或死循环** | 简单循环脚本不区分错误类型：遇 429 直接全停，或遇鉴权失效与测试报错无脑空转烧额度。 | **故障分级与半成品续跑**：429/EOF/502–504 指数退避重试（`30s -> 90s -> 240s` + 抖动）并注入半成品盘点提醒；验证失败允许附末尾 80 行 stderr 定点修复 1 次，仍败触发两轮止损停机；鉴权/配额/超时 0 重试停机保留现场。 |
| **担心自主 Agent 越权改敏感文件或误推远端** | 直接放权跑无人值守，存在提交 `.env`/私钥、改动部署目录、误推 `main` 或递归套娃风险。 | **多层代码级硬红线**：编排器自身严禁执行 `git push` / `rebase` / `reset --hard` / `clean -fd`；内置分支保护与白名单、敏感文件与禁改路径扫描；防并发锁与 `ROADMAP_RUNNER_ACTIVE=1` 防递归守卫；原始日志隔离在系统临时目录。 |
| **既想批量自动推进，又要在关键里程碑人工把关** | 全自动容易一路偏航，全手动又失去了批处理效率。 | **人机协同锚点**：原生支持 `[PLAN]` 自动细化施工图与 `[CHECKPOINT]` 里程碑自动停机，在关键节点交由人工复核后再继续下一批。 |

### 适用与不适用场景

- **非常适合**：已拆解好里程碑与阶段清单、具备可执行自动化测试/构建命令、希望按阶段稳步交付并保留每步独立 Git commit 与交接记录的中长期项目。
- **不适合**：需求高度模糊的探索式原型开发、无任何自动化校验手段的纯主观创意改动，或需要直接联动远程 CI/CD 自动部署的生产变更。

---

## 执行流程图

下面展示了从启动前置检查到五道提交前确定性门禁的完整闭环：

```mermaid
flowchart TD
    Start(["启动 run_roadmap.py"]) --> PreCheck["前置检查：配置校验 / Git 仓 / 分支保护 / 防并发锁 / 工作区状态"]
    PreCheck -->|失败| StopFail(["硬停机 failed（保留现场）"])
    PreCheck -->|通过| Parse["解析 Roadmap.md 下一阶段"]

    Parse --> CheckExisting{"存在阻塞标记 - [!] ?"}
    CheckExisting -->|是| StopBlockedExisting(["停机 blocked_existing（需先人工解除）"])
    CheckExisting -->|否| CheckDone{"还有待执行阶段 - [ ] ?"}
    CheckDone -->|否| StopAllDone(["正常结束 all_done"])
    CheckDone -->|是| DryRun{"是否 --dry-run ?"}
    DryRun -->|是| StopDry(["打印 Prompt 与指针后退出 dry_run"])
    DryRun -->|否| BuildPrompt["收集最小上下文并拼装阶段 Prompt"]

    BuildPrompt --> RunAgy["stdin 管道拉起全新无状态 agy Worker（注入 ROADMAP_RUNNER_ACTIVE=1）"]
    RunAgy --> Classify{"检查进程退出与 stderr"}
    Classify -->|鉴权失效 / 配额耗尽 / 权限拒绝 / 超时| StopFatal(["0 重试硬停机 failed（保留现场）"])
    Classify -->|429 / EOF / 502-504 瞬态故障| RetryCount{"瞬态重试 <= 3 次?"}
    RetryCount -->|是| Backoff["指数退避 30s / 90s / 240s + 抖动；若工作区脏则注入半成品盘点提醒"]
    Backoff --> RunAgy
    RetryCount -->|否| StopTransient(["超出重试上限停机 failed"])

    Classify -->|正常返回| Gate1["门禁 1：解析 JSON Schema 校验 status / stage_id / blocker_reason"]
    Gate1 -->|status = blocked| StopBlocked(["正常停机 blocked（输出阻塞原因与决策项）"])
    Gate1 -->|JSON 非法或字段不符| StopFail
    Gate1 -->|status = done| Gate2["门禁 2：git status 非空 + 敏感文件红线 + 项目禁改路径扫描"]
    Gate2 -->|违规或空改动| StopFail
    Gate2 -->|通过| Gate3["门禁 3：交接文档存在且 >= 100B + Roadmap 目标阶段已勾选 - [x]"]
    Gate3 -->|缺失| StopFail
    Gate3 -->|通过| Gate4["门禁 4：独立执行验收命令（CLI > 阶段行 > Roadmap 头部 > 项目配置）"]

    Gate4 -->|失败且尚未修复重试| VerifyRetry["注入失败输出末尾 80 行，定点修复重试 1 次"]
    VerifyRetry --> RunAgy
    Gate4 -->|修复后仍失败| StopVerifyFail(["两轮止损停机 failed（保留现场）"])

    Gate4 -->|通过| Gate5["门禁 5：复核分支保护与白名单 -> 本地 git add & git commit（严禁 push）"]
    Gate5 --> CheckCP{"阶段含 [CHECKPOINT] 标记?"}
    CheckCP -->|是| StopCP(["里程碑停机 checkpoint_paused（等待人工验收）"])
    CheckCP -->|否| CheckMax{"已达 max_stages 上限?"}
    CheckMax -->|是| StopMax(["达到本批上限 max_stages_reached"])
    CheckMax -->|否| Parse
```

---

## 核心特性

- **零上下文漂移**：每阶段独立拉起干净 `agy` 进程，通过磁盘资产传递上下文，不积累会话垃圾。
- **强制结构化返回**：通过 UTF-8 `stdin` 管道（不传 `-p`）调用 `agy --output-format json --json-schema schemas/stage_result.schema.json`，兼容 `structured_output` / `response` 多层封包提取与全字段校验。
- **五道确定性门禁**：
  1. JSON 结构与业务字段完整（`status == "done"`、`stage_id` 一致、`blocker_reason == ""`）；
  2. 工作区改动非空，未触碰 `.env*`（豁免 `.env.example` / `.sample` / `.template`）、私钥/凭证缓存或自定义禁改路径；
  3. 交接文档真实落盘且 `>= 100` 字节，且 `Roadmap.md` 中对应阶段已勾选 `- [x]`；
  4. 独立复验命令返回码为 `0`（失败允许 1 次带末尾 80 行输出的定点修复重试）；
  5. 启动时锁定已有阶段的验收命令基线；复验后重新检查分支、HEAD、变更路径和阶段产物。编排器仅做本地 `git commit`，绝不执行 `git push` / `rebase` / `reset --hard` / `clean -fd`。
- **并发与日志隔离**：使用 `<git-dir>/roadmap-runner.lock`（兼容 `git worktree`）防并发，过期 PID 锁自动回收；每轮 `agy` 原始输出仅写入系统临时目录（`%TEMP%/roadmap-runner-logs/<repo-name>/`），绝不污染目标仓库。

---

## 目标仓库约定：Roadmap 三层骨架

推荐在目标仓库采用「薄索引 + 全局契约 + 单阶段施工图/交接」三层文档结构（小型项目可省略 `architecture.md` 与 `specs/`，仅保留 `docs/Roadmap.md`）：

```text
target-repo/
├── docs/
│   ├── Roadmap.md              # 进度真相源（由引擎自动解析）
│   ├── architecture.md         # 可选：全局架构契约与不变量
│   ├── specs/                  # 可选：单阶段施工图（仅在阶段行内链接时按需读取）
│   └── handoff/                # 阶段交接记录（每阶段结束由 Worker 写入）
└── .roadmap-runner.json        # 可选：项目级默认配置
```

### `docs/Roadmap.md` 标准示例

引擎通过约定语法自动识别默认验证命令、全局契约、阶段状态、Spec 链接、行内验收命令以及特殊标记：

```markdown
# 项目演进 Roadmap

- 全局契约：[architecture.md](architecture.md)
- 默认验证命令：`python -m unittest discover -s tests -v`

## M1：核心功能

- [x] **M1-S1** 初始化核心模块与基础单测 | 验收：`python -m unittest tests.test_core -v` | 交接：[M1-S1](handoff/M1-S1-init.md)
- [ ] **M1-S2** 实现配置加载与校验 | Spec：[M1-S2](specs/M1-S2-config.md) | 验收：`python -m unittest tests.test_config -v`
- [ ] **M1-S3** [CHECKPOINT] 完成集成测试并等待人工验收
- [ ] **M2-P0** [PLAN] 基于 M1 真实代码细化 M2 施工图到 `docs/specs/`
```

- **四态复选框**：`- [ ]` 待执行（按文档顺序取第一项）、`- [x]` 已完成、`- [!]` 阻塞（存在任意一项时引擎立即停机等待人工解除）、`- [-]` 已取消（自动跳过）。
- **中英文关键字双兼容**：同时支持中文标签（`全局契约`、`默认验证命令`、`验收`、`Spec`）与不区分大小写的英文标签（`Architecture`、`Default Verify`、`Verify`、`Spec`）。
- **特殊标记**：`[PLAN]` 指示 Worker 仅产出或修正后续阶段的施工图文档；`[CHECKPOINT]` 指示该阶段提交后自动停机等待人工验收。

---

## 快速开始

### 前置条件

- Python 3.10+
- `git`（已配置本地 `user.name` 与 `user.email`）
- `agy` CLI 已安装且完成登录认证（可通过 `--agy-bin` 指定自定义可执行文件路径）

### 1. 干跑核验（不调用 `agy`，仅解析下一阶段并打印 Prompt）

```powershell
# PowerShell
python scripts/run_roadmap.py `
  --repo /path/to/target-repo `
  --dry-run
```

```bash
# Bash / macOS / Linux
python3 scripts/run_roadmap.py \
  --repo /path/to/target-repo \
  --dry-run
```

### 2. 自动推进目标仓库（默认推进最多 3 个阶段）

```powershell
# 建议先在目标仓库切到功能分支，如 git checkout -b feat/roadmap-auto
python scripts/run_roadmap.py `
  --repo /path/to/target-repo `
  --max-stages 4 `
  --mode accept-edits `
  --report-json "$env:TEMP/roadmap-runner-report.json"
```

### 3. 运行本仓库自测

```powershell
python -m unittest discover -s tests -v
```

### 4. 常用 CLI 参数速查

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--repo` | 当前工作目录 | 目标 Git 仓库路径 |
| `--config` | `.roadmap-runner.json`（可选） | 指定配置文件；相对路径以目标仓库为基准，也支持绝对路径 |
| `--roadmap` | `docs/Roadmap.md` | Roadmap 相对路径 |
| `--max-stages` | `3` | 单次运行最多连续推进的阶段数（硬上限 `8`） |
| `--timeout` | `1200` | 单阶段超时秒数（同时透传给 `agy --print-timeout`） |
| `--model` | 不传（用 CLI 默认） | 透传给 `agy --model` |
| `--effort` | 不传 | 透传给 `agy --effort`（`low` / `medium` / `high` / `xhigh` / `max`） |
| `--mode` | `accept-edits` | 透传给 `agy --mode`（`accept-edits` / `auto` / `plan`） |
| `--verify-cmd` | 自动解析 | 显式覆写提交前独立复验命令（传 `none` 可跳过阶段复验） |
| `--forbid-path` | 空（可重复） | 额外禁止自动改动的相对路径前缀（如 `deploy/`、`migrations/`） |
| `--allow-main` | `false` | 显式允许在 `main` / `master` 分支本地自动提交 |
| `--resume-dirty` | `false` | 允许在脏工作区续跑，并向首轮 Worker 注入半成品盘点提醒 |
| `--dangerously-skip-permissions` | `false` | 透传给 `agy`（仅在完全信任的沙箱或测试仓谨慎启用） |
| `--agy-bin` | `agy` | 自定义 `agy` 可执行文件路径（自定义环境或模拟测试用） |
| `--report-json` | 不落盘 | 将结构化运行战报写入指定 JSON 文件路径 |
| `--dry-run` | `false` | 仅解析下一阶段并打印拼装好的 Prompt 与上下文指针 |

---

## 项目配置：`.roadmap-runner.json`

在目标仓库根目录创建 `.roadmap-runner.json` 即可声明项目级默认值，所有字段均可省略。默认文件不存在时沿用内置默认值；显式指定的 `--config` 不存在、JSON 无效、存在未知字段或取值不合法时，即使是 `--dry-run` 也会以退出码 `1` 停止。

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

- **参数优先级**：显式 CLI 参数 > 项目配置 > 内置默认值（`max_stages` 为 `1–8` 整数，`timeout` 为正整数）。
- **复验命令优先级**：`--verify-cmd` > 阶段行内 `验收` > Roadmap 头部 `默认验证命令` > `default_verify_cmd`；全部未设置时不执行，显式 `--verify-cmd none` 跳过复验。
- **禁改路径**：`forbid_paths` 与 `--forbid-path` 取并集；内置敏感文件规则始终强制生效。
- **分支保护**：`protected_branches` 按完整分支名精确匹配；`--allow-main` 仅豁免内置 `main` / `master` 保护。配置非空 `allow_branches` 时按区分大小写的通配符匹配且必须至少命中一项，`--allow-main` 也不能绕过白名单。

---

## 作为 Agent Skill 安装

本仓库天然符合 Agent Skill 目录规范，只需将以下 5 个运行时文件按相同目录结构复制到你的 Skill 目录（例如 `~/.agents/skills/roadmap-runner/`）即可在主会话中按 `SKILL.md` 触发：

`SKILL.md` · `schemas/stage_result.schema.json` · `templates/stage_prompt.md` · `templates/handoff_template.md` · `scripts/run_roadmap.py`

> 如果你在多台机器上维护独立的 `agent-skills` 源仓库或全局规则同步脚本，请参阅 [维护者指南：全局规则配置与 `agent-skills` 多机分发](docs/维护与分发.md)。

---

## 仓库结构与文档导航

### 核心运行时资产（Skill 白名单 5 件套）

| 路径 | 职责说明 |
| :--- | :--- |
| [SKILL.md](SKILL.md) | Agent Skill 定义（防递归守卫、主会话 3 步触发流程与战报格式） |
| [scripts/run_roadmap.py](scripts/run_roadmap.py) | 零第三方依赖 Python 编排引擎（解析、调度、五道门禁与故障恢复） |
| [schemas/stage_result.schema.json](schemas/stage_result.schema.json) | 强制 Worker 返回的结构化 JSON Schema |
| [templates/stage_prompt.md](templates/stage_prompt.md) | 外部脚本固定拼装的单阶段 Worker Prompt 模板 |
| [templates/handoff_template.md](templates/handoff_template.md) | 阶段交接文档标准模板 |

### 工程测试、分发与规划文档

| 路径 | 职责说明 |
| :--- | :--- |
| [README_EN.md](README_EN.md) | English documentation |
| [LICENSE](LICENSE) | MIT 开源协议 |
| [AGENTS.md](AGENTS.md) | AI 协作基座（验证命令、加速导航、隐形地雷与自主边界） |
| [docs/architecture.md](docs/architecture.md) | 架构契约、`agy` CLI 实测协议、Roadmap 解析语法与门禁数据流 |
| [docs/Roadmap.md](docs/Roadmap.md) | 本仓库演进进度真相源 |
| [docs/维护与分发.md](docs/维护与分发.md) | 维护者全局规则配置指引与 `agent-skills` 白名单分发流程 |
| [docs/specs/](docs/specs/) / [docs/handoff/](docs/handoff/) | 各阶段施工图（[M2-S1](docs/specs/M2-S1-repo-config.md)、[M2-S2](docs/specs/M2-S2-distribution-and-rules.md)）与交接记录（[M1](docs/handoff/M1-S1-S3-mvp-bootstrap.md)、[M2-S1](docs/handoff/M2-S1-repo-config.md)、[M2-S2](docs/handoff/M2-S2-distribution-and-rules.md)） |
| [tests/test_run_roadmap.py](tests/test_run_roadmap.py) | 标准库 `unittest` 单元测试与临时 Git 仓故障演练套件 |
| [scripts/sync_to_agent_skills.py](scripts/sync_to_agent_skills.py) | 可选维护工具：白名单导出、索引登记与只读漂移检查 |
| [tests/test_sync_to_agent_skills.py](tests/test_sync_to_agent_skills.py) | 临时目录分发测试与导出后的独立运行验证 |

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
