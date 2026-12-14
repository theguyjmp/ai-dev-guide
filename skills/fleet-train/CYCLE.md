# The landing cycle: merge first, verify behind, release only what the full suite passed

> **RULE ZERO:** valuable, well made, clean code that can be built out and extended; a solid foundation beats depth;
> one owner per capability, no second copy of anything; never trade quality, tests or gates for speed or feature count.

The batch land train (`harness.py train --loop`) is retired. Each check runs at write time (affected, scoped) or behind
on the trunk (full), never neither. Fix the work list first.

## Fix by problem class, never by instance
- Every recurring defect type gets ONE gate that lands first: a lint whose message carries the fix, a structural test, a
  shrink-only ratchet or one shared owner. Its baseline is the whole-codebase count from a grep of every file, not the
  instances an audit named. A codebase grown without these checks reaches 0 duplicates (`workflows/cleanup.js`) before
  any builder starts.
- One counting owner for every ratchet (SKILL.md "Gate rules"): a count above its entry is a new instance; lists never
  grow; after green the verifier tightens them (`[profile] shrink_cmd`, `tighten_shrink_lists`). Baselines are per
  module, so sweeps run in parallel and each lowers only its own entries; a counter at 0 everywhere becomes a hard ban.
- Slow tests are a class: its gate is a per-test time budget; fix the test (open a large fixture once, keep every
  assertion), never raise a cap.
- Then sweeps: one packet per class per module group, none two on one module, each naming the gate packet as a
  prerequisite. The gate packet never waits for work in flight. Each packet row carries a `class` (a class id, `gate`,
  or `one-off`, which names its regression test) and a `gate`; the task loader holds a row with no valid class, a gate
  not on main nor delivered by a prerequisite, or a second open packet of a class on an overlapping group.

## No shared append points
A file every packet appends to (test list, manifest, index, hot spec table) turns races into send-backs. Generate such
files from the files that exist (a check enforces currency in the verifier's bookkeeping push); agents never hand-edit
a shared or generated file; a branch adds its own.

## The owners index and the duplicate check
- The owners index (overhaul-build `index_api.py`) is regenerated on EVERY push; `--check` runs in the quality stage.
  Before adding ANY public item a writer finds its owner with `index_api.py --find "<purpose words>"` (ranked index
  lines, never a raw grep) and names in its commit each owner reused.
- `rules_gate.py` (`dup_problems`; writer floor, pre-push, quality stage) fails a public item named like another
  module's, or a function grown into a near copy of a sibling, beyond the shrink-only debt (`dups` in
  state/rules-debt.json); `overhaul.toml` `[rules] name_conventions` lists names every module declares.

## Claiming: footprint and prerequisites
- A task is claimable only when its prerequisites landed and its footprint overlaps nothing in flight and no task
  listed before it. In flight = claimed, or pushed but not yet on the published base; a task whose push the base holds
  releases its claim at once (a revert lists it again). Lease order: the gate packet, the tasks the last publish
  listed, then plan order. A claimed task stays listed.
- One owner computes footprints and publishes the claimable list; the claim script only reads it. An unknown footprint
  is logged, never guessed. A session works only listed tasks and never folds an unlisted task into its land; a
  sent-back task is retaken only while its claim is still its own or listed. One task, one lane.
- One id rule, one owner: every reader of a task or row id (lane branches, claims, dependencies, carried rows,
  dashboards) uses the planner's one id definition, never its own copy. A lane listing a task its own branch reader
  cannot name fails loudly (`cloud.collect_lane`), so a new id shape is never silently dropped.

## Hourly batches: the standard is 1% of the platform proven per hour (rule, owner 12-12)
Split the work into chunks, allow only those chunks to be worked on, force about 1% at a time and complete it within
the hour; several teams, each on a different 1%, give 5% an hour.
- A batch is about 1% of the spec rows. A team (an approval line) has one open batch; the build lane lists only open
  batches' rows; a row is in exactly one open batch; rows in flight are never dropped.
