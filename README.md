# WORLDLINE

The world, in one sentence. Two Instagram posts a day at [@worldline.daily](https://www.instagram.com/worldline.daily/), made and published automatically. No laptop and no approval needed.

Instagram bio: `The world, in one sentence. Twice a day. Written by AI.`

## A normal day

| Slot | Aims for (London time) | Skipped after |
|---|---|---|
| Morning | 07:30 | 12:30 |
| Evening | 18:00 | 23:00 |

For each slot, GitHub gathers the news, picks a story, lists the facts that at least two outlets share, writes from those facts only, fact-checks the result, designs it, checks the finished post and publishes it. `data/history.json` is then saved back to this repo.

GitHub's timer is erratic: it is set to try every half hour, but only a few tries a day really start. A run that is up to 5 hours early waits for its slot. A run that is late posts at once. The change between GMT and BST is handled.

- Recent posts and skipped slots: <https://mjrmohr-cyber.github.io/worldline/preview/>
- Times and limits: `[schedule]` in `config.toml`

## The two styles

- **Carousel** (4 or 5 slides): the hook, what happened, sometimes what each side says, why it matters, sources.
- **Single image:** the same hook with one line under it. Used when a story does not have enough confirmed facts for slides.

**Topics:** after a war story, other stories that pass the same checks go first, and there is at most one war story a day. If only a second war story qualifies, the slot is skipped. See `war_gap` and `max_war_per_day` in `config.toml`.

**News sources:** only what outlets publish in their own feeds, listed in `config.toml`. Article pages are not read, because several outlets forbid AI use of them.

## The 4-week test

One thing changes at a time, and the two versions swap between mornings and evenings so neither gets the better slot.

| Weeks | What is compared |
|---|---|
| 1 and 2 | Colour cover or newsprint cover |
| 3 and 4 | A question in the caption or none (never on war or other sensitive stories) |

`results.yml` reads the numbers from Instagram's official API several times a day and saves them to `results.json` on the `state` branch. Posts are compared by reach, shares, saves and follows, at the same age (2 to 7 days). There is no verdict with fewer than 10 posts of each version, or when the gap could be chance. The Sunday summary quotes the findings. Dates and limits: `[experiment]` in `config.toml`.

Reach, saves, shares and follows need the `instagram_manage_insights` permission on the Instagram token.

## Pause and resume

1. Open [Pause or resume](https://github.com/mjrmohr-cyber/worldline/actions/workflows/pause.yml) on your phone, signed in to GitHub.
2. Tap **Run workflow**, choose **pause** or **resume**, and tap the green **Run workflow** button.

It takes about half a minute. A post is checked against the switch moments before it goes out, so pausing works even while a run is under way. Publishing also pauses itself after 3 failed runs in a row, and stays paused until you choose **resume**.

## What stops a mistake

Nobody reviews the posts, so if any check fails, nothing is posted. The rules are never loosened to fill a slot.

- **Sources:** every fact needs at least two outlets. The writer only sees facts that pass, and a separate call checks the finished text against the reports. Agency text that two outlets share word for word counts once.
- **Significance:** only stories rated 4 or 5 out of 5. If none passes, the slot is skipped.
- **Repeats:** nothing from the last 7 days, including follow-ups to the morning's story.
- **Final check:** the text fits, the wording on the image and in the caption is exactly what was fact-checked, and the sources and AI disclosure are there. It runs again on the exact files being posted.
- **Spacing:** one post per slot, two a day, at least 4 hours apart. A missed slot is never caught up.
- **Double posts:** Instagram is compared with the history before every post. If Instagram's answer to a post is lost, WORLDLINE looks at the profile instead of posting again, and settles it before posting anything else.
- **Off switch:** nothing is posted unless the variable `AUTO_PUBLISH` is exactly `true`.

## Messages

Claude messages you only when a run fails, publishing is paused, or a token stops working. It also warns you from 30 days before the Claude token runs out, and sends a summary every Sunday evening.

## Settings on GitHub

| Where | Name | What |
|---|---|---|
| Actions secret | `CLAUDE_CODE_OAUTH_TOKEN` | From `claude setup-token`. Uses the Claude subscription, never an API key. Lasts about a year: when you renew it, update `claude_expires` in `config.toml`. |
| Environment `instagram`, secret | `IG_ACCESS_TOKEN` | Meta app → Use cases → Customize → API setup with Unified login → Generate token. Tick `instagram_manage_insights` as well, for the results. |
| Actions variable | `IG_USER_ID` | The Instagram account ID (not secret) |
| Actions variable | `AUTO_PUBLISH` | `true` = automatic publishing is on |

To go back to approving each post, add yourself as a **required reviewer** on the `instagram` environment.

| Branch | What it holds |
|---|---|
| `main` | The code and the post history |
| `gh-pages` | Post images and the status page |
| `state` | The pause switch, slot results, alerts and post results |

**The 60-day rule:** GitHub turns off timers in public repos after 60 days without activity. Every post commits to this repo, and after 14 quiet days a heartbeat is committed, even while paused.

**Dry run:** **Actions → WORLDLINE → Run workflow** with **Dry run** ticked does everything except the final Instagram call.

## On a computer (optional)

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
copy .env.example .env
```

| Command (`python -m worldline ...`) | What it does |
|---|---|
| `preview --slot evening` | Writes `output/<date>/<slot>/`. Never posts. |
| `publish --slot evening` | Posts that preview **immediately**. Run `git pull` first, and push `data/history.json` after. |
| `--dry-run publish` | Everything except the final Instagram call |
| `results --dry-run` | Shows how the posts are doing |
| `check-instagram` | Read-only check of the token and account |

Tests: `python -m pytest`
