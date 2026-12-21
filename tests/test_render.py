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
