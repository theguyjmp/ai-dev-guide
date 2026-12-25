"""devping: one Discord card per project, edited in place; owner-important alerts show on that card.

The tool lives in the skill folder. Everything the user owns (config.json with the webhook, state/ with card ids
and alert history) lives in the data dir ~/.claude/devping (or $DEVPING_HOME), because skill updates replace the
skill folder whole. One scheduled job runs `tick` every 5 minutes for every project; `setup` prints the command.

  devping.py setup [--webhook URL] [--bot-token T --channel-id C]
  devping.py add NAME --dir PATH [--stats-cmd CMD] [--publish-cmd CMD] [--webhook URL] [--chat-dir DIR] [--idle-min 20]
  devping.py start NAME | stop NAME          begin / end a dev cycle (stopped: grey card, no alerts)
  devping.py alert NAME "text" [--key K] [--cooldown MIN]
  devping.py note NAME "text"                quiet line on the card ("" clears it)
  devping.py tick [NAME]                     refresh cards, record alerts
  devping.py list | remove NAME
  --dry (or --dry-run) on start, stop, alert, note and tick prints each Discord payload as one JSON line instead of
  sending it, and saves nothing.

Stats adapter contract (optional, per project): CMD prints one JSON object
  {"health": "green|amber|red", "headline": "...", "progress": [done, total],
   "fields": [{"name": "...", "value": "...", "inline": true, "short": "..."}], "links": [{"name": "...", "url": "..."}],
   "tiles": [["name", "value"]], "sections": [{"title": "...", "rows": [["name", "value"]]}], "lines": ["..."], "alerts": [{"key": "...", "text": "...", "cooldown_min": 120}],
   "quiet_ok": false}
Every key is optional and unknown keys are ignored. "fields" render as a compact table plus one line of Discord
times; "tiles", when given, replace them with one aligned code block; each of "sections" shows under it as a bold
title over its own aligned code block; "lines" show under those as markdown. "quiet_ok": true lets the chat sit
idle without the idle alarm; it is ignored while health is red. When CMD fails, is late or prints something outside
the contract, the card keeps the last stats with the time they were measured (kept()); with none yet it is red.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import dataclasses
import enum
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import pace
from chat_activity import chat_activity

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # skills' shared code
import drivelock  # noqa: E402  overhaul-build's one process-tree killer

SCRIPT = Path(__file__).resolve()
CLAUDE_HOME = Path.home() / ".claude"
UA = "DiscordBot (https://localhost/devping, 1.0)"  # Cloudflare refuses urllib's default agent
MAX_ALERTS_PER_HOUR = 4
GRACE_S = 15 * 60
BURY = 3
REPOST_IDLE_S = 30 * 60
LAST_ALERT_SHOWN_S = 6 * 3600
TILE_NAME_W = 14             # a tile name's column on the card, at most (longer names are cut)
MAX_TILES = 23               # tiles shown on the card, at most
MAX_SECTIONS = 4             # an adapter's titled code blocks under the tiles, at most
MAX_LINES = 12               # an adapter's lines shown under the tiles, at most
ADAPTER_TIMEOUT_S = 180
OLD_STATS_S = 30 * 60        # kept stats older than this turn a green card amber
STALE_LOCK_S = 300
LOCK_WAIT_S = 240
LOG_MAX_BYTES = 256 * 1024
SUPPRESS_NOTIFICATIONS = 4096
HEALTH = ("green", "amber", "red")
COLORS = {"green": 0x2ECC71, "amber": 0xF1C40F, "red": 0xE74C3C, "grey": 0x95A5A6}
ICONS = {"green": "🟢", "amber": "🟡", "red": "🔴", "grey": "⏸️"}
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
LAST_POST = "last_post.json"
DRY = False


def data_dir() -> Path:
    """The user's devping data (config.json, state/): never inside the skill folder.

    tags: data, directory, config, state, home, path, environment variable, user, folder, locate, outside skill, settings
    """
    return Path(os.environ.get("DEVPING_HOME") or CLAUDE_HOME / "devping")


def cfg_path() -> Path:
    """tags: config, path, json, file, data directory, locate, settings, devping, read, join, user"""
    return data_dir() / "config.json"


def state_dir() -> Path:
    """tags: state, directory, path, folder, data directory, locate, cache, devping, join, per project, user"""
    return data_dir() / "state"


def safe(name: str) -> str:
    """The file stem of a project's state and lock files.

    tags: safe, file name, stem, sanitize, regex, project name, state, lock, replace characters, slug, filesystem, escape
    """
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def jload(p: Path, default):
    """tags: json, load, read, file, default, error, parse, utf-8, tolerant, state, config, fallback"""
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def jsave(p: Path, d) -> None:
    """tags: json, save, write, atomic, replace, temp file, file, state, config, persist, indent, mkdir"""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def log(msg: str) -> None:
    """stderr when there is one (pythonw has none), and always state/devping.log.

    tags: log, write, stderr, file, timestamp, message, append, devping, debug, output, utc, trace
    """
    line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
    if sys.stderr:
        print(line, file=sys.stderr)
    path = state_dir() / "devping.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            path.write_text(path.read_text(encoding="utf-8", errors="replace")[-LOG_MAX_BYTES // 2:], encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- the stats contract
class ContractError(ValueError):
    """The stats adapter printed something outside the contract.

    tags: error, exception, contract, stats adapter, invalid, output, validation, class, parse failure, json, schema, reject
    """


@dataclass(frozen=True)
class Field:
    """tags: field, card, embed, name, value, inline, discord, data model, dataclass, display, short, column"""
    name: str
    value: str
    inline: bool = True
    short: str = ""


@dataclass(frozen=True)
class Link:
    """tags: link, url, name, card, button, discord, data model, dataclass, reference, display, hyperlink, anchor"""
    name: str
    url: str


class Source(str, enum.Enum):
    """Who raised an alert, which decides how long the card's "last alert" line stands (standing()).

    tags: alert source, raised by, stats adapter, chat, devping, enum, data model, clear, standing, origin, kind, owner
    """
    STATS = "stats"      # the stats adapter: stands only while the adapter still raises its key
    CHAT = "chat"        # `devping.py alert` from the project chat: stands for LAST_ALERT_SHOWN_S
    DEVPING = "devping"  # devping's own checks (chat-idle, pace-low): stands only while the check still holds


@dataclass(frozen=True)
class Alert:
    """tags: alert, notify, urgent, cooldown, key, text, mention, data model, dataclass, discord, warning, throttle"""
    key: str
    text: str
    cooldown_min: float = 120.0
    urgent: bool = False  # also @-mentions the owner in a message of its own (setup --owner-id)
    source: Source = field(kw_only=True)  # no default: every raiser names itself


def _items(d: dict, key: str, kind: type = dict) -> list:
    v = d.get(key) or []
    if not isinstance(v, list) or not all(isinstance(x, kind) for x in v):
        raise ContractError("%s must be a list of %s" % (key, {dict: "objects", list: "lists", str: "texts"}[kind]))
    return v


def _text(v: object, what: str, required: bool = False) -> str:
    if v is None and not required:
        return ""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)) or (required and not str(v).strip()):
        raise ContractError("%s must be %stext, got %r" % (what, "non-empty " if required else "", v))
    return str(v)


def _flag(d: dict, key: str, default: bool) -> bool:
    v = d.get(key, default)
    if not isinstance(v, bool):
        raise ContractError("%s must be true or false, got %r" % (key, v))
    return v


def _number(d: dict, key: str, default: float) -> float:
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
        raise ContractError("%s must be a number >= 0, got %r" % (key, v))
    return float(v)


def _section(x: dict) -> tuple[str, tuple[tuple[str, str], ...]]:
    rows = x.get("rows")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, list) for r in rows):
        raise ContractError("a section's rows must be a non-empty list of [name, value]")
    return _text(x.get("title"), "section title", True), tuple(_tile(r) for r in rows)


def _tile(t: list) -> tuple[str, str]:
    if len(t) != 2:
        raise ContractError("a tile must be [name, value], got %r" % (t,))
    return _text(t[0], "tile name", True), _text(t[1], "tile value")


@dataclass(frozen=True)
class Stats:
    """tags: stats, adapter, health, headline, progress, fields, tiles, alerts, data model, dataclass, card, contract, report"""
    health: str = "green"
    headline: str = ""
    progress: tuple[int, int] | None = None
    fields: tuple[Field, ...] = ()
    tiles: tuple[tuple[str, str], ...] = ()
    sections: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()
    lines: tuple[str, ...] = ()
    links: tuple[Link, ...] = ()
    alerts: tuple[Alert, ...] = ()
    quiet_ok: bool = False
    pace: pace.Pace | None = None
    read: bool = True  # False when no adapter output was read (it failed, or the cycle is stopped): nothing clears
    measured: float = 0.0  # when kept stats were read (kept()); 0: this tick

    @classmethod
    def parse(cls, d: object) -> Stats:
        """tags: parse, validate, stats, json, adapter output, health, contract, error, decode, fields, tiles, class method"""
        if not isinstance(d, dict):
            raise ContractError("not a JSON object")
        health = d.get("health", "green")
        if health not in HEALTH:
            raise ContractError("health must be one of %s, got %r" % ("/".join(HEALTH), health))
        prog = d.get("progress")
        if prog is not None:
            ok = isinstance(prog, list) and len(prog) == 2 and all(type(n) is int and n >= 0 for n in prog)
            if not ok or prog[0] > prog[1]:
                raise ContractError("progress must be [done, total] with 0 <= done <= total, got %r" % (prog,))
            prog = (prog[0], prog[1])
        return cls(
            health=health, headline=_text(d.get("headline"), "headline"), progress=prog,
            fields=tuple(Field(_text(f.get("name"), "field name", True), _text(f.get("value"), "field value"),
                               _flag(f, "inline", True), _text(f.get("short"), "field short"))
                         for f in _items(d, "fields")),
            tiles=tuple(_tile(t) for t in _items(d, "tiles", list)),
            sections=tuple(_section(x) for x in _items(d, "sections")),
            lines=tuple(_text(x, "line", True) for x in _items(d, "lines", str)),
            links=tuple(Link(_text(x.get("name"), "link name", True), _text(x.get("url"), "link url", True))
                        for x in _items(d, "links")),
            alerts=tuple(Alert(_text(x.get("key"), "alert key", True), _text(x.get("text"), "alert text", True),
                               _number(x, "cooldown_min", 120.0), _flag(x, "urgent", False), source=Source.STATS)
                         for x in _items(d, "alerts")),
            quiet_ok=_flag(d, "quiet_ok", False), pace=pace.Pace.parse(d["pace"]) if d.get("pace") is not None else None)

    @classmethod
    def failed(cls, reason: str) -> Stats:
        """tags: stats, failed, red, error, adapter, reason, headline, fallback, health, truncate, class method, status"""
        return cls(health="red", headline="Stats adapter failed: %s" % reason.strip()[:80], read=False)


# ---------------------------------------------------------------- config and state
def known(cls: type, d: dict) -> dict:
    """The keys of `d` that dataclass `cls` models.

    tags: dataclass, fields, filter, keys, known, model, dict, unknown keys, ignore, schema, reflection, constructor
    """
    names = {f.name for f in dataclasses.fields(cls)} - {"raw"}
    return {k: v for k, v in d.items() if k in names}


def record(obj: object, keep_empty: tuple[str, ...] = ()) -> dict:
    """A dataclass as its JSON dict, on top of the dict it was loaded from: keys this version does not model stay as
    they are, and an empty value is written only when the key was there before or is in keep_empty.

    tags: dataclass, serialize, dict, json, raw, keep unknown keys, empty values, round trip, save, record, fields, preserve
    """
    out = dict(obj.raw)
    for f in dataclasses.fields(obj):
        v = getattr(obj, f.name)
        if f.name != "raw" and (v or f.name in out or f.name in keep_empty):
            out[f.name] = v
    return out


@dataclass
class Project:
    """tags: project, config, data model, dataclass, chat dir, idle, active, webhook, stats command, settings, devping, entry"""
    name: str
    dir: str
    chat_dir: str
    idle_min: float = 20.0
    active: bool = True
    cycle_ts: float = 0.0
    stats_cmd: str = ""
    publish_cmd: str = ""
    webhook: str = ""
    raw: dict = field(default_factory=dict)
    REQUIRED: ClassVar = ("name", "dir", "chat_dir", "idle_min", "active", "cycle_ts")

    @classmethod
    def from_dict(cls, d: dict) -> Project:
        """tags: project, from dict, load, config, deserialize, known keys, raw, constructor, class method, parse, json, model"""
        return cls(**known(cls, d), raw=d)

    def to_dict(self) -> dict:
        """tags: project, to dict, serialize, config, record, required, json, save, model, write, export, round trip"""
        return record(self, self.REQUIRED)


@dataclass
class Config:
    """tags: config, settings, webhook, bot token, channel, owner id, projects, data model, dataclass, discord, devping, file"""
    webhook: str = ""
    bot_token: str = ""
    channel_id: str = ""
    owner_id: str = ""  # the owner's numeric Discord user id: an urgent alert @-mentions it
    projects: dict[str, Project] = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> Config:
        """tags: config, load, read, json, projects, deserialize, file, class method, settings, raw, parse, from disk"""
        d = jload(cfg_path(), {})
        projects = {n: Project.from_dict(p) for n, p in (d.get("projects") or {}).items()}
        return cls(**{k: str(v or "") for k, v in known(cls, d).items() if k != "projects"}, projects=projects, raw=d)

    def save(self) -> None:
        """tags: config, save, write, json, projects, serialize, file, persist, settings, record, to disk, store"""
        d = record(self)
        d["projects"] = {n: p.to_dict() for n, p in self.projects.items()}
        jsave(cfg_path(), d)

    def hook(self, p: Project) -> str:
        """tags: webhook, config, project, default, fallback, url, discord, lookup, resolve, override, hook, select"""
        return p.webhook or self.webhook


@dataclass
class CardState:
    """tags: card, state, dashboard, id, url, signature, channel, alerts, data model, dataclass, persist, discord, message"""
    dash_id: str = ""
    dash_url: str = ""
    dash_ts: float = 0.0
    dash_sig: str = ""
    dash_channel: str = ""
    stale: list = field(default_factory=list)   # [[message id, webhook]] of old cards still to delete
    keys: dict = field(default_factory=dict)    # alert key -> when it was last recorded
    sent: list = field(default_factory=list)    # [{ts, key, text, source}], newest last (no source: a stats one)
    suppressed: int = 0
    note: str = ""
    pace: dict = field(default_factory=dict)
    last: dict = field(default_factory=dict)    # {"at", "stats"}: the adapter's last good output and when it was read
    raw: dict = field(default_factory=dict)

    @staticmethod
    def path(name: str) -> Path:
        """tags: state, path, file, json, project, name, locate, safe name, per project, static method, store, join"""
        return state_dir() / (safe(name) + ".json")

    @classmethod
    def load(cls, name: str) -> CardState:
        """tags: state, load, read, json, card, project, class method, strings, known keys, default, deserialize, from disk"""
        d = jload(cls.path(name), {})
        model = known(cls, d)
        for k in ("dash_id", "dash_url", "dash_sig", "dash_channel", "note"):
            if k in model:
                model[k] = str(model[k] or "")
        return cls(**model, raw=d)

    def save(self, name: str) -> None:
        """tags: state, save, write, json, card, project, record, persist, file, serialize, to disk, store"""
        jsave(self.path(name), record(self))


@contextlib.contextmanager
def locked(name: str, wait_s: float):
    """Yields True while this process holds the project's lock, False when another run held it for wait_s.

    tags: lock, file lock, context manager, wait, timeout, project, mutual exclusion, concurrent run, yield, retry, guard, exclusive
    """
    lock = state_dir() / (safe(name) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    end = time.time() + wait_s
    while True:
        try:
            if lock.exists() and time.time() - lock.stat().st_mtime > STALE_LOCK_S:
                lock.unlink(missing_ok=True)
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.time() >= end:
                yield False
                return
            time.sleep(1)
    try:
        yield True
    finally:
        lock.unlink(missing_ok=True)


# ---------------------------------------------------------------- Discord
def post(url: str, payload: dict, method: str = "POST", path: str = "") -> dict:
    """tags: post, http, discord, webhook, request, payload, dry run, json, send, edit, api, network, message"""
    if DRY:
        print(json.dumps({"method": method, "path": path, "payload": payload}, ensure_ascii=False))
        return {"id": ""}
    base = url.split("?")[0]
    query = url[len(base):]
    full = base + path + (query + ("&" if query else "?") + "wait=true" if method == "POST" else query)
    req = urllib.request.Request(full, data=json.dumps(payload).encode(), method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
            out = json.loads(body) if body else {}
            if method == "POST" and out.get("id") and "embeds" not in payload:
                lp = jload(state_dir() / LAST_POST, {})
                lp[base] = out["id"]
                lp["recent:" + base] = (lp.get("recent:" + base, []) + [out["id"]])[-20:]
                jsave(state_dir() / LAST_POST, lp)
            return out
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(min(float(json.loads(e.read() or b"{}").get("retry_after", 2)), 10))
    raise RuntimeError("Discord rate limit")


def buried(cfg: Config, url: str, mid: str) -> bool:
    """True when at least BURY messages that are not devping cards sit below card `mid`. With bot_token and
    channel_id it asks Discord, so people talking count; without them only devping's own non-card posts count.

    tags: card, buried, discord, messages below, bot token, channel, repost, check, count, newest, chat, visibility
    """
    cards = {str(jload(f, {}).get("dash_id")) for f in state_dir().glob("*.json") if f.name != LAST_POST}
    if cfg.bot_token and cfg.channel_id and not DRY:
        try:
            req = urllib.request.Request(
                "https://discord.com/api/v10/channels/%s/messages?limit=20&after=%s" % (cfg.channel_id, mid),
                headers={"Authorization": "Bot " + cfg.bot_token, "User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                msgs = json.loads(r.read() or b"[]")
            return sum(1 for m in msgs if str(m.get("id")) not in cards) >= BURY
        except (OSError, ValueError) as e:
            log("channel read failed, counting own posts only: %s" % e)
    recent = jload(state_dir() / LAST_POST, {}).get("recent:" + url.split("?")[0], [])
    return sum(1 for i in recent if str(i).isdigit() and mid.isdigit() and int(i) > int(mid)) >= BURY


def rel(ts: float) -> str:
    """tags: time, relative, discord, timestamp, format, never, epoch, ago, markup, display, format time, tag"""
    return "<t:%d:R>" % int(ts) if ts else "never"


def tile_block(tiles: tuple[tuple[str, str], ...]) -> str:
    """The tiles as one code block, one row each: the names in a padded column, the values after them, markdown
    stripped (a code block shows it raw) and line breaks joined; the adapter's own spacing stays, so its columns
    line up. Owner 12-09: aligned and better spaced, each item on its own row.

    tags: tiles, code block, format, align, padding, columns, markdown strip, rows, card, display, render, text layout
    """
    rows = [(k[:TILE_NAME_W], re.sub(r"\*\*|__|`", "", re.sub(r"\s*\n\s*", " ", v.strip())) or "-")
            for k, v in tiles[:MAX_TILES]]
    width = max(len(k) for k, _ in rows)
    return "```\n%s\n```" % "\n".join("%-*s  %s" % (width, k, v) for k, v in rows)


def card(p: Project, st: CardState, s: Stats, chat_ts: float, now: float) -> dict:
    """The card embed. With tiles: progress bar, the tiles' code block, note, last alert and last edited.

    tags: card, embed, discord, build, progress bar, tiles, note, last alert, health, color, render, dashboard, status
    """
    health = s.health if p.active else "grey"
    head = s.headline or ("Cycle running" if p.active else "Cycle stopped")
    lines = []
    if s.progress and s.progress[1]:
        done, total = s.progress
        n = int(round(12 * done / total))
        lines.append("`%s` **%d/%d** · %d%%" % ("■" * n + "□" * (12 - n), done, total, round(100 * done / total)))
    plain, timed = [], []
    for f in ([] if s.tiles else s.fields[:12]):
        v = re.sub(r"\*\*|__", "", f.value).strip() or "—"
        (timed if "<t:" in v else plain).append((f.short or f.name, v))
    if plain:
        cells = ["%-8s %-9s" % (k[:8], v[:9]) for k, v in plain]
        lines.append("```\n%s\n```" % "\n".join(" ".join(cells[i:i + 2]).rstrip() for i in range(0, len(cells), 2)))
    timed.append(("chat", rel(chat_ts)))
    lines.append("-# " + " · ".join("%s %s" % (k.lower(), v) for k, v in timed))
    if s.links:
        lines.append("-# " + " · ".join("[%s](%s)" % (x.name, x.url) for x in s.links))
    if st.note:
        lines.append("📝 " + st.note[:200])
    raised = frozenset(a.key for a in s.alerts) if s.read else None
    last = next((x for x in reversed(st.sent) if standing(x, raised, now)), None)
    if last:
        lines.append("-# last alert %s: %s" % (rel(last["ts"]), last["text"][:80]))
    if st.suppressed:
        lines.append("-# %d alert(s) held back (cap %d/h)" % (st.suppressed, MAX_ALERTS_PER_HOUR))
    lines.append("-# last edited <t:%d:R>" % int(now))
    embed = {"title": ("%s %s — %s" % (ICONS[health], p.name, head))[:256], "color": COLORS[health]}
    if s.tiles:
        kept = lines[:1] + [tile_block(s.tiles)] + ["**%s**\n%s" % (t, tile_block(rows)) for t, rows in s.sections[:MAX_SECTIONS]]
        kept += [" ".join(x.split()) for x in s.lines[:MAX_LINES]]
        kept += [x for x in lines[1:] if x.startswith(("-# last alert", "📝", "-# last edited"))]
        embed["description"] = "\n".join(kept)[:4000]
    else:
        embed["description"] = "\n".join(lines)[:4000]
    return {"content": "", "allowed_mentions": {"parse": []}, "embeds": [embed]}


def standing(rec: dict, raised: frozenset[str] | None, now: float) -> bool:
    """A sent record the card still shows: one from the last LAST_ALERT_SHOWN_S whose source still holds. A chat record
    holds for the whole window; a stats or devping record (a record with no source is a stats one) only while this
    tick raises its key; `raised` None (no adapter output read) clears nothing.

    tags: standing, last alert, clear, source holds, raised keys, stale alert, card footer, window, legacy record, adapter failed, chat, stats
    """
    if now - rec["ts"] >= LAST_ALERT_SHOWN_S:
        return False
    if raised is None or rec.get("source", Source.STATS.value) == Source.CHAT.value:
        return True
    return rec["key"] in raised


def signature(e: dict) -> str:
    """What makes a card different, without Discord relative times, which move every tick.

    tags: signature, card, compare, change detection, hash, embed, relative times, strip, json, difference, dedupe, edit check
    """
    return re.sub(r"<t:\d+(:\w)?>", "", "%s|%s|%s|%s" % (e.get("title"), e.get("description"), e.get("color"),
                                                          json.dumps(e.get("fields", []), sort_keys=True)))


def refresh(cfg: Config, p: Project, st: CardState, payload: dict, now: float) -> None:
    """Edit the card in place (never notifies); repost it, silently, only when it is buried or its webhook changed.

    tags: refresh, card, edit in place, repost, discord, buried, webhook changed, signature, update, message, silent, dashboard
    """
    url = cfg.hook(p)
    sig = signature(payload["embeds"][0])
    changed, same_hook = DRY or st.dash_sig != sig, url == st.dash_url  # --dry always shows the card it would send
    if st.dash_id and same_hook and not buried(cfg, url, st.dash_id):
        if not changed:
            return
        try:
            post(url, {"embeds": payload["embeds"], "allowed_mentions": {"parse": []}}, "PATCH",
                 "/messages/" + st.dash_id)
            st.dash_sig = sig
            return
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise
            st.dash_id = ""  # deleted by hand: post a new one
    elif st.dash_id and same_hook and not changed and now - st.dash_ts < REPOST_IDLE_S:
        return
    old = [st.dash_id, st.dash_url]
    st.dash_sig = sig
    res = post(url, dict(payload, flags=SUPPRESS_NOTIFICATIONS))
    st.dash_id, st.dash_url, st.dash_ts = str(res.get("id") or ""), url, now
    if res.get("channel_id"):
        st.dash_channel = str(res["channel_id"])
    if all(old) and old not in st.stale:
        st.stale.append(old)
    keep = []
    for sid, surl in st.stale:
        if sid == st.dash_id:
            continue
        try:
            post(surl, {}, "DELETE", "/messages/" + sid)
        except urllib.error.HTTPError as err:
            if err.code != 404:
                keep.append([sid, surl])
        except (OSError, RuntimeError):
            keep.append([sid, surl])
    st.stale = keep[-50:]


def ping(cfg: Config, p: Project, al: Alert) -> None:
    """An urgent alert's own message, @-mentioning the owner (owner 12-09: "if something is that urgent, you should @
    me in discord"; a Windows Update restart had stopped the desk for 9.5 h and only the card said so). Only the
    owner can be pinged (allowed_mentions), and only when setup --owner-id set who that is.

    tags: ping, mention, urgent, alert, owner, discord, message, allowed mentions, notify, webhook, owner id, user
    """
    if cfg.owner_id:
        post(cfg.hook(p), {"content": "<@%s> **%s**: %s" % (cfg.owner_id, p.name, al.text),
                           "allowed_mentions": {"users": [cfg.owner_id]}})


def send_alert(st: CardState, al: Alert, now: float) -> bool:
    """Record an alert for the card's 'last alert' line; False when its key is in cooldown or the hourly cap is hit.

    tags: alert, send, cooldown, rate limit, hourly cap, suppress, record, key, state, throttle, notify, dedupe
    """
    if now - st.keys.get(al.key, 0) < al.cooldown_min * 60:
        return False
    if sum(1 for x in st.sent if now - x["ts"] < 3600) >= MAX_ALERTS_PER_HOUR:
        st.suppressed += 1
        return False
    st.keys[al.key] = now
    st.sent = (st.sent + [{"ts": now, "key": al.key, "text": al.text, "source": al.source.value}])[-20:]
    return True


# ---------------------------------------------------------------- one tick
def adapter_output(p: Project) -> dict:
    """The JSON object the stats adapter prints. Past ADAPTER_TIMEOUT_S its whole process tree is ended. Its output goes
    to files, not pipes: a child that holds a pipe open would keep the tick waiting.

    tags: adapter, stats command, subprocess, run, stdout, json, timeout, kill tree, child processes, late, shell, temp file
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(p.stats_cmd, shell=True, cwd=p.dir, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                creationflags=NO_WINDOW, start_new_session=os.name != "nt")
        try:
            code = proc.wait(timeout=ADAPTER_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            drivelock.kill_tree(proc)
            raise TimeoutError("no answer in %d s" % ADAPTER_TIMEOUT_S) from None
        said, why = (f.seek(0) or f.read().decode("utf-8", "replace") for f in (out, err))
    start = said.find("{")
    if start < 0:
        raise ContractError("no JSON on stdout (exit %d) %s" % (code, why.strip()[-60:]))
    return json.JSONDecoder().raw_decode(said[start:])[0]


def collect(p: Project, st: CardState, now: float) -> Stats:
    """This tick's stats, recorded in `st`; when the adapter fails or is late, the last ones (kept()).

    tags: collect, stats, adapter, read, record, last good, failure, late, fallback, project, tick, state
    """
    if not p.stats_cmd:
        return Stats()
    try:
        said = adapter_output(p)
        stats = Stats.parse(said)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log("%s: stats not read: %s" % (p.name, e))
        return kept(st.last, now) or Stats.failed(str(e))
    st.last = {"at": now, "stats": said}
    return stats


def kept(last: dict, now: float) -> Stats | None:
    """The last good stats, with their time in the headline; amber once older than OLD_STATS_S. They raise no alert again
    and clear none. None when there are none this version can read.

    tags: kept, last stats, measured, time, stale, amber, old, adapter failed, headline, fallback, no alert, never empty
    """
    try:
        s = Stats.parse(last["stats"])
    except (KeyError, ValueError):
        return None
    at = last["at"]
    old = now - at > OLD_STATS_S
    return dataclasses.replace(
        s, health="amber" if old and s.health == "green" else s.health, alerts=(), quiet_ok=s.quiet_ok and not old,
        headline=" · ".join(filter(None, ("measured " + pace.clock(at, now), s.headline))), read=False, measured=at)


def with_pace(s: Stats, st: CardState, now: float) -> Stats:
    """The stats plus pace tiles, the low-pace alert and amber health. Stats not read this tick are no sample: kept ones
    show the pace of their own time and alert nobody.

    tags: pace, stats, tiles, alert, amber, health, evaluate, low pace, merge, state, progress rate, add
    """
    if s.pace is None:
        st.pace = st.pace if not s.read else {}
        return s
    v = pace.evaluate(s.pace, st.pace, now) if s.read else pace.evaluate(s.pace, copy.deepcopy(st.pace), s.measured)
    health = "amber" if v.amber and s.health == "green" else s.health
    return dataclasses.replace(s, health=health, alerts=s.alerts + ((Alert("pace-low", v.alert, source=Source.DEVPING),) if v.alert and s.read else ()),
                               **v.shown(s.tiles, s.lines))


def with_idle(s: Stats, p: Project, chat_ts: float, now: float) -> Stats:
    """The stats plus the chat-idle alert while the chat has been quiet past --idle-min and quiet is not fine.

    tags: chat idle, quiet chat, idle alarm, alert, urgent while red, quiet ok, stats, add, devping check, owner, stopped, waiting
    """
    if (s.quiet_ok and s.health != "red") or not chat_ts or now - chat_ts <= p.idle_min * 60:
        return s
    # quiet while the card is red: nobody is handling a stop, so the owner is @-mentioned (owner 12-09: ping for what
    # needs me, not for what the project chat is already fixing)
    idle = Alert("chat-idle", "the project chat has been quiet for %d min: it has stopped or is waiting on you."
                 % ((now - chat_ts) // 60), urgent=s.health == "red", source=Source.DEVPING)
    return dataclasses.replace(s, alerts=s.alerts + (idle,))


def tick(cfg: Config, p: Project, st: CardState, now: float) -> None:
    """tags: tick, update, cycle, card, refresh, alerts, stats, chat activity, grace, idle, schedule, step, devping"""
    chat_ts = chat_activity(p.chat_dir)
    s = with_idle(with_pace(collect(p, st, now), st, now), p, chat_ts, now) if p.active else Stats(read=False)
    if p.active and now - p.cycle_ts > GRACE_S:
        for al in s.alerts:
            if send_alert(st, al, now) and al.urgent:
                ping(cfg, p, al)
    refresh(cfg, p, st, card(p, st, s, chat_ts, now), now)
    if p.publish_cmd and not DRY:
        subprocess.Popen(p.publish_cmd, shell=True, cwd=p.dir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if not any(now - x["ts"] < 3600 for x in st.sent):
        st.suppressed = 0


def run_one(cfg: Config, p: Project, a: argparse.Namespace) -> bool:
    """tags: run, project, lock, tick, command, state, load, save, concurrent, skip, devping, execute, dispatch"""
    with locked(p.name, 0 if a.cmd == "tick" else LOCK_WAIT_S) as got:
        if not got:
            log("%s: another devping run holds its lock" % p.name)
            return a.cmd == "tick"
        st = CardState.load(p.name)
        now = time.time()
        try:
            if a.cmd == "start":
                st.keys = {}
            elif a.cmd == "note":
                st.note = a.text.strip()
            elif a.cmd == "alert":
                al = Alert(a.key or "chat:" + a.text[:40], a.text, a.cooldown, a.urgent, source=Source.CHAT)
                if not send_alert(st, al, now):
                    print("held back: same key within its cooldown, or the hourly cap")
                elif al.urgent:
                    ping(cfg, p, al)
            tick(cfg, p, st, now)
            return True
        except Exception as e:  # one project's failure must not stop the others; the log keeps it
            log("%s: %s: %s" % (p.name, type(e).__name__, e))
            return False
        finally:
            if not DRY:
                st.save(p.name)


# ---------------------------------------------------------------- commands
def slug(path: Path) -> str:
    """Claude Code's transcript folder name for a working directory.

    tags: slug, path, transcript folder, claude code, working directory, name, regex, sanitize, chat dir, convert, dash, folder name
    """
    return re.sub(r"[^A-Za-z0-9-]", "-", str(path).rstrip("\\/"))


def schedule_help() -> str:
    """tags: schedule, help, tick, cron, schtasks, windows, task scheduler, pythonw, instructions, text, every five minutes, setup"""
    if os.name == "nt":
        exe = Path(sys.executable).with_name("pythonw.exe")
        out = ("Schedule tick every 5 min, windowless (paste into Command Prompt, not PowerShell):\n"
               'schtasks /Create /F /TN devping /SC MINUTE /MO 5 /TR "\\"%s\\" \\"%s\\" tick"' % (exe, SCRIPT))
        if not exe.exists():
            out += "\nNo pythonw.exe next to %s: install Python from python.org, which ships it." % sys.executable
    else:
        out = ("Schedule tick every 5 min (run crontab -e and add this line):\n"
               '*/5 * * * * "%s" "%s" tick >/dev/null 2>&1' % (sys.executable, SCRIPT))
    if os.environ.get("DEVPING_HOME"):
        out += "\nDEVPING_HOME is set: the scheduled job needs the same value."
    return out


def setup(cfg: Config, a: argparse.Namespace) -> int:
    """tags: setup, config, webhook, bot token, channel id, owner id, validate, https, save, command, discord, subcommand"""
    for k in ("webhook", "bot_token", "channel_id", "owner_id"):
        if getattr(a, k):
            setattr(cfg, k, getattr(a, k).strip())
    if cfg.webhook and not cfg.webhook.startswith("https://"):
        sys.exit("the webhook must be an https:// URL")
    if cfg.owner_id and not cfg.owner_id.isdigit():
        sys.exit("--owner-id is the numeric Discord user id (Developer Mode, right-click your name, Copy User ID)")
    cfg.save()
    state_dir().mkdir(parents=True, exist_ok=True)
    print("config: %s (webhook %s; channel read %s)" % (
        cfg_path(), "set" if cfg.webhook else "MISSING, run setup --webhook URL",
        "on" if cfg.bot_token and cfg.channel_id else "off"))
    print(schedule_help())
    return 0


def add(cfg: Config, a: argparse.Namespace) -> int:
    """tags: add, project, config, register, folder, name, chat dir, validate, name clash, save, command, subcommand"""
    d = Path(a.dir or os.getcwd()).resolve()
    if not d.is_dir():
        sys.exit("no such folder: %s" % d)
    clash = [n for n in cfg.projects if n != a.name and safe(n) == safe(a.name)]
    if not a.name.strip() or clash:
        sys.exit("pick another project name (empty, or its state file clashes with %s)" % ", ".join(clash))
    if a.webhook and not a.webhook.startswith("https://"):
        sys.exit("the webhook must be an https:// URL")
    old = cfg.projects.get(a.name)
    p = old or Project(name=a.name, dir=str(d), chat_dir="", cycle_ts=time.time())
    p.dir, p.idle_min, p.active = str(d), a.idle_min, True
    p.chat_dir = str(Path(a.chat_dir).resolve()) if a.chat_dir else str(CLAUDE_HOME / "projects" / slug(d))
    p.stats_cmd = a.stats_cmd or p.stats_cmd
    p.publish_cmd = a.publish_cmd or p.publish_cmd
    p.webhook = a.webhook or p.webhook
    cfg.projects[a.name] = p
    cfg.save()
    print("added %s (chat transcripts: %s)" % (p.name, p.chat_dir))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """tags: cli, parser, argparse, subcommands, arguments, dry run, options, build, command line, help, devping, flags"""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry", "--dry-run", dest="dry", action="store_true",
                        help="print each Discord payload as one JSON line instead of sending it; save nothing")
    ap = argparse.ArgumentParser(prog="devping.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="save the default webhook; print the schedule command")
    s.add_argument("--webhook", default="", help="Discord channel webhook URL (the default channel)")
    s.add_argument("--bot-token", default="", help="optional: a bot token to see other people's messages")
    s.add_argument("--channel-id", default="", help="optional: the channel the bot reads")
    s.add_argument("--owner-id", default="", help="the owner's numeric Discord user id: urgent alerts @-mention it")
    s = sub.add_parser("add", help="register or update a project")
    s.add_argument("name")
    s.add_argument("--dir", default="", help="the project folder (default: here)")
    s.add_argument("--chat-dir", default="", help="its Claude Code transcripts folder (default: from --dir)")
    s.add_argument("--stats-cmd", default="", help="adapter command printing the stats JSON, run in --dir")
    s.add_argument("--publish-cmd", default="", help="optional command started (not awaited) after every tick")
    s.add_argument("--webhook", default="", help="this project's own channel webhook (default: setup's)")
    s.add_argument("--idle-min", type=float, default=20.0, help="idle-chat alarm after this many minutes")
    for c, h in (("start", "begin a dev cycle"), ("stop", "end a dev cycle")):
        sub.add_parser(c, parents=[common], help=h).add_argument("name")
    sub.add_parser("remove", help="unregister a project (its card stays)").add_argument("name")
    s = sub.add_parser("alert", parents=[common], help="an owner-important line on the card")
    s.add_argument("name")
    s.add_argument("text")
    s.add_argument("--key", default="", help="stable dedup key (default: the text's start)")
    s.add_argument("--cooldown", type=float, default=30.0, help="minutes before the same key may show again")
    s.add_argument("--urgent", action="store_true", help="also @-mention the owner in a message of its own")
    s = sub.add_parser("note", parents=[common], help="quiet line on the card")
    s.add_argument("name")
    s.add_argument("text")
    sub.add_parser("tick", parents=[common], help="refresh cards, record alerts").add_argument("name", nargs="?",
                                                                                               default="")
    sub.add_parser("list", help="list registered projects")
    return ap


def main(argv: list[str] | None = None) -> int:
    """tags: main, entry point, cli, dispatch, command, setup, add, tick, dry run, argparse, exit code, run"""
    global DRY
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a = build_parser().parse_args(argv)
    DRY = getattr(a, "dry", False)
    cfg = Config.load()
    if a.cmd == "setup":
        return setup(cfg, a)
    if a.cmd == "add":
        return add(cfg, a)
    if a.cmd == "list":
        for n, p in cfg.projects.items():
            print("%-20s %-7s %s" % (n, "active" if p.active else "stopped", p.dir))
        return 0
    name = getattr(a, "name", "")
    if name and name not in cfg.projects:
        sys.exit("unknown project %r; known: %s" % (name, ", ".join(cfg.projects) or "none"))
    if a.cmd == "remove":
        cfg.projects.pop(name)
        cfg.save()
        print("removed %s (its Discord card stays)" % name)
        return 0
    names = [name] if name else list(cfg.projects)
    no_hook = [n for n in names if not cfg.hook(cfg.projects[n])]
    if no_hook and not DRY:
        sys.exit("no webhook for %s: run devping.py setup --webhook URL" % ", ".join(no_hook))
    if a.cmd in ("start", "stop"):
        cfg.projects[name].active, cfg.projects[name].cycle_ts = a.cmd == "start", time.time()
        if not DRY:
            cfg.save()
    ok = [run_one(cfg, cfg.projects[n], a) for n in names]
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
