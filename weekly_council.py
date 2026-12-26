#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
📋 مجلس السبت — weekly_council.py (v5.2 Unified Edition)
=========================================================
يقرأ صفقات الأسبوع المنتهي من radar.db (جدول trades) + سجلات الفلاتر (logs/outcomes_*.json) + صحة السيرفر،
ويطبّق نفس المحاسبة المتحفظة v5.2 المستخدمة في تبويب «مستوانا» من مصدر حقيقة واحد (slippage_config):
  • خصم السبريد والانزلاق ذهاباً وإياباً (افتراضياً: 1.6% تحت $1 • 0.9% حتى $3 • 0.5% فوق $3)
  • نسبة النجاح = الرابحة ÷ كل الصفقات المغلقة (التعادل داخل المقام)
  • حساب المتوسط (Mean) والوسيط (Median) مع المقارنة بخط الأساس لآخر 4 أسابيع
  • تدقيق عادل لفلاتر الاستبعاد بخصم نفس السبريد وعزل الأسهم ضعيفة السيولة غير القابلة للتنفيذ
  • تطهير تلقائي صارم لأي مفاتيح أو توكنات (Secret Redaction) قبل إرسال السجلات للنماذج أو حفظ المحضر

الاتصال بالنماذج الثلاثة (Claude • Gemini • Qwen):
  • الخيار السريع بمفتاح واحد: ضع OPENROUTER_API_KEY فقط في .env فيحضر الأعضاء الثلاثة جميعاً عبر OpenRouter.
  • أو بالمفاتيح المباشرة: ANTHROPIC_API_KEY • GEMINI_API_KEY • QWEN_API_KEY (ويمكن المزج بينها وبين OpenRouter).
  • المرحلة 1 تعمل دائماً بدون أي مفاتيح AI؛ وأي عطل في عضو أو مرحلة يُعزل في قسمه دون إيقاف المحضر.
"""
import os
import re
import sys
import json
import time
import base64
import sqlite3
import argparse
import statistics
import subprocess
import traceback
from datetime import datetime, timedelta, timezone, date

try:
    import requests
except ImportError:
    requests = None

KSA_TZ = timezone(timedelta(hours=3))


# ==================== 0. الإعدادات (.env) ومصدر السبريد الموحد ====================

def _load_dotenv(path):
    """قراءة .env بسيطة عند التشغيل اليدوي (systemd يمررها عبر EnvironmentFile)."""
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_load_dotenv(os.getenv("COUNCIL_ENV_FILE") or os.path.join(BASE_DIR, ".env"))


def _flag(name, default="0"):
    return str(os.getenv(name, default)).strip().lower() in ("1", "true", "yes", "on")


DB_PATH = os.getenv("RADAR_DB_PATH", os.path.join(BASE_DIR, "radar.db"))
DATA_JSON_PATH = os.getenv("RADAR_JSON_PATH", os.path.join(BASE_DIR, "data.json"))
LOGS_DIR = os.getenv("RADAR_LOG_DIR") or os.path.join(os.path.dirname(os.path.abspath(DB_PATH)) or BASE_DIR, "logs")
COUNCIL_JSON_PATH = os.getenv("COUNCIL_JSON_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(DATA_JSON_PATH)), "council.json"
)

CLEAN_PERF_START = os.getenv("COUNCIL_CLEAN_START", "2026-12-21")
ACCEPTED_ACCT_VERS = {v.strip() for v in os.getenv("COUNCIL_ACCEPTED_VERSIONS", "v5.1,v5.2").split(",") if v.strip()} | {"v6.8"}   # v6.8 دائماً، حتى لو بقي .env القديم
TRADE_SIZE_USD = float(os.getenv("COUNCIL_TRADE_SIZE_USD", "1000"))
MIN_SAMPLE = int(os.getenv("COUNCIL_MIN_SAMPLE", "20"))            # حد أدنى 20 حالة قبل إصدار توصية تغيير قاعدة
EXPLORATORY_SAMPLE = int(os.getenv("COUNCIL_EXPLORATORY_MIN", "8"))
WYCKOFF_GATE_SAMPLE = int(os.getenv("COUNCIL_WYCKOFF_GATE", "20"))
ARCHIVE_WEEKS = int(os.getenv("COUNCIL_ARCHIVE_WEEKS", "12"))
WYCKOFF_FIELD = os.getenv("COUNCIL_WYCKOFF_FIELD", "").strip()

GITHUB_TOKEN = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_PAT") or "").strip()
GITHUB_REPO = (os.getenv("GITHUB_REPO") or "").strip()
GITHUB_BRANCH = (os.getenv("GITHUB_BRANCH") or "main").strip()
TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()

OPENROUTER_API_KEY = (os.getenv("OPENROUTER_API_KEY") or "").strip()
ANTHROPIC_API_KEY = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
QWEN_API_KEY = (os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY") or "").strip()

COUNCIL_PUSH_GITHUB = _flag("COUNCIL_PUSH_GITHUB", "1")
COUNCIL_TELEGRAM = _flag("COUNCIL_TELEGRAM", "1")
COUNCIL_SCHEMA_VERSION = 2

DEFAULT_SLIPPAGE_CFG = {
    "under_1_usd_pct": 1.6,
    "from_1_to_3_usd_pct": 0.9,
    "above_3_usd_pct": 0.5,
}


def load_unified_slippage_config():
    """قراءة شرائح السبريد من مصدر حقيقة واحد (data.json المصدّر من scanner.py مع مساندة القيم القياسية)."""
    cfg = dict(DEFAULT_SLIPPAGE_CFG)
    if os.path.isfile(DATA_JSON_PATH):
        try:
            with open(DATA_JSON_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            sc = (d or {}).get("slippage_config")
            if isinstance(sc, dict):
                for k in DEFAULT_SLIPPAGE_CFG:
                    if sc.get(k) is not None:
                        cfg[k] = float(sc[k])
        except Exception:
            pass
    return cfg


SLIPPAGE_CFG = load_unified_slippage_config()

_SECRET_QUERY_RE = re.compile(
    r"(?i)((?:api[_-]?key|auth|token|access[_-]?token|secret|password|key)=)([^&\s'\"<>]+)"
)
_SECRET_TG_BOT_RE = re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}")
_SECRET_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|gho_[A-Za-z0-9]{16,}|"
    r"sk-ant-[A-Za-z0-9_-]{16,}|sk-or-v1-[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{25,})\b"
)
_SECRET_BEARER_RE = re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9._\-]{14,})")


def redact_secrets(text):
    """تطهير أي نص أو خطأ أو سجل أو git diff من جميع المفاتيح والتوكنات قبل الإرسال أو الحفظ."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""
    s = _SECRET_QUERY_RE.sub(r"\1[REDACTED]", s)
    s = _SECRET_TG_BOT_RE.sub("bot[REDACTED]", s)
    s = _SECRET_TOKEN_PREFIX_RE.sub("[REDACTED_KEY]", s)
    s = _SECRET_BEARER_RE.sub(r"\1[REDACTED]", s)
    env_secrets = (
        OPENROUTER_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, QWEN_API_KEY,
        GITHUB_TOKEN, TELEGRAM_BOT_TOKEN,
        os.getenv("POLYGON_API_KEY", ""), os.getenv("MASSIVE_API_KEY", ""),
        os.getenv("FINVIZ_API_KEY", ""), os.getenv("TWELVEDATA_API_KEY", ""),
    )
    for sec in env_secrets:
        sec_s = str(sec or "").strip()
        if len(sec_s) >= 8 and sec_s in s:
            s = s.replace(sec_s, "[REDACTED]")
    return s


TRACK_LABELS = {
    "momentum": "🚀 زخم رشيق",
    "spark": "💥 انفجار / شرارة / طرح",
    "pivot": "🛡️ ارتكاز",
    "gemini": "🤖 قناص جيميناي",
}
SESSION_LABELS = {"pre": "بري-ماركت", "regular": "السوق الرسمي", "after": "أفتر-آورز"}
REASON_AR = {
    "crowd_tape_gate": "ضعف نبض السيولة اللحظية",
    "delayed_quote_blocked": "سعر متأخر بدون مصدر لحظي مؤكد",
    "daily_rsi_overbought": "تشبع RSI يومي",
    "float_missing_or_high": "أسهم حرة مرتفعة أو غير مؤكدة",
    "gain_out_of_range": "خارج نطاق نسبة الصعود",
    "insufficient_session_bars": "أقل من شمعتين في الجلسة",
    "low_dollar_vol": "سيولة دولارية منخفضة",
    "low_rvol": "سيولة نسبية RVOL ضعيفة",
    "mcap_too_large": "قيمة سوقية فوق السمول-كاب",
    "news_red_flag": "خبر سلبي / طرح أو تخفيف",
    "no_extended_session_print": "بلا تداول في الجلسة الممتدة",
    "no_intraday_5m_bars": "نقص شموع 5 دقائق",
    "opening_bell_shield": "درع أول 10 دقائق للافتتاح",
    "overhead_resistance": "جدار مقاومة قريب",
    "pattern_not_matched": "عدم اكتمال نموذج موجة1/موجة2/علم تدوير",
    "price_out_of_range": "خارج النطاق السعري",
    "score_below_min": "التقييم أقل من عتبة الدرجة A",
    "sec_toxic_filing": "إفصاح تخفيف SEC EDGAR",
    "vwap_or_ema9": "كسر أو ابتعاد عن VWAP / EMA9",
    "explosive_candle": "دخول بعد شمعة 8%+",
    "weak_5m_candle": "شمعة 5د سلبية / ذيل علوي",
}
AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


# ==================== 1. المحاسبة المتحفظة الموحدة (مع الوسيط Median) ====================

def _num(v, default=0.0):
    try:
        if v is None or v == "":
            return default
        if isinstance(v, str):
            v = v.replace("%", "").replace("$", "").replace(",", "").strip()
        return float(v)
    except Exception:
        return default


def slippage_pct_for_price(px, cfg=None):
    c = cfg or SLIPPAGE_CFG
    p = float(px or 1.5)
    if 0.0 < p < 1.0:
        return float(c["under_1_usd_pct"])
    if p <= 3.0:
        return float(c["from_1_to_3_usd_pct"])
    return float(c["above_3_usd_pct"])


def slippage_pct(h):
    px = _num(h.get("ref_price")) or _num(h.get("entry")) or _num(h.get("signal_price")) or 1.5
    return slippage_pct_for_price(px)


def effective_pct(h):
    raw = _num(h.get("change_pct"))
    if not h.get("closed"):
        return raw
    return round(raw - slippage_pct(h), 3)


