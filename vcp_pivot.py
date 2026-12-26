import statistics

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


BASE_BARS = 10                 # قاعدة 50 دقيقة (10 شموع 5د مكتملة)
PRE_BARS = 12                  # الساعة التي قبل القاعدة، لقياس جفاف الفوليوم
MAX_BASE_PCT = 7.0
HALF_TIGHTEN = 0.80            # مدى النصف الثاني <= 80% من الأول
MAX_DRYUP = 0.65
MIN_BREAKOUT_VOL = 2.0
STOP_MIN_PCT, STOP_MAX_PCT = 3.0, 8.0
SCORE_BONUS = 8


def _ema(seq, span):
    k = 2.0 / (span + 1.0)
    e = seq[0]
    for x in seq[1:]:
        e = x * k + e * (1.0 - k)
    return e


def _range_pct(bars):
    lo = min(b["l"] for b in bars)
    return (max(b["h"] for b in bars) / lo - 1.0) * 100.0 if lo > 0 else 99.0


def _base_metrics(base, pre):
    """مقاييس القاعدة: المدى، تضييق النصف الثاني، وجفاف الفوليوم مقابل ما قبلها"""
    half = len(base) // 2
    first, second = _range_pct(base[:half]), _range_pct(base[half:])
    med = max(statistics.median([b["v"] for b in base]), 1.0)
    dry = med / max(statistics.median([b["v"] for b in pre]), 1.0)
    rng = _range_pct(base)
    return {"range": rng, "tight": rng <= MAX_BASE_PCT and second <= first * HALF_TIGHTEN, "dry": dry,
            "med_vol": med, "high": max(b["h"] for b in base), "stop": min(b["l"] for b in base[half:]) * 0.996}


def _clamped_stop(ref, raw):
    pct = min(STOP_MAX_PCT, max(STOP_MIN_PCT, (ref - raw) / ref * 100.0))
    return round(ref * (1.0 - pct / 100.0), 4), round(pct, 2)


def evaluate_vcp_pivot(bars_5m, live_price, vwap, card=None):
    """
    VCP بقاعدة 50 دقيقة وكسر قمة اليوم. bars_5m = كل شموع السوق الرسمي لليوم، وآخرها الشمعة الحالية.
    status: TRIGGERED | COILING | REJECT. النسخة السابقة (قاعدة 15 دقيقة) خسرت -0.67% للصفقة في اختبار 41 يوماً،
    وهذه ربحت +0.22% على 153 إشارة. العينة صغيرة وتُراجع بعد 20 صفقة حية.
    """
    card = card if isinstance(card, dict) else {}
    prc = _f(live_price or card.get("price"))
    vw = _f(vwap or card.get("vwap"))

    def reject(code, reason):
        return {"status": "REJECT", "code": code, "reason": reason}

    if prc < 1.00:
        return reject("price_below_1", "السعر تحت أرضية $1.00")
    bars = []
    for b in (bars_5m or []):
        if isinstance(b, dict):
            h, l = _f(b.get("high") or b.get("h")), _f(b.get("low") or b.get("l"))
            o, c = _f(b.get("open") or b.get("o")), _f(b.get("close") or b.get("c"))
            if h > 0 and l > 0 and c > 0:
                bars.append({"o": o or c, "h": h, "l": l, "c": c, "v": max(_f(b.get("volume") or b.get("v")), 0.0)})
    if len(bars) < BASE_BARS + 5:
        return reject("insufficient_5m_bars", f"شموع 5د غير كافية لقاعدة 50 دقيقة ({len(bars)} من {BASE_BARS + 5})")

    vwap_dist = ((prc - vw) / vw) * 100.0 if vw > 0 else 0.0
    if vwap_dist < -0.35:
        return reject("below_vwap", f"السعر تحت الـ VWAP ({vwap_dist:.2f}%)")
    if vwap_dist > 5.5:
        return reject("extended_above_vwap", f"متضخم فوق الـ VWAP (+{vwap_dist:.2f}% > 5.5%)")
    if prc < _ema([b["c"] for b in bars[:-1]] + [prc], 20):
        return reject("backside_ema20", "السهم تحت EMA20")

    curr = bars[-1]
    day_high = max(b["h"] for b in bars[:-1])
    m = _base_metrics(bars[-BASE_BARS - 1:-1], bars[max(0, len(bars) - 1 - BASE_BARS - PRE_BARS):-BASE_BARS - 1])
    vol_mult = curr["v"] / m["med_vol"]
    if (m["tight"] and m["dry"] <= MAX_DRYUP and prc > m["high"] and prc >= day_high
            and prc >= curr["o"] and vol_mult >= MIN_BREAKOUT_VOL):
        stop_price, stop_pct = _clamped_stop(prc, m["stop"])
        return {
            "status": "TRIGGERED", "code": "vcp_50m_breakout",
            "reason": (f"اختراق VCP: قاعدة 50 دقيقة ({m['range']:.1f}%) بفوليوم هادئ ({m['dry']:.0%}) "
                       f"ثم كسر قمة اليوم ${day_high:.2f} بفوليوم {vol_mult:.1f}x | وقف -{stop_pct:.1f}%"),
            "trigger_price": round(day_high, 4), "stop_price": stop_price, "stop_pct": stop_pct,
            "contraction_pct": round(m["range"], 2), "dryup_ratio": round(m["dry"], 2),
            "breakout_vol_mult": round(vol_mult, 2), "vwap_dist_pct": round(vwap_dist, 2), "score_bonus": SCORE_BONUS,
        }

    # القاعدة مكتملة والسعر تحت الزناد مباشرة: تنبيه استعداد فقط
    c = _base_metrics(bars[-BASE_BARS:], bars[max(0, len(bars) - BASE_BARS - PRE_BARS):-BASE_BARS])
    trig = max(day_high, curr["h"])
    if c["tight"] and c["dry"] <= MAX_DRYUP and trig * 0.97 <= prc <= trig:
        stop_price, stop_pct = _clamped_stop(trig, c["stop"])
        return {
            "status": "COILING", "code": "vcp_coiling_watch",
            "reason": (f"قاعدة VCP عمرها 50 دقيقة ({c['range']:.1f}%) بفوليوم هادئ ({c['dry']:.0%}). "
                       f"الزناد كسر قمة اليوم ${trig:.2f} (وقف -{stop_pct:.1f}%)"),
            "trigger_price": round(trig, 4), "stop_price": stop_price, "stop_pct": stop_pct,
            "contraction_pct": round(c["range"], 2), "dryup_ratio": round(c["dry"], 2),
            "breakout_vol_mult": round(curr["v"] / c["med_vol"], 2), "vwap_dist_pct": round(vwap_dist, 2), "score_bonus": 0,
        }
    return reject("not_vcp_tight", f"لا توجد قاعدة 50 دقيقة مكتملة (المدى {m['range']:.1f}%، الفوليوم {m['dry']:.0%}) أو لم تُكسر قمة اليوم")


