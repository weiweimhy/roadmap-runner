# M3-S2 施工图：宿主权限原子继承、实时进度与安全增量战报

- 关联阶段：`docs/Roadmap.md#M3-S2`
- 全局契约：`docs/architecture.md`
- 验收命令：`python -m unittest discover -s tests -v`

## 1. 目标与边界

解决 `SKILL.md` 默认 `--mode accept-edits` 在非交互管道下易触发工具权限拒绝的痛点，使 Antigravity 会话触发时能安全继承项目/全局持久化权限预设（同时保持手动运行 Python 命令 100% 显式可控），并补齐多阶段长跑实时进度、安全增量 `--report-json`、`status=blocked` 只读核验与引擎主函数可读性拆分。

不在本阶段范围内：任何第三方依赖、新增第 6 个 Skill 运行时文件、`<git-dir>/roadmap-runner-last-stop.json` 跨次状态持久化（延 P2）、`plan_model`/`plan_effort` 差异化档位（延 P2）、`max_changed_files` 护栏（延 P2）、`--worktree` 自动化（延 P2）。

## 2. 详细设计与安全不变量

### 2.1 宿主权限原子继承（`--inherit-host-permissions`）
1. **CLI 与 Skill 边界**：
   - 在 `scripts/run_roadmap.py` 新增 `--inherit-host-permissions`（`action="store_true"`，默认 `False`）。
   - **手动执行 `python scripts/run_roadmap.py`**：不传此参数时与旧版 100% 一致（默认 `mode="accept-edits"`、`dangerously_skip_permissions=False`）；所有新增参数读取统一使用 `getattr(args, ...)` 保持旧 `Namespace` 调用方兼容。
   - **`SKILL.md` 模式 B**：去掉写死的 `--mode accept-edits`，在 `--dry-run` 与正式推进命令中**统一默认附带 `--inherit-host-permissions`**（干跑与正式必须传完全一致的权限参数）；仅当用户在会话中显式指定权限（如“用 auto 跑”、“用 turbo 跑”、“用 accept-edits 跑”）时，主会话不传 `--inherit-host-permissions`，改为显式传入 `--mode` / `--dangerously-skip-permissions`。
2. **原子权限对与严格优先级（防 Turbo 泄露）**：
   - 将 `(mode, dangerously_skip_permissions)` 作为**不可拆分的原子权限对**整体解析，优先级从高到低：
     1. **CLI 显式权限**：只要显式传入 `--mode` 或 `--dangerously-skip-permissions`，**彻底跳过宿主继承**（若仅传 `--dangerously-skip-permissions` 未传 `--mode`，则 `mode` 取 `config.get("mode", "accept-edits")`）；
     2. **项目配置显式 `mode`**：若 `.roadmap-runner.json` 显式配置了 `mode`，采用 `(config["mode"], False)` 并**彻底跳过宿主继承**（绝不让宿主 Turbo 的 `skip=True` 穿透仓库级保守约束）；
     3. **宿主权限继承**：仅当开启 `--inherit-host-permissions` 且上述 1、2 均未命中时执行；
     4. **内置默认**：`("accept-edits", False)`。
3. **Fail-Closed 宿主配置探测链（高层存在显式键即终止，绝不穿透）**：
   - 本机已实证 Antigravity 持久化配置路径与字段，探测顺序如下（根目录默认 `Path.home() / ".gemini"`）：
     1. **项目级覆盖**：当环境变量 `ANTIGRAVITY_PROJECT_ID` 非空时，先强校验 `re.fullmatch(r"[A-Za-z0-9_.-]+", project_id)` 且排除 `.`/`..`，解析 `projects_dir / f"{project_id}.json"`，确认非符号链接且 `.resolve().is_relative_to(projects_dir.resolve())`，读取 `settings` 对象中的 `permissionPreset`（优先）或 `autoExecutionPolicy`。**只要该文件显式存在任一非空目标键，即刻终止探测链**（未命中下方白名单直接 fail-closed 回退 `("accept-edits", False)`，绝不穿透到全局配置）；
     2. **App 全局预设**：读取 `config/config.json` → `userSettings` 中的 `permissionPreset`（优先）或 `autoExecutionPolicy`。同样存在显式非空目标键即终止链；
     3. **纯 CLI 回退**：仅当前两层均不存在显式目标键时，读取 `antigravity-cli/settings.json` → `toolPermission`（优先）或 `agentMode`。
   - **精确枚举白名单映射**（先校验 `isinstance(val, str)`，`.strip()` 规范化后精确比对，**严禁子串匹配**）：
     - Turbo → `("auto", True)`：`AGENT_PERMISSION_PRESET_TURBO`、`CASCADE_COMMANDS_AUTO_EXECUTION_EAGER`、`always-proceed`；
     - Auto → `("auto", False)`：`AGENT_PERMISSION_PRESET_AUTO`、`CASCADE_COMMANDS_AUTO_EXECUTION_AUTO`、`auto`；
     - 其他任何枚举（如 `AGENT_PERMISSION_PRESET_REQUEST_REVIEW`、`strict`、未知值）、文件缺失、JSON 损坏或文件体积超过 1MB → 保守回退 `("accept-edits", False)`。
   - **脱敏与依赖注入**：严禁把原始配置文件内容、未知键或完整异常体打印到日志、`stderr` 或战报；在 `run_roadmap_pipeline` 与探测函数提供仅代码调用可见的 `host_config_dir: Path | None = None` 与 `host_env: Mapping[str, str] | None = None` 供单测注入，**严禁新增生产级目录覆写环境变量**。
