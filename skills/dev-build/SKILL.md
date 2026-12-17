---
name: dev-build
description: Start, run or resume the build of a new project planned by dev-plan, through overhaul-build's drive.py harness, until every FUNCTIONS row is proven and the blind proof-check finds it REAL. Use when the owner says "start the build", "resume the build", "build the new app" or "dev-build", or when dev-plan ends with "Yes, start the build".
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# dev-build

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`); details: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

Read `~/.claude/skills/overhaul-build/SKILL.md` in full and follow it, with the differences below.
Everything else is identical, including its Preflight, M0, Run, Exit 3, Exit 0, Reporting and Rules sections.

## Differences
R is the repo dev-plan created (NEW); FLEET is `<NEW>-fleet` beside it. There is no original project.

- **The spec comes from dev-plan:** Preflight step 3 runs `py -3 ~/.claude/skills/dev-plan/scripts/fresh_check.py <NEW>`
  instead of plan_validate alone; on any miss, stop: dev-plan must finish first.
- **Where it runs:** acceptance that drives the real keyboard, mouse, clipboard or windows takes over the screen of
  the machine it runs on. Run such a build only on a machine or session nobody is using, or with the owner's yes for
  this one; never pop windows on the owner's working desktop unasked.
- **LATER rows are never dispatched:** they are not in FUNCTIONS.md. Build one only after the owner says now: a
  ruling adds its FUNCTIONS row, FEATURE-MAP entry and acceptance (fresh_check 0 misses), then drive.py builds it.
- **Target measure:** the target is the wall `T(N)` in verdict.json `wall` (overhaul-build's references/harness.md); report
  the measured wall beside it, never a composed estimate.
- **Final retest:** after the last batch, drive runs one full regate of the whole suite; a red one sends the row back
  with its log, and Exit 0 follows only a green one.
- **Finish:** exactly as overhaul-build's Exit 0 says; no difference report (there is no original).

## Never (in addition to overhaul-build's)
- Dispatch a function not in FUNCTIONS.md.
- Edit the overhaul skills.
