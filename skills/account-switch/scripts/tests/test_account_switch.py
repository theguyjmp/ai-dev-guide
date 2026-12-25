"""account_switch: limit parsing on real CLI replies, the switch choice, twins, session carry-over, the headless and
headed switch with a fake child, the pool record and the account commands.

Usage: py -3 tests/test_account_switch.py"""
from __future__ import annotations

import json, os, sys, tempfile
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import account_switch as A  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

NOW = datetime(2026, 12, 18, 9, 0).timestamp()  # a Friday, this machine's zone
SID = "00000000-0000-4000-8000-000000000000"
# A real `claude -p --output-format json` reply of an account at its weekly limit (ids zeroed, fields cut).
REPLY_LIMIT = json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                          "api_error_type": "rate_limit_error", "api_error": "usage_limit_reached",
                          "result": "You've hit your weekly limit \u00b7 resets 5am", "session_id": SID})
REPLY_OK = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "hi", "session_id": SID})
# A real StopFailure hook input for the same limit (paths and ids replaced).
HOOK_LIMIT = {"session_id": SID, "transcript_path": "x.jsonl", "cwd": ".", "hook_event_name": "StopFailure",
              "error": "rate_limit", "last_assistant_message": "You've hit your weekly limit \u00b7 resets 5am"}
# An account out of credit: the CLI's words (2.1.352), the reply's and the hook's shape constructed.
CREDIT = "Credit balance too low \u00b7 Add funds: https://console.anthropic.com/settings/billing"
REPLY_CREDIT = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": CREDIT, "session_id": SID})
HOOK_CREDIT = {**HOOK_LIMIT, "error": "unknown", "last_assistant_message": CREDIT}
KINDS = {"limit": (REPLY_LIMIT, HOOK_LIMIT), "credit": (REPLY_CREDIT, HOOK_CREDIT)}  # a fake child's out-of-usage replies


def at(text: str) -> datetime:
    return datetime.fromtimestamp(A.reset_at(text, NOW))


# ---------------------------------------------------------------- limit parsing
check("no limit in a normal reply", A.limit_until("Done: the credit card form validates.", NOW) is None)
check("weekly limit, time only: next 5am", at("You've hit your weekly limit · resets 5am").timetuple()[2:5] == (19, 5, 0))
check("session limit later today", at("You've hit your session limit · resets 3:45pm").timetuple()[2:5] == (18, 15, 45))
check("month and day", at("resets Dec 23, 3am").timetuple()[1:4] == (12, 23, 3))
check("weekday: the coming Monday", at("resets Mon 12:00am").timetuple()[2:4] == (21, 0))
check("old CLI epoch form", A.reset_at("Claude AI usage limit reached|1797000000", NOW) == 1797000000.0)
check("limit with no reset: held an hour", A.limit_until("You're out of extra usage", NOW) == NOW + A.HOLD_S)
check("named zone parses (or falls back)", A.reset_at("resets 5am (America/Chicago)", NOW) is not None)
until, sid = A.result_limit(REPLY_LIMIT, NOW)
check("headless reply: limit and session", until is not None and until > NOW and sid == SID, until, sid)
check("headless ok reply: no limit", A.result_limit(REPLY_OK, NOW)[0] is None)
check("headless 429 without text: held", A.result_limit(json.dumps({"is_error": True, "api_error_status": 429}), NOW)[0]
      == NOW + A.HOLD_S)
check("headless other error: no limit", A.result_limit(json.dumps({"is_error": True, "result": "boom"}), NOW)[0] is None)
check("hook: rate_limit is a limit", (A.hook_limit(HOOK_LIMIT, NOW) or 0) > NOW)
check("hook: server_error is no limit", A.hook_limit({**HOOK_LIMIT, "error": "server_error"}, NOW) is None)

