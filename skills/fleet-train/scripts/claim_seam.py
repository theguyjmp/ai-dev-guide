"""harness.toml [seams] claim_check: a project command `claim` asks inside its held state lock (SKILL.md); it
records the row it admits and must not take that lock. ClaimAsk JSON in, ClaimAnswer out; anything else admits none."""
from __future__ import annotations

import json, os, shlex, subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

VERSION = 1
LANE = "desk"


class SeamError(SystemExit):
    """tags: seam, error, exception, claim check, contract, exit, failure, refusal, harness, project command"""
    pass


@dataclass(frozen=True)
class ClaimAsk:
    """tags: claim, ask, request, lane, slot, rows, seam, dataclass, json, input, contract"""
    lane: str
    slot: str
    rows: tuple[str, ...]


@dataclass(frozen=True)
class Refusal:
    """tags: refusal, refused, row, reason, claim check, seam, dataclass, why, answer, contract"""
    row: str
    why: str


@dataclass(frozen=True)
class ClaimAnswer:
    """tags: claim, answer, response, admitted row, refused, seam, dataclass, json, output, contract, version"""
    row: str | None
    refused: tuple[Refusal, ...]

    @classmethod
    def parse(cls, text: str, ask: ClaimAsk) -> ClaimAnswer:
        """tags: parse, validate, json, answer, claim check, contract, version, row, refused, seam, error, response"""
        try:
            d = json.loads(text)
            ans = cls(d["row"], tuple(Refusal(str(r["row"]), str(r["why"])) for r in d["refused"]))
        except (ValueError, KeyError, TypeError) as e:
            raise SeamError(f"claim check: answer out of contract ({e!r}): {text[-300:]}") from None
        if d.get("version") != VERSION or (ans.row is not None and ans.row not in ask.rows):
            raise SeamError(f"claim check: answer out of contract (version {VERSION}, row one of the asked): {text[-300:]}")
        return ans


class ClaimCheck(Protocol):
    """tags: claim check, protocol, callable, ask, answer, seam, interface, type, contract, hook"""
    def __call__(self, ask: ClaimAsk) -> ClaimAnswer: ...


def command_check(cmd: str, home: Path) -> ClaimCheck:
    """tags: command, claim check, subprocess, run, json, stdin, timeout, seam, shell, wrapper, project command, lock holder"""
    def ask_command(ask: ClaimAsk) -> ClaimAnswer:
        try:
            r = subprocess.run(shlex.split(cmd), cwd=str(home), capture_output=True, text=True, encoding="utf-8",
                               errors="replace", input=json.dumps({"version": VERSION, **asdict(ask)}), timeout=90,
                               env={**os.environ, "HARNESS_LOCK_HOLDER": str(os.getpid())})
        except (OSError, subprocess.TimeoutExpired) as e:
            raise SeamError(f"claim check `{cmd}` did not run: {e}") from None
        if r.returncode:
            raise SeamError(f"claim check `{cmd}` exited {r.returncode}: {(r.stdout + r.stderr)[-500:]}")
        return ClaimAnswer.parse(r.stdout, ask)
    return ask_command


def load(cfg: dict, home: Path) -> ClaimCheck | None:
    """tags: load, config, seam, claim check, toml, harness, command, validate, optional, setting, read"""
    cmd = (cfg.get("seams") or {}).get("claim_check")
    if cmd is not None and not (isinstance(cmd, str) and cmd.strip()):
        raise SeamError(f"harness.toml [seams] claim_check must be a command line, got {cmd!r}")
    return command_check(cmd, home) if cmd else None
