"""The final check: only the exact verified post, complete and legible, may go out."""
import json

import pytest
from PIL import Image, ImageDraw

from worldline import caption, check

SLOT = "2026-12-28-morning"
STYLES = ["carousel", "single"]


def edit(folder, change):
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    change(meta)
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


@pytest.mark.parametrize("style, images", [("carousel", 4), ("single", 1)])
def test_a_good_post_passes(tmp_path, make_post, style, images):
    folder = make_post(tmp_path / "p", SLOT, style=style)
    assert check.problems(folder) == [] and len(list(folder.glob("*.jpg"))) == images


@pytest.mark.parametrize("change, expect", [
    (lambda m: m["slides"][-1].update(fits=False), "outside its box"),
    (lambda m: m["slides"][0]["texts"].__setitem__(1, "Something else"), "image 1: the text shown is not the verified text"),
    (lambda m: m["slides"][-1]["texts"].__setitem__(-1, "Sources: BBC"), "not the verified text"),
    (lambda m: m["slides"].pop(), "expected"),
    (lambda m: m["slides"][-1].update(sha256="0"), "not the one that was rendered"),
    (lambda m: m["slides"][-1].update(alt=" "), "no alt text"),
    (lambda m: m["verified"].update(sentence="A different verified sentence."), "not the verified wording"),
    (lambda m: m["verified"].update(hook="Another hook"), "not the verified text"),
    (lambda m: m["verified"].update(question="Is this new?"), "not the verified wording"),
    (lambda m: m.update(sensitive=True), "sensitive story asks a question"),
    (lambda m: m.update(verification=[]), "no fact-check"),
    (lambda m: m["verification"].pop(), "no fact-check for"),
    (lambda m: m.update(verification=[{**c, "outlets": ["BBC", "BBC"]} for c in m["verification"]]), "fewer than 2 outlets"),
])
@pytest.mark.parametrize("style", STYLES)
def test_anything_off_blocks_the_post(tmp_path, make_post, style, change, expect):
    folder = make_post(tmp_path / "p", SLOT, style=style)
    edit(folder, change)
    assert any(expect in p for p in check.problems(folder)), check.problems(folder)
    with pytest.raises(check.CheckError):
        check.require_ok(folder)


def test_slides_cannot_skip_the_fact_check(tmp_path, make_post):
    folder = make_post(tmp_path / "p", SLOT)
    edit(folder, lambda m: m.update(parts=[p for p in m["parts"] if p != "why"]))
    assert "the slides were not fact-checked" in check.problems(folder)


@pytest.mark.parametrize("remove, expect", [(caption.DISCLOSURE, "AI disclosure"), ("Sources: BBC · DW", "sources line")])
def test_caption_must_keep_sources_and_disclosure(tmp_path, make_post, remove, expect):
    folder = make_post(tmp_path / "p", SLOT)
    text = (folder / "caption.txt").read_text(encoding="utf-8")
    (folder / "caption.txt").write_text(text.replace(remove, ""), encoding="utf-8")
    assert any(expect in p for p in check.problems(folder))


@pytest.mark.parametrize("ground, ink", [("#F3EFE6", "#141414"), ("#8E2B2B", "#F3EFE6"), ("#141414", "#F3EFE6")])
def test_blank_missing_or_overflowing_images_are_caught_on_every_background(tmp_path, ground, ink):
    path = tmp_path / "x.jpg"
    im = Image.new("RGB", (1080, 1350), ground)
    im.save(path)
    assert any("text area" in p for p in check._image_problems(path))
    ImageDraw.Draw(im).rectangle((100, 400, 1070, 500), fill=ink)
    im.save(path)
    assert any("right margin" in p for p in check._image_problems(path))
    assert check._image_problems(tmp_path / "missing.jpg")