- A batch closes after an hour or when every row is settled (proven or rolled out); one whose rows were all rolled out
  is replaced at once. Rows in flight carry over and count against the next size. A held or no-longer-ready row is
  rolled out with its reason (`batch_rolled`). An open batch holds at most its size in rows in progress, topping up
  from its team's ready rows (`batch_topped`).
- One owner: `scripts/batch.py` (state/batch.json); `harness.frontier` is the one reader that admits and cuts, from
  only the rows the caller can claim: the filter never rolls a row out of the shared batch, and a row the caller
  cannot take uses no slot. Tested: `scripts/tests/test_batch.py`.
- Switch: the file state/batch-on, made by the manager: absent = no batches (the lane lists everything), empty = every
  team, else a comma list of teams. Config, harness.toml: `[batch] size = 34, hours = 1.0, default = "core"` and
  `[batch.teams] design = ["ui"]` (team -> the modules it builds; a module in no team goes to `default`; `size`
  defaults to a hundredth of the rows).
- Every beat measures `harness.py frontier` and proven rows per hour against 1%; on a miss trace one row from claim to
  landing. Never add rows to look busy.
- When supply is the limit, the manager splits the blocked rows by class (parked behind a stuck chain, test cycles,
  test contradictions, a size cap, needing a ruling) and starts one manager agent per class, each in its own worktree,
  instead of working the parked list serially; the teams land in a set order, each rebased on the one before.

## Shared areas: an area manager (rule, owner 12-01)
Tasks that need the same area neither queue behind each other nor run unordered: the area gets a manager agent that
plans the work and hands it back out.
- Area: the open tasks whose footprints overlap, transitively (two or more); the task loader computes it, id
  `area-<lead task>`, the lead being the first member in plan order. An area with no current plan lists one coordinator
  task: it edits no product code and pushes one plan: per member the paths it owns (`owns`) and the members it lands
  after (`after`). A shared seam goes to one member, which lands first. Members not yet started wait for the plan;
  members already working keep working. A plan is current while it names every open member and no need is newer.
- The loader stays the only scheduler: disjoint members start at once; sharing members land in plan order (a revert
  over more than three later same-file pushes is a hold). A worker needing a file outside its `owns` pushes a
  one-line need (`cloud/area-need-<task>`) instead.

## Task loader (shipped: `scripts/task_loader.py`)
Reads a plan file of Markdown tables (`class | problem | gates`, `area | group`, `id | areas | deps | class | gate |
replaces`). `--plan <plan.md> --check --repo <repo> --gate-dir <dir>` exits 1 on any refusal: run it on every harness
test run and before publishing a plan. `--plan <plan.md> --state <loader.json>` prints `{listed, held, release,
unknown}` from `{"claimed", "unbased", "done", "previous"}`; the collector writes that state from its refs, publishes
`listed` as `<kind>-tasks.txt` (`claim_task.sh` takes the first unclaimed id) and deletes the claim refs in `release`.
A one-off waits for the gate packet only if it touches its counter.

## Invariant and refs
- `integ`: the trunk, linear, moved only by compare-and-swap (`git update-ref refs/heads/integ <new> <old>`), never
  rewritten. `main` follows `integ` at once and may hold a change the full suite has not judged yet.
- `verified`: the last sha whose FULL gate passed (format, lint, unit, static quality, every built acceptance and
  property test, the duplicate review); only the verifier moves it. `native-verified` trails it. Releases come only
  from these two; status reports `main` and `verified` apart.
- A red is blamed and reverted on top of `main`, never rewritten. A failed trunk move is a lag; hold only when `main`
  is truly no ancestor of the trunk.

## What ships and what you build
- Reused unchanged: the gate stages, `known_red_tests`, quarantine, `blame_entries`, `blame_by_file`, `batch_review`,
  `rules_gate.py`, the merge drivers, the claim kit, `harness.lock`. Tested reference (the minimum cycle needs only
  these): `trunk.py` (receipts, the CAS push, `main` following the trunk, a verifier round that reverts an isolated
  red push, holds, `wait-revert`), `gate_sha.py`, `push.sh`, `verify_loop.sh`, `task_loader.py`, `keepalive.py`.
