"""One-line manager heartbeat: cloud supply vs sessions, landing health, plan branches; says how many builder runs to fire.
Laptop scripts cannot start cloud sessions; only the manager chat can (routine run). Run from the scripts dir.
It is a health check, not a liveness check: a train that is alive but landing nothing for hours looked healthy to a
liveness-only beat for 6 h. Every unhealthy signal prints as an ALARM naming its fix; the manager fixes each one in the
same beat. Add a check here whenever a new failure mode is found.
Every subprocess call has a timeout: one hung call must not hang the beat."""
import shutil
from pathlib import Path
import json, os, subprocess, sys, time
import harness as h
import beat_alarms

TIMEOUTS = []


def run(cmd, timeout=120, **kw):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        TIMEOUTS.append(" ".join(map(str, cmd))[:60])
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")


cs = beat_alarms.cloud_status(run)
ev = h.read_events()
now = time.time()
landed1 = sum(len(e.get("rows", [])) for e in ev if e.get("event") == "land" and now - e.get("ts", 0) < 3600)
plans = run(["git", "ls-remote", "origin", "refs/heads/plan/cloud-*"], cwd=str(h.REPO)).stdout.count("\n")
landed2 = sum(len(e.get("rows", [])) for e in ev if e.get("event") == "land" and now - e.get("ts", 0) < 7200)
queue = h.load("queue.json", [])
alarms = []
lg = h.ST / "last-gate.txt"
# a gate older than the gate lock's last take was already handled by that run: ignore it
born = h.ST.joinpath("train.lock").stat().st_mtime if (h.ST / "train.lock").exists() else 0
try:
    base = json.load(open(h.ST / "unit-baseline.json", encoding="utf-8")).get("fails", [])
except Exception:
    base = []
if base:
    alarms.append(f"MAIN-RED {len(base)} unit tests red on main (unit-baseline.json): brief a fix agent (clean-start/clean-submit)")
alarms += beat_alarms.known_red(h) + beat_alarms.repeat_test(h, ev) + beat_alarms.lost_work(ev, now)
alarms += beat_alarms.origin_behind(lambda *a: run(["git", *a], cwd=str(h.REPO)).stdout)
_tev = h.ST / "trunk-events.jsonl"  # trunk.py's push and verified events (merge-first projects)
if _tev.exists():
    alarms += beat_alarms.scaling([json.loads(x) for x in _tev.read_text(encoding="utf-8").splitlines() if x.strip()],
                                  int(cs.get("claimed", 0) or 0), now)
try:  # open fix requests nobody works on
    import alarm_handlers
    alarms += beat_alarms.open_requests(h, time.time(), lambda rel: alarm_handlers.request_lane(h, rel))
except (OSError, ValueError, RuntimeError) as e:  # a broken check is an alarm
    alarms.append(f"REQUEST-ERROR {type(e).__name__}: {str(e)[:120]}")
rj = [e for e in ev if e.get("event") == "reject" and now - e["ts"] < 7200]
if len(rj) >= 6 and len(rj) > 2 * landed2:
    alarms.append(f"REJECTS {len(rj)} rejects vs {landed2} landed in 2h: read the reasons, fix the shared cause")
count = {}
for e in ev:
    if e.get("event") == "reject":
        count[e["row"]] = count.get(e["row"], 0) + 1
loopers = [r for r, n in count.items() if n >= 4 and r in {q["row"] for q in queue}]
if loopers:
    alarms.append(f"REWORK rows rejected 4+ times still queued: {loopers[:5]} (needs a ruling, not another pass)")
# 2026-11-13: builders ran 2 min and quit with NO ROW for hours: 4 assignable rows, the rest waiting on 106 queued
# rows the stalled train had not landed. Supply = assigned + claimed; low supply with a big queue = land faster.
supply = (cs.get("assigned", 0) or 0) + (cs.get("claimed", 0) or 0)
if supply < 8 and len(queue) > 40:
    alarms.append(f"SUPPLY only {supply} rows for builders while {len(queue)} wait in the train queue: builders starve "
                  f"until the train lands (fix any gate red first; check batch time)")
stale = [c["row"] for c in h.load("claims.json", {}).values() if now - c.get("ts", now) > 3 * 3600]
if stale:
    alarms.append(f"STALE-CLAIMS {stale[:6]} held over 3h: release them")
if queue and now - min(q["ts"] for q in queue) > 4 * 3600:
    alarms.append(f"OLD-QUEUE oldest queued row waited {round((now - min(q['ts'] for q in queue)) / 3600, 1)} h")
