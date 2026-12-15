"""devping's card: tiles show as one code block, one aligned row each (owner 12-09: "use code mode so it can have
things more aligned and better spaced"), with markdown stripped and the adapter's own spacing kept.

Usage: py -3 tests/test_card.py"""
from __future__ import annotations

import os, sys, tempfile
from pathlib import Path

os.environ["DEVPING_HOME"] = tempfile.mkdtemp(prefix="devping-card-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import devping  # noqa: E402

FAILS: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": {detail!r}"))
    if not ok:
        FAILS.append(name)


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

print(f"{len(FAILS)} failed" if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