import json as _json, os as _os, time as _time
from datetime import datetime as _dt, timezone as _tz, timedelta as _td
from pathlib import Path as _Path
import requests as _requests

_COIL_ALERT_CACHE = {}  # sym -> (last_ts, last_trigger_price)
_COIL_STATE_FILE = _Path(__file__).resolve().parent / "vcp_coiling_alerts.json"


def _load_env_vcp():
    env = {}
    ef = _Path(__file__).resolve().parent / ".env"
    if ef.exists():
        for ln in ef.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def notify_vcp_coiling_ready(sym, live_price, vres, card=None, cooldown_sec=2700):
    """
    Sends an early 'Get Ready' Telegram alert when a tight VCP base is coiling right below its pivot trigger.
    Deduplicated per ticker for 45 minutes unless trigger shifts by > 3%.
    """
    if not isinstance(vres, dict) or vres.get("status") != "COILING":
        return False
    s = str(sym or "").upper().lstrip("$").strip()
    if not s:
        return False

    card = card if isinstance(card, dict) else {}
    if card.get("sec_toxic"):
        return False

    # Check Wire Shield & Nasdaq Halt blocks before alerting
    try:
        import wire_shield
        if wire_shield.check_wire_shield(s).get("toxic"):
            return False
    except Exception:
        pass
    try:
        import execution_intel_v64
        if execution_intel_v64.check_halt_status(s).get("blocked"):
            return False
    except Exception:
        pass

    trig = _f(vres.get("trigger_price"))
    stop_p = _f(vres.get("stop_price"))
    prc = _f(live_price)
    if trig <= 0 or prc < 1.0:
        return False

    now = _time.time()
    if not _COIL_ALERT_CACHE and _COIL_STATE_FILE.exists():
        try:
            _COIL_ALERT_CACHE.update(_json.loads(_COIL_STATE_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass

    prev = _COIL_ALERT_CACHE.get(s)
    if isinstance(prev, (list, tuple)) and len(prev) == 2:
        last_ts, last_trig = _f(prev[0]), _f(prev[1])
        trig_shift = abs(trig - last_trig) / max(last_trig, 1e-6)
        if (now - last_ts) < cooldown_sec and trig_shift < 0.03:
            return False

    # Calculate $2,000 Capital Shield safe shares ($30 max risk / $1,000 max position, halved for <1.5M nano-float)
    flt_raw = _f(card.get("float") or card.get("floatShares") or card.get("float_shares"))
    flt_m = (flt_raw / 1e6) if flt_raw > 500 else flt_raw
    nano_risk = (0 < flt_m < 1.5) or bool(card.get("post_split_watch"))

    shares, pos_usd, risk_usd, tp1, tp2 = 0, 0.0, 0.0, round(trig * 1.07, 2), round(trig * 1.16, 2)
    try:
        import capital_shield_v65
        plan = capital_shield_v65.compute_safe_size(trig, stop_p, post_split_risk=nano_risk)
        shares = plan["shares"]
        pos_usd = plan["pos_usd"]
        risk_usd = plan["risk_usd"]
        tp1 = plan["tp1_price"]
        tp2 = plan["tp2_price"]
    except Exception:
        per_sh_risk = max((trig - stop_p) + (trig * 0.005), trig * 0.018)
        rcap = 15.0 if nano_risk else 30.0
        acap = 500.0 if nano_risk else 1000.0
        shares = max(1, min(int(rcap // per_sh_risk), int(acap // trig)))
        pos_usd = round(shares * trig, 2)
        risk_usd = round(shares * per_sh_risk, 2)

    cash_reserve_usd = round(2000.0 - pos_usd, 2)
    env = _load_env_vcp()
    tok = _os.getenv("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or ""
    cid = _os.getenv("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID") or ""
    if not tok or not cid:
        return False

    ksa_t = _dt.now(_tz(_td(hours=3))).strftime("%I:%M:%S %p")
    flt_txt = f"{flt_m:.2f}M" if flt_m > 0 else "قيد التحقق"
    chg = _f(card.get("day_change_pct") or card.get("changesPercentage") or card.get("change_pct") or card.get("chg_pct"))
    vw_d = _f(vres.get("vwap_dist_pct"))

    msg = (
        f"🎯 <b>استعداد VCP — تضييق وجفاف بيعي عند الزناد!</b>\n"
        f"الرمز: <b>${s}</b> | السعر الحالي: <b>${prc:.2f}</b> ({chg:+.1f}%)\n"
        f"التوقيت: {ksa_t} | الفلوت: {flt_txt} | عن VWAP: {vw_d:+.1f}%\n"
        f"• نطاق التضييق: <b>{vres.get('contraction_pct')}%</b> | جفاف الفوليوم: <b>{int(_f(vres.get('dryup_ratio'))*100)}%</b>\n"
        f"• ⚡ <b>زناد الاختراق المشروط: ${trig:.2f}</b> (لا تدخل قبل كسره بسيولة خضراء)\n"
        f"• 🛑 الوقف الهيكلي المشدود: <b>${stop_p:.2f}</b> (-{vres.get('stop_pct')}%)\n"
        f"• 🎯 الأهداف: جني 50% عند <b>${tp1:.2f}</b> ثم ملاحقة <b>${tp2:.2f}</b>\n"
        f"🛡️ <b>درع محفظة الـ $2,000{' (نصف حجم نانو)' if nano_risk else ''}:</b>\n"
        f"الكمية القصوى: <b>{shares} سهم</b> (${pos_usd:.0f} دخول / ${cash_reserve_usd:.0f} كاش محمي) | أقصى خسارة: <b>-${risk_usd:.0f}</b>"
    )

    try:
        r = _requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=8,
        )
        if r.status_code == 200:
            _COIL_ALERT_CACHE[s] = [now, trig]
            try:
                _COIL_STATE_FILE.write_text(_json.dumps(_COIL_ALERT_CACHE), encoding="utf-8")
            except Exception:
                pass
            return True
    except Exception:
        pass
    return False


def _self_test():
    def bar(o, h, l, c, v):
        return {"o": o, "h": h, "l": l, "c": c, "v": v}
    pole = [bar(1.80, 1.92, 1.79, 1.90, 150000), bar(1.90, 2.04, 1.89, 2.02, 220000), bar(2.02, 2.15, 2.00, 2.12, 260000),
            bar(2.12, 2.22, 2.10, 2.19, 240000), bar(2.19, 2.24, 2.16, 2.20, 180000)]
    base = [bar(2.19, 2.24, 2.14, 2.18, 90000)] * 5 + [bar(2.20, 2.23, 2.18, 2.21, 50000)] * 5
    brk = bar(2.21, 2.29, 2.21, 2.28, 165000)
    r = evaluate_vcp_pivot(pole + base + [brk], 2.28, 2.18)
    assert r["status"] == "TRIGGERED" and STOP_MIN_PCT <= r["stop_pct"] <= STOP_MAX_PCT and r["trigger_price"] == 2.24, r
    assert evaluate_vcp_pivot(pole + base, 2.215, 2.16)["status"] == "COILING"
    for bad in (dict(bars=pole + base[-3:] + [brk]),                                     # القاعدة القصيرة القديمة
                dict(bars=pole + base + [dict(brk, v=60000)]),                           # بدون فوليوم
                dict(bars=[bar(2.3, 2.5, 2.2, 2.3, 2e5)] + pole + base + [brk]),         # لم يكسر قمة اليوم
                dict(bars=pole + [dict(b, v=250000) for b in base] + [dict(brk, v=9e5)]),  # بدون جفاف
                dict(vwap=2.40), dict(bars=pole + [bar(2.19, 2.24, 2.02, 2.1, 9e4)] * 10 + [brk])):
        x = evaluate_vcp_pivot(bad.get("bars", pole + base + [brk]), 2.28, bad.get("vwap", 2.18))
        assert x["status"] != "TRIGGERED", (bad, x)
    print("[VCP_PIVOT 50m SELF-TEST] breakout, coil watch and six rejects passed!")


if __name__ == "__main__":
    _self_test()
