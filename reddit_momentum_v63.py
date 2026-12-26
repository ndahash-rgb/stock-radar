import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import yfinance as yf

_HVD_CACHE = {}  # sym -> (max_60d_vol, exp_ts)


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


def get_60d_max_daily_volume(sym):
    """Fetches max single-day volume over the prior 60 trading sessions (cached 6h)."""
    s = str(sym or "").upper().lstrip("$").strip()
    if not s:
        return 0.0
    now = time.time()
    cached = _HVD_CACHE.get(s)
    if cached and cached[1] > now:
        return cached[0]
    max_v = 0.0
    try:
        df = yf.download(s, period="3mo", interval="1d", progress=False, auto_adjust=False, threads=False)
        if df is not None and not df.empty and "Volume" in df:
            vols = df["Volume"]
            if hasattr(vols, "columns"):
                vols = vols.iloc[:, 0]
            # Exclude today's partial candle (last row) when >= 2 rows exist
            hist = vols.iloc[:-1] if len(vols) >= 2 else vols
            vals = [float(v) for v in hist.dropna().tolist() if float(v) > 0]
            if vals:
                max_v = max(vals[-60:])
    except Exception:
        max_v = 0.0
    _HVD_CACHE[s] = (max_v, now + 6 * 3600)
    return max_v


