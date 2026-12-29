"""Layout tests: 20 random sentences must fit the text box without overflow."""
import random
from datetime import date

import pytest

from worldline import render
from worldline.typography import smarten
from worldline.write import words

VOCAB = """government ministers announce sweeping reforms after parliament votes overnight on the
contested budget while protesters gather outside the capital and officials warn that negotiations
with international creditors could collapse unless lawmakers approve emergency spending cuts
Ukraine Russia Crimea Beirut Hezbollah Serbia investigators explosives factory Senate chipmaker
Nvidia decarbonisation intergovernmental extraordinarily infrastructure humanitarian reconstruction
earthquake hurricane coastal communities thousands evacuated scientists researchers telescope""".split()

pytest.importorskip("playwright")


def random_sentence(rng: random.Random) -> tuple[str, str]:
    """A random sentence obeying the writer's limits: 18-30 words, at most MAX_CHARS characters."""
    from worldline.write import MAX_CHARS
    while True:
        n = rng.randint(18, 30)
        ws = [rng.choice(VOCAB) for _ in range(n)]
        ws[0] = ws[0].capitalize()
        s = " ".join(ws) + "."
        if len(s) <= MAX_CHARS:
            break
    i = rng.randint(0, n - 4)
    hl = " ".join(ws[i:i + rng.randint(2, 4)]).rstrip(".")
    return s, hl


@pytest.fixture(scope="module")
def renderer():
    try:
        with render.Renderer() as r:
            yield r
    except Exception as ex:  # browser not installed
        pytest.skip(f"Chromium unavailable: {ex}")


def test_twenty_random_sentences_fit(renderer):
    rng = random.Random(2026)
    for k in range(20):
        s, hl = random_sentence(rng)
        assert 18 <= len(words(s)) <= 30
        html = render.post_html(sentence=smarten(s), highlight=hl, category="World", accent="#C8352B",
                                number=k + 1, day=date(2026, 12, 21),
                                sources=["BBC", "Guardian", "NPR", "Al Jazeera", "DW", "France 24"])
        fit = renderer.measure(html)
        assert render.FIT["min"] <= fit.size <= render.FIT["max"]
        assert fit.lines <= render.FIT["maxLines"]
        assert fit.height <= render.BOX_HEIGHT
        assert not fit.footer_overflow


def test_impossible_sentence_is_refused_not_overflowed(renderer):
    # 23 seventeen-letter words cannot fit in 7 lines at 64px: the renderer must refuse,
    # so the pipeline moves on to the next story instead of posting overflowing text.
    s = " ".join(["Intergovernmental"] * 8 + ["decarbonisation"] * 8 + ["extraordinarily"] * 7) + "."
    html = render.post_html(sentence=s, highlight=None, category="Climate", accent="#2F7D4F",
                            number=1, day=date(2026, 12, 21), sources=["BBC", "DW"])
    with pytest.raises(render.OverflowError_):
        renderer.measure(html)


def test_jpeg_output(renderer, tmp_path):
    from PIL import Image
    s = "A new probe lands on the Moon and sends back its first images, a key step for the space agency."
    html = render.post_html(sentence=s, highlight="lands on the Moon", category="Science", accent="#2B59C3",
                            number=1, day=date(2026, 12, 21), sources=["BBC", "NPR"])
    out = tmp_path / "p.jpg"
    renderer.post(html, out)
    im = Image.open(out)
    assert im.format == "JPEG" and im.size == (1080, 1350) and im.mode == "RGB"
    assert im.info.get("icc_profile")
    assert out.stat().st_size < 8 * 1024 * 1024


