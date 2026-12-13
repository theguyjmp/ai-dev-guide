# The landing cycle: merge first, verify behind, release only what the full suite passed

> **RULE ZERO:** valuable, well made, clean code that can be built out and extended; a solid foundation beats depth;
> one owner per capability, no second copy of anything; never trade quality, tests or gates for speed or feature count.

The default way agents land work (the batch land train, `harness.py train --loop`, is retired). No check was dropped:
each runs at write time (affected, scoped) or behind on the trunk (full), never neither. Fix the work list first (one
packet per instance of a defect, overlapping packets, shared append files), then measure before changing the cycle.

## Fix by problem class, never by instance
- Every recurring defect type gets ONE gate that lands first: a lint whose message carries the fix, a structural
  test, a shrink-only ratchet, or one shared owner. Its baseline is the whole-codebase count.
- One counting owner per ratchet (SKILL.md "Gate rules"): a count above its entry is a new instance; lists never
  grow; the verifier tightens them after green; baselines are keyed per file so sweeps run in parallel.
- Then sweeps: one packet per class per module group, no two sweeps of a class on one module, each naming the gate
  packet as a prerequisite. The gate packet never waits for work in flight.
- Each packet row carries a `class` (a class id, `gate`, or `one-off`, which names its regression test) and a `gate`
  (the counter or owner that keeps the class gone). The task loader holds a row with no valid class, a gate not on
  main nor delivered by a prerequisite, or a second open packet of a class on an overlapping module group.

## No shared append points
A file every packet appends to (test list, manifest, index, hot spec table) turns races into send-backs. Generate lists
and indexes from the files that exist (test registration by discovery; tables by a generator whose currency a check
enforces in the verifier's bookkeeping push). Agents never hand-edit a shared or generated file; a branch adds its own.

## The owners index and the duplicate check
- The owners index (overhaul-build `index_api.py`) is regenerated on EVERY push as a fix-up commit of the push
  script; `index_api.py --check` runs in the static quality stage. Before adding ANY public item (function, type,
  enum, trait, const, static) a writer runs `index_api.py --find "<purpose words>"` and a grep, and names in its
  commit each owner it reused.
- `rules_gate.py` (`dup_problems`; writer floor, pre-push, quality stage) fails a public item named like another
  module's, or a function grown into a near copy of a sibling, beyond the shrink-only debt (`dups` in
  state/rules-debt.json, seeded by `rules_gate.py init`). Names every module declares go in `overhaul.toml` `[rules]
  name_conventions`.

## Claiming: footprint and prerequisites
- A task is claimable only when its prerequisites landed and its footprint overlaps nothing in flight and no task
  listed before it. In flight = claimed, or pushed but not yet on the published base; a task whose push the base holds
  releases its claim at once (a revert lists it again, WIP kept). Lease order: the gate packet, the tasks the last
  publish listed, then plan order.
- One owner computes footprints and publishes the claimable list; the claim script only reads it. An unknown
  footprint is logged, never guessed. A session works only listed tasks; a sent-back task is retaken only while its
  claim is still the session's own or the list shows it. One task has one lane.

## Hourly batches: the standard is 1% of the platform proven per hour (rule, owner 12-12)
Split the work into chunks, allow only those chunks to be worked on, force about 1% at a time and complete it within
the hour; several teams, each on a different 1%, give 5% an hour.
- A batch is about 1% of the spec rows. A team (an approval line: core, design, ...) has one open batch; the build lane
  lists only open batches' rows; rows in flight are never dropped. N teams run N batches.
- A batch closes after an hour or when every row is settled (proven or rolled out). Rows in flight carry into the next
  batch and count against its size. A held or no-longer-ready row is rolled out with its reason (event `batch_rolled`).
  An open batch holds at most its size in rows in progress and tops up from its team's ready rows on every admission
  (event `batch_topped`).
- One owner: `scripts/batch.py` (state/batch.json); `harness.frontier` is the one reader that admits and cuts. Switch:
  state/batch-on (empty = every team, else a comma list). Config, harness.toml: `[batch] size = 34, hours = 1.0,
  default = "core"` and `[batch.teams] design = ["ui"]` (a module in no team goes to `default`). Tested:
  `scripts/tests/test_batch.py`.
