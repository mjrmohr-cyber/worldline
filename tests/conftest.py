"""Shared fakes: a GitHub branch store in memory, and finished posts that pass the final check."""
import hashlib
import json

import pytest
from PIL import Image, ImageDraw

from worldline import caption, hosting, slides

SENTENCE = "Ministers from forty countries agree a shared plan to cut shipping emissions, a step that affects trade worldwide."
CONTEXT = "The plan covers large ships. Talks continue next year."


@pytest.fixture
def store(monkeypatch):
    files = {("state", "control.json"): b'{"paused": false}'}
    monkeypatch.setattr(hosting, "get_file", lambda h, p: files.get((h["branch"], p)))
    monkeypatch.setattr(hosting, "put_file", lambda h, p, data, msg: files.__setitem__((h["branch"], p), data))
    return files


@pytest.fixture
def make_post():
    def make(folder, slot, *, number=6, sentence=SENTENCE, style="carousel"):
        folder.mkdir(parents=True, exist_ok=True)
        many, outlets = style == "carousel", ["BBC", "DW"]
        verified = {"style": style, "cover": "colour" if many else "paper", "label": "Climate", "accent": "#2F7D4F",
                    "outlets": outlets, "hook": "Forty countries agree to cut shipping emissions", "highlight": "cut shipping emissions",
                    "sub": "" if many else "The plan covers large ships.", "what_head": "Ministers sign a plan" if many else "",
                    "what_text": "It covers large ships." if many else "", "sides": [], "why_head": "Trade costs could change" if many else "",
                    "why_text": "", "sentence": sentence, "context": CONTEXT, "question": "Should shipping pay for its emissions?"}
        made = []
        for n, spec in enumerate(slides.specs(verified), 1):
            ground, ink = {"colour": ("#2D794C", "#F3EFE6"), "dark": ("#141414", "#F3EFE6"), "": ("#F3EFE6", "#141414")}[spec["cls"]]
            im = Image.new("RGB", (1080, 1350), ground)
            ImageDraw.Draw(im).rectangle((100, 400, 900, 500), fill=ink)
            path = folder / f"{n}.jpg"
            im.save(path, quality=92)
            made.append({"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "alt": spec["alt"],
                         "fits": True, "size": 150, "texts": slides.texts(spec)})
        parts = ["hook", "sentence", "context1", "question"] + (["what", "why"] if many else ["sub"])
        meta = {"date": slot[:10], "slot": slot, "number": number, "sentence": sentence, "hook": verified["hook"], "style": style,
                "category": "Climate", "kind_of_story": "climate", "war": False, "sensitive": False,
                "experiment": {"name": "cover", "arm": "colour"}, "outlets": outlets, "links": ["https://x/" + slot],
                "vector": {}, "hashtags": ["World"], "verified": verified, "parts": parts, "slides": made,
                "verification": [{"part": p, "claim": "c", "outlets": outlets} for p in parts if p != "question"]}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (folder / "caption.txt").write_text(caption.build(sentence, CONTEXT, outlets, ["World"], verified["question"]), encoding="utf-8")
        return folder
    return make