- Specified, built per project (besides the parts marked specified where they are stated): the gate scope (the shipped
  `gate_tests` selects proven rows' tests only: widen it to every test but unbuilt rows'); the writer floor's base
  (`finish.py` compares with `origin/main`, not the trunk commit it rebased onto); the cloud land script and collector
  (the shipped `collect` still queues into the retired train); sharding and the native run; the collector's live
  accounting (claim refs and evidence read live, a build's commits carried in from other rows replayed onto the fork
  point, a push rebased past another push's removal of an item it depends on compiles the touched crates before
  landing, additions compile nothing); typed blocked session ends with claims freed per landing; one duplicate verdict
  judged at landing.

## The minimum cycle, step by step
Run from `<skill>/scripts` with HARNESS_REPO (the landing clone) and HARNESS_HOME set.
1. Refs, once: `git -C $HARNESS_REPO branch integ main && git -C $HARNESS_REPO branch verified main`; protect them on
   the host so only the landing clone pushes them.
2. Writer push: `bash $S/push.sh <slot> <name> <rows...>` in the writer's committed worktree. It
   rebases onto `integ`, runs the writer checks (`FINISH_NO_SUBMIT=1 finish.py`, last line `GATES OK`), logs
   `CHECKED <sha> <patch-id>`, then `trunk.py push` and `trunk.py mirror` (harness.toml `[trunk] mirrors`; by
   default origin gets `integ`, `main` and `verified`). Exit 0
   PUSHED, 1 REFUSED, 3 HELD (waits for the manager), 4 RECHECK, 5 RACE; it retries up to 6 tries. After an exit 3
   or 5 run `PUSH_CHECKED=1 bash $S/push.sh ...` to reuse passed checks (an unchanged patch whose checks all passed
   only).
3. Verifier loop: `bash $S/verify_loop.sh`, started detached by the watchdog: each round runs `trunk.py verify` with
   `gate_sha.py` as the gate (exit 0 green, 1 red, 2 no verdict; baselines at `verified`) and `trunk.py mirror`.
   `trunk.py status` shows any hold; `trunk.py unhold --why "<fix>"` clears one.
4. Task loader: the collector runs `task_loader.py --state` each cycle and publishes `listed` (Task loader).
5. Watchdog: `<HARNESS_HOME>/keepalive.json` is `{"processes": [{"name": "verifier", "cmd": ["bash",
   "<S>/verify_loop.sh"], "cwd": "."}], "disk": {"path": ".", "prune_below_gb": 100, "alarm_below_gb": 30,
   "prune_cmd": []}}` (the collector is a second process); schedule `keepalive.py` (Operations).
6. Release only from `verified`. Measure before adding sharding, bisect depth or a cache.

## Records
- Receipt (one JSON line per push, appended BEFORE the CAS): `id, base, sha, kind (lane | revert | verifier |
  unrecorded), name, rows, patch_id, selection, reverts, t, rebased_from`; `slot`, `pkgs` and `relands` are specified.
  A trunk range with no
  receipt or a different patch-id is `unrecorded` and reverted before any gate. A receipt is judged by the rule that
  lands it (specified): it records the harness revision and host that made it, and landing recomputes what its own
  current rule requires.
- Reverted-push record: `trunk.py` appends `{reverted, reason, revert_sha}` to `reverted.jsonl`. Specified: per push
  id its culprits, fails, rows and name, printed to the author's next push; the task loader hands the packet back; a
  reland names the reverts it lands again.
- One hold file: pushes stop until `unhold --why`. A stop carries the red's own text and names the fix-forward that
  answers it; the verifier lifts it once the head with the fix is green. Never unhold beside a verifier.