def test_finished_page_reports_what_it_shows_and_highlight_is_one_stroke(renderer, tmp_path):
    """The 24 December post had a dark mark where a hyphenated word split the highlight in two."""
    s = ("Ukraine and European allies call for extending a 48-hour Christmas ceasefire with Russia to two weeks, "
         "while Russia reports violations of the truce.")
    html = render.post_html(sentence=s, highlight="48-hour Christmas ceasefire", category="Conflict", accent="#8E2B2B",
                            number=2, day=date(2026, 12, 24), sources=["Al Jazeera", "BBC", "France 24"])
    shown = renderer.post(html, tmp_path / "p.jpg").rendered
    assert shown["inside"] and not shown["marks_overlap"]
    assert " ".join(shown["sentence"].replace("\u00a0", " ").split()) == s
    assert shown["number"] == "No. 002"
    from worldline.check import _image_problems
    assert _image_problems(tmp_path / "p.jpg") == []


def random_draft(rng, carousel):
    """A post at the very limits the writer is allowed, in long words."""
    from worldline.write import LIMITS, SLACK

    def text(name, most):
        while True:
            t = " ".join(rng.choice(VOCAB) for _ in range(rng.randint(5, LIMITS.get(name, 20) + SLACK))).capitalize()
            if len(t) <= most:
                return t
    hook = text("hook", 80)
    p = {"style": "carousel" if carousel else "single", "cover": rng.choice(["colour", "paper"]), "label": "Conflict", "accent": "#8E2B2B",
         "outlets": ["Al Jazeera", "BBC", "DW", "France 24", "Guardian", "NPR"][:rng.randint(2, 6)],
         "hook": hook, "highlight": " ".join(hook.split()[1:4]), "sub": text("sub", 190) + "."}
    if carousel:
        p |= {k: text(k, m) for k, m in (("what_head", 60), ("what_text", 230), ("why_head", 66), ("why_text", 210))}
        p["sides"] = [{"who": w, "text": text("side", 130)} for w in ("European Commission", "Russia")] if rng.random() < .6 else []
    return p


@pytest.mark.parametrize("carousel", [True, False])
def test_random_slides_fit_and_show_exactly_the_verified_text(renderer, tmp_path, carousel):
    from worldline import slides
    from worldline.check import _image_problems, _norm
    rng = random.Random(7)
    for k in range(6 if carousel else 14):
        for spec in slides.specs(random_draft(rng, carousel)):
            out = tmp_path / "s.jpg" if k < 2 else None
            r = renderer.slide(spec, out)
            assert r["fits"] and r["size"] >= spec["min"]
            assert [_norm(t) for t in r["texts"]] == [_norm(t) for t in slides.texts(spec)]
            if out:
                assert _image_problems(out) == []


def test_a_slide_that_cannot_fit_is_refused(renderer):
    from worldline import slides
    p = random_draft(random.Random(1), False) | {"hook": "Intergovernmental decarbonisation " * 6, "highlight": "x y"}
    with pytest.raises(render.OverflowError_):
        renderer.slide(slides.specs(p)[0])


def test_every_accent_is_readable_with_cream():
    from worldline import config, slides
    for colour in config.load().accents.values():
        assert slides.contrast(slides.readable(colour), slides.CREAM) >= 4.5


def test_story_card_and_reel_fit_and_pass_their_checks(tmp_path, renderer):
    """Real renders: the tall card, and a whole Reel through ffmpeg."""
    from worldline import check, reel, slides
    p = {"style": "reel", "cover": "dark", "label": "Science", "accent": "#2B59C3", "outlets": ["BBC", "DW"], "hook": "A planet with two suns has been found",
         "highlight": "two suns", "sub": "", "what_head": "Telescope spots it", "what_text": "", "sides": [], "why_head": "", "why_text": "",
         "sentence": "s", "context": "c", "question": ""}
    p["what_head"], p["sub"] = "", "It is about the size of Saturn."
    for cover in ("dark", "colour", "paper"):
        card = tmp_path / f"{cover}.jpg"
        assert renderer.slide(slides.story_spec({**p, "cover": cover}), card, tall=True)["fits"]
        assert check._image_problems(card, 1920) == []
    video, cover = tmp_path / "reel.mp4", tmp_path / "cover.jpg"
    shown = reel.make(renderer, p, video, cover)
    assert shown["texts"] == reel.texts(p) and reel.video_problems(video, shown["seconds"]) == []
    assert check._image_problems(cover, 1920) == [] and reel.video_problems(video, 30) != []
