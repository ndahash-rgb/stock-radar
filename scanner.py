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
        is_vol_dryup = avg_vol10 > 0 and curr_vol <= (avg_vol10 * 0.85)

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


def analyze_sentiment(title):
    t = title.lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in t)
    neg = sum(1 for w in NEGATIVE_WORDS if w in t)
    if pos > neg:
        return "positive"
    elif neg > pos:
        return "negative"
    return "neutral"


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


def format_news_time(n, content):
    try:
        pub_str = content.get("pubDate") or n.get("pubDate")
        if pub_str and isinstance(pub_str, str):
            dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
            dt_ksa = dt.astimezone(KSA_TZ)
            return dt_ksa.strftime("%Y-%m-%d | %I:%M %p")
        ts = n.get("providerPublishTime") or content.get("providerPublishTime")
        if ts:
            dt_ksa = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(KSA_TZ)
            return dt_ksa.strftime("%Y-%m-%d | %I:%M %p")
    except Exception:
        pass
    return ""


def fetch_fmp_endpoints(urls):
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                return data
        except Exception as e:
            print(f"Request error: {e}")
    return []


def get_fmp_list():
    # مرونة الفوليوم (volumeMoreThan=5000) لالتقاط أسهم التجميع ذات السيولة الجافة مثل BRTX و TNMG
    urls = [
        f"https://financialmodelingprep.com/stable/company-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=5000&exchange=NASDAQ,AMEX&limit=120&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/stock-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=5000&exchange=NASDAQ,AMEX&limit=120&apikey={FMP_KEY}"
    ]
    return fetch_fmp_endpoints(urls)


def fetch_nasdaq_ipos():
    additions = []

    n100_urls = [
        f"https://financialmodelingprep.com/stable/historical-nasdaq-constituent?apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/historical/nasdaq_constituent?apikey={FMP_KEY}"
    ]
    raw_n100 = fetch_fmp_endpoints(n100_urls)
    for item in raw_n100[:15]:
        if not isinstance(item, dict):
            continue
        sym = item.get("symbol")
        if sym:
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
    raw_debuts = fetch_fmp_endpoints(debut_urls)
    for item in raw_debuts:
        if not isinstance(item, dict):
            continue
        exchange = str(item.get("exchange", "")).upper()
        if exchange and "NASDAQ" not in exchange:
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
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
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
        url = f"https://api.nasdaq.com/api/calendar/earnings?date={date_str}"
        try:
            r = requests.get(url, headers=headers, timeout=15)
            rows = (r.json().get("data") or {}).get("rows") or []
            for item in rows[:10]:
                sym = item.get("symbol")
                if not sym or "." in sym:
                    continue
                t_raw = str(item.get("time", "")).lower()
                if "pre" in t_raw:
                    t_label = "قبل افتتاح السوق"
                elif "after" in t_raw:
                    t_label = "بعد إغلاق السوق"
                else:
                    t_label = "غير محدد"

                eps_fc = item.get("epsForecast") or "—"
                ly_eps = item.get("lastYearEPS") or "—"
                sentiment = evaluate_earnings_sentiment(eps_fc, ly_eps)

                earnings.append({
                    "symbol": sym,
                    "date": date_str,
                    "time": t_label,
                    "eps": eps_fc,
                    "lastYearEps": ly_eps,
                    "revenue": item.get("marketCap") or "—",
                    "sentiment": sentiment
                })
        except Exception as e:
            print(f"Nasdaq earnings error for {date_str}: {e}")
            continue

    return earnings[:35]


