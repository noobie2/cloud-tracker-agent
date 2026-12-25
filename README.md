# Cloud Tracker Agent

Polls prices / flights / news on GitHub Actions cron and alerts on Telegram.
Full design: `PLAN.md`. Self-setup (accounts, bot, secrets): `SETUP.md`.

## Layout

- `tracker.py` — the whole app (stdlib only, Python 3.12)
- `tasks.json` — active tasks; `tasks.example.json` — paused templates
- `state.json` — last values, seen news, API counters (auto-committed by CI)
- `.github/workflows/track.yml` — wakes every 20 min; per-task schedules
  inside `tasks.json` decide what is actually due (timezone-aware windows)

## Telegram commands

`/add price <target> <url>` · `/add flight FROM TO YYYY-MM-DD <max>` ·
`/add news <rss_url>` · `/list` · `/pause|/resume|/remove <id>` ·
`/status` · `/ping` · `/help`

Commands are picked up at the next scheduled run (≤ ~20 min later) because
GitHub Actions is stateless — there is no always-listening server.

## Run locally

```bash
python tracker.py --dry-run          # prints what it would send, changes nothing
python -m unittest test_tracker -v   # self-tests
```

Secrets (GitHub Actions secrets / local env): `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_CHAT_ID`, `SERPAPI_API_KEY` (flights only). See `.env.example`.

## Known limits

- Shopping sites often block datacenter IPs / need JS: price tasks may fail;
  after 3 failures you get a warning instead of silence.
- GitHub cron is UTC + best-effort; runs can be delayed at peak times.
- Flights need SerpApi (free: 250 searches/mo; script counts and throttles).
- No LLM in this build: commands use plain formats above, prices are fetched
  by code (never generated).
