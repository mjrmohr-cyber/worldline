"""PUBLISH: post one image, carousel or Reel to Instagram (Instagram API with Unified Login, graph.facebook.com).

Flow, per Meta's content-publishing docs (checked against v27.0, Dec 2026):
  1. GET  /<IG_ID>/content_publishing_limit   stop if the 24h quota is used up
  2. upload the JPEGs to GitHub Pages and wait until each answers 200 image/jpeg
  3. POST /<IG_ID>/media                      image_url, caption, alt_text -> container id
       (carousel: one container per slide with is_carousel_item, then a CAROUSEL container holding them)
       (Reel: media_type REELS with video_url and cover_url; Instagram takes no alt text for Reels)
  4. GET  /<container_id>?fields=status_code  until FINISHED (timeout, backoff)
  5. POST /<IG_ID>/media_publish              creation_id -> media id   (skipped by --dry-run)
  6. GET  /<media_id>?fields=permalink        and record it in data/history.json

A Story pointing to the post is shared afterwards. It is an extra: if it fails, the post stands and it is not retried.

Tokens never appear in logs: they go in the Authorization header, and any error text is
scrubbed of the token before it is shown.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import config
from .caption import CORRECTIONS

log = logging.getLogger(__name__)


class PublishError(RuntimeError):
    pass


class UnclearError(PublishError):
    """Instagram did not say whether the post went out, and looking did not settle it."""


class SkipSlot(RuntimeError):
    """A rule says not to post now (paused, too late, too close). Not a failure."""

    def __init__(self, why: str, outcome: str = "skipped"):
        super().__init__(why)
        self.outcome = outcome


def scrub(text: str, *secrets: str | None) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return re.sub(r"(access_token=)[^&\s\"']+", r"\1***", text)


@dataclass
class Instagram:
    user_id: str
    token: str
    host: str = "https://graph.facebook.com"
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
        """The Instagram account this token can post to: {"user_id", "username"}."""
        rows = self._call("GET", "me/assigned_instagram_accounts", params={"fields": "id,username"}).get("data", [])
        if self.user_id:
            rows = [r for r in rows if str(r["id"]) == str(self.user_id)]
        if len(rows) != 1:
            names = ", ".join(f"@{r.get('username')}" for r in rows) or "none"
            raise PublishError(f"expected exactly one Instagram account for this token, found: {names}")
        return {"user_id": str(rows[0]["id"]), "username": rows[0].get("username")}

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

    def create_slide(self, image_url: str, alt_text: str) -> str:
        return self._call("POST", f"{self.user_id}/media",
                          data={"image_url": image_url, "is_carousel_item": "true", "alt_text": alt_text})["id"]

    def create_carousel(self, slides: list[str], caption: str) -> str:
        return self._call("POST", f"{self.user_id}/media",
                          data={"media_type": "CAROUSEL", "children": ",".join(slides), "caption": caption})["id"]

    def create_reel(self, video_url: str, cover_url: str, caption: str) -> str:
        return self._call("POST", f"{self.user_id}/media", data={"media_type": "REELS", "video_url": video_url, "cover_url": cover_url,
                                                                 "caption": caption, "share_to_feed": "true"})["id"]

    def create_story(self, url: str) -> str:
        kind = "video_url" if url.endswith(".mp4") else "image_url"
        return self._call("POST", f"{self.user_id}/media", data={"media_type": "STORIES", kind: url})["id"]

    def wait_finished(self, container_id: str, timeout_s: int = 300) -> None:
        """Poll status_code with backoff until FINISHED. Meta asks for at most ~1/min over 5 min."""
        delay, waited = 5, 0
        while True:
            status = self._call("GET", container_id, params={"fields": "status_code"}).get("status_code")
            log.info("container %s status: %s", container_id, status)
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise PublishError(f"container {container_id} is {status}; Instagram could not process the file")
            if waited >= timeout_s:
                raise PublishError(f"container {container_id} still {status} after {timeout_s}s")
            self.sleep(delay)
            waited += delay
            delay = min(delay * 2, 60)

    def recent_media(self, limit: int = 15) -> list[dict]:
        return self._call("GET", f"{self.user_id}/media",
                          params={"fields": "id,caption,permalink,timestamp", "limit": limit}).get("data", [])

    def publish(self, container_id: str) -> str:
        return self._call("POST", f"{self.user_id}/media_publish", data={"creation_id": container_id})["id"]

    def container_status(self, container_id: str) -> str | None:
        return self._call("GET", container_id, params={"fields": "status_code"}).get("status_code")

    def publish_surely(self, container_id: str, caption: str) -> str:
        """Publish once. If the answer is lost or an error, look at Instagram instead of trying again."""
        try:
            return self.publish(container_id)
        except (PublishError, KeyError) as ex:
            log.warning("publish result unclear (%s); checking Instagram", ex)
            first = ex
        status = None
        for delay in (10, 20, 40, 60):
            self.sleep(delay)
            try:
                found = find_live(self.recent_media(), caption)
                if found:
                    log.info("the post is live after all: %s", found["id"])
                    return found["id"]
                status = self.container_status(container_id)
            except PublishError as ex:
                log.warning("could not check Instagram: %s", ex)
                status = None
        if status in ("FINISHED", "ERROR", "EXPIRED"):   # Instagram says this container was never published
            raise PublishError(f"Instagram refused to publish, and nothing went live: {first}")
        raise UnclearError(f"unclear whether the post went out (container status {status}): {first}")

    # -- results (read-only) -----------------------------------------------------------
    def followers(self) -> int:
        return int(self._call("GET", self.user_id, params={"fields": "followers_count"})["followers_count"])

    def media_counts(self, media_id: str) -> dict:
        r = self._call("GET", media_id, params={"fields": "like_count,comments_count"})
        return {"likes": int(r.get("like_count", 0)), "comments": int(r.get("comments_count", 0))}

    def media_insights(self, media_id: str, reel: bool = False) -> dict | None:
        """Reach and what people did, or None if the token lacks instagram_manage_insights."""
        first = "reach,views,saved,shares,ig_reels_avg_watch_time" if reel else "reach,views,saved,shares,follows,profile_visits"
        for metrics in (first, "reach,views,saved,shares", "reach"):
            try:
                rows = self._call("GET", f"{media_id}/insights", params={"metric": metrics}).get("data", [])
            except PublishError as ex:
                if "(code 10," in str(ex):
                    return None
                if "(code 100," in str(ex) and metrics != "reach":   # this kind of post lacks one of them
                    continue
                raise
            return {r["name"]: r["values"][0]["value"] for r in rows if r.get("values")}

    def others_media(self, username: str, limit: int = 25) -> list[dict]:
        """Another professional account's newest posts, as Meta's business discovery gives them. Read-only."""
        fields = f"business_discovery.username({username}){{media.limit({limit}){{caption,permalink,timestamp,comments_count}}}}"
        return self._call("GET", self.user_id, params={"fields": fields})["business_discovery"].get("media", {}).get("data", [])

    def permalink(self, media_id: str) -> str | None:
        try:
            return self._call("GET", media_id, params={"fields": "permalink"}).get("permalink")
        except PublishError as ex:  # the post is up; a missing permalink is not a failure
            log.warning("could not read permalink: %s", ex)
            return None


@dataclass
class Post:
    kind: str          # "launch", "morning" or "evening"
    date: str
    images: list[Path]   # one, or a carousel in order
    caption: str
    alts: list[str]
    meta: dict
    video: Path | None = None   # a Reel; `images` then holds its cover
    story: Path | None = None   # the Story card, or the Reel itself


@dataclass
class Result:
    image_urls: list[str]
    container_id: str
    media_id: str | None = None
    permalink: str | None = None
    story_url: str | None = None


def image_name(day: str, kind: str, image: Path, n: int | None = None) -> str:
    """A fingerprint of the image in its name: a changed image gets a new URL, so Instagram can
    never be handed an older version still cached under the same address."""
    return f"{day}-{kind}{f'-{n}' if n else ''}-{hashlib.sha256(image.read_bytes()).hexdigest()[:10]}{image.suffix}"


def find_live(recent: list[dict], caption_text: str) -> dict | None:
    return next((m for m in recent if (m.get("caption") or "").strip() == caption_text.strip()), None)


def already_on_instagram(recent: list[dict], hist: dict, caption_text: str) -> dict | None:
    """Compare Instagram itself with history.json before posting.

    Returns the live post if this exact caption is already up (an earlier run posted it but could
    not save that). Raises if some other WORLDLINE post is missing from history: then the
    never-repeat check can't be trusted, so nothing is posted.
    """
    known = {str(p.get("media_id")) for p in hist["posts"]}
    same = find_live(recent, caption_text)
    if same:
        return same
    missing = [m for m in recent if str(m["id"]) not in known and CORRECTIONS in (m.get("caption") or "")]
    if missing:
        raise PublishError("history.json is missing a post that is live on Instagram "
                           f"({missing[0].get('permalink')}); not posting, to avoid repeating a story")
    return None


def post_one(ig: Instagram, post: Post, hosting: dict, *, dry_run: bool,
             upload=None, wait_public=None, before_publish=None) -> Result:
    """Everything for one post. With dry_run, stops right before media_publish.

    `before_publish(container)` is the last word: it may raise SkipSlot to call the post off."""
    from . import hosting as gh
    upload = upload or gh.upload_all
    wait_public = wait_public or gh.wait_until_public

    used, total = ig.publishing_quota()
    log.info("publishing quota: %d of %d used in the last 24h", used, total)
    if used >= total:
        raise PublishError(f"Instagram publishing limit reached ({used}/{total} in 24h); not posting")

    many = len(post.images) > 1
    files = {image_name(post.date, post.kind, img, n if many else None): img for n, img in enumerate(post.images, 1)}
    if post.video:
        files[image_name(post.date, post.kind, post.video)] = post.video
    if post.story and post.story != post.video:
        files[image_name(post.date, f"{post.kind}-story", post.story)] = post.story
    urls = upload(hosting, files)
    extra = urls[len(post.images):]
    if len(urls) != len(files) or len(post.images) != len(post.alts):
        raise PublishError("the images and their descriptions do not match up; not posting")
    for url in urls:
        log.info("uploaded: %s", url)
        wait_public(url)
    urls = urls[:len(post.images)]

    if post.video:
        container = ig.create_reel(extra[0], urls[0], post.caption)
    elif many:
        slides = [ig.create_slide(url, alt) for url, alt in zip(urls, post.alts)]
        for s in slides:
            ig.wait_finished(s)
        container = ig.create_carousel(slides, post.caption)
    else:
        container = ig.create_container(urls[0], post.caption, post.alts[0])
    log.info("created container %s (not published)", container)
    ig.wait_finished(container)
    result = Result(image_urls=urls, container_id=container, story_url=extra[-1] if post.story else None)
    if dry_run:
        log.info("DRY RUN: stopping before media_publish. Nothing was posted; the unused container "
                 "expires on its own within 24 hours.")
        return result

    if before_publish:
        before_publish(container)
    result.media_id = ig.publish_surely(container, post.caption)
    result.permalink = ig.permalink(result.media_id)
    log.info("PUBLISHED %s post: media %s %s", post.kind, result.media_id, result.permalink or "")
    return result


def share_story(ig: Instagram, url: str, *, dry_run: bool) -> str | None:
    """Share the post to our own Story, once. Never raises: the post itself is already out."""
    try:
        container = ig.create_story(url)
        ig.wait_finished(container)
        if dry_run:
            log.info("DRY RUN: Story ready, not shared.")
            return None
        story = ig.publish(container)
        log.info("shared to our Story: %s", story)
        return story
    except (PublishError, KeyError) as ex:
        log.warning("the Story was not shared: %s", ex)
        if dry_run:
            raise
        return None


# -- helpers -----------------------------------------------------------------------------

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
