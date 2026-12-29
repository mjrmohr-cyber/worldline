"""DESIGN: render the post from the Jinja2 template with Playwright, export a JPEG."""
from __future__ import annotations

import io
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape
from PIL import Image, ImageCms

from .config import ROOT
from .typography import NBSP, no_orphan

TEMPLATES = Path(__file__).parent / "templates"
FONTS = ROOT / "assets" / "fonts"
POST_W, POST_H = 1080, 1350
STORY_H = 1920
SCALE = 2
FIT = {"max": 96, "min": 64, "step": 2, "maxLines": 7,
       "valign": os.environ.get("WORLDLINE_VALIGN", "center")}
BOX_TOP, BOX_HEIGHT = 260, 820          # text box: x 80-1000, y 260-1080
MAX_BYTES = 8 * 1024 * 1024

_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))


class OverflowError_(RuntimeError):
    """The sentence does not fit the text box even at the minimum size."""


@dataclass
class Fit:
    size: int
    lines: int
    height: float
    footer_overflow: bool
    rendered: dict | None = None   # what the page actually shows, read back after layout


def date_label(d: date) -> str:
    return f"{d.strftime('%a').upper()} · {d.day} {d.strftime('%b').upper()} {d.year}"


_HYPHENATED = re.compile(r"\w+(?:-\w+)+")


def _esc(text: str) -> str:
    """Escape, and keep hyphenated words ("ex-wife", "forty-three") on one line."""
    return _HYPHENATED.sub(lambda m: f'<span class="nb">{m.group()}</span>', str(escape(text)))


def sentence_markup(sentence: str, highlight: str | None) -> Markup:
    """Escape the sentence, wrap the highlight, and glue the last two words together."""
    joined = no_orphan(sentence)
    if highlight:
        m = re.search(r"(?<!\w)" + re.escape(highlight) + r"(?!\w)", sentence)
        if m:
            s, e = m.span()
            return Markup(f"{_esc(joined[:s])}<span class=\"hl\">{_esc(joined[s:e])}</span>{_esc(joined[e:])}")
    return Markup(_esc(joined))


def post_html(*, sentence: str, highlight: str | None, category: str, accent: str, number: int | str,
              day: date, sources: list[str], brand: str = "WORLDLINE",
              tagline: str = "The world, in one sentence.") -> str:
    num = f"{number:03d}" if isinstance(number, int) else str(number)
    return _env.get_template("post.html.j2").render(
        fonts=FONTS.as_uri(), accent=accent, brand=brand, tagline=tagline,
        date_label=date_label(day), number=num, category=category,
        sentence_html=sentence_markup(sentence, highlight),
        # Outlet names never break internally ("France 24"); lines may only wrap after a separator.
        sources=" ".join(s.replace(" ", NBSP) + (NBSP + "·" if i < len(sources) - 1 else "")
                         for i, s in enumerate(sources)),
        box_top=BOX_TOP, box_height=BOX_HEIGHT,
    )


def keep_names_whole(line: str) -> str:
    """A long list of sources may wrap, but only between names."""
    return (NBSP + "· ").join(name.replace(" ", NBSP) for name in line.split(" · ")) if " · " in line else line


def slide_html(spec: dict, tall: bool = False) -> str:
    from . import slides
    return _env.get_template("slide.html.j2").render(
        fonts=FONTS.as_uri(), tall=tall, s=spec | {"src": keep_names_whole(spec["src"])}, body=slides.body(spec, lambda t, h: Markup(sentence_markup(t, h)), _esc))


def _srgb_profile() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def save_jpeg(png_bytes: bytes, out: Path, size: tuple[int, int]) -> None:
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    img = img.resize(size, Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=92, subsampling=0, optimize=True,
             icc_profile=_srgb_profile(), dpi=(72, 72))
    if out.stat().st_size >= MAX_BYTES:
        raise RuntimeError(f"{out.name} is {out.stat().st_size} bytes; Instagram's limit is 8 MB")


class Renderer:
    """Keeps one headless Chromium open; use as a context manager."""

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        # WORLDLINE_BROWSER_CHANNEL=msedge|chrome uses an installed browser instead of Playwright's Chromium.
        channel = os.environ.get("WORLDLINE_BROWSER_CHANNEL") or None
        self._browser = self._pw.chromium.launch(channel=channel)
        self._tmp = tempfile.TemporaryDirectory()
        return self

    def __exit__(self, *exc):
        self._browser.close()
        self._pw.stop()
        self._tmp.cleanup()

    def _page(self, html: str, w: int, h: int, scale: int = SCALE):
        page = self._browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
        f = Path(self._tmp.name) / "page.html"
        f.write_text(html, encoding="utf-8")
        page.goto(f.as_uri())
        page.evaluate("document.fonts.ready")
        return page

    def measure(self, html: str) -> Fit:
        page = self._page(html, POST_W, POST_H)
        try:
            r = page.evaluate("opts => window.layout(opts)", FIT)
        finally:
            page.close()
        if not r["fits"]:
            raise OverflowError_(f"sentence needs more than {FIT['maxLines']} lines at {FIT['min']}px")
        return Fit(r["size"], r["lines"], r["height"], r["footerOverflow"])

    def post(self, html: str, out: Path) -> Fit:
        page = self._page(html, POST_W, POST_H)
        try:
            r = page.evaluate("opts => window.layout(opts)", FIT)
            if not r["fits"]:
                raise OverflowError_(f"sentence needs more than {FIT['maxLines']} lines at {FIT['min']}px")
            if r["footerOverflow"]:
                raise OverflowError_("footer sources collide with the tagline")
            rendered = page.evaluate("window.inspect()")
            png = page.screenshot(type="png", full_page=False)
        finally:
            page.close()
        save_jpeg(png, out, (POST_W, POST_H))
        return Fit(r["size"], r["lines"], r["height"], r["footerOverflow"], rendered)

    def slide(self, spec: dict, out: Path | None = None, tall: bool = False) -> dict:
        """Lay out one slide (`tall`: a 9:16 Story); save it if `out` is given. Returns the size used and the text the page shows."""
        h = STORY_H if tall else POST_H
        page = self._page(slide_html(spec, tall), POST_W, h)
        try:
            r = page.evaluate("min => window.fit(min)", spec["min"])
            if not r["fits"]:
                raise OverflowError_(f"the {spec['name']} slide has too much text to fit")
            if out:
                save_jpeg(page.screenshot(type="png", full_page=False), out, (POST_W, h))
        finally:
            page.close()
        return r

    def static(self, html: str, out: Path, w: int, h: int) -> None:
        page = self._page(html, w, h)
        try:
            page.wait_for_function("document.body.dataset.ready === '1'", timeout=10000)
            png = page.screenshot(type="png", full_page=False)
        finally:
            page.close()
        save_jpeg(png, out, (w, h))


def render_profile(out: Path) -> None:
    html = _env.get_template("profile.html.j2").render(fonts=FONTS.as_uri())
    with Renderer() as r:
        r.static(html, out, 1080, 1080)
