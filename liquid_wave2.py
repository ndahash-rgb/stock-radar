"""
مسار «موجة ثانية سائلة»: سجل تجريبي معزول عن الرادار، بدون صفقات حقيقية وبدون تنبيهات لحظية.
بعد إغلاق السوق يراجع شموع اليوم المكتملة بنفس قواعد الاختبار التاريخي (orb.py) ويسجل ما كان سيدخله.
  python liquid_wave2.py --run          يسجل الأيام المكتملة الناقصة (يشغّله الرادار تلقائياً كعملية مستقلة)
  python liquid_wave2.py --self-test
"""
import json, os, subprocess, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.getenv("LIQUID_WAVE2_STATE") or os.path.join(HERE, "liquid_wave2.json")
NY = ZoneInfo("America/New_York")
START_DAY = "2026-12-28"
MIN_PRICE, MIN_AVG_VOL, MIN_CHG = 5.0, 1_000_000, 5.0
LEG_MIN, RETRACE, QUIET = 0.08, (0.25, 0.60), 0.70
STOP, TARGET, BREAKEVEN = 0.06, 0.20, 0.07
COST_PCT = 0.12                       # تقدير ذهاب وعودة لسهم سائل
RETRY_SEC, MAX_TRIES = 1800, 6
_STARTED = 0.0


def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"days": {}, "trades": []}


def save(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, STATE)


def find_signal(O, H, L, C, V, mins, prev_close):
    """رقم أول شمعة مكتملة تحقق الموجة الثانية، أو None. mins = دقيقة إغلاق كل شمعة بتوقيت نيويورك"""
    cum_v = cum_pv = 0.0
    for i in range(len(C)):
        cum_v += V[i]
        cum_pv += (H[i] + L[i] + C[i]) / 3 * V[i]
        if i < 3 or i >= len(C) - 2 or not 580 <= mins[i] < 935 or (C[i] / prev_close - 1) * 100 < MIN_CHG:
            continue
        pk = max(range(i + 1), key=lambda j: (H[j], -j))
        lo = min(L[max(0, pk - 12):pk + 1])
        if i - pk < 3 or lo <= 0 or H[pk] / lo - 1 < LEG_MIN:
            continue
        ret = (H[pk] - min(L[pk + 1:i + 1])) / (H[pk] - lo)
        rest, push = V[pk + 1:i], V[max(0, pk - 3):pk + 1]
        if (RETRACE[0] <= ret <= RETRACE[1] and sum(rest) / len(rest) <= QUIET * sum(push) / len(push)
                and C[i] >= cum_pv / max(cum_v, 1) and C[i] > H[i - 1] and C[i] > O[i] and C[i] < H[pk]):
            return i
    return None


def simulate(O, H, L, C, i):
    """دخول بافتتاح الشمعة التالية. يرجع (النسبة قبل التكلفة، شمعة الخروج، السبب)"""
    e, armed = O[i + 1], False
    for j in range(i + 1, len(C)):
        floor = e if armed else e * (1 - STOP)
        if L[j] <= floor:
            return (min(O[j], floor) / e - 1) * 100, j, "وقف التعادل" if armed else "ضرب الوقف"
        if H[j] >= e * (1 + TARGET):
            return TARGET * 100, j, "حقق هدف 20%"
        armed = armed or H[j] >= e * (1 + BREAKEVEN)
    return (C[-1] / e - 1) * 100, len(C) - 1, "إغلاق بنهاية الجلسة"