# Every out-of-usage reply marks the account. R: words in the CLI 2.1.352 binary; C: constructed.
OUT = {"weekly limit (R)": "You've hit your weekly limit \u00b7 resets 5am",
       "a model's weekly limit (R)": "You've reached your Fable limit for this week. Switch models?",
       "old usage limit (C)": "Claude usage limit reached. Your limit will reset at 5pm",
       "spend limit (R)": "Spend limit: spend limit reached \u00b7 resets Jan 1, 12am",
       "credit too low, API (R)": "Your credit balance is too low to access the Anthropic API",
       "credit too low, short (R)": CREDIT,
       "credit exhausted (C)": "ERR 403 Credit balance exhausted for this organization",
       "out of usage credits (R)": "You're out of usage credits. Run /usage-credits to continue or switch models with /model.",
       "usage credit limit (R)": "usage credit limit reached",
       "quota exceeded (C)": "ERR 429 Quota exceeded for this account",
       "insufficient quota (C)": "insufficient_quota: you exceeded your current quota",
       "usage credits required (R)": "Opus requires usage credits",
       "overage not enabled (C)": "Overage not enabled: turn on extra usage to continue",
       "billing required (C)": "ERR 402 billing_error: payment required",
       "429 naming a reset (C)": "ERR 429 rate_limit_error \u00b7 resets 3:45pm"}
NOT_OUT = {"credit card (C)": "Done: the credit card form validates.",
           "billing page work (C)": "Fixed the billing page layout and the quota test.",
           "a routine's rate cap, no reset (harness)": "429 rate limited: too many runs of this routine this hour",
           "disk quota (R)": 'its own writes may have failed with "Disk quota exceeded"',
           "usage warning (C)": "You've used 90% of your weekly limit \u00b7 resets 5am",
           "approaching (C)": "Approaching usage limit \u00b7 resets 5pm",
           "server error (C)": "500 server_error: overloaded"}
for k, t in OUT.items():
    check(f"out of usage: {k}", (A.limit_until(t, NOW) or 0) > NOW, t)
for k, t in NOT_OUT.items():
    check(f"no limit: {k}", A.limit_until(t, NOW) is None, t)
check("credit, no reset named: held HOLD_S, then tried again", A.limit_until(OUT["credit exhausted (C)"], NOW) == NOW + A.HOLD_S)
check("429 naming a reset: until it", datetime.fromtimestamp(A.limit_until(OUT["429 naming a reset (C)"], NOW) or NOW)
      .timetuple()[2:5] == (18, 15, 45))
check("'will reset at 5pm' is its reset", datetime.fromtimestamp(A.limit_until(OUT["old usage limit (C)"], NOW) or NOW)
      .timetuple()[2:5] == (18, 17, 0))
check("headless credit reply: held", A.result_limit(REPLY_CREDIT, NOW)[0] == NOW + A.HOLD_S)
check("headless credit, not JSON: held", A.result_limit(f"warning: sign in soon\n{CREDIT}", NOW)[0] == NOW + A.HOLD_S)
for k, v in {"402": {"api_error_status": 402}, "billing_error": {"api_error_type": "billing_error"}}.items():
    check(f"headless {k} without text: held", A.result_limit(json.dumps({"is_error": True, "result": "x", **v}), NOW)[0]
          == NOW + A.HOLD_S)
check("hook: billing_error is a limit", A.hook_limit({**HOOK_CREDIT, "error": "billing_error"}, NOW) == NOW + A.HOLD_S)
check("hook: an untyped error whose text is out of credit is a limit", A.hook_limit(HOOK_CREDIT, NOW) == NOW + A.HOLD_S)

# ---------------------------------------------------------------- choice and twins
P = lambda: A.Pool([A.Account("a", "~/.c-a", "x@e"), A.Account("b", "~/.c-b", "x@e"), A.Account("c", "~/.c-c", "y@e"),  # noqa: E731
                    A.Account("d", "~/.c-d")])
p = P()
check("first account when none preferred", A.choose(p, NOW).label == "a")
check("prefer the current while ok", A.choose(p, NOW, "c").label == "c")
check("twins marked together", A.mark(p, "a", NOW + 99, "limit") == ["a", "b"])
check("next ok after a limited current", A.choose(p, NOW, "a").label == "c")
A.mark(p, "c", NOW + 99, "limit")
check("wraps past the end", A.choose(p, NOW, "c").label == "d")
A.mark(p, "d", NOW + 99, "limit")
check("all limited: none", A.choose(p, NOW, "a") is None)
check("an expired limit is ok again", A.choose(p, NOW + 100, "a").label == "a")

# ---------------------------------------------------------------- pool record
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "pool.json"
    q = P()
    A.mark(q, "c", NOW + 5, "x")
    q.current = "c"
    q.save(f)
    r = A.Pool.load(f)
    check("pool record round trip", r == q and isinstance(r.accounts[0], A.Account) and isinstance(r.limits["c"], A.Limit))
    f.write_text(json.dumps({"version": 99}))
    try:
        A.Pool.load(f)
        check("other version refused", False)
    except SystemExit:
        check("other version refused", True)

