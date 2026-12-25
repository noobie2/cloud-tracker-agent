"""Always-on tracker: polls tasks on a schedule, alerts on Telegram.

Stdlib only. Run by GitHub Actions cron (see .github/workflows/track.yml).
Secrets (env): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, SERPAPI_API_KEY (optional).
"""
import argparse, json, os, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
DRY = False
FAILURE_ALERT_AT = 3
SERPAPI_FREE_MONTHLY = 250
UA = {"User-Agent": "Mozilla/5.0 (compatible; cloud-tracker-agent/1.0)"}
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                             "Chrome/120.0 Safari/537.36",
              "Accept-Language": "en-IN,en;q=0.9"}


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def get_tz(name):
    try:
        return ZoneInfo(name)
    except Exception:  # Windows without tzdata: IST is fixed-offset anyway
        if name == "Asia/Kolkata":
            return timezone(timedelta(hours=5, minutes=30))
        return timezone.utc


def http_get(url, timeout=25, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---------- Telegram ----------

def tg_send(token, chat_id, text):
    if DRY:
        print(f"[dry-run] Telegram would send:\n{text}\n---")
        return True
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=20)
        return True
    except Exception as e:
        print(f"Telegram send failed: {e}", file=sys.stderr)
        return False


def tg_updates(token, offset):
    url = f"https://api.telegram.org/bot{token}/getUpdates?timeout=5&offset={offset or 0}"
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.loads(r.read()).get("result", [])


HELP = """Commands (just copy the shapes below):

— PRODUCT PRICE —
/add price <target_amount> <url>
Example: /add price 40000 https://www.amazon.in/dp/B0FM3X3DW5
Tips: use the short /dp/<ASIN> link, drop everything after ? in the URL.
amazon.* links auto-get: hourly 08:00-20:00 IST, every 30min 23:00-04:00 IST.
You get an alert at/below your target, or on a 10%+ drop. No reply = no change.

— FLIGHT, ONE DATE (one-way fare) —
/add flight <FROM> <TO> <YYYY-MM-DD> <max_amount>
Example: /add flight BOM HND 2027-03-01 30000
Airport codes: BOM=Mumbai, DEL=Delhi, HND/NRT=Tokyo, KIX=Osaka.

— FLIGHTS, MANY MONTHS (round-trip total) —
/add flights <FROM> <TO_CSV> <YEAR> <MONTHS_CSV> <max_total> [trip_days]
Example: /add flights BOM HND,NRT,KIX 2027 3,4,6,10,11 55000 7
Means: Mumbai to Tokyo/Osaka, Mar+Apr+Jun+Oct+Nov 2027, 7-day trips,
sampled on the 1st & 15th, scanned weekly. Alert if out+return ≤ 55000.
trip_days is optional (default 7). Needs the SERPAPI_API_KEY secret set.

— NEWS —
/add news <rss_feed_url>

— MANAGE TASKS —
/list                    show tasks, last values, paused/active
/pause task2             stop checking it (keeps the task)
/resume task2            start checking again
/remove task2            delete it forever
/status                  task count + SerpApi searches used this month
/ping                    is the bot alive?

Replies to commands arrive at the next check run (within ~20 min),
because there is no always-on server behind this bot.

— OR JUST WRITE NORMALLY (no slash needed) —
track this product https://www.amazon.in/dp/B0FM3X3DW5 if it is less than 40000 alert me
track flights from Mumbai to Japan in March, April, June, Oct and Nov of 2027 under 55000 total return
track flights from Mumbai to Tokyo on 2027-03-01 under 30000
send me news about cricket every day
list tasks / pause task2 / resume task2 / remove task2"""


def new_id(tasks, state):
    n = 1
    ids = {t.get("id") for t in tasks} | set(state.get("tasks", {}))
    while f"task{n}" in ids:
        n += 1
    return f"task{n}"