def risk_pct(h):
    """مخاطرة الصفقة عند الدخول: مسافة الوقف الأصلي + الانزلاق، فضربة الوقف العادية = -1R"""
    stop = _num(h.get("init_stop_pct")) or _num(h.get("vcp_stop_pct"))
    if not stop:   # صفقات قبل حفظ الوقف الأصلي
        px = _num(h.get("ref_price")) or _num(h.get("entry")) or 1.5
        trk = h.get("track")
        stop = 8.0 if trk == "pivot" else (4.5 if trk == "gemini" and px >= 1.5 else 6.0)
    return stop + slippage_pct(h)


def r_multiple(h):
    return round(effective_pct(h) / risk_pct(h), 2)


def quiet_key(h):
    q = h.get("quiet_start")
    return None if q is None else ("quiet" if q else "other")


def wave_key(h):
    w = h.get("wave_tag")
    return None if not w else ("strict" if h.get("wave_strict") else ("first" if w == "1" else "second"))


def delay_cost_stats(rows):
    v = sorted(_num(h["delay_cost_pct"]) for h in rows if h.get("delay_cost_pct") is not None)
    n = len(v)
    return {"n": n, "avg_pct": round(sum(v) / n, 2), "median_pct": round((v[(n - 1) // 2] + v[n // 2]) / 2, 2)} if n else {"n": 0}


def classify_outcome(h):
    if not h.get("closed"):
        return "active"
    st = str(h.get("status") or "")
    trk = str(h.get("track") or "")
    eff = effective_pct(h)
    if eff < 0:
        return "stop" if "الوقف" in st else "soft_loss"
    if eff == 0:
        return "neutral"
    if "حقق هدف" in st:
        if trk == "gemini":
            return "t3" if "60%" in st else ("t2" if "30%" in st else "t1")
        if trk == "spark":
            return "t3" if "100%" in st else ("t2" if "50%" in st else "t1")
        return "t3" if "60%" in st else ("t2" if ("35%" in st or "30%" in st) else "t1")
    return "lock"


def sample_note(n):
    if n == 0:
        return "لا صفقات مغلقة"
    if n < EXPLORATORY_SAMPLE:
        return f"عينة صغيرة جداً ({n} < {EXPLORATORY_SAMPLE})"
    if n < MIN_SAMPLE:
        return f"استكشافي ({n} < {MIN_SAMPLE})"
    return f"عينة معتمدة ({n} >= {MIN_SAMPLE})"


def calc_stats(rows):
    """حساب إحصائيات المحاسبة المتحفظة شاملة المتوسط (Mean) والوسيط (Median) وMAE وMax Drawdown."""
    s = dict(total=0, closed=0, active=0, wins=0, losses=0, neutrals=0,
             t1=0, t2=0, t3=0, locks=0, stops=0, soft_losses=0)
    gross_p = gross_l = net = pct_sum = mae_sum = 0.0
    worst_mae = 0.0
    best_mfe = 0.0
    chron = []
    eff_list = []
    r_list = []
    for h in sorted(rows, key=lambda x: _num(x.get("scanned_ts"))):
        s["total"] += 1
        if not h.get("closed"):
            s["active"] += 1
            continue
        s["closed"] += 1
        out = classify_outcome(h)
        eff = effective_pct(h)
        eff_list.append(eff)
        r_list.append(r_multiple(h))
        pnl = eff / 100.0 * TRADE_SIZE_USD
        mae = min(0.0, _num(h.get("min_pct")))
        mae_sum += mae
        worst_mae = min(worst_mae, mae)
        best_mfe = max(best_mfe, _num(h.get("max_pct")))
        net += pnl
        pct_sum += eff
        chron.append(pnl)
        if eff > 0:
            s["wins"] += 1
            gross_p += pnl
            if out in ("t1", "t2", "t3"):
                s[out] += 1
            else:
                s["locks"] += 1
        elif eff < 0:
            s["losses"] += 1
            gross_l += abs(pnl)
            if out == "stop":
                s["stops"] += 1
            else:
                s["soft_losses"] += 1
        else:
            s["neutrals"] += 1

    run = peak = max_dd = 0.0
    for p in chron:
        run += p
        peak = max(peak, run)
        max_dd = max(max_dd, peak - run)

    c = s["closed"]
    s["win_rate"] = round(s["wins"] / c * 100.0, 1) if c else 0.0
    s["expectancy_pct"] = round(pct_sum / c, 2) if c else 0.0
    s["median_pct"] = round(float(statistics.median(eff_list)), 2) if eff_list else 0.0
    s["expectancy_r"] = round(sum(r_list) / c, 2) if c else 0.0
    s["net_r"] = round(sum(r_list), 1)
    s["expectancy_usd"] = round(net / c) if c else 0
    s["net_usd"] = round(net)
    s["avg_win_usd"] = round(gross_p / s["wins"]) if s["wins"] else 0
    s["avg_loss_usd"] = round(gross_l / s["losses"]) if s["losses"] else 0
    if gross_l > 0:
        s["profit_factor"] = round(gross_p / gross_l, 2)
    else:
        s["profit_factor"] = None if gross_p > 0 else 0.0
    s["max_dd_usd"] = round(max_dd)
    s["avg_mae_pct"] = round(mae_sum / c, 1) if c else 0.0
    s["worst_mae_pct"] = round(worst_mae, 1)
    s["best_mfe_pct"] = round(best_mfe, 1)
    s["sample_note"] = sample_note(c)
    return s


def pf_text(pf):
    return "∞" if pf is None else f"{pf:.2f}"


# ==================== 2. قراءة الصفقات، الفلاتر المرفوضة، الأخبار، وسجل السيرفر ====================

def db_connect(read_only=True):
    if read_only:
        uri = "file:" + os.path.abspath(DB_PATH) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15)
    else:
        parent = os.path.dirname(os.path.abspath(DB_PATH))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=15)
        conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    return conn


def load_trades(conn, d_from, d_to):
    has_tbl = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='trades'"
    ).fetchone()
    if not has_tbl:
        return []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()}
    has_grade = "grade" in cols
    has_score = "score" in cols
    has_min = "min_pct" in cols

    sel_grade = "grade" if has_grade else "''"
    sel_score = "score" if has_score else "NULL"
    sel_min = "min_pct" if has_min else "0"
    cur = conn.execute(
        f"SELECT side, symbol, ny_date, track, session, {sel_grade}, {sel_score}, {sel_min}, payload_json "
        "FROM trades WHERE ny_date >= ? AND ny_date <= ? ORDER BY ny_date, symbol",
        (d_from, d_to),
    )
    out = []
    for side, sym, ny_d, trk, sess, grade, score, min_p, raw in cur.fetchall():
        try:
            h = json.loads(raw) if raw else {}
        except Exception:
            h = {}
        if not isinstance(h, dict):
            h = {}
        h.setdefault("symbol", sym)
        h.setdefault("ny_date", ny_d)
        h.setdefault("session", sess)
        if not h.get("grade") and grade:
            h["grade"] = grade
        if h.get("score") in (None, "") and score is not None:
            h["score"] = score
        if h.get("min_pct") in (None, "") and min_p is not None:
            h["min_pct"] = min_p
        h["_book"] = "ai" if side == "AI" else "user"
        if side == "AI":
            h["track"] = "gemini"
        else:
            h.setdefault("track", trk)
        out.append(h)
    return out


def clean_filter(rows):
    keep = []
    for h in rows:
        d = str(h.get("ny_date") or h.get("date") or "")
        if d and d < CLEAN_PERF_START:
            continue
        if ACCEPTED_ACCT_VERS and h.get("engine_version") not in ACCEPTED_ACCT_VERS:
            continue
        keep.append(h)
    return keep


def load_fair_filter_audit(mon, fri):
    """
    تدقيق عادل لفلاتر الرفض من logs/outcomes_YYYY-MM-DD.json:
    1) يخصم نفس شريحة السبريد والانزلاق الواقعي من عوائد الأسهم المرفوضة كما يُخصم من المقبولة.
    2) يفصل الأسهم غير القابلة للتعبئة أصلاً (سيولة دولارية < $55K أو فشل نبض السيولة تحت $1) حتى لا تظهر كفرص ضائعة مضللة.
    """
    if not os.path.isdir(LOGS_DIR):
        return {"available": False, "total_rejected": 0, "illiquid_untradeable": 0, "by_reason": []}

    all_rej = []
    illiquid_cnt = 0
    for i in range((fri - mon).days + 1):
        d_str = (mon + timedelta(days=i)).isoformat()
        if d_str < CLEAN_PERF_START:
            continue
        fpath = os.path.join(LOGS_DIR, f"outcomes_{d_str}.json")
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        if not isinstance(st, dict):
            continue
        for rec in st.values():
            if not isinstance(rec, dict):
                continue
            if rec.get("user_selected") or rec.get("gemini_selected"):
                continue
            rc = str(rec.get("reject_reason") or "not_selected")
            if rc in ("not_selected", "outside_top42_rank", "QUALIFIED"):
                continue
            px0 = _num(rec.get("t0_price"), 0.0)
            dvol0 = _num(rec.get("t0_dollar_vol"), 0.0)
            if px0 <= 0:
                continue
            # عزل الأسهم الميتة أو ضعيفة السيولة تحت $1 التي لا تقبل تنفيذاً حقيقياً في الوسيط
            if dvol0 < 55_000 or (px0 < 1.0 and rc in ("crowd_tape_gate", "low_dollar_vol", "no_extended_session_print")):
                illiquid_cnt += 1
                continue
            r30_raw = rec.get("ret_30m")
            r60_raw = rec.get("ret_60m")
            slip = slippage_pct_for_price(px0)
            r30_net = round(float(r30_raw) - slip, 2) if r30_raw is not None else None
            r60_net = round(float(r60_raw) - slip, 2) if r60_raw is not None else None
            all_rej.append({
                "symbol": rec.get("symbol"),
                "reason_code": rc,
                "t0_price": px0,
                "ret_30m_net": r30_net,
                "ret_60m_net": r60_net,
            })

    by_rc = {}
    for item in all_rej:
        by_rc.setdefault(item["reason_code"], []).append(item)

    rows_out = []
    for rc, lst in sorted(by_rc.items(), key=lambda kv: len(kv[1]), reverse=True)[:10]:
        v30 = [x["ret_30m_net"] for x in lst if x["ret_30m_net"] is not None]
        v60 = [x["ret_60m_net"] for x in lst if x["ret_60m_net"] is not None]
        pool = v30 if v30 else v60
        saved = sum(1 for v in pool if v <= 0.0)
        rows_out.append({
            "reason_code": rc,
            "reason_ar": REASON_AR.get(rc, rc),
            "count": len(lst),
            "n_30m": len(v30),
            "avg_30m_net": round(sum(v30) / len(v30), 2) if v30 else None,
            "med_30m_net": round(float(statistics.median(v30)), 2) if v30 else None,
            "n_60m": len(v60),
            "avg_60m_net": round(sum(v60) / len(v60), 2) if v60 else None,
            "saved_pct": round((saved / len(pool)) * 100.0, 1) if pool else None,
            "sample_ready": len(v30) >= MIN_SAMPLE,
        })

    return {
        "available": bool(rows_out or illiquid_cnt),
        "total_rejected": len(all_rej),
        "illiquid_untradeable": illiquid_cnt,
        "by_reason": rows_out,
    }


