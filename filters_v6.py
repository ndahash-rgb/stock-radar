import execution_intel_v64 as _ei_v64
import reddit_momentum_v63 as _rm_v63
import vcp_pivot as _vcp_v62
# Stock Radar Filters v6 — طبقة فلاتر إضافية فوق scanner.py (لا تعدّل scanner.py ولا تفتح صفقات)
"""
البنود الخمسة:
  1. السبريد + طروحات/تقسيمات SEC EDGAR المخفية + البعد عن VWAP والقمة الممتدة   (فكرة momentum-trader)
  2. فرز أولي سريع 5د/15د: change|15 >= 2% مع RVOL                               (فكرة tvscreener)
  3. حالة السوق: QQQ/IWM مقابل SMA20 ترفع درجة القبول وتقلل عدد الصفقات           (فكرة momentum_trader)
  4. دمج الفلوت والشورت + إزالة تكرار الأخبار                                     (فكرة small-caps-scanner)
  5. explain_rejection(ticker): أي شرط رفض السهم بالضبط

التشغيل:
  python filters_v6.py TICKER [momentum|spark|pivot]
  python filters_v6.py --awake
  python filters_v6.py --self-test

مربوط بـ scanner.py عبر _filters_v6() في: get_candidate_list و fetch_candidates و run_scan_cycle.
"""
import json
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

import scanner as sc

# ---------------------------------------------------------------- الإعدادات
MAX_SPREAD_PCT = 2.5                 # (ask - bid) / ask
SPREAD_EST_BARS, SPREAD_EST_MIN_BARS = 30, 10
QUOTE_MAX_AGE_SEC = 120

OFFERING_LOOKBACK_DAYS = 30          # طرح أو تسجيل حديث = رفض
SPLIT_NOTICE_DAYS = 30               # إشعار تقسيم عكسي حديث = رفض
SPLIT_REG_DAYS = 180                 # تقسيم عكسي + تسجيل أسهم في نفس النافذة = تحذير فقط
REGISTRATION_FORMS = {"S-1", "S-1/A", "S-3", "S-3/A", "F-1", "F-1/A", "F-3", "F-3/A"}
OFFERING_FORMS = set(sc.SEC_TOXIC_FORMS) | REGISTRATION_FORMS | {"424B1", "424B2", "424B7"}
SPLIT_8K_ITEMS = ("5.03", "3.03")    # تعديل عقد التأسيس / تغيير حقوق المساهمين
MAX_6K_READ = 8                      # الشركات الأجنبية لا تذكر رقم البند، فنقرأ نص آخر إفصاحاتها
MAX_FILING_BYTES = 2_000_000
SEC_TTL_SEC = 900
SEC_HEADERS = {"User-Agent": "StockRadar/6.0 (nasser@stockradar.local)", "Accept": "application/json"}
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_TICKERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sec_company_tickers.json")
SEC_TICKERS_TTL_SEC = 86400
SEC_UNVERIFIED = "SEC_UNVERIFIED"    # تعذّر فحص SEC: السهم يمر مع هذا الوسم ولا يُرفض
SPLIT_REG_WARNING = "SPLIT_REG_180D" # تقسيم عكسي مع تسجيل أسهم خلال 180 يوماً: السهم يمر مع هذا الوسم

MIN_VWAP_DIST_PCT = 0.0              # قرار المجلس: لا دخول تحت VWAP
MAX_VWAP_DIST_PCT = 5.5              # قرار المجلس: لا مطاردة فوق +5.5%
MAX_EMA9_EXT_PCT = 6.0               # السعر أعلى من EMA9 (5د) بأكثر من هذا = فوق قمة ممتدة
TAIL_WICK_FRAC, TAIL_RANGE_MULT, TAIL_VOL_MULT, TAIL_PRIOR_BARS = 0.5, 2.0, 2.0, 20

AWAKE_MIN_CHG_15M = 2.0
AWAKE_MIN_RVOL = 2.0

REGIME_PROXIES = ("QQQ", "IWM")
REGIME_SCORE_ADD = {"up": 0.0, "caution": 3.0, "down": 6.0, "unknown": 0.0}
REGIME_SLOTS_MULT = {"up": 1.0, "caution": 0.75, "down": 0.5, "unknown": 1.0}

FLOAT_MISMATCH_RATIO = 1.5           # اختلاف مصدري الفلوت بأكثر من هذا يظهر كتنبيه
NEWS_SIMILARITY = 0.7
INFO_TTL_SEC = 86400

PASS, FAIL, UNKNOWN, INFO, WARN = "pass", "fail", "unknown", "info", "warn"
_ICON = {PASS: "✅", FAIL: "❌", UNKNOWN: "⚠️", INFO: "ℹ️", WARN: "⚠️"}

_INFO_CACHE = {}
_SEC_CACHE = {}
_DOC_CACHE = {}
_REGIME_CACHE = {}
_CIK_CACHE = {}
_CIK_LOCK = threading.Lock()


def _check(code, label, status, detail):
    return {"code": code, "label": label, "status": status, "detail": detail}


def _num(val):
    n = sc.parse_num(val)
    return None if n is None or n != n else float(n)


# ---------------------------------------------------------------- بيانات مشتركة
def _yf_info(sym, max_age=INFO_TTL_SEC):
    hit = _INFO_CACHE.get(sym)
    if hit and time.time() - hit[0] <= max_age:
        return hit[1]
    try:
        info = yf.Ticker(sym).info or {}
    except Exception as e:
        print(f"[V6] yfinance info ({sym}): {sc.redact_secrets(e)}")
        return {}
    _INFO_CACHE[sym] = (time.time(), info)
    return info


def _last_day_bars(sym, live=False):
    """
    شموع 5د لآخر يوم تداول متاح (تشمل البري-ماركت، فالـ VWAP يبدأ من 4:00 صباحاً NY).
    live=True يطلب نفس نافذة enrich_with_intraday_vwap، فيقرأ من كاش الدورة بلا تنزيل جديد.
    """
    now = datetime.now(sc.NY_TZ)
    days, period = (3, "2d") if live else (5, "5d")
    bars = sc.fetch_merged_intraday_5m(sym, (now - timedelta(days=days)).strftime("%Y-%m-%d"),
                                       now.strftime("%Y-%m-%d"), yf_period=period)
    if not bars:
        return []
    last = bars[-1]["dt_ny"].date()
    return [b for b in bars if b["dt_ny"].date() == last]


# ---------------------------------------------------------------- 1أ. السبريد
def calc_spread_pct(bid, ask):
    bid, ask = _num(bid), _num(ask)
    if not bid or not ask or bid <= 0 or ask < bid:
        return None
    return (ask - bid) / ask * 100.0


def estimate_spread_pct(bars):
    """تقدير السبريد من الشموع (Abdi-Ranaldo 2017) عندما لا يوجد bid/ask حي"""
    use = [b for b in bars if b["high"] > 0 and b["low"] > 0 and b["high"] > b["low"]][-(SPREAD_EST_BARS + 1):]
    if len(use) < SPREAD_EST_MIN_BARS:
        return None
    close = [math.log(b["close"]) for b in use]
    mid = [(math.log(b["high"]) + math.log(b["low"])) / 2 for b in use]
    prods = [(close[i] - mid[i]) * (close[i] - mid[i + 1]) for i in range(len(use) - 1)]
    return math.sqrt(max(4 * sum(prods) / len(prods), 0.0)) * 100.0


