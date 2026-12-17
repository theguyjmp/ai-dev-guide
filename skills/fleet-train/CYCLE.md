# The landing cycle: merge first, verify behind, release only what the full suite passed

> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

The batch land train (`harness.py train --loop`) is retired. Each check runs at write time (affected, scoped) or behind on the trunk (full), never neither.

## Fix by problem class, never by instance
Each recurring defect type gets ONE gate first: a lint, structural test, shrink-only ratchet or shared owner.
A gate's baseline is the whole-codebase count from a grep of every file, not the instances an audit named.
Ratchets have one counting owner (SKILL.md "Gate rules"): a count above its entry is new; lists never grow.
After green the verifier tightens lists (`[profile] shrink_cmd`, `tighten_shrink_lists`); a counter at 0 everywhere becomes a hard ban.
Slow tests are a class: gate them with a per-test time budget; fix the test, never raise a cap.
Sweeps: one packet per class per module group, none two on one module, each after the gate packet.
The loader holds a row with no valid class or undelivered gate, or a second open packet per class-group.

## No shared append points
A file every packet appends to (test list, manifest, index, hot spec table) turns races into send-backs.
Generate such files from the files that exist; agents never hand-edit them; a branch adds its own.
A check enforces their currency in the verifier's bookkeeping push.

## The owners index and the duplicate check
The owners index (overhaul-build `index_api.py`) is generated at land only: the landing step regenerates it on the
rebased tree as the push's last commit. Writers never commit it (a writer commit touching it refuses), so it can neither
go stale nor conflict; old regen commits on a branch are dropped before its rebase (specified in the shipped scripts).
Before adding ANY public item a writer finds its owner with `index_api.py --find "<purpose words>"`, never a raw grep.
The index lists test helpers; the gate fails a helper another test file or kit already has (name and signature, body or call sequence; a name alone is a hint): call it, or move it to the kit.
A writer names in its commit each owner reused.
`rules_gate.py` (`dup_problems`; writer floor, pre-push, quality stage) fails a public item named like another module's.
It also fails a function grown into a near copy of a sibling, beyond the shrink-only debt (`dups`).
`overhaul.toml` `[rules] name_conventions` lists names every module declares.

## Claiming: footprint and prerequisites
- Claimable = prerequisites landed and footprint overlapping nothing in flight or listed earlier.
- In `stubs` mode a row whose called items are stubs on the base is claimable; its deps need not be proven.
- Footprints overlap by item (`index_api.items_overlap`); with no item index they overlap by file.
- Rows with disjoint items in one file are claimed together; the merge stays git's.
- A row's test that contradicts its spec is released as `CONTRADICTS: <test>: <why>`.
- The frontier does not offer that row again until a plan commit touches it.
- In flight = claimed, or pushed but not yet on the published base.
- A task whose push the base holds releases its claim at once; a revert lists it again.
- Lease order: the gate packet, the tasks the last publish listed, then plan order.
- One owner computes footprints and publishes the claimable list; the claim script only reads it.
- An unknown footprint is logged, never guessed.
- A session works only listed tasks and never folds an unlisted task into its land.
- A sent-back task is retaken only while its claim is still its own or listed.
- The land script asks the listing before its checks, so a task closed meanwhile ends before an hour of checks.
- One id rule, one owner: every reader of a task or row id uses the planner's definition.
- A lane listing a task its branch reader cannot name fails loudly (`cloud.collect_lane`); no id shape drops silently.

## Hourly batches: the standard is 1% of the platform proven per hour (rule, owner 12-12)
Standard: about 1% of the platform proven per hour; five teams on different 1% chunks give 5%.
A batch is about 1% of the spec rows; a team (an approval line) has one open batch.
The build lane lists only open batches' rows; a row is in exactly one open batch.
A batch closes after an hour or when every row is settled (proven or rolled out).
A batch whose rows were all rolled out is replaced at once.
Rows in flight are never dropped: they carry over and count against the next size.
A held or no-longer-ready row is rolled out with its reason (`batch_rolled`).
An open batch holds at most its size in rows in progress, topped up from its team's ready rows.
One owner: `scripts/batch.py` (state/batch.json); `harness.frontier` is the one reader that admits and cuts.
It reads only rows the caller can claim; the filter never rolls a row out of the shared batch.
A row the caller cannot take uses no slot.
Every beat measures `harness.py frontier` and proven rows per hour against 1%.
On a miss trace one row from claim to landing; never add rows to look busy.
When supply is the limit, the manager splits blocked rows by class, one manager agent each.
Classes: parked behind a stuck chain, test cycles, test contradictions, a size cap, needing a ruling.
Each works in its own worktree; teams land in a set order, each rebased on the one before.
Size room is checked before work is handed out, not only at landing.
Each crate's and module tree's room comes from the product's own size-cap scan, never a copied number.
A row waits unless its area fits a large row plus an average row per row queued ahead.
Each full area gets one split task for the manager to rule; that split's own rows go through.
A missing or old room reading holds nothing.