- Every beat measures batch progress (`harness.py frontier` prints `batches`) and proven rows per hour against 1%; on a
  miss trace one row from claim to landing and fix the slowest link.

## Shared areas: an area manager (rule, owner 12-01)
When several tasks need the same area, they neither queue behind each other nor run unordered: the area gets a manager
agent that organizes the work and hands it back out, fast but in order.
- Area: the open tasks whose footprints overlap, transitively (two or more); the task loader computes it, id
  `area-<lead task>`. An area with no current plan lists one coordinator task: it edits no product code and pushes one
  plan: per member the paths it owns (`owns`) and the members it lands after (`after`). The loader stays the only
  scheduler: disjoint members start at once; members sharing files land in the planned order.
- A worker needing a file outside its `owns` pushes a one-line need (`cloud/area-need-<task>`) instead of editing it;
  the loader lists the coordinator again.

## Task loader (shipped: `scripts/task_loader.py`)
Pure functions over a plan file of Markdown tables (`class | problem | gates`, `area | group`, `id | areas | deps |
class | gate | replaces`); tests in tests/test_task_loader.py.
- `py -3 task_loader.py --plan <plan.md> --check --repo <repo> --gate-dir <dir>` exits 1 on any refusal: run it on
  every harness test run and before publishing a plan.
- `--state <loader.json>` prints `{listed, held, release, unknown}`; the collector publishes `listed` as
  `<kind>-tasks.txt` (`claim_task.sh` takes the first unclaimed id) and deletes the claims in `release`.

## Invariant and refs
- `integ`: the trunk. Linear, moved only by compare-and-swap (`git update-ref refs/heads/integ <new> <old>`); nobody
  rewrites it. `main` follows `integ` at once and may hold a change the full suite has not judged yet.
- `verified`: the last sha whose FULL gate passed (format, strict lint, unit, static quality, every built acceptance
  and property test, the duplicate review); only the verifier moves it. `native-verified` trails it. Releases come only
  from these two refs; status reports `main` and `verified` apart.
- A red is blamed and reverted on top of `main`, never rewritten. A failed trunk move is a lag the next move heals; hold
  only when `main` is truly no ancestor of the trunk.

## What ships and what you build
- Ships as a tested reference (the minimum cycle runs on these alone): `trunk.py` (receipts, the CAS push, `main`
  following the trunk, a verifier round over closed prefixes n, n/2, ... moving `verified` to the longest green and
  reverting an isolated red push), `gate_sha.py` (exit 0 green, 1 red, 2 no verdict), `push.sh`, `verify_loop.sh`,
  `task_loader.py`, `keepalive.py`.