def _live_quote(sym, scode, price):
    """(bid, ask, المصدر) أو None. خارج الجلسات تكون العروض قديمة فلا تُستخدم."""
    if scode == "closed":
        return None
    snap = sc.polygon_get(f"/v2/snapshot/locale/us/markets/stocks/tickers/{sym}", timeout=6).get("ticker") or {}
    q = snap.get("lastQuote") or {}
    age = time.time() - float(q.get("t") or 0) / 1e9
    if calc_spread_pct(q.get("p"), q.get("P")) is not None and age <= QUOTE_MAX_AGE_SEC:
        return float(q["p"]), float(q["P"]), "Polygon"
    if scode == "regular":
        info = _yf_info(sym, max_age=60)
        bid, ask = _num(info.get("bid")), _num(info.get("ask"))
        if calc_spread_pct(bid, ask) is not None and (not price or bid * 0.9 <= price <= ask * 1.1):
            return bid, ask, "Yahoo"
    return None


def check_spread(sym, scode, price, bars):
    label = f"السبريد <= {MAX_SPREAD_PCT}%"
    q = _live_quote(sym, scode, price)
    if q:
        sp = calc_spread_pct(q[0], q[1])
        detail = f"{sp:.2f}% (bid {q[0]:g} / ask {q[1]:g}، {q[2]})"
    else:
        sp = estimate_spread_pct(bars)
        if sp is None:
            return _check("spread", label, UNKNOWN, "لا يوجد bid/ask حي ولا شموع كافية للتقدير")
        detail = f"{sp:.2f}% (تقدير من شموع 5د، لا يوجد bid/ask حي)"
    return _check("spread", label, PASS if sp <= MAX_SPREAD_PCT else FAIL, detail)


# ---------------------------------------------------------------- 1ب. SEC EDGAR
_SPLIT_RE = re.compile(
    r"reverse\s+(?:stock\s+|share\s+)?split|share\s+consolidation|"
    r"consolidation\s+of\s+(?:its\s+|the\s+company.s\s+)?(?:issued\s+and\s+outstanding\s+)?(?:ordinary\s+|common\s+)?shares",
    re.IGNORECASE)


_NUM = r"(?:two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|twenty-five|thirty|forty|fifty|sixty|eighty|one\s+hundred|\d{1,4})"
_RATIO_RE = re.compile(
    rf"\b(?:1|one)\s*(?:\(1\)\s*)?[-–]?\s*(?:for|to|:)\s*[-–]?\s*{_NUM}\b|"
    rf"\b{_NUM}\s*(?:\(\d+\)\s*)?[-–]?\s*(?:for|to|:)\s*[-–]?\s*(?:1|one)\b|"
    rf"\bevery\s+{_NUM}\s*(?:\(\d+\)\s*)?(?:issued|outstanding|ordinary|common|class|shares|pre)", re.IGNORECASE)
_NUM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
              "twelve": 12, "fifteen": 15, "twenty": 20, "twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50,
              "sixty": 60, "eighty": 80, "hundred": 100}
_DATE_RE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
                      r"\s+(\d{1,2})\s*,\s*(20\d\d)\b")


def _ratio_value(txt):
    """1-for-25 أو twenty-five (25) -> 25"""
    nums = [int(x) for x in re.findall(r"\d+", txt)] + [_NUM_WORDS[w] for w in re.findall(r"[a-z]+(?:-five)?", txt.lower())
                                                       if w in _NUM_WORDS]
    return max(nums, default=0)


def split_notice_date(text, filed, recorded=()):
    """
    تاريخ تقسيم عكسي معلن في النص، أو None. مجرد ذكر العبارة لا يكفي (عقود التحويل واللوائح تذكرها دائماً):
    نشترط نسبة صريحة بجانبها. وإذا كان بجانبها تاريخ قديم فهو تقسيم سابق تذكره القوائم المالية، فنعيد تاريخه هو.
    recorded = [(تاريخ، نسبة)] تقسيمات منفذة: إذا طابقت النسبة أحدها فالنص يتكلم عنه وليس عن تقسيم جديد.
    """
    found = []
    for m in _SPLIT_RE.finditer(text):
        near = text[max(0, m.start() - 200):m.end() + 250]
        ratios = {_ratio_value(x.group()) for x in _RATIO_RE.finditer(near)}
        if not ratios:
            continue
        done = [d for d, n in recorded if d <= filed and round(n) in ratios]
        if done:
            found.append(max(done))
            continue
        dates = []
        for mon, day, year in _DATE_RE.findall(near):
            try:
                dates.append(datetime.strptime(f"{mon} {day} {year}", "%B %d %Y").date())
            except ValueError:
                continue
        found.append(min(max(dates), filed) if dates else filed)
    return max(found) if found else None


def _filing_text(cik10, accession):
    """نص الإفصاح كاملاً مع مرفقاته، أو None إذا فشل التحميل"""
    if accession in _DOC_CACHE:
        return _DOC_CACHE[accession]
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik10)}/{accession.replace('-', '')}/{accession}.txt"
    try:
        sc._sec_throttle_wait()
        r = sc.http_request("GET", url, headers=SEC_HEADERS, timeout=12, stream=True)
        try:
            if r.status_code != 200:
                return None
            raw = b""
            for chunk in r.iter_content(65536):
                raw += chunk
                if len(raw) >= MAX_FILING_BYTES:
                    break
        finally:
            r.close()
    except Exception:
        return None
    text = re.sub(r"<[^>]+>|&#?\w+;", " ", raw.decode("utf-8", errors="ignore"))
    _DOC_CACHE[accession] = re.sub(r"\s+", " ", text)
    return _DOC_CACHE[accession]


def _parse_tickers(payload):
    rows = payload.values() if isinstance(payload, dict) else payload
    out = {str(x["ticker"]).strip().upper(): str(x["cik_str"]).zfill(10) for x in rows
           if isinstance(x, dict) and x.get("ticker") and x.get("cik_str")}
    if len(out) < 100:
        raise ValueError("SEC ticker file looks incomplete")
    return out


def load_cik_map(path=SEC_TICKERS_FILE):
    """دليل الرموز من كاش محلي لمدة 24 ساعة. إذا فشل التجديد يُستخدم الكاش القديم."""
    def from_disk():
        with open(path, encoding="utf-8") as f:
            return _parse_tickers(json.load(f))

    with _CIK_LOCK:
        if _CIK_CACHE and time.time() < _CIK_CACHE["until"]:
            return _CIK_CACHE["map"]
        mapping, until = {}, time.time() + sc.SEC_FILING_ERR_RETRY_SEC
        try:
            age = time.time() - os.path.getmtime(path)
            if age < SEC_TICKERS_TTL_SEC:
                mapping, until = from_disk(), time.time() + SEC_TICKERS_TTL_SEC - age
        except (OSError, ValueError):
            pass
        if not mapping:
            try:
                sc._sec_throttle_wait()
                r = sc.http_request("GET", SEC_TICKERS_URL, headers=SEC_HEADERS, timeout=10)
                r.raise_for_status()
                payload = r.json()
                mapping, until = _parse_tickers(payload), time.time() + SEC_TICKERS_TTL_SEC
                sc.atomic_write_json(path, payload, make_backup=False)
            except Exception as e:
                print(f"[V6 SEC] ticker file: {sc.redact_secrets(e)[:120]}")
                if not mapping:
                    try:
                        mapping = from_disk()
                    except (OSError, ValueError):
                        mapping = {}
        _CIK_CACHE.update(map=mapping, until=until)
        return mapping


