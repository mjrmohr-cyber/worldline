"""Command line: python -m worldline
[preview|publish|run --auto|refresh-token|check-instagram|render|brand-assets] [--dry-run]."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import caption, config, history, pick, render, sources
from .config import ROOT

log = logging.getLogger("worldline")
OUTPUT = ROOT / "output"


def today(cfg: config.Config) -> date:
    return datetime.now(ZoneInfo(cfg.brand["timezone"])).date()


def accent_for(cfg: config.Config, category: str, sensitive: bool) -> str:
    return cfg.accents["Conflict"] if sensitive else cfg.accents.get(category, cfg.accents["World"])


def category_label(category: str, sensitive: bool) -> str:
    """The label always matches the colour: sensitive stories use the Conflict colour, so say Conflict."""
    return "Conflict" if sensitive else category


# ------------------------------------------------------------------ preview

def preview(cfg: config.Config, args) -> int:
    day = today(cfg)
    out_dir = OUTPUT / day.isoformat()
    hist = history.load()
    if history.posted_on(hist, day.isoformat()) and not args.force:
        log.info("Already published for %s; nothing to do (use --force to preview anyway).", day)
        return 0

    from .llm import check_auth
    log.info("Claude Code auth: %s (subscription; no API key)", check_auth())
    items = sources.gather(cfg)
    recent = history.recent_published(hist, cfg.pick["dedupe_days"])
    candidates, notes = pick.pick_candidates(items, cfg.pick, recent)
    for n in notes:
        log.info(n)
    if not candidates:
        log.warning("NO POST TODAY: no story was reported by %d+ outlets (or all were already posted).",
                    cfg.pick["min_outlets"])
        return 2

    from .triage import triage
    eligible, dropped = triage(candidates, cfg.model, cfg.pick["min_significance"])
    for n in dropped:
        log.info(n)
    if not eligible:
        log.warning("NO POST TODAY: no story reached significance %d/5. Skipping the day.",
                    cfg.pick["min_significance"])
        return 2
    for k, r in enumerate(eligible, 1):
        log.info("queue %d: %d/5 %s%s: %s", k, r.significance, r.kind,
                 " (last resort)" if r.last_resort else "", r.story.items[0].title)

    number = history.next_number(hist)

    def html_for(draft, outlets):
        return render.post_html(sentence=draft.sentence, highlight=draft.highlight,
                                category=category_label(draft.category, draft.sensitive),
                                accent=accent_for(cfg, draft.category, draft.sensitive), number=number, day=day,
                                sources=outlets, brand=cfg.brand["name"], tagline=cfg.brand["tagline"])

    stories = [r.story for r in eligible[: cfg.pick["max_attempts"]]]
    with render.Renderer() as renderer:
        return _preview_candidates(cfg, stories, renderer, html_for, out_dir, day, number)


def _preview_candidates(cfg, candidates, renderer, html_for, out_dir, day, number) -> int:
    from .llm import RefusedError
    from .verify import verify
    from .write import outlets_for, write

    reasons = []
    for story in candidates:
        log.info("candidate (%d outlets: %s): %s", len(story.outlets), ", ".join(story.outlets), story.items[0].title)
        try:
            draft, items_used = write(story, cfg.model)
            report = None
            for attempt in (1, 2):
                problems = list(draft.problems)
                if not problems:
                    # Typeset before fact-checking: a sentence that cannot fit is a rewrite, not a skip.
                    try:
                        renderer.measure(html_for(draft, outlets_for(draft.source_ids, items_used)))
                    except render.OverflowError_ as ex:
                        problems.append(f"sentence is too long to typeset ({ex}); use fewer or shorter words")
                if not problems:
                    report = verify(draft, items_used, cfg.model)
                    problems = report.flags
                if not problems:
                    break
                log.info("attempt %d flagged:\n  - %s", attempt, "\n  - ".join(problems))
                if attempt == 1:
                    draft, items_used = write(story, cfg.model, feedback=problems, previous=draft)
                else:
                    raise ValueError("still flagged after one rewrite")
        except (ValueError, RefusedError) as ex:
            reasons.append(f"{story.items[0].title}: {ex}")
            log.info("-> moving to next story (%s)", ex)
            continue

        outlets = outlets_for(draft.source_ids, items_used)
        accent = accent_for(cfg, draft.category, draft.sensitive)
        try:
            fit = renderer.post(html_for(draft, outlets), out_dir / "post.jpg")
        except render.OverflowError_ as ex:
            reasons.append(f"{story.items[0].title}: layout: {ex}")
            log.info("-> layout failed, moving to next story (%s)", ex)
            continue

        text = caption.build(draft.sentence, draft.caption_context, outlets, draft.hashtags)
        (out_dir / "caption.txt").write_text(text, encoding="utf-8")
        meta = {
            "date": day.isoformat(), "number": number, "sentence": draft.sentence, "highlight": draft.highlight,
            "category": category_label(draft.category, draft.sensitive), "topic": draft.category,
            "sensitive": draft.sensitive, "accent": accent,
            "alt_text": draft.alt_text, "caption_context": draft.caption_context, "hashtags": draft.hashtags,
            "outlets": outlets, "links": story.links, "vector": dict(list(sorted(
                story.vector.items(), key=lambda kv: -kv[1]))[:40]),
            "sources": [i.to_dict() for i in items_used], "verification": report.claims if report else [],
            "font_size": fit.size, "lines": fit.lines, "model": cfg.model,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("Preview ready: %s", out_dir)
        print(text)
        return 0

    log.warning("NO POST TODAY: every significant story failed the checks. Skipping the day.\n  - %s",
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
    outlets = [f.short for f in cfg.feeds]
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

def _load_post(cfg: config.Config, day: date, kind: str) -> "publish.Post":
    from . import publish
    if kind == "launch":
        out = OUTPUT / day.isoformat() / "launch"
        out.mkdir(parents=True, exist_ok=True)
        image = render_launch(cfg, out, day)  # dated the day it actually goes out
        meta = json.loads((out / "launch-meta.json").read_text(encoding="utf-8"))
        return publish.Post("launch", day.isoformat(), image, caption.build_launch([f.short for f in cfg.feeds]),
                            meta["alt_text"], meta)
    d = OUTPUT / day.isoformat()
    if not (d / "meta.json").exists():
        raise publish.PublishError(f"No preview for {day}: run `python -m worldline preview` first.")
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    if meta.get("date") != day.isoformat():
        raise publish.PublishError(f"{d / 'meta.json'} is for {meta.get('date')}, not {day}.")
    return publish.Post("daily", day.isoformat(), d / "post.jpg", (d / "caption.txt").read_text(encoding="utf-8"),
                        meta["alt_text"], meta)


def publish_cmd(cfg: config.Config, args) -> int:
    """Post exactly one thing: the launch post if it hasn't gone out yet, else today's preview."""
    from . import publish
    day = today(cfg)
    hist = history.load()
    kind = history.next_publish_kind(hist)
    if getattr(args, "daily_only", False) and kind != "daily":
        raise publish.PublishError("history.json has no launch post; refusing to post (is it up to date?)")
    if kind == "daily" and history.posted_on(hist, day.isoformat()):
        log.info("Today's story (%s) is already published; nothing to do.", day)
        return 0
    post = _load_post(cfg, day, kind)
    log.info("%s%s post for %s: %s", "DRY RUN: " if args.dry_run else "", kind, day, post.image)
    ig = publish.Instagram.from_env(cfg.instagram)
    live = publish.already_on_instagram(ig.recent_media(), hist, post.caption)
    if live:
        log.warning("This post is already on Instagram; recording it in history instead of posting again.")
        res = publish.Result("", "", live["id"], live.get("permalink"))
    else:
        res = publish.post_one(ig, post, cfg.hosting, dry_run=args.dry_run)
    if args.dry_run:
        return 0
    if kind == "launch":
        history.record_launch(hist, res.media_id, res.permalink)
    else:
        history.record_published(hist, post.meta, res.media_id, res.permalink)
    history.save(hist)
    out = (OUTPUT / day.isoformat() / ("launch" if kind == "launch" else "")) / "published.json"
    out.write_text(json.dumps(res.__dict__, indent=2), encoding="utf-8")
    print(f"Published {kind} post: {res.permalink or res.media_id}")
    return 0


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


def cloud_cmd(cfg: config.Config, args) -> int:
    """Used by the GitHub workflow only: share the preview for approval, or record the outcome."""
    from . import cloud
    day = today(cfg)
    if args.step == "share":
        s = cloud.share(cfg.hosting, day, OUTPUT / day.isoformat(), args.code, args.run_url)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write(cloud.summary(s, cfg.hosting))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write(f"status={s['status']}\n")
        log.info("preview status: %s", s["status"])
    else:
        entry = history.posted_on(history.load(), day.isoformat())
        cloud.finish(cfg.hosting, day, "published" if entry else "publish_failed",
                     entry.get("permalink") if entry else None)
    return 0


# ------------------------------------------------------------------ entry

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="worldline", description="The world, in one sentence.")
    p.add_argument("--dry-run", action="store_true", help="do everything except the final Instagram call")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    pv = sub.add_parser("preview", help="write output/YYYY-MM-DD/{post.jpg,caption.txt,meta.json}; never posts")
    pv.add_argument("--force", action="store_true", help="preview even if today is already published")
    rj = sub.add_parser("render", help="render design test posts from a JSON spec (no API calls)")
    rj.add_argument("spec")
    rj.add_argument("--out", default=str(OUTPUT / "samples"))
    sub.add_parser("brand-assets", help="render the profile picture and the launch post")
    pb = sub.add_parser("publish", help="post the launch post (first time) or today's preview to Instagram")
    pb.add_argument("--daily-only", action="store_true", help="refuse to post the launch post")
    cl = sub.add_parser("cloud", help="GitHub Actions helper (not for manual use)")
    cl.add_argument("step", choices=["share", "finish"])
    cl.add_argument("--code", type=int, default=1)
    cl.add_argument("--run-url", default="")
    rn = sub.add_parser("run", help="scheduler: preview, then publish only if AUTO_PUBLISH=true")
    rn.add_argument("--auto", action="store_true")
    sub.add_parser("refresh-token", help="check the Instagram token still works")
    sub.add_parser("check-instagram", help="read-only check of the Instagram token and account")
    for name in ("preview", "render", "brand-assets", "publish", "run", "refresh-token", "check-instagram"):
        sub.choices[name].add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)  # keeps request URLs/headers out of logs
    config.load_env()
    config.use_os_trust_store()
    cfg = config.load()

    from .hosting import HostingError
    from .llm import BillingGuardError, ClaudeCLIError, guard_no_api_key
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
        if cmd == "run":
            return run_cmd(cfg, args)
        if cmd == "refresh-token":
            return refresh_token_cmd(cfg, args)
        if cmd == "check-instagram":
            return check_instagram_cmd(cfg, args)
    except (PublishError, HostingError) as ex:
        log.error("%s", ex)
        return 5
    except BillingGuardError as ex:
        log.error("%s", ex)
        return 3
    except ClaudeCLIError as ex:
        log.error("Claude Code: %s", ex)
        return 4
    p.error(f"unknown command {cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