def is_midday_chop_ksa(now_ksa=None):
    """
    1:00 PM - 3:35 PM ET = 9:00 PM to 11:35 PM KSA in winter, one hour earlier in summer.
    Reddit algo rule: kill mediocre momentum entries after 9:00 PM KSA unless Top-5 Gainer / HVD / VCP.
    """
    dt = (now_ksa or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    mins = dt.hour * 60 + dt.minute
    return (13 * 60) <= mins <= (15 * 60 + 35)


def evaluate_reddit_momentum_guards(sym, live_price, bars_5m, card=None, check_hvd_online=True, now_ksa=None):
    """
    Applies the 4 Reddit small-cap momentum rules (v6.8):
      1. 50% Wave Retracement Kill (reject if retraced > 48% of day's Low->HOD range)
      2. 2% Breakout Chase Guard & $0.30 Max Dollar Stop Cap
      3. HVD (Highest Volume Day vs 60d daily max, >= 1M shares)
      4. Post-9:00 PM KSA Midday Chop Filter (Top-5 / HVD / VCP only, Score >= 84)
    """
    card = card if isinstance(card, dict) else {}
    prc = _f(live_price or card.get("price"))
    if prc < 1.00:
        return {"ok": False, "code": "price_below_1", "reason": "السعر أقل من $1.00"}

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

    # Determine intraday High (HOD) and Low (LOD)
    hod = max([_f(card.get("dayHigh") or card.get("high") or card.get("hod"))] + [b["h"] for b in bars] + [prc])
    lod_candidates = [x for x in ([_f(card.get("dayLow") or card.get("low"))] + [b["l"] for b in bars]) if x > 0]
    lod = min(lod_candidates) if lod_candidates else prc

    # ------------------------------------------------------------------
    # Rule 1: 50% Wave Retracement Kill
    # ------------------------------------------------------------------
    wave_span = hod - lod
    retrace_ratio = 0.0
    if wave_span > 0 and (hod / max(lod, 1e-6) - 1.0) >= 0.08:
        retrace_ratio = (hod - prc) / wave_span
        if retrace_ratio > 0.48:
            return {
                "ok": False,
                "code": "wave_retraced_50pct",
                "reason": f"انكسار موجة الزخم: تراجع {retrace_ratio*100:.0f}% من قمة اليوم (${hod:.2f}) وتجاوز خط الـ 48%",
                "retrace_pct": round(retrace_ratio * 100.0, 1),
            }

    # ------------------------------------------------------------------
    # Rule 2: 2% Breakout Chase Guard & $0.30 Max Stop Cap
    # ------------------------------------------------------------------
    chase_pct = 0.0
    if len(bars) >= 4:
        prior_pivot_hi = max(b["h"] for b in bars[-4:-1])
        curr = bars[-1]
        # If current bar just exploded far past prior 3-bar high by > 2.2% without a tight base, block late market chase
        if prior_pivot_hi > 0 and prc > prior_pivot_hi:
            chase_pct = ((prc - prior_pivot_hi) / prior_pivot_hi) * 100.0
            bar_jump_pct = ((curr["c"] - curr["o"]) / max(curr["o"], 1e-6)) * 100.0
            if chase_pct > 2.4 and bar_jump_pct > 3.2:
                return {
                    "ok": False,
                    "code": "chase_guard_2pct",
                    "reason": f"حارس المطاردة (2%): السعر شطح +{chase_pct:.1f}% فوق نقطة الاختراق (${prior_pivot_hi:.2f}) بشمعة منفردة",
                    "chase_pct": round(chase_pct, 2),
                }

    # Cap dollar stop loss to max($0.30, 2.2%) and <= 6.0%
    pct_stop_dist = prc * 0.055
    capped_dollar_risk = min(0.30, pct_stop_dist)
    # Ensure at least 2.0% breathing room on higher-priced $10-$15 stocks so normal noise doesn't clip immediately, unless <= $5.50
    if prc <= 5.50:
        final_risk = min(0.30, max(prc * 0.025, min(pct_stop_dist, prc * 0.055)))
    else:
        final_risk = min(0.35, prc * 0.045)
    capped_stop_price = round(max(0.01, prc - final_risk), 4)
    capped_stop_pct = round((final_risk / prc) * 100.0, 2)

    # ------------------------------------------------------------------
    # Rule 3: HVD (Highest Volume Day vs last 60 daily candles)
    # ------------------------------------------------------------------
    cur_vol = _f(card.get("volume") or card.get("vol") or sum(b["v"] for b in bars))
    max_60d = _f(card.get("max_60d_vol"))
    if max_60d <= 0 and check_hvd_online and cur_vol >= 750_000:
        max_60d = get_60d_max_daily_volume(sym)

    is_hvd = False
    hvd_ratio = 0.0
    if max_60d > 0 and cur_vol >= 1_000_000:
        hvd_ratio = round(cur_vol / max_60d, 2)
        if cur_vol >= max_60d * 0.90:
            is_hvd = True

    # ------------------------------------------------------------------
    # Rule 4: Post-9:00 PM KSA Midday Chop Shield (Top-5 / HVD / VCP Only)
    # ------------------------------------------------------------------
    gainer_rank = int(_f(card.get("gainer_rank") or card.get("rank") or 99))
    is_top5 = (1 <= gainer_rank <= 5)
    is_vcp_trig = (card.get("vcp_status") == "TRIGGERED")
    cur_score = int(_f(card.get("score") or 78)) + (10 if is_hvd else 0) + (4 if is_top5 else 0)

    if is_midday_chop_ksa(now_ksa):
        if not (is_top5 or is_hvd or is_vcp_trig):
            return {
                "ok": False,
                "code": "midday_chop_after_9pm",
                "reason": "درع ركود بعد 9:00م: يُحظر الزخم العادي وقت غداء نيويورك لغير (Top 5 رابحين أو HVD أو اختراق VCP)",
            }
        if cur_score < 82:
            return {
                "ok": False,
                "code": "midday_low_score",
                "reason": f"درع بعد 9:00م: التقييم ({cur_score}) أقل من 82 المطلوبة لفترة الغداء",
            }

    return {
        "ok": True,
        "code": "reddit_momentum_pass",
        "is_hvd": is_hvd,
        "hvd_ratio": hvd_ratio,
        "max_60d_vol": int(max_60d),
        "is_top5": is_top5,
        "retrace_pct": round(retrace_ratio * 100.0, 1),
        "chase_pct": round(chase_pct, 2),
        "capped_stop_price": capped_stop_price,
        "capped_stop_pct": capped_stop_pct,
        "score_bonus": (10 if is_hvd else 0) + (4 if is_top5 else 0),
        "reason": (
            f"{'🔥 HVD تاريخي (' + str(hvd_ratio) + 'x من قمة 60 يوم) | ' if is_hvd else ''}"
            f"تراجع سليم ({retrace_ratio*100:.0f}% <= 48%) | وقف محمي (-${final_risk:.2f} / -{capped_stop_pct:.1f}%)"
        ),
    }


def _self_test():
    from datetime import datetime, timezone, timedelta
    t_morning = datetime(2026, 12, 28, 17, 45, tzinfo=timezone(timedelta(hours=3)))  # 5:45 PM KSA
    t_midday = datetime(2026, 12, 28, 21, 30, tzinfo=timezone(timedelta(hours=3)))   # 9:30 PM KSA

    # 1) Test 50% Retracement Kill (Low $2.00 -> HOD $3.00 -> current $2.40 = 60% retracement -> REJECT)
    bars_broken = [
        {"o": 2.00, "h": 2.50, "l": 2.00, "c": 2.48, "v": 200000},
        {"o": 2.48, "h": 3.00, "l": 2.45, "c": 2.90, "v": 350000},
        {"o": 2.90, "h": 2.92, "l": 2.60, "c": 2.62, "v": 250000},
        {"o": 2.62, "h": 2.65, "l": 2.38, "c": 2.40, "v": 210000},
    ]
    r1 = evaluate_reddit_momentum_guards("TEST1", 2.40, bars_broken, {"volume": 1000000}, check_hvd_online=False, now_ksa=t_morning)
    assert not r1["ok"] and r1["code"] == "wave_retraced_50pct", f"Failed 50% retrace test: {r1}"

    # 2) Test 2% Chase Guard (3 quiet bars high=$2.20, sudden spike bar to $2.32 = +5.45% chase -> REJECT)
    bars_chase = [
        {"o": 2.00, "h": 2.18, "l": 1.99, "c": 2.16, "v": 150000},
        {"o": 2.16, "h": 2.20, "l": 2.14, "c": 2.18, "v": 90000},
        {"o": 2.18, "h": 2.19, "l": 2.15, "c": 2.17, "v": 80000},
        {"o": 2.17, "h": 2.20, "l": 2.16, "c": 2.19, "v": 75000},
        {"o": 2.19, "h": 2.33, "l": 2.19, "c": 2.32, "v": 300000},
    ]
    r2 = evaluate_reddit_momentum_guards("TEST2", 2.32, bars_chase, {"volume": 900000}, check_hvd_online=False, now_ksa=t_morning)
    assert not r2["ok"] and r2["code"] == "chase_guard_2pct", f"Failed 2% chase guard test: {r2}"

    # 3) Test HVD + $0.30 Max Stop Cap + Midday Pass when HVD is active
    bars_good = [
        {"o": 4.20, "h": 4.60, "l": 4.18, "c": 4.55, "v": 400000},
        {"o": 4.55, "h": 4.85, "l": 4.50, "c": 4.80, "v": 550000},
        {"o": 4.80, "h": 4.86, "l": 4.74, "c": 4.82, "v": 220000},
        {"o": 4.82, "h": 4.88, "l": 4.78, "c": 4.85, "v": 190000},
        {"o": 4.85, "h": 4.94, "l": 4.84, "c": 4.93, "v": 480000},
    ]
    r3 = evaluate_reddit_momentum_guards(
        "TEST3", 4.93, bars_good,
        {"volume": 3_500_000, "max_60d_vol": 2_800_000, "score": 80, "gainer_rank": 8},
        check_hvd_online=False, now_ksa=t_midday
    )
    assert r3["ok"] and r3["is_hvd"], f"Expected HVD midday pass, got {r3}"
    assert round(4.93 - r3["capped_stop_price"], 2) <= 0.30, f"Expected <= $0.30 stop cap, got {r3}"

    # 4) Test Midday Chop Reject for non-Top5 & non-HVD after 9:00 PM KSA
    r4 = evaluate_reddit_momentum_guards(
        "TEST4", 4.93, bars_good,
        {"volume": 800_000, "max_60d_vol": 5_000_000, "score": 80, "gainer_rank": 12},
        check_hvd_online=False, now_ksa=t_midday
    )
    assert not r4["ok"] and r4["code"] == "midday_chop_after_9pm", f"Failed midday chop block: {r4}"
    print("[REDDIT_MOMENTUM v6.8 SELF-TEST] 50% Retrace Kill, 2% Chase, $0.30 Stop Cap, HVD & 9PM Chop Shield ALL PASSED!")


if __name__ == "__main__":
    _self_test()
