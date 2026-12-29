"""Sample styles for WORLDLINE. Test pictures only: nothing here is used by, or posted by, the live system."""
import subprocess, sys
from multiprocessing import Pool
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT))
from worldline.render import FONTS, save_jpeg
HERE, OUT = Path(__file__).parent, ROOT / "output" / "styles"
env = Environment(loader=FileSystemLoader(HERE))
FPS, DUR = 30, 13.0
hl = lambda s: f'<span class="hl">{s}</span>'
CHIPS = "Sources: BBC · DW"
STILLS = {
 "A-single-image": dict(accent="#C8352B", cls="", right="Politics", src="Sources: Al Jazeera · BBC · DW · France 24 · Guardian", tag="",
   body=f'<h1 class="hook">A {hl("chemistry professor")} declares victory in Serbia</h1><p class="sub">Radomir Saičić was backed by the student-led movement that won October’s parliamentary election.</p>'),
 "B-carousel-1": dict(accent="#4B4FD1", cls="colour", right="Tech", src=CHIPS, tag="Swipe →",
   body=f'<h1 class="hook">Trump won’t sign the AI chip bill. It’s {hl("moving forward")} anyway.</h1>'),
 "B-carousel-2": dict(accent="#4B4FD1", cls="", right="2 / 5", src=CHIPS, tag="",
   body='<div class="kick">What happened</div><h2 class="big">Congress passed the bill unanimously.</h2><p class="sub">On Sunday, President Donald Trump said he would not sign it, but would let it go ahead without his signature.</p>'),
 "B-carousel-3": dict(accent="#4B4FD1", cls="", right="3 / 5", src=CHIPS, tag="",
   body='<div class="kick">Who objects</div><div class="says"><h2 class="big">Trump</h2><p class="sub" style="margin-top:18px">Calls it “bad and dangerous” for the US. He says it would harm ties with China and hurt American farmers.</p></div><div class="says"><h2 class="big">China</h2><p class="sub" style="margin-top:18px">Tells the US to stop politicising trade and technology.</p></div>'),
 "B-carousel-4": dict(accent="#4B4FD1", cls="", right="4 / 5", src=CHIPS, tag="",
   body='<div class="kick">Why it matters</div><h2 class="big">It would tighten limits on chip exports to China.</h2><p class="sub">It also asks US allies to restrict their own exports.</p>'),
 "B-carousel-5": dict(accent="#4B4FD1", cls="dark", right="5 / 5", src="Written by AI from the reporting above.", tag="",
   body='<div class="kick" style="color:#F3EFE6">Sources</div><h2 class="big">BBC<br>DW</h2><p class="sub">Spot an error? Tell us in the comments.</p><p class="sub" style="font-weight:700">Follow @worldline.daily for the world, in one sentence.</p>'),
}
SCENES = [dict(a=0, b=2.8, html=f'<div class="t">A Russian missile <span class="hl"><i></i>crossed into</span> Finland.</div>'),
 dict(a=2.8, b=5.0, html='<div class="t">Finland <span class="hl"><i></i>shot it down.</span></div>'),
 dict(a=5.0, b=7.6, html='<div class="t">Putin says <span>it was</span> <span class="hl"><i></i>unintentional.</span></div>'),
 dict(a=7.6, b=10.2, html='<div class="t">He blames a <span class="hl"><i></i>“technical</span> <span class="hl"><i></i>malfunction”.</span></div>'),
 dict(a=10.2, b=DUR, cls="end", html='<div class="t">The world, in one sentence.</div><p>Written by AI from the reporting below.<br>Follow @worldline.daily</p>')]

def still(name, spec):
    top, bottom, h = 82, 82, 1350
    return env.get_template("base.html.j2").render(fonts=FONTS.as_uri(), h=h, top=top, bottom=bottom, **spec)

def stills(_=None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=2)
        for n, s in STILLS.items():
            f = OUT / "_page.html"; f.write_text(still(n, s), encoding="utf-8"); page.goto(f.as_uri())
            print(n, page.evaluate("fit()"), flush=True); save_jpeg(page.screenshot(), OUT / f"{n}.jpg", (1080, 1350))
        f.unlink()

def frames(part):
    k, n = part
    import imageio_ffmpeg
    from playwright.sync_api import sync_playwright
    total = int(DUR * FPS); lo, hi = total * k // n, total * (k + 1) // n
    seg = OUT / f"_seg{k}.mp4"; html = OUT / f"_reel{k}.html"
    html.write_text(env.get_template("reel.html.j2").render(fonts=FONTS.as_uri(), scenes=SCENES, dur=DUR), encoding="utf-8")
    ff = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(seg)], stdin=subprocess.PIPE)
    with sync_playwright() as p:
        page = p.chromium.launch().new_page(viewport={"width": 1080, "height": 1920}); page.goto(html.as_uri()); page.evaluate("document.fonts.ready")
        if k == 0: print("reel text outside safe area:", page.evaluate("setT(0);check()"), flush=True)
        for i in range(lo, hi):
            page.evaluate("t=>setT(t)", i / FPS); ff.stdin.write(page.screenshot(type="jpeg", quality=96))
    ff.stdin.close(); assert ff.wait() == 0; html.unlink(); return seg

if __name__ == "__main__":
    import imageio_ffmpeg
    OUT.mkdir(parents=True, exist_ok=True); n = 4
    with Pool(n + 1) as pool:
        s = pool.apply_async(stills); segs = pool.map(frames, [(k, n) for k in range(n)]); s.get()
    (OUT / "_l.txt").write_text("".join(f"file '{x.name}'\n" for x in segs))
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-i", str(OUT / "_l.txt"), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-shortest", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(OUT / "C-reel.mp4")], check=True)
    for x in [*segs, OUT / "_l.txt"]: x.unlink()
    print("reel", (OUT / "C-reel.mp4").stat().st_size)
