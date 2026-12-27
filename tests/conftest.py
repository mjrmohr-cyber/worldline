"""Shared fakes: a GitHub branch store in memory, and a finished post that passes the final check."""
import hashlib
import json

import pytest
from PIL import Image, ImageDraw

from worldline import caption, hosting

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
    def make(folder, slot, *, number=6, sentence=SENTENCE):
        folder.mkdir(parents=True, exist_ok=True)
        im = Image.new("RGB", (1080, 1350), "#F3EFE6")
        ImageDraw.Draw(im).rectangle((100, 400, 900, 500), fill="#141414")
        im.save(folder / "post.jpg", quality=92)
        outlets = ["BBC", "DW"]
        meta = {"date": slot[:10], "slot": slot, "number": number, "sentence": sentence, "category": "Climate",
                "outlets": outlets, "links": ["https://x/" + slot], "vector": {}, "alt_text": "alt", "hashtags": ["World"],
                "verified": {"sentence": sentence, "context": CONTEXT},
                "rendered": {"sentence": sentence, "sources": "Sources: BBC\u00a0· DW", "number": f"No. {number:03d}",
                             "inside": True, "marks_overlap": False},
                "image_sha256": hashlib.sha256((folder / "post.jpg").read_bytes()).hexdigest(),
                "verification": [{"part": "sentence", "claim": "c", "outlets": outlets}]}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (folder / "caption.txt").write_text(caption.build(sentence, CONTEXT, outlets, ["World"]), encoding="utf-8")
        return folder
    return make
