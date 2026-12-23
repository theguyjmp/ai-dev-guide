---
name: all-at-once
description: The default fast way to build a planned project with many agents (a new app from dev-plan, or a rebuild from overhaul-plan) - freeze the contracts, code every task at once (one agent per task, its own branch), combine, build, one blind review, then fix rounds until clean. Use when the owner says "start the build", "resume the build", "build the new app", "build it all at once", "all-at-once", "run the builders", or wants planned rows built fast.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# all-at-once

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).

Code every remaining task at once, then combine and build once, then fix everything in one batch, and repeat until
clean. Nothing builds the product until every task is coded; main does not move before the combine. Git is the
safety net: a tag before every combine.

This is the default build path. It replaces, for building planned rows: overhaul-build's drive.py loop (one function
at a time) and fleet-train's merge-first train (rows landing one by one). Those skills stay the owners of the shared
engine scripts (quality checks, index, rules gate, cloud kit) this path uses.

## Inputs
- A planned repo: spec/FUNCTIONS.md, an acyclic spec/ARCHITECTURE.md, failing acceptance tests through the public
  entry. From dev-plan: `py -3 ~/.claude/skills/dev-plan/scripts/fresh_check.py <repo>` reports 0 misses. From
  overhaul-plan: PLAN OK. Either missing: stop, the plan skill finishes first.
- LATER rows are not in FUNCTIONS.md and are never briefed; one becomes a task only after the owner says now.
- Acceptance that drives the real keyboard, mouse or windows runs only on a machine nobody is using.
- **Which engine.** This skill decides it. The project has a driver with the doors in references/steps.md "Driver
  doors": run this skill. No driver and a small run (about 20 rows or fewer, one machine, every new project from
  dev-plan of that size): run these same five steps from the main chat with the scripts below, as references/steps.md
  "Small run" says. A bigger run with no driver ports one first. Only a build already running on drive.py state
  (`.overhaul/state.json`) finishes on overhaul-build's drive.py loop.

## The five steps (details: references/steps.md)
1. **Contracts.** Every module's public shape (types, signatures, typed `not_built` stubs) is written from
   ARCHITECTURE and FUNCTIONS with no new logic, passes the product's own gate tests and the script checks, then a
   fresh pre-check, is frozen into a snapshot, and passed by a blind check. Past this step a changed public shape is
   refused until a reopen, which freezes only the tasks it touches.
2. **Code every task at once.** Every remaining task launches together: one agent per task, each on its own branch
   from its start, briefed for the host it really runs on, from the last pushed contracts head that passes the script
   checks (never waiting for a re-check). Capacity caps bound how many run at once; spec deps never hold a launch.
   A task is coded in full against the other tasks' stubs and handed back done with its typed waits.
3. **Combine and build.** Merge every branch into one (tag first); build and test per module, so one broken module
   never hides the others. Each owner's body replaces its stub, so the waits' tests run for real; a stub left fails.
4. **One blind review.** A fresh reviewer checks the combined code for copies, wrong ownership and weak foundations;
   P0 findings are fixed first.
5. **Fix rounds.** One report lists every failure matched to its task; one agent per failure, all at once; a shared
   cause is fixed once. Rounds are capped; a failure that survives two rounds gets a root-cause agent.

## Roles
| Role | Does | Never |
|---|---|---|
| Driver (a script) | run state, briefs, launch stamps, the push gate, merges, layers, step exits | judge inside its lock |
| Manager (the main chat) | launches, rulings, reopens, the beat, the card | write product code; run a step exit while lanes hold the lock |
| Coder (one per task) | its task's files only, red-first tests, hand-back | edit another task's file; copy another task's logic |
| Cloud lead | starts one subagent per brief in its batch, prints `brief|branch|sha` | change a brief |
| Blind checker | reads only its brief and the code refs; writes a verdict, P0 first | see the manager's conclusion |

