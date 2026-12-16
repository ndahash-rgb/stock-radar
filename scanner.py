# Stock Radar Scanner — Loss-Protection, Smart Timing, +6% Breakeven & 8/Day Cap Edition (v7)
import os
import re
import io
import csv
import time
import json
import html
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
TV_SCAN_URL = "https://scanner.tradingview.com/america/scan"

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

PERF_START_DATE = "2026-12-17"  # تصفير مستوانا وبدء الرصد النظيف من بري-ماركت الخميس 2026-12-17 (12:00 ظهراً بتوقيت السعودية)
HISTORY_RETENTION_DAYS = 90
MAX_HISTORY_ITEMS = 500
PIVOT_MAX_HOLD_DAYS = 7

# حدود الحماية الصارمة للعدد (3 زخم + 3 ارتكاز = 6 كحد أقصى) ومنع الأسهم الطائرة ومصائد التصريف
MAX_FLOAT_PIVOT = 55_000_000
MAX_FLOAT_MOMENTUM = 35_000_000
MIN_PRICE_MOMENTUM = 0.40
MAX_PRICE_MOMENTUM = 15.0
MIN_PRICE_PIVOT = 0.40
MAX_PRICE_PIVOT = 10.0

MAX_RADAR_TOTAL = 6
MAX_RADAR_MOMENTUM = 3
MAX_RADAR_PIVOT = 3
STABILITY_MARGIN = 5.0               # هامش الاستقرار: لا يُستبدل سهم الرادار السليم إلا ببديل يتفوق عليه بـ 5 نقاط فأكثر

# حدود الضبط اليومي وجودة الإشارات وتأمين الربح المبكر (حماية المحفظة من الإفراط والانعكاس)
MAX_DAILY_HISTORY_TRADES = 8         # سقف صفقات «مستوانا» في اليوم الواحد (لأعلى الإشارات تقييماً فقط)
MAX_DAILY_MOMENTUM_TRADES = 5        # حد أقصى لصفقات الزخم المسجلة يومياً في مستوانا
MAX_DAILY_PIVOT_TRADES = 4           # حد أقصى لصفقات الارتكاز المسجلة يومياً في مستوانا
MIN_RADAR_SCORE = 56.0               # الحد الأدنى لظهور السهم في تبويب الرادار
MIN_HISTORY_SCORE = 60.0             # الحد الأدنى لاعتماد الصفقة في سجل مستوانا
BREAKEVEN_TRIGGER_PCT = 6.0          # نقل الوقف تلقائياً إلى نقطة الدخول (0% خسارة) بمجرد وصول السهم +6%

# فصل نظيف لنطاقات RSI (14) بين المسارين لمنع ارتدادات الترند الهابط في الزخم وانهيارات التخفيف في الارتكاز
MIN_MOMENTUM_RSI = 48.0              # منع أسهم الاتجاه الهابط المكسور (مثل RSI 38) من دخول مسار الزخم
MAX_MOMENTUM_RSI = 70.0              # استبعاد الأسهم المتشبعة شرائياً (RSI > 70)
MIN_PIVOT_RSI = 12.0                 # أرضية صلبة للارتكاز لمنع انهيارات الشطب/التخفيف الشاذة (مثل RSI < 12)
MAX_PIVOT_RSI = 42.0                 # سقف منطقة الارتكاز وإعادة الاختبار

# دروع الحماية من الأسهم التي طارت ومصائد التصريف (Anti-FOMO / Anti-Backside Dump Shields)
MAX_MOMENTUM_GAIN_PCT = 32.0         # استبعاد أي سهم طار فوق +32% اليوم نهائياً
MAX_INTRADAY_HIGH_SPIKE_PCT = 38.0   # استبعاد أي سهم سبق له الطيران فوق +38% خلال الجلسة ثم تراجع
MAX_DRAWDOWN_FROM_HIGH_PCT = 8.5     # استبعاد أي سهم هبط أكثر من 8.5% من قمة اليوم (بداية موجة خلفية هابطة)
MAX_VWAP_EXTENSION_PCT = 13.0        # استبعاد أي سهم مبتعد أكثر من 13% فوق الـ VWAP اللحظي
MAX_3DAY_RUNUP_PCT = 42.0            # استبعاد الأسهم المتضخمة بأكثر من +42% خلال آخر 3 أيام

FLOAT_CACHE = {}
REAL_FLOAT_CONFIRMED = set()  # يميز الفلوت الحر الحقيقي عن إجمالي الأسهم القائمة (Outstanding)
HARD_DISQUALIFIED_SYMS = set()  # الأسهم التي كسرت شروط الأمان في المسحة الحالية لمنع بقائها من المسحة السابقة
IBKR_SHORT_MAP = {}
IBKR_LOADED = False
_LAST_FINVIZ_TS = 0.0

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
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

    # Pre-market: 04:00 (240) -> 09:30 (570)
    # Regular:    09:30 (570) -> 16:00 (960)
    # After-hours:16:00 (960) -> 20:00 (1200)
    if not is_weekend and 240 <= mins < 570:
        return {
            "code": "pre",
            "label": "بري-ماركت (Pre-Market)",
            "min_spike_pct": 5.5,
            "min_spike_vol": 12_000,
            "min_reg_vol": 20_000,
            "min_rvol": 1.05,
            "max_momentum": MAX_RADAR_MOMENTUM,
            "max_pivot": MAX_RADAR_PIVOT
        }
    elif not is_weekend and 570 <= mins < 960:
        return {
            "code": "regular",
            "label": "السوق الرسمي (Regular)",
            "min_spike_pct": 8.0,
            "min_spike_vol": 65_000,
            "min_reg_vol": 95_000,
            "min_rvol": 1.25,
            "max_momentum": MAX_RADAR_MOMENTUM,
            "max_pivot": MAX_RADAR_PIVOT
        }
    elif not is_weekend and 960 <= mins < 1200:
        return {
            "code": "after",
            "label": "أفتر-آورز (After-Hours)",
            "min_spike_pct": 5.0,
            "min_spike_vol": 12_000,
            "min_reg_vol": 20_000,
            "min_rvol": 1.05,
            "max_momentum": MAX_RADAR_MOMENTUM,
            "max_pivot": MAX_RADAR_PIVOT
        }
    else:
        return {
            "code": "closed",
            "label": "السوق مغلق (إعداد للجلسة القادمة)",
            "min_spike_pct": 8.0,
            "min_spike_vol": 65_000,
            "min_reg_vol": 95_000,
            "min_rvol": 1.25,
            "max_momentum": MAX_RADAR_MOMENTUM,
            "max_pivot": MAX_RADAR_PIVOT
        }


def is_clean_common_ticker(sym):
    """التحقق من أن الرمز سهم عادي وليس Warrant أو Rights أو Preferred"""
    if not sym:
        return False
    s = str(sym).strip().upper()
    if not s or len(s) > 5 or "." in s or "^" in s or "/" in s or "-" in s:
        return False
    # استبعاد رموز الوارنت والحقوق التي تنتهي عادةً بـ W أو R أو U وتكون من 5 حروف (مع استثناء الأسهم المعروفة مثل SKILL)
    if len(s) == 5 and s.endswith(("W", "R", "U")) and s not in ("SKILL", "GOOGL", "INTEL"):
        return False
    return True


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
                return {}
        except Exception as e:
            print(f"[POLYGON] Error ({base}{path}): {e}")
            continue
    return {}


def finviz_fetch_csv(params, url=FINVIZ_EXPORT_URL, timeout=20):
    """سحب ملف CSV فوري من Finviz Elite باستخدام العروض القياسية المستقرة (v=111/131/141/171)"""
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
    for c in candidates:
        if c in row and row[c] != "":
            return row[c]
    lower_map = {k.lower(): v for k, v in row.items()}
    for c in candidates:
        cl = c.lower()
        if cl in lower_map and lower_map[cl] != "":
            return lower_map[cl]
    return ""


def cache_real_float(sym, float_val, is_confirmed_free_float=True):
    if not sym or not float_val or float_val <= 0:
        return
    s = sym.strip().upper()
    if is_confirmed_free_float or s not in REAL_FLOAT_CONFIRMED:
        FLOAT_CACHE[s] = float(float_val)
    if is_confirmed_free_float:
        REAL_FLOAT_CONFIRMED.add(s)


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
    """جلب الفلوت الحر الحقيقي من كاش Finviz/TradingView، ثم Polygon Free Float API، دون خلطه مع Outstanding"""
    if not symbol or symbol == "N/A":
        return None
    sym = symbol.strip().upper()
    if sym in REAL_FLOAT_CONFIRMED and FLOAT_CACHE.get(sym):
        return FLOAT_CACHE[sym]

    # 1. Polygon / Massive Free Float endpoint (/stocks/vX/float)
    if POLYGON_KEY:
        data = polygon_get("/stocks/vX/float", {"ticker": sym, "limit": 1}, timeout=7)
        results = data.get("results")
        if isinstance(results, list) and results:
            ff = parse_num(results[0].get("free_float"))
            if ff and ff > 0:
                cache_real_float(sym, float(ff), is_confirmed_free_float=True)
                return float(ff)

    # 2. Finviz Elite Ownership view (v=131) single ticker lookup
    if FINVIZ_KEY and sym not in FLOAT_CACHE:
        rows = finviz_fetch_csv({"v": "131", "t": sym}, timeout=9)
        if rows:
            flt = parse_finviz_large_num(_fv_pick(rows[0], "Float", "Shares Float"), default_mult=1e6)
            out_sh = parse_finviz_large_num(_fv_pick(rows[0], "Outstanding", "Shares Outstanding"), default_mult=1e6)
            if flt and flt > 0:
                cache_real_float(sym, flt, is_confirmed_free_float=True)
                return float(flt)
            elif out_sh and out_sh > 0:
                cache_real_float(sym, out_sh, is_confirmed_free_float=False)

    if sym in FLOAT_CACHE and FLOAT_CACHE[sym] is not None:
        return FLOAT_CACHE[sym]

    # 3. تقدير احتياطي للعرض فقط (لا يُستخدم لإقصاء السهم كفلوت ضخم لأنه يمثل Outstanding)
    est_val = None
    if POLYGON_KEY:
        ov = polygon_get(f"/v3/reference/tickers/{sym}", timeout=7).get("results") or {}
        sh_out = parse_num(ov.get("share_class_shares_outstanding") or ov.get("weighted_shares_outstanding"))
        if sh_out and sh_out > 0:
            est_val = float(sh_out)

    if est_val is None and fallback_mcap and fallback_price:
        try:
            mcap = float(fallback_mcap)
            prc = float(fallback_price)
            if mcap > 0 and prc > 0:
                est_val = mcap / prc
        except Exception:
            pass

    if est_val:
        cache_real_float(sym, est_val, is_confirmed_free_float=False)
    return est_val


def get_float_shares(symbol, fallback_mcap=None, fallback_price=None):
    return format_shares(get_float_num(symbol, fallback_mcap, fallback_price))


