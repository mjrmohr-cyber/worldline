"""FINAL CHECK: the last look at the finished image and caption, since nobody reviews them.

Runs when the files are made and again on the exact files about to be posted. It asks:
is this the image that was drawn from the verified wording, does the text fit, and does the
caption say exactly what was verified, with its sources and the AI disclosure?
Any problem means nothing is posted.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image

from . import caption

PAPER = (0xF3, 0xEF, 0xE6)


class CheckError(RuntimeError):
    pass


def _norm(s: str) -> str:
    return " ".join(s.replace("\u00a0", " ").split())


def _image_problems(path: Path) -> list[str]:
    try:
        with Image.open(path) as im:
            fmt, size = im.format, im.size
            grey = im.convert("L")
    except OSError as ex:
        return [f"image cannot be opened: {ex}"]
    p = []
    if fmt != "JPEG" or size != (1080, 1350):
        return [f"image is {fmt} {size}, expected JPEG (1080, 1350)"]
    # Nothing may be drawn in the outer margins, and the sentence area must hold real text.
    for name, box in (("left", (0, 0, 66, 1350)), ("right", (1014, 0, 1080, 1350)),
                      ("top", (0, 0, 1080, 70)), ("bottom", (0, 1290, 1080, 1350))):
        if grey.crop(box).getextrema()[0] < 170:
            p.append(f"something is drawn in the {name} margin")
    hist = grey.crop((80, 260, 1000, 1080)).histogram()
    dark = sum(hist[:90]) / sum(hist)
    if not 0.01 < dark < 0.5:
        p.append(f"the sentence area looks wrong ({dark:.1%} ink)")
    return p


def problems(out_dir: Path) -> list[str]:
    try:
        meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
        text = (out_dir / "caption.txt").read_text(encoding="utf-8")
        data = (out_dir / "post.jpg").read_bytes()
        verified, drawn = meta["verified"], meta["rendered"]
    except (OSError, ValueError, KeyError) as ex:
        return [f"files are missing or incomplete: {ex!r}"]

    p = _image_problems(out_dir / "post.jpg")
    if hashlib.sha256(data).hexdigest() != meta.get("image_sha256"):
        p.append("the image is not the one that was rendered")
    if not drawn.get("inside"):
        p.append("text runs outside its box")
    if drawn.get("marks_overlap"):
        p.append("the highlight strokes overlap")
    if _norm(drawn.get("sentence", "")) != _norm(verified["sentence"]):
        p.append("the sentence on the image is not the verified one")
    outlets = meta.get("outlets", [])
    source_line = "Sources: " + " · ".join(outlets)
    if len(outlets) < 2:
        p.append("fewer than 2 outlets")
    if _norm(drawn.get("sources", "")).lower() != source_line.lower():
        p.append("the sources on the image do not match")
    if _norm(drawn.get("number", "")).lower() != f"no. {meta['number']:03d}":
        p.append("the post number on the image does not match")

    claims = meta.get("verification", [])
    if not any(c.get("part") == "sentence" for c in claims):
        p.append("there is no fact-check for the sentence")
    if any(len(set(c.get("outlets", []))) < 2 for c in claims):
        p.append("a claim is backed by fewer than 2 outlets")

    lines = text.split("\n")
    if text != caption.build(verified["sentence"], verified["context"], outlets, meta.get("hashtags", [])):
        p.append("the caption is not the verified wording")
    if source_line not in lines:
        p.append("the caption has no sources line")
    if caption.DISCLOSURE not in text:
        p.append("the caption has no AI disclosure")
    if len(text) > caption.MAX_CHARS:
        p.append("the caption is too long")
    if not meta.get("alt_text", "").strip():
        p.append("there is no alt text")
    return p


def require_ok(out_dir: Path) -> None:
    found = problems(out_dir)
    if found:
        raise CheckError("final check failed: " + "; ".join(found))
