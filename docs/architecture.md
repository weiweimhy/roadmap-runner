# roadmap-runner 架构契约

本文档记录 `roadmap-runner` 的核心不变量、Roadmap 机器解析契约、项目配置规则、本机 `agy` CLI 实测协议以及五道门禁数据流。

## 1. 技术栈与双形态边界

- **语言与标准库边界**：Python 3.10+ 纯标准库（核心引擎 `scripts/run_roadmap.py` 仅使用 `argparse`、`contextlib`、`ctypes`、`dataclasses`、`datetime`、`errno`、`fnmatch`、`json`、`os`、`pathlib`、`random`、`re`、`signal`、`stat`、`subprocess`、`sys`、`tempfile`、`time`、`typing`、`uuid`）。
- **测试边界**：Python 标准库 `unittest`（`python -m unittest discover -s tests -v`），通过依赖注入（`agy_executor` / `verify_executor` / `sleep_fn` / `jitter_fn`）实现零外网、零真实等待的确定性测试。
- **外部工具依赖**：目标环境具备 `git` 与 `agy` CLI（支持通过 `--agy-bin` 替换可执行文件用于自定义环境或模拟测试）。
- **双形态资产边界**：
  - **Skill 运行时白名单（5 个文件）**：`SKILL.md`、`schemas/stage_result.schema.json`、`templates/stage_prompt.md`、`templates/handoff_template.md`、`scripts/run_roadmap.py`；
  - **工程辅助资产（不导出到 Skill）**：`AGENTS.md`、`README.md`、`docs/`、`tests/`、`scripts/sync_to_agent_skills.py`。

## 2. 本机 `agy` CLI 实测协议（2026-12-04 验证）

1. **stdin 非交互调用方式**：
   - `agy` 中 `-p` / `--print` 为带值参数，不能写 `agy -p --output-format json`（会把 `--output-format` 解析成 prompt），也不能写 `-p -`（会把字面 `"-"` 当成 prompt）。
   - **正确做法**：省略 `-p`，直接通过子进程 `stdin`（UTF-8）管道传入多行 Prompt，配合 `--output-format json --json-schema <schema_path> --mode <mode> --print-timeout <sec>s --disable-slash-commands`。
   - **子进程环境注入**：强制注入 `ROADMAP_RUNNER_ACTIVE=1` 与 `PYTHONIOENCODING=utf-8`，阻止子 Worker 递归调用外层编排或输出中文编码异常。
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
   - 解析器优先读取顶层 `structured_output`，其次兼容 `result`、顶层业务 JSON 或从 `response` 文本中提取 JSON 代码块/对象，随后按 `validate_stage_payload()` 对全部 8 个必填字段做严格类型与取值校验。

## 3. Roadmap 机器解析与配置合并契约

### 3.1 `Roadmap.md` 解析语法

| 元素 | 匹配约定 | 引擎行为 |
| :--- | :--- | :--- |
| 阻塞阶段 | `- [!] **<stage_id>** <描述>` | 优先扫描；命中任意一项即返回 `blocked_existing` 硬停机 |
| 待执行阶段 | `- [ ] **<stage_id>** <描述>` | 按文档从上到下取第一项作为当前执行阶段；全部无命中则返回 `all_done` |
| 已完成阶段 | `- [x] **<stage_id>** ...` | 自动跳过；门禁 3 校验当前阶段提交前已被勾选（大小写 `x`/`X` 均认可） |
| 已取消阶段 | `- [-] **<stage_id>** ...` | 自动跳过 |
| 全局契约链接 | `全局契约：[...](path.md)` 或 `Architecture: [...](path.md)` | 若存在则定位该文件；未声明时回退探测 `docs/architecture.md`（英文关键字不区分大小写） |
| 头部默认验收 | ``默认验证命令：`...` `` 或 ``Default Verify: `...` `` | 参与复验命令优先级解析（同时兼容 `Default Verify Command:`） |
| 行内 Spec 链接 | `Spec：[...](path.md)` / `spec: [...](path.md)` | 仅注入当前阶段对应 Spec，严禁预读后续阶段 Spec |
| 行内验收命令 | ``验收：`...` `` 或 ``Verify: `...` `` | 覆盖 Roadmap 头部与项目配置的默认验证命令；支持 ``验收：`none` ``（不区分大小写）显式跳过门禁 4 |
| 阶段特殊标记 | `[PLAN]` / `[CHECKPOINT]` | `[PLAN]` 指示仅细化施工图（无行内/CLI 验收时默认跳过门禁 4，且启动快照锁定 `initial_plan_flags` 防篡改）；`[CHECKPOINT]` 在该阶段本地提交后返回 `checkpoint_paused` |

### 3.2 `.roadmap-runner.json` 配置优先级

