import sqlite3
import json, logging, os, re, threading, time, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "wire_shield_state.json"
SPLITS_FILE = ROOT / "wire_splits_watch.json"

FEEDS = [
    ("GlobeNewswire", "https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies"),
    ("GlobeNewswire-Fin", "https://www.globenewswire.com/RssFeed/subjectcode/15-Financing%20Agreements/feedTitle/GlobeNewswire%20-%20Financing%20Agreements"),
    ("GlobeNewswire-Cap", "https://www.globenewswire.com/RssFeed/subjectcode/27-Stock%20Market%20News/feedTitle/GlobeNewswire%20-%20Stock%20Market%20News"),
    ("PRNewswire", "https://www.prnewswire.com/rss/news-releases-list.rss"),
    ("PRNewswire-Fin", "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss"),
]

TICKER_PATTERNS = [
    re.compile(r'\b(?:NASDAQ|Nasdaq|NYSE|NYSE\s*American|AMEX)\s*(?:Capital\s*Market|Global\s*Market)?\s*[:;-]\s*\$?([A-Z]{1,5})\b'),
    re.compile(r'\(\s*(?:NASDAQ|Nasdaq|NYSE|AMEX)\s*[:;-]?\s*([A-Z]{1,5})\s*\)'),
    re.compile(r'\(\s*["\u201c]([A-Z]{2,5})["\u201d]\s*\)\s*(?:\(\s*(?:the\s+)?["\u201c]Company)'),
]

TOXIC_PAT = re.compile(
    r'\b('
    r'registered\s+direct\s+offering|'
    r'public\s+offering\s+of|'
    r'underwritten\s+public\s+offering|'
    r'best\s+efforts\s+(?:public\s+)?offering|'
    r'private\s+placement\s+of|'
    r'pricing\s+of\s+(?:\$[0-9.,]+\s*(?:million|billion)?\s+)?(?:upsized\s+)?(?:public|registered\s+direct|private)\s+offering|'
    r'announces\s+pricing\s+of\s+\$[0-9.,]+|'
    r'closing\s+of\s+(?:\$[0-9.,]+\s*(?:million)?\s+)?(?:registered\s+direct|public|private)\s+(?:offering|placement)|'
    r'pre-funded\s+warrants|'
    r'zero-cash\s+exercise|'
    r'alternative\s+cashless\s+exercise|'
    r'inducement\s+warrants|warrant\s+inducement|'
    r'at-the-market\s+(?:equity\s+)?offering|'
    r'equity\s+line\s+of\s+credit|'
    r'convertible\s+(?:promissory\s+)?notes?\s+offering|'
    r'standby\s+equity\s+purchase\s+agreement'
    r')\b',
    re.I,
)

SPLIT_PAT = re.compile(
    r'\b(reverse\s+stock\s+split|share\s+consolidation|1-for-\d+\s+reverse|\d+-for-1\s+share\s+consolidation)\b',
    re.I,
)

CATALYST_PAT = re.compile(
    r'\b('
    r'fda\s+(?:approval|clearance|grants|fast\s+track|breakthrough|orphan\s+drug)|'
    r'phase\s+(?:2|3|ii|iii)\s+(?:positive|topline|results)|'
    r'awarded\s+\$[0-9.,]+|new\s+contract|definitive\s+agreement|'
    r'strategic\s+partnership|patent\s+(?:granted|issued|allowance)|'
    r'record\s+revenue|beats\s+estimates|share\s+repurchase|stock\s+buyback'
    r')\b',
    re.I,
)

STOPWORDS = {"NYSE", "AMEX", "USD", "CEO", "CFO", "FDA", "SEC", "IPO", "ETF", "AI", "USA", "LLC", "INC", "CORP", "LTD"}

_LOCK = threading.Lock()
_STARTED = False
_CACHE = {"toxic": {}, "catalysts": {}, "splits": {}, "seen_ids": [], "last_poll": 0, "stats": {}}


def _load_env():
    env = {}
    ef = ROOT / ".env"
    if ef.exists():
        for ln in ef.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _load_state():
    global _CACHE
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _CACHE.update(data)
        except Exception:
            pass


def _save_state():
    now = time.time()
    with _LOCK:
        _CACHE["toxic"] = {k: v for k, v in _CACHE.get("toxic", {}).items() if v.get("exp", 0) > now}
        _CACHE["catalysts"] = {k: v for k, v in _CACHE.get("catalysts", {}).items() if v.get("exp", 0) > now}
        _CACHE["splits"] = {k: v for k, v in _CACHE.get("splits", {}).items() if v.get("exp", 0) > now}
        _CACHE["seen_ids"] = _CACHE.get("seen_ids", [])[-600:]
        payload = json.dumps(_CACHE, ensure_ascii=False, indent=2)
        splits_payload = json.dumps(_CACHE["splits"], ensure_ascii=False, indent=2)
    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(STATE_FILE)
        SPLITS_FILE.write_text(splits_payload, encoding="utf-8")
    except Exception:
        pass


