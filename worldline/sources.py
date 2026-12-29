"""GATHER: pull the last N hours of headlines and summaries from the configured RSS feeds."""
from __future__ import annotations

import calendar
import html
import logging
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone

import feedparser
import httpx

from .config import Config, Feed

log = logging.getLogger(__name__)
UA = "WorldlineBot/1.0 (RSS reader; one request per feed per run)"
MAX_SUMMARY = 1500
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


@dataclass
class Item:
    outlet: str        # short outlet name, e.g. "BBC"
    title: str
    summary: str
    link: str
    published: datetime

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published"] = self.published.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Item":
        d = dict(d)
        d["published"] = datetime.fromisoformat(d["published"])
        return cls(**d)


def clean(text: str) -> str:
    text = html.unescape(_TAG.sub(" ", text or ""))
    return _WS.sub(" ", text).strip()


def parse_feed(feed: Feed, content: bytes, now: datetime, window: timedelta) -> list[Item]:
    parsed = feedparser.parse(content)
    items: list[Item] = []
    for e in parsed.entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if not t:
            continue  # undated items can't be placed in the 24h window
        published = datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)
        if now - published > window or published - now > timedelta(hours=1):
            continue
        title = clean(e.get("title", ""))
        if not title:
            continue
        # Only what the feed itself publishes. Article pages are never read: several outlets forbid AI use of them.
        summary = max([clean(e.get("summary", "") or e.get("description", ""))]
                      + [clean(c.get("value", "")) for c in e.get("content", [])], key=len)
        if len(summary) > MAX_SUMMARY:
            summary = summary[:MAX_SUMMARY].rsplit(" ", 1)[0] + "…"
        items.append(Item(feed.short, title, summary, e.get("link", ""), published))
    return items


def gather(cfg: Config, now: datetime | None = None) -> list[Item]:
    now = now or datetime.now(timezone.utc)
    window = timedelta(hours=cfg.pick["window_hours"])
    items: list[Item] = []
    with httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True) as client:
        for feed in cfg.feeds:
            try:
                r = client.get(feed.url)
                r.raise_for_status()
                got = parse_feed(feed, r.content, now, window)
                log.info("feed %-10s %3d items in window", feed.short, len(got))
                items.extend(got)
            except Exception as ex:  # one dead feed must not stop the run
                log.warning("feed %s failed: %s", feed.short, ex)
    # Drop exact duplicate links (some feeds repeat items).
    seen, unique = set(), []
    for it in items:
        key = it.link or (it.outlet, it.title)
        if key not in seen:
            seen.add(key)
            unique.append(it)
    return unique
