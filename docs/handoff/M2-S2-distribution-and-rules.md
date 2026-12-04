# M2-S2 阶段交接：全局规则与 Skill 分发

- 日期：2026-12-04
- 状态：DONE
- 关联阶段：[M2-S2](../Roadmap.md) · [施工图](../specs/M2-S2-distribution-and-rules.md)

## 1. 本阶段结果摘要

- 新增零第三方依赖的分发 CLI：仅将 5 项 Skill 运行资产同步至指定源仓，不导出工程文档、测试或分发脚本自身。
- README 已补齐 Worker 守卫、长期 Roadmap 结构、全局规则校验与多机部署流程。未修改全局规则、外部源仓、部署克隆、编排引擎或阶段 Schema。

## 2. 关键改动与接口契约

- [分发脚本](../../scripts/sync_to_agent_skills.py)：`--target-repo` 优先于 `AGENT_SKILLS_REPO`；导出前扫描 `SKILL.md` 硬编码路径，默认拒绝部署克隆。实际同步按字节更新文件，清理目标技能内的残留文件与空目录。
- `--dry-run` 与 `--check` 均不写盘，后者遇到文件或索引漂移返回 `1`。若源仓存在 `SKILLS.md`，仅登记在默认启用区；`--skip-inventory` 可跳过。正式同步可用 `--validate` 调用源仓校验器。

## 3. 实证验证记录

- `python -m py_compile scripts/run_roadmap.py scripts/sync_to_agent_skills.py tests/test_run_roadmap.py tests/test_sync_to_agent_skills.py`：退出码 0。
- `python -m unittest discover -s tests -v`：31 项通过（6.844s），含原有 20 项及 11 项新增测试。[独立运行用例](../../tests/test_sync_to_agent_skills.py) 从导出目录启动引擎，在另一临时 Git 仓正确渲染导出的 Prompt 模板。
- `python scripts/run_roadmap.py --repo . --dry-run`：退出码 0，`status=all_done | branch=main | committed=0 | total_tokens=0`。
- `python scripts/sync_to_agent_skills.py --help`：退出码 0，列出施工图规定的全部 7 个选项。

## 4. 交接给下一阶段（事实与注意点）

- M1 + M2 无剩余阶段。分发测试全部使用临时目录；真实的 agent-skills 校验、源仓提交推送与各机部署均未执行。
- 发布入口见 [README 分发流程](../../README.md#接入-agent-skills-分发与多机部署)。正式发布使用默认目录名 `roadmap-runner`：分发保留原始字节，外部校验器要求目录名与 `SKILL.md` 的 `name` 一致。
