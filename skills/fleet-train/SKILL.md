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

Replaces drive.py/supervise.py for the build phase. The builder OWNS its row (implements missing deps, splits work,
fixes stubs): there is no needs-plan exit.

**Landing is the cycle in CYCLE.md, its one owner:** merge first. A push reaches the `integ` trunk and `main` after its
affected checks; the verifier runs the full suite behind, sharded, and moves `verified` only to green; a red is blamed
and reverted on top of main. Releases come only from `verified`. The batch land train (`harness.py train --loop`) is
retired: create `state/train.off` in every project. Before tuning the pipeline, question the work list (CYCLE.md): fix
by problem class, no shared append points, claims only where the footprint overlaps nothing in flight.

## Parts
- `scripts/harness.py` (no LLM): `claim --slot N --wait S` hands out the highest-impact buildable row in a per-slot
  worktree; `release`, `status`, `frontier`; `self-review --slot N` runs the duplicate reviewer; `review-prompt --dir D
  --base B` prints its prompt. Its gate stages, known-red rule, quarantine, blame and lock are the verifier's pieces.
- `scripts/trunk.py`, `gate_sha.py`, `push.sh`, `verify_loop.sh`, `task_loader.py`, `keepalive.py`, `batch.py`: the
  cycle (CYCLE.md). `scripts/finish.py --slot N --name X`: a lane's local check (FINISH_NO_SUBMIT=1).
