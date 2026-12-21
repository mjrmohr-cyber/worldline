"""Instagram publishing: dry run stops before media_publish, quota and errors, tokens never leak,
launch goes first, and nothing publishes without `publish` or AUTO_PUBLISH=true."""
import json
from pathlib import Path

import httpx
import pytest

from worldline import cli, config, history, publish

TOKEN = "IGAAsecretTOKEN123"


def fake_instagram(status_sequence=("IN_PROGRESS", "FINISHED"), quota=(0, 100), fail_on=None):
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
            assert set(body) == {"image_url", "caption", "alt_text"}
            return httpx.Response(200, json={"id": "C1"})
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
    return publish.Post("daily", "2026-12-21", img, "caption", "alt", {})


HOST = {"repo": "me/worldline", "branch": "gh-pages", "base_url": "https://me.github.io/worldline", "folder": "posts"}


def run(ig, post, dry_run):
    uploads = []
    res = publish.post_one(ig, post, HOST, dry_run=dry_run,
                           upload=lambda h, img, name: uploads.append(name) or f"https://me.github.io/worldline/posts/{name}",
                           wait_public=lambda url: None)
    return res, uploads


def test_dry_run_stops_before_media_publish(tmp_path):
    ig, calls = fake_instagram()
    res, uploads = run(ig, a_post(tmp_path), dry_run=True)
    assert uploads == ["2026-12-21-daily.jpg"]
    assert res.container_id == "C1" and res.media_id is None
    assert not any(p.endswith("/media_publish") for _, p in calls)


def test_real_publish_makes_exactly_one_publish_call(tmp_path):
    ig, calls = fake_instagram()
    res, _ = run(ig, a_post(tmp_path), dry_run=False)
    assert res.media_id == "M1" and res.permalink == "https://www.instagram.com/p/abc/"
    assert sum(p.endswith("/media_publish") for _, p in calls) == 1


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

@pytest.fixture
def world(tmp_path, monkeypatch):
    """A temp history and output folder, and a fake post_one that records what it was asked to post."""
    hist_path = tmp_path / "history.json"
    monkeypatch.setattr(history, "load", lambda path=hist_path: json.loads(hist_path.read_text())
                        if hist_path.exists() else {"posts": []})
    monkeypatch.setattr(history, "save", lambda data, path=hist_path: hist_path.write_text(json.dumps(data)))
    monkeypatch.setattr(cli, "OUTPUT", tmp_path / "output")
    monkeypatch.setattr(cli, "render_launch", lambda cfg, out, day: _fake_launch(out, day))
    monkeypatch.setattr(cli, "preview", lambda cfg, args: _fake_preview(tmp_path / "output", cli.today(cfg)))
    monkeypatch.setattr(publish.Instagram, "from_env", classmethod(lambda c, ig: object()))
    posted = []

    def fake_post_one(ig, post, hosting, *, dry_run, **kw):
        posted.append((post.kind, dry_run))
        return publish.Result("u", "C1", None if dry_run else f"M{len(posted)}", None if dry_run else "https://ig/p")
    monkeypatch.setattr(publish, "post_one", fake_post_one)
    monkeypatch.delenv("AUTO_PUBLISH", raising=False)
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    return posted, hist_path


def _fake_launch(out: Path, day):
    out.mkdir(parents=True, exist_ok=True)
    (out / "launch.jpg").write_bytes(b"x")
    (out / "launch-meta.json").write_text(json.dumps({"alt_text": "launch alt"}))
    return out / "launch.jpg"


def _fake_preview(output: Path, day):
    d = output / day.isoformat()
    d.mkdir(parents=True, exist_ok=True)
    (d / "post.jpg").write_bytes(b"x")
    (d / "caption.txt").write_text("cap", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"date": day.isoformat(), "number": 1, "sentence": "s", "category": "World",
                                             "outlets": ["BBC", "DW"], "links": [], "vector": {}, "alt_text": "a"}))
    return 0


def test_launch_first_then_daily_one_per_run(world):
    posted, hist_path = world
    assert cli.main(["publish"]) == 0
    assert posted == [("launch", False)]
    _fake_preview(cli.OUTPUT, cli.today(config.load()))
    assert cli.main(["publish"]) == 0
    assert posted == [("launch", False), ("daily", False)]
    kinds = [p["kind"] for p in json.loads(hist_path.read_text())["posts"]]
    assert kinds == ["launch", "daily"]
    assert cli.main(["publish"]) == 0          # same day again: nothing
    assert len(posted) == 2


def test_dry_run_records_nothing(world):
    posted, hist_path = world
    assert cli.main(["--dry-run", "publish"]) == 0
    assert posted == [("launch", True)]
    assert not hist_path.exists()


def test_run_auto_never_publishes_without_auto_publish_true(world, monkeypatch):
    posted, _ = world
    assert cli.main(["run", "--auto"]) == 0
    monkeypatch.setenv("AUTO_PUBLISH", "yes")   # only exactly "true" counts
    assert cli.main(["run", "--auto"]) == 0
    assert posted == []
    monkeypatch.setenv("AUTO_PUBLISH", "true")
    assert cli.main(["run", "--auto"]) == 0
    assert posted == [("launch", False)]