def is_float_allowed(track, float_num, symbol=None):
    """فحص سقف الفلوت: لا نقصي إدراجاً حديثاً مثل MB أو HCAI إذا كان الرقم المتاح هو Outstanding وليس Free Float المؤكد"""
    if float_num is None:
        return True
    if symbol and symbol.upper() not in REAL_FLOAT_CONFIRMED:
        # إذا لم يتوفر رقم الفلوت الحر المؤكد وكان الرقم مجرد إجمالي الأسهم القائمة، نسمح بمروره حتى 120M
        return float_num <= 120_000_000
    limit = MAX_FLOAT_PIVOT if track == "pivot" else MAX_FLOAT_MOMENTUM
    return float_num <= limit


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
    if df is None or df.empty:
        return None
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
    """سحب الشموع اليومية من Polygon حتى للإدراجات الحديثة جداً (ولو يوم واحد)"""
    if not POLYGON_KEY or not symbol:
        return None
    ny_today = datetime.now(NY_TZ)
    from_str = (ny_today - timedelta(days=days_back)).strftime("%Y-%m-%d")
    to_str = ny_today.strftime("%Y-%m-%d")
    path = f"/v2/aggs/ticker/{symbol}/range/1/day/{from_str}/{to_str}"
    data = polygon_get(path, {"adjusted": "true", "sort": "asc", "limit": 250}, timeout=11)
    results = data.get("results") or []
    if not results:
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
    if not rows:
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
    """ضبط الدخول الآمن فوق الـ VWAP مباشرةً واستبعاد أي سهم طار أو كسر الـ VWAP"""
    if s.get("track") != "momentum" or not true_vwap or true_vwap <= 0:
        return
    price = float(s.get("price") or 0)
    if price <= 0:
        return
    dist_pct = ((price - true_vwap) / true_vwap) * 100.0
    # في الزخم نشترط الثبات الفعلي أعلى الـ VWAP (بهامش تلامس لا يتجاوز -0.4% فقط) وعدم التمدد فوق +13%
    if dist_pct > MAX_VWAP_EXTENSION_PCT or dist_pct < -0.4:
        s["overextended_or_broken"] = True
        return

    s["overextended_or_broken"] = False
    new_entry = round(min(price, max(true_vwap, price * 0.985)), 3) if dist_pct <= 4.0 else round(price * 0.98, 3)
    s["entry"] = new_entry
    s["stop"] = round(new_entry * 0.90, 3)
    s["target10"] = round(new_entry * 1.10, 3)
    s["target20"] = round(new_entry * 1.20, 3)
    s["target30"] = round(new_entry * 1.30, 3)


def enrich_with_intraday_vwap(stocks):
    """حساب الـ VWAP اللحظي وفحص التماسك على فريم 5 دقائق لكلا المسارين (منع الدخول أثناء الشموع البيعية النشطة)"""
    if not stocks:
        return stocks

    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")

    for s in stocks:
        sym = s["symbol"]
        is_closed_sess = (s.get("session") == "closed")
        try:
            bars = fetch_merged_intraday_5m(sym, from_str, today_ny_str, yf_period="2d")
            if not bars:
                continue
            today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str]
            if not today_bars:
                last_day = bars[-1]["dt_ny"].strftime("%Y-%m-%d")
                today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == last_day]

            if (s.get("rsi") is None or s.get("rsi") == "—") and len(bars) > 15:
                intra_closes = pd.Series([float(b["close"]) for b in bars])
                s["rsi"] = calc_rsi(intra_closes, 14)

            tot_vol = sum(b["volume"] for b in today_bars if b["volume"] > 0)
            if tot_vol > 0:
                tp_vol = 0.0
                for b in today_bars:
                    if b["volume"] > 0:
                        bar_tp = b["vw"] if (b.get("vw") and b["vw"] > 0) else ((b["high"] + b["low"] + b["close"]) / 3.0)
                        tp_vol += bar_tp * b["volume"]
                true_vwap = round(tp_vol / tot_vol, 3)
                s["vwap"] = true_vwap

                live_prc = float(s.get("price") or today_bars[-1]["close"])
                today_high = max(max(float(b["high"]) for b in today_bars), live_prc)
                today_low = min(min(float(b["low"]) for b in today_bars), live_prc)
                prev_c = float(s.get("prev_close_ref") or 0)

                intraday_peak_pct = (((today_high - prev_c) / prev_c) * 100.0) if prev_c > 0 else 0.0
                drawdown_from_high = (((today_high - live_prc) / today_high) * 100.0) if today_high > 0 else 0.0

                last_bar = today_bars[-1]
                bar_open = float(last_bar["open"] or last_bar["close"])
                bar_close = float(last_bar["close"])
                bar_high = float(last_bar["high"] or bar_close)
                bar_low = float(last_bar["low"] or bar_close)
                bar_rng = max(bar_high - bar_low, 1e-6)
                upper_wick_ratio = (bar_high - max(bar_open, bar_close)) / bar_rng

                prev_bar = today_bars[-2] if len(today_bars) >= 2 else last_bar
                prev_b_open = float(prev_bar["open"] or prev_bar["close"])
                prev_b_close = float(prev_bar["close"])
                two_red_5m = (len(today_bars) >= 2 and bar_close < bar_open and prev_b_close < prev_b_open)

                bar_drop_pct = ((bar_close - bar_open) / max(bar_open, 1e-6)) * 100.0
                live_drop_pct = ((live_prc - bar_open) / max(bar_open, 1e-6)) * 100.0
                is_shooting_star_dump = (upper_wick_ratio >= 0.58 and bar_close <= bar_open and ((bar_high - bar_low) / max(bar_low, 1e-6) * 100.0) >= 3.5)

                if s.get("track") == "momentum":
                    # الزخم: منع الدخول على شمعة 5 دقائق بيعية أو كسر للـ VWAP أو تراجع خلفي > 8.5% من القمة
                    active_5m_selling = (not is_closed_sess) and (
                        bar_drop_pct <= -0.7
                        or live_drop_pct <= -0.9
                        or live_prc < bar_close * 0.993
                        or (two_red_5m and live_prc <= bar_open)
                    )
                    s["last_5m_dump"] = (
                        active_5m_selling
                        or is_shooting_star_dump
                        or (intraday_peak_pct > MAX_INTRADAY_HIGH_SPIKE_PCT)
                        or (drawdown_from_high > MAX_DRAWDOWN_FROM_HIGH_PCT)
                    )
                    _recalc_momentum_levels_after_vwap(s, true_vwap)
                else:
                    # الارتكاز: اشتراط توقف النزيف لحظياً على فريم 5 دقائق (شمعة خضراء/دوجي أو تماسك قرب VWAP وارتداد عن قاع اليوم)
                    if not is_closed_sess:
                        at_dead_low = (today_high > today_low * 1.01) and (live_prc <= today_low * 1.004)
                        green_or_doji_5m = (bar_close >= bar_open * 0.998) and (live_prc >= bar_open * 0.997)
                        holding_near_vwap = (true_vwap > 0) and (live_prc >= true_vwap * 0.990) and (bar_drop_pct > -0.8)
                        bleeding_5m = (
                            bar_drop_pct <= -1.2
                            or live_drop_pct <= -1.4
                            or (two_red_5m and live_prc <= bar_close)
                            or (true_vwap > 0 and live_prc < true_vwap * 0.968 and bar_close <= bar_open)
                            or at_dead_low
                        )
                        s["pivot_intraday_bleeding"] = bool(bleeding_5m or not (green_or_doji_5m or holding_near_vwap))
        except Exception as e:
            print(f"[INTRADAY VWAP] Error ({sym}): {e}")
            continue
    return stocks


def find_resistances_and_breakdown(df, current_price):
    if df is None or df.empty:
        return round(current_price * 1.15, 3), None
    try:
        sub = df.tail(30).dropna(subset=["Open", "High", "Low", "Close"])
        if len(sub) < 3:
            return round(current_price * 1.15, 3), None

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
        return round(current_price * 1.15, 3), None


def check_former_runner(df):
    if df is None or df.empty:
        return False, 0.0
    try:
        close = df["Close"].dropna()
        high = df["High"].dropna()
        if len(close) < 5:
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


def analyze_candle_behavior(df, live_price=None, live_vol=None):
    """فحص مرن لسلوك الشموع عند القاع مع دمج السعر اللحظي لالتقاط الارتداد أو التماسك مبكراً"""
    if df is None or df.empty or len(df) < 2:
        return False, []
    try:
        o = float(df["Open"].dropna().iloc[-1])
        h = float(df["High"].dropna().iloc[-1])
        l = float(df["Low"].dropna().iloc[-1])
        c = float(live_price) if (live_price and live_price > 0) else float(df["Close"].dropna().iloc[-1])
        h = max(h, c)
        l = min(l, c)
        prev_c = float(df["Close"].dropna().iloc[-2])

        vol_series = df["Volume"].dropna()
        curr_vol = float(live_vol) if (live_vol is not None and live_vol > 0) else float(vol_series.iloc[-1])
        avg_vol10 = float(vol_series.tail(10).mean()) if len(vol_series) >= 5 else curr_vol

        rng = max(h - l, 1e-6)
        body = abs(c - o)
        lower_wick = min(o, c) - l

        is_doji = (body / rng) <= 0.32
        is_hammer = (lower_wick / rng) >= 0.34 and (body / rng) <= 0.50
        is_green_bounce = (c > o) or (prev_c > 0 and c >= prev_c * 0.995)
        is_vol_dryup = avg_vol10 > 0 and curr_vol <= (avg_vol10 * 1.05)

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


def extract_symbol_df(batch_df, symbol, single_mode=False, min_bars=1):
    """استخراج الشموع اليومية مع السماح للإدراجات الحديثة (IPOs مثل MB و HCAI) بالمرور لمسار الزخم"""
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
                if len(sub) >= min_bars:
                    return sub
        except Exception:
            pass
    poly_df = fetch_polygon_daily_df(symbol)
    if poly_df is not None and len(poly_df) >= min_bars:
        return poly_df
    return None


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


_TRANSLATE_CACHE = {}


def _has_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", str(text or "")))


