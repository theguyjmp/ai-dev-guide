---
name: fleet-train
description: Run many short-lived builder agents (local or cloud) on a planned rebuild's spec/FUNCTIONS.md rows and land their work through the merge-first landing cycle (writers push to the trunk and main after their affected checks; a sharded verifier runs the full suite behind and moves `verified`, from which releases come). Use when the owner says "fleet-train", "start the train", "run the builders", or wants rows built fast.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# fleet-train

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`); details: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

Replaces drive.py/supervise.py for the build phase. The builder OWNS its row (implements missing deps): no needs-plan
exit.

**Landing is the cycle in CYCLE.md, its one owner** (merge first, verify behind, release only from `verified`). The
verifier is the one mover of `main` and `verified`; no other process advances either.

## Parts
| Part | What it does |
|---|---|
| `scripts/harness.py` (no LLM) | `claim --slot N --wait S` hands out the highest-impact buildable row (in `stubs` mode, every row whose called items are stubs); `release`, `status`, `frontier`; `self-review --slot N` runs the duplicate reviewer; `review-prompt --dir D --base B` prints its prompt for a reviewer the harness does not start (a cloud session's fresh subagent) |
| `scripts/trunk.py`, `gate_sha.py`, `push.sh`, `verify_loop.sh`, `task_loader.py`, `keepalive.py`, `batch.py` | the cycle |
| `scripts/finish.py` | a lane's local check (FINISH_NO_SUBMIT=1) |
| `workflows/builders.js` | N worker loops, each spawning a FRESH builder per row, which owns only that row's items (args: {slots, max, idle, home, slot_list, push}; `push` is the project's push command with `{slot}` and `{row}`) |
| `workflows/cleanup.js` | one agent per disjoint module group (`args.groups`), each landed through the push command |
| `scripts/remote.py --slot 100` | a second PC |
| `scripts/cloud.py` + `cloud/` | the cloud fleet |
| `scripts/dash.py` | a static dashboard page from state/events.jsonl |

## Gate rules (the verifier's full gate and the writer floor)
- The gate's scope and owner are in CYCLE.md "Invariant and refs" and "What ships"; it needs the stack's `require_env`.
- Merge drivers are registered by `ensure_merge_drivers`; another clone runs the `git config` line below once.
  ```
  git config merge.keyed.driver "py -3 <scripts>/keyed_merge.py %O %A %B %L %P"
  ```

| Driver | Attribute | Merges |
|---|---|---|
| `keyed_merge.py` | `merge=keyed` | spec rows, bullets and Cargo `[[test]]` entries, unit by unit |
| `lineset_merge.py` | `merge=lineset` | line-set .txt files as sets; counted `<key> <count>` entries three-way by count |

- Shrink-only lists (`path count` lines in tracked .txt files) use one assert helper (real <= listed, never `==`).

Each test named `*only_shrink*` prints its tightened list between `--- tightened <path> ---` and `--- end tightened ---`.
Tightening: CYCLE.md "Fix by problem class, never by instance".

- One known-red rule (`known_red_tests()`, `quarantine.py`) judges a red as CYCLE.md "Verifier: one round" step 4 says.

| Case | Rule |
|---|---|
| Quarantine cap | at most 3 tests (`quarantine.CAP`); one more red at the base stops for a human fix (`MainBroken`) |
| A failing test whose file the base lacks | the push's own (`quarantine.on_main`), never quarantined |
| A failed test | reruns alone before blame; stale fixture locks are cleared and rerun once |
| Cargo output | one parser (`scripts/cargo_failures.py`) reads every format |
| Perf-budget failure | goes to state/perf-debt.jsonl |
| No verdict (a down or late native job, a short census, a build refusing a target, a gate log matching `env_fail_re`) | never a pass or a fail (enforced: `gate()`, `unit_flaky`, `run_one_alone`, `known_red_tests()`, `gate_sha.verdict`, `blame_entries`, `desk.job`) |

- Quality is never switched off once main passes it; every claim carries `must_also_before_commit`.

| Check | Detail |
|---|---|
| `must_also_before_commit` | index search first; dup_blocks, dup_literals, shape_check, check_cycles, strict lint |
| Gate: owner guard | the allowlist stays EMPTY |
| Gate: size gate | `owner_copies`, `oversized_files`; HARNESS_FILE_LINES 500, tests 600 |
| Duplicate review (`batch_review`) | rejects a copy of an owner under any name |
| `scripts/pre-push.hook` | refuses a push to main that fails them |

- At most 3 kernel rows and 6 rows per module are in flight, no two with overlapping items (files, when the plan has no item index).

| Row selection | Detail |
|---|---|
| Rows unblocking 8+ others | skip the module cap |
| Priority rows (state/priority.json) | go first |
| Module cap and item-overlap filter | count only rows being built (claims); overlap is `index_api.items_overlap` |
| A row whose deps are pushed but not yet verified | starts from the trunk's head; with `stacked_starts = "stubs"` it starts at once while its called items are stubs, with no phase barrier (a `CONTRADICTS` release: CYCLE.md "Claiming") |

- Every long-running loop survives exceptions, re-execs when its source changes, still parses and reads events tolerantly (`read_events`).

Freeze a working harness: one tested change at a time, a dated backup, revert if the rate drops.

- Writers scale to the session limit and the verifier never blocks them (verdicts: CYCLE.md "Verifier: one round").

Watch send-backs, reverts and holds, not a queue.

## One harness for every project
- Every project runs `scripts/harness.py` from this skill (or a synced copy), never a fork; fix it here first.
- Stack steps come from one profile in `STACKS`; a `[profile]` table in `<HARNESS_HOME>/harness.toml` overrides any key.

| Setting | Meaning |
|---|---|
| `HARNESS_STACK=rust` (default) or `node` | picks the profile; `stack = "node"` in `<HARNESS_HOME>/harness.toml` does the same |
| `regen = ["<shell command>", ...]` | runs each command in the gate tree before the gate and commits the changes; a non-zero exit or a 600 s timeout logs `regen_error` and fails the quality stage |
| Node profile | sets NODE_PATH to the repo's node_modules (worktrees have none); quality scripts example: `qa = ["dup_literals.py", "check_cycles.py"]` |

- The node profile starts with its quality scripts off (`qa = []`); turn them on once main passes them.
- A spec row's acceptance column lists its test ids (`;`-separated), its files column the files it owns (for blame).

| Stack | Test id |
|---|---|
| rust | `tests/acceptance/<stem>.rs::<test_fn>` |
| node | `<test file>::<test name>` |

## Clean code and brevity
- `scripts/rules_gate.py` runs in the quality stage, writer floor, pre-push and cloud sessions.

| Rules gate | Detail |
|---|---|
| Catches | swallowed errors, expect/panic, silenced lints, forbidden type names, spec text over `[text]` caps, new plan problems |
| Plan checks | `check_stubs` on the rows a diff reaches; every other plan check is left to the gate; a test fails on a check in neither list |
| Debt | no file may pass its count in state/rules-debt.json, which only shrinks |
| New project | `rules_gate.py init` once |
| Languages | `rules_langs.py`: a new language is one more `Lang` in `LANGS` |

- `scripts/brevity_check.py` sets size and rule limits on what agents read and write; limits only tighten.

| Brevity | Detail |
|---|---|
| Limits | `brevity_budget.json`; CYCLE.md "Size and rule limits": the write hook, the push step in `finish.py`, the scan |
| `harness.py note "<text>"` | appends one line to notes/log/YYYY-MM.md; briefs end with it |
| A proven row | its bullet and its spec/packets line are deleted when `verified` holds it |
| state/held-rows.txt | ids there are never handed out |

## Lanes (local writers)
- A lane lands through the one push script, never a copy (CYCLE.md "Writer: the affected checks, then push").

`finish.py` is the shared local check the push script runs, cheapest first.
A step changes in the shared script for every lane.

| Step | `finish.py` check |
|---|---|
| 1 | clean tree |
| 2 | merge-tree against a fresh origin/main |
| 3 | self-review twice |
| 4 | static checks |
| 5 | path and source-scan pins of what it changes |
| 6 | unit and strict lint on the touched packages |

- Every lane build holds one machine-wide build slot (`cargo_slots.py`, FLEET_CARGO_CAP); lane scopes are exclusive by crate or package.

A gate sharing the machine runs above the lanes (`priority_keeper.ps1`).

- A machine resource cap covers every descendant process of the fleet, walked by parent PID, not only processes matched by name.

- Briefs say: never `git stash`; every wait is one foreground until-loop; lock and timing tests inject the clock.
- Agents never edit in a shared checkout; each clones or adds its own worktree (commits left in shared clones were lost).

Briefs also say temp dirs come from one test-kit helper (a new empty dir, never named by pid).

## Cloud fleet
- Never run local builders on a gate machine; cloud routines run the writers (prompt: "read and do tools/cloud/BUILDER.md").

Scale with routines on staggered minutes, never by firing runs by hand.
`cloud.py assign --n N` claims frontier rows under slots 1000+ and publishes `assign/<row>.json` on branch `harness-cloud`.
Sessions claim, hand off and resume as CYCLE.md "Cloud writers" says.

- `collect` (every 5 min) expires claims silent for HARNESS_CLOUD_TTL (2 h); never stop it while sessions work.

It also tops assignments up to HARNESS_CLOUD_TARGET (40).

- Agent count is capped by the frontier and the verifier's throughput, not slots; run planners to grow the frontier.

| Kind | Detail |
|---|---|
| Planners | `PLANNER.md`; add a plan Lane to `cloud.LANES` (the shipped one lists only fix) |
| Fixers | `FIXER.md` |
| Planners and fixers | claim with `claim_task.sh <kind>` |
| Rebaser | `REBASER.md`, retired with the train: a conflicting push goes back to its writer |

- If sessions cannot reach the real repo, hand rows out on a private mirror carrying the real tree.

Move each finished branch over as a patch (`git diff base..branch` applied with `git apply --cached --3way`).
Then push it as any writer does.
The wrapper is not in cloud.py and stays thin: it only moves branches.

- Setup: copy `cloud/` to `<repo>/tools/cloud/`, fill setup.sh's "extra system deps" hook and probe one session (setup prints SETUP OK).

Then step 20 -> 50 -> 100 sessions while reverts and send-backs stay rare.

## Manager loop
- A 15-minute heartbeat (CronCreate, set on every manager start) runs `py -3 scripts/fleet_beat.py` and prints `FIRE n`.

Only the manager chat can start cloud sessions.
`fleet_beat` compares rows waiting with sessions running.
These are fixed in that same beat, never watched: `verified` not moving, a hold, an unavailable review.
A worker idle while work waits is fixed the same way.

- The project keeps `notes/MANAGER-PLAN.md`: the owner's goal, the open items in order and the land queue.

Every beat reads it first and moves the top open item one step, recorded there with the clock time.

- The heartbeat is a health check, not a liveness check; every alarm has a handler in `scripts/alarm_handlers.py`.
- Background collectors alarm on their own stale output and on stale `index.lock` files; a silent failure is a beat check.

| Alarm rule | Detail |
|---|---|
| `scripts/alarm_dispatch.py` | runs the handlers every 10 min: an idempotent auto-fix, or one headless `claude -p` per alarm from `scripts/alarm_briefs/` (at most 2 at once) |
| 2 failed attempts | ESCALATE, which the manager fixes |
| A failure mode found by hand | gets a new check in fleet_beat.py |
| TRAIN-* alarms | belong to the retired train |
| state/health.json alarms | show only while `ts` is under 20 min old |
| 3 h with nothing reaching `verified` while pushes wait | RED |

- Blocked supply is split by class across manager agents (CYCLE.md "Hourly batches").
- The owner's card (devping) is one message edited in place with owner-important events only.

`fleet_beat` sends ESCALATE items through it when HARNESS_PROJECT is set.

- Restart or stop a process only by request file between approval runs (specified: CYCLE.md "Operations").

| Operating rule | Detail |
|---|---|
| Webhooks | NEVER attach a GitHub push webhook to a builder routine |
| Pause flag (state/dispatch-off, ...) | names its reason and is lifted when it ends; list the ones present on every start |
| Headless `claude -p` runs | use the account the cloud is bound to |
| Unit runs | the gate caps test threads (4); the writer floor reads the same host baseline as the verifier |
| `index.lock` older than 10 min | workers and the verifier remove it when no git runs in that repo (specified) |
| A new config field | expand then contract: the reader first (missing field = today's behaviour), then the data, then its user; older shas stay readable |
| A document's random id | never enters its content hash |

## Run
Needs: Python 3.10+, git 2.38+, the stack's toolchain and a planned repo (spec/FUNCTIONS.md, spec/ARCHITECTURE.md).
Requires: the overhaul-build skill installed beside this one (its scripts are the quality scripts); scripts/ import its `fntable.py`, `plan_validate.py`, `helper_copies.py`, `index_api.py`, `rust_src.py`, `fmt_check.py`, `drive.py`, `drivelock.py`, `memcap.py`, `worker.py`, `codewatch.py` and `skill_lint.py` (the pin and the desk kit), `stack.py` (the one dep-state owner), and its tests `testcheck.py`.
S = this skill's `scripts` folder.
Rename an old overhaul guard hook (`.git/hooks/reference-transaction` -> `*.disabled`).
Keep 80 GB+ free (slots 5-9 GB each, a gate about 30 GB) and prune acceptance tests' temp dirs.

1. Set HARNESS_REPO (the landing clone), HARNESS_HOME, HARNESS_WT (worktrees, on a fast drive) and HARNESS_STACK.
2. `py -3 $S/rules_gate.py init` on main once, then `py -3 $S/harness.py frontier` must show rows.
3. Set up the minimum cycle (CYCLE.md "The minimum cycle, step by step"); run the checks below before any writer.
   ```
   py -3 -m py_compile $S/*.py
   for f in $S/tests/test_*.py; do py -3 "$f" || echo "FAIL $f"; done
   ```
4. Writers: workflows/builders.js (`bash <S>/push.sh {slot} {row}`) or the cloud fleet; a plan fix is `PUSH_KIND=plan bash <S>/push.sh ...`; audit findings become class packets that pass `task_loader.py --check`.
5. Optional, once measured as the bottleneck: a native box (notes below), sharding and the shared build cache.
6. Measure as CYCLE.md "Measure before claiming speed" says.

Native box (step 5): HARNESS_REMOTE_HOST/ROOT/ENV or a `[desk]` table in harness.toml.
Seed `repo.git` with a bundle of main, set `refs/desk/base`, and run OS-only tests there.
