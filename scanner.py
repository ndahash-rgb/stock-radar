import os
import json
import requests
import yfinance as yf
from datetime import datetime, timezone, timedelta

FMP_KEY = os.getenv("FMP_API_KEY")
EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]
KSA_TZ = timezone(timedelta(hours=3))


def now_ksa():
    return datetime.now(KSA_TZ)


def calc_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    return round(float(100 - (100 / (1 + rs.iloc[-1]))), 1)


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
    urls = [
        f"https://financialmodelingprep.com/stable/company-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=100000&exchange=NASDAQ,AMEX&limit=40&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/stock-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=100000&exchange=NASDAQ,AMEX&limit=40&apikey={FMP_KEY}"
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
                "exchange": "Nasdaq-100"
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
        additions.append({
            "symbol": item.get("symbol", "N/A"),
            "company": company or "إدراج جديد في ناسداك",
            "date": item.get("date", ""),
            "priceRange": f"سعر الإدراج: {item.get('priceRange', 'غير محدد')}",
            "exchange": "إدراج جديد"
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

                earnings.append({
                    "symbol": sym,
                    "date": date_str,
                    "time": t_label,
                    "eps": item.get("epsForecast") or "—",
                    "revenue": item.get("marketCap") or "—"
                })
        except Exception as e:
            print(f"Nasdaq earnings error for {date_str}: {e}")
            continue

    return earnings[:35]


def fetch_stock_news(symbol):
    news_items = []
    try:
        raw_news = yf.Ticker(symbol).news or []
        for n in raw_news[:2]:
            content = n.get("content", n)
            title = content.get("title") or n.get("title")
            link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or f"https://finance.yahoo.com/quote/{symbol}/news"
            publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
            if title:
                news_items.append({
                    "symbol": symbol,
                    "title": title,
                    "publisher": publisher,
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


def merge_daily_stocks(old_stocks, new_stocks):
    merged = {s["symbol"]: s for s in old_stocks}
    order = [s["symbol"] for s in old_stocks]

    for s in new_stocks:
        sym = s["symbol"]
        merged[sym] = s
        if sym in order:
            order.remove(sym)
        order.insert(0, sym)

    return [merged[sym] for sym in order]


def merge_daily_news(old_news, new_news):
    seen = set()
    combined = []
    for n in new_news + old_news:
        key = (n.get("symbol"), n.get("title"))
        if key not in seen:
            seen.add(key)
            combined.append(n)
    return combined[:35]


def update_history(history, new_stocks, today_str):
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
                "status": "نشط"
            })
            existing_keys.add(key)

    cutoff = (now_ksa() - timedelta(days=7)).strftime("%Y-%m-%d")
    history = [h for h in history if h.get("date", "") >= cutoff][:40]

    for h in history:
        try:
            df = yf.download(h["symbol"], period="5d", interval="1d", progress=False)
            if not df.empty:
                curr = round(float(df["Close"].squeeze().iloc[-1]), 3)
                high = round(float(df["High"].squeeze().max()), 3)
                h["current_price"] = curr
                base = h["signal_price"] if h["signal_price"] > 0 else 1
                h["change_pct"] = round(((curr - base) / base) * 100, 1)

                if high >= h["target20"] or h["change_pct"] >= 20:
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
            price = round(float(close.iloc[-1]), 3)
            rsi = calc_rsi(close)
            ma20 = round(float(close.rolling(20).mean().iloc[-1]), 3)

            if 20 <= rsi <= 35 and price < ma20:
                track = "pivot"
                status = "مراقبة ارتكاز"
            elif rsi > 55 and price >= ma20:
                track = "momentum"
                status = "زخم نشط"
            else:
                continue

            entry = round(price * 0.97, 3)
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
                "entry": entry,
                "stop": stop,
                "target20": t20,
                "target30": t30,
                "sector": item.get("industry", "غير محدد"),
                "scanned_at": scan_time
            })

            all_news.extend(fetch_stock_news(symbol))
        except Exception:
            continue

    return stocks[:15], all_news[:25]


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
