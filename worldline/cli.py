"""Command line: python -m worldline
[preview|publish|run --auto|refresh-token|check-instagram|render|brand-assets] [--dry-run]."""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import logging
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import caption, check, config, history, learn, pick, reel, render, slides, slots, sources
from .config import ROOT

log = logging.getLogger("worldline")
OUTPUT = ROOT / "output"


def today(cfg: config.Config) -> date:
    return datetime.now(ZoneInfo(cfg.brand["timezone"])).date()


def now() -> datetime:
    return datetime.now(timezone.utc)


def _slot(cfg: config.Config, args) -> slots.Slot:
    """--slot morning|midday|evening|night, or a full key like 2026-12-27-evening; by default, the one for this time of day."""
    want = getattr(args, "slot", None)
    if not want:
        return slots.by_clock(cfg, now())
    return slots.make(cfg, today(cfg), want) if want in slots.NAMES else slots.parse(cfg, want)


def accent_for(cfg: config.Config, category: str, sensitive: bool) -> str:
    return cfg.accents["Conflict"] if sensitive else cfg.accents.get(category, cfg.accents["World"])


def category_label(category: str, sensitive: bool) -> str:
    """The label always matches the colour: sensitive stories use the Conflict colour, so say Conflict."""
    return "Conflict" if sensitive else category


# ------------------------------------------------------------------ preview

def preview(cfg: config.Config, args) -> int:
    learned = learn.load(cfg)
    slot = _slot(cfg, args)
    day = slot.day
    out_dir = OUTPUT / day.isoformat() / slot.name
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("*.jpg"), *out_dir.glob("*.mp4"), out_dir / "caption.txt", out_dir / "meta.json"]:
        old.unlink(missing_ok=True)   # never leave an older post behind to be published
    hist = history.load()
    if any(slots.key_of(cfg, p) == slot.key for p in history.published(hist)) and not args.force:
        log.info("Already published for %s; nothing to do (use --force to preview anyway).", slot.key)
        return 0

    from .llm import check_auth
    log.info("Claude Code auth: %s (subscription; no API key)", check_auth())
    items = sources.gather(cfg)
    recent = history.recent_published(hist, cfg.pick["dedupe_days"])
    candidates, notes = pick.pick_candidates(items, cfg.pick, recent)
    for n in notes:
        log.info(n)
    if not candidates:
        log.warning("NO POST: no story has enough sources (or all were already posted).")
        return 2

    from .triage import triage
    choice = learn.choose(cfg, learned, slot)
    if getattr(args, "format", None):   # dry runs: show one particular format
        choice = {"settings": {**choice["settings"], "format": args.format}, "role": "best", "experiment": None,
                  "only": args.format}
    log.info("this post: %s (%s%s)", ", ".join(f"{k}={v}" for k, v in choice["settings"].items()), choice["role"],
             f", testing {choice['experiment']['name']}" if choice["experiment"] else "")
    # Dry runs may use smaller stories so the later steps get tested; publishing refuses such posts.
    bar = cfg.pick["min_significance"] - (1 if getattr(args, "test", False) else 0)
    eligible, dropped = triage(candidates, cfg.model, bar, cfg.pick["min_interest"], recent, choice["settings"]["topics"],
                               today=[p.get("kind_of_story") or "" for p in recent if (slots.key_of(cfg, p) or "")[:10] == day.isoformat()],
                               appeal=cfg.pick["min_appeal"], most=cfg.pick["max_same_subject"])
    for n in dropped:
        log.info(n)
    if not eligible:
        log.warning("NO POST: no story was significant or interesting enough. Skipping this slot.")
        return 2
    for k, r in enumerate(eligible[:12], 1):
        log.info("queue %d: %d+%d+%d %s%s: %s (%d outlets)", k, r.significance, r.interest, r.share, r.kind,
                 " (last resort)" if r.last_resort else "", r.story.items[0].title, len(r.story.outlets))

    number = history.next_number(hist)

    tries = cfg.pick["max_attempts"] + (3 if choice.get("only") else 0)
    with render.Renderer() as renderer:
        return _preview_candidates(cfg, eligible[:tries], renderer, out_dir, slot, number, choice,
                                   test=getattr(args, "test", False))


