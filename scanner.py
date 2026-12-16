# Stock Radar Scanner — Final Version
import os
import re
import io
import json
import ftplib
import requests
import yfinance as yf
from urllib.parse import quote
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

FMP_KEY = os.getenv("FMP_API_KEY")
EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]
RED_FLAG_KEYWORDS = [
    "chapter 11", "bankruptcy", "offering", "dilution", "reverse split",
    "delist", "delisting", "public offering", "registered direct",
    "private placement", "atm offering", "s-1", "warrant", "insolvency"
]

KSA_TZ = timezone(timedelta(hours=3))
NY_TZ = ZoneInfo("America/New_York")

# تصفير سجل "مستوانا" من نتائج التجارب اليوم، والبدء بسجل نظيف من الغد 2026-12-15
PERF_START_DATE = "2026-12-16"  # يبدأ من جلسة نيويورك 2026-12-16 مع فتح البري-ماركت (12:00 ظهراً بتوقيت السعودية) ويمسح كل ما قبله

FLOAT_CACHE = {}
IBKR_SHORT_MAP = {}
IBKR_LOADED = False

MAX_FLOAT_PIVOT = 45_000_000
MAX_FLOAT_MOMENTUM = 25_000_000
MAX_STOCK_PRICE = 10.0
MIN_STOCK_PRICE = 0.50  # استبعاد الأسهم الأقل من 50 سنت لتقليل التذبذب وضرب الوقف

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

    # أوقات نيويورك:
    # Pre-market: 04:00 (240) -> 09:30 (570)
    # Regular:    09:30 (570) -> 16:00 (960)
    # After-hours:16:00 (960) -> 20:00 (1200)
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
    if not symbol or symbol == "N/A":
        return None
    if symbol in FLOAT_CACHE and FLOAT_CACHE[symbol] is not None:
        return FLOAT_CACHE[symbol]

    raw_val = None

    if FMP_KEY:
        fmp_urls = [
            f"https://financialmodelingprep.com/stable/shares-float?symbol={symbol}&apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v4/shares_float?symbol={symbol}&apikey={FMP_KEY}"
        ]
        for url in fmp_urls:
            try:
                r = requests.get(url, timeout=8)
                data = r.json()
                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                    raw = data[0].get("floatShares") or data[0].get("outstandingShares")
                    if raw and float(raw) > 0:
                        raw_val = float(raw)
                        break
            except Exception:
                continue

    if raw_val is None and fallback_mcap and fallback_price:
        try:
            mcap = float(fallback_mcap)
            prc = float(fallback_price)
            if mcap > 0 and prc > 0:
                raw_val = mcap / prc
        except Exception:
            pass

    if raw_val is None:
        try:
            t = yf.Ticker(symbol)
            fi = getattr(t, "fast_info", None)
            if fi:
                sh = fi.get("shares") if hasattr(fi, "get") else getattr(fi, "shares", None)
                if sh and float(sh) > 0:
                    raw_val = float(sh)
        except Exception:
            pass

    FLOAT_CACHE[symbol] = raw_val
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
        # تباطؤ الزخم البيعي (الهستوقرام يتحسن للأعلى) أو تقاطع إيجابي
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


def enrich_with_intraday_vwap(stocks):
    """حساب الـ VWAP اللحظي الحقيقي (شموع 5 دقائق لليوم الحالي) عبر FMP أولاً ثم yfinance"""
    if not stocks:
        return stocks

    today_ny_str = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    remaining = []

    for s in stocks:
        sym = s["symbol"]
        c5 = fetch_fmp_intraday_5m(sym, today_ny_str) or fetch_fmp_intraday_5m(sym, None)
        if c5:
            tot_vol = sum(r["volume"] for r in c5 if r["volume"] > 0)
            if tot_vol > 0:
                tp_vol = sum(((r["high"] + r["low"] + r["close"]) / 3.0) * r["volume"] for r in c5 if r["volume"] > 0)
                true_vwap = round(tp_vol / tot_vol, 3)
                s["vwap"] = true_vwap
                last_bar = c5[-1]
                s["last_5m_green"] = float(last_bar["close"]) > float(last_bar["open"])
                if "ممتد" in str(s.get("status", "")) and true_vwap < s["price"]:
                    new_entry = round(max(true_vwap, s["price"] * 0.92), 3)
                    stop_mult = 0.90 if s.get("track") == "momentum" else 0.92
                    s["entry"] = new_entry
                    s["stop"] = round(new_entry * stop_mult, 3)
                    s["target10"] = round(new_entry * 1.10, 3)
                    s["target20"] = round(new_entry * 1.20, 3)
                    s["target30"] = round(new_entry * 1.30, 3)
                continue
        remaining.append(s)

    if not remaining:
        return stocks

    symbols = [s["symbol"] for s in remaining]
    try:
        single_mode = len(symbols) == 1
        intra_df = yf.download(
            tickers=symbols if not single_mode else symbols[0],
            period="1d",
            interval="5m",
            group_by="ticker",
            prepost=True,
            threads=True,
            progress=False
        )
        if intra_df is None or intra_df.empty:
            return stocks

        for s in remaining:
            sym = s["symbol"]
            try:
                if single_mode:
                    sub = intra_df
                elif hasattr(intra_df.columns, "levels") and sym in intra_df.columns.get_level_values(0):
                    sub = intra_df[sym]
                elif hasattr(intra_df.columns, "levels") and sym in intra_df.columns.get_level_values(1):
                    sub = intra_df.xs(sym, axis=1, level=1)
                else:
                    continue

                sub = sub.dropna(subset=["High", "Low", "Close", "Volume"])
                if sub.empty:
                    continue
                vol = sub["Volume"]
                total_vol = float(vol.sum())
                if total_vol > 0:
                    tp = (sub["High"] + sub["Low"] + sub["Close"]) / 3.0
                    true_vwap = round(float((tp * vol).sum()) / total_vol, 3)
                    s["vwap"] = true_vwap
                    if "Open" in sub.columns:
                        last_o = float(sub["Open"].iloc[-1])
                        last_c = float(sub["Close"].iloc[-1])
                        s["last_5m_green"] = last_c > last_o
                    if "ممتد" in str(s.get("status", "")) and true_vwap < s["price"]:
                        new_entry = round(max(true_vwap, s["price"] * 0.92), 3)
                        stop_mult = 0.90 if s.get("track") == "momentum" else 0.92
                        s["entry"] = new_entry
                        s["stop"] = round(new_entry * stop_mult, 3)
                        s["target10"] = round(new_entry * 1.10, 3)
                        s["target20"] = round(new_entry * 1.20, 3)
                        s["target30"] = round(new_entry * 1.30, 3)
            except Exception:
                continue
    except Exception as e:
        print(f"[INTRADAY VWAP] Error: {e}")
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