def translate_to_arabic(text):
    """ترجمة موثوقة للعربية عبر 4 مسارات احتياطية مع ترويسة متصفح كاملة والتحقق من وجود حروف عربية"""
    if not text:
        return ""
    src = str(text).strip()
    if not src or _has_arabic(src):
        return src
    if src in _TRANSLATE_CACHE:
        return _TRANSLATE_CACHE[src]

    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/html, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8"
    }

    # المسار 1: Google GTX API مع ترويسة متصفح كاملة
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": src},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, list) and payload and isinstance(payload[0], list):
                translated = "".join(str(p[0]) for p in payload[0] if isinstance(p, list) and p and p[0]).strip()
                if translated and _has_arabic(translated):
                    _TRANSLATE_CACHE[src] = translated
                    return translated
    except Exception:
        pass

    # المسار 2: Google Chrome Extension Translate Endpoint (clients5)
    try:
        r = requests.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200:
            data = r.json()
            cand = ""
            if isinstance(data, list) and data:
                if isinstance(data[0], str):
                    cand = data[0].strip()
                elif isinstance(data[0], list) and data[0]:
                    cand = str(data[0][0]).strip()
            elif isinstance(data, dict) and data.get("sentences"):
                cand = "".join(str(x.get("trans") or "") for x in data["sentences"]).strip()
            if cand and _has_arabic(cand):
                _TRANSLATE_CACHE[src] = cand
                return cand
    except Exception:
        pass

    # المسار 3: صفحة Google Translate Mobile الخفيفة (نادراً جداً ما تُحظر من السيرفرات السحابية)
    try:
        r = requests.get(
            "https://translate.google.com/m",
            params={"sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200 and r.text:
            m = re.search(r'<div[^>]*class="result-container"[^>]*>(.*?)</div>', r.text, re.S)
            if m:
                cand = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
                if cand and _has_arabic(cand):
                    _TRANSLATE_CACHE[src] = cand
                    return cand
    except Exception:
        pass

    # المسار 4: MyMemory Translation API كخط دفاع رابع
    try:
        r = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": src[:480], "langpair": "en|ar"},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200:
            cand = str(((r.json() or {}).get("responseData") or {}).get("translatedText") or "").strip()
            if cand and _has_arabic(cand):
                _TRANSLATE_CACHE[src] = html.unescape(cand)
                return _TRANSLATE_CACHE[src]
    except Exception:
        pass

    return src


def translate_batch_to_arabic(texts):
    """ترجمة دفعة من العناوين بسرعة لتجنب حظر كثرة الطلبات (Rate Limiting) مع تدقيق فردي لأي عنوان متبقٍ"""
    if not texts:
        return []
    results = list(texts)
    pending_indices = []
    for idx, t in enumerate(texts):
        s = str(t or "").strip()
        if not s or _has_arabic(s):
            results[idx] = s
        elif s in _TRANSLATE_CACHE:
            results[idx] = _TRANSLATE_CACHE[s]
        else:
            pending_indices.append(idx)

    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8"
    }

    for start in range(0, len(pending_indices), 10):
        chunk_idx = pending_indices[start:start + 10]
        clean_lines = [re.sub(r"[\r\n]+", " ", str(texts[i]).strip()) for i in chunk_idx]
        joined = "\n".join(clean_lines)
        batch_ok = False
        try:
            r = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": joined},
                headers=headers,
                timeout=10
            )
            if r.status_code == 200:
                payload = r.json()
                if isinstance(payload, list) and payload and isinstance(payload[0], list):
                    full_tr = "".join(str(p[0]) for p in payload[0] if isinstance(p, list) and p and p[0])
                    split_tr = [line.strip() for line in full_tr.split("\n")]
                    if len(split_tr) == len(chunk_idx):
                        batch_ok = True
                        for pos, orig_i in enumerate(chunk_idx):
                            cand = split_tr[pos]
                            if cand and _has_arabic(cand):
                                _TRANSLATE_CACHE[str(texts[orig_i]).strip()] = cand
                                results[orig_i] = cand
                            else:
                                results[orig_i] = translate_to_arabic(texts[orig_i])
        except Exception:
            batch_ok = False

        if not batch_ok:
            for orig_i in chunk_idx:
                results[orig_i] = translate_to_arabic(texts[orig_i])

    return results


def translate_stock_news(stocks):
    """ضمان ترجمة جميع أخبار الأسهم المختارة إلى العربية (حتى للأسهم المرحّلة من مسحة سابقة)"""
    targets = []
    src_titles = []
    for s in (stocks or []):
        for n in (s.get("news") or []):
            n.pop("_translated", None)
            curr_title = str(n.get("title") or "").strip()
            en_title = str(n.get("title_en") or curr_title).strip()
            if en_title and not n.get("title_en"):
                n["title_en"] = en_title
            if en_title and not _has_arabic(curr_title):
                targets.append(n)
                src_titles.append(en_title)

    if targets:
        translated_list = translate_batch_to_arabic(src_titles)
        for n, tr in zip(targets, translated_list):
            if tr:
                n["title"] = tr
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


# ==================== REAL-TIME DISCOVERY ENGINES ====================

