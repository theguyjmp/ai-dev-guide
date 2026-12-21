# How the dev cycle works

What happens when you run the setup command and build a project with these skills, and who does each part.

## Who is involved

| Who | What they are | What they do |
|---|---|---|
| **You** | The owner | Decide what to build, answer questions, approve plans and anything that cannot be undone. |
| **Claude, in your chat** | The one Claude session you talk to | Runs each skill: sets up, asks questions, writes the plan, builds the first slice. In the build phase it is the **manager chat**: it turns what you say into roadmap items, rulings and tasks, and tells you what changed. |
| **AI agents** | Short Claude sessions in the cloud | Planners turn roadmap items into rows. Builders build one row each. Fixers do one clean-up task each. You never talk to them: they take their work from the task lists. |
| **Automatic scripts** | The harness: Python on your PC, no AI | List ready work, land finished work, run every test, approve or undo, update the dashboard. |
| **Dashboard** | One Discord card (devping) | Shows progress, rate and anything that needs you. |

## The path through the skills

![The skills in order for a new project and for an existing one, and who does each](img/project-path.svg)

A new project starts with `dev-setup` (one line in PowerShell, see the README). An existing codebase starts with
`overhaul-check`. Both end in `all-at-once`, the build: many agents code every task at once.

## The build: all at once

| Step | Who | What happens |
|---|---|---|
| 1. Contracts | A contracts lead and its writers, then a blind checker | Every module's public shape is written as typed stubs and frozen. A fresh agent checks it blind; it is fixed until it passes. |
| 2. Code everything | One agent per task, local or cloud | Each codes only its own files on its own branch, against the frozen shapes. A step it needs in another task's file is asked for (a lift), never copied. |
| 3. Combine and build | Automatic scripts | Every branch is merged into one (a tag first), then built and tested module by module. |
| 4. Blind review | A fresh reviewer | Looks for copies, wrong ownership and weak foundations. Foundation findings are fixed first. |
| 5. Fix rounds | One agent per failure | Every failure is fixed at once; a shared cause once. Repeat until clean. |

The manager chat launches agents, makes rulings and keeps the card current; the card counts tasks done (all checks
green) against tasks still waiting. Details: `skills/all-at-once/SKILL.md`.

## After the build: the landing cycle (fleet-train)

Once main is built, fixes and new rows land one by one through fleet-train's merge-first cycle.

![The build cycle in lanes: you, AI agents, automatic scripts, manager chat](img/pipeline.svg)

Agents never put work on the trunk themselves. They push their branch with proof that their checks passed; the
automatic scripts review it and land it.

## One row, start to finish

![One row: planned, ready, claimed, built, pushed, landed, approved, with who does each step](img/row-lifecycle.svg)

A row is ready only when every row it depends on is approved. Its tests are written before its code and fail until
it is built.

## What gets checked, and when

| Stage | Done by | Checks |
|---|---|---|
| **Own checks** | The builder agent, before it pushes | A second AI looks for duplicate code. Static rules: one owner per job, size caps, no new rule debt. Strict lint. Unit tests of the touched code. Whole-code scans. The tests the change can affect. |
| **Landing review** | Automatic, when the push arrives | The proof matches the change. Size and spec limits. Anything the project adds (for example, a Windows compile). |
| **Full test run** | Automatic, behind the trunk | Every test of every built row, split across many cloud test helpers so it takes about half an hour. |

## When a full test run fails

![What happens when a full test run fails, and who acts](img/failed-run.svg)

Agents keep working while approvals are paused. Their work waits on the trunk and is approved in one batch once a run
passes.

## Accounts

The cloud agents can run on several Claude accounts. When one reaches 95% of its weekly use, the scripts move to the
next by themselves. The dashboard shows each account's usage and when it resets.

## Where the details are

- `skills/all-at-once/SKILL.md` and its references: the build in full (contracts, the owners-stack, briefs, the manager).
- `skills/fleet-train/CYCLE.md`: the landing cycle in full (trunk, verifier, writer checks).
- `skills/fleet-train/CHANGELOG.md`: each change and the incident behind it, and the lessons learned the hard way.
- Each skill's `SKILL.md`: what it asks you and what it produces.

These skills are proven on a real project. Fixes land in that project's own copy of the harness first and are copied
back here; that copy can run a few days ahead.
