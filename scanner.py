# Stock Radar Scanner — Finviz Elite + Polygon.io (Massive.com) Starter Edition
import os
import re
import io
import csv
import time
import json
import ftplib
import requests
import pandas as pd
import yfinance as yf
from urllib.parse import quote
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

POLYGON_KEY = (os.getenv("POLYGON_API_KEY") or os.getenv("MASSIVE_API_KEY") or "").strip()
FINVIZ_KEY = (os.getenv("FINVIZ_API_KEY") or "").strip()

POLYGON_BASES = ("https://api.polygon.io", "https://api.massive.com")
FINVIZ_EXPORT_URL = "https://elite.finviz.com/export.ashx"
FINVIZ_NEWS_EXPORT_URL = "https://elite.finviz.com/news_export.ashx"
# أعمدة Finviz Elite المخصصة: Ticker, Company, Sector, Industry, Market Cap, Outstanding, Float, Float Short, SMA20, RSI14, Gap, AvgVol, RelVol, Price, Change, Volume, Earnings, Exchange/IPO, AH Close, AH Change, Prev Close, Open, High, Low
FINVIZ_COLS = "1,2,3,4,6,24,25,30,52,59,61,63,64,65,66,67,68,70,71,72,81,86,87,88"

EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]

STRICT_RED_FLAGS = [
    "chapter 11", "chapter 7", "bankruptcy", "insolvency", "going concern",
    "reverse split", "reverse stock split", "delist", "delisting",
    "dilution", "public offering", "direct offering", "registered direct",
    "private placement", "atm offering", "at-the-market offering",
    "shelf offering", "secondary offering", "underwritten offering",
    "share offering", "stock offering", "equity offering",
    "closing of offering", "form s-1", "s-1 filing", "s-3 filing",
    "nasdaq deficiency", "non-compliance"
]

PRODUCT_OFFERING_PATTERNS = [
    "product offering", "service offering", "cloud offering", "software offering",
    "platform offering", "commercial offering", "ai offering", "solution offering",
    "digital offering", "data offering", "cybersecurity offering", "saas offering",
    "therapeutic offering", "menu offering", "course offering"
]

FINANCIAL_OFFERING_CONTEXT = [
    "share", "shares", "stock", "unit", "units", "warrant", "warrants",
    "million", "$", "pricing", "priced", "prices", "underwrit", "convertible",
    "notes", "capital", "proceeds", "sec", "gross proceeds", "placement"
]

WARRANT_EQUITY_CONTEXT = [
    "exercise", "exercised", "offering", "issuance", "placement", "shares",
    "units", "convertible", "inducement", "purchase", "$", "million", "pre-funded"
]

KSA_TZ = timezone(timedelta(hours=3))
NY_TZ = ZoneInfo("America/New_York")

PERF_START_DATE = "2026-12-16"
HISTORY_RETENTION_DAYS = 90
MAX_HISTORY_ITEMS = 500
PIVOT_MAX_HOLD_DAYS = 7

FLOAT_CACHE = {}
IBKR_SHORT_MAP = {}
IBKR_LOADED = False
_LAST_FINVIZ_TS = 0.0

MAX_FLOAT_PIVOT = 45_000_000
MAX_FLOAT_MOMENTUM = 25_000_000
MAX_STOCK_PRICE = 10.0
MIN_STOCK_PRICE = 0.50

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9"
}

POSITIVE_WORDS = [
    "surge", "surges", "soar", "soars", "jump", "jumps", "rally", "rallies", "gain", "gains",
    "beat", "beats", "tops", "top", "upgrade", "upgrades", "buy", "bullish", "approval", "approved",
    "fda", "contract", "deal", "partnership", "growth", "record", "profit", "profits", "raises",
    "higher", "breakout", "strong", "positive", "wins", "win", "awarded", "launches", "launch",
    "expands", "expand", "dividend", "buyback", "outperform", "upside", "boost", "boosts",
    "exceeds", "acquire", "acquires", "acquisition", "completes", "completed", "adds", "added"
]

NEGATIVE_WORDS = [
    "drop", "drops", "plunge", "plunges", "fall", "falls", "slump", "slumps", "miss", "misses",
    "downgrade", "downgrades", "sell", "bearish", "offering", "dilution", "investigation",
    "lawsuit", "delisting", "delist", "bankruptcy", "loss", "losses", "decline", "declines",
    "cut", "cuts", "lower", "weak", "warns", "warning", "delay", "delays", "rejected", "rejects",
    "halts", "halt", "recall", "resigns", "layoffs", "reverse split", "default", "sinks", "tumbles"
]


def now_ksa():
    return datetime.now(KSA_TZ)


def get_market_session():
    """تحديد جلسة السوق الأمريكي وضبط شروط الفلترة وحصص الزخم والارتكاز"""
    ny_now = datetime.now(NY_TZ)
    mins = ny_now.hour * 60 + ny_now.minute
    is_weekend = ny_now.weekday() >= 5

    if not is_weekend and 240 <= mins < 570:
        return {
            "code": "pre",
            "label": "بري-ماركت (Pre-Market)",
            "min_spike_pct": 8.0,
            "min_spike_vol": 25_000,
            "min_reg_vol": 35_000,
            "min_rvol": 1.1,
            "max_momentum": 9,
            "max_pivot": 7
        }
    elif not is_weekend and 570 <= mins < 960:
        return {
            "code": "regular",
            "label": "السوق الرسمي (Regular)",
            "min_spike_pct": 12.0,
            "min_spike_vol": 150_000,
            "min_reg_vol": 180_000,
            "min_rvol": 1.5,
            "max_momentum": 10,
            "max_pivot": 8
        }
    elif not is_weekend and 960 <= mins < 1200:
        return {
            "code": "after",
            "label": "أفتر-آورز (After-Hours)",
            "min_spike_pct": 7.0,
            "min_spike_vol": 20_000,
            "min_reg_vol": 30_000,
            "min_rvol": 1.1,
            "max_momentum": 7,
            "max_pivot": 6
        }
    else:
        return {
            "code": "closed",
            "label": "السوق مغلق (إعداد للجلسة القادمة)",
            "min_spike_pct": 10.0,
            "min_spike_vol": 100_000,
            "min_reg_vol": 120_000,
            "min_rvol": 1.3,
            "max_momentum": 8,
            "max_pivot": 8
        }


def format_shares(num):
    if num is None or num < 0:
        return "—"
    if num == 0:
        return "0"
    if num >= 1e9:
        return f"{num / 1e9:.2f}B"
    if num >= 1e6:
        return f"{num / 1e6:.2f}M"
    if num >= 1e3:
        return f"{num / 1e3:.0f}K"
    return str(int(num))


def parse_shares_str(s):
    if not s or s == "—":
        return None
    s = str(s).strip().upper().replace(",", "")
    try:
        if s.endswith("B"):
            return float(s[:-1]) * 1e9
        if s.endswith("M"):
            return float(s[:-1]) * 1e6
        if s.endswith("K"):
            return float(s[:-1]) * 1e3
        return float(s)
    except Exception:
        return None


def parse_num(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("$", "").replace("%", "").replace(",", "")
    if not s or s.upper() in ("N/A", "NA", "NONE", "—", "-"):
        return None
    try:
        return float(s)
    except Exception:
        return None


def parse_finviz_large_num(val, default_mult=1e6):
    """قراءة أرقام Finviz سواء كانت بلاحقة (M/B/K) أو خام بالملايين كما في تصدير CSV"""
    if val is None:
        return None
    s = str(val).strip().upper().replace("$", "").replace(",", "")
    if not s or s in ("-", "—", "N/A", "NA"):
        return None
    try:
        if s.endswith("B"):
            return float(s[:-1]) * 1e9
        if s.endswith("M"):
            return float(s[:-1]) * 1e6
        if s.endswith("K"):
            return float(s[:-1]) * 1e3
        num = float(s)
        if num <= 0:
            return None
        # في CSV الخاص بـ Finviz تكون القيمة السوقية والفلوت غالباً بالملايين إذا كانت أقل من 100,000 بدون لاحقة
        if num < 100_000 and default_mult > 1:
            return num * default_mult
        return num
    except Exception:
        return None


def polygon_get(path, params=None, timeout=14):
    """الاتصال بواجهة Polygon.io / Massive.com مع التبديل التلقائي بين النطاقين"""
    if not POLYGON_KEY:
        return {}
    q = dict(params or {})
    q["apiKey"] = POLYGON_KEY
    for base in POLYGON_BASES:
        try:
            r = requests.get(f"{base}{path}", params=q, headers=BROWSER_HEADERS, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    return data
            elif r.status_code in (401, 403, 404):
                # لا نعيد المحاولة على النطاق الثاني إذا كان المسار غير متاح للباقة
                return {}
        except Exception as e:
            print(f"[POLYGON] Error ({base}{path}): {e}")
            continue
    return {}


def finviz_fetch_csv(params, url=FINVIZ_EXPORT_URL, timeout=20):
    """سحب ملف CSV فوري من Finviz Elite مع احترام معدل الطلبات ومتابعة التحويل 301"""
    global _LAST_FINVIZ_TS
    if not FINVIZ_KEY:
        return []
    elapsed = time.time() - _LAST_FINVIZ_TS
    if elapsed < 0.45:
        time.sleep(0.45 - elapsed)

    q = dict(params or {})
    q["auth"] = FINVIZ_KEY
    try:
        r = requests.get(url, params=q, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True)
        _LAST_FINVIZ_TS = time.time()
        if r.status_code != 200 or not r.content:
            print(f"[FINVIZ] HTTP {r.status_code} on export")
            return []
        text = r.content.decode("utf-8-sig", errors="ignore").strip()
        if not text or text.startswith("<!DOCTYPE") or text.startswith("<html"):
            return []
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for raw_row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items() if k}
            if clean:
                rows.append(clean)
        return rows
    except Exception as e:
        print(f"[FINVIZ] CSV error: {e}")
        return []


def _fv_pick(row, *candidates):
    """استخراج قيمة عمود من صف Finviz بمرونة في أسماء الأعمدة"""
    for c in candidates:
        if c in row and row[c] != "":
            return row[c]
    lower_map = {k.lower(): v for k, v in row.items()}
    for c in candidates:
        cl = c.lower()
        if cl in lower_map and lower_map[cl] != "":
            return lower_map[cl]
    return ""


def _extract_finviz_row_metrics(row, session_code="regular"):
    """تحويل صف Finviz Elite إلى كائن موحد مع تحديث كاش الفلوت تلقائياً"""
    sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
    if not sym or "." in sym or "^" in sym or "/" in sym or "-" in sym or len(sym) > 5:
        return None

    reg_price = parse_num(_fv_pick(row, "Price", "Last"))
    reg_chg = parse_num(_fv_pick(row, "Change", "Change %"))
    gap_pct = parse_num(_fv_pick(row, "Gap", "Gap %"))
    prev_close = parse_num(_fv_pick(row, "Prev Close", "Previous Close"))
    ah_price = parse_num(_fv_pick(row, "After-Hours Close", "After Hours Close"))
    ah_chg = parse_num(_fv_pick(row, "After-Hours Change", "After Hours Change"))
    pm_price = parse_num(_fv_pick(row, "Pre-Market Close", "Pre-Market Price", "Premarket Price"))
    pm_chg = parse_num(_fv_pick(row, "Pre-Market Change", "Premarket Change"))

    vol = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
    mcap = parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6)
    flt = parse_finviz_large_num(_fv_pick(row, "Shares Float", "Float"), default_mult=1e6)
    out_sh = parse_finviz_large_num(_fv_pick(row, "Shares Outstanding", "Outstanding"), default_mult=1e6)
    rvol = parse_num(_fv_pick(row, "Relative Volume", "Rel Volume"))
    rsi_fv = parse_num(_fv_pick(row, "Relative Strength Index (14)", "RSI (14)", "RSI"))
    exch = _fv_pick(row, "Exchange") or "NASDAQ"

    eff_float = flt or out_sh
    if eff_float and eff_float > 0:
        FLOAT_CACHE[sym] = float(eff_float)

    # اختيار السعر والنسبة اللحظية الأنسب حسب الجلسة
    price = reg_price
    pct = reg_chg if reg_chg is not None else 0.0

    if session_code == "after" and ah_price and ah_price > 0:
        price = ah_price
        if ah_chg is not None:
            pct = ah_chg
        elif reg_price and reg_price > 0:
            pct = ((ah_price - reg_price) / reg_price) * 100.0
    elif session_code == "pre":
        if pm_price and pm_price > 0:
            price = pm_price
            if pm_chg is not None:
                pct = pm_chg
            elif prev_close and prev_close > 0:
                pct = ((pm_price - prev_close) / prev_close) * 100.0
        elif gap_pct is not None and abs(gap_pct) > abs(pct):
            pct = gap_pct

    if price is None or price <= 0:
        return None

    return {
        "symbol": sym,
        "companyName": _fv_pick(row, "Company", "Name") or sym,
        "sector": _fv_pick(row, "Sector"),
        "industry": _fv_pick(row, "Industry") or _fv_pick(row, "Sector") or "غير محدد",
        "exchangeShortName": exch,
        "marketCap": mcap,
        "float_num": eff_float,
        "live_price": round(float(price), 3),
        "live_pct": round(float(pct or 0.0), 2),
        "live_vol": float(vol),
        "prev_close": prev_close,
        "rvol_fv": rvol,
        "rsi_fv": rsi_fv
    }


