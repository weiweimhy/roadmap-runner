# <stage-id> 阶段交接：<简短主题>

- 日期：YYYY-MM-DD
- 状态：DONE | BLOCKED
- 关联阶段：Roadmap.md#<stage-id>

## 1. 本阶段结果摘要

- （2–4 条客观结论，说明完成了什么、未做哪些范围外内容）

## 2. 关键改动与接口契约

- `path/to/file.py`：新增 `FooService`，对外签名 `run(cfg) -> Result`
- （仅列核心文件、公共接口、数据结构或配置项变化，禁贴整段大源码）

## 3. 实证验证记录

- 运行命令：`python -m unittest discover -s tests -v`
- 实测结果：`Ran 12 tests in 0.42s - OK`

## 4. 交接给下一阶段（事实与注意点）

- 入口起点：下一阶段从 `path/to/entry.py` 的 `dispatch()` 接入即可
- 已知约束/踩坑：（写清需要规避的坑点或边界条件）
- 若为 BLOCKED：明确写出阻塞原因、已验证事实与需要人工决策的选项
