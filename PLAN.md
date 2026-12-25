# Plan: always-on tracker agent → Telegram (not built yet)

Status: **plan only. No code written.**

## 1. What you experience

You message your Telegram bot in plain English:

> "Track this product https://… tell me if it drops below ₹20,000"
> "DEL → BOM, 15 Jan, tell me if under ₹6,000"
> "Send me tech + AI news every morning, only important stuff"

The bot confirms: *"Added. I'll check every 4 hours and message you if…"*

Later, unprompted, you get:

> ⚠️ Price drop: Headphones X — ₹24,999 → ₹18,499 (−26%)
> Link: …

You can also ask `/list`, `/pause 2`, `/remove 2`, `/status` any time.

**Honest limit:** checks happen on a schedule (every 30 min – 6 h depending on
task type), not truly continuously. For prices that is a feature: checking
every minute mainly gets the host IP banned.

## 2. How it functions (one cycle)

```
        ┌─────────────┐   wakes the script     ┌──────────────────┐
        │  Scheduler  │ ─────────────────────▶ │  Tracker script  │
        │ (GitHub     │   every 30min–6h       │  (Python, ~300   │
        │  Actions    │                        │   lines, no web  │
        │  cron)      │                        │   server)        │
        └─────────────┘                        └────────┬─────────┘
                                                        │
              ┌─────────────────────────────────────────┼──────────────────────────┐
              ▼                                         ▼                          ▼
     1. Read tasks +        2. Per task: fetch data    3. Compare vs last value
        saved state            (type-specific)            / threshold / seen-items
              │                                         │                          │
              │                          changed enough? ──No──▶ update state only  │
              │                                         │Yes                       │
              │                                         ▼                          │
              │                              4. Telegram alert ────────────────────┘
              │                                         │
              └──────── 5. Save state + logs ◀──────────┘
                        (state committed back to repo / stored on VM)
```

Step by step each run:

1. **Wake & load** — scheduler starts the script; it loads the task list and
   the last-known values (`state.json` / SQLite).
2. **Check Telegram for your commands** — polls the bot's pending messages,
   turns new ones into tasks (an LLM parses your sentence into a structured
   task; the *checking itself* is plain deterministic code).
3. **Fetch per task type**
   - `url_price`: download page → extract price via CSS selector/regex.
   - `flight`: call flight API (SerpApi Google Flights) for route+dates.
   - `news`: fetch RSS feeds, drop duplicates/already-sent items;
     LLM summarises + ranks, code keeps only items above threshold.
4. **Compare** — price vs your target and vs last check; flight vs your max
   fare; news vs "already sent". Small wiggles (<~2% or < your set %) are
   ignored so you don't get spammed.
5. **Alert** — if a condition fires, one Telegram message via the free Bot
   API (token + your chat ID stored as secrets, never in code).
6. **Persist** — new last-values, last-checked time, seen-news IDs, API-usage
   counters are written back to state. On GitHub Actions this commit also
   keeps the repo "active" so the schedule never auto-disables at 60 days.
7. **Fail loudly, not silently** — if a site blocks us / a selector breaks,
   retry with back-off; after 3 failures in a row you get a Telegram warning
   ("couldn't check X — site may have changed its layout") instead of silence.

### Example walk-throughs

**Product:** task = {url, selector, target ₹20,000, check every 4 h}.
Run fetches page → ₹18,499 → below target → alert with old/new price + link →
state updated so you won't re-alert until it drops another ≥5% or crosses
back above/below target.

**Flight:** task = {DEL→BOM, 2027-01-15, max ₹6,000, check 3×/day}.
SerpApi free budget is 250 searches/mo, so the script counts usage in state
and stops before exhausting it. Lowest fare ≥ max → no message (status only).

**News:** task = {topics/feeds, digest at 08:00}. Run collects new RSS items,
dedupes against sent-history, LLM writes a 5-bullet brief, Telegram sends it.
No new important items → no message (or a one-line "nothing new").

## 3. Components

