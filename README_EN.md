# Antigravity Roadmap Runner (`roadmap-runner`)

[中文](README.md) | **English** · License: [MIT](LICENSE)

A zero-dependency autonomous roadmap orchestrator for **Antigravity CLI (`agy`)**, built on three core principles: **state on disk + a fresh stateless `agy` worker per stage + external deterministic Python gates & local-only Git commits**.

- **Zero third-party dependencies**: Pure Python 3.10+ standard library, `git`, and `agy` CLI.
- **Safety-first by design**: Five deterministic pre-commit gates, sensitive-file & forbidden-path guards, branch protection/allowlists, concurrency locks, and hard-coded prohibition on `git push` / `rebase` / `reset --hard` / `clean -fd`.
- **Dual-form layout**: Full engineering repo with 58 deterministic unit/failure-drill tests; exports cleanly as a self-contained 5-file Agent Skill.

---

## Why `roadmap-runner`? (Pain Points & Scenarios)

Driving multi-stage software delivery in a single long AI chat or a naive `while` shell loop breaks down fast:

| Pain Point | Single-Session Chat / Naive Loop Scripts | How `roadmap-runner` Solves It |
| :--- | :--- | :--- |
| **Context rot & compounding token cost** | After 4–10 stages in one thread, compaction drops architecture invariants, causes regressions, and repeatedly re-pays for huge history. | **Fresh stateless `agy` process per stage**: injects only the minimal disk context (`Roadmap.md` + `architecture.md` + current stage `spec` + latest `handoff` + last 3 `git log` entries), never pre-reading future specs. |
| **Self-reported "done" without real verification** | Prompt-only instructions are unreliable—agents can skip tests, forget checkboxes, or hallucinate passing results. | **Five deterministic pre-commit gates**: validates strict JSON Schema output, non-empty & safe diffs, handoff doc (`>= 100` bytes) + Roadmap `[x]` checkmark, and **independently re-runs the verification command** before committing. |
| **Rate limits, disconnects, or test failures derail unattended runs** | Naive loops either crash on a single `429` or spin forever burning quota on auth errors and broken builds. | **Tiered failure handling & dirty-worktree resume**: exponential backoff (`30s -> 90s -> 240s` + jitter, up to 3 tries) for `429`/EOF/`502–504` with partial-work inspection notices; 1 targeted fix retry with the last 80 lines of failed verification output (then hard stop); 0 retries on auth/quota/permission/timeout errors while preserving the workspace. |
| **Fear of autonomous agents leaking secrets or pushing to `main`** | Unattended loops risk staging `.env`/keys, modifying deploy configs, pushing to `main`, or recursing infinitely. | **Hard-coded safety boundaries**: never runs `git push` / `rebase` / `reset --hard` / `clean -fd`; enforces branch protection & allowlists, sensitive-file & custom forbidden-path scans, `.git/roadmap-runner.lock` concurrency locks, `ROADMAP_RUNNER_ACTIVE=1` recursion guard, and `%TEMP%` log isolation. |
| **Balancing batch automation with human oversight** | Pure autonomy drifts; pure manual driving loses batch throughput. | **Human-in-the-loop markers**: supports `[PLAN]` stages for refining upcoming specs and `[CHECKPOINT]` stages that commit and pause for human review. |

### When to Use / Not Use

- **Great fit**: Multi-stage projects with a clear milestone checklist, automated test/build verification commands, and a desire for clean per-stage local commits and handoff notes.
- **Poor fit**: Open-ended exploratory prototyping with vague requirements, purely subjective changes with no automated checks, or workflows requiring unattended production deploys.

---

## Execution Flow