def make_price_task(tid, url, target):
    asin = re.search(r"/dp/([A-Z0-9]{10})", url)
    host = urllib.parse.urlparse(url if "://" in url else f"https://{url}").netloc
    if asin and "amazon" in host:  # canonical short link, tracking junk dropped
        url = f"https://{host}/dp/{asin.group(1)}"
    t = {"id": tid, "type": "url_price", "label": url[:60], "url": url,
         "target_price": float(target), "alert_drop_pct": 10}
    if "amazon." in url:
        t["price_regex"] = r'a-price-whole">([\d,]+)'
        t["schedule"] = {"timezone": "Asia/Kolkata", "windows": [
            {"start": "08:00", "end": "20:00", "every_minutes": 60},
            {"start": "23:00", "end": "04:00", "every_minutes": 30}]}
    return t


def make_flights_task(tid, frm, to, year, months, max_total, trip_days=7):
    return {"id": tid, "type": "flight_watch", "label": f"{frm}→{to} {year} months {months}",
            "from": frm.upper(), "to": to.upper(), "year": int(year),
            "months": [int(m) for m in months], "sample_days": [1, 15],
            "trip_days": int(trip_days), "max_total": float(max_total),
            "schedule": {"every_minutes": 7 * 24 * 60}}


CITIES = {  # mention -> airport code(s); "japan"/"tokyo" expand to multiple in ONE search
    "mumbai": "BOM", "bombay": "BOM", "delhi": "DEL", "new delhi": "DEL",
    "bangalore": "BLR", "bengaluru": "BLR", "hyderabad": "HYD", "chennai": "MAA",
    "kolkata": "CCU", "pune": "PNQ", "goa": "GOI", "ahmedabad": "AMD", "kochi": "COK",
    "tokyo": "HND,NRT", "osaka": "KIX", "japan": "HND,NRT,KIX",
    "seoul": "ICN", "singapore": "SIN", "bangkok": "BKK", "dubai": "DXB",
    "london": "LHR", "paris": "CDG",
}
MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
          "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
          "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
          "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}


def _amount(no_url_text):
    m = re.search(r"(?:below|less than|under|at most|maximum|max|up to|₹|rs\.?|inr)\s*₹?\s*([\d][\d,]*)",
                  no_url_text, re.I)
    if m:
        return float(m.group(1).replace(",", ""))
    years = set(re.findall(r"\b20\d\d\b", no_url_text))
    nums = [n for n in re.findall(r"\b[\d][\d,]{2,}\b", no_url_text) if n not in years]
    return float(nums[0].replace(",", "")) if nums else None


def parse_natural(text, tasks, state):
    """Plain-sentence requests -> tasks. Returns reply, or None if not understood."""
    low = text.lower()
    urls = [u.rstrip(").,") for u in re.findall(r"https?://\S+", text)]
    no_url = re.sub(r"https?://\S+", " ", text)
    tid = new_id(tasks, state)

    found = []
    for name, code in CITIES.items():
        for m in re.finditer(rf"\b{re.escape(name)}\b", low):
            found.append((m.start(), code))
    found = [code for _, code in sorted(found)]
    # dedupe consecutive duplicates from overlapping names (e.g. "new delhi")
    mentions = [c for i, c in enumerate(found) if i == 0 or c != found[i - 1]]
    months = []
    for name, num in MONTHS.items():
        for m in re.finditer(rf"\b{name}\b", low):
            months.append((m.start(), num))
    months = [n for _, n in sorted(set(months))]

    if any(w in low for w in ("flight", "flights", "fly", "airfare", "ticket")):
        if len(mentions) < 2:
            return ("I heard a flight request but couldn't find a route. "
                    "Example: track flights from Mumbai to Japan in March 2027 under 55000")
        amount = _amount(no_url)
        if amount is None:
            return ("Flight route understood, but no max price. "
                    "Example: …under 55000 total return")
        y = re.search(r"\b(20\d\d)\b", low)
        year = int(y.group(1)) if y else datetime.now(timezone.utc).year + 1
        trip = 14 if "fortnight" in low or "2 weeks" in low else \
            7 if "week" in low else None
        m_days = re.search(r"(\d+)\s*(?:day|night)", low)
        if m_days:
            trip = int(m_days.group(1))
        if months:
            t = make_flights_task(tid, mentions[0], mentions[1], year, months, amount, trip or 7)
            tasks.append(t)
            return (f"Added {tid}: weekly scan {t['from']}→{t['to']}, {t['trip_days']}-day trips, "
                    f"year {year} months {months}, alert if total ≤ ₹{amount:g}. "
                    "Needs SERPAPI_API_KEY secret.")
        iso = re.search(r"\b(20\d\d-\d{2}-\d{2})\b", text)
        day_m = re.search(r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")", low)
        when = None
        if iso:
            when = iso.group(1)
        elif day_m:
            when = date(year, MONTHS[day_m.group(2)], int(day_m.group(1))).isoformat()
        if when:
            tasks.append({"id": tid, "type": "flight", "label": f"{mentions[0]}→{mentions[1]} {when}",
                          "from": mentions[0].upper(), "to": mentions[1].upper(),
                          "date": when, "max_price": amount})
            return f"Added {tid}: one-way {mentions[0]}→{mentions[1]} on {when}, alert ≤ ₹{amount:g}."
        return ("I understood the route but no date/months. "
                "Example: track flights from Mumbai to Tokyo in March 2027 under 55000")

    if "news" in low:
        if urls:
            feed = urls[0]
        else:
            stop = {"track", "send", "me", "news", "daily", "every", "day", "about", "the", "a", "please", "update", "updates"}
            topic = [w for w in re.findall(r"[a-z]+", low) if w not in stop]
            q = "+".join(topic[:6]) or "technology"
            feed = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
        tasks.append({"id": tid, "type": "news", "label": feed[:60], "feeds": [feed],
                      "schedule": {"every_minutes": 1440}})
        return f"Added {tid}: daily news digest from {feed}."

    if urls:
        amount = _amount(no_url)
        if amount is None:
            return ("I found the link but no target price. "
                    "Example: track this product <link> if it is less than 40000 alert me")
        t = make_price_task(tid, urls[0], amount)
        tasks.append(t)
        return f"Added {tid}: price alert ≤ ₹{amount:g} for {t['url']}."

    return None


