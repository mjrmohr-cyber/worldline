"""One to four slots a day: late and early starts, GMT/BST, skipped slots, spacing, never two in one slot."""
from datetime import date, datetime, timedelta, timezone

import pytest

from worldline import config, slots

CFG = config.load()
# The rules are tested on two slots a day at fixed times; the times really in use are tested at the end.
CFG.schedule.update(morning="07:30", midday="12:30", evening="18:00", night="21:30", window_hours=5, max_per_day=2)


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def post(slot, at):
    return {"slot": slot, "date": slot[:10], "published_at": utc(at).isoformat()}


def plan(at, posts=(), state=None, paused=False):
    return slots.plan(CFG, utc(at), list(posts), state or {}, paused)


def test_london_time_in_winter_and_summer():
    assert slots.make(CFG, date(2026, 12, 28), "morning").start == utc("2026-12-28T07:30")
    assert slots.make(CFG, date(2026, 12, 28), "evening").start == utc("2026-12-28T18:00")
    assert slots.make(CFG, date(2027, 7, 1), "morning").start == utc("2027-07-01T06:30")
    assert slots.make(CFG, date(2027, 7, 1), "evening").start == utc("2027-07-01T17:00")


@pytest.mark.parametrize("day", ["2027-03-28", "2027-10-31"])     # the days the clocks change
def test_clock_change_days_keep_both_slots(day):
    m, e = (slots.make(CFG, date.fromisoformat(day), n) for n in ("morning", "evening"))
    assert e.start - m.start == timedelta(hours=10, minutes=30)
    assert m.end - m.start == timedelta(hours=5)


def test_early_run_waits_for_its_slot():
    p = plan("2026-12-28T05:41")
    assert p.go and p.slot.key == "2026-12-28-morning"
    assert p.wait_s == (105 * 60)                                  # until 07:26, a few minutes ahead of 07:30
    p = plan("2026-12-28T13:34")
    assert p.go and p.slot.name == "evening" and p.wait_s > 4 * 3600


def test_late_run_goes_at_once_but_never_after_five_hours():
    assert plan("2026-12-28T12:29") == slots.Plan(True, "2026-12-28-morning: starting now",
                                                  slots.make(CFG, date(2026, 12, 28), "morning"), 0)
    assert not plan("2026-12-28T12:30").go                         # morning missed: skipped, not caught up
    assert plan("2026-12-28T22:59").slot.name == "evening"
    assert not plan("2026-12-28T23:00").go
    assert not plan("2026-12-28T01:00").go


def test_one_post_per_slot():
    done = [post("2026-12-28-morning", "2026-12-28T07:30")]
    assert not plan("2026-12-28T08:13", done).go
    assert plan("2026-12-28T18:13", done).go


def test_two_a_day_at_most():
    done = [post("2026-12-28-morning", "2026-12-28T07:30"), post("2026-12-28-evening", "2026-12-28T18:00")]
    assert not plan("2026-12-28T18:43", done).go
    s = slots.make(CFG, date(2026, 12, 28), "evening")
    odd = [post("2026-12-28-morning", "2026-12-28T01:00"), {**post("2026-12-28-x", "2026-12-28T02:00")}]
    assert "2 posts" in slots.blocked(CFG, utc("2026-12-28T18:00"), s, odd)


def test_three_hours_between_posts():
    # A morning post recorded unusually late pushes the evening one back; it is never squeezed in.
    late = [post("2026-12-28-morning", "2026-12-28T16:00")]
    p = plan("2026-12-28T18:00", late)
    assert p.go and p.wait_s == 3600
    too_late = [post("2026-12-28-morning", "2026-12-28T20:30")]
    assert not plan("2026-12-28T21:00", too_late).go
    s = slots.make(CFG, date(2026, 12, 28), "evening")
    assert "3 hours" in slots.blocked(CFG, utc("2026-12-28T18:00"), s, [], [utc("2026-12-28T15:01")])
    assert slots.blocked(CFG, utc("2026-12-28T18:00"), s, [], [utc("2026-12-28T15:00")]) is None


def test_finished_or_twice_failed_slots_are_left_alone():
    for st in slots.FINAL:
        assert not plan("2026-12-28T08:00", state={"slots": {"2026-12-28-morning": {"status": st}}}).go
    once = {"slots": {"2026-12-28-morning": {"status": "error", "attempts": 1}}}
    twice = {"slots": {"2026-12-28-morning": {"status": "error", "attempts": 2}}}
    assert plan("2026-12-28T08:00", state=once).go
    assert not plan("2026-12-28T08:00", state=twice).go
    assert plan("2026-12-28T18:00", state=twice).go                # the evening slot starts fresh


def test_paused_means_no_run_at_all():
    assert not plan("2026-12-28T08:00", paused=True).go


def test_posts_from_before_slots_existed_are_placed_by_time():
    old = {"date": "2026-12-27", "published_at": "2026-12-27T12:23:33+00:00"}
    assert slots.key_of(CFG, old) == "2026-12-27-morning"
    assert slots.key_of(CFG, {**old, "published_at": "2026-12-25T17:56:13+00:00"}) == "2026-12-25-evening"
    p = plan("2026-12-27T17:40", [old])
    assert p.go and p.slot.key == "2026-12-27-evening"


