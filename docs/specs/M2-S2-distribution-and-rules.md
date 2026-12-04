# M2-S2 施工图：全局规则同步指引与 `agent-skills` 分发脚本

- 关联阶段：`docs/Roadmap.md#M2-S2`
- 全局契约：`docs/architecture.md`
- 验收命令：`python -m unittest discover -s tests -v`

## 1. 目标与边界

提供零第三方依赖的 `agent-skills` 分发脚本 `scripts/sync_to_agent_skills.py` 与全局规则配置指引，将本仓库的 Skill 资产安全、幂等地导出到 `agent-skills` 源仓库（不污染工程测试/规划文件，不直写部署克隆），并完成文档与单测闭环。

不在本阶段脚本内自动执行 `git commit` / `git push` 或修改用户全局部署目录 `~/.agents/skills`；外部分发仓库的提交与部署由人工或显式发布步骤完成。

## 2. 分发脚本契约（`scripts/sync_to_agent_skills.py`）

1. **白名单导出文件（相对目录布局不变）**：
   - `SKILL.md`
   - `schemas/stage_result.schema.json`
   - `templates/stage_prompt.md`
   - `templates/handoff_template.md`
   - `scripts/run_roadmap.py`
   - 严禁导出 `tests/`、`docs/`、`AGENTS.md`、`README.md`、`.gitignore`、`scripts/sync_to_agent_skills.py`、`__pycache__/`、`.git/`。
2. **CLI 参数**：
   - `--target-repo`：目标 `agent-skills` 源仓库根目录（缺省读取环境变量 `AGENT_SKILLS_REPO`；两者均空则报错退出码 `1`）。
   - `--skill-name`：目标子目录名（默认 `roadmap-runner`）。
   - `--check`：只读漂移检查；白名单文件字节一致且无残留非白名单文件（且若未设 `--skip-inventory` 时 `SKILLS.md` 已登记该技能）返回 `0`，否则打印差异并返回 `1`。
   - `--dry-run`：预览将新增、更新、删除的文件及 `SKILLS.md` 索引变更，不写盘。
   - `--skip-inventory`：跳过对目标仓库 `SKILLS.md` 索引的自动检查与登记。
   - `--allow-deployment-dir`：显式豁免对默认部署克隆目录 `~/.agents/skills` 的防误写拦截（默认严禁直接写入该目录）。
   - `--validate`：同步后若目标仓库存在 `scripts/validate-skills.ps1`，尝试调用 `pwsh -NoProfile -File` 运行校验。
3. **安全与质量门禁**：
   - **部署克隆保护**：目标路径规范化后等于 `Path.home() / ".agents" / "skills"`（Windows 忽略大小写）且未传 `--allow-deployment-dir` 时直接报错退出码 `1`。
   - **硬编码个人路径扫描**：导出前扫描 `SKILL.md`，若命中 Windows 盘符路径或 `/Users/...`、`/home/...` 绝对路径，报错退出码 `1`（与 `agent-skills/scripts/validate-skills.ps1` 一致）。
   - **目录清理**：同步时清理 `<target-repo>/<skill-name>/` 内不在白名单中的陈旧文件与空目录（含 `__pycache__`）。
   - **`SKILLS.md` 幂等登记**：当目标仓库存在 `SKILLS.md` 且未传 `--skip-inventory` 时，检查 `## Not Included By Default` 之前是否已有 ``- `<skill-name>` -``；若缺失则追加到 `## Core Workflow & Verification` 节末尾（或 `## Not Included By Default` 之前），已存在则不重复写入。

## 3. 文档与测试验收

- 新增 `tests/test_sync_to_agent_skills.py`（纯 `unittest` 零外部依赖），至少覆盖：
  1. 白名单导出与排除项校验，且导出的独立临时 Skill 目录可直接运行 `run_roadmap.py --dry-run`；
  2. `--check` 漂移检测（同步一致返回 `0`；内容篡改、缺失文件、残留多余文件均返回 `1`）；
  3. `SKILLS.md` 首次登记到 `## Core Workflow & Verification` 且二次同步幂等不重复；
  4. 部署克隆路径保护拦截与 `SKILL.md` 硬编码绝对路径拦截；
  5. `--dry-run` 不产生任何磁盘写入。
- 更新 `README.md`（补充「全局规则配置指引」与「接入 `agent-skills` 分发与多机部署」两节，刷新状态）、`AGENTS.md`（刷新基线与导航）、`docs/handoff/M2-S2-distribution-and-rules.md` 与 `docs/Roadmap.md`（勾选 `M2-S2`）。