- `workflows/builders.js`: N worker loops, each spawning a FRESH builder agent per row (args: {slots, max, idle, home,
  slot_list, push}; `push` is the project's push command with `{slot}` and `{row}`); builders run their row's tests and
  strict lint, `self-review`, fix every duplicate, push. `workflows/cleanup.js`: one agent per disjoint module group
  (args.groups) sweeps dup blocks, literals and long functions.
- `scripts/remote.py --slot 100`: a second PC as builders. `scripts/cloud.py` + `cloud/`: the cloud fleet.
  `scripts/dash.py`: dashboard page. `scripts/priority_keeper.ps1`: keeps a gate ahead of lanes on Windows.
  `scripts/desk_lease.py`: one lease for a shared native box.

## Gate rules (the verifier's full gate and the writer floor)
Each rule is enforced in code.
- The full gate runs every acceptance and property test in the tree except rows not built yet; one function owns that
  scope and the writer's selection reads it. Stages (`gate()`): format, strict lint, unit, static quality, acceptance +
  property built once in release and run in parallel.
- Merge drivers: `keyed_merge.py` (`merge=keyed`) and `lineset_merge.py` (`merge=lineset`), registered by
  `ensure_merge_drivers`; another clone runs `git config merge.keyed.driver "py -3 <scripts>/keyed_merge.py %O %A %B %L
  %P"` once.
- Shrink-only lists: `path count` lines in tracked .txt files, one assert helper (real <= listed, never `==`), each
  test named `*only_shrink*` printing its tightened list between `--- tightened <path> ---` and `--- end tightened ---`;
  after green the verifier runs `[profile] shrink_cmd` and lowers the lists in its bookkeeping push.
- One known-red rule for writer and verifier (`known_red_tests()`, `quarantine.py`): a failing test no push owns runs
  alone on main; red there, it is quarantined. A failed test reruns alone before blame; perf-budget failures go to
  state/perf-debt.jsonl. No verdict (a down or late native job, a build refusing a target, a short census) is never a
  pass or a fail.
- Quality has no switch: every claim carries `must_also_before_commit` (index search and ARCHITECTURE owners first;
  dup_blocks, dup_literals, shape_check, check_cycles, strict lint); the gate adds the owner guard (allowlist stays
  EMPTY) and the size gate (`oversized_files`, HARNESS_FILE_LINES 500, tests 600); `scripts/pre-push.hook` refuses a
  push to main that fails the quality check.
- At most 3 kernel rows and 6 rows per module in flight, no two with overlapping declared files; rows unblocking 8+
  others skip the module cap; priority rows (state/priority.json) go first.

## One harness for every project
- Every project runs `scripts/harness.py` from this skill (or a synced copy), never a fork; fix it here first.
- Stack steps come from one profile in `STACKS`: `HARNESS_STACK=rust` (default) or `node`, or `stack = "node"` in
  `<HARNESS_HOME>/harness.toml`; a `[profile]` table overrides any key (`regen = ["<shell command>", ...]` runs in the
  gate tree first).
- Row <-> test mapping: the spec row's acceptance column lists its test ids (`;`-separated), its files column the files
  it owns (used for blame). Rust ids `tests/acceptance/<stem>.rs::<test_fn>`; node ids `<test file>::<test name>`.

## Clean code and brevity
- `scripts/rules_gate.py` (quality stage, writer floor, pre-push, cloud sessions): swallowed errors, expect/panic,
  silenced lints, forbidden type names, spec text over overhaul.toml `[text]` caps, new plan_validate problems. No file
  may pass its count in state/rules-debt.json, which only shrinks (`tighten`). New project: `py -3 rules_gate.py init`
  on main once. Languages: rules_langs.py.
- `scripts/brevity_check.py`: word caps on briefs, notes and comments (`<HARNESS_HOME>/brevity_budget.json`, never raise).
- `harness.py note "<text>"` appends one line to notes/log/YYYY-MM.md; briefs end with it. Ids in
  state/held-rows.txt are never handed out. Builders find owners with `index_api.py --find "<words>"`, never a grep.

## Lanes (local writers)
- A lane lands through the one push script (CYCLE.md "Writer"); `finish.py` is its shared local check list. A lane
  never copies the script: a step goes into the shared script for every lane.
- Briefs say: never `git stash`; every wait is one foreground until-loop; temp dirs come from one test-kit helper that
  hands back a new empty dir (never named by pid); lock and timing tests inject the clock.

## Cloud fleet
- Cloud routines (one environment, a scheduled prompt "read and do tools/cloud/BUILDER.md") run the writers. `cloud.py
  assign --n N` claims frontier rows under slots 1000+ and publishes `assign/<row>.json` on the orphan branch
  `harness-cloud`; a session claims a row by pushing a UNIQUE commit to a new ref `cloud/claim-<row>` and builds from
  `origin/cloud-base`. Sessions push `cloud/wip-<row>` + `HANDOFF-<row>.md` often (`cloud/HANDOFF-ACCOUNT.md`).
- `collect` (every 5 min) expires claims silent for HARNESS_CLOUD_TTL (2 h) and tops assignments up to
  HARNESS_CLOUD_TARGET (40); never stop it while sessions work. It replays pushes through `trunk.py push` (CYCLE.md
  "Cloud writers").
- Planners (`PLANNER.md`) and fixers (`FIXER.md`) claim with `claim_task.sh <kind>` (CYCLE.md "Claiming"); never run local
  builders on a gate machine.
- Setup: copy `cloud/` to `<repo>/tools/cloud/`, fill the "extra system deps" hook in setup.sh, probe one session
  (SETUP OK), then step 20 -> 50 -> 100 sessions while reverts and send-backs stay rare and `verified` keeps moving.

## Manager loop
- Only the manager chat can start cloud sessions. A 15-minute in-chat heartbeat (CronCreate, set on every manager
  start) runs `py -3 scripts/fleet_beat.py`, which prints `FIRE n` and reads the verifier; `verified` not moving, a
  hold, an unavailable review or a worker idle while work waits is fixed in that same beat, never watched.
- The project keeps `notes/MANAGER-PLAN.md`: the owner's goal, the open items in order and the land queue. Every beat
  reads it first and moves the top open item one concrete step, recording it there with the local clock time. A beat
  that only watches has failed.
- Every alarm has a handler in `scripts/alarm_handlers.py` (a test fails on one without); `scripts/alarm_dispatch.py`
  runs them every 10 min: an idempotent auto-fix, or one headless `claude -p` per alarm from `scripts/alarm_briefs/` (at
  most 2 at once); 2 failed attempts = ESCALATE, which the manager fixes. A dashboard reading state/health.json shows
  alarms only while `ts` is under 20 min old; 3 h with nothing reaching `verified` while pushes wait is RED.
- Restart or stop a process only by request file between approval runs (CYCLE.md "Operations").
- Long processes start detached (hidden window, own pid file), never as a child of an agent shell. NEVER attach a
  GitHub push webhook to a builder routine. A pause flag (state/dispatch-off, ...) names its reason and is lifted when
  it ends; list the ones present on every start. Headless `claude -p` runs use the account the cloud is bound to. The
  gate's unit run caps test threads (4). A document's random id never enters its content hash.

## Run
Needs: Python 3.10+, git 2.38+, the stack's toolchain, the overhaul-build skill (its scripts are the quality scripts;
HARNESS_QS, default `~/.claude/skills/overhaul-build/scripts`) and a planned repo (spec/FUNCTIONS.md and
spec/ARCHITECTURE.md from overhaul-plan or dev-plan). S = this skill's `scripts` folder.
1. Set HARNESS_REPO (the landing clone), HARNESS_HOME, HARNESS_WT (worktrees, on a fast drive) and HARNESS_STACK.
   Create `<HARNESS_HOME>/state/train.off`. Rename an old overhaul guard hook (`.git/hooks/reference-transaction` ->
   `*.disabled`). Keep 80 GB+ free.
2. `py -3 $S/rules_gate.py init` on main once, then `py -3 $S/harness.py frontier` must show rows.
3. The minimum cycle (CYCLE.md): create `integ` and `verified`; writers land with `push.sh`; list `verify_loop.sh` (and
   the collector) in `keepalive.json`; schedule `keepalive.py` windowless. Run `py -3 -m py_compile $S/*.py` and the
   shipped tests (`for f in $S/tests/test_*.py; do py -3 "$f" || echo "FAIL $f"; done`) before any writer starts.
5. Writers: workflows/builders.js (args.push = `bash <S>/push.sh {slot} {row}`) or the cloud fleet. Audit findings
   become class packets in a plan `task_loader.py --check` accepts.
6. Optional, once measured as the bottleneck: a native box (HARNESS_REMOTE_HOST/ROOT/ENV or a `[desk]` table in
   harness.toml), sharding and the shared build cache.
