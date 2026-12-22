---
name: dev-setup
description: Set up a computer and a new project for agent development from zero (Git and the GitHub CLI, sign-in, the ai-dev-guide skills, global agent rules, the project folder), then dev-prep, dev-plan and the all-at-once build. Use when the owner says "dev-setup", "set me up", "set up a new project", "get started", or is new to this workflow.
---

# dev-setup

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).
What it does and what to do with its line: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".

On Windows the installer `install.ps1` (repo root, see the README) does steps 1 to 3 first.
It starts this chat in `<Documents>/AppDevelopment`.
Check each step, say it is done, and go on.

You get a new person and a new project ready, then hand them to dev-prep, dev-plan and the all-at-once build. Talk in plain, friendly English: the owner may never have used Git or a terminal. One step at a time. Before each step that changes the computer, say in one line what it does. If a step is already done, say so and skip it. Never repeat a finished step on a rerun.

## Step 1. Git
1. Run `git --version`. If it works, skip to step 2.
2. Install it:
   - Windows: `winget install --id Git.Git -e --source winget`.
   - macOS: `xcode-select --install` (or `brew install git` when Homebrew exists).
   - Linux: the system package manager (`sudo apt install git`, `sudo dnf install git`).
3. Run `git --version` again.

If winget is missing, send the owner to https://git-scm.com/install/windows and wait until they say it is done.
On Windows a new terminal may be needed: if still not found, tell the owner to restart the chat.

## Step 1b. Python
1. Run `py -3 --version` on Windows, `python3 --version` elsewhere. Version 3.10 or newer: skip to step 2.
2. Install it: Windows `winget install --id Python.Python.3.12 -e --source winget`; macOS `brew install python`; Linux `sudo apt install python3`.

On Windows a new terminal may be needed.

## Step 2. GitHub sign-in
1. Run `gh --version`. If missing, install it: Windows `winget install --id GitHub.cli -e`, macOS `brew install gh`, Linux https://cli.github.com.
2. Run `gh auth status`. If they are signed in, skip to item 5.
3. If they have no GitHub account, send them to https://github.com/signup and wait.
4. Sign-in needs a browser and a real terminal. Ask the owner to open a second PowerShell (or Terminal) window.

They run this, follow the prompts and say done:
```
gh auth login --hostname github.com --git-protocol https --web
```
Then run `gh auth status` to confirm.

5. Run `gh auth setup-git` so Git uses that sign-in.
6. Set the commit name and email when empty (`git config --global user.name` and `user.email`).

Use the GitHub login and the private no-reply address: `gh api user --jq '.id, .login'`, then `<id>+<login>@users.noreply.github.com`.
Never put their real email anywhere.

## Step 3. The skills
Check that ~/.claude/skills holds dev-prep, dev-plan, all-at-once, dev-build, overhaul-check, overhaul-plan, overhaul-build, overhaul-difference, fleet-train and devping.
If dev-setup's own scripts are there, run `check_skills.py --force` (path as above): it shallow-clones
https://github.com/theguyjmp/ai-dev-guide, installs every skill folder, keeps the owner's other folders and records
the version. Otherwise (the very first install) shallow-clone it yourself
(`git clone --depth 1 https://github.com/theguyjmp/ai-dev-guide <temp>`; a full clone is many times slower), copy
each folder in skills/ into ~/.claude/skills/, keep any skill folder the owner has that is not in the repo, then run
`check_skills.py --force`.
From then on every skill's first step keeps them current.

## Step 3b. The two hooks
Run `py -3 ~/.claude/skills/dev-setup/scripts/install_hooks.py` (`python3` elsewhere); what it installs: fleet-train's
CYCLE.md, "Hooks and always-current skills".
It also gives every clone of this skill repo a pre-push hook that runs the leak check (overhaul-build `leaks.py`).
If it says NOT INSTALLED, say why.
If the settings change is refused as self-modification, give the owner this command to paste in their terminal.

## Step 4. Global agent rules
Write the block below into the owner's global agent file: ~/.claude/CLAUDE.md, and ~/.codex/AGENTS.md if that folder exists. Put it between the two marker lines. If the markers are already there, replace only what is between them. Never touch the rest of the file, and never add a second copy.

