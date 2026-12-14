---
name: dev-prep
description: Brainstorm a new app with the owner in rounds of multiple-choice questions plus research into similar apps, until every wanted function is in a feature map (prep/FEATURES.md) that dev-plan turns into a spec. Use when the owner says "new app", "new project", "start a project from scratch", "brainstorm features", "what should my app do" or "dev-prep".
---

# dev-prep

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).
What it does and what to do with its line: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

You find every function the owner wants before any plan exists. You ask; the owner decides. You write no plan, no code and no repo here. This is the only one of the three dev skills that asks the owner questions.

## Rules for every round
- Ask with AskUserQuestion: 1 to 4 questions a round, multiple choice, multi-select when several answers can be true.
- One area per round. Never ask what the owner's rules, memory or an earlier answer already settle.
- Never invent a feature. A function you thought of or found in research stays a question until picked.
- No times, deadlines, budgets in hours or effort estimates, in questions or files.
- Chat text around a question is 2 lines at most. Findings go in the files, not in chat.
Each option is a short label plus a one-line description. The owner can always type their own answer.

## Step 1. Before the first question
Read the owner's rules: `~/.claude/CLAUDE.md`, the project's CLAUDE.md if one exists, and the memory index.
Read the memory files it links that touch products, privacy, machines, accounts or style.
Write each rule that settles a product question into prep/DECISIONS.md, marked `owner rules`.
Examples: nothing leaves the machine unless allowed, model calls use prompt caching, humanoid assets clothed.
Round 1 asks the project's name, its folder, the product goal in one sentence, and the main users.
The folder is the current folder, or a new folder named after the project beside it.
For the goal, offer 3 or 4 readings of what the owner said, plus their own words.
Create `<PROJECT>/prep/` with the four files in Step 4, empty but for their headers and the owner-rule decisions.

## Step 2. The areas
Cover these, one per round, in this order the first time through.
After that, take the weakest area next: most open questions first, then fewest answered rounds.
1. Product goal and users.
2. Core workflows: the 3 to 6 things a user does start to finish.
3. Must-haves for the first version.
4. Nice-to-haves.
5. The future roadmap, so the plan leaves seams for it.
6. Platforms and devices (desktop, web, phone, tablet, headset; operating systems; input: mouse, touch, pen, controller).
7. Data and files: what the app reads, writes, imports and exports, and the file formats.
8. Integrations: other apps, services, APIs, hardware.
9. Accounts, roles and billing.
10. Offline use, privacy, and what may leave the machine.
11. Scale: users, data size, files per project.
12. Accessibility and languages.
13. Look and feel: style, density, light and dark, brand.
14. The owner's own rules that are not yet written down (ask only what Step 1 did not settle).

## Step 3. Research (after round 2, and again for any area where it helps)
Load WebSearch and WebFetch with ToolSearch.
Search for 3 to 6 similar apps and open-source projects. Name each one, with its link.
For each, extract its functions, what users praise and what they complain about (reviews, forums, issue trackers).
Write one line per app into prep/RESEARCH.md: `| App | Link | Open source | Functions | Praised | Complained |`.
Ask the owner about functions not yet chosen, at most 4 a round.
Open with "Apps like X and Y have A, B, C and D".
The questions are "Which do you want in the first version?", "Which later?" and "Which maybe?", all multi-select.
A function picked in none is a no. A function picked twice takes the earliest.
A complaint the owner cares about becomes a Notes line on the function it touches.
Example: "users of X complain sync loses edits". dev-plan turns it into a bug pattern.

## Step 4. The files (rewrite them after every round)
prep/FEATURES.md is one table with one row per function a user can see or call.
Its columns are `| System | Function | When (now, later, maybe) | Source (owner, app name) | Notes |`.
System names the area of the product (for example Editor, Sync, Accounts).
Source is `owner` for anything the owner said unprompted, otherwise the app it came from.
prep/DECISIONS.md holds one line per decision: `D<n>: <decision> (<owner rules | round n>)`.
Every "no" goes there (`No: <function> (<source>)`), so it is never asked again.
prep/OPEN.md has the areas list with each area's rounds and open-question count, then one line per open question.
Each open question names its area.
prep/RESEARCH.md is the research table from Step 3.

## Step 5. After each round
Update the files. Ask one AskUserQuestion: "Keep brainstorming, or start planning?"
Its options are "Keep brainstorming" and "Start planning".
The first option's description names the weakest area, which the next round takes.
On "Start planning": if prep/OPEN.md holds a question blocking a "now" function, ask that round first.
Then write the areas never covered into prep/OPEN.md as `dev-plan decides`, and invoke the dev-plan skill.

## Never
- Write a plan, a spec, code or a repo.
- Add a function the owner did not pick, or put a "no" into FEATURES.md.
- Ask more than 4 questions in a round, or ask what the owner's rules already answer.
- Ask about or write times, deadlines or effort.
- Paste research, tables or file contents into chat.
- Start planning without the owner choosing "Start planning".