def extract_symbol_df(batch_df, symbol, single_mode=False):
    if batch_df is None or batch_df.empty:
        return None
    try:
        if single_mode:
            sub = batch_df
        else:
            if hasattr(batch_df.columns, "levels") and symbol in batch_df.columns.get_level_values(0):
                sub = batch_df[symbol]
            elif hasattr(batch_df.columns, "levels") and symbol in batch_df.columns.get_level_values(1):
                sub = batch_df.xs(symbol, axis=1, level=1)
            else:
                return None
        if sub is None or sub.empty:
            return None
        sub = sub.dropna(how="all")
        if len(sub) < 15:
            return None
        return sub
    except Exception:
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


def has_recent_red_flag(news_items, days=2):
    """فحص أخبار السهم خلال آخر 10 أيام لاكتشاف مخاطر التخفيف (Offering) أو الإفلاس (Chapter 11)"""
    cutoff_dt = now_ksa() - timedelta(days=days)
    for item in (news_items or []):
        title_en = str(item.get("title_en") or item.get("title") or "").lower()
        if any(k in title_en for k in RED_FLAG_KEYWORDS):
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


def fetch_fmp_endpoints(urls):
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                return data
        except Exception as e:
            print(f"[FMP] Request error: {e}")
    return []


def fetch_fmp_intraday_5m(symbol, date_str=None):
    """سحب شموع 5 دقائق من FMP للجلسة الحالية (شاملة البري-ماركت والأفتر-آورز)"""
    if not FMP_KEY or not symbol:
        return []
    urls = [
        f"https://financialmodelingprep.com/stable/historical-chart/5min?symbol={symbol}&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/historical-chart/5min/{symbol}?apikey={FMP_KEY}"
    ]
    for url in urls:
        try:
            r = requests.get(url, timeout=12)
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                candles = []
                for row in data:
                    if not isinstance(row, dict):
                        continue
                    dt_s = str(row.get("date") or "")
                    if date_str and not dt_s.startswith(date_str):
                        continue
                    c = parse_num(row.get("close"))
                    h = parse_num(row.get("high"))
                    l = parse_num(row.get("low"))
                    o = parse_num(row.get("open"))
                    v = parse_num(row.get("volume")) or 0.0
                    if c is not None and h is not None and l is not None:
                        candles.append({
                            "date": dt_s,
                            "open": o if o is not None else c,
                            "high": h,
                            "low": l,
                            "close": c,
                            "volume": v
                        })
                # ترتيب زمني تصاعدي من الأقدم للأحدث
                candles.sort(key=lambda x: x["date"])
                if candles:
                    return candles
        except Exception:
            continue
    return []


def fetch_fmp_batch_quotes(symbols):
    """سحب أسعار لحظية وتداول ممتد دفعة واحدة من FMP"""
    quotes_map = {}
    if not FMP_KEY or not symbols:
        return quotes_map
    for i in range(0, len(symbols), 60):
        chunk = ",".join(symbols[i:i + 60])
        urls = [
            f"https://financialmodelingprep.com/stable/batch-quote?symbols={chunk}&apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v3/quote/{chunk}?apikey={FMP_KEY}"
        ]
        for url in urls:
            try:
                r = requests.get(url, timeout=12)
                data = r.json()
                if isinstance(data, list) and len(data) > 0:
                    for q in data:
                        if not isinstance(q, dict):
                            continue
                        sym = str(q.get("symbol") or "").strip().upper()
                        prc = parse_num(q.get("price"))
                        if sym and prc is not None and prc > 0:
                            quotes_map[sym] = {
                                "price": prc,
                                "pct": parse_num(q.get("changesPercentage")) or 0.0,
                                "vol": parse_num(q.get("volume")) or 0.0,
                                "prev_close": parse_num(q.get("previousClose"))
                            }
                    if quotes_map:
                        break
            except Exception:
                continue
    return quotes_map


