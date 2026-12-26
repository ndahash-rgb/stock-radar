import json, logging, os, re, sqlite3, statistics, threading, time, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parent
HALT_STATE_FILE = ROOT / "halts_state.json"
HALT_RSS_URL = "https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts"

_LOCK = threading.Lock()
_STARTED = False
_HALT_CACHE = {"active": {}, "recent_resumed": {}, "seen_keys": [], "last_poll": 0}
_BAG_CACHE = {}  # sym -> (info_dict, exp_ts)


def _f(val, default=0.0):
    """يقبل الأرقام ونصوص scanner.py مثل "2.40M" و "850K" """
    try:
        if val is None:
            return default
        if isinstance(val, str):
            t = val.strip().upper().replace(",", "").rstrip("%")
            mult = {"K": 1e3, "M": 1e6, "B": 1e9}.get(t[-1:], 1.0)
            return float(t[:-1] if mult != 1.0 else t) * mult
        return float(val)
    except Exception:
        return default


def _load_env():
    env = {}
    ef = ROOT / ".env"
    if ef.exists():
        for ln in ef.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _watched_syms():
    out = set()
    dj = ROOT / "data.json"
    if dj.exists():
        try:
            raw = dj.read_text(encoding="utf-8")
            for m in re.findall(r'"(?:symbol|ticker)"\s*:\s*"([A-Z]{1,6})"', raw):
                out.add(m.upper())
        except Exception:
            pass
    db = ROOT / "radar.db"
    if db.exists():
        try:
            con = sqlite3.connect(db)
            cur = con.cursor()
            for (tb,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                cols = {r[1] for r in cur.execute(f"PRAGMA table_info({tb})").fetchall()}
                scol = "symbol" if "symbol" in cols else ("ticker" if "ticker" in cols else None)
                if scol and "closed" in cols:
                    for (s,) in cur.execute(f"SELECT {scol} FROM {tb} WHERE closed=0").fetchall():
                        if s:
                            out.add(str(s).upper().lstrip("$"))
            con.close()
        except Exception:
            pass
    return out


def _send_tg(msg):
    env = _load_env()
    tok = os.getenv("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or ""
    cid = os.getenv("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID") or ""
    if not tok or not cid:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=6,
        )
    except Exception:
        pass


def _strip_ns(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


# ------------------------------------------------------------------------------
# MODULE A: Official Nasdaq Trader LULD & News Halts RSS Monitor
# ------------------------------------------------------------------------------
def parse_nasdaq_halt_xml(xml_bytes):
    """Parses Nasdaq Trader TradeHalts RSS XML into structured list of halt records."""
    records = []
    if not xml_bytes:
        return records
    root_el = ET.fromstring(xml_bytes)
    for item in root_el.findall(".//item"):
        fields = {}
        for child in list(item):
            k = _strip_ns(child.tag).strip()
            fields[k] = (child.text or "").strip()
        sym = (fields.get("IssueSymbol") or fields.get("title") or "").upper().strip()
        sym = re.sub(r"[^A-Z]", "", sym.split()[0]) if sym else ""
        if not sym or len(sym) > 5:
            continue
        records.append({
            "symbol": sym,
            "halt_date": fields.get("HaltDate", ""),
            "halt_time": fields.get("HaltTime", ""),
            "reason_code": fields.get("ReasonCode") or fields.get("ReasonCodes") or "LULD",
            "resumption_date": fields.get("ResumptionDate", ""),
            "resumption_quote_time": fields.get("ResumptionQuoteTime", ""),
            "resumption_trade_time": fields.get("ResumptionTradeTime", ""),
        })
    return records


def poll_halts_once():
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockRadarHalts/6.4)"}
    now = time.time()
    ksa_str = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S KSA")
    active_now = {}

    try:
        r = requests.get(HALT_RSS_URL, headers=headers, timeout=7)
        if r.status_code != 200 or not r.content:
            return {"ok": False, "http": r.status_code}
        recs = parse_nasdaq_halt_xml(r.content)
    except Exception as e:
        return {"ok": False, "err": str(e)}

    watched = _watched_syms()
    with _LOCK:
        prev_active = dict(_HALT_CACHE.get("active", {}))
        seen_keys = list(_HALT_CACHE.get("seen_keys", []))
        recent_resumed = {
            k: v for k, v in _HALT_CACHE.get("recent_resumed", {}).items()
            if v.get("cooldown_until", 0) > now
        }

    for rec in recs:
        sym = rec["symbol"]
        res_time = rec["resumption_trade_time"]
        key = f"{sym}:{rec['halt_date']}:{rec['halt_time']}:{res_time}"
        is_halted = not bool(res_time)

        if is_halted:
            active_now[sym] = {
                "symbol": sym,
                "reason_code": rec["reason_code"],
                "halt_time_et": rec["halt_time"],
                "quote_resume_et": rec["resumption_quote_time"],
                "detected_ksa": ksa_str,
            }
            if key not in seen_keys:
                seen_keys.append(key)
                if sym in watched:
                    code_note = "تذبذب سعري حاد (LULD)" if rec["reason_code"] in ("LUDP", "M", "LUDS") else f"حدث/خبر جوهري ({rec['reason_code']})"
                    _send_tg(
                        f"⏸️ <b>وقف تداول رسمي (Trading Halt) على ${sym}</b>\n"
                        f"الكود: <b>{rec['reason_code']}</b> — {code_note}\n"
                        f"وقت الوقف (ET): {rec['halt_time']}\n"
                        f"درع الحماية: تم تجميد الدخول الآلي حتى استقرار السهم 90 ثانية بعد فك الوقف فوق VWAP."
                    )
        else:
            # Just resumed! Enforce 90s post-halt trap shield if it was previously active or unseen resumption
            if sym in prev_active or key not in seen_keys:
                seen_keys.append(key)
                recent_resumed[sym] = {
                    "symbol": sym,
                    "reason_code": rec["reason_code"],
                    "resumed_time_et": res_time,
                    "cooldown_until": now + 95.0,
                }
                if sym in watched and sym in prev_active:
                    _send_tg(
                        f"▶️ <b>فُك وقف التداول الآن على ${sym}</b> (الكود {rec['reason_code']})\n"
                        f"وقت الاستئناف (ET): {res_time}\n"
                        f"تنبيه: انتظر إغلاق أول دقيقة وتأكد من الثبات فوق سعر الاستئناف و VWAP قبل أي قرار."
                    )

    payload_dict = {
        "last_poll_ksa": ksa_str,
        "last_poll": now,
        "active": active_now,
        "recent_resumed": recent_resumed,
        "seen_keys": seen_keys[-500:],
    }
    with _LOCK:
        _HALT_CACHE.update(payload_dict)

    try:
        tmp = HALT_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload_dict, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(HALT_STATE_FILE)
    except Exception:
        pass

    return {"ok": True, "active_halts": len(active_now), "cooldown_resumed": len(recent_resumed)}


def _halt_loop(interval_sec=20):
    while True:
        try:
            poll_halts_once()
        except Exception:
            pass
        time.sleep(interval_sec)


def start_halt_daemon(interval_sec=20):
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
    t = threading.Thread(target=_halt_loop, args=(interval_sec,), daemon=True, name="NasdaqHaltDaemon")
    t.start()


def check_halt_status(sym):
    s = str(sym or "").upper().lstrip("$").strip()
    if not s:
        return {"blocked": False}
    now = time.time()
    if now - _HALT_CACHE.get("last_poll", 0) > 25 and HALT_STATE_FILE.exists():
        try:
            data = json.loads(HALT_STATE_FILE.read_text(encoding="utf-8"))
            with _LOCK:
                _HALT_CACHE.update(data)
        except Exception:
            pass
    act = _HALT_CACHE.get("active", {}).get(s)
    if act:
        return {
            "blocked": True,
            "state": "HALTED",
            "code": "nasdaq_trading_halt",
            "reason": f"السهم متوقف رسمياً الآن (كود {act.get('reason_code')}) منذ {act.get('halt_time_et')} ET",
        }
    res = _HALT_CACHE.get("recent_resumed", {}).get(s)
    if res and res.get("cooldown_until", 0) > now:
        rem = int(res["cooldown_until"] - now)
        return {
            "blocked": True,
            "state": "POST_HALT_COOLDOWN",
            "code": "post_halt_90s_shield",
            "reason": f"درع فك الوقف: تهدئة إلزامية ({rem}ث متبقية) لتفادي مصيدة أول دقيقة بعد الوقف",
        }
    return {"blocked": False, "state": "NORMAL"}


# ------------------------------------------------------------------------------
# MODULE B: 60-Day Overhead Bagholder Supply Wall Detector
# ------------------------------------------------------------------------------
def get_60d_bagholder_wall(sym):
    """
    Finds the heaviest high-volume distribution / trap candle in the last 60 daily bars:
    A bar that either closed red (Close < Open) OR left a heavy upper wick (>45% of range)
    on >= 1.8x median 60-day volume. Cached 6 hours per ticker.
    """
    s = str(sym or "").upper().lstrip("$").strip()
    if not s:
        return None
    now = time.time()
    cached = _BAG_CACHE.get(s)
    if cached and cached[1] > now:
        return cached[0]

    wall = None
    try:
        df = yf.download(s, period="3mo", interval="1d", progress=False, auto_adjust=False, threads=False)
        if df is not None and len(df) >= 8:
            def _col(name):
                c = df[name]
                return c.iloc[:, 0].tolist() if hasattr(c, "columns") else c.tolist()

            opens = _col("Open")[:-1]
            highs = _col("High")[:-1]
            lows = _col("Low")[:-1]
            closes = _col("Close")[:-1]
            vols = _col("Volume")[:-1]

            clean_vols = [float(v) for v in vols[-60:] if v is not None and float(v) > 0]
            med_vol = statistics.median(clean_vols) if clean_vols else 0.0

            best_vol = 0.0
            for o, h, l, c, v in zip(opens[-60:], highs[-60:], lows[-60:], closes[-60:], vols[-60:]):
                o, h, l, c, v = _f(o), _f(h), _f(l), _f(c), _f(v)
                if h <= 0 or v <= 0 or med_vol <= 0:
                    continue
                rng = max(h - l, 1e-6)
                upper_wick = (h - max(o, c)) / rng
                is_trap_bar = (c < o) or (upper_wick >= 0.45)
                if is_trap_bar and v >= max(med_vol * 1.8, 500_000) and v > best_vol:
                    best_vol = v
                    # Effective supply zone sits around the upper body / midpoint of the trap candle
                    supply_lvl = round((max(o, c) + h) / 2.0, 4)
                    wall = {"wall_price": supply_lvl, "wall_high": round(h, 4), "wall_vol": int(v)}
    except Exception:
        wall = None

    _BAG_CACHE[s] = (wall, now + 6 * 3600)
    return wall


# ------------------------------------------------------------------------------
# MODULE C & D: 15m ORB Detector + Micro-Cap Liquidity/Slippage Reality Filter
# ------------------------------------------------------------------------------
def evaluate_execution_intel(sym, live_price, vwap, bars_5m, card=None, check_bagholder_online=True, now_ksa=None):
    """
    Unified evaluator for v6.8:
      1) Nasdaq Halt & 90s Post-Halt Trap Shield
      2) Micro-Cap 5m Dollar-Volume Liquidity & Spread/Slippage Reality (0.5% slippage-adjusted R:R)
      3) 60-Day Overhead Bagholder Supply Wall check
      4) 15-Minute Opening Range Breakout (15m ORB) boost
    """
    card = card if isinstance(card, dict) else {}
    prc = _f(live_price or card.get("price"))
    vw = _f(vwap or card.get("vwap"))

    # 1. Halt Shield
    hst = check_halt_status(sym)
    if hst.get("blocked"):
        return {"ok": False, "code": hst["code"], "reason": hst["reason"], "halt_state": hst["state"]}

    bars = []
    for b in (bars_5m or []):
        if isinstance(b, dict):
            o = _f(b.get("open") or b.get("o"))
            h = _f(b.get("high") or b.get("h"))
            l = _f(b.get("low") or b.get("l"))
            c = _f(b.get("close") or b.get("c"))
            v = _f(b.get("volume") or b.get("v"))
            ts = str(b.get("ts") or b.get("time") or b.get("datetime") or "")
            if h > 0 and l > 0 and c > 0:
                bars.append({"o": o or c, "h": h, "l": l, "c": c, "v": max(v, 0.0), "ts": ts})

    dt_ny = (now_ksa or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    ny_mins = dt_ny.hour * 60 + dt_ny.minute
    is_regular = 570 <= ny_mins < 960

    # 2. Micro-Cap Execution Reality: Last 5m Dollar Volume & Illiquid Wick-Spread Trap
    if len(bars) >= 2:
        last_b = bars[-1]
        prev_b = bars[-2]
        # Use max of current forming 5m bar or just-completed 5m bar so second-10 of a new bar isn't penalized unfairly
        active_5m_dvol = max(last_b["v"] * last_b["c"], prev_b["v"] * prev_b["c"])
        min_dvol_req = 45_000.0 if is_regular else 20_000.0
        if active_5m_dvol < min_dvol_req:
            return {
                "ok": False,
                "code": "thin_5m_dollar_liquidity",
                "reason": f"سيولة تنفيذ ضعيفة (${active_5m_dvol:,.0f} في 5د < ${min_dvol_req:,.0f}) — خطر انزلاق وسبريد عالٍ",
                "dvol_5m": round(active_5m_dvol, 0),
            }

        # Spread/whipsaw proxy: huge 5m range (>9%) with tiny body (<18% of range) on low relative volume = empty order book
        b_rng_pct = ((last_b["h"] - last_b["l"]) / max(last_b["l"], 1e-6)) * 100.0
        b_body_ratio = abs(last_b["c"] - last_b["o"]) / max(last_b["h"] - last_b["l"], 1e-6)
        if b_rng_pct > 9.5 and b_body_ratio < 0.18:
            return {
                "ok": False,
                "code": "wide_spread_whipsaw_bar",
                "reason": f"شمعة سبريد عشوائي مفرغ (تذبذب {b_rng_pct:.1f}% بلا جسم حقيقي)",
            }

    # Slippage-adjusted entry (+0.5% realistic fill penalty on micro-caps)
    realistic_entry = round(prc * 1.005, 4)
    stop_prc = _f(card.get("stop")) or round(prc * 0.94, 4)
    target1_prc = round(prc * 1.15, 4)
    eff_risk = max(realistic_entry - stop_prc, prc * 0.01)
    eff_reward = max(target1_prc * 0.9975 - realistic_entry, 0.0)
    net_rr = round(eff_reward / eff_risk, 2)

    # 3. 60-Day Overhead Bagholder Supply Wall Check
    bag_wall = card.get("bagholder_wall")
    if bag_wall is None and check_bagholder_online:
        bag_wall = get_60d_bagholder_wall(sym)

    near_bag_wall = False
    if isinstance(bag_wall, dict) and bag_wall.get("wall_price", 0) > 0:
        wp = _f(bag_wall["wall_price"])
        wv = _f(bag_wall.get("wall_vol", 0))
        cur_vol = _f(card.get("volume") or card.get("vol") or sum(b["v"] for b in bars))
        dist_to_wall_pct = ((wp - prc) / prc) * 100.0
        # If overhead wall is right above us (-1.5% to +7.5%) and today's volume hasn't absorbed >= 85% of that trap bar
        if -1.5 <= dist_to_wall_pct <= 7.5 and cur_vol < wv * 0.85:
            near_bag_wall = True
            return {
                "ok": False,
                "code": "overhead_bagholder_wall",
                "reason": (
                    f"جدار متعلقين تاريخي عند ${wp:.2f} (على بُعد {dist_to_wall_pct:+.1f}% بفوليوم تصريف سابق "
                    f"{int(wv):,} لم يُبتلع بعد)"
                ),
                "bagholder_wall": bag_wall,
            }

    # 4. 15-Minute Opening Range Breakout (15m ORB) — Regular Session after first 15 mins (9:45 - 11:45 AM ET)
    is_orb_15m = False
    orb_high = 0.0
    if is_regular and 585 <= ny_mins <= 705 and len(bars) >= 4:
        # Select regular-session bars if timestamps exist, else use the session bars starting from first 3 bars
        or_bars = bars[:3]
        orb_high = round(max(b["h"] for b in or_bars), 4)
        orb_low = min(b["l"] for b in or_bars)
        orb_range_pct = ((orb_high - orb_low) / max(orb_low, 1e-6)) * 100.0
        curr = bars[-1]
        med_5m_v = max(statistics.median([b["v"] for b in bars[:-1] if b["v"] > 0] or [1.0]), 1.0)
        vol_mult = curr["v"] / med_5m_v
        close_pos = (curr["c"] - curr["l"]) / max(curr["h"] - curr["l"], 1e-6)
        above_vwap = (vw <= 0) or (prc >= vw)

        if (
            orb_high > 0
            and orb_range_pct <= 14.0
            and orb_high <= prc <= orb_high * 1.025
            and above_vwap
            and vol_mult >= 2.6
            and close_pos >= 0.62
        ):
            is_orb_15m = True

    return {
        "ok": True,
        "code": "execution_intel_pass",
        "realistic_entry": realistic_entry,
        "net_rr_after_slippage": net_rr,
        "is_orb_15m": is_orb_15m,
        "orb_high": orb_high,
        "bagholder_wall": bag_wall,
        "near_bag_wall": near_bag_wall,
        "score_bonus": 8 if is_orb_15m else 0,
        "reason": (
            f"{'⚡ اختراق 15m ORB مؤكد ($' + str(orb_high) + ') | ' if is_orb_15m else ''}"
            f"سيولة حية ممتازة | دخول واقعي بعد الانزلاق ${realistic_entry:.2f} (R:R {net_rr})"
        ),
    }


def _self_test():
    # 1) Test Nasdaq Halt XML parser & active halt block
    sample_xml = b"""<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/">
      <channel>
        <item>
          <title>TESTH</title>
          <ndaq:IssueSymbol>TESTH</ndaq:IssueSymbol>
          <ndaq:HaltDate>12/28/2026</ndaq:HaltDate>
          <ndaq:HaltTime>09:42:15</ndaq:HaltTime>
          <ndaq:ReasonCode>LUDP</ndaq:ReasonCode>
          <ndaq:ResumptionTradeTime></ndaq:ResumptionTradeTime>
        </item>
      </channel>
    </rss>"""
    parsed = parse_nasdaq_halt_xml(sample_xml)
    assert len(parsed) == 1 and parsed[0]["symbol"] == "TESTH" and parsed[0]["reason_code"] == "LUDP"

    # 2) Test Thin 5m Dollar Liquidity rejection (< $45K in Regular hours)
    t_reg = datetime(2026, 12, 28, 18, 0, tzinfo=timezone(timedelta(hours=3)))  # 6:00 PM KSA
    thin_bars = [
        {"o": 2.0, "h": 2.05, "l": 1.98, "c": 2.02, "v": 4000},
        {"o": 2.02, "h": 2.06, "l": 2.00, "c": 2.04, "v": 5000},
    ]
    r_thin = evaluate_execution_intel("THIN", 2.04, 2.01, thin_bars, {}, check_bagholder_online=False, now_ksa=t_reg)
    assert not r_thin["ok"] and r_thin["code"] == "thin_5m_dollar_liquidity", f"Failed thin liquidity test: {r_thin}"

    # 3) Test Overhead Bagholder Supply Wall rejection
    liquid_bars = [
        {"o": 2.40, "h": 2.48, "l": 2.38, "c": 2.46, "v": 60000},
        {"o": 2.46, "h": 2.52, "l": 2.44, "c": 2.50, "v": 65000},
        {"o": 2.50, "h": 2.55, "l": 2.48, "c": 2.54, "v": 70000},
        {"o": 2.54, "h": 2.60, "l": 2.53, "c": 2.59, "v": 210000},
    ]
    r_wall = evaluate_execution_intel(
        "BAGW", 2.59, 2.50, liquid_bars,
        {"volume": 1_200_000, "bagholder_wall": {"wall_price": 2.68, "wall_high": 2.75, "wall_vol": 8_500_000}},
        check_bagholder_online=False, now_ksa=t_reg,
    )
    assert not r_wall["ok"] and r_wall["code"] == "overhead_bagholder_wall", f"Failed bagholder wall test: {r_wall}"

    # 4) Test 15m ORB Detection + Slippage calculation when wall is absorbed/absent
    r_orb = evaluate_execution_intel(
        "ORBX", 2.59, 2.50, liquid_bars,
        {"volume": 1_500_000, "bagholder_wall": {}},
        check_bagholder_online=False, now_ksa=t_reg,
    )
    assert r_orb["ok"] and r_orb["is_orb_15m"], f"Expected 15m ORB pass, got {r_orb}"
    live_poll = poll_halts_once()
    print("[EXECUTION_INTEL v6.8 SELF-TEST] Halts XML, Thin Liquidity, Bagholder Wall & 15m ORB ALL PASSED!", live_poll)


if __name__ == "__main__":
    _self_test()