def extract_week_catalysts(rows):
    """استخراج الأخبار الفعلية الموثقة مع صفقات الأسبوع (صفر هلوسة خبريّة)."""
    seen = set()
    items = []
    for h in rows:
        sym = str(h.get("symbol") or "").upper()
        eff = effective_pct(h)
        for n in (h.get("news") or [])[:2]:
            if not isinstance(n, dict):
                continue
            title = str(n.get("title") or n.get("title_en") or "").strip()
            if not title or (sym, title) in seen:
                continue
            seen.add((sym, title))
            items.append({
                "symbol": sym,
                "track": h.get("track"),
                "trade_eff_pct": eff,
                "sentiment": n.get("sentiment") or "neutral",
                "title": title[:220],
                "publisher": str(n.get("publisher") or "")[:60],
            })
    return items[:25]


def collect_redacted_ops_digest():
    """جمع ملخص مطهّر (Redacted) لأخطاء السيرفر من radar_daemon.log وفروقات git diff لآخر 7 أيام إن وجدت."""
    log_warnings = []
    log_file = os.path.join(LOGS_DIR, "radar_daemon.log")
    if os.path.isfile(log_file):
        try:
            with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
                tail_lines = f.readlines()[-400:]
            for ln in tail_lines:
                if any(tok in ln for tok in ("ERROR", "WATCHDOG", "FULL SCAN ERROR", "HOT PULSE ERROR", "CRITICAL")):
                    log_warnings.append(redact_secrets(ln.strip())[:220])
        except Exception:
            pass

    git_stat = ""
    git_dir = os.path.join(BASE_DIR, ".git")
    if os.path.isdir(git_dir):
        try:
            r = subprocess.run(
                ["git", "-C", BASE_DIR, "log", "--since=7.days", "--oneline", "--stat", "-n", "10"],
                capture_output=True, text=True, timeout=5
            )
            if r.returncode == 0 and r.stdout.strip():
                git_stat = redact_secrets(r.stdout.strip())[:1800]
        except Exception:
            pass

    return {
        "recent_errors_count": len(log_warnings),
        "recent_errors_sample": log_warnings[-12:],
        "git_recent_stat": git_stat,
    }


def session_key(h):
    s = str(h.get("session") or "").lower()
    if s.startswith("pre") or "بري" in s:
        return "pre"
    if s.startswith("after") or s.startswith("post") or "أفتر" in s:
        return "after"
    if s:
        return "regular"
    return "unknown"


def wyckoff_key(h):
    cands = [WYCKOFF_FIELD] if WYCKOFF_FIELD else []
    cands += ["wyckoff_phase", "wyckoff_gate", "wyckoff_state", "wyckoff", "wyckoff_color"]
    raw = ""
    for k in cands:
        if k and h.get(k) not in (None, ""):
            raw = str(h.get(k))
            break
    if not raw:
        return None
    r = raw.lower()
    if "🟢" in raw or "أخضر" in raw or "green" in r or "spring" in r:
        return "green"
    if "🟡" in raw or "تجهيز" in raw or "yellow" in r or "prep" in r or "setup" in r:
        return "prep"
    if "🔴" in raw or "أحمر" in raw or "red" in r:
        return "red"
    return "other"


# ==================== 3. المرحلة 1: المحضر الرقمي الحتمي ====================

def week_window(week_end=None, today=None, current_week=False):
    if week_end:
        fri = datetime.strptime(week_end, "%Y-%m-%d").date()
    else:
        today = today or datetime.now(KSA_TZ).date()
        if current_week:
            mon = today - timedelta(days=today.weekday())
            fri = mon + timedelta(days=4)
            iso = mon.isocalendar()
            return mon, fri, f"{iso[0]}-W{iso[1]:02d}"
        back = (today.weekday() - 4) % 7
        if back == 0:
            back = 7
        fri = today - timedelta(days=back)
    mon = fri - timedelta(days=fri.weekday())
    fri = mon + timedelta(days=4)
    iso = mon.isocalendar()
    return mon, fri, f"{iso[0]}-W{iso[1]:02d}"


def trade_brief(h):
    eff = effective_pct(h)
    return {
        "symbol": h.get("symbol"),
        "ny_date": h.get("ny_date"),
        "book": h.get("_book"),
        "track": h.get("track"),
        "session": session_key(h),
        "grade": h.get("grade") or "",
        "score": h.get("score"),
        "entry": _num(h.get("ref_price")) or _num(h.get("entry")) or _num(h.get("signal_price")),
        "exit": _num(h.get("current_price")),
        "eff_pct": eff,
        "r": r_multiple(h) if h.get("closed") else None,
        "quiet_start": h.get("quiet_start"),
        "wave": wave_key(h),
        "delay_cost_pct": h.get("delay_cost_pct"),
        "pnl_usd": round(eff / 100.0 * TRADE_SIZE_USD) if h.get("closed") else None,
        "max_pct": round(_num(h.get("max_pct")), 1),
        "min_pct": round(min(0.0, _num(h.get("min_pct"))), 1),
        "outcome": classify_outcome(h),
        "status": h.get("status") or "",
        "closed": bool(h.get("closed")),
    }


def group_stats(rows, keyfn, labels=None):
    groups = {}
    for h in rows:
        k = keyfn(h)
        if k is None:
            continue
        groups.setdefault(k, []).append(h)
    res = []
    for k, lst in groups.items():
        st = calc_stats(lst)
        st["key"] = k
        st["label"] = (labels or {}).get(k, k)
        res.append(st)
    res.sort(key=lambda x: (-x["closed"], str(x["key"])))
    return res


def grade_key(h):
    g = str(h.get("grade") or "").strip().upper()
    return g or "—"


def score_bucket(h):
    sc = _num(h.get("score"), None)
    if sc is None:
        return None
    if sc >= 85:
        return "85+ (A+)"
    if sc >= 80:
        return "80-84.9"
    if sc >= 75:
        return "75-79.9"
    return "<75"


def daily_series(rows, mon):
    out = []
    for i in range(5):
        d = (mon + timedelta(days=i)).isoformat()
        lst = [h for h in rows if (h.get("ny_date") or h.get("date")) == d]
        st = calc_stats(lst)
        out.append({"date": d, "day": AR_DAYS[i], "signals": st["total"], "closed": st["closed"],
                    "wins": st["wins"], "losses": st["losses"], "net_usd": st["net_usd"]})
    return out


def scan_health(conn, mon, fri):
    try:
        has_tbl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='scan_metrics'"
        ).fetchone()
        if not has_tbl:
            return {"available": False, "note": "جدول scan_metrics لم يُنشأ بعد."}
        d_from = datetime.combine(mon, datetime.min.time(), KSA_TZ).isoformat()
        d_to = datetime.combine(fri + timedelta(days=1), datetime.max.time(), KSA_TZ).isoformat()
        rows = conn.execute(
            "SELECT cycle_type, COUNT(*), AVG(duration_sec), MAX(duration_sec) FROM scan_metrics "
            "WHERE ts >= ? AND ts <= ? GROUP BY cycle_type", (d_from, d_to)
        ).fetchall()
        oldest = conn.execute("SELECT MIN(ts) FROM scan_metrics").fetchone()[0]
    except Exception as e:
        return {"available": False, "note": f"scan_metrics غير متاح: {redact_secrets(e)}"}
    cycles = [{"cycle_type": r[0], "count": r[1], "avg_sec": round(r[2] or 0, 2), "max_sec": round(r[3] or 0, 2)} for r in rows]
    note = ""
    if oldest and oldest > d_from:
        note = "الجدول يحتفظ بآخر 2000 دورة فقط، فبداية الأسبوع قد تكون ناقصة."
    return {"available": True, "cycles": cycles, "note": note}


