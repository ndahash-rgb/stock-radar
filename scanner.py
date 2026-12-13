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