## Writer: the affected checks, then push
One script is the only push path; cloud and local writers run the same one.
1. Clean tree; rebase onto `integ` (a conflict refuses); refuse unformatted files.
2. Selection (specified: the shipped `finish.py` runs only the `--tests` it is given and its path pins): the touched
   packages and their reverse-dependency closure; the push's own test files; every acceptance and property test of
   the pushed rows' own modules, uncapped, plus other affected tests up to a fixed count; tree scans and tests naming
   a changed file are never capped. Never run: tests of unbuilt rows, tests red at `verified` here for environment
   reasons, budget tests. One function owns what the full gate runs; both sides read it.
3. The checks, cheapest first (shape checks of row ids, commit subjects, plan and word caps before any slow stage),
   against the trunk commit it rebased onto: the duplicate review; static quality (rules gate, size caps, owner
   copies, cycles, plan validation, shrink-only lists); the own test files (a filter matching nothing fails); unit
   tests and strict lint of the closure; the affected tests. Known-red tests are skipped, then run alone (a pass is a
   heal). A check that cannot run fails. A commit subject starting with a row id is that row's build.
4. Push: the check log starts at exactly the checked sha and ends `GATES OK`; write the receipt; CAS the trunk;
   fast-forward `main`. After a race an unchanged patch-id keeps the receipt; a changed one is RECHECK.
5. A writer may revert a red the verifier has not reached: the push names the reverted push ids and why; each must be a
   lane push not yet reverted and fully undone by it; it is recorded as a verifier revert.
6. The strict check for a push that must be judged first (`INTEG_FULL=1`) is not in `scripts/` today: specified.
A writer never waits for the verifier. Land a check-script change only when no push is running it.

## The writer's checks equal the gate's (rule, owner 12-02: "this should NEVER happen")
A red the writer's own checks could have caught must never reach the trunk. Each check the full gate runs that a push
can change runs in the writer's checks too, at every scope:
- Whole-tree scans run in full in every scope, for any change. A scan is decided by what the test reads: a path
  rooted at the repo root through any name the test kit uses for it. The step that finds the scan packages refuses
  when it finds none or its filter ran no test. Plan validation runs when any file it reads changes, the tests included.
- A check that can only go red after the push (a row marked proven later) belongs to the step that causes it: the
  verifier's proven commit deletes the plan markers.
- The rows the checks treat as built are the gate's: its own, the proven ones, AND rows whose build is on the trunk but
  not yet verified. Checks only the tip can judge (the duplicate review, the file-size cap) run at landing, serially,
  against that tip, and send back only that push.
- A push's affected tests run on every OS the gate judges on (else Native run behind). A new gate rule is dry-run
  against the trunk tip first, so it never turns a full run red on arrival.
- The manager's own fix-forwards and reverts go through the same push script, never a second tool beside a running
  verifier; a push with nothing past the trunk is refused.
- Every hold ends with two changes: the fix-forward, and the change that makes the writer's check catch that class.

## Cloud writers
- A session claims one listed task by pushing a UNIQUE commit to a new ref (`cloud/claim-<row>`,
  `cloud/<kind>-claim-<task>`; an identical commit pushes as a no-op success, so two sessions would both win). It works
  from the published base `origin/cloud-base`, which every collector pass sets to the landing clone's `main` (origin's
  `main` can lag). It pushes WIP (`cloud/wip-<row>`, `cloud/wip-<kind>-<task>`) plus a short handoff
  (`HANDOFF-<row>.md`, `HANDOFF-<kind>-<task>.md`) often, so another session or account resumes it
  (`cloud/HANDOFF-ACCOUNT.md`); the collector drops a WIP ref `main` already holds. A lane task's row id is
  `CLEAN-<kind>-<task>` (`quarantine.FIX_PREFIX`). Its brief is generated per task: packet text, class and gate, and
  every owner ruling naming it. Pausing stops new claims, never claimed work still landing.
- Rows and rulings (specified): a ruling naming a row of a parked task unparks it; a row the base already holds lands
  a proof, never a park: an empty commit `prove: <row> ...`.