def _verified(cfg, draft, outlets: list[str], settings: dict) -> dict:
    """Everything the finished post says and shows. Images, video, caption and the final check are all built from this."""
    style = "reel" if settings["format"] == "reel" else "carousel" if draft.carousel else "single"
    return {"style": style, "cover": settings["cover"],
            "label": category_label(draft.category, draft.sensitive),
            "accent": accent_for(cfg, draft.category, draft.sensitive), "outlets": outlets,
            "hook": draft.hook, "highlight": draft.highlight, "sub": "" if draft.carousel else draft.sub,
            "what_head": draft.what_head, "what_text": draft.what_text, "sides": draft.sides,
            "why_head": draft.why_head, "why_text": draft.why_text,
            "sentence": draft.sentence, "context": draft.caption_context, "question": draft.question}


def _one_image(draft):
    """The same draft without its slides, for the single-image format."""
    return dataclasses.replace(draft, what_head="", what_text="", why_head="", why_text="", sides=[], sub=draft.sub or draft.sentence,
                               problems=[p for p in draft.problems if p[0] not in ("what", "why", "side1", "side2")])


def _counts(test: dict | None, draft, had_slides: bool, strict: bool) -> dict | None:
    """The test this post belongs to, or None when it would not be a fair comparison."""
    if not test:
        return None
    if test["name"] == "format" and not had_slides:   # compare carousels with single images only on stories rich enough for both
        return None
    if test["name"] == "hook" and (strict or draft.sensitive):   # serious stories always get the plain hook
        return None
    if test["name"] == "question" and not draft.question:
        return None
    return test


def _checked_draft(cfg, story, renderer, settings, strict):
    """Write, typeset and fact-check one story. Returns (draft, items, report, had_slides), or raises ValueError.

    Draft, one rewrite, then at most one trimmed version: whatever is still unsupported is taken out (a slide
    without enough confirmed facts turns the carousel into a single image) and everything left is checked again.
    """
    from .verify import verify
    from .write import as_text, outlets_for, own_count, write

    def written(**kw):
        d, used = write(story, cfg.model, settings, strict=strict, **kw)
        return (_one_image(d) if settings["format"] == "single" and d.carousel else d), used, d.carousel

    draft, items, had_slides = written()
    own = own_count(story, items)
    for attempt in (1, 2, 3):
        report, problems = None, list(draft.problems)
        log.info("attempt %d: %s", attempt, "carousel" if draft.carousel else "single image")
        if not problems:
            # Typeset before fact-checking: text that cannot fit is a rewrite, not a skip.
            shown = _verified(cfg, draft, outlets_for(draft.source_ids, items), settings)
            if shown["style"] == "reel":
                try:
                    reel.make(renderer, shown)
                except render.OverflowError_ as ex:
                    problems.append(("hook", f"{ex}; use fewer or shorter words"))
            for spec in slides.specs(shown) if shown["style"] != "reel" else []:
                try:
                    renderer.slide(spec)
                except render.OverflowError_ as ex:
                    problems.append((spec["parts"][0], f"{ex}; use fewer or shorter words"))
        if not problems:
            report = verify(draft, items, cfg.model, own, story.credit)
            problems = report.flags
        if not problems:
            return draft, items, report, had_slides and (draft.carousel or settings["format"] == "single")
        log.info("attempt %d flagged:\n  - %s", attempt, "\n  - ".join(as_text(problems)))
        if attempt == 1:
            draft, items, had_slides = written(feedback=as_text(problems), previous=draft)
        elif attempt == 2:
            trimmed = draft.without({part for part, _ in problems})
            if trimmed is None:
                break
            log.info("removed the unsupported parts (now a %s); checking everything again",
                     "carousel" if trimmed.carousel else "single image")
            draft = trimmed
    raise ValueError("still flagged after one rewrite")