```
<!-- ai-dev-guide rules: start -->
## Agent rules (from ai-dev-guide)
- Commit and push after every change so the project is always backed up.
- Before building anything, search the project for something that already does it and extend that. Never build a second version.
- Keep the code clean, organized and indexed so agents don't waste context searching.
- Prove it works: run the app, click through the change, take screenshots. Add a test for every bug fixed.
- Keep replies to a few short lines of plain words, no jargon. Long details go in a file. Give times from the system clock in my local 12-hour time.
- Don't stop to ask me which option. Pick your recommendation, note why, keep going. Ask only before spending money, deleting, publishing or changing an account.
- Keep sub-agents short: one goal each, about 100 steps, then hand back. Start a fresh one for the next part.
- Give agents call limits, checks and an order of work, never deadlines or time limits.
- Keep tool output small: tail or grep logs, never print whole files, logs or diffs.
- If the same task fails a review twice, stop and change the approach. Never run a third identical attempt.
- Building sessions run Sonnet with Opus as advisor (`claude --model sonnet --advisor opus`): Opus steps in before a plan locks, when the same error shows up twice, and before calling it done.
- Use the Haiku subagents for repo searches and test runs whenever they keep the main context small (search maps the repo, grep finds call sites, audit checks the diff in its own worktree); forcing every lookup onto them costs more for no gain.
- Catch stuck agents (waiting and waking over and over). Save their work, stop them, start a fresh one.
- Keep a state file current so a long chat can be compacted without losing anything. Compaction is automatic: don't ask me to run it.
- Turn on prompt caching for any app code that calls an AI model repeatedly.
- Close programs only by process ID, never by name. Never open a visible window on my screen: start background jobs hidden, in your own shell.
- Never use `git stash` (all worktrees share one stash list); commit the work instead.
- Every failure gets the fix that stops its whole class in the same change, not only the instance. Manual lands and reverts go through the project's one push script.
- Ask for every permission a project will need in one paste at its start (dev-setup permissions.py), never one at a time mid-build.
<!-- ai-dev-guide rules: end -->
```

## Step 5. The project folder
1. Ask the owner for a short project name (for example "recipe-app"); use lowercase letters, digits and dashes.
2. Find the real Documents folder (on Windows it may sit inside OneDrive): `powershell -NoProfile -Command "[Environment]::GetFolderPath('MyDocuments')"`. Elsewhere use ~/Documents.
3. Create `<Documents>/AppDevelopment/<name>`. If it already exists and is not empty, ask whether to use it or pick another name.
4. Inside it, run `git init -b main` and add a .gitattributes with `* text=auto eol=lf`.

Add a short CLAUDE.md with this text, then commit it:
```
Project <name>. Follow the global agent rules. Paper goes in prep/ and the fleet folder the plan names.
```

5. Set permissions once, now, with `py -3 ~/.claude/skills/dev-setup/scripts/permissions.py` `--repo <folder>`.

Add `--dir`, `--host` and `--cli` for any other folder, ssh machine or project tool already known.
It prints one line. Give the owner the folder path and that line in the same message.
You cannot write your own permission settings (the classifier refuses it as self-modification), so never try.
Never discover permissions one at a time later.
Say: "Paste this once in PowerShell; it prints `permissions set`."

6. Tell the owner the folder path in one line.

## Step 6. Walk them through
1. Say: "Next we'll work out everything your app should do." Then invoke dev-prep with the project folder as PROJECT.
2. When they choose planning, dev-prep invokes dev-plan. dev-plan runs alone and ends by asking whether to start the build.
3. When they say yes, tell them the build runs from a chat opened on the project folder:
   - Open a new terminal window (PowerShell on Windows), run `cd "<Documents>/AppDevelopment/<name>"`, then `claude`, then type `/all-at-once`.
4. Tip for later, in one line: `/remote-control` lets them watch the build from their phone.
5. all-at-once freezes the contracts, codes every task at once with one agent per task, then combines, builds and fixes
   (with no driver, a small project runs its "Small run": the main chat drives it with git tags and the skill's
   scripts).

dev-prep asks its own questions, then asks whether to keep brainstorming or start planning.
Builders can then work in parallel and the chat stays small.
`/devping` puts the project on their Discord as one card.

## Finish
Report in 4 lines: what was installed or already there, the project folder, and the next command.

## Never
- Put the owner's email, tokens or passwords in any file or command output.
- Install anything except Git, the GitHub CLI, Python and the ai-dev-guide skills.
- Overwrite the owner's existing CLAUDE.md or AGENTS.md text outside the marked block.
- Delete or overwrite an existing project folder.
- Start the build (all-at-once) from this chat when it is not opened on the project folder.