- To land it runs a generated script in the background (`<kind>-land.sh <task> <rows...>`): the harness bundle,
  extracted afresh each round, the same push script against the published base. On `PUSHED` it pushes its branch plus
  an evidence commit (`check.json` = {base, head, selection}, `finish.log`, `ROWS`), then polls the outcome note every
  60 s up to 25 min: `LANDED <push id>`, `SENT BACK <reason>` (rebase, land again, at most 3 rounds) or
  `LAND PENDING` (the collector lands it).
- The collector (every 5 min, git only) replays the push with that evidence, which must name the branch tip: a branch
  younger than 20 min without evidence waits; it rebases the tip onto `integ` and runs `trunk.py push` with the log
  `CHECKED <evidence head> <patch-id of evidence base..head>` + `finish.log` and the rows of `ROWS`. A lost race
  rebases (at most 3 times); RECHECK, a conflict or a refusal goes back to `cloud/wip-<kind>-<task>` with the reason
  in `<kind>-rejects/<task>.md`. The task is done once `verified` holds it. A task with a pushed branch is never
  counted silent.

## Shared warm build cache (cloud writer sessions)
Specified, built per project. A content-hashed compile cache seeded into each writer session from one snapshot before
its first build; any failure (no snapshot, a key mismatch, a fetch error) is a cold build, never a stop. Shard runners
keep their own build warm instead. Build it as one script with four commands:
- `key`: sha256 of the compiler version, the cache tool version, the lockfile and the absolute repo path.
- `seed`: install the pinned cache tool (checksum verified), read the store's MANIFEST `{key, gen, parts: [commit]}`,
  fetch every part and check each is the commit MANIFEST names (else cold), unpack, start the cache server and, only
  if it answers, export the compiler wrapper in the env file every build sources. Prints WARM or COLD; exit 0 either
  way.
- `needed`: exit 0 (and why) when there is no snapshot, its key differs or it is older than the refresh period, else
  exit 3; it runs before any setup, so a scheduled refresh that is not due costs nothing.
- `refresh` (scheduled): seed, build every test target with incremental compilation off, log hits and misses,
  compress the cache, split it into parts under the host's size limits, push the parts as orphan commits on fixed
  branches and MANIFEST last; a reader that meets a part a newer publish replaced builds cold.
Keep the store in its own private repo the sessions can fetch, out of the product repo; never delete refs (overwrite
the fixed branches).

## Verifier: one round
1. Pushes = the trunk's first-parent chain after `verified`, each matched to its receipt. Unrecorded: revert first.
2. Batch-first bisecting: gate the closed prefixes (no reverted push without its revert) at n, n/2, n/4 ... pushes
   after `verified` (n at most 32), longest first, with the full sharded gate; `verified` takes the longest green.
   While a red sits below the head, the round still gates the head first, once: a later push often fixed the red
   forward, and a green head verifies every push at once; only then does it bisect below the red. Verdicts are reused
   per (tree id, test list) and survive the verifier's restart (specified: `trunk.py` keeps no verdict store).
3. Duplicate verdicts: each push's own from its receipt; the gate reviews only pushes without one (reviewer
   unavailable = no verdict and an alarm). A crash of the gate command is no verdict, never red.
4. Judging a red: known-red dropped; every failing test re-run alone at the candidate (green alone = flaky:
   quarantined, nothing reverted); red alone at `verified` too = pre-existing, quarantined (a test not built at the
   base is no verdict); a red when every suspect push is documentation is no push's. A re-run killed by its time cap
   is never red or pass: capped at `verified` too = pre-existing slow (quarantined); capped only at the candidate =
   no verdict (shipped: `TIME_CAP`, `capped.json`, `gate_sha.verdict`, `quarantine.slow`).
5. Green: move `verified` by CAS (fast-forward only). Its bookkeeping (proven rows, ratchet tightening, regenerated
   indexes) goes onto the trunk as its own recorded push. A quarantined test whose fix landed is released.
6. Red: blame, revert, record (below); a red its culprits do not explain is bisected first.
A follow-up push never rescues an earlier red one: reland the whole change. Pushes wait while a revert runs
(`reverting.json`; a marker older than 15 min or whose writer is gone holds nothing); a revert that loses its swap is
made again on the new head; 5 lost swaps in a row is a hold.

