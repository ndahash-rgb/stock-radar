import os
import json
import requests
import yfinance as yf
from datetime import datetime, timezone

FMP_KEY = os.getenv("FMP_API_KEY")
EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]

def calc_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = -delta.clip(upper=0).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    return round(float(100 - (100 / (1 + rs.iloc[-1]))), 1)

def get_fmp_list():
    urls = [
        f"https://financialmodelingprep.com/stable/company-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=100000&exchange=NASDAQ,AMEX&limit=40&apikey={FMP_KEY}",
        f"https://financialmodelingprep.com/api/v3/stock-screener?marketCapLowerThan=300000000&priceLowerThan=5&volumeMoreThan=100000&exchange=NASDAQ,AMEX&limit=40&apikey={FMP_KEY}"
    ]
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                print(f"Success fetching {len(data)} stocks from FMP.")
                return data
            else:
                print(f"FMP response from {url.split('?')[0]}: {data}")
        except Exception as e:
            print(f"Request error: {e}")
    return []

def fetch_candidates():
    res = get_fmp_list()
    if not res:
        return []

    stocks = []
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
                "sector": item.get("industry", "غير محدد")
            })
        except Exception:
            continue

    return stocks[:15]

if __name__ == "__main__":
    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "stocks": fetch_candidates()
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(output['stocks'])} stocks to data.json")
