import ast, base64, json, os, re, requests
from pathlib import Path

root = Path("/opt/stock-radar")

# 1) Add deduplicated Telegram Coiling Alert helper to vcp_pivot.py
vp_path = root / "vcp_pivot.py"
vp_src = vp_path.read_text(encoding="utf-8")

coiling_helper = '''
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
        f"🎯 <b>استعداد VCP — تضييق وجفاف بيعي عند الزناد!</b>\\n"
        f"الرمز: <b>${s}</b> | السعر الحالي: <b>${prc:.2f}</b> ({chg:+.1f}%)\\n"
        f"التوقيت: {ksa_t} | الفلوت: {flt_txt} | عن VWAP: {vw_d:+.1f}%\\n"
        f"• نطاق التضييق: <b>{vres.get('contraction_pct')}%</b> | جفاف الفوليوم: <b>{int(_f(vres.get('dryup_ratio'))*100)}%</b>\\n"
        f"• ⚡ <b>زناد الاختراق المشروط: ${trig:.2f}</b> (لا تدخل قبل كسره بسيولة خضراء)\\n"
        f"• 🛑 الوقف الهيكلي المشدود: <b>${stop_p:.2f}</b> (-{vres.get('stop_pct')}%)\\n"
        f"• 🎯 الأهداف: جني 50% عند <b>${tp1:.2f}</b> ثم ملاحقة <b>${tp2:.2f}</b>\\n"
        f"🛡️ <b>درع محفظة الـ $2,000{' (نصف حجم نانو)' if nano_risk else ''}:</b>\\n"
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
'''

if "def notify_vcp_coiling_ready(" not in vp_src:
    vp_src = vp_src.replace("def _self_test():", coiling_helper + "\n\ndef _self_test():", 1)
    ast.parse(vp_src)
    vp_path.write_text(vp_src, encoding="utf-8")
    print("OK: notify_vcp_coiling_ready added to vcp_pivot.py")

# 2) Wire COILING Telegram hook inside scanner.py right after evaluate_vcp_pivot
sc_path = root / "scanner.py"
sc_src = sc_path.read_text(encoding="utf-8")

target_line = 'if _vres.get("status") in ("TRIGGERED", "COILING"):'
hook_line = (
    'if _vres.get("status") == "COILING" and not s.get("sec_toxic"):\n'
    '                _vcp_engine.notify_vcp_coiling_ready(s.get("symbol") or s.get("ticker"), live_prc, _vres, s)\n'
    '            if _vres.get("status") in ("TRIGGERED", "COILING"):'
)

if "notify_vcp_coiling_ready(" not in sc_src and target_line in sc_src:
    sc_src = sc_src.replace(target_line, hook_line, 1)
    ast.parse(sc_src)
    sc_path.write_text(sc_src, encoding="utf-8")
    print("OK: scanner.py wired to fire Telegram alert on VCP COILING readiness")

# 3) Sync vcp_pivot.py & scanner.py to GitHub
ef = root / ".env"
if ef.exists():
    env = dict(l.split("=", 1) for l in ef.read_text().splitlines() if "=" in l and not l.startswith("#"))
    gh_tok = env.get("GITHUB_TOKEN", "").strip().strip('"').strip("'")
    repo = env.get("GITHUB_REPO", "ndahash-rgb/stock-radar").strip().strip('"').strip("'")
    if gh_tok:
        hdr = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {gh_tok}"}
        for fn in ("vcp_pivot.py", "scanner.py"):
            fp = root / fn
            u = f"https://api.github.com/repos/{repo}/contents/{fn}"
            rg = requests.get(u, headers=hdr, timeout=15)
            sha = rg.json().get("sha") if rg.status_code == 200 else None
            b64 = base64.b64encode(fp.read_bytes()).decode()
            payload = {"message": f"feat(v6.8): Telegram Get-Ready alert on VCP coiling setups ({fn})", "content": b64, "branch": "main"}
            if sha:
                payload["sha"] = sha
            rp = requests.put(u, headers=hdr, json=payload, timeout=30)
            print("GitHub sync", fn, rp.status_code)