def fetch_stock_news(symbol, float_str="—"):
    news_items = []
    try:
        raw_news = yf.Ticker(symbol).news or []
        for n in raw_news[:2]:
            content = n.get("content", n)
            title = content.get("title") or n.get("title")
            link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or f"https://finance.yahoo.com/quote/{symbol}/news"
            publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
            published_at = format_news_time(n, content)
            if title:
                sentiment = analyze_sentiment(title)
                title_ar = translate_to_arabic(title)
                news_items.append({
                    "symbol": symbol,
                    "float": float_str,
                    "title": title_ar,
                    "title_en": title,
                    "sentiment": sentiment,
                    "publisher": publisher,
                    "published_at": published_at,
                    "link": link
                })
    except Exception:
        pass
    return news_items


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
        return False
    limit = MAX_FLOAT_PIVOT if track == "pivot" else MAX_FLOAT_MOMENTUM
    return float_num <= limit


def merge_daily_stocks(old_stocks, new_stocks):
    merged = {}
    order = []

    for s in old_stocks:
        sym = s["symbol"]
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num = get_float_num(sym)
            s["float"] = format_shares(f_num)
        if is_float_allowed(s.get("track"), f_num):
            merged[sym] = s
            order.append(sym)

    for s in new_stocks:
        sym = s["symbol"]
        merged[sym] = s
        if sym in order:
            order.remove(sym)
        order.insert(0, sym)

    return [merged[sym] for sym in order]


def merge_daily_news(old_news, new_news):
    valid_old = [n for n in old_news if n.get("sentiment") and n.get("title_en")]
    seen = set()
    combined = []
    for n in new_news + valid_old:
        key = (n.get("symbol"), n.get("title_en") or n.get("title"))
        if key not in seen:
            seen.add(key)
            if not n.get("float") or n.get("float") == "—":
                n["float"] = get_float_shares(n.get("symbol"))
            combined.append(n)
    return combined[:35]


def update_history(history, new_stocks, today_str):
    if today_str < PERF_START_DATE:
        return []

    history = [h for h in history if h.get("date", "") >= PERF_START_DATE]
    existing_keys = {(h["symbol"], h["date"]) for h in history}

    for s in new_stocks:
        key = (s["symbol"], today_str)
        if key not in existing_keys:
            history.insert(0, {
                "symbol": s["symbol"],
                "track": s["track"],
                "date": today_str,
                "scanned_at": s["scanned_at"],
                "signal_price": s["price"],
                "entry": s["entry"],
                "stop": s["stop"],
                "target20": s["target20"],
                "current_price": s["price"],
                "change_pct": 0.0,
                "max_pct": 0.0,
                "status": "نشط"
            })
            existing_keys.add(key)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=7)).strftime("%Y-%m-%d"))
    history = [h for h in history if h.get("date", "") >= cutoff][:40]

    for h in history:
        try:
            df = yf.download(h["symbol"], period="7d", interval="1d", progress=False)
            if not df.empty:
                curr = round(float(df["Close"].squeeze().iloc[-1]), 3)
                h["current_price"] = curr
                base = h["signal_price"] if h["signal_price"] > 0 else 1
                h["change_pct"] = round(((curr - base) / base) * 100, 1)

                sig_date = h.get("date", today_str)
                df_since = df[df.index.strftime("%Y-%m-%d") >= sig_date]
                if not df_since.empty:
                    high_since = round(float(df_since["High"].squeeze().max()), 3)
                else:
                    high_since = curr

                h["max_pct"] = round(((high_since - base) / base) * 100, 1)

                if high_since >= h["target20"] or h["change_pct"] >= 20:
                    h["status"] = "حقق الهدف"
                elif curr <= h["stop"] or h["change_pct"] <= -8:
                    h["status"] = "ضرب الوقف"
                else:
                    h["status"] = "نشط"
        except Exception:
            continue

    return history


