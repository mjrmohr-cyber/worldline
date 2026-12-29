"""Claude via Claude Code in headless mode, on your Claude subscription login.

No Anthropic API path exists in this project. Each call runs:

    claude -p --model sonnet --output-format json --json-schema <schema> --system-prompt <...> --tools ""

with no tools, no settings files, no MCP servers and no session saved, from an empty
working directory so no CLAUDE.md is picked up. --bare is deliberately NOT used: bare
mode ignores the subscription login and only accepts an API key.

Auth: locally, `claude auth login` once. In GitHub Actions, CLAUDE_CODE_OAUTH_TOKEN
(from `claude setup-token`). If ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN is set, every
call stops before running, so nothing can be billed to an API account.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile

log = logging.getLogger(__name__)

BILLING_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
TIMEOUT_S = 600


class BillingGuardError(RuntimeError):
    """An API credential is in the environment; refusing to run so it can't be billed."""


class RefusedError(RuntimeError):
    pass


class ClaudeCLIError(RuntimeError):
    pass


class AllowanceError(ClaudeCLIError):
    """The Claude subscription's usage limit is reached. Not a fault: post less, and try again later."""


_LIMIT = re.compile(r"usage limit|limit reached|hit your .{0,20}limit|out of (?:extra )?usage|(?:session|weekly|5-hour) limit", re.I)


def guard_no_api_key() -> None:
    present = [v for v in BILLING_VARS if os.environ.get(v)]
    if present:
        raise BillingGuardError(
            f"STOPPING: {', '.join(present)} is set in the environment. WORLDLINE only runs on your "
            f"Claude subscription login, and Claude Code would bill an API key instead. Unset it "
            f"(PowerShell: Remove-Item Env:{present[0]}) and remove it from .env, then run again.")


def claude_bin() -> str:
    path = os.environ.get("WORLDLINE_CLAUDE_BIN") or shutil.which("claude")
    if not path:
        raise ClaudeCLIError("Claude Code CLI not found. Install it (see README) or set WORLDLINE_CLAUDE_BIN.")
    return path


def _child_env() -> dict:
    env = dict(os.environ)
    for v in BILLING_VARS:
        env.pop(v, None)  # belt and braces: the guard already stopped if these were set
    env.pop("CLAUDE_CODE_SIMPLE", None)  # bare mode would ignore the subscription login
    return env


def check_auth() -> str:
    """Return the CLI's auth method; stop if it isn't signed in or is using an API key."""
    guard_no_api_key()
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return "oauth token (CLAUDE_CODE_OAUTH_TOKEN)"
    proc = subprocess.run([claude_bin(), "auth", "status"], capture_output=True, text=True,
                          encoding="utf-8", env=_child_env(), timeout=60)
    try:
        status = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise ClaudeCLIError(f"could not read `claude auth status`: {proc.stdout[:200]} {proc.stderr[:200]}")
    method = str(status.get("authMethod", ""))
    if not status.get("loggedIn"):
        raise ClaudeCLIError("Claude Code is not signed in. Run `claude auth login` once (it opens your browser).")
    if "key" in method.lower():
        raise BillingGuardError(f"Claude Code is signed in with an API key ({method}); sign in with your "
                                f"Claude subscription instead: `claude auth logout`, then `claude auth login`.")
    return method


def _parse_json_text(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    return json.loads(text)


def structured_call(model: str, system: str, user: str, schema: dict, *, timeout: int = TIMEOUT_S) -> dict:
    """One headless Claude Code call whose answer must match `schema`. Returns the parsed object."""
    guard_no_api_key()
    args = [
        claude_bin(), "-p",
        "--model", model,
        "--output-format", "json",
        "--json-schema", json.dumps(schema, separators=(",", ":")),
        "--system-prompt", system,
        "--tools", "",
        "--setting-sources", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]
    with tempfile.TemporaryDirectory(prefix="worldline-") as cwd:
        try:
            # The prompt goes in on stdin, which avoids Windows' command-line length limit.
            proc = subprocess.run(args, input=user, capture_output=True, text=True, encoding="utf-8",
                                  env=_child_env(), cwd=cwd, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ClaudeCLIError(f"claude -p timed out after {timeout}s")
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise ClaudeCLIError(f"claude -p exited {proc.returncode} without JSON. stderr: {proc.stderr.strip()[:500]}")

    if out.get("is_error") or proc.returncode != 0:
        detail = out.get("result") or out.get("subtype") or proc.stderr.strip()
        if "refus" in str(detail).lower():
            raise RefusedError(str(detail)[:300])
        if _LIMIT.search(str(detail)):
            raise AllowanceError(f"the Claude allowance is used up for now: {str(detail)[:200]}")
        raise ClaudeCLIError(f"claude -p failed ({out.get('subtype')}): {str(detail)[:500]}")

    u = out.get("usage") or {}
    read = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    log.info("claude -p: %s turns, %s ms, %s tokens in, %s out", out.get("num_turns"), out.get("duration_ms"),
             read, u.get("output_tokens"))
    data = out.get("structured_output")
    if data is None:
        data = _parse_json_text(out.get("result", ""))
    if not isinstance(data, dict):
        raise ClaudeCLIError("claude -p returned no structured object")
    return data