- **运行参数**：显式 CLI 参数 > `.roadmap-runner.json` > 内置默认值（`roadmap=docs/Roadmap.md`、`max_stages=3`（硬上限 `50`）、`timeout=1200`、`max_duration=None`、`max_tokens=None`、`mode=accept-edits`；CLI 传 `--max-duration 0|none` 或 `--max-tokens 0` 可覆写关闭配置上限）。
- **原子权限对与宿主继承**：`(mode, dangerously_skip_permissions)` 作为不可拆分整体解析，优先级：`CLI 显式权限（--mode / --dangerously-skip-permissions） > .roadmap-runner.json 显式 mode > --inherit-host-permissions 三层 Fail-Closed 宿主探测链（项目级 config/projects/<ANTIGRAVITY_PROJECT_ID>.json -> App 全局 config/config.json -> 纯 CLI antigravity-cli/settings.json，高层存在显式非空键即终止穿透且仅认精确白名单枚举） > 内置默认 ("accept-edits", False)`；结果写入战报 `resolved_permissions: {"mode", "dangerously_skip_permissions", "source"}`。
- **独立复验命令**：`--verify-cmd` > 阶段行内 `验收` > `[PLAN]` 默认跳过 > Roadmap 头部 `默认验证命令` > 配置 `default_verify_cmd`；传 `--verify-cmd none` 或行内 ``验收：`none` `` 显式跳过。战报保持 `verify_status: "passed" | "skipped"`，并附可选字段 `verify_skip_reason`（`""` / `"cli_none"` / `"inline_none"` / `"plan_default"` / `"unconfigured"`）。头部或配置写 `none` 不触发全局跳过，由 `--lint` 发出 warning。
- **禁改路径与敏感文件**：配置 `forbid_paths` 与 CLI `--forbid-path` 取并集；内置敏感文件正则（`.env*` 排除 `.env.example`/`.sample`/`.template`、私钥/证书、认证缓存）始终生效且不可关闭。
- **分支保护与白名单**：`protected_branches` 与 `allow_branches` 统一使用区分大小写的 `fnmatch` 通配符匹配（如 `release/*`、`prod/*`）；`--allow-main` 仅豁免内置 `main` / `master`；配置非空 `allow_branches` 时须至少命中一项且 `--allow-main` 无法绕过。`--dry-run` 只读不拦截，并在战报 `branch_policy_warning` 与终端摘要中提前汇报。

## 4. 核心数据流与五道门禁

```mermaid
flowchart LR
    Pre["前置检查（配置 / Git / 分支 / 锁 / 工作区）"] --> Parse["解析 Roadmap 下一阶段"]
    Parse --> Prompt["最小上下文拼装（Prompt 模板逐项 .replace）"]
    Prompt --> Worker["独立 agy 进程（stdin 管道 + JSON Schema）"]
    Worker -->|瞬态 429/EOF/502-504| Retry["指数退避 30s/90s/240s + 脏区盘点提醒（<=3 次）"]
    Retry --> Worker
    Worker -->|致命错误 / 超时| Halt["0 重试硬停机（保留工作区现场）"]
    Worker -->|返回结果| G1["门禁 1：JSON Schema 与状态校验"]
    G1 --> G2["门禁 2：非空变更 + 敏感文件/禁区扫描（git -uall）"]
    G2 --> G3["门禁 3：交接文档 >=100B + Roadmap 已勾选"]
    G3 --> G4["门禁 4：独立执行验收命令"]
    G4 -->|首次失败| Fix["注入 stderr 末尾 80 行定点修复 1 次"]
    Fix --> Worker
    G4 -->|通过| G5["门禁 5：分支复核 + 本地 git commit（严禁 push）"]
    G5 -->|非 CHECKPOINT 且未达上限| Parse
    G5 -->|CHECKPOINT 或达上限| Done["输出精简战报与 --report-json"]
```

### 运行战报 `overall_status` 枚举

| `overall_status` | 进程退出码 | 含义 |
| :--- | :--- | :--- |
| `all_done` | `0` | Roadmap 无剩余 `- [ ]` 阶段（若外层已分配待办阶段而 Worker 越权返回 `all_done`，门禁 1 会拒绝并返回 `failed`） |
| `dry_run` | `0` | `--dry-run` 干跑解析完成，未调用 `agy` |
| `checkpoint_paused` | `0` | 当前 `[CHECKPOINT]` 阶段已通过门禁并提交，停机等待人工验收 |
| `max_stages_reached` | `0` | 已达到本轮 `max_stages` 上限，正常收口 |
| `max_duration_reached` | `0` | 阶段提交后累计耗时已达 `max_duration` 总时长上限，优雅收口 |
| `max_tokens_reached` | `0` | 阶段提交后累计 Token 已达 `max_tokens` 预算上限，优雅收口 |
| `running` | （进行中） | 仓外 `--report-json` 增量原子刷写的运行中快照状态（进程正常/异常退出前必更新为终态；仓内路径自动禁用增量刷写避免被 `git add -A` 误提交） |
| `blocked_existing` | `2` | Roadmap 已存在未解除的 `- [!]` 阻塞项，拒绝继续推进 |
| `blocked` | `2` | Worker 主动上报阻塞（如两轮止损或重大歧义），等待人工决策；引擎只读核验并在 `roadmap_marked_blocked` 记录是否已正确标为 `- [!]` |
| `failed` | `1` | 前置检查失败、配置无效、致命/超时异常或门禁校验未通过 |

## 5. 防并发、Git 安全与日志隔离约定

- **并发锁**：`<git-dir>/roadmap-runner.lock`（通过 `git rev-parse --git-dir` 解析真实目录以兼容 `git worktree`），记录当前 PID 与时间戳；过期 PID 锁自动清理接管，存活锁拒绝并发启动。
- **Git 编码与嵌套目录安全**：全部 `git` 命令强制带 `-c core.quotepath=false`，变更扫描带 `-uall`，防止中文路径转义或未追踪子目录折叠导致敏感文件漏检。
- **仅本地提交红线**：代码层严禁调用 `git push`、`git rebase`、`git reset --hard`、`git clean -fd`。
- **日志隔离**：每轮尝试原始输出写入 `%TEMP%/roadmap-runner-logs/<repo-name>/<timestamp>-<stage-id>-try<n>.log`，严禁落盘至目标仓库工作区。
