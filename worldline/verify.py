"""VERIFY: a second, independent call that checks every claim against the sources."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .llm import structured_call
from .write import Draft, check, outlets_for, source_block, split_sentences, unsupported_terms

SYSTEM = """You are a fact-checker for a neutral news brief. You did not write the text you are checking.

Split the SENTENCE and the CONTEXT into individual factual claims (every name, number, place, action, cause, and
characterisation counts as a claim). For each claim, list the numbers of the source items that explicitly state it.
Be strict: an item supports a claim only if it says the same thing, not if it merely makes it plausible.
Paraphrase is fine; changed numbers, added causes, stronger wording, or merged details are not.
Every specific detail is its own claim: which agency, unit or body; how many; which city, place or date.
List only the items that state that exact detail. An item saying "Russian spies" does NOT support
"Russian military intelligence"; an item saying "dozens" does NOT support "40".

The CONTEXT sentences are numbered. For each claim give context_sentence: the number of the context sentence it
comes from, or 0 for a claim from the SENTENCE. The numbers are labels, not part of the text.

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
                    "context_sentence": {"type": "integer"},
                    "claim": {"type": "string"},
                    "supporting_items": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["part", "context_sentence", "claim", "supporting_items"],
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
    bad_context: set[int] | None = field(default_factory=set)  # context sentences to blame; None = not only context

    @property
    def ok(self) -> bool:
        return not self.flags


def verify(draft: Draft, items, model: str) -> Report:
    context = "\n".join(f"({n}) {s}" for n, s in enumerate(split_sentences(draft.caption_context), 1))
    user = (f"Source items:\n\n{source_block(items)}\n\n"
            f"SENTENCE: {draft.sentence}\n\nCONTEXT:\n{context}")
    data = structured_call(model, SYSTEM, user, SCHEMA)
    flags = []
    claims = []
    bad: set[int] | None = set()
    for c in data["claims"]:
        outlets = outlets_for(c["supporting_items"], items)
        c["outlets"] = outlets
        claims.append(c)
        # The 2-outlet rule is computed here, not trusted from the model.
        if len(outlets) < 2:
            flags.append(f"{c['part']}: \"{c['claim']}\" is supported by {len(outlets)} outlet(s) ({', '.join(outlets) or 'none'})")
            if c["part"] != "context":
                bad = None
            elif bad is not None:
                bad.add(c["context_sentence"])
    for p in data["neutrality_problems"]:
        flags.append(f"neutrality: {p}")
        bad = None
    return Report(claims, flags, bad)


def without_bad_context(draft: Draft, report: Report | None, items) -> Draft | None:
    """The draft minus the context sentences that failed, if they are the only problem; else None.

    Only ever removes text. The caller must fact-check the result again from scratch.
    """
    lines = split_sentences(draft.caption_context)
    if draft.problems:
        if not all(p.startswith("caption_context:") for p in draft.problems):
            return None
        bad = {n for n, s in enumerate(lines, 1) if unsupported_terms(s, items)}
    else:
        bad = report.bad_context if report else None
    if not bad or not bad <= set(range(1, len(lines) + 1)) or len(bad) == len(lines):
        return None
    trimmed = replace(draft, caption_context=" ".join(s for n, s in enumerate(lines, 1) if n not in bad), problems=[])
    trimmed.problems = check(trimmed, items)
    return trimmed
