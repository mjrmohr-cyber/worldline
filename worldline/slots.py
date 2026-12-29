"""SLOTS: when a post may go out. One to four slots a day, in London time, whatever the clocks are doing.

Pure decisions, no network, so every rule here is covered by tests:
  - one post per slot, and at most `max_per_day` (set by learn.py, never more than 4)
  - a slot more than `window_hours` late, or overtaken by the next one, is skipped, never caught up
  - at least `min_gap_hours` between any two posts
  - GitHub's timer often fires early or late: an early run waits for its slot, a late one goes at once
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
NAMES = ("morning", "midday", "evening", "night")   # in order of the day
IN_USE = {1: ("evening",), 2: ("morning", "evening"), 3: ("morning", "midday", "evening"), 4: NAMES}
# Which slots are Reels, by number of posts a day. One row per day, in turn: half the posts, and every time of day gets
# as many Reels as image posts, so comparing the two is fair.
REELS = {1: [(0,), ()], 2: [(0,), (1,)], 3: [(0, 2), (1,), (0,), (1, 2), (2,), (0, 1)],
         4: [(0, 2), (1, 3), (0, 3), (1, 2), (0, 1), (2, 3)]}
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


def active(cfg, day: date | None = None) -> tuple[str, ...]:
    """The slots in use, for the number of posts a day. When the Claude allowance is short, only that day's Reels."""
    names = IN_USE[min(4, max(1, cfg.schedule["max_per_day"]))]
    if day and cfg.schedule.get("reels_only"):
        return reel_slots(cfg, day) or names
    return names


def reel_slots(cfg, day: date) -> tuple[str, ...]:
    names = IN_USE[min(4, max(1, cfg.schedule["max_per_day"]))]
    rows = REELS[len(names)]
    return tuple(names[i] for i in rows[day.toordinal() % len(rows)])


def make(cfg, day: date, name: str) -> Slot:
    if name not in NAMES:
        raise ValueError(f"unknown slot {name!r}")
    s = cfg.schedule
    zone = ZoneInfo(cfg.brand["timezone"])

    # Build the wall-clock time in London, then do all arithmetic in UTC so GMT/BST can't distort it.
    def at(which: str) -> datetime:
        hour, minute = map(int, s[which].split(":"))
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).astimezone(UTC)
    start = at(name)
    midnight = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone).astimezone(UTC)
    later = [at(n) for n in active(cfg, day) if NAMES.index(n) > NAMES.index(name)]
    return Slot(day, name, start, min([start + timedelta(hours=s["window_hours"]), midnight, *later]))


def parse(cfg, key: str) -> Slot:
    """'2026-12-27-evening' -> Slot"""
    return make(cfg, date.fromisoformat(key[:10]), key[11:])


def local_day(cfg, now: datetime) -> date:
    return now.astimezone(ZoneInfo(cfg.brand["timezone"])).date()


def open_slots(cfg, now: datetime) -> list[Slot]:
    """The slots a run starting now could fill: from `early_wait_hours` before each until it closes."""
    early = timedelta(hours=cfg.schedule["early_wait_hours"])
    day = local_day(cfg, now)
    today = [make(cfg, day, n) for n in active(cfg, day)]
    return [s for s in today if s.start - early <= now < s.end]


def current(cfg, now: datetime) -> Slot | None:
    return next(iter(open_slots(cfg, now)), None)


def by_clock(cfg, now: datetime) -> Slot:
    """For commands run by hand: always a slot, even outside the windows."""
    s = current(cfg, now)
    if s:
        return s
    day = local_day(cfg, now)
    today = [make(cfg, day, n) for n in active(cfg, day)]
    return next((x for x in today if now < x.end), today[-1])


def key_of(cfg, post: dict) -> str | None:
    """The slot a history entry belongs to. Posts from before slots existed are placed by their time."""
    if post.get("slot"):
        return post["slot"]
    try:
        when = datetime.fromisoformat(post["published_at"])
    except (KeyError, ValueError):
        return None
    day = local_day(cfg, when)
    return f"{day.isoformat()}-{'morning' if when < make(cfg, day, 'morning').start + timedelta(hours=5, minutes=30) else 'evening'}"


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
    first = None
    for slot in open_slots(cfg, now):   # a finished slot must not hide the next one
        p = _plan_slot(cfg, now, posts, state, slot)
        if p.go:
            return p
        first = first or p
    return first or Plan(False, "no slot is open")


def _plan_slot(cfg, now: datetime, posts: list[dict], state: dict, slot: Slot) -> Plan:
    if any(key_of(cfg, p) == slot.key for p in posts):
        return Plan(False, f"{slot.key} is already published", slot)
    seen = state.get("slots", {}).get(slot.key, {})
    if seen.get("status") in FINAL:
        return Plan(False, f"{slot.key} is already '{seen['status']}'", slot)
    if seen.get("attempts", 0) >= cfg.schedule["max_attempts_per_slot"]:
        return Plan(False, f"{slot.key} already failed {seen['attempts']} times", slot)
    begin = earliest(cfg, slot, posts)
    if seen.get("status") == "waiting":     # the Claude allowance ran out: give it time to come back
        begin = max(begin, datetime.fromisoformat(seen["at"]) + timedelta(minutes=cfg.schedule["allowance_retry_minutes"]))
    if begin >= slot.end:
        return Plan(False, f"{slot.key} cannot start in time", slot)
    why = blocked(cfg, max(now, begin), slot, posts)
    if why:
        return Plan(False, why, slot)
    wait = max(0, int((begin - now).total_seconds()))
    return Plan(True, f"{slot.key}: " + (f"waiting {wait // 60} min" if wait else "starting now"), slot, wait)
