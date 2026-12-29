"""REEL: a short vertical video of moving text, made from the same verified words as the slides.

Drawn frame by frame in the browser and encoded with ffmpeg (free, from the imageio-ffmpeg package). It uses only our
own design and fonts: no photos, no footage, and a silent audio track, so there is nothing to license.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .slides import readable, sources_line

W, H, FPS = 1080, 1920, 30
SHORTEST, LONGEST = 7.0, 12.0   # seconds
MIN_SIZE = 88
WRITTEN_BY = "Written by AI from these reports"
END = "Follow @worldline.daily"


def scenes(p: dict) -> list[tuple[str, str]]:
    """(small heading, text) for each scene, in order. Every word comes from the verified text."""
    out = [("", p["hook"])]
    if p.get("what_head"):
        out += [("What happened", p["what_head"]), ("Why it matters", p["why_head"])]
    elif p.get("sub"):
        out.append(("", p["sub"]))
    return out + [(WRITTEN_BY, END)]


def texts(p: dict) -> list[str]:
    return [p["label"], *(t for s in scenes(p) for t in s if t), sources_line(p["outlets"])]


def _marked(text: str, highlight: str) -> list[dict]:
    m = re.search(r"(?<!\w)" + re.escape(highlight) + r"(?!\w)", text) if highlight else None
    out = []
    for w in re.finditer(r"\S+", text):
        out.append({"text": w.group(), "hl": bool(m and w.start() < m.end() and w.end() > m.start())})
    return out


def timed(p: dict) -> tuple[list[dict], float]:
    """When each scene starts and ends: long enough to read, 7 to 12 seconds in all. The hook's time is never cut."""
    shown = scenes(p)
    need = [max(2.2, 0.8 + 0.28 * (len(text.split()) + len(kick.split()) / 2)) for kick, text in shown]
    rest = sum(need[1:])
    fit = min(max(rest, SHORTEST - need[0]), LONGEST - need[0]) / rest
    t, out = 0.0, []
    for n, (kick, text) in enumerate(shown):
        words = _marked(text, p["highlight"] if n == 0 else "")
        length = need[n] * (fit if n else 1)
        out.append({"kick": kick, "words": words, "a": round(t, 2), "b": round(t + length, 2)})
        t += length
    return out, round(t, 2)


def html(p: dict) -> tuple[str, float]:
    from .render import FONTS, _env
    parts, dur = timed(p)
    cls = {"colour": "colour", "dark": "dark"}.get(p["cover"], "")
    return _env.get_template("reel.html.j2").render(fonts=FONTS.as_uri(), accent=readable(p["accent"]), cls=cls, label=p["label"],
                                                    scenes=parts, dur=dur, src=sources_line(p["outlets"])), dur


def ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def make(renderer, p: dict, video: Path | None = None, cover: Path | None = None) -> dict:
    """Check that everything fits; if `video` is given, make the film and its cover too."""
    from .render import OverflowError_, save_jpeg
    markup, dur = html(p)
    page = renderer._page(markup, W, H, scale=1)
    try:
        r = page.evaluate("min => window.fit(min)", MIN_SIZE)
        if not r["fits"]:
            raise OverflowError_("the Reel has too much text to fit")
        if video:
            cmd = [ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                   "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                   "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-crf", "18", "-preset", "medium",
                   "-g", str(FPS * 2), "-flags", "+cgop", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                   "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-use_editlist", "0", str(video)]
            enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            for i in range(int(dur * FPS)):
                page.evaluate("t => setT(t)", i / FPS)
                enc.stdin.write(page.screenshot(type="jpeg", quality=95))
            _, err = enc.communicate()
            if enc.returncode:
                raise RuntimeError(f"ffmpeg failed: {err.decode(errors='replace')[-300:]}")
            page.evaluate("t => setT(t)", timed(p)[0][0]["b"] - 0.3)
            save_jpeg(page.screenshot(type="png"), cover, (W, H))
    finally:
        page.close()
    return {**r, "seconds": dur}


def video_problems(path: Path, seconds: float) -> list[str]:
    """Open the finished file and confirm it is a video Instagram accepts, of the length we drew."""
    if not path.exists():
        return ["the video is missing"]
    out = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    p = []
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    got = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0
    if abs(got - seconds) > 0.5 or not SHORTEST - 0.3 <= got <= LONGEST + 0.3:
        p.append(f"the video lasts {got:.1f}s, expected {seconds:.1f}s")
    if not re.search(rf"Video: h264.*yuv420p.*{W}x{H}", out):
        p.append("the video is not H.264 at 1080x1920")
    if "Audio: aac" not in out:
        p.append("the video has no audio track")
    data = path.read_bytes()
    if not -1 < data.find(b"moov") < data.find(b"mdat"):
        p.append("the video cannot be streamed (index at the end)")
    return p