def handle_command(text, tasks, state):
    """Returns reply text. Mutates tasks in place."""
    stripped = text.strip()
    if not stripped:
        return HELP
    low = stripped.lower()
    if not low.startswith("/"):
        # plain words for manage-verbs, else natural-language parsing
        tid_m = re.search(r"\b(task\d+)\b", low)
        for verb, cmd in (("pause", "/pause"), ("resume", "/resume"), ("remove", "/remove"), ("delete", "/remove")):
            if low.startswith(verb) and tid_m:
                stripped = f"{cmd} {tid_m.group(1)}"
                low = stripped
                break
        else:
            if low in ("list", "status", "ping", "help") or low.startswith(("list ", "status ", "ping ", "help ")):
                stripped = "/" + low.split()[0]
                low = stripped
            else:
                reply = parse_natural(stripped, tasks, state)
                if reply:
                    return reply
                return ("I couldn't understand that one. Try, for example:\n"
                        "track this product https://www.amazon.in/dp/B0FM3X3DW5 if it is less than 40000 alert me\n"
                        "track flights from Mumbai to Japan in March, April, June, Oct and Nov of 2027 under 55000 total return\n"
                        "…or send /help for the /add formats.")
    parts = stripped.split()
    cmd = parts[0].lower()
    if cmd in ("/start", "/help"):
        return "Tracker bot ready.\n" + HELP
    if cmd == "/ping":
        return f"✅ alive, {datetime.now(timezone.utc).isoformat()}"
    if cmd == "/list":
        if not tasks:
            return "No tasks yet. " + HELP
        lines = []
        for t in tasks:
            st = state.get("tasks", {}).get(t["id"], {})
            lines.append(f"{t['id']}: [{t['type']}] {t.get('label', '')} "
                         f"({'paused' if t.get('paused') else 'active'}, "
                         f"last={st.get('last_value', '—')}, checked={st.get('last_checked_at', 'never')[:19]})")
        return "\n".join(lines)
    if cmd == "/status":
        now = datetime.now(timezone.utc)
        used = state.get("serpapi", {}).get(now.strftime("%Y-%m"), 0)
        return (f"{len(tasks)} task(s). SerpApi searches this month: {used}/{SERPAPI_FREE_MONTHLY}.\n" + HELP)
    if cmd == "/add":
        if len(parts) < 2:
            return HELP
        kind = parts[1].lower()
        tid = new_id(tasks, state)
        if kind == "price" and len(parts) >= 4:
            t = make_price_task(tid, parts[3], float(parts[2]))
            tasks.append(t)
            return f"Added {tid}: price alerts at or below {parts[2]} for {t['url']}.\n" + HELP
        if kind == "flights" and len(parts) >= 7:
            trip_days = int(parts[7]) if len(parts) >= 8 else 7
            t = make_flights_task(tid, parts[2], parts[3], int(parts[4]),
                                  parts[5].split(","), float(parts[6]), trip_days)
            tasks.append(t)
            return (f"Added {tid}: weekly scan {t['from']}→{t['to']}, "
                    f"{trip_days}-day trips in year {parts[4]} months {parts[5]}, "
                    f"alert if total return ≤ {parts[6]}. Needs SERPAPI_API_KEY secret.\n" + HELP)
        if kind == "flight" and len(parts) >= 6:
            tasks.append({"id": tid, "type": "flight", "label": f"{parts[2]}→{parts[3]} {parts[4]}",
                          "from": parts[2].upper(), "to": parts[3].upper(), "date": parts[4],
                          "max_price": float(parts[5])})
            return f"Added {tid}: flight {parts[2].upper()}→{parts[3].upper()} on {parts[4]}, alert ≤ {parts[5]}.\n" + HELP
        if kind == "news" and len(parts) >= 3:
            tasks.append({"id": tid, "type": "news", "label": parts[2][:60],
                          "feeds": [parts[2]], "schedule": {"every_minutes": 1440}})
            return f"Added {tid}: daily news digest from {parts[2]}.\n" + HELP
        return "Usage:\n" + HELP
    if cmd in ("/pause", "/resume", "/remove") and len(parts) >= 2:
        tid = parts[1]
        t = next((x for x in tasks if x["id"] == tid), None)
        if not t:
            return f"No task {tid}. Try /list."
        if cmd == "/pause":
            t["paused"] = True
            return f"Paused {tid}."
        if cmd == "/resume":
            t.pop("paused", None)
            return f"Resumed {tid}."
        tasks.remove(t)
        return f"Removed {tid}."
    return HELP