# ---------------------------------------------------------------- carry-over
with tempfile.TemporaryDirectory() as d:
    src, dst = Path(d) / "s", Path(d) / "t"
    (src / "projects" / "D--work").mkdir(parents=True)
    (src / "projects" / "D--work" / f"{SID}.jsonl").write_text('{"type":"user"}\n')
    (src / "projects" / "D--work" / SID / "subagents").mkdir(parents=True)
    (src / "projects" / "D--work" / SID / "subagents" / "x.jsonl").write_text("{}\n")
    got = A.carry(SID, src, dst)
    check("transcript copied to the same project folder", got == dst / "projects" / "D--work" / f"{SID}.jsonl" and got.exists())
    check("side folder copied", (dst / "projects" / "D--work" / SID / "subagents" / "x.jsonl").exists())
    check("no transcript yet: nothing", A.carry("missing", src, dst) is None)

# ---------------------------------------------------------------- switch with a fake child
TICK = "conductor tick\nits second line \u00b7 and \"quotes\"\n"  # cmd ends an argument at its first newline


class Child:
    """A fake claude process: headless writes its reply; headed stays up until ended, its hook marker written."""

    def __init__(self, argv, env, stdout, stdin, script):
        self.argv, self.label, self.rc, self.pid = argv, env["ACCOUNT_SWITCH_LABEL"], None, 1
        self.said = stdin.read().decode("utf-8") if hasattr(stdin, "read") else ""
        reply, hook = KINDS.get(script[self.label], (REPLY_OK, None))
        sid = argv[argv.index("--resume" if "--resume" in argv else "--session-id") + 1]
        marker = Path(json.loads(argv[argv.index("--settings") + 1])["hooks"]["StopFailure"][0]["hooks"][0]["command"]
                      .rsplit('"', 2)[-2])
        if stdout is not None:
            stdout.write(reply)
            stdout.flush()
            self.rc = 1 if hook else 0
        elif hook:
            marker.write_text(json.dumps({**hook, "session_id": sid}))
        else:
            self.rc = 0
        self.sid = sid

    def poll(self):
        return self.rc

    @property
    def returncode(self):
        return self.rc


def world(d: str, script: dict, headless: bool):
    cfg = A.Config(Path(d) / "st" / "pool.json", Path(d), Path(d) / "tick.md")
    cfg.tick_prompt.write_text(TICK, encoding="utf-8")
    pool = A.Pool([A.Account(lb, str(Path(d) / lb)) for lb in script])
    pool.save(cfg.pool)
    for lb in script:  # each account's folder holds what its session wrote
        (Path(d) / lb / "projects" / "D--w").mkdir(parents=True)
    calls = []

    def popen(argv, cwd, env, stdout, stdin):
        c = Child(argv, env, stdout, stdin, script)
        calls.append(c)
        src = Path(d) / c.label / "projects" / "D--w" / f"{c.sid}.jsonl"
        src.write_text(src.read_text() + c.label + "\n" if src.exists() else c.label + "\n")
        return c

    def end(c):
        c.rc = -1
    return cfg, calls, popen, end


with tempfile.TemporaryDirectory() as d:
    cfg, calls, popen, end = world(d, {"a": "limit", "b": "ok"}, True)
    rc = A.tick(cfg, popen=popen, now=lambda: NOW, log=lambda *_: None)
    pool = A.Pool.load(cfg.pool)
    check("headless: limit on a, finished on b", rc == 0 and [c.label for c in calls] == ["a", "b"], rc, [c.label for c in calls])
    check("headless: a marked until its reset", A.limited(pool, "a", NOW) and pool.current == "b")
    check("headless: b resumed the same session", "--resume" in calls[1].argv and calls[1].sid == calls[0].sid
          and calls[1].said == A.CONTINUE)
    check("headless: the whole prompt goes in on stdin, none of it on the command line", calls[0].said == TICK
          and not any("\n" in a or "conductor" in a for a in calls[0].argv), calls[0].said, calls[0].argv)
    t = (Path(d) / "b" / "projects" / "D--w" / f"{calls[0].sid}.jsonl").read_text()
    check("headless: a's transcript carried to b before resuming", t.startswith("a\n") and t.endswith("b\n"), t)
    with A.lock(cfg.state_dir() / "manager.lock") as held:
        check("lock held by one", held)
        check("tick skips while another holds the lock",
              A.tick(cfg, popen=popen, now=lambda: NOW, log=lambda *_: None) == 0 and len(calls) == 2)
    p2 = A.Pool.load(cfg.pool)
    p2.beat_ts = NOW - 60
    p2.save(cfg.pool)
    cfg2 = A.Config(cfg.pool, cfg.cwd, cfg.tick_prompt, skip_beat_min=25)
    check("tick skips while an outside beat is fresh", A.tick(cfg2, popen=popen, now=lambda: NOW, log=lambda *_: None)
          == 0 and len(calls) == 2)