def _recent_filings(cik10):
    sc._sec_throttle_wait()
    r = sc.http_request("GET", f"https://data.sec.gov/submissions/CIK{cik10}.json", headers=SEC_HEADERS, timeout=8)
    r.raise_for_status()
    rec = ((r.json() or {}).get("filings") or {}).get("recent") or {}
    rows = []
    for form, acc_dt, items, acc in zip(rec.get("form") or [], rec.get("acceptanceDateTime") or [],
                                        rec.get("items") or [], rec.get("accessionNumber") or []):
        dt = datetime.fromisoformat(str(acc_dt).replace("Z", "+00:00").replace(".000", ""))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        rows.append({"form": str(form).upper(), "at": dt, "items": str(items or ""), "accession": acc})
    return sorted(rows, key=lambda x: x["at"], reverse=True)


def _recorded_reverse_splits(sym, now):
    """التقسيمات العكسية المنفذة لدى Polygon أو Yahoo حتى now: [(التاريخ، النسبة)]"""
    rows = sc.polygon_get("/v3/reference/splits", {"ticker": sym, "limit": 10}, timeout=6).get("results") or []
    found = []
    for x in rows:
        a, b = _num(x.get("split_from")), _num(x.get("split_to"))
        if a and b and a > b:
            found.append((datetime.strptime(x["execution_date"], "%Y-%m-%d").date(), a / b))
    if not found:
        try:
            found = [(ts.date(), 1 / float(v)) for ts, v in yf.Ticker(sym).splits.items() if 0 < float(v) < 1]
        except Exception:
            found = []
    return sorted(x for x in found if x[0] <= now.date())


def judge_filings(filings, now, read_text, recorded=()):
    """(status, detail) من قائمة الإفصاحات. read_text(accession) يعيد النص أو None عند الفشل."""
    def within(f, days):
        return now - timedelta(days=days) <= f["at"] <= now

    off = next((f for f in filings if f["form"] in OFFERING_FORMS and within(f, OFFERING_LOOKBACK_DAYS)), None)
    if off:
        return FAIL, f"طرح/تسجيل أسهم: {off['form']} بتاريخ {off['at']:%Y-%m-%d}"

    cands = [f for f in filings if f["form"].startswith("8-K") and within(f, SPLIT_REG_DAYS)
             and any(i in f["items"] for i in SPLIT_8K_ITEMS)]
    six_k = [f for f in filings if f["form"].startswith("6-K") and within(f, SPLIT_NOTICE_DAYS)]
    unread, split_at, split_src, combo = [], None, "", ""
    for f in sorted(cands + six_k[:MAX_6K_READ], key=lambda x: x["at"], reverse=True):
        text = read_text(f["accession"])
        if text is None:
            unread.append(f)
        else:
            d = split_notice_date(text, f["at"].date(), recorded)
            if d and (split_at is None or d > split_at):
                split_at, split_src = d, f"حسب {f['form']} بتاريخ {f['at']:%Y-%m-%d}"
    if recorded and (split_at is None or recorded[-1][0] >= split_at):
        split_at, split_src = recorded[-1][0], f"1 مقابل {recorded[-1][1]:g} بتاريخ {recorded[-1][0]}"
    if split_at:
        if (now.date() - split_at).days <= SPLIT_NOTICE_DAYS:
            return FAIL, f"تقسيم عكسي حديث: {split_src}"
        reg = None if (now.date() - split_at).days > SPLIT_REG_DAYS else next((f for f in filings if f["form"] in REGISTRATION_FORMS and within(f, SPLIT_REG_DAYS)), None)
        if reg:
            combo = f"تقسيم عكسي ({split_src}) مع تسجيل أسهم {reg['form']} بتاريخ {reg['at']:%Y-%m-%d}"
    if unread:
        return UNKNOWN, f"تعذّرت قراءة {unread[0]['form']} بتاريخ {unread[0]['at']:%Y-%m-%d}" + (f"، و{combo}" if combo else "")
    if combo:
        return WARN, combo
    note = f"، تقسيم عكسي أقدم بلا تسجيل أسهم ({split_src})" if split_at else ""
    if len(six_k) > MAX_6K_READ:
        note += f"، قُرئ آخر {MAX_6K_READ} من {len(six_k)} إفصاح 6-K"
    return PASS, f"لا طرح خلال {OFFERING_LOOKBACK_DAYS} يوم ولا تقسيم عكسي مخفي{note}"


def check_sec(sym, is_ipo_today=False):
    label = "SEC: لا طروحات ولا تقسيم عكسي مخفي"
    if is_ipo_today:
        return _check("sec", label, INFO, "طرح اليوم، نشرة الاكتتاب طبيعية")
    hit = _SEC_CACHE.get(sym)
    if hit and time.time() < hit[0]:
        return dict(hit[1])
    status, detail = UNKNOWN, ""
    try:
        cik_map = load_cik_map()
        cik10 = cik_map.get(sym)
        if not cik_map:
            detail = "تعذّر تحميل دليل SEC"
        elif not cik10:
            detail = "الرمز غير موجود في دليل SEC"
        else:
            now = datetime.now(timezone.utc)
            status, detail = judge_filings(_recent_filings(cik10), now, lambda a: _filing_text(cik10, a),
                                           _recorded_reverse_splits(sym, now))
    except Exception as e:
        status, detail = UNKNOWN, f"تعذّر فحص SEC: {sc.redact_secrets(e)[:90]}"
    if status == FAIL:
        sc.invalidate_dilution_caches(sym)
    out = _check("sec", label, status, detail)
    ttl = SEC_TTL_SEC if status != UNKNOWN else sc.SEC_FILING_ERR_RETRY_SEC
    _SEC_CACHE[sym] = (time.time() + ttl, out)
    return dict(out)


# ---------------------------------------------------------------- 1ج. VWAP والقمة الممتدة
def session_vwap(bars):
    vol = sum(b["volume"] for b in bars)
    if vol <= 0:
        return None
    return sum((b.get("vw") or (b["high"] + b["low"] + b["close"]) / 3) * b["volume"] for b in bars) / vol


def _extract_ohlc_v61(bars):
    if bars is None:
        return []
    recs = bars.to_dict("records") if hasattr(bars, "to_dict") else (bars if isinstance(bars, (list, tuple)) else [])
    out = []
    for b in recs:
        if isinstance(b, dict):
            o = _num(b.get("open") if "open" in b else b.get("Open", b.get("o")))
            h = _num(b.get("high") if "high" in b else b.get("High", b.get("h")))
            l = _num(b.get("low") if "low" in b else b.get("Low", b.get("l")))
            c = _num(b.get("close") if "close" in b else b.get("Close", b.get("c")))
            if c and h and l:
                out.append((o or c, h, l, c))
    return out


def _ema_series_v61(vals, span):
    k = 2.0 / (span + 1.0)
    ema = vals[0]
    out = [ema]
    for v in vals[1:]:
        ema = v * k + ema * (1.0 - k)
        out.append(ema)
    return out