- Specified, built per project: the gate scope (the shipped `gate_tests` selects proven rows' tests only: widen it to
  every test but unbuilt rows'); the writer floor's base (`finish.py` compares with `origin/main`: use the trunk commit
  it rebased onto); the cloud land script and collector (the shipped `collect` still queues into the retired train:
  replace that step); sharding, the native run, the shared build cache.

## The minimum cycle, step by step
Run from `<skill>/scripts` with HARNESS_REPO (the landing clone) and HARNESS_HOME set; `py -3` on Windows.
1. Refs, once: `git -C $HARNESS_REPO branch integ main && git -C $HARNESS_REPO branch verified main`; protect them on
   the host so only the landing clone pushes them.
2. Writer push, the only push path: `bash $S/push.sh <slot> <name> <rows...>` in the writer's committed worktree. It
   rebases onto `integ` (a conflict refuses), runs the writer checks (`FINISH_NO_SUBMIT=1 finish.py`, last line `GATES
   OK`), writes the check log `CHECKED <sha> <patch-id>` + the checks, then `trunk.py push` and `trunk.py mirror`
   (harness.toml `[trunk] mirrors`). Exit 0 PUSHED, 1 REFUSED, 3 HELD (waits for the manager), 4 RECHECK, 5 RACE. It
   retries RACE (same receipt), RECHECK and a push held by a verifier revert, up to 6 tries; after an exit 3 or 5 run
   `PUSH_CHECKED=1 bash $S/push.sh ...` to reuse passed checks.
3. Verifier loop: `bash $S/verify_loop.sh`, started detached by the watchdog: each round runs `trunk.py verify` with
   `gate_sha.py` as the gate (baselines at `verified`, never `main`) and `trunk.py mirror`. `trunk.py status` prints
   `main`, `verified`, unverified pushes, unrecorded commits and any hold; `trunk.py unhold --why "<fix>"` clears one.
5. Watchdog: `<HARNESS_HOME>/keepalive.json` lists the verifier loop and the collector as `{"processes": [{"name":
   "verifier", "cmd": ["bash", "<S>/verify_loop.sh"], "cwd": "."}], "disk": {"path": ".", "prune_below_gb": 100,
   "alarm_below_gb": 30}}`; schedule it every 5 minutes with no window (Operations).
6. Release only from `verified`.

## Records
- Receipt (one JSON line per push, appended BEFORE the CAS): `id, base, sha, kind (lane | revert | verifier |
  unrecorded), slot, name, rows, pkgs, patch_id, selection, reverts, relands, t, rebased_from`. A trunk range with no
  receipt, or whose patch-id differs from it, is `unrecorded` and is reverted before any gate.
- One hold file: pushes stop until `unhold --why`. A stop carries the red's own text and names the fix-forward that
  answers it; the verifier lifts it once the head with the fix is green. Never unhold by hand beside a verifier.

## Writer: the affected checks, then push
One script is the only push path; cloud and local writers run the same one.
1. Clean tree; rebase onto `integ` (a conflict refuses); refuse unformatted files.
2. Selection: the touched packages and their reverse-dependency closure; the push's own test files; every acceptance
   and property test of the pushed rows' own modules, uncapped, plus other affected tests the full gate runs up to a
   fixed count; tree scans, files only the writer runs and tests naming a changed file are never capped. Never run:
   tests of unbuilt rows, tests red at `verified` on this host for environment reasons, budget tests. One function owns
   "what the full gate runs"; both sides read it.
3. The checks, cheapest first (seconds-long shape checks of row ids, commit subjects, plan and word caps before any
   stage that takes minutes), against the trunk commit it rebased onto: the duplicate review; static quality (rules
   gate, size caps, owner copies, cycles, plan validation, shrink-only lists); the own test files (a filter matching
   nothing fails); unit tests and strict lint of the closure; the affected tests. Known-red tests are skipped, then
   run alone (one that passes is a heal). A check command that cannot run is a failure, never a pass. A commit subject
   starting with a row id reads as that row's build: name the row after a prefix (`doc: ... (R4504 fix-forward)`).
4. Push: the check log starts at exactly the checked sha and ends `GATES OK`; write the receipt; CAS the trunk;
   fast-forward `main`. After a race a rebase with an unchanged patch-id keeps the receipt valid; a changed one is
   RECHECK. Landing recomputes what the current rule requires and sends back only a push whose older-rule receipt left
   a required test out (specified: `trunk.py` records no rule).
A writer never waits for the verifier. Land a change to a check script only when no push is running it.

## The writer's checks equal the gate's (rule, owner 12-02: "this should NEVER happen")
A red the writer's own checks could have caught must never reach the trunk. Each check the full gate runs that a push
can change runs in the writer's checks too, at every scope:
- Whole-tree scans (every ratchet and structural scan) run in full in every scope, fast too, for any change. A scan is
  decided by what the test reads: a path rooted at the repo root through any name the test kit uses for it. The step
  that finds the scan packages refuses when it finds none or its filter ran no test.
- Plan validation runs when any file it reads changes, the tests included.
- A check that can only go red after the push (a row marked proven later) belongs to the step that causes it: the
  verifier's proven commit deletes the proven rows' plan markers itself.
- The rows a writer's checks treat as built are the gate's: its own, the proven ones, AND rows whose build is on the
  trunk but not yet verified. Checks only the trunk's tip can judge (the duplicate review, the file-size cap) run at
  landing, serially, against that tip, and send back only that push.
- A push's affected tests run in the writer's checks on every OS the gate judges on (else Native run behind).
- The manager's own fix-forwards and reverts go through the same push script, never a second tool beside a running
  verifier; a push with nothing past the trunk is refused with no receipt.
- Every hold ends with two changes: the fix-forward, and the change that makes the writer's check catch that class.

## Cloud writers
- A session claims one listed task by pushing a unique commit to a new ref (an identical commit is a no-op push),
  works from the published base, and pushes WIP plus a short HANDOFF often. Its brief is generated per task: packet
  text, class and gate, status, and every numbered owner ruling naming it (a ruling naming any row of a parked task
  unparks it).
- To land, it runs a generated land script in the background (`<kind>-land.sh <task> <rows...>`): the harness bundle
  from the kit branch, extracted afresh each round, the trunk set to the published base, the same push script. On
  `PUSHED` it pushes its branch plus an evidence commit (`check.json` = {base, head, selection}, `finish.log`,
  `ROWS`), then polls the outcome note every 60 s for up to 25 min: `LANDED <push id>`, `SENT BACK <reason>` (rebase
  and land again, at most 3 rounds) or `LAND PENDING` (the collector still lands it).
- The collector (every 5 min, git only, nothing built) replays the push with that evidence, which must name the branch
  tip: a young branch without evidence waits; a lost race rebases (at most 3 times); RECHECK, a conflict or a refusal
  goes back to `cloud/wip-<kind>-<task>` with the reason in `<kind>-rejects/<task>.md`. It then refreshes `cloud-base`
  and runs `task_loader.py --state`. A claim is released once the base holds its push; the task is done once
  `verified` holds it. Every session end is landed, sent back, blocked with a typed reason, or silent; an end with
  no record is a bug.

## Shared warm build cache (cloud writer sessions)
A content-hashed compile cache (key: toolchain version, lockfile, absolute repo path) seeded into each session from one
snapshot before its first build; any failure is a cold build, never a stop. One script: `key`, `seed` (WARM or COLD, exit
0), `needed`, `refresh` (scheduled; only when the snapshot is missing, its key changed or it is a few hours old). Keep it
in its own private repo, MANIFEST pushed last; never delete refs.

## Verifier: one round
1. Fetch. Pushes = the trunk's first-parent chain after `verified`, each matched to its receipt. Unrecorded: revert
   first.
2. Batch-first bisecting: gate the closed prefixes (no reverted push without its revert) at n, n/2, n/4 ... pushes
   after `verified` (longest first, n capped at 32) with the full sharded gate; `verified` takes the longest green. A
   red narrows the next round to the range below it. Verdicts are kept on disk per (tree id, test list). While a red
   sits below the head, gate the head first, once.
3. Duplicate verdicts: each push's own from its receipt; the gate reviews only pushes without one, while the tests run
   (reviewer unavailable = no verdict and an owner alarm, never a pass). A crash of the gate command is no verdict
   (`gate_sha` exits 2), never red.
4. Judging a red: known-red dropped; every failing test re-run alone at the candidate (green alone = flaky:
   quarantined with a fix request, nothing reverted); red alone at `verified` too = pre-existing, quarantined (a test
   that did not build at the base is no verdict); a red when every suspect push is documentation is no push's. A
   re-run killed by its time cap is never red or pass: capped at `verified` too = pre-existing slow (quarantined,
   slow-tests class); capped only at the candidate = no verdict. A build refusing a test target, or a shard that ran
   0 tests, is no verdict.
5. Green: move `verified` by CAS (fast-forward only). Its bookkeeping (proven rows, ratchet tightening, regenerated
   indexes, reformatting) goes onto the trunk as its own recorded push.
6. Red: blame, revert, record (below); a red its culprits do not explain is bisected first.
A follow-up push never rescues an earlier red one: reland the whole corrected change. Pushes wait while a revert runs
(`reverting.json`; a marker older than 15 min or whose writer is gone holds nothing).

## Sharded full gate (census or no verdict)
- Publish the candidate as `gate/<id>` and one spec per shard (`{id, sha, k, tests, targets}`) on a kit branch only the
  verifier writes, balanced longest-first by recorded seconds. A runner claims shard k with a unique commit on
  `gate-claim/<id>-<k>`, runs exactly as the gate does (every failure re-run alone) on a kit holding the verifier's
  harness version, and answers on `gate-result/<id>-<k>`: `{fails, tests, head, times, build_secs}`; `gate-done/<id>`
  closes it. A claim with no result is released after 30 min. The native box takes unclaimed or late shards and
  re-runs every cloud failure (the cloud can pass a test, never forgive one).
- Census: every listed test gets exactly one verdict and the native side computed the same list, else no verdict. A
  shard that did not build, ran 0 tests, or ran another head or list is no verdict; no verdict falls back to the
  one-box gate.

## Red: blame, revert, record
- Order: blame from the red's own evidence first (specified: `trunk.py` only bisects): the source paths a failing
  test's message names, the files a compiler's errors point at, the row a plan finding names go to the last suspect
  push that changed them; then by assert entry, by file, then a probe at each push's own sha (same stage or tests red
  AT that sha, gated with its own rows). Reverted pushes and reverts are never suspects.