def build_findings(cur, prev, trailing_4w, by_track, by_session, by_grade, by_wyckoff, duel, filter_audit):
    """بنود المجلس الآلية المحكومة بحد العينة (>= 20 للتوصيات) مع الوسيط ومقارنة الـ 4 أسابيع."""
    items = []

    def add(fid, level, title, detail, evidence=None, actionable=False):
        items.append({
            "id": fid,
            "level": level,
            "title": title,
            "detail": detail,
            "actionable": actionable,
            "evidence": evidence or {},
        })

    if cur["closed"] == 0:
        add("no_closed_trades", "info", "لا صفقات مغلقة في نافذة هذا المحضر",
            f"السجل المحاسبي النظيف v5.2 مضبوط للانطلاق من {CLEAN_PERF_START}. بعد إغلاق جلسات الأسبوع تظهر هنا الإحصائيات والمقارنات الكاملة.")
        return items

    if cur["closed"] < MIN_SAMPLE:
        add("sample_gate_notice", "info", f"تنبيه حجم العينة ({cur['closed']} < {MIN_SAMPLE} صفقة)",
            f"إجمالي المغلق هذا الأسبوع {cur['closed']} صفقة (المتوسط {cur['expectancy_pct']}% • الوسيط {cur['median_pct']}%). "
            f"جميع الملاحظات أدناه استكشافية للمتابعة ولا تبرر تغيير شروط الاستراتيجية قبل اكتمال {MIN_SAMPLE} حالة.")

    for t in by_track:
        if t["closed"] >= MIN_SAMPLE and t["profit_factor"] is not None and t["profit_factor"] < 1.0:
            add(f"track_neg_{t['key']}", "warn", f"توصية مراجعة مسار {t['label']} (عينة مكتملة: {t['closed']})",
                f"معامل الربح {pf_text(t['profit_factor'])}، المتوسط {t['expectancy_pct']}%، الوسيط {t['median_pct']}%، صافي ${t['net_usd']}. "
                "يوصى بمراجعة عتبة الدخول أو تشديد فلتر السيولة لهذا المسار.",
                {"track": t["key"], "pf": t["profit_factor"], "n": t["closed"]}, actionable=True)
        elif t["closed"] >= MIN_SAMPLE and (t["profit_factor"] is None or t["profit_factor"] >= 1.5):
            add(f"track_good_{t['key']}", "good", f"مسار {t['label']} يحقق أفضلية مثبتة ({t['closed']} صفقة)",
                f"معامل الربح {pf_text(t['profit_factor'])}، نسبة النجاح {t['win_rate']}%، الوسيط {t['median_pct']}%.",
                {"track": t["key"]})
        elif t["closed"] >= EXPLORATORY_SAMPLE and t["expectancy_pct"] < 0:
            add(f"track_exp_{t['key']}", "info", f"مراقبة استكشافية لمسار {t['label']} ({t['closed']} صفقات)",
                f"المتوسط {t['expectancy_pct']}% والوسيط {t['median_pct']}%، لكن العينة أقل من {MIN_SAMPLE} فلا يُوصى بتعديل القاعدة بعد.")

        if t["closed"] >= MIN_SAMPLE and t["stops"] / max(1, t["closed"]) >= 0.45:
            add(f"stops_high_{t['key']}", "warn", f"ارتفاع ضرب الوقف في {t['label']} ({round(t['stops']/t['closed']*100)}%)",
                f"{t['stops']} وقف من أصل {t['closed']} صفقة (متوسط MAE {t['avg_mae_pct']}%). راجع مسافة الدخول من VWAP قبل التفكير بتوسيع الوقف.",
                {"track": t["key"]}, actionable=True)

    for s in by_session:
        if s["closed"] >= MIN_SAMPLE and s["expectancy_pct"] < 0 and s["median_pct"] < 0:
            add(f"sess_neg_{s['key']}", "warn", f"توصية تشديد جلسة {s['label']} ({s['closed']} صفقة)",
                f"المتوسط {s['expectancy_pct']}% والوسيط {s['median_pct']}% بصافي ${s['net_usd']}.",
                {"session": s["key"]}, actionable=True)

    for fa in (filter_audit.get("by_reason") or []):
        if fa.get("sample_ready") and fa.get("med_30m_net") is not None and fa["med_30m_net"] >= 2.0:
            add(f"filter_tight_{fa['reason_code']}", "warn",
                f"تدقيق الفلاتر: {fa['reason_ar']} قد يكون متشدداً ({fa['n_30m']} حالة قابلة للتداول)",
                f"بعد خصم السبريد الواقعي واستبعاد الأسهم غير السائلة، حققت الأسهم المرفوضة بهذا الفلتر وسيط +{fa['med_30m_net']}% ومتوسط +{fa['avg_30m_net']}% بعد 30 دقيقة.",
                fa, actionable=True)
        elif fa.get("n_30m", 0) >= EXPLORATORY_SAMPLE and (fa.get("saved_pct") or 0) >= 65.0:
            add(f"filter_shield_{fa['reason_code']}", "good",
                f"درع فعّال: فلتر «{fa['reason_ar']}» حمى المحفظة في {fa['saved_pct']}% من الحالات",
                f"فُحص على {fa['n_30m']} سهم قابل للتداول بعد خصم السبريد (وسيط +30د: {fa['med_30m_net']}%).")

    if duel["user"]["closed"] and duel["ai"]["closed"]:
        u, a = duel["user"], duel["ai"]
        lead = "مساراتك" if u["net_usd"] >= a["net_usd"] else "قناص جيميناي"
        add("duel_weekly", "info", f"التحدي الأسبوعي: {lead} متقدم",
            f"مساراتك ${u['net_usd']} ({u['closed']} مغلقة • وسيط {u['median_pct']}%) مقابل جيميناي ${a['net_usd']} ({a['closed']} مغلقة • وسيط {a['median_pct']}%).")

    if trailing_4w and trailing_4w.get("closed", 0) >= EXPLORATORY_SAMPLE:
        d_exp = round(cur["expectancy_pct"] - trailing_4w["expectancy_pct"], 2)
        d_med = round(cur["median_pct"] - trailing_4w["median_pct"], 2)
        add("baseline_4w", "info", "مقارنة بخط الأساس لآخر 4 أسابيع",
            f"متوسط الصفقة هذا الأسبوع {cur['expectancy_pct']}% ({d_exp:+.2f}% عن متوسط 4 أسابيع) • الوسيط {cur['median_pct']}% ({d_med:+.2f}% عن وسيط 4 أسابيع).")
    elif prev and prev.get("closed"):
        d_net = cur["net_usd"] - prev["net_usd"]
        d_wr = round(cur["win_rate"] - prev["win_rate"], 1)
        add("prev_week_cmp", "info", "مقارنة بالأسبوع الماضي",
            f"فرق الصافي {'+' if d_net >= 0 else '-'}${abs(d_net)} • فرق نسبة النجاح {d_wr:+.1f} نقطة.")

    return items


def run_phase1(conn, mon, fri, week_id):
    d_from, d_to = mon.isoformat(), fri.isoformat()
    rows = clean_filter(load_trades(conn, d_from, d_to))

    p_mon, p_fri = mon - timedelta(days=7), fri - timedelta(days=7)
    prev_rows = clean_filter(load_trades(conn, p_mon.isoformat(), p_fri.isoformat()))

    w4_start = (mon - timedelta(days=28)).isoformat()
    w4_end = (mon - timedelta(days=1)).isoformat()
    trailing_4w_rows = clean_filter(load_trades(conn, w4_start, w4_end))
    trailing_4w = calc_stats(trailing_4w_rows) if trailing_4w_rows else None

    user_rows = [h for h in rows if h["_book"] == "user"]
    ai_rows = [h for h in rows if h["_book"] == "ai"]

    overall = calc_stats(rows)
    prev_overall = calc_stats(prev_rows) if prev_rows else None
    duel = {"user": calc_stats(user_rows), "ai": calc_stats(ai_rows)}
    by_track = group_stats(rows, lambda h: h.get("track") or "—", TRACK_LABELS)
    by_session = group_stats(rows, session_key, dict(SESSION_LABELS, unknown="غير محدد"))
    by_grade = group_stats(rows, grade_key)
    by_score = group_stats(rows, score_bucket)
    by_wyckoff = group_stats(rows, wyckoff_key, {"green": "🟢 أخضر", "prep": "🟡 تجهيز", "red": "🔴 أحمر", "other": "أخرى"})

    by_quiet = group_stats(rows, quiet_key, {"quiet": "🌅 بداية هادئة", "other": "بدون الوسم"})
    by_wave = group_stats(rows, wave_key, {"first": "1️⃣ موجة أولى", "second": "2️⃣ موجة ثانية", "strict": "🎯 موجة ثانية مشددة"})

    closed = [h for h in rows if h.get("closed")]
    closed_sorted = sorted(closed, key=effective_pct, reverse=True)
    best = [trade_brief(h) for h in closed_sorted[:5]]
    worst = [trade_brief(h) for h in closed_sorted[::-1][:5] if effective_pct(h) < 0]
    open_carry = [trade_brief(h) for h in rows if not h.get("closed")]

    filter_audit = load_fair_filter_audit(mon, fri)
    catalysts = extract_week_catalysts(rows)
    ops_digest = collect_redacted_ops_digest()
    findings = build_findings(overall, prev_overall, trailing_4w, by_track, by_session, by_grade, by_wyckoff, duel, filter_audit)

    return {
        "status": "ok",
        "overall": overall,
        "prev_overall": prev_overall,
        "trailing_4w": trailing_4w,
        "duel": duel,
        "by_track": by_track,
        "by_session": by_session,
        "by_grade": by_grade,
        "by_score": by_score,
        "by_wyckoff": by_wyckoff,
        "by_quiet": by_quiet,
        "by_wave": by_wave,
        "delay_cost": delay_cost_stats(rows),
        "wyckoff_tracked": bool(by_wyckoff),
        "daily": daily_series(rows, mon),
        "best": best,
        "worst": worst,
        "open_carry": open_carry,
        "filter_audit": filter_audit,
        "catalysts": catalysts,
        "ops_digest": ops_digest,
        "trades": [trade_brief(h) for h in sorted(rows, key=lambda x: (x.get("ny_date") or "", x.get("symbol") or ""))],
        "findings": findings,
        "engine_health": scan_health(conn, mon, fri),
    }


# ==================== 4. المرحلتان 2 و3: مجلس النماذج (OpenRouter + Direct APIs) ====================

COUNCIL_CLAUDE_MODEL = os.getenv("COUNCIL_CLAUDE_MODEL", "claude-opus-5-5").strip()
COUNCIL_CLAUDE_EFFORT = os.getenv("COUNCIL_CLAUDE_EFFORT", "high").strip()
COUNCIL_GEMINI_MODEL = os.getenv("COUNCIL_GEMINI_MODEL", "gemini-2.5-pro").strip()
COUNCIL_QWEN_MODEL = os.getenv("COUNCIL_QWEN_MODEL", "qwen-plus").strip()
COUNCIL_QWEN_BASE_URL = os.getenv("COUNCIL_QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1").strip().rstrip("/")

OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").strip().rstrip("/")
OPENROUTER_CLAUDE_MODEL = os.getenv("OPENROUTER_CLAUDE_MODEL", "anthropic/claude-sonnet-4.5").strip()
OPENROUTER_GEMINI_MODEL = os.getenv("OPENROUTER_GEMINI_MODEL", "google/gemini-helium").strip()
OPENROUTER_QWEN_MODEL = os.getenv("OPENROUTER_QWEN_MODEL", "qwen/qwen3-235b-a22b").strip()

COUNCIL_CHAIR = os.getenv("COUNCIL_CHAIR", "claude").strip().lower()
COUNCIL_AI_TIMEOUT = float(os.getenv("COUNCIL_AI_TIMEOUT_SEC", "180"))
COUNCIL_AI_MAX_TRADES = int(os.getenv("COUNCIL_AI_MAX_TRADES", "120"))

MEMBER_LABELS = {"claude": "Claude", "gemini": "Gemini", "qwen": "Qwen"}
_OPENROUTER_CATALOG_CACHE = None

RADAR_STRATEGY_CONSTITUTION = (
    "دستور رادار الارتكاز والزخم (v5.2) المطبق حالياً في الكود (لا تقترح شيئاً مطبقاً مسبقاً هنا):\n"
    "1) مسار الزخم الرشيق (momentum): السعر $0.35-$5.50، الأسهم الحرة <=12M، صعود +3%..+36%، فوق الافتتاح وقرب VWAP/EMA9 الصاعدين (<=+8.5%)، "
    "وقف -6%، أهداف +20%/+35%/+60% (تأمين الدخول عند +7% وحجز +6.5% عند +12%).\n"
    "2) مسار الانفجار والشرارة والطرح (spark): السعر $0.20-$5.50 (الطروحات حتى $18)، الأسهم الحرة <=10M، اختراق قاعدة هادئة بفوليوم 5د >=3.2x أو تدوير أسهم حرة انفجاري، "
    "وقف -6%، أهداف +20%/+50%/+100%.\n"
    "3) مسار ارتكاز VCP (pivot): وايكوف الكلاسيكي مجمّد. البديل في السوق الرسمي فقط: قاعدة 50 دقيقة (<=7%، ونصفها الثاني أضيق) بجفاف فوليوم (<=65%) فوق VWAP وEMA20 ثم كسر قمة اليوم بفوليوم >=2x، "
    "لأسهم اجتازت شروط الزخم أو الشرارة، وقف هيكلي -3% إلى -8%، أهداف +20%/+35%/+60%، ويُغلق بنهاية الجلسة بلا تبييت.\n"
    "4) قناص جيميناي الثلاثي (gemini): يلتقط ولادة الموجة 1 أو كمين تهدئة الموجة 2 أو علم تدوير الأسهم الحرة، وقف -6% تحت $1.50 و-4.5% فوقه، أهداف +15%/+30%/+60%.\n"
    "5) الحوكمة والمحاسبة: حظر أول 10 دقائق من الافتتاح الرسمي، حظر إفصاحات التخفيف في SEC EDGAR لآخر 5 أيام (424B5/S-1/S-3/F-1/EFFECT)، "
    "إغلاق صفقات البري والرسمي عند جرس 4:00م NY، احتساب انزلاق الفجوات min(open,stop) وخصم السبريد ذهاباً وإياباً."
)

