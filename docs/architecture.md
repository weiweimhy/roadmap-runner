# roadmap-runner 架构契约

本文档记录 `roadmap-runner` 的核心不变量、模块边界与本机 `agy` CLI 实测协议。

## 1. 技术栈与零依赖边界

- **语言**：Python 3.10+（仅使用标准库：`argparse`、`dataclasses`、`datetime`、`json`、`os`、`pathlib`、`random`、`re`、`shutil`、`subprocess`、`sys`、`tempfile`、`time`）。
- **测试**：Python 标准库 `unittest`（`python -m unittest discover -s tests -v`），确保无第三方包亦可一键验证。
- **外部依赖**：目标环境具备 `git` 与 `agy` CLI（允许通过 `--agy-bin` 替换可执行文件用于模拟或自定义路径）。

## 2. 本机 `agy` CLI 实测协议（2026-12-04 验证）

1. **stdin 非交互调用方式**：
   - 本机 `agy.exe` 中 `-p` / `--print` 是带值参数，不能写 `agy -p --output-format json`（会报错 `-p took "--output-format" as its prompt`），也不能写 `-p -`（会把字面 `"-"` 当成 Prompt）。
   - **正确做法**：不传 `-p`，直接通过子进程 `stdin`（UTF-8）管道传入多行 Prompt，配合 `--output-format json --json-schema <schema_path> --mode <mode> --print-timeout <sec>s --disable-slash-commands`。
2. **实际返回 JSON 封包结构**：
   ```json
   {
     "conversation_id": "...",
     "status": "SUCCESS",
     "response": "...",
     "duration_seconds": 5.32,
     "num_turns": 2,
     "structured_output": { "...严格符合 stage_result.schema.json..." },
     "usage": { "input_tokens": 0, "output_tokens": 0, "total_tokens": 0 }
   }
   ```
   - 解析器优先读取顶层 `structured_output`，其次兼容 `result` / 顶层直接业务 JSON / 从 `response` 中提取 JSON 代码块或对象，并在反序列化后做全字段类型校验。

## 3. 核心数据流与五道门禁

```text
启动前置检查（Git 仓库 + 非受保护分支 + 无并发锁 + 工作区干净或 --resume-dirty + 无既有 - [!]）
  └─ 循环（最多 max_stages 轮）：
       1. 解析 Roadmap.md → 若有 - [!] 硬停机；若无 - [ ] 则 all_done 正常收口
       2. 定位 architecture.md / stage spec / 最新 handoff / 最近 3 条 git log
       3. 使用 templates/stage_prompt.md 固定拼装 Prompt
       4. 通过 stdin 调用 agy（注入 ROADMAP_RUNNER_ACTIVE=1，日志写 %TEMP%）
       5. 分类处理退出码与 stderr：
          - 致命认证/配额/权限拒绝 → 0 重试硬停机
          - 单阶段超时 → 杀进程、0 重试硬停机
          - 瞬态网络/429/EOF → 指数退避重试（30s/90s/240s + 抖动，上限 3 次，脏工作区注入半成品盘点提醒）
       6. 五道确定性门禁校验：
          (1) JSON 合法 + status == "done" + blocker_reason == ""
          (2) git status 非空 + 敏感文件扫描通过 + 未越界修改禁区目录
          (3) handoff_doc 文件真实存在且 >= 100 字节 + Roadmap 目标阶段已标 - [x]
          (4) 独立复验命令退出码 == 0（失败允许 1 次带 stderr 末尾 80 行的修复重试）
          (5) 分支保护检查 + 本地 git add / git commit（严禁 push）
       7. 若当前阶段带 [CHECKPOINT] → 正常停机等待人工验收
```

## 4. 防并发与日志隔离约定

- 并发锁路径：`<repo>/.git/roadmap-runner.lock`（兼容 worktree：优先使用 `git rev-parse --git-dir` 解析真实 git 目录），记录当前 PID 与时间戳；若发现陈旧锁（PID 已不存在）自动清理并接管，存活锁则拒绝并发启动。
- 日志目录：`%TEMP%/roadmap-runner-logs/<repo-name>/`，单次尝试保存 `<timestamp>-<stage-id>-try<n>.log`，不污染目标仓库工作区。