# ---------- Scheduling ----------

def in_window(t, start, end):  # "HH:MM" strings, may cross midnight
    return start <= end and start <= t <= end or start > end and (t >= start or t <= end)


def task_due(task, st, now_utc):
    if task.get("paused"):
        return False
    sched = task.get("schedule") or {}
    tz = get_tz(sched.get("timezone", "Asia/Kolkata"))
    now = now_utc.astimezone(tz)
    last = st.get("last_checked_at")
    last_dt = datetime.fromisoformat(last) if last else None
    every = None
    for w in sched.get("windows", []):
        if in_window(now.strftime("%H:%M"), w["start"], w["end"]):
            every = w["every_minutes"]
            break
    if every is None:
        every = sched.get("fallback_every_minutes") or (sched.get("every_minutes") if not sched.get("windows") else None)
    if every is None:
        return False
    return last_dt is None or (now_utc - last_dt) >= timedelta(minutes=every)


# ----------alert logic (pure, tested) ----------

def should_alert(value, last_value, last_alert_value, target=None, drop_pct=10):
    if value is None:
        return False
    if last_alert_value is not None and value >= last_alert_value:
        return False  # already alerted at this level or higher
    if target is not None and value <= target:
        return True
    return last_value is not None and value <= last_value * (1 - drop_pct / 100)


# ---------- fetchers / parsers (pure parts tested) ----------

def parse_price(html, task):
    pattern = task.get("price_regex")
    if pattern:
        m = re.search(pattern, html)
        if not m:
            return None
        s = m.group(1) if m.groups() else m.group(0)
    else:
        text = re.sub(r"<[^>]+>", " ", html)
        m = re.search(r"(?:₹|Rs\.?|INR|\$)\s*([\d,]+(?:\.\d+)?)", text)
        if not m:
            return None
        s = m.group(1)
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def parse_feed(raw):
    items = []
    root = ET.fromstring(raw)
    for el in root.iter("item"):
        link = el.findtext("link")
        title = el.findtext("title")
        if link and title:
            items.append({"title": title.strip(), "link": link.strip()})
    if not items:  # Atom
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for el in root.iter("{http://www.w3.org/2005/Atom}entry"):
            link = el.find("a:link", ns)
            title = el.findtext("a:title", namespaces=ns)
            if link is not None and title:
                items.append({"title": title.strip(), "link": link.get("href", "")})
    return items


