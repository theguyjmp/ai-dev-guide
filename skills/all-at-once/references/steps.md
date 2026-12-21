# all-at-once: the five steps in detail

## 1. Contracts
Every module's public shape is fixed before any coding, so parallel agents code against interfaces that do not move.

- **Who writes them.** A contracts lead (cloud or local) splits the modules into groups and starts one writer per
  group; each writes types, signatures and stubs from ARCHITECTURE and FUNCTIONS, runs the compile check and pushes
  to the run's contracts branch. The lead merges the groups.
- **Stub or marker (one of the two per run row).** A stub fixes a public shape: the signature and a typed body that
  refuses with `not_built("<row>")`. A row whose spec text names a public fn, type, field, variant or module absent at
  the run's base gets a stub of it, in a file only that row lists, even when the item was declared elsewhere. A row
  naming none (pure wiring, a registration, a planned move, a removal, new behaviour inside an existing item) has no
  new shape: its contract is its acceptance tests, its files cell and the frozen signatures of the items it changes,
  and its marker is an ignored plan test `todo!("<row>")` in a file it lists. A run row with neither fails the check.
- **Stub rules (mechanical).** A stub holds only its refusal behind a guard for the empty case: no loop, `mut` or
  `?` outside the refusal's arguments (real work at contracts is work done twice). One file never holds two rows'
  stubs unless one calls the other through a named seam. A stub whose refusal names no row fails closed.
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
- **Blind check.** A fresh agent gets a brief of the check prompt plus code refs only (the driver records its digest)
  and writes a verdict naming that digest, findings P0 first. Any P0 or P1: fix, refreeze, and a new blind checker on
  the new head (never the same one). The pilot needed more than ten rounds; each round's class of finding became a script check
  so it never came back.

### Reopen (contract gaps)
Past step 1 a changed public shape is refused, naming the item, until the manager reopens contracts with a reason.
A coder that finds a missing or wrong shape never works around it: the stub stays `not_built`, the gap goes into the
run's contract-gaps list (one line: the shape, who needs it, why) and the row hands back `BLOCKED-ON contracts`.
The manager reopens once for many gaps (at a quiet point, or when several have piled up), on a prepared next-contracts
branch: fix every gap, freeze, blind check, then one re-port list of the rows whose tips lack the new head. Every
reopen costs a full re-judge of every tip, so one gap at a time is the slow path.

## 2. Code every task at once
- One agent per task, own branch, own worktree, own build target. The brief (references/row-brief.md) is bound to
  the host the agent really runs on: the launch gets a token, and the agent's first commit stamps it with a hash of
  the machine (never its name) and the cloud marker. A launch whose stamp is missing, foreign or on another host is
  refused at the next fetch.
- Capacity is per host, summed (references/manager.md "Machine limits"); a launch past the cap is queued, never
  relabelled to a host with room.
- Start: a layer-0 row (a root) starts on the contracts head; a stacked row on its predecessors' tips
  (references/owners-stack.md). Layers only order starts and merges; every task is briefed in this one step.
- A task whose acceptance fails only inside another open row's stub pushes its own code and tests and hands back
  `BLOCKED-ON <row>`; that is no failure before the combine.
- Hand-back states: done (every gate green at the pushed tip), blocked-on (a row, `contracts`, or a lift
  `<file>::<fn>`), waiting-on (a predecessor not yet on the contracts head), and refusals (busy, dirty, push refused).
- **Push gate (the driver's, per tip, once per tip+base+gate code).** Contracts first: a tip that lacks the frozen
  head is refused at once with one line, before any long check. Then the frozen-shape check, rules, tags (8-20 search
  tags per public item), leaks, near copies, and one compile of every tip in a shared target, in parallel gates
  bounded by the host's CPUs and RAM. A compile timeout is no verdict and is never cached.
- **Judge.** A done is judged once per tip, in parallel, outside the driver's lock, which it takes only to record each
  verdict. Status reads never judge. A near copy refuses the done and relaunches it with the copies and the index's
  find hits. A tip carrying another task's agent files is refused.
- **Exit.** When every task branch has work: one fetch (fast-forward only), the push layer, the script checks, then
  the blind agent checks. Nothing is merged before they pass.

## 3. Combine and build
Tag, then merge every branch into one. Each file's edits come in as one line (owner before successor), so the
owners-stack leaves no conflict to resolve. Build and test per module. The plan check runs once on the combined tree;
each new problem becomes a failure of the rows whose files or ids it names. Cross-task near copies found on the
combined tree become failures holding both sides' owners. A bad combine rolls back to the tag.

## 4. One blind review
A fresh reviewer checks the combined code for copies, wrong ownership and weak foundations. While a P0 finding is
open, a fix round lists only P0 findings and holds the rest.

## 5. Fix rounds
One report lists every failure matched to its task. One agent per failure, all at once, one owner per file as in
step 2; failures that share a cause are fixed once at that cause. Build again. Rounds are capped; a failure that
survives two rounds gets a root-cause agent. Steps 3-5 are specified here but not yet measured (CHANGELOG.md).

## Checks: two layers
| Item | First layer (refused when it happens) | Second layer (the step exit, script + blind agent) |
|---|---|---|
| contracts | frozen-shape check at each push | stubs/markers, row cycles, freeze current; after step 1 |
| one owner per file | file claims at each claim | changed files from each base: outside its files, or two coders off one line |
| search before writing | - | near copies; a SEARCH trace event before each new public item |
| tags | at each push | every public item tagged |
| push checks | the push gate at each fetch | leaks |
| capacity | at each launch | after the code step opens |
| combine and build | - | merged, built per module, tag present |
| spec tests, fix rounds, root cause | - | after each fix round |

## Driver doors
| Door | Does |
|---|---|
| start | a run: one task per open row, its base, its trace dir |
| brief --task T --host H / --next N | claims the task's files, writes its brief and token; queued past the cap |
| run-local --next N | briefs and starts headless agents on the driver's host, detached, below-normal priority |
| next | fetch, then the step's exit checks; writes agent-check briefs; moves the step on a PASS |
| judge | judges every done tip with no verdict, outside the lock |
| give T F --why / give --remove | the one door that adds a file to a task (or removes one at contracts) |
| restack --task T --onto A,B / --auto | records owners' tips a task merged; a dry run until `--apply` |
| root T [--at SHA] / root --clear T | marks a root's start at its own tip (or a named sha); clears a wrong mark |
| reopen --why | back to the contracts step |
| combine, build, round | steps 3-5 |
| status | the task split, queued launches, unjudged tips (read only) |
