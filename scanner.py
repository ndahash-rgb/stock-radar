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
                "company": item.get("addedSecurity
