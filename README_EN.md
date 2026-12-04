# Antigravity Roadmap Runner (`roadmap-runner`)

[中文](README.md) | **English** · License: [MIT](LICENSE)

A zero-dependency autonomous roadmap orchestrator for **Antigravity CLI (`agy`)**, built on three core principles: **state on disk + a fresh stateless `agy` worker per stage + external deterministic Python gates & local-only Git commits**.

- **Current status**: M1 + M2 complete (core orchestration engine, repo-level `.roadmap-runner.json`, and whitelisted Skill export). See [docs/Roadmap.md](docs/Roadmap.md) (ZH).
- **Zero third-party dependencies**: Pure Python 3.10+ standard library, `git`, and `agy` CLI.
- **Dual-form layout**: Full engineering repo with deterministic unit/failure-drill tests; exports cleanly as a self-contained 5-file Agent Skill.

---

## Core Capabilities

- **Zero context drift**: Spawns a fresh stateless `agy` worker per stage with only the minimal disk context (`Roadmap.md`, `architecture.md`, current stage `spec`, latest `handoff`, and last 3 `git log` entries)—never pre-reading future specs.
- **Five deterministic pre-commit gates**: Independently validates structured JSON Schema output, non-empty & safe diffs (blocking `.env*`, keys, auth caches, and custom `forbid_paths`), a real handoff note (`>= 100` bytes) + Roadmap `[x]` checkmark, and **re-runs the verification command** before committing locally.
- **Tiered failure handling & dirty-worktree resume**: Exponential backoff (`30s -> 90s -> 240s` + jitter) on `429`/EOF/`502–504`; 1 targeted fix retry with the last 80 lines of failed verification output (then hard stop); 0 retries on auth/quota/timeout errors while preserving workspace changes for `--resume-dirty`.
- **Human-in-the-loop & hard safety boundaries**: Supports `[PLAN]` spec refinement and `[CHECKPOINT]` human-review pauses. The runner **never** executes `git push`, `rebase`, `reset --hard`, or `clean -fd`, and isolates raw logs under `%TEMP%` / `$TMPDIR`.

> **When to use**: Multi-stage projects with clear milestones and automated test/build commands. **Poor fit** for vague exploratory prototyping, purely subjective changes without automated checks, or unattended production deploys.

---

## Quick Start

### Prerequisites

- Python 3.10+, `git` (with local `user.name` and `user.email` configured), and an authenticated `agy` CLI (or pass `--agy-bin`).

### 1. Minimal Target Repository Setup

At minimum, add a `docs/Roadmap.md` file in your target repository (see the [Usage & Config Manual](docs/使用与配置手册.md) (ZH) for the three-layer layout and `.roadmap-runner.json`):

```markdown
# Project Roadmap
- Default Verify: `python -m unittest discover -s tests -v`

- [ ] **M1-S1** Bootstrap core module & unit tests | Verify: `python -m unittest tests.test_core -v`
- [ ] **M1-S2** [CHECKPOINT] Integration tests and human review pause
```

### 2. Lint, Dry Run & Run Stages

```bash
# 1) Static lint (no agy call — reports line-numbered syntax/link/duplicate-ID issues)
python3 scripts/run_roadmap.py --repo /path/to/target-repo --lint

# 2) Dry run (no agy call — inspects parsed stage, lint warnings, and rendered prompt)
python3 scripts/run_roadmap.py --repo /path/to/target-repo --dry-run

# 3) Switch to a feature branch first, then advance up to 4 stages
python3 scripts/run_roadmap.py \
  --repo /path/to/target-repo \
  --max-stages 4 \
  --mode accept-edits \
  --report-json /tmp/roadmap-runner-report.json
```

```powershell
# PowerShell equivalent
python scripts/run_roadmap.py --repo /path/to/target-repo --lint
python scripts/run_roadmap.py --repo /path/to/target-repo --dry-run
python scripts/run_roadmap.py --repo /path/to/target-repo --max-stages 4 --mode accept-edits
```

### 3. Run the Self-Test Suite

```bash
python3 -m unittest discover -s tests -v
```

### 4. Install as an Agent Skill

Copy these 5 runtime files preserving their relative paths into your skills directory (e.g. `~/.agents/skills/roadmap-runner/`) to trigger via [SKILL.md](SKILL.md):

`SKILL.md` · `schemas/stage_result.schema.json` · `templates/stage_prompt.md` · `templates/handoff_template.md` · `scripts/run_roadmap.py`

---

## Key Usage Notes

- **Git branches & `.gitignore`**: `--repo` must point to the Git repository root. Detached `HEAD` and `main`/`master` are blocked by default (use a feature branch or `--allow-main`). Gate 5 commits via `git add -A`, so keep build outputs, caches, and local secrets in `.gitignore`.
- **Local commits only**: The runner never pushes. Review `git log` and `git diff` manually before pushing or opening a PR.
- **Verification safety & baseline lock**: Gate 4 executes the resolved verification command via the system shell—**never run blindly on untrusted repos**; always inspect `resolved_verify_cmd` with `--dry-run` first. Pending verify baselines are locked at startup to prevent worker tampering.
- **Dirty-worktree resume**: If an interrupted run leaves partial changes, inspect `git status` / `git diff` and pass `--resume-dirty` to continue safely.
- **Personal global rules guard**: The runner injects `ROADMAP_RUNNER_ACTIVE=1` and `--disable-slash-commands`. If your global `AGENTS.md` / `GEMINI.md` instructs agents to auto-commit or trigger cross-agent reviews, add a guard telling workers to skip those actions when `ROADMAP_RUNNER_ACTIVE=1`.
- **Exit codes & logs**: `0` clean completion / `checkpoint_paused` / `max_stages_reached` / `max_duration_reached` / `max_tokens_reached`; `2` human blocker (`- [!]` or worker `blocked`); `1` preflight/config/auth/timeout/gate failure. Raw logs live in `%TEMP%/roadmap-runner-logs/<repo-name>/` (`$TMPDIR` on macOS/Linux) and locks in `<git-dir>/roadmap-runner.lock`.

---

## Further Reading & Repository Map

| Document / Path | Description |
| :--- | :--- |
| [Usage & Config Manual](docs/使用与配置手册.md) | **(ZH)** Full three-layer layout, `Roadmap.md` parsing syntax, all 19 CLI flags (including `--lint`, `--max-duration`, `--max-tokens`), `.roadmap-runner.json`, and troubleshooting |
| [Motivation & Execution Flow](docs/设计动机与流程图.md) | **(ZH)** Pain-point comparison, when to use/not use, full Mermaid flowchart, and five-gate internals |
| [Architecture Contract](docs/architecture.md) | **(ZH)** Architecture contract, `agy` CLI protocol, JSON Schema validation, and gate data flow |
| [Project Roadmap](docs/Roadmap.md) | **(ZH)** Evolution milestones and stage specs/handoffs ([specs](docs/specs/) / [handoff](docs/handoff/)) |
| [Maintenance & Distribution](docs/维护与分发.md) | **(ZH)** Global rules setup and whitelisted `agent-skills` sync ([sync_to_agent_skills.py](scripts/sync_to_agent_skills.py)) |
| [AI Collaboration Guide](AGENTS.md) | **(ZH)** Repo verification commands, gotchas, and agent boundaries |
| [MIT License](LICENSE) | Open-source license |
