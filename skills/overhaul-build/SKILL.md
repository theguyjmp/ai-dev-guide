---
name: overhaul-build
description: Start, run or resume the overhaul build of a rebuild planned by overhaul-plan. Use when the owner says to start, run or resume the overhaul build. The drive.py harness builds, blind-reviews and lands one function at a time until each is proven through its public entry; you only supervise, fix needs-plan rows and run the final proof-check.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# overhaul-build

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).
Its line is explained in `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

You are the manager: the main chat, or `claude -p` when headless; never a subagent. If another agent started you, stop and say so. You only supervise the harness and handle its exceptions. `drive.py` does every routine job.
It picks the ready functions, generates each brief and runs builders and blind reviewers as subprocesses. Each runs in its own worktree. It hands each PASS to `land.py`, which alone changes main. You write no product code, brief or review, read no diff, and launch no builder or reviewer.
Never hand-edit harness state (`.overhaul/`: state, briefs, reviews, logs).
Keep your context small: tails and single lines, no whole-file reads, no logs while drive.py runs. Never ask the owner to compact or open a fresh session. The owner is asked nothing routine. Only money, deleting outside the repo, publishing publicly or an account change needs a yes.

The plan is the spec, written by overhaul-plan. It is four contracts:

```
spec/FUNCTIONS.md     | id | phase | module | deps | entry | acceptance | status |
spec/ARCHITECTURE.md  modules, public APIs, allowed deps
tests/acceptance/     written at plan time, red until built
overhaul.toml         commands, limits, paths
```

Contracts: `skills/OVERHAUL-V2-DESIGN.md` in ai-dev-guide. Mechanics on demand: references/harness.md. Paths: `R` is the rebuild repo; `<skill>` this skill's folder; `<plan>` overhaul-plan's.

## Preflight
Every start or resume, in at most 15 tool calls; an interactive turn ends with drive.py running.
1. R is on main with nothing uncommitted outside `.overhaul/` (`git -C R status --porcelain`).
2. Every `overhaul.toml` tool is installed, and `claude --version` works.
3. The plan check prints PLAN OK; anything else is a plan defect, fixed as in Exit 3.
4. No `.overhaul/state.json` yet: do M0 once, then run; otherwise drive.py resumes from it.

```
py -3 -m pip install ruff pylint pytest
npm i -D eslint jscpd
rustup component add clippy
py -3 <plan>/scripts/plan_validate.py --repo R --run
```

drive.py never starts on a failing plan.

## M0: configure, build no machinery
The harness is the machinery. M0 adds no scheduler entry, bot, hook, guard, wait script, status file or home-grown lint. A missing check is a standard tool named in overhaul.toml.
1. overhaul.toml names the stack's standard tools (table below); name a skill script `{scripts}/<file>`, never a fixed folder.
2. `.gitignore` covers drive.py's scratch under `.overhaul/`, builder worktrees above all, so whole-tree checks skip it.
3. test, lint, dup, cycles and entry_lint each exit 0 on main.

Fix a configuration failure (a missing tool, a wrong path) in overhaul.toml. Fix a real finding now, by the tool's own fixer (`ruff check --fix`) or a plan fix. Never loosen a check or a limit to get green. Once plan_validate prints PLAN OK, commit it as `m0: configure`.

| Stack | Standard tools |
|---|---|
| Python | ruff, pylint duplicate-code, pytest |
| Rust | clippy, cargo test, a cycle check from `cargo metadata` |
| JS | eslint, jscpd, node --test |

Rust layout (acceptance per `{stem}`, unit tests, anchors): references/harness.md, M0 Rust.

## Run
The launcher is `supervise.py`; never start drive.py for a build by hand. Start it from a POSIX shell (Git Bash on Windows):

```
mkdir -p R/.overhaul; py -3 <skill>/scripts/supervise.py --repo R > R/.overhaul/supervise.out 2>&1; echo "supervise exit $?"; tail -n 5 R/.overhaul/supervise.log
```

supervise.py caps itself and every child at `[limits] proc_mem_gb`. It runs drive.py as its child, handles each exit and logs one line per step to `.overhaul/supervise.log`. It writes nothing outside `.overhaul/`.
One drive runs per repo: both take `.overhaul/drive.lock`, so a second start exits at once naming the running pid. While another drive runs, `--reset`, `--mark-proven` and `--repolish` are refused.
To stop a build, run `drive.py --repo R --stop`, which kills builders too; never start a second drive beside it. On the owner's stop, stop the command (TaskStop) and say so in one line; the next run resumes.

- Interactive: run it as one background command, then one long wait for its exit.
- Headless: run it directly, in the foreground, with `BASH_DEFAULT_TIMEOUT_MS` and `BASH_MAX_TIMEOUT_MS` above the run (14400000 is 4 hours).

Never poll or read its logs while it runs; a still-running notice gets no tool call. Asked for status meanwhile, copy the VERDICT line from `.overhaul/verdict.json`. Never run verdict.py by hand: it compares against its own last run. A foreground call is cut at 10 minutes otherwise.

While drive runs, the harness handles failures itself. `router.py` classes each failed attempt: a plan class goes to a plan-fix agent, a flake is held or uncharged. `feasibility.py` parks an unbuildable row before its first build.
supervise.py runs live re-plan rounds for needs-plan rows, critical path first. A plan fix is a scoped, live plan push: it resets only the rows it touches and stops no other row. verdict.py's `failures` line names any class over 30% of the last hour; fix that bottleneck, not each function.

| drive exit | What happens |
|---|---|
| 0 | every non-deferred row is proven: supervise.py runs the blind proof-check (below) and stops |
| 3 | rare: after any live round in flight finishes, one Exit-3 round (below), then drive.py again; at most `--max-rounds` (default 12) |
| 3 naming no function | supervise.py stops with drive's line; fix it, then start supervise.py again |
| other | drive.py once more; the same failure twice stops with its error line, a harness defect: report it, never do its work by hand |

| drive's line | Fix |
|---|---|
| `main red in plan stubs` | make the stubs pass in a plan commit |
| `systemic <reason>` | fix the shared cause (brief, gate or plan), not each function |
| `main red` | fix main in a plan commit |

| supervise exit | Meaning |
|---|---|
| 0 | every function proven and REAL; report |
| 4 | the proof-check found some not REAL (Exit 0) |
| 3 | rounds used up; the needs-plan ids are the deciding item |
| 1 | the last line of supervise.log is the error |

## Polish and gates (inside drive.py)
drive.py by itself runs review, polish, phase audits, parallel lands, remote builders, stacked starts and periodic gates. It also enforces the disk and memory limits. references/harness.md lists each mechanism and its `[harness]`, `[limits]` and `[gates.periodic]` keys. You need only this:
Each function gets one blind review against the fixed checklist (references/checklist.md). A verifier must reproduce each blocking NO; an unreproduced NO never blocks. Reviews run in parallel, beside the builds.
With `stacked_starts = "stubs"` every row builds at once against its dependencies' plan stubs, and `phase_barrier = true` is refused with it. Reviewed rows land in batches: one candidate, one gate, `land_batch` rows at most. A row stacked on a stub proves only after its dependencies are proven (`held` until then). The wall is set by the hosts and compile lanes, not by the dependency order (references/harness.md, `T(N)`).
Otherwise the phase barrier holds: no phase N+1 function starts while a phase <=N one is unproven. A finished phase gets its polish and arch audit before the next starts.
Once every function is proven, polish runs the checklist plus a dedup role over the whole tree. Polish makes at most 2 fix rounds; a round that raises the verified count is reverted.
VERDICT GOOD needs every function proven, the gates green and 0 verified P0 or P1. When probes ran, each module must also be at its mutation floor. Nits and the open-audit trend never gate. A red periodic gate bisects to its culprit land. An unavailable gate or a `gate_config` line is an owner item.
On `process memory cap N GB hit`, shrink the fixture; never raise the cap. Disk under `min_free_gb` stops new builds (`disk_low`).
A restart keeps work: builders run detached and the next drive re-adopts them. Under supervise a skill install restarts drive by itself (scripts/codewatch.py), and a land under the old drive exits NOT_NOW, uncharged. For a config fix, run `--stop --keep-builders`, then start supervise again.

## Exit 3: needs-plan functions
drive.py exits 3 only when nothing is READY and some function is needs-plan; other rows keep building and landing through every plan fix. A function is needs-plan when its retries are used up, its brief is over budget or it cannot land.
supervise.py runs the round: each needs-plan function (up to `[harness] plan_fix_parallel` at once) gets a `claude -p --model opus` plan-fix agent. The agent's brief is `templates/plan-fix-brief.md`; its branch is `plan/fix-<id>`.
One integrator merges the branches; supervise.py checks PLAN OK, fast-forwards main and resets each fixed id. Each agent reads only the function's row, its review reason (`.overhaul/reviews/<id>.txt`) and its last events (`grep <id> .overhaul/log.jsonl | tail -n 3`).
It never reads the diff. It makes one plan fix by overhaul-plan's rules:
1. Split it, when the brief was over budget, the work spans modules or the router classed it oversized.
2. Fix its acceptance when the test cannot go red before and green after through the public entry.
3. Fix the plan, when ARCHITECTURE.md blocks it (a missing dep, a cycle, a public API the function cannot reach).

An oversized function counts as fixed only as a split (router.split_ok checks it). Each new row has one module, one entry and its own acceptance test that fails now. Each row is one function or one verb behaviour in at most 3 files; plan_validate.py checks it.
Its ARCHITECTURE bullet carries a work packet (overhaul-plan Step 4). Deps keep the phase order. Acceptance needs fixing when the test already passes on main, reaches an internal, or is flaky. Change nothing else: no other function's row or test, no re-cut of modules or phases.
Raise no limit, loosen no check, and edit no harness state. A fix resets only the rows it touches (`stack.check` scopes the reset). Then plan_validate must print PLAN OK; commit `plan: <id> split|acceptance|architecture: <why>`. A function at needs-plan again after two plan fixes: stop and report it as the deciding item. A third `--reset` is refused.
Commit every plan fix: drive.py refuses to start on uncommitted tracked changes.

State changes go only through drive.py's own commands, never by editing `.overhaul/state.json`; each exits at once:

```
py -3 <skill>/scripts/drive.py --repo R --reset <id>
py -3 <skill>/scripts/drive.py --repo R --mark-proven <id> --evidence <file>
```

`--reset` returns the function to planned with attempts 0, a fresh start after your plan fix. `--mark-proven` marks the function proven, only when main already satisfies it. `--evidence <file>` is the non-empty blind review that backs it; the proof-check must still find it REAL.

## Exit 0: blind proof-check
supervise.py launches one Opus agent (`claude -p --model opus`) whose whole prompt is `Read and do <skill>/references/proof-check.md for repo R.`. A manager without supervise.py uses the Agent tool, in the background.
It reads only the plan and the code on main, never `.overhaul/`, a review or this chat. It writes `.overhaul/proof-check.txt`; read its line 1 and its non-REAL lines only. UNCHECKED functions get one more pass with the prompt ending `, only <ids>.` (supervise.py does it).
A PARTIAL or STAND-IN function goes back through Exit 3 option 2. Its acceptance is rewritten to drive the real entry and to fail on the current code. Its row returns to planned, plan_validate prints PLAN OK, and drive.py runs again.
The build is finished when the proof-check finds every function REAL; report then, and launch nothing more.

## Reporting
Four lines at most, at each drive.py exit and at the finish:
1. The VERDICT line, copied from verdict.py's output (`.overhaul/verdict.json`), never composed.
2. At the finish, the PROOF line; otherwise what runs now and since when.
3. The one item that decides what happens next, only if there is one.
4. The dashboard: its Artifact link (same URL each exit), or `R/dash/index.html`.

Times come from `date` just before writing, in the owner's local time with its zone; durations from `.overhaul/log.jsonl`. Never estimate a time, a count or a rate.

## Rules
Acceptance entries: a CLI runs by subprocess, HTTP through a started server, UI through the page.
- Only drive.py launches builders and reviewers, one function per builder, in worktree `.overhaul/wt/<id>` [by drive.py].
- supervise.py launches only the plan-fix agents, the integrator and the proof-check [by supervise.py].
- Only land.py changes main's code, one branch at a time under a lock, fast-forward only [by land.py].
- The manager commits only plan data and configuration, each after PLAN OK [by plan_validate.py; drive.py's guard hook].
- The capability index (`spec/index/<module>.md`, `spec/INDEX.md`) is generated, never hand-edited [by index_api.py].
- A function matching an indexed one is sent back as `reuse <path::name>` and refused at land [by land.py; drive.py].
- The whole-tree checks (test, lint, dup, cycles, entry_lint) are green on main, before every fast-forward [by land.py; verdict.py].
- Acceptance uses public entries only (CLI, HTTP, UI), with no mocks, fakes or internal imports [by entry_lint].
- Acceptance is red on main before the merge, green after, and stays green once proven [by land.py].
- Module dependencies have no cycles [by check_cycles, in plan_validate.py and in every landing].
- A brief stays under brief_max_tokens; one over it is a plan problem, never trimmed by hand [by drive.py].
- A retry continues the failed attempt: its brief starts with the last failure; fn/<id> keeps commits [by drive.py].
- Retries stop at retries_per_function, then the function is needs-plan; an idle cycle exits, never spins [by drive.py].
- Functions of one module never build at once; a merge conflict gets a conflict-fix, not an attempt [by drive.py].
- Builders run on builder_model (default opus), reviewers on review_model (default sonnet); events name the model [by drive.py].
- Workers start lean (no user CLAUDE.md, memory, skills or MCP); project rules arrive only in the brief [by worker.py].
- A worker silent for worker_idle_min is killed and logged as a `timeout` naming its last tool [by drive.py (stream-json)].
- Builders stay in allowed paths and never edit tests/acceptance, fake behaviour or special-case a test [by write_guard.py; blind review].
- Main moves only through `plan_land.py --ff`, after `plan_land.py --repo R --branch B` is green [by plan_land.py; supervise.py].
- The watchdog checks invariants every 5 min and writes unfixable problems to `.overhaul/ALERT.txt` for the manager [by watchdog.py].
- A function counts only when land.py proved it on main and the proof-check finds it REAL [by land.py].
- The dashboard is dash.py's output, never hand-made or edited [by dash.py (run by drive.py every cycle)].
- A check failing on clean main is never an attempt: builds hold, main gets one fix [by drive.py, mainred.py].

Repeated failures of one reason are systemic (verdict.py).

## Scaling
Big projects: more parallel builders, hosts and compile lanes keep every contract and shorten the wall; the one limit that stays is compile lanes per host. The model `T(N)` is in `.overhaul/verdict.json` (`wall`), per host count; how, in references/harness.md, Scaling.
