# all-at-once changelog

## 2026-12-23: the way from coded to built
- No restack before the combine, and the one-owner check asks the combine's plan, so tips that lag an owner's last
  commit hold nothing. On the pilot it was 26,116 refused lines, all but 18 files' worth already settled.
- Compile first: no test runs on a tree that does not compile, the review is owed until one does, and such a round is
  the compile errors alone. No file is in two briefs of a round.
- Tests run in few calls, a doubt alone: 393 commands became 39 on the pilot. `owners.py` reads each tip's tree once.
- A build target belongs to one checkout: a rehearsal in a shared one was red on code its tree did not have.
- A near copy a tip cannot cure alone is held by name for the first fix round, printed and counted, never waved through.

## 2026-12-22: every writer searches first, fix rounds included
- One text says how to search: overhaul-build references/search.md; every writer's brief points to it.
- The driver's `searched` check judges fixers, movers and fix branches nobody briefed before a fix round's combine;
  an earlier round's search on the same failure no longer counts.

## 2026-12-22: the combine keeps the final owner's file
Hand merges put contracts stubs back over finished code in dozens of tips, and git merged that with no conflict.
- A file is its final owner's copy; an owner lacking a predecessor's work refuses, both named; `scripts/owners.py`
  checks the real combined tree. A pure file move is a step after the combine.
- Code a task wired into a file it does not list, which the owner never held, is named before the combine.
- With every other row accepted, all given lifts are held for the first fix round.
- The combine waits for no tip's compile; the combined build compiles all code together and lists every error at once.

## 2026-12-22: nothing waits for another task
The pilot's coding stood still for about 16 hours: a contracts reopen refused every brief, dozens of coded tasks
sat blocked-on another row's stub waiting to be relaunched, and tips were refreshed in one sweep before launches.
- The contract stub is the only placeholder. A task coded against one is done with typed waits (row, file, symbol,
  tests), checked at hand-back (`body_check.py --row`) and after the combine (`body_check.py --left`).
- A reopen holds only the tasks its change touches; the rest launch from the last frozen head. Refresh is per task.
- `card.py` alarms on a launch stall: tasks to launch, free slots, no launch for 10 minutes, with the cause.

## 2026-12-22: contracts that pass their own gates, and launches that never wait
From the pilot run's contracts step and its first day of code:
- A blind check failed on product gate tests (shrink-only ratchets) the contracts check never ran: the contracts step
  runs the product's gate tests first, cached per head sha, outside the lock.
- New logic slipped into contracts as edits to base bodies: the body rule classes every changed body (stub, ripple,
  wiring, owned by an owner pointer to a real test, moved by resolved item, test), else a finding; stubs refuse
  `not_built`, never panic.
- Modules went over their size caps at contracts: caps are never raised; the module splits at
  contracts along row ownership, by one mover script over code, spec, claims and gives; done rows keep their files.
- Lanes waited for each contracts re-check and for dependency waves: every remaining task launches at once, briefed
  from the last pushed contracts head that passes the script checks; `refresh` merges later heads in.
- A harness contracts merge published code that did not compile: per-block resolution, a use-block union, a compile
  check before publishing, and `refresh --redo` rewinding a broken merge to the row's own work.
- A hung test held a gate silently: one test runner, no progress over the whole process tree = red `Hung` with names.
- Row splits needed new tasks in a running run: `add-row`, plan-checked and atomic, also for fix-round rows.
- Each failed blind check cost a round: a fresh blind pre-check reads the candidate head first.

Specified here, not shipped as scripts: the gate-tests door, the body classifier, the mover, `refresh --redo`,
`add-row` and the test runner are the project driver's (references/steps.md "Driver doors").

## 2026-12-21: the skill (from the pilot project's run)
The pilot project moved from one-function-at-a-time landing (overhaul-build's drive.py, then fleet-train's train)
to coding every remaining task at once against frozen contracts. This skill writes that path down generically and
makes it the default build path; dev-build points here, and overhaul-build and fleet-train keep their engine scripts.

Measured on the pilot (about 150 tasks, one desktop build host, a laptop, cloud sessions):
- Contracts: about 17,000 public items frozen in under a minute; more than ten blind check rounds before PASS. Each round's
  finding class (stubless rows, work inside stubs, row cycles, shapes named only in words) became a script check, so
  no class came back.
- Code step: local lanes plus cloud batches of 6; the build host was CPU-bound at about 9 local row builds at once.
- Not yet measured: combine, build, blind review and fix rounds (steps 3-5); the run was still in the code step.

What each failure taught (now rules in SKILL.md and the references):
- Layers from git history and a ledger laid rows as roots that ran on stubs and handed back blocked-on: layers come
  from the spec deps only (`stack.table_layers`).
- Lanes cut by module crossed stack chains and moved each other's code: one owner per file, the owners-stack, and a
  lane never moves another row's code.
- Rows copied a private step from another row's file as a stand-in: lifts (`needs-lift <file>::<fn>`), never copies.
- Tips pushed before a reopen all lacked the new contracts head and each took minutes to refuse: the push gate checks
  contracts first; stale tips get the contracts merged in automatically (owner side, typed hunk list, NEEDS-LIFT).
- Judging on every read held the driver's lock for hours: a done is judged once per tip, outside the lock.
- One reopen per gap re-judged every tip each time: gaps batch into one reopen.
- A backup manager ran `next` beside the main one when beats were over 20 minutes apart: keep beats under its
  threshold and touch its beat file.
- Builds at normal priority starved git and the cloud collector: builds run below normal.
- A native library missing on the cloud image made some acceptance unprovable there: those tests are proven locally.
- A dispatcher that wrote every brief before any batch idled the cloud: batches of 6 with incremental READY lines
  and a firer.

Shipped: `scripts/layers.py`, `scripts/rulings.py`, `scripts/card.py`, and `stack.layer_preds`/`layers`/
`table_layers` in overhaul-build's stack.py. The driver doors (references/steps.md) are the project's, on the
fleet-train harness, until a generic driver is ported.

## Small run, measured (2026-12-22 trial: a 7-row Python CLI, one laptop, no driver)
Plan commit to combine in 11 min: the blind contracts check (run beside the coders) found 2 P0 contract gaps (no
handler contract for the entry dispatch, no owner for value parsing) that the plan's stubs left open; one reopen
batch fixed every gap, 3 rows relaunched, all 7 rows combined in one pass; the combine found 2 failures (one shared
literal, one argparse bug), fixed in one round. Shipped from it: `scripts/gates.py`, `scripts/body_check.py`
(Python), `scripts/testrun.py`, and references/steps.md "Small run".