def fetch_extended_hours_snapshot(symbols, session_code):
    """سحب بيانات البري-ماركت والأفتر-آورز عبر FMP أولاً (5min + batch quote) مع احتياطي yfinance"""
    if session_code == "closed" or not symbols:
        return {}
    snap = {}
    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")

    # 1. محاولة السحب السريع عبر FMP batch quote + 5min لأهم المرشحين
    if FMP_KEY:
        fmp_quotes = fetch_fmp_batch_quotes(symbols)
        for sym, q in fmp_quotes.items():
            prc = q["price"]
            prev_c = q.get("prev_close")
            pct = q.get("pct") or 0.0
            if prev_c and prev_c > 0:
                pct = ((prc - prev_c) / prev_c) * 100.0
            snap[sym] = {
                "price": round(prc, 3),
                "pct": round(pct, 2),
                "vol": float(q.get("vol") or 0.0)
            }

        # في الجلسة الرسمية نكتفي بـ batch-quote اللحظي لتوفير استهلاك FMP API
        if session_code == "regular" and snap:
            print(f"[FMP-REGULAR] Loaded live batch quotes for {len(snap)} tickers")
            return snap

        # تدقيق شموع 5 دقائق من FMP لأهم 20 سهماً فقط في البري/الأفتر لحفظ حصة FMP
        for sym in symbols[:20]:
            try:
                c5 = fetch_fmp_intraday_5m(sym, today_ny_str)
                if not c5:
                    c5 = fetch_fmp_intraday_5m(sym, None)
                if not c5:
                    continue
                last_c = c5[-1]["close"]
                if last_c <= 0:
                    continue
                ext_candles = []
                for row in c5:
                    dt_s = row["date"]
                    try:
                        hh, mm = map(int, dt_s.split(" ")[1].split(":")[:2])
                        m_day = hh * 60 + mm
                    except Exception:
                        continue
                    if session_code == "pre" and m_day < 570:
                        ext_candles.append(row)
                    elif session_code == "after" and m_day >= 960:
                        ext_candles.append(row)

                if ext_candles:
                    ext_vol = sum(r["volume"] for r in ext_candles)
                    base_p = snap.get(sym, {}).get("price") or last_c
                    pct_val = snap.get(sym, {}).get("pct") or 0.0
                    snap[sym] = {
                        "price": round(last_c, 3),
                        "pct": round(pct_val, 2),
                        "vol": max(ext_vol, snap.get(sym, {}).get("vol") or 0.0)
                    }
            except Exception:
                continue

        if len(snap) >= 20:
            print(f"[FMP-EXTENDED-{session_code.upper()}] Loaded {len(snap)} tickers via FMP")
            return snap

    if session_code not in ("pre", "after"):
        return snap

    # 2. احتياطي yfinance إذا لم يرجع FMP كفاية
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
                if sym in snap:
                    continue
                try:
                    if single_mode:
                        sub = df
                    elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                        sub = df[sym]
                    elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(1):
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
                    last_price = float(sub["Close"].iloc[-1])
                    if last_price <= 0:
                        continue
                    today_mask = sub.index.strftime("%Y-%m-%d") == today_ny_str
                    mins_arr = sub.index.hour * 60 + sub.index.minute
                    if session_code == "pre":
                        pre_df = sub[today_mask & (mins_arr < 570)]
                        prev_df = sub[~today_mask]
                        if pre_df.empty or prev_df.empty:
                            continue
                        ref_close = float(prev_df["Close"].iloc[-1])
                        ext_vol = float(pre_df["Volume"].fillna(0).sum())
                    else:
                        after_df = sub[today_mask & (mins_arr >= 960)]
                        reg_df = sub[today_mask & (mins_arr < 960)]
                        if after_df.empty:
                            continue
                        if not reg_df.empty:
                            ref_close = float(reg_df["Close"].iloc[-1])
                        else:
                            prev_df = sub[~today_mask]
                            ref_close = float(prev_df["Close"].iloc[-1]) if not prev_df.empty else last_price
                        ext_vol = float(after_df["Volume"].fillna(0).sum())
                    pct = ((last_price - ref_close) / ref_close * 100.0) if ref_close > 0 else 0.0
                    snap[sym] = {"price": round(last_price, 3), "pct": round(pct, 2), "vol": ext_vol}
                except Exception:
                    continue
        print(f"[EXTENDED-{session_code.upper()}] Total extended tickers: {len(snap)}")
    except Exception as e:
        print(f"[EXTENDED] Error: {e}")
    return snap


