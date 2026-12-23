"""account-switch: one Claude Code manager that never stops on one account's usage limit.

The pool record (a JSON file the project's config names) lists the accounts, each a Claude Code config folder
(CLAUDE_CONFIG_DIR) with its own login, and the limits seen. A session runs on the first account that is not limited;
when it hits a usage limit, the account is marked limited until the reset its message names, the session's transcript
is copied into the next account's folder and the same conversation goes on there with `--resume`.
- headed: `account_switch.py --config C` runs Claude Code interactively. A StopFailure hook (injected per launch with
  --settings, no settings file edited) writes the failure to a marker; on a limit the launcher ends the process it
  started and relaunches on the next account.
- headless: `account_switch.py --config C --headless [--once]` runs the config's tick prompt with `claude -p` every
  interval_min minutes, one tick at a time (a lock), a fresh session per tick, resumed only across a switch.
- tabs: `account_switch.py --config C tab [claude arguments]` runs an ordinary session, many at once (tabs.py).
Accounts: list, add <label>, login <label>, use <label>, remove <label> [--delete], check, beat, carry-test <from> <to>.
SKILL.md: setup.
The pool record is the one store of a project's account settings: a project tool reads it with Pool.load and changes it
only inside Pool.edit (one lock), and keeps its own per-account cloud data (environment, routine ids) in Account.cloud
and the account its cloud runs on in Pool.cloud.
"""
from __future__ import annotations

import argparse, json, os, re, shutil, subprocess, sys, time, uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # skills' shared code
import drivelock  # noqa: E402  overhaul-build's one exclusive-file lock
import shared_home  # noqa: E402  one home for many logins

VERSION = 2
READS = (1, 2)  # record versions this launcher reads; 1 had no cloud fields
HOLD_S = 3600  # a limit whose message names no reset (credit, quota, billing): tried again after this, the re-probe
LOCK_STALE_S = 180  # a lock its holder has not beaten for this long is hung and taken over (it beats every POLL_S)
POLL_S = 1.0
LIMIT_ERRORS = ("rate_limit", "billing_error")  # StopFailure `error` values that mean the account is out
UNTYPED_ERRORS = ("unknown", "")  # StopFailure `error` values read by their message (a typed other error is no limit)
LIMIT_STATUS = (402, 429)  # a headless reply's api_error_status that means the account is out
LIMIT_API = ("rate_limit_error", "billing_error")  # ... and its api_error_type
# Every out-of-usage reply, one phrase per kind; bare words (credit, quota, billing) are no limit. The CLI's own words
# (seen: "You've hit your weekly limit · resets 5am (America/Chicago)"; 2.1.352: "Credit balance too low", "You're out
# of usage credits", "spend limit reached", "requires usage credits"; older CLIs: "Claude AI usage limit reached|<epoch>").
LIMIT_KINDS = (r"(?:hit|reached) your [\w -]{0,40}?limit",  # weekly, session, a model's
               r"(?:usage|weekly|session|daily|monthly|hour|spend|credit)[ _.-]?limit[ _.-]?(?:reached|exceeded)",
               r"out of (?:extra |usage )?(?:usage|credits?)\b",
               r"credit balance (?:is )?(?:too low|exhausted|depleted|empty|insufficient)",
               r"(?:insufficient|exhausted|no remaining) (?:usage )?credits?\b|credits? (?:are |have been )?(?:exhausted|used up)",
               r"(?<!disk )quota (?:exceeded|exhausted|reached)|exceeded (?:your |the )?[\w ]{0,30}quota|insufficient[_ ]quota",
               r"requires (?:usage credits|extra usage|overages?)|overages? (?:required|not enabled|disabled)"
               r"|(?:enable|turn on) (?:extra usage|usage credits|overages?)|usage-credits to continue",
               r"billing[_ ](?:error|required)|payment required|trial has ended")