```mermaid
flowchart TD
    Start(["Start run_roadmap.py"]) --> PreCheck["Preflight: config / Git repo / branch policy / repo lock / clean worktree"]
    PreCheck -->|Fail| StopFail(["Hard stop: failed (preserve workspace)"])
    PreCheck -->|Pass| Parse["Parse next stage from Roadmap.md"]

    Parse --> CheckExisting{"Any blocked item - [!] ?"}
    CheckExisting -->|Yes| StopBlockedExisting(["Stop: blocked_existing (manual resolution required)"])
    CheckExisting -->|No| CheckDone{"Any pending item - [ ] ?"}
    CheckDone -->|No| StopAllDone(["Complete: all_done"])
    CheckDone -->|Yes| DryRun{"--dry-run set?"}
    DryRun -->|Yes| StopDry(["Print rendered prompt & pointers: dry_run"])
    DryRun -->|No| BuildPrompt["Assemble minimal context prompt"]

    BuildPrompt --> RunAgy["Spawn fresh stateless agy worker via stdin (ROADMAP_RUNNER_ACTIVE=1)"]
    RunAgy --> Classify{"Inspect exit code & stderr"}
    Classify -->|Auth / Quota / Permission / Timeout| StopFatal(["0-retry hard stop: failed (preserve workspace)"])
    Classify -->|Transient 429 / EOF / 502-504| RetryCount{"Transient retries <= 3?"}
    RetryCount -->|Yes| Backoff["Backoff 30s / 90s / 240s + jitter; inject dirty-worktree resume notice if dirty"]
    Backoff --> RunAgy
    RetryCount -->|No| StopTransient(["Retry budget exhausted: failed"])

    Classify -->|Success| Gate1["Gate 1: Validate JSON Schema, status, stage_id, blocker_reason"]
    Gate1 -->|status = blocked| StopBlocked(["Stop: blocked (report blocker_reason & options)"])
    Gate1 -->|Invalid JSON or mismatch| StopFail
    Gate1 -->|status = done| Gate2["Gate 2: Non-empty diff + sensitive-file & forbidden-path scan"]
    Gate2 -->|Violation or empty diff| StopFail
    Gate2 -->|Pass| Gate3["Gate 3: Handoff file exists & >= 100B + Roadmap marked - [x]"]
    Gate3 -->|Missing| StopFail
    Gate3 -->|Pass| Gate4["Gate 4: Independently run verify command (CLI > stage > header > config)"]

    Gate4 -->|First failure| VerifyRetry["Inject last 80 lines of stderr for 1 targeted fix retry"]
    VerifyRetry --> RunAgy
    Gate4 -->|Still failing| StopVerifyFail(["Two-round stop: failed (preserve workspace)"])

    Gate4 -->|Pass| Gate5["Gate 5: Re-check branch policy -> local git add & git commit (never push)"]
    Gate5 --> CheckCP{"Stage tagged [CHECKPOINT]?"}
    CheckCP -->|Yes| StopCP(["Pause for human review: checkpoint_paused"])
    CheckCP -->|No| CheckMax{"Reached max_stages?"}
    CheckMax -->|Yes| StopMax(["Batch complete: max_stages_reached"])
    CheckMax -->|No| Parse
```

---

## Target Repository Convention: Roadmap Structure & Syntax

`roadmap-runner` works **out of the box with no global agent rules required**, as long as your target repository follows the document layout and machine-parsed syntax below.

### 1. Recommended Three-Layer Layout (Minimal Option for Small Repos)

For medium-to-large multi-stage projects, organize planning assets into a **thin index + global contract + per-stage specs & handoffs** layout to keep every worker's context focused. Small repositories can omit `architecture.md` and `specs/` and keep only `docs/Roadmap.md` (`docs/handoff/` is created by workers as stages finish):

```text
target-repo/
├── AGENTS.md                   # Strongly recommended: build/test commands, coding conventions & forbidden areas (read first by workers)
├── .gitignore                  # Strongly recommended: ignore build artifacts, caches & local secrets so `git add -A` stays clean
├── .roadmap-runner.json        # Optional: repo-level defaults, forbidden paths & branch policies
└── docs/
    ├── Roadmap.md              # Required (thin index): single source of truth parsed by the runner
    ├── architecture.md         # Optional (contract layer): stack, module boundaries & global invariants
    ├── specs/                  # Optional (per-stage specs): detailed stage plans, injected ONLY when linked on the current stage line
    │   └── M1-S2-config.md
    └── handoff/                # Required (auto-populated): per-stage handoff notes written by each worker for the next stage
        └── M1-S1-init.md
```

