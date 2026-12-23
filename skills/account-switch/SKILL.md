---
name: account-switch
description: Run Claude Code so it never stops on one account's usage limit, as ordinary terminal tabs (many at once) or as one manager (interactive, or headless ticks on a schedule) - it marks the account limited until its reset, carries the conversation to the next signed-in account and resumes it there. Use when the owner says "account switch", "never stop on the usage limit", "run the manager on all my accounts", "add an account", "which accounts are signed in", "switch this tab to my other account", or sets up a long-running manager on a project.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# account-switch

Requires: the overhaul-build skill installed beside this one; scripts import its `drivelock.py`, scripts/tests its `testcheck.py`.

One command, `scripts/account_switch.py`, owns: the account pool record, usage-limit detection, the switch choice,
session carry-over, the headed and headless modes, and the account commands; its modules `tabs.py` (ordinary sessions)
and `shared_home.py` (one home for many logins) are reached through it. A project keeps only a config file
and, for headless mode, its tick prompt file. Never copy the script into a project: call the installed one.

## How it works
- **Accounts** are Claude Code config folders (`CLAUDE_CONFIG_DIR`), one login each, kept home-relative
  (`~/.claude-<label>`) so one pool record fits every machine. `~/.claude` is the default login.
- **Pool record** (JSON, the path the config names): accounts in switch order (label = stable id), limits by label,
  the current account, the last outside beat. It is the project's one store of account settings: each account also
  carries its Claude Code cloud environment and routine ids (`cloud`), and the record names the account the project's
  cloud is bound to (`cloud`: label, since, previous). Project tools read it with `Pool.load` and change it only in
  `with Pool.edit(path) as pool:` (one lock, so a tick, a beat and a tool never lose each other's change); they keep
  no second account file. Version 1 records read as version 2 with empty cloud fields.
- **Twins**: two folders signed in to one Claude account (the `accountUuid` in the folder's `.claude.json`, else the
  email) are one account: a limit marks both. `all_limited(pool, now)` gives the first reset once every account is
  limited (a project's owner alarm).
- **Limit detection**: headed and headless, a StopFailure hook (error `rate_limit` or `billing_error`) is injected per
  launch with `--settings`, so no settings file is edited. It writes its input to a marker the launcher watches.
  Headless also reads the `-p --output-format json` reply (`is_error`, 429, "You've hit your ... limit · resets 5am").
  The reset time comes from the message; without one, the account is tried again after an hour.
- **Switch**: the launcher ends the process it started, copies the session's transcript
  (`<config>/projects/<project>/<session>.jsonl` and its side folder) into the next ok account's folder, and runs
  `claude --resume <session>` there with a short "continue" prompt. Same session id, same conversation.
- **Headed**: `account_switch.py --config <file>` holds the manager lock for the whole session (it waits for a running
  headless tick first).
- **Headless**: `--headless --once` runs one tick: the tick prompt with `claude -p`, a fresh session per tick, resumed
  only across a switch. It skips when another manager holds the lock, or when an outside manager wrote `beat` within
  `skip_beat_min`. `--headless` alone loops every `interval_min`. Exit 3: every account is limited.
- The child gets `ACCOUNT_SWITCH_LABEL` (the account it runs on) so a tick can pick per-account resources.

## Set it up on a new project
1. Write the config, e.g. `<project>/tools/manager.json` (paths relative to this file):
   ```json
   {"pool": "../state/account-pool.json", "cwd": "..", "tick_prompt": "manager-tick.md",
    "interval_min": 20, "claude_args": ["--permission-mode", "bypassPermissions"], "skip_beat_min": 25}
   ```
   Keep the pool file out of git (it is machine state). `skip_beat_min` 0 = never skip.
2. Write the tick prompt file (headless only): what one manager tick reads, decides and runs, and the one line it
   prints. Everything it needs lives in the repo or state, not in a chat.
3. Add the accounts, one per login (`S` = `py -3 ~/.claude/skills/account-switch/scripts/account_switch.py --config <config>`):
   - `S add <label>` makes `~/.claude-<label>` and opens the browser login for it (`--config-dir` for another folder,
     `--no-login` when that folder is signed in already). Add the default login as `S add main --config-dir ~/.claude`.
   - `S list`: label, folder, signed-in email, plan, ok or limited-until; `*` marks the current account; twins named.
   - `S check`: exit 1 and the login command for each folder not signed in.
   - `S remove <label>`: drops it from the pool; its folder stays unless `--delete` (never `~/.claude`).
4. Prove the carry-over once on two different accounts: `S carry-test <label1> <label2>` (prints CARRY PASS).
5. Run it: headed `S` in a terminal; headless as a scheduled task every `interval_min` with `--headless --once`
   (Windows: `schtasks /create /tn <name> /sc minute /mo 20 /st 00:17 /tr "conhost.exe --headless cmd /c <S> --headless --once >> <log> 2>&1"`,
   then make it run in session 0: `powershell -c "Set-ScheduledTask <name> -Principal (New-ScheduledTaskPrincipal
   -UserId $env:USERNAME -LogonType S4U)"`. An "Interactive only" task runs in the signed-in desktop, where every
   program the tick starts can die at start (0xC0000142) and the log stays empty; cron elsewhere). Headless log lines
   start with the local time. A manager not started by the launcher (a chat) runs `S beat` each tick so headless skips it.

## Tabs: ordinary sessions on every account
For a person's own terminals. Any number of tabs share one pool; there is no manager lock.
1. Config, e.g. `~/.account-switch/tabs.json`: `{"pool": "pool.json", "tabs": true}`. Then write the command:
   `S tab launcher <name>` puts `<name>` (PowerShell, cmd, POSIX shell) in `~/.local/bin`; it refuses a name in use.
2. Accounts: `<name> add main --config-dir ~/.claude --no-login`, then per login `<name> add <label> --no-login` and, by the
   owner, `<name> login <label>` (check in the browser which account is signed in there).
3. `<name> [claude arguments]` opens a session. At a usage limit the tab goes on by itself, same conversation, on the next
   account that is signed in and not limited. With none free it stays open and looks again every minute.
- By hand: `<name> use <label>` sets the account of the next sessions; `!<name> move <label>` typed inside a session moves
  that tab (from another terminal: `<name> move <label> <tab>`, ids from `<name> tabs`). Also `list`, `check`, `remove`.
- Claude Code's own subcommands (`<name> mcp ...`, `update`) run as plain `claude`, on `~/.claude`.
- **Shared** with `~/.claude` by links (`shared_home.SHARED_DIRS`, `SHARED_FILES`): transcripts and memory, skills, agents,
  commands, rules, plugins, settings, prompt history, plans, checkpoints; CLAUDE.md by an import line; the user's MCP
  servers by `--mcp-config`; folder trust and the first-start answers are copied into the account's `.claude.json`.
- **Not shared**: the login, claude.ai connectors, sign-ins to MCP servers, servers added at local scope, caches. A real
  file or folder already in an account's folder is left alone and named (`NOT SHARED`).
- `remove <label> --delete` removes links as links; nothing in `~/.claude` is touched.
- A switch ends the old process, so its background shells and subagents end too. A session with `--bare` or `--safe-mode`
  runs no hooks and does not switch.
- Tabs turn off Claude Code's "This session belongs to another account" question: put only accounts in one pool that may
  see each other's conversations.

## Limits of the design
- The launcher ends only the process it started. A chat started without it does not switch.
- One lock per pool record: two machines with their own pool files can both tick; use `beat` across machines.
- Each account needs its own login in each folder on each machine; `S check` lists the missing ones.

## Changelog
See git history of this folder.
