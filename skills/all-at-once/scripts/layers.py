"""The layers of an all-at-once run, from the spec deps only (SKILL.md "Layers"): each run row's layer, whether it
starts as a root (on the contracts head) or stacked (on its predecessors' tips), the rows it stacks on and the move
rows it names but never waits on. The rule is stack.table_layers; this file only reads FUNCTIONS.md
and prints. Never hand-edit its output: rerun it.

  py -3 layers.py <spec/FUNCTIONS.md> [--rows R1,R2,...] [--met R3,...] [--last R4,...]
  --rows   the run's rows (default: every planned row); --met: rows a merge-only pass finishes (already met);
  --last   move rows (they run last, stacked on every owner of what they move)
Prints one JSON object: {"rows": {row: {"layer", "start", "stack_on", "met", "last"}}, "counts": [rows per layer]}.
Exit 2 on a spec deps loop (named) or an unreadable table.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the one bootstrap: skills' shared code
import fntable  # noqa: E402  the one FUNCTIONS reader
import stack  # noqa: E402  the one dep-state owner: table_layers


def ids(text: str) -> list[str]:
    """tags: ids, comma list, argument, rows, split, strip, cli, all at once"""
    return [i.strip() for i in text.split(",") if i.strip()]


def plan(text: str, run: list[str] | None, met: list[str], last: list[str]) -> dict:
    """The layers object for a FUNCTIONS text; `run` None takes every planned row.

    tags: layers, plan, functions table, run rows, root, stacked, stack on, move rows, met rows, json, all at once
    """
    lay = stack.table_layers(fntable.read(text).require().rows, run, met, last)
    out = {r: {"layer": x.n, "start": "stack" if x.preds.stacked else "root", "stack_on": list(x.preds.rows),
               "met": list(x.preds.met), "last": list(x.preds.last)} for r, x in sorted(lay.items())}
    counts = [0] * (max((x.n for x in lay.values()), default=-1) + 1)
    for x in lay.values():
        counts[x.n] += 1
    return {"rows": out, "counts": counts}


def main(argv: list[str] | None = None) -> int:
    """The command line: print the layers object, or exit 2 naming a deps loop or an unreadable table.

    tags: main, cli, command line, layers, json, deps loop, exit code, functions table, all at once
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("functions")
    ap.add_argument("--rows", type=ids)
    ap.add_argument("--met", type=ids, default=[])
    ap.add_argument("--last", type=ids, default=[])
    a = ap.parse_args(argv)
    try:
        print(json.dumps(plan(Path(a.functions).read_text(encoding="utf-8"), a.rows, a.met, a.last), indent=1))
    except (ValueError, fntable.FnTableError) as e:  # LayerLoop is a ValueError
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