| Piece | Job | Tech |
|---|---|---|
| Scheduler | Wake the script on time | GitHub Actions cron (Phase 1) / system cron in Docker on Oracle VM (Phase 2) |
| Task engine | Fetch, parse, compare per task | Python, `requests` (+ Playwright only in Phase 2 if needed) |
| Task store + state | Your tasks + last values/seen items | `tasks.json` + `state.json` (Phase 1); SQLite (Phase 2) |
| Telegram | Alerts out, commands in | Bot API (`sendMessage` / `getUpdates` polling) |
| LLM (optional, bounded) | Parse your sentences into tasks; summarise news | Free-tier API (Gemini/OpenRouter). Never fetches prices, never invents numbers |
| Flight data | Fares | SerpApi (250 free searches/mo) |
| Secrets | Bot token, API keys | GitHub Secrets / VM `.env` — never committed |

## 4. Build order (each step independently useful)

0. **Accounts/setup** — create Telegram bot via @BotFather; GitHub repo;
   optional SerpApi key. *You provide bot token + chat ID; everything else
   goes in secrets.*
1. **Skeleton + heartbeat** — scheduler runs hourly, script sends you
   "✅ tracker alive, 0 tasks" on Telegram. Proves the free hosting path.
2. **News digest** — RSS fetch → dedupe → Telegram. (Easiest, no bans.)
3. **Product price tracker** — one task hardcoded, selector extraction,
   threshold alert, failure alerts.
4. **Flight tracker** — SerpApi integration + monthly budget guard.
5. **Conversational control** — message the bot to add/list/pause/remove
   tasks; LLM parses sentences into the task schema. (On GitHub Actions,
   commands are picked up at the next scheduled run — latency = the check
   interval. On the Phase-2 VM it's near-instant via long-polling.)
6. **Hardening** — dry-run/test mode, sample-fixture tests for parsers and
   alert logic, log summaries, budget caps.

## 5. Proposed repo layout

```
cloud-tracker-agent/
  RESEARCH.md            ← done
  PLAN.md                ← this file
  tracker.py             ← single script (Phase 1): scheduler is external,
                           so no server/framework needed
  tasks.json             ← your tasks (created at runtime / by commands)
  state.json             ← last values, seen news, API counters (auto-updated)
  .github/workflows/track.yml   ← cron schedule(s)
  requirements.txt
  .env.example           ← names of secrets needed (no real values)
```

## 6. Decisions (recorded 2026-12-23)

1. **Host: GitHub Actions.** No hosting to maintain — GitHub is not a server
   you host on; each scheduled run spins up a temporary machine, runs the
   script, saves state back to the repo, and discards the machine.
2. **Repo: public.** Unlimited standard-runner minutes; task list/URLs are
   world-visible, but tokens/keys live in encrypted Actions secrets and are
   never committed. Acceptable here; revisit only if tasks become sensitive.
3. **First flight route+date: user will provide after the build.** Until
   then the flight handler is tested against a saved sample response.
   A live flight check needs a SerpApi key (free tier: 250 searches/mo) —
   user to supply it as a secret at test time.
4. **Credentials: user sets up GitHub + Telegram themselves** and pastes
   tokens only into GitHub Actions secrets — never in chat, never committed.
   See `SETUP.md`.
5. **Per-task custom schedules** (e.g. Amazon hourly 08:00–20:00 IST, every
   30 min 23:00–04:00): GitHub cron wakes the script every ~20 min; each
   task's own timezone/window/interval rules in `tasks.json` decide whether
   it's due. See `SETUP.md` §D.

## 7. Explicitly out of scope (v1)

- Auto-buying / checking out; login-walled or CAPTCHA-protected pages.
- True realtime (sub-5-minute) monitoring.
- Multi-user support (this is a one-person bot: only your chat ID is heard).
- Guaranteeing any particular shopping/flight site stays scrapeable —
  failure alerts are the mitigation, not a promise.

## 8. Risks carried into the build

- Shopping sites block datacenter IPs — expect some product tasks to need
  the Phase-2 browser/VM or an official API.
- GitHub Actions cron delays/drops runs at peak; alerts may arrive late.
- API quotas (SerpApi 250/mo, LLM free tiers) are hard budgets — the script
  counts usage and throttles itself.
- LLM is used only for parsing/summarising; every price/fare in an alert
  comes from a fetched page/API response, with the source link attached.