def universe(today_only=False):
    """today_only: يكفي ما وصل +4% اليوم (الشرط الدقيق +5% يُفحص لاحقاً)، فيقل التحميل من 1500 سهم إلى عشرات"""
    import requests
    body = {"columns": ["name", "high", "close", "change_abs"], "range": [0, 3000], "sort": {"sortBy": "average_volume_30d_calc", "sortOrder": "desc"},
            "filter": [{"left": "close", "operation": "greater", "right": 4},
                       {"left": "average_volume_30d_calc", "operation": "greater", "right": 700000},
                       {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
                       {"left": "exchange", "operation": "in_range", "right": ["NASDAQ", "NYSE", "AMEX"]}]}
    r = requests.post("https://scanner.tradingview.com/america/scan", json=body, timeout=30)
    r.raise_for_status()
    rows = [x["d"] for x in r.json()["data"] if "/" not in x["d"][0]]
    if today_only:
        rows = [d for d in rows if d[1] and d[2] and d[3] is not None and d[1] >= (d[2] - d[3]) * 1.04]
    return sorted({d[0].replace(".", "-") for d in rows})


def _download(syms, **kw):
    import yfinance as yf
    out = {}
    for k in range(0, len(syms), 100):
        part = syms[k:k + 100]
        x = yf.download(part, progress=False, group_by="ticker", auto_adjust=False, threads=4, **kw)
        for s in part:
            try:
                g = x[s].dropna(subset=["Close"])
                if len(g):
                    out[s] = g
            except KeyError:
                pass
    return out


def run_day(day, daily):
    """يرجع (الصفقات، عدد المرشحين، عدد من وصلت شموعه)"""
    cand = {}
    for s, d in daily.items():
        keys = d.index.strftime("%Y-%m-%d")
        prior, today = d[keys < day], d[keys == day]
        if len(prior) < 14 or not len(today):
            continue
        pc = float(prior.Close.iloc[-1])
        if (float(today.Open.iloc[0]) > MIN_PRICE and float(prior.Volume.iloc[-14:].mean()) >= MIN_AVG_VOL
                and pc > 0 and (float(today.High.iloc[0]) / pc - 1) * 100 >= MIN_CHG):
            cand[s] = pc
    if not cand:
        return [], 0, 0
    nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    bars, trades = _download(sorted(cand), start=day, end=nxt, interval="5m", prepost=False), []
    for s, g in bars.items():
        g = g.tz_convert("America/New_York")
        m = [t.hour * 60 + t.minute for t in g.index]
        if m[0] != 570 or len(g) < 20:
            continue
        O, H, L, C, V = ([float(v) for v in g[k]] for k in ("Open", "High", "Low", "Close", "Volume"))
        if O[0] <= MIN_PRICE:
            continue
        i = find_signal(O, H, L, C, V, [x + 5 for x in m], cand[s])
        if i is None:
            continue
        gross, j, why = simulate(O, H, L, C, i)
        trades.append({"symbol": s, "ny_date": day, "entry_ny": g.index[i + 1].strftime("%H:%M"), "entry": round(O[i + 1], 2),
                       "exit_ny": g.index[j].strftime("%H:%M"), "status": why, "net_pct": round(gross - COST_PCT, 2)})
    return sorted(trades, key=lambda t: t["entry_ny"]), len(cand), len(bars)


def stats(trades):
    n = len(trades)
    if not n:
        return {"n": 0}
    v = [t["net_pct"] for t in trades]
    return {"n": n, "win_rate": round(100 * sum(x > 0 for x in v) / n, 1), "avg_pct": round(sum(v) / n, 2)}


def snapshot():
    """للموقع: الإحصاء الكامل وآخر 40 صفقة"""
    st = load()
    done = sorted(d for d, x in st["days"].items() if x.get("done"))
    return {"start_day": START_DAY, "days": len(done), "last_day": done[-1] if done else None, "stats": stats(st["trades"]),
            "trades": sorted(st["trades"], key=lambda t: (t["ny_date"], t["entry_ny"]), reverse=True)[:40]}


def due_days(st, now, schedule):
    """أيام تداول انتهت جلسة ما بعد إغلاقها ولم تُسجل بعد"""
    out, d = [], datetime.strptime(START_DAY, "%Y-%m-%d").date()
    while d <= now.date():
        s, sc = d.strftime("%Y-%m-%d"), schedule(d.strftime("%Y-%m-%d"))
        over = d < now.date() or now.hour * 60 + now.minute >= sc["after_close_mins"] + 5
        x = st["days"].get(s) or {}
        if over and not sc["is_closed_day"] and not x.get("done") and x.get("tries", 0) < MAX_TRIES and (now.date() - d).days < 50:
            out.append(s)
        d += timedelta(days=1)
    return out


def launch_if_due(schedule, session_code):
    """يستدعيه الرادار والسوق مغلق فقط. عملية مستقلة بأولوية منخفضة، فلا تؤخر المسح ولا تخلط تحميل yfinance"""
    global _STARTED
    if session_code != "closed" or time.time() - _STARTED < RETRY_SEC:
        return False
    days = due_days(load(), datetime.now(NY), schedule)
    if not days:
        return False
    _STARTED = time.time()
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--run", *days[-10:]], cwd=HERE, start_new_session=True,
                     stdin=subprocess.DEVNULL)
    print(f"[LIQUID WAVE2] started for {days[-10:]}")
    return True


