# Antigravity Roadmap 自动推进器 (`roadmap-runner`)

**中文** | [English](README_EN.md) · 协议：[MIT License](LICENSE)

基于「**磁盘存状态 + 每阶段独立干净 `agy` 进程 + 外部 Python 确定性门禁与本地提交**」的长周期 AI 编程任务自动推进器。

- **当前状态**：M1 + M2 全部完成（核心编排引擎、项目级配置与 Skill 白名单分发均已就绪），详见 [docs/Roadmap.md](docs/Roadmap.md)。
- **零第三方依赖**：仅依赖 Python 3.10+ 标准库、`git` 与 `agy` CLI（Antigravity CLI）。
- **双形态兼容**：本仓库完整维护工程代码、测试与演进文档；作为 Agent Skill 分发时仅导出 5 个运行时核心文件，开箱独立运行。

---

## 核心能力

- **零上下文漂移**：每阶段拉起全新无状态 `agy` 进程，仅注入当前阶段最小必要磁盘上下文，不积累会话垃圾、不预读未来阶段。
- **五道提交前确定性门禁**：外部脚本强制校验结构化 JSON 输出、非空变更与敏感/禁改文件、交接文档（`>= 100` 字节）与 Roadmap `[x]` 勾选，并**独立重跑验收命令**后才允许本地提交。
- **故障分级与半成品续跑**：429/EOF/502–504 指数退避重试（`30s -> 90s -> 240s` + 抖动）；验证失败带末尾 80 行 stderr 定点修复 1 次，仍败两轮止损；鉴权/配额/超时 0 重试停机保留现场，支持 `--resume-dirty` 续跑。
- **人机协同与硬安全红线**：支持 `[PLAN]` 自动细化施工图与 `[CHECKPOINT]` 里程碑自动停机验收；编排器自身**严禁**执行 `git push` / `rebase` / `reset --hard` / `clean -fd`，原日志仅写系统临时目录。

> **适用场景**：已拆解好里程碑清单、具备可执行自动化测试/构建命令的中长期项目。**不适合**需求高度模糊的探索式原型、无任何自动化校验的主观改动，或需直接联动远程自动部署的生产变更。

---

## 快速开始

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
- **退出码速查**：`0` 正常结束 / `checkpoint_paused` / `max_stages_reached` / `max_duration_reached` / `max_tokens_reached`；`2` 命中人工阻塞（`- [!]` 或 Worker 上报 `blocked`）；`1` 配置/前置/鉴权/超时或门禁失败（日志写 `%TEMP%/roadmap-runner-logs/<repo-name>/`，并发锁写 `<git-dir>/roadmap-runner.lock`）。

---

## 延伸阅读与仓库导航

更多进阶配置、设计原理与本仓演进资料按需查阅：

| 文档 / 路径 | 说明 |
| :--- | :--- |
| [使用与配置手册](docs/使用与配置手册.md) | **推荐进阶阅读**：三层目录骨架、`Roadmap.md` 精确解析语法、19 个 CLI 参数表（含 `--lint`、`--max-duration`、`--max-tokens`）、`.roadmap-runner.json` 配置、详细注意事项与排查 |
| [设计动机与流程图](docs/设计动机与流程图.md) | 痛点与方案对比、适用边界、完整 Mermaid 执行流程图与五道门禁机制详解 |
| [架构契约 (`architecture.md`)](docs/architecture.md) | 底层架构契约、`agy` CLI 实测协议、Schema 校验与门禁数据流 |
| [本仓演进 (`Roadmap.md`)](docs/Roadmap.md) | `roadmap-runner` 自身的里程碑进度与历史交接记录（[specs](docs/specs/) / [handoff](docs/handoff/)） |
| [维护与分发指南](docs/维护与分发.md) | 维护者全局规则配置指引与 `agent-skills` 白名单分发流程（[sync_to_agent_skills.py](scripts/sync_to_agent_skills.py)） |
| [AI 协作基座 (`AGENTS.md`)](AGENTS.md) | 本仓开发命令、隐形地雷与自主边界 |
| [MIT License](LICENSE) | 开源协议 |