def check_front_side_and_trigger(price, bars, card):
    label = "الواجهة الأمامية وزناد 5د (EMA20 + MACD + اختراق)"
    ohlc = _extract_ohlc_v61(bars)
    if not price or len(ohlc) < 20:
        return _check("front_side", label, UNKNOWN, "شموع 5د أقل من 20 لحساب EMA20/MACD")
    closes = [x[3] for x in ohlc[:-1]] + [float(price)]
    ema20 = _ema_series_v61(closes, 20)[-1]
    if float(price) < ema20 * 0.998:
        return _check("front_side", label, FAIL, f"جانب خلفي: السعر {price:g} تحت EMA20 ({ema20:.4g})")
    if len(closes) >= 26:
        ema12 = _ema_series_v61(closes, 12)
        ema26 = _ema_series_v61(closes, 26)
        macd_line = [a - b for a, b in zip(ema12, ema26)]
        sig_line = _ema_series_v61(macd_line, 9)
        if macd_line[-1] < sig_line[-1]:
            return _check("front_side", label, FAIL, f"زخم سلبي: MACD ({macd_line[-1]:.4f}) < Signal ({sig_line[-1]:.4f})")
    _, last_h, last_l, _ = ohlc[-1]
    cur_h = max(last_h, float(price))
    cur_l = min(last_l, float(price))
    rng = cur_h - cur_l
    if rng > cur_l * 0.015:
        pos = (float(price) - cur_l) / rng
        upper_wick = (cur_h - float(price)) / rng
        if pos < 0.50 or upper_wick > 0.55:
            return _check("front_side", label, FAIL, f"ضعف إغلاق الشمعة أو ذيل قمة بيعي ({pos*100:.0f}%)")
    recent = ohlc[-5:-1]
    pullback_highs = [h for (o, h, l, c) in recent if c <= o]
    ref_high = min(pullback_highs[-2:]) if pullback_highs else ohlc[-2][1]
    if float(price) < ref_high * 0.998:
        return _check("front_side", label, FAIL, f"لم يتفعل زناد الاختراق فوق ({ref_high:.4g})")
    return _check("front_side", label, PASS, f"واجهة أمامية فوق EMA20 ({ema20:.4g}) وزناد مفعل")


import wire_shield as _ws_v61

def check_wire_shield(price, bars, card):
    label = "درع الوكالات اللحظي (GlobeNewswire / PR Newswire)"
    sym = ""
    if isinstance(card, dict):
        sym = card.get("symbol") or card.get("ticker") or ""
    is_tox, tox, cat, spl = _ws_v61.check_ticker_wire(sym)
    if is_tox and tox:
        if isinstance(card, dict):
            card["wire_toxic"] = tox.get("title", "")
            card["reject_reason_code"] = "sec_toxic_filing"
        return _check("wire_shield", label, FAIL, f"حظر طرح/تخفيف فوري ({tox.get('source')}): {tox.get('match')}")
    if isinstance(card, dict):
        if cat:
            card["wire_catalyst"] = f"{cat.get('source')}: {cat.get('title', '')[:120]}"
        if spl:
            card["wire_reverse_split_watch"] = f"{spl.get('match')} ({spl.get('ts')})"
    note = f"محفز حي: {cat.get('match')}" if cat else "سليم من أخبار الطروحات اللحظية"
    return _check("wire_shield", label, PASS, note)


def check_reddit_momentum(price, bars, card):
    label = "درع زخم ريديت (HVD + خط 50% + حارس 2% + وقف $0.30)"
    sym = ""
    if isinstance(card, dict):
        sym = card.get("symbol") or card.get("ticker") or ""
    res = _rm_v63.evaluate_reddit_momentum_guards(sym, price, bars, card, check_hvd_online=False)
    if not res.get("ok"):
        if isinstance(card, dict):
            card["reject_reason_code"] = res.get("code", "reddit_guard_reject")
        return _check("reddit_momentum", label, FAIL, res.get("reason", "مرفوض بفلتر الزخم"))
    if isinstance(card, dict):
        card["is_hvd"] = bool(res.get("is_hvd"))
        card["hvd_ratio"] = res.get("hvd_ratio", 0.0)
        card["retrace_pct"] = res.get("retrace_pct", 0.0)
        card["capped_stop_price"] = res.get("capped_stop_price")
    return _check("reddit_momentum", label, PASS, res.get("reason", "زخم سليم"))


def check_execution_intel(price, bars, card):
    label = "ذكاء التنفيذ (وقوف LULD + جدار المتعلقين + سيولة 5د + 15m ORB)"
    sym = ""
    vw = 0.0
    if isinstance(card, dict):
        sym = card.get("symbol") or card.get("ticker") or ""
        vw = float(card.get("vwap") or 0.0)
    sess = card.get("session") if isinstance(card, dict) else None
    sess_bars = sc._filter_bars_for_session(bars, sess) or bars   # ORB يحتاج أول 3 شموع من الجلسة لا من البري-ماركت
    res = _ei_v64.evaluate_execution_intel(sym, price, vw, sess_bars, card, check_bagholder_online=False)
    if not res.get("ok"):
        if isinstance(card, dict):
            card["reject_reason_code"] = res.get("code", "execution_intel_reject")
            if res.get("bagholder_wall"):
                card["bagholder_wall_price"] = res["bagholder_wall"].get("wall_price")
        return _check("execution_intel", label, FAIL, res.get("reason", "مرفوض بفلتر ذكاء التنفيذ"))
    if isinstance(card, dict):
        card["realistic_entry"] = res.get("realistic_entry")
        card["net_rr_after_slippage"] = res.get("net_rr_after_slippage")
        card["is_orb_15m"] = bool(res.get("is_orb_15m"))
        card["orb_high"] = res.get("orb_high")
    return _check("execution_intel", label, PASS, res.get("reason", "تنفيذ سليم"))


def check_vwap(price, bars, card):
    label = f"البعد عن VWAP بين {MIN_VWAP_DIST_PCT:g}% و +{MAX_VWAP_DIST_PCT:g}%"
    vwap = session_vwap(bars) or _num(card.get("vwap"))
    if not vwap or not price:
        return _check("vwap", label, UNKNOWN, "لا يوجد حجم كافٍ لحساب VWAP")
    dist = (price / vwap - 1) * 100
    if isinstance(card, dict):
        card["vwap_dist_pct"] = round(dist, 2)
    ok = MIN_VWAP_DIST_PCT <= dist <= MAX_VWAP_DIST_PCT
    return _check("vwap", label, PASS if ok else FAIL, f"{dist:+.1f}% (السعر {price:g}، VWAP {vwap:.4g})")


def topping_tail_at(bars):
    """وقت ذيل القمة الثقيل عند قمة اليوم، أو None. يُلغى إذا كُسر بعده قاع ما قبل القمة (نُفّضت الوقوف)."""
    if len(bars) < 4:
        return None
    t = max(range(len(bars)), key=lambda i: bars[i]["high"])
    bar, prior = bars[t], bars[max(0, t - TAIL_PRIOR_BARS):t]
    rng, wick = bar["high"] - bar["low"], bar["high"] - bar["close"]
    if len(prior) < 3 or rng <= 0 or wick / rng < TAIL_WICK_FRAC:
        return None
    avg_rng = sum(b["high"] - b["low"] for b in prior) / len(prior)
    avg_vol = sum(b["volume"] for b in prior) / len(prior)
    if wick < TAIL_RANGE_MULT * avg_rng or bar["volume"] < TAIL_VOL_MULT * avg_vol or bar["volume"] <= 0:
        return None
    support = min(b["low"] for b in prior[-3:])
    if any(b["low"] < support for b in bars[t + 1:]):
        return None
    return bar["dt_ny"]


