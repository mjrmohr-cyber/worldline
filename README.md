# WORLDLINE

The world, in one sentence. Four Instagram posts a day at [@worldline.daily](https://www.instagram.com/worldline.daily/), made, published and improved automatically. No laptop and no approval needed.

Instagram bio: `The world, in one sentence. Every day. Written by AI.`

## A normal day

Four slots, in London time: **07:30, 12:00, 16:30 and 20:30**. Two are Reels and two are carousels or single images. The times take turns, so that each gets as many Reels as image posts.

A slot is skipped once it is 3 hours late. Posts are always at least 3 hours apart. If the weekly review goes back to 2 a day, the slots are 07:30 and 16:30.

For each slot, GitHub gathers the news, picks a story, lists the facts in the reports, writes from those facts only, fact-checks the result, designs it, checks the finished post and publishes it. The post is then shared to our own Story, and `data/history.json` is saved back to this repo.

GitHub's timer is erratic: it is set to try every half hour, but only a few tries a day really start. A run that is up to 5 hours early waits for its slot. A run that is late posts at once. After each slot, the run starts the next one itself, so only the morning depends on the timer. The change between GMT and BST is handled.

- Recent posts and skipped slots: <https://mjrmohr-cyber.github.io/worldline/preview/>
- Times and limits: `[schedule]` in `config.toml`

## The formats

- **Carousel** (4 or 5 slides): the hook, what happened, sometimes what each side says, why it matters, sources.
- **Reel** (7 to 12 seconds): moving text that opens with the most surprising true fact, in at most 8 words. Our own design and fonts only, with a silent sound track, so nothing needs a licence. Instagram takes no alt text for Reels.
- **Single image:** the hook with one line under it. Also used when a story has too few facts for slides.
- **Story:** a tall card (or the Reel itself), shared once after each post. If that fails, the post stands. The official API can't link a Story to the post.

**Topics:** Claude rates each story for significance and for interest (1 to 5). It also rates how likely someone is to send the story to a friend, and that counts as much as the other two. A story qualifies with significance 3 or interest 4, but one below significance 4 also needs some interest or a fair chance of being shared. After 2 posts on one subject in a day (war and politics count as one), other subjects go first, and a subject the day has not had yet gets a small lift.

**Hooks:** five are written for every post. A separate check throws out any that are not true and fair, and picks the clearest and most interesting of the rest.

**News sources:** only what outlets publish in their own feeds, listed in `config.toml`. Article pages are not read, because several outlets forbid AI use of them.

## How it improves itself

1. **Records.** `results.yml` reads every post at about 24 hours, 72 hours and 7 days from Instagram's official API, next to the post's features (format, topic, hook, cover, caption, hashtags, sources, time).
2. **Reviews.** `review.yml` runs once a week, on Sunday. Posts are scored on reach (60%) and on shares, saves and follows (40%), against our own recent average at the same age. No post can count as more than 3 times the average, so one viral post can't decide anything.
3. **Tests one thing at a time.** About half the posts use what works best, moving towards 70% as evidence grows. The rest try one other value.
4. **Decides cautiously.** A winner needs at least 10 posts on each side, a gap that chance would produce less than 5% of the time, and a lead that survives without its best post.
5. **Undoes mistakes.** After a change, if typical reach falls below 60% of what it was and chance is unlikely, the change is reversed and not tried again for 90 days.
6. **Posts per day.** Four a day until 20 January 2027, whatever the results. The first review after that compares reach and goes back to 2 if it clearly dropped. The Reels test is decided in the same review.
7. **Claude allowance.** If it runs short, only the two Reels a day are made for 3 days, and Claude tells you.

It can only choose from the lists in `[learning.options]` in `config.toml`. It can't invent a setting, change a rule or edit its code. To forbid something, delete it from its list.

- What it has learned: [LEARNING.md](https://github.com/mjrmohr-cyber/worldline/blob/state/LEARNING.md). Guesses are marked GUESS.
- Reach, views, saves, shares and follows need the `instagram_manage_insights` permission on the Instagram token. Without it nothing is changed.

## Pause and resume

1. Open [Pause or resume](https://github.com/mjrmohr-cyber/worldline/actions/workflows/pause.yml) on your phone, signed in to GitHub.
2. Tap **Run workflow**, choose **pause** or **resume**, and tap the green **Run workflow** button.

It takes about half a minute. A post is checked against the switch moments before it goes out, so pausing works even while a run is under way. Publishing also pauses itself after 3 failed runs in a row, and stays paused until you choose **resume**.

## What stops a mistake

Nobody reviews the posts, so if any check fails, nothing is posted. The rules are never loosened to fill a slot.

- **Sources:** deaths, attacks, crime, health, elections and accusations always need two outlets. Claude judges that, and a word list in `worldline/sourcing.py` checks the reports and the finished text again and can only be stricter. For other subjects one reputable outlet is enough, if the post names it ("BBC reports").
- **Facts:** the writer only sees facts taken from the reports, and a separate call checks the finished text against them. Agency text that two outlets share word for word counts once.
- **Hooks:** can be curious or playful, but must be true. Serious stories always get the plain, restrained style and no question.
- **Repeats:** nothing from the last 7 days, including follow-ups to the morning's story.
- **Final check:** the text fits, the wording on the image, in the Reel and in the caption is exactly what was fact-checked, and the sources and AI disclosure are there. It runs again on the exact files being posted.
- **Spacing:** one post per slot, never more than four a day, at least 3 hours apart. A missed slot is never caught up.
- **Double posts:** Instagram is compared with the history before every post. If Instagram's answer to a post is lost, WORLDLINE looks at the profile instead of posting again, and settles it before posting anything else.
- **Off switch:** nothing is posted unless the variable `AUTO_PUBLISH` is exactly `true`.

## Messages

**Comment ideas:** every morning Claude sends three comments to post by hand, each with a link to the exact post it is for. `comments.yml` reads the newest posts of the accounts in `[accounts]` through Meta's official API, picks light subjects, and writes a comment under 30 words from what the post or a matching report says. A separate check looks at the facts, the tone, and whether it fits that one post. Politics, war, religion, crime, health, deaths and disasters are left out. Nothing is posted for you.

Claude messages you only when a run fails, publishing is paused, a token stops working, or posts are skipped because the Claude allowance ran short. It also warns you from 30 days before the Claude token runs out, and sends a summary every Sunday evening.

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
| `state` | The pause switch, slot results, alerts, post results and what has been learned |

**The 60-day rule:** GitHub turns off timers in public repos after 60 days without activity. Every post commits to this repo, and after 14 quiet days a heartbeat is committed, even while paused.

**Dry run:** **Actions → WORLDLINE → Run workflow** with **Dry run** ticked (choose a format) does everything except the final Instagram call.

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
| `review --dry-run --force` | Shows what the weekly review would decide |
| `check-instagram` | Read-only check of the token and account |

Tests: `python -m pytest`
