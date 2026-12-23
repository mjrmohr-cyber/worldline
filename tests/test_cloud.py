"""Sharing the preview for phone approval."""
import json
from datetime import date

import pytest

from worldline import cloud, publish

DAY = date(2026, 12, 24)
HOST = {"repo": "me/w", "branch": "gh-pages", "base_url": "https://me.github.io/w", "folder": "posts"}


@pytest.fixture
def store(monkeypatch):
    files = {}
    monkeypatch.setattr(cloud.gh, "get_file", lambda h, p: files.get(p))
    monkeypatch.setattr(cloud.gh, "put_file", lambda h, p, data, msg: files.__setitem__(p, data))
    monkeypatch.setattr(cloud.gh, "wait_until_public", lambda url, timeout_s=0: None)
    return files


def _preview(tmp_path):
    (tmp_path / "post.jpg").write_bytes(b"img")
    (tmp_path / "caption.txt").write_text("A <b>caption</b>", encoding="utf-8")
    (tmp_path / "meta.json").write_text(json.dumps({"number": 1, "sentence": "S.", "category": "World",
                                                    "outlets": ["BBC", "DW"], "alt_text": "alt"}))
    return tmp_path


def test_ready_preview_uses_the_url_publishing_will_use(tmp_path, store):
    s = cloud.share(HOST, DAY, _preview(tmp_path), 0, "https://run")
    name = publish.image_name("2026-12-24", "daily", tmp_path / "post.jpg")
    assert s["status"] == "ready" and s["image_url"].endswith("/posts/" + name)
    assert store["posts/" + name] == b"img"
    html = store[cloud.PAGE].decode()
    assert "https://run" in html and "<b>caption" not in html
    assert json.loads(store[cloud.READY])["status"] == "ready"
    assert "No. 001" in cloud.summary(s, HOST)


def test_skipped_and_error_days(tmp_path, store):
    assert cloud.share(HOST, DAY, tmp_path, 2, "r")["status"] == "skipped"
    assert cloud.share(HOST, DAY, tmp_path, 4, "r")["attempts"] == 1
    assert cloud.share(HOST, DAY, tmp_path, 4, "r")["attempts"] == 2


def test_finish_keeps_the_post_and_does_not_notify_again(tmp_path, store):
    cloud.share(HOST, DAY, _preview(tmp_path), 0, "r")
    ready = store[cloud.READY]
    cloud.finish(HOST, DAY, "published", "https://ig/p/1")
    latest = json.loads(store[cloud.LATEST])
    assert latest["status"] == "published" and latest["sentence"] == "S." and latest["permalink"] == "https://ig/p/1"
    assert store[cloud.READY] == ready
