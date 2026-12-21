# fleet-train: Manager loop

The heartbeat and alarms below serve every fleet. An all-at-once run adds its own beat items (the driver's lock, the
judge, the backup manager, cloud batches, the card): all-at-once references/manager.md.

- A 15-minute heartbeat (CronCreate, set on every manager start) runs `py -3 scripts/fleet_beat.py` and prints `FIRE n`.

Only the manager chat can start cloud sessions.
`fleet_beat` compares rows waiting with sessions running.
These are fixed in that same beat, never watched: `verified` not moving, a hold, an unavailable review.
A worker idle while work waits is fixed the same way.

- The project keeps `notes/MANAGER-PLAN.md`: the owner's goal, the open items in order and the land queue.

Every beat reads it first and moves the top open item one step, recorded there with the clock time.

- The heartbeat is a health check, not a liveness check; every alarm has a handler in `scripts/alarm_handlers.py`.
- Background collectors alarm on their own stale output and on stale `index.lock` files; a silent failure is a beat check.

| Alarm rule | Detail |
|---|---|
| `scripts/alarm_dispatch.py` | runs the handlers every 10 min: an idempotent auto-fix, or one headless `claude -p` per alarm from `scripts/alarm_briefs/` (at most 2 at once) |
| 2 failed attempts | ESCALATE, which the manager fixes |
| A failure mode found by hand | gets a new check in fleet_beat.py |
| TRAIN-* alarms | deleted with the train (PB18d); a beat count reads only the landing cycle's events |
| state/health.json alarms | show only while `ts` is under 20 min old |
| 3 h with nothing reaching `verified` while pushes wait | RED |
| Run stalled: nothing advanced the pipeline for 30+ min (owner question pending included) | take the recommended option as a ruling (never a loosened check), launch fix + watcher, tell the owner after; give it a beat check |

- Blocked supply is split by class across manager agents (CYCLE.md "Hourly batches").
- The owner's card (devping) is one message edited in place with owner-important events only.

`fleet_beat` sends ESCALATE items through it when HARNESS_PROJECT is set.

- Restart or stop a process only by request file between approval runs (specified: CYCLE.md "Operations").

| Operating rule | Detail |
|---|---|
| Webhooks | NEVER attach a GitHub push webhook to a builder routine |
| Pause flag (state/dispatch-off, ...) | names its reason and is lifted when it ends; list the ones present on every start |
| Headless `claude -p` runs | use the account the cloud is bound to |
| Unit runs | the gate caps test threads (4); the writer floor reads the same host baseline as the verifier |
| `index.lock` older than 10 min | workers and the verifier remove it when no git runs in that repo (specified) |
| A new config field | expand then contract: the reader first (missing field = today's behaviour), then the data, then its user; older shas stay readable |
| A document's random id | never enters its content hash |