def fetch_tradingview_live_movers(session):
    """رصد لحظي بدون تأخير لمتصدري البري-ماركت (premarket_change) والأفتر-آورز (postmarket_change) والسوق الرسمي"""
    columns = [
        "name", "description", "exchange", "close", "change", "volume",
        "relative_volume_10d_calc", "market_cap_basic", "float_shares_outstanding",
        "RSI", "VWAP", "SMA20",
        "premarket_close", "premarket_change", "premarket_volume",
        "postmarket_close", "postmarket_change", "postmarket_volume",
        "sector", "gap"
    ]
    base_filters = [
        {"left": "exchange", "operation": "in_range", "right": ["NASDAQ", "NYSE", "AMEX"]},
        {"left": "is_primary", "operation": "equal", "right": True}
    ]

    queries = []
    scode = session["code"]
    if scode == "pre":
        queries.append((
            base_filters + [
                {"left": "premarket_close", "operation": "in_range", "right": [MIN_PRICE_MOMENTUM, MAX_PRICE_MOMENTUM]},
                {"left": "premarket_change", "operation": "in_range", "right": [4.0, MAX_MOMENTUM_GAIN_PCT]},
                {"left": "premarket_volume", "operation": "greater", "right": 12000}
            ],
            "premarket_volume", "desc", 90
        ))
    elif scode == "after":
        queries.append((
            base_filters + [
                {"left": "postmarket_close", "operation": "in_range", "right": [MIN_PRICE_MOMENTUM, MAX_PRICE_MOMENTUM]},
                {"left": "postmarket_change", "operation": "in_range", "right": [4.0, MAX_MOMENTUM_GAIN_PCT]},
                {"left": "postmarket_volume", "operation": "greater", "right": 12000}
            ],
            "postmarket_volume", "desc", 90
        ))
    else:
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_MOMENTUM, MAX_PRICE_MOMENTUM]},
                {"left": "change", "operation": "in_range", "right": [4.0, MAX_MOMENTUM_GAIN_PCT]},
                {"left": "volume", "operation": "greater", "right": 65000}
            ],
            "relative_volume_10d_calc", "desc", 100
        ))
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_MOMENTUM, MAX_PRICE_MOMENTUM]},
                {"left": "change", "operation": "in_range", "right": [2.5, 15.0]},
                {"left": "relative_volume_10d_calc", "operation": "greater", "right": 1.5},
                {"left": "volume", "operation": "greater", "right": 95000}
            ],
            "relative_volume_10d_calc", "desc", 70
        ))

    # استعلام مخصص لمرشحي الارتكاز (RSI بين 12 و 42) يعمل في السوق الرسمي أو الإغلاق فقط لتجنب ذيول البري-ماركت
    if scode in ("regular", "closed"):
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_PIVOT, MAX_PRICE_PIVOT]},
                {"left": "RSI", "operation": "in_range", "right": [MIN_PIVOT_RSI, MAX_PIVOT_RSI]},
                {"left": "volume", "operation": "greater", "right": 10000}
            ],
            "RSI", "asc", 80
        ))

    discovered = {}
    tv_headers = dict(BROWSER_HEADERS)
    tv_headers["Content-Type"] = "application/json"
    tv_headers["Origin"] = "https://www.tradingview.com"
    tv_headers["Referer"] = "https://www.tradingview.com/"

    for flt, sort_col, sort_dir, lim in queries:
        try:
            payload = {
                "filter": flt,
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"query": {"types": ["stock", "dr"]}, "tickers": []},
                "columns": columns,
                "sort": {"sortBy": sort_col, "sortOrder": sort_dir},
                "range": [0, lim]
            }
            r = requests.post(TV_SCAN_URL, json=payload, headers=tv_headers, timeout=12)
            if r.status_code != 200:
                continue
            rows = (r.json() or {}).get("data") or []
            for item in rows:
                d = item.get("d") or []
                if len(d) < len(columns):
                    continue
                sym = str(d[0] or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue

                mcap = parse_num(d[7])
                if mcap is not None and mcap > 650_000_000:
                    continue

                flt_sh = parse_num(d[8])
                if flt_sh and flt_sh > 0:
                    cache_real_float(sym, flt_sh, is_confirmed_free_float=True)

                reg_c = parse_num(d[3])
                reg_chg = parse_num(d[4]) or 0.0
                reg_vol = parse_num(d[5]) or 0.0
                rvol = parse_num(d[6])
                rsi_tv = parse_num(d[9])
                vwap_tv = parse_num(d[10])
                sma20_tv = parse_num(d[11])
                pm_c, pm_chg, pm_vol = parse_num(d[12]), parse_num(d[13]), parse_num(d[14])
                ah_c, ah_chg, ah_vol = parse_num(d[15]), parse_num(d[16]), parse_num(d[17])
                sector_tv = str(d[18] or "غير محدد")

                if scode == "pre" and pm_c and pm_c > 0:
                    live_p = pm_c
                    live_pct = pm_chg if pm_chg is not None else reg_chg
                    live_v = pm_vol if (pm_vol and pm_vol > 0) else reg_vol
                elif scode == "after" and ah_c and ah_c > 0:
                    live_p = ah_c
                    live_pct = ah_chg if ah_chg is not None else reg_chg
                    live_v = ah_vol if (ah_vol and ah_vol > 0) else reg_vol
                else:
                    live_p = reg_c
                    live_pct = reg_chg
                    live_v = reg_vol

                if not live_p or live_p < MIN_PRICE_MOMENTUM or live_p > MAX_PRICE_MOMENTUM:
                    continue

                if sym not in discovered or abs(live_pct or 0) > abs(discovered[sym].get("live_pct") or 0):
                    discovered[sym] = {
                        "symbol": sym,
                        "companyName": str(d[1] or sym),
                        "exchangeShortName": str(d[2] or "NASDAQ"),
                        "industry": sector_tv,
                        "sector": sector_tv,
                        "marketCap": mcap,
                        "float_num": flt_sh,
                        "live_price": round(float(live_p), 3),
                        "live_pct": round(float(live_pct or 0.0), 2),
                        "live_vol": float(live_v or 0.0),
                        "rvol_fv": rvol,
                        "rsi_fv": rsi_tv,
                        "vwap_hint": vwap_tv,
                        "sma20_hint": sma20_tv,
                        "rt_confirmed": True
                    }
        except Exception as e:
            print(f"[TV-SCAN] Error ({sort_col}): {e}")
            continue

    if discovered:
        print(f"[TV-SCAN-{scode.upper()}] Discovered {len(discovered)} real-time movers/pivots")
    return list(discovered.values())


def fetch_finviz_elite_candidates(session):
    """سحب مرشحي الزخم والارتكاز والفلوت الفوري من Finviz Elite عبر العروض القياسية الثابتة (v=111/131/141/171)"""
    if not FINVIZ_KEY:
        return []

    # سحب كل أسهم Small/Micro/Nano تحت 20$ باستخدام العروض القياسية لضمان ثبات أسماء الأعمدة 100%
    base_filter = "cap_smallunder,sh_price_u20"
    ov_rows = finviz_fetch_csv({"v": "111", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    own_rows = finviz_fetch_csv({"v": "131", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    tech_rows = finviz_fetch_csv({"v": "171", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    perf_rows = finviz_fetch_csv({"v": "141", "f": "cap_smallunder,sh_price_u20,sh_relvol_o1.3", "ft": "4", "o": "-relvol"}, timeout=18)

    if not ov_rows and not own_rows:
        return []

    by_sym = {}

    for row in ov_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        by_sym[sym] = {
            "symbol": sym,
            "companyName": _fv_pick(row, "Company") or sym,
            "sector": _fv_pick(row, "Sector"),
            "industry": _fv_pick(row, "Industry") or _fv_pick(row, "Sector") or "غير محدد",
            "marketCap": parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6),
            "price": parse_num(_fv_pick(row, "Price")),
            "chg": parse_num(_fv_pick(row, "Change")),
            "vol": parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
        }

    for row in own_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        obj = by_sym.setdefault(sym, {"symbol": sym, "companyName": sym, "industry": "غير محدد"})
        flt = parse_finviz_large_num(_fv_pick(row, "Float", "Shares Float"), default_mult=1e6)
        out_sh = parse_finviz_large_num(_fv_pick(row, "Outstanding", "Shares Outstanding"), default_mult=1e6)
        if flt and flt > 0:
            cache_real_float(sym, flt, is_confirmed_free_float=True)
            obj["float_num"] = flt
        elif out_sh and out_sh > 0:
            cache_real_float(sym, out_sh, is_confirmed_free_float=False)
            obj["float_num"] = out_sh
        if not obj.get("marketCap"):
            obj["marketCap"] = parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6)
        if not obj.get("price"):
            obj["price"] = parse_num(_fv_pick(row, "Price"))
        if obj.get("chg") is None:
            obj["chg"] = parse_num(_fv_pick(row, "Change"))
        if not obj.get("vol"):
            obj["vol"] = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0

    for row in tech_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if sym in by_sym:
            by_sym[sym]["rsi_fv"] = parse_num(_fv_pick(row, "RSI", "RSI (14)"))
            by_sym[sym]["gap_fv"] = parse_num(_fv_pick(row, "Gap"))

    for row in perf_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if sym in by_sym:
            by_sym[sym]["rvol_fv"] = parse_num(_fv_pick(row, "Rel Volume", "Relative Volume"))

    momentum_pool = {}
    pivot_pool = {}
    min_vol_mom = 15_000 if session["code"] in ("pre", "after") else 80_000

    for sym, d in by_sym.items():
        prc = d.get("price")
        if prc is None or prc < MIN_PRICE_MOMENTUM or prc > MAX_PRICE_MOMENTUM:
            continue
        mcap = d.get("marketCap")
        if mcap is not None and mcap > 650_000_000:
            continue

        pct = d.get("chg") if d.get("chg") is not None else 0.0
        gap = d.get("gap_fv")
        if session["code"] == "pre" and gap is not None and abs(gap) > abs(pct):
            pct = gap
        vol = float(d.get("vol") or 0.0)
        flt = d.get("float_num")
        rvol = d.get("rvol_fv") or 0.0
        rsi_hint = d.get("rsi_fv")

        item = {
            "symbol": sym,
            "companyName": d.get("companyName") or sym,
            "sector": d.get("sector") or "",
            "industry": d.get("industry") or "غير محدد",
            "exchangeShortName": "NASDAQ",
            "marketCap": mcap,
            "float_num": flt,
            "live_price": round(float(prc), 3),
            "live_pct": round(float(pct), 2),
            "live_vol": vol,
            "rvol_fv": rvol if rvol > 0 else None,
            "rsi_fv": rsi_hint,
            "rt_confirmed": session["code"] == "regular"
        }

        if 3.0 <= pct <= MAX_MOMENTUM_GAIN_PCT and (pct >= 5.0 or vol >= min_vol_mom or rvol >= 1.4):
            if (rsi_hint is None or MIN_MOMENTUM_RSI <= rsi_hint <= MAX_MOMENTUM_RSI) and is_float_allowed("momentum", flt, sym):
                obj_m = dict(item)
                # مكافأة الموجة المبكرة الآمنة (+5% إلى +22%) بدل الأسهم المتضخمة
                sweet_gain = 22.0 if (6.0 <= pct <= 22.0) else (14.0 if pct < 6.0 else max(6.0, 32.0 - pct))
                obj_m["_rank"] = sweet_gain + min(vol / 250_000, 20.0) + min(rvol * 3.0, 18.0)
                momentum_pool[sym] = obj_m

        if session["code"] in ("regular", "closed") and MIN_PRICE_PIVOT <= prc <= MAX_PRICE_PIVOT and -12.0 <= pct <= 3.5 and vol >= 10_000:
            if (rsi_hint is None or MIN_PIVOT_RSI <= rsi_hint <= MAX_PIVOT_RSI) and is_float_allowed("pivot", flt, sym):
                obj_p = dict(item)
                micro_bonus = 6.0 if (flt and flt <= 12_000_000) else 0.0
                rsi_bonus = max(0.0, (40.0 - rsi_hint) * 0.6) if rsi_hint is not None else 0.0
                obj_p["_rank"] = abs(min(pct, 0)) * 1.8 + min(vol / 100_000, 8.0) + micro_bonus + rsi_bonus
                pivot_pool[sym] = obj_p

    top_mom = sorted(momentum_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:110]
    top_piv = sorted(pivot_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:90]
    combined = {x["symbol"]: x for x in (top_mom + top_piv)}
    print(f"[FINVIZ ELITE] Parsed {len(by_sym)} tickers -> Momentum: {len(top_mom)} | Pivot: {len(top_piv)}")
    return list(combined.values())


def fetch_polygon_snapshot_gainers(session):
    """اكتشاف إضافي عبر Polygon / Massive Gainers Snapshot (يشمل البري-ماركت والسوق الرسمي والأفتر-آورز)"""
    if not POLYGON_KEY:
        return []
    data = polygon_get("/v2/snapshot/locale/us/markets/stocks/gainers", {"include_otc": "false"}, timeout=10)
    tickers = data.get("tickers") or []
    found = []
    for t in tickers:
        if not isinstance(t, dict):
            continue
        sym = str(t.get("ticker") or "").strip().upper()
        if not is_clean_common_ticker(sym):
            continue
        day_obj = t.get("day") or {}
        min_obj = t.get("min") or {}
        prev_obj = t.get("prevDay") or {}
        prc = parse_num(min_obj.get("c")) or parse_num(day_obj.get("c")) or parse_num((t.get("lastTrade") or {}).get("p"))
        pct = parse_num(t.get("todaysChangePerc")) or 0.0
        vol = parse_num(day_obj.get("v")) or parse_num(min_obj.get("av")) or 0.0
        prev_c = parse_num(prev_obj.get("c"))
        if not prc or prc < MIN_PRICE_MOMENTUM or prc > MAX_PRICE_MOMENTUM or pct > MAX_MOMENTUM_GAIN_PCT:
            continue
        found.append({
            "symbol": sym,
            "companyName": sym,
            "exchangeShortName": "NASDAQ",
            "industry": "غير محدد",
            "marketCap": None,
            "live_price": round(float(prc), 3),
            "live_pct": round(float(pct), 2),
            "live_vol": float(vol),
            "prev_close": prev_c,
            "rt_confirmed": False  # باقة Starter متأخرة 15 دقيقة لذا يتم تحديث السعر لاحقاً من Finviz/TV/5m
        })
    if found:
        print(f"[POLYGON SNAPSHOT] Discovered {len(found)} top gainers")
    return found


def fetch_yahoo_live_movers(session):
    movers = {}
    scr_ids = ["day_gainers", "most_actives", "small_cap_gainers"]
    for scr_id in scr_ids:
        try:
            url = f"https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&scrIds={scr_id}&count=60"
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=11)
            if r.status_code != 200:
                continue
            quotes = (((r.json().get("finance") or {}).get("result") or [{}])[0]).get("quotes") or []
            for q in quotes:
                sym = str(q.get("symbol") or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue
                if session["code"] == "pre" and q.get("preMarketPrice"):
                    prc = parse_num(q.get("preMarketPrice"))
                    pct = parse_num(q.get("preMarketChangePercent")) or 0.0
                    rt_ok = True
                elif session["code"] == "after" and q.get("postMarketPrice"):
                    prc = parse_num(q.get("postMarketPrice"))
                    pct = parse_num(q.get("postMarketChangePercent")) or 0.0
                    rt_ok = True
                else:
                    prc = parse_num(q.get("regularMarketPrice"))
                    pct = parse_num(q.get("regularMarketChangePercent")) or 0.0
                    rt_ok = session["code"] == "regular"

                vol = parse_num(q.get("regularMarketVolume")) or 0.0
                mcap = parse_num(q.get("marketCap"))
                if prc is None or prc < MIN_PRICE_MOMENTUM or prc > MAX_PRICE_MOMENTUM or pct > MAX_MOMENTUM_GAIN_PCT:
                    continue
                if mcap is not None and mcap > 650_000_000:
                    continue
                if sym not in movers:
                    movers[sym] = {
                        "symbol": sym,
                        "companyName": q.get("shortName") or q.get("longName") or sym,
                        "marketCap": mcap,
                        "exchangeShortName": q.get("exchange") or "NASDAQ",
                        "industry": "غير محدد",
                        "live_price": round(float(prc), 3),
                        "live_pct": round(float(pct), 2),
                        "live_vol": float(vol),
                        "rt_confirmed": rt_ok
                    }
        except Exception:
            continue
    return list(movers.values())


def get_candidate_list(session):
    """دمج الطبقات الأربع: TradingView اللحظي (بري/أفتر/رسمي) + Finviz Elite + Polygon Snapshot + Yahoo"""
    combined = {}

    # 1. TradingView Real-Time Pre-Market / After-Hours / Regular Scanner
    for item in fetch_tradingview_live_movers(session):
        combined[item["symbol"]] = item

    # 2. Finviz Elite Real-Time Screener (يكمل الفلوت والقطاع والشركات الإضافية)
    for item in fetch_finviz_elite_candidates(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        else:
            existing = combined[sym]
            for k in ("companyName", "sector", "industry", "marketCap", "float_num", "rvol_fv", "rsi_fv"):
                if item.get(k) and (not existing.get(k) or existing.get(k) == "غير محدد" or existing.get(k) == sym):
                    existing[k] = item[k]
            if session["code"] == "regular" and item.get("live_price"):
                existing["live_price"] = item["live_price"]
                existing["live_pct"] = item["live_pct"]
                existing["live_vol"] = max(float(existing.get("live_vol") or 0), float(item.get("live_vol") or 0))
                existing["rt_confirmed"] = True

    # 3. Polygon Snapshot Gainers
    for item in fetch_polygon_snapshot_gainers(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item

    # 4. Yahoo Movers
    for item in fetch_yahoo_live_movers(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        elif item.get("rt_confirmed") and not combined[sym].get("rt_confirmed"):
            combined[sym]["live_price"] = item["live_price"]
            combined[sym]["live_pct"] = item["live_pct"]
            combined[sym]["rt_confirmed"] = True

    return list(combined.values())[:260]


def fetch_finviz_batch_quotes(symbols):
    """سحب أسعار فورية (0-Delay Real-Time) لمجموعة رموز دفعة واحدة عبر العرض القياسي v=111 في Finviz Elite"""
    quotes_map = {}
    if not FINVIZ_KEY or not symbols:
        return quotes_map
    clean_syms = [str(s).strip().upper() for s in symbols if s]
    for i in range(0, len(clean_syms), 80):
        chunk = ",".join(clean_syms[i:i + 80])
        rows = finviz_fetch_csv({"v": "111", "t": chunk}, timeout=15)
        for row in rows:
            sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
            prc = parse_num(_fv_pick(row, "Price"))
            chg = parse_num(_fv_pick(row, "Change"))
            vol = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
            if sym and prc and prc > 0:
                quotes_map[sym] = {
                    "price": round(float(prc), 3),
                    "pct": round(float(chg or 0.0), 2),
                    "vol": float(vol)
                }
    return quotes_map


def fetch_tv_batch_extended_quotes(symbols, session_code):
    """سحب أسعار البري-ماركت والأفتر-آورز اللحظية لمجموعة رموز محددة (مثل صفقات مستوانا المفتوحة)"""
    quotes_map = {}
    if not symbols:
        return quotes_map
    tv_headers = dict(BROWSER_HEADERS)
    tv_headers["Content-Type"] = "application/json"
    tv_headers["Origin"] = "https://www.tradingview.com"
    try:
        clean = [str(s).strip().upper() for s in symbols if s]
        payload = {
            "filter": [{"left": "name", "operation": "in_range", "right": clean[:100]}],
            "options": {"lang": "en"},
            "markets": ["america"],
            "symbols": {"query": {"types": ["stock", "dr"]}, "tickers": []},
            "columns": [
                "name", "close", "change", "volume",
                "premarket_close", "premarket_change", "premarket_volume",
                "postmarket_close", "postmarket_change", "postmarket_volume"
            ],
            "range": [0, 120]
        }
        r = requests.post(TV_SCAN_URL, json=payload, headers=tv_headers, timeout=10)
        if r.status_code == 200:
            for item in (r.json() or {}).get("data") or []:
                d = item.get("d") or []
                if len(d) < 10:
                    continue
                sym = str(d[0] or "").upper()
                reg_c, reg_chg, reg_v = parse_num(d[1]), parse_num(d[2]) or 0.0, parse_num(d[3]) or 0.0
                pm_c, pm_chg, pm_v = parse_num(d[4]), parse_num(d[5]), parse_num(d[6])
                ah_c, ah_chg, ah_v = parse_num(d[7]), parse_num(d[8]), parse_num(d[9])
                if session_code == "pre" and pm_c and pm_c > 0:
                    p, pct, v = pm_c, (pm_chg if pm_chg is not None else reg_chg), (pm_v or reg_v)
                elif session_code == "after" and ah_c and ah_c > 0:
                    p, pct, v = ah_c, (ah_chg if ah_chg is not None else reg_chg), (ah_v or reg_v)
                else:
                    p, pct, v = reg_c, reg_chg, reg_v
                if sym and p and p > 0:
                    quotes_map[sym] = {"price": round(float(p), 3), "pct": round(float(pct), 2), "vol": float(v or 0.0)}
    except Exception:
        pass
    return quotes_map


def fetch_extended_hours_snapshot(valid_items, session_code):
    """تأكيد الأسعار اللحظية لكل المرشحين في البري-ماركت والسوق الرسمي والأفتر-آورز"""
    if session_code == "closed" or not valid_items:
        return {}
    snap = {}
    symbols = list(valid_items.keys())
    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")

    # 1. الأسعار المؤكدة لحظياً بالفعل من TradingView / Yahoo Extended
    for sym, item in valid_items.items():
        if item.get("rt_confirmed") and item.get("live_price"):
            snap[sym] = {
                "price": round(float(item["live_price"]), 3),
                "pct": round(float(item.get("live_pct") or 0.0), 2),
                "vol": float(item.get("live_vol") or 0.0)
            }

    # 2. في الجلسة الرسمية: Finviz Elite v=111 يغطي أي رمز غير مؤكد فوراً
    missing = [s for s in symbols if s not in snap]
    if session_code == "regular" and FINVIZ_KEY and missing:
        fv_q = fetch_finviz_batch_quotes(missing)
        for sym, q in fv_q.items():
            snap[sym] = q
        missing = [s for s in symbols if s not in snap]

    # 3. في البري-ماركت والأفتر-آورز: استكمال أي رموز ناقصة عبر TradingView Batch ثم شموع yfinance 5m prepost=True
    if session_code in ("pre", "after") and missing:
        tv_q = fetch_tv_batch_extended_quotes(missing, session_code)
        for sym, q in tv_q.items():
            snap[sym] = q
        missing = [s for s in symbols if s not in snap]

    if missing:
        try:
            single_mode = len(missing) == 1
            df = yf.download(
                tickers=missing if not single_mode else missing[0],
                period="2d",
                interval="5m",
                group_by="ticker",
                prepost=True,
                threads=True,
                progress=False
            )
            if df is not None and not df.empty:
                for sym in missing:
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
                            ref_df = prev_reg if not prev_reg.empty else sub[~today_mask]
                            if pre_df.empty or ref_df.empty:
                                continue
                            last_price = float(pre_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(pre_df["Volume"].fillna(0).sum())
                        elif session_code == "after":
                            after_df = sub[today_mask & (mins_arr >= 960)]
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                            ref_df = reg_df if not reg_df.empty else sub[~today_mask]
                            if after_df.empty or ref_df.empty:
                                continue
                            last_price = float(after_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(after_df["Volume"].fillna(0).sum())
                        else:
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                            prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= 960)]
                            if reg_df.empty:
                                continue
                            last_price = float(reg_df["Close"].iloc[-1])
                            ref_close = float(prev_reg["Close"].iloc[-1]) if not prev_reg.empty else last_price
                            ext_vol = float(reg_df["Volume"].fillna(0).sum())

                        if last_price > 0:
                            pct = ((last_price - ref_close) / ref_close * 100.0) if ref_close > 0 else 0.0
                            snap[sym] = {"price": round(last_price, 3), "pct": round(pct, 2), "vol": ext_vol}
                    except Exception:
                        continue
        except Exception as e:
            print(f"[EXTENDED-5M] Error: {e}")

    print(f"[SNAPSHOT-{session_code.upper()}] Confirmed live prices for {len(snap)}/{len(symbols)} candidates")
    return snap


# ==================== IPOS, EARNINGS & NEWS ====================

def fetch_nasdaq_ipos():
    """سحب الاكتتابات والإدراجات الجديدة عبر Polygon / Massive IPOs API + Finviz Elite"""
    additions = []
    seen = set()

    if POLYGON_KEY:
        from_dt = (now_ksa() - timedelta(days=30)).strftime("%Y-%m-%d")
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

    if FINVIZ_KEY:
        ipo_ov = finviz_fetch_csv({"v": "111", "f": "ipo_prevmonth,exch_nasd", "ft": "4", "o": "-change"}, timeout=15)
        ipo_own = {
            _fv_pick(r, "Ticker").upper(): r
            for r in finviz_fetch_csv({"v": "131", "f": "ipo_prevmonth,exch_nasd", "ft": "4"}, timeout=15)
        }
        for row in ipo_ov[:18]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
                continue
            own_r = ipo_own.get(sym, {})
            flt_num = parse_finviz_large_num(_fv_pick(own_r, "Float", "Outstanding"), default_mult=1e6)
            prc = parse_num(_fv_pick(row, "Price"))
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": now_ksa().strftime("%Y-%m-%d"),
                "priceRange": f"السعر الحالي: ${prc:.2f}" if prc else "إدراج حديث في ناسداك",
                "exchange": "إدراج جديد",
                "float": format_shares(flt_num) if flt_num else get_float_shares(sym)
            })

        n100_ov = finviz_fetch_csv({"v": "111", "f": "idx_ndx", "ft": "4", "o": "-change"}, timeout=15)
        for row in n100_ov[:8]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            chg = _fv_pick(row, "Change")
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": now_ksa().strftime("%Y-%m-%d"),
                "priceRange": f"أبرز تحرك Nasdaq-100 ({chg})" if chg else "مؤشر Nasdaq-100",
                "exchange": "Nasdaq-100",
                "float": get_float_shares(sym)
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
    news_items = []
    seen = set()

    if POLYGON_KEY and symbol:
        data = polygon_get("/v2/reference/news", {
            "ticker": symbol,
            "limit": 3,
            "order": "desc",
            "sort": "published_utc"
        }, timeout=9)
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
                "title": title,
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
                "title": title,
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
                        "title": title,
                        "title_en": title,
                        "sentiment": analyze_sentiment(title),
                        "publisher": publisher,
                        "published_at": published_at,
                        "link": link
                    })
            except Exception:
                continue

    trimmed = market_news[:25]
    if trimmed:
        ar_titles = translate_batch_to_arabic([item["title_en"] for item in trimmed])
        for item, ar_t in zip(trimmed, ar_titles):
            if ar_t:
                item["title"] = ar_t
    return trimmed


def load_existing_data():
    if not os.path.exists("data.json"):
        return {}
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ==================== SCORING, FORECAST & SELECTION ====================

def compute_quality_score(s):
    """نظام تقييم مرن (Soft Scoring) يعامل المؤشرات كمناطق تقريبية ويكافئ كل مسار حسب طبيعته"""
    score = 0.0
    track = s.get("track", "")
    status = str(s.get("status", ""))
    session_code = s.get("session", "regular")
    price = float(s.get("price") or 0)
    vwap = float(s.get("vwap") or 0)
    raw_rsi = s.get("rsi")
    rsi = float(raw_rsi) if isinstance(raw_rsi, (int, float)) else (parse_num(raw_rsi) or 55.0)
    rvol = float(s.get("rvol") or 1.0)

    # 1. الفلوت الحر (تدرج مرن بدون عقاب قاسٍ)
    f_num = parse_shares_str(s.get("float"))
    if f_num:
        if f_num <= 7_000_000:
            score += 16.0
        elif f_num <= 20_000_000:
            score += 12.0
        elif f_num <= 40_000_000:
            score += 9.0
        else:
            score += 5.0
    else:
        score += 9.0

    # 2. مسرّعات الحركة (Former Runner + الشورت)
    if s.get("former_runner"):
        score += 8.0
    fee = s.get("borrow_fee_num")
    short_avail = s.get("short_avail_num")
    if (fee is not None and fee >= 25.0) or (short_avail is not None and short_avail <= 60_000):
        score += 5.0
    elif fee is not None and fee >= 12.0:
        score += 3.0

    # 3. تقييم كل مسار حسب سلوكه الطبيعي في السوق
    if track == "pivot":
        # في الارتكاز: وجود السهم قرب الدعم/الـ VWAP وهدوء البيع ميزة أساسية
        if vwap > 0 and price > 0:
            dist_pct = ((price - vwap) / vwap) * 100.0
            if -8.0 <= dist_pct <= 6.0:
                score += 10.0
            else:
                score += 6.0
        else:
            score += 7.0

        if MIN_PIVOT_RSI <= rsi < 24:
            score += 26.0
        elif rsi <= 31:
            score += 22.0
        elif rsi <= 38:
            score += 18.0
        elif rsi <= 42.5:
            score += 14.0

        if "شمعة دوجي" in status or "ذيل سفلي" in status:
            score += 11.0
        elif "ارتداد أخضر" in status:
            score += 10.0
        if "جفاف سيولة" in status or rvol <= 1.15:
            score += 8.0
        if s.get("macd_bullish") or "MACD" in status:
            score += 9.0
    else:
        # في الزخم: مكافأة التمركز الآمن الملتصق بالـ VWAP (أول الموجة) وخصم التمدد
        if vwap > 0 and price > 0:
            dist_pct = ((price - vwap) / vwap) * 100.0
            if 0.0 <= dist_pct <= 8.0:
                score += 14.0
            elif 8.0 < dist_pct <= MAX_VWAP_EXTENSION_PCT:
                score += 8.0
            elif -2.0 <= dist_pct < 0.0:
                score += 7.0

        rot = float(s.get("float_rotation") or 0)
        rot_thresh = 0.10 if session_code in ("pre", "after") else 0.35
        if rot >= rot_thresh:
            score += 6.0

        m = re.search(r"\+(\d+)%", status)
        if m:
            spike = float(m.group(1))
            # أعلى تقييم لبداية الانطلاقة الآمنة (+6% إلى +22%)، وتقييم أقل لما اقترب من سقف +32%
            if 6.0 <= spike <= 22.0:
                score += 26.0
            elif 3.0 <= spike < 6.0:
                score += 21.0
            elif 22.0 < spike <= MAX_MOMENTUM_GAIN_PCT:
                score += 17.0
        elif "زخم" in status:
            score += 22.0

        vol_num = parse_shares_str(s.get("volume")) or 0
        if session_code in ("pre", "after"):
            if vol_num >= 200_000:
                score += 14.0
            elif vol_num >= 50_000:
                score += 10.0
            elif vol_num >= 12_000:
                score += 6.0
        else:
            if vol_num >= 1_500_000:
                score += 14.0
            elif vol_num >= 350_000:
                score += 10.0
            elif vol_num >= 80_000:
                score += 6.0

        if rvol >= 2.2:
            score += 6.0
        elif rvol >= 1.4:
            score += 4.0

    if s.get("red_flag") or "خطر تخفيف" in status:
        score -= 30.0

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

    conf_pct = int(round(48 + (min(max(score, 0.0), 100.0) * 0.40)))
    power_hour_note = " (⚡ ساعة Power Hour — التزم بجني الربح السريع أو الوقف)" if s.get("power_hour") else ""

    if red_flag:
        grade = "C (حذر - خطر تخفيف/إفلاس)"
        forecast = (
            f"توقع تذبذب حاد ومخاطرة مرتفعة لوجود خبر تخفيف أو إفلاس؛ "
            f"يُفضّل التجنب أو الاكتفاء بمضاربة لحظية بوقف صارم عند ${stop}."
        )
    elif track == "pivot":
        if score >= 82:
            grade = "A+ (ارتكاز مكتمل)"
        elif score >= 70:
            grade = "A (ارتكاز قوي)"
        elif score >= 55:
            grade = "B (ارتكاز جيد)"
        else:
            grade = "C (مراقبة القاع)"

        res_note = f" ومقاومة ${r1}" if r1 else ""
        vol_num = parse_shares_str(s.get("volume")) or 0
        dry_note = " (⚠️ سيولة جافة جداً - استخدم أمر محدد Limit)" if vol_num < 15_000 else ""
        forecast = (
            f"توقع ارتداد فني نحو ${target20} (+20%){res_note}، "
            f"بشرط تماسك السعر في منطقة الطلب (${entry}) وعدم كسر وقف ${stop}.{dry_note}"
        )
    else:
        if True:
            if score >= 82:
                grade = "A+ (زخم قيادي)"
            elif score >= 70:
                grade = "A (زخم قوي)"
            elif score >= 55:
                grade = "B (زخم جيد)"
            else:
                grade = "C (زخم للمراقبة)"

            support_ref = f"VWAP (${vwap})" if vwap else f"دعم ${entry}"
            forecast = (
                f"توقع استمرار الموجة نحو هدف ${target20} (+20%)، "
                f"بشرط الثبات أعلى {support_ref} وعدم كسر وقف ${stop}.{power_hour_note}"
            )

    s["confidence_pct"] = conf_pct
    s["confidence_grade"] = grade
    s["forecast"] = forecast
    return s


def pre_rank_pool(stock_list, max_mom=16, max_piv=12, incumbent_syms=None):
    inc_set = set(incumbent_syms or ())
    pool = []
    for s in stock_list:
        s["score"] = compute_quality_score(s)
        status_str = str(s.get("status", ""))
        if s.get("red_flag") or "خطر تخفيف" in status_str:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            continue
        if float(s.get("score") or 0.0) < 44.0:
            continue
        pool.append(s)

    mom_all = sorted([s for s in pool if s.get("track") == "momentum"], key=lambda x: x["score"], reverse=True)
    piv_all = sorted([s for s in pool if s.get("track") == "pivot"], key=lambda x: x["score"], reverse=True)

    def _pick_with_incumbents(items, cap):
        picked = list(items[:cap])
        picked_syms = {x["symbol"] for x in picked}
        for x in items[cap:]:
            if x["symbol"] in inc_set and x["symbol"] not in picked_syms:
                picked.append(x)
                picked_syms.add(x["symbol"])
        return picked

    return _pick_with_incumbents(mom_all, max_mom) + _pick_with_incumbents(piv_all, max_piv)


def _apply_track_stability(track_items, max_slots, incumbent_syms=None, margin=STABILITY_MARGIN):
    """تطبيق قاعدة الاستقرار (+5 نقاط): ملء المقاعد الشاغرة فوراً، وعدم إزاحة سهم حالي سليم إلا ببديل يتفوق عليه بـ 5 نقاط فأكثر"""
    if not track_items or max_slots <= 0:
        return []
    inc_set = set(incumbent_syms or ())
    if not inc_set:
        return sorted(track_items, key=lambda x: x["score"], reverse=True)[:max_slots]

    incumbents = sorted(
        [s for s in track_items if s["symbol"] in inc_set],
        key=lambda x: x["score"],
        reverse=True
    )[:max_slots]
    challengers = sorted(
        [s for s in track_items if s["symbol"] not in inc_set],
        key=lambda x: x["score"],
        reverse=True
    )

    chosen = list(incumbents)

    # 1. ملء أي كرسي شاغر مباشرةً بدون اشتراط فارق الـ 5 نقاط
    while len(chosen) < max_slots and challengers:
        chosen.append(challengers.pop(0))

    # 2. إحلال البديل الجديد مكان أضعف سهم حالي فقط إذا تفوق عليه بـ margin (+5.0 نقاط) فأكثر
    while challengers:
        curr_incumbents = [s for s in chosen if s["symbol"] in inc_set]
        if not curr_incumbents:
            break
        weakest_inc = min(curr_incumbents, key=lambda x: float(x["score"]))
        best_chal = challengers[0]
        diff = round(float(best_chal["score"]) - float(weakest_inc["score"]), 2)
        if diff >= margin:
            print(
                f"[STABILITY] Replaced {weakest_inc['symbol']} ({weakest_inc['score']}) "
                f"with {best_chal['symbol']} ({best_chal['score']}, +{diff:.1f} pts)"
            )
            chosen.remove(weakest_inc)
            chosen.append(challengers.pop(0))
        else:
            break

    chosen.sort(key=lambda x: x["score"], reverse=True)
    return chosen[:max_slots]


def select_and_rank_stocks(stock_list, session, incumbent_syms=None):
    """انتقاء صارم بالعدد (3 زخم + 3 ارتكاز = 6 كحد أقصى) مع استبعاد الأسهم الطائرة وتطبيق هامش الاستقرار +5 نقاط"""
    qualified = []
    seen_syms = set()
    for s in stock_list:
        sym = s.get("symbol")
        if not sym or sym in seen_syms or sym in HARD_DISQUALIFIED_SYMS:
            continue
        if s.get("overextended_or_broken") or s.get("last_5m_dump") or s.get("pivot_intraday_bleeding") or s.get("watchlist_only"):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        status_str = str(s.get("status", ""))
        if any(bad in status_str for bad in ("خطر تخفيف", "ممتد", "راقب التراجع", "انتظر تراجع")):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        if s.get("red_flag"):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        rsi_num = parse_num(s.get("rsi"))
        if s.get("track") == "momentum":
            if rsi_num is not None and (rsi_num < MIN_MOMENTUM_RSI or rsi_num > MAX_MOMENTUM_RSI):
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
            m_sp = re.search(r"\+(\d+)%", status_str)
            if m_sp and float(m_sp.group(1)) > MAX_MOMENTUM_GAIN_PCT:
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
            if s.get("vwap") and float(s["vwap"]) > 0:
                dist_v = ((float(s["price"]) - float(s["vwap"])) / float(s["vwap"])) * 100.0
                if dist_v > MAX_VWAP_EXTENSION_PCT or dist_v < -0.4:
                    HARD_DISQUALIFIED_SYMS.add(sym)
                    continue
        elif s.get("track") == "pivot":
            if rsi_num is None or rsi_num < MIN_PIVOT_RSI or rsi_num > MAX_PIVOT_RSI:
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
        s["score"] = compute_quality_score(s)
        build_stock_forecast(s)
        if float(s.get("score") or 0.0) < MIN_RADAR_SCORE:
            continue
        seen_syms.add(sym)
        qualified.append(s)

    mom_all = [s for s in qualified if s.get("track") == "momentum"]
    piv_all = [s for s in qualified if s.get("track") == "pivot"]

    mom_selected = _apply_track_stability(mom_all, MAX_RADAR_MOMENTUM, incumbent_syms=incumbent_syms, margin=STABILITY_MARGIN)
    piv_selected = _apply_track_stability(piv_all, MAX_RADAR_PIVOT, incumbent_syms=incumbent_syms, margin=STABILITY_MARGIN)

    selected = mom_selected + piv_selected
    selected.sort(key=lambda x: x["score"], reverse=True)
    return selected[:MAX_RADAR_TOTAL]


def filter_dead_old_stocks(old_stocks, new_syms, session_code="regular"):
    """تحديث أسعار الأسهم النشطة السابقة وإبقاء أسهم الزخم الحية لنفس الجلسة ما دامت فوق الوقف والـ VWAP"""
    kept = []
    check_syms = [s["symbol"] for s in old_stocks if s["symbol"] not in new_syms]
    live_prices = {}

    if check_syms:
        if session_code in ("pre", "after"):
            tv_q = fetch_tv_batch_extended_quotes(check_syms, session_code)
            for sym, q in tv_q.items():
                if q.get("price"):
                    live_prices[sym] = float(q["price"])

        missing_syms = [sym for sym in check_syms if sym not in live_prices]
        if FINVIZ_KEY and missing_syms and session_code == "regular":
            fv_q = fetch_finviz_batch_quotes(missing_syms)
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
        if sym in new_syms or sym in HARD_DISQUALIFIED_SYMS:
            continue
        st_old = str(s.get("status", ""))
        if s.get("watchlist_only") or any(w in st_old for w in ("ممتد", "راقب التراجع", "انتظر تراجع")):
            continue
        if s.get("track") == "momentum":
            m_old = re.search(r"\+(\d+)%", st_old)
            if m_old and float(m_old.group(1)) > MAX_MOMENTUM_GAIN_PCT:
                continue
        min_allowed = MIN_PRICE_MOMENTUM if s.get("track") == "momentum" else MIN_PRICE_PIVOT
        max_allowed = MAX_PRICE_MOMENTUM if s.get("track") == "momentum" else MAX_PRICE_PIVOT
        if (s.get("price") or 0) < min_allowed or (s.get("price") or 0) > max_allowed:
            continue
        curr = live_prices.get(sym)
        if curr is not None:
            stop = s.get("stop") or 0
            orig_prc = s.get("price") or curr
            entry_ref = s.get("entry") or orig_prc
            vwap_ref = s.get("vwap") or 0
            if curr <= stop or curr <= orig_prc * 0.91:
                print(f"[CLEANUP] Dropped stopped/weak stock {sym} (curr: {curr:.3f}, stop: {stop})")
                continue
            if entry_ref > 0 and curr >= entry_ref * 1.18:
                print(f"[CLEANUP] Dropped already-flown stock {sym} (+18% reached from entry)")
                continue
            if s.get("track") == "momentum":
                if vwap_ref > 0 and (curr < vwap_ref * 0.98 or curr > vwap_ref * (1.0 + MAX_VWAP_EXTENSION_PCT / 100.0)):
                    print(f"[CLEANUP] Dropped broken/overextended momentum {sym} (curr: {curr:.3f}, vwap: {vwap_ref:.3f})")
                    continue
            s["price"] = round(curr, 3)
        kept.append(s)
    return kept


def merge_daily_stocks(old_stocks, new_stocks, session, incumbent_syms=None):
    """دمج الأسهم لنفس الجلسة/اليوم مع تحديث الـ VWAP اللحظي للأسهم المحتفظ بها وتطبيق هامش الاستقرار (+5 نقاط)"""
    inc_set = set(incumbent_syms) if incumbent_syms is not None else {
        x["symbol"] for x in old_stocks
        if x.get("symbol") and (x.get("track") != "momentum" or x.get("session") == session["code"])
    }
    new_syms = {s["symbol"] for s in new_stocks}
    alive_old = filter_dead_old_stocks(old_stocks, new_syms, session_code=session["code"])
    if alive_old:
        alive_old = enrich_with_intraday_vwap(alive_old)

    merged = {}
    for s in alive_old:
        if s.get("track") == "momentum" and s.get("session") != session["code"]:
            continue
        sym = s["symbol"]
        if s.get("track") == "pivot" and session["code"] in ("pre", "after"):
            continue
        if sym in HARD_DISQUALIFIED_SYMS or s.get("last_5m_dump") or s.get("overextended_or_broken") or s.get("pivot_intraday_bleeding"):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        s.pop("overextended_or_broken", None)
        s.pop("last_5m_dump", None)
        s.pop("pivot_intraday_bleeding", None)
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num = get_float_num(sym)
            s["float"] = format_shares(f_num)
        if is_float_allowed(s.get("track"), f_num, sym):
            if "news" not in s:
                s["news"] = fetch_stock_news(sym, translate=False)
            if has_recent_red_flag(s.get("news")) and "خطر تخفيف" not in str(s.get("status", "")):
                s["red_flag"] = True
                s["status"] = f"{s.get('status', '')} 🚨 خطر تخفيف/إفلاس".strip()
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
            s.update(get_short_info(sym, s.get("ce_exchange", "nasdaq")))
            merged[sym] = s

    for s in new_stocks:
        merged[s["symbol"]] = s

    ranked = select_and_rank_stocks(list(merged.values()), session, incumbent_syms=inc_set)
    return translate_stock_news(ranked)


# ==================== HISTORY & PERFORMANCE ("مستوانا") ====================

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
    """تسجيل انتقائي محمي في «مستوانا»: حد أقصى 8 صفقات يومياً، حظر الأفتر-آورز وفوضى أول 15 دقيقة من الجرس، وقصر الارتكاز على بعد 09:55 NY"""
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []
    # إيقاف تسجيل صفقات جديدة في مستوانا وقت الإغلاق أو الأفتر-آورز (بعد 12:00 ص بتوقيت السعودية)
    if session_code in ("closed", "after"):
        return history
    # تهدئة فوضى جرس الافتتاح: عدم تسجيل صفقات جديدة في أول 15 دقيقة من افتتاح السوق الرسمي (05:30 - 05:45 م السعودية)
    if session_code == "regular" and 570 <= ny_mins < 585:
        print("[TIME SHIELD] Skipping new مستوانا entries during opening bell chaos (09:30-09:45 NY)")
        return history

    existing_keys = {(h["symbol"], h.get("ny_date") or h.get("date")) for h in history}
    today_entries = [h for h in history if (h.get("ny_date") or h.get("date")) == ny_today]
    today_total = len(today_entries)
    today_mom = sum(1 for h in today_entries if h.get("track") == "momentum")
    today_piv = sum(1 for h in today_entries if h.get("track") == "pivot")

    if today_total >= MAX_DAILY_HISTORY_TRADES:
        print(f"[DAILY CAP] Reached {MAX_DAILY_HISTORY_TRADES} daily trades in مستوانا for {ny_today}")
        return history

    now_ts = int(datetime.now(timezone.utc).timestamp())
    # ترتيب المرشحين تنازلياً حسب التقييم لضمان حصول أقوى الإشارات فقط على المقاعد اليومية الـ 8
    ranked_candidates = sorted(
        qualified_stocks or [],
        key=lambda x: float(x.get("score") or 0.0),
        reverse=True
    )

    for s in ranked_candidates:
        if today_total >= MAX_DAILY_HISTORY_TRADES:
            break
        if s.get("watchlist_only") or "راقب التراجع" in str(s.get("status", "")):
            continue
        if float(s.get("score") or 0.0) < MIN_HISTORY_SCORE:
            continue

        is_mom = s.get("track") == "momentum"
        # الارتكاز يُسجّل في السوق الرسمي فقط وبعد مرور أول 25 دقيقة من الجرس (05:55 م بتوقيت السعودية)
        if not is_mom and (session_code != "regular" or ny_mins < 595):
            continue
        if is_mom and today_mom >= MAX_DAILY_MOMENTUM_TRADES:
            continue
        if (not is_mom) and today_piv >= MAX_DAILY_PIVOT_TRADES:
            continue

        key = (s["symbol"], ny_today)
        if key not in existing_keys:
            base = round(float(s["price"]), 3)
            stop_mult = 0.90 if is_mom else 0.92
            history.insert(0, {
                "symbol": s["symbol"],
                "track": s["track"],
                "date": today_str,
                "ny_date": ny_today,
                "scanned_at": s.get("scanned_at") or now_ksa().strftime("%I:%M %p"),
                "scanned_ts": now_ts,
                "signal_price": base,
                "entry": min(float(s.get("entry") or base), base),
                "stop": round(base * stop_mult, 3),
                "be_armed": False,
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
            today_total += 1
            if is_mom:
                today_mom += 1
            else:
                today_piv += 1

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    return [h for h in history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]


def update_history(history, qualified_stocks, today_str, session_code="regular"):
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
    live_quotes = {}
    if open_syms and session_code != "closed":
        if session_code in ("pre", "after"):
            live_quotes.update(fetch_tv_batch_extended_quotes(open_syms, session_code))
        elif FINVIZ_KEY:
            live_quotes.update(fetch_finviz_batch_quotes(open_syms))

    for h in history:
        is_momentum = h.get("track") == "momentum"
        stop_mult = 0.90 if is_momentum else 0.92
        stop_pct_limit = -10.0 if is_momentum else -8.0

        base = float(h.get("signal_price") or h.get("entry") or 0)
        if base <= 0:
            base = 1.0

        be_trigger = round(base * (1.0 + BREAKEVEN_TRIGGER_PCT / 100.0), 3)
        t10 = round(base * 1.10, 3)
        t20 = round(base * 1.20, 3)
        t30 = round(base * 1.30, 3)
        orig_stop = round(base * stop_mult, 3)
        be_armed = bool(h.get("be_armed") or (float(h.get("max_pct") or 0.0) >= BREAKEVEN_TRIGGER_PCT))
        stop = base if be_armed else orig_stop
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
        if hit_10:
            be_armed = True
        hit_stop = False
        locked_10_breakeven = False
        locked_early_breakeven = False

        start_ny = _parse_history_start_ny(h)

        try:
            live_tick = None
            if session_code != "closed" and h["symbol"] in live_quotes and live_quotes[h["symbol"]].get("price"):
                live_tick = round(float(live_quotes[h["symbol"]]["price"]), 3)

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
                    bc = round(float(b["close"]), 3)
                    high_win = max(high_win, bh)

                    if hit_10:
                        if bh >= t30:
                            hit_30 = hit_20 = True
                            break
                        if bh >= t20:
                            hit_20 = True
                        if not hit_20 and bl <= base:
                            locked_10_breakeven = True
                            break
                    elif be_armed:
                        # الصفقة مؤمّنة عند نقطة الدخول بعد وصولها +6% في شمعة سابقة
                        if bl <= base:
                            locked_early_breakeven = True
                            curr = base
                            break
                        if bh >= t30:
                            hit_30 = hit_20 = hit_10 = True
                            break
                        if bh >= t20:
                            hit_20 = hit_10 = True
                        elif bh >= t10:
                            hit_10 = True
                    else:
                        # قبل الوصول إلى +6%: الوقف الأساسي فعّال (-8% ارتكاز / -10% زخم)
                        if bl <= orig_stop:
                            hit_stop = True
                            curr = round(min(bc, orig_stop), 3)
                            break
                        if bh >= t30:
                            hit_30 = hit_20 = hit_10 = be_armed = True
                            break
                        if bh >= t20:
                            hit_20 = hit_10 = be_armed = True
                        elif bh >= t10:
                            hit_10 = be_armed = True
                        elif bh >= be_trigger:
                            be_armed = True
                            # إذا قفز +6% وعاد في نفس الشمعة ليغلق تحت الدخول نؤمّنه فوراً على 0%
                            if bc <= base:
                                locked_early_breakeven = True
                                curr = base
                                break

            h["be_armed"] = bool(be_armed)
            h["stop"] = base if be_armed else orig_stop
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
            elif locked_early_breakeven or (be_armed and curr <= base):
                h["current_price"] = base
                h["change_pct"] = 0.0
                h["status"] = "محايد (تأمين الدخول)"
                h["closed"] = True
            elif (not be_armed) and (curr <= orig_stop or h["change_pct"] <= stop_pct_limit):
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
                    h["status"] = "نشط (مؤمّن)" if be_armed else "نشط"
        except Exception:
            if is_momentum and session_ended and not hit_10:
                h["status"] = "محايد (انتهى اليوم)"
                h["closed"] = True
            elif pivot_expired and not hit_10:
                h["status"] = "محايد (انتهت المدة)"
                h["closed"] = True
            continue
    return history


# ==================== MAIN CANDIDATE EVALUATION ====================

def fetch_candidates(session, incumbent_syms=None):
    HARD_DISQUALIFIED_SYMS.clear()
    inc_set = set(incumbent_syms or ())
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
    ext_snap = fetch_extended_hours_snapshot(valid_items, session["code"])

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
    is_power_hour = (session["code"] == "regular" and ny_mins_scan >= 900)  # آخر ساعة (بعد 3:00 PM NY = 11:00 PM KSA)

    # فلاتر التوقيت الذكي:
    # 1) تهدئة أول 15 دقيقة بعد جرس الافتتاح (09:30 - 09:45 NY = 05:30 - 05:45 م السعودية) لتجنب تصفية الفجوات
    if session["code"] == "regular" and 570 <= ny_mins_scan < 585:
        print("[TIME SHIELD] Opening bell 15m cooldown (09:30-09:45 NY) — holding off new entries until dust settles")
        return []
    # 2) قصر مسار الارتكاز على السوق الرسمي بعد مرور أول 25 دقيقة من الجرس (09:55+ NY = 05:55+ م السعودية) أو الإعداد وقت الإغلاق
    allow_pivot_session = (session["code"] == "regular" and ny_mins_scan >= 595) or (session["code"] == "closed")

    for sym, item in valid_items.items():
        try:
            # نسمح بـ min_bars=1 حتى لا تُحجب أسهم الإدراجات الحديثة (IPOs مثل MB و HCAI) عن مسار الزخم
            df = extract_symbol_df(batch_df, sym, single_mode=single_mode, min_bars=1)
            bars_count = len(df) if (df is not None and not df.empty) else 0
            is_recent_ipo = bars_count < 15

            close = df["Close"].dropna() if bars_count > 0 else pd.Series(dtype=float)
            high_s = df["High"].dropna() if bars_count > 0 else pd.Series(dtype=float)
            low_s = df["Low"].dropna() if bars_count > 0 else pd.Series(dtype=float)
            vol_s = df["Volume"].dropna() if bars_count > 0 else pd.Series(dtype=float)

            hist_last = float(close.iloc[-1]) if not close.empty else float(item.get("live_price") or 0)
            prev_close = float(close.iloc[-2]) if len(close) >= 2 else (parse_num(item.get("prev_close")) or hist_last)

            if sym in ext_snap:
                price = round(ext_snap[sym]["price"], 3)
                day_change_pct = ext_snap[sym]["pct"]
                curr_vol = float(ext_snap[sym]["vol"] or item.get("live_vol") or 0.0)
                if session["code"] == "regular":
                    curr_vol = max(curr_vol, float(item.get("live_vol") or 0.0))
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

            if price < MIN_PRICE_MOMENTUM or price > MAX_PRICE_MOMENTUM:
                continue

            avg_vol10 = float(vol_s.tail(10).mean()) if len(vol_s) >= 3 else curr_vol
            rvol = (curr_vol / avg_vol10) if avg_vol10 > 0 else float(item.get("rvol_fv") or 1.5)
            if item.get("rvol_fv") and float(item["rvol_fv"]) > rvol:
                rvol = float(item["rvol_fv"])

            if not close.empty:
                close_live = close.copy()
                close_live.iloc[-1] = price
                rsi = calc_rsi(close_live) or item.get("rsi_fv")
                macd_bull = calc_macd_bullish(close_live)
                ma20 = round(float(close_live.rolling(20).mean().iloc[-1]), 3) if len(close_live) >= 20 else round(float(close_live.mean()), 3)
            else:
                rsi = item.get("rsi_fv")
                macd_bull = False
                ma20 = round(float(item.get("sma20_hint") or price), 3)

            vwap = item.get("vwap_hint") or calc_vwap(df) or price
            vwap = round(float(vwap), 3)
            has_candle_confirm, candle_signals = analyze_candle_behavior(df, live_price=price, live_vol=curr_vol)

            # فحص الحماية المسبق ضد الأسهم التي طارت خلال آخر 3 أيام أو التي ضربت قمة عالية اليوم وبدأت بالتصريف
            runup_3d = 0.0
            if len(close) >= 4 and float(close.iloc[-4]) > 0:
                runup_3d = ((price - float(close.iloc[-4])) / float(close.iloc[-4])) * 100.0
            daily_high_now = max(float(high_s.iloc[-1]), price) if not high_s.empty else price
            daily_peak_spike = (((daily_high_now - prev_close) / prev_close) * 100.0) if prev_close > 0 else day_change_pct
            daily_drawdown = (((daily_high_now - price) / daily_high_now) * 100.0) if daily_high_now > 0 else 0.0

            already_flew = (
                day_change_pct > MAX_MOMENTUM_GAIN_PCT
                or runup_3d > MAX_3DAY_RUNUP_PCT
                or (session["code"] == "regular" and daily_peak_spike > MAX_INTRADAY_HIGH_SPIKE_PCT)
                or (session["code"] == "regular" and daily_drawdown > MAX_DRAWDOWN_FROM_HIGH_PCT)
                or (rsi is not None and float(rsi) > MAX_MOMENTUM_RSI)
            )
            if sym in inc_set and (already_flew or day_change_pct <= -12.0):
                HARD_DISQUALIFIED_SYMS.add(sym)

            track, status = None, ""

            # 1. مسار الزخم المحمي (يشترط RSI >= 48 لمنع ارتدادات الأسهم الهابطة المكسورة مثل RSI 38)
            ipo_tag = " - إدراج حديث" if is_recent_ipo else ""
            mom_rsi_ok = (rsi is None and is_recent_ipo) or (rsi is not None and MIN_MOMENTUM_RSI <= float(rsi) <= MAX_MOMENTUM_RSI)
            if (not already_flew) and mom_rsi_ok:
                if session["min_spike_pct"] <= day_change_pct <= MAX_MOMENTUM_GAIN_PCT and curr_vol >= session["min_spike_vol"]:
                    track = "momentum"
                    lbl_s = "بداية انطلاقة زخم" if day_change_pct <= 20.0 else "زخم صاعد"
                    status = f"{lbl_s}{ipo_tag} (+{day_change_pct:.0f}%)"
                elif (
                    rvol >= session["min_rvol"]
                    and curr_vol >= session["min_reg_vol"]
                    and 3.0 <= day_change_pct < session["min_spike_pct"]
                    and (price >= ma20 * 0.98 or (rvol >= 1.6 and price >= vwap))
                ):
                    track = "momentum"
                    lbl_m = "بداية زخم مبكر" if price < ma20 else "زخم نشط"
                    status = f"{lbl_m}{ipo_tag} (+{day_change_pct:.0f}%)"

            # 2. مسار الارتكاز المحمي (يعمل في السوق الرسمي بعد 09:55 NY، أرضية RSI >= 12، ومنع فجوات كسر قاع اليومين السابقين)
            prev_2d_low = float(low_s.iloc[-3:-1].min()) if len(low_s) >= 3 else (float(low_s.min()) if not low_s.empty else price)
            broke_2d_support = (prev_2d_low > 0) and (price < prev_2d_low * 0.985)
            is_waterfall_knife = (day_change_pct <= -10.0 and "ارتداد أخضر" not in candle_signals and "ذيل سفلي / مطرقة" not in candle_signals)
            if (
                track is None
                and allow_pivot_session
                and not is_recent_ipo
                and not broke_2d_support
                and not is_waterfall_knife
                and day_change_pct <= 7.0
                and MIN_PRICE_PIVOT <= price <= MAX_PRICE_PIVOT
                and rsi is not None
                and MIN_PIVOT_RSI <= float(rsi) <= MAX_PIVOT_RSI
                and price <= ma20 * 1.04
                and (has_candle_confirm or macd_bull)
            ):
                sigs = list(candle_signals)
                if macd_bull:
                    sigs.append("تباطؤ MACD")
                tag = f" ({' + '.join(sigs)})" if sigs else ""

                if float(rsi) < 24:
                    track = "pivot"
                    status = f"تطرف بيعي حاد{tag}"
                elif 24 <= float(rsi) <= 31:
                    track = "pivot"
                    status = f"ارتكاز كلاسيكي{tag}"
                else:
                    track = "pivot"
                    status = f"ارتكاز مرن / إعادة اختبار{tag}"

            if track is None:
                continue

            float_num = get_float_num(sym, item.get("marketCap"), price)
            if not is_float_allowed(track, float_num, sym):
                continue

            float_rotation = round(curr_vol / float_num, 2) if (float_num and float_num > 0) else 0.0
            r1, breakdown_head = find_resistances_and_breakdown(df, price)
            is_runner, best_spike = check_former_runner(df)

            float_str = format_shares(float_num)
            vol_str = format_shares(curr_vol)
            recent_low = float(low_s.tail(2).min()) if not low_s.empty else price * 0.96
            if track == "pivot":
                # ضمان عدم تجاوز سعر الدخول لسعر الإشارة الحالي نهائياً
                entry = round(min(price, max(recent_low * 0.995, price * 0.96)), 3)
            else:
                entry = round(price * 0.985, 3)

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
                HARD_DISQUALIFIED_SYMS.add(sym)

            stock_obj = {
                "symbol": sym, "name": item.get("companyName", ""), "price": price,
                "prev_close_ref": prev_close,
                "track": track, "status": status, "session": session["code"],
                "power_hour": bool(is_power_hour and track == "momentum"),
                "rsi": round(float(rsi), 1) if rsi is not None else "—",
                "ma20": ma20, "vwap": vwap, "rvol": round(float(rvol), 2),
                "macd_bullish": macd_bull, "red_flag": red_flag,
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

    pool = pre_rank_pool(stocks, max_mom=16, max_piv=12, incumbent_syms=inc_set)
    pool = enrich_with_intraday_vwap(pool)

    filtered_pool = []
    for s in pool:
        if s.get("track") == "momentum":
            if POLYGON_KEY:
                poly_ff = polygon_get("/stocks/vX/float", {"ticker": s["symbol"], "limit": 1}, timeout=6).get("results")
                if isinstance(poly_ff, list) and poly_ff and parse_num(poly_ff[0].get("free_float")):
                    exact_ff = float(parse_num(poly_ff[0]["free_float"]))
                    cache_real_float(s["symbol"], exact_ff, is_confirmed_free_float=True)
                    s["float"] = format_shares(exact_ff)
                    if not is_float_allowed("momentum", exact_ff, s["symbol"]):
                        HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                        continue
            # حماية صارمة ضد الأسهم الطائرة بعيداً عن VWAP أو التي دخلت في تصريف لحظي أو كسرت الـ VWAP
            if s.get("last_5m_dump") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                print(f"[ANTI-DUMP SHIELD] Dropped dumping/backside momentum {s['symbol']}")
                continue
            if s.get("overextended_or_broken") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                print(f"[ANTI-CHASING SHIELD] Dropped extended/broken VWAP momentum {s['symbol']} (price={s['price']}, vwap={s['vwap']})")
                continue
            intra_rsi = parse_num(s.get("rsi"))
            if intra_rsi is not None and (intra_rsi < MIN_MOMENTUM_RSI or intra_rsi > MAX_MOMENTUM_RSI):
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                print(f"[RSI SHIELD] Dropped out-of-range momentum RSI {s['symbol']} (RSI={intra_rsi})")
                continue
            if s.get("vwap") and float(s["vwap"]) > 0:
                dist_v = ((float(s["price"]) - float(s["vwap"])) / float(s["vwap"])) * 100.0
                if dist_v > MAX_VWAP_EXTENSION_PCT or dist_v < -0.4:
                    HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                    print(f"[VWAP SHIELD] Dropped out-of-zone momentum {s['symbol']} (dist={dist_v:.1f}%)")
                    continue
        elif s.get("track") == "pivot":
            if s.get("pivot_intraday_bleeding") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                print(f"[PIVOT 5M SHIELD] Dropped actively bleeding pivot {s['symbol']} (waiting for 5m stabilization)")
                continue
        s.pop("prev_close_ref", None)
        s.pop("overextended_or_broken", None)
        s.pop("last_5m_dump", None)
        s.pop("pivot_intraday_bleeding", None)
        if s.get("rsi") is None:
            s["rsi"] = "—"
        filtered_pool.append(s)

    selected = select_and_rank_stocks(filtered_pool, session, incumbent_syms=inc_set)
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

    prev_stocks = []
    incumbent_syms = set()
    if old_ny_date == ny_today_str and session["code"] != "closed":
        for x in old_data.get("stocks", []):
            sym = x.get("symbol")
            if not sym or sym in closed_today_syms:
                continue
            if x.get("track") == "momentum" and x.get("session") != session["code"]:
                continue
            if x.get("track") == "pivot" and session["code"] in ("pre", "after"):
                continue
            prev_stocks.append(x)
            incumbent_syms.add(sym)

    new_stocks = [
        s for s in fetch_candidates(session, incumbent_syms=incumbent_syms)
        if s["symbol"] not in closed_today_syms
    ]

    if prev_stocks:
        stocks = merge_daily_stocks(prev_stocks, new_stocks, session, incumbent_syms=incumbent_syms)
    else:
        stocks = new_stocks

    valid_final = [s for s in stocks if s["symbol"] not in closed_today_syms]
    final_mom = [s for s in valid_final if s.get("track") == "momentum"][:MAX_RADAR_MOMENTUM]
    final_piv = [s for s in valid_final if s.get("track") == "pivot"][:MAX_RADAR_PIVOT]
    stocks = sorted(final_mom + final_piv, key=lambda x: float(x.get("score") or 0), reverse=True)[:MAX_RADAR_TOTAL]
    stocks = translate_stock_news(stocks)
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