def parse_ibkr_usa_text(text):
    mapping = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        if len(parts) < 8:
            continue
        sym = parts[0].strip().upper()
        if not sym:
            continue
        fee_raw = parts[6].strip()
        avail_raw = parts[7].strip().replace(">", "").replace(",", "")
        fee_val = None
        avail_num = None
        try:
            if fee_raw and fee_raw.upper() != "NA":
                fee_val = round(float(fee_raw), 1)
        except Exception:
            pass
        try:
            if avail_raw and avail_raw.upper() != "NA":
                avail_num = int(float(avail_raw))
        except Exception:
            pass
        mapping[sym] = (avail_num, fee_val)
    return mapping


def load_ibkr_short_data():
    global IBKR_SHORT_MAP, IBKR_LOADED
    if IBKR_LOADED:
        return
    for host in ("ftp3.interactivebrokers.com", "ftp2.interactivebrokers.com"):
        try:
            ftp = ftplib.FTP(host, timeout=15)
            ftp.login("shortstock", "")
            buf = io.BytesIO()
            ftp.retrbinary("RETR usa.txt", buf.write)
            ftp.quit()
            text = buf.getvalue().decode("utf-8", errors="ignore")
            parsed = parse_ibkr_usa_text(text)
            if len(parsed) > 500:
                IBKR_SHORT_MAP = parsed
                IBKR_LOADED = True
                print(f"[IBKR] Loaded short data for {len(parsed)} tickers")
                return
        except Exception as e:
            print(f"[IBKR] FTP ({host}) error: {e}")
            continue


def get_short_info(symbol, ce_exch="nasdaq"):
    if not symbol or symbol == "N/A":
        return {"short_avail": "—", "short_avail_num": None, "borrow_fee": "—", "borrow_fee_num": None}

    if not IBKR_LOADED:
        load_ibkr_short_data()

    sym_u = symbol.upper()
    if IBKR_LOADED:
        if sym_u in IBKR_SHORT_MAP:
            avail_num, fee_val = IBKR_SHORT_MAP[sym_u]
            return {
                "short_avail": format_shares(avail_num) if avail_num is not None else "0",
                "short_avail_num": avail_num if avail_num is not None else 0,
                "borrow_fee": f"{fee_val}%" if fee_val is not None else "—",
                "borrow_fee_num": fee_val
            }
        else:
            return {
                "short_avail": "0",
                "short_avail_num": 0,
                "borrow_fee": "—",
                "borrow_fee_num": None
            }

    return {"short_avail": "—", "short_avail_num": None, "borrow_fee": "—", "borrow_fee_num": None}


def get_float_num(symbol, fallback_mcap=None, fallback_price=None):
    """جلب الفلوت الحقيقي من كاش Finviz Elite أولاً، ثم Polygon Free Float API، ثم Ticker Overview"""
    if not symbol or symbol == "N/A":
        return None
    sym = symbol.strip().upper()
    if sym in FLOAT_CACHE and FLOAT_CACHE[sym] is not None:
        return FLOAT_CACHE[sym]

    raw_val = None

    # 1. Polygon / Massive Free Float endpoint (/stocks/vX/float)
    if POLYGON_KEY:
        data = polygon_get("/stocks/vX/float", {"ticker": sym, "limit": 1}, timeout=8)
        results = data.get("results")
        if isinstance(results, list) and results:
            ff = parse_num(results[0].get("free_float"))
            if ff and ff > 0:
                raw_val = float(ff)

    # 2. Finviz Elite single ticker lookup if not cached yet
    if raw_val is None and FINVIZ_KEY:
        rows = finviz_fetch_csv({"v": "152", "t": sym, "c": "1,6,24,25,65"}, timeout=10)
        if rows:
            parsed = _extract_finviz_row_metrics(rows[0])
            if parsed and parsed.get("float_num"):
                raw_val = float(parsed["float_num"])

    # 3. Polygon / Massive Ticker Overview shares outstanding fallback
    if raw_val is None and POLYGON_KEY:
        ov = polygon_get(f"/v3/reference/tickers/{sym}", timeout=8).get("results") or {}
        sh_out = parse_num(ov.get("share_class_shares_outstanding") or ov.get("weighted_shares_outstanding"))
        if sh_out and sh_out > 0:
            raw_val = float(sh_out)

    # 4. Market Cap / Price fallback
    if raw_val is None and fallback_mcap and fallback_price:
        try:
            mcap = float(fallback_mcap)
            prc = float(fallback_price)
            if mcap > 0 and prc > 0:
                raw_val = mcap / prc
        except Exception:
            pass

    # 5. yfinance fast_info fallback
    if raw_val is None:
        try:
            t = yf.Ticker(sym)
            fi = getattr(t, "fast_info", None)
            if fi:
                sh = fi.get("shares") if hasattr(fi, "get") else getattr(fi, "shares", None)
                if sh and float(sh) > 0:
                    raw_val = float(sh)
        except Exception:
            pass

    FLOAT_CACHE[sym] = raw_val
    return raw_val


def get_float_shares(symbol, fallback_mcap=None, fallback_price=None):
    return format_shares(get_float_num(symbol, fallback_mcap, fallback_price))


def parse_eps(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "—", "-"):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = re.sub(r"[^0-9.\-]", "", s)
    if not s or s in ("-", "."):
        return None
    try:
        num = float(s)
        return -abs(num) if neg else num
    except Exception:
        return None


def evaluate_earnings_sentiment(eps_forecast, last_year_eps):
    fc = parse_eps(eps_forecast)
    ly = parse_eps(last_year_eps)
    if fc is not None and ly is not None:
        if fc > ly:
            return "positive"
        elif fc < ly:
            return "negative"
        return "neutral"
    if fc is not None:
        if fc > 0:
            return "positive"
        elif fc < 0:
            return "negative"
    return "neutral"


def calc_rsi(series, period=14):
    s = series.dropna()
    if len(s) <= period:
        return None
    delta = s.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    val = 100 - (100 / (1 + rs.iloc[-1]))
    return round(float(val), 1)


def calc_macd_bullish(series):
    """فحص تباطؤ الزخم البيعي أو التقاطع الإيجابي لمؤشر MACD لتأكيد ارتكاز القاع"""
    s = series.dropna()
    if len(s) < 28:
        return False
    try:
        ema12 = s.ewm(span=12, adjust=False).mean()
        ema26 = s.ewm(span=26, adjust=False).mean()
        macd_line = ema12 - ema26
        signal_line = macd_line.ewm(span=9, adjust=False).mean()
        hist = macd_line - signal_line
        tick_up = float(hist.iloc[-1]) > float(hist.iloc[-2])
        bull_cross = float(macd_line.iloc[-1]) > float(signal_line.iloc[-1])
        return tick_up or bull_cross
    except Exception:
        return False


def calc_vwap(df):
    try:
        sub = df.tail(5).dropna(subset=["High", "Low", "Close", "Volume"])
        if sub.empty:
            return None
        tp = (sub["High"] + sub["Low"] + sub["Close"]) / 3.0
        vol = sub["Volume"]
        total_vol = float(vol.sum())
        if total_vol <= 0:
            return None
        return round(float((tp * vol).sum()) / total_vol, 3)
    except Exception:
        return None


