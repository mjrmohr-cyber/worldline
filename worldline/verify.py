"""VERIFY: a second, independent call that checks every claim against the sources."""
from __future__ import annotations

from dataclasses import dataclass, field

from .llm import structured_call
from .write import Draft, outlets_for, source_block

SYSTEM = """You are a fact-checker for a neutral news brief. You did not write the text you are checking.

Split the SENTENCE and the CONTEXT into individual factual claims (every name, number, place, action, cause, and
characterisation counts as a claim). For each claim, list the numbers of the source items that explicitly state it.
Be strict: an item supports a claim only if it says the same thing, not if it merely makes it plausible.
Paraphrase is fine; changed numbers, added causes, stronger wording, or merged details are not.
Every specific detail is its own claim: which agency, unit or body; how many; which city, place or date.
List only the items that state that exact detail. An item saying "Russian spies" does NOT support
"Russian military intelligence"; an item saying "dozens" does NOT support "40".

Also list any neutrality problems: speculation, judgment or loaded words, attributing motives, or graphic detail.
Return an empty list when there are none."""

SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "part": {"type": "string", "enum": ["sentence", "context"]},
                    "claim": {"type": "string"},
                    "supporting_items": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["part", "claim", "supporting_items"],
                "additionalProperties": False,
            },
        },
        "neutrality_problems": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["claims", "neutrality_problems"],
    "additionalProperties": False,
}


@dataclass
class Report:
    claims: list[dict]
    flags: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.flags


def verify(draft: Draft, items, model: str) -> Report:
    user = (f"Source items:\n\n{source_block(items)}\n\n"
            f"SENTENCE: {draft.sentence}\n\nCONTEXT: {draft.caption_context}")
    data = structured_call(model, SYSTEM, user, SCHEMA)
    flags = []
    claims = []
    for c in data["claims"]:
        outlets = outlets_for(c["supporting_items"], items)
        c["outlets"] = outlets
        claims.append(c)
        # The 2-outlet rule is computed here, not trusted from the model.
        if len(outlets) < 2:
            flags.append(f"{c['part']}: \"{c['claim']}\" is supported by {len(outlets)} outlet(s) ({', '.join(outlets) or 'none'})")
    for p in data["neutrality_problems"]:
        flags.append(f"neutrality: {p}")
    return Report(claims, flags)
