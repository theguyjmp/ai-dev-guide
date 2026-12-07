# How the dev cycle and harness work

How VOIDCAD gets built by a fleet of AI agents, as it runs today (December 2026).

## The parts

| Part | What it is | Where it lives |
|---|---|---|
| **Spec** | The list of everything to build. Each function is one row: what it does, its tests, what it needs first. | `spec/FUNCTIONS.md` in the product repo |
| **Agents** | Short-lived Claude sessions in the cloud. Planners write rows, builders build one row each, fixers do clean-up tasks. | Cloud routines on your Claude accounts |
| **Harness** | The Python program on the desk that hands out work, checks it, lands it and keeps score. | `D:\voidcad\harness` (repo `voidcad-harness`) |
| **Integ** | The trunk. Every finished piece lands here first, after its own checks. | `integ` branch |
| **Verified** | What has passed the full test run. Only this counts as done. | `verified` branch |
| **Approval runner** | Runs the full test suite on integ, approves the good changes and undoes a bad one. | A loop on the desk, split across cloud test helpers and the desk's Windows worker |
| **Manager** | One Claude chat on the desk that checks everything every 15 minutes and fixes what is stuck. | This chat |
| **Dashboard** | One Discord card with progress, rate, agents, approvals and account usage. | devping |

## The big picture

```mermaid
flowchart LR
    Owner([Owner]) -->|ideas, rulings| Spec[Spec<br/>rows to build]
    Spec --> Planners[Planner agents<br/>split roadmap items<br/>into rows + tests]
    Planners -->|new rows| Spec
    Spec -->|ready rows| Lists[Task lists<br/>build / fix / plan]
    Lists --> Builders[Builder agents<br/>one row each]
    Lists --> Fixers[Fixer agents<br/>clean-up tasks]
    Builders -->|push + own checks| Integ[(integ<br/>landed, not yet approved)]
    Fixers -->|push + own checks| Integ
    Integ --> Runner[Approval runner<br/>full test suite]
    Runner -->|pass| Verified[(verified<br/>approved = done)]
    Runner -->|fail| Undo[Find the bad change<br/>and undo it]
    Undo --> Integ
    Verified --> Dash[Dashboard]
    Manager([Manager chat<br/>every 15 min]) -.watches and unsticks.-> Runner
    Manager -.-> Lists
```

## The life of one piece of work

```mermaid
flowchart TD
    A[Row is planned<br/>tests written, failing on purpose] --> B{Everything it needs<br/>already approved?}
    B -- no --> W[Waits]
    W --> B
    B -- yes --> C[Listed for builders]
    C --> D[A builder claims it<br/>nobody else can]
    D --> E[Builds it on the latest trunk]
    E --> F[Its own checks]
    F -- red --> E
    F -- stuck twice on the same blocker --> P[Parked, with the reason]
    P -->|blocker gone: listed again| C
    F -- green --> G[Landing review]
    G -- refused --> E
    G -- ok --> H[Lands on integ]
    H --> I[Full test run]
    I -- pass --> J[Approved and marked done]
    I -- fail, this change is the cause --> K[Undone, back to a builder<br/>with the reason]
    K --> C
```

## What gets checked, and when

| Stage | Checks | Time |
|---|---|---|
| **Builder's own checks** (before a push) | A second AI reviews for duplicate code (twice). Static rules: one owner per job, size caps, no new rule debt. Strict lint. Unit tests of the touched code. Unit tests again with every landed piece counted as done. Whole-code scans. The tests the change can affect. | 15 to 60 min |
| **Landing review** (when it reaches the desk) | Size limits, spec limits, duplicate review, Windows compile of the platform code it touched. | Minutes |
| **Full test run** (approval) | Every test of every built row, about 6,500 tests. Split across about 24 cloud test helpers and the desk's Windows worker. | About 35 min |

## When something breaks

```mermaid
flowchart TD
    R[Full test run fails] --> Q{Did the newest version<br/>already fix it?}
    Q -- yes --> OK[Approve everything]
    Q -- no --> N[Narrow down: re-test older versions,<br/>alternating with the newest one]
    N --> X[Bad change found]
    X --> U[Undo it automatically.<br/>Its builder gets the reason.]
    U --> OK2[Next run passes, everything waiting is approved]
    N -- cannot tell --> H[Pause approvals.<br/>Manager fixes it by hand.]
```

Agents keep working and landing while approvals are paused. Their work waits on integ and is approved in one batch
when the run passes again.

## Who decides what

- **Owner:** what to build, the look, the trade-offs, anything irreversible.
- **Planner agents:** how a roadmap item splits into rows, with decisions recorded in `spec/DECISIONS.md`.
- **Builder and fixer agents:** how one row or task is built, inside the spec.
- **Manager chat:** keeps the pipeline moving and fixes stalls. Every fix also gets a check that stops the same kind of
  problem coming back.

## Accounts

The cloud agents run on one of four Claude accounts. When it reaches 95% of its weekly use, the harness moves to the
next one by itself. The dashboard shows each account's usage and when it resets.

## Known gaps (being fixed)

An audit on 12-06 found rules the spec requires that no check enforces yet. The main ones:

- **No app for people yet.** All work so far is the engine and its commands. A new Studio app, rebuilding the layout
  of the original Studio, is being set up as its own track.
- **The owner's 70 feedback patterns** are cited by choice, not required.
- **Every command's basics** (clear refusals, exact undo, permission checks) are tested only where a row chose to.

Full list: `notes/AUDIT-REQUIRED-VS-ENFORCED-2026-12-06.md` in the harness repo.
