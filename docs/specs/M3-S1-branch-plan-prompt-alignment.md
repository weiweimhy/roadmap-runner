# M3-S1 施工图：分支策略统一、`[PLAN]`/行内 `none` 验收与提示词契约对齐

- 关联阶段：`docs/Roadmap.md#M3-S1`
- 全局契约：`docs/architecture.md`
- 验收命令：`python -m unittest discover -s tests -v`

## 1. 目标与边界

补齐分支通配符不对称、`[PLAN]` 阶段误跑全局测试、行内 ``验收：`none` `` 报错以及 Prompt/Skill 契约细节错位四类高频摩擦，全部为确定性本地逻辑，零外部配置依赖。

不在本阶段范围内：宿主权限继承（见 `M3-S2`）、实时进度与增量战报（见 `M3-S2`）、CLI `--create-branch`（已明确裁剪，不破坏门禁 5 前只读边界）、`--worktree` 自动化与 `stage_result.schema.json` 破坏性修改。

## 2. 详细设计与不变量

### 2.1 分支策略统一与 `--dry-run` 提前暴露
1. **`protected_branches` 升级为通配符匹配**：
   - 将 `check_branch_policy` 中的 `branch in protected_branches` 统一升级为 `any(fnmatch.fnmatchcase(branch, pat) for pat in protected_branches)`，与 `allow_branches` 的区分大小写 `fnmatch` 语义对齐（支持 `release/*`、`prod/*` 等）。
   - 报错文案可附命中的模式名，但**必须保留** `项目受保护` / `受保护分支` 关键词以兼容现有单元测试。
   - 不在 `.roadmap-runner.json` 中增加 `allow_main` 字段。
2. **`--dry-run` 显式汇报分支与策略提示**：
   - `--dry-run` 仍保持只读不拦截，但在 `report` 中补充 `branch_policy_warning`（调用 `check_branch_policy` 的结果，放行时为空字符串），并在终端 `[DRY-RUN]` 摘要中显式打印当前分支名及受保护提示（如 `分支: main [受保护，正式运行需切分支或 --allow-main]`）。

### 2.2 `[PLAN]` 阶段与行内 ``验收：`none` `` 验收门禁
1. **行内跳过与 `[PLAN]` 默认跳过**：
   - `resolve_verify_cmd` 支持阶段行内 ``验收：`none` ``（必须带反引号、不区分大小写）显式跳过门禁 4；
   - 当 `stage.is_plan` 为 `True`，且未传 CLI `--verify-cmd`、也未声明行内 `验收:` 时，不再继承 Roadmap 头部 `默认验证命令` 或配置 `default_verify_cmd`，改为默认跳过门禁 4；
   - 若 `[PLAN]` 阶段显式声明了行内 `验收:` 或 CLI `--verify-cmd`（非 `none`），仍正常执行该验证命令。
2. **防绕过基线锁定（必做安全不变量）**：
   - 启动快照除记录 `initial_commands: dict[str, str]` 外，**同步记录 `initial_plan_flags: dict[str, bool]`**；
   - 每阶段执行前对启动时已存在的待办阶段同步恢复 `stage.verify_cmd` 与 `stage.is_plan`，防止前序异常 Worker 给后续编码阶段偷加 `[PLAN]` 标记以绕过门禁 4。
3. **战报向后兼容与 `--lint` 对齐**：
   - 战报枚举字段 `verify_status` **严格保持** `"passed" | "skipped"`，绝不修改枚举值；
   - 新增独立可选字段 `verify_skip_reason`（取值：`""` / `"cli_none"` / `"inline_none"` / `"plan_default"` / `"unconfigured"`），仅在终端人类可读摘要中按需拼接说明；
   - `lint_roadmap_text` 将行内 ``验收：`none` `` 与 `[PLAN]` 阶段纳入显式免检，避免误报 `missing_verify_cmd`；若头部 ``默认验证命令：`none` `` 或配置 `"default_verify_cmd": "none"`（不支持以此方式全局跳过），在 `--lint` 给出明确 warning 提醒。

### 2.3 Prompt 模板、Skill 流程与文档对齐
1. **`templates/stage_prompt.md`**：
   - 第 29 行明确禁止切换分支或移动 HEAD（`git switch`、`git checkout <branch>`、`git reset`、`git rebase`）；
   - 第 31 行（委派子 Agent / 外部工具红线）同步补充禁切换分支与移动 HEAD；
   - 第 25 行删去“commit hash 留由外层脚本补充或省略”误导，改为“无需填写 commit hash（提交信息已自动记录 Stage 与 Handoff）”；
   - 第 24 行明示 JSON 返回的 `handoff_doc` 必须与实际写入的仓库相对路径完全一致、为常规文件且内容 ≥100 字节。
2. **`SKILL.md`**：
   - 模式 B 第 1 步分支检查：检测到当前位于 `main`/`master` 且工作区干净时，优先提议执行 `git switch -c auto/<stage-id>` 切短命分支（绝不主动诱导 `--allow-main`）；
   - 模式 B 第 2 步标注多阶段正式推进属于长耗时后台任务（避免主会话同步阻塞或误判）；
   - 将模板 `--report-json` 路径改为按仓库名隔离（`$env:TEMP\roadmap-runner-logs\<repo-name>\last-report.json`），避免多仓并发相互覆盖；
   - 严禁出现任何盘符或真实个人路径（确保通过 `sync_to_agent_skills.py` 的 `HARDCODED_PATH` 扫描）。
3. **工程文档（不塞入运行时 `SKILL.md` 省 Token）**：
   - 更新 `docs/使用与配置手册.md` 与 `docs/architecture.md`：同步 `protected_branches` 通配符、`[PLAN]`/行内 `none`、`verify_skip_reason`，并补充 `git worktree` 并行开发隔离最佳实践；
   - 在 `AGENTS.md` 与 `docs/维护与分发.md` 补充本机 `~/.agents/skills/roadmap-runner` 独立拷贝副本的同步防漂移提醒。

## 3. 验收用例与收口要求

- 在 `tests/test_run_roadmap.py` 新增并跑通以下确定性单测：
  1. `protected_branches` 通配符拦截（如 `release/*` 拦截 `release/1.0`、区分大小写、兼容原报错关键词）；
  2. `--dry-run` 输出当前 `branch` 与 `branch_policy_warning`（受保护分支仍返回退出码 `0`）；
  3. 行内 ``验收：`none` ``（大小写不敏感）跳过门禁 4 且 `verify_status == "skipped"`、`verify_skip_reason == "inline_none"`，同时 `--lint` 无 `missing_verify_cmd` 误报；
  4. `[PLAN]` 阶段无行内验收时默认跳过全局默认验证（`verify_skip_reason == "plan_default"`），但显式写行内验收或 CLI `--verify-cmd` 时仍执行；
  5. 前序阶段篡改后续阶段加 `[PLAN]` 标记时，受 `initial_plan_flags` 基线锁定保护，门禁 4 仍正常执行；
  6. `python -m unittest discover -s tests -v` 全量通过（含 `test_sync_to_agent_skills.py` 白名单与 `HARDCODED_PATH` 校验）。
- 收口写入 `docs/handoff/M3-S1-*.md` 并在 `docs/Roadmap.md` 勾选 `M3-S1`。
