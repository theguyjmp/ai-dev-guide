---
name: dev-plan
description: Plan the build of a new project from the feature map dev-prep wrote (prep/FEATURES.md) as checked contracts (FUNCTIONS, an acyclic ARCHITECTURE, failing acceptance tests through the public entry, overhaul.toml) in a private repo, done only when fresh_check.py reports 0 misses. Use when the owner says "plan the build", "plan the new app", "write the spec" or "dev-plan", or when dev-prep ends with "Start planning".
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# dev-plan

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`); details: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".
Requires: the overhaul-build skill installed beside this one; scripts/fresh_check.py and plan_validate import its `fntable.py` (the one FUNCTIONS reader).

Read `~/.claude/skills/overhaul-plan/SKILL.md` in full and follow it, with the differences below.
Where this file says nothing, overhaul-plan holds.
Ask the owner nothing while planning except the one question at the end.
The other exception: anything that spends money, deletes, publishes publicly or changes an account.

There is no OLD. NEW is the project folder that holds `prep/`; it is the repo (overhaul-plan's `<rebuild>`).
FLEET is `<NEW>-fleet` beside it, for briefs, generators and PLAN-STATE.md; nothing in FLEET is part of the spec.

## Differences

### Before Step 1
1. Read prep/FEATURES.md, DECISIONS.md, OPEN.md and RESEARCH.md; if FEATURES.md is missing or has no "now" row, invoke dev-prep.
2. Decide every open product choice (`dev-plan decides`) with the recommended option, as `D<n>: <decision> (dev-plan)` in prep/DECISIONS.md.
3. Language and toolchain come from DECISIONS; if unsettled, choose from platforms, integrations and owner rules, and record it.
4. The git account is what DECISIONS names, else the active `gh` account.

### Step 1 (measure)
Skip the old-project measurement. Record the machine (cores, memory, GPU, free disk, toolchain versions) in
prep/DECISIONS.md, and per system decide only: write it, or integrate a proven library (name it and say why).

### Step 2 (repo)
In NEW: `git init -b main` if needed, `.gitattributes` (`* text=auto eol=lf`), commit `prep/`.
Create the repo on the account from "Before Step 1" with `gh repo create --private`, and push.
NEW gets its own CLAUDE.md as overhaul-plan says; it points to prep/DECISIONS.md for product decisions.

### Step 3 (FUNCTIONS, feature map, LATER)
- spec/FUNCTIONS.md rows come from the "now" rows of prep/FEATURES.md only, one or more rows per feature.
- spec/FEATURE-MAP.md has one row per "now" row, the System and Function cells copied exactly:
  ```
  | # | System | Function | FUNCTIONS ids |
  ```
  Every FUNCTIONS id appears in some row: no row is built without a feature behind it.
- spec/LATER.md has one row per "later" and "maybe" row, cells copied exactly; none is built in this plan:
  ```
  | Id | System | Function | When | Seam |
  ```
  Seam is the ARCHITECTURE module whose interface leaves room for it, so adding it later is new code in that owner.
- A read command and the write it reads back are one capability: put both in one row (≤3 files), never two rows
  whose tests drive each other.
- Rows that extend a command another row registers list that handler file in their files cell.

### Step 7 (validate)
Instead of plan_validate alone, run `py -3 ~/.claude/skills/dev-plan/scripts/fresh_check.py <NEW>` and fix until it
reports 0 misses. It runs plan_validate.py `--run`, which includes the feasibility check of every row, and checks the feature map and LATER seams.
On a desktop app whose acceptance drives the real keyboard, mouse or windows, say so in the report: the build will too.

### Step 8 (commit, report and handoff)
1. Commit and push, then report in four lines as overhaul-plan says, with the repo URL.
2. Then ask one AskUserQuestion: "Start the build now?" Options: "Yes, start the build", "Not yet".
3. On yes, invoke the dev-build skill in this same main chat. On not yet, write FLEET/PLAN-STATE.md and stop.
4. The hand-off names the flow: all rows build at once against stubs (`[harness] stacked_starts = "stubs"`, no phase barrier), reviews run in parallel and reviewed rows land in batches.

## Never (in addition to overhaul-plan's)
- Put a later or maybe function into FUNCTIONS.md, or plan its build.
- Add a function that is not in prep/FEATURES.md; put a gap in prep/OPEN.md for the next dev-prep round.
- Edit the overhaul skills.