def test_real_github_timer_starts_this_week_would_have_filled_most_slots():
    """The start times GitHub actually gave from 23 to 27 December."""
    starts = ["2026-12-24T05:55", "2026-12-24T13:42", "2026-12-24T19:39", "2026-12-25T05:49", "2026-12-25T13:34",
              "2026-12-25T19:27", "2026-12-26T05:41", "2026-12-26T11:56", "2026-12-26T17:37", "2026-12-27T05:32",
              "2026-12-27T12:02"]
    posts = []
    for s in starts:
        p = plan(s, posts)
        if p.go:
            posts.append(post(p.slot.key, (utc(s) + timedelta(seconds=p.wait_s)).isoformat()[:16]))
    assert [p["slot"][8:] for p in posts] == ["24-morning", "24-evening", "25-morning", "25-evening", "26-morning",
                                              "26-evening", "27-morning"]


def test_workflow_conditions_never_compare_with_zero():
    """GitHub treats an empty value as equal to '0', so such a condition is true for steps that never ran."""
    import re
    text = (config.ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
    assert not re.search(r"== *'?0'?", text)
    assert text.count("outputs.ready == 'true'") == 2


@pytest.mark.parametrize("n, names", [(1, ["evening"]), (2, ["morning", "evening"]), (3, ["morning", "midday", "evening"]), (4, list(slots.NAMES))])
def test_one_to_four_posts_never_overlap_or_crowd(n, names):
    cfg = config.load()
    cfg.schedule["max_per_day"] = n
    day = [slots.make(cfg, date(2027, 1, 5), x) for x in slots.active(cfg)]
    assert [s.name for s in day] == names
    for a, b in zip(day, day[1:]):
        assert a.end <= b.start and b.start - a.start >= timedelta(hours=3)
    assert slots.make(cfg, date(2027, 1, 5), "night").end == utc("2027-01-05T23:30")
    posts, t = [], utc("2027-01-05T00:00")      # a try every half hour, posting as soon as allowed
    while t < utc("2027-01-06T00:00"):
        p = slots.plan(cfg, t, posts, {}, False)
        if p.go:
            posts.append(post(p.slot.key, (t + timedelta(seconds=p.wait_s)).isoformat()[:16]))
        t += timedelta(minutes=30)
    assert len(posts) == n


def test_a_finished_slot_does_not_hide_the_next():
    cfg = config.load()
    cfg.schedule["max_per_day"] = 3
    p = slots.plan(cfg, utc("2027-01-05T09:00"), [post("2027-01-05-morning", "2027-01-05T07:30")], {}, False)
    assert p.go and p.slot.name == "midday"


DAY = date(2026, 12, 30)


def real(n=4):
    cfg = config.load()
    cfg.schedule["max_per_day"] = n
    return cfg


def test_the_four_times_in_use():
    cfg = real()
    day = [slots.make(cfg, date(2027, 1, 5), n) for n in slots.active(cfg)]
    assert [s.start.strftime("%H:%M") for s in day] == ["07:30", "12:00", "16:30", "20:30"]
    assert all(s.end - s.start == timedelta(hours=3) for s in day)
    # A very late post pushes the next one back or out: they are never bunched.
    late = [post("2027-01-05-midday", "2027-01-05T14:50")]
    p = slots.plan(cfg, utc("2027-01-05T15:00"), late, {}, False)
    assert p.slot.name == "evening" and p.wait_s == (2 * 60 + 50) * 60


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_half_the_posts_are_reels_and_every_time_of_day_gets_as_many(n):
    from collections import Counter
    cfg, every = real(n), len(slots.REELS[n])
    days = [DAY + timedelta(days=d) for d in range(every * 7)]      # every weekday, every row
    reels = Counter(x for d in days for x in slots.reel_slots(cfg, d))
    assert set(reels.values()) == {len(days) // 2} and set(reels) == set(slots.active(cfg))
    if n == 4:
        assert all(len(slots.reel_slots(cfg, d)) == 2 for d in days)
        three_weeks = Counter(x for d in days[:21] for x in slots.reel_slots(cfg, d))
        assert max(three_weeks.values()) - min(three_weeks.values()) <= 1


def test_a_short_allowance_keeps_only_the_reels():
    cfg = real()
    cfg.schedule["reels_only"] = True
    for d in range(6):
        day = DAY + timedelta(days=d)
        assert slots.active(cfg, day) == slots.reel_slots(cfg, day) and len(slots.active(cfg, day)) == 2
        # Two image posts already out must not block the Reels.
        images = [n for n in slots.NAMES if n not in slots.active(cfg, day)]
        out = [post(f"{day}-{n}", f"{day}T00:0{k}") for k, n in enumerate(images)]
        s = slots.make(cfg, day, slots.active(cfg, day)[-1])
        assert slots.blocked(cfg, s.start, s, out) is None


def test_a_reel_stopped_by_the_allowance_waits_an_hour_while_its_slot_is_open():
    cfg = real()
    state = {"slots": {"2027-01-05-midday": {"status": "waiting", "at": "2027-01-05T12:05:00+00:00"}}}
    p = slots.plan(cfg, utc("2027-01-05T12:10"), [], state, False)
    assert p.go and p.slot.name == "midday" and p.wait_s == 55 * 60
    state["slots"]["2027-01-05-midday"]["at"] = "2027-01-05T14:20:00+00:00"
    assert slots.plan(cfg, utc("2027-01-05T14:25"), [], state, False).slot.name == "evening"


def test_each_run_starts_the_next_but_never_without_a_note():
    text = (config.ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
    step = text[text.index("Start the run for the next slot"):]
    assert "outputs.go == 'true' && needs.record.result == 'success'" in step and "dry_run=false" in step
