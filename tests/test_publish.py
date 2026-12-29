"""Instagram publishing: dry run stops before media_publish, quota and errors, tokens never leak,
one post per slot, never a double post, and nothing publishes in the cloud unless AUTO_PUBLISH=true."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from worldline import caption, cli, config, history, publish, state

TOKEN = "IGAAsecretTOKEN123"
LIVE = []  # what the fake Instagram profile currently shows


def fake_instagram(status_sequence=("IN_PROGRESS", "FINISHED"), quota=(0, 100), fail_on=None, fail_slide=False):
    calls = []
    statuses = list(status_sequence)

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        calls.append((req.method, path))
        assert req.headers["Authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in str(req.url)  # token only in the header
        if fail_on and fail_on in path:
            return httpx.Response(400, json={"error": {"message": f"bad thing access_token={TOKEN}", "code": 9}})
        if path.endswith("/content_publishing_limit"):
            return httpx.Response(200, json={"data": [{"quota_usage": quota[0], "config": {"quota_total": quota[1]}}]})
        if path.endswith("/media") and req.method == "POST":
            body = dict(httpx.QueryParams(req.content.decode()))
            if body.get("is_carousel_item") == "true":
                assert set(body) == {"image_url", "is_carousel_item", "alt_text"}     # the caption goes on the carousel only
                return httpx.Response(200, json={"id": f"S{sum(p.endswith('/media') for _, p in calls)}"})
            if body.get("media_type") == "CAROUSEL":
                assert set(body) == {"media_type", "children", "caption"}
                calls.append(("children", body["children"]))
                return httpx.Response(200, json={"id": "C1"})
            assert set(body) == {"image_url", "caption", "alt_text"}
            return httpx.Response(200, json={"id": "C1"})
        if path.rsplit("/", 1)[-1] in ("S1", "S2", "S3"):
            return httpx.Response(200, json={"status_code": "ERROR" if fail_slide else "FINISHED"})
        if path.endswith("/C1"):
            return httpx.Response(200, json={"status_code": statuses.pop(0)})
        if path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "M1"})
        if path.endswith("/M1"):
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/p/abc/"})
        return httpx.Response(404, json={"error": {"message": "unexpected"}})

    ig = publish.Instagram(user_id="17841", token=TOKEN,
                           client=httpx.Client(transport=httpx.MockTransport(handler),
                                               headers={"Authorization": f"Bearer {TOKEN}"}))
    ig.sleep = lambda s: None
    return ig, calls


def a_post(tmp_path):
    img = tmp_path / "post.jpg"
    img.write_bytes(b"\xff\xd8fake")
    return publish.Post("morning", "2026-12-21", [img], "caption", ["alt"], {})


def a_carousel(tmp_path):
    images = []
    for n in (1, 2, 3):
        images.append(tmp_path / f"{n}.jpg")
        images[-1].write_bytes(b"\xff\xd8slide%d" % n)
    return publish.Post("morning", "2026-12-21", images, "caption", ["a", "b", "c"], {})


HOST = {"repo": "me/worldline", "branch": "gh-pages", "base_url": "https://me.github.io/worldline", "folder": "posts"}


def run(ig, post, dry_run):
    uploads = []
    res = publish.post_one(ig, post, HOST, dry_run=dry_run,
                           upload=lambda h, files: [uploads.append(n) or f"https://me.github.io/worldline/posts/{n}" for n in files],
                           wait_public=lambda url: None)
    return res, uploads


def test_dry_run_stops_before_media_publish(tmp_path):
    ig, calls = fake_instagram()
    res, uploads = run(ig, a_post(tmp_path), dry_run=True)
    assert len(uploads) == 1 and uploads[0].startswith("2026-12-21-morning-")
    assert res.container_id == "C1" and res.media_id is None
    assert not any(p.endswith("/media_publish") for _, p in calls)


def test_real_publish_makes_exactly_one_publish_call(tmp_path):
    ig, calls = fake_instagram()
    res, _ = run(ig, a_post(tmp_path), dry_run=False)
    assert res.media_id == "M1" and res.permalink == "https://www.instagram.com/p/abc/"
    assert sum(p.endswith("/media_publish") for _, p in calls) == 1


def test_carousel_goes_out_as_one_post_with_its_slides_in_order(tmp_path):
    ig, calls = fake_instagram()
    res, uploads = run(ig, a_carousel(tmp_path), dry_run=False)
    assert [u.split("-")[4] for u in uploads] == ["1", "2", "3"] and ("children", "S1,S2,S3") in calls
    assert res.media_id == "M1" and sum(p.endswith("/media_publish") for _, p in calls) == 1
    ig, calls = fake_instagram()
    assert run(ig, a_carousel(tmp_path), dry_run=True)[0].media_id is None
    assert not any(p.endswith("/media_publish") for _, p in calls)


def test_one_bad_slide_stops_the_whole_carousel(tmp_path):
    ig, calls = fake_instagram(fail_slide=True)
    with pytest.raises(publish.PublishError, match="ERROR"):
        run(ig, a_carousel(tmp_path), dry_run=False)
    assert not any(p.endswith("/media_publish") or m == "children" for m, p in calls)


def test_quota_used_up_means_no_upload_and_no_post(tmp_path):
    ig, calls = fake_instagram(quota=(100, 100))
    with pytest.raises(publish.PublishError, match="limit"):
        run(ig, a_post(tmp_path), dry_run=False)
    assert len(calls) == 1


def test_container_error_stops(tmp_path):
    ig, calls = fake_instagram(status_sequence=("IN_PROGRESS", "ERROR"))
    with pytest.raises(publish.PublishError, match="ERROR"):
        run(ig, a_post(tmp_path), dry_run=False)
    assert not any(p.endswith("/media_publish") for _, p in calls)


def test_errors_never_contain_the_token(tmp_path):
    ig, _ = fake_instagram(fail_on="/media")
    with pytest.raises(publish.PublishError) as ex:
        run(ig, a_post(tmp_path), dry_run=False)
    assert TOKEN not in str(ex.value)


def test_write_env_value_keeps_other_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# note\nIG_USER_ID=1\nIG_ACCESS_TOKEN=old\nAUTO_PUBLISH=false\n", encoding="utf-8")
    publish.write_env_value(env, "IG_ACCESS_TOKEN", "new")
    assert env.read_text(encoding="utf-8") == "# note\nIG_USER_ID=1\nIG_ACCESS_TOKEN=new\nAUTO_PUBLISH=false\n"


# -- command level ---------------------------------------------------------------------

MORNING, EVENING = "2026-12-28-morning", "2026-12-28-evening"
CFG = config.load()


class World:
    """A temp history and output folder, a clock, a fake profile, and a post_one that records its calls."""

    def __init__(self, tmp_path, make_post):
        self.out, self.make_post = tmp_path / "output", make_post
        self.hist = tmp_path / "history.json"
        self.hist.write_text(json.dumps({"posts": [{"status": "published", "kind": "launch", "media_id": "L"}]}))
        self.posted, self.live = [], []
        self.now = datetime(2026, 12, 28, 7, 31, tzinfo=timezone.utc)
        self.fail = None
        self.container = "FINISHED"

    def preview(self, slot, **kw):
        return self.make_post(self.out / slot[:10] / slot[11:], slot, **kw)

    def posts(self):
        return json.loads(self.hist.read_text())["posts"][1:]

    def cloud(self, slot, *extra):
        return cli.main(["publish", "--cloud", "--slot", slot, *extra])


@pytest.fixture
def world(tmp_path, monkeypatch, make_post, store):
    w = World(tmp_path, make_post)
    monkeypatch.setattr(history, "load", lambda path=None: json.loads(w.hist.read_text()))
    monkeypatch.setattr(history, "save", lambda data, path=None: w.hist.write_text(json.dumps(data)))
    monkeypatch.setattr(cli, "OUTPUT", w.out)
    monkeypatch.setattr(cli, "now", lambda: w.now)
    monkeypatch.setattr(publish.Instagram, "from_env", classmethod(lambda c, ig: SimpleNamespace(
        recent_media=lambda: list(w.live), container_status=lambda c: w.container)))

    def fake_post_one(ig, post, hosting, *, dry_run, before_publish=None, **kw):
        if not dry_run:
            before_publish("C1")
            if w.fail:
                raise w.fail
        w.posted.append((post.meta["slot"], dry_run))
        media = f"M{len(w.posted)}"
        if not dry_run:
            w.live.insert(0, {"id": media, "caption": post.caption, "permalink": "https://ig/" + media,
                              "timestamp": w.now.strftime("%Y-%m-%dT%H:%M:%S+0000")})
        return publish.Result(["u"], "C1", None if dry_run else media, None if dry_run else "https://ig/" + media)
    monkeypatch.setattr(publish, "post_one", fake_post_one)
    monkeypatch.setenv("AUTO_PUBLISH", "true")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    return w


def test_two_slots_two_posts_and_no_more(world):
    world.preview(MORNING, number=1, style="single")
    assert world.cloud(MORNING) == 0
    assert world.cloud(MORNING) == 0                               # the same slot again: nothing
    world.now += timedelta(hours=10, minutes=30)
    world.preview(EVENING, number=2, sentence="A quite different story takes the evening place, with other people and other places in it.")
    assert world.cloud(EVENING) == 0
    assert world.posted == [(MORNING, False), (EVENING, False)]
    assert [(p["slot"], p["number"], p["style"]) for p in world.posts()] == [(MORNING, 1, "single"), (EVENING, 2, "carousel")]
    assert world.posts()[1]["experiment"] == {"name": "cover", "arm": "colour"} and world.posts()[1]["war"] is False


def test_too_close_or_too_late_is_skipped_not_posted(world):
    world.preview(MORNING)
    world.now = datetime(2026, 12, 28, 12, 31, tzinfo=timezone.utc)
    assert world.cloud(MORNING) == 2
    world.live.append({"id": "M7", "caption": "x " + caption.CORRECTIONS, "permalink": "p", "timestamp": "2026-12-28T15:00:00+0000"})
    data = json.loads(world.hist.read_text())
    data["posts"].append({"status": "published", "kind": "daily", "slot": MORNING, "date": "2026-12-28", "media_id": "M7",
                          "published_at": "2026-12-28T15:00:00+00:00"})
    world.hist.write_text(json.dumps(data))
    world.preview(EVENING)
    world.now = datetime(2026, 12, 28, 17, 59, tzinfo=timezone.utc)
    assert world.cloud(EVENING) == 2
    assert world.posted == []


def test_cloud_needs_auto_publish_exactly_true(world, monkeypatch):
    world.preview(MORNING)
    for value in ("", "false", "yes", "TRUE"):
        monkeypatch.setenv("AUTO_PUBLISH", value)
        assert world.cloud(MORNING) == 2
    assert world.posted == []


def test_pause_switch_stops_a_post_at_the_last_moment(world, monkeypatch, tmp_path):
    world.preview(MORNING)
    state.set_paused(CFG.hosting, True, "test")
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert world.cloud(MORNING) == 2
    assert "outcome=paused" in out.read_text()
    assert world.posted == []
    state.set_paused(CFG.hosting, False, "test")
    assert world.cloud(MORNING) == 0


def test_dry_run_records_nothing(world, monkeypatch, store):
    monkeypatch.setenv("AUTO_PUBLISH", "")
    before = dict(store)
    world.preview(EVENING)
    assert world.cloud(EVENING, "--dry-run") == 0
    assert world.posted == [(EVENING, True)] and world.posts() == [] and store == before


def test_failed_final_check_blocks_publishing(world):
    folder = world.preview(MORNING)
    text = (folder / "caption.txt").read_text(encoding="utf-8")
    (folder / "caption.txt").write_text(text.replace("forty", "fifty"), encoding="utf-8")
    assert world.cloud(MORNING) == 5
    assert world.posted == []


def test_a_dry_run_preview_can_never_be_posted(world):
    folder = world.preview(MORNING)
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    (folder / "meta.json").write_text(json.dumps({**meta, "test": True}), encoding="utf-8")
    assert world.cloud(MORNING) == 5 and world.posted == []
    assert world.cloud(MORNING, "--dry-run") == 0 and world.posted == [(MORNING, True)]


def test_cloud_never_posts_the_launch_or_another_slots_files(world):
    world.preview(MORNING)
    (world.out / "2026-12-28" / "evening").mkdir()
    (world.out / "2026-12-28" / "evening" / "meta.json").write_text(
        (world.out / "2026-12-28" / "morning" / "meta.json").read_text())
    assert world.cloud(EVENING) == 5
    world.hist.write_text(json.dumps({"posts": []}))
    assert world.cloud(MORNING) == 5
    assert world.posted == []


def test_unclear_post_that_went_live_is_recorded_and_not_repeated(world):
    folder = world.preview(MORNING)
    world.fail = publish.UnclearError("timed out")
    assert world.cloud(MORNING) == 5
    assert world.posts() == []
    # It was live all along. The retry has written a different story, but must settle the old one first.
    old = (folder / "caption.txt").read_text(encoding="utf-8")
    world.live.append({"id": "M9", "caption": old, "permalink": "https://ig/9", "timestamp": "2026-12-28T07:31:00+0000"})
    world.fail = None
    world.preview(MORNING, sentence="Another story entirely, written by the second attempt at filling the very same morning slot.")
    world.now += timedelta(minutes=30)
    assert world.cloud(MORNING) == 0
    assert world.posted == []
    assert [p["media_id"] for p in world.posts()] == ["M9"]
    world.now += timedelta(hours=10)
    world.preview(EVENING, sentence="The evening story then goes out as usual, because the earlier one has been settled.")
    assert world.cloud(EVENING) == 0
    assert "pending" in state.slots(CFG.hosting) and state.slots(CFG.hosting)["pending"]["meta"]["slot"] == EVENING


def test_unclear_post_that_never_went_live_is_tried_again(world):
    world.preview(MORNING)
    world.fail = publish.UnclearError("timed out")
    assert world.cloud(MORNING) == 5
    world.fail = None
    assert world.cloud(MORNING) == 0
    assert world.posted == [(MORNING, False)]


def test_unclear_post_instagram_calls_published_blocks_everything(world):
    world.preview(MORNING)
    world.fail = publish.UnclearError("timed out")
    world.cloud(MORNING)
    world.fail, world.container = None, "PUBLISHED"
    assert world.cloud(MORNING) == 5
    assert world.posted == []


def _flaky(live_after, status):
    """media_publish answers with a server error; the profile shows the post after `live_after` looks."""
    calls = {"publish": 0, "looks": 0}

    def handler(req):
        path = req.url.path
        if path.endswith("/media_publish"):
            calls["publish"] += 1
            raise httpx.ReadTimeout("no answer")
        if path.endswith("/media"):
            calls["looks"] += 1
            up = live_after is not None and calls["looks"] >= live_after
            return httpx.Response(200, json={"data": [{"id": "M5", "caption": "cap"}] if up else []})
        return httpx.Response(200, json={"status_code": status})
    ig = publish.Instagram("1", TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ig.sleep = lambda s: None
    return ig, calls


def test_lost_answer_checks_instagram_and_publishes_only_once():
    ig, calls = _flaky(live_after=2, status="IN_PROGRESS")
    assert ig.publish_surely("C1", "cap") == "M5"
    assert calls["publish"] == 1
    ig, calls = _flaky(live_after=None, status="FINISHED")
    with pytest.raises(publish.PublishError, match="nothing went live") as ex:
        ig.publish_surely("C1", "cap")
    assert not isinstance(ex.value, publish.UnclearError) and calls["publish"] == 1
    ig, _ = _flaky(live_after=None, status="PUBLISHED")
    with pytest.raises(publish.UnclearError):
        ig.publish_surely("C1", "cap")


def test_live_post_missing_from_history_blocks_publishing(world):
    world.preview(MORNING)
    world.live.append({"id": "M8", "caption": "Older story. " + caption.CORRECTIONS, "permalink": "p"})
    assert world.cloud(MORNING) == 5
    assert world.posted == []
    world.live[:] = [{"id": "X", "caption": "a photo the owner posted by hand", "timestamp": "2026-12-28T07:00:00+0000"}]
    assert world.cloud(MORNING) == 0


def test_check_instagram_fills_in_the_user_id(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text("IG_USER_ID=\nIG_ACCESS_TOKEN=x\n", encoding="utf-8")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setenv("IG_USER_ID", "")
    monkeypatch.setenv("IG_ACCESS_TOKEN", TOKEN)
    monkeypatch.setattr(publish.Instagram, "whoami",
                        lambda self: {"user_id": "17841", "username": "worldline.daily"})
    monkeypatch.setattr(publish.Instagram, "publishing_quota", lambda self: (0, 100))
    assert cli.main(["check-instagram"]) == 0
    assert "IG_USER_ID=17841" in env.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "@worldline.daily" in out and TOKEN not in out


def _accounts(rows, user_id=""):
    def handler(req):
        assert req.url.host == "graph.facebook.com" and req.url.path.endswith("/me/assigned_instagram_accounts")
        return httpx.Response(200, json={"data": rows})
    return publish.Instagram(user_id=user_id, token=TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_whoami_needs_exactly_one_matching_account():
    one, two = {"id": "1", "username": "worldline.daily"}, {"id": "2", "username": "other"}
    assert _accounts([one]).whoami() == {"user_id": "1", "username": "worldline.daily"}
    assert _accounts([one, two], user_id="1").whoami()["username"] == "worldline.daily"
    for rows, uid in (([], ""), ([one, two], ""), ([two], "1")):
        with pytest.raises(publish.PublishError, match="exactly one"):
            _accounts(rows, uid).whoami()


def test_changed_image_gets_a_new_url(tmp_path):
    post = a_post(tmp_path)
    _, first = run(fake_instagram()[0], post, dry_run=True)
    _, same = run(fake_instagram()[0], post, dry_run=True)
    post.images[0].write_bytes(b"\xff\xd8changed")
    _, changed = run(fake_instagram()[0], post, dry_run=True)
    assert first == same and changed != first


def test_reel_and_story_go_through_the_official_calls(tmp_path):
    """A Reel with its cover, then the same video as a Story. A Story that fails never harms the post."""
    calls = []

    def handler(req):
        body = dict(httpx.QueryParams(req.content.decode())) if req.method == "POST" else {}
        calls.append(body)
        path = req.url.path
        if path.endswith("/content_publishing_limit"):
            return httpx.Response(200, json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]})
        if body.get("media_type") == "STORIES":
            return httpx.Response(400, json={"error": {"message": "no stories", "code": 9}})
        if path.endswith("/media") or path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "C1"})
        return httpx.Response(200, json={"status_code": "FINISHED", "permalink": "https://ig/p"})
    ig = publish.Instagram("1", TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ig.sleep = lambda s: None
    cover, film = tmp_path / "cover.jpg", tmp_path / "reel.mp4"
    cover.write_bytes(b"a"), film.write_bytes(b"b")
    post = publish.Post("morning", "2026-12-31", [cover], "caption", [""], {}, video=film, story=film)
    seen = []
    res = publish.post_one(ig, post, HOST, dry_run=False, upload=lambda h, f: ["https://x/" + n for n in f], wait_public=seen.append)
    made = next(c for c in calls if c.get("media_type") == "REELS")
    assert made["video_url"].endswith(".mp4") and made["cover_url"].endswith(".jpg") and "alt_text" not in made and len(seen) == 2
    assert res.media_id and res.story_url == made["video_url"]
    assert publish.share_story(ig, res.story_url, dry_run=False) is None
