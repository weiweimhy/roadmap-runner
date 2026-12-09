# roadmap-runner 项目协作基座

本仓库维护 **Antigravity Roadmap 自动推进器（`roadmap-runner`）**，既是独立工程仓库，又直接兼容 Agent Skill 目录规范（`SKILL.md` + `schemas/` + `templates/` + `scripts/run_roadmap.py`），可零改动同步至 `~/.agents/skills/roadmap-runner/`。

## 一、定位、技术栈与现状边界

- **技术栈与实测基线**：Python 3.10+ **纯标准库（零第三方依赖）**；实测基线为 `Python 3.14.6`、`git 2.54`、`agy` CLI（通过 `PATH` 或 `--agy-bin` 调用）。
- **现状基线**：M1 + M2 + M3 全部完成，已内聚 Roadmap 静态体检（`--lint`）、双模式 Skill 流程、分支通配符保护、`[PLAN]`/行内 `none` 验收与基线锁定、宿主权限原子继承（`--inherit-host-permissions`）、实时进度与仓外安全增量战报及 `blocked` 只读核验。标准库测试共 89 项（71 项引擎、配置、体检、权限与可观测性，18 项分发）。
- **发布边界**：工程阶段已收口，不等于已外部分发。源仓提交推送与各机部署是独立操作，进度见 [docs/Roadmap.md](docs/Roadmap.md)。**防漂移提醒**：本机 Antigravity 运行的是 `~/.agents/skills/roadmap-runner/` 独立拷贝副本而非本仓工作目录，改动 5 个运行时文件后须按 [维护与分发指南](docs/维护与分发.md) 同步源仓并更新本机部署副本，避免行为漂移。

## 二、命令与快速验证闭环

以下均为本机实测可用命令（本机无全局 `pytest`，测试统一使用标准库 `unittest`）：

| 用途 | 命令 | 说明 |
| :--- | :--- | :--- |
| 全量单测与故障演练 | `python -m unittest discover -s tests -v` | 覆盖配置、临时 Git 仓故障演练、分发与独立运行 |
| 单类 / 单用例快检 | `python -m unittest tests.test_run_roadmap.TestParsersAndPolicies -v` | 仅跑解析与安全策略快检（<0.5s） |
| Roadmap 静态体检 | `python scripts/run_roadmap.py --repo . --lint` | 只读检查 Roadmap 解析契约、断链与重复 ID（不要求干净工作区） |
| 干跑解析 | `python scripts/run_roadmap.py --repo . --dry-run` | 不调用 `agy`；本仓全部勾选时返回 `all_done` |
| 分发 CLI / 只读核对 | `python scripts/sync_to_agent_skills.py --help` | 设置 `AGENT_SKILLS_REPO` 后可用 `--dry-run` 预览、`--check` 查漂移 |
| 语法快速校验 | `python -m py_compile scripts/run_roadmap.py scripts/sync_to_agent_skills.py tests/test_run_roadmap.py tests/test_sync_to_agent_skills.py` | 编译两个入口与测试模块 |

## 三、加速导航（Where to Look First）

- **核心编排入口**：[scripts/run_roadmap.py](scripts/run_roadmap.py) —— 单文件零依赖引擎，内含 `parse_roadmap`、`render_stage_prompt`、`build_agy_command`、`extract_stage_result`、`find_policy_violations`、`RepoLock` 与 `run_roadmap_pipeline` 五道门禁主循环。
- **测试标杆样例**：[tests/test_run_roadmap.py](tests/test_run_roadmap.py) —— 新增功能或故障演练直接复用 `TempGitRepoMixin`、`_make_valid_payload`、`_wrap_agy_envelope`，并通过依赖注入（`agy_executor` / `verify_executor` / `sleep_fn` / `jitter_fn`）实现零外网、零等待的确定性验证。
- **协议与模板真源**：[schemas/stage_result.schema.json](schemas/stage_result.schema.json)（修改字段时必须同步更新 `validate_stage_payload` 与 `tests/test_run_roadmap.py`）、[templates/stage_prompt.md](templates/stage_prompt.md)、[templates/handoff_template.md](templates/handoff_template.md)。
- **分发入口与测试**：[scripts/sync_to_agent_skills.py](scripts/sync_to_agent_skills.py) 按固定白名单同步至源仓并幂等登记索引；[tests/test_sync_to_agent_skills.py](tests/test_sync_to_agent_skills.py) 在临时目录覆盖漂移、部署保护与导出后的 CLI 干跑。
- **运行时隔离产物（严禁入库）**：防并发锁仅写 `<git-dir>/roadmap-runner.lock`；每轮 `agy` 原始日志仅落 `%TEMP%/roadmap-runner-logs/<repo>/`，绝不写入目标仓库工作区。

