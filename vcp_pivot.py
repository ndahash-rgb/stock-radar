import statistics

def _f(val, default=0.0):
    try:
        if val is None:
            return default
        return float(val)
    except Exception:
        return default


def evaluate_vcp_pivot(bars_5m, live_price, vwap, card=None):
    """
    Modern VCP / Tight-Base Pocket Pivot Engine (v6.8)
    Replaces legacy bottom-fishing RSI<37 pivot completely.
    Returns dict with:
      status: 'TRIGGERED' | 'COILING' | 'REJECT'
      reason: Arabic explanation
      trigger_price: exact breakout level
      stop_price: tight structural stop below contraction low (-2.0% to -4.0% capped)
      stop_pct: percentage risk
      contraction_pct: tightness of last 3 bars
      dryup_ratio: ratio of base median volume vs prior impulse median volume
      breakout_vol_mult: current bar volume vs quiet base median volume
      score_bonus: points for ranking
    """
    card = card if isinstance(card, dict) else {}
    prc = _f(live_price or card.get("price"))
    vw = _f(vwap or card.get("vwap"))

    if prc < 1.00:
        return {"status": "REJECT", "code": "price_below_1", "reason": "السعر تحت أرضية $1.00"}

    # Normalize 5m bars: expect list of dicts with open, high, low, close, volume
    bars = []
    for b in (bars_5m or []):
        if isinstance(b, dict):
            h = _f(b.get("high") or b.get("h"))
            l = _f(b.get("low") or b.get("l"))
            o = _f(b.get("open") or b.get("o"))
            c = _f(b.get("close") or b.get("c"))
            v = _f(b.get("volume") or b.get("v"))
            if h > 0 and l > 0 and c > 0:
                bars.append({"o": o or c, "h": h, "l": l, "c": c, "v": max(v, 0.0)})

    if len(bars) < 8:
        return {"status": "REJECT", "code": "insufficient_5m_bars", "reason": "شموع 5د غير كافية لبناء قاعدة VCP (أقل من 8 شموع)"}

    # 1) Front-Side Leadership & Prior Impulse Pole
    day_chg = _f(card.get("changesPercentage") or card.get("change_pct") or card.get("chg_pct"))
    session_low = min(b["l"] for b in bars[:-1])
    pole_gain_pct = ((max(b["h"] for b in bars[:-1]) - session_low) / session_low * 100.0) if session_low > 0 else 0.0

    if day_chg < 6.0 and pole_gain_pct < 8.0:
        return {"status": "REJECT", "code": "no_prior_pole", "reason": f"لا توجد سارية صعود قائدة قبل القاعدة (التغير {day_chg:.1f}% / الموجة {pole_gain_pct:.1f}%)"}

    # 2) Strict VWAP Alignment (No entries under VWAP, no chasing > +5.5% above VWAP)
    if vw > 0:
        vwap_dist = ((prc - vw) / vw) * 100.0
        if vwap_dist < -0.35:
            return {"status": "REJECT", "code": "below_vwap", "reason": f"السعر تحت الـ VWAP ({vwap_dist:.2f}%) — ممنوع لقط السكاكين"}
        if vwap_dist > 5.5:
            return {"status": "REJECT", "code": "extended_above_vwap", "reason": f"متضخم فوق الـ VWAP (+{vwap_dist:.2f}% > 5.5%)"}
    else:
        vwap_dist = 0.0

    # 3) EMA9 & EMA20 Front-Side Structure on 5m closes
    closes = [b["c"] for b in bars]
    def _ema(seq, span):
        k = 2.0 / (span + 1.0)
        e = seq[0]
        for x in seq[1:]:
            e = x * k + e * (1.0 - k)
        return e

    ema9 = _ema(closes, 9)
    ema20 = _ema(closes, min(20, len(closes)))
    if prc < ema20 * 0.995 or ema9 < ema20 * 0.993:
        return {"status": "REJECT", "code": "backside_ema20", "reason": "السهم في الواجهة الخلفية تحت EMA20"}

    # 4) Inspect Quiet Tight Base (bars[-4:-1] = 3 completed bars before current bar, plus bars[-3:])
    impulse_bars = bars[:-4]
    base_bars = bars[-4:-1]  # 3 bars forming the tight pocket before current trigger bar
    curr = bars[-1]

    base_high = max(b["h"] for b in base_bars)
    base_low = min(b["l"] for b in base_bars)
    contraction_pct = ((base_high - base_low) / base_low * 100.0) if base_low > 0 else 99.0

    # Progressive tightening check (VCP signature: earlier range >= recent range, or absolute ultra-tight <= 3.8%)
    early_window = bars[-7:-4] if len(bars) >= 7 else impulse_bars[-3:]
    early_hi = max(b["h"] for b in early_window)
    early_lo = min(b["l"] for b in early_window)
    early_range_pct = ((early_hi - early_lo) / early_lo * 100.0) if early_lo > 0 else contraction_pct

    # Higher lows inside base (anti-bleed check)
    higher_lows_ok = base_bars[-1]["l"] >= base_bars[0]["l"] * 0.993

    # 5) Volume Dry-Up inside the tight base vs impulse median volume
    imp_vols = [b["v"] for b in impulse_bars if b["v"] > 0] or [1.0]
    base_vols = [b["v"] for b in base_bars if b["v"] > 0] or [1.0]
    imp_med_vol = max(statistics.median(imp_vols), 1.0)
    base_med_vol = max(statistics.median(base_vols), 1.0)
    dryup_ratio = base_med_vol / imp_med_vol

    # Check red-bar dumping inside base (reject heavy distribution)
    red_dump = any((b["c"] < b["o"] and b["v"] > imp_med_vol * 1.35) for b in base_bars)
    if red_dump:
        return {"status": "REJECT", "code": "red_volume_dump", "reason": "شمعة تصريف بيعية عالية السيولة داخل القاعدة"}

    # Structural tight stop right under base_low (clamped between -2.0% and -4.2%)
    raw_stop = round(base_low * 0.996, 4)
    ref_entry = max(prc, base_high)
    raw_stop_pct = ((ref_entry - raw_stop) / ref_entry * 100.0) if ref_entry > 0 else 3.5
    if raw_stop_pct > 4.2:
        stop_price = round(ref_entry * (1.0 - 0.038), 4)
        stop_pct = 3.8
    elif raw_stop_pct < 1.5:
        stop_price = round(ref_entry * (1.0 - 0.022), 4)
        stop_pct = 2.2
    else:
        stop_price = raw_stop
        stop_pct = round(raw_stop_pct, 2)

    # Case A: POCKET PIVOT BREAKOUT TRIGGERED NOW!
    bar_range = max(curr["h"] - curr["l"], 1e-6)
    close_pos = (curr["c"] - curr["l"]) / bar_range
    upper_wick_pct = (curr["h"] - max(curr["c"], curr["o"])) / bar_range
    breakout_vol_mult = curr["v"] / base_med_vol

    is_tight_base = (contraction_pct <= 4.0) and (contraction_pct <= early_range_pct * 1.15 or contraction_pct <= 2.8)
    is_dry_pocket = dryup_ratio <= 0.65

    if (
        is_tight_base
        and higher_lows_ok
        and is_dry_pocket
        and prc >= base_high
        and curr["c"] >= curr["o"]
        and close_pos >= 0.58
        and upper_wick_pct <= 0.38
        and breakout_vol_mult >= 2.0
    ):
        bonus = 12 if (contraction_pct <= 2.5 and breakout_vol_mult >= 3.0) else 8
        return {
            "status": "TRIGGERED",
            "code": "vcp_pocket_breakout",
            "reason": (
                f"اختراق VCP مؤكد: تضييق {contraction_pct:.1f}% + جفاف بيع ({dryup_ratio:.0%}) "
                f"+ انفجار سيولة {breakout_vol_mult:.1f}x فوق القمة ${base_high:.2f} | وقف مشدود -{stop_pct:.1f}%"
            ),
            "trigger_price": round(base_high, 4),
            "stop_price": stop_price,
            "stop_pct": stop_pct,
            "contraction_pct": round(contraction_pct, 2),
            "dryup_ratio": round(dryup_ratio, 2),
            "breakout_vol_mult": round(breakout_vol_mult, 2),
            "vwap_dist_pct": round(vwap_dist, 2),
            "score_bonus": bonus,
        }

    # Case B: COILING / FORMING VCP RADAR WATCH (Last 3 bars including current are coiling tightly!)
    coil_bars = bars[-3:]
    coil_hi = max(b["h"] for b in coil_bars)
    coil_lo = min(b["l"] for b in coil_bars)
    coil_pct = ((coil_hi - coil_lo) / coil_lo * 100.0) if coil_lo > 0 else 99.0
    coil_med_vol = max(statistics.median([b["v"] for b in coil_bars if b["v"] > 0] or [1.0]), 1.0)
    coil_dry = coil_med_vol / max(statistics.median([b["v"] for b in bars[:-3] if b["v"] > 0] or [1.0]), 1.0)
    coil_hl = coil_bars[-1]["l"] >= coil_bars[0]["l"] * 0.993

    if coil_pct <= 4.2 and coil_dry <= 0.68 and coil_hl and prc >= coil_lo and prc <= coil_hi * 1.005:
        c_stop = round(max(coil_lo * 0.996, coil_hi * 0.962), 4)
        c_stop_pct = round(((coil_hi - c_stop) / coil_hi) * 100.0, 2) if coil_hi > 0 else 3.5
        return {
            "status": "COILING",
            "code": "vcp_coiling_watch",
            "reason": (
                f"تشكّل قاعدة VCP ضيقة ({coil_pct:.1f}%) وجفاف بيعي ({coil_dry:.0%}) فوق VWAP — "
                f"راقب زناد الاختراق عند ${coil_hi:.2f} (وقف -{c_stop_pct:.1f}%)"
            ),
            "trigger_price": round(coil_hi, 4),
            "stop_price": c_stop,
            "stop_pct": c_stop_pct,
            "contraction_pct": round(coil_pct, 2),
            "dryup_ratio": round(coil_dry, 2),
            "breakout_vol_mult": round(curr["v"] / coil_med_vol, 2),
            "vwap_dist_pct": round(vwap_dist, 2),
            "score_bonus": 4,
        }

    return {
        "status": "REJECT",
        "code": "not_vcp_tight",
        "reason": f"التذبذب واسع ({min(contraction_pct, coil_pct):.1f}% > 4.0%) أو لم يكتمل جفاف البائعين ({min(dryup_ratio, coil_dry):.0%})",
    }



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
    flt_raw = _f(card.get("floatShares") or card.get("float_shares"))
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
    chg = _f(card.get("changesPercentage") or card.get("change_pct") or card.get("chg_pct"))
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
    # 1) Reject legacy falling-knife (< VWAP, red bleeder)
    bleed_bars = [{"o": 2.5 - i*0.05, "h": 2.52 - i*0.05, "l": 2.44 - i*0.05, "c": 2.45 - i*0.05, "v": 80000} for i in range(10)]
    r_bad = evaluate_vcp_pivot(bleed_bars, 2.05, 2.30, {"changesPercentage": -12.0})
    assert r_bad["status"] == "REJECT", f"Expected falling knife reject, got {r_bad}"

    # 2) Detect COILING VCP tight base above VWAP
    impulse = [
        {"o": 1.80, "h": 1.92, "l": 1.79, "c": 1.90, "v": 150000},
        {"o": 1.90, "h": 2.04, "l": 1.89, "c": 2.02, "v": 220000},
        {"o": 2.02, "h": 2.15, "l": 2.00, "c": 2.12, "v": 260000},
        {"o": 2.12, "h": 2.22, "l": 2.10, "c": 2.19, "v": 240000},
        {"o": 2.19, "h": 2.24, "l": 2.16, "c": 2.20, "v": 180000},
    ]
    tight_coil = [
        {"o": 2.20, "h": 2.23, "l": 2.18, "c": 2.21, "v": 65000},
        {"o": 2.21, "h": 2.23, "l": 2.19, "c": 2.20, "v": 52000},
        {"o": 2.20, "h": 2.22, "l": 2.195, "c": 2.215, "v": 45000},
    ]
    r_coil = evaluate_vcp_pivot(impulse + tight_coil, 2.215, 2.16, {"changesPercentage": 22.0})
    assert r_coil["status"] == "COILING", f"Expected COILING, got {r_coil}"

    # 3) Detect TRIGGERED Pocket Pivot Breakout
    breakout_bar = [{"o": 2.215, "h": 2.28, "l": 2.21, "c": 2.27, "v": 165000}]
    r_trig = evaluate_vcp_pivot(impulse + tight_coil + breakout_bar, 2.27, 2.18, {"changesPercentage": 25.0})
    assert r_trig["status"] == "TRIGGERED", f"Expected TRIGGERED, got {r_trig}"
    assert 2.0 <= r_trig["stop_pct"] <= 4.2, f"Unexpected stop_pct: {r_trig}"
    print("[VCP_PIVOT v6.8 SELF-TEST] Legacy knife rejected, COILING watch & POCKET BREAKOUT passed!")


if __name__ == "__main__":
    _self_test()
