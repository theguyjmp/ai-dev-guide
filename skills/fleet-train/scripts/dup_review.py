"""The duplicate-capability reviewer's text, the one owner (PB15, RV1): its template, renderer, cloud kit writer and verdict
parser. The train (harness.py batch_review, self-review), the cloud kit (`harness.py cloud-kit`) and a project's own
reviewer (a harness that loads this skill) render through render_review_template; a project adds kinds and known
doubles as data, never a prompt of its own. Standard library only, nothing done at import.
"""
from __future__ import annotations

import json, re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

ADDED = "{added}"  # the inline prompt's slot for the added functions (review_prompt, the cloud kit's reader)
TURNS = 60  # the reviewer's --max-turns unless the project states its own
KIT_PROMPT = "review_prompt.md"  # the cloud kit's generated file


@dataclass(frozen=True)
class Kind:
    """One kind of change the reviewer judges. `text` is `<name>: <rule>`; file, fn and existing say what the answer's
    fields hold for this kind (empty: the fn kind's meaning); `cost` adds to the turn estimate (`3 per planned row`)."""
    text: str
    file: str = ""
    fn: str = ""
    existing: str = ""
    cost: str = ""

    @property
    def name(self) -> str:
        return self.text.split(":", 1)[0]


class Double(Protocol):
    """A capability owned twice that the code audits found (a project's own record type, read by these fields)."""
    id: str
    capability: str
    owner: str
    second: str
    packet: str


@dataclass(frozen=True)
class ReviewSpec:
    """What one reviewer is told: the stack (lang, owners: a phrase that reads on into `spec/ARCHITECTURE.md`, the
    source dirs it greps), where it runs (cwd, unit), and how the items arrive: inline under the prompt (ADDED) or
    `numbered` in the user message with a `checked` list asked back. `kinds` and `doubles` are the project's own."""
    lang: str
    owners: str
    src_dirs: tuple
    cwd: str = "the merged train tree"
    unit: str = "batch about to land"
    project: str = ""
    numbered: bool = False
    kinds: tuple = ()
    doubles: tuple = ()
    turns: int = TURNS

    @classmethod
    def from_profile(cls, profile: dict, **kw) -> "ReviewSpec":
        """A stack profile's reviewer (fleet-train STACKS, harness.toml [profile])."""
        return cls(profile["lang"], profile["owners"], tuple(profile["src_dirs"]), **kw)

    def for_kit(self) -> "ReviewSpec":
        """The cloud kit's reviewer: a session's own branch, its added functions inline (added_fns.sh), fn kind only."""
        return replace(self, cwd="the branch about to be submitted", unit="branch", numbered=False, kinds=(), doubles=())


def fn_kind(spec: ReviewSpec) -> Kind:
    grep = " ".join(d.rstrip("/") + "/" for d in spec.src_dirs)
    return Kind(f"""fn: a product function the {spec.unit} adds. A duplicate when the codebase ALREADY has a function doing the
   same job (same input meaning, same output, possibly another name or wording): search spec/index/*.md and grep
   {grep}, and read both bodies before deciding. Owners to prefer: {spec.owners}
   spec/ARCHITECTURE.md. Thin wrappers that call the owner are fine.""",
                "path of the new copy", "function name", "file:line of the owner")


def listed(phrases) -> str:
    """'a', 'a or b', 'a, b, or c' of the distinct non-empty `phrases`, in order."""
    out = list(dict.fromkeys(p for p in phrases if p))
    return out[0] if len(out) < 2 else ", ".join(out[:-1]) + ("," if len(out) > 2 else "") + " or " + out[-1]


def render_review_template(spec: ReviewSpec) -> str:
    """The reviewer's text for `spec`: the one body every reviewer is sent (inline: with ADDED to fill)."""
    kinds = (fn_kind(spec), *spec.kinds)
    head = f"You are the duplicate-capability reviewer for the {spec.project + ' ' if spec.project else ''}rebuild " \
           f"({spec.lang}). Your cwd is {spec.cwd}."
    items = (f"The user message lists what the {spec.unit} adds since its base, each item numbered [n]."
             if spec.numbered else f"These functions were ADDED by the {spec.unit} (file: signature):\n{ADDED}")
    judge = f"Judge every listed item; {len(kinds)} kinds of change:" if len(kinds) > 1 else "Judge each one:"
    doubles = ["Known doubles, from the code audits (the owner stays; the second side folds into it):",
               *(f"- {d.id}: {d.capability}. Owner: {d.owner}. Second side: {d.second}. Packet: {d.packet}."
                 for d in spec.doubles)] if spec.doubles else []
    costs = "".join(f", plus {k.cost}" for k in kinds if k.cost)
    fields = {"kind": "|".join(k.name for k in kinds), "file": f"<{listed(k.file for k in kinds)}>",
              "fn": f"<{listed(k.fn for k in kinds)}>", "existing": f"<{listed(k.existing for k in kinds)}>",
              "why": "<short>"}
    answer = '{"duplicates": [' + json.dumps(fields) + "]" + (
        ', "checked": [<the n of every listed item you judged>]' if spec.numbered else "") + "}"
    return "\n".join([
        head, items,
        "RULE ZERO: one owner per capability; never a second engine, store, authority or copy of anything. " + judge,
        *(f"{n}. {k.text}" for n, k in enumerate(kinds, 1)), *doubles,
        "Work in this one session, in the foreground: start no sub-agent, background task or background command, and wait",
        "on nothing: background work hits its time limit, and an answer that is not the JSON object is lost.",
        f"Report ONLY verified findings. You have {spec.turns} turns; a review normally needs under 40{costs}.",
        f"Final answer: ONLY a JSON object {answer}"])


def review_prompt(spec: ReviewSpec, added: list) -> str:
    """The inline prompt for `added` (`file: signature` lines); "" when nothing is added."""
    return render_review_template(spec).replace(ADDED, "\n".join(added)) if added else ""


KIT_HEAD = (f"<!-- Generated by `harness.py cloud-kit` (fleet-train dup_review.py): do not edit. Replace {ADDED} with the "
            "output of tools/cloud/added_fns.sh. In a cloud session the cwd is your branch, not the gate tree. -->\n")


def cloud_review_prompt(spec: ReviewSpec) -> str:
    """The cloud kit's review_prompt.md for a project's reviewer `spec`."""
    return KIT_HEAD + render_review_template(spec.for_kit()) + "\n"


def write_cloud_kit(out: Path, spec: ReviewSpec) -> list:
    """Write the cloud kit's generated files into `out` (the kit's one builder of them); their paths."""
    out.mkdir(parents=True, exist_ok=True)
    (f := out / KIT_PROMPT).write_text(cloud_review_prompt(spec), encoding="utf-8", newline="\n")
    return [f]


def review_verdict(answer: str) -> dict:
    """The first JSON object in the reviewer's answer holding "duplicates"; braces before it (quoted code) are skipped."""
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", answer):
        try:
            obj, _ = decoder.raw_decode(answer, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "duplicates" in obj:
            return obj
    raise ValueError("no JSON verdict in the reviewer's answer: " + answer[-200:])