COUNCIL_SYSTEM_PROMPT = (
    "أنت عضو في «مجلس السبت» لرادار الأسهم الأمريكية الصغيرة (رادار الارتكاز والزخم v5.2).\n"
    + RADAR_STRATEGY_CONSTITUTION + "\n\n"
    "قواعد المراجعة الصارمة:\n"
    "- كل ملاحظة أو مقترح لازم يستند لرقم صريح من المحضر المرفق (المتوسط، الوسيط، معامل الربح، MAE، تدقيق الفلاتر بعد السبريد، أو أخبار الصفقات وسجل السيرفر). لا تخترع أرقاماً أو أسهماً أو أخباراً غير موجودة في البيانات.\n"
    f"- احترم حجم العينة: أقل من {MIN_SAMPLE} حالة مغلقة = ملاحظة استكشافية للمتابعة فقط ولا تبرر تغيير قاعدة في الكود.\n"
    "- المقترحات تُعرض على ناصر للاعتماد أو الرفض يدوياً؛ لا توصيات شراء أو بيع لأسهم محددة.\n"
    "- تحدث بلهجة سعودية مهنية مختصرة وواضحة، واكتب «الأسهم الحرة» بدل الفلوت.\n"
    "- أعد JSON صالحاً فقط مطابقاً للشكل المطلوب بدون أي نص خارجه."
)

MEMBER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "notes", "suggestions", "questions"],
    "properties": {
        "summary": {"type": "string"},
        "notes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["level", "title", "detail"],
            "properties": {"level": {"type": "string", "enum": ["warn", "good", "info"]},
                           "title": {"type": "string"}, "detail": {"type": "string"}}}},
        "suggestions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["title", "detail", "evidence"],
            "properties": {"title": {"type": "string"}, "detail": {"type": "string"}, "evidence": {"type": "string"}}}},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
}

CHAIR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "agreed", "disagreed", "decisions"],
    "properties": {
        "summary": {"type": "string"},
        "agreed": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", "detail", "members"],
            "properties": {"title": {"type": "string"}, "detail": {"type": "string"},
                           "members": {"type": "array", "items": {"type": "string"}}}}},
        "disagreed": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["topic", "positions", "chair_view"],
            "properties": {"topic": {"type": "string"}, "chair_view": {"type": "string"},
                           "positions": {"type": "array", "items": {
                               "type": "object", "additionalProperties": False, "required": ["member", "view"],
                               "properties": {"member": {"type": "string"}, "view": {"type": "string"}}}}}}},
        "decisions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", "detail", "support", "priority"],
            "properties": {"title": {"type": "string"}, "detail": {"type": "string"},
                           "support": {"type": "array", "items": {"type": "string"}},
                           "priority": {"type": "string", "enum": ["high", "medium", "low"]}}}},
    },
}

DEBATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["responses", "revised_view", "changed_mind"],
    "properties": {
        "responses": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["to", "point", "stance", "reason"],
            "properties": {"to": {"type": "string"}, "point": {"type": "string"},
                           "stance": {"type": "string", "enum": ["agree", "disagree", "refine"]},
                           "reason": {"type": "string"}}}},
        "revised_view": {"type": "string"},
        "changed_mind": {"type": "array", "items": {"type": "string"}},
    },
}

VOTE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["votes"],
    "properties": {"votes": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["decision", "vote", "reason"],
        "properties": {"decision": {"type": "integer"},
                       "vote": {"type": "string", "enum": ["agree", "object", "abstain"]},
                       "reason": {"type": "string"}}}}},
}

_SHAPE_HINT_MEMBER = (
    '{"summary": "ملخص بسطرين", "notes": [{"level": "warn|good|info", "title": "...", "detail": "..."}], '
    '"suggestions": [{"title": "...", "detail": "...", "evidence": "الرقم وحجم العينة"}], "questions": ["سؤال لناصر"]}'
)
_SHAPE_HINT_CHAIR = (
    '{"summary": "...", "agreed": [{"title": "...", "detail": "...", "members": ["Claude","Gemini"]}], '
    '"disagreed": [{"topic": "...", "positions": [{"member": "Qwen", "view": "..."}], "chair_view": "..."}], '
    '"decisions": [{"title": "...", "detail": "...", "support": ["Claude"], "priority": "high|medium|low"}]}'
)
_SHAPE_HINT_DEBATE = (
    '{"responses": [{"to": "Gemini", "point": "النقطة", "stance": "agree|disagree|refine", '
    '"reason": "السبب بالأرقام"}], "revised_view": "رأيك بعد النقاش", "changed_mind": []}'
)
_SHAPE_HINT_VOTE = '{"votes": [{"decision": 0, "vote": "agree|object|abstain", "reason": "..."}]}'
COUNCIL_DEBATE_ROUNDS = max(1, min(3, int(os.getenv("COUNCIL_DEBATE_ROUNDS", "1"))))


def member_keys():
    """العضو حاضر إذا توفر مفتاحه المباشر أو توفر مفتاح OPENROUTER_API_KEY الموحد."""
    has_or = bool(OPENROUTER_API_KEY)
    return {
        "claude": bool(ANTHROPIC_API_KEY or has_or),
        "gemini": bool(GEMINI_API_KEY or has_or),
        "qwen": bool(QWEN_API_KEY or has_or),
    }


def _phase_enabled(env_name, auto_condition):
    raw = str(os.getenv(env_name, "auto")).strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False, "مطفأة يدوياً من .env"
    if raw in ("1", "true", "yes", "on"):
        return True, ""
    return bool(auto_condition), ("" if auto_condition else "تلقائي: بانتظار إضافة مفتاح API في .env")


def compact_report_for_ai(phase1, week):
    keep = {k: phase1.get(k) for k in (
        "overall", "prev_overall", "trailing_4w", "duel", "by_track", "by_session",
        "by_grade", "by_score", "by_wyckoff", "by_quiet", "by_wave", "delay_cost", "daily", "best", "worst", "open_carry",
        "filter_audit", "catalysts", "ops_digest", "findings", "engine_health"
    )}
    keep["trades"] = (phase1.get("trades") or [])[:COUNCIL_AI_MAX_TRADES]
    keep["week"] = week
    keep["accounting"] = {
        "trade_size_usd": TRADE_SIZE_USD,
        "slippage_tiers_pct": SLIPPAGE_CFG,
        "win_rate": "الرابحة ÷ كل المغلقة",
        "r_multiple": "النتيجة الصافية ÷ (الوقف الأصلي + الانزلاق)؛ ضربة الوقف العادية = -1R",
        "quiet_start": "وسم: فجوة افتتاح < 4% وكسر قمة اليوم قبل 2:00 ظهراً NY، يرفع الترتيب 4 نقاط ولا يمنع سهماً",
        "wave": "وسم صفقات الزخم فقط: أولى، ثانية (بعد موجة 8% وتراجع 25-60%)، مشددة (ثانية هادئة بسعر $3+). لا يمنع سهماً",
        "delay_cost": "السعر بعد نحو دقيقة من التنبيه مقابل الدخول المسجل. لا يشمل السبريد",
        "min_sample_for_rule_change": MIN_SAMPLE,
        "wyckoff_gate": WYCKOFF_GATE_SAMPLE,
    }
    return redact_secrets(json.dumps(keep, ensure_ascii=False))


def _extract_json(text):
    # V61_STRIP_THINK
    text = re.sub(r"<think>[\s\S]*?</think>", "", str(text or "")).strip()
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    a, b = t.find("{"), t.rfind("}")
    if a != -1 and b > a:
        return json.loads(t[a:b + 1])
    raise ValueError("الرد ما فيه JSON صالح")


def _get_openrouter_catalog():
    global _OPENROUTER_CATALOG_CACHE
    if _OPENROUTER_CATALOG_CACHE is not None:
        return _OPENROUTER_CATALOG_CACHE
    _OPENROUTER_CATALOG_CACHE = set()
    if not requests:
        return _OPENROUTER_CATALOG_CACHE
    try:
        r = requests.get(f"{OPENROUTER_BASE_URL}/models", timeout=6)
        if r.status_code == 200:
            for item in (r.json() or {}).get("data") or []:
                mid = str((item or {}).get("id") or "").strip()
                if mid:
                    _OPENROUTER_CATALOG_CACHE.add(mid)
    except Exception:
        pass
    return _OPENROUTER_CATALOG_CACHE


def _pick_openrouter_candidates(member_name):
    configured = {
        "claude": [OPENROUTER_CLAUDE_MODEL, "anthropic/claude-opus-4.1", "anthropic/claude-sonnet-4.5", "anthropic/claude-3.7-sonnet"],
        "gemini": [OPENROUTER_GEMINI_MODEL, "google/gemini-4-neon", "google/gemini-4-hydrogen"],
        "qwen": [OPENROUTER_QWEN_MODEL, "qwen/qwen3-235b-a22b", "qwen/qwen-plus"],
    }[member_name]
    cat = _get_openrouter_catalog()
    if not cat:
        return list(dict.fromkeys(configured))

    valid = [m for m in configured if m in cat]
    prefix_map = {"claude": "anthropic/claude-", "gemini": "google/gemini-", "qwen": "qwen/qwen"}
    pref = prefix_map[member_name]
    if len(valid) < 3:
        auto_matches = sorted(
            [m for m in cat if m.startswith(pref) and ":free" not in m and "embed" not in m and "vl" not in m],
            reverse=True
        )
        for m in auto_matches[:3]:
            if m not in valid:
                valid.append(m)
    return valid[:3] if valid else list(dict.fromkeys(configured))[:3]