## Rules
- One owner per file at every moment; a successor stacks on a handed-back owner's tip [by the driver's one-owner check on diffs; references/owners-stack.md].
- Layers come from the spec deps only, never git history or a ledger; they never hold a launch [by `scripts/layers.py`, `stack.table_layers`].
- Every remaining task launches at once, from the last pushed contracts head that passes the script checks [by the driver's brief door; `refresh`].
- Contracts pass the product's own gate tests before any blind check, cached per sha, outside the lock [by the driver's contracts check; `scripts/gates.py`].
- Contracts add no logic; a stub refuses `not_built`, never panics [by the driver's body check; `scripts/body_check.py` (Python); references/steps.md "Body rule"].
- A size cap is never raised: an oversized module splits at contracts along row ownership [by the gate tests; references/steps.md "Splits"].
- A harness merge settles each conflict block and publishes only what compiles [by the driver's merge door; `refresh --redo`].
- A test run with no progress over its process tree is red `Hung` with its test names [by the driver's one test runner; `scripts/testrun.py`].
- A task joins a running run only by `add-row`, plan-checked and atomic, fix-round rows included [by the driver's add-row door].
- Every coder, fixer and mover searches the index before its first new public item, or is refused by name [by the driver's `searched` check; overhaul-build references/search.md].
- A missing shared step is a lift (`<file>::<fn>`) handed back, never a copy, not even a stand-in [by the push gate's near-copy check].
- The contract stub is the only placeholder: a task red only inside another row's stub is done with typed waits (row, file, symbol, tests), never blocked, relaunched or mocked [by `scripts/body_check.py --row`; references/steps.md "Placeholders"].
- The combined tree holds each file at its final owner's tip, never an older copy or stub, and no other tip holds code there that its owner never had; a pure file move is a step after the combine [by `scripts/owners.py`; references/owners-stack.md].
- The combine waits for no tip's compile: one never compiled is counted as answered by the combined build, a red one refuses; that build keeps going past a red package, and the run ends with no error open [by the driver's build report; references/steps.md "Combine and build"].
- No stub and no open wait survives the combine; the owner's body resolves a wait with no caller edit, and only a test still red becomes a fix item [by `scripts/body_check.py --left`].
- A reopen never stops the run: only tasks whose files, tests, spec row or used shapes the change touches wait; `refresh` is per task, never a barrier [by the driver's brief door; references/steps.md "Reopen"].
- Launchable tasks and free slots with no launch for 10 minutes is an alarm naming the cause [by `scripts/card.py`].
- Contract gaps found while coding go to one list and are reopened in one batch, never one at a time [by references/steps.md "Reopen"].
- The push gate checks contracts first: a tip missing the frozen head is refused fast, before any long check [by the driver's push gate].
- A done is judged once per tip, in parallel, outside the driver's lock; reads never judge [by the driver's judge door].
- Move rows (a planned move or removal of frozen items) run last, stacked on every owner and caller of what they move [by `layers.py --last`].
- Rulings are numbered, appended, never edited, and quoted by number in briefs [by `scripts/rulings.py check`].
- Done means every gate green at the pushed tip, a red inside a typed wait's stub aside; blocked-on is only for a wrong or missing shape or a lift, and is never done [by `scripts/card.py`].
- Never loosen a check to get green; a check that is wrong is fixed at its cause with a test [by review].

## Scripts
| Script | Does |
|---|---|
| `scripts/layers.py <FUNCTIONS.md> [--rows] [--met] [--last]` | each run row's layer, root or stacked, the rows it stacks on (JSON); exit 2 names a deps loop |
| `scripts/owners.py --repo R --base B [--combined C]` | each listed file has one final owner, no other tip's code is missing from it; with `--combined`, the tree holds that owner's copy: names each file and rows, exit 1 |
| `scripts/rulings.py add/quote/check` | the run's rulings file: next number, quote for a brief, append-only check against a git base |
| `scripts/gates.py --repo R` | the product's own gate tests (every whole-tree overhaul.toml command) on a clean head, through testrun, cached per sha, fail closed when none ran |
| `scripts/body_check.py --repo R --base B` | the body rule on the contracts diff (Python): stubs, trivial, wiring, owned, moved pass; logic is a finding; another language exits 2. `--row F01`: a hand-back's own stubs and typed waits. `--left`: the combined tree's stubs left, waits open or resolved, tests to rerun |
| `scripts/testrun.py -- <cmd>` | the one test runner: no output and no CPU over the process tree for the stall limit, or past the wall cap, kills the tree by PID and prints `HUNG` |
| `scripts/card.py <run-state.json>` | the devping stats adapter: done vs blocked-on vs coding vs not launched, the hand-back rate, a hand-back stall and a launch stall alert |

Requires: the overhaul-build skill installed beside this one; scripts/ import its `fntable.py` (the one FUNCTIONS reader) and `stack.py` (the one dep-state owner: `table_layers`).

The driver itself is the project's, on the fleet-train harness, built to the doors in references/steps.md "Driver
doors"; a generic driver is not shipped here yet.

## References
| File | Read it when |
|---|---|
| references/steps.md | before each step: contracts, gate tests, body rule, splits, pre-check, freeze, blind check, reopen, code step, test runner, combine, review, fix rounds, driver doors |
| references/owners-stack.md | a task needs a file another task owns, a tip conflicts, a lift, a move row, a root mark |
| references/row-brief.md | writing a coder's brief (the template and its manager lines) |
| references/manager.md | running the run: the beat, the backup manager, cloud batches, the judge, the card, machine limits, environment gaps |
| CHANGELOG.md | what the pilot run measured, and what is specified but not yet measured |

## Run
1. Inputs pass (above). Write the capacity file (references/manager.md "Machine limits").
2. Contracts: a contracts lead writes the shapes in batches; gate tests and script checks; pre-check; freeze; blind
   check; fix until PASS.
3. `py -3 scripts/layers.py spec/FUNCTIONS.md` -> state (each row's start); brief every remaining task at once, from
   the last pushed contracts head that passes the script checks; cloud leads take batches of 6.
4. Every beat: references/manager.md. Every new ruling: `rulings.py add`, then quote it in the briefs it changes.
5. Every task handed back: combine (tag first), build, blind review, fix rounds until clean.
6. Finish: the owner's proof-check as overhaul-build's Exit 0 says (dev-plan projects: no difference report).