## Sharded full gate (census or no verdict)
- The verifier publishes the candidate as `gate/<id>` and one spec per shard (`{id, sha, k, tests, targets}`: each
  test file mapped to its build target in a tree AT the candidate) on a kit branch only it writes, balanced
  longest-first by recorded seconds. A runner claims shard k with a unique commit on `gate-claim/<id>-<k>`, runs as
  the gate does (every failure re-run alone), and answers on `gate-result/<id>-<k>` with `{fails, tests, head, times,
  build_secs}`; `gate-done/<id>` closes the gate. Runners serve detached until idle 45 min. A claim with no result is
  released after 30 min (15 once it is the only unanswered shard).
- The native box runs every non-test stage and the OS-only tests, takes unclaimed or late shards and re-runs every
  cloud failure (the cloud can pass a test, never forgive one); a native shard that did not build falls back to
  another worker once per worker and is red only after every worker failed it.
- Census: every listed test gets exactly one verdict and the native side computed the same list, else no verdict (a
  shard that did not build, ran 0 tests, or ran another head or list); no verdict falls back to the one-box gate.

## Red: blame, revert, record
Shipped: `trunk.py` reverts only an isolated single push; blame by assert entry and by file are the leaves
`blame_entries` and `blame_by_file`. Specified, built per project: blame from the red's own evidence, per-push
ranges (`own_ranges` takes one cumulative range today) and the revert set of culprits plus dependents.
- Order: by assert entry, by file, then, before any bisect, hold or probe, from the red's own evidence (the paths a
  failing test or compiler error names, the row a plan finding names, each going to the last suspect push that changed
  it); then a probe at each push's own sha, each push blamed on its own `base..sha`, never a cumulative range. A
  probe reproduces a red only by the same stage or test red at that sha, gated with that sha's own rows and test
  files. Reverted pushes are never suspects, and a push already reverted is never a dependent.
- Revert set = culprits + true dependents (later pushes sharing their files, transitively; any push the revert
  conflicts with; any push in a package a build check of head+revert names, 3 rounds), in ONE commit on the trunk's
  head by CAS. Files with merge drivers make no dependency. No compiling revert, or a red before it: hold.
- A revert set bigger than the culprits plus 3 dependents is no revert: hold and raise a fix-forward alarm; the manager
  fixes the red on the head within one beat. A hold is an alarm, never a state to wait in.
- Escapes: a failure the culprit's selection did not run is logged and widens the selection index.

## Native run behind
When the cloud runs another OS than the one you ship: whenever `verified` moves, the native box runs the WHOLE gate on
its newest head, yielding to any verifier gate, never blocking the cycle. Green moves `native-verified`. A red routes
only proven tests (never a timing or budget test) red again alone at the candidate; anything dropped is no verdict.
Each standing native-red test joins the native-red list.

## Shared desk (several projects on one native box)
One lease per machine, one owner: `scripts/desk_lease.py` (copy `drivelock.py` from overhaul-build beside it; its home
holds `projects.json`, `leases.json` and the state lock). Every heavy desk job runs through it; git-only work and the
watchdog do not.
- `projects.json`: `{"projects": {"<name>": {"priority": 0, "probe": {"match": [re], "ignore": [re], "children_of":
  [re]}}}}`; a lower number wins. A job starts, and keeps running, only while no higher-priority project holds a live
  lease, has an unexpired `want`, or shows work in its probe; a same-priority holder blocks too. The probe counts a
  process whose command line matches `match` or that runs under a `children_of` match, unless it matches `ignore`
  (console hosts never count); list a project's idle loops and servers there so an idle verifier loop blocks nobody. A
  project that can call the lease sends `want` before shipping work.
- `run` takes the lease or exits 3 (deferred); it re-checks every 15 s and on a higher priority kills the job's tree by
  pid and exits 75 (yielded). With `--result F` both write `{"error": "desk lease: ..."}` there, so the caller's poll
  ends with no verdict. Fail closed: an unreadable process table or config is "not now".
