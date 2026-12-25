---
name: devping
description: Put a project on the owner's Discord dashboard (one card per project, edited in place) and show owner-important alerts on it. Use when the owner says "devping", "add this project to discord", "notify me", or when a project chat starts or ends a dev cycle, has stopped work, or has something the owner must know quickly.
---
> **RULE ZERO:** one owner per capability: never a second engine, store, authority or copy of anything.

# devping

**First step, every time:** run `python3 ~/.claude/skills/dev-setup/scripts/check_skills.py` (Windows: `py -3 %USERPROFILE%/.claude/skills/dev-setup/scripts/check_skills.py`).
What it does and what to do with its line: `~/.claude/skills/fleet-train/CYCLE.md`, "Hooks and always-current skills".
Requires: the overhaul-build skill installed beside this one; scripts import its `fntable.py` (the one FUNCTIONS reader) and `drivelock.py` (the one process-tree killer), its tests `testcheck.py`.

One Discord card per project, edited in place, shows how the project is doing.
Alerts are lines on that card ("last alert ..."), only for what the owner must act on soon.
devping never posts a second message, and a reposted card is sent silently.
A scheduled job runs `tick` every 5 minutes for every registered project.

Tool (written `devping` below):
- Windows: `py -3 ~/.claude/skills/devping/scripts/devping.py` (in cmd: `py -3 %USERPROFILE%/.claude/skills/devping/scripts/devping.py`)
- macOS / Linux: `python3 ~/.claude/skills/devping/scripts/devping.py`

The tool lives in the skill folder, which skill updates replace whole.
The user's files live in the data dir `~/.claude/devping/`: `config.json` (webhook, projects) and `state/` (card ids, alert history, `devping.log`).
Never put either inside the skill folder, never commit them, never print the webhook: it is a secret.

## One-time setup (per machine)
1. In Discord: channel settings, Integrations, Webhooks, New Webhook, Copy Webhook URL.
2. `devping setup --webhook <webhook URL>` creates the data dir and prints this machine's schedule command. Run it once:
   - Windows (Command Prompt): `schtasks /Create /F /TN devping /SC MINUTE /MO 5 /TR "\"<path>\pythonw.exe\" \"<path>\devping.py\" tick"`.
   - macOS / Linux: `crontab -e`, add `*/5 * * * * "<python3>" "<path>/devping.py" tick >/dev/null 2>&1`.
3. Optional: `--bot-token <token> --channel-id <id>` lets devping repost the card silently when 3 or more messages bury it.

On Windows the task must use `pythonw.exe` (python.org installs ship it), so no console window ever pops up.
The webhook comes only from `config.json` or `--webhook`; there is no default.
Without a bot token the card is only edited in place.
Errors from scheduled runs go to `~/.claude/devping/state/devping.log`.

## Register this project (once)
`devping add <Name> --dir <project dir> [--stats-cmd "<cmd>"] [--publish-cmd "<cmd>"] [--chat-dir <dir>] [--webhook <url>] [--idle-min 20]`
- The name is the project's stable id for its card, state and alerts. Never rename: `remove`, then `add`.
- `--chat-dir` defaults to the transcripts folder (`~/.claude/projects/<slug>`) for a chat in `--dir`; otherwise pass the chat's own folder.
- `--webhook` only when the owner wants this project in its own channel.
- `--stats-cmd` adds the adapter's data (see the adapter section); without it the card shows chat activity and the cycle.
- `--publish-cmd` (optional) is started, not awaited, after every tick, to refresh the project's own dashboard.
- Check it: `devping tick <Name> --dry` prints the card as JSON, changed or not, and sends nothing.

## During a cycle
- `devping start <Name>` when a dev cycle begins; `devping stop <Name>` when it ends (grey card, no alerts).
- `devping alert <Name> "<one sentence>" --key <stable-key>` ONLY for owner news: blocked, work stopped, data at risk, done.
- Add `--urgent` only when the OWNER must act within the hour or data is at risk.
- `devping note <Name> "<short line>"` is a standing card line for other news; `note <Name> ""` clears it.
- Routine progress never becomes an alert: the card already shows it. Never post a second status message.
- Built-in alarm: the card shows "the project chat has been quiet" after `--idle-min` minutes without chat writes.

