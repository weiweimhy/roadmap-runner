# M2-S1 阶段交接：目标仓库项目配置

- 日期：2026-12-04
- 状态：DONE
- 关联阶段：[M2-S1](../Roadmap.md) · [施工图](../specs/M2-S1-repo-config.md)

## 1. 本阶段结果

目标仓库可用可选的 `.roadmap-runner.json` 声明运行参数、默认验收命令及禁改路径与分支限制。既有无配置调用保留内置默认值，无新增依赖，未修改阶段结果 Schema。

## 2. 接口与边界

- `load_repo_config` 在启动时读取并校验全部 10 个可选字段；显式 `--config` 不存在或配置非法时，正式运行与干跑均返回 `1`。战报的 `config_path` 记录实际加载路径，未加载时为空串。
- `merge_runtime_config` 保留 CLI 显式值并合并禁改前缀。`resolve_verify_cmd` 按 CLI、阶段行内、Roadmap 头部、项目配置顺序取值。
- 正式启动与提交前均调用 `check_branch_policy`，后者重新读取当前分支。白名单区分大小写，`--allow-main` 不绕过白名单或项目新增的受保护分支。干跑不提交，仍可在主分支预览。

## 3. 实证验证

- `python -m py_compile scripts/run_roadmap.py tests/test_run_roadmap.py`：退出码 0。
- `python -m unittest discover -s tests -v`：20 项全部通过（6.924s）；原 14 项保留，新增 6 项覆盖配置合并、错误、干跑和提交前切换分支。
- `python scripts/run_roadmap.py --repo . --dry-run`：退出码 0；下一阶段为 `M2-S2`，复验为上述 unittest 命令，上一阶段交接指向本文档。

## 4. 下一阶段

下一项是 `M2-S2`：全局规则同步指引与 `agent-skills` 分发。分发时保持 `scripts/`、`schemas/`、`templates/` 的相对布局；默认配置从目标仓库而非 Skill 安装目录读取。本阶段未执行外部分发。