LIMIT_TEXT = re.compile("|".join(LIMIT_KINDS), re.I)
RATE_TEXT = re.compile(r"\b429\b|rate[ _-]?limit", re.I)  # out only when it names a reset: a routine's rate cap names none
EPOCH = re.compile(r"usage limit reached\|(\d{9,11})", re.I)
RESETS = re.compile(r"resets?\s+(?:(?:at|on)\s+)?(?:(?P<wday>mon|tue|wed|thu|fri|sat|sun)\w*\s+|(?P<mon>[a-z]{3})\w*\.?\s+(?P<day>\d{1,2}),?"
                    r"\s+)?(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?P<ap>[ap])\.?m\b(?:\s*\((?P<tz>[\w/+-]+)\))?", re.I)
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAYS = "mon tue wed thu fri sat sun".split()
STRIP_ENV = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_RETRY_WATCHDOG", "ANTHROPIC_API_KEY")
CONTINUE = ("The previous account hit its usage limit; this is the same conversation on another account. "
            "Continue where you left off.")
CARRY_WORD = "HERON-7"


# ------------------------------------------------------------------ records
@dataclass(frozen=True)
class Cloud:
    """The account's Claude Code cloud: the environment its routines run in and the routine ids by the project's key.
    tags: cloud, environment id, routines, routine ids, trigger ids, remote trigger, per account, dataclass, project keys"""
    env: str = ""
    routines: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Account:
    """One login: `label` is its stable id; `config_dir` is home-relative (~/...) so one pool fits every machine.
    tags: account, login, label, config dir, claude config dir, pool member, identity, email, dataclass, stable id"""
    label: str
    config_dir: str
    who: str = ""  # the signed-in email when last read (list, check)
    cloud: Cloud = field(default_factory=Cloud)

    @staticmethod
    def read(d: dict) -> "Account":
        """tags: read account, deserialize, dict, cloud, json record, typed, version 1, defaults"""
        return Account(d["label"], d["config_dir"], d.get("who", ""), Cloud(**(d.get("cloud") or {})))

    def identity(self) -> str:
        """The Claude account this login is on: oauthAccount.accountUuid of the folder's .claude.json (~/.claude.json
        for the default folder), else the email last read. Two folders with one identity are one account (twins).
        tags: identity, account uuid, claude json, oauth account, twins, same account, email, login, file read"""
        f = Path.home() / ".claude.json" if self.path() == Path.home() / ".claude" else self.path() / ".claude.json"
        try:
            return str((json.loads(f.read_text(encoding="utf-8")).get("oauthAccount") or {}).get("accountUuid") or
                       self.who)
        except (OSError, ValueError, AttributeError):
            return self.who

    def path(self) -> Path:
        """tags: path, config folder, expanduser, home relative, account, resolve, directory, location"""
        return Path(os.path.expanduser(self.config_dir))

    def env(self, base: dict | None = None) -> dict:
        """The child's environment: this account's folder; the default folder (~/.claude) sets no variable.
        tags: environment, env vars, claude config dir, strip, oauth token, api key, subprocess, account, default folder"""
        env = {k: v for k, v in (os.environ if base is None else base).items() if k not in STRIP_ENV}
        if self.path() != Path.home() / ".claude":
            env["CLAUDE_CONFIG_DIR"] = str(self.path())
        return env | {"ACCOUNT_SWITCH_LABEL": self.label}


@dataclass(frozen=True)
class Limit:
    """tags: limit, usage limit, limited until, reset time, why, dataclass, account status, epoch"""
    until: float
    why: str


@dataclass(frozen=True)
class Binding:
    """The account a project's cloud runs on (its routines fire there), since when, and the one before it. Apart from
    `current`, the account the manager itself runs on.
    tags: binding, cloud account, bound account, since, previous, failover, routines, dataclass, project cloud"""
    label: str = ""
    since: float = 0.0
    previous: str = ""


