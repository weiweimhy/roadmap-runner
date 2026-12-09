# Antigravity Roadmap Runner (`roadmap-runner`)

**中文** | [English](README_EN.md) · 协议：[MIT License](LICENSE)

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-2EA043)
![Antigravity CLI](https://img.shields.io/badge/Runtime-Antigravity%20CLI%20%28agy%29-1F6FEB)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

**把多阶段开发清单（`docs/Roadmap.md`）交给 AI 自动推进——每个阶段拉起全新干净的 `agy` 进程编码、由外部脚本独立重跑测试、验证通过后自动本地 `git commit`，不靠长对话硬撑，也不怕 AI 乱推代码。**

> 仅依赖 Python 3.10+ 标准库、`git` 与 `agy` CLI（零第三方依赖）。既可直接作为 **CLI 工具**在终端运行，也可安装为 **Agent Skill** 在 Antigravity 对话中触发。

---

## 它能帮你做什么？

你只需要在目标项目里维护一份带勾选框的 `docs/Roadmap.md`（写清每个阶段要做什么、用什么命令验收），然后启动 `roadmap-runner`：

```text
docs/Roadmap.md（待办阶段清单）
        │
        ▼
  1. 读取下一个未完成阶段 + 上一阶段交接记录
  2. 拉起全新无状态 agy 进程执行当前阶段（不积累长对话噪音）
  3. 外部 Python 门禁独立校验：
     JSON 输出契约 → diff 与敏感文件检查 → 独立重跑验收命令 → 交接与 [x] 勾选
        │
   ┌────┴────┐
  通过      失败 / 命中 [CHECKPOINT]
   │         │
本地 commit  测试失败自动带报错定点修复 1 次；仍败或遇检查点则停机保留现场
   │
   └──► 自动进入下一阶段（直到达成批次上限或全部完成）
```

## 为什么不用单次长对话让 AI 一直写？

| 常见痛点 | `roadmap-runner` 的做法 |
| :--- | :--- |
| **对话越长越容易失忆、跑偏** | **每阶段开新进程**：状态全落在磁盘（Roadmap / Spec / Handoff），每阶段只喂最小上下文，绝不预读未来阶段 |
| **AI 嘴上说“测试过了”，实际没跑或改坏了** | **五道提交前确定性门禁**：外部脚本独立重跑验收命令并校验结构化输出、交接文档与 `[x]` 勾选，不轻信 AI 自述 |
| **怕无人值守乱 `push` 或误提交 `.env` 密钥** | **硬安全红线**：默认拦截 `main`/`master` 与密钥/凭证文件，**严禁**执行 `git push` / `rebase` / `reset --hard` / `clean -fd`，原日志仅落系统临时目录 |
| **跑一半遇到限流、断连或报错白费进度** | **分级容错与续跑**：网络/限流自动指数退避重试；验收失败定向修复 1 次即两轮止损；鉴权/超时立即停机保留现场，支持 `--resume-dirty` 续跑 |

> **适用场景**：已拆解好里程碑清单、具备可执行自动化测试/构建命令的中长期项目。**不适合**需求高度模糊的探索式原型、无任何自动化校验的主观改动，或需直接联动远程自动部署的生产变更。

---

## 快速开始

支持两种使用方式：**① 直接用 CLI 运行**（按下方步骤 1–2，推荐先体验）；**② 安装为 Agent Skill**（见步骤 4，之后可在 Antigravity 主会话中直接让它帮你体检并推进项目）。

### 前置条件

- Python 3.10+、`git`（已配置本地 `user.name` 与 `user.email`）、`agy` CLI（已完成登录认证，或通过 `--agy-bin` 指定路径）。

### 1. 目标仓库最小准备

只需在目标仓库准备一份 `docs/Roadmap.md` 即可启动（中大型项目可扩展为三层文档骨架与 `.roadmap-runner.json`，见 [使用与配置手册](docs/使用与配置手册.md)）：

```markdown
# 项目演进 Roadmap
- 默认验证命令：`python -m unittest discover -s tests -v`

- [ ] **M1-S1** 初始化核心模块与基础单测 | 验收：`python -m unittest tests.test_core -v`
- [ ] **M1-S2** [CHECKPOINT] 完成集成测试并等待人工验收
```

### 2. 静态体检、干跑核验与自动推进

```powershell
# 1) 静态体检（不调用 agy、不改文件，带行号检查格式、断链与重复 ID）
python scripts/run_roadmap.py --repo /path/to/target-repo --lint

# 2) 干跑核验（不调用 agy，解析下一阶段、附带体检提示并打印 Prompt）
python scripts/run_roadmap.py --repo /path/to/target-repo --dry-run

# 3) 建议先在目标仓库切到功能分支，再启动自动推进（默认最多 3 个阶段）
python scripts/run_roadmap.py `
  --repo /path/to/target-repo `
  --max-stages 4 `
  --mode accept-edits `
  --report-json "$env:TEMP/roadmap-runner-report.json"
```

```bash
# Bash / macOS / Linux 等价命令
python3 scripts/run_roadmap.py --repo /path/to/target-repo --lint
python3 scripts/run_roadmap.py --repo /path/to/target-repo --dry-run
python3 scripts/run_roadmap.py --repo /path/to/target-repo --max-stages 4 --mode accept-edits
```

### 3. 运行本仓库自测

```powershell
python -m unittest discover -s tests -v
```

### 4. 作为 Agent Skill 安装

将以下 5 个核心运行时文件按相同目录结构复制到你的 Skill 目录（如 `~/.agents/skills/roadmap-runner/`）即可在主会话中按 [SKILL.md](SKILL.md) 触发：

`SKILL.md` · `schemas/stage_result.schema.json` · `templates/stage_prompt.md` · `templates/handoff_template.md` · `scripts/run_roadmap.py`

---

## 关键使用注意事项

- **Git 分支与 `.gitignore`**：`--repo` 必须指向 Git 仓库根目录；游离 HEAD 与 `main`/`master` 默认被拦截（建议切功能分支或显式 `--allow-main`）。门禁 5 提交使用 `git add -A`，务必在目标仓库 `.gitignore` 中忽略构建产物与本地缓存。
- **永不自动推送**：编排器仅做本地 `git commit`，批次结束后请人工审阅 `git log` 与 `git diff` 再自行推送。
- **验收命令安全与先 `--dry-run`**：门禁 4 会通过系统 Shell 执行验收命令，**切勿在未审查的第三方仓库盲跑**，首次接入务必先 `--dry-run` 核对 `resolved_verify_cmd`；引擎会在启动时锁定已有验收命令基线防止 Worker 篡改绕过。
- **半成品续跑**：异常中断留下脏工作区时，先检查 `git status` / `git diff`，确认保留后传 `--resume-dirty` 续跑。
- **个人全局规则防递归**：引擎自动注入 `ROADMAP_RUNNER_ACTIVE=1` 与 `--disable-slash-commands`；若你的全局 `AGENTS.md` / `GEMINI.md` 含自动提交或跨 Agent 复核规则，建议补充：`当 ROADMAP_RUNNER_ACTIVE=1 时仅完成当前单阶段，严禁自行 git commit/push、再调编排或输出收尾提醒`。
- **权限与进度观测**：手动 CLI 默认 `--mode accept-edits`，可按需传 `--mode auto` 或 `--inherit-host-permissions` 原子继承 Antigravity 宿主权限预设（受 `.roadmap-runner.json` 显式 `mode` 保护不泄露 Turbo）；仓外 `--report-json` 路径支持阶段级增量原子刷写，终端实时输出 `[START]` / `[RETRY]` / `[VERIFY]` / `[DONE]` 进度。
- **退出码速查**：`0` 正常结束 / `checkpoint_paused` / `max_stages_reached` / `max_duration_reached` / `max_tokens_reached`；`2` 命中人工阻塞（`- [!]` 或 Worker 上报 `blocked`，附 `roadmap_marked_blocked` 只读核验）；`1` 配置/前置/鉴权/超时或门禁失败（日志写 `%TEMP%/roadmap-runner-logs/<repo-name>/`，并发锁写 `<git-dir>/roadmap-runner.lock`）。

---

## 延伸阅读与仓库导航

更多进阶配置、设计原理与本仓演进资料按需查阅：

| 文档 / 路径 | 说明 |
| :--- | :--- |
| [使用与配置手册](docs/使用与配置手册.md) | **推荐进阶阅读**：三层目录骨架、`Roadmap.md` 精确解析语法、20 个 CLI 参数表（含 `--lint`、`--inherit-host-permissions`、`--max-duration`、`--max-tokens`）、`.roadmap-runner.json` 配置、详细注意事项与排查 |
| [设计动机与流程图](docs/设计动机与流程图.md) | 痛点与方案对比、适用边界、完整 Mermaid 执行流程图与五道门禁机制详解 |
| [架构契约 (`architecture.md`)](docs/architecture.md) | 底层架构契约、`agy` CLI 实测协议、Schema 校验与门禁数据流 |
| [本仓演进 (`Roadmap.md`)](docs/Roadmap.md) | `roadmap-runner` 自身的里程碑进度与历史交接记录（[specs](docs/specs/) / [handoff](docs/handoff/)） |
| [维护与分发指南](docs/维护与分发.md) | 维护者全局规则配置指引与 `agent-skills` 白名单分发流程（[sync_to_agent_skills.py](scripts/sync_to_agent_skills.py)） |
| [AI 协作基座 (`AGENTS.md`)](AGENTS.md) | 本仓开发命令、隐形地雷与自主边界 |
| [MIT License](LICENSE) | 开源协议 |