Blocked means waiting on the owner for a decision, credentials or a payment; at risk includes money.
An alert shows on the card as "last alert" for at most 6 hours: one from `devping alert` for all 6, one from the
stats adapter or devping's own checks (chat idle, low pace) only while it is still raised.
The same key shows again at most once per `--cooldown` minutes (default 30).
At most 4 alerts per project per hour; the rest are held back and counted on the card.
Urgent means something only the owner can do: a sign-in, a payment, a decision.
Never use `--urgent` for a problem the project chat is already fixing.
devping itself pings when the card is red AND the chat is quiet: nobody is handling the stop.
An urgent alert also posts one message @-mentioning only the owner, so their phone pings (the card is silent).
It needs `devping setup --owner-id <numeric Discord user id>` (right-click your name in Developer Mode, Copy User ID).
The alarm waits 15 minutes into a cycle and stays off when the adapter says `quiet_ok`.

Other commands: `devping list`, `devping remove <Name>` (the Discord card stays), `devping tick [<Name>]`.
`--dry` (or `--dry-run`) on `start`, `stop`, `alert`, `note` and `tick` prints each Discord payload as JSON and saves nothing.

## Stats adapter (--stats-cmd)
A small read-only command in the project that prints ONE JSON object to stdout, run by `tick` in `--dir`. Keep it fast (under 60 s; ended with its child processes at 180 s) and windowless. Every key is optional; unknown keys are ignored:

```json
{"health": "green|amber|red", "headline": "...", "progress": [done, total],
 "fields": [{"name": "...", "value": "...", "inline": true, "short": "..."}], "links": [{"name": "...", "url": "..."}],
 "tiles": [["name", "value"]], "lines": ["..."], "alerts": [{"key": "...", "text": "...", "cooldown_min": 120}],
 "quiet_ok": false,
 "pace": {"left": 800, "approved_times": [1800000000], "agents": 10, "lines_per_unit": 230, "window_h": 24}}
```

- `progress`: two whole numbers, `0 <= done <= total`, or `null` when unknown.
- `fields`: the first 12 show as a two-column table; `short` replaces the name there, and bold is stripped.
- `tiles`: `[name, value]` pairs; when present they replace `fields` and show as one aligned code block.
- `lines`: up to 12 markdown lines under the tiles' code block, for rows such as usage bars.
- `alerts`: what the adapter sees as owner-important, recorded with the same dedup, cooldown and cap as `devping alert`.
- `quiet_ok`: true lets the chat sit idle without the alarm; devping ignores it while health is red.
- `pace`: feeds the pace check below; devping adds its tiles, its alert and amber health.
- When it crashes, is late or breaks the contract, the card keeps the last stats, headed "measured 8:40 PM"; a green card turns amber after 30 minutes. With no stats yet it is red with the reason. Each reason is in `devping.log`.

A `fields` value holding a Discord time like `<t:1700000000:R>` goes on the card's time line instead.
A tiles block holds up to 23 rows; names are cut at 14 characters; bold and backticks are stripped.
Keep a tile row under about 55 characters so it does not wrap on a phone.
With tiles, the description keeps only the progress bar, the note and the last alert.
`"urgent": true` on an alert also @-mentions the owner, as `alert --urgent` does.