@dataclass
class Pool:
    """The pool record: accounts in switch order, limits by label, the current account, the last outside beat, the
    account the cloud is bound to.
    tags: pool, account pool, record, state file, limits, current account, beat, json, load save, typed"""
    accounts: list = field(default_factory=list)
    limits: dict = field(default_factory=dict)
    current: str = ""
    beat_ts: float = 0.0
    cloud: Binding = field(default_factory=Binding)
    version: int = VERSION

    @staticmethod
    def load(p: Path) -> "Pool":
        """tags: load, read pool, json, typed records, version check, missing file, empty pool, deserialize, migrate"""
        if not p.exists():
            return Pool()
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("version") not in READS:
            raise SystemExit(f"pool {p} is version {d.get('version')}, this launcher reads {READS}")
        return Pool([Account.read(a) for a in d.get("accounts", [])],
                    {k: Limit(**v) for k, v in d.get("limits", {}).items()}, d.get("current", ""),
                    float(d.get("beat_ts", 0.0)), Binding(**(d.get("cloud") or {})))

    @staticmethod
    @contextmanager
    def edit(p: Path):
        """The one way to change the record: load, change, save, all under its lock, so two writers (a tick, a beat,
        a project tool) never lose each other's change. Raises SystemExit when the lock stays held.
        tags: edit, lock, read modify write, atomic update, writers, concurrency, save, pool record, context manager"""
        with lock(p.with_name(p.name + ".lock"), wait_s=LOCK_STALE_S + 10) as held:
            if not held:
                raise SystemExit(f"pool {p}: its lock stayed held")
            pool = Pool.load(p)
            yield pool
            pool.save(p)

    def save(self, p: Path) -> None:
        """tags: save, write pool, atomic write, json, replace, persist, state file, serialize"""
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(asdict(self), indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def get(self, label: str) -> Account | None:
        """tags: get, lookup, account by label, find, pool, label id, optional, search"""
        return next((a for a in self.accounts if a.label == label), None)


@dataclass(frozen=True)
class Config:
    """A project's launcher config (JSON); relative paths are relative to the config file.
    tags: config, project config, pool path, tick prompt, interval, claude args, cwd, json, settings"""
    pool: Path
    cwd: Path
    tick_prompt: Path | None = None
    interval_min: int = 20
    claude_args: tuple = ()
    skip_beat_min: int = 0  # headless skips while an outside manager beat (`beat`) is this fresh; 0: never skips
    tabs: bool = False  # a pool of ordinary sessions (tabs.py): its accounts share the files of ~/.claude

    @staticmethod
    def read(p: Path) -> "Config":
        """tags: read config, parse json, resolve paths, project config, defaults, load, validate, launcher"""
        d, at = json.loads(p.read_text(encoding="utf-8")), p.resolve().parent
        path = lambda k, dflt=None: (at / os.path.expanduser(d[k])).resolve() if d.get(k) else dflt  # noqa: E731
        return Config(path("pool"), path("cwd", at), path("tick_prompt"), int(d.get("interval_min", 20)),
                      tuple(d.get("claude_args", ())), int(d.get("skip_beat_min", 0)),
                      bool(d.get("tabs", False)))

    def state_dir(self) -> Path:
        """tags: state dir, pool folder, markers, logs, lock, directory, launcher state, mkdir"""
        d = self.pool.parent
        d.mkdir(parents=True, exist_ok=True)
        return d


# ------------------------------------------------------------------ limits
def reset_at(text: str, now: float) -> float | None:
    """The reset time a limit message names (its own time zone if named, else this machine's), or None.
    tags: reset time, parse, limit message, time zone, weekday, month day, am pm, epoch, next occurrence"""
    if m := EPOCH.search(text or ""):
        return float(m.group(1))
    if not (m := RESETS.search(text or "")):
        return None
    tz = None
    if m["tz"]:
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(m["tz"])
        except Exception:  # noqa: BLE001  (no tz database here, e.g. Windows without tzdata: this machine's zone)
            tz = None
    base = datetime.fromtimestamp(now, tz)
    hour = int(m["h"]) % 12 + (12 if m["ap"].lower() == "p" else 0)
    at = base.replace(hour=hour, minute=int(m["m"] or 0), second=0, microsecond=0)
    if m["mon"] and m["mon"].lower() in MONTHS:
        at = at.replace(month=MONTHS.index(m["mon"].lower()) + 1, day=int(m["day"]))
        if at.timestamp() < now - 86400:
            at = at.replace(year=at.year + 1)
    elif m["wday"]:
        at += timedelta(days=(DAYS.index(m["wday"].lower()[:3]) - at.weekday()) % 7)
        if at.timestamp() <= now:
            at += timedelta(days=7)
    elif at.timestamp() <= now:
        at += timedelta(days=1)
    return at.timestamp()


def limit_until(text: str, now: float) -> float | None:
    """When an account out of usage may be tried again (its reset, else HOLD_S on), or None when `text` is no
    out-of-usage reply. A rate limit (429) counts only when it names its reset.
    tags: limit until, usage limit, detect, limit text, regex, reset, hold, out of credit, quota, rate limit, account out"""
    if LIMIT_TEXT.search(text or ""):
        return reset_at(text, now) or now + HOLD_S
    return reset_at(text, now) if RATE_TEXT.search(text or "") else None


def hook_limit(d: dict, now: float) -> float | None:
    """A StopFailure hook's input -> the reset time when its error is a usage or billing limit, or is untyped and its
    message is an out-of-usage reply; else None.
    tags: stop failure, hook input, error type, rate limit, billing error, last assistant message, reset, detect"""
    text = str(d.get("last_assistant_message") or "")
    if d.get("error") not in LIMIT_ERRORS:
        return limit_until(text, now) if (d.get("error") or "") in UNTYPED_ERRORS else None
    return reset_at(text, now) or now + HOLD_S


def result_limit(out: str, now: float) -> tuple:
    """A `claude -p --output-format json` reply -> (reset time or None, the session id).
    tags: headless result, json output, is error, api error status, 429, usage limit, session id, parse reply"""
    try:
        d = json.loads((out or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return limit_until(out, now), ""
    if not d.get("is_error"):
        return None, d.get("session_id", "")
    text = f"{d.get('result', '')} {d.get('api_error', '')}"
    out = d.get("api_error_status") in LIMIT_STATUS or d.get("api_error_type") in LIMIT_API
    until = limit_until(text, now) or (now + HOLD_S if out else None)
    return until, d.get("session_id", "")


# ------------------------------------------------------------------ choice
def limited(pool: Pool, label: str, now: float) -> bool:
    """tags: limited, account status, limit until, now, expired limit, check, boolean, pool"""
    lim = pool.limits.get(label)
    return lim is not None and lim.until > now


def mark(pool: Pool, label: str, until: float, why: str) -> list:
    """Mark the account and its twins (same signed-in email) limited until `until`. -> the labels marked.
    tags: mark limited, twins, same email, limit, until, why, pool update, account out, record"""
    acc = pool.get(label)
    who = acc.identity() if acc else ""
    labels = [a.label for a in pool.accounts if a.label == label or (who and a.identity() == who)]
    for lb in labels:
        pool.limits[lb] = Limit(until, why[:300])
    return labels


def choose(pool: Pool, now: float, prefer: str = "", ready=lambda acc: True) -> Account | None:
    """`prefer` while it is not limited, else the next account after it (in pool order, wrapping) that is not. An
    account that is not `ready` is passed over.
    tags: choose, switch choice, next account, ring order, rotation, not limited, prefer current, failover, pool"""
    accs = pool.accounts
    if not accs:
        return None
    at = next((i for i, a in enumerate(accs) if a.label == prefer), -1)
    order = accs[at:] + accs[:at] if at >= 0 else accs
    return next((a for a in order if not limited(pool, a.label, now) and ready(a)), None)


def all_limited(pool: Pool, now: float) -> float | None:
    """When every account of a non-empty pool is limited: the first reset; else None (an account is free, or none).
    tags: all limited, every account, no account left, first reset, alarm, pool, stopped, usage limit, owner alarm"""
    if not pool.accounts or choose(pool, now) is not None:
        return None
    return min((lim.until for lb, lim in pool.limits.items() if lim.until > now and pool.get(lb)), default=now)


# ------------------------------------------------------------------ session carry
def transcript(cfg_dir: Path, session: str) -> Path | None:
    """tags: transcript, session file, jsonl, projects folder, find, glob, config dir, session id"""
    return next(iter(sorted((cfg_dir / "projects").glob(f"*/{session}.jsonl"))), None)


def carry(session: str, src: Path, dst: Path) -> Path | None:
    """Copy the session's transcript (and its side folder) from one config folder to the same place in another, so
    `--resume <session>` there continues it. Call it only after the writer stopped. -> the copy, or None (none yet).
    Folders that share their projects (shared_home) hold one transcript: nothing is copied.
    tags: carry, session transcript, copy, resume, config folder, side folder, jsonl, switch account, continue"""
    f = transcript(src, session)
    if f is None:
        return None
    to = dst / f.relative_to(src)
    if shared_home.same(f, to):
        return to
    to.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(f, to)
    if (side := f.with_suffix("")).is_dir():
        shutil.copytree(side, to.with_suffix(""), dirs_exist_ok=True)
    return to


# ------------------------------------------------------------------ process
def claude_bin() -> str:
    """tags: claude binary, which, path, executable, cli, windows exe, launcher, lookup"""
    return shutil.which("claude.exe") or shutil.which("claude") or "claude"


def end_tree(p: subprocess.Popen) -> None:
    """End the process this launcher started and its children (never another PID).
    tags: kill, end process, process tree, taskkill, terminate, own pid, child, windows, posix"""
    if p.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    else:
        p.terminate()
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()


def hook_settings(marker: Path) -> str:
    """The --settings JSON that makes StopFailure write its input to `marker` (this script's `hook` command).
    tags: settings, hook, stop failure, marker file, inject, json, command line, per launch"""
    py, me = (Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix())
    cmd = f'"{py}" "{me}" hook --marker "{marker.as_posix()}"'
    return json.dumps({"hooks": {"StopFailure": [{"matcher": "", "hooks": [{"type": "command", "command": cmd}]}]}})


@contextmanager
def lock(p: Path, wait_s: float = 0.0):
    """One holder at a time, through drivelock (the one lock owner): yields True when held (the holder beats it with
    drivelock.beat), False when a live holder keeps it past `wait_s`. A dead holder's lock, or one not beaten for
    LOCK_STALE_S, is taken over.
    tags: lock, mutex, exclusive, lock file, stale, pid, one tick at a time, context manager, wait, drivelock"""
    held = drivelock.try_take(p, "account-switch", wait=wait_s, stale=LOCK_STALE_S) is not None
    try:
        yield held
    finally:
        if held:
            drivelock.drop(p)


@dataclass
class Session:
    """One conversation across accounts: its id, whether it exists yet, the prompt of the next launch.
    tags: session, conversation, session id, resume, prompt, headless, headed, switch, state"""
    id: str
    started: bool = False
    prompt: str = ""


def argv_for(cfg: Config, s: Session, marker: Path, headless: bool) -> list:
    """tags: argv, command line, claude args, resume, session id, settings, print mode, output format"""
    a = [claude_bin(), "--settings", hook_settings(marker), "--resume" if s.started else "--session-id", s.id,
         *cfg.claude_args]
    if headless:
        return a + ["-p", s.prompt, "--output-format", "json"]
    return a + ([s.prompt] if s.prompt else [])


def run_session(cfg: Config, s: Session, headless: bool, lock_path: Path, popen=subprocess.Popen, now=time.time,
                end=end_tree, log=print) -> int:
    """Run the session on the first account not limited; on a usage limit mark it, carry the transcript to the next
    account and resume there. -> the last exit code; 3 when every account is limited.
    tags: run session, switch, failover, usage limit, resume, carry, marker, headless, headed, loop, relaunch"""
    prev = None
    while True:
        with Pool.edit(cfg.pool) as pool:
            acc = choose(pool, now(), pool.current)
            pool.current = acc.label if acc else pool.current
        if acc is None:
            soon = all_limited(pool, now()) or now()
            log(f"ALL LIMITED: every account is limited; the first reset is {time.strftime('%Y-%m-%d %H:%M', time.localtime(soon))}")
            return 3
        if prev is not None and prev.label != acc.label and s.started:
            carry(s.id, prev.path(), acc.path())
        marker = cfg.state_dir() / f"stopfailure-{s.id}.json"
        marker.unlink(missing_ok=True)
        out_file = cfg.state_dir() / "last-tick.json"
        log(f"RUN {acc.label} session {s.id}{' (resumed)' if s.started else ''}")
        with open(out_file, "w", encoding="utf-8") as out:
            child = popen(argv_for(cfg, s, marker, headless), cwd=str(cfg.cwd), env=acc.env(),
                          stdout=out if headless else None, stdin=subprocess.DEVNULL if headless else None)
            until = None
            while child.poll() is None:
                if marker.exists() and (until := hook_limit(json.loads(marker.read_text(encoding="utf-8")), now())):
                    end(child)
                    break
                drivelock.beat(lock_path)
                time.sleep(POLL_S)
        s.started = True
        reply = out_file.read_text(encoding="utf-8", errors="replace") if headless else ""
        if until is None and marker.exists():
            until = hook_limit(json.loads(marker.read_text(encoding="utf-8")), now())
        if until is None and headless:
            until = result_limit(reply, now())[0]
        marker.unlink(missing_ok=True)
        if until is None:
            return child.returncode or 0
        with Pool.edit(cfg.pool) as pool:
            marked = mark(pool, acc.label, until, f"usage limit (session {s.id})")
        log(f"LIMITED {', '.join(marked)} until {time.strftime('%Y-%m-%d %H:%M', time.localtime(until))}; switching")
        prev, s.prompt = acc, CONTINUE


def tick(cfg: Config, popen=subprocess.Popen, now=time.time, log=print) -> int:
    """One headless tick: skipped while another holds the lock or an outside manager's beat is fresh.
    tags: tick, headless, conductor tick, lock, skip, beat, fresh session, prompt file, one at a time"""
    if cfg.tick_prompt is None:
        raise SystemExit("the config names no tick_prompt (headless needs one)")
    pool = Pool.load(cfg.pool)
    if cfg.skip_beat_min and now() - pool.beat_ts < cfg.skip_beat_min * 60:
        log(f"SKIP an outside manager beat {(now() - pool.beat_ts) / 60:.0f} min ago")
        return 0
    lp = cfg.state_dir() / "manager.lock"
    with lock(lp) as held:
        if not held:
            log("SKIP another manager holds the lock")
            return 0
        prompt = cfg.tick_prompt.read_text(encoding="utf-8")
        return run_session(cfg, Session(str(uuid.uuid4()), prompt=prompt), True, lp, popen, now, log=log)


def headed(cfg: Config, resume: str = "", popen=subprocess.Popen, log=print) -> int:
    """The interactive manager: waits for a running headless tick, then holds the lock for the whole session.
    tags: headed, interactive, terminal, manager, lock, resume, session, switch, wait for tick"""
    lp = cfg.state_dir() / "manager.lock"
    log("waiting for the manager lock (a headless tick may be running)")
    with lock(lp, wait_s=3600) as held:
        if not held:
            log("BUSY the manager lock stayed held for an hour")
            return 1
        return run_session(cfg, Session(resume or str(uuid.uuid4()), started=bool(resume)), False, lp, popen)


# ------------------------------------------------------------------ account commands
def auth_status(acc: Account, run=subprocess.run) -> dict:
    """`claude auth status` under the account's folder -> its JSON ({} when unreadable).
    tags: auth status, signed in, login, email, plan, subscription, claude cli, json, account check"""
    try:
        r = run([claude_bin(), "auth", "status", "--json"], env=acc.env(), capture_output=True, text=True, timeout=60,
                stdin=subprocess.DEVNULL)
        return json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def login_cmd(acc: Account) -> str:
    """tags: login command, sign in, owner hands, cmd, config dir, claude auth login, instructions, account"""
    if acc.path() == Path.home() / ".claude":
        return "claude auth login"
    return f'set "CLAUDE_CONFIG_DIR={acc.path()}" && claude auth login'


def account_lines(pool: Pool, now: float, run=subprocess.run) -> tuple:
    """(lines, pool with who refreshed, labels not signed in) for list and check.
    tags: list accounts, status lines, signed in, email, plan, limited until, twins, refresh who, check"""
    lines, out, missing = [], [], []
    for a in pool.accounts:
        st = auth_status(a, run)
        a = replace(a, who=st.get("email") or a.who) if st.get("loggedIn") else a
        out.append(a)
        lim = pool.limits.get(a.label)
        state = (f"limited until {time.strftime('%Y-%m-%d %H:%M', time.localtime(lim.until))}"
                 if lim and lim.until > now else "ok")
        if not st.get("loggedIn"):
            missing.append(a.label)
            state = "NOT SIGNED IN"
        cur = "*" if a.label == pool.current else " "
        lines.append(f"{cur} {a.label:<12} {a.config_dir:<24} {st.get('email', '-')} "
                     f"{st.get('planTier') or st.get('subscriptionType') or '-'}  {state}")
    twins = {a.who for a in out if a.who and sum(b.who == a.who for b in out) > 1}
    lines += [f"  note: {', '.join(b.label for b in out if b.who == w)} are one account (one usage limit)" for w in twins]
    return lines, replace(pool, accounts=out), missing


def cmd_accounts(cfg: Config, a, run=subprocess.run, log=print) -> int:
    """list, add, login, use, remove, check, beat: the pool's account commands.
    tags: accounts, add account, remove account, list, check, beat, login, config dir, pool record"""
    pool, now = Pool.load(cfg.pool), time.time()
    if a.cmd in ("list", "check"):
        lines, read, missing = account_lines(pool, now, run)  # auth reads run outside the lock
        with Pool.edit(cfg.pool) as pool:
            pool.accounts = [next((r for r in read.accounts if r.label == x.label), x) for x in pool.accounts]
        if a.cmd == "list":
            log("\n".join(lines) or "no accounts: add one (account_switch.py --config C add <label>)")
            return 0
        for lb in missing:
            log(f"NOT SIGNED IN {lb}: {f'login {lb}' if cfg.tabs else login_cmd(pool.get(lb))}")
        log("CHECK OK" if not missing else f"CHECK {len(missing)} not signed in")
        return 1 if missing else 0
    if a.cmd == "add":
        acc = Account(a.label, a.config_dir or f"~/.claude-{a.label}")
        with Pool.edit(cfg.pool) as pool:
            if known := bool(pool.get(a.label)):
                log(f"REFUSED {a.label} is already in the pool")
            else:
                acc.path().mkdir(parents=True, exist_ok=True)
                pool.accounts.append(acc)
        if known:
            return 1
        for line in shared_home.share(acc.path()) if cfg.tabs else ():  # before the login writes files of its own
            log(f"NOT SHARED {line}")
        if not a.no_login and not auth_status(acc, run).get("loggedIn"):
            run([claude_bin(), "auth", "login"], env=acc.env())
        log(f"ADDED {acc.label} ({acc.config_dir})")
        return 0
    if a.cmd in ("remove", "use", "login") and (acc := pool.get(a.label)) is None:
        log(f"REFUSED no account {a.label}")
        return 1
    if a.cmd == "login":
        return run([claude_bin(), "auth", "login"], env=acc.env()).returncode
    if a.cmd == "use":
        if limited(pool, a.label, now) or not auth_status(acc, run).get("loggedIn"):
            log(f"REFUSED {a.label} is limited or not signed in (`list` shows which)")
            return 1
        with Pool.edit(cfg.pool) as pool:
            pool.current = a.label
        log(f"USE {a.label}: the next sessions start on it")
        return 0
    if a.cmd == "remove":
        if a.delete and shared_home.same(acc.path(), shared_home.home()):
            log("REFUSED the default folder ~/.claude is never deleted")
            return 1
        with Pool.edit(cfg.pool) as pool:
            pool.accounts = [x for x in pool.accounts if x.label != a.label]
            pool.limits.pop(a.label, None)
            pool.current = "" if pool.current == a.label else pool.current
        if a.delete:
            shared_home.delete(acc.path())
        log(f"REMOVED {a.label}" + (f" and deleted {acc.config_dir}" if a.delete else f" (kept {acc.config_dir})"))
        return 0
    with Pool.edit(cfg.pool) as pool:  # beat
        pool.beat_ts = now
    log("BEAT")
    return 0


def carry_test(cfg: Config, frm: str, to: str, run=subprocess.run, log=print) -> int:
    """Real check: a short session on `frm`, carried to `to` and resumed there, must remember a word.
    tags: carry test, real session, resume, transcript copy, verify, two accounts, code word, switch check"""
    pool = Pool.load(cfg.pool)
    a, b = pool.get(frm), pool.get(to)
    if a is None or b is None:
        log("REFUSED both labels must be in the pool")
        return 1
    sid, base = str(uuid.uuid4()), [claude_bin(), "-p", "--output-format", "json", "--model", "haiku"]
    run(base + [f"Remember the word {CARRY_WORD}. Reply only: OK", "--session-id", sid], cwd=str(cfg.cwd),
        env=a.env(), capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if carry(sid, a.path(), b.path()) is None:
        log(f"CARRY FAIL no transcript of {sid} in {a.config_dir}")
        return 1
    r = run(base + ["What word did I ask you to remember? Reply with it only.", "--resume", sid], cwd=str(cfg.cwd),
            env=b.env(), capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    ok = CARRY_WORD in (r.stdout or "")
    log(f"CARRY {'PASS' if ok else 'FAIL'} {frm} -> {to} session {sid}: {(r.stdout or r.stderr or '')[-200:]}")
    return 0 if ok else 1


def cmd_hook(marker: Path) -> int:
    """The StopFailure hook: its input JSON goes whole to the marker the launcher watches.
    tags: hook, stop failure, stdin, marker, write atomic, handler, launcher signal, json"""
    data = sys.stdin.read()
    tmp = marker.with_name(marker.name + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, marker)
    return 0


def stamped(line: str) -> None:
    """A headless log line: local time first, flushed (a scheduled task appends these to its log file).
    tags: log, timestamp, headless, scheduled task, flush, print, local time, log line, tick log"""
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}", flush=True)


def main(argv: list) -> int:
    """tags: main, cli, argparse, headed, headless, once, accounts, hook, carry test, entry point"""
    if argv[:1] == ["--config"] and argv[2:3] == ["tab"]:  # the rest are Claude Code's arguments, not this parser's
        import tabs
        return tabs.main(Path(argv[1]), argv[3:])
    ap = argparse.ArgumentParser(prog="account_switch.py", description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--once", action="store_true", help="headless: one tick, then exit (a scheduled task)")
    ap.add_argument("--resume", default="", help="headed: continue this session id")
    sp = ap.add_subparsers(dest="cmd")
    for name in ("list", "check", "beat"):
        sp.add_parser(name)
    p = sp.add_parser("add")
    p.add_argument("label"), p.add_argument("--config-dir", default=""), p.add_argument("--no-login", action="store_true")
    for name in ("login", "use"):
        sp.add_parser(name).add_argument("label")
    p = sp.add_parser("remove")
    p.add_argument("label"), p.add_argument("--delete", action="store_true", help="also delete its config folder")
    p = sp.add_parser("carry-test")
    p.add_argument("frm"), p.add_argument("to")
    sp.add_parser("hook").add_argument("--marker", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        return cmd_hook(a.marker)
    if a.config is None:
        ap.error("--config is required")
    cfg = Config.read(a.config)
    if a.cmd == "carry-test":
        return carry_test(cfg, a.frm, a.to)
    if a.cmd:
        return cmd_accounts(cfg, a)
    if not a.headless:
        return headed(cfg, a.resume)
    while True:
        rc = tick(cfg, log=stamped)
        if a.once:
            return rc
        time.sleep(cfg.interval_min * 60 - time.time() % (cfg.interval_min * 60))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
