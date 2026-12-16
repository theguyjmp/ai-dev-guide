---
name: dev-plan
description: Plan the build of a new project from the feature map dev-prep wrote (prep/FEATURES.md) as a short, strict, audited spec for an agent fleet, with a private repo and a live dashboard. Use when the owner says "plan the build", "plan the new app", "write the spec" or "dev-plan", or when dev-prep ends with "Start planning".
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# dev-plan

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`); details: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

Read `~/.claude/skills/overhaul-plan/SKILL.md` in full and follow it, with the differences below.
Where this file says nothing, overhaul-plan holds.
Ask the owner nothing while planning except the one question at the end.
The other exception: anything that spends money, deletes, publishes publicly or changes an account.

There is no OLD. NEW is the project folder that holds `prep/`. FLEET is `<NEW>-fleet` beside it.

## Differences

### Before Step 1
1. Read prep/FEATURES.md, DECISIONS.md, OPEN.md and RESEARCH.md; if FEATURES.md is missing or has no "now" row, invoke dev-prep.
2. Decide every open product choice (`dev-plan decides`) with the recommended option, as `D<n>: <decision> (dev-plan)` in prep/DECISIONS.md.
3. Language and toolchain come from DECISIONS; if unsettled, choose from platforms, integrations and owner rules, and record it.
4. The git account is what DECISIONS names, else the active `gh` account; check its plan as overhaul-plan's Inputs say.

### Step 1 (measure)
Measure the machines as overhaul-plan's Inputs say.
Until the pilots measure the rate, throughput math uses the defaults as they are (not × 3), marked ASSUMED.
- Skip the code measurement, overhaul-check report, old-fleet numbers and the per-area rewrite, salvage or keep decision.
- Use the no-old-fleet defaults: 1 function per builder-hour, 2 M tokens and 1.5 passes per function, marked ASSUMED.
- Decide per system only: write it, or integrate a proven library (name it and say why).

### Step 2 (data)
Each FUNCTIONS row has a Phase and an Acceptance (the real-user drive that proves it).
- spec/FUNCTIONS.md is generated from the "now" rows of prep/FEATURES.md only, one or more rows per feature.
- Exception: bug and feedback rows from overhaul-plan Step 4 need no FEATURES row (also in Step 6 and Never).
- spec/LATER.md holds the "later" and "maybe" rows (generated, columns below); none is built in this plan.
  ```
  | Id | System | Function | When | Seam (owner id) |
  ```
- Seed spec/PATTERNS.md from the sources below, each mapped to an S rule as overhaul-plan says.

| Seed source | Where |
|---|---|
| Measured fleet failures and product incidents | the owner's CLAUDE.md and memory |
| User complaints | prep/RESEARCH.md and FEATURES.md Notes |
| The failure each STANDARDS ownership guard stops | duplicate capability, catch-all modules, look-alike copies, slop, CRLF churn |

Each LATER row names the owner in ARCHITECTURE.md whose interface leaves room for it.
Adding it later is then new code in that owner, not a rewrite.
LATER rows are not in the progress denominator, and the dashboard does not show them.

### Step 3 (repo instead of quarantine)
- Skip the quarantine, SALVAGE PRs, fingerprint lint and stale-copy cleanup.
- In NEW: `git init` if needed, commit `prep/` and `.gitattributes` (`* text=auto eol=lf`), `gh repo create --private`, push.

Create the repo on the account from "Before Step 1".
NEW gets its own CLAUDE.md as overhaul-plan Step 4.1 says, minus the quarantine line.

### Step 4 (spec)
- No salvage list, SALVAGE PRs, salvage audit or quarantine fingerprint lint in M0, STANDARDS or the audit.
- MACHINES: no old-fleet scripts to reuse; health.py measures context, tokens and outcomes from the transcripts.
- PLAN: LATER seams go into owners; done is every FUNCTIONS row proven, full gate green, final blind audit passed.
- The spec files list gains spec/LATER.md as data (outside the word cap, like FUNCTIONS.md).

### Step 5 (dashboard)
- The dashboard title is "<NEW> Build"; use `~/.claude/skills/overhaul-plan/assets/dashboard-index.html` as overhaul-plan Step 5 says, never a new design.

### Step 6 (audit)
- In the audit prompt, make this replacement:

| Replace | With |
|---|---|
| The old platform failed because <the measured failures from Step 1> | Past fleets failed because <the measured fleet failures in the owner's CLAUDE.md and memory> |

- Audit also checks: "now" rows have FUNCTIONS rows; "later" and "maybe" rows have a LATER.md seam owner.
- Audit also checks that no FUNCTIONS row lacks a FEATURES row behind it.
- A plan failing three blind audit rounds whole: audit a CORE of only the steps the next consumer needs; the rest waits unaudited.
- Stop edge-case churn with a closed grammar: enumerate the allowed shapes, refuse the rest.
- Audit decisions go into ruling files first; the fix brief applies them; the plan cites them, never restates them.

### Step 8 (consistency check)
- Run `py -3 ~/.claude/skills/dev-plan/scripts/fresh_check.py <NEW> <FLEET>` instead of spec_check.py; fix until it reports 0 misses.

It runs overhaul-plan's spec_check.py and drops only the misses that do not apply (salvage, quarantine, old-project fingerprint).
Every other miss stands.

### Step 9 (report and handoff)
1. Report in four lines as overhaul-plan says.
2. Then ask one AskUserQuestion: "Start the build now?" Options: "Yes, start the build", "Not yet".
3. On yes, invoke the dev-build skill in this same main chat. On not yet, write FLEET/PLAN-STATE.md and stop.

## Never (in addition to overhaul-plan's)
- Put a later or maybe function into FUNCTIONS.md, or plan its build.
- Add a function that is not in prep/FEATURES.md; put a gap in prep/OPEN.md for the next dev-prep round.
- Edit the overhaul skills or overhaul-plan's spec_check.py.