def _ask_openrouter(member_name, system, user, schema_hint):
    if not requests:
        raise RuntimeError("مكتبة requests غير مثبتة")
    cands = _pick_openrouter_candidates(member_name)
    url = f"{OPENROUTER_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/ndahash-rgb/stock-radar",
        "X-Title": "Stock Radar Saturday Council",
    }
    prompt_user = user + "\n\nأعد النتيجة بصيغة JSON فقط مطابقة تماماً لهذا الشكل:\n" + schema_hint
    body = {
        "model": cands[0],
        "models": list(dict.fromkeys(cands))[:3],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt_user},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 8192,
    }
    r = requests.post(url, headers=headers, json=body, timeout=COUNCIL_AI_TIMEOUT)
    if r.status_code != 200:
        # محاولة ثانية بدون response_format في حال كان المزود الفرعي لا يدعم json_object
        body.pop("response_format", None)
        r = requests.post(url, headers=headers, json=body, timeout=COUNCIL_AI_TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter ({member_name}) HTTP {r.status_code}: {redact_secrets(r.text)[:200]}")
    data = r.json()
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return _extract_json(text), data.get("model") or cands[0]


def _ask_claude_direct(system, user, schema, schema_hint):
    # 1) المحاولة عبر SDK الرسمي إن وجد
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, timeout=COUNCIL_AI_TIMEOUT)
        with client.beta.messages.stream(
            model=COUNCIL_CLAUDE_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": COUNCIL_CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": user}],
        ) as stream:
            msg = stream.get_final_message()
        if msg.stop_reason not in ("refusal", "max_tokens"):
            text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
            return _extract_json(text), getattr(msg, "model", COUNCIL_CLAUDE_MODEL)
    except Exception:
        pass

    # 2) مساندة HTTP REST القياسية المباشرة (تعمل مع أي إصدار بايثون بدون اعتماد على نسخ SDK التجريبية)
    if not requests:
        raise RuntimeError("مكتبة requests غير مثبتة")
    headers = {
        "x-api-key": ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    models_to_try = [COUNCIL_CLAUDE_MODEL]
    try:
        mr = requests.get("https://api.anthropic.com/v1/models", headers=headers, timeout=6)
        if mr.status_code == 200:
            avail = [str(x.get("id") or "") for x in (mr.json() or {}).get("data") or [] if x.get("id")]
            for m_id in avail:
                if ("opus" in m_id or "sonnet" in m_id) and m_id not in models_to_try:
                    models_to_try.append(m_id)
    except Exception:
        pass
    for fb_m in ("claude-sonnet-4-5", "claude-3-7-sonnet-latest"):
        if fb_m not in models_to_try:
            models_to_try.append(fb_m)

    last_err = ""
    for m_try in models_to_try[:4]:
        body = {
            "model": m_try,
            "max_tokens": 8192,
            "system": system,
            "messages": [{"role": "user", "content": user + "\n\nالشكل المطلوب (JSON فقط):\n" + schema_hint}],
        }
        r = requests.post("https://api.anthropic.com/v1/messages", headers=headers, json=body, timeout=COUNCIL_AI_TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            txt = "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text")
            return _extract_json(txt), data.get("model") or m_try
        last_err = f"HTTP {r.status_code}: {redact_secrets(r.text)[:180]}"
        if r.status_code not in (400, 404):
            break
    raise RuntimeError(f"Claude API failed ({last_err})")


def _ask_gemini_direct(system, user, schema_hint):
    if not requests:
        raise RuntimeError("مكتبة requests غير مثبتة")
    models_to_try = [COUNCIL_GEMINI_MODEL, "gemini-2.5-pro", "gemini-2.5-flash"]
    models_to_try = list(dict.fromkeys([m for m in models_to_try if m]))

    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user + "\n\nالشكل المطلوب بالضبط:\n" + schema_hint}]}],
        "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 12000},
    }
    last_err = ""
    for idx, m_try in enumerate(models_to_try):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_try}:generateContent"
        r = requests.post(url, headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                          json=body, timeout=COUNCIL_AI_TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            cands = data.get("candidates") or []
            if not cands:
                raise RuntimeError(f"Gemini empty candidates: {redact_secrets(data.get('promptFeedback'))[:180]}")
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            return _extract_json(text), data.get("modelVersion") or m_try
        last_err = f"HTTP {r.status_code} ({m_try}): {redact_secrets(r.text)[:160]}"
        if r.status_code == 404 and idx == 0:
            try:
                lr = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                                  headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=6)
                if lr.status_code == 200:
                    for m_info in (lr.json() or {}).get("models") or []:
                        methods = m_info.get("supportedGenerationMethods") or []
                        m_name = str(m_info.get("name") or "").replace("models/", "")
                        if "generateContent" in methods and "gemini" in m_name and "flash" in m_name and m_name not in models_to_try:
                            models_to_try.insert(1, m_name)
                            break
            except Exception:
                pass
        elif r.status_code != 404:
            break
    raise RuntimeError(f"Gemini API failed ({last_err})")


