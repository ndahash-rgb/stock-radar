import json, os, sqlite3, threading, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent
REGIME_FILE = ROOT / "regime_state.json"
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
}


def _f(val, default=0.0):
    try:
        return float(val) if val is not None else default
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


def evaluate_market_regime(candidates):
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
        if prc >= 1.0 and chg >= 5.0 and vol >= 150_000:
            pool.append((chg, c))

    pool.sort(key=lambda x: x[0], reverse=True)
    top = [x[1] for x in pool[:10]]
    ksa_str = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S KSA")

    if len(top) < 3:
        return {
            "regime": "NEUTRAL",
            "badge": "🌤️ سوق هادئ / بداية الجلسة",
            "follow_through_pct": 50.0,
            "sample_size": len(top),
            "risk_mult": 1.0,
            "advice": "عدد الأسهم المشتعلة قليل حالياً — انتظر اكتمال شروط VCP أو HVD المؤكدة.",
            "updated_ksa": ksa_str,
        }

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

    with _LOCK:
        _REGIME_STATE.update(state)
    try:
        tmp = REGIME_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(REGIME_FILE)
    except Exception:
        pass
    return state


def get_current_regime():
    if REGIME_FILE.exists():
        try:
            return json.loads(REGIME_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return dict(_REGIME_STATE)


def _extract_all_candidates_from_disk():
    items = []
    dj = ROOT / "data.json"
    if dj.exists():
        try:
            d = json.loads(dj.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for v in d.values():
                    if isinstance(v, list):
                        items.extend([x for x in v if isinstance(x, dict)])
                    elif isinstance(v, dict):
                        for sv in v.values():
                            if isinstance(sv, list):
                                items.extend([x for x in sv if isinstance(x, dict)])
        except Exception:
            pass
    fj = ROOT / "finviz_explosion_state.json"
    if fj.exists() and len(items) < 5:
        try:
            fd = json.loads(fj.read_text(encoding="utf-8"))
            items.extend(list((fd.get("candidates") or {}).values()))
        except Exception:
            pass
    return items


def check_15m_time_stops(live_price_map=None):
    """
    Scans active/open trades in radar.db; if a trade has been open >= 15 minutes
    and current gain < +2.0% (~0.5R), sends a one-time '15m Time-Stop Scratch' alert.
    """
    db = ROOT / "radar.db"
    if not db.exists():
        return 0

    if not _TIMESTOP_SENT and TIMESTOP_CACHE_FILE.exists():
        try:
            _TIMESTOP_SENT.update(json.loads(TIMESTOP_CACHE_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass

    # Build quick price lookup from data.json if live_price_map not supplied
    pmap = dict(live_price_map or {})
    if not pmap:
        for it in _extract_all_candidates_from_disk():
            s = str(it.get("symbol") or it.get("ticker") or "").upper()
            p = _f(it.get("price") or it.get("fv_price"))
            if s and p > 0:
                pmap[s] = p

    now = time.time()
    alerts_fired = 0
    try:
        con = sqlite3.connect(db)
        cur = con.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for tb in tables:
            if tb.startswith(("sqlite_", "legacy_")):
                continue
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({tb})").fetchall()]
            scol = "symbol" if "symbol" in cols else ("ticker" if "ticker" in cols else None)
            ecol = "entry_price" if "entry_price" in cols else ("price" if "price" in cols else None)
            tcol = next((c for c in ("entry_time", "created_at", "timestamp", "opened_at", "ts") if c in cols), None)
            if not (scol and ecol and tcol):
                continue

            where_open = "1=1"
            if "closed" in cols:
                where_open = "closed=0"
            elif "outcome" in cols:
                where_open = "outcome IN ('active', 'open', 'OPEN', '')"
            elif "status" in cols:
                where_open = "status IN ('active', 'open', 'OPEN')"
            else:
                continue

            rows = cur.execute(f"SELECT {scol}, {ecol}, {tcol} FROM {tb} WHERE {where_open}").fetchall()
            for sym_raw, ep_raw, ts_raw in rows:
                sym = str(sym_raw or "").upper().lstrip("$").strip()
                ep = _f(ep_raw)
                if not sym or ep <= 0 or ts_raw is None:
                    continue

                # Parse timestamp (epoch float/int or ISO string)
                opened_ts = 0.0
                if isinstance(ts_raw, (int, float)):
                    opened_ts = float(ts_raw) if ts_raw < 1e12 else (float(ts_raw) / 1000.0)
                else:
                    s_ts = str(ts_raw).strip()
                    if s_ts.isdigit():
                        opened_ts = float(s_ts)
                    else:
                        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
                            try:
                                dt_obj = datetime.strptime(s_ts[:len(fmt)], fmt)
                                # Assume KSA (+03:00) or UTC depending on drift; pick realistic age < 12h
                                ts_ksa = dt_obj.replace(tzinfo=timezone(timedelta(hours=3))).timestamp()
                                ts_utc = dt_obj.replace(tzinfo=timezone.utc).timestamp()
                                opened_ts = ts_ksa if 0 <= (now - ts_ksa) < 43200 else ts_utc
                                break
                            except Exception:
                                continue

                if opened_ts <= 0:
                    continue
                age_min = (now - opened_ts) / 60.0
                if not (15.0 <= age_min <= 75.0):
                    continue

                tkey = f"{sym}:{int(opened_ts)}"
                if tkey in _TIMESTOP_SENT:
                    continue

                cur_p = pmap.get(sym, 0.0)
                if cur_p <= 0:
                    continue
                gain_pct = ((cur_p - ep) / ep) * 100.0

                if gain_pct < 2.0:
                    msg = (
                        f"⏱️ <b>تنبيه الوقف الزمني (15 دقيقة) على ${sym}</b>\n"
                        f"مضى <b>{int(age_min)} دقيقة</b> منذ الدخول (${ep:.2f}) والسعر الحالي <b>${cur_p:.2f}</b> ({gain_pct:+.1f}% فقط < +2.0%).\n"
                        f"• <b>منهجية درع الـ $2,000:</b> السهم الصادق ينطلق فور الاختراق؛ الركود يعني امتصاص بيعي.\n"
                        f"• القرار المقترح: <b>إغلاق قرب التعادل (Scratch)</b> وحفظ الكاش بدلاً من انتظار ضرب الوقف (-$30)."
                    )
                    if _send_tg(msg):
                        _TIMESTOP_SENT[tkey] = now
                        alerts_fired += 1
        con.close()
    except Exception:
        pass

    if alerts_fired > 0:
        try:
            # Keep last 200 keys
            trimmed = dict(sorted(_TIMESTOP_SENT.items(), key=lambda x: x[1])[-200:])
            TIMESTOP_CACHE_FILE.write_text(json.dumps(trimmed), encoding="utf-8")
        except Exception:
            pass
    return alerts_fired


def _regime_loop():
    global _LAST_REPORT_DATE
    while True:
        try:
            cands = _extract_all_candidates_from_disk()
            st = evaluate_market_regime(cands)
            check_15m_time_stops()

            # Fire daily 5:45 PM KSA Opening Regime Report (Mon-Fri, 15 mins after US Regular open)
            now_ksa = datetime.now(timezone(timedelta(hours=3)))
            if now_ksa.weekday() in (0, 1, 2, 3, 4) and now_ksa.hour == 17 and 45 <= now_ksa.minute <= 47:
                d_str = now_ksa.strftime("%Y-%m-%d")
                if _LAST_REPORT_DATE != d_str:
                    _LAST_REPORT_DATE = d_str
                    r_usd = 15 if st.get("risk_mult", 1.0) <= 0.5 else 30
                    p_usd = 500 if st.get("risk_mult", 1.0) <= 0.5 else 1000
                    _send_tg(
                        f"🌡️ <b>تقرير حرارة سوق السمول-كاب (5:45م — بعد أول 15 دقيقة افتتاح)</b>\n"
                        f"الحالة الآن: <b>{st['badge']}</b>\n"
                        f"• <b>خطة درع الـ $2,000 لليوم:</b> سقف المخاطرة <b>1R = ${r_usd}</b> | سقف المركز <b>${p_usd}</b> | قاطع الدائرة اليومي <b>-$60</b>\n"
                        f"• <b>التوجيه المنهجي:</b> {st['advice']}\n"
                        f"• لا تنسَ قاعدة <b>الوقف الزمني 15 دقيقة</b> لأي صفقة لا تتحرك +2% بعد الاختراق."
                    )
        except Exception:
            pass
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
    r_hot = evaluate_market_regime(hot_sample)
    assert r_hot["regime"] == "HOT" and r_hot["risk_mult"] == 1.0, f"Expected HOT regime, got {r_hot}"

    # 2) Test COLD Pop & Drop Market detection (>= 50% faded below VWAP / >48% retrace -> auto 0.5x risk!)
    cold_sample = [
        {"symbol": f"C{i}", "price": 2.1, "change_pct": 12.0, "volume": 900_000, "vwap_dist_pct": -3.1, "retrace_from_hod_pct": 62.0}
        for i in range(5)
    ] + [
        {"symbol": "OK1", "price": 3.0, "change_pct": 15.0, "volume": 1_500_000, "vwap_dist_pct": 1.2, "retrace_from_hod_pct": 18.0}
    ]
    r_cold = evaluate_market_regime(cold_sample)
    assert r_cold["regime"] == "COLD" and r_cold["risk_mult"] == 0.5, f"Expected COLD 0.5x regime, got {r_cold}"

    # Restore current live evaluation from disk
    live_st = evaluate_market_regime(_extract_all_candidates_from_disk())
    print("[REGIME_TIMESTOP v6.8 SELF-TEST] HOT (1.0R) & COLD (0.5R Auto-Throttle) PASSED! Live:", live_st["badge"])


if __name__ == "__main__":
    _self_test()