## 四、隐形地雷与系统不变量（Gotchas & Invariants）

1. **本机 `agy` CLI 走 stdin 管道时严禁传 `-p`**：实测 `agy.exe` 的 `-p` 为必带值参数，`agy -p --output-format json` 会把 `--output-format` 吃成 prompt，`-p -` 会把字面 `"-"` 当成 prompt；必须省略 `-p`，直接通过 UTF-8 `stdin` 管道输入并附 `--output-format json --json-schema <path>`。
2. **`git` 调用必须带 `-c core.quotepath=false` 与 `-uall`**：Windows 下中文文件名默认会被八进制转义；不加 `-uall` 时新建子目录会被折叠成 `?? dir/`，导致 `nested/.env.local` 绕过敏感文件拦截。
3. **Prompt 模板禁止用 `str.format()`**：阶段描述或测试失败 stderr 中常含花括号 `{}`，必须沿用 `render_stage_prompt` 的逐项 `.replace()` 替换。
4. **防递归与静默守卫**：拉起子 `agy` 时必须注入 `ROADMAP_RUNNER_ACTIVE=1`、`PYTHONIOENCODING=utf-8` 与 `--disable-slash-commands`，防止子进程再次触发 `roadmap-runner` 套娃或输出人类收尾口令。
5. **仅本地提交硬红线**：默认拦截 `main`/`master` 分支（需显式 `--allow-main`）；编排器启动时锁定已有阶段的验收命令基线，自身严禁执行 `git push`、`git rebase`、`git reset --hard`、`git clean -fd`。
6. **文档命名优先级**：本仓保留 `docs/Roadmap.md`、`docs/architecture.md`、`docs/specs/`、`docs/handoff/` 作为引擎默认机器契约路径（优先级高于通用中文文件命名）；其余新增人类说明文档遵循简洁中文命名与 GFM 规范。

## 五、自主与确认边界

- **Always（放手直做）**：遵循零标准库依赖与既有标杆实现功能、补充 `unittest` 故障演练用例、运行全量单测与 `--dry-run` 核验、实质阶段收口后同步更新 [docs/Roadmap.md](docs/Roadmap.md) 勾选状态与下一步指针。
- **Ask First（先确认再做）**：修改 `schemas/stage_result.schema.json` 破坏性字段、放宽敏感文件或分支保护门禁、引入任何第三方依赖、更改对外 CLI 既有参数语义、执行 `git push` 或同步覆写外部 `~/.agents/skills/`。
- **Never（硬红线）**：在测试中真实调用外网模型或真实 `sleep`、弱化/删除门禁或测试断言、向目标仓库写入日志/锁文件、读取或提交 `.env*`（`.env.example`/`.sample`/`.template` 除外）及私钥/凭证文件、把未运行的命令写成已通过。

## 六、按需路由表（Before you... → Read ...）

| 任务场景 | 先读文档 |
| :--- | :--- |
| 了解当前进度、下一步目标与验收命令 | [docs/Roadmap.md](docs/Roadmap.md) |
| 了解架构契约、`agy` 实测封包与五道门禁细节 | [docs/architecture.md](docs/architecture.md) |
| 维护项目级配置 | [M2-S1 施工图](docs/specs/M2-S1-repo-config.md) 与 [M2-S1 交接](docs/handoff/M2-S1-repo-config.md) |
| 维护分发脚本、全局规则或多机部署指引 | [维护与分发指南](docs/维护与分发.md)、[M2-S2 施工图](docs/specs/M2-S2-distribution-and-rules.md) 与 [M2-S2 交接](docs/handoff/M2-S2-distribution-and-rules.md) |
| 维护分支策略、`[PLAN]`/行内 `none` 与 Prompt 对齐 | [M3-S1 施工图](docs/specs/M3-S1-branch-plan-prompt-alignment.md) 与 [M3-S1 交接](docs/handoff/M3-S1-branch-plan-prompt-alignment.md) |
| 维护宿主权限原子继承、增量战报与引擎内部拆分 | [M3-S2 施工图](docs/specs/M3-S2-host-permissions-and-observability.md) 与 [M3-S2 交接](docs/handoff/M3-S2-host-permissions-and-observability.md) |
| 调整主会话触发流程或战报格式 | [SKILL.md](SKILL.md) |
| 查阅 CLI 参数速查与快速开始 | [README.md](README.md) |
