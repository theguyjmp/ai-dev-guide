# all-at-once: running the run (manager)

The heartbeat mechanism, alarms and their handlers, and the operating rules shared by every fleet are fleet-train's
references/manager-loop.md; the cloud kit and routines are its references/cloud-fleet.md. This file adds only what
an all-at-once run needs on top.

## The beat
- Every beat (under 20 minutes apart, also while waiting): read the card, fetch, list hand-backs, relaunch or rule
  on each (a coded row red only in another row's stub is done with typed waits, never relaunched), refill free slots from the launch queue (never held
  for deps or waves), and write one line to the run log with the clock time read in that turn (never estimated).
- One manager runs the driver's step doors. A backup manager (a headless tick on another machine, for when the main
  chat's account runs out) runs only when the main beat is older than its threshold. Each main beat also touches the
  backup's beat file, so the two never run `next` side by side.
- Never run a door that takes the driver's lock for long (`next`, a long `check`) while lanes are inside a short
  locked door (`brief`, `root`, `give`): launch new lanes first, then run it. Lanes never call the driver after their
  brief. Judging runs outside the lock (`judge`), detached, its log polled.
- A judged-tip count flat for 30 minutes while tips are pushed is an alarm (the outcome number, not activity).
- A long door runs detached on the driver's host with its log in the run's state folder; an ssh session that drops
  must not kill it.

## Cloud leads
- A dispatcher (a cheap model) briefs up to N rows with `--host cloud` and writes them in batches of 6, each batch
  file finished with a `READY b<n>` line as soon as it is full, never all at the end (the driver's lock serializes
  briefs, so waiting for the whole list idles the cloud).
- A firer loop watches for READY lines and fires one cloud trigger per batch: "start one subagent per brief,
  verbatim; fetch the row's branch; push it; print brief|branch|sha per brief". One trigger per batch, never a
  trigger per row and never a push webhook.
- A refused brief (one-owner, a stale stacked tip, NEEDS-LIFT) is listed by the dispatcher with its reason and goes
  back to the manager, not retried blind.
- Cloud sessions use no local RAM or disk; their cap is the cloud host's `max_agents`.

## Environment gaps
A test needing something the cloud image lacks (a native library, a GPU, a display) cannot be proven there. The
hand-back says so, the row's other gates still pass, and those tests are proven on a local host before or at the
combine. Never mark such a test passed or skipped.

## Machine limits
- Capacity file: each host's name, kind (local or cloud), `max_agents`, disk path, `agent_ram_gb`, `agent_disk_gb`,
  and `here` (the driver's host). A local host's cap is min(`max_agents`, out + room), room =
  min(free RAM / agent_ram_gb, (free disk - floor) / agent_disk_gb), less agents admitted after the reading. A
  launch needs a fresh reading of its host (minutes old); no reading = cap 0.
- Disk floor: 30 GB free. Build targets are the big cost (a clone up to ~8 GB, a target 5-9 GB): delete finished
  lanes' targets and clean, pushed worktrees every beat the disk is under twice the floor.
- CPU contention: builds at below-normal priority, always. Builds at normal priority starved git (calls went from
  1 s to 12 s) and the cloud collector went silent. Measure the rows a host can build at once (the pilot's desktop
  build host was CPU-bound at about 9) and cap there, not at RAM.
- A build that idles at zero CPU for 10+ minutes is a lock or a hung compiler: find the holder; kill by PID only.
  Tests never hang silently: the driver's one test runner turns no progress into a red `Hung` with its names.

## The card
`scripts/card.py` is the devping stats adapter. The driver writes the run-state file (one writer); the card counts
every task once: done (all gates green at the tip) fills the bar, blocked-on is waiting, then coding, not launched.
Main's own proven percent stays as is and the run's figure is marked "not on main". After a reopen the done count
can drop (tips lack the new contracts head): tell the owner why in one line.

## Rulings
The run keeps one rulings file (`scripts/rulings.py`): each ruling numbered (K1, K2 ...; D<n> stays spec/DECISIONS.md's),
appended with its clock time, never edited (amend with K3a), quoted by number in the briefs it changes. A
ruling a lane needs goes into the row brief's manager lines the same beat. Repeated failures get a root-cause agent
and a check in the same beat; the ruling names the check.

## Contract gaps
One list in the run's state folder. The manager decides gaps in one batch: a next-contracts agent prepares every gap
on a local branch while lanes keep coding; reopen, gate tests, pre-check, freeze, blind check and the re-port list
happen together at a quiet point. Lanes never wait on the re-check: briefs use the last pushed contracts head that
passes the script checks. Rows a ruling adds or splits join by `add-row`, never by hand-edited run state.