def _preview_candidates(cfg, candidates, renderer, out_dir, slot, number, choice, test=False) -> int:
    from .llm import RefusedError
    from .write import outlets_for

    settings, reasons = choice["settings"], []
    for rated in candidates:
        story = rated.story
        log.info("candidate (%d outlets: %s): %s", len(story.outlets), ", ".join(story.outlets), story.items[0].title)
        try:
            draft, items_used, report, had_slides = _checked_draft(cfg, story, renderer, settings, rated.strict)
            if choice.get("only") == "carousel" and not draft.carousel:   # a real post would use the single image
                raise ValueError("this dry run is for a carousel, and the story has too few shared facts for one")
            if rated.war:
                draft.question = ""
            counted = _counts(choice["experiment"], draft, had_slides or choice.get("any_story", False), rated.strict)
            if settings["question"] == "without":
                draft.question = ""
            outlets = outlets_for(draft.source_ids, items_used)
            verified = _verified(cfg, draft, outlets, settings)
            sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
            made, film = [], None
            if verified["style"] == "reel":
                video, cover = out_dir / "reel.mp4", out_dir / "cover.jpg"
                shown = reel.make(renderer, verified, video, cover)
                film = {"file": video.name, "sha256": sha(video), "cover": cover.name, "cover_sha256": sha(cover), **shown}
            else:
                for n, spec in enumerate(slides.specs(verified), 1):
                    path = out_dir / f"{n}.jpg"
                    shown = renderer.slide(spec, path)
                    made.append({"file": path.name, "sha256": sha(path), "alt": spec["alt"], **shown})
        except (ValueError, RefusedError, render.OverflowError_) as ex:
            reasons.append(f"{story.items[0].title}: {ex}")
            log.info("-> moving to next story (%s)", ex)
            continue

        card = None
        if not film:
            try:
                path = out_dir / "story.jpg"
                shown = renderer.slide(slides.story_spec(verified), path, tall=True)
                card = {"file": path.name, "sha256": sha(path), **shown}
            except render.OverflowError_ as ex:
                log.warning("no Story card: %s", ex)
        tags = draft.hashtags if settings["hashtags"] == "few" else []
        text = caption.build(draft.sentence, draft.caption_context, outlets, tags, draft.question)
        (out_dir / "caption.txt").write_text(text, encoding="utf-8")
        parts = [p for p in draft.parts() if not (p == "sub" and draft.carousel)]
        meta = {
            "date": slot.day.isoformat(), "slot": slot.key, "test": test, "number": number,
            "sentence": draft.sentence, "hook": draft.hook, "style": verified["style"],
            "category": verified["label"], "topic": draft.category, "sensitive": draft.sensitive,
            "kind_of_story": rated.kind, "war": rated.war, "experiment": counted, "role": choice["role"],
            "credit": story.credit, "strict": rated.strict, "reel": film, "story": card,
            "features": {"format": verified["style"], "topic": rated.kind, "cover": verified["cover"],
                         "hook_style": "plain" if rated.strict else settings["hook"], "hook_words": len(draft.hook.split()),
                         "hook_question": "?" in draft.hook, "caption_chars": len(text), "caption": settings["caption"],
                         "question": bool(draft.question), "hashtags": len(tags), "sources": len(outlets),
                         "topics": settings["topics"], "significance": rated.significance, "interest": rated.interest,
                         "share": rated.share, "seconds": film["seconds"] if film else None},
            "hooks_considered": draft.hooks,
            "hashtags": tags, "outlets": outlets, "links": story.links,
            "vector": dict(list(sorted(story.vector.items(), key=lambda kv: -kv[1]))[:40]),
            "verified": verified, "parts": parts, "slides": made,
            "verification": [c for c in report.claims if c["part"] in parts],
            "sources": [i.to_dict() for i in items_used], "model": cfg.model,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        check.require_ok(out_dir)
        log.info("Preview ready and final check passed: %s (%s, %d image(s))", out_dir, verified["style"], len(made) or 1)
        print(text)
        return 0

    log.warning("NO POST: every significant story failed the checks. Skipping this slot.\n  - %s",
                "\n  - ".join(reasons))
    return 2


# ------------------------------------------------------------------ design tools

def render_json(cfg: config.Config, args) -> int:
    """Render posts from a JSON list of specs (design testing; no API calls)."""
    specs = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    out = Path(args.out)
    from .typography import smarten
    with render.Renderer() as r:
        for spec in specs:
            sentence = smarten(spec["sentence"])
            highlight = smarten(spec["highlight"]) if spec.get("highlight") else None
            cat = spec.get("category", "World")
            accent = accent_for(cfg, cat, spec.get("sensitive", False))
            html = render.post_html(
                sentence=sentence, highlight=highlight,
                category=spec.get("category_label") or category_label(cat, spec.get("sensitive", False)),
                accent=accent,
                number=spec.get("number", 1), day=date.fromisoformat(spec["date"]) if spec.get("date") else today(cfg),
                sources=spec["sources"], brand=cfg.brand["name"], tagline=cfg.brand["tagline"])
            fit = r.post(html, out / f"{spec['name']}.jpg")
            print(f"{spec['name']:>14}: {len(sentence.split())} words, {fit.size}px, {fit.lines} lines")
    return 0


def brand_assets(cfg: config.Config, args) -> int:
    out = ROOT / "assets" / "brand"
    render.render_profile(out / "profile.jpg")
    render_launch(cfg, out, today(cfg))
    print(f"wrote profile.jpg, launch.jpg, launch-caption.txt and launch-meta.json in {out}")
    return 0


def render_launch(cfg: config.Config, out: Path, day: date) -> Path:
    """The launch post (No. 000). Published before any daily story; dated the day it goes out."""
    outlets = list(dict.fromkeys(f.short for f in cfg.feeds))
    html = render.post_html(sentence=caption.LAUNCH_SENTENCE, highlight="one sentence", category="Introducing",
                            accent=cfg.accents["World"], number="000", day=day, sources=outlets,
                            brand=cfg.brand["name"], tagline=cfg.brand["tagline"])
    with render.Renderer() as r:
        r.post(html, out / "launch.jpg")
    (out / "launch-caption.txt").write_text(caption.build_launch(outlets), encoding="utf-8")
    meta = {"kind": "launch", "date": day.isoformat(), "number": 0, "sentence": caption.LAUNCH_SENTENCE,
            "alt_text": f"Newsprint-style card from WORLDLINE reading: \u201c{caption.LAUNCH_SENTENCE}\u201d"}
    (out / "launch-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out / "launch.jpg"


# ------------------------------------------------------------------ Instagram

def _load_launch(cfg: config.Config, day: date) -> "publish.Post":
    from . import publish
    out = OUTPUT / day.isoformat() / "launch"
    out.mkdir(parents=True, exist_ok=True)
    image = render_launch(cfg, out, day)  # dated the day it actually goes out
    meta = json.loads((out / "launch-meta.json").read_text(encoding="utf-8"))
    return publish.Post("launch", day.isoformat(), [image], caption.build_launch(list(dict.fromkeys(f.short for f in cfg.feeds))),
                        [meta["alt_text"]], meta)


def _load_post(slot: slots.Slot) -> "publish.Post":
    """The exact files made by `preview` for this slot, if they pass the final check."""
    from . import publish
    d = OUTPUT / slot.day.isoformat() / slot.name
    if not (d / "meta.json").exists():
        raise publish.PublishError(f"No preview for {slot.key}: run `python -m worldline preview` first.")
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    if meta.get("slot") != slot.key:
        raise publish.PublishError(f"{d / 'meta.json'} is for {meta.get('slot')}, not {slot.key}.")
    check.require_ok(d)
    text = (d / "caption.txt").read_text(encoding="utf-8")
    if meta.get("reel"):
        film = d / meta["reel"]["file"]
        return publish.Post(slot.name, slot.day.isoformat(), [d / meta["reel"]["cover"]], text, [""], meta, video=film, story=film)
    bad = check.story_problems(d, meta)
    if bad:
        log.warning("the Story will not be shared: %s", "; ".join(bad))
    return publish.Post(slot.name, slot.day.isoformat(), [d / s["file"] for s in meta["slides"]], text,
                        [s["alt"] for s in meta["slides"]], meta, story=None if bad else d / meta["story"]["file"])


def _actions_output(**values) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in values.items():
                f.write(f"{k}={' '.join(str(v).split())[:500]}\n")


def publish_cmd(cfg: config.Config, args) -> int:
    """Post exactly one thing: the launch post if it hasn't gone out yet, else this slot's preview."""
    from . import publish
    if history.next_publish_kind(history.load()) == "launch":
        if getattr(args, "cloud", False):
            raise publish.PublishError("history.json has no launch post; refusing to post (is it up to date?)")
        return _publish_launch(cfg, args)
    try:
        outcome = _publish_slot(cfg, args)
    except publish.SkipSlot as ex:
        log.warning("Not posting: %s", ex)
        _actions_output(outcome=ex.outcome, why=ex)
        return 2
    except (publish.PublishError, check.CheckError) as ex:
        _actions_output(outcome="failed", why=ex)
        raise
    _actions_output(outcome=outcome)
    return 0


def _publish_launch(cfg: config.Config, args) -> int:
    from . import publish
    hist = history.load()
    post = _load_launch(cfg, today(cfg))
    ig = publish.Instagram.from_env(cfg.instagram)
    live = publish.already_on_instagram(ig.recent_media(), hist, post.caption)
    res = (publish.Result("", "", live["id"], live.get("permalink")) if live
           else publish.post_one(ig, post, cfg.hosting, dry_run=args.dry_run))
    if not args.dry_run:
        history.record_launch(hist, res.media_id, res.permalink)
        history.save(hist)
        print(f"Published launch post: {res.permalink or res.media_id}")
    return 0


def _publish_slot(cfg: config.Config, args) -> str:
    from . import publish, state
    cloud_run, dry = getattr(args, "cloud", False), args.dry_run
    learn.load(cfg)   # how many posts a day
    slot = _slot(cfg, args)
    hist = history.load()
    if not dry and any(slots.key_of(cfg, p) == slot.key for p in history.published(hist)):
        log.info("%s is already published; nothing to do.", slot.key)
        return "published"
    if cloud_run and not dry and os.environ.get("AUTO_PUBLISH", "").strip() != "true":
        raise publish.SkipSlot("automatic publishing is off (AUTO_PUBLISH is not \"true\")", "off")

    ig = publish.Instagram.from_env(cfg.instagram)
    recent = ig.recent_media()
    if cloud_run and not dry and _settle_pending(cfg, ig, recent, hist, slot):
        return "published" if history.in_slot(hist, slot.key) else "settled"

    post = _load_post(slot)
    if post.meta.get("test") and not dry:
        raise publish.PublishError("this preview was made for a dry run; refusing to post it")
    log.info("%s%s: %s", "DRY RUN: " if dry else "", slot.key, f"{len(post.images)} image(s)")
    live = publish.already_on_instagram(recent, hist, post.caption)
    if live and not dry:
        log.warning("This post is already on Instagram; recording it in history instead of posting again.")
        _record(hist, post.meta, live["id"], live.get("permalink"), live.get("timestamp"))
        return "published"

    launch = {str(p.get("media_id")) for p in hist["posts"] if p.get("kind") == "launch"}
    live_times = [datetime.fromisoformat(m["timestamp"]) for m in recent
                  if m.get("timestamp") and str(m["id"]) not in launch
                  and caption.CORRECTIONS in (m.get("caption") or "")]   # not photos posted by hand

    def ensure_allowed() -> None:
        why = slots.blocked(cfg, now(), slot, history.published(hist), live_times, window=cloud_run)
        if why:
            raise publish.SkipSlot(why)
        if cloud_run and state.control(cfg.hosting)["paused"]:
            raise publish.SkipSlot("publishing is paused", "paused")

    def before_publish(container: str) -> None:
        ensure_allowed()
        if cloud_run:   # remembered first, so a lost answer can always be settled later
            s = state.slots(cfg.hosting)
            s["pending"] = {"container": container, "caption": post.caption,
                            "meta": {k: post.meta.get(k) for k in history.META_KEYS}}
            state.save_slots(cfg.hosting, s, f"{slot.key}: publishing")

    if not dry:
        ensure_allowed()
    res = publish.post_one(ig, post, cfg.hosting, dry_run=dry, before_publish=before_publish)
    if not dry:
        _record(hist, post.meta, res.media_id, res.permalink)   # saved before anything else can go wrong
        print(f"Published {slot.key}: {res.permalink or res.media_id}")
    if res.story_url:
        story = publish.share_story(ig, res.story_url, dry_run=dry)
        if story:
            history.in_slot(hist, slot.key)["story_id"] = story
            history.save(hist)
    if dry:
        return "dry"
    return "published"


def _record(hist: dict, meta: dict, media_id: str, permalink: str | None, when: str | None = None) -> None:
    history.record_published(hist, meta, media_id, permalink, when or now().isoformat())
    history.save(hist)


def _settle_pending(cfg, ig, recent, hist, slot) -> bool:
    """Deal with an earlier post whose result was never confirmed. True if it turned out to be live."""
    from . import publish, state
    s = state.slots(cfg.hosting)
    old = s.get("pending")
    if not old:
        return False
    live = publish.find_live(recent, old["caption"])
    known = {str(p.get("media_id")) for p in hist["posts"]}
    if live is None and not history.in_slot(hist, old["meta"]["slot"]) \
            and ig.container_status(old["container"]) == "PUBLISHED":
        raise publish.UnclearError(f"the post for {old['meta']['slot']} was published but can't be found; not posting")
    if live and str(live["id"]) not in known:
        log.warning("An earlier post is live but was not recorded; recording it now: %s", live.get("permalink"))
        _record(hist, old["meta"], live["id"], live.get("permalink"), live.get("timestamp"))
        return True   # kept as pending until the saved history is seen to contain it
    s.pop("pending")
    state.save_slots(cfg.hosting, s, "Settled the last post")
    return False


def run_cmd(cfg: config.Config, args) -> int:
    """For the scheduler: preview, then publish only if AUTO_PUBLISH is exactly "true"."""
    auto = os.environ.get("AUTO_PUBLISH", "").strip().lower() == "true"
    if not args.auto:
        log.error("`run` needs --auto (use `preview` and `publish` for the manual flow).")
        return 1
    hist = history.load()
    if history.next_publish_kind(hist) == "daily":
        args.force = False
        code = preview(cfg, args)
        if code != 0:
            return code  # no story today (2) or an error: publish nothing
    if not auto:
        log.info("AUTO_PUBLISH is not \"true\": preview only, nothing published.")
        return 0
    return publish_cmd(cfg, args)


def refresh_token_cmd(cfg: config.Config, args) -> int:
    """Unified Login tokens: Meta documents no refresh call, so check the token still works instead.

    Fails loudly (exit 5) when it doesn't, so the scheduler shows an error rather than going quiet.
    """
    from . import publish
    me = publish.Instagram.from_env(cfg.instagram).whoami()
    log.info("Instagram token still works for @%s. If it ever stops, generate a new one in the Meta "
             "dashboard: Use cases > Customize > API setup with Unified login.", me["username"])
    return 0


def check_instagram_cmd(cfg: config.Config, args) -> int:
    """Read-only: confirm the token works and show which account it posts to. Never posts."""
    from . import publish
    if not config.secret("IG_USER_ID", required=False):
        # First run: look the ID up from the token and save it, so only the token is pasted by hand.
        probe = publish.Instagram(user_id="", token=config.secret("IG_ACCESS_TOKEN"),
                                  host=cfg.instagram["graph_host"], version=cfg.instagram["api_version"])
        found = str(probe.whoami()["user_id"])
        os.environ["IG_USER_ID"] = found
        if not args.dry_run:
            publish.write_env_value(ROOT / ".env", "IG_USER_ID", found)
            print("Saved IG_USER_ID to .env.")
    ig = publish.Instagram.from_env(cfg.instagram)
    me = ig.whoami()
    used, total = ig.publishing_quota()
    print(f"Token OK. Account: @{me.get('username')} "
          f"(ID {me.get('user_id')}); publishing quota {used}/{total} used in 24h.")
    handle = cfg.brand["handle"].lstrip("@")
    if me.get("username") != handle:
        print(f"WARNING: config.toml says @{handle}, but this token posts to @{me.get('username')}.")
        return 1
    return 0


def results_cmd(cfg: config.Config, args) -> int:
    """Read-only on Instagram: record how the posts are doing and print the report."""
    from . import publish, results, state
    data = results.update(cfg, publish.Instagram.from_env(cfg.instagram), now(), state.results(cfg.hosting))
    if not args.dry_run:
        state.save_results(cfg.hosting, data)
    print("\n".join(data["report"]["lines"]))
    return 0


def review_cmd(cfg: config.Config, args) -> int:
    """The weekly review: learn from the results and adjust the approved settings. Never posts."""
    from . import state
    old, day = state.learning(cfg.hosting), today(cfg)
    last = ((old or {}).get("review") or {}).get("at")
    if last and (day - date.fromisoformat(last)).days < 6 and not args.force:
        log.info("Already reviewed on %s; nothing to do.", last)
        return 0
    new = learn.review(cfg, old, state.results(cfg.hosting), day, critic=learn.critic(cfg.model),
                       allowance_short=state.slots(cfg.hosting).get("allowance_short"))
    print("\n".join(new["review"]["lines"]))
    if not args.dry_run:
        state.save_learning(cfg.hosting, new, learn.markdown(new))
    return 0


def comments_cmd(cfg: config.Config, args) -> int:
    """Once a day: three checked comment ideas, each for one exact post, for the owner to post by hand.

    Two steps, so that Claude never runs with the Instagram token in reach: `--collect` reads the news accounts'
    newest posts into a file (read-only), and the second step writes the comments from it."""
    from . import comments, publish, state
    from .llm import check_auth
    day, path = today(cfg).isoformat(), OUTPUT / "comment-posts.json"
    if not args.force and (state.comments(cfg.hosting).get("date") == day or now().astimezone(ZoneInfo(cfg.brand["timezone"])).hour < 7):
        log.info("Nothing to do: today's comment ideas exist, or it is before 07:00.")
        return 0
    if args.collect:
        found = comments.collect(publish.Instagram.from_env(cfg.instagram), cfg.raw["accounts"], now())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
        return 0
    if not path.exists():
        log.info("No posts were collected; run `comments --collect` first.")
        return 0
    check_auth()
    ideas = comments.make(json.loads(path.read_text(encoding="utf-8")), sources.gather(cfg), cfg.model)
    for n, i in enumerate(ideas, 1):
        print(f"{n}. @{i['account']} ({i['kind']}): {i['about']}\n   {i['link']}\n   {i['job']}: {i['comment']}")
    if not args.dry_run:
        state.save_comments(cfg.hosting, {"date": day, "at": now().isoformat(timespec="seconds"), "ideas": ideas})
    return 0


def cloud_cmd(cfg: config.Config, args) -> int:
    """Used by the GitHub workflows only."""
    from . import cloud, state
    if args.step == "gate":
        p = cloud.gate(cfg)
        _actions_output(go=str(p.go).lower(), slot=p.slot.key if p.slot else "", why=p.why)
    elif args.step == "record":
        env = os.environ.get   # passed as variables, never pasted into a shell command
        code = env("CODE") or ""
        status = cloud.record(cfg, env("SLOT") or "", code=int(code) if code.isdigit() else None,
                              outcome=env("OUTCOME") or "", why=env("WHY") or "",
                              saved=env("SAVED") == "true", run_url=env("RUN_URL") or "")
        log.info("recorded: %s", status)
    elif args.step == "pause":
        state.set_paused(cfg.hosting, True, "you paused it" if not args.reason else args.reason)
        print("Publishing is PAUSED. Nothing will be posted until you choose resume.")
    elif args.step == "resume":
        state.set_paused(cfg.hosting, False, "resumed by hand")
        print("Publishing is ON again. The next open slot will be posted.")
    return 0


# ------------------------------------------------------------------ entry

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="worldline", description="The world, in one sentence.")
    p.add_argument("--dry-run", action="store_true", help="do everything except the final Instagram call")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    pv = sub.add_parser("preview", help="write output/<date>/<slot>/{1.jpg... or reel.mp4,caption.txt,meta.json}; never posts")
    pv.add_argument("--slot", help="morning, midday, evening, night, or e.g. 2026-12-27-evening (default: by the clock)")
    pv.add_argument("--test", action="store_true", help="for dry runs: also accept slightly smaller stories; can never be posted")
    pv.add_argument("--force", action="store_true", help="preview even if this slot is already published")
    pv.add_argument("--format", choices=["carousel", "single", "reel"], help="for dry runs: this format, whatever is being tested")
    rj = sub.add_parser("render", help="render design test posts from a JSON spec (no API calls)")
    rj.add_argument("spec")
    rj.add_argument("--out", default=str(OUTPUT / "samples"))
    sub.add_parser("brand-assets", help="render the profile picture and the launch post")
    pb = sub.add_parser("publish", help="post this slot's preview to Instagram, now")
    pb.add_argument("--slot", help="morning, midday, evening, night, or e.g. 2026-12-27-evening (default: by the clock)")
    pb.add_argument("--cloud", action="store_true", help="GitHub Actions: also obey AUTO_PUBLISH, the pause switch and slot times")
    cl = sub.add_parser("cloud", help="GitHub Actions helper (not for manual use)")
    cl.add_argument("step", choices=["gate", "record", "pause", "resume"])
    cl.add_argument("--reason", default="")
    rn = sub.add_parser("run", help="scheduler: preview, then publish only if AUTO_PUBLISH=true")
    rn.add_argument("--auto", action="store_true")
    sub.add_parser("refresh-token", help="check the Instagram token still works")
    sub.add_parser("check-instagram", help="read-only check of the Instagram token and account")
    sub.add_parser("results", help="record how the posts are doing (reads Instagram, never posts)")
    rv = sub.add_parser("review", help="the weekly review: learn from the results and adjust the approved settings")
    rv.add_argument("--force", action="store_true", help="review again even if it was done this week")
    cm = sub.add_parser("comments", help="three checked comment ideas a day, for the owner to post by hand")
    cm.add_argument("--force", action="store_true", help="write new ones even if today's exist")
    cm.add_argument("--collect", action="store_true", help="first step: read the news accounts' newest posts (read-only)")
    for name in ("comments", "review", "results", "preview", "render", "brand-assets", "publish", "run", "refresh-token", "check-instagram"):
        sub.choices[name].add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)  # keeps request URLs/headers out of logs
    config.load_env()
    config.use_os_trust_store()
    cfg = config.load()

    from .check import CheckError
    from .hosting import HostingError
    from .llm import AllowanceError, BillingGuardError, ClaudeCLIError, guard_no_api_key
    from .publish import PublishError
    try:
        guard_no_api_key()  # every command: never run with an API key in reach
        cmd = args.cmd or "preview"
        if cmd == "preview":
            if not hasattr(args, "force"):
                args.force = False
            return preview(cfg, args)
        if cmd == "render":
            return render_json(cfg, args)
        if cmd == "brand-assets":
            return brand_assets(cfg, args)
        if cmd == "publish":
            return publish_cmd(cfg, args)
        if cmd == "cloud":
            return cloud_cmd(cfg, args)
        if cmd == "results":
            return results_cmd(cfg, args)
        if cmd == "comments":
            return comments_cmd(cfg, args)
        if cmd == "review":
            return review_cmd(cfg, args)
        if cmd == "run":
            return run_cmd(cfg, args)
        if cmd == "refresh-token":
            return refresh_token_cmd(cfg, args)
        if cmd == "check-instagram":
            return check_instagram_cmd(cfg, args)
    except (PublishError, HostingError, CheckError) as ex:
        log.error("%s", ex)
        _actions_output(error=ex)
        return 5
    except BillingGuardError as ex:
        log.error("%s", ex)
        _actions_output(error=ex)
        return 3
    except AllowanceError as ex:
        log.warning("%s", ex)
        _actions_output(error=ex)
        return 6
    except ClaudeCLIError as ex:
        log.error("Claude Code: %s", ex)
        _actions_output(error=f"Claude Code: {ex}")
        return 4
    p.error(f"unknown command {cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
