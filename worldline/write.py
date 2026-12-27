"""WRITE: turn one story's headlines and summaries into the day's sentence."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import CATEGORIES
from .llm import structured_call
from .pick import Story
from .typography import smarten

MAX_PER_OUTLET = 3
MAX_CHARS = 210  # what reliably fits 7 lines at the 64px minimum in Instrument Serif
JUDGMENT_WORDS = {
    "shocking", "historic", "unprecedented", "stunning", "devastating", "horrific", "tragic",
    "brutal", "dramatic", "massive", "huge", "incredible", "landmark", "controversial", "explosive",
    "slammed", "blasted", "chaos", "outrage", "outrageous", "bombshell", "terrifying", "heartbreaking",
}

SYSTEM = """You are the editor of WORLDLINE, a daily one-sentence world news brief.
Voice: calm, precise, neutral, like a wire-service editor with good taste. No opinions, no clickbait, no emoji.

You receive numbered source items (outlet, headline, summary) about one news event. Use ONLY facts in them.

Write the sentence:
- Exactly one sentence, 18 to 30 words and at most 210 characters, present tense, active voice, ending with a full stop.
- Cover who, what, where, and why it matters.
- Every fact (every name, number, place, claim) must appear in items from at least 2 DIFFERENT outlets. If a detail appears in only one outlet, leave it out. Prefer the version of a figure that 2+ outlets agree on; if they disagree, use no figure.
- Do not add background from your own knowledge, even if it is well known (e.g. that a city is a capital, or who is fighting whom), unless items from 2+ outlets state it.
- Never mention the news outlets, the source items, or this brief itself, in the sentence or in caption_context.
- No speculation, no judgment or loaded words (e.g. "shocking", "historic", "brutal", "landmark").
- Politics and conflict: describe actions, not motives. Attribute contested claims ("Ukraine says…").
- Sensitive stories (deaths, disasters, attacks, crimes): factual, restrained wording, no graphic detail; set sensitive=true.

