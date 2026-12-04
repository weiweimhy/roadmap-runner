# M2-S1 施工图：目标仓库 `.roadmap-runner.json` 项目级配置

- 关联阶段：`docs/Roadmap.md#M2-S1`
- 全局契约：`docs/architecture.md`
- 验收命令：`python -m unittest discover -s tests -v`

## 1. 目标与边界

允许目标仓库在根目录放置可选配置文件 `.roadmap-runner.json`，声明项目级默认验证命令、禁改路径前缀、允许自动提交的分支模式及默认推进上限，减少每次手传长 CLI 参数，同时**绝不削弱硬安全红线**。

不在本阶段范围内：外部 YAML/TOML 解析依赖（必须坚持零第三方依赖，仅用标准库 `json`）、修改 `stage_result.schema.json`、同步 `agent-skills`。

## 2. 配置文件契约（`<repo>/.roadmap-runner.json`）

全部字段均为可选；遇到未知字段或类型错误时启动前置阶段直接报错停机（退出码 `1`），禁止静默忽略拼写错误。

```json
{
  "roadmap": "docs/Roadmap.md",
  "default_verify_cmd": "python -m unittest discover -s tests -v",
  "forbid_paths": ["deploy/", "migrations/"],
  "protected_branches": ["main", "master", "release"],
  "allow_branches": ["feat/*", "chore/*"],
  "max_stages": 4,
  "timeout": 1200,
  "mode": "accept-edits",
  "model": "gemini-4-neon-high",
  "effort": "high"
}
```

## 3. 参数合并与优先级规则

严格遵循 **`CLI 显式参数 > 阶段行内声明（验收命令） > .roadmap-runner.json > 脚本内置默认值`**：

1. **验证命令**：CLI `--verify-cmd` > `Roadmap.md` 阶段行内 `验收` > `Roadmap.md` 头部 `默认验证命令` > `.roadmap-runner.json` 的 `default_verify_cmd`。
2. **禁改路径**：CLI `--forbid-path` 与 `.roadmap-runner.json` 的 `forbid_paths` **取并集**（配置只能更严格，CLI 不能静默绕过仓库声明的禁区）。
3. **敏感文件红线**：内置 `SENSITIVE_PATTERNS` 不可通过配置文件关闭或覆写。
4. **受保护分支与白名单**：
   - `protected_branches` 与内置 `{"main", "master"}` 取并集；
   - 若配置了非空 `allow_branches`（使用 `fnmatch` 通配符匹配），当前分支必须命中白名单之一才允许提交（除非显式传入 `--allow-main` 仅豁免主分支检查时仍须明确边界：建议白名单不通过一律拦截并清晰报错）。
5. **上限保护**：`max_stages` 仍受 `1..MAX_STAGES_HARD_LIMIT (8)` 硬上限约束。

## 4. 关键实现点与验收用例

- 在 `scripts/run_roadmap.py` 新增 `load_repo_config(repo: Path) -> dict[str, Any]` 与合并函数，支持 `--config` 覆写配置文件路径（默认 `.roadmap-runner.json`），文件不存在时返回空配置。
- 在 `tests/test_run_roadmap.py` 补齐至少 4 组测试：
  1. `.roadmap-runner.json` 正常加载并与 CLI 参数按优先级合并（含 `forbid_paths` 并集合并）；
  2. 非法 JSON 或未知键名时在前置检查直接失败退出码 `1`；
  3. `allow_branches` 白名单命中放行、未命中拦截不提交；
  4. `dry-run` 展示经 `.roadmap-runner.json` 合并后的生效验证命令。
- 完成后更新 `README.md` 配置章节、`docs/handoff/M2-S1-*.md` 与 `docs/Roadmap.md` 勾选状态和下一步指针。
