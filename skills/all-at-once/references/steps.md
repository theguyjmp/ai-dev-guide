# all-at-once: the five steps in detail

## 1. Contracts
Every module's public shape is fixed before any coding, so parallel agents code against interfaces that do not move.

- **Who writes them.** A contracts lead (cloud or local) splits the modules into groups and starts one writer per
  group; each first searches for an existing owner (overhaul-build references/search.md), then writes types,
  signatures and stubs from ARCHITECTURE and FUNCTIONS, runs the compile check and pushes
  to the run's contracts branch. The lead merges the groups.
- **Stub or marker (one of the two per run row).** A stub fixes a public shape: the signature and a typed body that
  refuses with `not_built("<row>")`. A row whose spec text names a public fn, type, field, variant or module absent at
  the run's base gets a stub of it, in a file only that row lists, even when the item was declared elsewhere. A row
  naming none (pure wiring, a registration, a planned move, a removal, new behaviour inside an existing item) has no
  new shape: its contract is its acceptance tests, its files cell and the frozen signatures of the items it changes,
  and its marker is an ignored plan test `todo!("<row>")` in a file it lists. A run row with neither fails the check.
- **Stub rules (mechanical).** A stub holds only its refusal behind a guard for the empty case: no loop, `mut` or
  `?` outside the refusal's arguments (real work at contracts is work done twice). One file never holds two rows'
  stubs unless one calls the other through a named seam. A stub whose refusal names no row fails closed. A stub is a
  typed `not_built` refusal, never a panic (`todo!`, `unimplemented!`): a frozen fn that cannot refuse gets a
  `Result` in its frozen signature, or an owner pointer (below) if it must stay live.
- **Body rule (no new logic at contracts).** The driver classes every new or changed fn body in the contracts diff:
  - `stub`: a `not_built` refusal (a moved stub stays a stub);
  - `ripple`: an edit the new shapes force (a type, a signature, a path rewrite naming the same resolved item);
  - `wiring`: a base body whose changed lines only add calls to stubs this diff declares, or a dispatch whose every
    arm only calls a stub or an existing item;
  - `owned`: logic that must stay live (finished rows or the main path need it), cleared only by an owner pointer
    beside it, `// plan-test: <row>::<test fn>`; the driver checks that the row is a run row holding the file and
    that the test exists and is the row's;
  - `moved`: a body equal to a base fn's at another path once paths are compared by resolved item (module, crate
    and import prefixes, layout ignored), never by name luck;
  - `test`: test-only code (`#[cfg(test)]`, or a test-fixture feature only tests use); product fns never hide there;
  - anything else is a `finding`. A new fn is a stub or trivial (a field getter or setter, a match mapper of
    literal arms with no calls, a dispatch as in `wiring`); a computation, loop, data condition or I/O is a finding.
    The spec never excuses a body diff: the logic moves behind its owning row's stub, or reverts to base.
- **Gate tests.** Before any pre-check or blind check, the driver runs the product's own gate tests (rule tests and
  shrink-only ratchets: size caps, name tables, lists that may only shrink) on the candidate head. A red one fails
  the contracts check with its names and is fixed in code, never by growing a list or raising a cap. Run outside
  the driver's lock (taken only to record), cached per (head sha, gate code version), recorded only if the head did
  not move meanwhile; a run where none of the gate tests ran fails closed.
- **Splits.** A size cap (file, folder, module) is never raised. A module over its cap splits now, before code lands,
  along a seam that follows row ownership: a file only one side's rows list moves to that side, so every planned row
  stays in one module; a row whose files truly span both becomes one sub-row per module with a dep edge (`add-row`),
  a last resort. One mover script applies one mapping file to the code, the spec, the claims and the gives (a module
  root maps to the new root); callers reach a moved item by its new module's own path, never through a re-export in
  the old one. Done rows keep every file they list: they never build again (plan_validate holds only unproven rows to
  one module's Paths).
- **Shared steps get one owner now.** Each step two or more rows' code will share (a verb skeleton, a typed-member
  read or write, a shared preamble) gets one owner row and a public stub here, in a file no other row owns. This is
  what stops copies later: a coder that meets the step calls it instead of writing it.
- **Row cycles.** The rows' graph (spec deps plus calls into another row's stub file) must be acyclic; a cycle is
  printed with each edge's reason and cut in the plan.
- **Already met.** A row whose acceptance tests pass at the contracts head is met: that run is its evidence, with no
  stub and no code. A listed row whose test fails there comes off the list and gets a stub (no loosening).