for headless in (True, False):
    with tempfile.TemporaryDirectory() as d:
        cfg, calls, popen, end = world(d, {"a": "credit", "b": "ok"}, headless)
        rc = A.run_session(cfg, A.Session(SID), headless, cfg.state_dir() / "manager.lock", popen=popen, now=lambda: NOW,
                           end=end, log=lambda *_: None)
        pool = A.Pool.load(cfg.pool)
        check(f"{'headless' if headless else 'headed'}: a out of credit, marked, the session finished on b",
              rc == 0 and [c.label for c in calls] == ["a", "b"] and A.limited(pool, "a", NOW) and pool.current == "b",
              rc, [c.label for c in calls])

with tempfile.TemporaryDirectory() as d:
    cfg, calls, popen, end = world(d, {"a": "limit", "b": "limit"}, True)
    check("every account limited: exit 3", A.tick(cfg, popen=popen, now=lambda: NOW, log=lambda *_: None) == 3)

with tempfile.TemporaryDirectory() as d:
    cfg, calls, popen, end = world(d, {"a": "limit", "b": "ok"}, False)
    lp = cfg.state_dir() / "manager.lock"
    rc = A.run_session(cfg, A.Session(SID), False, lp, popen=popen, now=lambda: NOW, end=end, log=lambda *_: None)
    check("headed: the hook's limit ends a and resumes on b", rc == 0 and calls[0].rc == -1
          and [c.label for c in calls] == ["a", "b"] and "--resume" in calls[1].argv and calls[1].sid == SID)

# ---------------------------------------------------------------- account commands
with tempfile.TemporaryDirectory() as d:
    cfg = A.Config(Path(d) / "pool.json", Path(d))
    ran, logs = [], []
    status = {"x": {"loggedIn": True, "email": "same@e", "planTier": "max"},
              "y": {"loggedIn": True, "email": "same@e"}, "z": {"loggedIn": False}}

    def run(argv, env=None, **kw):
        ran.append(argv)
        lb = env["ACCOUNT_SWITCH_LABEL"]
        return SimpleNamespace(stdout=json.dumps(status.get(lb, {})), returncode=0)

    cmd = lambda c, **k: A.cmd_accounts(cfg, Namespace(cmd=c, **k), run=run, log=logs.append)  # noqa: E731
    for lb in ("x", "y", "z"):
        cmd("add", label=lb, config_dir=str(Path(d) / f"c-{lb}"), no_login=lb != "z")
    check("add makes the folder", (Path(d) / "c-x").is_dir())
    check("add opens the login only when not signed in", sum(a[1:3] == ["auth", "login"] for a in ran) == 1)
    check("add refuses a known label", cmd("add", label="x", config_dir="", no_login=True) == 1)
    logs.clear()
    cmd("list")
    out = "\n".join(logs)
    check("list: email, plan and status", "same@e max  ok" in out and "NOT SIGNED IN" in out, out)
    check("list: twins named", "x, y are one account" in out, out)
    check("list stores who for twin limits", A.Pool.load(cfg.pool).get("y").who == "same@e")
    logs.clear()
    check("check fails on a login missing", cmd("check") == 1 and any("NOT SIGNED IN z" in x and "auth login" in x
                                                                        for x in logs), logs)
    check("remove keeps the folder", cmd("remove", label="z", delete=False) == 0 and (Path(d) / "c-z").is_dir()
          and A.Pool.load(cfg.pool).get("z") is None)
    check("remove --delete deletes it", cmd("remove", label="y", delete=True) == 0 and not (Path(d) / "c-y").exists())
    check("remove of an unknown label refuses", cmd("remove", label="nope", delete=False) == 1)
    cmd("beat")
    check("beat stamps the pool", A.Pool.load(cfg.pool).beat_ts > 0)