def fetch_polygon_intraday_5m(symbol, from_date, to_date):
    """سحب شموع 5 دقائق من Polygon / Massive شاملة البري-ماركت والأفتر-آورز"""
    if not POLYGON_KEY or not symbol:
        return []
    path = f"/v2/aggs/ticker/{symbol}/range/5/minute/{from_date}/{to_date}"
    data = polygon_get(path, {"adjusted": "true", "sort": "asc", "limit": 5000}, timeout=12)
    results = data.get("results") or []
    candles = []
    for row in results:
        if not isinstance(row, dict) or not row.get("t"):
            continue
        c = parse_num(row.get("c"))
        h = parse_num(row.get("h"))
        l = parse_num(row.get("l"))
        o = parse_num(row.get("o"))
        v = parse_num(row.get("v")) or 0.0
        vw = parse_num(row.get("vw"))
        if c is None or h is None or l is None:
            continue
        dt_ny = datetime.fromtimestamp(float(row["t"]) / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        candles.append({
            "dt_ny": dt_ny,
            "date": dt_ny.strftime("%Y-%m-%d %H:%M:%S"),
            "open": o if o is not None else c,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
            "vw": vw
        })
    return candles


def fetch_polygon_daily_df(symbol, days_back=195):
    """سحب الشموع اليومية لـ 6 أشهر من Polygon كمسار مساند إذا تعثر yfinance لأي سهم"""
    if not POLYGON_KEY or not symbol:
        return None
    ny_today = datetime.now(NY_TZ)
    from_str = (ny_today - timedelta(days=days_back)).strftime("%Y-%m-%d")
    to_str = ny_today.strftime("%Y-%m-%d")
    path = f"/v2/aggs/ticker/{symbol}/range/1/day/{from_str}/{to_str}"
    data = polygon_get(path, {"adjusted": "true", "sort": "asc", "limit": 250}, timeout=12)
    results = data.get("results") or []
    if len(results) < 15:
        return None
    rows = []
    idx = []
    for r in results:
        if not r.get("t"):
            continue
        dt = datetime.fromtimestamp(float(r["t"]) / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        idx.append(pd.Timestamp(dt.date()))
        rows.append({
            "Open": float(r.get("o") or r.get("c") or 0),
            "High": float(r.get("h") or r.get("c") or 0),
            "Low": float(r.get("l") or r.get("c") or 0),
            "Close": float(r.get("c") or 0),
            "Volume": float(r.get("v") or 0)
        })
    if len(rows) < 15:
        return None
    df = pd.DataFrame(rows, index=idx)
    return df[~df.index.duplicated(keep="last")]


def fetch_merged_intraday_5m(symbol, from_date, to_date, yf_period="2d"):
    """دمج شموع Polygon الدقيقة مع ذيل آخر 15 دقيقة من yfinance لتغطية تأخير باقة Starter بالكامل"""
    by_bucket = {}
    poly_bars = fetch_polygon_intraday_5m(symbol, from_date, to_date)
    for b in poly_bars:
        bucket = b["dt_ny"].strftime("%Y-%m-%d %H:%M")
        by_bucket[bucket] = b

    try:
        idf = yf.download(symbol, period=yf_period, interval="5m", prepost=True, progress=False)
        if idf is not None and not idf.empty:
            idx_ny = idf.index
            if idx_ny.tz is None:
                idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
            else:
                idx_ny = idx_ny.tz_convert(NY_TZ)
            idf = idf.copy()
            idf.index = idx_ny
            io_s = _safe_series(idf, "Open") if "Open" in idf else _safe_series(idf, "Close")
            ih_s = _safe_series(idf, "High")
            il_s = _safe_series(idf, "Low")
            ic_s = _safe_series(idf, "Close")
            iv_s = _safe_series(idf, "Volume") if "Volume" in idf else pd.Series(dtype=float)

            for ts in ic_s.index:
                day_str = ts.strftime("%Y-%m-%d")
                if day_str < from_date or day_str > to_date:
                    continue
                bucket = ts.strftime("%Y-%m-%d %H:%M")
                # نحتفظ بشمعة Polygon للتاريخ الأقدم، ونضيف شموع آخر 20 دقيقة غير الموجودة بعد في باقة Starter
                if bucket not in by_bucket:
                    c_val = float(ic_s.loc[ts])
                    by_bucket[bucket] = {
                        "dt_ny": ts.to_pydatetime(),
                        "date": ts.strftime("%Y-%m-%d %H:%M:%S"),
                        "open": float(io_s.loc[ts]) if ts in io_s.index else c_val,
                        "high": float(ih_s.loc[ts]) if ts in ih_s.index else c_val,
                        "low": float(il_s.loc[ts]) if ts in il_s.index else c_val,
                        "close": c_val,
                        "volume": float(iv_s.loc[ts]) if ts in iv_s.index else 0.0,
                        "vw": None
                    }
    except Exception:
        pass

    merged = list(by_bucket.values())
    merged.sort(key=lambda x: x["dt_ny"])
    return merged


def _recalc_momentum_levels_after_vwap(s, true_vwap):
    """تحديث مستويات الدخول والأهداف لأسهم الزخم بعد حساب الـ VWAP اللحظي الحقيقي"""
    if s.get("track") != "momentum" or not true_vwap or true_vwap <= 0:
        return
    price = float(s.get("price") or 0)
    if price <= 0:
        return
    dist_pct = ((price - true_vwap) / true_vwap) * 100.0
    if "ممتد" in str(s.get("status", "")):
        if 0 <= dist_pct <= 15.0:
            new_entry = round(price * 0.98, 3)
        elif true_vwap < price:
            new_entry = round(max(true_vwap, price * 0.92), 3)
        else:
            return
        s["entry"] = new_entry
        s["stop"] = round(new_entry * 0.90, 3)
        s["target10"] = round(new_entry * 1.10, 3)
        s["target20"] = round(new_entry * 1.20, 3)
        s["target30"] = round(new_entry * 1.30, 3)


def enrich_with_intraday_vwap(stocks):
    """حساب الـ VWAP اللحظي الحقيقي لليوم الحالي بدمج Polygon 5m + ذيل اللحظة الحالية دون المساس بالسعر الفوري"""
    if not stocks:
        return stocks

    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")

    for s in stocks:
        sym = s["symbol"]
        try:
            bars = fetch_merged_intraday_5m(sym, from_str, today_ny_str, yf_period="2d")
            if not bars:
                continue
            today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str]
            if not today_bars:
                last_day = bars[-1]["dt_ny"].strftime("%Y-%m-%d")
                today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == last_day]

            tot_vol = sum(b["volume"] for b in today_bars if b["volume"] > 0)
            if tot_vol > 0:
                tp_vol = 0.0
                for b in today_bars:
                    if b["volume"] > 0:
                        bar_tp = b["vw"] if (b.get("vw") and b["vw"] > 0) else ((b["high"] + b["low"] + b["close"]) / 3.0)
                        tp_vol += bar_tp * b["volume"]
                true_vwap = round(tp_vol / tot_vol, 3)
                s["vwap"] = true_vwap
                last_bar = today_bars[-1]
                # فحص آخر شمعة 5 دقائق مع مراعاة السعر اللحظي الفوري من Finviz Elite
                live_prc = float(s.get("price") or last_bar["close"])
                s["last_5m_green"] = (last_bar["close"] >= last_bar["open"]) and (live_prc >= last_bar["open"] * 0.985)
                _recalc_momentum_levels_after_vwap(s, true_vwap)
        except Exception as e:
            print(f"[INTRADAY VWAP] Error ({sym}): {e}")
            continue
    return stocks


def find_resistances_and_breakdown(df, current_price):
    try:
        sub = df.tail(30).dropna(subset=["Open", "High", "Low", "Close"])
        if len(sub) < 5:
            return None, None

        highs_above = [float(h) for h in sub["High"] if current_price * 1.05 <= float(h) <= current_price * 1.50]
        r1 = round(min(highs_above), 3) if highs_above else round(current_price * 1.15, 3)

        breakdown_head = None
        for idx in range(len(sub) - 2, -1, -1):
            row = sub.iloc[idx]
            o, h, c = float(row["Open"]), float(row["High"]), float(row["Close"])
            if o > 0 and c < o:
                drop_pct = ((o - c) / o) * 100
                if drop_pct >= 7.0 and h > current_price * 1.08:
                    breakdown_head = round(h, 3)
                    break

        return r1, breakdown_head
    except Exception:
        return None, None


def check_former_runner(df):
    try:
        close = df["Close"].dropna()
        high = df["High"].dropna()
        if len(close) < 15:
            return False, 0.0
        prev_close = close.shift(1)
        close_pct = ((close - prev_close) / prev_close.replace(0, 1e-9)) * 100
        high_pct = ((high - prev_close) / prev_close.replace(0, 1e-9)) * 100
        max_close_spike = float(close_pct.max()) if not close_pct.empty else 0.0
        max_high_spike = float(high_pct.max()) if not high_pct.empty else 0.0
        best_spike = round(max(max_close_spike, max_high_spike), 0)
        is_runner = (max_close_spike >= 30.0) or (max_high_spike >= 40.0)
        return is_runner, best_spike
    except Exception:
        return False, 0.0


def analyze_candle_behavior(df):
    try:
        o = float(df["Open"].dropna().iloc[-1])
        h = float(df["High"].dropna().iloc[-1])
        l = float(df["Low"].dropna().iloc[-1])
        c = float(df["Close"].dropna().iloc[-1])
        prev_c = float(df["Close"].dropna().iloc[-2])

        vol_series = df["Volume"].dropna()
        curr_vol = float(vol_series.iloc[-1])
        avg_vol10 = float(vol_series.tail(10).mean()) if len(vol_series) >= 10 else curr_vol

        rng = max(h - l, 1e-6)
        body = abs(c - o)
        lower_wick = min(o, c) - l

        is_doji = (body / rng) <= 0.25
        is_hammer = (lower_wick / rng) >= 0.40 and (body / rng) <= 0.42
        is_green_bounce = c > o and c >= prev_c
        is_vol_dryup = avg_vol10 > 0 and curr_vol <= (avg_vol10 * 0.90)

        signals = []
        if is_doji:
            signals.append("شمعة دوجي")
        elif is_hammer:
            signals.append("ذيل سفلي / مطرقة")
        elif is_green_bounce:
            signals.append("ارتداد أخضر")
        if is_vol_dryup:
            signals.append("جفاف سيولة")

        has_confirmation = is_doji or is_hammer or is_green_bounce or is_vol_dryup
        return has_confirmation, signals
    except Exception:
        return False, []


def sym_in_level(df, symbol, level):
    try:
        return symbol in df.columns.get_level_values(level)
    except Exception:
        return False


def extract_symbol_df(batch_df, symbol, single_mode=False):
    if batch_df is not None and not batch_df.empty:
        try:
            if single_mode:
                sub = batch_df
            elif hasattr(batch_df.columns, "levels") and symbol in batch_df.columns.get_level_values(0):
                sub = batch_df[symbol]
            elif hasattr(batch_df.columns, "levels") and sym_in_level(batch_df, symbol, 1):
                sub = batch_df.xs(symbol, axis=1, level=1)
            else:
                sub = None
            if sub is not None and not sub.empty:
                sub = sub.dropna(how="all")
                if len(sub) >= 15:
                    return sub
        except Exception:
            pass
    # مسار مساند تلقائي عبر Polygon Daily Aggregates إذا لم يرجع السهم من الدفعة
    return fetch_polygon_daily_df(symbol)


def analyze_sentiment(title):
    t = title.lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in t)
    neg = sum(1 for w in NEGATIVE_WORDS if w in t)
    if pos > neg:
        return "positive"
    elif neg > pos:
        return "negative"
    return "neutral"


def is_financial_red_flag(title_en):
    """فحص سياقي ذكي لأخبار التخفيف (Offering) والوارنت والإفلاس بدون استبعاد خاطئ لإطلاقات المنتجات"""
    t = str(title_en or "").lower().strip()
    if not t:
        return False

    if any(phrase in t for phrase in STRICT_RED_FLAGS):
        return True

    if re.search(r"\bofferings?\b", t):
        if not any(prod in t for prod in PRODUCT_OFFERING_PATTERNS):
            if any(ctx in t for ctx in FINANCIAL_OFFERING_CONTEXT):
                return True

    if re.search(r"\bwarrants?\b", t):
        if any(ctx in t for ctx in WARRANT_EQUITY_CONTEXT):
            return True

    return False