def fetch_nasdaq_screener_candidates(session):
    """سحب مجموعتين منفصلتين: (1) مرشحي الزخم و (2) مرشحي الارتكاز والقيعان لضمان ظهور المسارين دائماً"""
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
            rows = []
            for _attempt in range(2):
                try:
                    r = requests.get(url, headers=headers, timeout=22)
                    if r.status_code == 200:
                        rows = ((r.json().get("data") or {}).get("rows")) or []
                        if rows:
                            break
                except Exception as _e:
                    print(f"[NASDAQ API] Retry {_attempt+1} for {exch}: {_e}")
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

                # 1. حوض مرشحي الزخم
                if pct >= 6.0 or vol >= min_vol_mom:
                    obj_m = dict(base_obj)
                    obj_m["_rank"] = (max(pct, 0) * 3.5) + (vol / 250_000)
                    momentum_pool[sym] = obj_m

                # 2. حوض مرشحي الارتكاز (يدعم جفاف السيولة الحاد 5K+ للأسهم فوق $0.50 مثل TNMG، و 15K+ لما دونها)
                is_valid_pivot_vol = (vol >= 5_000 and prc >= 0.50) or (vol >= 15_000)
                if -20.0 <= pct <= 3.0 and is_valid_pivot_vol and prc <= 6.0:
                    obj_p = dict(base_obj)
                    # أولوية إضافية لأسهم المايكرو-كاب (قيمة سوقية <= 25M) لصيد قيعان الفلوت الخفيف بجفاف السيولة
                    micro_bonus = 5.0 if (mcap is not None and mcap <= 25_000_000) else 0.0
                    obj_p["_rank"] = abs(min(pct, 0)) * 2.0 + min(vol / 100_000, 8.0) + micro_bonus
                    pivot_pool[sym] = obj_p
        except Exception as e:
            print(f"[NASDAQ API] Error for {exch}: {e}")

    top_mom = sorted(momentum_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:100]
    top_piv = sorted(pivot_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:120]

    combined = {}
    for item in top_mom + top_piv:
        combined[item["symbol"]] = item

    print(f"[DISCOVERY] Momentum pool: {len(top_mom)} | Pivot pool: {len(top_piv)} | Unique total: {len(combined)}")
    return list(combined.values())


def fetch_yahoo_live_movers(session):
    """سحب المتحركين اللحظيين (بري-ماركت / الأكثر ارتفاعاً / الأكثر نشاطاً) من Yahoo Finance لاقتناص قفزات البري-ماركت مثل AUUD و BZAI"""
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
                # اختيار السعر الأنسب حسب الجلسة (بري-ماركت أو أفتر-آورز أو رسمي)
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
    if movers:
        print(f"[YAHOO MOVERS] Discovered {len(movers)} live small-cap movers")
    return list(movers.values())


def get_fmp_list(session):
    combined = {}

    # 1. أولوية للمتحركين اللحظيين (بري-ماركت + أكثر ارتفاعاً) عشان ما تفوتنا قفزات مثل AUUD و BZAI
    for item in fetch_yahoo_live_movers(session):
        combined[item["symbol"]] = item

    for item in fetch_nasdaq_screener_candidates(session):
        if item["symbol"] not in combined:
            combined[item["symbol"]] = item

    if FMP_KEY:
        gainers_urls = [
            f"https://financialmodelingprep.com/api/v3/stock_market/gainers?apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/stable/biggest-gainers?apikey={FMP_KEY}"
        ]
        for item in fetch_fmp_endpoints(gainers_urls):
            if not isinstance(item, dict):
                continue
            sym = str(item.get("symbol") or "").strip().upper()
            prc = parse_num(item.get("price"))
            pct = parse_num(item.get("changesPercentage")) or 0.0
            if sym and "." not in sym and len(sym) <= 5 and prc and MIN_STOCK_PRICE <= prc <= MAX_STOCK_PRICE:
                if sym not in combined:
                    combined[sym] = {
                        "symbol": sym,
                        "companyName": item.get("name") or sym,
                        "marketCap": item.get("marketCap"),
                        "exchangeShortName": item.get("exchange") or "NASDAQ",
                        "industry": "غير محدد",
                        "live_price": prc,
                        "live_pct": pct,
                        "live_vol": parse_num(item.get("volume")) or 0.0
                    }

    return list(combined.values())[:230]


