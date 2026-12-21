# ai-dev-guide

Claude Code skills for rebuilding a project, or building a new one, with a fleet of AI agents.

- `skills/all-at-once`: **the build, the default fast path.** Freezes every module's public shape (contracts plus a blind check), codes every task at once (one agent per task, one owner per file, lifts never copies), then combines, builds, runs one blind review and fix rounds until clean.
- `skills/overhaul-check`: scores a codebase and decides whether it needs nothing, refactors, a partial rewrite, or a full overhaul.
- `skills/overhaul-plan`: turns an overhaul verdict into a short, audited rebuild spec timed in agent-hours, with a live dashboard.
- `skills/overhaul-build`: the shared engine every build uses (quality scripts, FUNCTIONS and ARCHITECTURE readers, the index, the final proof-check) and the older one-function-at-a-time drive.py loop.
- `skills/fleet-train`: the merge-first landing cycle for work after the build (a push reaches main after its affected checks; a sharded verifier runs the full suite behind, bisects and auto-reverts, and releases come from the `verified` ref), plus the fleet harness, heartbeat and cloud kit every fleet uses.
- `skills/overhaul-difference`: compares the rebuilt project with the original, from measurements only, and publishes the difference as a dashboard.
- `skills/dev-setup`: installs Git and the GitHub CLI, signs you in, installs these skills, their two hooks and the agent rules, creates your project folder, then walks you through dev-prep, dev-plan and all-at-once.
- `skills/dev-prep`: brainstorms a new project with the owner in multiple-choice rounds plus research into similar apps, and writes a feature map of what to build now, later or maybe.
- `skills/dev-plan`: turns that feature map into checked contracts (functions, architecture, failing acceptance tests) in a private repo, following overhaul-plan without the old-project steps; done when `fresh_check.py` reports 0 misses.
- `skills/dev-build`: the old entry name for the build; it hands over to `all-at-once`.
- `skills/devping`: puts a project on the owner's Discord as one card edited in place; owner-important events (blocked on the owner, work stopped, cycle done) show on it, routine progress never does.

How the dev cycle and harness work, with charts: [docs/how-the-dev-cycle-works.md](docs/how-the-dev-cycle-works.md)

## Quick start (Windows)

Open PowerShell (Start menu, type `PowerShell`, press Enter), paste this line and press Enter:

```powershell
irm https://github.com/theguyjmp/ai-dev-guide/raw/main/install.ps1 | iex
```

It installs what is missing (Git, Python, the GitHub CLI, Claude Code), signs you in to GitHub, installs these skills,
then opens Claude Code in `Documents\AppDevelopment` and starts `dev-setup`. dev-setup asks for your first project's
name, creates its folder and walks you into `dev-prep`. Pasting the line again is safe: finished steps are skipped.

Later: open PowerShell, `cd` to the project folder and run `claude`. `/remote-control` lets you follow the session
from your phone. To stop permission prompts, start it with `claude --dangerously-skip-permissions` instead (Claude then
runs every command without asking).

Other systems: copy the folders in `skills/` into `~/.claude/skills/`, open Claude Code and say "dev-setup".

The path for a new project: `dev-setup` (tools, sign-in, skills, rules, folder) -> `dev-prep` (feature map) ->
`dev-plan` (checked contracts, repo) -> `all-at-once` (contracts frozen, every task coded at once, combine, build,
fix rounds) -> `devping` for the owner's card. After the build, fixes land through `fleet-train`'s merge-first cycle
(see `skills/fleet-train/CYCLE.md`, "The minimum cycle"). Python 3.10+ and git 2.38+ are needed for the scripts.