def has_recent_red_flag(news_items, days=3):
    cutoff_dt = now_ksa() - timedelta(days=days)
    for item in (news_items or []):
        title_en = str(item.get("title_en") or item.get("title") or "")
        if is_financial_red_flag(title_en):
            pub_str = str(item.get("published_at") or "")
            if len(pub_str) >= 10:
                try:
                    pub_dt = datetime.strptime(pub_str[:10], "%Y-%m-%d").replace(tzinfo=KSA_TZ)
                    if pub_dt >= cutoff_dt:
                        return True
                except Exception:
                    return True
            else:
                return True
    return False


def translate_to_arabic(text):
    try:
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=ar&dt=t&q={quote(text)}"
        r = requests.get(url, timeout=8)
        if r.status_code == 200:
            parts = r.json()[0]
            translated = "".join(p[0] for p in parts if p and p[0])
            if translated:
                return translated
    except Exception:
        pass
    return text


def translate_stock_news(stocks):
    for s in (stocks or []):
        for n in (s.get("news") or []):
            if not n.get("_translated") and n.get("title_en"):
                n["title"] = translate_to_arabic(n["title_en"])
                n["_translated"] = True
        for n in (s.get("news") or []):
            n.pop("_translated", None)
    return stocks


def format_iso_or_ts_ksa(val):
    if not val:
        return ""
    try:
        if isinstance(val, (int, float)):
            return datetime.fromtimestamp(int(val), tz=timezone.utc).astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
        s = str(val).strip()
        if "T" in s:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
                return dt.astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
            except Exception:
                continue
    except Exception:
        pass
    return ""


def format_news_time(n, content):
    pub_str = content.get("pubDate") or n.get("pubDate")
    if pub_str:
        res = format_iso_or_ts_ksa(pub_str)
        if res:
            return res
    ts = n.get("providerPublishTime") or content.get("providerPublishTime")
    return format_iso_or_ts_ksa(ts)


def fetch_finviz_batch_quotes(symbols, session_code="regular"):
    """سحب أسعار فورية (0-Delay Real-Time) لمجموعة رموز دفعة واحدة عبر Finviz Elite"""
    quotes_map = {}
    if not FINVIZ_KEY or not symbols:
        return quotes_map
    clean_syms = [str(s).strip().upper() for s in symbols if s]
    for i in range(0, len(clean_syms), 80):
        chunk = ",".join(clean_syms[i:i + 80])
        rows = finviz_fetch_csv({
            "v": "152",
            "t": chunk,
            "c": "1,2,3,4,6,24,25,61,64,65,66,67,71,72,81"
        }, timeout=16)
        for row in rows:
            m = _extract_finviz_row_metrics(row, session_code=session_code)
            if m and m["live_price"] > 0:
                quotes_map[m["symbol"]] = {
                    "price": m["live_price"],
                    "pct": m["live_pct"],
                    "vol": m["live_vol"],
                    "prev_close": m.get("prev_close")
                }
    return quotes_map


def fetch_extended_hours_snapshot(symbols, session_code):
    """سحب الأسعار والنسب اللحظية الحقيقية عبر Finviz Elite مع دعم شموع البري-ماركت والأفتر-آورز"""
    if session_code == "closed" or not symbols:
        return {}
    snap = {}
    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")

    # 1. Finviz Elite Real-Time Batch Quotes (فورية بدون تأخير 15 دقيقة)
    if FINVIZ_KEY:
        fv_quotes = fetch_finviz_batch_quotes(symbols, session_code=session_code)
        for sym, q in fv_quotes.items():
            snap[sym] = {
                "price": round(float(q["price"]), 3),
                "pct": round(float(q["pct"] or 0.0), 2),
                "vol": float(q["vol"] or 0.0)
            }
        if session_code == "regular" and snap:
            print(f"[FINVIZ-REGULAR] Real-time batch quotes loaded for {len(snap)} tickers")
            return snap

    # 2. في البري-ماركت والأفتر-آورز (أو احتياطي عند غياب Finviz): حساب السعر وفوليوم الجلسة الممتدة الفعلي من شموع 5 دقائق اللحظية
    try:
        single_mode = len(symbols) == 1
        df = yf.download(
            tickers=symbols if not single_mode else symbols[0],
            period="2d",
            interval="5m",
            group_by="ticker",
            prepost=True,
            threads=True,
            progress=False
        )
        if df is not None and not df.empty:
            for sym in symbols:
                try:
                    if single_mode:
                        sub = df
                    elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                        sub = df[sym]
                    elif hasattr(df.columns, "levels") and sym_in_level(df, sym, 1):
                        sub = df.xs(sym, axis=1, level=1)
                    else:
                        continue
                    sub = sub.dropna(subset=["Close"])
                    if sub.empty:
                        continue
                    idx_ny = sub.index
                    if idx_ny.tz is None:
                        idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
                    else:
                        idx_ny = idx_ny.tz_convert(NY_TZ)
                    sub = sub.copy()
                    sub.index = idx_ny
                    today_mask = sub.index.strftime("%Y-%m-%d") == today_ny_str
                    mins_arr = sub.index.hour * 60 + sub.index.minute

                    if session_code == "pre":
                        pre_df = sub[today_mask & (mins_arr < 570)]
                        prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= 960)]
                        prev_any = sub[~today_mask]
                        ref_df = prev_reg if not prev_reg.empty else prev_any
                        if pre_df.empty or ref_df.empty:
                            continue
                        last_price = float(pre_df["Close"].iloc[-1])
                        ref_close = float(ref_df["Close"].iloc[-1])
                        ext_vol = float(pre_df["Volume"].fillna(0).sum())
                    elif session_code == "after":
                        after_df = sub[today_mask & (mins_arr >= 960)]
                        reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                        prev_any = sub[~today_mask]
                        ref_df = reg_df if not reg_df.empty else prev_any
                        if after_df.empty or ref_df.empty:
                            continue
                        last_price = float(after_df["Close"].iloc[-1])
                        ref_close = float(ref_df["Close"].iloc[-1])
                        ext_vol = float(after_df["Volume"].fillna(0).sum())
                    else:
                        if sym in snap:
                            continue
                        reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                        prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= 960)]
                        if reg_df.empty:
                            continue
                        last_price = float(reg_df["Close"].iloc[-1])
                        ref_close = float(prev_reg["Close"].iloc[-1]) if not prev_reg.empty else last_price
                        ext_vol = float(reg_df["Volume"].fillna(0).sum())

                    if last_price <= 0:
                        continue
                    pct = ((last_price - ref_close) / ref_close * 100.0) if ref_close > 0 else 0.0
                    prev_vol = snap.get(sym, {}).get("vol") or 0.0
                    snap[sym] = {
                        "price": round(last_price, 3),
                        "pct": round(pct, 2),
                        "vol": max(ext_vol, prev_vol) if session_code != "pre" else (ext_vol if ext_vol > 0 else prev_vol)
                    }
                except Exception:
                    continue
    except Exception as e:
        print(f"[EXTENDED-5M] Error: {e}")

    print(f"[EXTENDED-{session_code.upper()}] Total live extended tickers: {len(snap)}")
    return snap


def fetch_finviz_elite_candidates(session):
    """المحرك الأساسي الجديد: سحب أسهم Small/Micro-Cap تحت 10$ فوراً من Finviz Elite مع الفلوت والمؤشرات"""
    if not FINVIZ_KEY:
        return []

    rows = finviz_fetch_csv({
        "v": "152",
        "f": "cap_smallunder,sh_price_u10",
        "ft": "4",
        "o": "-change",
        "c": FINVIZ_COLS
    }, timeout=22)

    if not rows:
        return []

    momentum_pool = {}
    pivot_pool = {}
    min_vol_mom = 20_000 if session["code"] in ("pre", "after") else 120_000

    for row in rows:
        m = _extract_finviz_row_metrics(row, session_code=session["code"])
        if not m:
            continue
        prc = m["live_price"]
        pct = m["live_pct"]
        vol = m["live_vol"]
        mcap = m["marketCap"]
        flt = m["float_num"]

        if prc < MIN_STOCK_PRICE or prc > MAX_STOCK_PRICE:
            continue
        if mcap is not None and mcap > 450_000_000:
            continue

        # 1. حوض مرشحي الزخم (فوري من Finviz Elite)
        if (pct >= 5.5 or vol >= min_vol_mom or (m.get("rvol_fv") or 0) >= 1.5):
            if flt is None or flt <= MAX_FLOAT_MOMENTUM:
                obj_m = dict(m)
                rvol_bonus = min((m.get("rvol_fv") or 0) * 2.0, 15.0)
                obj_m["_rank"] = (max(pct, 0) * 3.5) + (vol / 250_000) + rvol_bonus
                momentum_pool[m["symbol"]] = obj_m

        # 2. حوض مرشحي الارتكاز والقيعان
        rsi_hint = m.get("rsi_fv")
        is_valid_pivot_vol = (vol >= 5_000 and prc >= 0.50) or (vol >= 15_000)
        rsi_ok = (rsi_hint is None) or (rsi_hint <= 42.0)
        if -22.0 <= pct <= 3.5 and is_valid_pivot_vol and prc <= 6.5 and rsi_ok:
            if flt is None or flt <= MAX_FLOAT_PIVOT:
                obj_p = dict(m)
                micro_bonus = 6.0 if (flt is not None and flt <= 10_000_000) else (4.0 if (mcap is not None and mcap <= 25_000_000) else 0.0)
                rsi_bonus = max(0.0, (40.0 - rsi_hint) * 0.5) if rsi_hint is not None else 0.0
                obj_p["_rank"] = abs(min(pct, 0)) * 1.8 + min(vol / 100_000, 8.0) + micro_bonus + rsi_bonus
                pivot_pool[m["symbol"]] = obj_p

    top_mom = sorted(momentum_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:110]
    top_piv = sorted(pivot_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:110]

    combined = {}
    for item in top_mom + top_piv:
        combined[item["symbol"]] = item

    print(f"[FINVIZ ELITE] Scanned {len(rows)} rows -> Momentum: {len(top_mom)} | Pivot: {len(top_piv)} | Unique: {len(combined)}")
    return list(combined.values())


