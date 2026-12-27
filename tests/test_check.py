"""The final check: only the exact verified post, complete and legible, may go out."""
import json

import pytest

from worldline import caption, check

SLOT = "2026-12-28-morning"


def edit(folder, **changes):
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    for k, v in changes.items():
        meta[k] = {**meta[k], **v} if isinstance(v, dict) and isinstance(meta.get(k), dict) else v
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_a_good_post_passes(tmp_path, make_post):
    assert check.problems(make_post(tmp_path / "p", SLOT)) == []


@pytest.mark.parametrize("changes, expect", [
    ({"rendered": {"inside": False}}, "outside its box"),
    ({"rendered": {"marks_overlap": True}}, "overlap"),
    ({"rendered": {"sentence": "Something else."}}, "not the verified one"),
    ({"rendered": {"sources": "Sources: BBC"}}, "sources on the image"),
    ({"verified": {"sentence": "A different verified sentence."}}, "not the verified wording"),
    ({"verification": []}, "no fact-check"),
    ({"verification": [{"part": "sentence", "outlets": ["BBC", "BBC"]}]}, "fewer than 2 outlets"),
    ({"image_sha256": "0"}, "not the one that was rendered"),
])
def test_anything_off_blocks_the_post(tmp_path, make_post, changes, expect):
    folder = make_post(tmp_path / "p", SLOT)
    edit(folder, **changes)
    assert any(expect in p for p in check.problems(folder))
    with pytest.raises(check.CheckError):
        check.require_ok(folder)


@pytest.mark.parametrize("remove, expect", [(caption.DISCLOSURE, "AI disclosure"), ("Sources: BBC · DW", "sources line")])
def test_caption_must_keep_sources_and_disclosure(tmp_path, make_post, remove, expect):
    folder = make_post(tmp_path / "p", SLOT)
    text = (folder / "caption.txt").read_text(encoding="utf-8")
    (folder / "caption.txt").write_text(text.replace(remove, ""), encoding="utf-8")
    assert any(expect in p for p in check.problems(folder))


def test_blank_or_missing_image_is_caught(tmp_path, make_post):
    from PIL import Image
    folder = make_post(tmp_path / "p", SLOT)
    Image.new("RGB", (1080, 1350), "#F3EFE6").save(folder / "post.jpg")
    assert any("sentence area" in p for p in check.problems(folder))
    (folder / "post.jpg").unlink()
    assert check.problems(folder)
