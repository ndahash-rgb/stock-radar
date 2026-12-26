import json, os, sqlite3, threading, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

ROOT = Path(__file__).resolve().parent
REGIME_FILE = ROOT / "regime_state.json"
REGIME_MAX_AGE_SEC = 1800      # قراءة أقدم من 30 دقيقة لا تخفض الحجم
TIMESTOP_CACHE_FILE = ROOT / "timestop_alerts.json"

_LOCK = threading.Lock()
_STARTED = False
_LAST_REPORT_DATE = ""
_TIMESTOP_SENT = {}  # trade_key -> timestamp
_REGIME_STATE = {
    "regime": "NEUTRAL",
    "badge": "🌤️ سوق متوازن (انتقائية عالية)",
    "follow_through_pct": 50.0,
    "sample_size": 0,
    "risk_mult": 1.0,
    "advice": "التزم بفرص VCP و HVD ذات التقييم >= 82 وحجم المخاطرة القياسي ($30).",
    "updated_ksa": "",
    "updated_ts": 0,
}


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


def _send_tg(msg):
    env = _load_env()
    tok = os.getenv("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN") or ""
    cid = os.getenv("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID") or ""
    if not tok or not cid:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=8,
        )
        return r.status_code == 200
    except Exception:
        return False


def _store(state):
    state["updated_ts"] = time.time()
    with _LOCK:
        _REGIME_STATE.update(state)
    try:
        tmp = REGIME_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(REGIME_FILE)
    except Exception as e:
        print(f"[REGIME] save failed: {type(e).__name__}")
    return state


def evaluate_market_regime(candidates, persist=True):
    """
    Evaluates Small-Cap Market Temperature (HOT / NEUTRAL / COLD) from active top gainers:
      - Healthy runner: price >= $1.00, above VWAP (vwap_dist_pct >= -0.35), holding upper wave (retrace <= 35%)
      - Pop & Drop trap: below VWAP or retraced > 48% from HOD
    """
    pool = []
    for c in (candidates or []):
        if not isinstance(c, dict):
            continue
        prc = _f(c.get("price") or c.get("fv_price"))
        chg = _f(c.get("changesPercentage") or c.get("change_pct") or c.get("chg_pct") or c.get("fv_change_pct"))
        vol = _f(c.get("volume") or c.get("vol") or c.get("fv_volume"))
        if prc >= 1.0 and chg >= 5.0 and vol >= 150_000 and c.get("vwap_dist_pct") is not None:
            pool.append((chg, c))

    pool.sort(key=lambda x: x[0], reverse=True)
    top = [x[1] for x in pool[:10]]
    ksa_str = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S KSA")

    if len(top) < 3:
        state = {
            "regime": "NEUTRAL",
            "badge": "🌤️ سوق هادئ / بداية الجلسة",
            "follow_through_pct": 50.0,
            "sample_size": len(top),
            "risk_mult": 1.0,
            "advice": "عدد الأسهم المشتعلة قليل حالياً — انتظر اكتمال شروط VCP أو HVD المؤكدة.",
            "updated_ksa": ksa_str,
        }
        return _store(state) if persist else state

    healthy = 0
    faded = 0
    for it in top:
        vw_d = it.get("vwap_dist_pct")
        ret = _f(it.get("retrace_from_hod_pct"))
        above_vw = (vw_d is None) or (_f(vw_d) >= -0.35)
        if above_vw and ret <= 35.0 and not it.get("sec_toxic"):
            healthy += 1
        elif (vw_d is not None and _f(vw_d) < -1.0) or ret >= 48.0:
            faded += 1

    ft_pct = round((healthy / len(top)) * 100.0, 1)
    fade_pct = round((faded / len(top)) * 100.0, 1)

    if ft_pct >= 60.0 and fade_pct <= 30.0:
        state = {
            "regime": "HOT",
            "badge": f"🔥 سوق سمول-كاب حار ({ft_pct:.0f}% استمرارية اختراقات)",
            "follow_through_pct": ft_pct,
            "sample_size": len(top),
            "risk_mult": 1.0,
            "advice": "السيولة تدعم الاختراقات: حجم قياسي ($30 مخاطرة = 1R)، بيع 50% عند +7% وملاحقة +16%..+25%.",
            "updated_ksa": ksa_str,
        }
    elif fade_pct >= 50.0 or ft_pct <= 30.0:
        state = {
            "regime": "COLD",
            "badge": f"❄️ سوق بارد / مصائد Pop & Drop ({fade_pct:.0f}% كسر كاذب)",
            "follow_through_pct": ft_pct,
            "sample_size": len(top),
            "risk_mult": 0.5,
            "advice": "تحذير كسر كاذب: تم خفض الحجم تلقائياً للنصف ($15 مخاطرة / $500 سقف مركز) — اجنِ ربحك سريعاً عند +5%..+7%.",
            "updated_ksa": ksa_str,
        }
    else:
        state = {
            "regime": "NEUTRAL",
            "badge": f"🌤️ سوق متوازن ({ft_pct:.0f}% تماسك فوق VWAP)",
            "follow_through_pct": ft_pct,
            "sample_size": len(top),
            "risk_mult": 1.0,
            "advice": "انتقائية صارمة: ركز فقط على Top 5 رابحين أو ختم HVD / اختراق VCP بوقف مشدود.",
            "updated_ksa": ksa_str,
        }

    return _store(state) if persist else state