- Revert set = culprits + true dependents (later pushes sharing their files, transitively; any push the revert
  conflicts with; any push in a package a build check of head+revert names, 3 rounds), in ONE commit on the trunk's
  head by CAS. Files with keyed or line-set merge drivers make no dependency; a push already reverted is never a
  dependent. No compiling revert, or a red before the last revert: hold.
- A revert set bigger than the culprits plus 3 dependents is no revert: hold and raise a fix-forward alarm; the manager
  fixes the red on the head within one beat. A hold is an alarm, never a state to wait in.

## Native run behind
When the cloud runs another OS than the one you ship: whenever `verified` moves, the native box runs the WHOLE gate on
its newest head, yielding to any verifier gate and never blocking the cycle. Green moves `native-verified`. A red
routes only proven tests (never a timing or budget test) red again alone at the candidate; anything dropped is no
verdict.

## Shared desk (several projects on one native box)
One lease per machine, one owner: `scripts/desk_lease.py` (home: `projects.json`, `leases.json`, the state lock; copy
`drivelock.py` from overhaul-build beside it). Every heavy desk job runs through it. `projects.json`:
`{"projects": {"<name>": {"priority": 0, "probe": {"match": [re], "ignore": [re], "children_of": [re]}}}}`. A lower
number wins: a job runs only while no higher-priority project holds a live lease, has an unexpired `want`, or shows
work in its probe. `run` takes the lease or exits 3 (deferred), re-checks every 15 s, and on a higher priority kills
the job's tree by pid and exits 75 (yielded). Fail closed: an unreadable process table or config is "not now".
`desk.py` wires it with `[desk] lease = '<lease home>'` and `project = "<name>"`.