def extract_min_fare(payload):
    fares = []
    for sec in ("best_flights", "other_flights"):
        for f in payload.get(sec, []) or []:
            if isinstance(f.get("price"), (int, float)):
                fares.append(f["price"])
    return min(fares) if fares else None


def serpapi_month_used(state):
    return state.setdefault("serpapi", {}).get(datetime.now(timezone.utc).strftime("%Y-%m"), 0)


def fetch_oneway(dep, arr, day, state):
    """One search: cheapest fare dep->arr on a date. Returns (fare, error)."""
    key = os.environ.get("SERPAPI_API_KEY")
    if not key:
        return None, "SERPAPI_API_KEY not set"
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    if serpapi_month_used(state) >= SERPAPI_FREE_MONTHLY:
        return None, "SerpApi free quota reached for this month"
    q = urllib.parse.urlencode({
        "engine": "google_flights", "api_key": key, "type": 2,
        "departure_id": dep, "arrival_id": arr,
        "outbound_date": day.isoformat(), "currency": "INR", "hl": "en", "adults": 1})
    payload = json.loads(http_get(f"https://serpapi.com/search.json?{q}"))
    if "error" in payload:
        return None, str(payload["error"])[:200]
    state["serpapi"][month] = serpapi_month_used(state) + 1
    return extract_min_fare(payload), None


def fetch_flight(task, state):
    return fetch_oneway(task["from"], task["to"], date.fromisoformat(task["date"]), state)


def sample_trips(task):
    """[(outbound_date, return_date)] for each month/sample day."""
    out = []
    for m in task["months"]:
        for d in task.get("sample_days", [1, 15]):
            try:
                dep = date(task["year"], m, d)
            except ValueError:
                continue
            out.append((dep, dep + timedelta(days=task.get("trip_days", 7))))
    return out


def best_trip(pairs):
    """pairs: [(out_date, ret_date, out_fare, ret_fare)] -> cheapest total or None."""
    valid = [p for p in pairs if p[2] is not None and p[3] is not None]
    if not valid:
        return None
    dep, ret, of, rf = min(valid, key=lambda p: p[2] + p[3])
    return {"total": of + rf, "outbound": dep, "return": ret, "out_fare": of, "ret_fare": rf}


# ---------- task runners ----------

def note_failure(task, st, token, chat_id, err):
    st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
    print(f"[{task['id']}] FAILED ({st['consecutive_failures']}): {err}", file=sys.stderr)
    if st["consecutive_failures"] == FAILURE_ALERT_AT:
        tg_send(token, chat_id, f"⚠️ Couldn't check '{task.get('label', task['id'])}' "
                               f"({FAILURE_ALERT_AT} times in a row): {err}\n"
                               "The site may have changed its layout or is blocking us.")


def run_price(task, st, token, chat_id):
    raw = http_get(task["url"], headers=BROWSER_UA).decode("utf-8", "ignore")
    value = parse_price(raw, task)
    if value is None:
        raise ValueError("no price found on page (selector/regex may be outdated)")
    return value, None


def run_flight(task, st, token, chat_id):
    value, err = fetch_flight(task, state_global)
    if err:
        raise RuntimeError(err)
    if value is None:
        raise ValueError("no fares returned by flight API")
    return value, f"{task['from']}→{task['to']} one-way on {task['date']}"


