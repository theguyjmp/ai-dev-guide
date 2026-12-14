---
name: dev-build
description: Start, run or resume the master agent that builds a new project planned by dev-plan, strictly by its spec, through M0, the risk slice, soft launch and gates to a defined finish. Use when the owner says "start the build", "resume the build", "build the new app" or "dev-build", or when dev-plan ends with "Yes, start the build".
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# dev-build

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`); details: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

Read `~/.claude/skills/overhaul-build/SKILL.md` in full and follow it, with the differences below.
Everything else is identical, including its precedence, Agents, Gates, Finish, Never and Pause sections.

## Differences
The spec is the six overhaul files plus spec/FUNCTIONS.md, spec/PATTERNS.md and spec/LATER.md, in the repo dev-plan created.
FLEET is `<NEW>-fleet` beside it.
The mechanic only merges audited M0 PRs.
A moved LATER row gets a ruling adding its FUNCTIONS row and Acceptance, then runs the normal packets.
Releases still come from `verified`, and the gates, audits and Finish here still hold.

- **The spec comes from dev-plan:** on any miss from `py -3 ~/.claude/skills/dev-plan/scripts/fresh_check.py <NEW> <FLEET>`, stop; dev-plan must finish first.
- **No salvage:** M0 item 8 is only the design notes PLAN.md lists; no salvage PRs, no pinned salvage commit.
- **No quarantine:** M0 item 6 has no fingerprint index or lint of an old project; every other lint stays.
- **health.py is written fresh:** no old-fleet context-watch, burn or outcome-watch scripts exist; it measures them from the transcripts.
- **LATER rows are never dispatched:** a stub counts for nothing; build one only after the owner says now.
- **Many agents:** after M0 and the risk slice, run `drive.py --repo R --stop`, then follow fleet-train "Run".
- **Finish:** exactly as overhaul-build's Finish says; with no original, the difference report does not apply.

## Never (in addition to overhaul-build's)
- Dispatch a LATER or maybe row, or a packet for a function not in FUNCTIONS.md.
- Edit the overhaul skills.
