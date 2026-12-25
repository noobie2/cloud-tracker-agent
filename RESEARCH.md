# Always-on cloud tracker → Telegram: research

Question: is there a free tool that runs continuously in the cloud, takes tasks
(price tracking, flight prices, news, …), handles several at once, and messages
me on Telegram when a condition is met? Or build it?

## Short answer

- **No single free product does all of that.** The pieces exist and are free;
  you assemble them. The hard part is never the scheduler — it is getting the
  data (e-commerce/flight sites block scrapers).
- **Yes, it can be built for ~$0**, and it is small: a scheduled Python script
  + Telegram Bot API + a task list. The LLM is optional and should *not* be
  the thing fetching prices (it hallucinates numbers); use it only to parse
  your instructions and summarise news.
- Closest off-the-shelf: **changedetection.io** (watches pages, Telegram
  alerts) on a free always-on VM, plus custom code for flights/news.

## What "continuously" really means (free reality)

Nothing free truly runs a perpetual process reliably, except a free VM.
Everything else is **polling**: wake up every N minutes/hours, check, compare
to last value, alert if changed past your threshold. For prices, polling
every 1–6 hours is usually what you want anyway — checking every minute just
gets your IP banned faster.

## Off-the-shelf options

| Tool | What it does | Free? | Telegram? | Catch |
|---|---|---|---|---|
| changedetection.io (self-hosted, Apache-2.0) | Watch URLs for price/text/restock changes, XPath/CSS selectors, browser rendering, AI change summaries | Yes, self-hosted; hosted plans from ~$9/mo | Yes (built-in notifiers) | Needs a host running 24/7; JS-heavy sites still flaky |
| Huginn | Self-hosted "agents" (RSS, scrape, HTTP, Telegram agents) — very flexible, dated UI | Yes, self-hosted | Yes (Telegram agent) | Needs a host; tinkery, Ruby app |
| n8n (self-hosted) | Visual workflow automation; ready-made "monitor website → Telegram" templates exist | Free for personal/internal use (fair-code licence) | Yes (trigger + node) | Heaviest of the three; overkill for a few trackers |
| ChatGPT Tasks / Gemini scheduled actions | Built-in scheduled AI tasks, run while you're offline | Free tier: ~once/day, few tasks, flexible time windows | No — results stay in the app | Cannot poll prices hourly; no guaranteed live browsing; prices from memory = unreliable |
| VisualPing / Distill.io / IFTTT / Make | Hosted page-change / automation | Very limited free tiers | Limited/none on free | Quotas hit fast with multiple tasks |

Verdict: changedetection.io covers the *product-price* use case almost
completely. Flights and news still need custom code (below).

## Free places to run it 24/7 (or near)

| Host | Truly always-on? | Limits / catches (checked Dec 2026) |
|---|---|---|
| **Oracle Cloud Always Free VM** | **Yes — best free option** | 2× AMD micro (1 GB RAM each) or ARM Ampere A1: 1,500 OCPU-hours + 9,000 GB-hours/mo ≈ 2 OCPU / 12 GB running 24/7. Catches: credit-card signup, ARM capacity often unavailable in popular regions, and Oracle *may reclaim idle instances* (95th-percentile CPU, network and — on ARM — memory all <20% over 7 days). A browser scraper usually uses enough to stay "non-idle", but keep your setup scripted so you can rebuild. |
| **GitHub Actions cron** | No server — stateless runs | Public repos: standard Linux runners effectively unlimited. Shortest schedule 5 min, but runs are **delayed/dropped at peak times** (treat as approximate). Public-repo schedules **auto-disable after 60 days without repo activity** — committing state back each run avoids this (and persists state). Private repos draw on a $12/mo credit (~2,000 Linux-min). No card needed for a GitHub account. Code is public (secrets stay secret via encrypted secrets). |
| **Cloudflare Workers + Cron Triggers** | No server — stateless runs | Free: 100k requests/day, **5 cron triggers per account**, only **10 ms CPU per scheduled run** — enough for a simple fetch-and-regex + Telegram call, not for heavy HTML parsing or a real browser (Browser Rendering is paid). No card usually required. |
| Google Cloud `e2-micro` Always Free | Yes | 1 instance/month, US regions only, 1 GB RAM, burstable. Card required. |
| Render / Hugging Face Spaces free | **No** | Free web services sleep after ~15 min idle (Render) / inactivity (HF). Useless for continuous polling unless you ping them constantly. |
| cron-job.org | N/A (just a pinger) | Free external cron that hits a URL every ≥1 min — useful only combined with a Worker/webhook endpoint. |
| Your own PC / mini-PC / Raspberry Pi | Yes, while powered | $0 cloud cost, residential IP (less likely banned by shops), but you pay electricity and it dies when the power/network does. |