def run_flight_watch(task, st, token, chat_id):
    """Scan sampled round trips across months; value = cheapest total return fare."""
    trips = sample_trips(task)
    needed = 2 * len(trips)
    if serpapi_month_used(state_global) + needed > SERPAPI_FREE_MONTHLY:
        raise RuntimeError(f"scan needs {needed} searches, only "
                           f"{SERPAPI_FREE_MONTHLY - serpapi_month_used(state_global)} left this month")
    pairs = []
    for dep, ret in trips:
        out_fare, err = fetch_oneway(task["from"], task["to"], dep, state_global)
        if err:
            raise RuntimeError(err)
        ret_fare, err = fetch_oneway(task["to"], task["from"], ret, state_global)
        if err:
            raise RuntimeError(err)
        pairs.append((dep, ret, out_fare, ret_fare))
    best = best_trip(pairs)
    if not best:
        raise ValueError("no fares returned for any sampled dates")
    detail = (f"out {best['outbound']} ₹{best['out_fare']:g} + "
              f"return {best['return']} ₹{best['ret_fare']:g} = ₹{best['total']:g} total")
    return float(best["total"]), detail


def run_news(task, st, token, chat_id):
    seen = state_global.setdefault("seen_links", [])
    new = []
    for feed in task.get("feeds", []):
        for item in parse_feed(http_get(feed)):
            if item["link"] not in seen:
                new.append(item)
                seen.append(item["link"])
    state_global["seen_links"] = seen[-500:]
    if new:
        body = "\n".join(f"• {i['title']}\n  {i['link']}" for i in new[:10])
        tg_send(token, chat_id, f"📰 {task.get('label', 'News')} — {len(new)} new item(s):\n{body}")
    return f"{len(new)} new", None


state_global = {}


def main():
    global DRY, state_global
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--tasks", default=str(BASE / "tasks.json"))
    ap.add_argument("--state", default=str(BASE / "state.json"))
    args = ap.parse_args()
    DRY = args.dry_run

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    tasks = load_json(args.tasks, {"tasks": []}).get("tasks", [])
    state_global = load_json(args.state, {})
    state_global.setdefault("tasks", {})

    if token and chat_id and not DRY:
        try:
            for upd in tg_updates(token, state_global.get("tg_offset", 0)):
                state_global["tg_offset"] = upd["update_id"] + 1
                msg = upd.get("message", {})
                if str(msg.get("chat", {}).get("id", "")) != str(chat_id):
                    continue  # only listen to the owner
                reply = handle_command(msg.get("text", ""), tasks, state_global)
                if reply:
                    tg_send(token, chat_id, reply)
        except Exception as e:
            print(f"Telegram poll failed: {e}", file=sys.stderr)

    now = datetime.now(timezone.utc)
    if not state_global.get("heartbeat_sent") and token and chat_id:
        tg_send(token, chat_id, f"✅ Tracker alive. {len(tasks)} task(s) configured.\n" + HELP)
        state_global["heartbeat_sent"] = True

    runners = {"url_price": run_price, "flight": run_flight,
               "flight_watch": run_flight_watch, "news": run_news}
    for task in tasks:
        st = state_global["tasks"].setdefault(task["id"], {})
        if not task_due(task, st, now):
            continue
        runner = runners.get(task["type"])
        if not runner:
            print(f"[{task['id']}] unknown type {task['type']}", file=sys.stderr)
            continue
        try:
            value, detail = runner(task, st, token, chat_id)
        except Exception as e:
            note_failure(task, st, token, chat_id, e)
            st["last_checked_at"] = now.isoformat()
            continue
        st["consecutive_failures"] = 0
        st["last_checked_at"] = now.isoformat()
        if task["type"] in ("url_price", "flight", "flight_watch"):
            target = task.get("target_price", task.get("max_price", task.get("max_total")))
            if should_alert(value, st.get("last_value"), st.get("last_alert_value"),
                            target, task.get("alert_drop_pct", 10)):
                st["last_alert_value"] = value
                tg_send(token, chat_id, f"🔔 {task.get('label', task['id'])}: ₹{value:g} "
                                        f"(was {st.get('last_value', '—')})\n{detail or ''}\n"
                                        f"{task.get('url', '')}".strip())
            st["last_value"] = value
        else:
            st["last_value"] = value
        print(f"[{task['id']}] ok: {value}")

    if not DRY:
        save_json(args.state, state_global)
        save_json(args.tasks, {"tasks": tasks})
    print(f"Done. {len(tasks)} task(s), dry_run={DRY}")


if __name__ == "__main__":
    main()
