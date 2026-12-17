"""dash.Page: one setting per difference between projects' dashboards; the defaults are the skill's own page.

Usage: py -3 tests/test_dash.py"""
from __future__ import annotations

import json, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dash  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def lines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


with tempfile.TemporaryDirectory() as d:
    home = Path(d)
    now = time.time()
    lines(home / "state" / "events.jsonl", [{"ts": now - 60, "event": "land", "rows": ["R1", "R2"]}, {"ts": now - 30, "event": "reject", "row": "R3", "reason": "red::x"}])
    (home / "state" / "claims.json").write_text('{"a": 1}', encoding="utf-8")
    default, summary = dash.build(str(home))
    check("default page: title, h1, status line, proven heading", "<title>Fleet</title>" in default and "<h1>Fleet</h1>" in default
          and 'class="head"' in default and "<h2>Proven</h2>" in default, default[:200])
    check("default page reads state/ under the home: 2 landed, 1 builder busy, 1 reject", summary == (2, dash.BASE + 2, 1, 0, 1), summary)

    named, _ = dash.build(str(home), dash.Page(title="ACME <fleet>"))
    check("title setting: the <title> and the h1, escaped", "<title>ACME &lt;fleet&gt;</title>" in named and "<h1>ACME &lt;fleet&gt;</h1>" in named, named[:200])

    quiet, _ = dash.build(str(home), dash.Page(headline=False))
    check("headline off: no status line, the rest of the page the same", 'class="head"' not in quiet.split("</style>")[1]
          and quiet.split("</style>")[1].replace("\n", "") != default.split("</style>")[1].replace("\n", ""), quiet[-300:])

    plat, _ = dash.build(str(home), dash.Page(platform=lambda: '<section class="card">PLATFORM</section>'))
    body = plat.split("</style>")[1]
    check("platform setting: the section sits before the landed-last-hour card", 0 < body.index("PLATFORM") < body.index("Functions landed"), body[:300])

    proven, _ = dash.build(str(home), dash.Page(proven_heading="Planned rows proven"))
    check("proven_heading setting", "<h2>Planned rows proven</h2>" in proven and "<h2>Proven</h2>" not in proven)

    fed, fed_summary = dash.build(str(home), dash.Page(events=lambda h: [], state=lambda h, name, default: {"claims.json": {"x": 1, "y": 2, "z": 3}}.get(name, default)))
    check("events and state settings replace the home files: no events, 3 claims", fed_summary == (0, dash.BASE, 3, 0, 0), fed_summary)

    dash.write(str(home))
    check("write puts the page at dash/index.html", (home / "dash" / "index.html").read_text(encoding="utf-8").startswith("<title>Fleet</title>"))

    (home / "bad.json").write_text("{", encoding="utf-8")
    check("jf: an unreadable or missing file gives the default", dash.jf(home / "bad.json", 7) == 7 and dash.jf(home / "none.json", 8) == 8)
done()
