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

from . import caption, reel, slides
from .sourcing import strict_words


class CheckError(RuntimeError):
    pass


def _norm(s: str) -> str:
    return " ".join(s.replace("\u00a0", " ").split())


def _image_problems(path: Path, height: int = 1350) -> list[str]:
    try:
        with Image.open(path) as im:
            fmt, size = im.format, im.size
            grey = im.convert("L")
    except OSError as ex:
        return [f"image cannot be opened: {ex}"]
    if fmt != "JPEG" or size != (1080, height):
        return [f"image is {fmt} {size}, expected JPEG (1080, {height})"]
    p = []
    ground = grey.getpixel((20, 20))
    # Nothing may be drawn in the outer margins, and the middle must hold real text.
    for name, box in (("left", (0, 0, 66, height)), ("right", (1014, 0, 1080, height)),
                      ("top", (0, 0, 1080, 70)), ("bottom", (0, height - 60, 1080, height))):
        lo, hi = grey.crop(box).getextrema()
        if max(ground - lo, hi - ground) > 60:
            p.append(f"something is drawn in the {name} margin")
    hist = grey.crop((80, 192, 1000, 1198) if height == 1350 else (80, 400, 1000, 1400)).histogram()
    ink = sum(n for v, n in enumerate(hist) if abs(v - ground) > 90) / sum(hist)
    if not 0.01 < ink < 0.5:
        p.append(f"the text area looks wrong ({ink:.1%} ink)")
    return p


def _same_file(path: Path, sha: str) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha


def _reel_problems(out_dir: Path, meta: dict) -> list[str]:
    r, p = meta["reel"], []
    video, cover = out_dir / r["file"], out_dir / r["cover"]
    if not _same_file(video, r["sha256"]) or not _same_file(cover, r["cover_sha256"]):
        p.append("the Reel is not the one that was rendered")
    p += [f"Reel cover: {x}" for x in _image_problems(cover, 1920)]
    p += reel.video_problems(video, r["seconds"])
    if not r.get("fits") or [_norm(t) for t in r["texts"]] != [_norm(t) for t in reel.texts(meta["verified"])]:
        p.append("the text in the Reel is not the verified text")
    return p


def story_problems(out_dir: Path, meta: dict) -> list[str]:
    """The Story card. A bad one is simply not shared; it never stops the post."""
    s = meta.get("story")
    if not s:
        return ["there is no Story card"]
    p = _image_problems(out_dir / s["file"], 1920)
    if not _same_file(out_dir / s["file"], s["sha256"]) or not s.get("fits") \
            or [_norm(t) for t in s["texts"]] != [_norm(t) for t in slides.texts(slides.story_spec(meta["verified"]))]:
        p.append("the Story card is not the verified one")
    return p


def _slide_problems(out_dir: Path, meta: dict) -> list[str]:
    if meta["verified"]["style"] == "reel":
        return _reel_problems(out_dir, meta)
    expected, made, p = slides.specs(meta["verified"]), meta["slides"], []
    if len(made) != len(expected):
        return [f"there are {len(made)} images, expected {len(expected)}"]
    for n, (want, got) in enumerate(zip(expected, made), 1):
        path, at = out_dir / got["file"], f"image {n}: "
        p += [at + x for x in _image_problems(path)]
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != got["sha256"]:
            p.append(at + "not the one that was rendered")
        if not got.get("fits"):
            p.append(at + "text runs outside its box")
        if [_norm(t) for t in got["texts"]] != [_norm(t) for t in slides.texts(want)]:
            p.append(at + "the text shown is not the verified text")
        if not got.get("alt", "").strip():
            p.append(at + "there is no alt text")
    return p


def problems(out_dir: Path) -> list[str]:
    try:
        meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
        text = (out_dir / "caption.txt").read_text(encoding="utf-8")
        verified, outlets, claims = meta["verified"], meta["outlets"], meta["verification"]
        p = _slide_problems(out_dir, meta)
    except (OSError, ValueError, KeyError, TypeError) as ex:
        return [f"files are missing or incomplete: {ex!r}"]

    credit = meta.get("credit") or ""
    need = 1 if credit else 2
    if len(set(outlets)) < need:
        p.append("fewer than 2 outlets")
    if credit:   # one outlet: it must be named, and the subject must be one where that is allowed
        from .write import credited
        if outlets != [credit] or not credited(verified["sentence"], credit):
            p.append("the caption does not name its only source")
        shown = " ".join(str(verified.get(k) or "") for k in ("hook", "sub", "what_head", "what_text", "why_head", "why_text", "sentence", "context", "question"))
        if meta.get("sensitive") or strict_words(shown):
            p.append("this subject needs 2 outlets")
    if verified["outlets"] != outlets:
        p.append("the sources on the image do not match")
    # Every piece of text that is shown must have been fact-checked, with 2 outlets behind each claim.
    checked = {c.get("part") for c in claims}
    missing = [part for part in meta["parts"] if part != "question" and part not in checked]
    if missing or not {"hook", "sentence"} <= set(meta["parts"]):
        p.append(f"there is no fact-check for: {', '.join(missing) or 'the hook or sentence'}")
    if verified["style"] == "carousel" and not {"what", "why"} <= set(meta["parts"]):
        p.append("the slides were not fact-checked")
    if any(len(set(c.get("outlets", []))) < need for c in claims):
        p.append(f"a claim is backed by fewer than {need} outlets")

    lines = text.split("\n")
    if text != caption.build(verified["sentence"], verified["context"], outlets, meta.get("hashtags", []), verified["question"]):
        p.append("the caption is not the verified wording")
    if meta.get("sensitive") and verified["question"]:
        p.append("a sensitive story asks a question")
    if caption.sources_line(outlets) not in lines:
        p.append("the caption has no sources line")
    if caption.DISCLOSURE not in text:
        p.append("the caption has no AI disclosure")
    if len(text) > caption.MAX_CHARS:
        p.append("the caption is too long")
    return p


def require_ok(out_dir: Path) -> None:
    found = problems(out_dir)
    if found:
        raise CheckError("final check failed: " + "; ".join(found))
