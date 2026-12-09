"""devping alert --urgent: the card line, plus one message of its own that @-mentions only the owner (owner 12-09: "if
something is that urgent, you should @ me in discord"); a plain alert pings nobody; an urgent alert with no owner id
set pings nobody.

Usage: py -3 tests/test_urgent.py"""
from __future__ import annotations

import json, os, subprocess, sys, tempfile
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="devping-urgent-"))
os.environ["DEVPING_HOME"] = str(HOME)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import devping  # noqa: E402

FAILS: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))
    if not ok:
        FAILS.append(name)


def run(*argv) -> list:
    """devping run as the scheduled job runs it; its JSON lines are the payloads a --dry run would send."""
    r = subprocess.run([sys.executable, devping.__file__, *argv], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "DEVPING_HOME": str(HOME)})
    if r.returncode and "Traceback" in r.stderr:
        raise RuntimeError(r.stderr[-800:])
    if r.returncode and r.stderr:
        raise SystemExit(r.stderr.strip())
    return [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]


run("setup", "--webhook", "https://discord.example/api/webhooks/1/x", "--owner-id", "424429632717324308")
run("add", "VOIDCAD", "--dir", str(HOME))
pings = lambda posts: [p for p in posts if "<@" in p["payload"].get("content", "")]  # noqa: E731
posts = run("alert", "VOIDCAD", "the desk is down", "--key", "desk-down", "--urgent", "--dry")
got = pings(posts)
check("an urgent alert posts one message @-mentioning the owner, and only the owner may be pinged",
      len(got) == 1 and got[0]["payload"]["content"].startswith("<@424429632717324308> **VOIDCAD**: the desk is down")
      and got[0]["payload"]["allowed_mentions"] == {"users": ["424429632717324308"]}, posts)
check("a plain alert pings nobody", pings(run("alert", "VOIDCAD", "a note", "--key", "plain", "--dry")) == [])
cfg = json.loads((HOME / "config.json").read_text(encoding="utf-8"))
cfg["owner_id"] = ""
(HOME / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
check("with no owner id set, an urgent alert pings nobody",
      pings(run("alert", "VOIDCAD", "down", "--key", "k2", "--urgent", "--dry")) == [])
try:
    run("setup", "--owner-id", "glassvaultstudio")
    refused = False
except SystemExit:
    refused = True
check("setup refuses a name in place of the numeric user id", refused)

# devping's own escalation: the card red AND the project chat quiet past its idle limit pings the owner (nobody is
# handling the stop); quiet while green, or red while the chat works, does not
chat = HOME / "chat"
chat.mkdir()
(chat / "s.jsonl").write_text("{}\n", encoding="utf-8")
os.utime(chat / "s.jsonl", (1, 1))
cfg = json.loads((HOME / "config.json").read_text(encoding="utf-8"))
cfg["owner_id"] = "424429632717324308"
(HOME / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
(HOME / "stats.py").write_text("import json, sys\nprint(json.dumps({'health': sys.argv[1]}))\n", encoding="utf-8")


def stats(health: str) -> str:
    """A stats adapter command whose card is `health`."""
    return '"%s" "%s" %s' % (sys.executable, HOME / "stats.py", health)


for health in ("red", "green"):
    run("add", "P" + health, "--dir", str(HOME), "--chat-dir", str(chat), "--stats-cmd", stats(health), "--idle-min", "1")
    cfg = json.loads((HOME / "config.json").read_text(encoding="utf-8"))
    cfg["projects"]["P" + health]["cycle_ts"] = 1.0
    (HOME / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
red, green = (pings(run("tick", "P" + h, "--dry")) for h in ("red", "green"))
check("the card red and the project chat quiet: the owner is pinged (nobody is handling the stop)",
      len(red) == 1 and "project chat has been quiet" in red[0]["payload"]["content"], red)
check("the chat quiet while the card is green: no ping (owner 12-09: not for what is already handled)", green == [], green)
print(f"{len(FAILS)} failed" if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