- **Index (`docs/Roadmap.md`)**: Keep it concise—one line per stage with a unique ID, goal, and optional Spec/Verify metadata. Path is configurable via `--roadmap` or `roadmap` in `.roadmap-runner.json` (must stay inside the repo).
- **Contract (`docs/architecture.md`)**: Captures cross-stage invariants and interfaces. If not explicitly linked in `Roadmap.md`, the runner automatically falls back to `docs/architecture.md` when present.
- **Stage Specs (`docs/specs/`)**: Detailed design for complex stages. The runner injects **only the current stage's linked spec** and instructs workers never to pre-read future specs.
- **Stage Handoffs (`docs/handoff/`)**: Each worker writes a concise handoff note (recommended `<= 80` lines, modeled after [templates/handoff_template.md](templates/handoff_template.md)) covering summary, key changes/interfaces, verified command output, and notes for the next stage. Gate 3 enforces that `handoff_doc` is a real non-symlink file inside the repo, `>= 100` bytes, and **added or modified in the current stage** (preventing reuse of stale handoffs).

### 2. Machine-Parsed `docs/Roadmap.md` Syntax

The parser supports both English keywords (case-insensitive) and Chinese keywords, with either `:` or `：` colons:

| Element | Required Syntax / Examples | Parsing Rules & Gotchas |
| :--- | :--- | :--- |
| **Stage line** | `- [ ] **M1-S2** Description...` | Leading indentation allowed. **`<stage_id>` MUST be wrapped in `**...**`**, contain only ASCII letters, digits, `_`, `.`, `-` (`[A-Za-z0-9_.-]+` — no spaces or non-ASCII characters), and be unique across the file. |
| **Four checkbox states** | `- [ ]` / `- [x]` / `- [!]` / `- [-]` | `- [ ]` pending (first match from top runs next); `- [x]` / `- [X]` completed (skipped); `- [!]` blocked (**highest priority**: any match anywhere in the file halts with `blocked_existing` / exit code `2` until resolved manually); `- [-]` cancelled (skipped). |
| **Architecture link** | `Architecture: [architecture.md](architecture.md)`<br>`全局契约：[architecture.md](architecture.md)` | Placed in header metadata (also accepts `Architecture Doc:`). Relative to the directory of `Roadmap.md`; must resolve inside the repo. |
| **Default verify command** | ``Default Verify: `python -m unittest discover -s tests -v` ``<br>``默认验证命令：`pytest` `` | Placed in header metadata (also accepts `Default Verify Command:`). **Command MUST be wrapped in backticks (`` `...` ``)**. |
| **Inline spec link** | `Spec: [M1-S2](specs/M1-S2-config.md)`<br>`Spec：[M1-S2](specs/M1-S2-config.md)` | Placed on the stage line; relative to the directory of `Roadmap.md`. |
| **Inline verify command** | ``Verify: `python -m unittest tests.test_config -v` ``<br>``验收：`npm test -- config` `` | Placed on the stage line; **MUST be wrapped in backticks (`` `...` ``)**. Overrides header default and `.roadmap-runner.json`. |
| **Handoff link** | `Handoff: [M1-S1](handoff/M1-S1-init.md)` | Appended by the worker upon stage completion for human traceability (within a batch, the runner passes the just-committed handoff to the next stage; otherwise it picks the most recently modified `docs/handoff/*.md`). |
| **Control markers** | `[PLAN]` / `[CHECKPOINT]` | **Case-sensitive**, placed inline on the stage line. `[PLAN]` limits the stage to drafting/updating `docs/specs/`; `[CHECKPOINT]` commits the stage and halts with `checkpoint_paused` (exit code `0`) for human review. |

### 3. Example `docs/Roadmap.md`