| Setting | Meaning |
|---|---|
| `state/batch-on` (made by the manager) | absent = no batches (the lane lists everything); empty = every team; else a comma list of teams |
| harness.toml `[batch]` | `size = 34, hours = 1.0, default = "core"`; `size` defaults to a hundredth of the rows |
| harness.toml `[batch.teams]` | `design = ["ui"]`: team -> the modules it builds; a module in no team goes to `default` |
| Events | `batch_rolled` (row rolled out), `batch_topped` (batch topped up); duplicate debt: `dups` in state/rules-debt.json |
| Test | `scripts/tests/test_batch.py` |

## Shared areas: an area manager (rule, owner 12-01)
Tasks needing the same area neither queue behind each other nor run unordered; a manager agent plans it.
Area: the open tasks whose footprints overlap, transitively (two or more); id `area-<lead task>`, lead first in plan order.
An area with no current plan lists one coordinator task that edits no product code and pushes one plan.
The plan names per member the paths it owns (`owns`) and the members it lands after (`after`).
A shared seam goes to one member, which lands first.
Members not yet started wait for the plan; members already working keep working.
A plan is current while it names every open member and no need is newer.
The loader stays the only scheduler: disjoint members start at once, sharing members land in plan order.
A revert over more than three later same-file pushes is a hold.
A worker needing a file outside its `owns` pushes a one-line need (`cloud/area-need-<task>`) instead.

## Task loader (shipped: `scripts/task_loader.py`)
Reads a plan file of Markdown tables (`class | problem | gates`, `area | group`, `id | areas | deps | class | gate | replaces`).
The collector writes the state from its refs, publishes `listed` as `<kind>-tasks.txt` and deletes the claim refs in `release`.
`claim_task.sh` takes the first unclaimed id; a one-off waits for the gate packet only if it touches its counter.

| Command | Result |
|---|---|
| `--plan <plan.md> --check --repo <repo> --gate-dir <dir>` | exits 1 on any refusal: run it on every harness test run and before publishing a plan |
| `--plan <plan.md> --state <loader.json>` | prints `{listed, held, release, unknown}` from `{"claimed", "unbased", "done", "previous"}` |

## Invariant and refs
| Ref | Meaning |
|---|---|
| `integ` | the trunk: linear, moved only by compare-and-swap (`git update-ref refs/heads/integ <new> <old>`), never rewritten |
| `main` | follows `integ` at once; may hold a change the full suite has not judged yet |
| `verified` | the last sha whose FULL gate passed; only the verifier moves it |
| `native-verified` | trails `verified` |

The full gate is format, lint, unit, static quality, every built acceptance and property test and the duplicate review.
Releases come only from `verified` and `native-verified`; status reports `main` and `verified` apart.
A red is blamed and reverted on top of `main`, never rewritten.
A failed trunk move is a lag; hold only when `main` is truly no ancestor of the trunk.

## What ships and what you build
Reuse the first two rows unchanged; build the third per project, besides parts marked specified where they are stated.

| Group | Contents |
|---|---|
| Reused unchanged | the gate stages, `known_red_tests`, quarantine, `blame_entries`, `blame_by_file`, `batch_review`, `rules_gate.py`, the merge drivers, the claim kit, `harness.lock` |
| Tested reference (the minimum cycle needs only these) | `trunk.py` (receipts, the CAS push, `main` following the trunk, a verifier round that reverts an isolated red push, holds, `wait-revert`), `gate_sha.py`, `push.sh`, `verify_loop.sh`, `task_loader.py`, `keepalive.py` |
| Specified, built per project | the gate scope (the shipped `gate_tests` selects proven rows' tests only: widen it to every test but unbuilt rows'); the writer floor's base (`finish.py` compares with `origin/main`, not the trunk commit it rebased onto); the cloud land script and collector (the shipped `collect` still queues into the retired train); sharding and the native run; the collector's live accounting (claim refs and evidence read live, a build's commits carried in from other rows replayed onto the fork point, a push rebased past another push's removal of an item it depends on compiles the touched crates first, additions compile nothing); typed blocked session ends with claims freed per landing; one duplicate verdict judged at landing |

