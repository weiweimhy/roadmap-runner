# Antigravity Roadmap 自动推进器 (`roadmap-runner`)

基于「**磁盘存状态 + 每阶段独立干净 `agy` 进程 + 外部 Python 确定性门禁与本地提交**」的长周期 AI 编程任务自动推进器。

- **当前进度**：`M2-S1` 已完成，支持目标仓库的项目级配置；下一阶段为 `M2-S2`（全局规则同步指引与 `agent-skills` 分发），详见 [docs/Roadmap.md](docs/Roadmap.md)。
- **双形态兼容**：本仓库既是独立维护的工程项目，又完全遵循 Agent Skill 目录规范（`SKILL.md` + `schemas/` + `templates/` + `scripts/run_roadmap.py`），可直接复制到 `~/.agents/skills/roadmap-runner/` 或纳入 `agent-skills` 统一分发。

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
| [docs/handoff/M1-S1-S3-mvp-bootstrap.md](docs/handoff/M1-S1-S3-mvp-bootstrap.md) | M1 核心闭环收口交接文档（含实测结果与接续入口） |
| [schemas/stage_result.schema.json](schemas/stage_result.schema.json) | 强制 Worker 返回的结构化 JSON Schema |
| [templates/stage_prompt.md](templates/stage_prompt.md) | 外部脚本固定拼装的 Worker Prompt 模板 |
| [templates/handoff_template.md](templates/handoff_template.md) | 阶段交接文档标准模板 |
| [scripts/run_roadmap.py](scripts/run_roadmap.py) | 零第三方依赖 Python 编排引擎 |
| [tests/test_run_roadmap.py](tests/test_run_roadmap.py) | 标准库 `unittest` 单元测试与临时 Git 仓故障演练套件 |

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

## 目标仓库文档建议

目标仓库可按项目体量采用三层（或单层薄 Roadmap）规划文档，详见 [docs/architecture.md](docs/architecture.md)：

- `docs/Roadmap.md`：使用 `- [ ]` / `- [x]` / `- [!]` / `- [-]` 四态复选框与 `**M1-S1**` 唯一阶段 ID；
- `docs/architecture.md`（可选）：全局不变量与接口契约；
- `docs/specs/<stage-id>-*.md`（可选）：单阶段施工图；
- `docs/handoff/<stage-id>-*.md`：每阶段收尾自动产出的精炼交接日志。
