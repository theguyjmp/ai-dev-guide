"""install_gate.py: an install that changes the lock format waits until no old code can meet the new one.

Every lock holds drivelock's JSON record since PB9a-w. A reader from before PB9a-r misreads it (land's breaks a live
holder's lock at 60 s, fleet-train's and the harness's go by age only), and PB9a-w's reader reads old text as no
record. So while the installed drivelock may still write old text (it lacks drivelock.LOCK_FORMAT), the install
refuses while drivelock.install_blocks lists anything: a skill or harness script started before the install stamp (the
installed drivelock.py's mtime: the skills folder is cloned fresh on each install), or an old-format lock under a lock
directory (fleet-train's state/, the harness's state/, the project's .overhaul/). Cloud sessions share no lock file
with a host.

check_skills.py runs it from the new clone before it swaps any skill in:

  py -3 -I install_gate.py <installed skills dir>     exit 0: install; NOT_NOW (3): refused, one line per block

The host's own directories come from its environment: VH_HOME (harness scripts and state/), VH_STATE, VH_REPO
(.overhaul/) and HARNESS_HOME (fleet-train's state/ when it is not the installed one).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script's folder off the path
import drivelock  # noqa: E402

@dataclass(frozen=True)
class Host:
    """What one host runs: the installed skills, the harness home (None: no harness here) and its lock directories."""
    skills: Path
    harness: Path | None
    lock_dirs: tuple[Path, ...]


def host(skills: Path, env: dict[str, str]) -> Host:
    """The Host of the installed skills folder `skills`, its harness and project read from `env`."""
    harness = Path(env["VH_HOME"]) if env.get("VH_HOME") else None
    dirs = [Path(env.get("HARNESS_HOME") or skills / "fleet-train" / "scripts") / "state"]
    dirs += [Path(env["VH_STATE"])] if env.get("VH_STATE") else [harness / "state"] if harness else []
    dirs += [Path(env["VH_REPO"]) / ".overhaul"] if env.get("VH_REPO") else []
    return Host(Path(skills), harness, tuple(dirs))


def script_names(roots: list[Path]) -> set[str]:
    """The file name of every Python script under `roots` (tests and git internals left out): what procs looks for."""
    return {p.name for r in roots if r.is_dir() for p in r.rglob("*.py") if not {"tests", ".git"} & set(p.parts)}


def blocks(h: Host) -> list[drivelock.InstallBlock]:
    """Why the install waits on host `h`; empty when it may go ahead (no old writer installed, or nothing listed)."""
    installed = h.skills / "overhaul-build" / "scripts" / "drivelock.py"
    try:
        text, stamp = installed.read_text(encoding="utf-8"), installed.stat().st_mtime
    except FileNotFoundError:
        return []  # a first install: no old code here
    if f"LOCK_FORMAT = {drivelock.LOCK_FORMAT!r}" in text.replace('"', "'"):
        return []
    roots = [h.skills] + ([h.harness] if h.harness else [])
    return drivelock.install_blocks(sorted(script_names(roots)), stamp, h.lock_dirs)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: install_gate.py <installed skills dir>", file=sys.stderr)
        return 2
    found = blocks(host(Path(argv[0]), dict(os.environ)))
    for b in found:
        print(f"install waits: {b.kind.value}: {b.what}")
    return drivelock.NOT_NOW if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