# ---------------------------------------------------------------- env and hook
e = A.Account("a", "~/.claude-a").env({"CLAUDE_CODE_OAUTH_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "PATH": "p"})
check("child env: own folder, no token or key", e.get("CLAUDE_CONFIG_DIR", "").endswith(".claude-a") and "ANTHROPIC_API_KEY"
      not in e and "CLAUDE_CODE_OAUTH_TOKEN" not in e and e["PATH"] == "p")
check("default folder sets no CLAUDE_CONFIG_DIR", "CLAUDE_CONFIG_DIR" not in A.Account("d", "~/.claude").env({}))
s = json.loads(A.hook_settings(Path("m.json")))
check("hook settings: StopFailure runs this script's hook", "hook --marker" in s["hooks"]["StopFailure"][0]["hooks"][0]["command"])
# ---------------------------------------------------------------- the one account record: cloud fields, lock, migration
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "pool.json"
    f.write_text(json.dumps({"version": 1, "accounts": [{"label": "a", "config_dir": "~/.c-a", "who": "x@e"}],
                             "limits": {}, "current": "a", "beat_ts": 5.0}), encoding="utf-8")
    v1 = A.Pool.load(f)
    check("a version 1 record reads, with empty cloud fields", v1.current == "a" and v1.accounts[0].cloud == A.Cloud()
          and v1.cloud == A.Binding(), v1)
    with A.Pool.edit(f) as q:
        q.accounts[0] = A.Account("a", "~/.c-a", "x@e", A.Cloud("env_1", {"shard": "trig_1"}))
        q.cloud = A.Binding("a", 7.0, "")
    raw = json.loads(f.read_text(encoding="utf-8"))
    r = A.Pool.load(f)
    check("edit saves version 2 with the cloud binding and the account's environment and routines",
          raw["version"] == 2 and r.cloud.label == "a" and r.get("a").cloud.routines == {"shard": "trig_1"}
          and r.get("a").cloud.env == "env_1" and not (Path(d) / "pool.json.lock").exists(), raw)
    f.write_text(json.dumps({**raw, "version": 3}), encoding="utf-8")
    try:
        A.Pool.load(f)
        newer = False
    except SystemExit:
        newer = True
    check("a newer record version refuses", newer)
    f.write_text(json.dumps(raw), encoding="utf-8")
    (Path(d) / "pool.json.lock").write_text("1 0", encoding="utf-8")
    old_stale, A.LOCK_STALE_S = A.LOCK_STALE_S, 0.5
    try:
        with A.Pool.edit(f) as q:
            q.beat_ts = 9.0
        check("a dead holder's lock is broken; the edit lands", A.Pool.load(f).beat_ts == 9.0)
    finally:
        A.LOCK_STALE_S = old_stale
    home = Path(d) / "h"
    (home / ".c-u").mkdir(parents=True)
    (home / ".c-u" / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "u-1"}}), encoding="utf-8")
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "u-1"}}), encoding="utf-8")
    old_home = os.environ.get("USERPROFILE"), os.environ.get("HOME")
    os.environ["USERPROFILE"] = os.environ["HOME"] = str(home)
    try:
        u = A.Pool([A.Account("u", "~/.c-u", "one@e"), A.Account("m", "~/.claude", "two@e"), A.Account("o", "~/.c-o")])
        check("identity is the login's account uuid (default folder: ~/.claude.json)",
              u.get("u").identity() == "u-1" and u.get("m").identity() == "u-1" and u.get("o").identity() == "")
        check("twins by account uuid even with two emails", A.mark(u, "m", NOW + 60, "limit") == ["u", "m"])
        check("one account free: not all limited", A.all_limited(u, NOW) is None)
        A.mark(u, "o", NOW + 30, "limit")
        check("every account limited: the first reset", A.all_limited(u, NOW) == NOW + 30)
        check("an empty pool is not all limited", A.all_limited(A.Pool(), NOW) is None)
    finally:
        for k, v in zip(("USERPROFILE", "HOME"), old_home):
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
lines = []
A.print = lambda line, **kw: lines.append(line)  # stamped prints through the module's print
A.stamped("SKIP x")
del A.print
check("a headless log line starts with the local time", len(lines) == 1 and lines[0][:2] == "20" and lines[0].endswith(" SKIP x"),
      lines)
done()