```markdown
# Project Roadmap

- Architecture: [architecture.md](architecture.md)
- Default Verify: `python -m unittest discover -s tests -v`

## M1: Core Features

- [x] **M1-S1** Bootstrap core module & unit tests | Verify: `python -m unittest tests.test_core -v` | Handoff: [M1-S1](handoff/M1-S1-init.md)
- [ ] **M1-S2** Implement config loader & validation | Spec: [M1-S2](specs/M1-S2-config.md) | Verify: `python -m unittest tests.test_config -v`
- [ ] **M1-S3** [CHECKPOINT] Integration tests and human review pause
- [ ] **M2-P0** [PLAN] Draft M2 specs under `docs/specs/` based on real M1 code
```

> Always run `--dry-run` first on a newly onboarded repository to verify the parsed `stage_id`, `resolved_verify_cmd`, and assembled prompt before running live workers.

---

## Quick Start

### Prerequisites

- Python 3.10+
- `git` (with local `user.name` and `user.email` configured)
- `agy` CLI installed and authenticated (custom binary path supported via `--agy-bin`)

### 1. Dry Run (No `agy` invocation — inspect parsed stage & prompt)

```bash
# Bash / macOS / Linux
python3 scripts/run_roadmap.py \
  --repo /path/to/target-repo \
  --dry-run
```

```powershell
# PowerShell
python scripts/run_roadmap.py `
  --repo /path/to/target-repo `
  --dry-run
```

### 2. Advance Stages Automatically

```bash
# Create a feature branch in your target repo first, e.g. git checkout -b feat/roadmap-auto
python3 scripts/run_roadmap.py \
  --repo /path/to/target-repo \
  --max-stages 4 \
  --mode accept-edits \
  --report-json /tmp/roadmap-runner-report.json
```

### 3. Run the Self-Test Suite

```bash
python3 -m unittest discover -s tests -v
```