- `desk.py` wires it with `[desk] lease = '<lease home>'` and `project = "<name>"`; `may` is asked before a bundle is
  sent. A lower-priority project's `verified` can starve while the box is busy: give its full gate a path that needs
  no box (cloud shards).
- The owner reclaims the machine with a wait flag per worker (a file read before each claim): set, the worker claims
  no new shard and the one in hand finishes or goes back to the pool; the flag never kills a build (Operations).
  Specified, built per project.

## Size and rule limits (shipped: `scripts/brevity_check.py`)
- One limits file per project, `brevity_budget.json` at its repo root, and one checker; the harness's own limits ship
  beside the scripts (`scripts/brevity_budget.json`, scanned by the beat with `--root` the harness home and `--also`
  the landing clone). A project without the file is judged by nothing but the beat's default caps (state file, briefs, handbacks, rulings, runbook, Python comment share). Keys:
  `rules_file` (default `RULES.md`, the numbered rules), `caps` (a `glob` and its measures: words, lines, line_chars,
  dated_lines, first_line_words, section_words, rules, restated, missing_rules_pointer, read_whole_lines and _words; for
  Python function_lines, comment_share, dated_comments, parse_errors), `ratchet`, `exclude`, `no_hand_writes` (script-made
  folders), `closed` (nothing added), and the totals `events_max_bytes` (of `events_file`, default `state/events.jsonl`) and `live_notes_words`. An old flat file still
  reads.
- No doc restates a rule of the rules file word for word (a pointer names its number); the rules file has its own
  `rules` count cap. A file over a cap is listed in `ratchet` with its numbers and may only shrink; an unlisted one may
  not pass a cap. `--tighten` lowers the ratchet after a cut and never raises it.
- Limits only tighten: a limits file that raises or drops a cap, adds an `exclude` or a ratchet entry, raises a listed
  number or a total, drops a `no_hand_writes` or `closed` entry or moves `rules_file` is refused wherever it is written.
