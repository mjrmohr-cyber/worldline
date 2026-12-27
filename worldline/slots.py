"""SLOTS: when a post may go out. Two slots a day, in London time, whatever the clocks are doing.

Pure decisions, no network, so every rule here is covered by tests:
  - one post per slot, at most two a day
  - a slot that is more than `window_hours` late is skipped, never caught up
  - at least `min_gap_hours` between any two posts
  - GitHub's timer often fires early or late: an early run waits for its slot, a late one goes at once
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
NAMES = ("morning", "evening")
FINAL = {"published", "skipped", "paused", "off"}   # this slot is finished: later runs leave it alone


@dataclass(frozen=True)
class Slot:
    day: date
    name: str
    start: datetime   # UTC
    end: datetime     # UTC; after this the slot is skipped

    @property
    def key(self) -> str:
        return f"{self.day.isoformat()}-{self.name}"


@dataclass(frozen=True)
class Plan:
    go: bool
    why: str
    slot: Slot | None = None
    wait_s: int = 0


def make(cfg, day: date, name: str) -> Slot:
    if name not in NAMES:
        raise ValueError(f"unknown slot {name!r}")
    s = cfg.schedule
    hour, minute = map(int, s[name].split(":"))
    # Build the wall-clock time in London, then do all arithmetic in UTC so GMT/BST can't distort it.
    start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZoneInfo(cfg.brand["timezone"])).astimezone(UTC)
    return Slot(day, name, start, start + timedelta(hours=s["window_hours"]))


def parse(cfg, key: str) -> Slot:
    """'2026-12-27-evening' -> Slot"""
    return make(cfg, date.fromisoformat(key[:10]), key[11:])


def local_day(cfg, now: datetime) -> date:
    return now.astimezone(ZoneInfo(cfg.brand["timezone"])).date()


def current(cfg, now: datetime) -> Slot | None:
    """The slot a run starting now belongs to: from `early_wait_hours` before it until it closes."""
    early = timedelta(hours=cfg.schedule["early_wait_hours"])
    for name in NAMES:
        s = make(cfg, local_day(cfg, now), name)
        if s.start - early <= now < s.end:
            return s
    return None


def by_clock(cfg, now: datetime) -> Slot:
    """For commands run by hand: always a slot, even outside the windows."""
    s = current(cfg, now)
    if s:
        return s
    day = local_day(cfg, now)
    return make(cfg, day, "morning" if now < make(cfg, day, "morning").end else "evening")


def key_of(cfg, post: dict) -> str | None:
    """The slot a history entry belongs to. Posts from before slots existed are placed by their time."""
    if post.get("slot"):
        return post["slot"]
    try:
        when = datetime.fromisoformat(post["published_at"])
    except (KeyError, ValueError):
        return None
    day = local_day(cfg, when)
    return f"{day.isoformat()}-{'morning' if when < make(cfg, day, 'morning').end + timedelta(minutes=30) else 'evening'}"


def _times(posts: list[dict]) -> list[datetime]:
    return [datetime.fromisoformat(p["published_at"]) for p in posts if p.get("published_at")]


def earliest(cfg, slot: Slot, posts: list[dict], live_times=()) -> datetime:
    """When a run for this slot should begin, keeping the gap from every earlier post."""
    gap = timedelta(hours=cfg.schedule["min_gap_hours"])
    # Begin a few minutes ahead of the slot: writing, checking and hosting the image takes that long.
    begin = slot.start - timedelta(minutes=cfg.schedule["lead_minutes"])
    return max([begin] + [t + gap for t in (*_times(posts), *live_times)])


def blocked(cfg, now: datetime, slot: Slot, posts: list[dict], live_times=(), *, window: bool = True) -> str | None:
    """Why this slot must not post right now, or None. Checked again just before publishing."""
    if any(key_of(cfg, p) == slot.key for p in posts):
        return f"{slot.key} already has a post"
    today = [p for p in posts if (key_of(cfg, p) or p.get("date", ""))[:10] == slot.day.isoformat()]
    if len(today) >= cfg.schedule["max_per_day"]:
        return f"{len(today)} posts already went out on {slot.day}"
    gap = timedelta(hours=cfg.schedule["min_gap_hours"])
    times = [*_times(posts), *live_times]
    if times and now - max(times) < gap:
        return f"less than {cfg.schedule['min_gap_hours']} hours since the last post"
    if window and now >= slot.end:
        return f"{slot.key} is more than {cfg.schedule['window_hours']} hours late"
    return None


def plan(cfg, now: datetime, posts: list[dict], state: dict, paused: bool) -> Plan:
    """What a scheduled run should do: stop, wait, or go."""
    if paused:
        return Plan(False, "publishing is paused")
    slot = current(cfg, now)
    if slot is None:
        return Plan(False, "no slot is open")
    if any(key_of(cfg, p) == slot.key for p in posts):
        return Plan(False, f"{slot.key} is already published", slot)
    seen = state.get("slots", {}).get(slot.key, {})
    if seen.get("status") in FINAL:
        return Plan(False, f"{slot.key} is already '{seen['status']}'", slot)
    if seen.get("attempts", 0) >= cfg.schedule["max_attempts_per_slot"]:
        return Plan(False, f"{slot.key} already failed {seen['attempts']} times", slot)
    begin = earliest(cfg, slot, posts)
    if begin >= slot.end:
        return Plan(False, f"{slot.key} cannot keep the gap from the last post", slot)
    why = blocked(cfg, max(now, begin), slot, posts)
    if why:
        return Plan(False, why, slot)
    wait = max(0, int((begin - now).total_seconds()))
    return Plan(True, f"{slot.key}: " + (f"waiting {wait // 60} min" if wait else "starting now"), slot, wait)