# a stacked row held at pick (harness.carried_rows) whose carried row is neither queued, absorbed by a queued
# integration row (harness.lands_rows) nor claimed waits forever: name each one and what it waits for
_live = h.landing_ids(queue) | {c["row"] for c in h.load("claims.json", {}).values()}
_orph = {r: [d for d in ds if d not in _live] for r, ds in h.load("pick-held.json", {}).items() if set(ds) - _live}
if _orph:
    alarms.append(f"STACK-ORPHAN {len(_orph)} queued rows carry commits of rows neither queued, absorbed nor claimed: "
                  + "; ".join(f"{r} needs {m}" for r, m in sorted(_orph.items())[:10])
                  + (f"; +{len(_orph) - 10} more" if len(_orph) > 10 else "")
                  + ": rebase each onto main without them, requeue the carried rows, or, for an integration row that "
                  "absorbs them on purpose, clean-submit --absorbs")
free = shutil.disk_usage(h.ST).free / 1e9
if free < float(os.environ.get("HARNESS_MIN_FREE_GB", "60")):
    alarms.append(f"DISK {round(free)} GB free: clear old target dirs and stale worktrees")
try:  # a deps prune left fingerprints claiming deleted rlibs fresh: every test fails to link on a green main
    if "extern location for" in lg.read_text(encoding="utf-8", errors="replace") and now - lg.stat().st_mtime < 3 * 3600 \
            and lg.stat().st_mtime > born:
        alarms.append("CACHE-BROKEN the last gate could not link pruned rlibs (extern location ... does not exist): "
                      "drop the stale fingerprints in the train target")
except OSError:
    pass
if TIMEOUTS:
    alarms.append(f"BEAT-TIMEOUT {TIMEOUTS[:3]} timed out: the numbers above may be partial")
# the check's command line, which every version keeps
_chk = run([sys.executable, str(Path(__file__).parent / "brevity_check.py"), "--root", str(h.HOME), "--also", str(h.REPO)],
           timeout=120, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
_brev = [x for x in _chk.stdout.splitlines() if x.startswith("BREVITY ") and x != "BREVITY OK"]
if _chk.returncode not in (0, 1) or (_chk.returncode == 1 and not _brev):  # a broken check is an alarm
    alarms.append(f"BREVITY-ERROR exit {_chk.returncode}: {(_chk.stderr or _chk.stdout).strip()[-120:]}")
alarms += _brev[:5] + ([f"BREVITY +{len(_brev) - 5} more: py -3 brevity_check.py"] if len(_brev) > 5 else [])
if [e for e in ev if e.get("event") == "dispatch_error" and now - e["ts"] < 3600]:
    alarms.append("DISPATCH-ERROR alarm_dispatch.py failed in the last hour (events.jsonl dispatch_error)")
# every alarm has a handler (alarm_handlers.TABLE, run by alarm_dispatch.py): the manager sees only ESCALATE items
import alarm_dispatch, alarm_handlers
_disp = alarm_dispatch.annotate(h, alarms, alarm_handlers.TABLE, alarm_handlers.alarm_id, now)
h.save("health.json", {"ts": now, "alarms": [("ESCALATE " if st.startswith("ESCALATE") else "") + alarm_handlers.alarm_id(a)
                                             for a, st in _disp], "detail": alarms})
_esc = [f"{a} [{st}]" for a, st in _disp if st.startswith("ESCALATE")]
_handled = [f"{alarm_handlers.alarm_id(a)} [{st}]" for a, st in _disp if not st.startswith("ESCALATE")]
ping = Path.home() / ".claude/skills/devping/scripts/devping.py"  # optional owner card: ESCALATE items only
project = os.environ.get("HARNESS_PROJECT", "")
if _esc and ping.exists() and project:
    run([sys.executable, str(ping), "alert", project, "ESCALATE: " + "; ".join(a.split(" (")[0] for a in _esc)], timeout=60)
waiting = cs.get("waiting_for_a_session", 0)
fire = min(waiting, 30)  # scale builders to every assigned row; landing keeps up via the trial-merge batch pick
print(f"cloud claimed {cs.get('claimed')} waiting {waiting} | landed 1h {landed1} | plan branches {plans} | FIRE {fire}"
      + (" | HANDLED: " + "; ".join(_handled) if _handled else "")
      + (" | ESCALATE: " + " || ".join(_esc) + " -> the manager fixes each this beat" if _esc else
         "" if alarms else " | HEALTH OK"))
