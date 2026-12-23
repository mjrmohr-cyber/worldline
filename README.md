# WORLDLINE

The world, in one sentence. One Instagram post a day at [@worldline.daily](https://www.instagram.com/worldline.daily/).

Instagram bio: `The world, in one sentence. Every morning.`

## A normal day

1. From 06:30 London time, GitHub gathers the news, picks a story, writes it, checks it against at least two outlets and designs the post. GitHub's timers can run late.
2. Claude sends a message with the sentence and a link.
3. Open the link, look at the image and caption, then **Review deployments → instagram → Approve and deploy**. Choose **Reject** to skip the day.
4. That exact image and caption are posted, and `data/history.json` is saved back to this repo.

Previews must be approved the same day. Nothing is posted without approval. If no story passes the checks, the day is skipped.

- Today's preview: <https://mjrmohr-cyber.github.io/worldline/preview/>
- Make a new one now: **Actions → WORLDLINE daily → Run workflow**. This retires any preview still waiting.

## What stops a repeat or a mistake

- A story posted in the last 7 days is not picked again.
- Before posting, Instagram itself is compared with `data/history.json`. If a post is live but missing from the history, nothing is posted until that is fixed.
- One story a day, and never the launch post again.
- The Instagram token is locked in the `instagram` environment until a run is approved.
- If the approval rule is ever removed, publishing still refuses unless the variable `AUTO_PUBLISH` is `true`.

## Settings on GitHub

| Where | Name | What |
|---|---|---|
| Actions secret | `CLAUDE_CODE_OAUTH_TOKEN` | From `claude setup-token`. Uses the Claude subscription, never an API key. |
| Environment `instagram`, secret | `IG_ACCESS_TOKEN` | Meta app → Use cases → Customize → API setup with Unified login → Generate token |
| Actions variable | `IG_USER_ID` | The Instagram account ID (not secret) |
| Environment `instagram` | Required reviewer | The person who approves posts |

**Automatic posting** is off. Turning it on takes two steps: remove the required reviewer from the `instagram` environment, and add the variable `AUTO_PUBLISH` = `true`.

**The 60-day rule:** GitHub turns off timers in public repos after 60 days without activity. Every post commits to this repo, and after 14 quiet days the workflow commits a heartbeat. If it is ever off, use **Actions → WORLDLINE daily → Enable workflow**.

## On a computer (optional)

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
copy .env.example .env
```

| Command (`python -m worldline ...`) | What it does |
|---|---|
| `preview` | Writes `output/<date>/`. Never posts. |
| `publish` | Posts today's preview **immediately**. Run `git pull` first, and push `data/history.json` after. |
| `--dry-run publish` | Everything except the final Instagram call |
| `check-instagram` | Read-only check of the token and account |

Tests: `python -m pytest`