def fetch_yahoo_live_movers(session):
    """مسار مساند لاقتناص قفزات البري-ماركت والمتحركين اللحظيين"""
    movers = {}
    scr_ids = ["day_gainers", "most_actives", "small_cap_gainers"]
    for scr_id in scr_ids:
        try:
            url = f"https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&scrIds={scr_id}&count=60"
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            quotes = (((r.json().get("finance") or {}).get("result") or [{}])[0]).get("quotes") or []
            for q in quotes:
                sym = str(q.get("symbol") or "").strip().upper()
                if not sym or "." in sym or "^" in sym or "-" in sym or len(sym) > 5:
                    continue
                if session["code"] == "pre" and q.get("preMarketPrice"):
                    prc = parse_num(q.get("preMarketPrice"))
                    pct = parse_num(q.get("preMarketChangePercent")) or 0.0
                elif session["code"] == "after" and q.get("postMarketPrice"):
                    prc = parse_num(q.get("postMarketPrice"))
                    pct = parse_num(q.get("postMarketChangePercent")) or 0.0
                else:
                    prc = parse_num(q.get("regularMarketPrice"))
                    pct = parse_num(q.get("regularMarketChangePercent")) or 0.0

                vol = parse_num(q.get("regularMarketVolume")) or 0.0
                mcap = parse_num(q.get("marketCap"))
                if prc is None or prc < MIN_STOCK_PRICE or prc > MAX_STOCK_PRICE:
                    continue
                if mcap is not None and mcap > 500_000_000:
                    continue
                if sym not in movers:
                    movers[sym] = {
                        "symbol": sym,
                        "companyName": q.get("shortName") or q.get("longName") or sym,
                        "marketCap": mcap,
                        "exchangeShortName": q.get("exchange") or "NASDAQ",
                        "industry": "غير محدد",
                        "live_price": prc,
                        "live_pct": pct,
                        "live_vol": vol
                    }
        except Exception as e:
            print(f"[YAHOO MOVERS] Error ({scr_id}): {e}")
    return list(movers.values())


def fetch_nasdaq_screener_candidates(session):
    """احتياطي مجاني في حال عدم ضبط مفتاح Finviz Elite مؤقتاً"""
    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }
    momentum_pool = {}
    pivot_pool = {}
    min_vol_mom = 20_000 if session["code"] in ("pre", "after") else 150_000

    for exch in ("NASDAQ", "AMEX", "NYSE"):
        try:
            url = f"https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=2500&exchange={exch}&download=true"
            r = requests.get(url, headers=headers, timeout=20)
            if r.status_code != 200:
                continue
            rows = ((r.json().get("data") or {}).get("rows")) or []
            for row in rows:
                sym = str(row.get("symbol") or "").strip().upper()
                if not sym or "." in sym or "^" in sym or "/" in sym or len(sym) > 5:
                    continue
                prc = parse_num(row.get("lastsale"))
                pct = parse_num(row.get("pctchange")) or 0.0
                vol = parse_num(row.get("volume")) or 0.0
                mcap = parse_num(row.get("marketCap"))
                if prc is None or prc < MIN_STOCK_PRICE or prc > MAX_STOCK_PRICE:
                    continue
                if mcap is not None and mcap > 450_000_000:
                    continue
                base_obj = {
                    "symbol": sym,
                    "companyName": row.get("name") or sym,
                    "marketCap": mcap,
                    "exchangeShortName": exch,
                    "industry": row.get("industry") or row.get("sector") or "غير محدد",
                    "live_price": prc,
                    "live_pct": pct,
                    "live_vol": vol
                }
                if pct >= 6.0 or vol >= min_vol_mom:
                    obj_m = dict(base_obj)
                    obj_m["_rank"] = (max(pct, 0) * 3.5) + (vol / 250_000)
                    momentum_pool[sym] = obj_m
                if -20.0 <= pct <= 3.0 and vol >= 5_000 and prc <= 6.0:
                    obj_p = dict(base_obj)
                    obj_p["_rank"] = abs(min(pct, 0)) * 2.0 + min(vol / 100_000, 8.0)
                    pivot_pool[sym] = obj_p
        except Exception:
            continue

    top_mom = sorted(momentum_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:90]
    top_piv = sorted(pivot_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:90]
    combined = {item["symbol"]: item for item in (top_mom + top_piv)}
    return list(combined.values())


def get_candidate_list(session):
    """تجميع قائمة المرشحين: Finviz Elite أساسياً + متحركي البري-ماركت + احتياطي Nasdaq"""
    combined = {}

    for item in fetch_finviz_elite_candidates(session):
        combined[item["symbol"]] = item

    for item in fetch_yahoo_live_movers(session):
        if item["symbol"] not in combined:
            combined[item["symbol"]] = item
        elif session["code"] in ("pre", "after") and abs(item.get("live_pct") or 0) > abs(combined[item["symbol"]].get("live_pct") or 0):
            # الاحتفاظ بأعلى نسبة تغير لحظية مرصودة في البري-ماركت أو الأفتر-آورز
            combined[item["symbol"]]["live_price"] = item["live_price"]
            combined[item["symbol"]]["live_pct"] = item["live_pct"]

    if len(combined) < 40:
        for item in fetch_nasdaq_screener_candidates(session):
            if item["symbol"] not in combined:
                combined[item["symbol"]] = item

    return list(combined.values())[:230]


def fetch_nasdaq_ipos():
    """سحب الاكتتابات والإدراجات الجديدة عبر Polygon / Massive IPOs API + Finviz Elite"""
    additions = []
    seen = set()

    # 1. Polygon / Massive IPOs Endpoint (/vX/reference/ipos أو /v1/reference/ipos)
    if POLYGON_KEY:
        from_dt = (now_ksa() - timedelta(days=25)).strftime("%Y-%m-%d")
        for path in ("/vX/reference/ipos", "/v1/reference/ipos"):
            data = polygon_get(path, {"listing_date.gte": from_dt, "order": "desc", "sort": "listing_date", "limit": 30}, timeout=12)
            results = data.get("results") or []
            if not results:
                continue
            for item in results:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("ticker") or "").strip().upper()
                if not sym or sym in seen:
                    continue
                company = str(item.get("issuer_name") or sym).strip()
                if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
                    continue
                exch_mic = str(item.get("primary_exchange") or "").upper()
                if exch_mic and exch_mic not in ("XNAS", "XNYS", "XASE", "NASDAQ", "NYSE", "AMEX"):
                    continue

                final_p = parse_num(item.get("final_issue_price"))
                low_p = parse_num(item.get("lowest_offer_price"))
                high_p = parse_num(item.get("highest_offer_price"))
                if final_p:
                    p_range = f"سعر الطرح: ${final_p:.2f}"
                elif low_p and high_p:
                    p_range = f"النطاق: ${low_p:.2f} - ${high_p:.2f}"
                else:
                    p_range = "إدراج حديث / قادم"

                offered = parse_num(item.get("max_shares_offered") or item.get("shares_outstanding"))
                flt_str = format_shares(offered) if offered else get_float_shares(sym)
                seen.add(sym)
                additions.append({
                    "symbol": sym,
                    "company": company,
                    "date": str(item.get("listing_date") or item.get("announced_date") or ""),
                    "priceRange": p_range,
                    "exchange": "إدراج جديد",
                    "float": flt_str
                })
            if additions:
                break

    # 2. Finviz Elite: أحدث إدراجات الشهر الحالي والسابق وأعضاء Nasdaq-100 ذوي الزخم
    if FINVIZ_KEY:
        ipo_rows = finviz_fetch_csv({
            "v": "152",
            "f": "ipo_prevmonth,exch_nasd",
            "ft": "4",
            "o": "-ipodate",
            "c": "1,2,6,24,25,65,66,70"
        }, timeout=15)
        for row in ipo_rows[:18]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
                continue
            flt_num = parse_finviz_large_num(_fv_pick(row, "Shares Float", "Float", "Shares Outstanding"), default_mult=1e6)
            prc = parse_num(_fv_pick(row, "Price"))
            ipo_dt = _fv_pick(row, "IPO Date") or ""
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": ipo_dt,
                "priceRange": f"السعر الحالي: ${prc:.2f}" if prc else "إدراج حديث في ناسداك",
                "exchange": "إدراج جديد",
                "float": format_shares(flt_num) if flt_num else get_float_shares(sym)
            })

        n100_rows = finviz_fetch_csv({
            "v": "152",
            "f": "idx_ndx",
            "ft": "4",
            "o": "-change",
            "c": "1,2,6,25,65,66"
        }, timeout=15)
        for row in n100_rows[:8]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            flt_num = parse_finviz_large_num(_fv_pick(row, "Shares Float", "Float"), default_mult=1e6)
            chg = _fv_pick(row, "Change")
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": now_ksa().strftime("%Y-%m-%d"),
                "priceRange": f"أبرز تحرك Nasdaq-100 ({chg})" if chg else "مؤشر Nasdaq-100",
                "exchange": "Nasdaq-100",
                "float": format_shares(flt_num)
            })

    additions.sort(key=lambda x: x.get("date", ""), reverse=True)
    return additions[:25]


def fetch_earnings_calendar():
    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }
    earnings = []
    today = now_ksa()

    for i in range(0, 8):
        target_day = today + timedelta(days=i)
        if target_day.weekday() >= 5:
            continue
        date_str = target_day.strftime("%Y-%m-%d")
        try:
            r = requests.get(f"https://api.nasdaq.com/api/calendar/earnings?date={date_str}", headers=headers, timeout=15)
            rows = (r.json().get("data") or {}).get("rows") or []
            for item in rows[:10]:
                sym = item.get("symbol")
                if not sym or "." in sym:
                    continue
                t_raw = str(item.get("time", "")).lower()
                t_label = "قبل افتتاح السوق" if "pre" in t_raw else ("بعد إغلاق السوق" if "after" in t_raw else "غير محدد")
                eps_fc = item.get("epsForecast") or "—"
                ly_eps = item.get("lastYearEPS") or "—"
                earnings.append({
                    "symbol": sym,
                    "date": date_str,
                    "time": t_label,
                    "eps": eps_fc,
                    "lastYearEps": ly_eps,
                    "revenue": item.get("marketCap") or "—",
                    "sentiment": evaluate_earnings_sentiment(eps_fc, ly_eps)
                })
        except Exception as e:
            print(f"Nasdaq earnings error for {date_str}: {e}")
            continue
    return earnings[:35]


def _extract_polygon_sentiment(article, symbol=None):
    """استخراج تصنيف المشاعر المدمج في Polygon News إن وجد، وإلا استخدام المحلل النصي"""
    for ins in (article.get("insights") or []):
        if not isinstance(ins, dict):
            continue
        if symbol and str(ins.get("ticker") or "").upper() != symbol.upper():
            continue
        s = str(ins.get("sentiment") or "").lower()
        if s in ("positive", "negative", "neutral"):
            return s
    return analyze_sentiment(str(article.get("title") or ""))