Other fields:
- highlight: 2 to 4 consecutive words copied EXACTLY from the sentence that carry the news.
- category: one of World, Politics, Conflict, Economy, Climate, Science, Tech, Health, Culture, Sport.
- alt_text: a plain description of the image for screen readers, e.g. 'Newsprint-style card reading: "<sentence>"'.
- caption_context: 2 to 3 short sentences of background, same sourcing rule (2+ outlets per fact), same voice.
- hashtags: 3 to 5 plain, neutral hashtags without the # sign (e.g. Ukraine, Russia, WorldNews). No slogans.
- sources: the item numbers you actually relied on (they must span at least 2 outlets)."""

SCHEMA = {
    "type": "object",
    "properties": {
        "sentence": {"type": "string"},
        "highlight": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "sensitive": {"type": "boolean"},
        "alt_text": {"type": "string"},
        "caption_context": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["sentence", "highlight", "category", "sensitive", "alt_text",
                 "caption_context", "hashtags", "sources"],
    "additionalProperties": False,
}


@dataclass
class Draft:
    sentence: str
    highlight: str
    category: str
    sensitive: bool
    alt_text: str
    caption_context: str
    hashtags: list[str]
    source_ids: list[int]
    problems: list[str] = field(default_factory=list)


def numbered_items(story: Story) -> list:
    """The items shown to the model, capped per outlet, newest first. Index 0 is item [1]."""
    per: dict[str, int] = {}
    out = []
    for it in sorted(story.items, key=lambda i: i.published, reverse=True):
        if per.get(it.outlet, 0) >= MAX_PER_OUTLET:
            continue
        per[it.outlet] = per.get(it.outlet, 0) + 1
        out.append(it)
    return out


def source_block(items) -> str:
    lines = []
    for n, it in enumerate(items, 1):
        lines.append(f"[{n}] Outlet: {it.outlet}\n    Headline: {it.title}\n    Summary: {it.summary or '(none)'}")
    return "\n".join(lines)


def outlets_for(ids: list[int], items) -> list[str]:
    return sorted({items[i - 1].outlet for i in ids if 1 <= i <= len(items)})


# ---------------------------------------------------------------- local checks

def words(sentence: str) -> list[str]:
    return [w for w in re.split(r"\s+", sentence.strip()) if re.search(r"\w", w)]


def highlight_ok(sentence: str, highlight: str) -> bool:
    n = len(highlight.split())
    if not 2 <= n <= 4:
        return False
    return re.search(r"(?<!\w)" + re.escape(highlight) + r"(?!\w)", sentence) is not None


_ABBR = re.compile(r"\b(?:U\.S|U\.K|U\.N|E\.U|Mr|Mrs|Ms|Dr|St|Gen|Lt|Col|Sgt|No)\.$")


def single_sentence(sentence: str) -> bool:
    s = sentence.strip()
    if not s.endswith("."):
        return False
    for m in re.finditer(r"[.!?][\u2019\u201d\"']?\s+(?=\S)", s):
        if not _ABBR.search(s[: m.start() + 1]):
            return False
    return "?" not in s and "!" not in s


def split_sentences(text: str) -> list[str]:
    out, start = [], 0
    for m in _SENT_END.finditer(text):
        if not _ABBR.search(text[start: m.start() + 1]):
            out.append(text[start: m.end()].strip())
            start = m.end()
    return [s for s in out + [text[start:].strip()] if s]


def _term_in(term: str, text: str) -> bool:
    t = term.lower().replace("\u2019s", "").replace("'s", "")
    stem = t[: max(4, len(t) - 3)] if len(t) >= 6 else t
    return re.search(r"(?<![a-z])" + re.escape(stem), text.lower()) is not None


_TOKEN = re.compile(r"[A-Za-zÀ-ÿ][\w\u2019'\-]*|\d[\d,.]*\d|\d")
_SENT_END = re.compile(r"[.!?][\u2019\u201d\"']?\s+")
# Same place, different spellings: a term matches if any of its forms is in the source.
# Whole words and case-sensitive, so that "used" never counts as "US".
_UK = re.compile(r"\b(?:UK|U\.K|Britain|British)\b")
_US = re.compile(r"\b(?:US|USA|U\.S|America|Americans?)\b")
_EU = re.compile(r"\b(?:EU|E\.U|Europe|European)\b")
_ALIASES = {"uk": _UK, "britain": _UK, "british": _UK,
            "us": _US, "usa": _US, "america": _US, "american": _US, "americans": _US, "eu": _EU}
_LONG_FORMS = [(re.compile(r"\bUnited Kingdom\b"), "UK"), (re.compile(r"\bUnited States\b"), "US"),
               (re.compile(r"\bEuropean Union\b"), "EU")]


def _normalise(text: str) -> str:
    for pat, short in _LONG_FORMS:
        text = pat.sub(short, text)
    return text


def fact_terms(text: str, proper_nouns: set[str] | None = None) -> list[str]:
    """Names and numbers in a text: the things most likely to be invented.

    A capitalised word that opens a sentence is only a name if the sources use it as one
    (capitalised mid-sentence); otherwise it's an ordinary word like "Train" or "Reports".
    """
    from .pick import STOP
    text = _normalise(text)
    starts = {0} | {m.end() for m in _SENT_END.finditer(text)}
    terms = []
    for m in _TOKEN.finditer(text):
        tok = m.group()
        if tok[0].isdigit():
            terms.append(tok.replace(",", ""))
        elif tok[0].isupper():
            if m.start() in starts:
                if tok.lower() in STOP or proper_nouns is None or tok.lower() not in proper_nouns:
                    continue
            # Hyphenated compounds ("Russian-occupied", "Franco-German"): check each capitalised part.
            terms.extend(p for p in tok.split("-") if p and p[0].isupper())
    return terms


def _source_proper_nouns(bodies) -> set[str]:
    """Lower-cased words the sources capitalise mid-sentence."""
    found = set()
    for body in bodies:
        starts = {0} | {m.end() for m in _SENT_END.finditer(body)}
        for m in _TOKEN.finditer(body):
            if m.group()[0].isupper() and m.start() not in starts:
                found.add(m.group().lower())
    return found


def unsupported_terms(text: str, items) -> list[str]:
    """Terms not found in items from at least 2 different outlets."""
    by_outlet: dict[str, str] = {}
    for it in items:
        body = _normalise(it.title + ". " + it.summary).replace(",", "")
        by_outlet[it.outlet] = by_outlet.get(it.outlet, "") + " " + body
    proper = _source_proper_nouns(by_outlet.values())
    bad = []
    for term in fact_terms(text, proper):
        name = re.sub(r"[\u2019']s?$", "", term.lower())
        alias = _ALIASES.get(name)
        hits = sum(1 for body in by_outlet.values() if (alias.search(body) if alias else _term_in(term, body)))
        if hits < 2:
            bad.append(term)
    return sorted(set(bad))


def check(d: Draft, items) -> list[str]:
    p = []
    n = len(words(d.sentence))
    if not 18 <= n <= 30:
        p.append(f"sentence has {n} words; it must have 18-30")
    if len(d.sentence) > MAX_CHARS:
        p.append(f"sentence has {len(d.sentence)} characters; it must have at most {MAX_CHARS} (use shorter words)")
    if not single_sentence(d.sentence):
        p.append("sentence must be exactly one sentence ending in a full stop")
    if not highlight_ok(d.sentence, d.highlight):
        p.append(f"highlight '{d.highlight}' must be 2-4 words copied exactly from the sentence")
    if d.category not in CATEGORIES:
        p.append(f"category '{d.category}' is not allowed")
    loaded = sorted({w.strip(".,;:").lower() for w in d.sentence.split()} & JUDGMENT_WORDS)
    if loaded:
        p.append(f"remove judgment words: {', '.join(loaded)}")
    if len(outlets_for(d.source_ids, items)) < 2:
        p.append("sources must span at least 2 different outlets")
    for label, text in (("sentence", d.sentence), ("caption_context", d.caption_context)):
        bad = unsupported_terms(text, items)
        if bad:
            p.append(f"{label}: these names/numbers are not in 2+ outlets: {', '.join(bad)}")
    return p


# ---------------------------------------------------------------- the call

def write(story: Story, model: str, *,
          feedback: list[str] | None = None, previous: Draft | None = None) -> tuple[Draft, list]:
    items = numbered_items(story)
    user = "Source items:\n\n" + source_block(items)
    if feedback and previous:
        user += ("\n\nYour previous draft was rejected.\nPrevious sentence: " + previous.sentence +
                 "\nPrevious context: " + previous.caption_context +
                 "\nProblems:\n- " + "\n- ".join(feedback) +
                 "\n\nWrite a corrected version that fixes every problem. Drop any detail you cannot source to 2+ outlets.")
    data = structured_call(model, SYSTEM, user, SCHEMA)
    d = Draft(
        sentence=smarten(data["sentence"]),
        highlight=smarten(data["highlight"]),
        category=data["category"],
        sensitive=bool(data["sensitive"]),
        alt_text=data["alt_text"].strip(),
        caption_context=smarten(data["caption_context"]),
        hashtags=[h.strip().lstrip("#").replace(" ", "") for h in data["hashtags"] if h.strip()][:5],
        source_ids=[int(i) for i in data["sources"]],
    )
    d.problems = check(d, items)
    return d, items