## Operations
- A watchdog every 5 min restarts the verifier, the native verifier and the collector when gone, detached (never as
  an agent shell's child), by pid file, with no visible window, and guards disk (prune below a free-space floor, an
  owner alarm below a lower one). Shipped: `keepalive.py` (an unknown probe is no evidence). Specified: it stops a
  long job only after 60 min with no progress mark; a manager restarts or stops a process by dropping
  `restart-<name>` or `stop-<name>`. Restart and deploy only between approval runs, never mid-gate or mid-revert; a
  harness change is audited first. Windows: `schtasks /Create /SC MINUTE /MO 5 /TN <project>-keepalive /TR
  "\"<pythonw.exe>\" \"<scripts>\keepalive.py\" --home \"<home>\""`; POSIX: `*/5 * * * * python3
  <scripts>/keepalive.py --home <home>`. Every background job an agent starts is windowless and detached the same way,
  output in a file the agent tails.

## Measure before claiming speed
- The one bar: fixes `verified` per wall-clock hour, beside send-backs, reverts, holds and the escape rate. Report only
  measured rates (an estimate is labelled), never agents busy or pushes made. Log per-phase times for every landed fix
  (claim, code done, land sent, pushed, on `main`, `verified`); tune the slowest phase, one change at a time.
- Every beat reads the rate against the agents: `fleet_beat.py` raises SCALING (beat_alarms.scaling) when verified
  pushes per running session-hour fall under 0.3, or `verified` stands still over an hour while pushes wait, and
  LOST-WORK (beat_alarms.lost_work) when over a fifth of a lane's sessions end with nothing landed and no reason. The
  manager names the design cause and fixes it, or brings the structural fix to the owner; before naming any cause,
  follow one real task from claim to landing.
