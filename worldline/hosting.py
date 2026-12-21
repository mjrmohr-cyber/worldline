"""Free public image hosting on GitHub Pages (no credit card).

The post image is committed to the Pages branch of this (public) repo through the GitHub
Contents API, then we wait until https://OWNER.github.io/REPO/posts/<file>.jpg answers
200 with Content-Type image/jpeg, because Instagram downloads the image itself.

Token: GITHUB_TOKEN. GitHub Actions provides it automatically (workflow needs
`permissions: contents: write`); for local publishing use a fine-grained token with
Contents: read and write on this repo only.
"""
from __future__ import annotations

import base64
import logging
import time
from pathlib import Path

import httpx

from .config import secret

log = logging.getLogger(__name__)
API = "https://api.github.com"


class HostingError(RuntimeError):
    pass


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {secret('GITHUB_TOKEN')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def public_url(hosting: dict, name: str) -> str:
    return f"{hosting['base_url'].rstrip('/')}/{hosting['folder']}/{name}"


def upload(hosting: dict, image: Path, name: str) -> str:
    """Commit `image` to the Pages branch as <folder>/<name>; return its public URL."""
    repo, branch = hosting["repo"], hosting["branch"]
    if "OWNER" in repo:
        raise HostingError("Set [hosting] repo and base_url in config.toml first.")
    path = f"{hosting['folder']}/{name}"
    url = f"{API}/repos/{repo}/contents/{path}"
    with httpx.Client(headers=_headers(), timeout=60) as c:
        existing = c.get(url, params={"ref": branch})
        body = {
            "message": f"Add post image {name}",
            "content": base64.b64encode(image.read_bytes()).decode(),
            "branch": branch,
        }
        if existing.status_code == 200:
            body["sha"] = existing.json()["sha"]  # re-upload of the same day replaces the file
        r = c.put(url, json=body)
        if r.status_code not in (200, 201):
            raise HostingError(f"GitHub upload failed: HTTP {r.status_code} {r.json().get('message', '')}")
    return public_url(hosting, name)


def check_image_url(url: str) -> tuple[bool, str]:
    """True when the URL answers 200 with Content-Type image/jpeg."""
    try:
        r = httpx.get(url, timeout=30, follow_redirects=True, headers={"Cache-Control": "no-cache"})
    except httpx.HTTPError as ex:
        return False, f"request failed: {ex}"
    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if r.status_code == 200 and ctype == "image/jpeg":
        return True, "200 image/jpeg"
    return False, f"HTTP {r.status_code}, Content-Type {ctype or '(none)'}"


def wait_until_public(url: str, timeout_s: int = 600) -> None:
    """GitHub Pages usually deploys within a minute or two; poll with backoff."""
    delay, waited = 10, 0
    while True:
        ok, detail = check_image_url(url)
        if ok:
            log.info("image is public: %s (%s)", url, detail)
            return
        if waited >= timeout_s:
            raise HostingError(f"{url} still not serving a JPEG after {timeout_s}s ({detail})")
        log.info("waiting for GitHub Pages (%s); retry in %ss", detail, delay)
        time.sleep(delay)
        waited += delay
        delay = min(delay * 2, 60)