def fetch_candidates():
    res = get_fmp_list()
    if not res:
        return [], []

    stocks = []
    all_news = []
    scan_time = now_ksa().strftime("%I:%M %p")

    for item in res:
        if not isinstance(item, dict):
            continue

        desc = f"{item.get('sector','')} {item.get('industry','')} {item.get('companyName','')}".lower()
        if any(k in desc for k in EXCLUDED_KEYWORDS):
            continue

        symbol = item.get("symbol")
        if not symbol:
            continue

        try:
            df = yf.download(symbol, period="3mo", interval="1d", progress=False)
            if df.empty or len(df) < 20:
                continue

            close = df["Close"].squeeze()
            low_s = df["Low"].squeeze()
            price = round(float(close.iloc[-1]), 3)
            rsi = calc_rsi(close)
            ma20 = round(float(close.rolling(20).mean().iloc[-1]), 3)
            has_candle_confirm, candle_signals = analyze_candle_behavior(df)

            track = None
            status = ""

            # Track A: Pivot / Accumulation (النطاق المرن المحدث 15 - 38)
            if price < ma20:
                if 15 <= rsi < 23:
                    track = "pivot"
                    tag = f" ({' + '.join(candle_signals)})" if candle_signals else ""
                    status = f"تطرف بيعي حاد{tag}"
                elif 23 <= rsi <= 29:
                    track = "pivot"
                    tag = f" ({' + '.join(candle_signals)})" if candle_signals else ""
                    status = f"ارتكاز كلاسيكي{tag}"
                elif 30 <= rsi <= 38 and has_candle_confirm:
                    track = "pivot"
                    tag = f" ({' + '.join(candle_signals)})" if candle_signals else ""
                    status = f"إعادة اختبار دعم{tag}"

            # Track B: Momentum (زخم إيجابي فوق متوسط 20)
            if track is None and rsi > 55 and price >= ma20:
                track = "momentum"
                status = "زخم نشط"

            if track is None:
                continue

            # فلترة الأسهم الحرة حسب الاستراتيجية (ارتكاز <= 50M، زخم <= 20M)
            float_num = get_float_num(symbol, item.get("marketCap"), price)
            if not is_float_allowed(track, float_num):
                continue

            float_str = format_shares(float_num)

            # حساب منطقة الدخول الذكية قرب قاع الشمعة/الدعم الفعلي
            recent_low = float(low_s.tail(2).min())
            if track == "pivot":
                entry = round(max(recent_low * 0.995, price * 0.96), 3)
            else:
                entry = round(price * 0.98, 3)

            stop = round(entry * 0.92, 3)
            t20 = round(entry * 1.20, 3)
            t30 = round(entry * 1.30, 3)

            stocks.append({
                "symbol": symbol,
                "name": item.get("companyName", ""),
                "price": price,
                "track": track,
                "status": status,
                "rsi": rsi,
                "ma20": ma20,
                "float": float_str,
                "entry": entry,
                "stop": stop,
                "target20": t20,
                "target30": t30,
                "sector": item.get("industry", "غير محدد"),
                "scanned_at": scan_time
            })

            all_news.extend(fetch_stock_news(symbol, float_str))
        except Exception:
            continue

    return stocks[:20], all_news[:25]


if __name__ == "__main__":
    t_ksa = now_ksa()
    today_str = t_ksa.strftime("%Y-%m-%d")
    updated_str = t_ksa.strftime("%Y-%m-%d | %I:%M %p بتوقيت السعودية")

    old_data = load_existing_data()
    new_stocks, new_news = fetch_candidates()

    if old_data.get("date") == today_str:
        stocks = merge_daily_stocks(old_data.get("stocks", []), new_stocks)
        news = merge_daily_news(old_data.get("news", []), new_news)
    else:
        stocks = new_stocks
        news = new_news

    history = update_history(old_data.get("history", []), new_stocks, today_str)
    ipos = fetch_nasdaq_ipos()
    earnings = fetch_earnings_calendar()

    output = {
        "date": today_str,
        "updated_at": updated_str,
        "stocks": stocks,
        "news": news,
        "history": history,
        "ipos": ipos,
        "earnings": earnings
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved ({today_str}): {len(stocks)} stocks, {len(news)} news, {len(history)} history, {len(ipos)} IPOs, {len(earnings)} earnings.")