def extract_tickers(text):
    found = []
    for pat in TICKER_PATTERNS:
        for m in pat.finditer(text or ""):
            sym = m.group(1).upper().strip()
            if 1 <= len(sym) <= 5 and sym not in STOPWORDS and sym not in found:
                found.append(sym)
    return found


def _get_watched_or_open_syms():
    watched = set()
    dj = ROOT / "data.json"
    if dj.exists():
        try:
            raw = dj.read_text(encoding="utf-8")
            for m in re.findall(r'"(?:symbol|ticker)"\s*:\s*"([A-Z]{1,6})"', raw):
                watched.add(m.upper())
        except Exception:
            pass
    db = ROOT / "radar.db"
    if db.exists():
        try:
            con = sqlite3.connect(db)
            cur = con.cursor()
            for (tb,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                cols = {r[1] for r in cur.execute(f"PRAGMA table_info({tb})").fetchall()}
                scol = "symbol" if "symbol" in cols else ("ticker" if "ticker" in cols else None)
                if scol and "closed" in cols:
                    for (s,) in cur.execute(f"SELECT {scol} FROM {tb} WHERE closed=0").fetchall():
                        if s:
                            watched.add(str(s).upper().lstrip("$"))
            con.close()
        except Exception:
            pass
    return watched


def send_telegram_urgent(text):
    env = _load_env()
    t_tok = os.getenv("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or ""
    t_cid = os.getenv("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID") or ""
    if not t_tok or not t_cid:
        return False, "missing credentials"
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{t_tok}/sendMessage",
            json={"chat_id": t_cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=8,
        )
        return (r.status_code == 200), f"HTTP {r.status_code}"
    except Exception as e:
        return False, str(e)


def _notify_telegram_toxic(sym, source, title, link):
    if sym not in _get_watched_or_open_syms():
        return
    ksa_t = datetime.now(timezone(timedelta(hours=3))).strftime("%I:%M:%S %p")
    msg = (
        f"🚨🚨 <b>إنذار عاجل — طرح/تخفيف لحظي!</b>\n"
        f"الرمز: <b>${sym}</b> (نشط على الرادار)\n"
        f"المصدر: {source} | {ksa_t}\n"
        f"الخبر: {title[:220]}\n"
        f"الإجراء: <b>حظر شراء 72 ساعة — إذا كنت داخل السهم اخرج فوراً!</b>\n"
        f"{link}"
    )
    send_telegram_urgent(msg)


def _old_notify_unused(sym, source, title, link):
    env = _load_env()
    tok = os.getenv("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or env.get("TG_BOT_TOKEN") or ""
    cid = os.getenv("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID") or env.get("TG_CHAT_ID") or ""
    if not tok or not cid:
        return
    dj = ROOT / "data.json"
    if not dj.exists():
        return
    try:
        if f'"{sym}"' not in dj.read_text(encoding="utf-8"):
            return
    except Exception:
        return
    ksa_t = datetime.now(timezone(timedelta(hours=3))).strftime("%I:%M:%S %p")
    msg = (
        f"🚨 <b>درع الوكالات اللحظي — حظر تخفيف فوري!</b>\n"
        f"الرمز: <b>${sym}</b> (موجود في الرادار)\n"
        f"المصدر: {source} | {ksa_t}\n"
        f"الخبر: {title[:220]}\n"
        f"الإجراء: حظر شراء 72 ساعة — إذا كنت داخل السهم اخرج فوراً!\n"
        f"{link}"
    )
    try:
        requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=6,
        )
    except Exception:
        pass


def poll_once():
    _load_state()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockRadarWireShield/6.1)"}
    now = time.time()
    ksa_str = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S KSA")
    ok_feeds = 0
    new_items = 0

    for src_name, url in FEEDS:
        try:
            r = requests.get(url, headers=headers, timeout=6)
            if r.status_code != 200 or not r.content:
                continue
            ok_feeds += 1
            root_xml = ET.fromstring(r.content)
            for it in root_xml.findall(".//item")[:30]:
                title = (it.findtext("title") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", (it.findtext("description") or "")).strip()
                link = (it.findtext("link") or "").strip()
                guid = (it.findtext("guid") or link or title[:120]).strip()
                if not title or not guid:
                    continue
                with _LOCK:
                    if guid in _CACHE["seen_ids"]:
                        continue
                    _CACHE["seen_ids"].append(guid)
                new_items += 1
                blob = f"{title} {desc[:700]}"
                syms = extract_tickers(blob)
                if not syms:
                    for cat in it.findall("category"):
                        syms.extend(extract_tickers((cat.text or "").strip()))
                if not syms:
                    continue

                is_tox = TOXIC_PAT.search(blob)
                is_spl = SPLIT_PAT.search(blob)
                is_cat = CATALYST_PAT.search(blob)

                for sym in syms:
                    if is_tox:
                        reason = is_tox.group(0)
                        with _LOCK:
                            _CACHE["toxic"][sym] = {
                                "source": src_name,
                                "match": reason,
                                "title": title[:240],
                                "url": link,
                                "ts": ksa_str,
                                "exp": now + 72 * 3600,
                            }
                        logging.warning(f"[WIRE_SHIELD TOXIC] ${sym} blocked via {src_name}: {title[:140]}")
                        _notify_telegram_toxic(sym, src_name, title, link)
                    if is_spl:
                        with _LOCK:
                            _CACHE["splits"][sym] = {
                                "source": src_name,
                                "match": is_spl.group(0),
                                "title": title[:240],
                                "url": link,
                                "ts": ksa_str,
                                "exp": now + 7 * 86400,
                            }
                    if is_cat and not is_tox:
                        with _LOCK:
                            _CACHE["catalysts"][sym] = {
                                "source": src_name,
                                "match": is_cat.group(0),
                                "title": title[:240],
                                "url": link,
                                "ts": ksa_str,
                                "exp": now + 24 * 3600,
                            }
        except Exception:
            continue

    with _LOCK:
        _CACHE["last_poll"] = now
        _CACHE["stats"] = {
            "last_poll_ksa": ksa_str,
            "ok_feeds": ok_feeds,
            "total_feeds": len(FEEDS),
            "new_items": new_items,
            "active_toxic": len(_CACHE.get("toxic", {})),
            "active_catalysts": len(_CACHE.get("catalysts", {})),
            "active_splits": len(_CACHE.get("splits", {})),
        }
    _save_state()
    return _CACHE["stats"]


def _daemon_loop(interval_sec=30):
    while True:
        try:
            poll_once()
        except Exception:
            pass
        time.sleep(interval_sec)


def start_background_daemon(interval_sec=30):
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
    _load_state()
    t = threading.Thread(target=_daemon_loop, args=(interval_sec,), daemon=True, name="WireShieldDaemon")
    t.start()


def check_ticker_wire(sym):
    if not sym:
        return False, None, None, None
    s = str(sym).upper().lstrip("$").strip()
    now = time.time()
    if now - _CACHE.get("last_poll", 0) > 25 and STATE_FILE.exists():
        _load_state()
    tox = _CACHE.get("toxic", {}).get(s)
    if tox and tox.get("exp", 0) <= now:
        tox = None
    cat = _CACHE.get("catalysts", {}).get(s)
    if cat and cat.get("exp", 0) <= now:
        cat = None
    spl = _CACHE.get("splits", {}).get(s)
    if spl and spl.get("exp", 0) <= now:
        spl = None
    return bool(tox), tox, cat, spl


def check_wire_shield(sym):
    """الصيغة التي يستدعيها finviz_explosion_v66 و vcp_pivot"""
    toxic, info, _, _ = check_ticker_wire(sym)
    return {"toxic": toxic, "info": info}


def _self_test():
    reto_hl = "ReTo Eco-Solutions, Inc. (NASDAQ: RETO) Announces Pricing of $6.0 Million Registered Direct Offering and Concurrent Private Placement of Zero-Cash Exercise Warrants"
    assert "RETO" in extract_tickers(reto_hl) and TOXIC_PAT.search(reto_hl)
    split_hl = "ReTo Eco-Solutions Announces 1-for-50 Share Consolidation (Nasdaq: RETO)"
    assert "RETO" in extract_tickers(split_hl) and SPLIT_PAT.search(split_hl)
    fda_hl = "Acme Bio (NASDAQ: ACME) Receives FDA Approval for Lead Oncology Drug"
    assert "ACME" in extract_tickers(fda_hl) and CATALYST_PAT.search(fda_hl) and not TOXIC_PAT.search(fda_hl)
    assert check_wire_shield("ZZZZ")["toxic"] is False
    print("[WIRE_SHIELD SELF-TEST] RETO dilution, split & FDA catalyst regex passed!")
    st = poll_once()
    print("[WIRE_SHIELD LIVE POLL]", json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    _self_test()
