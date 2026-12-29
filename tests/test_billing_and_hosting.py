"""No API-key billing, headless call shape, and the image URL check."""
import json
import subprocess

import httpx
import pytest

from worldline import cli, hosting, llm


def test_api_key_in_env_stops_everything(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with pytest.raises(llm.BillingGuardError, match="ANTHROPIC_API_KEY"):
        llm.guard_no_api_key()
    # The CLI returns a distinct exit code before doing any work.
    assert cli.main(["render", "does-not-matter.json"]) == 3


def test_auth_token_in_env_also_stops(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "x")
    with pytest.raises(llm.BillingGuardError):
        llm.structured_call("sonnet", "s", "u", {"type": "object"})


def test_headless_call_shape(monkeypatch):
    for v in llm.BILLING_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("WORLDLINE_CLAUDE_BIN", "claude")
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["kw"] = args, kw
        out = {"type": "result", "subtype": "success", "is_error": False,
               "result": "", "structured_output": {"ok": True}}
        return subprocess.CompletedProcess(args, 0, json.dumps(out), "")

    monkeypatch.setattr(llm.subprocess, "run", fake_run)
    assert llm.structured_call("sonnet", "SYS", "USER", {"type": "object"}) == {"ok": True}
    a = seen["args"]
    assert a[:4] == ["claude", "-p", "--model", "sonnet"]
    assert a[a.index("--output-format") + 1] == "json"
    assert "--bare" not in a                       # bare mode ignores the subscription login
    assert a[a.index("--tools") + 1] == ""         # no tools
    assert "--json-schema" in a and "--system-prompt" in a
    assert seen["kw"]["input"] == "USER"
    assert not any(v in seen["kw"]["env"] for v in llm.BILLING_VARS)


def test_result_text_fallback(monkeypatch):
    for v in llm.BILLING_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("WORLDLINE_CLAUDE_BIN", "claude")
    out = {"type": "result", "subtype": "success", "is_error": False, "result": "```json\n{\"a\": 1}\n```"}
    monkeypatch.setattr(llm.subprocess, "run",
                        lambda args, **kw: subprocess.CompletedProcess(args, 0, json.dumps(out), ""))
    assert llm.structured_call("sonnet", "s", "u", {"type": "object"}) == {"a": 1}


@pytest.mark.parametrize("status,ctype,ok", [
    (200, "image/jpeg", True),
    (200, "image/jpeg; charset=binary", True),
    (200, "text/html; charset=utf-8", False),
    (404, "text/html", False),
])
def test_image_url_must_be_jpeg(monkeypatch, status, ctype, ok):
    monkeypatch.setattr(hosting.httpx, "get",
                        lambda url, **kw: httpx.Response(status, headers={"content-type": ctype}))
    assert hosting.check_image_url("https://x.github.io/w/posts/a.jpg")[0] is ok


def test_all_images_go_up_in_one_commit_and_survive_a_race(tmp_path, monkeypatch):
    from types import SimpleNamespace
    calls, patches = [], []

    def handler(req):
        path = req.url.path.split("/git/")[1]
        calls.append((req.method, path))
        if path.startswith("ref/"):
            return httpx.Response(200, json={"object": {"sha": "head"}})
        if req.method == "PATCH":
            patches.append(json.loads(req.content))
            return httpx.Response(422 if len(patches) == 1 else 200, json={"message": "not a fast forward"})
        return httpx.Response(201, json={"sha": path, "tree": {"sha": "base"}})
    real = httpx.Client
    monkeypatch.setattr(hosting.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(hosting, "github_token", lambda: "t")
    monkeypatch.setattr(hosting, "time", SimpleNamespace(sleep=lambda s: None))
    files = {}
    for n in ("a.jpg", "b.jpg"):
        (tmp_path / n).write_bytes(n.encode())
        files[n] = tmp_path / n
    host = {"repo": "me/w", "branch": "gh-pages", "base_url": "https://me.github.io/w", "folder": "posts"}
    assert hosting.upload_all(host, files) == ["https://me.github.io/w/posts/a.jpg", "https://me.github.io/w/posts/b.jpg"]
    assert calls.count(("POST", "blobs")) == 2 and len(patches) == 2 and all(p["force"] is False for p in patches)