## The minimum cycle, step by step
Run from `<skill>/scripts` with HARNESS_REPO (the landing clone) and HARNESS_HOME set.
1. Refs, once: `git -C $HARNESS_REPO branch integ main`, same for `verified`; protect them so only the landing clone pushes.
2. Writer push: `bash $S/push.sh <slot> <name> <rows...>` in the writer's committed worktree.
3. Verifier loop: `bash $S/verify_loop.sh`, started detached by the watchdog.
4. Task loader: the collector runs `task_loader.py --state` each cycle and publishes `listed` (Task loader).
5. Watchdog: `<HARNESS_HOME>/keepalive.json` is as below, plus `keepalive.py` scheduled (Operations).
   ```
   {"processes": [{"name": "verifier", "cmd": ["bash", "<S>/verify_loop.sh"], "cwd": "."}],
    "disk": {"path": ".", "prune_below_gb": 100, "alarm_below_gb": 30, "prune_cmd": []}}
   ```
6. Release only from `verified`; measure before adding sharding, bisect depth or a cache.

The collector is a second watchdog process.

| Step | Detail |
|---|---|
| 2 | rebases onto `integ`; runs the writer checks (`FINISH_NO_SUBMIT=1 finish.py`, last line `GATES OK`); logs `CHECKED <sha> <patch-id>`; then `trunk.py push` and `trunk.py mirror` (harness.toml `[trunk] mirrors`; by default origin gets `integ`, `main` and `verified`); retries up to 6 tries |
| 2 pin | Pinned checks: `push.sh` re-enters from `harness.py pin`'s copy of its scripts and the skills it requires, laid out as a skills folder keyed by content id (`state/pins/<id>/`), so a sync mid-check never changes it |
| 2 exits | 0 PUSHED, 1 REFUSED, 3 HELD (waits for the manager), 4 RECHECK, 5 RACE; after 3 or 5 run `PUSH_CHECKED=1 bash $S/push.sh ...` to reuse passed checks (an unchanged patch whose checks all passed only) |
| 3 | each round runs `trunk.py verify` with `gate_sha.py` as the gate (exit 0 green, 1 red, 2 no verdict; baselines at `verified`) and `trunk.py mirror`; `trunk.py status` shows any hold; `trunk.py unhold --why "<fix>"` clears one |

## Records
A receipt is one JSON line per push, appended BEFORE the CAS.
A trunk range with no receipt or a different patch-id is `unrecorded` and reverted before any gate.
A receipt records the harness revision and host that made it (specified); landing recomputes what its current rule requires.
`trunk.py` appends `{reverted, reason, revert_sha}` to `reverted.jsonl` for each reverted push.
One hold file: pushes stop until `unhold --why`.
A stop carries the red's own text and names the fix-forward that answers it.
The verifier lifts it once the head with the fix is green; never unhold beside a verifier.

| Record | Detail |
|---|---|
| Receipt fields | `id, base, sha, kind, name, rows, patch_id, selection, reverts, t, rebased_from`; kind is lane, revert, verifier or unrecorded; `slot`, `pkgs` and `relands` are specified |
| Reverted-push record (specified) | per push id its culprits, fails, rows and name, printed to the author's next push; the task loader hands the packet back; a reland names the reverts it lands again |

