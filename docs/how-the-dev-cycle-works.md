# How the dev cycle and harness work

How VOIDCAD gets built by a fleet of AI agents, as it runs today (December 2026).

## The parts

| Part | What it is |
|---|---|
| **Spec** | Everything to build, one row per function: what it does, its tests, what it needs first (`spec/FUNCTIONS.md`). Roadmap items not yet split into rows wait in `spec/ROADMAP.md`. |
| **Agents** | Short-lived Claude sessions in the cloud. Planners turn roadmap items into rows. Builders build one row. Fixers do one clean-up task. |
| **Task lists** | What agents may claim. Plan list: roadmap parts. Build list: rows whose prerequisites are done. Fix list: clean-up tasks from the harness's `notes/CLEANUP-BY-CLASS.md`. |
| **cloud-base** | The copy of the trunk agents start from. Refreshed every few minutes. |
| **Collect** | The harness job on the desk, every 5 minutes. It hands out the task lists, reviews each finished push and lands it on the trunk. |
| **integ** | The trunk. Landed work, not yet approved. |
| **Approval runner** | Runs the full test suite on integ, approves what passes, finds and undoes a bad change. |
| **verified** | Approved work. Only this counts as done. |
| **Manager** | One Claude chat on the desk. Checks everything every 15 minutes and fixes what is stuck. |

## The big picture

```
  +-------+     +---------+     +----------+     +-------------+
  | Owner | --> |  Spec   | --> |  Task    | --> |   Agents    |
  +-------+     +---------+     |  lists   |     | plan, build,|
                     ^          +----------+     |     fix     |
                     |               ^           +-------------+
                     |               |                  |
                planners add    collect writes          | push a branch
                   rows          the lists              | after own checks
                                     |                  v
                                +-------------------------------+
                                | Collect (desk, every 5 min)   |
                                | landing review, then land     |
                                +-------------------------------+
                                                 |
                                                 v
                                          +-------------+
                                          |    integ    |
                                          |  (landed)   |
                                          +-------------+
                                                 |
                                                 v
                                     +-----------------------+
                                     |   Approval runner     |
                                     |   full test suite     |
                                     +-----------------------+
                                       pass |          | fail
                                            v          v
                                  +-------------+   +--------------------------+
                                  |  verified   |   | find the bad change,     |
                                  | (approved)  |   | undo it on integ, tell   |
                                  +-------------+   | its agent why            |
                                                    +--------------------------+
```

## One row, start to finish

```
 1. Planned       A planner writes the row and its tests. The tests fail on purpose: nothing is built yet.
        |
 2. Ready         Every row it depends on is approved. Collect puts it on the build list.
        |
 3. Claimed       One builder claims it. No other agent can take it.
        |
 4. Built         The builder works on cloud-base and runs its own checks (below) until they pass.
        |         Blocked twice on the same thing: the row is parked with the reason, and listed again
        |         by itself when that blocker is gone.
        |
 5. Pushed        The builder pushes its branch and the proof its checks passed.
        |
 6. Landed        Collect re-checks the proof, runs the landing review, and puts it on integ.
        |
 7. Approved      The next full test run passes. The row is marked proven and counts toward the total.
                  If the run fails because of this row, the row is undone and goes back to step 3.
```

## What gets checked, and when

| Stage | Who runs it | Checks |
|---|---|---|
| **Own checks** | The agent, before it pushes | A second AI looks for duplicate code (twice). Static rules: one owner per job, size caps, no new rule debt. Strict lint. Unit tests of the touched code, then again with every landed row counted as done. Whole-code scans. The tests the change can affect. |
| **Landing review** | Collect, on the desk | Size limits. Spec limits. The duplicate review's result. A Windows compile of any platform code touched. |
| **Full test run** | The approval runner | Every test of every built row, about 6,500. Split across 24 cloud test helpers plus the desk's Windows worker. About 35 minutes. |

## When a full test run fails

```
 Full run fails
      |
      v
 Each failing test is run again alone.
      |
      +-- passes alone ---------> flaky: set aside with a fix task. Not anyone's fault.
      |
      +-- fails alone
             |
             v
 Find which change caused it. Each round tests either the newest version (maybe a later
 change already fixed it) or an older one (to narrow it down). The two alternate.
      |
      +-- cause found ----------> undo that change on integ. Its agent gets the reason.
      |                           The next run approves everything waiting.
      |
      +-- more than 3 tests broken and no change to blame
                                  approvals pause. The manager fixes it by hand.
```

Agents keep working and landing while approvals are paused. Their work waits on integ and is approved in one
batch once a run passes.

## Who decides what

| Who | Decides |
|---|---|
| Owner | What to build, the look, trade-offs, anything that cannot be undone. |
| Planner agents | How a roadmap item splits into rows. Decisions go in `spec/DECISIONS.md`. |
| Builder and fixer agents | How one row or task is built, inside the spec. |
| Manager | Keeps the pipeline moving. Every fix also gets a check that stops the same problem coming back. |

## Accounts

Cloud agents run on one of four Claude accounts. At 95% of its weekly use, the harness moves to the next account by
itself. The dashboard shows each account's usage and reset time.

## Known gaps (being fixed)

An audit on 12-06 found rules the spec requires that no check enforces yet:

- **No app for people yet.** All work so far is the engine and its commands. A new Studio, rebuilding the original
  Studio's layout, is being set up as its own track.
- **The owner's 70 feedback patterns** are cited by choice, not required.
- **Every command's basics** (clear refusals, exact undo, permission checks) are tested only where a row chose to.

Full list: `notes/AUDIT-REQUIRED-VS-ENFORCED-2026-12-06.md` in the harness repo.