def check_extended_top(price, bars):
    label = f"ليس فوق قمة ممتدة (EMA9 +{MAX_EMA9_EXT_PCT:g}% / ذيل قمة)"
    if not price or len(bars) < 9:
        return _check("top", label, UNKNOWN, f"شموع 5د غير كافية ({len(bars)})")
    closes = [b["close"] for b in bars[:-1]] + [price]
    ema9 = float(pd.Series(closes).ewm(span=9, adjust=False).mean().iloc[-1])
    ext = (price / ema9 - 1) * 100
    if ext > MAX_EMA9_EXT_PCT:
        return _check("top", label, FAIL, f"السعر أعلى من EMA9 بـ {ext:.1f}%")
    tail = topping_tail_at(bars)
    if tail:
        return _check("top", label, FAIL, f"ذيل قمة ثقيل على شمعة {tail:%H:%M} NY")
    return _check("top", label, PASS, f"{ext:+.1f}% عن EMA9 ولا يوجد ذيل قمة")


# ---------------------------------------------------------------- 2. الفرز الأولي السريع
def is_awake(chg_15m, rvol):
    return chg_15m is not None and rvol is not None and chg_15m >= AWAKE_MIN_CHG_15M and rvol >= AWAKE_MIN_RVOL


def fetch_awakening_movers(session, limit=80):
    """
    أسهم صعدت >= 2% في آخر 15د مع RVOL >= 2 ولم تنقلب شمعة الـ 5د للأحمر. نفس شكل عناصر fetch_tradingview_live_movers.
    للسوق الرسمي فقط: في الجلسات الممتدة تعتمد على مسارات premarket/postmarket الموجودة في scanner.py.
    """
    if session.get("code") != "regular":
        return []
    cols = ["name", "description", "exchange", "close", "change", "volume", "market_cap_basic",
            "float_shares_outstanding", "change|5", "change|15", "relative_volume_10d_calc",
            "relative_volume_10d_calc|15", "VWAP", "sector", "update_mode"]
    payload = {
        "filter": [
            {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
            {"left": "market_cap_basic", "operation": "in_range", "right": [500000, sc.MAX_MARKET_CAP_SMALL]},
            {"left": "close", "operation": "in_range", "right": [sc.MIN_PRICE_SPARK, sc.MAX_PRICE_MOMENTUM]},
            {"left": "change|15", "operation": "egreater", "right": AWAKE_MIN_CHG_15M},
            {"left": "change|5", "operation": "egreater", "right": 0},
        ],
        "options": {"lang": "en"}, "markets": ["america"],
        "symbols": {"query": {"types": ["stock", "dr"]}, "tickers": []},
        "columns": cols, "sort": {"sortBy": "relative_volume_10d_calc|15", "sortOrder": "desc"},
        "range": [0, limit],
    }
    headers = {**sc.BROWSER_HEADERS, "Content-Type": "application/json", "Origin": "https://www.tradingview.com"}
    try:
        r = sc._tv_post(payload, headers=headers, timeout=8)
        rows = (r.json() or {}).get("data") or [] if r.status_code == 200 else []
        if r.status_code != 200:
            print(f"[V6 AWAKE] HTTP {r.status_code}")
    except Exception as e:
        print(f"[V6 AWAKE] {sc.redact_secrets(e)}")
        return []
    return parse_awakening_rows(rows, cols)


def parse_awakening_rows(rows, cols):
    out = []
    for row in rows:
        d = dict(zip(cols, row.get("d") or []))
        sym = str(d.get("name") or "").strip().upper()
        price, chg15 = _num(d.get("close")), _num(d.get("change|15"))
        rvol_day, rvol_15 = _num(d.get("relative_volume_10d_calc")), _num(d.get("relative_volume_10d_calc|15"))
        # في أول الجلسة يكون RVOL اليومي منخفضاً دائماً، فيكفي أن ينتبه أحدهما
        rvol = max(rvol_day or 0.0, rvol_15 or 0.0)
        if not sc.is_clean_common_ticker(sym) or not price or not is_awake(chg15, rvol):
            continue
        if not any(x in str(d.get("exchange") or "").upper() for x in ("NASDAQ", "NYSE", "AMEX")):
            continue
        flt = _num(d.get("float_shares_outstanding"))
        if flt:
            sc.cache_real_float(sym, flt, is_confirmed_free_float=True)
        sector = str(d.get("sector") or "غير محدد")
        out.append({
            "symbol": sym, "companyName": str(d.get("description") or sym),
            "exchangeShortName": sc.normalize_exchange(d.get("exchange"), symbol=sym),
            "industry": sector, "sector": sector, "marketCap": _num(d.get("market_cap_basic")), "float_num": flt,
            "live_price": sc.round_px(price), "live_pct": round(_num(d.get("change")) or 0.0, 2),
            "live_vol": _num(d.get("volume")) or 0.0, "rvol_fv": rvol_day, "vwap_hint": _num(d.get("VWAP")),
            "tv_15m_burst": True, "chg_15m": round(chg15, 2), "chg_5m": _num(d.get("change|5")),
            "rvol_15m": rvol_15, "rt_confirmed": "delayed" not in str(d.get("update_mode") or "").lower(),
        })
    return out


def check_awake(sym, scode, bars):
    """للشرح فقط: السهم قد يدخل من مصدر آخر في scanner.py، فلا يُسقطه هذا الشرط وحده"""
    label = f"فرز أولي: change|15 >= {AWAKE_MIN_CHG_15M:g}% و RVOL >= {AWAKE_MIN_RVOL:g}"
    if len(bars) < 4:
        return _check("awake", label, INFO, "شموع 5د غير كافية")
    chg = (bars[-1]["close"] / bars[-4]["close"] - 1) * 100
    daily = sc.extract_symbol_df(sc.fetch_cached_daily_batch([sym]), sym)
    rvol = None
    if daily is not None and len(daily) >= 4:
        day = bars[-1]["dt_ny"].date()
        prior = daily[[pd.Timestamp(i).date() < day for i in daily.index]]["Volume"].tail(10)
        vol = sum(b["volume"] for b in bars)
        if len(prior) and prior.mean() > 0:
            rvol = sc.calc_pace_adjusted_rvol(vol, float(prior.mean()), None, scode)
    rv_txt = f"{rvol:.1f}x" if rvol is not None else "غير متاح"
    word = "مستوفى" if is_awake(chg, rvol) else "غير مستوفى الآن (لا يُسقط السهم وحده)"
    return _check("awake", label, INFO, f"{word}: 15د {chg:+.1f}%، RVOL {rv_txt}")


# ---------------------------------------------------------------- 3. حالة السوق
def classify_regime(above):
    """above = {رمز: هل الإغلاق فوق SMA20 (أو None)}. نقص البيانات لا يغيّر شيئاً."""
    known = [v for v in above.values() if v is not None]
    if len(known) < len(REGIME_PROXIES):
        return "unknown"
    return "up" if all(known) else ("caution" if any(known) else "down")


def get_market_regime(ttl_sec=900):
    if _REGIME_CACHE and time.time() - _REGIME_CACHE["ts"] < ttl_sec:
        return _REGIME_CACHE["value"]
    above, parts = {}, []
    batch = sc.fetch_cached_daily_batch(list(REGIME_PROXIES))
    for p in REGIME_PROXIES:
        df = batch.get(p)
        close = df["Close"].dropna() if df is not None and "Close" in df else pd.Series(dtype=float)
        if len(close) < 20:
            above[p] = None
            parts.append(f"{p} غير متاح")
            continue
        last, sma = float(close.iloc[-1]), float(close.tail(20).mean())
        above[p] = last >= sma
        parts.append(f"{p} {last:.2f} {'فوق' if last >= sma else 'تحت'} SMA20 {sma:.2f}")
    regime = classify_regime(above)
    value = {"regime": regime, "detail": "، ".join(parts), "score_add": REGIME_SCORE_ADD[regime],
             "slots_mult": REGIME_SLOTS_MULT[regime]}
    if regime != "unknown":
        _REGIME_CACHE.update(ts=time.time(), value=value)
    return value


def apply_market_regime(session, regime=None):
    """نسخة من session بدرجة قبول أعلى ومقاعد أقل عند ضعف السوق. select_and_rank_stocks يقرأ نفس المفاتيح."""
    reg = regime or get_market_regime()
    out = dict(session)
    base = float(session.get("min_score") or sc.get_session_min_score(session.get("code", "regular")))
    out["min_score"] = base + reg["score_add"]
    for k in ("max_total", "max_momentum", "max_pivot", "max_spark"):
        if session.get(k):
            out[k] = max(1, math.floor(session[k] * reg["slots_mult"]))
    out["market_regime"] = reg["regime"]
    return out


# ---------------------------------------------------------------- 4. الفلوت والشورت والأخبار
def get_float_short(sym, price=None):
    """سجل واحد يجمع الفلوت (scanner ثم Yahoo) والشورت (Yahoo) وتوفر الاقتراض ورسومه (IBKR)"""
    info = _yf_info(sym)
    yf_float = _num(info.get("floatShares"))
    main = _num(sc.get_float_num(sym, fallback_mcap=info.get("marketCap"), fallback_price=price))
    confirmed = sym in sc.REAL_FLOAT_CONFIRMED
    if not confirmed and yf_float:
        flt, src = yf_float, "Yahoo"
        sc.cache_real_float(sym, yf_float, is_confirmed_free_float=True)
    else:
        flt, src = main, ("scanner" if confirmed else "تقدير من الأسهم القائمة")
    short = _num(info.get("sharesShort"))
    prior = _num(info.get("sharesShortPriorMonth"))
    pct = short / flt * 100 if short and flt else (_num(info.get("shortPercentOfFloat")) or 0) * 100 or None
    date = info.get("dateShortInterest")
    mismatch = bool(flt and yf_float and max(flt, yf_float) / min(flt, yf_float) > FLOAT_MISMATCH_RATIO)
    return {
        "float_num": flt, "float_source": src, "float_yahoo": yf_float, "float_mismatch": mismatch,
        "shares_short": short, "short_pct_float": round(pct, 2) if pct else None,
        "days_to_cover": _num(info.get("shortRatio")),
        "short_change_pct": round((short / prior - 1) * 100, 1) if short and prior else None,
        "short_date": datetime.fromtimestamp(int(date), tz=timezone.utc).strftime("%Y-%m-%d") if date else None,
        **sc.get_short_info(sym),
    }


def check_float(sym, track, fs, is_ipo_today=False):
    label = f"الفلوت مسموح لمسار {track}"
    flt = fs["float_num"]
    txt = f"{sc.format_shares(flt)} ({fs['float_source']})" if flt else "غير معروف"
    if fs["float_mismatch"]:
        txt += f"، تنبيه: Yahoo يقول {sc.format_shares(fs['float_yahoo'])}"
    ok = sc.is_float_allowed(track, flt, sym, is_ipo_today=is_ipo_today)
    return _check("float", label, PASS if ok else (FAIL if flt else UNKNOWN), txt)


def _news_key(title):
    """كلمات العنوان بعد حذف اسم الناشر في آخره، والأرقام منفصلة حتى لا يُدمج Q2 مع Q3"""
    t = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,30}$", "", str(title or "").lower())
    words = re.findall(r"[^\W_]+", t)
    return {w for w in words if not any(c.isdigit() for c in w)}, {w for w in words if any(c.isdigit() for c in w)}


