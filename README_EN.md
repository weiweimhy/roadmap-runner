# Antigravity Roadmap Runner (`roadmap-runner`)

[中文](README.md) | **English** · License: [MIT](LICENSE)

A zero-dependency autonomous roadmap orchestrator for **Antigravity CLI (`agy`)**, built on three core principles: **state on disk + a fresh stateless `agy` worker per stage + external deterministic Python gates & local-only Git commits**.

- **Zero third-party dependencies**: Pure Python 3.10+ standard library, `git`, and `agy` CLI.
- **Safety-first by design**: Five deterministic pre-commit gates, sensitive-file & forbidden-path guards, branch protection/allowlists, concurrency locks, and hard-coded prohibition on `git push` / `rebase` / `reset --hard` / `clean -fd`.
- **Dual-form layout**: Full engineering repo with 45 deterministic unit/failure-drill tests; exports cleanly as a self-contained 5-file Agent Skill.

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

## Target Repository Convention

A lightweight three-layer documentation layout works best (small repositories can omit `architecture.md` and `specs/` and keep only `docs/Roadmap.md`):

```text
target-repo/
├── docs/
│   ├── Roadmap.md              # Single source of truth parsed by the runner
│   ├── architecture.md         # Optional: global architecture contract & invariants
│   ├── specs/                  # Optional: per-stage specs (loaded only when linked)
│   └── handoff/                # Per-stage handoff notes written by each worker
└── .roadmap-runner.json        # Optional: repo-level defaults & branch policies
```

### Example `docs/Roadmap.md`

Both English keywords (`Architecture:`, `Default Verify:`, `Spec:`, `Verify:`, case-insensitive) and Chinese keywords (`全局契约：`, `默认验证命令：`, `Spec：`, `验收：`) are supported out of the box:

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

- **Four checkbox states**: `- [ ]` pending (first match runs next), `- [x]` completed, `- [!]` blocked (immediately halts with `blocked_existing` until manually resolved), `- [-]` cancelled (skipped).
- **Special markers**: `[PLAN]` restricts the stage to writing/updating spec docs; `[CHECKPOINT]` commits the stage and pauses with `checkpoint_paused` for human review.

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

- **Precedence**: Explicit CLI flags > `.roadmap-runner.json` > built-in defaults (`max_stages` in `1–8`, `timeout` positive integer).
- **Verification command precedence**: `--verify-cmd` > inline stage `Verify` / `验收` > Roadmap header `Default Verify` / `默认验证命令` > config `default_verify_cmd`. Pass `--verify-cmd none` to skip.
- **Forbidden paths**: Union of `forbid_paths` and `--forbid-path`; built-in sensitive-file rules (`.env*` excluding `.env.example`/`.sample`/`.template`, private keys/certs, auth caches) are always enforced.
- **Branch policy**: `protected_branches` matches exact branch names (`--allow-main` only exempts built-in `main`/`master`). Non-empty `allow_branches` uses case-sensitive glob matching and cannot be bypassed by `--allow-main`.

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
