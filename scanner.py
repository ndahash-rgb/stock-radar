import os
import re
import json
import requests
import yfinance as yf
from urllib.parse import quote
from datetime import datetime, timezone, timedelta

FMP_KEY = os.getenv("FMP_API_KEY")
EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]
KSA_TZ = timezone(timedelta(hours=3))
PERF_START_DATE = "2026-12-14"
FLOAT_CACHE = {}

# حدود الأسهم الحرة حسب الاستراتيجية
MAX_FLOAT_PIVOT = 50_000_000     # 50M كحد أقصى للارتكاز (Track A)
MAX_FLOAT_MOMENTUM = 20_000_000  # 20M كحد أقصى للزخم (Track B)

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


def format_shares(num):
    if not num or num <= 0:
        return "—"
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
    s = str(s).strip().upper()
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


def get_float_num(symbol, fallback_mcap=None, fallback_price=None):
    if not symbol or symbol == "N/A":
        return None
    if symbol in FLOAT_CACHE and FLOAT_CACHE[symbol] is not None:
        return FLOAT_CACHE[symbol]

    raw_val = None

    # 1) FMP API (الأدق والأسرع)
    if FMP_KEY:
        fmp_urls = [
            f"https://financialmodelingprep.com/stable/shares-float?symbol={symbol}&apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v4/shares_float?symbol={symbol}&apikey={FMP_KEY}"
        ]
        for url in fmp_urls:
            try:
                r = requests.get(url, timeout=10)
                data = r.json()
                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                    raw = data[0].get("floatShares") or data[0].get("outstandingShares")
                    if raw and float(raw) > 0:
                        raw_val = float(raw)
                        break
            except Exception:
                continue

    # 2) yfinance fast_info ثم info
    if raw_val is None:
        try:
            t = yf.Ticker(symbol)
            fi = getattr(t, "fast_info", None)
            if fi:
                sh = fi.get("shares") if hasattr(fi, "get") else getattr(fi, "shares", None)
                if sh and float(sh) > 0:
                    raw_val = float(sh)
            if raw_val is None:
                info = t.info or {}
                raw_float = info.get("floatShares") or info.get("sharesOutstanding")
                if raw_float and float(raw_float) > 0:
                    raw_val = float(raw_float)
        except Exception:
            pass

    # 3) احتياطي: القيمة السوقية ÷ السعر
    if raw_val is None and fallback_mcap and fallback_price:
        try:
            mcap = float(fallback_mcap)
            prc = float(fallback_price)
            if mcap > 0 and prc > 0:
                raw_val = mcap / prc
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
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    return round(float(100 - (100 / (1 + rs.iloc[-1]))), 1)


def analyze_candle_behavior(df):
    """
    تحليل سلوك الشموع والحجم لاكتشاف:
    - شمعة دوجي (Doji) أو مطرقة (Hammer / ذيل سفلي طويل)
    - ارتداد من قاع (Spring / Reclaim)
    - جفاف السيولة البيعية (Volume Dry-up)
    """
    try:
        o = float(df["Open"].squeeze().iloc[-1])
        h = float(df["High"].squeeze().iloc[-1])
        l = float(df["Low"].squeeze().iloc[-1])
        c = float(df["Close"].squeeze().iloc[-1])
        prev_c = float(df["Close"].squeeze().iloc[-2])

        vol_series = df["Volume"].squeeze()
        curr_vol = float(vol_series.iloc[-1])
        avg_vol10 = float(vol_series.tail(10).mean()) if len(vol_series) >= 10 else curr_vol

        rng = max(h - l, 1e-6)
        body = abs(c - o)
        lower_wick = min(o, c) - l

        is_doji = (body / rng) <= 0.22
        is_hammer = (lower_wick / rng) >= 0.45 and (body / rng) <= 0.38
        is_green_bounce = c > o and c >= prev_c
        is_vol