def dedupe_news(items):
    """حذف الخبر المكرر بالرابط أو بتشابه العنوان، مع الاحتفاظ بأسماء كل الناشرين في sources"""
    kept = []
    for it in items or []:
        words, nums = _news_key(it.get("title_en") or it.get("title"))
        link = str(it.get("link") or "").split("?")[0].rstrip("/")
        dup = None
        for k in kept:
            kw, kn, kl = k["_key"]
            union = words | kw
            same_link = bool(link) and link == kl and not link.endswith("/news")
            if same_link or (union and nums == kn and len(words & kw) / len(union) >= NEWS_SIMILARITY):
                dup = k
                break
        pub = it.get("publisher")
        if dup:
            if pub and pub not in dup["sources"]:
                dup["sources"].append(pub)
        else:
            kept.append({**it, "sources": [pub] if pub else [], "_key": (words, nums, link)})
    for k in kept:
        k.pop("_key")
    return kept


# ---------------------------------------------------------------- الحكم
# نقص البيانات في هذه الشروط يعني الرفض. تعذّر فحص SEC لا يرفض، بل يضيف وسم SEC_UNVERIFIED
UNKNOWN_REJECTS = {"spread", "vwap", "float"}


def _is_rejecting(c):
    return c["status"] == FAIL or (c["status"] == UNKNOWN and c["code"] in UNKNOWN_REJECTS)


def _v6_checks(card, scode, bars, fs):
    """مولّد من الأرخص للأغلى، حتى يتوقف apply_filters_v6 عند أول رفض"""
    sym, price, ipo = card["symbol"], card["price"], bool(card.get("is_ipo_today"))
    yield check_wire_shield(price, bars, card)
    yield check_vwap(price, bars, card)
    yield check_execution_intel(price, bars, card)
    yield check_reddit_momentum(price, bars, card)
    yield check_front_side_and_trigger(price, bars, card)
    yield check_extended_top(price, bars)
    yield check_float(sym, card.get("track") or "momentum", fs, ipo)
    yield check_spread(sym, scode, price, bars)
    yield check_sec(sym, ipo)


def tag_sec(card, sec_check):
    """وسم تحذيري على البطاقة وحالتها (SEC_UNVERIFIED أو SPLIT_REG_180D)، وإزالته إذا لم يعد ينطبق"""
    status = str(card.get("status") or "")
    for old in (SEC_UNVERIFIED, SPLIT_REG_WARNING):
        status = status.replace(f" ⚠️ {old}", "")
    tag = {UNKNOWN: SEC_UNVERIFIED, WARN: SPLIT_REG_WARNING}.get(sec_check["status"]) if sec_check else None
    if tag:
        card["sec_status"] = tag
        status += f" ⚠️ {tag}"
        print(f"[V6 {tag}] {card['symbol']} -> {sec_check['detail']}")
    else:
        card.pop("sec_status", None)
    card["status"] = status


