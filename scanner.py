import os
import re
import io
import json
import ftplib
import requests
import yfinance as yf
from urllib.parse import quote
from datetime import datetime, timezone, timedelta

FMP_KEY = os.getenv("FMP_API_KEY")
EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]
KSA_TZ = timezone(timedelta(hours=3))
PERF_START_DATE = "2026-12-14"
FLOAT_CACHE = {}
IBKR_SHORT_MAP = {}
IBKR_LOADED = False

# توسيع حدود الفلوت والسعر لتشمل أسهم المايكرو-كاب والسمول-كاب النشطة
MAX_FLOAT_PIVOT = 75_000_000
MAX_FLOAT_MOMENTUM = 35_000_000
MAX_STOCK_PRICE = 10.0

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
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


def format_shares(num):
    if num is None:
        return "—"
    if num == 0:
        return "0"
    if num < 0:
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


def parse_ibkr_usa_text(text):
    """تحليل ملف IBKR الرسمي usa.txt (المصدر الأساسي لـ ChartExchange)"""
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
    """تحميل ملف الشورت المتاح وفائدة الاقتراض (CTB) من سيرفر IBKR الرسمي مرة واحدة فقط"""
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
                print(f"Loaded IBKR short data for {len(parsed)} tickers from {host}")
                return
        except Exception as e:
            print(f"IBKR FTP ({host}) error: {e}")
            continue


def get_short_info(symbol, ce_exch="nasdaq"):
    """جلب الشورت المتاح ونسبة CTB من بيانات IBKR الرسمية"""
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
                r = requests.get(url, timeout=10)
                data = r.json()
                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                    raw = data[0].get("floatShares") or data[0].get("outstandingShares")
                    if raw and float(raw) > 0:
                        raw_val = float(raw)
                        break
            except Exception:
                continue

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
    s = series.dropna()
    if len(s) <= period:
        return None
    delta = s.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    val = 100 - (100 / (1 + rs.iloc[-1]))
    return round(float(val), 1)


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
        is_vol_dryup = avg_vol10 > 0 and curr_vol <= (avg_vol10 * 0.95)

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
            print(f"Request error: {e}")
    return []


def fetch_yahoo_movers():
    """جلب أكثر الأسهم صعوداً ونشاطاً من Yahoo Finance لالتقاط الأسهم السريعة (مثل AKAN, TWG, GNLN, YMAT)"""
    movers = []
    yf_urls = [
        "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&lang=en-US&region=US&scrIds=day_gainers&count=100",
        "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&lang=en-US&region=US&scrIds=most_actives&count=100",
        "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&lang=en-US&region=US&scrIds=small_cap_gainers&count=100"
    ]
    for url in yf_urls:
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=12)
            quotes = (((r.json() or {}).get("finance") or {}).get("result") or [{}])[0].get("quotes") or []
            for q in quotes:
                sym = q.get("symbol")
                prc = q.get("regularMarketPrice") or q.get("preMarketPrice") or 0
                if not sym or "." in sym or len(sym) > 5:
                    continue
                if prc and float(prc) <= MAX_STOCK_PRICE:
                    movers.append({
                        "symbol": sym.upper(),
                        "companyName": q.get("shortName") or q.get("longName") or sym,
                        "marketCap": q.get("marketCap"),
                        "exchangeShortName": q.get("exchange") or "NASDAQ",
                        "industry": "غير محدد"
                    })
        except Exception:
            continue
    return movers


def get_fmp_list():
    """دمج عدة مصادر (أعلى الرابحين + الأكثر تداولاً + السكرينر الموسع) لضمان عدم تفويت أي سهم متحرك"""
    combined = {}

    # 1. أكثر الأسهم صعوداً ونشاطاً من FMP
    movers_urls = [
        [
            f"https://financialmodelingprep.com/stable/biggest-gainers?apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v3/stock_market/gainers?apikey={FMP_KEY}"
        ],
        [
            f"https://financialmodelingprep.com/stable/most-actives?apikey={FMP_KEY}",
            f"https://financialmodelingprep.com/api/v3/stock_market/actives?apikey={FMP_KEY}"
        ]
    ]
    for u_pair in movers_urls:
        for item in fetch_fmp_endpoints(u_pair):
            if not isinstance(item, dict):
                continue
            sym = item.get("symbol")
            prc = item.get("price") or 0
            if sym and "." not in sym and len(sym) <= 5 and 0 < float(prc) <= MAX_STOCK_PRICE:
                combined[sym.upper()] = {
                    "symbol": sym.upper(),
                    "companyName": item.get("name") or item.get("companyName") or sym,
                    "marketCap": item.get("marketCap"),
                    "exchangeShortName": item.get("exchange") or "NASDAQ",
                    "industry": item.get("industry") or "غير محدد"
                }

    # 2. جلب أكثر الأسهم صعوداً ونشاطاً من Yahoo Finance (يغطي البري-ماركت والمايكرو-كاب بقوة)
    for item in fetch_yahoo_movers():
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item

    # 3. سكرينر FMP الموسع (سعر حتى 10$، شمول NASDAQ, AMEX, NYSE، وعدد 350 سهم)
    screener_urls = [
        f"https://financialmodelingprep.com/stable/company-screener?marketCapLowerThan=500000000&priceLowerThan={int(MAX_STOCK_PRICE)}&volumeMoreThan=1000&exchange=NASDAQ,AMEX,NYSE&isActivelyTrading=true&limit=350&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/stock-screener?marketCapLowerThan=500000000&priceLowerThan={int(MAX_STOCK_PRICE)}&volumeMoreThan=1000&exchange=NASDAQ,AMEX,NYSE&isActivelyTrading=true&limit=350&apikey={FMP_KEY}"
    ]
    scr_data = fetch_fmp_endpoints(screener_urls)
    # ترتيب نتائج السكرينر حسب الفوليوم تنازلياً لالتقاط الأسهم الأنشط أولاً
    scr_data.sort(key=lambda x: float(x.get("volume") or 0) if isinstance(x, dict) else 0, reverse=True)
    for item in scr_data:
        if not isinstance(item, dict):
            continue
        sym = item.get("symbol")
        if sym and "." not in sym and len(sym) <= 5 and sym.upper() not in combined:
            combined[sym.upper()] = item

    print(f"Total candidate symbols collected before technical scan: {len(combined)}")
    return list(combined.values())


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
        for n in (yf.Ticker(symbol).news or [])[:2]:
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
    # السماح بتمرير السهم إذا لم تتوفر بيانات الفلوت بدلاً من حذفه ظلمًا
    if float_num is None:
        return True
    limit = MAX_FLOAT_PIVOT if track == "pivot" else MAX_FLOAT_MOMENTUM
    return float_num <= limit


def merge_daily_stocks(old_stocks, new_stocks):
    merged, order = {}, []
    for s in old_stocks:
        sym = s["symbol"]
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num