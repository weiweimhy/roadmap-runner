# M3-S2 阶段交接：宿主权限原子继承、实时进度、安全增量战报与引擎内部拆分

- 日期：2026-12-09
- 状态：DONE
- 关联阶段：Roadmap.md#M3-S2

## 1. 本阶段结果摘要

- 实现 `--inherit-host-permissions` 宿主权限原子继承（`resolve_permissions` + 三层 Fail-Closed `detect_host_permissions` 探测链），保持手动 CLI 默认 100% 兼容，并在 `SKILL.md` 模式 B 统一默认附带 `--inherit-host-permissions`；`fatal_auth` 命中工具权限拒绝时自动给出 `--mode auto` / `--inherit-host-permissions` 建议。
- 实现单行实时进度输出（`[START-RUN]` / `[START]` / `[RETRY]` / `[VERIFY]` / `[DONE]`，统一 `flush=True`）与安全增量原子刷写 `--report-json`（仓外路径在阶段启动/提交/退出原子刷写且 Windows `PermissionError` 退避重试降级；仓内路径自动禁用增量并打印一次性提示）。
- 补齐 `status=blocked` 只读核验（`is_stage_marked_blocked` + `roadmap_marked_blocked`），全量审计并收口运行期失败分支 `overall_status = "failed"`；保持单文件零依赖并将 `run_roadmap_pipeline` 拆分为职责清晰的内部函数。未涉及远期候选项（P2）。

## 2. 关键改动与接口契约

- `scripts/run_roadmap.py`：
  - 新增 `--inherit-host-permissions` CLI 参数；`run_roadmap_pipeline` 新增仅代码调用可见的 `host_config_dir` / `host_env` 注入参数，产出 `report["resolved_permissions"]`。
  - 新增 `detect_host_permissions`、`resolve_permissions`、`atomic_write_json`、`_IncrementalReportWriter`、`is_stage_marked_blocked`，并将原超长主循环拆分为 `_reconcile_dirty_roadmap`、`_run_dry_run`、`_check_stage_artifacts`、`_invoke_stage_worker`、`_run_commit_gates_and_commit`。
  - `status=blocked` 时写入 `report["roadmap_marked_blocked"]` 并在未标 `- [!]` 或误勾 `- [x]` 时输出人工核查提醒。
- `SKILL.md`：模式 B 干跑与正式命令统一改为默认附带 `--inherit-host-permissions`，用户显式指定权限时再切换为显式 `--mode` / `--dangerously-skip-permissions`。
- 同步更新 `docs/architecture.md`、`docs/使用与配置手册.md`、`README.md`、`AGENTS.md` 与 `docs/Roadmap.md`。

## 3. 实证验证记录

- 运行命令：`python -m unittest discover -s tests -v`
- 实测结果：`Ran 89 tests - OK`（`test_run_roadmap.py` 71 项含新增 M3-S1/M3-S2 确定性用例，`test_sync_to_agent_skills.py` 18 项含白名单与 `HARDCODED_PATH` 扫描）。

## 4. 交接给下一阶段（事实与注意点）

- 当前里程碑状态：M1 + M2 + M3 已全部收口，剩余条目均位于 `docs/Roadmap.md` 的「远期候选项」。
- 下一步外部同步提醒：本仓改动涉及 5 个 Skill 运行时文件，提交并审阅后需按 `docs/维护与分发.md` 同步至外部 `agent-skills` 源仓并更新本机 `~/.agents/skills/roadmap-runner/` 独立副本，防止运行旧版。
