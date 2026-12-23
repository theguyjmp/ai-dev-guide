"""devping's card: tiles show as one code block, one aligned row each (owner 12-09: "use code mode so it can have
things more aligned and better spaced"), with markdown stripped and the adapter's own spacing kept.

Usage: py -3 tests/test_card.py"""
from __future__ import annotations

import os, sys, tempfile
from pathlib import Path

os.environ["DEVPING_HOME"] = tempfile.mkdtemp(prefix="devping-card-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import devping  # noqa: E402


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


block = devping.tile_block((("Done", "**65%** · 2 of 3"), ("Approvals", "last `3:47 PM`\n· 8 waiting"),
                            ("pipelines", "██░░  60%")))
rows = block.split("\n")
check("one code block, one row per tile", rows[0] == rows[-1] == "```" and len(rows) == 5, block)
check("names padded to the longest, two spaces before the value",
      rows[1] == "Done       65% · 2 of 3" and rows[2] == "Approvals  last 3:47 PM · 8 waiting", rows)
check("the adapter's own spacing stays (its columns line up)", rows[3] == "pipelines  ██░░  60%", rows[3])
long = devping.tile_block((("a name far longer than the column", "v"),)).split("\n")[1]
check("a long name is cut at TILE_NAME_W", long == "a name far lon  v", long)
many = devping.tile_block(tuple(("t%d" % i, "v") for i in range(30))).split("\n")
check("at most MAX_TILES rows", len(many) == devping.MAX_TILES + 2, len(many))
check("an empty value shows a dash", devping.tile_block((("x", " "),)).split("\n")[1] == "x  -")

p = devping.Project(name="P", dir=".", chat_dir=".")
card = devping.card(p, devping.CardState(), devping.Stats(progress=(1, 2), tiles=(("Done", "50%"),)), 0.0, 1000.0)
desc = card["embeds"][0]["description"]
check("the card: progress bar, then the tiles' block, then last edited",
      desc.split("\n")[0].startswith("`") and "```\nDone  50%\n```" in desc and desc.endswith("<t:1000:R>"), desc)

st = devping.Stats.parse({"tiles": [["Done", "50%"]], "lines": ["**a** `■□` 5%", "b  c"]})
desc = devping.card(p, devping.CardState(), st, 0.0, 1000.0)["embeds"][0]["description"]
check("lines show under the tiles' block, as markdown", "```\nDone  50%\n```\n**a** `■□` 5%\nb c\n" in desc, desc)
try:
    devping.Stats.parse({"lines": [1]})
    check("a line that is not text breaks the contract", False)
except devping.ContractError as e:
    check("a line that is not text breaks the contract", "lines must be a list of texts" in str(e), str(e))

# owner 12-15: the pipeline and the checks each get their own titled code block, like the tiles
sec = devping.Stats.parse({"tiles": [["Done", "50%"]], "sections": [{"title": "Pipeline", "rows": [["Plan", "0/1"],
                           ["Build", "0/0"]]}], "lines": ["after"]})
d = devping.card(p, devping.CardState(), sec, 0.0, 1000.0)["embeds"][0]["description"]
check("a section is a bold title over its own aligned code block, between the tiles and the lines",
      "**Pipeline**\n```\nPlan   0/1\nBuild  0/0\n```" in d and d.index("```\nDone") < d.index("**Pipeline**") < d.index("after"), d)
try:
    devping.Stats.parse({"sections": [{"title": "x", "rows": []}]})
    check("an empty section breaks the contract", False)
except devping.ContractError as e:
    check("an empty section breaks the contract", "non-empty" in str(e), str(e))

# the "last alert" line stands only while its source holds: a stats alert the adapter no longer raises sat on the card
# for its whole 6 h, re-sent every cooldown from a retired check, while a chat alert stands for the window
def footer(st: devping.CardState, stats: devping.Stats, now: float = 1000.0) -> str:
    d = devping.card(p, st, stats, 0.0, now)["embeds"][0]["description"]
    return next((x for x in d.split("\n") if x.startswith("-# last alert")), "")


raised = devping.Stats(alerts=(devping.Alert("lanes-empty", "work is not reaching the builders",
                                             source=devping.Source.STATS),))
legacy = devping.CardState(sent=[{"ts": 900.0, "key": "lanes-empty", "text": "work is not reaching the builders"}])
check("a legacy record (no source) stands while the adapter still raises its key",
      "work is not reaching the builders" in footer(legacy, raised), footer(legacy, raised))
check("a legacy record clears once the adapter stops raising its key", footer(legacy, devping.Stats()) == "",
      footer(legacy, devping.Stats()))
check("an adapter that was not read clears nothing", "not reaching" in footer(legacy, devping.Stats.failed("timeout")))
check("a stopped cycle (no adapter run) clears nothing", "not reaching" in footer(legacy, devping.Stats(read=False)))
mixed = devping.CardState(sent=[{"ts": 800.0, "key": "chat:deploy", "text": "deploy needs the owner", "source": "chat"},
                                {"ts": 900.0, "key": "lanes-empty", "text": "work is not reaching", "source": "stats"},
                                {"ts": 950.0, "key": "chat-idle", "text": "the chat is quiet", "source": "devping"}])
check("cleared newer records fall through to the newest record still standing (a chat one)",
      "deploy needs the owner" in footer(mixed, devping.Stats()), footer(mixed, devping.Stats()))
check("a chat record still ends with the window", footer(mixed, devping.Stats(), 800.0 + devping.LAST_ALERT_SHOWN_S) == "")
st = devping.CardState()
for al in (devping.Alert("chat:x", "from chat", source=devping.Source.CHAT), raised.alerts[0]):
    devping.send_alert(st, al, 100000.0)
check("each sent record carries its alert's source", [x["source"] for x in st.sent] == ["chat", "stats"], st.sent)
check("an adapter's alert is a stats one", devping.Stats.parse({"alerts": [{"key": "k", "text": "t"}]}).alerts[0].source
      is devping.Source.STATS)
quiet = devping.Project(name="P", dir=".", chat_dir=".", idle_min=20)
idle = devping.with_idle(devping.Stats(), quiet, 0.0 + 1, 1 + 21 * 60)
check("chat-idle is raised by devping, so its record clears when the chat is active again",
      [(a.key, a.source) for a in idle.alerts] == [("chat-idle", devping.Source.DEVPING)]
      and devping.with_idle(devping.Stats(), quiet, 1000.0, 1060.0).alerts == (), idle.alerts)
try:
    devping.Alert("k", "t")
    check("an alert without a source is refused", False)
except TypeError:
    check("an alert without a source is refused", True)

# a card whose text did not change: a dry tick still prints it, a real tick sends nothing
class Hooked:
    @staticmethod
    def hook(_p: devping.Project) -> str:
        return "hook"


sent, real = [], (devping.post, devping.buried, devping.DRY)
devping.post = lambda url, body, *a: sent.append(a) or {}
payload = devping.card(p, devping.CardState(), devping.Stats(), 0.0, 1000.0)
for dry, below in ((False, False), (True, False), (False, True), (True, True)):
    sent.clear()
    devping.DRY, devping.buried = dry, lambda *a, below=below: below
    same = devping.CardState(dash_id="1", dash_url="hook", dash_sig=devping.signature(payload["embeds"][0]),
                             dash_ts=990.0)
    devping.refresh(Hooked(), p, same, payload, 1000.0)
    check("an unchanged card%s: %s" % (" just reposted, buried again" if below else "",
                                       "a dry tick shows it" if dry else "a real tick sends nothing"), bool(sent) == dry, sent)
devping.post, devping.buried, devping.DRY = real

done()