def apply_filters_v6(stocks, session, max_workers=6):
    """يعيد (الناجحون، المرفوضون). المرفوض = {"symbol", "code", "reason"} لأول شرط أسقطه."""
    scode = session.get("code", "regular")
    # yf.download غير آمن مع الخيوط، لذلك تُجلب الشموع هنا بالتسلسل
    bars_by_sym = {c["symbol"]: _last_day_bars(c["symbol"], live=(scode != "closed")) for c in stocks or []}

    def one(card):
        sym = card["symbol"]
        try:
            card = {**card, "price": _num(card.get("price"))}
            fs = get_float_short(sym, card["price"])
            tag_sec(card, None)
            for c in _v6_checks(card, scode, bars_by_sym[sym], fs):
                if _is_rejecting(c):
                    return None, {"symbol": sym, "code": c["code"], "reason": f"{c['label']}: {c['detail']}"}
                if c["code"] == "sec":
                    tag_sec(card, c)
            card.update({k: v for k, v in fs.items() if k != "float_num"})
            card["news"] = dedupe_news(card.get("news"))
            return card, None
        except Exception as e:
            return None, {"symbol": sym, "code": "error", "reason": f"خطأ أثناء الفحص: {sc.redact_secrets(e)[:120]}"}

    if not stocks:
        return [], []
    sc.load_ibkr_short_data()
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        res = list(ex.map(one, stocks))
    rejected = [r for _, r in res if r]
    for r in rejected:
        print(f"[V6 REJECT] {r['symbol']} -> {r['reason']}")
    return [c for c, _ in res if c], rejected


# ---------------------------------------------------------------- 5. Setup Check
def explain_rejection(ticker, track="momentum", card=None):
    """
    يطبع كل شرط ونتيجته ثم الحكم، ويعيد نفس النتيجة كقاموس.
    يغطي فلاتر v6 مع حدود السعر وأخبار التخفيف من scanner.py. لا يغطي درجة scanner.py ونبض السيولة فيه.
    """
    sym = str(ticker or "").strip().upper()
    if track not in ("momentum", "spark", "pivot"):
        raise ValueError("track must be momentum, spark or pivot")
    session = sc.get_market_session()
    scode = session["code"]
    checks = []
    if not sc.is_clean_common_ticker(sym):
        checks.append(_check("ticker", "رمز سهم عادي", FAIL, f"{sym or 'فارغ'} ليس سهماً عادياً"))
    else:
        bars = _last_day_bars(sym)
        price = _num((card or {}).get("price")) or (bars[-1]["close"] if bars else None)
        if not price:
            checks.append(_check("data", "بيانات السعر", FAIL, "لا توجد شموع لهذا الرمز"))
        else:
            c = {"track": track, **(card or {}), "symbol": sym, "price": price}
            lo, hi = {"momentum": (sc.MIN_PRICE_MOMENTUM, sc.MAX_PRICE_MOMENTUM),
                      "spark": (sc.MIN_PRICE_SPARK, sc.MAX_PRICE_SPARK),
                      "pivot": (sc.MIN_PRICE_PIVOT, sc.MAX_PRICE_PIVOT)}[c["track"]]
            checks.append(_check("price", f"السعر بين {lo:g}$ و {hi:g}$", PASS if lo <= price <= hi else FAIL, f"{price:g}$"))
            checks.append(check_awake(sym, scode, bars))
            fs = get_float_short(sym, price)
            checks.extend(_v6_checks(c, scode, bars, fs))
            short_bits = [f"{fs['short_pct_float']}% من الفلوت" if fs["short_pct_float"] else "نسبة الشورت غير متاحة",
                          f"أيام التغطية {fs['days_to_cover']:g}" if fs["days_to_cover"] else "",
                          f"المتاح للاقتراض {fs['short_avail']}", f"الرسوم {fs['borrow_fee']}",
                          f"بتاريخ {fs['short_date']}" if fs["short_date"] else ""]
            checks.append(_check("short", "الشورت", INFO, "، ".join(x for x in short_bits if x)))
            raw = sc.fetch_stock_news(sym, translate=False)
            news = dedupe_news(raw)
            bad = [n for n in news if sc.has_recent_red_flag([n])]
            if not news:
                status, detail = INFO, "لم يرجع أي مصدر أخباراً، فلم يُفحص هذا الشرط"
            elif bad:
                status, detail = FAIL, bad[0]["title_en"]
            else:
                status, detail = PASS, f"{len(news)} خبر بعد حذف {len(raw) - len(news)} مكرر"
            checks.append(_check("news", "لا أخبار تخفيف أو إفلاس حديثة", status, detail))
    reg = get_market_regime()
    need = apply_market_regime(session, reg)
    names = {"up": "صاعد", "caution": "حذر", "down": "هابط", "unknown": "غير معروف"}
    checks.append(_check("regime", "حالة السوق", INFO,
                         f"{names[reg['regime']]} ({reg['detail']})، الدرجة المطلوبة {need['min_score']:g}، أقصى عدد {need['max_total']}"))

    rejects = [c for c in checks if _is_rejecting(c)]
    print(f"\n=== Setup Check: {sym} | مسار {track} | {session['label']} ===")
    if scode == "closed":
        print("السوق مغلق: الأرقام من آخر يوم تداول متاح.")
    for c in checks:
        print(f"{_ICON[c['status']]} {c['label']}: {c['detail']}")
    if rejects:
        print("النتيجة: مرفوض بسبب " + " + ".join(
            c["label"] + (" (بيانات ناقصة)" if c["status"] == UNKNOWN else "") for c in rejects))
    else:
        if any(c["code"] == "sec" and c["status"] == UNKNOWN for c in checks):
            print(f"تحذير: {SEC_UNVERIFIED}، لم يُفحص السهم في SEC")
        if any(c["status"] == WARN for c in checks):
            print(f"تحذير: {SPLIT_REG_WARNING}، تقسيم عكسي مع تسجيل أسهم خلال {SPLIT_REG_DAYS} يوماً")
        print("النتيجة: اجتاز فلاتر v6 (تبقى درجة scanner.py ونبض السيولة فيه)")
    return {"symbol": sym, "track": track, "rejected": bool(rejects), "reasons": [c["code"] for c in rejects], "checks": checks}


