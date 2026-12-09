# M3-S1 阶段交接：分支通配符、`[PLAN]`/行内 `none` 验收与提示词契约对齐

- 日期：2026-12-09
- 状态：DONE
- 关联阶段：Roadmap.md#M3-S1

## 1. 本阶段结果摘要

- 统一分支策略与干跑可见性：`protected_branches` 升级为区分大小写的 `fnmatch` 通配符匹配，`--dry-run` 只读输出 `branch_policy_warning` 并在终端显式展示当前分支及受保护提示。
- 补齐 `[PLAN]` 与行内 ``验收：`none` `` 验收门禁：新增 `resolve_verify_spec`，战报保留 `verify_status="passed"|"skipped"` 并新增 `verify_skip_reason`；启动快照同步锁定 `initial_plan_flags` 防止前序 Worker 偷加 `[PLAN]` 绕过门禁 4；`--lint` 豁免行内 `none`/`[PLAN]` 并对头部/配置全局 `none` 给出 `unsupported_global_verify_none` warning。
- 对齐 `templates/stage_prompt.md`、`SKILL.md` 及 `docs/使用与配置手册.md`、`docs/architecture.md`、`docs/维护与分发.md`、`AGENTS.md` 契约与最佳实践。未涉及 M3-S2 范围（宿主权限继承、增量战报、主循环重构）。

## 2. 关键改动与接口契约

- `scripts/run_roadmap.py`：
  - `check_branch_policy`：`protected_branches` 升级为 `fnmatch.fnmatchcase`，保留 `项目受保护`/`受保护分支` 报错关键词。
  - 新增 `resolve_verify_spec(...) -> tuple[str, str]`（`resolve_verify_cmd` 保持兼容），支持 `cli_none`/`inline_none`/`plan_default`/`unconfigured` 四类跳过原因。
  - `run_roadmap_pipeline`：`--dry-run` 写入 `branch_policy_warning` 与 `verify_skip_reason`；启动快照同步记录 `initial_plan_flags`；`stage_record` 新增 `verify_skip_reason`。
  - `lint_roadmap_text`：豁免 `inline_none` 与 `plan_default`，新增 `unsupported_global_verify_none` warning。
- `templates/stage_prompt.md`：明示 `handoff_doc` 路径一致性与 ≥100B 要求，去除 commit hash 误导，主红线与委派红线均补齐禁切换分支/移动 HEAD。
- `SKILL.md`：模式 B 主分支检测优先提议 `git switch -c auto/<stage-id>`，标注长耗时后台任务，隔离 `--report-json` 路径至 `<repo-name>` 子目录。

## 3. 实证验证记录

- 运行命令：`python -m unittest tests.test_run_roadmap.TestM3S1BranchPlanAndAlignment tests.test_sync_to_agent_skills -v`
- 实测结果：`Ran 24 tests in 4.896s - OK`（全量 80+ 回归随 M3-S2 收口一并跑满）。

## 4. 交接给下一阶段（事实与注意点）

- 入口起点：M3-S2 从 `scripts/run_roadmap.py` 接入宿主权限原子继承（`--inherit-host-permissions`）、实时进度、安全增量 `--report-json`、`status=blocked` 只读核验与 `run_roadmap_pipeline` 内部拆分。
- 已知约束：`SKILL.md` 模式 B 需在 M3-S2 替换为默认附带 `--inherit-host-permissions`（干跑与正式参数保持一致），并注意严禁引入盘符或真实个人路径以通过 `HARDCODED_PATH` 扫描。