4. **可观测性与报错引导**：
   - 在 `--dry-run` 摘要、战报 JSON（`resolved_permissions: {"mode", "dangerously_skip_permissions", "source"}`）和启动摘要中明示最终生效权限与来源；当解析出 `dangerously_skip_permissions=True` 时，在 `--dry-run` 终端输出醒目提示。
   - 当 `fatal_auth` 命中工具权限拒绝（`permission denied` / `tool permission denied` / `denied by policy`）时，停机提示补充建议：“若为非交互工具权限不足，可显式传入 `--mode auto` 或 `--inherit-host-permissions`”。

### 2.2 实时进度输出 + 安全增量原子刷写 `--report-json`
1. **单行实时进度**：
   - 在阶段开始 `[START]`、瞬态/定点重试 `[RETRY]`、独立复验 `[VERIFY]`、提交完成 `[DONE]` 节点输出简洁单行状态，统一 `flush=True` 避免管道重定向缓冲乱序。
2. **安全增量原子刷写 `--report-json`**：
   - 当用户传入 `--report-json` 时，先检查 `report_path.resolve().is_relative_to(repo)`（且不在 `git_dir` 内）：
     - **仓内路径**：自动禁用增量刷写（向 `stderr` 打印一次性提示建议改放系统临时目录），仅保留进程退出后单次写入，100% 兼容现有仓内报告用法并杜绝 `git add -A` 误提交或污染下一阶段干净检查；
     - **仓外路径**：在阶段启动、阶段提交、循环退出节点原子刷写战报（在 `report_path.parent` 同盘创建临时文件，Windows 下 `os.replace` 遇到 `PermissionError` 做 3–5 次短退避重试，`finally` 清理临时文件）；增量刷写失败降级为 `stderr` 警告，**绝不中断主循环或覆盖已提交阶段结果**。
   - 增量运行期间 `overall_status` 设为 `"running"`；全量审计 `run_roadmap_pipeline` 内所有早退与异常返回路径，确保所有失败退出分支均显式写入 `overall_status = "failed"`。

### 2.3 `status=blocked` 只读核验与主循环内部重构
1. **`status=blocked` 只读核验**：
   - Worker 返回 `status == "blocked"` 时，引擎不改写文件、不重试，仅只读检测当前阶段在 `Roadmap.md` 中是否已标为 `- [!]`（或被误勾为 `- [x]`），在 `report["roadmap_marked_blocked"]` 记录布尔值并在停机摘要中明确提醒人工核查。
2. **单文件内部拆分**：
   - 保持 `scripts/run_roadmap.py` 单文件零依赖架构不变，将超长 `run_roadmap_pipeline` 适度拆分为职责清晰的内部辅助函数（如权限解析、干跑构建、单阶段执行与重试、五道提交门禁、安全原子写报告），提升可维护性。

## 3. 验收用例与收口要求

- 在 `tests/test_run_roadmap.py` 补充全量零外部依赖、零真实宿主配置的确定性单测：
  1. **权限原子优先级与防泄露**：CLI `--mode auto` + `--inherit-host-permissions`（宿主 Turbo）不泄露 `skip=True`；`.roadmap-runner.json` 配 `"mode": "accept-edits"` + `--inherit-host-permissions`（宿主 Turbo）严格保持 `("accept-edits", False)`；仅传 CLI `--dangerously-skip-permissions` 遵循配置 `mode` 不走继承；
  2. **探测链与 Fail-Closed**：项目级 `REQUEST_REVIEW`/未知枚举阻断全局 `TURBO`（不穿透）；`ANTIGRAVITY_PROJECT_ID` 路径穿越（如 `../config`）被拦截回退安全默认；未知枚举（含 `NON_TURBO` / `NO_AUTO`）与损坏 JSON / 超大文件均回退 `("accept-edits", False)`；纯 CLI `always-proceed` / `auto` 回退正常生效；
  3. **增量战报与 Windows 安全**：仓外路径在多阶段中增量落盘且中途中断仍保留已提交记录；仓内 `--report-json` 路径不触发增量写、不被 `git add -A` 提交且不影响第 2 阶段干净检查；模拟 `os.replace` 抛 `PermissionError` 时退避重试并在持续失败时降级告警不中断主流程；
  4. **`blocked` 只读核验**：Worker 上报 `blocked` 但未标 `- [!]` 时 `roadmap_marked_blocked == False` 且退出码仍为 `2`；
  5. **全仓回归**：`python -m unittest discover -s tests -v`（含 `test_sync_to_agent_skills.py` 白名单与 `HARDCODED_PATH` 检查）全绿。
- 同步更新 `docs/architecture.md`、`docs/使用与配置手册.md`、`README.md`、`AGENTS.md`（刷新基线）、写入 `docs/handoff/M3-S2-*.md` 并在 `docs/Roadmap.md` 勾选 `M3-S2`。