# ---------------------------------------------------------------- اختبارات بلا شبكة
def run_self_tests():
    now = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)

    def filing(form, days, items="", acc="a"):
        return {"form": form, "at": now - timedelta(days=days), "items": items, "accession": acc}

    # السبريد: الحد نفسه مقبول
    assert abs(calc_spread_pct(1.95, 2.00) - 2.5) < 1e-9 and calc_spread_pct(1.90, 2.00) > MAX_SPREAD_PCT
    assert calc_spread_pct(0, 2) is None and calc_spread_pct(2.1, 2.0) is None

    # SEC
    split, clean = (lambda a: "to effect a 1-for-10 Reverse Stock Split"), (lambda a: "bylaws amended")
    filed = now.date()
    assert split_notice_date("adjustment for stock splits, reverse stock splits, dividends", filed) is None
    assert split_notice_date("a one-for-five (1-for-5) reverse stock split of common stock", filed) == filed
    assert str(split_notice_date("the 1 for 25 Share Consolidation on June 26, 2026. See Note", filed)) == "2026-06-26"
    old = [(now.date() - timedelta(days=200), 25.0)]
    assert split_notice_date("restated for the 1-for-25 share consolidation", filed, old) == old[0][0]
    assert split_notice_date("a new 1-for-10 reverse stock split", filed, old) == filed
    assert split_notice_date("every ten (10) ordinary shares, a share consolidation", filed) == filed
    assert judge_filings([filing("424B5", 10)], now, clean)[0] == FAIL
    assert judge_filings([filing("424B5", 31)], now, clean)[0] == PASS
    assert judge_filings([filing("8-K", 5, "5.03,9.01")], now, split)[0] == FAIL
    assert judge_filings([filing("8-K", 5, "5.03,9.01")], now, clean)[0] == PASS
    assert judge_filings([filing("8-K", 5, "2.02")], now, split)[0] == PASS
    assert judge_filings([filing("6-K", 5)], now, split)[0] == FAIL
    assert judge_filings([filing("8-K", 90, "3.03")], now, split)[0] == PASS
    assert judge_filings([filing("8-K", 90, "3.03"), filing("S-1", 60)], now, split)[0] == WARN
    assert judge_filings([filing("8-K", 5, "5.03")], now, lambda a: None)[0] == UNKNOWN
    assert judge_filings([filing("S-3", 100)], now, clean, [((now - timedelta(days=120)).date(), 20.0)])[0] == WARN
    # التحذير لا يخفف رفض آخر 30 يوماً
    assert judge_filings([filing("S-3", 100)], now, clean, [((now - timedelta(days=20)).date(), 20.0)])[0] == FAIL
    assert judge_filings([filing("S-3", 20)], now, clean, [((now - timedelta(days=120)).date(), 20.0)])[0] == FAIL

    # فشل SEC لا يرفض السهم بل يوسمه، والوسم يزول عند نجاح الفحص
    unk = _check("sec", "SEC", UNKNOWN, "x")
    assert not _is_rejecting(unk) and _is_rejecting(_check("sec", "SEC", FAIL, "x"))
    card = {"symbol": "ZZTA", "status": "زخم"}
    tag_sec(card, unk)
    tag_sec(card, unk)
    assert card["sec_status"] == SEC_UNVERIFIED and card["status"] == f"زخم ⚠️ {SEC_UNVERIFIED}"
    warn = _check("sec", "SEC", WARN, "x")
    assert not _is_rejecting(warn)
    tag_sec(card, warn)
    assert card["sec_status"] == SPLIT_REG_WARNING and card["status"] == f"زخم ⚠️ {SPLIT_REG_WARNING}"
    tag_sec(card, _check("sec", "SEC", PASS, "x"))
    assert "sec_status" not in card and card["status"] == "زخم"

    # VWAP والقمة
    t0 = datetime(2026, 12, 23, 9, 30, tzinfo=sc.NY_TZ)

    def bar(i, o, h, lo, c, v=1000):
        return {"dt_ny": t0 + timedelta(minutes=5 * i), "open": o, "high": h, "low": lo, "close": c, "volume": v, "vw": None}

    flat = [bar(i, 1.0, 1.01, 0.99, 1.0) for i in range(12)]
    assert check_vwap(1.05, flat, {})["status"] == PASS
    assert check_vwap(1.10, flat, {})["status"] == FAIL and check_vwap(0.98, flat, {})["status"] == FAIL
    assert check_vwap(1.0, [], {})["status"] == UNKNOWN
    assert check_extended_top(1.02, flat)["status"] == PASS and check_extended_top(1.12, flat)["status"] == FAIL
    tail = flat + [bar(12, 1.0, 1.20, 1.0, 1.02, 9000), bar(13, 1.02, 1.03, 1.0, 1.01)]
    assert topping_tail_at(tail) is not None
    assert topping_tail_at(tail + [bar(14, 1.0, 1.0, 0.95, 1.0)]) is None

    # الفرز الأولي
    assert is_awake(2.0, 2.0) and not is_awake(1.9, 5) and not is_awake(5, 1.9) and not is_awake(None, 5)
    cols = ["name", "exchange", "close", "change|15", "relative_volume_10d_calc", "relative_volume_10d_calc|15"]
    got = parse_awakening_rows([{"d": ["ZZTA", "NASDAQ", 2.0, 3.0, 0.4, 6.0]}, {"d": ["ZZTB", "NASDAQ", 2.0, 3.0, 0.4, 1.0]}], cols)
    assert [x["symbol"] for x in got] == ["ZZTA"]

    # حالة السوق
    assert classify_regime({"QQQ": True, "IWM": True}) == "up" and classify_regime({"QQQ": True, "IWM": False}) == "caution"
    assert classify_regime({"QQQ": False, "IWM": False}) == "down" and classify_regime({"QQQ": None, "IWM": False}) == "unknown"
    sess = {"code": "regular", "min_score": 75.0, "max_total": 5, "max_momentum": 4, "max_pivot": 0, "max_spark": 3}
    down = apply_market_regime(sess, {"regime": "down", "score_add": 6.0, "slots_mult": 0.5})
    assert (down["min_score"], down["max_total"], down["max_momentum"], down["max_pivot"], down["max_spark"]) == (81.0, 2, 2, 0, 1)
    assert sess["min_score"] == 75.0 and sess["max_total"] == 5

    # الأخبار
    news = dedupe_news([
        {"title_en": "Acme Corp Announces Q3 Results - Reuters", "publisher": "Reuters", "link": "https://a.com/1"},
        {"title_en": "Acme Corp announces Q3 results", "publisher": "Yahoo", "link": "https://b.com/2"},
        {"title_en": "Acme Corp Announces Q2 Results", "publisher": "Yahoo", "link": "https://b.com/3"},
        {"title_en": "Completely different words here", "publisher": "X", "link": "https://a.com/1?utm=1"},
    ])
    assert len(news) == 2 and news[0]["sources"] == ["Reuters", "Yahoo", "X"]
    print("✅ [V6 SELF-TEST] passed")
    return True


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--self-test"]:
        run_self_tests()
    elif args == ["--awake"]:
        sess_now = sc.get_market_session()
        found = fetch_awakening_movers(sess_now)
        if sess_now["code"] != "regular":
            print("الفرز السريع يعمل أثناء السوق الرسمي فقط.")
        for m in found:
            print(f"{m['symbol']:6} {m['live_price']:<8} 15د {m['chg_15m']:+.1f}%  RVOL15 {m['rvol_15m'] or 0:.1f}  RVOL {m['rvol_fv'] or 0:.1f}")
    elif args and not args[0].startswith("-"):
        explain_rejection(args[0], *args[1:2])
    else:
        print("python filters_v6.py TICKER [momentum|spark|pivot] | --awake | --self-test")


def evaluate_card_vcp(price, bars, card):
    vw = 0.0
    if isinstance(card, dict):
        vw = float(card.get("vwap") or 0.0)
    res = _vcp_v62.evaluate_vcp_pivot(bars, price, vw, card)
    if isinstance(card, dict):
        card["vcp_status"] = res.get("status")
        card["vcp_reason"] = res.get("reason")
        if res.get("trigger_price"):
            card["vcp_trigger_price"] = res["trigger_price"]
            card["vcp_stop_price"] = res["stop_price"]
            card["vcp_stop_pct"] = res["stop_pct"]
            card["vcp_contraction_pct"] = res["contraction_pct"]
            card["vcp_dryup_ratio"] = res["dryup_ratio"]
    return res