## Pace (the expected speed, the finish and agent health)
`scripts/pace.py` is the one owner; an adapter only feeds `pace` numbers and never computes a pace.
- `left`: units still open. `approved_times`: epoch seconds of each unit approved in the last `window_h` hours.
- `agents`: builder agents working now. `lines_per_unit`: the project's measured median finished lines per unit.
Speeds are data in `scripts/pace_benchmark.json`, each with its source and date; edit them there only.
- Agent: measured on three fixed tasks in a pinned open-source repo (`calibration/`), median of 3 fresh sonnet builders.
- Human: 12.8 finished lines per developer-day, McConnell's COCOMO II figure of 3,200 a year for 10,000 lines.
Expected rate is agents x agent lines per hour / `lines_per_unit`.
The human works 8 hours, 5 days a week.
The card gains Expected, Actual and Human tiles, each with its rate and finish.
It also gains Pace (the share of expected) and Speedup (finish time against the developer's).
The adapter shows no ETA of its own; Actual is the pace's.
devping samples the agents every tick, so approvals are compared with agent-hours over the same window.
Under half the expected pace for over an hour turns a green card amber and raises the `pace-low` alert.
Half, because approvals come in batches; an hour, so a ramp-up or one slow batch never alarms.
The alert and a card line name the causes to check.
They are rules grown, files too large, blocked prerequisites, gate time and idle sessions.
Six agent-hours and six hours of samples are needed first; before that Pace reads unknown, never low.
A project slower than expected is broken, so never edit the speeds to match it.
The calibration includes reading code, tests, the full suite and a commit, but not landing, which is project-specific.
To re-measure, run `calibration/prepare.py` once per task, each into its own empty folder.
Give each folder to a fresh builder agent.
Time each run to a green commit and count finished lines as CALIBRATION.md says.
Store the median and the runs in the JSON.

Rules every adapter keeps (each one was learned from a card that lied):
1. **Total counts the WHOLE platform:** planned rows, unmoved roadmap rows and any separate track, not one plan alone.
2. **Each row counts once, and only while open.**
3. **The card survives re-planning:** nothing may drop to 0 because the plan was redrawn.
4. **Report `main` and `verified` apart:** what landed and what the full verification passed are different facts.
5. **`quiet_ok` only while work is measurably moving** (main moved recently, a verifier is gating), never on red.
6. **A probe error reads as unknown, never as 0.**

Skip a roadmap row the plan already holds, or marks as moved, split or carried.
Skip a roadmap row the plan holds as lettered parts (R10 as R10a, R10b).
A repeated id counts once.
The adapter owns "is a roadmap row open" in one function.
A planner that also lists roadmap rows calls it, never a second test.
Done counts the plan's units plus the older packets their `replaces` cells absorb.
An absorbed packet is done when it, or any packet absorbing it, landed.
The rate counts every fix push on main, not only the new plan's ids.
Problem counts come from the class gate's own ratchet counts.
Until the gate lands they stay at the plan's day-one baseline, shown as "not measured", never 0.
A failed git call, a missing file or a dead process shows "unknown" (and amber), never empty.

Reference adapter: `scripts/stats_example.py` (tested by `py -3 scripts/tests/test_stats_example.py`, which prints
ALL PASS). It reads, all from git at `--main`:
- the plan (`--functions`, default `spec/FUNCTIONS.md`): table rows with `id` and `status` columns; `--done-status` (default `proven`) rows count as proven;
- the roadmap (`--roadmap`, optional): rows with an `id` column; a `track` column marks the separate track;
- pushes: first-parent commits whose subject tags an id in brackets, `[F01]` (`--tag-re` to change);
- `--verified <ref>` (optional) and `--problems <gate list of "path count" lines> --problems-baseline <N>`.

An optional `replaces` column in the plan lists the older ids a row absorbs.
A roadmap row saying "moved to <plan file stem>" is already in the plan, e.g. "moved to FUNCTIONS" for `spec/FUNCTIONS.md`.
Any other wording in that cell still counts.

Its card is three blocks, DONE, NOW and LEFT, from one table (`BLOCKS`): a new number is one more `Row` with the function that reads it.
A row without a value yet is left out and named once in the last line, "not measured yet".

Register it with, for example:
`devping add MyApp --dir . --stats-cmd "py -3 %USERPROFILE%/.claude/skills/devping/scripts/stats_example.py --roadmap spec/ROADMAP.md --verified verified"`
On macOS / Linux use `python3 ~/.claude/skills/devping/scripts/stats_example.py ...`.
A project with different plan or landing records writes its own adapter, against the same contract and rules.
