"""The duplicate-capability reviewer's one owner (PB15, RV1): template, renderer, cloud kit writer, verdict parser.
A project adds kinds and doubles as data, never a prompt of its own."""
from __future__ import annotations

import json, re
from dataclasses import dataclass, replace
from pathlib import Path

ADDED = "{added}"  # the slot for the added functions
TURNS = 60  # the default --max-turns
KIT_PROMPT = "review_prompt.md"  # the cloud kit's generated file


@dataclass(frozen=True)
class Kind:
    """A kind of change judged: `text` is `<name>: <rule>`; file, fn, existing: its answer fields (empty: fn's);
    `cost` adds to the turn estimate.

    tags: kind, change kind, review, duplicate, rule, answer fields, cost, dataclass, reviewer, capability, template
    """
    text: str
    file: str = ""
    fn: str = ""
    existing: str = ""
    cost: str = ""

    @property
    def name(self) -> str:
        """tags: name, kind, parse, split, label, property, review, rule, text, prefix"""
        return self.text.split(":", 1)[0]


@dataclass(frozen=True)
class ReviewSpec:
    """What a reviewer is told. `owners` reads on into `spec/ARCHITECTURE.md`; items come inline (ADDED) or
    `numbered`, a `checked` list asked back; `doubles` hold id, capability, owner, second, packet.

    tags: review, spec, reviewer, duplicate capability, prompt, owners, kinds, doubles, turns, dataclass, template
    """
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
        """A stack profile's reviewer.

        tags: profile, stack, reviewer, spec, factory, language, owners, source dirs, classmethod, build, config
        """
        return cls(profile["lang"], profile["owners"], tuple(profile["src_dirs"]), **kw)

    def for_kit(self) -> "ReviewSpec":
        """The cloud kit's reviewer: a session's branch, fn kind only.

        tags: cloud kit, review, spec, branch, derive, replace, function kind, reviewer, session, copy, variant
        """
        return replace(self, cwd="the branch about to be submitted", unit="branch", numbered=False, kinds=(), doubles=())


def fn_kind(spec: ReviewSpec) -> Kind:
    """tags: function, duplicate, kind, review, owner, search, grep, wrapper, spec, rule, capability, index"""
    grep = " ".join(d.rstrip("/") + "/" for d in spec.src_dirs)
    return Kind(f"""fn: a product function the {spec.unit} adds. A duplicate when the codebase ALREADY has a function doing the
   same job (same input meaning, same output, possibly another name or wording): search spec/index/*.md and grep
   {grep}, and read both bodies before deciding. Owners to prefer: {spec.owners}
   spec/ARCHITECTURE.md. Thin wrappers that call the owner are fine.""",
                "path of the new copy", "function name", "file:line of the owner")


def listed(phrases) -> str:
    """The distinct non-empty `phrases` as 'a, b, or c'.

    tags: list, join, phrases, distinct, comma, or, format, text, dedupe, prose, helper, string
    """
    out = list(dict.fromkeys(p for p in phrases if p))
    return out[0] if len(out) < 2 else ", ".join(out[:-1]) + ("," if len(out) > 2 else "") + " or " + out[-1]


def render_review_template(spec: ReviewSpec) -> str:
    """The one body every reviewer is sent.

    tags: render, template, prompt, review, duplicate, reviewer, kinds, doubles, json answer, rule zero, build, text
    """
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
    """The inline prompt for `added` lines; "" when none.

    tags: prompt, review, added functions, inline, render, replace, slot, reviewer, text, duplicate, empty
    """
    return render_review_template(spec).replace(ADDED, "\n".join(added)) if added else ""


KIT_HEAD = (f"<!-- Generated by `harness.py cloud-kit` (fleet-train dup_review.py): do not edit. Replace {ADDED} with the "
            "output of tools/cloud/added_fns.sh. In a cloud session the cwd is your branch, not the gate tree. -->\n")


def cloud_review_prompt(spec: ReviewSpec) -> str:
    """The cloud kit's review_prompt.md.

    tags: cloud, prompt, review, kit, template, generated, header, render, session, reviewer, file text
    """
    return KIT_HEAD + render_review_template(spec.for_kit()) + "\n"


def write_cloud_kit(out: Path, spec: ReviewSpec) -> list:
    """Write the cloud kit's generated files into `out`; their paths.

    tags: write, cloud kit, files, prompt, review, output dir, generate, path, create, utf-8, kit
    """
    out.mkdir(parents=True, exist_ok=True)
    (f := out / KIT_PROMPT).write_text(cloud_review_prompt(spec), encoding="utf-8", newline="\n")
    return [f]


def review_verdict(answer: str) -> dict:
    """The answer's first JSON object holding "duplicates", past braces of quoted code.

    tags: verdict, parse, json, review, answer, duplicates, decoder, extract, reviewer, find object, error
    """
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", answer):
        try:
            obj, _ = decoder.raw_decode(answer, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "duplicates" in obj:
            return obj
    raise ValueError("no JSON verdict in the reviewer's answer: " + answer[-200:])
