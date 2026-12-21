"""CAPTION: the Instagram caption text."""
from __future__ import annotations

import re

MAX_CHARS = 2200
MAX_HASHTAGS = 5
DISCLAIMER = "Written by AI from the reporting above. Spot an error? Tell us in the comments."


def clean_hashtag(tag: str) -> str:
    tag = re.sub(r"[^\w]", "", tag.lstrip("#"), flags=re.UNICODE)
    return f"#{tag}" if tag else ""


LAUNCH_SENTENCE = ("Every morning, WORLDLINE reads the world\u2019s leading news outlets and distils the "
                   "day\u2019s biggest story into one sentence, checked against at least two of them.")


def build_launch(outlets: list[str]) -> str:
    """Caption for the launch post (No. 000). Same voice; no story, so no 'reporting above'."""
    return "\n".join([
        "The world, in one sentence.",
        "",
        "Every morning, one post: the day\u2019s most significant world story, in a single sentence. "
        "Every fact in it is reported by at least two of the outlets below. "
        "No opinions, no clickbait. If no story clears that bar, we skip the day.",
        "",
        "Sources: " + " · ".join(outlets),
        "Written by AI, checked against multiple news outlets. Spot an error? Tell us in the comments.",
        "",
        "#WorldNews #News #DailyNews",
    ])


def build(sentence: str, context: str, outlets: list[str], hashtags: list[str]) -> str:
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
        "Sources: " + " · ".join(outlets),
        DISCLAIMER,
    ]
    if tags:
        parts += ["", " ".join(tags)]
    text = "\n".join(parts)
    if len(text) > MAX_CHARS and context.strip():
        # Context is the only flexible part: trim it at a sentence boundary.
        overflow = len(text) - MAX_CHARS
        ctx = context.strip()[: max(0, len(context.strip()) - overflow - 1)]
        ctx = ctx[: ctx.rfind(".") + 1] if "." in ctx else ""
        return build(sentence, ctx, outlets, hashtags)
    return text
