"""PUBLISH: post one image to Instagram (Instagram API with Instagram Login, graph.instagram.com).

Flow, per Meta's content-publishing docs (checked against v27.0, Dec 2026):
  1. GET  /<IG_ID>/content_publishing_limit   stop if the 24h quota is used up
  2. upload the JPEG to GitHub Pages and wait until it answers 200 image/jpeg
  3. POST /<IG_ID>/media                      image_url, caption, alt_text -> container id
  4. GET  /<container_id>?fields=status_code  until FINISHED (timeout, backoff)
  5. POST /<IG_ID>/media_publish              creation_id -> media id   (skipped by --dry-run)
  6. GET  /<media_id>?fields=permalink        and record it in data/history.json

Tokens never appear in logs: they go in the Authorization header (or, for the refresh call
that requires it, the query string of a request whose URL is never logged), and any error
text is scrubbed of the token before it is shown.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import config

log = logging.getLogger(__name__)


class PublishError(RuntimeError):
    pass


def scrub(text: str, *secrets: str | None) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return re.sub(r"(access_token=)[^&\s\"']+", r"\1***", text)


@dataclass
class Instagram:
    user_id: str
    token: str
    host: str = "https://graph.instagram.com"
    version: str = "v27.0"
    client: httpx.Client | None = None
    sleep = staticmethod(time.sleep)

    @classmethod
    def from_env(cls, ig_cfg: dict) -> "Instagram":
        return cls(user_id=config.secret("IG_USER_ID"), token=config.secret("IG_ACCESS_TOKEN"),
                   host=ig_cfg["graph_host"], version=ig_cfg["api_version"])

    def _http(self) -> httpx.Client:
        if self.client is None:
            self.client = httpx.Client(timeout=90, headers={"Authorization": f"Bearer {self.token}"})
        return self.client

    def _call(self, method: str, path: str, **kw) -> dict:
        url = f"{self.host}/{self.version}/{path.lstrip('/')}"
        try:
            r = self._http().request(method, url, **kw)
        except httpx.HTTPError as ex:
            raise PublishError(scrub(f"{method} {path}: {ex}", self.token)) from None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or "error" in body:
            err = body.get("error", {})
            msg = err.get("message") or r.text[:300]
            raise PublishError(scrub(f"{method} {path}: HTTP {r.status_code} {msg} "
                                     f"(code {err.get('code')}, subcode {err.get('error_subcode')})", self.token))
        return body

    # -- the API calls --------------------------------------------------------------
    def whoami(self) -> dict:
        return self._call("GET", "me", params={"fields": "user_id,username,account_type"})

    def publishing_quota(self) -> tuple[int, int]:
        """(used, total) in the current 24h window."""
        data = self._call("GET", f"{self.user_id}/content_publishing_limit",
                          params={"fields": "quota_usage,config"}).get("data", [{}])
        row = data[0] if data else {}
        used = int(row.get("quota_usage", 0))
        total = int((row.get("config") or {}).get("quota_total", 100))
        return used, total

    def create_container(self, image_url: str, caption: str, alt_text: str) -> str:
        return self._call("POST", f"{self.user_id}/media",
                          data={"image_url": image_url, "caption": caption, "alt_text": alt_text})["id"]

    def wait_finished(self, container_id: str, timeout_s: int = 300) -> None:
        """Poll status_code with backoff until FINISHED. Meta asks for at most ~1/min over 5 min."""
        delay, waited = 5, 0
        while True:
            status = self._call("GET", container_id, params={"fields": "status_code"}).get("status_code")
            log.info("container %s status: %s", container_id, status)
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise PublishError(f"container {container_id} is {status}; Instagram could not process the image")
            if waited >= timeout_s:
                raise PublishError(f"container {container_id} still {status} after {timeout_s}s")
            self.sleep(delay)
            waited += delay
            delay = min(delay * 2, 60)

    def publish(self, container_id: str) -> str:
        return self._call("POST", f"{self.user_id}/media_publish", data={"creation_id": container_id})["id"]

    def permalink(self, media_id: str) -> str | None:
        try:
            return self._call("GET", media_id, params={"fields": "permalink"}).get("permalink")
        except PublishError as ex:  # the post is up; a missing permalink is not a failure
            log.warning("could not read permalink: %s", ex)
            return None


@dataclass
class Post:
    kind: str          # "launch" or "daily"
    date: str
    image: Path
    caption: str
    alt_text: str
    meta: dict


@dataclass
class Result:
    image_url: str
    container_id: str
    media_id: str | None = None
    permalink: str | None = None


def post_one(ig: Instagram, post: Post, hosting: dict, *, dry_run: bool,
             upload=None, wait_public=None) -> Result:
    """Everything for one post. With dry_run, stops right before media_publish."""
    from . import hosting as gh
    upload = upload or gh.upload
    wait_public = wait_public or gh.wait_until_public

    used, total = ig.publishing_quota()
    log.info("publishing quota: %d of %d used in the last 24h", used, total)
    if used >= total:
        raise PublishError(f"Instagram publishing limit reached ({used}/{total} in 24h); not posting")

    name = f"{post.date}-{post.kind}.jpg"
    url = upload(hosting, post.image, name)
    log.info("uploaded image: %s", url)
    wait_public(url)

    container = ig.create_container(url, post.caption, post.alt_text)
    log.info("created container %s (not published)", container)
    ig.wait_finished(container)
    result = Result(image_url=url, container_id=container)
    if dry_run:
        log.info("DRY RUN: stopping before media_publish. Nothing was posted; the unused container "
                 "expires on its own within 24 hours.")
        return result

    result.media_id = ig.publish(container)
    result.permalink = ig.permalink(result.media_id)
    log.info("PUBLISHED %s post: media %s %s", post.kind, result.media_id, result.permalink or "")
    return result


# -- token refresh -----------------------------------------------------------------------

def refresh_token(ig_cfg: dict, token: str) -> tuple[str, int]:
    """Exchange a valid long-lived token (>= 24h old) for a fresh 60-day one."""
    try:
        r = httpx.get(f"{ig_cfg['graph_host']}/refresh_access_token",
                      params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=90)
        body = r.json()
    except (httpx.HTTPError, ValueError) as ex:
        raise PublishError(scrub(f"token refresh failed: {ex}", token)) from None
    if r.status_code >= 400 or "access_token" not in body:
        msg = (body.get("error") or {}).get("message", r.text[:300])
        raise PublishError(scrub(f"token refresh failed: HTTP {r.status_code} {msg}", token))
    return body["access_token"], int(body.get("expires_in", 0))


def write_env_value(path: Path, key: str, value: str) -> None:
    """Set KEY=value in a .env file, keeping every other line as it is."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if re.match(rf"\s*{re.escape(key)}\s*=", line):
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def mask_in_actions(value: str) -> None:
    """Tell GitHub Actions to hide this value in every later log line."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{value}", flush=True)
