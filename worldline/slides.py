"""SLIDES: what each image says, worked out from the verified text alone.

`specs(post)` is the single source of truth: the renderer draws it, and the final check compares
what the finished pages really show with it. Two styles:
  carousel  cover, what happened, (what each side says), why it matters, sources
  single    one cover image, for stories without enough confirmed facts for slides
"""
from __future__ import annotations

from markupsafe import Markup

from .caption import DISCLOSURE, sources_line
from .typography import NBSP, no_orphan

CREAM = "#F3EFE6"
FOLLOW = "Follow @worldline.daily for the world, in one sentence."
CORRECTIONS = "Spot an error? Tell us in the comments."


def _lum(hex_colour: str) -> float:
    ch = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def readable(accent: str) -> str:
    """The accent, darkened only as far as needed for its small text to be readable on or under cream."""
    rgb = [int(accent[i:i + 2], 16) for i in (1, 3, 5)]
    while contrast(accent, CREAM) < 4.5:
        rgb = [int(c * 0.97) for c in rgb]
        accent = "#%02X%02X%02X" % tuple(rgb)
    return accent


def specs(p: dict) -> list[dict]:
    """The slides, in order. `blocks` are (kind, text); `parts` are the draft's names for that text."""
    src, label = sources_line(p["outlets"]), p["label"]
    accent = readable(p["accent"])
    carousel = p["style"] == "carousel"

    cover = [("hook", p["hook"])]
    if not carousel and p.get("sub"):
        cover.append(("sub", p["sub"]))
    out = [{"name": "cover", "cls": {"colour": "colour", "dark": "dark"}.get(p["cover"], ""), "blocks": cover, "min": 104,
            "right": label, "src": src, "tag": "Swipe →" if carousel else "", "parts": ["hook"]}]
    if carousel:
        out.append({"name": "what", "blocks": [("kick", "What happened"), ("big", p["what_head"]), ("sub", p["what_text"])],
                    "parts": ["what"]})
        if p.get("sides"):
            says = [b for s in p["sides"] for b in (("who", s["who"]), ("says", s["text"]))]
            out.append({"name": "sides", "blocks": [("kick", "What each side says"), *says], "parts": ["side1", "side2"]})
        why = [("kick", "Why it matters"), ("big", p["why_head"])] + ([("sub", p["why_text"])] if p.get("why_text") else [])
        out.append({"name": "why", "blocks": why, "parts": ["why"]})
        out.append({"name": "sources", "cls": "dark", "src": DISCLOSURE, "parts": [""], "min": 60,
                    "blocks": [("kick", src.split(":")[0]), *(("outlet", o) for o in p["outlets"]),
                               ("sub", CORRECTIONS), ("strong", FOLLOW)]})
        for n, s in enumerate(out[1:], 2):
            s["right"] = f"{n} / {len(out)}"
    for n, s in enumerate(out, 1):
        s.setdefault("cls", "")
        s.setdefault("src", src)
        s.setdefault("tag", "")
        s.setdefault("min", 84)
        s |= {"accent": accent, "highlight": p["highlight"] if n == 1 else None}
        said = ". ".join(t.rstrip(".") for _, t in s["blocks"]) + "."
        s["alt"] = f"WORLDLINE news card{f' {n} of {len(out)}' if len(out) > 1 else ''}. {said}"
    return out


def story_spec(p: dict) -> dict:
    """The Story that points to a new post: the cover again, taller, with a note that there is more on the profile."""
    return {**specs({**p, "style": "carousel", "what_head": "", "what_text": "", "why_head": ""})[0], "name": "story",
            "tag": "New post on our profile"}


def texts(spec: dict) -> list[str]:
    """Every piece of text the finished slide must show, in order."""
    return [spec["right"], *(t for _, t in spec["blocks"]), spec["src"], *([spec["tag"]] if spec["tag"] else [])]


def body(spec: dict, markup, escape) -> Markup:
    """The slide's middle. `markup(text, highlight)` marks the hook; `escape(text)` protects everything else."""
    out, blocks = [], spec["blocks"]
    names = [t for k, t in blocks if k == "outlet"]
    for n, (kind, text) in enumerate(blocks):
        if kind == "hook":
            out.append(f'<h1 class="hook" data-t>{markup(text, spec["highlight"])}</h1>')
        elif kind == "who":
            out.append(f'<div class="says"><h2 class="big" data-t>{escape(text)}</h2>')
        elif kind == "says":
            out.append(f'<p class="sub" data-t>{escape(no_orphan(text))}</p></div>')
        elif kind == "outlet":
            first, last = text == names[0], text == names[-1]
            out.append(('<h2 class="big">' if first else "") + f"<span data-t>{escape(text.replace(' ', NBSP))}</span>"
                       + ("</h2>" if last else "<br>"))
        elif kind == "strong":
            out.append(f'<p class="sub strong" data-t>{escape(no_orphan(text))}</p>')
        else:
            tag = "h2" if kind == "big" else "p" if kind == "sub" else "div"
            shown = text if kind == "kick" else no_orphan(text)
            out.append(f'<{tag} class="{kind}" data-t>{escape(shown)}</{tag}>')
    return Markup("".join(out))
