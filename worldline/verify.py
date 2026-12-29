"""VERIFY: a second, independent call that checks every claim against the sources."""
from __future__ import annotations

from dataclasses import dataclass, field

from .llm import structured_call
from .write import Draft, outlets_for, source_block

SYSTEM = """You are a fact-checker for a neutral news brief. You did not write the text you are checking.

The TEXT is a list of named parts. Split every part into individual factual claims (every name, number, place, action,
cause, and characterisation counts as a claim). For each claim, give its part and list the numbers of the source items
that explicitly state it. Cover every part; check a fact again each time it appears in a different part.
Be strict: an item supports a claim only if it says the same thing, not if it merely makes it plausible.
Paraphrase is fine; changed numbers, added causes, stronger wording, or merged details are not.
Every specific detail is its own claim: which agency, unit or body; how many; which city, place or date.
List only the items that state that exact detail. An item saying "Russian spies" does NOT support
"Russian military intelligence"; an item saying "dozens" does NOT support "40".
Items marked RELATED may be about a different event: they never support a claim that the main event did something.
A "why" part claims a consequence: it is supported only by items that state that consequence.
For a "question" part, list only facts it takes for granted; if it assumes none, give no claim for it.

Also list problems, each with its part: speculation, judgment or loaded words, attributing motives, graphic detail,
a "hook" that would mislead someone who reads nothing else or that the text does not live up to, or a
"question" that takes a side, assumes something unproven, or is in poor taste. A question is meant to invite opinions on
an open issue: that alone, or being general, is not a problem.
Repetition between parts, or a lack of detail, is NOT a problem here. Return an empty list when there are none.

Separately, thin_slides: list "what" if that part tells a reader of the hook nothing new, and "why" if that part only
retells the event. An effect on people or countries, a reaction by someone else, or a consequence that someone predicts
(reported as their claim) is a real "why". Usually this list is empty."""


def schema(parts: list[str]) -> dict:
    part = {"type": "string", "enum": parts}

    def rows(**props) -> dict:
        return {"type": "array", "items": {"type": "object", "properties": props, "required": list(props),
                                           "additionalProperties": False}}
    props = {"claims": rows(part=part, claim={"type": "string"},
                            supporting_items={"type": "array", "items": {"type": "integer"}}),
             "problems": rows(part=part, problem={"type": "string"}),
             "thin_slides": {"type": "array", "items": {"type": "string", "enum": ["what", "why"]}}}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


@dataclass
class Report:
    claims: list[dict]
    flags: list[tuple[str, str]] = field(default_factory=list)   # (part, what is wrong)

    @property
    def ok(self) -> bool:
        return not self.flags


def verify(draft: Draft, items, model: str, own: int | None = None, credit: str = "") -> Report:
    parts = draft.parts()
    user = (f"Source items:\n\n{source_block(items, own)}\n\nTEXT:\n" +
            "\n".join(f"{name}: {text}" for name, text in parts.items()))
    if credit:
        user += f"\n\nThe TEXT credits {credit} as its source. That is correct: do not list the credit itself as a claim or a problem."
    need = 1 if credit else 2
    data = structured_call(model, SYSTEM, user, schema(list(parts)))
    flags, claims = [], []
    for c in data["claims"]:
        outlets = outlets_for(c["supporting_items"], items)
        claims.append({**c, "outlets": outlets})
        # The outlet rule is computed here, not trusted from the model.
        if len(outlets) < need:
            flags.append((c["part"], f"\"{c['claim']}\" is supported by {len(outlets)} outlet(s) ({', '.join(outlets) or 'none'})"))
    for name in parts:
        if name != "question" and not any(c["part"] == name for c in claims):
            flags.append((name, "was not fact-checked"))
    flags += [(p["part"], p["problem"]) for p in data["problems"]]
    # Too thin for a slide: this can only turn a carousel into a single image, never reject a story.
    flags += [(p, "adds nothing new; find a real one in the facts or leave the slides empty")
              for p in dict.fromkeys(data["thin_slides"]) if p in parts]
    return Report(claims, flags)