## The data problem, per task type

This is where projects like this actually fail — plan for it:

1. **News — easy.** RSS feeds are free, stable and unlimited. Fetch → dedupe
   by link → (optionally) LLM-summarise/rank → Telegram digest daily or on
   new-item. No scraping, no bans.
2. **Product prices — medium/hard.** Amazon/Flipkart/etc. serve different
   pages to datacenter IPs, demand JS, and CAPTCHA bots. What works:
   changedetection.io with a CSS/XPath selector on the price element
   (server-rendered pages usually work), Playwright with a real browser
   (heavier, more often blocked), or official/affiliate APIs where offered
   (often restricted). Expect occasional breakage when a site changes its
   layout; poll every 1–6 h, not every minute.
3. **Flight prices — use an API, not scraping.** There is no official free
   Google Flights API. SerpApi's Google Flights engine is the standard
   route: **250 free searches/month** (≈8/day — enough for one route checked
   a few times a day, not hourly), then ~$25/mo for 1,000. Scraping Google
   Flights directly is brittle and blocked. Alert rule example: "tell me if
   DEL→BOM on 2027-01-15 drops below ₹X or by >10% vs last check".
4. **Stocks/crypto/weather/etc. — easy.** Free public APIs exist; same
   poll-compare-alert pattern.

## Recommended build for this project

Two phases; start with Phase 1 ($0, no server to babysit), upgrade only if
JS-heavy product pages defeat it.

**Phase 1 — GitHub Actions + Python (no VM, no card):**
- One Python script, no framework. Task list in `tasks.json` (or SQLite in
  the repo): each task = {type, target, threshold, last_value, last_checked}.
- `.github/workflows/track.yml` on a cron (e.g. every 30 min for APIs/RSS,
  hourly for product pages; GitHub may delay/drop runs — acceptable here).
- Fetches data deterministically per type:
  - `rss` → feedparser, dedupe, optional free-tier LLM summary (e.g.
    Gemini/OpenRouter free) — LLM never invents the numbers.
  - `url_price` → requests/Playwright + CSS selector/regex → float price.
  - `flight` → SerpApi (250 free searches/mo budget, checked 2–4×/day).
- On change beyond threshold → Telegram Bot API `sendMessage` (free/unlimited
  for your own bot; token + chat ID in GitHub Secrets).
- Commits updated state back → solves the 60-day disable and persists
  `last_value` between stateless runs.
- Natural-language front door (later, optional): message the Telegram bot
  "track DEL→BOM flights under ₹6000" → LLM parses it into a `tasks.json`
  entry → the deterministic code does the tracking. This is the "AI agent"
  feel without trusting an LLM to fetch prices.

**Phase 2 — Oracle Always Free VM (only if needed):**
- Same script (or changedetection.io alongside it) in Docker, run by systemd/
  cron, truly 24/7, can run a real browser for stubborn product pages.
- Keep an install script in the repo so the VM is rebuildable in minutes if
  Oracle reclaims it or capacity moves.

## Risks to know

- Scraping some sites may violate their ToS; datacenter IPs get blocked —
  keep request rates sane, expect retries/failures, alert on repeated
  failures instead of staying silent.
- GitHub Actions cron is best-effort (delays/drops), not a realtime guarantee.
- Oracle free capacity is scarce in many regions and idle instances can be
  reclaimed; never store anything only on the VM.
- API free tiers (SerpApi 250/mo etc.) are the real budget — design check
  frequency around them.
- Never let an LLM report a price it didn't fetch from a tool/API result.

## Bottom line

Something like this doesn't exist as one free finished product, but every
piece does. Build Phase 1 in ~an afternoon; it handles multiple tasks
(news, API flights, simple price pages) and messages Telegram. Move to the
Oracle VM + changedetection.io only when browser-heavy product tracking
demands a real 24/7 host.