## Writer: the affected checks, then push
One script is the only push path; cloud and local writers run the same one.
One floor: `PUSH_CHECK_ONLY=1 bash push.sh ...` runs every check of that path and pushes nothing (last line `CHECKED`).
Briefs point at it; a brief never lists its own checks, which drift from the push's and turn into reds at landing.
One landing step: every push that lands, local or cloud, goes through the same landing review on its range rebased
onto `integ`'s tip (caps and size scans, spec limits, the duplicate verdict, compiles of what integ changed under it).
A push rebased after its check is rechecked there, never landed on the check of an older base (specified: the shipped
`push.sh` hands the CAS straight to `trunk.py push`; the cloud collector's `review_dup` is the step to extend).
1. Clean tree; rebase onto `integ` (a conflict refuses); refuse unformatted files; refuse a diff that edits another row's item (`foreign_items`, naming item and owner).
2. Selection is specified: the shipped `finish.py` runs only the `--tests` it is given and its path pins.
3. The checks run cheapest first, against the trunk commit it rebased onto.
4. Push: the log starts at the checked sha and ends `GATES OK`; then receipt, CAS the trunk, fast-forward `main`.
5. A writer may revert a red the verifier has not reached; the push names the reverted ids and why.
6. The strict check for a push that must be judged first (`INTEG_FULL=1`) is not in `scripts/` today: specified.

| Step | Detail |
|---|---|
| 2 selector | one selector (`affected`) serves finish.py, pick-accept and the verifier; no path keeps its own list |
| 2 selection | the touched packages and their reverse-dependency closure; the push's own test files; every acceptance and property test of the pushed rows' own modules, uncapped, plus other affected tests up to a fixed count; tree scans and tests naming a changed file are never capped |
| 2 never run | tests of unbuilt rows, tests red at `verified` here for environment reasons, budget tests |
| 3 order | shape checks of row ids, commit subjects, plan and word caps before any slow stage; the duplicate review; static quality (rules gate, size caps, owner copies, cycles, plan validation, shrink-only lists); the own test files (a filter matching nothing fails); unit tests and strict lint of the closure; the affected tests |
| 5 | each reverted push must be a lane push not yet reverted and fully undone by it; it is recorded as a verifier revert |

One function owns what the full gate runs; both sides read it.
Known-red tests are skipped, then run alone (a pass is a heal); a check that cannot run fails.
A commit subject starting with a row id is that row's build.
After a race an unchanged patch-id keeps the receipt; a changed one is RECHECK.
A writer never waits for the verifier. Land a check-script change only when no push is running it.
A plan fix pushes with `PUSH_KIND=plan`: push.sh runs plan_land.py's scoped check in place of finish.py.
Its receipt, keyed by kind, follows `PLAN LAND OK` with `GATES OK`; the push is `--kind plan`.
A lane push never reuses a plan receipt.

## The writer's checks equal the gate's (rule, owner 12-02: "this should NEVER happen")
A red the writer's own checks could have caught must never reach the trunk.
Every full-gate check that a push can change also runs in the writer's checks, at every scope:
- Whole-tree scans run in full in every scope, for any change.
- A scan is any test reading a path rooted at the repo root, under any name the kit uses.
- The step that finds the scan packages refuses when it finds none or its filter ran no test.
- Plan validation runs when any file it reads changes, the tests included.
- A check that can only go red after the push belongs to the step that causes it.
- Example: the verifier's proven commit deletes the plan markers when a row is marked proven.
- Checks treat as built the gate's own rows, the proven ones, AND rows on the trunk not yet verified.
- Checks only the tip can judge (the duplicate review, the file-size cap) run at landing, serially, against that tip.
- Such a check sends back only that push.
- A push's affected tests run on every OS the gate judges on (else Native run behind).
- Dry-run a new gate rule against the trunk tip first, so it never turns a full run red.
- The manager's own fix-forwards and reverts go through the same push script, never a second tool beside a verifier.
- A push with nothing past the trunk is refused.
- Every hold ends with two changes: the fix-forward, and the change that makes the writer's check catch that class.

## Cloud writers
- A session claims a task with a UNIQUE commit on a new `cloud/claim-<row>` ref.
- It works from `origin/cloud-base` (the landing clone's `main`, set each collector pass), never origin's lagging `main`.
- It pushes WIP (`cloud/wip-<row>`) and a handoff (`HANDOFF-<row>.md`) often; the collector drops WIP `main` already holds.
- A lane task's row id is `CLEAN-<kind>-<task>`; pausing stops new claims, never work still landing.
- To land, it runs `<kind>-land.sh <task> <rows...>` and on `PUSHED` pushes its branch plus evidence (`check.json`, `finish.log`, `ROWS`).
- Poll every 60 s, 25 min at most, for `LANDED`, `SENT BACK` (rebase, 3 rounds) or `LAND PENDING`.
- The collector (every 5 min, git only) replays pushes whose evidence names the branch tip, rebasing onto `integ`.
- It runs `trunk.py push` with that evidence; a lost race rebases, 3 times at most.
- RECHECK, a conflict or a refusal returns to `cloud/wip-<kind>-<task>`; the task is done once `verified` holds it.

## Shared warm build cache (cloud writer sessions)
Specified, built per project: a content-hashed compile cache seeds each writer session; any failure is a cold build.
- Four commands: `key`, `seed` (WARM or COLD, exit 0), `needed` (exit 0 when stale, else 3), `refresh`.
- Keep the store in a private repo the sessions can fetch; never delete refs, overwrite the fixed branches.

## Verifier: one round
1. Pushes = the trunk's first-parent chain after `verified`, each matched to its receipt; unrecorded pushes revert first.
2. Gate closed prefixes n, n/2, n/4 ... (n at most 32), longest first; `verified` takes the longest green.
3. While a red sits below the head, gate the head first, once; only then bisect below the red.
4. Duplicate verdicts come from each push's receipt; a gate crash or unavailable reviewer is no verdict, never red.
5. Judging a red: re-run each failing test alone at the candidate; green alone is flaky (quarantined), never reverted.
6. Red alone at `verified` too is pre-existing (quarantined); a documentation-only suspect set blames no push.
7. A test unbuilt at the base, or a re-run killed by its time cap, is no verdict, never red.
8. Green: move `verified` by CAS (fast-forward); bookkeeping lands as its own recorded push.
A follow-up push never rescues an earlier red one: reland the whole change.
The verifier is the one mover of `main` and `verified`; it reverts a plan push as it reverts a lane push.
Pushes wait while a revert runs (`reverting.json`).
A revert that loses its swap repeats on the new head; 5 in a row is a hold.

## Sharded full gate (census or no verdict)
- The verifier publishes `gate/<id>` and one spec per shard (`{id, sha, k, tests, targets}`) on its kit branch.
- A runner claims shard k with a unique commit on `gate-claim/<id>-<k>`, answers on `gate-result/<id>-<k>`.
- The native box runs non-test stages and OS-only tests, takes late shards, and re-runs every cloud failure.
- Census: every listed test gets one verdict, else no verdict and the one-box gate.

## Red: blame, revert, record
Shipped: `trunk.py` reverts only an isolated single push; the rest is specified, built per project.
- Blame by assert entry, then file, then the red's own evidence, then a probe at each push's own sha.
- Revert culprits plus true dependents in ONE commit by CAS; no compiling revert, or a red before it: hold.
- A revert set over the culprits plus 3 dependents is no revert: hold, raise a fix-forward alarm.
- Escapes: a failure the culprit's selection did not run is logged and widens the selection index.
- A run that exits 0 without a test report is no verdict, never a pass.
- A push that breaks the test build while its parent builds reverts to its writer; only a parent-broken build holds.
- A push that changes a judge input (test helpers, harness config) proves no rows; gate that change alone against every proven row using it.

## Native run behind
When the cloud runs another OS, the native box runs the WHOLE gate on each new `verified`.
It yields to the verifier gate; green moves `native-verified`.
Only proven tests (never timing or budget ones) route red, re-run alone; standing reds join the native-red list.

## Shared desk (several projects on one native box)
One lease per machine: its home holds only `projects.json` and state; `desk_lease.py` runs from the desk kit.
Every heavy desk job runs through it.
Fail closed: an unreadable process table or config is "not now".
The owner reclaims the machine with a per-worker wait flag: no new shard claims, never a killed build.
- `projects.json` maps each project to a `priority` and a `probe` (`match`, `ignore`, `children_of`); a lower number wins.
- A job runs only while no higher-priority project has a live lease, an unexpired `want` or probe work.
- `run` takes the lease or exits 3; yielding kills the job's tree by pid and exits 75.

## Size and rule limits (shipped: `scripts/brevity_check.py`)
- One `brevity_budget.json` per project (keys: `rules_file`, `caps`, `ratchet`, `exclude`, `no_hand_writes`, `closed`, totals), one checker.
- No doc restates a rule verbatim; a file over a cap is in `ratchet` and only shrinks.
- Limits only tighten: a limits file that loosens a cap, ratchet, `exclude` or `closed` entry is refused everywhere.
- Four checks, none optional: write hook, session-start print, push step (`--tree DIR --base REF`), full scan.

## Hooks and always-current skills (dev-setup)
- `dev-setup/scripts/check_skills.py` runs first in every skill (`--force` reinstalls); on UPDATED re-read the SKILL.md; offline, carry on.
- `install_hooks.py` merges SessionStart and PreToolUse Write|Edit hooks into `~/.claude/settings.json`; the hook blocks on any failure.
Cloud sessions never read a user settings file: their limits are the push step.

## Operations
- `harness.lock`: a holder positively gone is dead at once; a failed probe is no evidence.
- A watchdog every 5 min (`keepalive.py --home <home>`) restarts the verifier, native verifier and collector, and guards disk.
- A build killed mid-link leaves damaged files: delete exactly the named file in its own target and rebuild.
Never `Start-Process` or `Popen` from an agent shell: background jobs are windowless and detached.
Every build target hangs off one root; selection reads git objects, never a slow disk's tree.

## Measure before claiming speed
- The one bar: fixes `verified` per wall-clock hour; report only measured rates, never agents busy or pushes made.
- Log per-phase times as events, find the slowest phase before tuning, tune one thing at a time.
- `fleet_beat.py` raises SCALING (`beat_alarms.scaling`) and LOST-WORK (`beat_alarms.lost_work`); the manager fixes the design cause, never the stall.
Before naming any cause, follow one real task from claim to landing.
Every session ends landed, sent back, blocked with a typed reason, or silent; an unrecorded end is a bug.
