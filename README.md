# ai-dev-guide

Claude Code skills for rebuilding a project, or building a new one, with a fleet of AI agents.

- `skills/overhaul-check`: scores a codebase and decides whether it needs nothing, refactors, a partial rewrite, or a full overhaul.
- `skills/overhaul-plan`: turns an overhaul verdict into a short, audited rebuild spec timed in agent-hours, with a live dashboard.
- `skills/overhaul-build`: runs the master agent that carries out that spec, the one engine for both build flows: every row builds at once on stubs, reviewed rows land in batches, and the proof follows.
- `skills/fleet-train`: runs short-lived builder agents on planned rows and lands their work merge-first (a push reaches main after its affected checks; a sharded verifier runs the full suite behind, bisects and auto-reverts, and releases come from the `verified` ref), with work lists fixed by problem class and claims that never overlap. Replaces drive.py for the build phase.
- `skills/overhaul-difference`: compares the rebuilt project with the original, from measurements only, and publishes the difference as a dashboard.
- `skills/dev-setup`: installs Git and the GitHub CLI, signs you in, installs these skills, their two hooks and the agent rules, creates your project folder, then walks you through dev-prep, dev-plan and dev-build.
- `skills/dev-prep`: brainstorms a new project with the owner in multiple-choice rounds plus research into similar apps, and writes a feature map of what to build now, later or maybe.
- `skills/dev-plan`: turns that feature map into checked contracts (functions, architecture, failing acceptance tests) in a private repo, following overhaul-plan without the old-project steps; done when `fresh_check.py` reports 0 misses.
- `skills/dev-build`: builds that plan with overhaul-build's drive.py harness until every function is proven and the blind proof-check finds it real.
- `skills/devping`: puts a project on the owner's Discord as one card edited in place; owner-important events (blocked on the owner, work stopped, cycle done) show on it, routine progress never does.

How the dev cycle and harness work, with charts: [docs/how-the-dev-cycle-works.md](docs/how-the-dev-cycle-works.md)

## Quick start (Windows)

Open PowerShell (Start menu, type `PowerShell`, press Enter), paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/theguyjmp/ai-dev-guide/main/install.ps1 | iex
```

It installs what is missing (Git, Python, the GitHub CLI, Claude Code), signs you in to GitHub, installs these skills,
then opens Claude Code in `Documents\AppDevelopment` and starts `dev-setup`. dev-setup asks for your first project's
name, creates its folder and walks you into `dev-prep`. Pasting the line again is safe: finished steps are skipped.

Later: open PowerShell, `cd` to the project folder and run `claude`. `/remote-control` lets you follow the session
from your phone. To stop permission prompts, start it with `claude --dangerously-skip-permissions` instead (Claude then
runs every command without asking).

Other systems: copy the folders in `skills/` into `~/.claude/skills/`, open Claude Code and say "dev-setup".

The path for a new project: `dev-setup` (tools, sign-in, skills, rules, folder) -> `dev-prep` (feature map) ->
`dev-plan` (checked contracts, repo) -> `dev-build` (drive.py builds every function at once and lands them in batches, aiming at about 10 minutes of waiting per step: a batch gate, a review, a full regate); `fleet-train` is the
alternative for a build with many agents, on the same engine and the same stub and batch rules (merge first: a push reaches `main` after its affected checks, the full suite runs behind it
and moves `verified`, the one mover of `main`; audit findings are fixed by problem class; see `skills/fleet-train/CYCLE.md`, "The minimum
cycle") -> `devping` for the owner's card. Python 3.10+ and git 2.38+ are needed for the scripts.
