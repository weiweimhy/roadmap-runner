# roadmap-runner 演进 Roadmap

- **当前状态**：M1 + M2 全部完成，无待执行阶段。**下一步**：需发布时，按 [README 分发流程](../README.md#接入-agent-skills-分发与多机部署) 同步至外部源仓；不属于本轮自动推进。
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
