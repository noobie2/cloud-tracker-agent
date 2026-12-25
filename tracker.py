"""Always-on tracker: polls tasks on a schedule, alerts on Telegram.

Stdlib only. Run by GitHub Actions cron (see .github/workflows/track.yml).
Secrets (env): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, SERPAPI_API_KEY (optional).
"""
import argparse, json, os, re, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
DRY = False
FAILURE_ALERT_AT = 3
SERPAPI_FREE_MONTHLY = 250
UA = {"User-Agent": "Mozilla/5.0 (compatible; cloud-tracker-agent/1.0)"}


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


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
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


HELP = """Commands:
price  /add price <target_amount> <url>     e.g. /add price 20000 https://…
flight /add flight <FROM> <TO> <YYYY-MM-DD> <max_amount>
news   /add news <rss_feed_url>
list   /list
stop   /pause <id>   /resume <id>   /remove <id>
info   /status       /ping          /help"""


def new_id(tasks, state):
    n = 1
    ids = {t.get("id") for t in tasks} | set(state.get("tasks", {}))
    while f"task{n}" in ids:
        n += 1
    return f"task{n}"


def handle_command(text, tasks, state):
    """Returns reply text. Mutates tasks in place."""
    parts = text.strip().split()
    if not parts:
        return HELP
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
            tasks.append({"id": tid, "type": "url_price", "label": parts[3][:60],
                          "url": parts[3], "target_price": float(parts[2]),
                          "alert_drop_pct": 10})
            return f"Added {tid}: price alerts at or below {parts[2]} for {parts[3]}.\n" + HELP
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


def fetch_flight(task, state):
    """Returns (fare_or_None, error_or_None). Counts usage in state."""
    key = os.environ.get("SERPAPI_API_KEY")
    if not key:
        return None, "SERPAPI_API_KEY not set"
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    used = state.setdefault("serpapi", {}).get(month, 0)
    if used >= SERPAPI_FREE_MONTHLY:
        return None, "SerpApi free quota reached for this month"
    q = urllib.parse.urlencode({
        "engine": "google_flights", "api_key": key,
        "departure_id": task["from"], "arrival_id": task["to"],
        "outbound_date": task["date"], "currency": "INR", "hl": "en", "adults": 1})
    payload = json.loads(http_get(f"https://serpapi.com/search.json?{q}"))
    if "error" in payload:
        return None, str(payload["error"])[:200]
    state["serpapi"][month] = used + 1
    return extract_min_fare(payload), None


# ---------- task runners ----------

def note_failure(task, st, token, chat_id, err):
    st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
    print(f"[{task['id']}] FAILED ({st['consecutive_failures']}): {err}", file=sys.stderr)
    if st["consecutive_failures"] == FAILURE_ALERT_AT:
        tg_send(token, chat_id, f"⚠️ Couldn't check '{task.get('label', task['id'])}' "
                               f"({FAILURE_ALERT_AT} times in a row): {err}\n"
                               "The site may have changed its layout or is blocking us.")


def run_price(task, st, token, chat_id):
    raw = http_get(task["url"]).decode("utf-8", "ignore")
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
    return value, None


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

    runners = {"url_price": run_price, "flight": run_flight, "news": run_news}
    for task in tasks:
        st = state_global["tasks"].setdefault(task["id"], {})
        if not task_due(task, st, now):
            continue
        runner = runners.get(task["type"])
        if not runner:
            print(f"[{task['id']}] unknown type {task['type']}", file=sys.stderr)
            continue
        try:
            value, _ = runner(task, st, token, chat_id)
        except Exception as e:
            note_failure(task, st, token, chat_id, e)
            st["last_checked_at"] = now.isoformat()
            continue
        st["consecutive_failures"] = 0
        st["last_checked_at"] = now.isoformat()
        if task["type"] in ("url_price", "flight"):
            target = task.get("target_price", task.get("max_price"))
            if should_alert(value, st.get("last_value"), st.get("last_alert_value"),
                            target, task.get("alert_drop_pct", 10)):
                st["last_alert_value"] = value
                tg_send(token, chat_id, f"🔔 {task.get('label', task['id'])}: {value:g} "
                                        f"(was {st.get('last_value', '—')})\n{task.get('url', '')}".strip())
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