def _ask_qwen_direct(system, user, schema_hint):
    if not requests:
        raise RuntimeError("مكتبة requests غير مثبتة")
    bases = [COUNCIL_QWEN_BASE_URL]
    for alt in ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "https://dashscope.aliyuncs.com/compatible-mode/v1"):
        if alt not in bases:
            bases.append(alt)

    last_err = ""
    for base_u in bases:
        url = f"{base_u}/chat/completions"
        body = {
            "model": COUNCIL_QWEN_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user + "\n\nالشكل المطلوب بالضبط (JSON فقط):\n" + schema_hint},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 8192,
        }
        r = requests.post(url, headers={"Authorization": f"Bearer {QWEN_API_KEY}", "Content-Type": "application/json"},
                          json=body, timeout=COUNCIL_AI_TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return _extract_json(text), data.get("model") or COUNCIL_QWEN_MODEL
        last_err = f"HTTP {r.status_code}: {redact_secrets(r.text)[:160]}"
    raise RuntimeError(f"Qwen API failed ({last_err})")


def ask_member(name, system, user, schema=None, hint=None):
    schema = schema or MEMBER_SCHEMA
    hint = hint or _SHAPE_HINT_MEMBER
    if name == "claude":
        if ANTHROPIC_API_KEY:
            try:
                return _ask_claude_direct(system, user, schema, hint)
            except Exception:
                if OPENROUTER_API_KEY:
                    return _ask_openrouter("claude", system, user, hint)
                raise
        return _ask_openrouter("claude", system, user, hint)
    if name == "gemini":
        if GEMINI_API_KEY:
            try:
                return _ask_gemini_direct(system, user, hint)
            except Exception:
                if OPENROUTER_API_KEY:
                    return _ask_openrouter("gemini", system, user, hint)
                raise
        return _ask_openrouter("gemini", system, user, hint)
    if name == "qwen":
        if QWEN_API_KEY:
            try:
                return _ask_qwen_direct(system, user, hint)
            except Exception:
                if OPENROUTER_API_KEY:
                    return _ask_openrouter("qwen", system, user, hint)
                raise
        return _ask_openrouter("qwen", system, user, hint)
    raise ValueError(f"عضو غير معروف: {name}")


def _clean_member_output(o):
    o = o if isinstance(o, dict) else {}
    lv_ok = {"warn", "good", "info"}
    notes = []
    for n in (o.get("notes") or [])[:12]:
        if isinstance(n, dict):
            lv = str(n.get("level") or "info").lower()
            notes.append({"level": lv if lv in lv_ok else "info",
                          "title": redact_secrets(n.get("title") or "")[:200],
                          "detail": redact_secrets(n.get("detail") or "")[:1200]})
    sugg = [{"title": redact_secrets(s.get("title") or "")[:200],
             "detail": redact_secrets(s.get("detail") or "")[:1200],
             "evidence": redact_secrets(s.get("evidence") or "")[:400]}
            for s in (o.get("suggestions") or [])[:8] if isinstance(s, dict)]
    qs = [redact_secrets(q)[:400] for q in (o.get("questions") or [])[:5]]
    return {"summary": redact_secrets(o.get("summary") or "")[:1500], "notes": notes, "suggestions": sugg, "questions": qs}


def run_phase2(phase1, conn, mon, fri):
    from concurrent.futures import ThreadPoolExecutor
    week = {"start": mon.isoformat(), "end": fri.isoformat()}
    report_txt = compact_report_for_ai(phase1, week)
    user = ("هذا محضر الأسبوع بصيغة JSON (يشمل الصفقات، الوسيط، تدقيق الفلاتر بعد السبريد، الأخبار، وسجل السيرفر). "
            "اقرأه وأعطني ملخصك وملاحظاتك ومقترحاتك وأسئلتك لناصر.\n\n" + report_txt)
    keys = member_keys()

    def _one(name):
        t0 = time.time()
        base = {"member": name, "label": MEMBER_LABELS[name]}
        if not keys[name]:
            env_k = {"claude": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "qwen": "QWEN_API_KEY"}[name]
            base.update(status="absent", note=f"غائب: أضف OPENROUTER_API_KEY (يشغّل الكل) أو {env_k} في .env")
            return base
        try:
            out, model_used = ask_member(name, COUNCIL_SYSTEM_PROMPT, user)
            base.update(status="ok", model=redact_secrets(model_used), **_clean_member_output(out))
        except Exception as e:
            clean_e = redact_secrets(f"{type(e).__name__}: {e}")[:280]
            base.update(status="error", note=clean_e)
            print(f"[COUNCIL] member {name} failed: {clean_e}")
        base["duration_sec"] = round(time.time() - t0, 1)
        return base

    with ThreadPoolExecutor(max_workers=3) as ex:
        members = list(ex.map(_one, ["claude", "gemini", "qwen"]))

    ok = [m for m in members if m["status"] == "ok"]
    status = "ok" if ok else ("error" if any(m["status"] == "error" for m in members) else "absent")
    return {"title": "مراجعة الأعضاء المستقلة", "status": status, "note": f"حضر {len(ok)} من 3 أعضاء.", "members": members, "items": []}


def _s(v, n):
    return redact_secrets(v if v is not None else "")[:n]


def run_phase3(phase1, phase2, conn, mon, fri):
    present = [m for m in (phase2 or {}).get("members", []) if m.get("status") == "ok"]
    if len(present) < 2:
        return {"title": "الشورى والتصويت", "status": "skipped", "note": "تحتاج حضور عضوين على الأقل في المرحلة 2.", "items": []}
    keys = member_keys()
    names = [m["member"] for m in present]
    chair = COUNCIL_CHAIR if (COUNCIL_CHAIR in names and keys.get(COUNCIL_CHAIR)) else names[0]
    facts = redact_secrets(json.dumps({
        "week": {"start": mon.isoformat(), "end": fri.isoformat()},
        "overall": phase1.get("overall"),
        "trailing_4w": phase1.get("trailing_4w"),
        "duel": phase1.get("duel"),
        "by_track": phase1.get("by_track"),
        "by_session": phase1.get("by_session"),
        "by_grade": phase1.get("by_grade"),
        "by_quiet": phase1.get("by_quiet"),
        "by_wave": phase1.get("by_wave"),
        "delay_cost": phase1.get("delay_cost"),
        "filter_audit": phase1.get("filter_audit"),
        "catalysts": phase1.get("catalysts"),
        "ops_digest": phase1.get("ops_digest"),
        "system_findings": phase1.get("findings"),
    }, ensure_ascii=False))
    positions = {m["member"]: {"summary": m["summary"], "notes": m["notes"], "suggestions": m["suggestions"]} for m in present}
    transcript = []
    errors = []

    def _parallel(fn):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as ex:
            return dict(zip(names, ex.map(fn, names)))

    for rnd in range(1, COUNCIL_DEBATE_ROUNDS + 1):
        def _debate(name):
            others = {MEMBER_LABELS[k]: v for k, v in positions.items() if k != name}
            system = (COUNCIL_SYSTEM_PROMPT + f"\nأنت {MEMBER_LABELS[name]} في جلسة شورى مع بقية الأعضاء (الجولة {rnd}). "
                      "اقرأ آراءهم وردّ على أهم نقاطهم بالأرقام وحجم العينة: وافق إذا الرقم يدعمهم، واعترض إذا العينة صغيرة أو الفكرة مكررة في الدستور.")
            user = ("حقائق المحضر:\n" + facts + "\n\nرأيك الحالي:\n" + json.dumps(positions[name], ensure_ascii=False)
                    + "\n\nآراء الأعضاء الآخرين:\n" + json.dumps(others, ensure_ascii=False))
            try:
                out, _ = ask_member(name, system, user, schema=DEBATE_SCHEMA, hint=_SHAPE_HINT_DEBATE)
                return out if isinstance(out, dict) else {}
            except Exception as e:
                errors.append(f"{MEMBER_LABELS[name]} (جولة {rnd}): {_s(f'{type(e).__name__}: {e}', 180)}")
                return None

        res = _parallel(_debate)
        for name, out in res.items():
            if not out:
                continue
            entry = {
                "member": MEMBER_LABELS[name],
                "round": rnd,
                "responses": [
                    {"to": _s(r.get("to"), 20), "point": _s(r.get("point"), 300),
                     "stance": (r.get("stance") if r.get("stance") in ("agree", "disagree", "refine") else "refine"),
                     "reason": _s(r.get("reason"), 800)}
                    for r in (out.get("responses") or [])[:8] if isinstance(r, dict)
                ],
                "revised_view": _s(out.get("revised_view"), 1500),
                "changed_mind": [_s(x, 300) for x in (out.get("changed_mind") or [])[:5]],
            }
            transcript.append(entry)
            positions[name] = dict(positions[name], revised_view=entry["revised_view"], changed_mind=entry["changed_mind"])

    system_c = (COUNCIL_SYSTEM_PROMPT + f"\nأنت {MEMBER_LABELS[chair]} رئيس جلسة الشورى. اقرأ آراء الأعضاء ونقاشهم، "
                "واكتب خلاصة الجلسة، نقاط الاتفاق، نقاط الخلاف مع رأيك المرجّح بالأرقام، ومسودة قرارات واضحة قابلة للتصويت والاعتماد اليدوي من ناصر.")
    user_c = ("حقائق المحضر:\n" + facts + "\n\nالآراء الأولى:\n"
              + json.dumps({m["label"]: {"summary": m["summary"], "notes": m["notes"], "suggestions": m["suggestions"]} for m in present}, ensure_ascii=False)
              + "\n\nالنقاش:\n" + json.dumps(transcript, ensure_ascii=False))
    out, chair_model = ask_member(chair, system_c, user_c, schema=CHAIR_SCHEMA, hint=_SHAPE_HINT_CHAIR)
    out = out if isinstance(out, dict) else {}
    prio_ok = {"high", "medium", "low"}
    decisions = []
    for idx_d, x in enumerate((out.get("decisions") or [])[:8]):
        if not isinstance(x, dict):
            continue
        decisions.append({
            "id": f"dec_{idx_d}",
            "title": _s(x.get("title"), 200),
            "detail": _s(x.get("detail"), 1200),
            "priority": (str(x.get("priority")).lower() if str(x.get("priority") or "").lower() in prio_ok else "medium"),
            "votes": [],
        })

    if decisions:
        listing = json.dumps([{"decision": i, "title": d["title"], "detail": d["detail"]} for i, d in enumerate(decisions)], ensure_ascii=False)

        def _vote(name):
            system_v = (COUNCIL_SYSTEM_PROMPT + f"\nأنت {MEMBER_LABELS[name]}. صوّت على كل قرار في المسودة: "
                        "agree إذا تؤيده بعينة كافية، object إذا تعترض بالأرقام، abstain إذا العينة غير كافية للحكم.")
            user_v = ("حقائق المحضر:\n" + facts + "\n\nرأيك بعد النقاش:\n" + json.dumps(positions[name], ensure_ascii=False)
                      + "\n\nمسودة القرارات:\n" + listing)
            try:
                o2, _ = ask_member(name, system_v, user_v, schema=VOTE_SCHEMA, hint=_SHAPE_HINT_VOTE)
                return (o2 or {}).get("votes") or []
            except Exception as e:
                errors.append(f"{MEMBER_LABELS[name]} (التصويت): {_s(f'{type(e).__name__}: {e}', 180)}")
                return None

        ballots = _parallel(_vote)
        voters = [n for n, b in ballots.items() if b is not None]
        for name in voters:
            seen = set()
            for v in ballots[name]:
                if not isinstance(v, dict):
                    continue
                try:
                    i = int(v.get("decision"))
                except Exception:
                    continue
                if 0 <= i < len(decisions) and i not in seen:
                    seen.add(i)
                    vv = v.get("vote") if v.get("vote") in ("agree", "object", "abstain") else "abstain"
                    decisions[i]["votes"].append({"member": MEMBER_LABELS[name], "vote": vv, "reason": _s(v.get("reason"), 600)})
        for d in decisions:
            agree = sum(1 for v in d["votes"] if v["vote"] == "agree")
            obj = sum(1 for v in d["votes"] if v["vote"] == "object")
            n = max(1, len(voters))
            d["tally"] = {"agree": agree, "object": obj, "abstain": len(d["votes"]) - agree - obj, "voters": len(voters)}
            d["result"] = "adopted" if agree * 2 > n and obj == 0 else ("majority" if agree * 2 > n else "open")

    consensus = {
        "summary": _s(out.get("summary"), 2000),
        "agreed": [{"title": _s(a.get("title"), 200), "detail": _s(a.get("detail"), 1200),
                    "members": [_s(x, 20) for x in (a.get("members") or [])][:3]}
                   for a in (out.get("agreed") or [])[:10] if isinstance(a, dict)],
        "disagreed": [{"topic": _s(d.get("topic"), 200), "chair_view": _s(d.get("chair_view"), 1200),
                       "positions": [{"member": _s(p.get("member"), 20), "view": _s(p.get("view"), 800)}
                                     for p in (d.get("positions") or [])[:3] if isinstance(p, dict)]}
                      for d in (out.get("disagreed") or [])[:8] if isinstance(d, dict)],
        "decisions": decisions,
    }
    adopted = sum(1 for d in decisions if d.get("result") == "adopted")
    return {
        "title": "الشورى والتصويت",
        "status": "ok",
        "chair": MEMBER_LABELS[chair],
        "chair_model": _s(chair_model, 80),
        "rounds": COUNCIL_DEBATE_ROUNDS,
        "note": (f"رئيس الجلسة: {MEMBER_LABELS[chair]} • الحضور: {'، '.join(m['label'] for m in present)} • "
                 f"{COUNCIL_DEBATE_ROUNDS} جولة نقاش • {adopted} من {len(decisions)} قرار معتمد"
                 + (" • تعثّر جزئي: " + " | ".join(errors) if errors else "")),
        "transcript": transcript,
        "consensus": consensus,
        "items": [],
    }


def _run_isolated(name, enabled, env_key, fn, *args):
    base = {"enabled": enabled, "env_key": env_key}
    if not enabled:
        base.update(status="disabled", note=f"معطّلة. فعّلها بـ {env_key}=1 في .env", items=[])
        return base
    t0 = time.time()
    try:
        frozen = [json.loads(json.dumps(a, ensure_ascii=False)) if isinstance(a, dict) else a for a in args]
        res = fn(*frozen) or {}
        if not isinstance(res, dict):
            res = {"status": "error", "note": "رجعت قيمة غير صالحة", "items": []}
        base.update(res)
    except Exception as e:
        clean_err = redact_secrets(f"{type(e).__name__}: {e}")[:280]
        base.update(status="error", note=clean_err, items=[])
        print(f"[COUNCIL] {name} failed (isolated, phase 1 unaffected): {clean_err}")
    base["duration_sec"] = round(time.time() - t0, 3)
    return base


# ==================== 5. الحفظ الذري والنشر ====================

def ensure_council_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS weekly_council ("
        " week_id TEXT PRIMARY KEY, week_start TEXT NOT NULL, week_end TEXT NOT NULL,"
        " generated_at TEXT NOT NULL, report_json TEXT NOT NULL)"
    )


def save_to_db(report):
    conn = db_connect(read_only=False)
    try:
        ensure_council_table(conn)
        conn.execute(
            "INSERT INTO weekly_council (week_id, week_start, week_end, generated_at, report_json) VALUES (?,?,?,?,?) "
            "ON CONFLICT(week_id) DO UPDATE SET generated_at=excluded.generated_at, report_json=excluded.report_json",
            (report["week"]["id"], report["week"]["start"], report["week"]["end"],
             report["generated_at"], json.dumps(report, ensure_ascii=False)),
        )
        conn.commit()
        rows = conn.execute(
            "SELECT report_json FROM weekly_council ORDER BY week_start DESC LIMIT ?", (ARCHIVE_WEEKS,)
        ).fetchall()
    finally:
        conn.close()
    archive = []
    for (raw,) in rows:
        try:
            r = json.loads(raw)
        except Exception:
            continue
        o = r.get("phase1", {}).get("overall", {})
        archive.append({
            "week_id": r["week"]["id"], "start": r["week"]["start"], "end": r["week"]["end"],
            "closed": o.get("closed", 0), "win_rate": o.get("win_rate", 0), "net_usd": o.get("net_usd", 0),
            "profit_factor": o.get("profit_factor"), "expectancy_pct": o.get("expectancy_pct", 0),
            "median_pct": o.get("median_pct", 0),
            "user_net": r.get("phase1", {}).get("duel", {}).get("user", {}).get("net_usd", 0),
            "ai_net": r.get("phase1", {}).get("duel", {}).get("ai", {}).get("net_usd", 0),
        })
    return archive


def atomic_write_json(path, payload):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def push_to_github(payload):
    if not (requests and GITHUB_TOKEN and GITHUB_REPO):
        print("[COUNCIL] GitHub push skipped (no token/repo/requests)")
        return False
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/council.json"
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    content = base64.b64encode(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")).decode("ascii")
    for attempt in range(3):
        try:
            sha = None
            g = requests.get(f"{url}?ref={GITHUB_BRANCH}", headers=headers, timeout=12)
            if g.status_code == 200:
                sha = (g.json() or {}).get("sha")
            body = {"message": f"📋 محضر السبت {payload['latest']['week']['id']} [skip ci]",
                    "content": content, "branch": GITHUB_BRANCH}
            if sha:
                body["sha"] = sha
            p = requests.put(url, headers=headers, json=body, timeout=20)
            if p.status_code in (200, 201):
                print("[COUNCIL] council.json pushed to GitHub")
                return True
            if p.status_code == 409:
                time.sleep(1.0)
                continue
            print(f"[COUNCIL] GitHub push HTTP {p.status_code}")
            return False
        except Exception as e:
            print(f"[COUNCIL] GitHub push error: {type(e).__name__}")
            time.sleep(1.0)
    return False


def _esc(v):
    return str(v if v is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def telegram_summary(report):
    p1 = report["phase1"]
    o, u, a = p1["overall"], p1["duel"]["user"], p1["duel"]["ai"]
    lines = [
        f"📋 <b>محضر السبت — {_esc(report['week']['label'])}</b>",
        f"المغلقة: <b>{o['closed']}</b> | النجاح: <b>{o['win_rate']}%</b> | معامل الربح: <b>{pf_text(o['profit_factor'])}</b>",
        f"الصافي ($1,000/صفقة): <b>{'+' if o['net_usd'] >= 0 else '-'}${abs(o['net_usd'])}</b> | المتوسط: <b>{o['expectancy_pct']}%</b> | الوسيط: <b>{o['median_pct']}%</b>",
        f"👤 مساراتك: <b>${u['net_usd']}</b> ({u['closed']}) • 🤖 جيميناي: <b>${a['net_usd']}</b> ({a['closed']})",
        f"⚠️ {o['sample_note']}",
    ]
    warn = [f for f in p1["findings"] if f["level"] == "warn"][:3]
    for f in warn:
        lines.append(f"🔸 {_esc(f['title'])}")
    p2 = report.get("phase2") or {}
    present = [m["label"] for m in p2.get("members", []) if m.get("status") == "ok"]
    if present:
        lines.append(f"🏛️ حضر المجلس: {_esc('، '.join(present))}")
    cons = (report.get("phase3") or {}).get("consensus") or {}
    if cons.get("summary"):
        lines.append(f"🧑‍⚖️ خلاصة الشورى: {_esc(cons['summary'][:350])}")
    res_icon = {"adopted": "✅", "majority": "🟡", "open": "⚖️"}
    for d in (cons.get("decisions") or [])[:4]:
        t = d.get("tally") or {}
        lines.append(f"{res_icon.get(d.get('result'), '🗳️')} {_esc(d['title'])} ({t.get('agree', 0)}/{t.get('voters', 0)})")
    lines.append("التفاصيل وأزرار الاعتماد/الرفض في تبويب «📋 محضر السبت».")
    return "\n".join(lines)


def send_telegram(text):
    if not (requests and TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[COUNCIL] Telegram skipped (no token/chat)")
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                          json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=12)
        return r.status_code == 200
    except Exception as e:
        print(f"[COUNCIL] Telegram error: {type(e).__name__}")
        return False


# ==================== 6. التشغيل والاختبار الذاتي ====================

def build_report(week_end=None, current_week=False):
    global SLIPPAGE_CFG
    SLIPPAGE_CFG = load_unified_slippage_config()
    mon, fri, week_id = week_window(week_end, current_week=current_week)
    if not os.path.isfile(DB_PATH):
        conn_init = db_connect(read_only=False)
        ensure_council_table(conn_init)
        conn_init.close()
    conn = db_connect(read_only=True)
    try:
        phase1 = run_phase1(conn, mon, fri, week_id)
        keys = member_keys()
        p2_on, p2_why = _phase_enabled("COUNCIL_PHASE2_ENABLED", any(keys.values()))
        phase2 = _run_isolated("phase2", p2_on, "COUNCIL_PHASE2_ENABLED", run_phase2, phase1, conn, mon, fri)
        if not p2_on:
            phase2["note"] = (
                p2_why + " — أضف OPENROUTER_API_KEY (مفتاح واحد يشغّل الثلاثة) أو مفاتيح ANTHROPIC_API_KEY / GEMINI_API_KEY / QWEN_API_KEY في .env"
            ) if "تلقائي" in p2_why else p2_why
        present = sum(1 for m in phase2.get("members", []) if m.get("status") == "ok")
        p3_on, p3_why = _phase_enabled("COUNCIL_PHASE3_ENABLED", present >= 2)
        phase3 = _run_isolated("phase3", p3_on, "COUNCIL_PHASE3_ENABLED", run_phase3, phase1, phase2, conn, mon, fri)
        if not p3_on:
            phase3["note"] = (
                f"تلقائي: جلسة الشورى والتصويت تنعقد تلقائياً عند حضور عضوين فأكثر في المرحلة 2 (الحضور الحالي: {present})"
            ) if "تلقائي" in p3_why else p3_why
    finally:
        conn.close()
    now = datetime.now(KSA_TZ)
    tiers_txt = (
        f"{SLIPPAGE_CFG['under_1_usd_pct']}% تحت $1 • "
        f"{SLIPPAGE_CFG['from_1_to_3_usd_pct']}% حتى $3 • "
        f"{SLIPPAGE_CFG['above_3_usd_pct']}% فوق $3"
    )
    return {
        "schema": COUNCIL_SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        "generated_label": now.strftime("%Y-%m-%d | %I:%M %p") + " بتوقيت السعودية",
        "week": {"id": week_id, "start": mon.isoformat(), "end": fri.isoformat(),
                 "label": f"{mon.isoformat()} → {fri.isoformat()}"},
        "settings": {"trade_size_usd": TRADE_SIZE_USD, "clean_start": CLEAN_PERF_START,
                     "accepted_versions": sorted(ACCEPTED_ACCT_VERS), "min_sample": MIN_SAMPLE,
                     "wyckoff_gate": WYCKOFF_GATE_SAMPLE,
                     "slippage_config": dict(SLIPPAGE_CFG),
                     "slippage_tiers": tiers_txt},
        "phase1": phase1,
        "phase2": phase2,
        "phase3": phase3,
    }


def run_self_tests():
    sample_rows = [
        {"symbol": "AAA", "ny_date": "2026-12-21", "engine_version": "v5.2", "track": "momentum", "session": "regular",
         "entry": 0.80, "ref_price": 0.80, "change_pct": 21.6, "max_pct": 24.0, "min_pct": -2.0, "status": "حقق هدف 20%", "closed": True, "scanned_ts": 1},
        {"symbol": "BBB", "ny_date": "2026-12-22", "engine_version": "v5.2", "track": "momentum", "session": "regular",
         "entry": 2.00, "ref_price": 2.00, "change_pct": -6.0, "max_pct": 1.5, "min_pct": -6.0, "status": "ضرب الوقف", "closed": True, "scanned_ts": 2},
        {"symbol": "CCC", "ny_date": "2026-12-23", "engine_version": "v5.2", "track": "spark", "session": "pre",
         "entry": 4.00, "ref_price": 4.00, "change_pct": 10.5, "max_pct": 14.0, "min_pct": -1.2, "status": "حجز ربح (+10.5%)", "closed": True, "scanned_ts": 3},
    ]
    st = calc_stats(sample_rows)
    # AAA net = 21.6 - 1.6 = +20.0% | BBB net = -6.0 - 0.9 = -6.9% | CCC net = 10.5 - 0.5 = +10.0% => median = +10.0%
    assert st["closed"] == 3 and st["wins"] == 2 and st["losses"] == 1
    assert st["median_pct"] == 10.0, f"Expected median 10.0, got {st['median_pct']}"

    assert [r_multiple(h) for h in sample_rows] == [2.63, -1.0, 1.54], [r_multiple(h) for h in sample_rows]
    assert st["net_r"] == 3.2 and quiet_key({}) is None and quiet_key({"quiet_start": True}) == "quiet"

    leak = "Error calling https://api.polygon.io/v2?apiKey=SECRET123 Bearer sk-or-v1-abcdef1234567890123456 and sk-ant-api03-12345678901234567890"
    red = redact_secrets(leak)
    assert "SECRET123" not in red and "sk-or-v1-" not in red and "sk-ant-" not in red
    print("✅ [COUNCIL SELF-TEST] Accounting, unified slippage, median & secret redaction passed!")
    return True


def main():
    ap = argparse.ArgumentParser(description="📋 مجلس السبت — محضر الأداء الأسبوعي للرادار")
    ap.add_argument("--week-end", help="جمعة الأسبوع المطلوب YYYY-MM-DD (الافتراضي: آخر أسبوع مكتمل)")
    ap.add_argument("--current-week", action="store_true", help="معاينة الأسبوع الجاري حتى اليوم (مفيد للتجربة وسط الأسبوع)")
    ap.add_argument("--dry-run", action="store_true", help="طباعة المحضر فقط بدون كتابة أو دفع")
    ap.add_argument("--no-push", action="store_true", help="بدون دفع council.json إلى GitHub")
    ap.add_argument("--no-telegram", action="store_true", help="بدون ملخص تليجرام")
    ap.add_argument("--self-test", action="store_true", help="تشغيل الاختبارات الذاتية للمحضر")
    args = ap.parse_args()

    if args.self_test:
        run_self_tests()
        return 0

    report = build_report(args.week_end, current_week=args.current_week)
    o = report["phase1"]["overall"]
    print(f"[COUNCIL] {report['week']['id']} ({report['week']['label']}): "
          f"closed={o['closed']} win={o['win_rate']}% pf={pf_text(o['profit_factor'])} "
          f"mean={o['expectancy_pct']}% median={o['median_pct']}% net=${o['net_usd']}")

    if args.dry_run:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    archive = save_to_db(report)
    payload = {"schema": COUNCIL_SCHEMA_VERSION, "updated_at": report["generated_at"],
               "latest": report, "archive": archive}
    atomic_write_json(COUNCIL_JSON_PATH, payload)
    print(f"[COUNCIL] wrote {COUNCIL_JSON_PATH}")

    if COUNCIL_PUSH_GITHUB and not args.no_push:
        push_to_github(payload)
    if COUNCIL_TELEGRAM and not args.no_telegram:
        send_telegram(telegram_summary(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
