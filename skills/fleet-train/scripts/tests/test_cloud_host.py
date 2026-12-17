"""cloud.bind (M6-cloud): another host loads cloud.py under its own name (skillmods.load names it fleet-train:cloud)
without importing fleet-train's harness.py, binds its harness module, and each Settings field is a test of its own:
fix_prefix (lane_owned's prefix, default the host quarantine's), lanes (cmd_lane's lanes, default LANES) and
state (the cloud state file, default h.CLOUD_STATE).
A fake host, no git.

  py -3 tests/test_cloud_host.py [cloud file, default cloud.py]
"""
from __future__ import annotations

import contextlib, importlib.util, io, json, sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
CLOUD = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "cloud.py"
sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def host(tmp: Path, state: dict) -> SimpleNamespace:
    """A harness module as cloud.py reads it: no STACK (session_rules_check reads it only when called)."""
    return SimpleNamespace(WT=tmp, CLOUD_STATE="host-cloud.json", quarantine=SimpleNamespace(FIX_PREFIX="CLEAN-"),
                           load=lambda name, default: state.get(name, default))


def lane_out(c, cmd: str) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        c.cmd_lane(Namespace(cmd=cmd))
    return json.loads(out.getvalue())


spec = importlib.util.spec_from_file_location("fleet-train:cloud", CLOUD)
c = sys.modules["fleet-train:cloud"] = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(c)
    loaded = True
except ImportError as e:
    loaded = False
    print(e)
skill = sorted(n for n, m in sys.modules.items() if n != "fleet-train:cloud" and (f := getattr(m, "__file__", None))
               and Path(f).resolve().parent == CLOUD.resolve().parent)
check("loaded under another name, cloud.py imports no harness of its own", loaded and not skill
      and "harness" not in sys.modules, skill)
if loaded:
    state = {"host-cloud.json": {"fix_status": {"claimable": ["a", "b"], "claimed": []},
                                 "area_status": {"claimable": ["x"], "claimed": ["y"]}}}
    h = host(Path("/tmp/wt"), state)
    c.bind(h)
    check("bind: the host's harness, worktree and state file", c.h is h and c.CW == Path("/tmp/wt") / "harness-cloud"
          and c.STATE == "host-cloud.json", (c.CW, c.STATE))

    check("fix_prefix default: the host quarantine's", c.lane_owned("CLEAN-plan-9") and not c.lane_owned("FIXQ-1"))
    c.bind(h, c.Settings(fix_prefix="FIXQ-"))
    check("fix_prefix setting: the host's prefix, never the quarantine's",
          c.lane_owned("FIXQ-1") and not c.lane_owned("CLEAN-plan-9"))

    c.bind(h)
    check("lanes default: LANES (the fix lane)", lane_out(c, "fixes") == {"claimable_now": 2, "claimable": ["a", "b"],
                                                                          "claimed": []})
    area = SimpleNamespace(kind="area", state="areas")
    c.bind(h, c.Settings(lanes=(area,)))
    check("lanes setting: cmd_lane serves the host's lanes",
          lane_out(c, "areas") == {"claimable_now": 1, "claimable": ["x"], "claimed": ["y"]})

    state["mine.json"] = {"area_status": {"claimable": [], "claimed": ["z"]}}
    c.bind(h, c.Settings(state="mine.json", lanes=(area,)))
    check("state setting: the host's state file, never h.CLOUD_STATE",
          c.STATE == "mine.json" and lane_out(c, "areas") == {"claimable_now": 0, "claimable": [], "claimed": ["z"]})

    h.STACK = "rust"
    check("session_rules_check reads the bound host's stack when called", "--lang rust" in c.session_rules_check())

done()
