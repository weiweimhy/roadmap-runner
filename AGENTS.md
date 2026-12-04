# roadmap-runner 项目协作基座

本仓库维护 **Antigravity Roadmap 自动推进器（`roadmap-runner`）**，既是独立工程仓库，又直接兼容 Agent Skill 目录规范（`SKILL.md` + `schemas/` + `templates/` + `scripts/run_roadmap.py`），可零改动同步至 `~/.agents/skills/roadmap-runner/`。

## 一、定位、技术栈与现状边界

- **技术栈与实测基线**：Python 3.10+ **纯标准库（零第三方依赖）**；本机实测基线为 `Python 3.14.6`、`git 2.54`、`agy` CLI（`D:\Applications\Custom\Antigravity CLI\agy.exe`）。
- **现状基线（M1 已完成）**：已完成核心编排引擎 `scripts/run_roadmap.py`、结构化 Schema、Prompt/交接模板、`SKILL.md` 与 14 项 `unittest` 单测/临时 Git 仓故障演练，并通过本机 `agy` CLI 真实 Schema 冒烟。
- **后续规划（待实现）**：M2 的目标仓库 `.roadmap-runner.json` 配置加载与 `agent-skills` 分发脚本尚未实现，严禁把规划能力描述为已上线功能；进度唯一真相源见 [docs/Roadmap.md](docs/Roadmap.md)。

## 二、命令与快速验证闭环

以下均为本机实测可用命令（本机无全局 `pytest`，测试统一使用标准库 `unittest`）：

| 用途 | 命令 | 说明 |
| :--- | :--- | :--- |
| 全量单测与故障演练 | `python -m unittest discover -s tests -v` | 首选验收命令（~3–4s，覆盖 14 个单测与临时 Git 仓演练） |
| 单类 / 单用例快检 | `python -m unittest tests.test_run_roadmap.TestParsersAndPolicies -v` | 仅跑解析与安全策略快检（<0.5s） |
| 干跑解析与 Prompt 预览 | `python scripts/run_roadmap.py --repo . --dry-run` | 不调用 `agy`，验证 Roadmap / 架构 / Spec / 交接四层指针拼装 |
| 语法快速校验 | `python -m py_compile scripts/run_roadmap.py tests/test_run_roadmap.py` | 零副作用静态语法检查 |

## 三、加速导航（Where to Look First）

- **核心编排入口**：[scripts/run_roadmap.py](scripts/run_roadmap.py) —— 单文件零依赖引擎，内含 `parse_roadmap`、`render_stage_prompt`、`build_agy_command`、`extract_stage_result`、`find_policy_violations`、`RepoLock` 与 `run_roadmap_pipeline` 五道门禁主循环。
- **测试标杆样例**：[tests/test_run_roadmap.py](tests/test_run_roadmap.py) —— 新增功能或故障演练直接复用 `TempGitRepoMixin`、`_make_valid_payload`、`_wrap_agy_envelope`，并通过依赖注入（`agy_executor` / `verify_executor` / `sleep_fn` / `jitter_fn`）实现零外网、零等待的确定性验证。
- **协议与模板真源**：[schemas/stage_result.schema.json](schemas/stage_result.schema.json)（修改字段时必须同步更新 `validate_stage_payload` 与 `tests/test_run_roadmap.py`）、[templates/stage_prompt.md](templates/stage_prompt.md)、[templates/handoff_template.md](templates/handoff_template.md)。
- **运行时隔离产物（严禁入库）**：防并发锁仅写 `<git-dir>/roadmap-runner.lock`；每轮 `agy` 原始日志仅落 `%TEMP%/roadmap-runner-logs/<repo>/`，绝不写入目标仓库工作区。

## 四、隐形地雷与系统不变量（Gotchas & Invariants）

1. **本机 `agy` CLI 走 stdin 管道时严禁传 `-p`**：实测 `agy.exe` 的 `-p` 为必带值参数，`agy -p --output-format json` 会把 `--output-format` 吃成 prompt，`-p -` 会把字面 `"-"` 当成 prompt；必须省略 `-p`，直接通过 UTF-8 `stdin` 管道输入并附 `--output-format json --json-schema <path>`。
2. **`git` 调用必须带 `-c core.quotepath=false` 与 `-uall`**：Windows 下中文文件名默认会被八进制转义；不加 `-uall` 时新建子目录会被折叠成 `?? dir/`，导致 `nested/.env.local` 绕过敏感文件拦截。
3. **Prompt 模板禁止用 `str.format()`**：阶段描述或测试失败 stderr 中常含花括号 `{}`，必须沿用 `render_stage_prompt` 的逐项 `.replace()` 替换。
4. **防递归与静默守卫**：拉起子 `agy` 时必须注入 `ROADMAP_RUNNER_ACTIVE=1`、`PYTHONIOENCODING=utf-8` 与 `--disable-slash-commands`，防止子进程再次触发 `roadmap-runner` 套娃或输出人类收尾口令。
5. **仅本地提交硬红线**：默认拦截 `main`/`master` 分支（需显式 `--allow-main`）；代码层硬编码禁止 `git push`、`git rebase`、`git reset --hard`、`git clean -fd`。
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
| 实现下一阶段 `M2-S1`（项目级配置） | [docs/specs/M2-S1-repo-config.md](docs/specs/M2-S1-repo-config.md) 与 [docs/handoff/M1-S1-S3-mvp-bootstrap.md](docs/handoff/M1-S1-S3-mvp-bootstrap.md) |
| 调整主会话触发流程或战报格式 | [SKILL.md](SKILL.md) |
| 查阅 CLI 参数速查与快速开始 | [README.md](README.md) |