def notify(day, trades, all_stats):
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        return
    s = stats(trades)
    head = f"🌊 <b>موجة ثانية سائلة (تجريبي) — {day}</b>\n"
    body = f"صفقات اليوم: <b>{s['n']}</b> | رابحة {s['win_rate']}% | المتوسط {s['avg_pct']:+.2f}%\n" if s["n"] else "لا صفقات اليوم.\n"
    tail = f"من البداية: {all_stats['n']} صفقة | المتوسط {all_stats['avg_pct']:+.2f}%\n" if all_stats["n"] else ""
    try:
        import requests
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=15, json={
            "chat_id": chat, "parse_mode": "HTML", "disable_notification": True,
            "text": head + body + tail + "سجل على الورق بعد الإغلاق، وليس تنبيه دخول."})
    except Exception as e:
        print(f"[LIQUID WAVE2] telegram failed: {type(e).__name__}")


def run(days):
    st = load()
    days = [d for d in days if not (st["days"].get(d) or {}).get("done")]
    if not days:
        return
    for d in days:
        x = st["days"].setdefault(d, {})
        x["tries"] = x.get("tries", 0) + 1
    save(st)
    first = (datetime.strptime(min(days), "%Y-%m-%d") - timedelta(days=40)).strftime("%Y-%m-%d")
    end = (datetime.strptime(max(days), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    U = universe(today_only=days == [datetime.now(NY).strftime("%Y-%m-%d")])
    daily = _download(U, start=first, end=end, interval="1d")
    for d in days:
        have = sum(1 for g in daily.values() if g.index[-1].strftime("%Y-%m-%d") >= d)
        trades, cand, got = run_day(d, daily)
        # بيانات ناقصة: لا نسجل اليوم كمكتمل، ويعاد لاحقاً
        if have < 0.8 * len(U) or got < 0.9 * cand:
            print(f"[LIQUID WAVE2] {d}: incomplete data ({have}/{len(U)} daily, {got}/{cand} intraday), will retry")
            continue
        st["trades"] = [t for t in st["trades"] if t["ny_date"] != d] + trades
        st["days"][d].update(done=True, candidates=cand, trades=len(trades))
        save(st)
        print(f"[LIQUID WAVE2] {d}: {cand} candidates, {len(trades)} trades, {stats(trades)}")
        notify(d, trades, stats(st["trades"]))


def self_test():
    #   صعود 10 إلى 11 بحجم عالٍ، تراجع هادئ إلى 10.6، ثم شمعة تكسر قمة سابقتها
    rows = [(10, 10.2, 10, 10.2, 900), (10.2, 10.6, 10.2, 10.6, 900), (10.6, 11, 10.6, 10.9, 900), (10.9, 10.9, 10.7, 10.75, 200),
            (10.75, 10.75, 10.6, 10.65, 200), (10.65, 10.7, 10.6, 10.66, 200), (10.66, 10.85, 10.66, 10.8, 400)]
    rows += [(10.8, 10.9, 10.8, 10.9, 300)] * 2
    O, H, L, C, V = map(list, zip(*rows))
    mins = [575 + 5 * k for k in range(len(rows))]
    assert find_signal(O, H, L, C, V, mins, 9.5) == 6
    assert find_signal(O, H, L, C, V[:3] + [900] * 6, mins, 9.5) is None and find_signal(O, H, L, C, V, mins, 10.6) is None
    f = lambda *b: simulate(*map(list, zip((1, 1, 1, 1), *b)), 0)
    assert round(f((10, 10, 9, 9.2))[0], 2) == -6.0 and f((10, 12.5, 10, 12))[0] == 20.0
    assert f((10, 10.8, 10, 10.7), (10.7, 10.7, 9.9, 10))[::2] == (0.0, "وقف التعادل") and round(f((9, 9, 9, 9))[0], 2) == 0.0
    sch = lambda s: {"after_close_mins": 1200, "is_closed_day": s == "2027-01-01" or datetime.strptime(s, "%Y-%m-%d").weekday() > 4}
    now = datetime(2027, 1, 4, 19, 0, tzinfo=NY)
    assert due_days({"days": {"2026-12-28": {"done": True}, "2026-12-29": {"tries": MAX_TRIES}}}, now, sch) == ["2026-12-30", "2026-12-31"]
    assert due_days({"days": {}}, datetime(2026, 12, 26, 12, tzinfo=NY), sch) == []
    assert stats([]) == {"n": 0} and stats([{"net_pct": 2.0}, {"net_pct": -1.0}]) == {"n": 2, "win_rate": 50.0, "avg_pct": 0.5}
    print("LIQUID WAVE2 SELF-TEST OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    elif "--run" in sys.argv:
        os.nice(10)
        run(sorted(a for a in sys.argv[1:] if a[:2] == "20"))
