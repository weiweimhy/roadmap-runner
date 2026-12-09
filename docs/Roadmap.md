# roadmap-runner 演进 Roadmap

- **当前状态**：M1 + M2 + M3 已全部完成（89 项标准库单测全绿）。**下一步**：审阅并提交本次 M3 变更，随后按 [维护与分发指南](维护与分发.md#2-接入-agent-skills-分发与多机部署) 同步至外部 `agent-skills` 源仓与本机 `~/.agents/skills/roadmap-runner`。
- 全局契约：[architecture.md](architecture.md)
- 默认验证命令：`python -m unittest discover -s tests -v`
- 自动推进策略：单批上限 4 阶段；仅本地 commit，严禁 push

## M1：核心闭环（MVP）

- [x] **M1-S1** 探查本机 `agy` CLI 真实协议并初始化仓库骨架、Schema 与 Prompt 模板 | 验收：`python -m unittest discover -s tests -v` | 交接：[M1-S1-S3](handoff/M1-S1-S3-mvp-bootstrap.md)
- [x] **M1-S2** 实现零依赖编排引擎 `scripts/run_roadmap.py`（Roadmap 解析、Prompt 拼装、五道门禁、错误分级重试与本地自动提交） | 验收：`python -m unittest discover -s tests -v` | 交接：[M1-S1-S3](handoff/M1-S1-S3-mvp-bootstrap.md)
- [x] **M1-S3** 补齐单元测试、真实临时 Git 仓库故障演练与本机 `agy` 冒烟验证 | 验收：`python -m unittest discover -s tests -v` | 交接：[M1-S1-S3](handoff/M1-S1-S3-mvp-bootstrap.md)

## M2：项目配置与分发集成

- [x] **M2-S1** 支持从目标仓库 `.roadmap-runner.json` 读取项目级默认验证命令、禁改路径与分支白名单 | Spec：[M2-S1](specs/M2-S1-repo-config.md) | 验收：`python -m unittest discover -s tests -v` | 交接：[M2-S1](handoff/M2-S1-repo-config.md)
- [x] **M2-S2** 增加全局规则同步指引与接入 `agent-skills` 分发脚本 | Spec：[M2-S2](specs/M2-S2-distribution-and-rules.md) | 验收：`python -m unittest discover -s tests -v` | 交接：[M2-S2](handoff/M2-S2-distribution-and-rules.md)

## M3：权限继承、分支与长跑体验增强

- [x] **M3-S1** 升级分支通配符与干跑提示、支持 `[PLAN]` 与行内 `none` 验收及基线锁定、对齐 Prompt 与 Skill 契约 | Spec：[M3-S1](specs/M3-S1-branch-plan-prompt-alignment.md) | 验收：`python -m unittest discover -s tests -v` | 交接：[M3-S1](handoff/M3-S1-branch-plan-prompt-alignment.md)
- [x] **M3-S2** 实现宿主权限原子继承（`--inherit-host-permissions`）、实时进度、安全增量战报、`blocked` 只读核验与引擎内部拆分 | Spec：[M3-S2](specs/M3-S2-host-permissions-and-observability.md) | 验收：`python -m unittest discover -s tests -v` | 交接：[M3-S2](handoff/M3-S2-host-permissions-and-observability.md)

## 远期候选项（暂不纳入自动队列）

| 候选项 | 说明 |
| :--- | :--- |
| `[PLAN]` 差异化模型与思考档位 | 在 `.roadmap-runner.json` 支持 `plan_model` / `plan_effort` 按阶段角色差异化配置 |
| 变更规模防跑偏护栏 | 可选 `max_changed_files` 阈值，单阶段变更文件过多时暂停交人工审阅 |
| 跨次停机现场记忆 | 在 `<git-dir>` 持久化最近停机上下文并严格校验 `stage_id + branch + HEAD` 后供 `--resume-dirty` 注入 |
| `--worktree` 自动隔离 | 自动创建独立 `git worktree` 与短命分支执行无人值守批次（M3-S1 先在文档补充手动最佳实践） |