- **Planned move or removal.** A row whose spec names a move or removal of frozen items runs last, stacked on every
  owner and caller of those files, and passes the frozen check only by exact mapping: every snapshot item missing at
  its tip maps to an item with an equal signature hash at the spec-named path, the named removals are the only
  removals, nothing else differs. No re-export shims.
- **Freeze.** The snapshot (every public item and its signature hash, schema-versioned) is committed on the contracts
  branch; the step passes only while it is current.
- **Pre-check.** Before the official blind check, a fresh blind pre-reviewer (the same prompt, refs only) reads the
  candidate head; its findings are fixed first, so a failed official check costs one fix, not a round.
- **Blind check.** A fresh agent gets a brief of the check prompt plus code refs only (the driver records its digest)
  and writes a verdict naming that digest, findings P0 first. Any P0 or P1: fix, refreeze, and a new blind checker on
  the new head (never the same one). The pilot needed more than ten rounds; each round's class of finding became a script check
  so it never came back.

### Placeholders (typed waits)
The contract stub is the only placeholder: the real signature and a typed `not_built` refusal naming its owner. A task
codes all of its work against it: no fake data, no local copy, no mock in product code, no own stub left.
- **Hand-back.** A task whose only reds stop inside other rows' stubs hands back done with one typed wait per stub:
  `{"row": owner, "file": path, "symbol": fn, "tests": [its own acceptance tests red until then]}`. The claim is
  checked, never trusted: the stub is on the frozen contracts and is that owner's, the tests are the task's, and they
  stop there. It is never relaunched for it.
- **Update.** The owner's body replaces the stub at the combine; no caller changes. The build then reads the stubs
  left: a wait whose stub is gone is resolved and exactly its tests are rerun, a red one becoming a fix item; a stub
  left is its owner's failure, and a test behind it is held under that failure, no fix item of its own.
- **End.** The final check fails on any stub or open wait left, and on a build that never looked.

### Reopen (contract gaps)
Past step 1 a changed public shape is refused, naming the item, until the manager reopens contracts with a reason.
A coder that finds a missing or wrong shape never works around it: the stub stays `not_built`, the gap goes into the
run's contract-gaps list (one line: the shape, who needs it, why) and the row hands back `BLOCKED-ON contracts`.
The manager reopens once for many gaps (at a quiet point, or when several have piled up), on a prepared next-contracts
branch: fix every gap, gate tests, pre-check, freeze, blind check, then one re-port list of the rows whose tips
lack the new head. Every reopen costs a full re-judge of every tip, so one gap at a time is the slow path.
A reopen never stops the run. The driver keeps the last frozen head and briefs, merges and judges against it while the
new one is checked. Only a task the change touches waits: a file or test it lists, its spec row, or a changed or
removed item its files name; each is named with the cause. The new head is frozen once green and pushed, and each tip
takes it at its own next brief, its judge or the combine (`refresh` of that tip), never by a sweep others wait for.

## 2. Code every task at once
- One agent per task, own branch, own worktree, own build target. The brief (references/row-brief.md) is bound to
  the host the agent really runs on: the launch gets a token, and the agent's first commit stamps it with a hash of
  the machine (never its name) and the cloud marker. A launch whose stamp is missing, foreign or on another host is
  refused at the next fetch.
- Capacity is per host, summed (references/manager.md "Machine limits"); a launch past the cap is queued, never
  relabelled to a host with room.
- **All at once.** Every remaining task is briefed in this one step and launched together, up to capacity (queued
  past it). Spec deps never hold a launch; they order the combine and fix rounds. Waves are not launch gates;
  the one exception is a move row, which waits for what it moves (references/owners-stack.md).
- **Start.** A root starts on the contracts head; a row stacks only on owners' tips already handed back
  (references/owners-stack.md), else it starts on the frozen contracts and codes against the open rows' stubs ("Placeholders").
- **Early start.** Coding never waits for a contracts re-check: at contracts, tasks are briefed from the last pushed
  contracts head that passes the script checks (the sha recorded in the brief and the launch event). Gates are
  unchanged; `refresh` brings in the final contracts.
- Hand-back states: done (every gate green at the pushed tip, its typed waits aside), blocked-on (`contracts` or a
  lift `<file>::<fn>`), and refusals (busy, dirty, push refused).
