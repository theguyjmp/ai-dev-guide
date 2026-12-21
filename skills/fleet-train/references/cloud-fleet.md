# fleet-train: Cloud fleet

The cloud kit and routines below serve every fleet. An all-at-once run's cloud leads (batches of 6 briefs, READY
lines, one trigger per batch) are in all-at-once references/manager.md "Cloud leads".

- Never run local builders on a gate machine; cloud routines run the writers (prompt: "read and do tools/cloud/BUILDER.md").

Scale with routines on staggered minutes, never by firing runs by hand.
`cloud.py assign --n N` claims frontier rows under slots 1000+ and publishes `assign/<row>.json` on branch `harness-cloud`.
Sessions claim, hand off and resume as CYCLE.md "Cloud writers" says.

- `collect` (every 5 min) expires claims silent for HARNESS_CLOUD_TTL (2 h); never stop it while sessions work.

It also tops assignments up to HARNESS_CLOUD_TARGET (40).

- Agent count is capped by the frontier and the verifier's throughput, not slots; run planners to grow the frontier.

| Kind | Detail |
|---|---|
| Planners | `PLANNER.md`; add a plan Lane to `cloud.LANES` (the shipped one lists only fix) |
| Fixers | `FIXER.md` |
| Planners and fixers | claim with `claim_task.sh <kind>` |
| Rebaser | `REBASER.md`, retired with the train: a conflicting push goes back to its writer |

- If sessions cannot reach the real repo, hand rows out on a private mirror carrying the real tree.

Move each finished branch over as a patch (`git diff base..branch` applied with `git apply --cached --3way`).
Then push it as any writer does.
The wrapper is not in cloud.py and stays thin: it only moves branches.

- Setup: copy `cloud/` to `<repo>/tools/cloud/`, fill setup.sh's "extra system deps" hook and probe one session (setup prints SETUP OK).

Then step 20 -> 50 -> 100 sessions while reverts and send-backs stay rare.