### 4. CLI Reference

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--repo` | `.` | Path to the target Git repository |
| `--config` | `.roadmap-runner.json` (optional) | Config file path (relative to target repo or absolute) |
| `--roadmap` | `docs/Roadmap.md` | Roadmap file path relative to target repo |
| `--max-stages` | `3` | Maximum stages to execute in one batch (hard limit `8`) |
| `--timeout` | `1200` | Per-stage timeout in seconds (also passed to `agy --print-timeout`) |
| `--model` | unset (CLI default) | Passed through to `agy --model` |
| `--effort` | unset | Passed through to `agy --effort` (`low` / `medium` / `high` / `xhigh` / `max`) |
| `--mode` | `accept-edits` | Passed through to `agy --mode` (`accept-edits` / `auto` / `plan`) |
| `--verify-cmd` | auto-resolved | Override independent verification command (`none` skips verification) |
| `--forbid-path` | empty (repeatable) | Additional relative path prefixes forbidden from modification (e.g. `deploy/`, `migrations/`) |
| `--allow-main` | `false` | Explicitly allow local commits on `main` / `master` |
| `--resume-dirty` | `false` | Allow resuming from a dirty worktree and inject a partial-work notice on attempt 1 |
| `--dangerously-skip-permissions` | `false` | Passed through to `agy` (use only in trusted sandboxes) |
| `--agy-bin` | `agy` | Custom `agy` executable path |
| `--report-json` | unset | Write structured execution report to a JSON file |
| `--dry-run` | `false` | Parse the next stage and print the assembled prompt without running `agy` |

---

## Project Configuration: `.roadmap-runner.json`

Place an optional `.roadmap-runner.json` in the target repository root. All fields are optional. Invalid JSON, unknown fields, invalid types/values, or a missing explicit `--config` path fail fast with exit code `1` (even under `--dry-run`).

```json
{
  "roadmap": "docs/Roadmap.md",
  "default_verify_cmd": "python -m unittest discover -s tests -v",
  "forbid_paths": ["deploy/", "migrations/"],
  "protected_branches": ["release"],
  "allow_branches": ["feat/*", "chore/*"],
  "max_stages": 4,
  "timeout": 900,
  "mode": "accept-edits",
  "model": "gemini-4-neon-high",
  "effort": "high"
}
```

- **Precedence**: Explicit CLI flags > `.roadmap-runner.json` > built-in defaults (`max_stages` in `1–8`, `timeout` positive integer; replace the example `model` value with a model ID available in your local `agy` CLI, or omit it to use the CLI default).
- **Verification command precedence**: `--verify-cmd` > inline stage `Verify` / `验收` > Roadmap header `Default Verify` / `默认验证命令` > config `default_verify_cmd`. Pass `--verify-cmd none` to skip.
- **Forbidden paths**: Union of `forbid_paths` and `--forbid-path`. Every entry must be a valid repo-relative path (no leading `/`, `..`, or drive prefixes). Built-in sensitive-file rules (`.env*` excluding `.env.example`/`.sample`/`.template`, private keys/certs, auth caches) are always enforced.
- **Branch policy**: `protected_branches` matches exact branch names (`--allow-main` only exempts built-in `main`/`master`). Non-empty `allow_branches` uses case-sensitive glob matching and cannot be bypassed by `--allow-main`.

---

## Usage Notes & Best Practices

### 1. Git Repository, Branches & `.gitignore`

- **Pass the repository root**: `--repo` must point to the Git repository top-level directory (not a subdirectory), and local `git user.name` / `user.email` must be configured for commits to succeed.
- **No detached HEAD & default main protection**: Detached `HEAD` is rejected. `main` and `master` are protected by default—create a feature branch first (e.g. `git checkout -b feat/roadmap-auto`).
- **Keep `.gitignore` accurate**: Gate 5 commits with `git add -A`. Ensure build outputs, virtual environments, caches, and local temp files are listed in `.gitignore` so they are neither committed nor flagged as sensitive files.
- **Workers may not commit or switch branches**: The runner records the starting branch and `HEAD` commit hash per stage; any worker attempt to run `git commit`, switch branches, or check off other pending stages is blocked before commit.
- **Local commits only**: The orchestrator never runs `git push`, `git rebase`, `git reset --hard`, or `git clean -fd`. Review `git log` and `git diff` manually before pushing or opening a PR.
- **Resuming interrupted runs**: Startup requires a clean worktree by default. If a previous run halted mid-stage, inspect `git status` / `git diff` and pass `--resume-dirty` to continue (the runner reconciles against `HEAD`'s `Roadmap.md` so prematurely checked stages are not skipped and verification baselines stay locked to `HEAD`).

### 2. Verification Command Safety, Baselines & Timeouts

- **Shell execution warning**: Gate 4 executes the resolved verification command via the system shell. **Never run blindly against untrusted third-party repositories**—always inspect `resolved_verify_cmd` with `--dry-run` first.
- **Anti-tamper baseline lock**: At startup, the runner locks pending stages' inline verification commands and the header default verify command so a worker cannot weaken `Roadmap.md` to bypass Gate 4.
- **Verify timeout cap**: Independent verification is capped at `min(--timeout, 600)` seconds (max 10 minutes). For slow full test suites, use targeted per-stage `Verify` commands and run the full suite at `[CHECKPOINT]` stages.
- **Skipping verification**: For `[PLAN]` doc-only stages or bootstrap stages without tests yet, pass `--verify-cmd none` (recorded as `skipped` in the report).

### 3. Permissions, Stage Sizing & Cost Control

- **Execution modes**: `--mode accept-edits` is the default. Switch to `--mode auto` only if trusted repository commands are blocked by tool prompts; reserve `--dangerously-skip-permissions` strictly for isolated sandboxes or disposable test repos.
- **Right-sized stages**: Aim for stages that complete in 5–15 minutes. Default stage timeout is `1200` seconds (20 minutes) with **0 retries on timeout** so oversized stages do not burn quota in loops.
- **Batch guardrails**: Default `--max-stages` is `3` (hard limit `8`). Place `[CHECKPOINT]` markers at milestone boundaries for human sign-off.

### 4. Interoperating with Personal Global Agent Rules

- **No global setup required**: Each worker automatically receives `ROADMAP_RUNNER_ACTIVE=1`, `PYTHONIOENCODING=utf-8`, `--disable-slash-commands`, and single-stage guardrails from `templates/stage_prompt.md`.
- **If you maintain personal global rules** (e.g. `AGENTS.md` / `GEMINI.md` instructing agents to auto-commit, trigger cross-agent reviews, or append end-of-turn checklists), add a **Worker Guard** rule so global habits do not conflict with the orchestrator:

```markdown
- **Roadmap Worker Guard**: When `ROADMAP_RUNNER_ACTIVE=1`, execute only the assigned single stage. Never invoke `roadmap-runner` or external orchestrators, never run `git commit` / `git push`, never delegate cross-agent reviews, and omit human end-of-turn reminders. On two-round failure or decisions requiring confirmation, return `status: "blocked"` with `blocker_reason`.
```

### 5. Exit Codes, Logs & Concurrency Locks

| Exit Code | `overall_status` | Meaning & Next Step |
| :--- | :--- | :--- |
| `0` | `all_done` / `dry_run` / `checkpoint_paused` / `max_stages_reached` | Clean completion or planned pause; inspect the summary or `--report-json`. |
| `2` | `blocked` / `blocked_existing` | Human intervention required (existing `- [!]` or worker-reported `blocked`). Resolve the blocker and clear `- [!]` before resuming. |
| `1` | `failed` | Preflight/config error, auth/quota/timeout failure, or gate rejection. Workspace changes are preserved; inspect the temp log and fix or resume with `--resume-dirty`. |

- **Raw logs**: Full per-attempt `agy` stdout/stderr and verification logs are written to `%TEMP%/roadmap-runner-logs/<repo-name>/` on Windows or `$TMPDIR` (`/tmp/roadmap-runner-logs/<repo-name>/`) on macOS/Linux—never inside the target repository.
- **Concurrency lock**: Stored at `<git-dir>/roadmap-runner.lock` (worktree-aware). Stale PID locks from crashed runs are reclaimed automatically.

---

## Installing as an Agent Skill

To use `roadmap-runner` directly as an Agent Skill, copy the 5 runtime files preserving their relative layout into your skills directory (e.g. `~/.agents/skills/roadmap-runner/`):

- `SKILL.md`
- `scripts/run_roadmap.py`
- `schemas/stage_result.schema.json`
- `templates/stage_prompt.md`
- `templates/handoff_template.md`

> Maintainers syncing to a separate `agent-skills` source repository can refer to [docs/维护与分发.md](docs/维护与分发.md) (Chinese).

---

## Repository Structure

| Path | Purpose |
| :--- | :--- |
| [scripts/run_roadmap.py](scripts/run_roadmap.py) | Zero-dependency Python orchestration engine |
| [schemas/stage_result.schema.json](schemas/stage_result.schema.json) | Strict JSON Schema enforced on every `agy` worker |
| [templates/stage_prompt.md](templates/stage_prompt.md) | Worker prompt template assembled by the engine |
| [templates/handoff_template.md](templates/handoff_template.md) | Standard stage handoff note template |
| [SKILL.md](SKILL.md) | Agent Skill definition & 3-step orchestration protocol |
| [tests/test_run_roadmap.py](tests/test_run_roadmap.py) | Deterministic unit tests & temporary Git repo failure drills |
| [docs/architecture.md](docs/architecture.md) | Architecture contract, `agy` CLI protocol & gate specifications |
| [docs/Roadmap.md](docs/Roadmap.md) | Project evolution roadmap |
| [scripts/sync_to_agent_skills.py](scripts/sync_to_agent_skills.py) | Optional maintainer script for whitelisted skill export |
| [LICENSE](LICENSE) | MIT License |

## License

Released under the [MIT License](LICENSE).
