"""Free public image hosting on GitHub Pages (no credit card).

The post image is committed to the Pages branch of this (public) repo through the GitHub
Contents API, then we wait until https://OWNER.github.io/REPO/posts/<file>.jpg answers
200 with Content-Type image/jpeg, because Instagram downloads the image itself.

Token: GITHUB_TOKEN. GitHub Actions provides it automatically (workflow needs
`permissions: contents: write`). Locally, if GITHUB_TOKEN isn't set, your `gh auth login`
session is used.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import time
from pathlib import Path

import httpx

from .config import secret

log = logging.getLogger(__name__)
API = "https://api.github.com"


class HostingError(RuntimeError):
    pass


def github_token() -> str:
    """GITHUB_TOKEN if set (GitHub Actions, or .env); otherwise your local `gh` login."""
    tok = secret("GITHUB_TOKEN", required=False)
    if tok:
        return tok
    import shutil
    import subprocess
    gh = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    try:
        out = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        out = None
    if out and out.returncode == 0 and out.stdout.strip():
        return out.stdout.strip()
    raise HostingError("No GitHub token: set GITHUB_TOKEN, or sign in with `gh auth login`.")


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {github_token()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def public_url(hosting: dict, name: str) -> str:
    return f"{hosting['base_url'].rstrip('/')}/{hosting['folder']}/{name}"


def _contents_url(hosting: dict, path: str) -> str:
    if "OWNER" in hosting["repo"]:
        raise HostingError("Set [hosting] repo and base_url in config.toml first.")
    return f"{API}/repos/{hosting['repo']}/contents/{path}"


def get_file(hosting: dict, path: str) -> bytes | None:
    """A file from the Pages branch, or None if it isn't there."""
    with httpx.Client(headers=_headers(), timeout=60) as c:
        r = c.get(_contents_url(hosting, path), params={"ref": hosting["branch"]})
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise HostingError(f"GitHub read failed: HTTP {r.status_code}")
    return base64.b64decode(r.json()["content"])


def put_file(hosting: dict, path: str, data: bytes, message: str) -> None:
    """Commit a file to the Pages branch, creating or replacing it. Unchanged files are left alone."""
    url = _contents_url(hosting, path)
    with httpx.Client(headers=_headers(), timeout=120) as c:
        for attempt in range(4):
            existing = c.get(url, params={"ref": hosting["branch"]})
            body = {"message": message, "content": base64.b64encode(data).decode(), "branch": hosting["branch"]}
            if existing.status_code == 200:
                body["sha"] = existing.json()["sha"]
                if body["sha"] == hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest():
                    return
            r = c.put(url, json=body)
            if r.status_code in (200, 201):
                return
            if r.status_code != 409:   # 409 = another commit landed first: re-read and retry
                break
            time.sleep(2 * (attempt + 1))
    raise HostingError(f"GitHub upload failed: HTTP {r.status_code} {r.json().get('message', '')}")


def upload(hosting: dict, image: Path, name: str) -> str:
    """Commit `image` to the Pages branch as <folder>/<name>; return its public URL."""
    put_file(hosting, f"{hosting['folder']}/{name}", image.read_bytes(), f"Add post image {name}")
    return public_url(hosting, name)


def upload_all(hosting: dict, files: dict[str, Path]) -> list[str]:
    """Commit all images of a post at once (one commit, so one Pages build); return their public URLs."""
    if "OWNER" in hosting["repo"]:
        raise HostingError("Set [hosting] repo and base_url in config.toml first.")
    git, ref = f"{API}/repos/{hosting['repo']}/git", f"heads/{hosting['branch']}"

    with httpx.Client(headers=_headers(), timeout=120) as c:
        def call(method: str, path: str, **kw) -> dict:
            r = c.request(method, f"{git}/{path}", **kw)
            if r.status_code not in (200, 201):
                raise HostingError(f"GitHub upload failed: HTTP {r.status_code} {r.json().get('message', '')}")
            return r.json()

        blobs = {name: call("POST", "blobs", json={"content": base64.b64encode(p.read_bytes()).decode(),
                                                   "encoding": "base64"})["sha"] for name, p in files.items()}
        for attempt in range(4):
            head = call("GET", f"ref/{ref}")["object"]["sha"]
            base = call("GET", f"commits/{head}")["tree"]["sha"]
            tree = call("POST", "trees", json={"base_tree": base, "tree": [
                {"path": f"{hosting['folder']}/{n}", "mode": "100644", "type": "blob", "sha": sha}
                for n, sha in blobs.items()]})["sha"]
            if tree == base:   # already there
                break
            commit = call("POST", "commits", json={"message": f"Add post images {next(iter(files))}",
                                                   "tree": tree, "parents": [head]})["sha"]
            try:
                call("PATCH", f"refs/{ref}", json={"sha": commit, "force": False})
                break
            except HostingError:   # another commit landed first: build on top of it
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
    return [public_url(hosting, n) for n in files]


def check_image_url(url: str) -> tuple[bool, str]:
    """True when the URL answers 200 as image/jpeg (or video/mp4 for a Reel)."""
    want = "video/mp4" if url.endswith(".mp4") else "image/jpeg"
    try:
        r = httpx.get(url, timeout=60, follow_redirects=True, headers={"Cache-Control": "no-cache"})
    except httpx.HTTPError as ex:
        return False, f"request failed: {ex}"
    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if r.status_code == 200 and ctype == want:
        return True, f"200 {want}"
    return False, f"HTTP {r.status_code}, Content-Type {ctype or '(none)'}"


def wait_until_public(url: str, timeout_s: int = 600) -> None:
    """GitHub Pages usually deploys within a minute or two; poll with backoff."""
    delay, waited = 10, 0
    while True:
        ok, detail = check_image_url(url)
        if ok:
            log.info("file is public: %s (%s)", url, detail)
            return
        if waited >= timeout_s:
            raise HostingError(f"{url} still not being served after {timeout_s}s ({detail})")
        log.info("waiting for GitHub Pages (%s); retry in %ss", detail, delay)
        time.sleep(delay)
        waited += delay
        delay = min(delay * 2, 60)
