"""CLOUD: what GitHub Actions needs around preview and publish, so no laptop is involved.

After a preview, `share` puts it where a phone can open it:
  posts/<date>-daily-<digest>.jpg   the image, at the same URL publishing will use
  preview/index.html                a small page: image, caption, link to approve
  preview/latest.json               machine-readable status (read by the workflow and by Claude)
  preview/ready.json                changes only when there is something new to tell the user

The publish job then posts the files from that same run, after approval.
"""
from __future__ import annotations

import html
import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path

from . import hosting as gh
from .publish import image_name

log = logging.getLogger(__name__)
LATEST, READY, PAGE = "preview/latest.json", "preview/ready.json", "preview/index.html"


def read_latest(hosting: dict) -> dict:
    raw = gh.get_file(hosting, LATEST)
    return json.loads(raw) if raw else {}


def _put_json(hosting: dict, path: str, data: dict) -> None:
    gh.put_file(hosting, path, json.dumps(data, ensure_ascii=False, indent=2).encode(), f"Preview {data['date']}: {data['status']}")


def page(s: dict) -> str:
    e = html.escape
    body = {"ready": f'<p><a class="b" href="{e(s.get("run_url", ""))}">Review and approve on GitHub</a></p>',
            "published": f'<p>Published: <a href="{e(s.get("permalink") or "")}">view on Instagram</a></p>',
            "skipped": "<p>No story passed the checks today, so there is nothing to post.</p>",
            }.get(s["status"], f'<p>Something went wrong. <a href="{e(s.get("run_url", ""))}">Open the run</a></p>')
    if s.get("image_url"):
        body += f'<img src="{e(s["image_url"])}" alt="{e(s.get("alt_text", ""))}"><pre>{e(s.get("caption", ""))}</pre>'
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WORLDLINE preview</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:560px;margin:0 auto;padding:16px;background:#F3EFE6;color:#141414}}
img{{width:100%;border:1px solid #ccc}}pre{{white-space:pre-wrap;font:inherit}}
.b{{display:block;text-align:center;background:#141414;color:#F3EFE6;padding:14px;text-decoration:none}}</style>
<h1>WORLDLINE · {e(s['date'])}</h1>{body}</html>"""


def share(hosting: dict, day: date, out_dir: Path, exit_code: int, run_url: str) -> dict:
    """Record how today's preview went. Returns the status that was written."""
    before = read_latest(hosting)
    s = {"date": day.isoformat(), "run_url": run_url, "updated_at": datetime.now(timezone.utc).isoformat()}
    if exit_code == 0 and (out_dir / "meta.json").exists():
        meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
        image = out_dir / "post.jpg"
        s |= {"status": "ready", "number": meta["number"], "sentence": meta["sentence"],
              "category": meta["category"], "outlets": meta["outlets"], "alt_text": meta["alt_text"],
              "caption": (out_dir / "caption.txt").read_text(encoding="utf-8"),
              "image_url": gh.upload(hosting, image, image_name(day.isoformat(), "daily", image))}
    elif exit_code == 0:
        s["status"] = "published"      # today's story already went out
        s["permalink"] = before.get("permalink") if before.get("date") == s["date"] else None
    elif exit_code == 2:
        s["status"] = "skipped"
    else:
        s["status"] = "error"
        s["attempts"] = (before.get("attempts", 0) if before.get("date") == s["date"] else 0) + 1
    write(hosting, s, notify=True)
    return s


def write(hosting: dict, s: dict, *, notify: bool) -> None:
    gh.put_file(hosting, PAGE, page(s).encode(), f"Preview page {s['date']}")
    _put_json(hosting, LATEST, s)
    if notify:
        if s["status"] == "ready":   # the message goes out on this commit: let the page go live first
            try:
                gh.wait_until_public(s["image_url"], timeout_s=300)
            except gh.HostingError as ex:
                log.warning("notifying anyway: %s", ex)
        _put_json(hosting, READY, {k: s.get(k) for k in ("date", "status", "sentence", "run_url", "updated_at")})


def finish(hosting: dict, day: date, status: str, permalink: str | None) -> None:
    """After the publish job: mark today's preview published (or failed)."""
    s = read_latest(hosting)
    if s.get("date") != day.isoformat():
        s = {"date": day.isoformat()}
    s |= {"status": status, "permalink": permalink, "updated_at": datetime.now(timezone.utc).isoformat()}
    write(hosting, s, notify=False)


def summary(s: dict, hosting: dict) -> str:
    """Markdown for the run page, so the post can be read right where it is approved."""
    if s["status"] != "ready":
        return f"## WORLDLINE {s['date']}: {s['status']}\n"
    # raw.githubusercontent.com has the image at once; the Pages copy takes a minute to appear.
    raw = (f"https://raw.githubusercontent.com/{hosting['repo']}/{hosting['branch']}/"
           f"{hosting['folder']}/{s['image_url'].rsplit('/', 1)[-1]}")
    quoted = "\n".join("> " + line for line in s["caption"].splitlines())
    return (f"## WORLDLINE No. {s['number']:03d} · {s['date']}\n\n"
            f"Approve to publish exactly this image and caption to Instagram.\n\n"
            f"<img src=\"{raw}\" width=\"420\">\n\n{quoted}\n")
