---
name: fleet-train
description: Run many short-lived builder agents (local or cloud) on a planned rebuild's spec/FUNCTIONS.md rows and land their work through the merge-first landing cycle (writers push to the trunk and main after their affected checks; a sharded verifier runs the full suite behind and moves `verified`, from which releases come). Use when the owner says "fleet-train", "start the train", "run the builders", or wants rows built fast.
---
> **RULE ZERO (the most important rule, ever):** the work must be valuable, well made, clean code that can be built
> out and extended. A very solid foundation beats functionality depth: missing depth is acceptable, a weak foundation
> is not. One owner per capability, typed data models, stable ids, clear extension seams, no second copy of anything;
> never trade code quality, tests or gates for speed or feature count. Every brief this skill writes for an agent
> quotes this rule at its top.

# fleet-train

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`). It compares the installed skills with the ai-dev-guide repo, updates them when the repo is newer and prints one line. If it says UPDATED, re-read this SKILL.md before going on. If it fails or you are offline, carry on.

Replaces drive.py/supervise.py for the build phase. The builder OWNS its row (implements missing deps): no needs-plan
exit.

**Landing is the cycle in CYCLE.md, its one owner** (merge first, verify behind, release only from `verified`). The
batch land train is retired: create `state/train.off` in every project.

## Parts
- `scripts/harness.py` (no LLM): `claim --slot N --wait S` hands out the highest-impact buildable row; `release`,
  `status`, `frontier`; `self-review --slot N` runs the duplicate reviewer; `review-prompt --dir D --base B` prints
  its prompt for a reviewer the harness does not start (a cloud session's fresh subagent).
- `scripts/trunk.py`, `gate_sha.py`, `push.sh`, `verify_loop.sh`, `task_loader.py`, `keepalive.py`, `batch.py`: the
  cycle. `scripts/finish.py`: a lane's local check (FINISH_NO_SUBMIT=1).
- `workflows/builders.js`: N worker loops, each spawning a FRESH builder per row (args: {slots, max, idle, home,
  slot_list, push}; `push` is the project's push command with `{slot}` and `{row}`); `workflows/cleanup.js`: one
  agent per disjoint module group (`args.groups`), each landed through the push command.
- `scripts/remote.py --slot 100`: a second PC. `scripts/cloud.py` + `cloud/`: the cloud fleet. `scripts/dash.py`: a
  static dashboard page from state/events.jsonl.

## Gate rules (the verifier's full gate and the writer floor)
- The gate's scope and its one owning function: CYCLE.md "Invariant and refs" and "What ships". No gate without the
  stack's required env (`[profile] require_env`; rust on Windows: ProgramFiles(x86)).
- Merge drivers `keyed_merge.py` (`merge=keyed`: spec rows, bullets and Cargo `[[test]]` entries merge unit by unit) and
  `lineset_merge.py` (`merge=lineset`: line-set .txt files merge as sets, counted `<key> <count>` entries three-way by
  count), registered by `ensure_merge_drivers`; another clone runs
  `git config merge.keyed.driver "py -3 <scripts>/keyed_merge.py %O %A %B %L %P"` once.
- Shrink-only lists (`path count` lines in tracked .txt files) use one assert helper (real <= listed, never `==`); each
  test named `*only_shrink*` prints its tightened list between `--- tightened <path> ---` and `--- end tightened ---`
  (tightening: CYCLE.md "Fix by problem class, never by instance").
- One known-red rule (`known_red_tests()`, `quarantine.py`) judges a red as CYCLE.md "Verifier: one round" step 4
  says. At most 3 tests stay quarantined (`quarantine.CAP`): one more red at the base stops for a human fix
  (`MainBroken`). A failing test whose file the base lacks is the push's own (`quarantine.on_main`), never
  quarantined. A failed test reruns alone before blame; stale fixture locks are cleared and rerun once; one parser
  (`scripts/cargo_failures.py`) reads every cargo format; perf-budget failures go to state/perf-debt.jsonl. No verdict
  (a down or late native job, a short census, a build refusing a target, a gate log matching the stack's
  `env_fail_re`) is never a pass or a fail. Enforced in `gate()`, `unit_flaky`, `run_one_alone`, `known_red_tests()`,
  `gate_sha.verdict`, `blame_entries` and `desk.job`.
- Quality is never switched off once main passes it: every claim carries `must_also_before_commit` (index search first;
  dup_blocks, dup_literals, shape_check, check_cycles, strict lint); the gate adds the owner guard (allowlist stays
  EMPTY) and the size gate (`owner_copies`, `oversized_files`; HARNESS_FILE_LINES 500, tests 600); the duplicate review
  (`batch_review`) rejects a copy of an owner under any name; `scripts/pre-push.hook` refuses a push to main that fails
  them.
- At most 3 kernel rows and 6 rows per module in flight, no two with overlapping files; rows unblocking 8+ others
  skip the module cap; priority rows (state/priority.json) go first. Only rows being built (claims) count against the
  module cap and the file-overlap filter. A row whose deps are pushed but not yet verified starts from the trunk's
  head.
- Every long-running loop survives exceptions, re-execs when its source changes and still parses, and reads events
  tolerantly (`read_events`). Freeze a working harness: one tested change at a time, a dated backup, revert if the rate
  drops.
- Writers scale to the session limit; the verifier never blocks them (its verdicts: CYCLE.md "Verifier: one round");
  watch send-backs, reverts and holds, not a queue.

## One harness for every project
- Every project runs `scripts/harness.py` from this skill (or a synced copy), never a fork; fix it here first.
- Stack steps come from one profile in `STACKS` (`HARNESS_STACK=rust`, the default, or `node`, or `stack = "node"` in
  `<HARNESS_HOME>/harness.toml`); a `[profile]` table there overrides any key. `regen = ["<shell command>", ...]`
  there runs each command in the gate tree before the gate and commits the changes; a non-zero exit or a 600 s
  timeout logs `regen_error` and fails the quality stage.
- The node profile sets NODE_PATH to the repo's node_modules (worktrees have none) and starts with its quality scripts
  off (`qa = []`): turn them on (`qa = ["dup_literals.py", "check_cycles.py"]`, ...) once main passes them.
- A spec row's acceptance column lists its test ids (`;`-separated: rust `tests/acceptance/<stem>.rs::<test_fn>`, node
  `<test file>::<test name>`), its files column the files it owns (for blame).

## Clean code and brevity
- `scripts/rules_gate.py` (quality stage, writer floor, pre-push, cloud sessions): swallowed errors, expect/panic,
  silenced lints, forbidden type names, spec text over `[text]` caps, new plan problems (`check_stubs` on the rows a
  diff reaches, every other plan check left to the gate; a test fails on a check in neither list). No file may pass
  its count in state/rules-debt.json, which only shrinks. New project: `rules_gate.py init` once. Languages:
  `rules_langs.py` (a new language is one more `Lang` in `LANGS`).
- `scripts/brevity_check.py`: size and rule limits on what agents read and write (`brevity_budget.json`; CYCLE.md "Size
  and rule limits": the write hook, the push step in `finish.py`, the scan; limits only tighten).
  `harness.py note "<text>"` appends one line to notes/log/YYYY-MM.md; briefs end with it. A proven row's bullet and
  its spec/packets line are deleted when `verified` holds it. Ids in state/held-rows.txt are never handed out.

## Lanes (local writers)
- A lane lands through the one push script (CYCLE.md "Writer: the affected checks, then push"), never a copy of it.
  `finish.py` is the shared local check it runs, cheapest first: clean tree, merge-tree against a fresh origin/main,
  self-review twice, static checks, path and source-scan pins of what it changes, unit and strict lint on the touched
  packages. A step changes in the shared script for every lane.
- Every lane build holds one machine-wide build slot (`cargo_slots.py`, FLEET_CARGO_CAP); a gate sharing the machine
  runs above them (`priority_keeper.ps1`). Lane scopes are exclusive by crate or package.
- Briefs say: never `git stash`; every wait is one foreground until-loop; temp dirs come from one test-kit helper
  (a new empty dir, never named by pid); lock and timing tests inject the clock.

## Cloud fleet
- Never run local builders on a gate machine. Cloud routines (a scheduled prompt "read and do tools/cloud/BUILDER.md")
  run the writers; scale with routines on staggered minutes, never by firing runs by hand. `cloud.py assign --n N`
  claims frontier rows under slots 1000+ and publishes `assign/<row>.json` on branch `harness-cloud`; sessions claim,
  hand off and resume as CYCLE.md "Cloud writers" says.
- `collect` (every 5 min) expires claims silent for HARNESS_CLOUD_TTL (2 h) and tops assignments up to
  HARNESS_CLOUD_TARGET (40); never stop it while sessions work.
- The real caps on agent count are the frontier and what the verifier verifies, not slots; run planners to grow the
  frontier. Planners (`PLANNER.md`; add a plan Lane to `cloud.LANES`, the shipped one lists only fix) and fixers
  (`FIXER.md`) claim with `claim_task.sh <kind>`. The rebaser routine (`REBASER.md`) is retired
  with the train: a conflicting push goes back to its writer.
- Private mirror (not in cloud.py): when sessions cannot reach the real repo, hand rows out on a private mirror whose
  main carries the real tree and move each finished branch over as a patch (`git diff base..branch` applied with
  `git apply --cached --3way`), then push it as any writer does. Keep that wrapper thin: it only moves branches.
- Setup: copy `cloud/` to `<repo>/tools/cloud/`, fill the "extra system deps" hook in setup.sh, probe one session
  (setup prints SETUP OK), then step 20 -> 50 -> 100 sessions while reverts and send-backs stay rare.

## Manager loop
- Only the manager chat can start cloud sessions. A 15-minute heartbeat (CronCreate, set on every manager start) runs
  `py -3 scripts/fleet_beat.py`, which compares rows waiting with sessions running and prints `FIRE n`; `verified`
  not moving, a hold, an unavailable review or a worker idle while work waits is fixed in that same beat, never
  watched.
- The project keeps `notes/MANAGER-PLAN.md`: the owner's goal, the open items in order and the land queue. Every beat
  reads it first and moves the top open item one concrete step, recorded there with the clock time.
- The heartbeat is a health check, not a liveness check. Every alarm has a handler in `scripts/alarm_handlers.py`;
  `scripts/alarm_dispatch.py` runs them every 10 min (an idempotent auto-fix, or one headless `claude -p` per alarm from
  `scripts/alarm_briefs/`, at most 2 at once); 2 failed attempts = ESCALATE, which the manager fixes. A failure mode
  found by hand gets a new check in fleet_beat.py. The TRAIN-* alarms belong to the retired train. state/health.json
  alarms show only while `ts` is under 20 min old; 3 h with nothing reaching `verified` while pushes wait is RED.
- Blocked supply is split by class across manager agents (CYCLE.md "Hourly batches").
- The owner's card (devping): one message edited in place, only owner-important events; `fleet_beat` sends ESCALATE
  items through it when HARNESS_PROJECT is set.
- Restart or stop a process only by request file between approval runs (specified: CYCLE.md "Operations"). NEVER attach
  a GitHub push webhook to a builder routine. A pause flag (state/dispatch-off, ...) names its reason and is lifted when
  it ends; list the ones present on every start. Headless `claude -p` runs use the account the cloud is bound to. The
  gate's unit run caps test threads (4); the writer floor reads the same host baseline as the verifier for unit tests.
  Workers and the verifier remove an `index.lock` older than 10 min when no git runs in that repo (specified). A
  document's random id never enters its content hash.

## Run
Needs: Python 3.10+, git 2.38+, the stack's toolchain, the overhaul-build skill (its scripts are the quality scripts;
`HARNESS_QS`, default `~/.claude/skills/overhaul-build/scripts`) and a planned repo (spec/FUNCTIONS.md,
spec/ARCHITECTURE.md). S = this skill's `scripts` folder.
1. Set HARNESS_REPO (the landing clone), HARNESS_HOME, HARNESS_WT (worktrees, on a fast drive) and HARNESS_STACK.
   Rename an old overhaul guard hook (`.git/hooks/reference-transaction` ->
   `*.disabled`). Keep 80 GB+ free (slots 5-9 GB each, a gate about 30 GB); prune acceptance tests' temp dirs.
2. `py -3 $S/rules_gate.py init` on main once, then `py -3 $S/harness.py frontier` must show rows.
3. Set up the minimum cycle (CYCLE.md "The minimum cycle, step by step"). Run `py -3 -m py_compile $S/*.py` and
   `for f in $S/tests/test_*.py; do py -3 "$f" || echo "FAIL $f"; done` before any writer starts.
4. Writers: workflows/builders.js (`bash <S>/push.sh {slot} {row}`) or the cloud fleet. Audit findings become class
   packets in a plan `task_loader.py --check` accepts.
5. Optional, once measured as the bottleneck: a native box (HARNESS_REMOTE_HOST/ROOT/ENV or a `[desk]` table in
   harness.toml; seed `repo.git` with a bundle of main, set `refs/desk/base`; OS-only tests), sharding and the shared
   build cache.
6. Measure as CYCLE.md "Measure before claiming speed" says.