def get_current_regime():
    st = dict(_REGIME_STATE)
    if not st.get("updated_ts") and REGIME_FILE.exists():
        try:
            st = json.loads(REGIME_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    if time.time() - _f(st.get("updated_ts")) > REGIME_MAX_AGE_SEC:
        return {**st, "regime": "NEUTRAL", "risk_mult": 1.0, "badge": "🌤️ لا قراءة حديثة لحرارة السوق",
                "advice": "حجم المخاطرة القياسي حتى تتوفر قراءة جديدة."}
    return st


def check_15m_time_stops():
    """تنبيه واحد لكل صفقة مفتوحة منذ 15 إلى 75 دقيقة وربحها أقل من +2%. يقرأ جدول trades الذي يكتبه radar_daemon.py"""
    db = ROOT / "radar.db"
    if not db.exists():
        return 0
    if not _TIMESTOP_SENT and TIMESTOP_CACHE_FILE.exists():
        try:
            _TIMESTOP_SENT.update(json.loads(TIMESTOP_CACHE_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    con = sqlite3.connect(db, timeout=10)
    try:
        rows = con.execute("SELECT trade_key, side, symbol, entry, current_price, updated_at, payload_json "
                           "FROM trades WHERE closed=0").fetchall()
    finally:
        con.close()

    now, fired = time.time(), 0
    for tkey, side, sym, ep, cur_p, updated_at, payload in rows:
        try:
            opened_ts = _f(json.loads(payload).get("scanned_ts"))
            price_age = now - datetime.fromisoformat(updated_at).timestamp()
        except Exception:
            continue
        ep, cur_p, age_min = _f(ep), _f(cur_p), (now - opened_ts) / 60.0
        if ep <= 0 or cur_p <= 0 or price_age > 600 or not (15.0 <= age_min <= 75.0) or tkey in _TIMESTOP_SENT:
            continue
        gain_pct = (cur_p / ep - 1.0) * 100.0
        if gain_pct >= 2.0:
            continue
        book = "قناص جيميناي" if side == "AI" else "رادارك"
        if _send_tg(
            f"⏱️ <b>تنبيه الوقف الزمني (15 دقيقة) على ${sym}</b> ({book})\n"
            f"مضى <b>{int(age_min)} دقيقة</b> منذ الدخول (${ep:.2f}) والسعر الحالي <b>${cur_p:.2f}</b> ({gain_pct:+.1f}% فقط &lt; +2.0%).\n"
            f"• <b>منهجية درع الـ $2,000:</b> السهم الصادق ينطلق فور الاختراق؛ الركود يعني امتصاص بيعي.\n"
            f"• القرار المقترح: <b>إغلاق قرب التعادل (Scratch)</b> بدلاً من انتظار ضرب الوقف."
        ):
            _TIMESTOP_SENT[tkey] = now
            fired += 1
    if fired:
        trimmed = dict(sorted(_TIMESTOP_SENT.items(), key=lambda x: x[1])[-200:])
        TIMESTOP_CACHE_FILE.write_text(json.dumps(trimmed), encoding="utf-8")
    return fired


def _regime_loop():
    global _LAST_REPORT_DATE
    while True:
        try:
            check_15m_time_stops()

            # تقرير يومي بعد الافتتاح بـ 15 دقيقة. يُرسل فقط إذا كانت القراءة من جلسة اليوم، فلا يخرج في العطل
            now_ny = datetime.now(ZoneInfo("America/New_York"))
            if now_ny.weekday() < 5 and now_ny.hour == 9 and 45 <= now_ny.minute <= 55:
                d_str = now_ny.strftime("%Y-%m-%d")
                st = get_current_regime()
                if _LAST_REPORT_DATE != d_str and time.time() - _f(st.get("updated_ts")) < 900:
                    _LAST_REPORT_DATE = d_str
                    r_usd = 15 if st.get("risk_mult", 1.0) <= 0.5 else 30
                    p_usd = 500 if st.get("risk_mult", 1.0) <= 0.5 else 1000
                    _send_tg(
                        f"🌡️ <b>تقرير حرارة سوق السمول-كاب (بعد أول 15 دقيقة من الافتتاح)</b>\n"
                        f"الحالة الآن: <b>{st['badge']}</b>\n"
                        f"• <b>خطة درع الـ $2,000 لليوم:</b> سقف المخاطرة <b>1R = ${r_usd}</b> | سقف المركز <b>${p_usd}</b> | قاطع الدائرة اليومي <b>-$60</b>\n"
                        f"• <b>التوجيه المنهجي:</b> {st['advice']}\n"
                        f"• لا تنسَ قاعدة <b>الوقف الزمني 15 دقيقة</b> لأي صفقة لا تتحرك +2% بعد الاختراق."
                    )
        except Exception as e:
            print(f"[TIMESTOP] {type(e).__name__}: {e}")
        time.sleep(60)


def start_regime_timestop_daemon():
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
    t = threading.Thread(target=_regime_loop, daemon=True, name="RegimeAndTimeStopV68")
    t.start()


def _self_test():
    # 1) Test HOT Market detection (>= 60% runners holding above VWAP & upper wave)
    hot_sample = [
        {"symbol": f"H{i}", "price": 2.5 + i*0.2, "change_pct": 18 + i*3, "volume": 1_200_000, "vwap_dist_pct": 1.8, "retrace_from_hod_pct": 14.0}
        for i in range(6)
    ] + [
        {"symbol": "F1", "price": 1.8, "change_pct": 9.0, "volume": 600_000, "vwap_dist_pct": -2.5, "retrace_from_hod_pct": 58.0}
    ]
    r_hot = evaluate_market_regime(hot_sample, persist=False)
    assert r_hot["regime"] == "HOT" and r_hot["risk_mult"] == 1.0, f"Expected HOT regime, got {r_hot}"

    # 2) Test COLD Pop & Drop Market detection (>= 50% faded below VWAP / >48% retrace -> auto 0.5x risk!)
    cold_sample = [
        {"symbol": f"C{i}", "price": 2.1, "change_pct": 12.0, "volume": 900_000, "vwap_dist_pct": -3.1, "retrace_from_hod_pct": 62.0}
        for i in range(5)
    ] + [
        {"symbol": "OK1", "price": 3.0, "change_pct": 15.0, "volume": 1_500_000, "vwap_dist_pct": 1.2, "retrace_from_hod_pct": 18.0}
    ]
    r_cold = evaluate_market_regime(cold_sample, persist=False)
    assert r_cold["regime"] == "COLD" and r_cold["risk_mult"] == 0.5, f"Expected COLD 0.5x regime, got {r_cold}"

    print("[REGIME_TIMESTOP v6.8 SELF-TEST] HOT (1.0R) & COLD (0.5R Auto-Throttle) PASSED!")


if __name__ == "__main__":
    _self_test()