- Four ways in, none optional: the write hook (`--hook`, PreToolUse Write|Edit: refuses a write over a cap, a
  listed offender growing, a restated rule, Python that does not parse, a loosened limits file, an Edit it cannot replay;
  any failure to judge refuses too); the session-start print of the rules file; the push step (`--tree DIR --base REF`,
  run by `finish.py` after the static checks: each changed file is judged against its text at REF by REF's own limits and
  rules, so a push never loosens what judges it; deleting or renaming the limits file or the rules file is refused;
  every doc is rechecked when the rules file changes; a project's first limits file is judged by itself); the full scan
  (`fleet_beat.py` runs `brevity_check.py --root <harness home>`, exit 1 and `BREVITY` lines on a breach).
- Writes through Bash skip the hook; the push step and the scan catch them. A rule is caught copied verbatim, not reworded.

## Hooks and always-current skills (dev-setup)
- Every skill's first step runs `dev-setup/scripts/check_skills.py` (`--force` reinstalls at the same version): one
  `git ls-remote` against the repo head (short timeout, no prompt), a reinstall of the skills and subagents when the
  head differs, one printed line. On UPDATED, re-read the SKILL.md you are running; failing or offline, carry on. So the scripts a project runs from the installed skills (this folder's included) are current at every
  skill start; a running harness picks a new version at its next start.
- `dev-setup/scripts/install_hooks.py` merges two hooks into `~/.claude/settings.json` (`CLAUDE_CONFIG_DIR` moves it)
  and nothing else, in place (the file may be hard-linked across accounts), twice over safely: SessionStart runs
  `check_skills.py` and then `brevity_check.py --session-start` (prints the project's rules file when it has one);
  PreToolUse Write|Edit runs `brevity_check.py --hook` (silent in a project with no `brevity_budget.json`), with
  `onFailure: "block"` so a crash, a timeout or a missing script blocks the write, never lets it through; the check's
  hook may run as long as a clone takes (`check_skills.MAX_SECONDS`). `permissions.py` merges its guard hooks through
  the same merger (`install_hooks.merge`). It pipe-tests
  the hook first and refuses a settings file it cannot parse. Cloud sessions never read a user settings file: their
  limits are the push step.

## Operations
- `harness.lock`: a holder positively gone is dead at once (a failed probe is no evidence); an age limit catches a hung
  holder; the takeover moves the file aside and restores it if it changed; the holder's start time beside its pid
  catches a reused pid; a failed taker removes its empty lock; a long holder marks progress by touching its lock.
- A watchdog every 5 min restarts the verifier, the native verifier and the collector when gone and guards disk
  (prune below a free-space floor, an alarm below a lower one). Shipped:
  `keepalive.py --home <home>` (an unknown probe is no evidence), scheduled by `schtasks /Create /SC MINUTE /MO 5`
  (`pythonw.exe`) or cron `*/5`. Specified: it stops a long job only after 60 min with no progress mark; a manager
  restarts or stops a process by dropping `restart-<name>` or `stop-<name>`, only between approval runs, never
  mid-gate or mid-revert; audit a harness change first. A stop confirms each process is gone and alarms on a
  survivor, never logs "stopped" unchecked.
- A build killed mid-link leaves damaged files (toolchain "damaged file" errors are infrastructure, not the push's):
  the worker deletes exactly the named file inside its own target (never through a link) and builds again, a bounded
  number of times; the same file named twice stays red. Kill no build on a guess: a failed ref listing is unknown,
  never "gate closed", and a worker claims no more shards of a gate it has reported red. Specified.
- Never `Start-Process` or `Popen` from an agent shell: every background job is windowless and detached. Restart and
  kill act only on their own pid file's tree.
- Every build target hangs off one root set by one setting. Selection reads git objects, never a slow disk's tree. A
  cargo step has a bounded wait that fails loudly naming the stage (no CPU progress for 20 min). Feature flags are
  state files read each cycle. A script cannot create cloud sessions.

## Measure before claiming speed
- The one bar: fixes `verified` per wall-clock hour, beside send-backs, reverts, holds and escapes. Report only
  measured rates (an estimate is labelled as one), never agents busy or pushes made.
- Log per-phase times for every landed fix as events (claim, code done, land sent, pushed, on `main`, `verified`);
  find the slowest phase from them before tuning anything, tune one thing at a time and keep it only if the measured
  rate rose.
- `fleet_beat.py` raises SCALING (`beat_alarms.scaling`) when verified pushes per running session-hour fall under
  0.3, or `verified` stands still over an hour while pushes wait, and LOST-WORK (`beat_alarms.lost_work`) when over a
  fifth of a lane's sessions end with nothing landed and no reason. The manager names the design cause and fixes it,
  or brings the structural fix to the owner; patching the stall in front of it is not an answer. Before naming any
  cause, follow one real task from claim to landing.
- Every session ends landed, sent back with a reason, blocked with a typed reason (never counted lost), or silent; an
  end with no record is a bug to fix first. Causes, most common first: one shared approval line (give each system its
  own line and plan files over one core line that owns the shared code, the duplicate check still over the whole
  tree); supply (tasks parked on rulings or on other tasks: count them every beat, then split them by class as
  "Hourly batches" says); waits between systems (a dependency on a row not yet verified costs a full approval per
  level).
- The owner's card (the devping skill) counts the whole platform (every planned row, roadmap rows not yet in the plan,
  any separate track, each once) and survives re-planning: done counts the plan's packets plus the older packets their
  `replaces` cells absorb; the rate counts every fix push on main; open problems come from the class gates' own counts
  (the day-one baseline, marked not measured, until the gate lands; never 0).
- One function owns "is a roadmap row open" (closed once the plan holds its id or its lettered parts, its cell says
  where it went, or a ruling holds it); the card's adapter (the devping skill's `stats_example.py`) owns it, and a
  planner that also lists roadmap rows calls the same function, never a second test.