def fetch_stock_news(symbol, translate=False):
    """سحب أخبار السهم من Polygon / Massive أولاً ثم yfinance كاحتياطي"""
    news_items = []
    seen = set()

    if POLYGON_KEY and symbol:
        data = polygon_get("/v2/reference/news", {
            "ticker": symbol,
            "limit": 3,
            "order": "desc",
            "sort": "published_utc"
        }, timeout=10)
        for art in (data.get("results") or [])[:3]:
            if not isinstance(art, dict):
                continue
            title = str(art.get("title") or "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            pub_obj = art.get("publisher") or {}
            item = {
                "title": translate_to_arabic(title) if translate else title,
                "title_en": title,
                "sentiment": _extract_polygon_sentiment(art, symbol=symbol),
                "publisher": pub_obj.get("name") or "Polygon News",
                "published_at": format_iso_or_ts_ksa(art.get("published_utc")),
                "link": art.get("article_url") or f"https://finance.yahoo.com/quote/{symbol}/news",
                "_translated": bool(translate)
            }
            if translate:
                item.pop("_translated", None)
            news_items.append(item)

    if len(news_items) < 2:
        try:
            for n in (yf.Ticker(symbol).news or [])[:3]:
                content = n.get("content", n)
                title = content.get("title") or n.get("title")
                if not title or title in seen:
                    continue
                seen.add(title)
                link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or f"https://finance.yahoo.com/quote/{symbol}/news"
                publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
                published_at = format_news_time(n, content)
                item = {
                    "title": translate_to_arabic(title) if translate else title,
                    "title_en": title,
                    "sentiment": analyze_sentiment(title),
                    "publisher": publisher,
                    "published_at": published_at,
                    "link": link,
                    "_translated": bool(translate)
                }
                if translate:
                    item.pop("_translated", None)
                news_items.append(item)
                if len(news_items) >= 3:
                    break
        except Exception:
            pass

    return news_items[:3]


def fetch_market_news():
    """سحب أخبار السوق العامة عبر Polygon News API ثم Finviz Elite ثم yfinance"""
    market_news = []
    seen = set()

    if POLYGON_KEY:
        data = polygon_get("/v2/reference/news", {
            "limit": 25,
            "order": "desc",
            "sort": "published_utc"
        }, timeout=14)
        for art in (data.get("results") or [])[:25]:
            if not isinstance(art, dict):
                continue
            title = str(art.get("title") or "").strip()
            if not title or title in seen:
                continue
            if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                continue
            seen.add(title)
            tickers = art.get("tickers") or []
            sym = tickers[0] if (isinstance(tickers, list) and tickers) else "السوق العام"
            pub_obj = art.get("publisher") or {}
            market_news.append({
                "symbol": sym,
                "title": translate_to_arabic(title),
                "title_en": title,
                "sentiment": _extract_polygon_sentiment(art),
                "publisher": pub_obj.get("name") or "Market News",
                "published_at": format_iso_or_ts_ksa(art.get("published_utc")),
                "link": art.get("article_url") or "https://finance.yahoo.com/news/"
            })

    if len(market_news) < 10 and FINVIZ_KEY:
        fv_news = finviz_fetch_csv({"v": "3"}, url=FINVIZ_NEWS_EXPORT_URL, timeout=14)
        for row in fv_news[:20]:
            title = _fv_pick(row, "Title", "Headline")
            if not title or title in seen:
                continue
            if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                continue
            seen.add(title)
            sym = _fv_pick(row, "Ticker", "Tickers", "Symbol").split(",")[0].strip() or "السوق العام"
            market_news.append({
                "symbol": sym,
                "title": translate_to_arabic(title),
                "title_en": title,
                "sentiment": analyze_sentiment(title),
                "publisher": _fv_pick(row, "Source", "Publisher") or "Finviz News",
                "published_at": format_iso_or_ts_ksa(_fv_pick(row, "Date", "Time")) or now_ksa().strftime("%Y-%m-%d | %I:%M %p"),
                "link": _fv_pick(row, "Url", "URL", "Link") or "https://finviz.com/news.ashx"
            })

    if len(market_news) < 8:
        for idx_sym in ("SPY", "QQQ", "IWM"):
            try:
                for n in (yf.Ticker(idx_sym).news or [])[:5]:
                    content = n.get("content", n)
                    title = content.get("title") or n.get("title")
                    if not title or title in seen:
                        continue
                    if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                        continue
                    seen.add(title)
                    link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or "https://finance.yahoo.com/news/"
                    publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
                    published_at = format_news_time(n, content)
                    market_news.append({
                        "symbol": idx_sym,
                        "title": translate_to_arabic(title),
                        "title_en": title,
                        "sentiment": analyze_sentiment(title),
                        "publisher": publisher,
                        "published_at": published_at,
                        "link": link
                    })
            except Exception:
                continue

    return market_news[:25]


def load_existing_data():
    if not os.path.exists("data.json"):
        return {}
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def is_float_allowed(track, float_num):
    if float_num is None:
        return True
    limit = MAX_FLOAT_PIVOT if track == "pivot" else MAX_FLOAT_MOMENTUM
    return float_num <= limit


def compute_quality_score(s):
    score = 0.0
    track = s.get("track", "")
    status = str(s.get("status", ""))
    price = s.get("price") or 0
    vwap = s.get("vwap") or 0
    rsi = s.get("rsi") if s.get("rsi") is not None else 50

    if s.get("former_runner"):
        score += 14.0

    f_num = parse_shares_str(s.get("float"))
    if f_num:
        if f_num <= 5_000_000:
            score += 16.0
        elif f_num <= 15_000_000:
            score += 10.0
        elif f_num <= 25_000_000:
            score += 5.0

    fee = s.get("borrow_fee_num")
    short_avail = s.get("short_avail_num")
    if fee is not None and fee >= 50.0:
        score += 10.0
    elif fee is not None and fee >= 20.0:
        score += 6.0
    if short_avail is not None and short_avail <= 50_000:
        score += 4.0

    if vwap > 0 and price >= vwap:
        score += 8.0

    if track == "pivot":
        if 14 <= rsi < 23:
            score += 20.0
        elif 23 <= rsi <= 30:
            score += 15.0
        elif 30 < rsi <= 38:
            score += 9.0

        if "شمعة دوجي" in status or "ذيل سفلي" in status:
            score += 10.0
        elif "ارتداد أخضر" in status:
            score += 8.0
        if "جفاف سيولة" in status:
            score += 8.0
        if s.get("macd_bullish") or "MACD" in status:
            score += 10.0
    else:
        m = re.search(r"\+(\d+)%", status)
        if m:
            spike = float(m.group(1))
            if spike >= 50.0:
                score += 18.0
            else:
                score += min(spike * 0.65, 24.0)
        elif "زخم نشط" in status:
            score += 14.0
        vol_num = parse_shares_str(s.get("volume")) or 0
        if vol_num >= 2_000_000:
            score += 12.0
        elif vol_num >= 500_000:
            score += 7.0
        if (s.get("float_rotation") or 0) >= 0.5:
            score += 8.0

    if s.get("red_flag") or "خطر تخفيف" in status:
        score -= 25.0

    return round(max(0.0, min(score, 100.0)), 1)


def build_stock_forecast(s):
    score = float(s.get("score") or 0.0)
    track = s.get("track", "")
    status = str(s.get("status", ""))
    vwap = s.get("vwap")
    entry = s.get("entry")
    stop = s.get("stop")
    target20 = s.get("target20")
    r1 = s.get("r1")
    red_flag = bool(s.get("red_flag") or "خطر تخفيف" in status)

    conf_pct = int(round(45 + (min(max(score, 0.0), 100.0) * 0.43)))

    if red_flag:
        grade = "C (حذر - خطر تخفيف/إفلاس)"
        forecast = (
            f"توقع تذبذب حاد ومخاطرة مرتفعة لوجود خبر تخفيف أو إفلاس؛ "
            f"يُفضّل التجنب أو الاكتفاء بمضاربة لحظية بوقف صارم عند ${stop}."
        )
    elif track == "pivot":
        if score >= 88:
            grade = "A+ (ارتكاز مكتمل)"
        elif score >= 75:
            grade = "A (ارتكاز قوي)"
        elif score >= 60:
            grade = "B (ارتكاز جيد)"
        else:
            grade = "C (مراقبة القاع)"

        res_note = f" ومقاومة ${r1}" if r1 else ""
        vol_num = parse_shares_str(s.get("volume")) or 0
        dry_note = " (⚠️ سيولة جافة جداً - استخدم أمر محدد Limit وتجنب الشراء بأمر سوق)" if vol_num < 15_000 else ""
        forecast = (
            f"توقع ارتداد فني نحو ${target20} (+20%){res_note}، "
            f"بشرط تماسك السعر في منطقة الطلب (${entry}) وعدم كسر وقف ${stop}.{dry_note}"
        )
    else:
        if "ممتد" in status:
            grade = "A (زخم قوي متماسك قرب VWAP)" if (vwap and s.get("price", 0) <= vwap * 1.15) else "B (ممتد - انتظر تراجع)"
            forecast = (
                f"زخم عالي متماسك أعلى VWAP (${vwap})؛ الدخول الآمن قرب ${entry} "
                f"لاستهداف ${target20} (+20%)، ويلغى السيناريو بكسر ${stop}."
            )
        else:
            if score >= 88:
                grade = "A+ (زخم قيادي)"
            elif score >= 75:
                grade = "A (زخم قوي)"
            elif score >= 60:
                grade = "B (زخم جيد)"
            else:
                grade = "C (زخم للمراقبة)"

            support_ref = f"VWAP (${vwap})" if vwap else f"دعم ${entry}"
            forecast = (
                f"توقع استمرار الموجة نحو هدف ${target20} (+20%)، "
                f"بشرط الثبات أعلى {support_ref} وعدم كسر وقف ${stop}."
            )

    s["confidence_pct"] = conf_pct
    s["confidence_grade"] = grade
    s["forecast"] = forecast
    return s


def pre_rank_pool(stock_list, max_mom=12, max_piv=6):
    pool = []
    for s in stock_list:
        s["score"] = compute_quality_score(s)
        status_str = str(s.get("status", ""))
        if s.get("red_flag") or "خطر تخفيف" in status_str:
            continue
        if float(s.get("score") or 0.0) < 56.0:
            continue
        pool.append(s)

    mom_list = sorted([s for s in pool if s.get("track") == "momentum"], key=lambda x: x["score"], reverse=True)
    piv_list = sorted([s for s in pool if s.get("track") == "pivot"], key=lambda x: x["score"], reverse=True)
    return mom_list[:max_mom] + piv_list[:max_piv]


def select_and_rank_stocks(stock_list, session):
    qualified = []
    for s in stock_list:
        s["score"] = compute_quality_score(s)
        build_stock_forecast(s)
        status_str = str(s.get("status", ""))
        if s.get("red_flag") or "خطر تخفيف" in status_str:
            continue
        if float(s.get("score") or 0.0) < 65.0:
            continue
        qualified.append(s)

    mom_list = sorted([s for s in qualified if s.get("track") == "momentum"], key=lambda x: x["score"], reverse=True)
    piv_list = sorted([s for s in qualified if s.get("track") == "pivot"], key=lambda x: x["score"], reverse=True)

    max_m = min(int(session.get("max_momentum", 5)), 5)
    max_p = min(int(session.get("max_pivot", 3)), 3)

    selected = mom_list[:max_m] + piv_list[:max_p]
    selected.sort(key=lambda x: x["score"], reverse=True)
    return selected[:8]


def filter_dead_old_stocks(old_stocks, new_syms, session_code="regular"):
    """تنظيف الواجهة تلقائياً بالاعتماد على الأسعار الفورية من Finviz Elite ثم yfinance"""
    kept = []
    check_syms = [s["symbol"] for s in old_stocks if s["symbol"] not in new_syms]
    live_prices = {}

    if check_syms:
        if FINVIZ_KEY:
            fv_q = fetch_finviz_batch_quotes(check_syms, session_code=session_code)
            for sym, q in fv_q.items():
                if q.get("price"):
                    live_prices[sym] = float(q["price"])

        missing_syms = [sym for sym in check_syms if sym not in live_prices]
        if missing_syms:
            try:
                single_mode = len(missing_syms) == 1
                df = yf.download(
                    tickers=missing_syms if not single_mode else missing_syms[0],
                    period="1d",
                    interval="5m",
                    group_by="ticker",
                    prepost=True,
                    threads=True,
                    progress=False
                )
                if df is not None and not df.empty:
                    for sym in missing_syms:
                        try:
                            if single_mode:
                                sub = df
                            elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                                sub = df[sym]
                            elif hasattr(df.columns, "levels") and sym_in_level(df, sym, 1):
                                sub = df.xs(sym, axis=1, level=1)
                            else:
                                continue
                            closes = sub["Close"].dropna()
                            if not closes.empty:
                                live_prices[sym] = float(closes.iloc[-1])
                        except Exception:
                            continue
            except Exception:
                pass

    for s in old_stocks:
        sym = s["symbol"]
        if sym in new_syms:
            kept.append(s)
            continue
        if (s.get("price") or 0) < MIN_STOCK_PRICE:
            continue
        curr = live_prices.get(sym)
        if curr is not None:
            stop = s.get("stop") or 0
            orig_prc = s.get("price") or curr
            if curr <= stop or curr <= orig_prc * 0.90:
                print(f"[CLEANUP] Dropped stopped/weak stock {sym} (curr: {curr:.3f}, stop: {stop})")
                continue
            s["price"] = round(curr, 3)
        kept.append(s)
    return kept


def merge_daily_stocks(old_stocks, new_stocks, session):
    new_syms = {s["symbol"] for s in new_stocks}
    alive_old = filter_dead_old_stocks(old_stocks, new_syms, session_code=session["code"])

    merged = {}
    for s in alive_old:
        if s.get("track") == "momentum":
            continue
        sym = s["symbol"]
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num = get_float_num(sym)
            s["float"] = format_shares(f_num)
        if is_float_allowed(s.get("track"), f_num):
            if "news" not in s:
                s["news"] = fetch_stock_news(sym, translate=False)
            if has_recent_red_flag(s.get("news")) and "خطر تخفيف" not in str(s.get("status", "")):
                s["red_flag"] = True
                s["status"] = f"{s.get('status', '')} 🚨 خطر تخفيف/إفلاس".strip()
            s.update(get_short_info(sym, s.get("ce_exchange", "nasdaq")))
            merged[sym] = s

    for s in new_stocks:
        merged[s["symbol"]] = s

    ranked = select_and_rank_stocks(list(merged.values()), session)
    return translate_stock_news(ranked)


def _safe_series(df, col_name):
    col = df[col_name]
    if hasattr(col, "ndim") and col.ndim > 1:
        col = col.iloc[:, 0]
    return col.dropna()


def _parse_history_start_ny(h):
    ts = h.get("scanned_ts")
    if ts:
        try:
            return datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(NY_TZ)
        except Exception:
            pass
    d_str = str(h.get("date") or "").strip()
    t_str = str(h.get("scanned_at") or "").strip().upper()
    if d_str and t_str:
        try:
            dt_ksa = datetime.strptime(f"{d_str} {t_str}", "%Y-%m-%d %I:%M %p").replace(tzinfo=KSA_TZ)
            return dt_ksa.astimezone(NY_TZ)
        except Exception:
            pass
    return None


def register_new_signals(history, qualified_stocks, today_str, session_code="regular"):
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []
    if session_code == "closed":
        return history

    existing_keys = {(h["symbol"], h.get("ny_date") or h.get("date")) for h in history}
    now_ts = int(datetime.now(timezone.utc).timestamp())

    for s in qualified_stocks:
        key = (s["symbol"], ny_today)
        if key not in existing_keys:
            base = round(float(s["price"]), 3)
            is_mom = s.get("track") == "momentum"
            stop_mult = 0.90 if is_mom else 0.92
            history.insert(0, {
                "symbol": s["symbol"],
                "track": s["track"],
                "date": today_str,
                "ny_date": ny_today,
                "scanned_at": s["scanned_at"],
                "scanned_ts": now_ts,
                "signal_price": base,
                "entry": s["entry"],
                "stop": round(base * stop_mult, 3),
                "target10": round(base * 1.10, 3),
                "target20": round(base * 1.20, 3),
                "target30": round(base * 1.30, 3),
                "current_price": base,
                "change_pct": 0.0,
                "max_pct": 0.0,
                "status": "نشط",
                "closed": False
            })
            existing_keys.add(key)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    return [h for h in history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]


def update_history(history, qualified_stocks, today_str, session_code="regular"):
    """تحديث سجل مستوانا بالاعتماد على شموع Polygon 5m المدمجة + السعر الفوري من Finviz Elite"""
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []

    history = [
        h for h in history
        if (h.get("ny_date") or h.get("date") or "") >= PERF_START_DATE
    ]

    if qualified_stocks:
        history = register_new_signals(history, qualified_stocks, today_str, session_code)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    history = [h for h in history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]

    open_syms = list({h["symbol"] for h in history if not h.get("closed")})
    fv_live = fetch_finviz_batch_quotes(open_syms, session_code=session_code) if (FINVIZ_KEY and open_syms) else {}

    for h in history:
        is_momentum = h.get("track") == "momentum"
        stop_mult = 0.90 if is_momentum else 0.92
        stop_pct_limit = -10.0 if is_momentum else -8.0

        base = float(h.get("signal_price") or h.get("entry") or 0)
        if base <= 0:
            base = 1.0

        t10 = round(base * 1.10, 3)
        t20 = round(base * 1.20, 3)
        t30 = round(base * 1.30, 3)
        stop = round(base * stop_mult, 3)
        h["target10"] = t10
        h["target20"] = t20
        h["target30"] = t30
        h["stop"] = stop

        if h.get("status") == "حقق الهدف":
            h["status"] = "حقق هدف 30%" if (h.get("max_pct") or 0) >= 30.0 else "حقق هدف 20%"

        sig_date = h.get("date", today_str)
        sig_ny_date = h.get("ny_date") or sig_date
        h["ny_date"] = sig_ny_date

        session_ended = (sig_ny_date < ny_today) or (sig_ny_date == ny_today and ny_mins >= 1200)
        try:
            days_elapsed = (datetime.strptime(ny_today, "%Y-%m-%d") - datetime.strptime(sig_ny_date, "%Y-%m-%d")).days
        except Exception:
            days_elapsed = 0
        pivot_expired = (not is_momentum) and (days_elapsed >= PIVOT_MAX_HOLD_DAYS)

        if h.get("closed"):
            if h.get("status") == "نشط":
                h["status"] = "محايد (انتهى اليوم)" if is_momentum else "محايد (انتهت المدة)"
            continue

        prev_status = h.get("status", "نشط")
        hit_30 = prev_status == "حقق هدف 30%"
        hit_20 = prev_status in ("حقق هدف 20%", "حقق هدف 30%")
        hit_10 = prev_status in ("حقق هدف 10%", "حقق هدف 20%", "حقق هدف 30%")
        hit_stop = False
        locked_10_breakeven = False

        start_ny = _parse_history_start_ny(h)

        try:
            live_tick = None
            if session_code != "closed" and h["symbol"] in fv_live and fv_live[h["symbol"]].get("price"):
                live_tick = round(float(fv_live[h["symbol"]]["price"]), 3)

            curr = live_tick if live_tick else float(h.get("current_price") or base)
            to_day_q = sig_ny_date if is_momentum else ny_today
            merged_5m = fetch_merged_intraday_5m(h["symbol"], sig_ny_date, to_day_q, yf_period="5d")

            post_bars = []
            for r in merged_5m:
                r_dt = r["dt_ny"]
                r_day = r_dt.strftime("%Y-%m-%d")
                if is_momentum and r_day != sig_ny_date:
                    continue
                if not is_momentum and r_day < sig_ny_date:
                    continue
                if start_ny is not None and r_dt < start_ny:
                    continue
                post_bars.append(r)

            # إلحاق السعر الفوري اللحظي من Finviz Elite كآخر نقطة فحص لتجاوز تأخير الـ 15 دقيقة في Polygon Starter
            if live_tick and live_tick > 0:
                post_bars.append({
                    "open": live_tick,
                    "high": live_tick,
                    "low": live_tick,
                    "close": live_tick
                })

            high_win = curr
            if post_bars:
                curr = round(float(post_bars[-1]["close"]), 3)
                for b in post_bars:
                    bh = round(float(b["high"]), 3)
                    bl = round(float(b["low"]), 3)
                    high_win = max(high_win, bh)

                    if not hit_10:
                        if bl <= stop:
                            hit_stop = True
                            curr = round(min(float(b["close"]), stop), 3)
                            break
                        if bh >= t30:
                            hit_30 = hit_20 = hit_10 = True
                            break
                        if bh >= t20:
                            hit_20 = hit_10 = True
                        elif bh >= t10:
                            hit_10 = True
                    else:
                        if bh >= t30:
                            hit_30 = hit_20 = True
                            break
                        if bh >= t20:
                            hit_20 = True
                        if not hit_20 and bl <= base:
                            locked_10_breakeven = True
                            break

            h["current_price"] = curr
            h["change_pct"] = round(((curr - base) / base) * 100, 1)
            win_max_pct = round(((high_win - base) / base) * 100, 1)
            if not hit_stop:
                h["max_pct"] = max(float(h.get("max_pct") or 0.0), win_max_pct)
            else:
                h["max_pct"] = max(float(h.get("max_pct") or 0.0), 0.0)

            if hit_30 or (not hit_stop and h["max_pct"] >= 30.0):
                h["status"] = "حقق هدف 30%"
                h["closed"] = True
            elif hit_20 or (not hit_stop and h["max_pct"] >= 20.0):
                h["status"] = "حقق هدف 20%"
                h["closed"] = True
            elif hit_stop:
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            elif hit_10 or h["max_pct"] >= 10.0:
                h["status"] = "حقق هدف 10%"
                if locked_10_breakeven or (is_momentum and session_ended) or pivot_expired:
                    h["closed"] = True
            elif curr <= stop or h["change_pct"] <= stop_pct_limit:
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            else:
                if is_momentum and session_ended:
                    h["status"] = "محايد (انتهى اليوم)"
                    h["closed"] = True
                elif pivot_expired:
                    h["status"] = "محايد (انتهت المدة)"
                    h["closed"] = True
                else:
                    h["status"] = "نشط"
        except Exception:
            if is_momentum and session_ended and not hit_10:
                h["status"] = "محايد (انتهى اليوم)"
                h["closed"] = True
            elif pivot_expired and not hit_10:
                h["status"] = "محايد (انتهت المدة)"
                h["closed"] = True
            continue
    return history


def fetch_candidates(session):
    print(f"[SESSION] Active market session: {session['label']}")
    res = get_candidate_list(session)
    if not res:
        return []

    valid_items = {}
    for item in res:
        if not isinstance(item, dict):
            continue
        desc = f"{item.get('sector','')} {item.get('industry','')} {item.get('companyName','')}".lower()
        if any(k in desc for k in EXCLUDED_KEYWORDS):
            continue
        sym = item.get("symbol")
        if sym:
            valid_items[sym] = item

    symbols = list(valid_items.keys())
    if not symbols:
        return []

    load_ibkr_short_data()
    ext_snap = fetch_extended_hours_snapshot(symbols, session["code"])

    batch_df = None
    single_mode = len(symbols) == 1
    try:
        batch_df = yf.download(
            tickers=symbols if not single_mode else symbols[0],
            period="6mo",
            interval="1d",
            group_by="ticker",
            prepost=True,
            threads=True,
            progress=False
        )
    except Exception as e:
        print(f"[YF] Batch download error: {e}")

    stocks = []
    scan_time = now_ksa().strftime("%I:%M %p")
    ny_now_scan = datetime.now(NY_TZ)
    ny_mins_scan = ny_now_scan.hour * 60 + ny_now_scan.minute
    block_late_momentum = (session["code"] == "regular" and ny_mins_scan >= 870)
    if block_late_momentum:
        print("[TIME FILTER] Blocking new momentum signals after 2:30 PM NY (10:30 PM KSA)")

    for sym, item in valid_items.items():
        try:
            df = extract_symbol_df(batch_df, sym, single_mode=single_mode)
            if df is None or df.empty or len(df) < 15:
                continue

            close = df["Close"].dropna()
            low_s = df["Low"].dropna()
            vol_s = df["Volume"].dropna()

            hist_last = float(close.iloc[-1])
            prev_close = float(close.iloc[-2]) if len(close) >= 2 else hist_last

            if sym in ext_snap:
                price = round(ext_snap[sym]["price"], 3)
                day_change_pct = ext_snap[sym]["pct"]
                curr_vol = max(float(ext_snap[sym]["vol"] or 0.0), float(item.get("live_vol") or 0.0)) if session["code"] != "pre" else float(ext_snap[sym]["vol"] or item.get("live_vol") or 0.0)
            else:
                live_prc = item.get("live_price")
                price = round(float(live_prc if live_prc else hist_last), 3)
                live_pct = item.get("live_pct")
                if live_pct is not None and live_pct != 0:
                    day_change_pct = float(live_pct)
                else:
                    day_change_pct = ((price - prev_close) / prev_close * 100) if prev_close > 0 else 0.0
                live_vol = item.get("live_vol")
                hist_vol = float(vol_s.iloc[-1]) if not vol_s.empty else 0.0
                curr_vol = float(live_vol if (live_vol and live_vol > hist_vol) else hist_vol)

            if price < MIN_STOCK_PRICE or price > MAX_STOCK_PRICE:
                continue

            avg_vol10 = float(vol_s.tail(10).mean()) if len(vol_s) >= 10 else curr_vol
            rvol = (curr_vol / avg_vol10) if avg_vol10 > 0 else (item.get("rvol_fv") or 1.0)

            close_live = close.copy()
            close_live.iloc[-1] = price
            rsi = calc_rsi(close_live)
            if rsi is None:
                continue
            macd_bull = calc_macd_bullish(close_live)
            ma20 = round(float(close_live.rolling(20).mean().iloc[-1]), 3) if len(close_live) >= 20 else price
            vwap = calc_vwap(df)
            has_candle_confirm, candle_signals = analyze_candle_behavior(df)

            track, status = None, ""

            if not block_late_momentum:
                if session["min_spike_pct"] <= day_change_pct <= 50.0 and curr_vol >= session["min_spike_vol"]:
                    track = "momentum"
                    status = f"انفجار زخم (+{day_change_pct:.0f}%)"
                elif 50.0 < day_change_pct <= 130.0 and curr_vol >= (session["min_spike_vol"] * 1.5):
                    track = "momentum"
                    status = f"زخم ممتد (+{day_change_pct:.0f}%)"
                elif (
                    rsi >= 52 and price >= ma20
                    and rvol >= session["min_rvol"]
                    and curr_vol >= session["min_reg_vol"]
                    and 2.0 <= day_change_pct < session["min_spike_pct"]
                ):
                    track = "momentum"
                    status = "زخم نشط"

            if track is None and price < ma20 and (has_candle_confirm or macd_bull):
                sigs = list(candle_signals)
                if macd_bull:
                    sigs.append("تباطؤ MACD")
                tag = f" ({' + '.join(sigs)})" if sigs else ""

                if 14 <= rsi < 23:
                    track = "pivot"
                    status = f"تطرف بيعي حاد{tag}"
                elif 23 <= rsi <= 30:
                    track = "pivot"
                    status = f"ارتكاز كلاسيكي{tag}"
                elif 30 < rsi <= 38:
                    track = "pivot"
                    status = f"إعادة اختبار دعم{tag}"

            if track is None:
                continue

            float_num = get_float_num(sym, item.get("marketCap"), price)
            if not is_float_allowed(track, float_num):
                continue

            float_rotation = round(curr_vol / float_num, 2) if (float_num and float_num > 0) else 0.0
            r1, breakdown_head = find_resistances_and_breakdown(df, price)
            is_runner, best_spike = check_former_runner(df)

            float_str = format_shares(float_num)
            vol_str = format_shares(curr_vol)
            recent_low = float(low_s.tail(2).min())
            if track == "pivot":
                entry = round(max(recent_low * 0.995, price * 0.96), 3)
            elif day_change_pct > 50.0 and vwap and vwap < price:
                entry = round(max(vwap, price * 0.92), 3)
            else:
                entry = round(price * 0.98, 3)
            stop_mult = 0.90 if track == "momentum" else 0.92
            stop = round(entry * stop_mult, 3)
            t10 = round(entry * 1.10, 3)
            t20 = round(entry * 1.20, 3)
            t30 = round(entry * 1.30, 3)
            exchange = str(item.get("exchangeShortName") or "nasdaq").lower()
            ce_exch = "nyseamerican" if ("amex" in exchange or "ase" in exchange) else "nasdaq"
            short_info = get_short_info(sym, ce_exch)

            stock_news = fetch_stock_news(sym, translate=False)
            red_flag = has_recent_red_flag(stock_news)
            if red_flag:
                status = f"{status} 🚨 خطر تخفيف/إفلاس"

            stock_obj = {
                "symbol": sym, "name": item.get("companyName", ""), "price": price,
                "track": track, "status": status, "session": session["code"],
                "rsi": rsi, "ma20": ma20, "vwap": vwap, "macd_bullish": macd_bull,
                "red_flag": red_flag,
                "float": float_str, "volume": vol_str, "float_rotation": float_rotation,
                "r1": r1, "breakdown_head": breakdown_head,
                "former_runner": is_runner, "max_spike": best_spike,
                "ce_exchange": ce_exch,
                "entry": entry, "stop": stop, "target10": t10, "target20": t20, "target30": t30,
                "sector": item.get("industry", "غير محدد"), "scanned_at": scan_time,
                "news": stock_news
            }
            stock_obj.update(short_info)
            stocks.append(stock_obj)
        except Exception:
            continue

    pool = pre_rank_pool(stocks, max_mom=12, max_piv=6)
    pool = enrich_with_intraday_vwap(pool)

    filtered_pool = []
    for s in pool:
        if s.get("track") == "momentum":
            # تدقيق إضافي للفلوت عبر Polygon Free Float API للنخبة المرشحة إن توفر
            if POLYGON_KEY:
                poly_ff = polygon_get("/stocks/vX/float", {"ticker": s["symbol"], "limit": 1}, timeout=6).get("results")
                if isinstance(poly_ff, list) and poly_ff and parse_num(poly_ff[0].get("free_float")):
                    exact_ff = float(parse_num(poly_ff[0]["free_float"]))
                    FLOAT_CACHE[s["symbol"]] = exact_ff
                    s["float"] = format_shares(exact_ff)
                    if not is_float_allowed("momentum", exact_ff):
                        continue
            if s.get("last_5m_green") is False:
                print(f"[CANDLE FILTER] Dropped red 5m dumping candle for momentum {s['symbol']}")
                continue
            if s.get("vwap") and s["vwap"] > 0:
                dist_pct = ((s["price"] - s["vwap"]) / s["vwap"]) * 100.0
                if s["price"] < s["vwap"] or dist_pct > 15.0:
                    print(f"[VWAP FILTER] Dropped extended/weak momentum {s['symbol']} (price={s['price']}, vwap={s['vwap']}, dist={dist_pct:.1f}%)")
                    continue
        filtered_pool.append(s)

    selected = select_and_rank_stocks(filtered_pool, session)
    selected = translate_stock_news(selected)

    mom_c = sum(1 for s in selected if s["track"] == "momentum")
    piv_c = sum(1 for s in selected if s["track"] == "pivot")
    print(f"[SCANNER] Selected {len(selected)} top stocks (Momentum: {mom_c}, Pivot: {piv_c})")
    return selected


if __name__ == "__main__":
    t_ksa = now_ksa()
    today_str = t_ksa.strftime("%Y-%m-%d")
    session = get_market_session()
    updated_str = f"{t_ksa.strftime('%Y-%m-%d | %I:%M %p')} بتوقيت السعودية ({session['label']})"

    old_data = load_existing_data()
    ny_today_str = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    old_ny_date = old_data.get("ny_date") or old_data.get("date")

    history = update_history(old_data.get("history", []), [], today_str, session["code"])
    closed_today_syms = {
        h["symbol"] for h in history
        if h.get("closed") and (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
    }

    new_stocks = [s for s in fetch_candidates(session) if s["symbol"] not in closed_today_syms]

    if old_ny_date == ny_today_str and session["code"] != "closed":
        prev_stocks = [
            x for x in old_data.get("stocks", [])
            if x.get("track") != "momentum" and x["symbol"] not in closed_today_syms
        ]
        stocks = merge_daily_stocks(prev_stocks, new_stocks, session)
    else:
        stocks = new_stocks

    stocks = [s for s in stocks if s["symbol"] not in closed_today_syms][:8]
    history = register_new_signals(history, stocks, today_str, session["code"])

    news = fetch_market_news()
    ipos = fetch_nasdaq_ipos()
    earnings = fetch_earnings_calendar()

    output = {
        "date": today_str, "ny_date": ny_today_str, "updated_at": updated_str, "session": session["label"],
        "stocks": stocks, "news": news, "history": history, "ipos": ipos, "earnings": earnings
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Saved ({today_str} - {session['label']}): {len(stocks)} stocks, {len(news)} market news, {len(history)} history.")