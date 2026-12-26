import json, os, sys, threading, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

ROOT = Path(__file__).resolve().parent
ACCOUNT_EQUITY = 2000.0
TARGET_EQUITY = 3000.0
MAX_RISK_DOLLARS = 30.0       # 1.5% max loss per trade
MAX_POSITION_DOLLARS = 1000.0 # 50% max allocation per trade
DAILY_MAX_LOSS = 60.0         # 3.0% daily circuit breaker

FALLBACK_STOP_MULT = 0.94     # نفس وقف الزخم في scanner.py عند غياب الوقف
BREAKER_FILE = ROOT / "daily_breaker_alert.json"

_REMINDER_STARTED = False
_LAST_REMINDER_DATE = ""


def _f(val, default=0.0):
    try:
        return float(val) if val is not None else default
    except Exception:
        return default


def slippage_pct(price):
    """نفس نموذج الانزلاق في scanner.py (SLIPPAGE_MODEL_CONFIG) حتى تطابق الخسارة المعروضة المحاسبة"""
    p = _f(price)
    return 1.6 if p < 1.0 else (0.9 if p <= 3.0 else 0.5)


def compute_safe_size(entry_price, stop_price, post_split_risk=False, account_equity=ACCOUNT_EQUITY):
    """
    Computes exact share count for Nasser's $2,000 capital preservation & +50% growth plan:
      - Normal setup: max $30 risk (1.5%), max $1,000 position (50% cash reserve)
      - Post-split / ultra-volatile setup: halved to $15 risk, max $500 position
    """
    ep = _f(entry_price)
    sp = _f(stop_price)
    if ep <= 0:
        return {"shares": 0, "pos_usd": 0.0, "risk_usd": 0.0, "tp1_price": 0.0, "tp2_price": 0.0}

    if sp <= 0 or sp >= ep:
        sp = round(ep * FALLBACK_STOP_MULT, 4)

    # المخاطرة = المسافة إلى الوقف الفعلي + الانزلاق المتوقع. الفجوات تحت الوقف قد تزيد الخسارة عن السقف
    per_share_risk = max((ep - sp) + (ep * slippage_pct(ep) / 100.0), ep * 0.015)

    # Auto-halve risk ($15 max risk / $500 max position) if Small-Cap Market Regime is COLD (Pop & Drop)
    if not post_split_risk:
        try:
            import regime_timestop_v68 as _reg68
            if _reg68.get_current_regime().get("regime") == "COLD":
                post_split_risk = True
        except Exception:
            pass
    risk_cap = (account_equity * 0.0075) if post_split_risk else (account_equity * 0.015)
    alloc_cap = (account_equity * 0.25) if post_split_risk else (account_equity * 0.50)

    by_risk = int(risk_cap // per_share_risk)
    by_alloc = int(alloc_cap // ep)
    shares = max(1, min(by_risk, by_alloc)) if ep <= alloc_cap else 0

    pos_usd = round(shares * ep, 2)
    actual_risk = round(shares * per_share_risk, 2)
    # 50% scale-out at +7% (locks quick profit & moves stop to breakeven), 50% runner at +16%
    tp1 = round(ep * 1.07, 4)
    tp2 = round(ep * 1.16, 4)
    est_win_usd = round((shares * 0.5 * (tp1 - ep)) + (shares * 0.5 * (tp2 - ep)), 2)

    return {
        "shares": shares,
        "pos_usd": pos_usd,
        "risk_usd": actual_risk,
        "stop_price": round(sp, 4),
        "tp1_price": tp1,
        "tp2_price": tp2,
        "est_win_usd": est_win_usd,
        "half_size_flag": bool(post_split_risk),
        "plan_label": f"درع $2K: {shares} سهم (${pos_usd:.0f}) | مخاطرة -${actual_risk:.0f} | هدف +${est_win_usd:.0f}",
    }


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
    r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": cid, "text": msg, "parse_mode": "HTML"}, timeout=8)
    return r.status_code == 200


def realized_today_usd(history, ny_day):
    """ربح/خسارة صفقات اليوم المغلقة بالدولار حسب حجم الدرع وقت التسجيل، بعد الانزلاق"""
    total = 0.0
    for h in history or []:
        if h.get("closed") and (h.get("ny_date") or h.get("date")) == ny_day:
            total += _f(h.get("plan_pos_usd")) * (_f(h.get("change_pct")) - slippage_pct(h.get("entry"))) / 100.0
    return round(total, 2)


def breaker_hit(history, ny_day):
    return realized_today_usd(history, ny_day) <= -DAILY_MAX_LOSS


def notify_breaker_once(ny_day, pnl):
    """تنبيه تليجرام واحد في اليوم عند تفعيل القاطع، حتى بعد إعادة تشغيل السيرفر"""
    try:
        if BREAKER_FILE.exists() and json.loads(BREAKER_FILE.read_text(encoding="utf-8")).get("day") == ny_day:
            return False
        if not _send_tg(f"🛑 <b>قاطع الخسارة اليومي مفعّل</b>\nخسارة صفقات اليوم المغلقة: <b>-${abs(pnl):.0f}</b> (الحد -${DAILY_MAX_LOSS:.0f})\n"
                        "لا صفقات جديدة في رادارك حتى الغد. الصفقات المفتوحة تُتابع حتى إغلاقها."):
            return False
        BREAKER_FILE.write_text(json.dumps({"day": ny_day, "pnl": pnl}), encoding="utf-8")
        return True
    except Exception as e:
        print(f"[CAPITAL_SHIELD] breaker alert failed: {type(e).__name__}")
        return False


def _cash_out_loop():
    """تذكير قبل إغلاق السوق الرسمي بـ 20 دقيقة، بتوقيت نيويورك حتى يصح في الصيف والإغلاق المبكر"""
    global _LAST_REMINDER_DATE
    while True:
        try:
            now_ny = datetime.now(ZoneInfo("America/New_York"))
            sc = sys.modules.get("scanner") or sys.modules.get("__main__")
            sched = sc.get_ny_market_schedule(now_ny) if hasattr(sc, "get_ny_market_schedule") else {}
            close_mins = int(sched.get("reg_close_mins") or 960)
            closed_day = sched.get("is_closed_day", now_ny.weekday() >= 5)
            left = close_mins - (now_ny.hour * 60 + now_ny.minute)
            d_str = now_ny.strftime("%Y-%m-%d")
            if not closed_day and 18 <= left <= 20 and _LAST_REMINDER_DATE != d_str:
                _LAST_REMINDER_DATE = d_str
                _send_tg(
                    "🛡️ <b>درع حماية الـ $2,000 — تذكير التصفية قبل الإغلاق</b>\n"
                    "باقي 20 دقيقة على إغلاق السوق الأمريكي الرسمي.\n"
                    "• <b>قاعدة عدم تكرار RETO:</b> ممنوع تبييت أي سهم سمول-كاب لليوم التالي (100% كاش ليلاً لتفادي فجوات الطروحات الفجرية).\n"
                    "• راجع محفظتك وتأكد من إغلاق المراكز المفتوحة قبل الإغلاق."
                )
        except Exception as e:
            print(f"[CAPITAL_SHIELD] reminder error: {type(e).__name__}")
        time.sleep(35)


def start_overnight_shield_daemon():
    global _REMINDER_STARTED
    if _REMINDER_STARTED:
        return
    _REMINDER_STARTED = True
    t = threading.Thread(target=_cash_out_loop, daemon=True, name="CapitalOvernightShield")
    t.start()


def _self_test():
    # Case 1: Tight VCP at $2.00, stop $1.94 -> capped at <= $1,000 position and <= $30 risk
    p1 = compute_safe_size(2.00, 1.94, post_split_risk=False)
    assert p1["pos_usd"] <= 1000.0 and p1["risk_usd"] <= 30.5, f"Failed tight VCP size: {p1}"
    # Case 2: Wider stop at $3.00, stop $2.85 -> risk strictly <= $30
    p2 = compute_safe_size(3.00, 2.85, post_split_risk=False)
    assert p2["risk_usd"] <= 30.5 and p2["pos_usd"] <= 1000.0, f"Failed wide stop size: {p2}"
    # Case 3: Post-split volatile stock -> halved risk <= $15 & pos <= $500
    p3 = compute_safe_size(4.00, 3.80, post_split_risk=True)
    assert p3["risk_usd"] <= 15.5 and p3["pos_usd"] <= 500.0, f"Failed post-split half size: {p3}"
    # Case 4: وقف الزخم الفعلي -6% على سهم $2 = لا تتجاوز $30 شاملة الانزلاق
    p4 = compute_safe_size(2.00, 1.88)
    assert p4["shares"] * 2.00 * (0.06 + 0.009) <= 30.0 and p4["pos_usd"] < 450, p4
    # Case 5: القاطع اليومي
    day = [{"closed": True, "ny_date": "2026-12-28", "entry": 2.0, "plan_pos_usd": 430.0, "change_pct": -6.0}]
    assert not breaker_hit(day * 2, "2026-12-28") and breaker_hit(day * 3, "2026-12-28") and not breaker_hit(day * 3, "2026-12-29")
    print("[CAPITAL_SHIELD v6.8 SELF-TEST] $2,000 Sizer ($30 Max Risk / $1,000 Max Pos / 11:40PM No-Overnight) PASSED!", p1)


if __name__ == "__main__":
    _self_test()
