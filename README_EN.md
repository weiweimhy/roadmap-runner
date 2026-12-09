# Antigravity Roadmap Runner (`roadmap-runner`)

[中文](README.md) | **English** · License: [MIT](LICENSE)

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-2EA043)
![Antigravity CLI](https://img.shields.io/badge/Runtime-Antigravity%20CLI%20%28agy%29-1F6FEB)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

**Hand a multi-stage `docs/Roadmap.md` checklist to AI and let it ship stage by stage—each stage runs in a fresh `agy` process, gets verified independently by external test commands, and produces a clean local `git commit` without long-chat context drift or risky pushes.**

> Powered purely by Python 3.10+ standard library, `git`, and **Antigravity CLI (`agy`)** (zero third-party dependencies). Use it directly as a **standalone CLI** or install it as an **Agent Skill** inside Antigravity sessions.

---

## What It Does

Maintain a Markdown checklist (`docs/Roadmap.md`) listing your stages and verification commands, then run `roadmap-runner`:

```text
docs/Roadmap.md (staged checklist)
        │
        ▼
  1. Parse the next pending stage + latest handoff note
  2. Spawn a fresh, stateless agy worker for this stage only (no chat bloat)
  3. External Python gates verify independently:
     JSON contract → diff & secret safety → re-run verify command → handoff & [x] tick
        │
   ┌────┴────┐
  Pass      Fail / hits [CHECKPOINT]
   │         │
Local commit Targeted 1-retry fix with stderr; hard-stop & preserve worktree if still failing
   │
   └──► Advance to the next stage (until batch limit or all stages complete)
```

## Why Not Just Use One Long AI Chat?

| Common Pain Point | How `roadmap-runner` Solves It |
| :--- | :--- |
| **Long chats lose context and drift off-spec** | **Fresh worker per stage**: All state lives on disk (Roadmap / Spec / Handoff); each worker receives only the minimal context for the current stage and never pre-reads future stages |
| **AI claims "tests pass" without running or verifying them** | **Five deterministic pre-commit gates**: External Python checks structured JSON output, real handoff notes, Roadmap `[x]` ticks, and **independently re-runs the verification command** before committing |
| **Unattended runs might push to remote or commit secrets** | **Hard safety boundaries**: Blocks `main`/`master` and sensitive files (`.env*`, keys, auth caches) by default; **never** runs `git push`, `rebase`, `reset --hard`, or `clean -fd`; raw logs stay in `%TEMP%` / `$TMPDIR` |
| **Rate limits or errors halfway through waste progress** | **Tiered recovery & resume**: Exponential backoff on transient `429`/EOF/`502–504` errors; 1 targeted fix attempt on test failure then hard stop; immediate stop preserving partial changes for `--resume-dirty` |

> **When to use**: Multi-stage projects with clear milestones and automated test/build commands. **Poor fit** for vague exploratory prototyping, purely subjective changes without automated checks, or unattended production deploys.

---

## Quick Start

Two ways to use it: **1) Run directly via CLI** (Steps 1–2 below, fastest way to try), or **2) Install as an Agent Skill** (Step 4) to trigger roadmap linting and autonomous runs from an Antigravity chat.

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
- **Permissions & live observability**: Standalone CLI defaults to `--mode accept-edits`; pass `--mode auto` or `--inherit-host-permissions` to atomically inherit Antigravity host permission presets (explicit `mode` in `.roadmap-runner.json` takes precedence and prevents Turbo leakage). Out-of-repo `--report-json` paths are atomically flushed per stage while stdout streams `[START]` / `[RETRY]` / `[VERIFY]` / `[DONE]` progress lines.
- **Exit codes & logs**: `0` clean completion / `checkpoint_paused` / `max_stages_reached` / `max_duration_reached` / `max_tokens_reached`; `2` human blocker (`- [!]` or worker `blocked`, with read-only `roadmap_marked_blocked` verification); `1` preflight/config/auth/timeout/gate failure. Raw logs live in `%TEMP%/roadmap-runner-logs/<repo-name>/` (`$TMPDIR` on macOS/Linux) and locks in `<git-dir>/roadmap-runner.lock`.

---

## Further Reading & Repository Map

| Document / Path | Description |
| :--- | :--- |
| [Usage & Config Manual](docs/使用与配置手册.md) | **(ZH)** Full three-layer layout, `Roadmap.md` parsing syntax, all 20 CLI flags (including `--lint`, `--inherit-host-permissions`, `--max-duration`, `--max-tokens`), `.roadmap-runner.json`, and troubleshooting |
| [Motivation & Execution Flow](docs/设计动机与流程图.md) | **(ZH)** Pain-point comparison, when to use/not use, full Mermaid flowchart, and five-gate internals |
| [Architecture Contract](docs/architecture.md) | **(ZH)** Architecture contract, `agy` CLI protocol, JSON Schema validation, and gate data flow |
| [Project Roadmap](docs/Roadmap.md) | **(ZH)** Evolution milestones and stage specs/handoffs ([specs](docs/specs/) / [handoff](docs/handoff/)) |
| [Maintenance & Distribution](docs/维护与分发.md) | **(ZH)** Global rules setup and whitelisted `agent-skills` sync ([sync_to_agent_skills.py](scripts/sync_to_agent_skills.py)) |
| [AI Collaboration Guide](AGENTS.md) | **(ZH)** Repo verification commands, gotchas, and agent boundaries |
| [MIT License](LICENSE) | Open-source license |
