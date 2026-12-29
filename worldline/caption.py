"""CAPTION: the Instagram caption text."""
from __future__ import annotations

import re

MAX_CHARS = 2200
MAX_HASHTAGS = 3
DISCLOSURE = "Written by AI from the reporting above."
CORRECTIONS = "Spot an error? Tell us in the comments."


def clean_hashtag(tag: str) -> str:
    tag = re.sub(r"[^\w]", "", tag.lstrip("#"), flags=re.UNICODE)
    return f"#{tag}" if tag else ""


LAUNCH_SENTENCE = ("Every morning, WORLDLINE reads the world\u2019s leading news outlets and distils the "
                   "day\u2019s biggest story into one sentence.")


def build_launch(outlets: list[str]) -> str:
    """Caption for the launch post (No. 000). Same voice, no story."""
    return "\n".join([
        "The world, in one sentence.",
        "",
        "Every morning, one post: the day\u2019s most significant world story, in a single sentence. "
        "No opinions, no clickbait. If no story is solid enough, we skip the day.",
        "",
        "Sources: " + " · ".join(outlets),
        CORRECTIONS,
        "",
        "#WorldNews #News #DailyNews",
    ])


def sources_line(outlets: list[str]) -> str:
    return ("Source: " if len(outlets) == 1 else "Sources: ") + " · ".join(outlets)


def build(sentence: str, context: str, outlets: list[str], hashtags: list[str], question: str = "") -> str:
    tags: list[str] = []
    for h in hashtags:
        t = clean_hashtag(h)
        if t and t.lower() not in {x.lower() for x in tags}:
            tags.append(t)
    tags = tags[:MAX_HASHTAGS]
    parts = [
        sentence.replace("\u00a0", " "),
        "",
        context.strip(),
        "",
        *([question, ""] if question else []),
        sources_line(outlets),
        f"{DISCLOSURE} {CORRECTIONS}",
    ]
    if tags:
        parts += ["", " ".join(tags)]
    text = "\n".join(parts)
    if len(text) > MAX_CHARS and context.strip():
        # Context is the only flexible part: trim it at a sentence boundary.
        overflow = len(text) - MAX_CHARS
        ctx = context.strip()[: max(0, len(context.strip()) - overflow - 1)]
        ctx = ctx[: ctx.rfind(".") + 1] if "." in ctx else ""
        return build(sentence, ctx, outlets, hashtags, question)
    return text