def fetch_nasdaq_ipos():
    additions = []
    n100_urls = [
        f"https://financialmodelingprep.com/stable/historical-nasdaq-constituent?apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/historical/nasdaq_constituent?apikey={FMP_KEY}"
    ]
    for item in fetch_fmp_endpoints(n100_urls)[:15]:
        if isinstance(item, dict) and item.get("symbol"):
            sym = item.get("symbol")
            additions.append({
                "symbol": sym,
                "company": item.get("addedSecurity") or item.get("reason") or "إضافة لمؤشر ناسداك 100",
                "date": item.get("date", ""),
                "priceRange": "إضافة مؤشر Nasdaq-100",
                "exchange": "Nasdaq-100",
                "float": get_float_shares(sym)
            })

    start = now_ksa().strftime("%Y-%m-%d")
    end = (now_ksa() + timedelta(days=30)).strftime("%Y-%m-%d")
    debut_urls = [
        f"https://financialmodelingprep.com/stable/ipos-calendar?from={start}&to={end}&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/ipo_calendar?from={start}&to={end}&apikey={FMP_KEY}"
    ]
    for item in fetch_fmp_endpoints(debut_urls):
        if not isinstance(item, dict):
            continue
        exchange = str(item.get("exchange", "")).upper()
        if exchange and "NASDAQ" not in exchange and "NYSE" not in exchange:
            continue
        company = item.get("company", "") or item.get("companyName", "")
        if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
            continue
        sym = item.get("symbol", "N/A")
        additions.append({
            "symbol": sym,
            "company": company or "إدراج جديد في ناسداك",
            "date": item.get("date", ""),
            "priceRange": f"سعر الإدراج: {item.get('priceRange', 'غير محدد')}",
            "exchange": "إدراج جديد",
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


def fetch_stock_news(symbol):
    news_items = []
    try:
        for n in (yf.Ticker(symbol).news or [])[:3]:
            content = n.get("content", n)
            title = content.get("title") or n.get("title")
            link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or f"https://finance.yahoo.com/quote/{symbol}/news"
            publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
            published_at = format_news_time(n, content)
            if title:
                news_items.append({
                    "title": translate_to_arabic(title),
                    "title_en": title,
                    "sentiment": analyze_sentiment(title),
                    "publisher": publisher,
                    "published_at": published_at,
                    "link": link
                })
    except Exception:
        pass
    return news_items


def fetch_market_news():
    market_news = []
    seen = set()

    if FMP_KEY:
        urls = [
            f"https://financialmodelingprep.com/stable/news/stock-latest?page=0&limit=25&apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v3/stock_news?limit=25&apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/stable/news/general-latest?page=0&limit=25&apikey={FMP_KEY}"
        ]
        raw = fetch_fmp_endpoints(urls)
        for item in raw[:25]:
            if not isinstance(item, dict):
                continue
            title = item.get("title")
            if not title or title in seen:
                continue
            if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                continue
            seen.add(title)
            sym = item.get("symbol") or "السوق العام"
            link = item.get("url") or item.get("link") or "https://finance.yahoo.com/news/"
            publisher = item.get("publisher") or item.get("site") or "Market News"
            published_at = format_iso_or_ts_ksa(item.get("publishedDate") or item.get("date"))
            market_news.append({
                "symbol": sym,
                "title": translate_to_arabic(title),
                "title_en": title,
                "sentiment": analyze_sentiment(title),
                "publisher": publisher,
                "published_at": published_at,
                "link": link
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
    """نظام تقييم متدرج من 100 نقطة بدون تكدّس عند السقف إلا للحالات المكتملة فعلاً"""
    score = 0.0
    track = s.get("track", "")
    status = str(s.get("status", ""))
    price = s.get("price") or 0
    vwap = s.get("vwap") or 0
    rsi = s.get("rsi") if s.get("rsi") is not None else 50

    # 1. Former Runner (حد أقصى 14 نقطة)
    if s.get("former_runner"):
        score += 14.0

    # 2. الفلوت (حد أقصى 16 نقطة)
    f_num = parse_shares_str(s.get("float"))
    if f_num:
        if f_num <= 5_000_000:
            score += 16.0
        elif f_num <= 15_000_000:
            score += 10.0
        elif f_num <= 25_000_000:
            score += 5.0

    # 3. الشورت وتكلفة الاقتراض (حد أقصى 14 نقطة)
    fee = s.get("borrow_fee_num")
    short_avail = s.get("short_avail_num")
    if fee is not None and fee >= 50.0:
        score += 10.0
    elif fee is not None and fee >= 20.0:
        score += 6.0
    if short_avail is not None and short_avail <= 50_000:
        score += 4.0

    # 4. التمركز حول VWAP (حد أقصى 8 نقاط)
    if vwap > 0 and price >= vwap:
        score += 8.0

    # 5. المسار الفني (حد أقصى 48 نقطة)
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
                score += 16.0
            else:
                score += min(spike * 0.65, 24.0)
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
    """توليد تقييم الثقة وتوقع مشروط واقعي بناءً على المعطيات الفنية والسلوكية"""
    score = float(s.get("score") or 0.0)
    track = s.get("track", "")
    status = str(s.get("status", ""))
    vwap = s.get("vwap")
    entry = s.get("entry")
    stop = s.get("stop")
    target20 = s.get("target20")
    r1 = s.get("r1")
    red_flag = bool(s.get("red_flag") or "خطر تخفيف" in status)

    # تحويل النقاط الداخلية إلى نسبة احتمالية واقعية (بحد أقصى 88% لتجنب المبالغة)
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
            grade = "B (ممتد - انتظر تراجع)"
            forecast = (
                f"السهم ممتد؛ يُرجّح تراجعه لاختبار منطقة ${entry} (قرب VWAP) "
                f"قبل استئناف الصعود نحو ${target20}، ويلغى السيناريو بكسر ${stop}."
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


def select_and_rank_stocks(stock_list, session):
    """انتقاء النخبة: حد أقصى 8 صفقات (حتى 5 زخم + 3 ارتكاز)، تقييم >= 65، واستبعاد أخبار التخفيف/الإفلاس خلال آخر 48 ساعة"""
    qualified = []
    for s in stock_list:
        s["score"] = compute_quality_score(s)
        build_stock_forecast(s)
        status_str = str(s.get("status", ""))
        has_red = bool(s.get("red_flag") or "خطر تخفيف" in status_str)
        if has_red:
            continue
        if float(s.get("score") or 0.0) < 65.0:
            continue
        qualified.append(s)

    mom_list = [s for s in qualified if s.get("track") == "momentum"]
    piv_list = [s for s in qualified if s.get("track") == "pivot"]

    mom_list.sort(key=lambda x: x["score"], reverse=True)
    piv_list.sort(key=lambda x: x["score"], reverse=True)

    max_m = min(int(session.get("max_momentum", 5)), 5)
    max_p = min(int(session.get("max_pivot", 3)), 3)

    selected = mom_list[:max_m] + piv_list[:max_p]
    selected.sort(key=lambda x: x["score"], reverse=True)
    return selected[:8]


def filter_dead_old_stocks(old_stocks, new_syms):
    """تنظيف الواجهة تلقائياً: استبعاد الأسهم القديمة التي ضربت الوقف أو تراجعت بأكثر من 10%"""
    kept = []
    check_syms = [s["symbol"] for s in old_stocks if s["symbol"] not in new_syms]
    live_prices = {}

    if check_syms:
        try:
            single_mode = len(check_syms) == 1
            df = yf.download(
                tickers=check_syms if not single_mode else check_syms[0],
                period="1d",
                interval="5m",
                group_by="ticker",
                prepost=True,
                threads=True,
                progress=False
            )
            if df is not None and not df.empty:
                for sym in check_syms:
                    try:
                        if single_mode:
                            sub = df
                        elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                            sub = df[sym]
                        elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(1):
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
            # استبعاد سهم الزخم إذا ضرب الوقف أو هبط بأكثر من 10%
            if s.get("track") == "momentum" and (curr <= stop or curr <= orig_prc * 0.90):
                print(f"[CLEANUP] Dropped dead momentum stock {sym} (curr: {curr:.3f}, stop: {stop})")
                continue
            # تحديث السعر الحالي للسهم المحتفظ به
            s["price"] = round(curr, 3)
        kept.append(s)
    return kept


def merge_daily_stocks(old_stocks, new_stocks, session):
    """دمج الأسهم: أسهم الزخم تتجدد في كل جلسة ولا تُرحّل من جلسة أو يوم سابق، بينما أسهم الارتكاز تبقى ما دامت حية"""
    new_syms = {s["symbol"] for s in new_stocks}
    alive_old = filter_dead_old_stocks(old_stocks, new_syms)

    merged = {}
    for s in alive_old:
        # أسهم الزخم يومية/لحظية وتُقفل بنهاية اليوم ولا تُرحّل كسهم قديم
        if s.get("track") == "momentum":
            continue
        sym = s["symbol"]
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num = get_float_num(sym)
            s["float"] = format_shares(f_num)
        if is_float_allowed(s.get("track"), f_num):
            if "news" not in s:
                s["news"] = fetch_stock_news(sym)
            if has_recent_red_flag(s.get("news")) and "خطر تخفيف" not in str(s.get("status", "")):
                s["red_flag"] = True
                s["status"] = f"{s.get('status', '')} 🚨 خطر تخفيف/إفلاس".strip()
            s.update(get_short_info(sym, s.get("ce_exchange", "nasdaq")))
            merged[sym] = s

    for s in new_stocks:
        sym = s["symbol"]
        merged[sym] = s

    return select_and_rank_stocks(list(merged.values()), session)


def _safe_series(df, col_name):
    """استخراج عمود رقمي كـ Series بأمان حتى لو كان DataFrame بصف واحد أو أعمدة متعددة المستويات"""
    col = df[col_name]
    if hasattr(col, "ndim") and col.ndim > 1:
        col = col.iloc[:, 0]
    return col.dropna()


def _parse_history_start_ny(h):
    """تحديد وقت الرصد الدقيق بتوقيت نيويورك لمنع احتساب قمم أو قيعان قبل دخول الإشارة"""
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


def _parse_fmp_dt_ny(dt_str):
    if not dt_str:
        return None
    s = str(dt_str).strip()[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=NY_TZ)
        except Exception:
            continue
    return None


def update_history(history, qualified_stocks, today_str, session_code="regular"):
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    # مسح كل النتائج السابقة بالكامل قبل فتح بري-ماركت يوم 2026-12-15 (04:00 ص نيويورك = 12:00 ظهراً السعودية)
    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []

    # الاحتفاظ فقط بالصفقات الجديدة التي سُجّلت فعلياً ابتداءً من جلسة نيويورك 2026-12-15
    history = [
        h for h in history
        if (h.get("ny_date") or "") >= PERF_START_DATE
    ]

    existing_keys = {(h["symbol"], h.get("ny_date") or h["date"]) for h in history}

    # لا نضيف أي صفقات جديدة إلى سجل «مستوانا» أثناء إغلاق السوق؛ التسجيل يبدأ مع فتح البري-ماركت
    now_ts = int(datetime.now(timezone.utc).timestamp())
    for s in qualified_stocks:
        if session_code == "closed":
            continue
        key = (s["symbol"], ny_today)
        if key not in existing_keys:
            history.insert(0, {
                "symbol": s["symbol"], "track": s["track"],
                "date": today_str, "ny_date": ny_today,
                "scanned_at": s["scanned_at"],
                "scanned_ts": now_ts,
                "signal_price": s["price"],
                "entry": s["entry"], "stop": s["stop"],
                "target10": s.get("target10") or round(s["entry"] * 1.10, 3),
                "target20": s["target20"], "target30": s["target30"],
                "current_price": s["price"], "change_pct": 0.0, "max_pct": 0.0,
                "status": "نشط", "closed": False
            })
            existing_keys.add(key)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=5)).strftime("%Y-%m-%d"))
    history = [h for h in history if h.get("date", "") >= cutoff][:25]

    # سحب الأسعار اللحظية لكل الصفقات المفتوحة دفعة واحدة عبر FMP (طلب واحد فقط)
    open_syms = list({h["symbol"] for h in history if not h.get("closed")})
    fmp_live = fetch_fmp_batch_quotes(open_syms) if (FMP_KEY and open_syms) else {}

    for h in history:
        entry_ref = h.get("entry") or h.get("signal_price") or 0
        if not h.get("target10"):
            h["target10"] = round(entry_ref * 1.10, 3)
        if not h.get("target30"):
            h["target30"] = round(entry_ref * 1.30, 3)

        if h.get("status") == "حقق الهدف":
            h["status"] = "حقق هدف 30%" if (h.get("max_pct") or 0) >= 30.0 else "حقق هدف 20%"

        sig_date = h.get("date", today_str)
        sig_ny_date = h.get("ny_date")
        if not sig_ny_date:
            sc_at = str(h.get("scanned_at") or "").upper()
            if "AM" in sc_at:
                try:
                    hr_part = int(sc_at.split(":")[0])
                    if hr_part == 12 or hr_part < 4:
                        sig_ny_date = (datetime.strptime(sig_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
                except Exception:
                    pass
            if not sig_ny_date:
                sig_ny_date = sig_date
            h["ny_date"] = sig_ny_date

        is_momentum = h.get("track") == "momentum"
        session_ended = (sig_ny_date < ny_today) or (sig_ny_date == ny_today and ny_mins >= 1200)

        if h.get("closed"):
            if h.get("status") == "نشط":
                h["status"] = "فشل (انتهى اليوم)" if is_momentum else "نشط"
            continue

        prev_status = h.get("status", "نشط")
        already_hit_20 = prev_status in ("حقق هدف 20%", "حقق هدف 30%")
        already_hit_10 = prev_status in ("حقق هدف 10%", "حقق هدف 20%", "حقق هدف 30%")

        start_ny = _parse_history_start_ny(h)

        try:
            base = float(h.get("signal_price") or 0)
            if base <= 0:
                base = 1.0
            t10 = float(h.get("target10") or round(base * 1.10, 3))
            t20 = float(h.get("target20") or round(base * 1.20, 3))
            t30 = float(h.get("target30") or round(base * 1.30, 3))
            stop_mult = 0.90 if is_momentum else 0.92
            stop_pct_limit = -10.0 if is_momentum else -8.0
            stop = float(h.get("stop") or round(base * stop_mult, 3))

            curr = float(h.get("current_price") or base)
            if h["symbol"] in fmp_live and fmp_live[h["symbol"]].get("price"):
                curr = round(float(fmp_live[h["symbol"]]["price"]), 3)

            high_win = curr
            low_win = curr
            got_post_signal_bars = False

            # 1. فحص الشموع اللحظية (5m) من بعد وقت الرصد فقط (لمنع الوقف الوهمي مثل POAS)
            c5 = fetch_fmp_intraday_5m(h["symbol"], sig_ny_date if is_momentum else None)
            if c5:
                post_c5 = []
                for r in c5:
                    r_dt = _parse_fmp_dt_ny(r.get("date"))
                    if r_dt is None:
                        continue
                    if is_momentum and r_dt.strftime("%Y-%m-%d") != sig_ny_date:
                        continue
                    if start_ny is not None and r_dt < start_ny:
                        continue
                    post_c5.append(r)
                if post_c5:
                    got_post_signal_bars = True
                    curr = round(float(post_c5[-1]["close"]), 3)
                    high_win = max(high_win, round(max(r["high"] for r in post_c5), 3))
                    low_win = min(low_win, round(min(r["low"] for r in post_c5), 3))

            if not got_post_signal_bars:
                try:
                    idf = yf.download(h["symbol"], period="5d", interval="5m", prepost=True, progress=False)
                    if idf is not None and not idf.empty:
                        idx_ny = idf.index
                        if idx_ny.tz is None:
                            idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
                        else:
                            idx_ny = idx_ny.tz_convert(NY_TZ)
                        idf = idf.copy()
                        idf.index = idx_ny
                        if is_momentum:
                            sub_i = idf[idf.index.strftime("%Y-%m-%d") == sig_ny_date]
                        else:
                            sub_i = idf[idf.index.strftime("%Y-%m-%d") >= sig_ny_date]
                        if start_ny is not None:
                            sub_i = sub_i[sub_i.index >= start_ny]
                        if not sub_i.empty:
                            got_post_signal_bars = True
                            ic_s = _safe_series(sub_i, "Close")
                            ih_s = _safe_series(sub_i, "High")
                            il_s = _safe_series(sub_i, "Low")
                            if not ic_s.empty:
                                curr = round(float(ic_s.iloc[-1]), 3)
                            if not ih_s.empty:
                                high_win = max(high_win, round(float(ih_s.max()), 3))
                            if not il_s.empty:
                                low_win = min(low_win, round(float(il_s.min()), 3))
                except Exception:
                    pass

            # 2. لأسهم الارتكاز متعددة الأيام فقط: فحص الأيام اللاحقة بعد يوم الرصد بالشموع اليومية
            if not is_momentum and ny_today > sig_ny_date:
                df = yf.download(h["symbol"], period="7d", interval="1d", prepost=True, progress=False)
                if df is not None and not df.empty:
                    sub_after = df[df.index.strftime("%Y-%m-%d") > sig_ny_date]
                    if not sub_after.empty:
                        c_s = _safe_series(sub_after, "Close")
                        h_s = _safe_series(sub_after, "High")
                        l_s = _safe_series(sub_after, "Low")
                        if not c_s.empty and not got_post_signal_bars:
                            curr = round(float(c_s.iloc[-1]), 3)
                        if not h_s.empty:
                            high_win = max(high_win, round(float(h_s.max()), 3))
                        if not l_s.empty:
                            low_win = min(low_win, round(float(l_s.min()), 3))

            h["current_price"] = curr
            h["change_pct"] = round(((curr - base) / base) * 100, 1)
            win_max_pct = round(((high_win - base) / base) * 100, 1)
            h["max_pct"] = max(float(h.get("max_pct") or 0.0), win_max_pct)

            # إغلاق فوري عند +20% / +30% أو الوقف (من بعد وقت الرصد فقط)، مع تثبيت +10% كهدف أول
            if high_win >= t30 or h["max_pct"] >= 30.0 or h["change_pct"] >= 30.0:
                h["status"] = "حقق هدف 30%"
                h["closed"] = True
            elif already_hit_20 or high_win >= t20 or h["max_pct"] >= 20.0 or h["change_pct"] >= 20.0:
                h["status"] = "حقق هدف 20%"
                h["closed"] = True
            elif already_hit_10 or high_win >= t10 or h["max_pct"] >= 10.0 or h["change_pct"] >= 10.0:
                h["status"] = "حقق هدف 10%"
                if is_momentum and session_ended:
                    h["closed"] = True
            elif low_win <= stop or curr <= stop or h["change_pct"] <= stop_pct_limit:
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            else:
                if is_momentum and session_ended:
                    h["status"] = "فشل (انتهى اليوم)"
                    h["closed"] = True
                else:
                    h["status"] = "نشط"
        except Exception:
            if is_momentum and session_ended and not already_hit_10:
                h["status"] = "فشل (انتهى اليوم)"
                h["closed"] = True
            continue
    return history


def fetch_candidates(session):
    print(f"[SESSION] Active market session: {session['label']}")
    res = get_fmp_list(session)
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
    # حظر إشارات الزخم الجديدة في آخر ساعة ونصف قبل الإغلاق (بعد 2:30 PM نيويورك = 10:30 PM السعودية) لتجنب وقت التصريف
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
                curr_vol = ext_snap[sym]["vol"]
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
            rvol = (curr_vol / avg_vol10) if avg_vol10 > 0 else 1.0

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

            # 1. مسار الزخم المضبوط (منع مطاردة القمم + حظر آخر ساعة ونصف + ثبات أعلى VWAP وبُعد <= 15% عنه)
            vwap_ok = (vwap is None) or (price >= vwap and ((price - vwap) / max(vwap, 1e-6) * 100.0) <= 15.0)
            if not block_late_momentum:
                if day_change_pct >= session["min_spike_pct"] and day_change_pct <= 45.0 and curr_vol >= session["min_spike_vol"] and vwap_ok:
                    track = "momentum"
                    status = f"انفجار زخم (+{day_change_pct:.0f}%)"
                elif rsi >= 52 and price >= ma20 and rvol >= session["min_rvol"] and curr_vol >= session["min_reg_vol"] and day_change_pct <= 45.0 and vwap_ok:
                    track = "momentum"
                    status = "زخم نشط"

            # 2. مسار الارتكاز (يشترط شمعة توقف نزيف أو تباطؤ MACD لكل مناطق RSI لمنع السكاكين الساقطة)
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
            elif day_change_pct >= 50.0 and vwap and vwap < price:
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

            stock_news = fetch_stock_news(sym)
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

    selected = select_and_rank_stocks(stocks, session)
    # حساب الـ VWAP اللحظي الحقيقي لأفضل الأسهم المختارة، ثم استبعاد أي زخم تحت VWAP أو ممتد > 15% فوقه
    selected = enrich_with_intraday_vwap(selected)
    filtered_selected = []
    for s in selected:
        if s.get("track") == "momentum":
            if s.get("last_5m_green") is False:
                print(f"[CANDLE FILTER] Dropped red 5m dumping candle for momentum {s['symbol']}")
                continue
            if s.get("vwap") and s["vwap"] > 0:
                dist_pct = ((s["price"] - s["vwap"]) / s["vwap"]) * 100.0
                if s["price"] < s["vwap"] or dist_pct > 15.0:
                    print(f"[VWAP FILTER] Dropped extended/weak momentum {s['symbol']} (price={s['price']}, vwap={s['vwap']}, dist={dist_pct:.1f}%)")
                    continue
        filtered_selected.append(s)
    selected = select_and_rank_stocks(filtered_selected, session)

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

    # 1. تحديث سجل الصفقات أولاً لاكتشاف أي سهم وصل هدفه أو ضرب وقفه وإغلاقه فوراً
    history = update_history(old_data.get("history", []), [], today_str, session["code"])
    closed_today_syms = {
        h["symbol"] for h in history
        if h.get("closed") and (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
    }

    # 2. سحب المرشحين الجدد واستبعاد أي سهم تم إغلاقه اليوم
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

    # 3. تسجيل الأسهم الجديدة المؤهلة في السجل وفحصها فوراً، ثم إخراج أي سهم يُغلق منها من الرادار
    history = update_history(history, stocks, today_str, session["code"])
    closed_today_syms = {
        h["symbol"] for h in history
        if h.get("closed") and (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
    }
    stocks = [s for s in stocks if s["symbol"] not in closed_today_syms][:8]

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