- **Launch stall.** Launchable tasks and free slots with no launch for 10 minutes is an alarm with the cause (the last
  refusal's own words); the run state's `capacity`, `launches` and `hold` feed it (`scripts/card.py`).
- **One test runner.** Every test run (push gate, judge, gate tests, combine build) goes through the driver's one
  runner: a run with no CPU over its whole process tree and no output for the stall limit (default 300 s), or past
  its wall cap, is killed by PID and is red `Hung` with its test names (those with no result line, and those that
  hang again alone in one-thread reruns). A parent idle while a child works is no hang; a hung run is never cached.
- **Test commands.** Every door that runs a test by id builds the command through one owner, which knows how the
  project groups test files into targets. A run that matched no test, or did not compile, is its own outcome with its
  output kept, never a red and never a pass.
- **Push gate (the driver's, per tip, once per tip+base+gate code).** Contracts first: a tip that lacks the frozen
  head is refused at once with one line, before any long check. Then the frozen-shape check, rules, tags (8-20 search
  tags per public item), leaks, near copies, in parallel gates bounded by the host's CPUs and RAM. A coded tip is
  not compiled for the combine: a red verdict it already has refuses, none is printed and counted as "answered by the
  combined build". Fix branches are compiled. A compile timeout is no verdict and is never cached.
- **Judge.** A done is judged once per tip, in parallel, outside the driver's lock, which it takes only to record each
  verdict. Status reads never judge. A near copy refuses the done and relaunches it with the copies and the index's
  find hits. A tip carrying another task's agent files is refused.
- **Exit.** When every task branch has work: one fetch (fast-forward only), the push layer, the script checks, then
  the blind agent checks. Nothing is merged before they pass.

## 3. Combine and build
Tag, then merge every branch into one. Each file's edits come in as one line (owner before successor), and
each file is its final owner's copy (references/owners-stack.md "The combine keeps the final owner's file"). Pure file
moves come after it, in their own round. Build and test per module, then judge the stubs left and the waits ("Placeholders"). The plan check runs once on the combined tree;
each new problem becomes a failure of the rows whose files or ids it names. Cross-task near copies found on the
combined tree become failures holding both sides' owners. A bad combine rolls back to the tag.
The build compiles the whole combined tree, every target, with the compiler's keep-going option: each error, and each
lint warning (dead code shows only once the code is joined), is a failure of its file's final owner, all from one pass.
Warnings never fail a package there, or they would hide every package behind it; a package behind a compile error is
reached by the next build, so the failure names what was not built. A run that fails and names no file is a failure too.
A removal the spec plans and nobody did is one more. The run cannot end while one is open, or on a report with no compile.
- **Compile first.** On a tree that does not compile no test and no lint runs: every one would be red for the same few
  lines. The report is the compile errors alone and says how many tests were not run.
- **Few test calls.** Build every test binary first, one after another (runs that wait on the build tool's lock look
  hung), then run one binary's tests in one call, calls side by side in a set share of the CPUs. A shared call proves a
  test only when its count says each one ran; a red, a crash or a hang is judged alone, by the test's own command.
- **One checkout, one build target**, the target named after the checkout by the code that makes the build's
  environment. Build tools go by file times: in a target two checkouts share, the second links the first's older code,
  and red and green are both worthless. A red binary build prints its first error and whose fault it is: the code's, or
  the machine's (memory, disk), which is tried once more and then gives no verdict.
- **A near copy no tip can cure in its own files** is held by name: both functions, a reason, only a pair the row's own
  verdict names. It is an open failure from the first build and is counted in status; a pair nobody named still refuses.

## 4. One blind review
A fresh reviewer checks the combined code for copies, wrong ownership and weak foundations. While a P0 finding is
open, a fix round lists only P0 findings and holds the rest.
A combined tree that does not compile goes on to the fix rounds with the review owed: typed in the run state, printed by
status and next, asked on the first head that compiles. The fix step cannot end without its verdict.

## 5. Fix rounds
One report lists every failure matched to its task. One agent per failure, all at once, one owner per file as in
step 2; failures that share a cause are fixed once at that cause. No file is in two briefs of a round: failures whose
rows finally own one file (moves and compile errors: that list one) share a brief, or the second would never start. On a
tree that does not compile the round is the compile errors alone, a brief a file. Build again. Rounds are capped; a failure that
survives two rounds gets a root-cause agent. A round's new rows join through `add-row`, as any other row. Steps 3-5
are specified here but not yet measured (CHANGELOG.md).

## Checks: two layers
| Item | First layer (refused when it happens) | Second layer (the step exit, script + blind agent) |
|---|---|---|
| contracts | frozen-shape check at each push | gate tests, body rule, stubs/markers, row cycles, freeze current; after step 1 |
| one owner per file | file claims at each claim | changed files from each base: outside its files, or two coders off one line |
| search before writing | - | near copies; each coder's, fixer's and mover's own SEARCH event before its first new public item (overhaul-build references/search.md) |
| tags | at each push | every public item tagged |
| push checks | the push gate at each fetch | leaks |
| capacity | at each launch | after the code step opens |
| combine and build | - | merged, built per module, tag present, no stub or open wait left |
| spec tests, fix rounds, root cause | - | after each fix round |

## Driver doors
| Door | Does |
|---|---|
| start | a run: one task per open row, its base, its trace dir |
| brief --task T --host H / --next N | claims the task's files, writes its brief and token (at contracts: from the last pushed head that passes the script checks); queued past the cap |
| run-local --next N | briefs and starts headless agents on the driver's host, detached, below-normal priority |
| next | fetch, then the step's exit checks (gate tests first, cached per sha, outside the lock); writes agent-check briefs; moves the step on a PASS |
| refresh [--redo] | merges the current contracts head into every handed-back tip lacking it, compile-checked; `--redo` rewinds a broken harness merge to the row's own work |
| add-row --patch P | adds rows to a running run from a spec patch: plan-checked, then its tasks, branches, claims and test stubs registered in one atomic step |
| judge | judges every done tip with no verdict, outside the lock |
| give T F --why / give --remove | the one door that adds a file to a task (or removes one at contracts) |
| restack --task T --onto A,B / --auto | records owners' tips a task merged; a dry run until `--apply` |
| root T [--at SHA] / root --clear T | marks a root's start at its own tip (or a named sha); clears a wrong mark |
| waits [--prove] [--apply] | lists blocked-on hand-backs that are really typed waits (its tests run, each red stopping in a named stub) and records them done; real problems are their own list |
| reopen --why | back to the contracts step; untouched tasks keep launching from the last frozen head |
| combine, build, round | steps 3-5 |
| status | the task split, queued launches, unjudged tips (read only) |

## Small run (no driver: about 20 rows or fewer, one machine)
The main chat is the driver; git tags are the run state; the scripts are the checks. No capacity file, beat, card,
dispatcher or cloud lead. Measured on a 7-row CLI: plan commit to clean combine in about 15 minutes.
1. **Contracts.** From dev-plan the plan commit already holds every stub: start there. Add what the stubs leave open,
   in one commit: the entry dispatch's handler contract (how a command registers its handler and returns its exit
   code), every step two rows share (input parsing, formatting, a shared type alias) as one owner's public stub, and
   any type both a table and its reader import (its own file, so no import cycle). Then
   `py -3 <all-at-once>/scripts/gates.py --repo R` (GATES PASS), `py -3 <all-at-once>/scripts/body_check.py --repo R
   --base <plan commit>~1` (BODY OK), and tag `contracts`.
2. **Blind check and code, at once.** One `git worktree add -b row/<id> <R>-wt/<id> contracts` per row (one bash
   loop), then ONE message: one Agent per row (references/row-brief.md "Small run briefs", filled in, never rewritten)
   plus the blind contracts checker (same file). A row whose acceptance fails only in
   another row's stub is done: it commits `.waits/<row>.json` and passes `body_check.py --repo R --base contracts
   --row <row> --head row/<row>` (WAITS OK).
3. **Reopen once.** The checker's findings and every `BLOCKED-ON contracts` go into one contracts commit; re-run
   gates.py and body_check.py, retag `contracts`, `git merge contracts` into every row branch, and relaunch only the
   rows the new shapes change (a merge conflict goes to its row's agent). The other rows keep coding meanwhile.
4. **Combine.** `git tag pre-combine`, `owners.py --repo R --base contracts` (OK: one final owner per file, no other tip's code left behind), then
   `git merge row/<id>` in `layers.py` order, then `owners.py ... --combined HEAD` (OK: no file reverted); `gates.py`, then the full
   tests through `testrun.py -- <test command over tests/>`, then `body_check.py --repo R --left` (LEFT OK: no stub
   left; a `RERUN` test still red is a failure, a `STUB` is its owner's); delete `.waits/`; tag `combined`. A bad combine resets to the tag.
5. **Review and fix rounds, at once.** One blind reviewer reads tag `combined` while round 1 fixes the combine's
   failures: one agent per failure, one per shared cause, one agent for failures that touch the same file. Review
   findings form the next round (P0 first). Every round ends with gates.py and the full tests green.
6. **Proof-check.** overhaul-build's Exit 0 (references/proof-check.md) by one background Agent whose prompt ends
   `, only F01, F02, ...` with every row id (a small run has no land.py, so FUNCTIONS still says planned); every
   function REAL ends the build.
