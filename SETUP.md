# Self-setup: GitHub + Telegram (nothing sensitive ever goes in chat)

Rule: **never share your GitHub password, Telegram bot token, chat ID, or any
API key with me (or anyone) in chat.** The build happens locally in this
folder; you push it to GitHub yourself and paste secrets only into GitHub's
encrypted secret fields. The code only ever sees them on GitHub's runners.

## A. GitHub account + repo (you do this, ~5 min)

1. Create/log into an account at github.com. Turn on **two-factor
   authentication** (Settings → Password and security).
2. **+ → New repository**, name it `cloud-tracker-agent`, choose **Public**.
   *Do not* tick "Add a README" (keeps the first push conflict-free).
3. Later, when the code exists in this local folder, publish it either way:
   - **Easiest:** install [GitHub Desktop](https://desktop.github.com),
     sign in there with your browser (no password typed into any terminal
     or chat), add this local folder, "Publish repository".
   - **Or terminal:** `git init` in this folder, commit, add the repo as
     remote, `git push` — GitHub's browser sign-in / credential helper
     handles auth; don't use your account password as the git password
     (GitHub no longer accepts that anyway).
   - **Or web UI:** repo page → "uploading an existing file" → drag the
     project files in.
4. Secrets go in **Settings → Secrets and variables → Actions → New
   repository secret**. Add them one by one (names must match exactly):
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `SERPAPI_API_KEY` (only needed when live flight checks are tested)

## B. Telegram bot (you do this, ~3 min)

1. In Telegram, search **@BotFather** → `/start` → `/newbot`. Pick a name
   and a username ending in `bot`. BotFather replies with an **API token**
   (looks like `123456789:ABC-…`). Paste it **only** into the GitHub secret
   `TELEGRAM_BOT_TOKEN` from step A4. Never paste it in chat, never commit
   it to the repo. (If it ever leaks: BotFather → `/revoke` issues a new one.)
2. Open your new bot, tap **Start** / send `/start`. (A bot cannot message
   you first — this step is what allows it to.)
3. Get your **chat ID**: send the bot any message, then in *your own browser*
   open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` and find
   `"chat": {"id": 123456789, …}`. Paste that number only into the GitHub
   secret `TELEGRAM_CHAT_ID`. (Alternative: message the `@userinfobot` bot,
   which shows your numeric ID.)
4. Done — the tracker sends to that chat ID and listens for your commands.

## C. SerpApi key — where to find it (only for live flight checks, ~2 min)

1. Go to **serpapi.com** → Sign up (free plan: 250 searches/mo, no card).
   You can sign up with Google/GitHub/email — on serpapi.com only.
2. After logging in, open **serpapi.com/dashboard** — your **API Key** is
   shown there (also under Account → API Key). Copy it.
3. Paste it **only** into GitHub secret `SERPAPI_API_KEY`
   (Settings → Secrets and variables → Actions). Never paste it in chat
   or commit it. Not needed for news/product tracking.

## D. Custom check schedules (e.g. your Amazon example) — easily doable

GitHub Actions cron only accepts UTC times and delays runs at peak hours, so
the clean design is: **one frequent heartbeat wake-up + per-task schedule
windows inside the script**, written in your local time.

- GitHub workflow wakes the script every 20 min (its minimum meaningful
  cadence; GitHub allows 5 min but delays make finer cadence pointless).
- Each task carries its own schedule; on waking, the script checks
  "is this task due *now*?" using `last_checked` + window rules, and skips
  tasks that aren't due. Different tasks can have completely different
  schedules in the same run.

Your example as a task schedule (IST = `Asia/Kolkata`):

```json
{
  "type": "url_price",
  "label": "Amazon headphones",
  "schedule": {
    "timezone": "Asia/Kolkata",
    "windows": [
      { "start": "08:00", "end": "20:00", "every_minutes": 60 },
      { "start": "23:00", "end": "04:00", "every_minutes": 30 }
    ]
  }
}
```

Behaviour: hourly checks 08:00–20:00, every ~30 min across midnight
23:00–04:00 (windows crossing midnight are supported), and **no checks
in the gaps** (20:00–23:00, 04:00–08:00) unless you add a fallback like
`{ "every_minutes": 360 }` outside windows. Windows/intervals are per task,
so flights might be "3×/day" while news is "08:00 daily digest" in the
same script. Actual check times drift by a few minutes because GitHub
delays scheduled runs — fine for price tracking, and the script spaces
checks by *time since last check*, not by wall-clock ticks, so no
double-checks when a delayed run lands next to an on-time one.

## E. Your checklist (all browser-only, nothing to share)

- [x] GitHub account created, 2FA on
- [x] Public repo `cloud-tracker-agent` created (empty, no README)
- [x] Telegram bot created via @BotFather; token saved
- [x] Bot started; chat ID found
- [ ] Secrets `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` added in GitHub
      (SerpApi key later, when testing flights live) — **only step left;
      user does this himself, values never shared in chat**

When the code is built and you've pushed it + added secrets, tell me
"pushed" and I'll walk you through verifying the first heartbeat alert
in your Actions tab — you'll see every run, log, and alert there.
