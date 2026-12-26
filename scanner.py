# Stock Radar Scanner v6.8 — Telemetry, MAE (min_pct), Rejected-Outcome Archive, Source Health & Self-Test Edition (Incremental Trade Accounting, NYSE/Nasdaq Holiday Calendar, Atomic I/O & Daily Cache)
import os
import re
import io
import csv
import time
import json
import html
import shutil
import sqlite3
import ftplib
import threading
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
import requests
from requests.adapters import HTTPAdapter
import pandas as pd
import yfinance as yf
# [V6.1_DELISTED_GUARD]
import json as _json_dg, logging as _logging_dg, time as _time_dg, re as _re_dg
from pathlib import Path as _Path_dg
_DELISTED_FILE = _Path_dg(__file__).resolve().parent / "delisted_cache.json"
def _load_delisted_dg():
    try:
        now = _time_dg.time()
        data = _json_dg.loads(_DELISTED_FILE.read_text(encoding="utf-8")) if _DELISTED_FILE.exists() else {}
        return {k: v for k, v in data.items() if isinstance(v, (int, float)) and v > now}
    except Exception:
        return {}
_DELISTED_SYMS = _load_delisted_dg()
_DELISTED_SYMS["BOLD"] = _time_dg.time() + 86400 * 30
try:
    _DELISTED_FILE.write_text(_json_dg.dumps(_DELISTED_SYMS, indent=2), encoding="utf-8")
except Exception:
    pass
class _YFDelistedFilter(_logging_dg.Filter):
    def filter(self, record):
        msg = record.getMessage()
        if "possibly delisted" in msg or "no price data found" in msg:
            for sym in _re_dg.findall(r"\$([A-Z]{1,6})\b|'([A-Z]{1,6})'", msg):
                t = sym[0] or sym[1]
                if t and t not in _DELISTED_SYMS:
                    _DELISTED_SYMS[t] = _time_dg.time() + 86400
                    try:
                        _DELISTED_FILE.write_text(_json_dg.dumps(_DELISTED_SYMS, indent=2), encoding="utf-8")
                    except Exception:
                        pass
            return False
        return True
_logging_dg.getLogger("yfinance").addFilter(_YFDelistedFilter())
_orig_yf_download_dg = yf.download
def _safe_yf_download_dg(tickers, *args, **kwargs):
    now = _time_dg.time()
    bad = {k for k, v in _DELISTED_SYMS.items() if v > now}
    if isinstance(tickers, str):
        parts = [t for t in tickers.replace(",", " ").split() if t.upper().lstrip("$") not in bad]
        if not parts:
            import pandas as _pd_dg
            return _pd_dg.DataFrame()
        tickers = " ".join(parts)
    elif isinstance(tickers, (list, tuple, set)):
        parts = [t for t in tickers if str(t).upper().lstrip("$") not in bad]
        if not parts:
            import pandas as _pd_dg
            return _pd_dg.DataFrame()
        tickers = parts
    return _orig_yf_download_dg(tickers, *args, **kwargs)
yf.download = _safe_yf_download_dg
# [/V6.1_DELISTED_GUARD]
# [V6.1_WIRE_SHIELD]
try:
    import wire_shield as _wire_shield
    _wire_shield.start_background_daemon(interval_sec=30)
except Exception as _e_ws:
    _wire_shield = None
# [/V6.1_WIRE_SHIELD]
# [V6.2_VCP_PIVOT_ENGINE]
try:
    import vcp_pivot as _vcp_engine
except Exception:
    _vcp_engine = None
# [/V6.2_VCP_PIVOT_ENGINE]
# [V6.3_REDDIT_MOMENTUM]
try:
    import reddit_momentum_v63 as _rm_engine
except Exception:
    _rm_engine = None
# [/V6.3_REDDIT_MOMENTUM]
# [V6.4_EXECUTION_INTEL]
try:
    import execution_intel_v64 as _ei_engine
    _ei_engine.start_halt_daemon(interval_sec=20)
except Exception:
    _ei_engine = None
# [/V6.4_EXECUTION_INTEL]
# [V6.5_CAPITAL_SHIELD]
try:
    import capital_shield_v65 as _cap_shield
    _cap_shield.start_overnight_shield_daemon()
except Exception:
    _cap_shield = None
# [/V6.5_CAPITAL_SHIELD]
# [V6.6_FINVIZ_EXPLOSION]
try:
    import finviz_explosion_v66 as _fvz_engine
    _fvz_engine.start_finviz_daemon(interval_sec=180)
except Exception:
    _fvz_engine = None
# [/V6.6_FINVIZ_EXPLOSION]
# [V6.8_REGIME_TIMESTOP]
try:
    import regime_timestop_v68 as _regime_v68
    _regime_v68.start_regime_timestop_daemon()
except Exception:
    _regime_v68 = None
# [/V6.8_REGIME_TIMESTOP]
try:
    import liquid_wave2 as _liquid_wave2
except Exception:
    _liquid_wave2 = None
from urllib.parse import quote
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

POLYGON_KEY = (os.getenv("POLYGON_API_KEY") or os.getenv("MASSIVE_API_KEY") or "").strip()
FINVIZ_KEY = (os.getenv("FINVIZ_API_KEY") or "").strip()

POLYGON_BASES = ("https://api.polygon.io", "https://api.massive.com")
FINVIZ_EXPORT_URL = "https://elite.finviz.com/export.ashx"
FINVIZ_NEWS_EXPORT_URL = "https://elite.finviz.com/news_export.ashx"
TV_SCAN_URL = "https://scanner.tradingview.com/america/scan"

EXCLUDED_KEYWORDS = ["alcohol", "brewery", "winery", "casino", "gambling", "pork", "tobacco"]

STRICT_RED_FLAGS = [
    "chapter 11", "chapter 7", "bankruptcy", "insolvency", "going concern",
    "reverse split", "reverse stock split", "delist", "delisting",
    "dilution", "public offering", "direct offering", "registered direct",
    "private placement", "atm offering", "at-the-market offering",
    "shelf offering", "secondary offering", "underwritten offering",
    "share offering", "stock offering", "equity offering",
    "closing of offering", "form s-1", "s-1 filing", "s-3 filing",
    "nasdaq deficiency", "non-compliance"
]

PRODUCT_OFFERING_PATTERNS = [
    "product offering", "service offering", "cloud offering", "software offering",
    "platform offering", "commercial offering", "ai offering", "solution offering",
    "digital offering", "data offering", "cybersecurity offering", "saas offering",
    "therapeutic offering", "menu offering", "course offering"
]

FINANCIAL_OFFERING_CONTEXT = [
    "share", "shares", "stock", "unit", "units", "warrant", "warrants",
    "million", "$", "pricing", "priced", "prices", "underwrit", "convertible",
    "notes", "capital", "proceeds", "sec", "gross proceeds", "placement"
]

WARRANT_EQUITY_CONTEXT = [
    "exercise", "exercised", "offering", "issuance", "placement", "shares",
    "units", "convertible", "inducement", "purchase", "$", "million", "pre-funded"
]

KSA_TZ = timezone(timedelta(hours=3))
NY_TZ = ZoneInfo("America/New_York")

PERF_START_DATE = "2026-12-21"  # بدء السجل المحاسبي النظيف v4.8 من أول جلسة تداول (الاثنين 2026-12-21) لعزل الحسابات القديمة
CURRENT_ACCT_VERSION = "v6.8"   # وسم المحاسبة المتحفظة + طبقة الرصد والأرشفة (MAE & Rejected Outcomes)
ACCEPTED_ACCT_VERSIONS = {"v5.1", "v6.8"}
LOGS_DIR = "logs"
STALE_DATA_WARN_SEC = int(os.getenv("STALE_DATA_WARN_SEC", "600"))  # متوافق مع مزامنة GitHub Pages كل 7 دقائق (420ث + هامش بناء)

# دستور تثبيت المقاعد والتبديل المشروط (Option 1: تثبيت مقاعد المستخدم + تنبيه ترقية A+، وتدوير ذكي مشروط لجيميناي)
SEAT_INCUBATION_MINS = 20.0          # فترة الحضانة الإلزامية (أول 20 دقيقة يُمنع التبديل أو التنبيه ما دام السهم فوق وقفه)
ROTATION_STAGNANT_MIN_PCT = -3.5     # الحد الأدنى لنطاق البرود القابل للتدوير
ROTATION_STAGNANT_MAX_PCT = 1.8      # أي سهم رابح فوق +1.8% يُعد متحركاً إيجابياً لا يُستبدل
ROTATION_STAGNANT_MAX_PEAK = 4.5     # إذا سبق للسهم ملامسة +4.5% أو تأمين الدخول لا يُعامل كسهم بارد
ROTATION_CHALLENGER_MIN_SCORE = 86.0 # البديل يجب أن يكون من فئة A+ الصريحة (>= 86)
ROTATION_MIN_SCORE_JUMP = 12.0       # فارق >= +12 نقطة لتبرير تكلفة السبريد والانزلاق المزدوج
ROTATION_MAX_VWAP_DIST_PCT = 5.5     # البديل في بداية انطلاقته قرب الـ VWAP (<= +5.5%) لا متضخماً في القمة
AI_MAX_ROTATIONS_PER_SESSION = 2     # سقف التدوير الآلي لقناص جيميناي في الجلسة الواحدة لمنع فرط التداول
SESSION_LABELS_AR = {
    "pre": "بري-ماركت",
    "regular": "السوق الرسمي",
    "after": "أفتر-آورز",
    "closed": "مغلق"
}
HISTORY_RETENTION_DAYS = 90
MAX_HISTORY_ITEMS = 500
PIVOT_MAX_HOLD_DAYS = 7

# حدود النخبة الصارمة للسلوك والفلوت والسعر (حظر الأسهم الميتة والثقيلة والتقاط الزخم والانفجار من أول شمعة)
MAX_FLOAT_PIVOT = 18_000_000         # فلوت رشيق للارتكاز (<= 18M) لسرعة الارتداد فور دخول المشترين
MAX_FLOAT_MOMENTUM = 12_000_000      # فلوت مضغوط للزخم (<= 12M)؛ يستبعد الأسهم الثقيلة (23M-35M) البطيئة
MAX_FLOAT_SPARK = 10_000_000         # فلوت شحيح (<= 10M) لأسهم الانفجار وتدوير الفلوت وشرارة الـ 5 دقائق
MAX_FLOAT_SPARK_IPO = 25_000_000     # سقف الفلوت المؤكد لطروحات اليوم الجديدة (مثل SMJF)
MIN_PRICE_MOMENTUM = 1.00
MAX_PRICE_MOMENTUM = 5.50            # حصر الزخم في النطاق السعري الخفيف ($0.35 - $5.50) الأسرع استجابة للتضاعف
MIN_PRICE_PIVOT = 1.00
MAX_PRICE_PIVOT = 4.80               # حصر الارتكاز في نطاق القيعان السريعة ($0.40 - $4.80)
MIN_PRICE_SPARK = 1.00
MAX_PRICE_SPARK = 5.50
MAX_PRICE_SPARK_IPO = 18.0           # سقف سعر طروحات اليوم الجديدة (يغطي طروحات $4-$15)

# الحصص الديناميكية حسب الجلسة: تقليص البري-ماركت (حد أقصى 2 بلا ارتكاز) ورفع السوق الرسمي (حتى 5 نخبوية مرنة)
MAX_RADAR_TOTAL = 5
PIVOT_TRACK_FROZEN = True            # يجمّد وايكوف الكلاسيكي فقط (قرار المجلس). ارتكاز VCP الجديد يعمل ويُسجل بمسار pivot مع vcp_breakout
MAX_USER_TRADES_PER_DAY = 5          # سقف صفقات المستخدم الجديدة في اليوم (بتوقيت NY، كل الجلسات). لا يشمل قناص جيميناي
MAX_RADAR_MOMENTUM = 3
MAX_RADAR_PIVOT = 2
MAX_RADAR_SPARK = 3
STABILITY_MARGIN = 5.0

# إعدادات الوقف الرشيق والسيولة الدولارية الحية (منع السيولة الوهمية والأسهم الميتة)
MOMENTUM_STOP_MULT = 0.94            # وقف الزخم الرشيق (-6%) تحت الـ VWAP
SPARK_STOP_MULT = 0.94               # وقف الانفجار والشرارة والطرح (-6%) تحت دعم الافتتاح/VWAP
PIVOT_STOP_MULT = 0.92               # وقف الارتكاز الهيكلي (-8%) تحت قاع استرجاع وايكوف
MIN_DOLLAR_VOL_SPARK_EXT = 180_000.0 # سيولة دولارية حقيقية للجلسة الممتدة تمنع الأسهم المهجورة
MIN_DOLLAR_VOL_SPARK_REG = 350_000.0 # سيولة دولارية حقيقية في السوق الرسمي لضمان وجود زحام متداولين

# بوابة الزحام وتدافع المشترين والبائعين (Live 5m + True 15m Crowd Order-Flow — حظر تام لأسهم الباركود والبلوك اليتيم)
MIN_5M_CROWD_VOL_EXT = 12_000.0
MIN_5M_CROWD_DVOL_EXT = 15_000.0
MIN_5M_CROWD_VOL_REG_MOM = 20_000.0
MIN_5M_CROWD_DVOL_REG_MOM = 28_000.0   # معايرة واقعية للسمول والمايكرو-كاب تمنع الأسهم الميتة دون خنق بداية الحركة
MIN_5M_CROWD_VOL_REG_PIV = 12_000.0
MIN_5M_CROWD_DVOL_REG_PIV = 18_000.0

MIN_15M_PULSE_VOL_EXT = 25_000.0
MIN_15M_PULSE_DVOL_EXT = 35_000.0
MIN_15M_PULSE_VOL_REG_MOM = 45_000.0
MIN_15M_PULSE_DVOL_REG_MOM = 65_000.0  # نبض آخر 15 دقيقة متوازن مع Polygon Starter + TradingView 0-Delay
MIN_15M_PULSE_VOL_REG_PIV = 25_000.0
MIN_15M_PULSE_DVOL_REG_PIV = 35_000.0


def round_px(val):
    """تقريب الأسعار بدقة 4 خانات لأسهم السنتات تحت $0.50 و3 خانات لما فوقها"""
    v = float(val or 0.0)
    return round(v, 4) if (0 < abs(v) < 0.50) else round(v, 3)


def get_track_target_mults(track):
    """سُلّم الأرقام الكبيرة: شرارة/انفجار/طرح (+20%/+50%/+100%)، جيميناي (+15%/+30%/+60%)، ارتكاز وزخم (+20%/+35%/+60%)"""
    if track == "spark":
        return (1.20, 1.50, 2.00)
    if track == "gemini":
        return AI_TARGETS_MULT
    return (1.20, 1.35, 1.60)


# سلالم تأمين رأس المال وحجز الربح وهامش التنفّس للموجات الكبيرة (Breathing-Room Trailing Stops)
BREAKEVEN_TRIGGER_PCT = 7.0          # تأمين الدخول (0% خسارة) عند بلوغ +7.0%
HALFWAY_LOCK_TRIGGER_STD = 12.0      # عند بلوغ +12.0% في الارتكاز/الزخم يُحجز ربح +6.5% كأرضية مضمونة أثناء ملاحقة +20%
HALFWAY_LOCK_PROFIT_STD = 6.5
HALFWAY_LOCK_TRIGGER_SPARK = 13.0    # عند بلوغ +13.0% في الانفجار/الطرح يُحجز ربح +7.5% أثناء ملاحقة +20%/+50%/+100%
HALFWAY_LOCK_PROFIT_SPARK = 7.5
TRAIL_FLOOR_T1_STD_PCT = 14.0        # بعد ملامسة +20% يوضع الوقف الرابح عند +14% (هامش تنفس 6% لملاحقة +35% و+60%)
TRAIL_FLOOR_T2_STD_PCT = 26.0        # بعد ملامسة +35% يرفع الوقف الرابح إلى +26% لملاحقة +60%
TRAIL_FLOOR_T1_SPARK_PCT = 14.0      # بعد ملامسة +20% في الانفجار يوضع الوقف الرابح عند +14% لملاحقة +50%
TRAIL_FLOOR_T2_SPARK_PCT = 36.0      # بعد ملامسة +50% في الانفجار يرفع الوقف الرابح إلى +36% لملاحقة +100%

AI_HALFWAY_TRIGGER_PCT = 11.0        # عند بلوغ +11.0% في قناص جيميناي v4.5 يُحجز ربح +6.0% أثناء ملاحقة +15%/+30%/+60%
AI_HALFWAY_PROFIT_PCT = 6.0
AI_TRAIL_FLOOR_T1_PCT = 10.5         # بعد ملامسة +15% في جيميناي يوضع الوقف الرابح عند +10.5% لملاحقة +30%
AI_TRAIL_FLOOR_T2_PCT = 22.0         # بعد ملامسة +30% في جيميناي يرفع الوقف الرابح إلى +22% لملاحقة +60%

MIN_GRADE_A_SCORE = 75.0             # الحد الأدنى الموزون لدرجة (A) المتوافق مع معادلة النقاط الفعلية
MIN_GRADE_A_PLUS_SCORE = 85.0        # الحد الأدنى لدرجة النخبة القيادية (A+)
MIN_SELECT_SCORE_PRE = 78.0          # عتبة البري-ماركت (78+ = A عالي / A+)
MIN_SELECT_SCORE_REG = 75.0          # عتبة السوق الرسمي (75+ = درجة A و A+ حصرياً)
MIN_SELECT_SCORE_AFTER = 80.0        # عتبة أول ساعة أفتر-آورز (80+ = A+ / A نخبوي)
MIN_SELECT_SCORE = MIN_SELECT_SCORE_REG

MIN_DOLLAR_VOL_MOM_EXT = 180_000.0   # حد أدنى $180K سيولة دولارية للجلسة الممتدة الحالية
MIN_DOLLAR_VOL_MOM_REG = 450_000.0   # حد أدنى $450K سيولة دولارية في السوق الرسمي (أو $300K في أول نصف ساعة)

# ضوابط بداية الزخم والانفجار مقابل التضخم المتأخر
MAX_MOMENTUM_GAIN_PCT = 36.0         # سقف مسار الزخم التقليدي (مع أولوية قصوى لبداية الحركة +2.5% إلى +16%)
MAX_EXPLOSION_GAIN_PCT = 145.0       # سقف رصد أسهم الانفجار وتدوير الفلوت المتمركزة في علم ضيق قرب VWAP (يلتقط أعلام +90%..+140% قبل الموجة الكبرى)
MAX_INTRADAY_HIGH_SPIKE_PCT = 44.0
MAX_DRAWDOWN_FROM_HIGH_PCT = 9.0     # استبعاد أي سهم تراجع > 9% من قمة الجلسة (تصريف خلفي)
MAX_VWAP_EXTENSION_PCT = 8.5         # منع مطاردة الشموع الممتدة بعيداً عن VWAP (> 8.5%)
MAX_EXPLOSION_VWAP_EXT_PCT = 7.5     # في أسهم الانفجار نشترط التصاقاً أدق بالـ VWAP (<= 7.2%)
MAX_3DAY_RUNUP_PCT = 45.0
MAX_MOMENTUM_RSI = 74.0

# نماذج التخفيف والطروحات السامة في SEC EDGAR (إضافة S-3 و F-3 لطروحات الـ ATM، وحذف RW لأنه سحب تسجيل وليس تخفيفاً)
SEC_TOXIC_FORMS = {"424B5", "424B3", "424B4", "S-1", "S-1/A", "S-3", "S-3/A", "F-1", "F-1/A", "F-3", "F-3/A", "EFFECT"}
SEC_USER_AGENT = (os.getenv("SEC_USER_AGENT") or "StockRadar/5.2 (+https://github.com/ndahash-rgb/stock-radar)").strip()
SEC_HEADERS = {
    "User-Agent": SEC_USER_AGENT,
    "Accept": "application/json"
}
_SEC_LOCK = threading.Lock()
_LAST_SEC_REQ_TS = 0.0
DAILY_CACHE_FILE = "daily_cache.json"

# إعدادات محرك جيميناي الثلاثي v4.7: مقاعد دوّارة (3 رسمي / 1 ممتد) بمعيار النخبة A/A+
CIRCUIT_BREAKER_STOPS = 3            # بعد 3 وقوف خسارة في نفس الجلسة يرتفع المعيار تلقائياً إلى A+ فقط (>= 88) لحماية المحفظة
AI_SIGNAL_COOLDOWN_SEC = 600
AI_MIN_PRICE = 1.00                  # تغطية شريحة السنتات الانفجارية ($0.35 - $5.50)
AI_MAX_PRICE = 5.50                  # حصر قناص جيميناي في الأسهم السريعة الخفيفة القابلة للانفجار
AI_MAX_FLOAT = 12_000_000            # فلوت حر مؤكد <= 12M لسرعة عصر وتدوير الأسهم
AI_MAX_FLOAT_UNCONFIRMED = 25_000_000
AI_BASE_SCORE = 42.0                 # أساس النقاط الموزون ليتوافق مع عتبة 75 (A) و 85 (A+)
AI_STOP_MULT_LOW_PX = 0.94           # وقف مرن (-6.0%) لما دون $1.50 لامتصاص السبريد ونفضات الـ VWAP
AI_STOP_MULT_STD = 0.955             # وقف هيكلي مشدود (-4.5%) من $1.50 إلى $5.50
AI_STOP_MULT = AI_STOP_MULT_STD
AI_BREAKEVEN_PCT = 6.5               # تأمين الدخول عند +6.5% لمنع الخنق المبكر
AI_TARGETS_MULT = (1.15, 1.30, 1.60)
AI_MIN_SCORE = 75.0                  # قناص جيميناي v4.6 ملتزم بدرجة A (75+) و A+ (85+)
AI_STALE_EVICT_MINS = 45             # طرد زمني للسهم البارد في السوق الرسمي بعد 45 دقيقة لتدوير المقعد
AI_STALE_MAX_PEAK_PCT = 4.5
AI_STALE_EXIT_CHG_PCT = -0.8


def get_ai_stop_mult(ref_price):
    """تحديد معامل الوقف المرن لقناص جيميناي v4.5 حسب الشريحة السعرية (-6.0% تحت $1.50 و-4.5% من $1.50 فأعلى)"""
    return AI_STOP_MULT_LOW_PX if (0 < float(ref_price or 0.0) < 1.50) else AI_STOP_MULT_STD

DEFAULT_WATCHED_DEBUTS = set()       # تصفير رموز المراقبة المسبقة لبداية أسبوع نظيفة (تُقرأ من WATCH_TICKERS عند الحاجة)

# مصدر الحقيقة الموحد لشرائح السبريد والانزلاق ذهاباً وإياباً (يُصدَّر في data.json ليقرأه الموقع ومحضر السبت)
SLIPPAGE_MODEL_CONFIG = {
    "under_1_usd_pct": 1.6,
    "from_1_to_3_usd_pct": 0.9,
    "above_3_usd_pct": 0.5,
}


def estimate_roundtrip_slippage_pct(ref_price):
    """حساب تقدير السبريد والانزلاق الواقعي ذهاباً وإياباً من مصدر حقيقة واحد"""
    px = float(ref_price or 1.5)
    if 0.0 < px < 1.0:
        return float(SLIPPAGE_MODEL_CONFIG["under_1_usd_pct"])
    if px <= 3.0:
        return float(SLIPPAGE_MODEL_CONFIG["from_1_to_3_usd_pct"])
    return float(SLIPPAGE_MODEL_CONFIG["above_3_usd_pct"])


_SECRET_QUERY_RE = re.compile(
    r"(?i)((?:api[_-]?key|auth|token|access[_-]?token|secret|password)=)([^&\s'\"<>]+)"
)
_SECRET_TG_BOT_RE = re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}")
_SECRET_PAT_RE = re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|gho_[A-Za-z0-9]{20,})\b")
_SECRET_BEARER_RE = re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9._\-]{16,})")


def redact_secrets(text, extra_secrets=()):
    """تطهير السجلات ورسائل الأعطال من أي مفاتيح API أو توكنات مسرّبة داخل الروابط"""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""
    s = _SECRET_QUERY_RE.sub(r"\1[REDACTED]", s)
    s = _SECRET_TG_BOT_RE.sub("bot[REDACTED]", s)
    s = _SECRET_PAT_RE.sub("[REDACTED_PAT]", s)
    s = _SECRET_BEARER_RE.sub(r"\1[REDACTED]", s)
    for raw_sec in (POLYGON_KEY, FINVIZ_KEY, *tuple(extra_secrets or ())):
        if raw_sec and len(str(raw_sec)) >= 8 and str(raw_sec) in s:
            s = s.replace(str(raw_sec), "[REDACTED]")
    return s


_HTTP_LOCAL = threading.local()
_CACHE_LOCK = threading.RLock()
RETRYABLE_HTTP_CODES = {429, 502, 503, 504}

FLOAT_TTL_SEC = 86400               # 24 ساعة كحد أقصى للفلوت (ويُصفّر فوراً عند أي إفصاح تخفيف SEC)
SHARES_OUT_TTL_SEC = 86400          # 24 ساعة لعدد الأسهم القائمة (Shares Outstanding)
MCAP_FALLBACK_TTL_SEC = 3600        # ساعة واحدة للقيمة السوقية الاحتياطية عند غياب عدد الأسهم
SECTOR_TTL_SEC = 7 * 86400          # 7 أيام للقطاع والصناعة
SEC_FILING_CLEAN_TTL_SEC = 7200     # ساعتان للفحص المؤكد النظيف (HTTP 200)
SEC_FILING_ERR_RETRY_SEC = 300      # 5 دقائق لإعادة فحص SEC عند خطأ الشبكة العابر

FLOAT_CACHE = {}
FLOAT_CACHE_TS = {}
REAL_FLOAT_CONFIRMED = set()
SHARES_OUT_CACHE = {}               # {SYM: {"shares": float, "ts": float}}
MCAP_CACHE = {}
MCAP_CACHE_TS = {}
SECTOR_CACHE = {}                   # {SYM: {"sector": str, "industry": str, "ts": float}}
EXCHANGE_CACHE = {}
_FV_EXCH_DIR_TS = 0.0
TAPE_RING_BUFFER = {}
_CYCLE_VELOCITY_CACHE = {}
_DAILY_DF_MEM_CACHE = {}
_WARNED_CALENDAR_YEARS = set()
_LAST_USER_QUALIFIED_POOL = []
_INTRADAY_5M_CACHE = {}
_YF_BATCH_5M_PREFETCH = {}
_INTRADAY_1M_CACHE = {}
_TV_CROWD_METRICS_CACHE = {}
_LAST_UNIVERSE_CTX = {}
_LAST_GEMINI_REFERENCE = {}
_NEWS_CYCLE_CACHE = {}
_SEC_FILING_TS = {}
_SEC_CIK_LOADED_TS = 0.0
_SEC_CIK_FAIL_TS = 0.0


def _get_thread_http_session():
    sess = getattr(_HTTP_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=24, max_retries=0)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _HTTP_LOCAL.session = sess
    return sess


def http_request(method, url, *, timeout=8.0, max_retries=1, backoff_sec=0.6, **kwargs):
    """طبقة طلبات HTTP موحدة بمهلة (اتصال <=3.5ث، قراءة محدودة) وإعادة محاولة واحدة سريعة تحترم دورة الـ 60 ثانية"""
    read_t = max(2.5, min(float(timeout or 8.0), 18.0))
    timeout_pair = (min(3.5, read_t), read_t)
    sess = _get_thread_http_session()
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            resp = sess.request(method, url, timeout=timeout_pair, **kwargs)
            if resp.status_code in RETRYABLE_HTTP_CODES and attempt < max_retries:
                ra_raw = resp.headers.get("Retry-After")
                try:
                    ra_val = float(ra_raw) if ra_raw else 0.0
                except Exception:
                    ra_val = 0.0
                wait_s = min(ra_val, 1.5) if ra_val > 0 else backoff_sec
                time.sleep(wait_s)
                continue
            return resp
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(backoff_sec)
                continue
            raise
    if last_exc:
        raise last_exc
_TV_RUNTIME_STATUS = {"ok": False, "modes": set(), "last_ok_ts": 0.0}
_SOURCE_HEALTH_LOCK = threading.Lock()
_SOURCE_HEALTH = {}
_LAST_DAILY_ARCHIVE_TS = 0.0
HARD_DISQUALIFIED_SYMS = set()
IPO_TODAY_SYMS = set()
POLYGON_CONFIRMED_IPO_SYMS = set()
TODAY_IPO_META = {}
TODAY_IPO_WATCH_LIST = []
SEC_CIK_MAP = {}
SEC_CIK_LOADED = False
SEC_FILING_CACHE = {}
TICKER_MEMORY_MAP = {}
IWM_REGIME_SCORE = 0.0
IBKR_SHORT_MAP = {}
IBKR_LOADED = False
_IBKR_LAST_LOAD_TS = 0.0
_LAST_FINVIZ_TS = 0.0


# التقويم الرسمي لعطلات وإغلاقات السوق الأمريكي المبكرة (NYSE / Nasdaq 2026-2028)
MAX_CALENDAR_YEAR = 2028
US_MARKET_HOLIDAYS = {
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    # 2028
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19",
    "2028-07-04", "2028-09-04", "2028-11-23", "2028-12-25",
}

# أيام الإغلاق المبكر الرسمية: السوق الرسمي يغلق 1:00 ظهراً NY (780د)، والأفتر-آورز يغلق 5:00 مساءً NY (1020د)
US_MARKET_EARLY_CLOSES = {
    "2026-11-27", "2026-12-24",
    "2027-11-26",
    "2028-07-03", "2028-11-24",
}


def get_ny_market_schedule(ny_dt=None):
    """إرجاع جدول عمل السوق الأمريكي لأي تاريخ مع تنبيه تلقائي إذا تجاوز التاريخ سقف التقويم المدمج"""
    if isinstance(ny_dt, str) and len(ny_dt) >= 10:
        try:
            dt = datetime.strptime(ny_dt[:10], "%Y-%m-%d").replace(tzinfo=NY_TZ)
        except Exception:
            dt = datetime.now(NY_TZ)
    elif ny_dt is not None and getattr(ny_dt, "tzinfo", None):
        dt = ny_dt.astimezone(NY_TZ)
    elif isinstance(ny_dt, datetime):
        dt = ny_dt.replace(tzinfo=NY_TZ)
    else:
        dt = datetime.now(NY_TZ)

    if dt.year > MAX_CALENDAR_YEAR and dt.year not in _WARNED_CALENDAR_YEARS:
        _WARNED_CALENDAR_YEARS.add(dt.year)
        print(f"[CALENDAR WARNING] Year {dt.year} exceeds built-in US_MARKET_HOLIDAYS ({MAX_CALENDAR_YEAR}) — please update holiday list!")

    ymd = dt.strftime("%Y-%m-%d")
    is_weekend = dt.weekday() >= 5
    is_holiday = ymd in US_MARKET_HOLIDAYS
    is_early = (not is_weekend) and (not is_holiday) and (ymd in US_MARKET_EARLY_CLOSES)
    reg_close = 780 if is_early else 960
    after_close = 1020 if is_early else 1200
    return {
        "ny_date": ymd,
        "is_weekend": is_weekend,
        "is_holiday": is_holiday,
        "is_closed_day": bool(is_weekend or is_holiday),
        "is_early_close": is_early,
        "pre_open_mins": 240,
        "reg_open_mins": 570,
        "reg_close_mins": reg_close,
        "after_close_mins": after_close,
    }


def _filter_bars_for_session(bars, sess_code):
    """فلترة الشموع اللحظية (1د أو 5د) حسب الجلسة مع احترام أيام الإغلاق المبكر (1:00 ظهراً NY)"""
    if not bars or sess_code not in ("pre", "regular", "after"):
        return list(bars or [])
    out = []
    for b in bars:
        dt = b["dt_ny"]
        m = dt.hour * 60 + dt.minute
        reg_c = get_ny_market_schedule(dt)["reg_close_mins"]
        if sess_code == "pre" and m < 570:
            out.append(b)
        elif sess_code == "regular" and 570 <= m < reg_c:
            out.append(b)
        elif sess_code == "after" and m >= reg_c:
            out.append(b)
    return out


def normalize_exchange(raw_exch, symbol=None, default=""):
    """توحيد رمز البورصة بدقة لـ TradingView بدون خلط BATS/CBOE مع AMEX وبدون افتراض NASDAQ عند غياب المعلومة"""
    ex = str(raw_exch or "").strip().upper()
    parsed = ""
    if ex:
        if "BATS" in ex or ex == "BTS":
            parsed = "BATS"
        elif any(k in ex for k in ("CBOE", "XCBO", "BZX")):
            parsed = "CBOE"
        elif any(k in ex for k in ("ARCA", "ARCX", "PCX")):
            parsed = "NYSEARCA"
        elif any(k in ex for k in ("AMEX", "XASE", "NYSEAMERICAN", "AMERICAN")) or ex == "ASE":
            parsed = "AMEX"
        elif any(k in ex for k in ("NASDAQ", "XNAS", "NMS", "NGM", "NCM", "NASD")) or ex == "NAS":
            parsed = "NASDAQ"
        elif any(k in ex for k in ("NYSE", "XNYS", "NYQ")) or ex == "NYS":
            parsed = "NYSE"

    sym_u = str(symbol or "").strip().upper()
    if parsed:
        if sym_u:
            EXCHANGE_CACHE[sym_u] = parsed
        return parsed
    if sym_u and sym_u in EXCHANGE_CACHE:
        return EXCHANGE_CACHE[sym_u]
    return default


def cache_exchange(symbol, raw_exch):
    """حفظ البورصة الحقيقية للسهم متى وردت من مصدر موثوق (TradingView / Polygon MIC / Yahoo)"""
    if not symbol or not raw_exch:
        return ""
    return normalize_exchange(raw_exch, symbol=symbol, default="")


def is_dead_zone_for_new_intraday(session_code, ny_mins, ny_dt=None):
    """منع فتح صفقات لحظية جديدة آخر 25 دقيقة من الرسمي وبعد 75 دقيقة من بداية الأفتر (مع احترام الإغلاق المبكر)"""
    sched = get_ny_market_schedule(ny_dt)
    reg_close = sched["reg_close_mins"]
    if session_code == "regular" and ny_mins >= (reg_close - 25):
        return True
    if session_code == "after" and ny_mins >= min(sched["after_close_mins"], reg_close + 75):
        return True
    return False


BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9"
}

POSITIVE_WORDS = [
    "surge", "surges", "soar", "soars", "jump", "jumps", "rally", "rallies", "gain", "gains",
    "beat", "beats", "tops", "top", "upgrade", "upgrades", "buy", "bullish", "approval", "approved",
    "fda", "contract", "deal", "partnership", "growth", "record", "profit", "profits", "raises",
    "higher", "breakout", "strong", "positive", "wins", "win", "awarded", "launches", "launch",
    "expands", "expand", "dividend", "buyback", "outperform", "upside", "boost", "boosts",
    "exceeds", "acquire", "acquires", "acquisition", "completes", "completed", "adds", "added"
]

NEGATIVE_WORDS = [
    "drop", "drops", "plunge", "plunges", "fall", "falls", "slump", "slumps", "miss", "misses",
    "downgrade", "downgrades", "sell", "bearish", "offering", "dilution", "investigation",
    "lawsuit", "delisting", "delist", "bankruptcy", "loss", "losses", "decline", "declines",
    "cut", "cuts", "lower", "weak", "warns", "warning", "delay", "delays", "rejected", "rejects",
    "halts", "halt", "recall", "resigns", "layoffs", "reverse split", "default", "sinks", "tumbles"
]


def now_ksa():
    return datetime.now(KSA_TZ)


MAX_MARKET_CAP_SMALL = 300_000_000.0
MIN_SIGNAL_COOLDOWN_SEC = 600


def is_opening_bell_chaos(session_code, ny_mins=None):
    """درع حماية أول 10 دقائق من جرس الافتتاح الرسمي (9:30 - 9:40 AM NY)"""
    if session_code != "regular":
        return False
    if ny_mins is None:
        ny_now = datetime.now(NY_TZ)
        ny_mins = ny_now.hour * 60 + ny_now.minute
    return 570 <= ny_mins < 580


def _filters_v6():
    """استيراد متأخر لأن filters_v6 يستورد scanner؛ والتسجيل يمنع نسخة ثانية عند التشغيل بـ python scanner.py"""
    import sys
    sys.modules.setdefault("scanner", sys.modules[__name__])
    import filters_v6
    return filters_v6


def user_trades_left_today(history, ny_today_str):
    """كم صفقة جديدة بقيت للمستخدم اليوم ضمن السقف اليومي"""
    used = sum(1 for h in (history or []) if (h.get("ny_date") or h.get("date")) == ny_today_str)
    return max(0, MAX_USER_TRADES_PER_DAY - used)


def get_max_concurrent_open(session_code, book_mode="user"):
    """الحد الأقصى للمقاعد المفتوحة المتزامنة (مقاعد دوّارة)"""
    if book_mode == "ai":
        return 3 if session_code == "regular" else (1 if session_code in ("pre", "after") else 0)
    if session_code == "pre":
        return 2
    if session_code == "regular":
        return 5
    if session_code == "after":
        return 1
    return 0


def get_session_min_score(session_code):
    if session_code == "pre":
        return MIN_SELECT_SCORE_PRE
    if session_code == "after":
        return MIN_SELECT_SCORE_AFTER
    return MIN_SELECT_SCORE_REG


def calc_pace_adjusted_rvol(curr_vol, avg_v10, rvol_hint=None, scode="regular", ny_now=None):
    """حساب السيولة النسبية الموزونة بوقت الجلسة مع مراعاة طول الجلسة الفعلي في أيام الإغلاق المبكر (210د بدل 390د)"""
    dt_ny = ny_now or datetime.now(NY_TZ)
    sched = get_ny_market_schedule(dt_ny)
    ny_mins = dt_ny.hour * 60 + dt_ny.minute
    if scode == "pre":
        day_frac = max(0.08, min(0.25, (ny_mins - 240) / 1320.0))
    elif scode == "after":
        day_frac = 0.18
    elif scode == "regular":
        reg_len = max(float(sched["reg_close_mins"] - 570), 60.0)
        day_frac = max(0.18, min(1.0, (ny_mins - 570) / reg_len))
    else:
        day_frac = 1.0
    if avg_v10 and avg_v10 > 0:
        expected_vol = max(avg_v10 * day_frac, 12_000.0)
        pace_rv = curr_vol / expected_vol
        raw_rv = curr_vol / avg_v10
        return round(max(pace_rv, raw_rv, float(rvol_hint or 0.0)), 2)
    return round(float(rvol_hint or 1.5), 2)


def get_market_session(ny_now=None):
    """تحديد جلسة السوق الأمريكي بدقة مع مراعاة العطلات الرسمية والإغلاق المبكر (مثل 24 و 25 ديسمبر)"""
    dt_ny = ny_now or datetime.now(NY_TZ)
    mins = dt_ny.hour * 60 + dt_ny.minute
    sched = get_ny_market_schedule(dt_ny)
    early_note = " • إغلاق مبكر 1:00م NY" if sched["is_early_close"] else ""

    if not sched["is_closed_day"] and 240 <= mins < 570:
        return {
            "code": "pre",
            "label": f"بري-ماركت (Pre-Market{early_note})",
            "min_spike_pct": 4.5,
            "min_spike_vol": 45_000,
            "min_reg_vol": 65_000,
            "min_rvol": 2.2,
            "min_score": MIN_SELECT_SCORE_PRE,
            "max_total": 2,
            "max_momentum": 2,
            "max_pivot": 2,
            "max_spark": 2,
            "schedule": sched,
        }
    elif not sched["is_closed_day"] and 570 <= mins < sched["reg_close_mins"]:
        return {
            "code": "regular",
            "label": f"السوق الرسمي (Regular{early_note})",
            "min_spike_pct": 4.2,
            "min_spike_vol": 90_000,
            "min_reg_vol": 110_000,
            "min_rvol": 2.2,
            "min_score": MIN_SELECT_SCORE_REG,
            "max_total": 5,
            "max_momentum": 4,
            "max_pivot": 2,
            "max_spark": 3,
            "schedule": sched,
        }
    elif not sched["is_closed_day"] and sched["reg_close_mins"] <= mins < sched["after_close_mins"]:
        return {
            "code": "after",
            "label": f"أفتر-آورز (After-Hours{early_note})",
            "min_spike_pct": 6.0,
            "min_spike_vol": 55_000,
            "min_reg_vol": 80_000,
            "min_rvol": 2.5,
            "min_score": MIN_SELECT_SCORE_AFTER,
            "max_total": 1,
            "max_momentum": 1,
            "max_pivot": 2,
            "max_spark": 1,
            "schedule": sched,
        }
    else:
        closed_reason = "عطلة رسمية للسوق الأمريكي" if sched["is_holiday"] else "إعداد للجلسة القادمة"
        return {
            "code": "closed",
            "label": f"السوق مغلق ({closed_reason})",
            "min_spike_pct": 5.5,
            "min_spike_vol": 110_000,
            "min_reg_vol": 140_000,
            "min_rvol": 2.3,
            "min_score": MIN_SELECT_SCORE_REG,
            "max_total": 5,
            "max_momentum": 3,
            "max_pivot": 2,
            "max_spark": 3,
            "schedule": sched,
        }


def is_clean_common_ticker(sym):
    """التحقق من أن الرمز سهم عادي وليس Warrant أو Rights أو Preferred"""
    if not sym:
        return False
    s = str(sym).strip().upper()
    if not s or len(s) > 5 or "." in s or "^" in s or "/" in s or "-" in s:
        return False
    # استبعاد رموز الوارنت والحقوق التي تنتهي عادةً بـ W أو R أو U وتكون من 5 حروف (مع استثناء الأسهم المعروفة مثل SKILL)
    if len(s) == 5 and s.endswith(("W", "R", "U")) and s not in ("SKILL", "GOOGL", "INTEL"):
        return False
    return True


def format_shares(num):
    if num is None or num < 0:
        return "—"
    if num == 0:
        return "0"
    if num >= 1e9:
        return f"{num / 1e9:.2f}B"
    if num >= 1e6:
        return f"{num / 1e6:.2f}M"
    if num >= 1e3:
        return f"{num / 1e3:.0f}K"
    return str(int(num))


def parse_shares_str(s):
    if not s or s == "—":
        return None
    s = str(s).strip().upper().replace(",", "")
    try:
        if s.endswith("B"):
            return float(s[:-1]) * 1e9
        if s.endswith("M"):
            return float(s[:-1]) * 1e6
        if s.endswith("K"):
            return float(s[:-1]) * 1e3
        return float(s)
    except Exception:
        return None


def parse_num(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("$", "").replace("%", "").replace(",", "")
    if not s or s.upper() in ("N/A", "NA", "NONE", "—", "-"):
        return None
    try:
        return float(s)
    except Exception:
        return None


def parse_finviz_large_num(val, default_mult=1e6):
    """قراءة أرقام Finviz سواء كانت بلاحقة (M/B/K) أو خام بالملايين كما في تصدير CSV"""
    if val is None:
        return None
    s = str(val).strip().upper().replace("$", "").replace(",", "")
    if not s or s in ("-", "—", "N/A", "NA"):
        return None
    try:
        if s.endswith("B"):
            return float(s[:-1]) * 1e9
        if s.endswith("M"):
            return float(s[:-1]) * 1e6
        if s.endswith("K"):
            return float(s[:-1]) * 1e3
        num = float(s)
        if num <= 0:
            return None
        if num < 100_000 and default_mult > 1:
            return num * default_mult
        return num
    except Exception:
        return None



SOURCE_NAMES_ORDER = (
    "finviz_elite", "polygon", "yahoo_yf", "sec_edgar", "ibkr_ftp", "tradingview", "translator"
)


def reset_source_health():
    with _SOURCE_HEALTH_LOCK:
        _SOURCE_HEALTH.clear()
        for k in SOURCE_NAMES_ORDER:
            _SOURCE_HEALTH[k] = {"ok": 0, "err": 0, "last_error": ""}


def bump_source_health(source_name, ok=True, err_msg=""):
    with _SOURCE_HEALTH_LOCK:
        rec = _SOURCE_HEALTH.setdefault(source_name, {"ok": 0, "err": 0, "last_error": ""})
        if ok:
            rec["ok"] = int(rec.get("ok") or 0) + 1
        else:
            rec["err"] = int(rec.get("err") or 0) + 1
            if err_msg:
                rec["last_error"] = redact_secrets(err_msg)[:140]


def get_source_health_summary():
    with _SOURCE_HEALTH_LOCK:
        out = {}
        for k in SOURCE_NAMES_ORDER:
            rec = _SOURCE_HEALTH.get(k) or {"ok": 0, "err": 0, "last_error": ""}
            ok_n = int(rec.get("ok") or 0)
            er_n = int(rec.get("err") or 0)
            if ok_n > 0 and er_n == 0:
                st = "ok"
            elif ok_n > 0 and er_n > 0:
                st = "degraded"
            elif ok_n == 0 and er_n > 0:
                st = "down"
            else:
                st = "idle"
            out[k] = {"status": st, "ok": ok_n, "err": er_n, "last_error": rec.get("last_error") or ""}
        return out


def _tv_post(payload, headers=None, timeout=8):
    """استدعاء موحد لماسح TradingView يسجل نجاح أو فشل المصدر بدقة في عداد الأعطال"""
    try:
        r = http_request("POST", TV_SCAN_URL, json=payload, headers=headers, timeout=timeout)
        if getattr(r, "status_code", 0) == 200:
            bump_source_health("tradingview", ok=True)
        else:
            bump_source_health("tradingview", ok=False, err_msg=f"HTTP {getattr(r, 'status_code', 'err')}")
        return r
    except Exception as e:
        bump_source_health("tradingview", ok=False, err_msg=str(e))
        raise


def polygon_get(path, params=None, timeout=14):
    """الاتصال بواجهة Polygon.io / Massive.com مع التبديل التلقائي بين النطاقين"""
    if not POLYGON_KEY:
        return {}
    q = dict(params or {})
    q["apiKey"] = POLYGON_KEY
    for base in POLYGON_BASES:
        try:
            r = http_request("GET", f"{base}{path}", params=q, headers=BROWSER_HEADERS, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    bump_source_health("polygon", ok=True)
                    return data
            elif r.status_code == 404:
                return {}
            elif r.status_code in (401, 403):
                bump_source_health("polygon", ok=False, err_msg=f"HTTP {r.status_code}")
                return {}
            else:
                bump_source_health("polygon", ok=False, err_msg=f"HTTP {r.status_code}")
        except Exception as e:
            clean_err = redact_secrets(e)
            bump_source_health("polygon", ok=False, err_msg=clean_err)
            print(f"[POLYGON] Error ({base}{path}): {clean_err}")
            continue
    return {}


def finviz_fetch_csv(params, url=FINVIZ_EXPORT_URL, timeout=20):
    """سحب ملف CSV فوري من Finviz Elite باستخدام العروض القياسية المستقرة (v=111/131/141/171)"""
    global _LAST_FINVIZ_TS
    if not FINVIZ_KEY:
        return []
    elapsed = time.time() - _LAST_FINVIZ_TS
    if elapsed < 0.45:
        time.sleep(0.45 - elapsed)

    q = dict(params or {})
    q["auth"] = FINVIZ_KEY
    try:
        r = http_request("GET", url, params=q, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True)
        _LAST_FINVIZ_TS = time.time()
        if r.status_code != 200 or not r.content:
            bump_source_health("finviz_elite", ok=False, err_msg=f"HTTP {r.status_code}")
            print(f"[FINVIZ] HTTP {r.status_code} on export")
            return []
        text = r.content.decode("utf-8-sig", errors="ignore").strip()
        if not text or text.startswith("<!DOCTYPE") or text.startswith("<html"):
            bump_source_health("finviz_elite", ok=False, err_msg="HTML/auth redirect")
            return []
        bump_source_health("finviz_elite", ok=True)
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for raw_row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items() if k}
            if clean:
                rows.append(clean)
        return rows
    except Exception as e:
        clean_err = redact_secrets(e)
        bump_source_health("finviz_elite", ok=False, err_msg=clean_err)
        print(f"[FINVIZ] CSV error: {clean_err}")
        return []


def _fv_pick(row, *candidates):
    for c in candidates:
        if c in row and row[c] != "":
            return row[c]
    lower_map = {k.lower(): v for k, v in row.items()}
    for c in candidates:
        cl = c.lower()
        if cl in lower_map and lower_map[cl] != "":
            return lower_map[cl]
    return ""


def cache_real_float(sym, float_val, is_confirmed_free_float=True, ts=None):
    if not sym or not float_val or float(float_val) <= 0:
        return
    s = sym.strip().upper()
    t_now = float(ts if ts is not None else time.time())
    with _CACHE_LOCK:
        if is_confirmed_free_float or s not in REAL_FLOAT_CONFIRMED:
            FLOAT_CACHE[s] = float(float_val)
            FLOAT_CACHE_TS[s] = t_now
        if is_confirmed_free_float:
            REAL_FLOAT_CONFIRMED.add(s)
            FLOAT_CACHE_TS[s] = t_now


def cache_shares_outstanding(sym, shares_val, ts=None):
    if not sym or not shares_val or float(shares_val) <= 0:
        return
    s = sym.strip().upper()
    with _CACHE_LOCK:
        SHARES_OUT_CACHE[s] = {
            "shares": float(shares_val),
            "ts": float(ts if ts is not None else time.time()),
        }


def cache_fallback_mcap(sym, mcap_val, ts=None):
    if not sym or not mcap_val or float(mcap_val) <= 0:
        return
    s = sym.strip().upper()
    with _CACHE_LOCK:
        MCAP_CACHE[s] = float(mcap_val)
        MCAP_CACHE_TS[s] = float(ts if ts is not None else time.time())


def get_live_market_cap(sym, live_price, fallback_mcap=None, now_t=None):
    """حساب القيمة السوقية لحظياً = السعر الحي × عدد الأسهم القائمة (Shares Outstanding)"""
    s = str(sym or "").strip().upper()
    prc = float(parse_num(live_price) or 0.0)
    t_now = float(now_t if now_t is not None else time.time())
    with _CACHE_LOCK:
        sh_rec = SHARES_OUT_CACHE.get(s)
        if sh_rec and prc > 0 and (t_now - float(sh_rec.get("ts") or 0.0)) <= SHARES_OUT_TTL_SEC:
            sh = float(sh_rec.get("shares") or 0.0)
            if sh > 0:
                return round(prc * sh, 2)
        fb = parse_num(fallback_mcap)
        if fb and float(fb) > 0:
            return float(fb)
        mc_ts = float(MCAP_CACHE_TS.get(s) or 0.0)
        if s in MCAP_CACHE and (mc_ts <= 0 or (t_now - mc_ts) <= MCAP_FALLBACK_TTL_SEC):
            return MCAP_CACHE[s]
    return None


def cache_sector_info(sym, sector="", industry="", ts=None):
    s = str(sym or "").strip().upper()
    sec = str(sector or "").strip()
    ind = str(industry or "").strip()
    if not s or (not sec and (not ind or ind == "غير محدد")):
        return
    with _CACHE_LOCK:
        SECTOR_CACHE[s] = {
            "sector": sec,
            "industry": ind if (ind and ind != "غير محدد") else (sec or "غير محدد"),
            "ts": float(ts if ts is not None else time.time()),
        }


def get_cached_sector_info(sym, now_t=None):
    s = str(sym or "").strip().upper()
    t_now = float(now_t if now_t is not None else time.time())
    with _CACHE_LOCK:
        rec = SECTOR_CACHE.get(s)
        if rec and (t_now - float(rec.get("ts") or 0.0)) <= SECTOR_TTL_SEC:
            return dict(rec)
    return None


def invalidate_dilution_caches(sym):
    """تصفير فوري للفلوت وعدد الأسهم والقيمة السوقية فور رصد إفصاح طرح أو تخفيف في SEC"""
    s = str(sym or "").strip().upper()
    with _CACHE_LOCK:
        FLOAT_CACHE.pop(s, None)
        FLOAT_CACHE_TS.pop(s, None)
        REAL_FLOAT_CONFIRMED.discard(s)
        SHARES_OUT_CACHE.pop(s, None)
        MCAP_CACHE.pop(s, None)
        MCAP_CACHE_TS.pop(s, None)


def prune_expired_caches(now_t=None):
    """تطهير دوري لذاكرة الدايمون الدائم 24/7 لمنع بقاء فلوت أو فحوصات SEC منتهية الصلاحية عبر الأيام"""
    t_now = float(now_t if now_t is not None else time.time())
    with _CACHE_LOCK:
        for k in [s for s, ts in list(FLOAT_CACHE_TS.items()) if (t_now - float(ts or 0.0)) > FLOAT_TTL_SEC]:
            FLOAT_CACHE.pop(k, None)
            FLOAT_CACHE_TS.pop(k, None)
            REAL_FLOAT_CONFIRMED.discard(k)
        for k in list(FLOAT_CACHE.keys()):
            FLOAT_CACHE_TS.setdefault(k, t_now)

        for k in [s for s, r in list(SHARES_OUT_CACHE.items()) if (t_now - float((r or {}).get("ts") or 0.0)) > SHARES_OUT_TTL_SEC]:
            SHARES_OUT_CACHE.pop(k, None)

        for k in [s for s, ts in list(MCAP_CACHE_TS.items()) if (t_now - float(ts or 0.0)) > MCAP_FALLBACK_TTL_SEC]:
            MCAP_CACHE.pop(k, None)
            MCAP_CACHE_TS.pop(k, None)
        for k in list(MCAP_CACHE.keys()):
            MCAP_CACHE_TS.setdefault(k, t_now)

        for k in [s for s, r in list(SECTOR_CACHE.items()) if (t_now - float((r or {}).get("ts") or 0.0)) > SECTOR_TTL_SEC]:
            SECTOR_CACHE.pop(k, None)

        for k in [s for s, ts in list(_SEC_FILING_TS.items()) if (t_now - float(ts or 0.0)) > SEC_FILING_CLEAN_TTL_SEC]:
            SEC_FILING_CACHE.pop(k, None)
            _SEC_FILING_TS.pop(k, None)


def parse_ibkr_usa_text(text):
    mapping = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        if len(parts) < 8:
            continue
        sym = parts[0].strip().upper()
        if not sym:
            continue
        fee_raw = parts[6].strip()
        avail_raw = parts[7].strip().replace(">", "").replace(",", "")
        fee_val = None
        avail_num = None
        try:
            if fee_raw and fee_raw.upper() != "NA":
                fee_val = round(float(fee_raw), 1)
        except Exception:
            pass
        try:
            if avail_raw and avail_raw.upper() != "NA":
                avail_num = int(float(avail_raw))
        except Exception:
            pass
        mapping[sym] = (avail_num, fee_val)
    return mapping


def load_ibkr_short_data():
    global IBKR_SHORT_MAP, IBKR_LOADED, _IBKR_LAST_LOAD_TS
    if IBKR_LOADED and (time.time() - _IBKR_LAST_LOAD_TS) < 1800:
        return
    for host in ("ftp3.interactivebrokers.com", "ftp2.interactivebrokers.com"):
        try:
            ftp = ftplib.FTP(host, timeout=15)
            ftp.login("shortstock", "")
            buf = io.BytesIO()
            ftp.retrbinary("RETR usa.txt", buf.write)
            ftp.quit()
            text = buf.getvalue().decode("utf-8", errors="ignore")
            parsed = parse_ibkr_usa_text(text)
            if len(parsed) > 500:
                IBKR_SHORT_MAP = parsed
                IBKR_LOADED = True
                _IBKR_LAST_LOAD_TS = time.time()
                bump_source_health("ibkr_ftp", ok=True)
                print(f"[IBKR] Loaded short data for {len(parsed)} tickers")
                return
        except Exception as e:
            bump_source_health("ibkr_ftp", ok=False, err_msg=str(e))
            print(f"[IBKR] FTP ({host}) error: {e}")
            continue


def get_short_info(symbol, ce_exch="nasdaq"):
    if not symbol or symbol == "N/A":
        return {"short_avail": "—", "short_avail_num": None, "borrow_fee": "—", "borrow_fee_num": None}

    if not IBKR_LOADED:
        load_ibkr_short_data()

    sym_u = symbol.upper()
    if IBKR_LOADED:
        if sym_u in IBKR_SHORT_MAP:
            avail_num, fee_val = IBKR_SHORT_MAP[sym_u]
            return {
                "short_avail": format_shares(avail_num) if avail_num is not None else "0",
                "short_avail_num": avail_num if avail_num is not None else 0,
                "borrow_fee": f"{fee_val}%" if fee_val is not None else "—",
                "borrow_fee_num": fee_val
            }
        else:
            return {
                "short_avail": "0",
                "short_avail_num": 0,
                "borrow_fee": "—",
                "borrow_fee_num": None
            }

    return {"short_avail": "—", "short_avail_num": None, "borrow_fee": "—", "borrow_fee_num": None}


def load_daily_cache(filepath=DAILY_CACHE_FILE):
    """استعادة الكاش الذكي من القرص مع احترام TTL الفعلي لكل نوع بيانات (فلوت 24س، عدد الأسهم 24س، القطاع 7 أيام)"""
    global SEC_CIK_MAP, SEC_CIK_LOADED, _SEC_CIK_LOADED_TS, IBKR_SHORT_MAP, IBKR_LOADED, _IBKR_LAST_LOAD_TS, _FV_EXCH_DIR_TS
    if not os.path.exists(filepath):
        return
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            c = json.load(f)
        if not isinstance(c, dict):
            return
        now_t = time.time()
        ny_today = datetime.now(NY_TZ).strftime("%Y-%m-%d")
        saved_ts_default = float(c.get("saved_ts") or now_t)

        cik_ts = float(c.get("sec_cik_ts") or 0.0)
        cik_map = c.get("sec_cik_map") or {}
        if len(cik_map) > 100 and (now_t - cik_ts) < 86400:
            SEC_CIK_MAP.update(cik_map)
            SEC_CIK_LOADED = True
            _SEC_CIK_LOADED_TS = cik_ts

        ibkr_ts = float(c.get("ibkr_ts") or 0.0)
        ibkr_raw = c.get("ibkr_short_map") or {}
        if len(ibkr_raw) > 500 and (now_t - ibkr_ts) < 1800:
            IBKR_SHORT_MAP = {k: (v[0], v[1]) for k, v in ibkr_raw.items() if isinstance(v, (list, tuple)) and len(v) == 2}
            IBKR_LOADED = True
            _IBKR_LAST_LOAD_TS = ibkr_ts

        for sym_ex, val_ex in (c.get("exchange_cache") or {}).items():
            cache_exchange(sym_ex, val_ex)
        _FV_EXCH_DIR_TS = float(c.get("fv_exch_dir_ts") or 0.0)

        # القطاع والصناعة: صلاحية أسبوع كامل عبر الأيام
        for sym_sec, sec_rec in (c.get("sector_cache") or {}).items():
            if isinstance(sec_rec, dict):
                s_ts = float(sec_rec.get("ts") or saved_ts_default)
                if (now_t - s_ts) <= SECTOR_TTL_SEC:
                    cache_sector_info(sym_sec, sec_rec.get("sector", ""), sec_rec.get("industry", ""), ts=s_ts)

        # عدد الأسهم القائمة (Shares Outstanding): صلاحية 24 ساعة لحساب القيمة السوقية لحظياً
        for sym_sh, sh_rec in (c.get("shares_out_cache") or {}).items():
            if isinstance(sh_rec, dict):
                sh_val = parse_num(sh_rec.get("shares"))
                sh_ts = float(sh_rec.get("ts") or saved_ts_default)
                if sh_val and sh_val > 0 and (now_t - sh_ts) <= SHARES_OUT_TTL_SEC:
                    cache_shares_outstanding(sym_sh, sh_val, ts=sh_ts)

        # الفلوت الحر: صلاحية يوم واحد كحد أقصى (FLOAT_TTL_SEC = 86400s)
        confirmed_set = set(c.get("real_float_confirmed") or [])
        flt_ts_map = c.get("float_cache_ts") or {}
        same_ny_day = (c.get("ny_date") == ny_today)
        for sym_k, f_val in (c.get("float_cache") or {}).items():
            val_n = parse_num(f_val)
            f_ts = float(flt_ts_map.get(sym_k) or (saved_ts_default if same_ny_day else 0.0))
            if val_n and val_n > 0 and f_ts > 0 and (now_t - f_ts) <= FLOAT_TTL_SEC:
                cache_real_float(sym_k, val_n, is_confirmed_free_float=(sym_k in confirmed_set), ts=f_ts)

        # القيمة السوقية الاحتياطية عند غياب Shares Outstanding (صلاحية ساعة واحدة)
        mcap_ts_map = c.get("mcap_cache_ts") or {}
        for sym_k, m_val in (c.get("mcap_cache") or {}).items():
            mv = parse_num(m_val)
            m_ts = float(mcap_ts_map.get(sym_k) or (saved_ts_default if same_ny_day else 0.0))
            if mv and mv > 0 and m_ts > 0 and (now_t - m_ts) <= MCAP_FALLBACK_TTL_SEC:
                cache_fallback_mcap(sym_k, mv, ts=m_ts)

        for sym_k, rec in (c.get("sec_filing_cache") or {}).items():
            if isinstance(rec, dict) and (now_t - float(rec.get("ts") or 0.0)) <= SEC_FILING_CLEAN_TTL_SEC:
                with _CACHE_LOCK:
                    SEC_FILING_CACHE[sym_k] = rec.get("form")
                    _SEC_FILING_TS[sym_k] = float(rec.get("ts") or now_t)

        if same_ny_day:
            raw_ring = c.get("tape_ring_buffer") or {}
            if isinstance(raw_ring, dict):
                for sym_k, snaps in raw_ring.items():
                    if not isinstance(snaps, list):
                        continue
                    valid_snaps = [
                        sp for sp in snaps
                        if isinstance(sp, dict)
                        and sp.get("ny_date") == ny_today
                        and (now_t - float(sp.get("ts") or 0.0)) <= 1500
                    ]
                    if valid_snaps:
                        TAPE_RING_BUFFER[str(sym_k).upper()] = valid_snaps[-20:]
    except Exception as e:
        print(f"[DAILY CACHE] Load skipped: {e}")


def save_daily_cache(filepath=DAILY_CACHE_FILE):
    """حفظ الكاش اليومي والأسبوعي ذرياً على القرص عبر atomic_write_json الموحد"""
    try:
        now_t = time.time()
        ny_today = datetime.now(NY_TZ).strftime("%Y-%m-%d")
        prune_expired_caches(now_t=now_t)
        with _CACHE_LOCK:
            sec_cache_ser = {
                k: {"form": v, "ts": _SEC_FILING_TS.get(k, now_t)}
                for k, v in SEC_FILING_CACHE.items()
            }
            payload = {
                "ny_date": ny_today,
                "saved_ts": now_t,
                "sec_cik_ts": _SEC_CIK_LOADED_TS or (now_t if SEC_CIK_MAP else 0.0),
                "sec_cik_map": dict(SEC_CIK_MAP) if len(SEC_CIK_MAP) <= 20000 else {},
                "ibkr_ts": _IBKR_LAST_LOAD_TS,
                "ibkr_short_map": dict(IBKR_SHORT_MAP) if IBKR_LOADED else {},
                "exchange_cache": dict(EXCHANGE_CACHE),
                "fv_exch_dir_ts": _FV_EXCH_DIR_TS,
                "float_cache": dict(FLOAT_CACHE),
                "float_cache_ts": dict(FLOAT_CACHE_TS),
                "shares_out_cache": dict(SHARES_OUT_CACHE),
                "mcap_cache": dict(MCAP_CACHE),
                "mcap_cache_ts": dict(MCAP_CACHE_TS),
                "sector_cache": dict(SECTOR_CACHE),
                "real_float_confirmed": sorted(REAL_FLOAT_CONFIRMED),
                "sec_filing_cache": sec_cache_ser,
                "tape_ring_buffer": {
                    k: v[-20:] for k, v in TAPE_RING_BUFFER.items()
                    if v and (now_t - float(v[-1].get("ts") or 0.0)) <= 1500
                },
            }
        atomic_write_json(filepath, payload, make_backup=False)
    except Exception as e:
        print(f"[DAILY CACHE] Save skipped: {e}")


def prefetch_batch_floats(symbols, mcap_hints=None, price_hints=None):
    """
    سجل الفلوت المُفهرس مسبقاً متعدد المصادر (v4.9):
    1) يسحب الفلوت الحر وOutstanding والقيمة السوقية دفعة واحدة من Finviz Elite (v=131).
    2) يستكمل فوراً أي سهم بلا فلوت مؤكد عبر دفعة TradingView الجماعية (float_shares_outstanding + market_cap_basic + exchange).
    3) يعوّض أي سهم صغير متبقٍ عبر (Market Cap / Price) متى كانت القيمة السوقية <= $80M حتى لا يسقط السهم في بداية زخمه بسبب Float=None.
    """
    if not symbols:
        return
    mcap_h = mcap_hints or {}
    price_h = price_hints or {}
    clean_all = list(dict.fromkeys([
        str(s).strip().upper() for s in symbols if is_clean_common_ticker(s)
    ]))
    if not clean_all:
        return

    for s_m, mv in mcap_h.items():
        mvn = parse_num(mv)
        if mvn and mvn > 0:
            cache_fallback_mcap(s_m, mvn)

    # المرحلة 1: Finviz Elite Batch Ownership (v=131)
    need_fv = [s for s in clean_all if s not in REAL_FLOAT_CONFIRMED and s not in FLOAT_CACHE]
    if FINVIZ_KEY and need_fv:
        for idx in range(0, len(need_fv), 80):
            chunk = ",".join(need_fv[idx:idx + 80])
            rows = finviz_fetch_csv({"v": "131", "t": chunk}, timeout=14)
            for row in rows:
                sym_r = _fv_pick(row, "Ticker", "Symbol").strip().upper()
                if not sym_r:
                    continue
                mc_fv = parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6)
                if mc_fv and mc_fv > 0:
                    cache_fallback_mcap(sym_r, mc_fv)
                flt = parse_finviz_large_num(_fv_pick(row, "Float", "Shares Float"), default_mult=1e6)
                out_sh = parse_finviz_large_num(_fv_pick(row, "Outstanding", "Shares Outstanding"), default_mult=1e6)
                if out_sh and out_sh > 0:
                    cache_shares_outstanding(sym_r, out_sh)
                if flt and flt > 0:
                    cache_real_float(sym_r, flt, is_confirmed_free_float=True)
                elif out_sh and out_sh > 0:
                    cache_real_float(sym_r, out_sh, is_confirmed_free_float=False)

    # المرحلة 2: TradingView Batch Float & Market-Cap Fallback لكل سهم ما زال يفتقد الفلوت الحر المؤكد
    need_tv = [s for s in clean_all if s not in REAL_FLOAT_CONFIRMED]
    if need_tv:
        tv_h = dict(BROWSER_HEADERS)
        tv_h["Content-Type"] = "application/json"
        tv_h["Origin"] = "https://www.tradingview.com"
        for start in range(0, len(need_tv), 50):
            sub_syms = need_tv[start:start + 50]
            pref = []
            for sym_t in sub_syms:
                k_ex = EXCHANGE_CACHE.get(sym_t)
                if k_ex:
                    pref.append(f"{k_ex}:{sym_t}")
                else:
                    pref.extend([f"NASDAQ:{sym_t}", f"NYSE:{sym_t}", f"AMEX:{sym_t}"])
            p_tv = {
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"tickers": pref, "query": {"types": []}},
                "columns": [
                    "name", "float_shares_outstanding", "total_shares_outstanding_fundamental",
                    "market_cap_basic", "close", "exchange"
                ],
                "range": [0, 200]
            }
            try:
                r_tv = _tv_post(p_tv, headers=tv_h, timeout=7)
                if r_tv.status_code == 200:
                    _TV_RUNTIME_STATUS["ok"] = True
                    for row_tv in (r_tv.json() or {}).get("data") or []:
                        d_tv = row_tv.get("d") or []
                        if len(d_tv) < 5:
                            continue
                        sym_u = str(d_tv[0] or "").strip().upper()
                        if not sym_u:
                            continue
                        if len(d_tv) >= 6 and d_tv[5]:
                            cache_exchange(sym_u, d_tv[5])
                        tv_flt = parse_num(d_tv[1])
                        tv_out = parse_num(d_tv[2])
                        tv_mc = parse_num(d_tv[3])
                        tv_c = parse_num(d_tv[4]) or parse_num(price_h.get(sym_u))
                        if tv_out and tv_out > 0:
                            cache_shares_outstanding(sym_u, tv_out)
                        if tv_mc and tv_mc > 0:
                            cache_fallback_mcap(sym_u, tv_mc)
                        if tv_flt and tv_flt > 0:
                            cache_real_float(sym_u, float(tv_flt), is_confirmed_free_float=True)
                        elif sym_u not in FLOAT_CACHE:
                            if tv_out and tv_out > 0:
                                cache_real_float(sym_u, float(tv_out), is_confirmed_free_float=False)
                            elif tv_mc and tv_c and float(tv_c) > 0 and float(tv_mc) <= 80_000_000:
                                cache_real_float(sym_u, float(tv_mc) / float(tv_c), is_confirmed_free_float=False)
            except Exception:
                continue

    # المرحلة 3: تعويض احتياطي عبر القيمة السوقية المحسوبة لحظياً متى غاب الفلوت تماماً وكانت الشركة صغيرة (<= $80M)
    for sym_f in clean_all:
        if sym_f not in FLOAT_CACHE:
            px_v = parse_num(price_h.get(sym_f))
            mc_v = get_live_market_cap(sym_f, px_v, fallback_mcap=mcap_h.get(sym_f))
            if mc_v and px_v and 0 < float(mc_v) <= 80_000_000 and float(px_v) > 0:
                cache_real_float(sym_f, float(mc_v) / float(px_v), is_confirmed_free_float=False)


def calc_float_scaled_min_dvol(base_min_dvol, float_num, price, scode="regular", has_vel_ign=False):
    """
    موازنة عتبة السيولة الدولارية بحجم الفلوت الحر (v4.9):
    تمنع ظلم أسهم السنتات الخفيفة في بداية الزخم (مثلاً سهم $0.55 بفلوت 1.5M قيمته الكلية $825K لا يُعقل اشتراط $380K قبل رصده)،
    مع الإبقاء على السقف الكامل للأسهم المتوسطة والأرضية الصلبة ضد الأسهم الميتة.
    """
    base_dv = float(base_min_dvol or 150_000.0)
    flt = float(float_num or 0.0)
    prc = float(price or 0.0)
    if flt <= 0 or prc <= 0 or flt > 15_000_000:
        return base_dv
    float_mval = flt * prc
    rot_req = 0.055 if has_vel_ign else 0.075
    if scode in ("pre", "after"):
        floor_dv = 38_000.0 if has_vel_ign else 55_000.0
    else:
        floor_dv = 55_000.0 if has_vel_ign else 80_000.0
    return round(min(base_dv, max(floor_dv, float_mval * rot_req)), 2)


def record_and_calc_tape_velocity(symbol, price, curr_vol, float_num=None, sess_code="regular", ny_today_str=None, now_ts=None):
    """
    محرك ذاكرة الـ 60 ثانية وسرعة دوران الفلوت (1m & 3m Float-Rotation Velocity):
    يقارن الفوليوم التراكمي والسعر الحالي بقراءات الدقائق السابقة في TAPE_RING_BUFFER ليلتقط ولادة الزخم من أول دقيقة.
    """
    sym_u = str(symbol or "").strip().upper()
    if not sym_u:
        return {"vel_1m_pct": 0.0, "vel_3m_pct": 0.0, "dvol_1m": 0.0, "dvol_3m": 0.0, "px_chg_1m": 0.0, "px_chg_3m": 0.0, "is_velocity_ignition": False}

    if sym_u in _CYCLE_VELOCITY_CACHE:
        cached_v = dict(_CYCLE_VELOCITY_CACHE[sym_u])
        # إذا توفرت قيمة فلوت أدق لاحقاً في نفس الدورة نعيد حساب النسبة فقط دون تكرار التسجيل
        flt_now = float(float_num or FLOAT_CACHE.get(sym_u) or 0.0)
        if flt_now > 0 and cached_v.get("_norm_vol_1m", 0.0) > 0 and cached_v.get("vel_1m_pct", 0.0) == 0.0:
            cached_v["vel_1m_pct"] = round((cached_v["_norm_vol_1m"] / flt_now) * 100.0, 2)
            cached_v["vel_3m_pct"] = round((cached_v["_norm_vol_3m"] / flt_now) * 100.0, 2)
        return cached_v

    t_now = float(now_ts if now_ts is not None else time.time())
    ny_d = ny_today_str or datetime.now(NY_TZ).strftime("%Y-%m-%d")
    prc = float(price or 0.0)
    vol = max(0.0, float(curr_vol or 0.0))
    flt = float(float_num or FLOAT_CACHE.get(sym_u) or 0.0)

    history_snaps = [
        sp for sp in (TAPE_RING_BUFFER.get(sym_u) or [])
        if sp.get("ny_date") == ny_d
        and sp.get("sess") == sess_code
        and 0.0 <= (t_now - float(sp.get("ts") or 0.0)) <= 1200.0
    ]

    ref_1m = None
    best_1m_diff = 9999.0
    ref_3m = None
    best_3m_diff = 9999.0
    for sp in history_snaps:
        age = t_now - float(sp["ts"])
        if 25.0 <= age <= 155.0 and abs(age - 60.0) < best_1m_diff:
            best_1m_diff = abs(age - 60.0)
            ref_1m = sp
        if 105.0 <= age <= 340.0 and abs(age - 180.0) < best_3m_diff:
            best_3m_diff = abs(age - 180.0)
            ref_3m = sp

    if ref_3m is None and history_snaps:
        oldest = history_snaps[0]
        if (t_now - float(oldest["ts"])) >= 45.0:
            ref_3m = oldest

    norm_vol_1m = 0.0
    px_chg_1m = 0.0
    if ref_1m is not None and vol >= float(ref_1m.get("vol") or 0.0):
        age_1 = max(30.0, t_now - float(ref_1m["ts"]))
        raw_dv1 = max(0.0, vol - float(ref_1m["vol"]))
        norm_vol_1m = raw_dv1 * (60.0 / age_1) if age_1 > 75.0 else raw_dv1
        p_prev1 = float(ref_1m.get("px") or prc)
        if p_prev1 > 0:
            px_chg_1m = ((prc - p_prev1) / p_prev1) * 100.0

    norm_vol_3m = 0.0
    px_chg_3m = 0.0
    if ref_3m is not None and vol >= float(ref_3m.get("vol") or 0.0):
        age_3 = max(60.0, t_now - float(ref_3m["ts"]))
        raw_dv3 = max(0.0, vol - float(ref_3m["vol"]))
        norm_vol_3m = raw_dv3 * (180.0 / age_3) if age_3 > 210.0 else raw_dv3
        p_prev3 = float(ref_3m.get("px") or prc)
        if p_prev3 > 0:
            px_chg_3m = ((prc - p_prev3) / p_prev3) * 100.0

    # مساندة الدقيقة الأولى عند تشغيل السيرفر من مقاييس TradingView الفورية غير المتأخرة
    tv_m = _TV_CROWD_METRICS_CACHE.get(sym_u) or {}
    if norm_vol_1m <= 0 and tv_m and ("delayed" not in str(tv_m.get("update_mode") or "").lower()):
        tv_v1 = float(tv_m.get("vol_1m") or 0.0)
        if tv_v1 > 0:
            norm_vol_1m = tv_v1
            px_chg_1m = float(tv_m.get("chg_1m") or 0.0)

    if norm_vol_3m < norm_vol_1m:
        norm_vol_3m = norm_vol_1m
        if abs(px_chg_3m) < abs(px_chg_1m):
            px_chg_3m = px_chg_1m

    dvol_1m = norm_vol_1m * prc
    dvol_3m = norm_vol_3m * prc
    vel_1m_pct = round((norm_vol_1m / flt) * 100.0, 2) if flt > 0 else 0.0
    vel_3m_pct = round((norm_vol_3m / flt) * 100.0, 2) if flt > 0 else 0.0

    min_1m_dvol_ign = 12_000.0 if sess_code in ("pre", "after") else 18_000.0
    min_3m_dvol_ign = 28_000.0 if sess_code in ("pre", "after") else 45_000.0
    price_pushing = (px_chg_1m >= 0.45) or (px_chg_3m >= 1.15)
    is_vel_ign = bool(
        sess_code != "closed"
        and flt > 0
        and flt <= 12_000_000
        and price_pushing
        and (
            (vel_1m_pct >= 0.80 and dvol_1m >= min_1m_dvol_ign)
            or (vel_3m_pct >= 2.00 and dvol_3m >= min_3m_dvol_ign)
        )
    )

    if sess_code != "closed" and prc > 0 and vol > 0:
        if not history_snaps or (t_now - float(history_snaps[-1]["ts"])) >= 15.0:
            history_snaps.append({"ts": round(t_now, 2), "ny_date": ny_d, "sess": sess_code, "px": round_px(prc), "vol": round(vol)})
        else:
            history_snaps[-1] = {"ts": round(t_now, 2), "ny_date": ny_d, "sess": sess_code, "px": round_px(prc), "vol": round(vol)}
        TAPE_RING_BUFFER[sym_u] = history_snaps[-20:]

    # حساب الفوليوم الفعلي المتدفق خلال آخر 5 دقائق (<= 330ث) وآخر 15 دقيقة (<= 930ث) مباشرة من ذاكرة الـ 60 ثانية
    snaps_5m = [sp for sp in history_snaps if 30.0 <= (t_now - float(sp["ts"])) <= 360.0]
    snaps_15m = [sp for sp in history_snaps if 30.0 <= (t_now - float(sp["ts"])) <= 960.0]
    vol_5m_ring = max(0.0, vol - float(snaps_5m[0]["vol"])) if snaps_5m and vol >= float(snaps_5m[0]["vol"]) else norm_vol_3m
    vol_15m_ring = max(0.0, vol - float(snaps_15m[0]["vol"])) if snaps_15m and vol >= float(snaps_15m[0]["vol"]) else max(vol_5m_ring, norm_vol_3m)

    res = {
        "vel_1m_pct": vel_1m_pct,
        "vel_3m_pct": vel_3m_pct,
        "dvol_1m": round(dvol_1m),
        "dvol_3m": round(dvol_3m),
        "vol_5m_ring": round(vol_5m_ring),
        "dvol_5m_ring": round(vol_5m_ring * prc),
        "vol_15m_ring": round(vol_15m_ring),
        "dvol_15m_ring": round(vol_15m_ring * prc),
        "px_chg_1m": round(px_chg_1m, 2),
        "px_chg_3m": round(px_chg_3m, 2),
        "is_velocity_ignition": is_vel_ign,
        "_norm_vol_1m": norm_vol_1m,
        "_norm_vol_3m": norm_vol_3m,
    }
    _CYCLE_VELOCITY_CACHE[sym_u] = res
    return dict(res)


def fetch_cached_daily_batch(symbols, ttl_sec=2700):
    """
    كاش الذاكرة للشموع اليومية (6 أشهر — صلاحية 45 دقيقة):
    يمنع إعادة تنزيل 6 أشهر لـ 200+ سهم في كل دورة 60 ثانية على السيرفر، ويقتصر على تنزيل الرموز الجديدة فقط!
    """
    clean = list(dict.fromkeys([str(s).strip().upper() for s in (symbols or []) if is_clean_common_ticker(s)]))
    if not clean:
        return {}
    now_t = time.time()
    ny_now = datetime.now(NY_TZ)
    ny_d_str = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    missing = []
    for sym in clean:
        entry = _DAILY_DF_MEM_CACHE.get(sym)
        if not entry:
            missing.append(sym)
            continue
        saved_ts, saved_day, df_cached = entry
        if df_cached is None or df_cached.empty or saved_day != ny_d_str or (now_t - saved_ts) > ttl_sec:
            missing.append(sym)
            continue
        # بعد بدء السوق الرسمي بـ 10 دقائق نضمن تحديث الشمعة اليومية لمرة واحدة لتشمل افتتاح اليوم
        if ny_mins >= 580:
            try:
                last_ts = pd.Timestamp(df_cached.index[-1])
                last_d = last_ts.tz_convert(NY_TZ).date() if last_ts.tzinfo is not None else last_ts.date()
                if last_d != ny_now.date() and (now_t - saved_ts) > 300:
                    missing.append(sym)
            except Exception:
                pass

    if missing:
        single_m = (len(missing) == 1)
        try:
            dl_df = yf.download(
                tickers=missing if not single_m else missing[0],
                period="6mo",
                interval="1d",
                group_by="ticker",
                prepost=False,
                threads=True,
                progress=False
            )
            for sym in missing:
                sub = _extract_yf_ticker_subdf(dl_df, sym, single_mode=single_m, convert_ny_tz=False)
                if sub is not None and not sub.empty:
                    sub_clean = sub.dropna(how="all")
                    if not sub_clean.empty:
                        _DAILY_DF_MEM_CACHE[sym] = (now_t, ny_d_str, sub_clean)
            if dl_df is not None and not getattr(dl_df, "empty", True):
                bump_source_health("yahoo_yf", ok=True)
        except Exception as e:
            bump_source_health("yahoo_yf", ok=False, err_msg=str(e))
            print(f"[YF DAILY CACHE] Download warning ({len(missing)} syms): {e}")

    return {s: _DAILY_DF_MEM_CACHE[s][2] for s in clean if s in _DAILY_DF_MEM_CACHE}


def get_float_num(symbol, fallback_mcap=None, fallback_price=None):
    """جلب الفلوت الحر الحقيقي من كاش Finviz/TradingView، ثم Polygon Free Float API، دون خلطه مع Outstanding"""
    if not symbol or symbol == "N/A":
        return None
    sym = symbol.strip().upper()
    if sym in REAL_FLOAT_CONFIRMED and FLOAT_CACHE.get(sym):
        return FLOAT_CACHE[sym]

    # 1. Polygon / Massive Free Float endpoint (/stocks/vX/float)
    if POLYGON_KEY:
        data = polygon_get("/stocks/vX/float", {"ticker": sym, "limit": 1}, timeout=7)
        results = data.get("results")
        if isinstance(results, list) and results:
            ff = parse_num(results[0].get("free_float"))
            if ff and ff > 0:
                cache_real_float(sym, float(ff), is_confirmed_free_float=True)
                return float(ff)

    # 2. Finviz Elite Ownership view (v=131) single ticker lookup
    if FINVIZ_KEY and sym not in FLOAT_CACHE:
        rows = finviz_fetch_csv({"v": "131", "t": sym}, timeout=9)
        if rows:
            flt = parse_finviz_large_num(_fv_pick(rows[0], "Float", "Shares Float"), default_mult=1e6)
            out_sh = parse_finviz_large_num(_fv_pick(rows[0], "Outstanding", "Shares Outstanding"), default_mult=1e6)
            if out_sh and out_sh > 0:
                cache_shares_outstanding(sym, out_sh)
            if flt and flt > 0:
                cache_real_float(sym, flt, is_confirmed_free_float=True)
                return float(flt)
            elif out_sh and out_sh > 0:
                cache_real_float(sym, out_sh, is_confirmed_free_float=False)

    if sym in FLOAT_CACHE and FLOAT_CACHE[sym] is not None:
        return FLOAT_CACHE[sym]

    # 3. تقدير احتياطي للعرض فقط (لا يُستخدم لإقصاء السهم كفلوت ضخم لأنه يمثل Outstanding)
    est_val = None
    if POLYGON_KEY:
        ov = polygon_get(f"/v3/reference/tickers/{sym}", timeout=7).get("results") or {}
        if ov.get("primary_exchange"):
            cache_exchange(sym, ov.get("primary_exchange"))
        sh_out = parse_num(ov.get("share_class_shares_outstanding") or ov.get("weighted_shares_outstanding"))
        if sh_out and sh_out > 0:
            cache_shares_outstanding(sym, sh_out)
            est_val = float(sh_out)

    if est_val is None and fallback_mcap and fallback_price:
        try:
            mcap = float(fallback_mcap)
            prc = float(fallback_price)
            if mcap > 0 and prc > 0:
                est_val = mcap / prc
        except Exception:
            pass

    # 4. فحص احتياطي عبر TradingView Scanner لجلب float_shares_outstanding أو القيمة السوقية عند غيابها من Snapshot
    if est_val is None:
        try:
            tv_h = dict(BROWSER_HEADERS)
            tv_h["Content-Type"] = "application/json"
            tv_h["Origin"] = "https://www.tradingview.com"
            pref = [f"NASDAQ:{sym}", f"NYSE:{sym}", f"AMEX:{sym}"]
            p_tv = {
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"tickers": pref, "query": {"types": []}},
                "columns": ["name", "float_shares_outstanding", "market_cap_basic", "close", "exchange"],
                "range": [0, 6]
            }
            r_tv = _tv_post(p_tv, headers=tv_h, timeout=6)
            if r_tv.status_code == 200:
                for row_tv in (r_tv.json() or {}).get("data") or []:
                    d_tv = row_tv.get("d") or []
                    if len(d_tv) >= 4 and str(d_tv[0] or "").upper() == sym:
                        if len(d_tv) >= 5 and d_tv[4]:
                            cache_exchange(sym, d_tv[4])
                        tv_flt = parse_num(d_tv[1])
                        tv_mc = parse_num(d_tv[2])
                        tv_c = parse_num(d_tv[3]) or fallback_price
                        if tv_flt and tv_flt > 0:
                            cache_real_float(sym, float(tv_flt), is_confirmed_free_float=True)
                            return float(tv_flt)
                        if tv_mc and tv_c and float(tv_c) > 0:
                            est_val = float(tv_mc) / float(tv_c)
                            break
        except Exception:
            pass

    if est_val:
        cache_real_float(sym, est_val, is_confirmed_free_float=False)
    return est_val


def get_float_shares(symbol, fallback_mcap=None, fallback_price=None):
    return format_shares(get_float_num(symbol, fallback_mcap, fallback_price))


def is_float_allowed(track, float_num, symbol=None, is_ipo_today=False):
    """حظر الأسهم مجهولة الفلوت أو الثقيلة (إغلاق ثغرة VSTS و CABO نهائياً — لا يُعفى من الفلوت المجهول إلا طرح اليوم ipo_today)"""
    sym_u = symbol.upper() if symbol else ""
    is_ipo_now = bool(is_ipo_today or (sym_u and sym_u in IPO_TODAY_SYMS))
    if float_num is None or float_num <= 0:
        return is_ipo_now
    if track == "spark":
        if is_ipo_now:
            if sym_u and sym_u not in REAL_FLOAT_CONFIRMED:
                return float_num <= 50_000_000
            return float_num <= MAX_FLOAT_SPARK_IPO
        if sym_u and sym_u not in REAL_FLOAT_CONFIRMED:
            return float_num <= 12_000_000
        return float_num <= MAX_FLOAT_SPARK

    limit = MAX_FLOAT_PIVOT if track == "pivot" else MAX_FLOAT_MOMENTUM
    if sym_u and sym_u not in REAL_FLOAT_CONFIRMED:
        return float_num <= (limit * 1.35)
    return float_num <= limit


def parse_eps(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "—", "-"):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = re.sub(r"[^0-9.\-]", "", s)
    if not s or s in ("-", "."):
        return None
    try:
        num = float(s)
        return -abs(num) if neg else num
    except Exception:
        return None


def evaluate_earnings_sentiment(eps_forecast, last_year_eps):
    fc = parse_eps(eps_forecast)
    ly = parse_eps(last_year_eps)
    if fc is not None and ly is not None:
        if fc > ly:
            return "positive"
        elif fc < ly:
            return "negative"
        return "neutral"
    if fc is not None:
        if fc > 0:
            return "positive"
        elif fc < 0:
            return "negative"
    return "neutral"


def calc_rsi(series, period=14):
    """حساب RSI (14) بمعادلة Wilder RMA المطابقة تماماً لـ TradingView لمنع القراءات الصفرية الوهمية للأسهم الميتة"""
    if isinstance(series, pd.DataFrame):
        series = series.iloc[:, 0]
    s = pd.Series(series).dropna().astype(float)
    if len(s) <= period:
        return None
    delta = s.diff().iloc[1:]
    gains = delta.clip(lower=0.0).to_numpy()
    losses = (-delta.clip(upper=0.0)).to_numpy()
    avg_gain = float(gains[:period].mean())
    avg_loss = float(losses[:period].mean())
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + float(gains[i])) / period
        avg_loss = (avg_loss * (period - 1) + float(losses[i])) / period
    if avg_loss <= 1e-12:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def calc_macd_bullish(series):
    s = series.dropna()
    if len(s) < 28:
        return False
    try:
        ema12 = s.ewm(span=12, adjust=False).mean()
        ema26 = s.ewm(span=26, adjust=False).mean()
        macd_line = ema12 - ema26
        signal_line = macd_line.ewm(span=9, adjust=False).mean()
        hist = macd_line - signal_line
        tick_up = float(hist.iloc[-1]) > float(hist.iloc[-2])
        bull_cross = float(macd_line.iloc[-1]) > float(signal_line.iloc[-1])
        return tick_up or bull_cross
    except Exception:
        return False


def _extract_yf_ticker_subdf(batch_df, symbol, single_mode=False, convert_ny_tz=False):
    """دالة موحدة لاستخراج وتسطيح جدول OHLCV لسهم واحد من مخرجات yfinance الجماعية أو الفردية"""
    if batch_df is None or batch_df.empty:
        return None
    try:
        if single_mode:
            sub = batch_df
        elif hasattr(batch_df.columns, "levels") and symbol in batch_df.columns.get_level_values(0):
            sub = batch_df[symbol]
        elif hasattr(batch_df.columns, "levels") and sym_in_level(batch_df, symbol, 1):
            sub = batch_df.xs(symbol, axis=1, level=1)
        else:
            return None
        sub = _flatten_ohlcv_df(sub)
        if sub is None or sub.empty:
            return None
        if convert_ny_tz:
            idx_ny = sub.index.tz_localize("UTC").tz_convert(NY_TZ) if sub.index.tz is None else sub.index.tz_convert(NY_TZ)
            sub = sub.copy()
            sub.index = idx_ny
        return sub
    except Exception:
        return None


def extract_daily_context(df, live_price, fallback_prev_close=None, ny_today_date=None):
    """
    معالجة دقيقة للشموع اليومية تمنع إزاحة البري-ماركت:
    قبل افتتاح السوق الرسمي لا تحتوي الشموع اليومية (prepost=False) على شمعة اليوم،
    لذا يكون آخر صف هو إغلاق أمس الحقيقي ولا يُستبدل بل يُلحق به السعر اللحظي لحساب RSI وMA20 بصدق.
    """
    ny_d = ny_today_date or datetime.now(NY_TZ).date()
    prc = float(live_price or 0.0)
    if df is None or df.empty or "Close" not in df:
        p_ref = float(fallback_prev_close or prc or 0.0)
        ser = pd.Series([prc]) if prc > 0 else pd.Series(dtype=float)
        return False, p_ref, ser, prc, prc, 0.0

    close = _safe_series(df, "Close")
    if close.empty:
        p_ref = float(fallback_prev_close or prc or 0.0)
        ser = pd.Series([prc]) if prc > 0 else pd.Series(dtype=float)
        return False, p_ref, ser, prc, prc, 0.0

    open_s = _safe_series(df, "Open") if "Open" in df else close
    high_s = _safe_series(df, "High") if "High" in df else close

    try:
        last_ts = pd.Timestamp(df.index[-1])
        last_d = last_ts.tz_convert(NY_TZ).date() if last_ts.tzinfo is not None else last_ts.date()
        has_today_bar = (last_d == ny_d)
    except Exception:
        has_today_bar = False

    if has_today_bar:
        prev_c = float(close.iloc[-2]) if len(close) >= 2 else float(fallback_prev_close or close.iloc[-1])
        close_live = close.copy()
        if prc > 0:
            close_live.iloc[-1] = prc
        today_open = float(open_s.iloc[-1]) if not open_s.empty else prev_c
        daily_high_now = max(float(high_s.iloc[-1]), prc) if not high_s.empty else prc
        ref_idx = -4
    else:
        prev_c = float(close.iloc[-1])
        close_live = pd.concat([close, pd.Series([prc])], ignore_index=True) if prc > 0 else close.copy()
        today_open = prc if prc > 0 else prev_c
        daily_high_now = prc if prc > 0 else prev_c
        ref_idx = -3

    runup_3d = 0.0
    if len(close) >= abs(ref_idx) and float(close.iloc[ref_idx]) > 0 and prc > 0:
        runup_3d = ((prc - float(close.iloc[ref_idx])) / float(close.iloc[ref_idx])) * 100.0

    return has_today_bar, prev_c, close_live, today_open, daily_high_now, runup_3d


def _flatten_ohlcv_df(sub):
    """تسطيح أعمدة yfinance MultiIndex إلى أعمدة أحادية نظيفة لمنع أخطاء pandas الحديثة في الفحص الفردي والجماعي"""
    if sub is None or sub.empty:
        return sub
    if isinstance(sub.columns, pd.MultiIndex):
        flat = {}
        for col_name in ("Open", "High", "Low", "Close", "Volume"):
            if col_name in sub.columns.get_level_values(0):
                s_col = sub[col_name]
            elif col_name in sub.columns.get_level_values(-1):
                s_col = sub.xs(col_name, axis=1, level=-1)
            else:
                continue
            if isinstance(s_col, pd.DataFrame):
                s_col = s_col.iloc[:, 0]
            flat[col_name] = s_col
        if flat:
            sub = pd.DataFrame(flat, index=sub.index)
    return sub


def calc_vwap(df):
    if df is None or df.empty:
        return None
    try:
        df = _flatten_ohlcv_df(df)
        sub = df.tail(5).dropna(subset=["High", "Low", "Close", "Volume"])
        if sub.empty:
            return None
        tp = (sub["High"] + sub["Low"] + sub["Close"]) / 3.0
        vol = sub["Volume"]
        total_vol = float(vol.sum())
        if total_vol <= 0:
            return None
        return round_px(float((tp * vol).sum()) / total_vol)
    except Exception:
        return None


def fetch_polygon_intraday_5m(symbol, from_date, to_date):
    """سحب شموع 5 دقائق من Polygon / Massive شاملة البري-ماركت والأفتر-آورز"""
    if not POLYGON_KEY or not symbol:
        return []
    path = f"/v2/aggs/ticker/{symbol}/range/5/minute/{from_date}/{to_date}"
    data = polygon_get(path, {"adjusted": "true", "sort": "asc", "limit": 5000}, timeout=12)
    results = data.get("results") or []
    candles = []
    for row in results:
        if not isinstance(row, dict) or not row.get("t"):
            continue
        c = parse_num(row.get("c"))
        h = parse_num(row.get("h"))
        l = parse_num(row.get("l"))
        o = parse_num(row.get("o"))
        v = parse_num(row.get("v")) or 0.0
        vw = parse_num(row.get("vw"))
        n_tr = parse_num(row.get("n"))
        if c is None or h is None or l is None:
            continue
        dt_ny = datetime.fromtimestamp(float(row["t"]) / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        candles.append({
            "dt_ny": dt_ny,
            "date": dt_ny.strftime("%Y-%m-%d %H:%M:%S"),
            "open": o if o is not None else c,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
            "vw": vw,
            "trades": int(n_tr) if (n_tr is not None and n_tr >= 0) else None
        })
    return candles


def fetch_polygon_daily_df(symbol, days_back=195):
    """سحب الشموع اليومية من Polygon حتى للإدراجات الحديثة جداً (ولو يوم واحد)"""
    if not POLYGON_KEY or not symbol:
        return None
    ny_today = datetime.now(NY_TZ)
    from_str = (ny_today - timedelta(days=days_back)).strftime("%Y-%m-%d")
    to_str = ny_today.strftime("%Y-%m-%d")
    path = f"/v2/aggs/ticker/{symbol}/range/1/day/{from_str}/{to_str}"
    data = polygon_get(path, {"adjusted": "true", "sort": "asc", "limit": 250}, timeout=11)
    results = data.get("results") or []
    if not results:
        return None
    rows = []
    idx = []
    for r in results:
        if not r.get("t"):
            continue
        dt = datetime.fromtimestamp(float(r["t"]) / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        idx.append(pd.Timestamp(dt.date()))
        rows.append({
            "Open": float(r.get("o") or r.get("c") or 0),
            "High": float(r.get("h") or r.get("c") or 0),
            "Low": float(r.get("l") or r.get("c") or 0),
            "Close": float(r.get("c") or 0),
            "Volume": float(r.get("v") or 0)
        })
    if not rows:
        return None
    df = pd.DataFrame(rows, index=idx)
    return df[~df.index.duplicated(keep="last")]


def prefetch_batch_5m_bars(symbols, yf_period="2d"):
    """سحب جماعي واحد لشموع 5 دقائق من yfinance لمنع تقييد السيرفر (Rate Limit) في المسح كل 60 ثانية"""
    clean = [str(s).strip().upper() for s in (symbols or []) if is_clean_common_ticker(s)]
    missing = [s for s in clean if s not in _YF_BATCH_5M_PREFETCH]
    if not missing:
        return
    try:
        single_m = (len(missing) == 1)
        df5 = yf.download(
            tickers=missing if not single_m else missing[0],
            period=yf_period,
            interval="5m",
            group_by="ticker",
            prepost=True,
            threads=True,
            progress=False
        )
        if df5 is None or df5.empty:
            return
        bump_source_health("yahoo_yf", ok=True)
        for sym in missing:
            try:
                sub = _extract_yf_ticker_subdf(df5, sym, single_mode=single_m, convert_ny_tz=True)
                if sub is None or sub.empty:
                    _YF_BATCH_5M_PREFETCH[sym] = []
                    continue
                io_s = _safe_series(sub, "Open") if "Open" in sub else _safe_series(sub, "Close")
                ih_s = _safe_series(sub, "High")
                il_s = _safe_series(sub, "Low")
                ic_s = _safe_series(sub, "Close")
                iv_s = _safe_series(sub, "Volume") if "Volume" in sub else pd.Series(dtype=float)
                rows = []
                for ts in ic_s.index:
                    cv = float(ic_s.loc[ts])
                    rows.append({
                        "dt_ny": ts.to_pydatetime(),
                        "date": ts.strftime("%Y-%m-%d %H:%M:%S"),
                        "open": float(io_s.loc[ts]) if ts in io_s.index else cv,
                        "high": float(ih_s.loc[ts]) if ts in ih_s.index else cv,
                        "low": float(il_s.loc[ts]) if ts in il_s.index else cv,
                        "close": cv,
                        "volume": float(iv_s.loc[ts]) if ts in iv_s.index else 0.0,
                        "vw": None
                    })
                _YF_BATCH_5M_PREFETCH[sym] = rows
            except Exception:
                _YF_BATCH_5M_PREFETCH[sym] = []
    except Exception as e:
        bump_source_health("yahoo_yf", ok=False, err_msg=str(e))
        print(f"[YF-5M-BATCH] Warning: {e}")


def fetch_merged_intraday_5m(symbol, from_date, to_date, yf_period="2d"):
    """دمج شموع Polygon الدقيقة مع ذيل آخر 15 دقيقة المسحوب جماعياً من yfinance لتغطية تأخير باقة Starter"""
    sym_u = str(symbol or "").strip().upper()
    cache_key = (sym_u, str(from_date), str(to_date))
    if cache_key in _INTRADAY_5M_CACHE:
        return _INTRADAY_5M_CACHE[cache_key]
    by_bucket = {}
    poly_bars = fetch_polygon_intraday_5m(sym_u, from_date, to_date)
    for b in poly_bars:
        bucket = b["dt_ny"].strftime("%Y-%m-%d %H:%M")
        by_bucket[bucket] = b

    if sym_u in _YF_BATCH_5M_PREFETCH and yf_period == "2d":
        for row_b in (_YF_BATCH_5M_PREFETCH.get(sym_u) or []):
            day_str = row_b["dt_ny"].strftime("%Y-%m-%d")
            if day_str < from_date or day_str > to_date:
                continue
            bucket = row_b["dt_ny"].strftime("%Y-%m-%d %H:%M")
            if bucket not in by_bucket:
                by_bucket[bucket] = dict(row_b)
    else:
        try:
            idf = yf.download(sym_u, period=yf_period, interval="5m", prepost=True, progress=False)
            if idf is not None and not idf.empty:
                idx_ny = idf.index.tz_localize("UTC").tz_convert(NY_TZ) if idf.index.tz is None else idf.index.tz_convert(NY_TZ)
                idf = idf.copy()
                idf.index = idx_ny
                io_s = _safe_series(idf, "Open") if "Open" in idf else _safe_series(idf, "Close")
                ih_s = _safe_series(idf, "High")
                il_s = _safe_series(idf, "Low")
                ic_s = _safe_series(idf, "Close")
                iv_s = _safe_series(idf, "Volume") if "Volume" in idf else pd.Series(dtype=float)

                for ts in ic_s.index:
                    day_str = ts.strftime("%Y-%m-%d")
                    if day_str < from_date or day_str > to_date:
                        continue
                    bucket = ts.strftime("%Y-%m-%d %H:%M")
                    if bucket not in by_bucket:
                        c_val = float(ic_s.loc[ts])
                        by_bucket[bucket] = {
                            "dt_ny": ts.to_pydatetime(),
                            "date": ts.strftime("%Y-%m-%d %H:%M:%S"),
                            "open": float(io_s.loc[ts]) if ts in io_s.index else c_val,
                            "high": float(ih_s.loc[ts]) if ts in ih_s.index else c_val,
                            "low": float(il_s.loc[ts]) if ts in il_s.index else c_val,
                            "close": c_val,
                            "volume": float(iv_s.loc[ts]) if ts in iv_s.index else 0.0,
                            "vw": None
                        }
        except Exception:
            pass

    merged = list(by_bucket.values())
    merged.sort(key=lambda x: x["dt_ny"])
    if merged:
        _INTRADAY_5M_CACHE[cache_key] = merged
    return merged




def fetch_tv_live_crowd_metrics(symbols):
    """سحب مقاييس الزحام اللحظية (0-Delay) لآخر دقيقة وآخر 5 دقائق وآخر 15 دقيقة من TradingView دفعة واحدة"""
    if not symbols:
        return {}
    clean = [str(s).strip().upper() for s in symbols if is_clean_common_ticker(s)]
    missing = [s for s in clean if s not in _TV_CROWD_METRICS_CACHE]
    if missing:
        tv_h = dict(BROWSER_HEADERS)
        tv_h["Content-Type"] = "application/json"
        tv_h["Origin"] = "https://www.tradingview.com"
        for start in range(0, len(missing), 55):
            chunk = missing[start:start + 55]
            prefixed = []
            for sym in chunk:
                prefixed.extend([f"NASDAQ:{sym}", f"NYSE:{sym}", f"AMEX:{sym}"])
            payload = {
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"tickers": prefixed, "query": {"types": []}},
                "columns": [
                    "name", "close", "volume", "Value.Traded",
                    "volume|1", "volume|5", "volume|15",
                    "change|1", "change|5", "change|15",
                    "high|5", "low|5", "update_mode", "exchange"
                ],
                "range": [0, 200]
            }
            try:
                r = _tv_post(payload, headers=tv_h, timeout=8)
                if r.status_code == 200:
                    _TV_RUNTIME_STATUS["ok"] = True
                    _TV_RUNTIME_STATUS["last_ok_ts"] = time.time()
                    for row in (r.json() or {}).get("data") or []:
                        d = row.get("d") or []
                        if len(d) < 12:
                            continue
                        sym_u = str(d[0] or "").upper()
                        if not sym_u:
                            continue
                        umode = str(d[12] or "unknown") if len(d) >= 13 else "unknown"
                        if umode:
                            _TV_RUNTIME_STATUS["modes"].add(umode)
                        if len(d) >= 14 and d[13]:
                            cache_exchange(sym_u, d[13])
                        _TV_CROWD_METRICS_CACHE[sym_u] = {
                            "close": parse_num(d[1]),
                            "vol_day": parse_num(d[2]) or 0.0,
                            "val_traded": parse_num(d[3]) or 0.0,
                            "vol_1m": parse_num(d[4]) or 0.0,
                            "vol_5m": parse_num(d[5]) or 0.0,
                            "vol_15m": parse_num(d[6]) or 0.0,
                            "chg_1m": parse_num(d[7]) or 0.0,
                            "chg_5m": parse_num(d[8]) or 0.0,
                            "chg_15m": parse_num(d[9]) or 0.0,
                            "high_5m": parse_num(d[10]),
                            "low_5m": parse_num(d[11]),
                            "update_mode": umode,
                        }
            except Exception:
                continue
    return {s: _TV_CROWD_METRICS_CACHE[s] for s in clean if s in _TV_CROWD_METRICS_CACHE}


def fetch_batch_1m_crowd_bars(symbols):
    """سحب شموع الدقيقة الواحدة (1m) لآخر الجلسة دفعة واحدة لكشف استمرارية الشراء والبيع كل دقيقة وطرد أسهم الباركود المتجمدة"""
    clean = [str(s).strip().upper() for s in (symbols or []) if is_clean_common_ticker(s)]
    missing = [s for s in clean if s not in _INTRADAY_1M_CACHE]
    if missing:
        ny_today_str = datetime.now(NY_TZ).strftime("%Y-%m-%d")
        try:
            single_m = (len(missing) == 1)
            df1 = yf.download(
                tickers=missing if not single_m else missing[0],
                period="1d",
                interval="1m",
                group_by="ticker",
                prepost=True,
                threads=True,
                progress=False
            )
            if df1 is not None and not df1.empty:
                bump_source_health("yahoo_yf", ok=True)
                for sym in missing:
                    try:
                        sub = _extract_yf_ticker_subdf(df1, sym, single_mode=single_m, convert_ny_tz=True)
                        if sub is None or sub.empty:
                            _INTRADAY_1M_CACHE[sym] = []
                            continue
                        o_s = _safe_series(sub, "Open") if "Open" in sub else _safe_series(sub, "Close")
                        h_s = _safe_series(sub, "High")
                        l_s = _safe_series(sub, "Low")
                        c_s = _safe_series(sub, "Close")
                        v_s = _safe_series(sub, "Volume") if "Volume" in sub else pd.Series(dtype=float)
                        bars_1m = []
                        for ts in c_s.index:
                            if ts.strftime("%Y-%m-%d") != ny_today_str:
                                continue
                            cv = float(c_s.loc[ts])
                            bars_1m.append({
                                "dt_ny": ts.to_pydatetime(),
                                "open": float(o_s.loc[ts]) if ts in o_s.index else cv,
                                "high": float(h_s.loc[ts]) if ts in h_s.index else cv,
                                "low": float(l_s.loc[ts]) if ts in l_s.index else cv,
                                "close": cv,
                                "volume": float(v_s.loc[ts]) if ts in v_s.index else 0.0
                            })
                        bars_1m.sort(key=lambda x: x["dt_ny"])
                        _INTRADAY_1M_CACHE[sym] = bars_1m[-25:]
                    except Exception:
                        _INTRADAY_1M_CACHE[sym] = []
        except Exception:
            for sym in missing:
                _INTRADAY_1M_CACHE.setdefault(sym, [])
    return {s: _INTRADAY_1M_CACHE.get(s, []) for s in clean}


def verify_live_crowd_orderflow(sym, price, track, sess_code, sess_5m_bars, float_num=None, curr_vol=0.0, is_ipo_today=False, ny_now=None):
    """
    بوابة نبض الشريط اللحظي المعايرة (v4.6):
    تتوافق مع TradingView 0-Delay وتأخير Polygon Starter (15د) وتمنع طرد تهدئة الموجة الثانية أو الشمعة الجزئية.
    """
    if sess_code == "closed":
        return True, {}, ""
    if ny_now is None:
        ny_now = datetime.now(NY_TZ)

    sym_u = str(sym or "").strip().upper()
    prc = float(price or 0.0)
    if prc <= 0:
        return False, {}, "invalid_price"

    tv_m = _TV_CROWD_METRICS_CACHE.get(sym_u) or {}
    bars_1m_all = _INTRADAY_1M_CACHE.get(sym_u) or []

    bars_1m = _filter_bars_for_session(bars_1m_all, sess_code)

    # نافذة زمنية حقيقية صارمة (حظر احتساب شموع Polygon المتأخرة 20 دقيقة كسيولة آخر 5 دقائق!)
    true_5m_bars = [b for b in (sess_5m_bars or []) if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 450]
    true_15m_bars = [b for b in (sess_5m_bars or []) if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 1020]

    bars_1m_last5 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 360]
    bars_1m_last10 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 660]
    bars_1m_last15 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 960]

    vol_5m_1m = sum(float(b.get("volume") or 0.0) for b in bars_1m_last5)
    vol_15m_1m = sum(float(b.get("volume") or 0.0) for b in bars_1m_last15)
    vol_5m_5m = sum(float(b.get("volume") or 0.0) for b in true_5m_bars)
    vol_15m_5m = sum(float(b.get("volume") or 0.0) for b in true_15m_bars)

    tv_umode = str(tv_m.get("update_mode") or "").lower()
    tv_is_realtime = bool(tv_m) and ("delayed" not in tv_umode)
    tv_v5 = float(tv_m.get("vol_5m") or 0.0) if tv_is_realtime else 0.0
    tv_v15 = float(tv_m.get("vol_15m") or 0.0) if tv_is_realtime else 0.0

    vol_5m = max(vol_5m_1m, tv_v5, vol_5m_5m)
    vol_15m = max(vol_15m_1m, tv_v15, vol_15m_5m)
    dvol_5m = vol_5m * prc
    dvol_15m = vol_15m * prc

    if is_ipo_today:
        ok_ipo = (dvol_5m >= 25_000.0 or dvol_15m >= 65_000.0)
        return ok_ipo, {"vol_5m": round(vol_5m), "dvol_5m": round(dvol_5m), "vol_15m": round(vol_15m), "dvol_15m": round(dvol_15m)}, ("" if ok_ipo else "ipo_thin_crowd")

    # دمج قراءة عداد دوران الفلوت اللحظي (60 ثانية) مع مقاييس الشريط
    vel_ctx = _CYCLE_VELOCITY_CACHE.get(sym_u) or {}
    ring_dvol_1m = float(vel_ctx.get("dvol_1m") or 0.0)
    ring_dvol_5m = max(float(vel_ctx.get("dvol_5m_ring") or 0.0), float(vel_ctx.get("dvol_3m") or 0.0))
    ring_dvol_15m = max(float(vel_ctx.get("dvol_15m_ring") or 0.0), ring_dvol_5m)
    ring_vel_ign = bool(vel_ctx.get("is_velocity_ignition"))
    if prc > 0 and ring_dvol_5m > dvol_5m:
        dvol_5m = ring_dvol_5m
        vol_5m = max(vol_5m, ring_dvol_5m / prc)
    if prc > 0 and ring_dvol_15m > dvol_15m:
        dvol_15m = ring_dvol_15m
        vol_15m = max(vol_15m, ring_dvol_15m / prc)

    # 1. بوابة منع التجمّد مع التحقق الفعلي من update_mode في TradingView أو نبض عداد الدقيقة
    tv_live_alive = (
        (tv_is_realtime and ((tv_v5 * prc >= 15_000.0) or (tv_v15 * prc >= 45_000.0)))
        or ring_vel_ign
        or (ring_dvol_1m >= 10_000.0)
    )
    active_1m_any = [b for b in bars_1m if float(b.get("volume") or 0.0) >= 200]
    if active_1m_any:
        mins_idle = (ny_now - active_1m_any[-1]["dt_ny"]).total_seconds() / 60.0
        max_idle = 6.0 if sess_code in ("pre", "after") else 4.5
        if mins_idle > max_idle and not tv_live_alive:
            return False, {}, f"frozen_1m_tape({mins_idle:.1f}m_idle)"
    elif not tv_live_alive:
        active_5m_any = [b for b in (sess_5m_bars or []) if float(b.get("volume") or 0.0) > 0]
        if not active_5m_any:
            return False, {}, "no_intraday_bars"
        mins_idle_5m = (ny_now - active_5m_any[-1]["dt_ny"]).total_seconds() / 60.0
        if mins_idle_5m > 22.0:
            return False, {}, f"frozen_5m_tape({mins_idle_5m:.1f}m_idle)"

    # 2. بوابة السيولة الدولارية الحية (موزونة بحجم الفلوت لأسهم المايكرو-كاب الخفيفة)
    ny_mins = ny_now.hour * 60 + ny_now.minute
    if sess_code in ("pre", "after"):
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_EXT, MIN_5M_CROWD_DVOL_EXT
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_EXT, MIN_15M_PULSE_DVOL_EXT
        req_sess_dv = 90_000.0
    elif track == "pivot":
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_REG_PIV, MIN_5M_CROWD_DVOL_REG_PIV
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_REG_PIV, MIN_15M_PULSE_DVOL_REG_PIV
        req_sess_dv = 100_000.0
    else:
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_REG_MOM, MIN_5M_CROWD_DVOL_REG_MOM
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_REG_MOM, MIN_15M_PULSE_DVOL_REG_MOM
        base_reg_dv = 150_000.0 if ny_mins < 605 else 200_000.0
        req_sess_dv = calc_float_scaled_min_dvol(base_reg_dv, float_num, prc, sess_code, has_vel_ign=ring_vel_ign)
        if float_num and 0 < float_num * prc < 3_000_000:
            fmv = float_num * prc
            req_5m_dv = min(req_5m_dv, max(14_000.0, fmv * 0.018))
            req_15m_dv = min(req_15m_dv, max(30_000.0, fmv * 0.038))
    if sess_code in ("pre", "after") and track != "pivot":
        req_sess_dv = calc_float_scaled_min_dvol(req_sess_dv, float_num, prc, sess_code, has_vel_ign=ring_vel_ign)

    sess_dvol = max(float(curr_vol or 0.0) * prc, float(tv_m.get("val_traded") or 0.0), dvol_15m)
    is_explosive_5m_burst = (dvol_5m >= req_5m_dv * 1.6 and vol_5m >= req_5m_v * 1.6)

    # في مسار جيميناي لا نقتل السهم بشرط ذروة آخر 5د أثناء تهدئة الموجة الثانية ما دامت سيولة الـ 15د والجلسة حية
    if track != "gemini" and (vol_5m < req_5m_v and dvol_5m < req_5m_dv):
        return False, {}, f"weak_5m_crowd(${dvol_5m:,.0f}<${req_5m_dv:,.0f})"
    if not is_explosive_5m_burst and (vol_15m < req_15m_v and dvol_15m < req_15m_dv):
        return False, {}, f"weak_15m_crowd(${dvol_15m:,.0f}<${req_15m_dv:,.0f})"
    if not is_explosive_5m_burst and sess_dvol < req_sess_dv:
        return False, {}, f"low_session_dvol(${sess_dvol:,.0f}<${req_sess_dv:,.0f})"

    # 3. بوابة استمرارية الدقائق المكتملة (استثناء الشمعة الجزئية < 45 ثانية)
    completed_1m = [b for b in bars_1m_last10 if (ny_now - b["dt_ny"]).total_seconds() >= 45]
    active_ratio_10m = 1.0
    med_1m_dvol = dvol_5m / 5.0
    if len(completed_1m) >= 5 and track != "gemini":
        min_1m_bar = 800.0 if (sess_code in ("pre", "after") or track == "pivot") else 1_500.0
        act_c = [b for b in completed_1m if (float(b.get("volume") or 0.0) * prc) >= min_1m_bar]
        last_2_c = completed_1m[-2:]
        fresh_2m_ignition = len(last_2_c) == 2 and sum(float(b.get("volume") or 0.0) * prc for b in last_2_c) >= 22_000.0
        if not fresh_2m_ignition and len(act_c) < max(2, len(completed_1m) // 3):
            return False, {}, f"choppy_empty_minutes({len(act_c)}/{len(completed_1m)})"
        dvols_c = sorted([float(b.get("volume") or 0.0) * prc for b in completed_1m[-5:]])
        if dvols_c:
            med_1m_dvol = dvols_c[len(dvols_c) // 2]
        if len(act_c) >= 4:
            flat_bars = sum(
                1 for b in act_c
                if ((float(b["high"]) - float(b["low"])) / max(float(b["low"]), 1e-6)) < 0.0014
            )
            if (flat_bars / len(act_c)) > 0.55:
                return False, {}, "barcode_dead_spread"
        active_ratio_10m = round(len(act_c) / len(completed_1m), 2)

    # 4. إعفاء مسار جيميناي من عقوبة fading_crowd_5m لأن جفاف الفوليوم في تهدئة الموجة 2 شرط إيجابي
    pace_ratio_5_vs_15 = (dvol_5m / max(dvol_15m / 3.0, 1.0)) if dvol_15m > 0 else 1.0
    if track in ("momentum", "spark") and dvol_15m > 0 and pace_ratio_5_vs_15 < 0.35:
        return False, {}, f"fading_crowd_5m(pace={pace_ratio_5_vs_15:.2f}x)"

    metrics = {
        "vol_5m": round(vol_5m),
        "dvol_5m": round(dvol_5m),
        "vol_15m": round(vol_15m),
        "dvol_15m": round(dvol_15m),
        "pace_5m_15m": round(pace_ratio_5_vs_15, 2),
        "active_1m_ratio": active_ratio_10m,
        "med_1m_dvol": round(med_1m_dvol),
    }
    return True, metrics, ""


def _recalc_momentum_levels_after_vwap(s, true_vwap):
    """ضبط الدخول قرب الـ VWAP بوقف رشيق (-6%) وسُلّم الأرقام الكبيرة (+20%/+35%/+60% أو +20%/+50%/+100% للانفجار والطرح)"""
    trk = s.get("track")
    if trk not in ("momentum", "spark") or not true_vwap or true_vwap <= 0:
        return
    price = float(s.get("price") or 0)
    if price <= 0:
        return
    dist_pct = ((price - true_vwap) / true_vwap) * 100.0
    if s.get("is_ipo_today"):
        max_ext = 14.0
    elif s.get("is_explosion_squeeze"):
        max_ext = MAX_EXPLOSION_VWAP_EXT_PCT
    else:
        max_ext = MAX_VWAP_EXTENSION_PCT
    if dist_pct > max_ext or dist_pct < -1.0:
        s["overextended_or_broken"] = True
        return

    s["overextended_or_broken"] = False
    if not s.get("is_incumbent"):
        new_entry = round_px(price)
        stop_mult = SPARK_STOP_MULT if trk == "spark" else MOMENTUM_STOP_MULT
        t1_m, t2_m, t3_m = get_track_target_mults(trk)
        s["entry"] = new_entry
        s["stop"] = round_px(new_entry * stop_mult)
        s["target10"] = round_px(new_entry * t1_m)
        s["target20"] = round_px(new_entry * t2_m)
        s["target30"] = round_px(new_entry * t3_m)


def _max_daily_vol_60d(sym, today_ny_str):
    """أعلى فوليوم يومي في آخر 60 جلسة قبل اليوم، من كاش الشموع اليومية بلا تنزيل إضافي"""
    try:
        df = extract_symbol_df(_LAST_UNIVERSE_CTX.get("batch_df"), sym)
        vols = _safe_series(df, "Volume")
        prior = [float(v) for i, v in vols.items() if pd.Timestamp(i).strftime("%Y-%m-%d") < today_ny_str]
        return int(max(prior[-60:], default=0))
    except Exception:
        return 0


def attach_capital_plan(cards):
    """حجم درع الـ $2,000 من دخول ووقف البطاقة الفعليين (نفس أرقام سجل الصفقات)"""
    if _cap_shield is None:
        return cards
    for s in cards or []:
        for k in ("safe_shares_2k", "safe_pos_usd", "safe_risk_usd", "safe_est_win_usd", "safe_plan_label", "stop_loss", "stop_pct"):
            s.pop(k, None)
        entry, stop = parse_num(s.get("entry")) or 0.0, parse_num(s.get("stop")) or 0.0
        if entry <= 0 or not (0 < stop < entry):
            continue
        plan = _capital_plan(s, entry, stop)
        s.update({"stop_loss": stop, "stop_pct": round((stop / entry - 1.0) * 100.0, 2),
                  "safe_shares_2k": plan["shares"], "safe_pos_usd": plan["pos_usd"], "safe_risk_usd": plan["risk_usd"],
                  "safe_est_win_usd": plan["est_win_usd"], "safe_plan_label": plan["plan_label"]})
    return cards


def _capital_plan(s, entry, stop):
    flt = parse_shares_str(s.get("float")) or 0.0
    half = bool(s.get("post_split_watch") or s.get("wire_reverse_split_watch") or 0 < flt < 1_500_000)
    return _cap_shield.compute_safe_size(entry, stop, post_split_risk=half)


def _update_small_cap_regime(items, session):
    """حرارة السوق من كل الأسهم الصاعدة التي رصدها TradingView، قبل الفلاتر، حتى تشمل ما انكسر تحت VWAP"""
    if _regime_v68 is None or session.get("code") != "regular":
        return
    rows = []
    for it in items or []:
        px, vw = parse_num(it.get("live_price")), parse_num(it.get("vwap_hint"))
        if px and vw and vw > 0:
            rows.append({"symbol": it.get("symbol"), "price": px, "change_pct": it.get("live_pct"),
                         "volume": it.get("live_vol"), "vwap_dist_pct": (px / vw - 1.0) * 100.0})
    st = _regime_v68.evaluate_market_regime(rows)
    print(f"[REGIME v6.8] {st['regime']} (n={st['sample_size']}, {st['follow_through_pct']}%)")


def _vcp_stop_pct(s, price):
    """مسافة وقف VCP الهيكلي من سعر الدخول، ضمن حدود vcp_pivot.py (3% إلى 8%). None إذا لم يكن اختراق VCP"""
    stop = parse_num(s.get("vcp_stop_price")) if s.get("vcp_breakout") else None
    if not stop or not price or price <= 0:
        return None
    return round(min(_vcp_engine.STOP_MAX_PCT, max(_vcp_engine.STOP_MIN_PCT, (price - stop) / price * 100.0)), 2)


RADAR_BUILD = "v6.8-8"                  # يزيد مع كل ملف رفع، ويظهر في رسالة التشغيل و data.json
EXPLOSIVE_CANDLE_PCT = 8.0             # طلب ناصر: لا دخول جديد بعد شمعة 5د صعدت 8% أو أكثر


def explosive_candle_pct(today_bars, live_price, ny_now):
    """أكبر صعود (من الفتح) في الشمعة الجارية أو التي قبلها مباشرة. 0 إذا لم توجد شمعة 8%+، فالمنع ينتهي خلال 5 إلى 10 دقائق"""
    best = 0.0
    for i, b in enumerate(today_bars or []):
        age = (ny_now - b["dt_ny"]).total_seconds()
        op = float(b.get("open") or 0)
        if op <= 0 or not 0 <= age < 600:
            continue
        close = float(b["close"])
        if age < 300 and i == len(today_bars) - 1:
            close = max(close, float(live_price or 0))
        best = max(best, (close / op - 1.0) * 100.0)
    return round(best, 1) if best >= EXPLOSIVE_CANDLE_PCT - 1e-6 else 0.0


QUIET_START_MAX_GAP_PCT = 4.0          # فجوة الافتتاح الرسمي أقل من 4%
QUIET_START_CUTOFF_MIN = 14 * 60       # قبل 2:00 ظهراً بتوقيت نيويورك
QUIET_START_BONUS = 4.0                # ترتيب فقط: لا يمنع أي سهم. الدليل ضعيف (41 يوماً) ويُراجع في مجلس السبت


def quiet_start_check(reg_bars, prev_close, price, ny_mins):
    """«بداية هادئة»: افتتح بفجوة < 4%، ثم كسر قمة شموع الجلسة الرسمية السابقة، قبل 2:00 ظهراً. يرجع (الوسم، الفجوة%)"""
    if not reg_bars or not prev_close or prev_close <= 0:
        return False, None
    first = reg_bars[0]
    if first["dt_ny"].hour * 60 + first["dt_ny"].minute > 575:   # شمعة الافتتاح ناقصة، فلا نخمّن الفجوة
        return False, None
    gap = round((float(first.get("open") or first["close"]) / prev_close - 1.0) * 100.0, 2)
    prior = reg_bars[:-1]
    ok = (gap < QUIET_START_MAX_GAP_PCT and 570 <= ny_mins < QUIET_START_CUTOFF_MIN and len(prior) >= 3
          and price >= max(float(b["high"]) for b in prior))
    return bool(ok), gap


WAVE_LEG_MIN = 0.08                    # الموجة الأولى: صعود 8% أو أكثر حتى قمة اليوم
WAVE_RETRACE = (0.25, 0.60)            # التراجع يعيد 25% إلى 60% من الموجة
STRICT_MIN_PRICE = 3.0


def wave_check(reg_bars, price, vwap):
    """وسم فقط ولا يمنع سهماً. يرجع "2" بداية صعود بعد تراجع هادئ، "2b" كسر قمة الموجة الأولى بعد التراجع، "1" غير ذلك، None بلا بيانات"""
    if not reg_bars or len(reg_bars) < 4 or not price:
        return None
    hi, lo, vol = ([float(b.get(k) or 0) for b in reg_bars] for k in ("high", "low", "volume"))
    i = len(reg_bars) - 1                                  # الشمعة الجارية
    pk = max(range(i), key=lambda j: (hi[j], -j))
    leg_low = min(lo[max(0, pk - 12):pk + 1])
    if leg_low <= 0 or hi[pk] / leg_low - 1.0 < WAVE_LEG_MIN or i - pk < 3:
        return "1"
    broke = price > hi[pk]
    pull_low = min(lo[pk + 1:i] if broke else lo[pk + 1:])
    if not WAVE_RETRACE[0] <= (hi[pk] - pull_low) / (hi[pk] - leg_low) <= WAVE_RETRACE[1]:
        return "1"
    if broke:
        return "2b" if i - pk >= 4 else "1"
    rest, push = vol[pk + 1:i], vol[max(0, pk - 3):pk + 1]
    quiet = sum(rest) / len(rest) <= 0.7 * sum(push) / len(push)
    turn = price > hi[i - 1] and price > float(reg_bars[i].get("open") or price) and price < hi[pk]
    return "2" if quiet and turn and price >= (vwap or 0) else "1"


def _is_classic_pivot(h):
    """ارتكاز وايكوف القديم متعدد الأيام. صفقة VCP لحظية وتتبع جلستها مثل الزخم"""
    return h.get("track") == "pivot" and not h.get("vcp_breakout")


def show_vcp_as_pivot(cards, history):
    """داخل المحرك يبقى السهم زخماً أو انفجاراً ليمر بنفس الفحوص، وعند العرض والتنبيه يظهر كارتكاز VCP"""
    open_map = {h["symbol"]: h for h in history or [] if h.get("symbol") and not h.get("closed")}
    for s in cards or []:
        h = open_map.get(s.get("symbol"))
        if s.get("track") in ("momentum", "spark") and (h.get("vcp_breakout") if h else s.get("vcp_breakout")):
            s.update(base_track=s["track"], track="pivot", track_label="ارتكاز VCP")
    return cards


def _v6_entry_block(s):
    """سبب يمنع فتح صفقة جديدة الآن في أي من السجلين، أو نص فارغ"""
    sym = s.get("symbol")
    if s.get("reject_reason_code"):
        return s["reject_reason_code"]
    if _wire_shield is not None and _wire_shield.check_ticker_wire(sym)[0]:
        return "sec_toxic_filing"
    if _ei_engine is not None:
        halt = _ei_engine.check_halt_status(sym)
        if halt.get("blocked"):
            return halt.get("code")
    return ""


def enrich_with_intraday_vwap(stocks):
    # [V6.6 Merge Finviz 3-Track Explosion Candidates into Live 5m VWAP Verification]
    if _fvz_engine is not None and isinstance(stocks, list):
        try:
            _fvz_map = _fvz_engine.get_finviz_candidates()
            for _x in stocks:
                if isinstance(_x, dict):
                    _xs = str(_x.get("symbol") or _x.get("ticker") or "").upper()
                    if _xs in _fvz_map:
                        _fc = _fvz_map[_xs]
                        _x["finviz_badge"] = _fc.get("fv_primary_badge", "")
                        _x["finviz_tracks"] = _fc.get("fv_tracks", [])
                        if not _x.get("short_float_pct") and _fc.get("fv_short_pct"):
                            _x["short_float_pct"] = _fc["fv_short_pct"]
                        if not _x.get("floatShares") and _fc.get("fv_float"):
                            _x["floatShares"] = _fc["fv_float"]
                            _x["float_shares"] = _fc["fv_float"]
                        _x["score"] = min(99, int(float(_x.get("score") or 78)) + int(_fc.get("fv_bonus") or 6))
        except Exception:
            pass
    # [V6.3 Assign Top-Gainer Rank before 5m loop]
    try:
        _ranked_v63 = sorted(
            [x for x in (stocks or []) if isinstance(x, dict) and not x.get("is_incumbent")],
            key=lambda x: float(parse_num(x.get("day_change_pct")) or 0.0),
            reverse=True,
        )
        for _idx_r63, _it_r63 in enumerate(_ranked_v63, 1):
            _it_r63["gainer_rank"] = _idx_r63
    except Exception:
        pass
    """فحص نبض الشريط اللحظي (آخر 15 دقيقة) لحظر الأسهم الميتة نهائياً + كاشف ولادة الزخم من أول شمعة 5 دقائق"""
    if not stocks:
        return stocks

    ny_now = datetime.now(NY_TZ)
    ny_mins_now = ny_now.hour * 60 + ny_now.minute
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")
    cand_syms_batch = [s["symbol"] for s in stocks if s.get("symbol")]
    prefetch_batch_5m_bars(cand_syms_batch, yf_period="2d")
    fetch_tv_live_crowd_metrics(cand_syms_batch)
    fetch_batch_1m_crowd_bars(cand_syms_batch)

    for s in stocks:
        sym = s["symbol"]
        for _k_v68 in ("reject_reason_code", "reject_reason", "sec_toxic", "vcp_status", "vcp_breakout"):
            s.pop(_k_v68, None)
        if not s.get("exchange"):
            s["exchange"] = normalize_exchange("", symbol=sym)
        sess_c = s.get("session", "regular")
        is_live_sess = (sess_c != "closed")
        try:
            bars = fetch_merged_intraday_5m(sym, from_str, today_ny_str, yf_period="2d")
            if not bars:
                if is_live_sess and not s.get("is_ipo_today"):
                    s["dead_tape_15m"] = True
                continue

            today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str]
            is_today_actual = bool(today_bars)
            if is_live_sess and not is_today_actual:
                if not s.get("is_ipo_today"):
                    s["dead_tape_15m"] = True
                continue
            if not today_bars:
                last_day = bars[-1]["dt_ny"].strftime("%Y-%m-%d")
                today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == last_day]

            if (s.get("rsi") is None or s.get("rsi") == "—") and len(bars) > 15:
                intra_closes = pd.Series([float(b["close"]) for b in bars])
                s["rsi"] = calc_rsi(intra_closes, 14)

            sess_bars = _filter_bars_for_session(today_bars, sess_c) if sess_c in ("pre", "regular", "after") else today_bars

            active_sess_bars = [b for b in sess_bars if float(b.get("volume") or 0) > 0]
            active_bars = [b for b in today_bars if float(b.get("volume") or 0) > 0]
            s["active_5m_bars"] = len(active_sess_bars)

            if is_live_sess and not active_sess_bars and not s.get("is_ipo_today"):
                s["dead_tape_15m"] = True
                continue

            # درع جرس الافتتاح والشمعة اليتيمة: اشتراط شمعتي 5 دقائق رسميتين على الأقل بعد 9:30 صباحاً قبل فتح صفقات جديدة (يمنع مصيدة 05:31 PM مثل JEM)
            if is_today_actual and not s.get("is_ipo_today") and not s.get("is_incumbent"):
                if sess_c == "regular" and (is_opening_bell_chaos("regular", ny_mins_now) or len(active_sess_bars) < 2):
                    s["thin_single_candle_fakeout"] = True
                elif sess_c == "pre" and ny_mins_now >= 265 and len(active_sess_bars) < 2:
                    s["thin_single_candle_fakeout"] = True

            live_prc = float(s.get("price") or (today_bars[-1]["close"] if today_bars else 0))
            if is_live_sess and active_sess_bars and not s.get("is_incumbent"):
                f_num_chk = parse_shares_str(s.get("float"))
                v_num_chk = parse_shares_str(s.get("volume")) or 0.0
                crowd_ok, crowd_meta, crowd_reason = verify_live_crowd_orderflow(
                    sym=sym,
                    price=live_prc,
                    track=s.get("track") or "momentum",
                    sess_code=sess_c,
                    sess_5m_bars=active_sess_bars,
                    float_num=f_num_chk,
                    curr_vol=v_num_chk,
                    is_ipo_today=bool(s.get("is_ipo_today")),
                    ny_now=ny_now
                )
                if not crowd_ok:
                    s["dead_tape_15m"] = True
                    s["dead_reason"] = crowd_reason
                    continue
                s["pulse_5m_dvol"] = crowd_meta.get("dvol_5m", 0)
                s["pulse_15m_vol"] = crowd_meta.get("vol_15m", 0)
                s["pulse_15m_dvol"] = crowd_meta.get("dvol_15m", 0)
                s["crowd_pace_ratio"] = crowd_meta.get("pace_5m_15m", 1.0)

            tot_vol = sum(float(b["volume"]) for b in active_bars)
            if tot_vol > 0:
                cum_tp_vol = 0.0
                cum_vol = 0.0
                vwap_series = []
                for b in today_bars:
                    bv = float(b.get("volume") or 0)
                    if bv > 0:
                        bar_tp = b["vw"] if (b.get("vw") and b["vw"] > 0) else ((b["high"] + b["low"] + b["close"]) / 3.0)
                        cum_tp_vol += bar_tp * bv
                        cum_vol += bv
                    vwap_series.append((cum_tp_vol / cum_vol) if cum_vol > 0 else float(b["close"]))

                true_vwap = round_px(cum_tp_vol / tot_vol)
                s["vwap"] = true_vwap

                closes_5m = [float(b["close"]) for b in today_bars[:-1]] + [live_prc]
                ema9_5m = round_px(float(pd.Series(closes_5m).ewm(span=9, adjust=False).mean().iloc[-1]))
                s["ema9_5m"] = ema9_5m

                vwap_prev = vwap_series[-4] if len(vwap_series) >= 4 else vwap_series[0]
                vwap_rising = (true_vwap >= vwap_prev * 0.999)

                recent_w = active_bars[-8:] if len(active_bars) >= 2 else active_bars
                g_vols = [float(b["volume"]) for b in recent_w if float(b["close"]) >= float(b["open"])]
                r_vols = [float(b["volume"]) for b in recent_w if float(b["close"]) < float(b["open"])]
                avg_g = (sum(g_vols) / len(g_vols)) if g_vols else 0.0
                avg_r = (sum(r_vols) / len(r_vols)) if r_vols else 0.0
                green_vol_dom = (avg_g >= avg_r * 1.25) if avg_r > 0 else (avg_g > 0)

                higher_low_5m = False
                if len(today_bars) >= 5:
                    early_low = min(float(b["low"]) for b in today_bars[:-3])
                    recent_3_low = min(min(float(b["low"]) for b in today_bars[-3:]), live_prc)
                    higher_low_5m = recent_3_low > early_low * 1.002

                today_high = max(max(float(b["high"]) for b in today_bars), live_prc)
                today_low = min(min(float(b["low"]) for b in today_bars), live_prc)
                prev_c = float(s.get("prev_close_ref") or 0)

                intraday_peak_pct = (((today_high - prev_c) / prev_c) * 100.0) if prev_c > 0 else 0.0
                drawdown_from_high = (((today_high - live_prc) / today_high) * 100.0) if today_high > 0 else 0.0

                last_bar = today_bars[-1]
                bar_open = float(last_bar["open"] or last_bar["close"])
                bar_close = float(last_bar["close"])
                bar_high = max(float(last_bar["high"] or bar_close), live_prc)
                bar_low = min(float(last_bar["low"] or bar_close), live_prc)
                bar_rng = max(bar_high - bar_low, 1e-6)
                upper_wick_ratio = (bar_high - max(bar_open, live_prc)) / bar_rng
                close_pos_in_bar = (live_prc - bar_low) / bar_rng

                bar_drop_pct = ((bar_close - bar_open) / max(bar_open, 1e-6)) * 100.0
                live_drop_pct = ((live_prc - bar_open) / max(bar_open, 1e-6)) * 100.0
                is_shooting_star_dump = (upper_wick_ratio >= 0.55 and bar_close <= bar_open and ((bar_high - bar_low) / max(bar_low, 1e-6) * 100.0) >= 3.5)

                first_active_open = float(active_bars[0].get("open") or active_bars[0]["close"]) if active_bars else live_prc
                s["intraday_open_5m"] = round_px(first_active_open)

                if s.get("track") in ("momentum", "spark"):
                    is_ipo_td = bool(s.get("is_ipo_today"))
                    is_exp_sq = bool(s.get("is_explosion_squeeze"))
                    broken_ipo_open = is_ipo_td and first_active_open > 0 and (live_prc < first_active_open * 0.955 and live_prc < true_vwap)

                    is_inc = bool(s.get("is_incumbent"))
                    # لا نطرد السهم من الرادار بسبب تذبذب طفيف داخل شمعة 5د قيد التكون؛ نحظر فقط الشمعة البيعية الحقيقية أو كسر EMA9/VWAP
                    weak_or_red_entry_bar = (is_live_sess and not is_inc) and (
                        bar_drop_pct <= -1.4
                        or live_drop_pct <= -1.5
                        or (bar_rng > bar_low * 0.025 and close_pos_in_bar < 0.35 and bar_drop_pct < -0.4)
                        or (live_prc < ema9_5m * 0.988 and live_prc < true_vwap)
                    )
                    max_peak_allowed = 140.0 if is_ipo_td else (95.0 if is_exp_sq else MAX_INTRADAY_HIGH_SPIKE_PCT)
                    max_dd_allowed = 10.0 if is_ipo_td else (7.2 if is_exp_sq else MAX_DRAWDOWN_FROM_HIGH_PCT)
                    stalling_midrange = (is_live_sess and not is_inc and len(active_sess_bars) >= 5 and drawdown_from_high > 7.2 and not is_ipo_td)
                    s["stalling_midrange"] = stalling_midrange
                    s["near_hod_5m"] = bool(today_high > 0 and drawdown_from_high <= 2.8 and live_prc >= true_vwap)
                    s["green_vol_dom_5m"] = bool(green_vol_dom)
                    s["last_5m_dump"] = (
                        broken_ipo_open
                        or weak_or_red_entry_bar
                        or (bar_drop_pct <= -2.2)
                        or (live_drop_pct <= -2.4)
                        or is_shooting_star_dump
                        or (not is_ipo_td and intraday_peak_pct > max_peak_allowed)
                        or (drawdown_from_high > max_dd_allowed)
                    )

                    bonus_5m = 0.0
                    if live_prc >= ema9_5m and ema9_5m >= true_vwap * 0.997 and vwap_rising:
                        bonus_5m += 5.5
                    elif live_prc >= true_vwap and vwap_rising:
                        bonus_5m += 3.0
                    if green_vol_dom:
                        bonus_5m += 4.0
                    if s["near_hod_5m"] and close_pos_in_bar >= 0.65:
                        bonus_5m += 4.5

                    all_active_5m = [b for b in bars if float(b.get("volume") or 0) > 0]
                    ign_window = all_active_5m[-2:] if len(all_active_5m) >= 2 else all_active_5m
                    quiet_base = all_active_5m[-12:-2] if len(all_active_5m) >= 5 else all_active_5m[:-1]
                    green_ign_vols = [
                        float(b["volume"]) for b in ign_window
                        if float(b["close"]) >= float(b["open"]) * 0.999
                    ]
                    peak_ign_vol = max(green_ign_vols) if green_ign_vols else 0.0
                    quiet_vols_sorted = sorted(float(b["volume"]) for b in quiet_base) if quiet_base else []
                    quiet_med_vol = quiet_vols_sorted[len(quiet_vols_sorted) // 2] if quiet_vols_sorted else 0.0
                    vol_spike_5m = (peak_ign_vol / quiet_med_vol) if quiet_med_vol > 0 else 0.0

                    boring_base_breakout = False
                    if len(quiet_base) >= 4:
                        q_hi = max(float(b["high"]) for b in quiet_base)
                        q_lo = min(float(b["low"]) for b in quiet_base)
                        q_rng_pct = ((q_hi - q_lo) / max(q_lo, 1e-6)) * 100.0
                        if q_rng_pct <= 6.2 and live_prc >= q_hi * 1.002 and live_prc >= max(true_vwap, ema9_5m):
                            boring_base_breakout = True

                    f_num_s = parse_shares_str(s.get("float"))
                    burst_15m_vol = sum(float(b["volume"]) for b in all_active_5m[-3:])
                    rot_15m_pct = ((burst_15m_vol / f_num_s) * 100.0) if (f_num_s and f_num_s > 0) else 0.0
                    dist_vwap_now = ((live_prc - true_vwap) / true_vwap) * 100.0 if true_vwap > 0 else 0.0
                    s["vwap_dist_pct"] = round(dist_vwap_now, 2)
                    # محركات v6.2 إلى v6.4 على شموع اليوم الفعلية. الرفض يُسجل هنا، و fetch_candidates يُسقط السهم
                    _v68_bars = [{"o": float(b.get("open") or b["close"]), "h": float(b["high"]), "l": float(b["low"]),
                                  "c": float(b["close"]), "v": float(b.get("volume") or 0)} for b in today_bars]
                    _v68_sess = _v68_bars[-len(sess_bars):] if sess_bars and sess_bars[-1] is today_bars[-1] else _v68_bars
                    if not s.get("max_60d_vol"):
                        s["max_60d_vol"] = _max_daily_vol_60d(sym, today_ny_str)

                    def _v68_reject(res):
                        s.setdefault("reject_reason_code", res.get("code"))
                        s.setdefault("reject_reason", res.get("reason"))

                    _boom = explosive_candle_pct(today_bars, live_prc, ny_now) if is_live_sess and is_today_actual else 0.0
                    if _boom:
                        _v68_reject({"code": "explosive_candle", "reason": f"شمعة 5د صعدت {_boom:.1f}%، والدخول بعدها مطاردة"})
                    if _ei_engine is not None:
                        _ei_res = _ei_engine.evaluate_execution_intel(sym, live_prc, true_vwap, _v68_sess, s, check_bagholder_online=True)
                        if isinstance(_ei_res.get("bagholder_wall"), dict) and _ei_res["bagholder_wall"].get("wall_price"):
                            s["bagholder_wall_price"] = _ei_res["bagholder_wall"]["wall_price"]
                        if _ei_res.get("ok"):
                            s["realistic_entry"] = _ei_res.get("realistic_entry")
                            s["net_rr_after_slippage"] = _ei_res.get("net_rr_after_slippage")
                            s["is_orb_15m"] = bool(_ei_res.get("is_orb_15m"))
                            s["orb_high"] = _ei_res.get("orb_high")
                        else:
                            _v68_reject(_ei_res)
                    if _vcp_engine is not None and sess_c == "regular" and is_today_actual:   # اختُبر في السوق الرسمي فقط
                        _vres = _vcp_engine.evaluate_vcp_pivot(_v68_sess, live_prc, true_vwap, s)
                        s["vcp_status"] = _vres.get("status")
                        s["vcp_reason"] = _vres.get("reason")
                        if _vres.get("status") in ("TRIGGERED", "COILING"):
                            for _vk in ("trigger_price", "stop_price", "stop_pct", "contraction_pct", "dryup_ratio"):
                                s[f"vcp_{_vk}"] = _vres.get(_vk)
                        # يُسجل ويُعرض كارتكاز VCP (register_book_signals و show_vcp_as_pivot)
                        s["vcp_breakout"] = (_vres.get("status") == "TRIGGERED")
                        s["vcp_score_bonus"] = int(_vres.get("score_bonus") or 0) if s["vcp_breakout"] else 0
                    if _rm_engine is not None:
                        _rm_res = _rm_engine.evaluate_reddit_momentum_guards(sym, live_prc, _v68_bars, s, check_hvd_online=False)
                        s["retrace_from_hod_pct"] = _rm_res.get("retrace_pct", 0.0)
                        if _rm_res.get("ok"):
                            s["is_hvd"] = bool(_rm_res.get("is_hvd"))
                            s["hvd_ratio"] = _rm_res.get("hvd_ratio", 0.0)
                            s["is_top5_gainer"] = bool(_rm_res.get("is_top5"))
                        else:
                            _v68_reject(_rm_res)
                    if _wire_shield is not None:
                        _w_tox, _w_ti, _w_ci, _w_si = _wire_shield.check_ticker_wire(sym)
                        if _w_ci:
                            s["wire_catalyst"] = _w_ci.get("title", "")[:140]
                        if _w_si:
                            s["post_split_watch"] = True
                        if _w_tox:
                            s["sec_toxic"] = True
                            s["wire_toxic_headline"] = _w_ti.get("title", "")[:160]
                            _v68_reject({"code": "sec_toxic_filing", "reason": s["wire_toxic_headline"]})
                    if s.get("vcp_status") == "COILING" and not s.get("reject_reason_code"):
                        _vcp_engine.notify_vcp_coiling_ready(sym, live_prc, _vres, s)
                    s["fill_rvol"] = round(float(parse_num(s.get("rvol") or s.get("rvol_pace") or 0.0) or 0.0), 2)
                    s["quiet_start"], s["gap_open_pct"] = quiet_start_check(
                        _filter_bars_for_session(active_bars, "regular") if sess_c == "regular" and is_today_actual else [],
                        prev_c, live_prc, ny_mins_now)
                    s["wave_tag"] = wave_check(
                        _filter_bars_for_session(active_bars, "regular") if sess_c == "regular" and is_today_actual else [],
                        live_prc, true_vwap)

                    vel_1m_s = float(s.get("float_vel_1m_pct") or 0.0)
                    vel_3m_s = float(s.get("float_vel_3m_pct") or 0.0)
                    vel_ign_s = bool(s.get("velocity_ignition_1m"))
                    has_5m_ignition = bool(
                        not s["last_5m_dump"]
                        and 0.0 <= dist_vwap_now <= 5.5
                        and close_pos_in_bar >= 0.55
                        and (
                            (vol_spike_5m >= 3.2 and peak_ign_vol >= 18_000)
                            or (boring_base_breakout and vol_spike_5m >= 2.2 and peak_ign_vol >= 15_000)
                            or (rot_15m_pct >= 1.8 and green_vol_dom and peak_ign_vol >= 20_000)
                            or (vel_ign_s and (vel_1m_s >= 0.8 or vel_3m_s >= 2.0))
                        )
                    )
                    if has_5m_ignition:
                        s["early_5m_ignition"] = True
                        s["stalling_midrange"] = False
                        s["vol_spike_5m"] = round(max(vol_spike_5m, 2.2), 1)
                        s["boring_base_breakout"] = boring_base_breakout
                        s["rot_15m_pct"] = round(rot_15m_pct, 1)
                        ign_bonus = 9.0
                        if vol_spike_5m >= 5.0:
                            ign_bonus += 4.5
                        if boring_base_breakout:
                            ign_bonus += 4.0
                        if rot_15m_pct >= 2.0:
                            ign_bonus += 3.0
                        bonus_5m += ign_bonus

                        d_chg_num = parse_num(s.get("day_change_pct"))
                        if d_chg_num is not None and d_chg_num > 0:
                            chg_str = f"+{d_chg_num:.0f}%"
                        else:
                            m_chg = re.search(r"\+(\d+)%", str(s.get("status") or ""))
                            chg_str = f"+{m_chg.group(1)}%" if m_chg else ""
                        tags_5m = [f"دوران 1د {vel_1m_s:.1f}%" if vel_1m_s >= 0.8 else f"فوليوم 5د {s['vol_spike_5m']}x"]
                        if boring_base_breakout:
                            tags_5m.append("اختراق قاعدة هادئة")
                        if rot_15m_pct >= 1.8:
                            tags_5m.append(f"تدوير {rot_15m_pct:.1f}%/15د")
                        if chg_str:
                            tags_5m.append(chg_str)
                        if s.get("track") == "spark" and not is_ipo_td and not is_exp_sq:
                            s["status"] = f"🧨 ولادة انفجار مبكر ({' • '.join(tags_5m)})"
                        elif s.get("track") == "momentum":
                            s["status"] = f"🚀 بداية زخم حية ({' • '.join(tags_5m)})"

                    s["intraday_5m_bonus"] = bonus_5m + (s.get("vcp_score_bonus") or 0 if s.get("vcp_breakout") else 0) + (QUIET_START_BONUS if s.get("quiet_start") else 0.0)
                    _recalc_momentum_levels_after_vwap(s, true_vwap)
                    _vcp_pct = _vcp_stop_pct(s, parse_num(s.get("entry")))
                    if _vcp_pct and not s.get("is_incumbent"):
                        s["stop"] = round_px(float(s["entry"]) * (1.0 - _vcp_pct / 100.0))
                else:
                    at_session_dead_low = (today_high > today_low * 1.015) and (live_prc <= today_low * 1.004)
                    below_vwap_bleeding = (true_vwap > 0 and live_prc < true_vwap * 0.992)
                    wyckoff_reclaim = bool(
                        true_vwap > 0
                        and (
                            (live_prc >= true_vwap * 0.998 and live_prc >= ema9_5m * 0.995)
                            or (live_prc >= ema9_5m and higher_low_5m and live_prc >= true_vwap * 0.992)
                        )
                        and green_vol_dom
                        and close_pos_in_bar >= 0.55
                        and bar_drop_pct > -0.3
                    )
                    s["wyckoff_reclaim_5m"] = wyckoff_reclaim
                    s["active_5m_knife"] = bool(
                        at_session_dead_low
                        or below_vwap_bleeding
                        or (is_live_sess and not wyckoff_reclaim)
                    )
                    bonus_5m = 0.0
                    if wyckoff_reclaim and higher_low_5m:
                        bonus_5m += 9.5
                    elif wyckoff_reclaim:
                        bonus_5m += 6.5
                    s["intraday_5m_bonus"] = bonus_5m
        except Exception as e:
            print(f"[INTRADAY VWAP] Error ({sym}): {e}")
            continue
    return stocks

def find_resistances_and_breakdown(df, current_price):
    """تحديد أقرب مقاومة علوية، ورأس شمعة الكسر، وحساب المساحة المفتوحة للهدف (Room-to-Run %)"""
    if df is None or df.empty or current_price <= 0:
        return round(current_price * 1.18, 3), None
    try:
        df = _flatten_ohlcv_df(df)
        sub = df.tail(35).dropna(subset=["Open", "High", "Low", "Close"])
        if len(sub) < 3:
            return round(current_price * 1.18, 3), None

        # فحص القمم المحلية والفجوات العلوية فوق السعر الحالي
        walls_above = []
        highs = [float(x) for x in sub["High"]]
        lows = [float(x) for x in sub["Low"]]
        opens = [float(x) for x in sub["Open"]]
        closes = [float(x) for x in sub["Close"]]

        for idx in range(1, len(sub) - 1):
            # قمة محلية واضحة (Swing High)
            if highs[idx] >= highs[idx - 1] and highs[idx] >= highs[idx + 1]:
                if current_price * 1.03 <= highs[idx] <= current_price * 1.60:
                    walls_above.append(highs[idx])
            # فجوة هابطة غير مغلقة (Unfilled Gap Down Top)
            if lows[idx - 1] > highs[idx] * 1.03 and current_price * 1.04 <= lows[idx - 1] <= current_price * 1.60:
                walls_above.append(lows[idx - 1])

        breakdown_head = None
        for idx in range(len(sub) - 2, -1, -1):
            o, h, c = opens[idx], highs[idx], closes[idx]
            if o > 0 and c < o:
                drop_pct = ((o - c) / o) * 100.0
                if drop_pct >= 7.0 and current_price * 1.035 <= h <= current_price * 1.60:
                    breakdown_head = round(h, 3)
                    walls_above.append(h)
                    break

        r1 = round(min(walls_above), 3) if walls_above else round(current_price * 1.22, 3)
        return r1, breakdown_head
    except Exception:
        return round(current_price * 1.18, 3), None


def calc_overhead_room_pct(entry_or_price, r1=None, breakdown_head=None, ma20=None, track="momentum"):
    """حساب النسبة المئوية للمساحة المفتوحة قبل أول جدار مقاومة حقيقي"""
    ref = float(entry_or_price or 0)
    if ref <= 0:
        return 18.0
    candidates = []
    for lvl in (r1, breakdown_head):
        if lvl and float(lvl) > ref * 1.02:
            candidates.append(float(lvl))
    if track == "pivot" and ma20 and float(ma20) > ref * 1.03:
        candidates.append(float(ma20))
    if not candidates:
        return 24.0
    nearest_wall = min(candidates)
    return round(((nearest_wall - ref) / ref) * 100.0, 1)


PSYCH_PRICE_LADDER = (
    0.40, 0.50, 0.60, 0.75, 0.85, 1.00, 1.25, 1.50, 1.75, 2.00,
    2.25, 2.50, 2.75, 3.00, 3.50, 4.00, 4.50, 5.00, 5.50, 6.00,
    6.50, 7.00, 7.50, 8.50, 10.00, 12.00, 15.00, 20.00
)


def compute_hybrid_targets_advisory(s, df=None, intraday_bars=None):
    """
    حساب مرشد «الأهداف الهجينة» الاسترشادي على الكرت (Hybrid Targets Advisory):
    يدمج المقاومات الهيكلية (r1 ورأس شمعة الكسر) + الحواجز النفسية ($0.50/$1.00/$1.50/$2.00...)
    + مضاعفات المخاطرة (2R / 3.5R) + امتدادات فيبوناتشي الموجية (1.272 / 1.618)،
    دون المساس بسُلّم المحاسبة الموحّد في مستوانا.
    """
    entry = float(parse_num(s.get("entry")) or parse_num(s.get("price")) or 0.0)
    if entry <= 0:
        return None
    stop = float(parse_num(s.get("stop")) or round_px(entry * 0.94))
    risk_r = max(entry - stop, entry * 0.045)

    r1_val = parse_num(s.get("r1"))
    b_head = parse_num(s.get("breakdown_head"))
    if (not r1_val or r1_val <= entry * 1.02) and df is not None:
        r1_calc, bh_calc = find_resistances_and_breakdown(df, entry)
        r1_val = r1_val or r1_calc
        b_head = b_head or bh_calc
        if r1_val:
            s["r1"] = r1_val
        if b_head:
            s["breakdown_head"] = b_head

    # 1. الحواجز النفسية القادمة فوق سعر الدخول بمسافة مجدية (>= +5.5%)
    psych_above = [p for p in PSYCH_PRICE_LADDER if p >= entry * 1.055]
    psych_1 = psych_above[0] if psych_above else round_px(entry * 1.15)
    psych_2 = psych_above[1] if len(psych_above) >= 2 else round_px(psych_1 * 1.22)

    # 2. مضاعفات المخاطرة (R-Multiples)
    r2_px = round_px(entry + 2.0 * risk_r)
    r35_px = round_px(entry + 3.5 * risk_r)

    # 3. امتدادات فيبوناتشي الموجية (1.272 و 1.618) من موجة الجلسة أو آخر 20 يوم
    sw_low, sw_high = None, None
    act_intra = [b for b in (intraday_bars or []) if float(b.get("volume") or 0) > 0]
    if len(act_intra) >= 3:
        il = min(float(b["low"]) for b in act_intra)
        ih = max(max(float(b["high"]) for b in act_intra), entry)
        if il > 0 and ((ih - il) / il) >= 0.06:
            sw_low, sw_high = il, ih
    if (sw_low is None or sw_high is None) and df is not None and not df.empty:
        try:
            sub_d = _flatten_ohlcv_df(df).tail(20)
            dl = float(_safe_series(sub_d, "Low").min())
            dh = max(float(_safe_series(sub_d, "High").max()), entry)
            if dl > 0 and dh > dl:
                sw_low, sw_high = dl, dh
        except Exception:
            pass
    if sw_low is None or sw_high is None or sw_high <= sw_low:
        sw_low = entry * 0.90
        sw_high = entry * 1.06

    sw_span = max(sw_high - sw_low, entry * 0.10)
    fib_1272 = round_px(max(entry * 1.14, sw_low + sw_span * 1.272))
    fib_1618 = round_px(max(entry * 1.26, sw_low + sw_span * 1.618))

    # 4. بناء الهدف الهجين الأول (الأولوية لاستباق أول حاجز هيكلي r1 أو نفسي فعلي، ثم مضاعف 2R عند خلو الطريق)
    wall_candidates = []
    if psych_1 and entry * 1.055 <= psych_1 <= entry * 1.24:
        wall_candidates.append((round_px(psych_1 * 0.992), f"قبل نفسي ${psych_1:g}"))
    if r1_val and entry * 1.06 <= float(r1_val) <= entry * 1.25:
        wall_candidates.append((round_px(float(r1_val) * 0.992), f"مقاومة ${float(r1_val):g}"))
    if b_head and entry * 1.06 <= float(b_head) <= entry * 1.25:
        wall_candidates.append((round_px(float(b_head) * 0.992), f"رأس كسر ${float(b_head):g}"))

    if wall_candidates:
        wall_candidates.sort(key=lambda x: x[0])
        hyb_t1, hyb_t1_tag = wall_candidates[0]
        if r2_px > 0 and abs(hyb_t1 - r2_px) / hyb_t1 <= 0.025:
            hyb_t1_tag = f"{hyb_t1_tag} + 2R"
    else:
        hyb_t1 = round_px(max(entry * 1.09, min(r2_px, entry * 1.18)))
        hyb_t1_tag = "مضاعف 2R"

    # 5. الهدف الهجين الثاني (فيبوناتشي 1.272 / 3.5R / الحاجز النفسي الثاني فوق الهدف الأول بـ +8% على الأقل)
    min_t2_floor = hyb_t1 * 1.08
    t2_candidates = []
    for px_c, lbl_c in (
        (fib_1272, "فيبو 1.272"),
        (r35_px, "مضاعف 3.5R"),
        (round_px(psych_2 * 0.992) if psych_2 else 0.0, f"حاجز ${psych_2:g}" if psych_2 else ""),
        (round_px(float(r1_val) * 0.992) if r1_val else 0.0, f"مقاومة ${float(r1_val):g}" if r1_val else ""),
    ):
        if px_c and min_t2_floor <= px_c <= entry * 1.65:
            t2_candidates.append((px_c, lbl_c))

    if t2_candidates:
        t2_candidates.sort(key=lambda x: x[0])
        hyb_t2, hyb_t2_tag = t2_candidates[0]
    else:
        hyb_t2 = round_px(max(min_t2_floor, min(r35_px, entry * 1.32)))
        hyb_t2_tag = "مضاعف 3.5R"

    # 6. الهدف الهجين الثالث (امتداد فيبوناتشي 1.618 للموجة الممتدة)
    min_t3_floor = hyb_t2 * 1.12
    if fib_1618 >= min_t3_floor and fib_1618 <= entry * 2.30:
        hyb_t3 = fib_1618
        hyb_t3_tag = "فيبو 1.618"
    else:
        hyb_t3 = round_px(max(min_t3_floor, entry * 1.55))
        hyb_t3_tag = "امتداد موجي"

    return {
        "t1": hyb_t1,
        "t1_pct": round(((hyb_t1 - entry) / entry) * 100.0, 1),
        "t1_tag": hyb_t1_tag,
        "t2": hyb_t2,
        "t2_pct": round(((hyb_t2 - entry) / entry) * 100.0, 1),
        "t2_tag": hyb_t2_tag,
        "t3": hyb_t3,
        "t3_pct": round(((hyb_t3 - entry) / entry) * 100.0, 1),
        "t3_tag": hyb_t3_tag,
        "r1": round_px(r1_val) if r1_val else None,
        "psych_wall": round_px(psych_1) if psych_1 else None,
        "r2_multiple": r2_px,
        "fib_1618": fib_1618,
    }


def evaluate_1m_smart_exit_advisory(s, open_hist_rec=None, sess_code="regular", ny_now=None):
    """
    محرك «الخروج الذكي» الاسترشادي على شموع الدقيقة (1m Smart Exit Advisory — بدون إغلاق آلي في مستوانا):
    يرصد 3 حالات لحماية المتداول يدوياً قبل ضرب الوقف الثابت أو ضياع الربح:
    1) شمعة انعكاس/تصريف على الدقيقة بعد تجاوز ربح الصفقة +12%.
    2) إغلاق شمعتي دقيقة مكتملتين متتاليتين تحت الـ VWAP أو EMA9 مع بقاء السعر تحتهما.
    3) هبوط بيعي حاد على الدقيقة (<= -1.5%) بفوليوم مضاعف (>= 2.0x) قبل الوصول للوقف الثابت.
    """
    if sess_code == "closed" or not s or not s.get("symbol"):
        return None
    dt_ny = ny_now or datetime.now(NY_TZ)
    sym_u = str(s["symbol"]).strip().upper()
    bars_1m_raw = _INTRADAY_1M_CACHE.get(sym_u) or []
    bars_1m = _filter_bars_for_session(bars_1m_raw, sess_code)
    active_1m = [b for b in bars_1m if float(b.get("volume") or 0.0) > 0]
    if len(active_1m) < 2:
        return None

    live_px = float(parse_num(s.get("price")) or active_1m[-1]["close"] or 0.0)
    if live_px <= 0:
        return None
    entry_px = float(parse_num((open_hist_rec or {}).get("ref_price")) or parse_num(s.get("entry")) or live_px)
    stop_px = float(parse_num((open_hist_rec or {}).get("stop")) or parse_num(s.get("stop")) or 0.0)
    vwap_px = float(parse_num(s.get("vwap")) or 0.0)
    ema9_5m = float(parse_num(s.get("ema9_5m")) or parse_num(s.get("ma20")) or 0.0)

    closes_1m = [float(b["close"]) for b in active_1m]
    ema9_1m = float(pd.Series(closes_1m).ewm(span=9, adjust=False).mean().iloc[-1]) if len(closes_1m) >= 3 else ema9_5m

    gain_from_entry_pct = (((live_px - entry_px) / entry_px) * 100.0) if entry_px > 0 else 0.0
    peak_open_pct = max(
        gain_from_entry_pct,
        float(parse_num((open_hist_rec or {}).get("max_pct")) or 0.0),
    )

    completed_1m = [b for b in active_1m if (dt_ny - b["dt_ny"]).total_seconds() >= 45.0]
    eval_bars = [b for b in active_1m if (dt_ny - b["dt_ny"]).total_seconds() >= 25.0] or completed_1m
    if not eval_bars:
        return {"code": "healthy_1m", "severity": "ok", "badge": "🟢 نبض 1د سليم", "message": ""}

    sample_vols = sorted(float(b["volume"]) for b in (completed_1m[-10:] if len(completed_1m) >= 3 else active_1m[-10:]))
    med_1m_vol = sample_vols[len(sample_vols) // 2] if sample_vols else 1.0
    med_1m_vol = max(med_1m_vol, 1.0)

    last_b = eval_bars[-1]
    bo = float(last_b.get("open") or last_b["close"])
    bh = float(last_b["high"])
    bl = float(last_b["low"])
    bc = float(last_b["close"])
    bv = float(last_b.get("volume") or 0.0)
    b_rng = max(bh - bl, 1e-6)
    b_rng_pct = (b_rng / max(bl, 1e-6)) * 100.0
    upper_wick_ratio = (bh - max(bo, bc)) / b_rng
    bar_chg_pct = ((bc - bo) / max(bo, 1e-6)) * 100.0
    vol_mult = bv / med_1m_vol

    # الإشارة 1: شمعة انعكاس أو تصريف فوق +12% ربح (لحماية الأرباح يدوياً)
    if peak_open_pct >= 12.0 or gain_from_entry_pct >= 12.0:
        is_1m_shooting_star = (b_rng_pct >= 1.3 and upper_wick_ratio >= 0.55 and bc <= bo * 1.002)
        is_1m_heavy_red_rev = (bar_chg_pct <= -0.9 and vol_mult >= 1.85)
        if is_1m_shooting_star or is_1m_heavy_red_rev:
            pat_lbl = "ذيل تصريف علوي" if is_1m_shooting_star else f"شمعة بيعية بفوليوم {vol_mult:.1f}x"
            return {
                "code": "reversal_above_12pct",
                "severity": "profit",
                "badge": "💰 تنبيه جني ربح 1د (+12%+)",
                "message": f"رُصد {pat_lbl} على شمعة الدقيقة بعد بلوغ +{peak_open_pct:.1f}% — فكّر بتأمين جزء من الربح يدوياً."
            }

    # الإشارة 2: إغلاق شمعتي دقيقة مكتملتين متتاليتين تحت الـ VWAP أو EMA9
    if len(completed_1m) >= 2:
        c_prev, c_last = completed_1m[-2], completed_1m[-1]
        p1, p2 = float(c_prev["close"]), float(c_last["close"])
        broke_vwap_2x = (vwap_px > 0 and p1 < vwap_px * 0.997 and p2 < vwap_px * 0.997 and live_px < vwap_px * 0.998)
        ref_ema = ema9_5m if ema9_5m > 0 else ema9_1m
        broke_ema_2x = (
            ref_ema > 0
            and p1 < ref_ema * 0.995
            and p2 < ref_ema * 0.995
            and live_px < ref_ema * 0.996
            and (vwap_px <= 0 or live_px < vwap_px)
        )
        if broke_vwap_2x or broke_ema_2x:
            lvl_name = f"VWAP (${round_px(vwap_px)})" if broke_vwap_2x else f"EMA9 (${round_px(ref_ema)})"
            return {
                "code": "two_1m_below_support",
                "severity": "danger",
                "badge": "⚠️ تحذير خروج 1د (إغلاق شمعتين تحت الدعم)",
                "message": f"أغلقت شمعتا دقيقة متتاليتان تحت {lvl_name} — ضعف لحظي واضح قبل الوقف الثابت."
            }

    # الإشارة 3: هبوط حاد بفوليوم بيعي عالٍ على الدقيقة قبل الوصول للوقف الثابت
    if (
        bar_chg_pct <= -1.5
        and vol_mult >= 2.0
        and (bv * live_px) >= 12_000.0
        and (stop_px <= 0 or live_px > stop_px)
    ):
        return {
            "code": "high_vol_drop_1m",
            "severity": "warn",
            "badge": "🚨 ضغط بيعي 1د عالي الفوليوم",
            "message": f"هبوط دقيقة حاد ({bar_chg_pct:+.1f}%) بفوليوم بيعي {vol_mult:.1f}x قبل الوقف الثابت (${round_px(stop_px)})."
        }

    return {
        "code": "healthy_1m",
        "severity": "ok",
        "badge": "🟢 نبض 1د سليم",
        "message": ""
    }


def enrich_final_cards_advisories(cards, history_list, session, batch_df_daily=None, ny_now=None):
    """تزويد جميع الكروت النهائية المعروضة (مساراتك + جيميناي + المقاعد المثبتة) بالأهداف الهجينة وتنبيه الخروج الذكي 1د"""
    if not cards:
        return cards
    dt_ny = ny_now or datetime.now(NY_TZ)
    scode = session.get("code", "regular")
    today_ny_str = dt_ny.strftime("%Y-%m-%d")
    from_str = (dt_ny - timedelta(days=3)).strftime("%Y-%m-%d")

    syms_final = [s["symbol"] for s in cards if s.get("symbol")]
    if scode != "closed" and syms_final:
        fetch_batch_1m_crowd_bars(syms_final)

    open_map = {
        h["symbol"]: h for h in (history_list or [])
        if h.get("symbol") and not h.get("closed")
    }
    for s in cards:
        sym = s.get("symbol")
        if not sym:
            continue
        df_d = extract_symbol_df(batch_df_daily, sym, single_mode=False, min_bars=1) if batch_df_daily is not None else None
        intra_5m = _INTRADAY_5M_CACHE.get((sym.upper(), from_str, today_ny_str)) or []
        today_5m = [b for b in intra_5m if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str] or intra_5m

        hyb = compute_hybrid_targets_advisory(s, df=df_d, intraday_bars=today_5m)
        if hyb:
            s["hybrid_targets"] = hyb
        s["smart_exit_1m"] = evaluate_1m_smart_exit_advisory(
            s, open_hist_rec=open_map.get(sym), sess_code=scode, ny_now=dt_ny
        )
    return cards



def check_former_runner(df):
    if df is None or df.empty:
        return False, 0.0
    try:
        df = _flatten_ohlcv_df(df)
        close = _safe_series(df, "Close")
        high = _safe_series(df, "High")
        if len(close) < 5:
            return False, 0.0
        prev_close = close.shift(1)
        close_pct = ((close - prev_close) / prev_close.replace(0, 1e-9)) * 100
        high_pct = ((high - prev_close) / prev_close.replace(0, 1e-9)) * 100
        max_close_spike = float(close_pct.max()) if not close_pct.empty else 0.0
        max_high_spike = float(high_pct.max()) if not high_pct.empty else 0.0
        best_spike = round(max(max_close_spike, max_high_spike), 0)
        is_runner = (max_close_spike >= 30.0) or (max_high_spike >= 40.0)
        return is_runner, best_spike
    except Exception:
        return False, 0.0


def analyze_candle_behavior(df, live_price=None, live_vol=None, float_num=None, has_today_bar=True):
    """فحص سلوك شموع وايكوف عند القاع مع مراعاة عدم وجود شمعة يومية لليوم قبل الافتتاح الرسمي"""
    if df is None or df.empty or len(df) < 2:
        return False, []
    try:
        df = _flatten_ohlcv_df(df)
        close_ser = _safe_series(df, "Close")
        vol_series = _safe_series(df, "Volume")
        if has_today_bar:
            o = float(_safe_series(df, "Open").iloc[-1])
            h = float(_safe_series(df, "High").iloc[-1])
            l = float(_safe_series(df, "Low").iloc[-1])
            c = float(live_price) if (live_price and live_price > 0) else float(close_ser.iloc[-1])
            h = max(h, c)
            l = min(l, c)
            prev_c = float(close_ser.iloc[-2])
            curr_vol = float(live_vol) if (live_vol is not None and live_vol > 0) else float(vol_series.iloc[-1])
            med_vol10 = float(vol_series.iloc[:-1].tail(10).median()) if len(vol_series) >= 6 else float(vol_series.tail(10).median())
        else:
            prev_c = float(close_ser.iloc[-1])
            c = float(live_price) if (live_price and live_price > 0) else prev_c
            o = prev_c
            h = max(prev_c, c)
            l = min(prev_c, c)
            curr_vol = float(live_vol) if (live_vol is not None and live_vol > 0) else 0.0
            med_vol10 = float(vol_series.tail(10).median()) if len(vol_series) >= 5 else max(curr_vol, 1.0)
        high_float_dump = bool(float_num and float_num > 0 and (curr_vol / float_num) >= 0.28 and c < prev_c)

        rng = max(h - l, 1e-6)
        body = abs(c - o)
        lower_wick = min(o, c) - l

        is_doji = (body / rng) <= 0.30 and (c >= l + rng * 0.48)
        is_hammer = (lower_wick / rng) >= 0.38 and (body / rng) <= 0.45 and (c >= o * 0.995)
        is_green_bounce = (c > o * 1.005) and (prev_c <= 0 or c >= prev_c * 0.995)
        is_vol_dryup = (not high_float_dump) and med_vol10 > 0 and (curr_vol <= med_vol10 * 0.95) and curr_vol < 1_500_000

        signals = []
        if is_hammer:
            signals.append("ذيل سفلي / مطرقة")
        elif is_green_bounce:
            signals.append("ارتداد أخضر")
        elif is_doji:
            signals.append("شمعة دوجي")
        if is_vol_dryup:
            signals.append("جفاف بيع سابق")

        has_confirmation = is_hammer or is_green_bounce or (is_doji and is_vol_dryup)
        return has_confirmation, signals
    except Exception:
        return False, []


def sym_in_level(df, symbol, level):
    try:
        return symbol in df.columns.get_level_values(level)
    except Exception:
        return False


def extract_symbol_df(batch_df, symbol, single_mode=False, min_bars=1):
    """استخراج وتسطيح الشموع اليومية من كاش الذاكرة السريع O(1) أو الجدول الجماعي مع مساندة Polygon"""
    sym_u = str(symbol or "").strip().upper()
    if isinstance(batch_df, dict):
        cached_sub = batch_df.get(sym_u)
        if cached_sub is not None and not cached_sub.empty and len(cached_sub) >= min_bars:
            return cached_sub
        sub = None
    else:
        sub = _extract_yf_ticker_subdf(batch_df, sym_u, single_mode=single_mode, convert_ny_tz=False)
    if sub is not None and not sub.empty:
        sub = sub.dropna(how="all")
        if len(sub) >= min_bars:
            return sub
    poly_df = fetch_polygon_daily_df(symbol)
    if poly_df is not None and len(poly_df) >= min_bars:
        return _flatten_ohlcv_df(poly_df)
    return None

def analyze_sentiment(title):
    t = title.lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in t)
    neg = sum(1 for w in NEGATIVE_WORDS if w in t)
    if pos > neg:
        return "positive"
    elif neg > pos:
        return "negative"
    return "neutral"


def is_financial_red_flag(title_en):
    t = str(title_en or "").lower().strip()
    if not t:
        return False

    if any(phrase in t for phrase in STRICT_RED_FLAGS):
        return True

    if re.search(r"\bofferings?\b", t):
        if not any(prod in t for prod in PRODUCT_OFFERING_PATTERNS):
            if any(ctx in t for ctx in FINANCIAL_OFFERING_CONTEXT):
                return True

    if re.search(r"\bwarrants?\b", t):
        if any(ctx in t for ctx in WARRANT_EQUITY_CONTEXT):
            return True

    return False


def has_recent_red_flag(news_items, days=3):
    cutoff_dt = now_ksa() - timedelta(days=days)
    for item in (news_items or []):
        title_en = str(item.get("title_en") or item.get("title") or "")
        if is_financial_red_flag(title_en):
            pub_str = str(item.get("published_at") or "")
            if len(pub_str) >= 10:
                try:
                    pub_dt = datetime.strptime(pub_str[:10], "%Y-%m-%d").replace(tzinfo=KSA_TZ)
                    if pub_dt >= cutoff_dt:
                        return True
                except Exception:
                    return True
            else:
                return True
    return False


def has_fresh_positive_catalyst(news_items, days=2):
    """التحقق من وجود خبر محفز إيجابي حديث خلال آخر 48 ساعة لدعم استمرارية الحركة"""
    cutoff_dt = now_ksa() - timedelta(days=days)
    for item in (news_items or []):
        title_en = str(item.get("title_en") or item.get("title") or "")
        if not title_en or is_financial_red_flag(title_en):
            continue
        if item.get("sentiment") == "positive":
            pub_str = str(item.get("published_at") or "")
            if len(pub_str) >= 10:
                try:
                    pub_dt = datetime.strptime(pub_str[:10], "%Y-%m-%d").replace(tzinfo=KSA_TZ)
                    if pub_dt >= cutoff_dt:
                        return True
                except Exception:
                    return True
            else:
                return True
    return False


def _sec_throttle_wait():
    """تنظيم معدل طلبات SEC EDGAR بأمان عبر الخيوط المتعددة (<= 8 طلبات/ثانية)"""
    global _LAST_SEC_REQ_TS
    with _SEC_LOCK:
        now_t = time.time()
        wait_s = 0.125 - (now_t - _LAST_SEC_REQ_TS)
        if wait_s > 0:
            time.sleep(wait_s)
        _LAST_SEC_REQ_TS = time.time()


def load_sec_cik_map():
    """تحميل خريطة الرموز إلى أرقام CIK الرسمية من SEC EDGAR مع إعادة المحاولة عند الأعطال العابرة وتجديد يومي"""
    global SEC_CIK_MAP, SEC_CIK_LOADED, _SEC_CIK_LOADED_TS, _SEC_CIK_FAIL_TS
    now_t = time.time()
    if SEC_CIK_LOADED and SEC_CIK_MAP and (now_t - _SEC_CIK_LOADED_TS) < 86400:
        return
    if not SEC_CIK_MAP and (now_t - _SEC_CIK_FAIL_TS) < 60.0:
        return
    with _SEC_LOCK:
        now_t = time.time()
        if SEC_CIK_LOADED and SEC_CIK_MAP and (now_t - _SEC_CIK_LOADED_TS) < 86400:
            return
        if not SEC_CIK_MAP and (now_t - _SEC_CIK_FAIL_TS) < 60.0:
            return
        try:
            r = http_request("GET", "https://www.sec.gov/files/company_tickers.json", headers=SEC_HEADERS, timeout=7)
            if r.status_code == 200:
                bump_source_health("sec_edgar", ok=True)
                payload = r.json() or {}
                rows = payload.values() if isinstance(payload, dict) else payload
                mapping = {}
                for entry in rows:
                    if isinstance(entry, dict) and entry.get("ticker") and entry.get("cik_str"):
                        t_sym = str(entry["ticker"]).strip().upper()
                        mapping[t_sym] = str(entry["cik_str"]).strip().zfill(10)
                if len(mapping) > 100:
                    SEC_CIK_MAP = mapping
                    SEC_CIK_LOADED = True
                    _SEC_CIK_LOADED_TS = now_t
                    _SEC_CIK_FAIL_TS = 0.0
                    print(f"[SEC EDGAR] Loaded CIK directory for {len(SEC_CIK_MAP)} tickers")
                    return
            _SEC_CIK_FAIL_TS = now_t
            bump_source_health("sec_edgar", ok=False, err_msg=f"HTTP {r.status_code}")
        except Exception as e:
            _SEC_CIK_FAIL_TS = now_t
            clean_err = redact_secrets(e)
            bump_source_health("sec_edgar", ok=False, err_msg=clean_err)
            print(f"[SEC EDGAR] Directory load skipped: {clean_err}")


def check_sec_silent_dilution(symbol, days=5, is_ipo_today=False):
    """فحص إفصاحات SEC EDGAR لآخر 5 أيام مع تصفير فوري لكاش الفلوت وعدد الأسهم عند رصد تخفيف"""
    sym = str(symbol or "").strip().upper()
    if not sym or is_ipo_today or sym in IPO_TODAY_SYMS:
        return None
    now_t = time.time()
    with _CACHE_LOCK:
        if sym in SEC_FILING_CACHE and (now_t - float(_SEC_FILING_TS.get(sym) or 0.0)) <= SEC_FILING_CLEAN_TTL_SEC:
            cached_form = SEC_FILING_CACHE[sym]
            if cached_form:
                invalidate_dilution_caches(sym)
            return cached_form

    load_sec_cik_map()
    if not SEC_CIK_MAP:
        return None

    cik10 = SEC_CIK_MAP.get(sym)
    if not cik10:
        with _CACHE_LOCK:
            SEC_FILING_CACHE[sym] = None
            _SEC_FILING_TS[sym] = now_t
        return None

    cutoff_str = (datetime.now(NY_TZ) - timedelta(days=days)).strftime("%Y-%m-%d")
    detected_form = None
    verified_ok = False
    try:
        _sec_throttle_wait()
        url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
        r = http_request("GET", url, headers=SEC_HEADERS, timeout=6)
        if r.status_code == 200:
            verified_ok = True
            bump_source_health("sec_edgar", ok=True)
            recent = (((r.json() or {}).get("filings") or {}).get("recent")) or {}
            forms = recent.get("form") or []
            dates = recent.get("filingDate") or []
            for f_code, f_date in zip(forms[:25], dates[:25]):
                f_up = str(f_code or "").strip().upper()
                d_s = str(f_date or "").strip()[:10]
                if d_s and d_s < cutoff_str:
                    break
                if f_up in SEC_TOXIC_FORMS:
                    detected_form = f_up
                    break
        else:
            bump_source_health("sec_edgar", ok=False, err_msg=f"HTTP {r.status_code}")
    except Exception as e:
        bump_source_health("sec_edgar", ok=False, err_msg=redact_secrets(e))
        detected_form = None

    if detected_form:
        invalidate_dilution_caches(sym)

    with _CACHE_LOCK:
        SEC_FILING_CACHE[sym] = detected_form
        _SEC_FILING_TS[sym] = time.time() if verified_ok else (
            time.time() - SEC_FILING_CLEAN_TTL_SEC + SEC_FILING_ERR_RETRY_SEC
        )
    return detected_form


def build_ticker_memory(history, lookback_days=14):
    """بناء ذاكرة سلوكية للرموز من سجل مستوانا لمكافأة الأسهم التي تحترم المستويات وخصم المصائد المتكررة"""
    global TICKER_MEMORY_MAP
    cutoff = (now_ksa() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    stats = {}
    for h in (history or []):
        sym = str(h.get("symbol") or "").strip().upper()
        d_s = str(h.get("ny_date") or h.get("date") or "")
        if not sym or (d_s and d_s < cutoff):
            continue
        rec = stats.setdefault(sym, {"wins": 0, "stops": 0})
        st = str(h.get("status") or "")
        if "حقق هدف" in st:
            rec["wins"] += 1
        elif "الوقف" in st:
            rec["stops"] += 1

    mem = {}
    for sym, rec in stats.items():
        w, l = rec["wins"], rec["stops"]
        if l >= 2 and w == 0:
            mem[sym] = -12.0
        elif l == 1 and w == 0:
            mem[sym] = -5.0
        elif w >= 1 and w >= l:
            mem[sym] = 5.0
        else:
            mem[sym] = 0.0
    TICKER_MEMORY_MAP = mem
    return mem


def refresh_iwm_regime(session_code):
    """استشعار نبض سيولة السمول-كاب العام عبر مؤشر IWM لتعديل التقييم بنعومة (±3 إلى 4 نقاط فقط)"""
    global IWM_REGIME_SCORE
    IWM_REGIME_SCORE = 0.0
    if session_code == "closed":
        return 0.0
    try:
        q = {}
        if session_code in ("pre", "after"):
            q = fetch_tv_batch_extended_quotes(["IWM"], session_code).get("IWM") or {}
        elif FINVIZ_KEY:
            q = fetch_finviz_batch_quotes(["IWM"]).get("IWM") or {}
        if not q:
            q = fetch_tv_batch_extended_quotes(["IWM"], session_code).get("IWM") or {}
        pct = parse_num(q.get("pct"))
        if pct is not None:
            if pct >= 0.45:
                IWM_REGIME_SCORE = 3.0
            elif pct <= -1.0:
                IWM_REGIME_SCORE = -4.0
            print(f"[IWM REGIME] IWM change={pct:+.2f}% -> score adjustment={IWM_REGIME_SCORE:+.1f}")
    except Exception:
        IWM_REGIME_SCORE = 0.0
    return IWM_REGIME_SCORE


_TRANSLATE_CACHE = {}


def _has_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", str(text or "")))


def translate_to_arabic(text):
    """ترجمة موثوقة للعربية عبر 4 مسارات احتياطية مع ترويسة متصفح كاملة والتحقق من وجود حروف عربية"""
    if not text:
        return ""
    src = str(text).strip()
    if not src or _has_arabic(src):
        return src
    if src in _TRANSLATE_CACHE:
        return _TRANSLATE_CACHE[src]

    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/html, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8"
    }

    # المسار 1: Google GTX API مع ترويسة متصفح كاملة
    try:
        r = http_request(
            "GET",
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": src},
            headers=headers,
            timeout=5,
            max_retries=0
        )
        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, list) and payload and isinstance(payload[0], list):
                translated = "".join(str(p[0]) for p in payload[0] if isinstance(p, list) and p and p[0]).strip()
                if translated and _has_arabic(translated):
                    bump_source_health("translator", ok=True)
                    _TRANSLATE_CACHE[src] = translated
                    return translated
    except Exception:
        pass

    # المسار 2: Google Chrome Extension Translate Endpoint (clients5)
    try:
        r = http_request(
            "GET",
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=5,
            max_retries=0
        )
        if r.status_code == 200:
            data = r.json()
            cand = ""
            if isinstance(data, list) and data:
                if isinstance(data[0], str):
                    cand = data[0].strip()
                elif isinstance(data[0], list) and data[0]:
                    cand = str(data[0][0]).strip()
            elif isinstance(data, dict) and data.get("sentences"):
                cand = "".join(str(x.get("trans") or "") for x in data["sentences"]).strip()
            if cand and _has_arabic(cand):
                _TRANSLATE_CACHE[src] = cand
                return cand
    except Exception:
        pass

    # المسار 3: صفحة Google Translate Mobile الخفيفة (نادراً جداً ما تُحظر من السيرفرات السحابية)
    try:
        r = http_request(
            "GET",
            "https://translate.google.com/m",
            params={"sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=5,
            max_retries=0
        )
        if r.status_code == 200 and r.text:
            m = re.search(r'<div[^>]*class="result-container"[^>]*>(.*?)</div>', r.text, re.S)
            if m:
                cand = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
                if cand and _has_arabic(cand):
                    _TRANSLATE_CACHE[src] = cand
                    return cand
    except Exception:
        pass

    # المسار 4: MyMemory Translation API كخط دفاع رابع
    try:
        r = http_request(
            "GET",
            "https://api.mymemory.translated.net/get",
            params={"q": src[:480], "langpair": "en|ar"},
            headers=headers,
            timeout=5,
            max_retries=0
        )
        if r.status_code == 200:
            cand = str(((r.json() or {}).get("responseData") or {}).get("translatedText") or "").strip()
            if cand and _has_arabic(cand):
                _TRANSLATE_CACHE[src] = html.unescape(cand)
                return _TRANSLATE_CACHE[src]
    except Exception:
        pass

    bump_source_health("translator", ok=False, err_msg="all_fallbacks_failed")
    return src


def translate_batch_to_arabic(texts):
    """ترجمة دفعة من العناوين بسرعة لتجنب حظر كثرة الطلبات (Rate Limiting) مع تدقيق فردي لأي عنوان متبقٍ"""
    if not texts:
        return []
    results = list(texts)
    pending_indices = []
    for idx, t in enumerate(texts):
        s = str(t or "").strip()
        if not s or _has_arabic(s):
            results[idx] = s
        elif s in _TRANSLATE_CACHE:
            results[idx] = _TRANSLATE_CACHE[s]
        else:
            pending_indices.append(idx)

    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8"
    }

    for start in range(0, len(pending_indices), 10):
        chunk_idx = pending_indices[start:start + 10]
        clean_lines = [re.sub(r"[\r\n]+", " ", str(texts[i]).strip()) for i in chunk_idx]
        joined = "\n".join(clean_lines)
        batch_ok = False
        try:
            r = http_request(
                "GET",
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": joined},
                headers=headers,
                timeout=7
            )
            if r.status_code == 200:
                payload = r.json()
                if isinstance(payload, list) and payload and isinstance(payload[0], list):
                    full_tr = "".join(str(p[0]) for p in payload[0] if isinstance(p, list) and p and p[0])
                    split_tr = [line.strip() for line in full_tr.split("\n")]
                    if len(split_tr) == len(chunk_idx):
                        batch_ok = True
                        for pos, orig_i in enumerate(chunk_idx):
                            cand = split_tr[pos]
                            if cand and _has_arabic(cand):
                                _TRANSLATE_CACHE[str(texts[orig_i]).strip()] = cand
                                results[orig_i] = cand
                            else:
                                results[orig_i] = translate_to_arabic(texts[orig_i])
        except Exception:
            batch_ok = False

        if not batch_ok:
            for orig_i in chunk_idx:
                results[orig_i] = translate_to_arabic(texts[orig_i])

    return results


def translate_stock_news(stocks):
    """ضمان ترجمة جميع أخبار الأسهم المختارة إلى العربية (حتى للأسهم المرحّلة من مسحة سابقة)"""
    targets = []
    src_titles = []
    for s in (stocks or []):
        for n in (s.get("news") or []):
            n.pop("_translated", None)
            curr_title = str(n.get("title") or "").strip()
            en_title = str(n.get("title_en") or curr_title).strip()
            if en_title and not n.get("title_en"):
                n["title_en"] = en_title
            if en_title and not _has_arabic(curr_title):
                targets.append(n)
                src_titles.append(en_title)

    if targets:
        translated_list = translate_batch_to_arabic(src_titles)
        for n, tr in zip(targets, translated_list):
            if tr:
                n["title"] = tr
    return stocks


def format_iso_or_ts_ksa(val):
    if not val:
        return ""
    try:
        if isinstance(val, (int, float)):
            return datetime.fromtimestamp(int(val), tz=timezone.utc).astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
        s = str(val).strip()
        if "T" in s:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
                return dt.astimezone(KSA_TZ).strftime("%Y-%m-%d | %I:%M %p")
            except Exception:
                continue
    except Exception:
        pass
    return ""


def format_news_time(n, content):
    pub_str = content.get("pubDate") or n.get("pubDate")
    if pub_str:
        res = format_iso_or_ts_ksa(pub_str)
        if res:
            return res
    ts = n.get("providerPublishTime") or content.get("providerPublishTime")
    return format_iso_or_ts_ksa(ts)


# ==================== REAL-TIME DISCOVERY ENGINES ====================

def fetch_tradingview_live_movers(session):
    """رصد لحظي لبداية الزخم والانفجار (شاملاً قفزة آخر 5-15 دقيقة change|15 و volume|15) مع حظر الأسهم الميتة بلا تداول حي"""
    columns = [
        "name", "description", "exchange", "close", "change", "volume",
        "relative_volume_10d_calc", "market_cap_basic", "float_shares_outstanding",
        "RSI", "VWAP", "SMA20",
        "premarket_close", "premarket_change", "premarket_volume",
        "postmarket_close", "postmarket_change", "postmarket_volume",
        "sector", "gap", "update_mode"
    ]
    base_filters = [
        {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
        {"left": "market_cap_basic", "operation": "in_range", "right": [500000, 300000000]}
    ]

    queries = []
    scode = session["code"]
    if scode == "pre":
        queries.append((
            base_filters + [
                {"left": "premarket_close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_SPARK_IPO]},
                {"left": "premarket_change", "operation": "in_range", "right": [2.5, MAX_EXPLOSION_GAIN_PCT]},
                {"left": "premarket_volume", "operation": "greater", "right": 25000}
            ],
            "premarket_volume", "desc", 90
        ))
        queries.append((
            base_filters + [
                {"left": "premarket_close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_SPARK]},
                {"left": "float_shares_outstanding", "operation": "in_range", "right": [10000, MAX_FLOAT_MOMENTUM]},
                {"left": "premarket_change", "operation": "in_range", "right": [1.8, 25.0]},
                {"left": "premarket_volume", "operation": "greater", "right": 18000}
            ],
            "premarket_change", "desc", 70
        ))
    elif scode == "after":
        queries.append((
            base_filters + [
                {"left": "postmarket_close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_SPARK_IPO]},
                {"left": "postmarket_change", "operation": "in_range", "right": [3.5, MAX_EXPLOSION_GAIN_PCT]},
                {"left": "postmarket_volume", "operation": "greater", "right": 30000}
            ],
            "postmarket_volume", "desc", 80
        ))
    else:
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_MOMENTUM]},
                {"left": "change|15", "operation": "in_range", "right": [2.2, 22.0]},
                {"left": "volume|15", "operation": "greater", "right": 30000},
                {"left": "change", "operation": "in_range", "right": [2.0, 28.0]}
            ],
            "volume|15", "desc", 80
        ))
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_SPARK_IPO]},
                {"left": "change", "operation": "in_range", "right": [3.0, MAX_EXPLOSION_GAIN_PCT]},
                {"left": "volume", "operation": "greater", "right": 90000}
            ],
            "relative_volume_10d_calc", "desc", 100
        ))
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_SPARK, MAX_PRICE_SPARK]},
                {"left": "float_shares_outstanding", "operation": "in_range", "right": [10000, MAX_FLOAT_MOMENTUM]},
                {"left": "change", "operation": "in_range", "right": [2.0, 16.0]},
                {"left": "volume", "operation": "greater", "right": 60000}
            ],
            "relative_volume_10d_calc", "desc", 75
        ))
        queries.append((
            base_filters + [
                {"left": "close", "operation": "in_range", "right": [MIN_PRICE_PIVOT, MAX_PRICE_PIVOT]},
                {"left": "RSI", "operation": "in_range", "right": [14, 37.5]},
                {"left": "change|15", "operation": "greater", "right": 0.4},
                {"left": "volume", "operation": "greater", "right": 75000}
            ],
            "RSI", "asc", 60
        ))

    discovered = {}
    tv_headers = dict(BROWSER_HEADERS)
    tv_headers["Content-Type"] = "application/json"
    tv_headers["Origin"] = "https://www.tradingview.com"
    tv_headers["Referer"] = "https://www.tradingview.com/"

    for flt, sort_col, sort_dir, lim in queries:
        try:
            payload = {
                "filter": flt,
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"query": {"types": ["stock", "dr"]}, "tickers": []},
                "columns": columns,
                "sort": {"sortBy": sort_col, "sortOrder": sort_dir},
                "range": [0, lim]
            }
            r = _tv_post(payload, headers=tv_headers, timeout=12)
            if r.status_code != 200:
                continue
            _TV_RUNTIME_STATUS["ok"] = True
            _TV_RUNTIME_STATUS["last_ok_ts"] = time.time()
            rows = (r.json() or {}).get("data") or []
            for item in rows:
                d = item.get("d") or []
                if len(d) < len(columns):
                    continue
                sym = str(d[0] or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue
                exch_tv = str(d[2] or "").upper()
                if exch_tv and not any(ex in exch_tv for ex in ("NASDAQ", "NYSE", "AMEX", "BATS")):
                    continue

                mcap = parse_num(d[7])
                if mcap is not None and mcap > MAX_MARKET_CAP_SMALL:
                    continue

                flt_sh = parse_num(d[8])
                if flt_sh and flt_sh > 0:
                    cache_real_float(sym, flt_sh, is_confirmed_free_float=True)

                reg_c = parse_num(d[3])
                reg_chg = parse_num(d[4]) or 0.0
                reg_vol = parse_num(d[5]) or 0.0
                rvol = parse_num(d[6])
                rsi_tv = parse_num(d[9])
                vwap_tv = parse_num(d[10])
                sma20_tv = parse_num(d[11])
                pm_c, pm_chg, pm_vol = parse_num(d[12]), parse_num(d[13]), parse_num(d[14])
                ah_c, ah_chg, ah_vol = parse_num(d[15]), parse_num(d[16]), parse_num(d[17])
                sector_tv = str(d[18] or "غير محدد")
                if sector_tv and sector_tv != "غير محدد":
                    cache_sector_info(sym, sector=sector_tv, industry=sector_tv)
                tv_row_mode = str(d[20] or "").strip() if len(d) >= 21 else ""
                if tv_row_mode:
                    _TV_RUNTIME_STATUS["modes"].add(tv_row_mode)
                tv_is_delayed = ("delayed" in tv_row_mode.lower())
                if exch_tv:
                    cache_exchange(sym, exch_tv)

                if scode == "pre":
                    if not (pm_c and pm_c > 0 and pm_vol and pm_vol >= 15000):
                        continue
                    live_p = pm_c
                    live_pct = pm_chg if pm_chg is not None else (((pm_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                    live_v = pm_vol
                    rt_ok = not tv_is_delayed
                elif scode == "after":
                    if not (ah_c and ah_c > 0 and ah_vol and ah_vol >= 20000):
                        continue
                    live_p = ah_c
                    live_pct = ah_chg if ah_chg is not None else (((ah_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                    live_v = ah_vol
                    rt_ok = not tv_is_delayed
                else:
                    live_p = reg_c
                    live_pct = reg_chg
                    live_v = reg_vol
                    rt_ok = (scode == "regular") and (not tv_is_delayed)

                if not live_p or live_p < MIN_PRICE_SPARK or live_p > MAX_PRICE_SPARK_IPO:
                    continue

                is_15m_burst = ("15" in sort_col)
                if sym not in discovered or (rt_ok and not discovered[sym].get("rt_confirmed")) or is_15m_burst:
                    prev_burst = bool((discovered.get(sym) or {}).get("tv_15m_burst"))
                    discovered[sym] = {
                        "symbol": sym,
                        "companyName": str(d[1] or sym),
                        "exchangeShortName": normalize_exchange(d[2], symbol=sym),
                        "industry": sector_tv,
                        "sector": sector_tv,
                        "marketCap": mcap,
                        "float_num": flt_sh,
                        "live_price": round_px(live_p),
                        "live_pct": round(float(live_pct or 0.0), 2),
                        "live_vol": float(live_v or 0.0),
                        "rvol_fv": rvol,
                        "rsi_fv": rsi_tv,
                        "vwap_hint": vwap_tv,
                        "sma20_hint": sma20_tv,
                        "tv_15m_burst": bool(is_15m_burst or prev_burst),
                        "rt_confirmed": rt_ok
                    }
        except Exception as e:
            print(f"[TV-SCAN] Error ({sort_col}): {e}")
            continue

    if discovered:
        print(f"[TV-SCAN-{scode.upper()}] Discovered {len(discovered)} live active movers")
    return list(discovered.values())


def prefetch_finviz_exchange_directory():
    """بناء خريطة البورصات الرسمية (NYSE / AMEX / NASDAQ) مباشرة من اشتراك Finviz Elite مرة كل 12 ساعة دون الحاجة لـ TradingView"""
    global _FV_EXCH_DIR_TS
    if not FINVIZ_KEY:
        return
    now_t = time.time()
    if _FV_EXCH_DIR_TS > 0 and (now_t - _FV_EXCH_DIR_TS) < 43200 and len(EXCHANGE_CACHE) >= 200:
        return
    loaded_any = False
    for fv_ex_code, norm_ex in (("exch_amex", "AMEX"), ("exch_nyse", "NYSE"), ("exch_nasd", "NASDAQ")):
        rows = finviz_fetch_csv({"v": "111", "f": f"cap_smallunder,sh_price_u20,{fv_ex_code}", "ft": "4"}, timeout=18)
        for r in rows:
            sym_e = _fv_pick(r, "Ticker", "Symbol").strip().upper()
            if sym_e:
                EXCHANGE_CACHE[sym_e] = norm_ex
                loaded_any = True
    if loaded_any:
        _FV_EXCH_DIR_TS = now_t
        print(f"[FINVIZ ELITE] Indexed authoritative exchanges for {len(EXCHANGE_CACHE)} small-cap tickers")


def fetch_finviz_elite_candidates(session):
    """سحب مرشحي الزخم والارتكاز والفلوت الفوري من Finviz Elite عبر العروض القياسية الثابتة (v=111/131/141/171)"""
    if not FINVIZ_KEY:
        return []
    prefetch_finviz_exchange_directory()
    ext_rows_fv = []
    if session["code"] in ("pre", "after"):
        ext_rows_fv = finviz_fetch_csv({"v": "152", "f": "cap_smallunder,sh_price_u20", "ft": "4", "c": "1,61,64,65,66,67,71,72,81,86", "o": "-change"}, timeout=20)

    # سحب كل أسهم Small/Micro/Nano تحت 20$ + استعلام خاص لطرح اليوم (ipo_today بدون أي مؤشرات تاريخية) + إشارة Unusual Volume للفلوت المضغوط
    base_filter = "cap_smallunder,sh_price_u20"
    ov_rows = finviz_fetch_csv({"v": "111", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    own_rows = finviz_fetch_csv({"v": "131", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    tech_rows = finviz_fetch_csv({"v": "171", "f": base_filter, "ft": "4", "o": "-change"}, timeout=22)
    perf_rows = finviz_fetch_csv({"v": "141", "f": "cap_smallunder,sh_price_u20,sh_relvol_o1.3", "ft": "4", "o": "-relvol"}, timeout=18)
    ipo_today_rows = finviz_fetch_csv({"v": "111", "f": "ipo_today,sh_price_u20", "ft": "4", "o": "-volume"}, timeout=14)
    unusual_spark_rows = finviz_fetch_csv({
        "v": "111",
        "s": "ta_unusualvolume",
        "f": "sh_curvol_o50,sh_float_u10,sh_price_u5,sh_relvol_o1.5,ta_change_u2,ta_changeopen_u",
        "ft": "4",
        "o": "-relvol"
    }, timeout=16)
    early_relvol_rows = finviz_fetch_csv({
        "v": "111",
        "f": "sh_curvol_o50,sh_float_u15,sh_price_u5,ta_change_u2,ta_changeopen_u",
        "ft": "4",
        "o": "-relvol"
    }, timeout=16)

    if not ov_rows and not own_rows:
        return []

    by_sym = {}

    for row in ov_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        sec_fv = _fv_pick(row, "Sector")
        ind_fv = _fv_pick(row, "Industry") or sec_fv or "غير محدد"
        cache_sector_info(sym, sector=sec_fv, industry=ind_fv)
        mc_fv0 = parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6)
        if mc_fv0 and mc_fv0 > 0:
            cache_fallback_mcap(sym, mc_fv0)
        by_sym[sym] = {
            "symbol": sym,
            "companyName": _fv_pick(row, "Company") or sym,
            "sector": sec_fv,
            "industry": ind_fv,
            "marketCap": mc_fv0,
            "price": parse_num(_fv_pick(row, "Price")),
            "chg": parse_num(_fv_pick(row, "Change")),
            "vol": parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
        }

    for row in own_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        obj = by_sym.setdefault(sym, {"symbol": sym, "companyName": sym, "industry": "غير محدد"})
        flt = parse_finviz_large_num(_fv_pick(row, "Float", "Shares Float"), default_mult=1e6)
        out_sh = parse_finviz_large_num(_fv_pick(row, "Outstanding", "Shares Outstanding"), default_mult=1e6)
        if out_sh and out_sh > 0:
            cache_shares_outstanding(sym, out_sh)
        if flt and flt > 0:
            cache_real_float(sym, flt, is_confirmed_free_float=True)
            obj["float_num"] = flt
        elif out_sh and out_sh > 0:
            cache_real_float(sym, out_sh, is_confirmed_free_float=False)
            obj["float_num"] = out_sh
        if not obj.get("marketCap"):
            obj["marketCap"] = parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6)
        if not obj.get("price"):
            obj["price"] = parse_num(_fv_pick(row, "Price"))
        if obj.get("chg") is None:
            obj["chg"] = parse_num(_fv_pick(row, "Change"))
        if not obj.get("vol"):
            obj["vol"] = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0

    for row in tech_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if sym in by_sym:
            by_sym[sym]["rsi_fv"] = parse_num(_fv_pick(row, "RSI", "RSI (14)"))
            by_sym[sym]["gap_fv"] = parse_num(_fv_pick(row, "Gap"))

    for row in perf_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if sym in by_sym:
            by_sym[sym]["rvol_fv"] = parse_num(_fv_pick(row, "Rel Volume", "Relative Volume"))

    for row in (ext_rows_fv or []):
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if sym in by_sym:
            by_sym[sym]["_ext_fv"] = {
                "gap": parse_num(_fv_pick(row, "Gap")),
                "rvol": parse_num(_fv_pick(row, "Relative Volume", "Rel Volume")),
                "ah_close": parse_num(_fv_pick(row, "After-Hours Close")),
                "ah_chg": parse_num(_fv_pick(row, "After-Hours Change")),
                "prev_close": parse_num(_fv_pick(row, "Prev Close")),
            }
            p_ext = parse_num(_fv_pick(row, "Price"))
            if p_ext and p_ext > 0:
                by_sym[sym]["price"] = p_ext
            v_ext = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1)
            if v_ext and v_ext > 0:
                by_sym[sym]["vol"] = v_ext

    unusual_spark_syms = set()
    for row in ((unusual_spark_rows or []) + (early_relvol_rows or [])[:45]):
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        unusual_spark_syms.add(sym)
        obj = by_sym.setdefault(sym, {
            "symbol": sym,
            "companyName": _fv_pick(row, "Company") or sym,
            "sector": _fv_pick(row, "Sector"),
            "industry": _fv_pick(row, "Industry") or _fv_pick(row, "Sector") or "غير محدد",
            "marketCap": parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6),
            "price": parse_num(_fv_pick(row, "Price")),
            "chg": parse_num(_fv_pick(row, "Change")),
            "vol": parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
        })
        obj["unusual_vol_signal"] = True

    # درع حماية ضد تجاهل Finviz لفلتر ipo_today عند عدم وجود طرح جديد (لا يمكن أن يتجاوز عدد طروحات اليوم الحقيقية 15 سهماً ولا يكون لها RSI 14 تاريخي)
    valid_fv_ipo_rows = ipo_today_rows if (ipo_today_rows and len(ipo_today_rows) <= 15) else []
    if ipo_today_rows and len(ipo_today_rows) > 15:
        print(f"[FINVIZ IPO GUARD] Ignored broad fallback response ({len(ipo_today_rows)} rows) for ipo_today")

    for row in valid_fv_ipo_rows:
        sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
        if not is_clean_common_ticker(sym):
            continue
        obj = by_sym.setdefault(sym, {
            "symbol": sym,
            "companyName": _fv_pick(row, "Company") or sym,
            "sector": _fv_pick(row, "Sector"),
            "industry": _fv_pick(row, "Industry") or _fv_pick(row, "Sector") or "غير محدد",
            "marketCap": parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6),
            "price": parse_num(_fv_pick(row, "Price")),
            "chg": parse_num(_fv_pick(row, "Change")),
            "vol": parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
        })
        # السهم المطروح اليوم فعلياً لا يملك RSI (14) تاريخي في Finviz
        if obj.get("rsi_fv") is None:
            obj["fv_ipo_hint"] = True

    momentum_pool = {}
    pivot_pool = {}
    spark_pool = {}
    min_vol_mom = 15_000 if session["code"] in ("pre", "after") else 80_000

    for sym, d in by_sym.items():
        prc = d.get("price")
        rsi_hint = d.get("rsi_fv")
        is_ipo_td = bool(sym in POLYGON_CONFIRMED_IPO_SYMS or (d.get("fv_ipo_hint") and rsi_hint is None))
        is_uv_sig = bool(d.get("unusual_vol_signal") or sym in unusual_spark_syms)
        max_p_gate = MAX_PRICE_SPARK_IPO if is_ipo_td else MAX_PRICE_MOMENTUM
        if prc is None or prc < MIN_PRICE_SPARK or prc > max_p_gate:
            continue
        mcap = get_live_market_cap(sym, prc, fallback_mcap=d.get("marketCap"))
        if mcap is not None and mcap > MAX_MARKET_CAP_SMALL and not is_ipo_td:
            continue

        ext_meta = d.get("_ext_fv") or {}
        ah_p = ext_meta.get("ah_close")
        ah_chg = ext_meta.get("ah_chg")
        prev_c_fv = ext_meta.get("prev_close")

        pct = d.get("chg") if d.get("chg") is not None else 0.0
        gap = d.get("gap_fv") if d.get("gap_fv") is not None else ext_meta.get("gap")
        rt_fv_ok = (session["code"] == "regular")
        if session["code"] == "after":
            if ah_p and ah_p > 0:
                prc = ah_p
                pct = ah_chg if ah_chg is not None else (((ah_p - prev_c_fv) / prev_c_fv * 100.0) if prev_c_fv else pct)
                rt_fv_ok = True
            else:
                continue
        elif session["code"] == "pre":
            if gap is not None and abs(gap) > abs(pct):
                pct = gap
            # في Finviz Elite يتحدث Price و Gap لحظياً من 4:00 فجراً؛ نتأكد من تغيره عن إغلاق أمس لمنع الأسهم النائمة
            if (prev_c_fv and abs(prc - prev_c_fv) > 1e-4) or (gap is not None and abs(gap) >= 0.2):
                rt_fv_ok = True

        vol = float(d.get("vol") or 0.0)
        flt = d.get("float_num")
        rvol = d.get("rvol_fv") or ext_meta.get("rvol") or (3.2 if is_uv_sig else 0.0)

        item = {
            "symbol": sym,
            "companyName": d.get("companyName") or sym,
            "sector": d.get("sector") or "",
            "industry": d.get("industry") or "غير محدد",
            "exchangeShortName": EXCHANGE_CACHE.get(sym, ""),
            "marketCap": mcap,
            "float_num": flt,
            "live_price": round_px(prc),
            "live_pct": round(float(pct), 2),
            "live_vol": vol,
            "prev_close": prev_c_fv,
            "rvol_fv": rvol if rvol > 0 else None,
            "rsi_fv": rsi_hint,
            "is_ipo_today": is_ipo_td,
            "fv_ipo_hint": bool(d.get("fv_ipo_hint")),
            "unusual_vol_signal": is_uv_sig,
            "rt_confirmed": rt_fv_ok,
            "price_source": "finviz_elite"
        }

        # أ) مرشحو مسار الانفجار والشرارة والطرح (طرح اليوم مثل SMJF + انفجار تدوير الفلوت حتى +85% + شرارة القاعدة الهادئة)
        rot_fv = (vol / flt) if (flt and flt > 0) else 0.0
        if is_ipo_td and MIN_PRICE_MOMENTUM <= prc <= MAX_PRICE_SPARK_IPO and vol >= 20_000:
            obj_s = dict(item)
            obj_s["_rank"] = 54.0 + min(vol / 100_000, 25.0) + max(0.0, min(pct, 25.0))
            spark_pool[sym] = obj_s
        elif (
            MIN_PRICE_SPARK <= prc <= MAX_PRICE_SPARK
            and 1.5 <= pct <= MAX_EXPLOSION_GAIN_PCT
            and (
                is_uv_sig
                or rvol >= 1.8
                or rot_fv >= (0.08 if session["code"] in ("pre", "after") else 0.22)
                or (flt and flt <= 8_000_000 and pct <= 22.0 and vol >= (25_000 if session["code"] in ("pre", "after") else 50_000))
            )
            and vol >= (25_000 if session["code"] in ("pre", "after") else 50_000)
            and is_float_allowed("spark", flt, sym)
        ):
            obj_s = dict(item)
            uv_b = 14.0 if is_uv_sig else 0.0
            flt_b = 14.0 if (flt and flt <= 5_000_000) else (8.0 if (flt and flt <= 10_000_000) else 3.0)
            rot_b = min(rot_fv * 20.0, 22.0)
            early_b = 10.0 if (2.0 <= pct <= 14.0) else 3.0
            obj_s["_rank"] = uv_b + flt_b + rot_b + early_b + min(rvol * 3.5, 22.0) + min(vol / 200_000, 15.0)
            spark_pool[sym] = obj_s

        # ب) مرشحو مسار الزخم الرشيق ($0.35 - $5.50 وفلوت <= 12M — مكافأة بداية الموجة +3%..+16%)
        if (sym not in POLYGON_CONFIRMED_IPO_SYMS) and MIN_PRICE_MOMENTUM <= prc <= MAX_PRICE_MOMENTUM:
            if 2.8 <= pct <= MAX_MOMENTUM_GAIN_PCT and (pct >= 4.5 or vol >= min_vol_mom or rvol >= 1.8):
                if is_float_allowed("momentum", flt, sym):
                    obj_m = dict(item)
                    sweet_gain = 24.0 if (3.5 <= pct <= 16.0) else (16.0 if pct <= 26.0 else max(8.0, 38.0 - pct))
                    obj_m["_rank"] = sweet_gain + min(vol / 250_000, 20.0) + min(rvol * 3.5, 22.0)
                    momentum_pool[sym] = obj_m

        # ج) مرشحو مسار ارتكاز VCP الصاعد (السوق الرسمي فقط + استبعاد التسييل العنيف والأسهم الميتة)
        if (
            session["code"] in ("regular", "closed")
            and (sym not in POLYGON_CONFIRMED_IPO_SYMS)
            and MIN_PRICE_PIVOT <= prc <= MAX_PRICE_PIVOT
            and -12.0 <= pct <= 5.5
            and vol >= 75_000
            and rot_fv < 0.30
        ):
            if (rsi_hint is None or 14.0 <= rsi_hint <= 37.0) and is_float_allowed("pivot", flt, sym):
                obj_p = dict(item)
                micro_bonus = 8.0 if (flt and flt <= 10_000_000) else 3.0
                rsi_bonus = max(0.0, (37.0 - rsi_hint) * 0.7) if rsi_hint is not None else 0.0
                obj_p["_rank"] = min(vol / 100_000, 12.0) + micro_bonus + rsi_bonus
                pivot_pool[sym] = obj_p

    top_spk = sorted(spark_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:45]
    top_mom = sorted(momentum_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:105]
    top_piv = sorted(pivot_pool.values(), key=lambda x: x.get("_rank", 0), reverse=True)[:85]
    combined = {}
    for x in (top_spk + top_mom + top_piv):
        s_k = x["symbol"]
        if s_k not in combined:
            combined[s_k] = x
        else:
            combined[s_k]["is_ipo_today"] = bool(combined[s_k].get("is_ipo_today") or x.get("is_ipo_today"))
            combined[s_k]["unusual_vol_signal"] = bool(combined[s_k].get("unusual_vol_signal") or x.get("unusual_vol_signal"))
    print(f"[FINVIZ ELITE] Parsed {len(by_sym)} tickers -> Momentum: {len(top_mom)} | Pivot: {len(top_piv)} | Spark/IPO: {len(top_spk)}")
    return list(combined.values())


def fetch_polygon_snapshot_gainers(session):
    """اكتشاف إضافي عبر Polygon / Massive Gainers Snapshot (يشمل البري-ماركت والسوق الرسمي والأفتر-آورز)"""
    if not POLYGON_KEY:
        return []
    data = polygon_get("/v2/snapshot/locale/us/markets/stocks/gainers", {"include_otc": "false"}, timeout=10)
    tickers = data.get("tickers") or []
    found = []
    for t in tickers:
        if not isinstance(t, dict):
            continue
        sym = str(t.get("ticker") or "").strip().upper()
        if not is_clean_common_ticker(sym):
            continue
        day_obj = t.get("day") or {}
        min_obj = t.get("min") or {}
        prev_obj = t.get("prevDay") or {}
        prc = parse_num(min_obj.get("c")) or parse_num(day_obj.get("c")) or parse_num((t.get("lastTrade") or {}).get("p"))
        pct = parse_num(t.get("todaysChangePerc")) or 0.0
        vol = parse_num(day_obj.get("v")) or parse_num(min_obj.get("av")) or 0.0
        prev_c = parse_num(prev_obj.get("c"))
        if not prc or prc < MIN_PRICE_SPARK or prc > MAX_PRICE_SPARK_IPO or pct > MAX_EXPLOSION_GAIN_PCT:
            continue
        found.append({
            "symbol": sym,
            "companyName": sym,
            "exchangeShortName": EXCHANGE_CACHE.get(sym, ""),
            "industry": "غير محدد",
            "marketCap": None,
            "live_price": round(float(prc), 3),
            "live_pct": round(float(pct), 2),
            "live_vol": float(vol),
            "prev_close": prev_c,
            "rt_confirmed": False  # باقة Starter متأخرة 15 دقيقة لذا يتم تحديث السعر لاحقاً من Finviz/TV/5m
        })
    if found:
        print(f"[POLYGON SNAPSHOT] Discovered {len(found)} top gainers")
    return found


def fetch_yahoo_live_movers(session):
    movers = {}
    scr_ids = ["day_gainers", "most_actives", "small_cap_gainers"]
    for scr_id in scr_ids:
        try:
            url = f"https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&scrIds={scr_id}&count=60"
            r = http_request("GET", url, headers=BROWSER_HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            quotes = (((r.json().get("finance") or {}).get("result") or [{}])[0]).get("quotes") or []
            for q in quotes:
                sym = str(q.get("symbol") or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue
                if session["code"] == "pre" and q.get("preMarketPrice"):
                    prc = parse_num(q.get("preMarketPrice"))
                    pct = parse_num(q.get("preMarketChangePercent")) or 0.0
                    rt_ok = True
                elif session["code"] == "after" and q.get("postMarketPrice"):
                    prc = parse_num(q.get("postMarketPrice"))
                    pct = parse_num(q.get("postMarketChangePercent")) or 0.0
                    rt_ok = True
                else:
                    prc = parse_num(q.get("regularMarketPrice"))
                    pct = parse_num(q.get("regularMarketChangePercent")) or 0.0
                    rt_ok = session["code"] == "regular"

                vol = parse_num(q.get("regularMarketVolume")) or 0.0
                mcap = parse_num(q.get("marketCap"))
                if prc is None or prc < MIN_PRICE_SPARK or prc > MAX_PRICE_SPARK_IPO or pct > MAX_EXPLOSION_GAIN_PCT:
                    continue
                if mcap is not None and mcap > MAX_MARKET_CAP_SMALL:
                    continue
                if sym not in movers:
                    movers[sym] = {
                        "symbol": sym,
                        "companyName": q.get("shortName") or q.get("longName") or sym,
                        "marketCap": mcap,
                        "exchangeShortName": normalize_exchange(q.get("exchange"), symbol=sym),
                        "industry": "غير محدد",
                        "live_price": round(float(prc), 3),
                        "live_pct": round(float(pct), 2),
                        "live_vol": float(vol),
                        "rt_confirmed": rt_ok
                    }
        except Exception:
            continue
    return list(movers.values())


def _get_watched_debut_symbols():
    """جلب رموز الطروحات الجديدة تحت المراقبة المباشرة لفك المزاد (مثل SMJF + متغير WATCH_TICKERS + data.json)"""
    syms = set(DEFAULT_WATCHED_DEBUTS)
    env_w = os.getenv("WATCH_TICKERS") or ""
    for tok in re.split(r"[,\s]+", env_w):
        t_clean = tok.strip().upper()
        if is_clean_common_ticker(t_clean):
            syms.add(t_clean)
    try:
        old_d = load_existing_data()
        for tok in (old_d.get("watched_tickers") or []):
            t_clean = str(tok or "").strip().upper()
            if is_clean_common_ticker(t_clean):
                syms.add(t_clean)
    except Exception:
        pass
    return syms


def fetch_nasdaq_official_ipos_today():
    """رصد طروحات ناسداك الرسمية لليوم أو آخر 48 ساعة مباشرة من تقويم ناسداك الرسمي (يلتقط أسهم مثل SMJF قبل أول صفقة)"""
    ny_now = datetime.now(NY_TZ)
    month_param = ny_now.strftime("%Y-%m")
    valid_dates = {
        (ny_now - timedelta(days=1)).strftime("%m/%d/%Y"),
        ny_now.strftime("%m/%d/%Y"),
        (ny_now + timedelta(days=1)).strftime("%m/%d/%Y"),
        (ny_now - timedelta(days=1)).strftime("%Y-%m-%d"),
        ny_now.strftime("%Y-%m-%d"),
        (ny_now + timedelta(days=1)).strftime("%Y-%m-%d"),
    }
    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }
    found = {}
    try:
        r = http_request("GET", f"https://api.nasdaq.com/api/ipo/calendar?date={month_param}", headers=headers, timeout=8)
        if r.status_code == 200:
            data = (r.json() or {}).get("data") or {}
            priced_rows = ((data.get("priced") or {}).get("rows")) or []
            upcoming_rows = (((data.get("upcoming") or {}).get("upcomingTable") or {}).get("rows")) or []
            for src_tag, rows in (("priced", priced_rows), ("upcoming", upcoming_rows)):
                for row in (rows or []):
                    if not isinstance(row, dict):
                        continue
                    sym = str(row.get("proposedTickerSymbol") or row.get("symbol") or "").strip().upper()
                    if not is_clean_common_ticker(sym):
                        continue
                    dt_raw = str(row.get("pricedDate") or row.get("expectedPriceDate") or "").strip()
                    if not dt_raw or dt_raw not in valid_dates:
                        continue
                    today_exact_set = {ny_now.strftime("%m/%d/%Y"), ny_now.strftime("%Y-%m-%d")}
                    is_exact_today_debut = (dt_raw in today_exact_set)
                    exch = str(row.get("proposedExchange") or "").upper()
                    if any(bad in exch for bad in ("OTC", "PINK")):
                        continue
                    norm_ipo_exch = normalize_exchange(exch, symbol=sym, default="NASDAQ")
                    raw_p = str(row.get("proposedSharePrice") or "").split("-")[0].strip()
                    issue_p = parse_num(raw_p)
                    offered = parse_num(row.get("sharesOffered"))
                    comp = str(row.get("companyName") or sym).strip()
                    if is_exact_today_debut:
                        IPO_TODAY_SYMS.add(sym)
                        POLYGON_CONFIRMED_IPO_SYMS.add(sym)
                    if offered and offered > 0:
                        cache_real_float(sym, offered, is_confirmed_free_float=True)
                    TODAY_IPO_META[sym] = {
                        "symbol": sym,
                        "company": comp,
                        "issue_price": issue_p,
                        "float_num": offered,
                        "date": dt_raw or ny_now.strftime("%Y-%m-%d"),
                        "source": f"Nasdaq IPO ({src_tag})"
                    }
                    found[sym] = {
                        "symbol": sym,
                        "companyName": comp,
                        "exchangeShortName": norm_ipo_exch,
                        "industry": "طرح جديد (IPO)",
                        "marketCap": None,
                        "float_num": offered,
                        "issue_price": issue_p,
                        "live_price": round_px(issue_p) if (issue_p and issue_p <= MAX_PRICE_SPARK_IPO) else None,
                        "live_pct": 0.0,
                        "live_vol": 0.0,
                        "is_ipo_today": is_exact_today_debut,
                        "rt_confirmed": False
                    }
    except Exception as e:
        print(f"[NASDAQ IPO TODAY] Lookup skipped: {e}")
    if found:
        print(f"[NASDAQ IPO TODAY] Discovered {len(found)} live/scheduled debuts: {sorted(found.keys())}")
    return list(found.values())


def fetch_polygon_today_ipos_live():
    """رصد طروحات اليوم/أمس عبر Polygon IPOs + الرموز المثبتة للمتابعة المباشرة (مثل SMJF)"""
    ny_now = datetime.now(NY_TZ)
    from_d = (ny_now - timedelta(days=2)).strftime("%Y-%m-%d")
    to_d = (ny_now + timedelta(days=1)).strftime("%Y-%m-%d")
    found = {}

    if POLYGON_KEY:
        for path in ("/vX/reference/ipos", "/v1/reference/ipos"):
            data = polygon_get(path, {"listing_date.gte": from_d, "listing_date.lte": to_d, "limit": 30}, timeout=8)
            results = data.get("results") or []
            if not results:
                continue
            for item in results:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("ticker") or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue
                exch_mic = str(item.get("primary_exchange") or "").upper()
                if exch_mic and exch_mic not in ("XNAS", "XNYS", "XASE", "ARCX", "BATS", "XCBO", "NASDAQ", "NYSE", "AMEX"):
                    continue
                norm_poly_exch = normalize_exchange(exch_mic, symbol=sym)
                list_dt_str = str(item.get("listing_date") or "").strip()[:10]
                is_exact_today_poly = (list_dt_str == ny_now.strftime("%Y-%m-%d"))
                if is_exact_today_poly:
                    IPO_TODAY_SYMS.add(sym)
                    POLYGON_CONFIRMED_IPO_SYMS.add(sym)
                issue_p = parse_num(item.get("final_issue_price") or item.get("lowest_offer_price"))
                offered = parse_num(item.get("max_shares_offered") or item.get("shares_outstanding"))
                comp = str(item.get("issuer_name") or sym).strip()
                if offered and offered > 0:
                    cache_real_float(sym, offered, is_confirmed_free_float=True)
                TODAY_IPO_META[sym] = {
                    "symbol": sym,
                    "company": comp,
                    "issue_price": issue_p,
                    "float_num": offered,
                    "date": str(item.get("listing_date") or ny_now.strftime("%Y-%m-%d")),
                    "source": "Polygon IPO"
                }
                found[sym] = {
                    "symbol": sym,
                    "companyName": comp,
                    "exchangeShortName": norm_poly_exch,
                    "industry": "طرح جديد (IPO)",
                    "marketCap": None,
                    "float_num": offered,
                    "issue_price": issue_p,
                    "live_price": round_px(issue_p) if (issue_p and issue_p <= MAX_PRICE_SPARK_IPO) else None,
                    "live_pct": 0.0,
                    "live_vol": 0.0,
                    "is_ipo_today": is_exact_today_poly,
                    "rt_confirmed": False
                }
            if found:
                print(f"[POLYGON IPO TODAY] Found {len(found)} recent/today IPO tickers ({from_d}..{to_d})")
                break

    for w_sym in _get_watched_debut_symbols():
        if w_sym not in found:
            meta = TODAY_IPO_META.get(w_sym) or {}
            TODAY_IPO_META.setdefault(w_sym, {
                "symbol": w_sym,
                "company": meta.get("company") or f"{w_sym} (طرح تحت المراقبة)",
                "issue_price": meta.get("issue_price"),
                "float_num": meta.get("float_num"),
                "date": ny_now.strftime("%Y-%m-%d"),
                "source": "مراقبة مباشرة"
            })
            found[w_sym] = {
                "symbol": w_sym,
                "companyName": meta.get("company") or w_sym,
                "exchangeShortName": EXCHANGE_CACHE.get(w_sym, ""),
                "industry": "طرح جديد تحت المراقبة",
                "marketCap": None,
                "float_num": meta.get("float_num"),
                "issue_price": meta.get("issue_price"),
                "live_price": meta.get("issue_price"),
                "live_pct": 0.0,
                "live_vol": 0.0,
                "is_watched_debut": True,
                "rt_confirmed": False
            }
    return list(found.values())


def get_candidate_list(session):
    """دمج الطبقات الست: تقويم طروحات ناسداك الرسمي + Polygon IPOs + TradingView اللحظي + Finviz Elite + Snapshot + Yahoo"""
    combined = {}

    for item in fetch_nasdaq_official_ipos_today():
        combined[item["symbol"]] = item
    for item in fetch_polygon_today_ipos_live():
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        else:
            for k, v in item.items():
                if v and not combined[sym].get(k):
                    combined[sym][k] = v

    # 1. TradingView Real-Time Pre-Market / After-Hours / Regular Scanner
    for item in fetch_tradingview_live_movers(session):
        sym = item["symbol"]
        if sym in IPO_TODAY_SYMS:
            item["is_ipo_today"] = True
        combined[sym] = item

    # 1ب. فرز v6 السريع: change|15 >= 2% مع RVOL
    for item in _filters_v6().fetch_awakening_movers(session):
        combined.setdefault(item["symbol"], item)

    # 1ج. فرز Finviz الثلاثي v6.6 (متأخر 15 دقيقة، والسعر الفوري يتأكد لاحقاً)
    if _fvz_engine is not None:
        for item in _fvz_engine.get_items_for_scanner():
            combined.setdefault(item["symbol"], item)

    # 2. Finviz Elite Real-Time Screener (يكمل الفلوت والقطاع وإشارة Unusual Volume وطرح اليوم)
    for item in fetch_finviz_elite_candidates(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        else:
            existing = combined[sym]
            for k in ("companyName", "exchangeShortName", "sector", "industry", "marketCap", "float_num", "rvol_fv", "rsi_fv", "is_ipo_today", "fv_ipo_hint", "unusual_vol_signal"):
                if item.get(k) and (not existing.get(k) or existing.get(k) == "غير محدد" or existing.get(k) == sym):
                    existing[k] = item[k]
            if item.get("rt_confirmed") and item.get("live_price"):
                existing["live_price"] = item["live_price"]
                existing["live_pct"] = item["live_pct"]
                existing["live_vol"] = max(float(existing.get("live_vol") or 0), float(item.get("live_vol") or 0))
                existing["rt_confirmed"] = True
                existing["price_source"] = "finviz_elite"

    # 3. Polygon Snapshot Gainers
    for item in fetch_polygon_snapshot_gainers(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item

    # 4. Yahoo Movers
    for item in fetch_yahoo_live_movers(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        else:
            if item.get("exchangeShortName") and not combined[sym].get("exchangeShortName"):
                combined[sym]["exchangeShortName"] = item["exchangeShortName"]
            if item.get("rt_confirmed") and not combined[sym].get("rt_confirmed"):
                combined[sym]["live_price"] = item["live_price"]
                combined[sym]["live_pct"] = item["live_pct"]
                combined[sym]["rt_confirmed"] = True

    return list(combined.values())[:260]


def fetch_finviz_batch_quotes(symbols, session_code="regular", allow_reg_fallback=False):
    """
    سحب أسعار فورية (0-Delay Real-Time) من اشتراك Finviz Elite في جميع الجلسات (البري-ماركت + الرسمي + الأفتر-آورز)
    باستخدام الأعمدة المخصصة الموثقة (c=1,61,64,65,66,67,71,72,81,86) مع مساندة v=111.
    """
    quotes_map = {}
    if not FINVIZ_KEY or not symbols:
        return quotes_map
    clean_syms = list(dict.fromkeys([str(s).strip().upper() for s in symbols if s]))
    for i in range(0, len(clean_syms), 80):
        chunk = ",".join(clean_syms[i:i + 80])
        rows = finviz_fetch_csv({"v": "152", "t": chunk, "c": "1,61,64,65,66,67,71,72,81,86"}, timeout=15)
        used_custom = bool(rows)
        if not rows:
            rows = finviz_fetch_csv({"v": "111", "t": chunk}, timeout=15)
        for row in rows:
            sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
            if not sym:
                continue
            reg_p = parse_num(_fv_pick(row, "Price"))
            reg_chg = parse_num(_fv_pick(row, "Change"))
            vol = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
            gap = parse_num(_fv_pick(row, "Gap"))
            prev_c = parse_num(_fv_pick(row, "Prev Close"))
            ah_p = parse_num(_fv_pick(row, "After-Hours Close"))
            ah_chg = parse_num(_fv_pick(row, "After-Hours Change"))

            if session_code == "after" and used_custom:
                if ah_p and ah_p > 0:
                    pct_out = ah_chg if ah_chg is not None else (((ah_p - reg_p) / reg_p * 100.0) if reg_p else 0.0)
                    quotes_map[sym] = {
                        "price": round_px(ah_p),
                        "pct": round(float(pct_out or 0.0), 2),
                        "vol": float(vol),
                        "rt_verified": True,
                        "source": "finviz_elite_ah"
                    }
                elif allow_reg_fallback and reg_p and reg_p > 0:
                    quotes_map[sym] = {
                        "price": round_px(reg_p),
                        "pct": round(float(reg_chg or 0.0), 2),
                        "vol": float(vol),
                        "rt_verified": True,
                        "source": "finviz_elite_reg_fallback"
                    }
            elif session_code == "pre":
                # في البري-ماركت يحدث Finviz Elite السعر اللحظي في عمود Price و Gap مباشرة
                has_pm_move = bool(
                    (prev_c and reg_p and abs(reg_p - prev_c) > 1e-4)
                    or (gap is not None and abs(gap) >= 0.15)
                )
                if reg_p and reg_p > 0 and (has_pm_move or allow_reg_fallback):
                    pct_pm = gap if (gap is not None and abs(gap) > abs(reg_chg or 0.0)) else (reg_chg or 0.0)
                    quotes_map[sym] = {
                        "price": round_px(reg_p),
                        "pct": round(float(pct_pm), 2),
                        "vol": float(vol),
                        "rt_verified": True,
                        "source": "finviz_elite_pm"
                    }
            else:
                if reg_p and reg_p > 0:
                    quotes_map[sym] = {
                        "price": round_px(reg_p),
                        "pct": round(float(reg_chg or 0.0), 2),
                        "vol": float(vol),
                        "rt_verified": True,
                        "source": "finviz_elite"
                    }
    return quotes_map


def fetch_tv_batch_extended_quotes(symbols, session_code, allow_reg_fallback=False):
    """سحب أسعار الجلسة الحالية اللحظية؛ وفي البري-ماركت/الأفتر نرفض نسخ سعر وفوليوم أمس للأسهم التي لم تتداول اليوم!"""
    quotes_map = {}
    if not symbols:
        return quotes_map
    tv_headers = dict(BROWSER_HEADERS)
    tv_headers["Content-Type"] = "application/json"
    tv_headers["Origin"] = "https://www.tradingview.com"
    try:
        clean = [str(s).strip().upper() for s in symbols if is_clean_common_ticker(s)][:60]
        if not clean:
            return quotes_map
        prefixed = []
        for s_item in clean:
            known_ex = EXCHANGE_CACHE.get(s_item)
            if known_ex:
                prefixed.append(f"{known_ex}:{s_item}")
            else:
                prefixed.extend([f"NASDAQ:{s_item}", f"NYSE:{s_item}", f"AMEX:{s_item}", f"CBOE:{s_item}", f"BATS:{s_item}"])
        payload = {
            "options": {"lang": "en"},
            "markets": ["america"],
            "symbols": {"tickers": prefixed, "query": {"types": []}},
            "columns": [
                "name", "close", "change", "volume",
                "premarket_close", "premarket_change", "premarket_volume",
                "postmarket_close", "postmarket_change", "postmarket_volume",
                "exchange", "update_mode"
            ],
            "range": [0, 250]
        }
        r = _tv_post(payload, headers=tv_headers, timeout=10)
        if r.status_code == 200:
            _TV_RUNTIME_STATUS["ok"] = True
            _TV_RUNTIME_STATUS["last_ok_ts"] = time.time()
            for item in (r.json() or {}).get("data") or []:
                d = item.get("d") or []
                if len(d) < 10:
                    continue
                sym = str(d[0] or "").upper()
                if len(d) >= 11 and d[10]:
                    cache_exchange(sym, d[10])
                umode_q = str(d[11] or "").strip() if len(d) >= 12 else ""
                if umode_q:
                    _TV_RUNTIME_STATUS["modes"].add(umode_q)
                is_rt_tv = ("delayed" not in umode_q.lower())
                reg_c, reg_chg, reg_v = parse_num(d[1]), parse_num(d[2]) or 0.0, parse_num(d[3]) or 0.0
                pm_c, pm_chg, pm_v = parse_num(d[4]), parse_num(d[5]), parse_num(d[6])
                ah_c, ah_chg, ah_v = parse_num(d[7]), parse_num(d[8]), parse_num(d[9])

                if session_code == "pre":
                    if pm_c and pm_c > 0 and pm_v and pm_v > 0:
                        pct_calc = pm_chg if pm_chg is not None else (((pm_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                        p, pct, v = pm_c, pct_calc, pm_v
                    elif allow_reg_fallback and reg_c and reg_c > 0:
                        p, pct, v = reg_c, 0.0, 0.0
                    else:
                        continue
                elif session_code == "after":
                    if ah_c and ah_c > 0 and ah_v and ah_v > 0:
                        pct_calc = ah_chg if ah_chg is not None else (((ah_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                        p, pct, v = ah_c, pct_calc, ah_v
                    elif allow_reg_fallback and reg_c and reg_c > 0:
                        p, pct, v = reg_c, 0.0, 0.0
                    else:
                        continue
                else:
                    p, pct, v = reg_c, reg_chg, reg_v

                if sym and p and p > 0:
                    quotes_map[sym] = {"price": round_px(p), "pct": round(float(pct or 0.0), 2), "vol": float(v or 0.0), "rt_verified": is_rt_tv, "source": "tv_delayed" if not is_rt_tv else "tv_rt"}
    except Exception:
        pass
    return quotes_map


def fetch_extended_hours_snapshot(valid_items, session_code):
    """تأكيد الأسعار اللحظية لكل المرشحين في البري-ماركت والسوق الرسمي والأفتر-آورز"""
    if session_code == "closed" or not valid_items:
        return {}
    snap = {}
    symbols = list(valid_items.keys())
    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")

    # 1. الأولوية القصوى لاشتراك Finviz Elite المدفوع (0-Delay في البري-ماركت والرسمي والأفتر-آورز)
    for sym, item in valid_items.items():
        if item.get("rt_confirmed") and item.get("live_price") and str(item.get("price_source") or "").startswith("finviz_elite"):
            snap[sym] = {
                "price": round_px(item["live_price"]),
                "pct": round(float(item.get("live_pct") or 0.0), 2),
                "vol": float(item.get("live_vol") or 0.0),
                "rt_verified": True,
                "source": "finviz_elite"
            }

    need_fv = [s for s in symbols if s not in snap]
    if FINVIZ_KEY and need_fv:
        fv_q = fetch_finviz_batch_quotes(need_fv, session_code=session_code, allow_reg_fallback=False)
        for sym, q in fv_q.items():
            snap[sym] = q

    # 2. الأسعار المؤكدة غير المتأخرة من المسح المساند للرموز المتبقية فقط
    for sym, item in valid_items.items():
        if sym not in snap and item.get("rt_confirmed") and item.get("live_price"):
            snap[sym] = {
                "price": round_px(item["live_price"]),
                "pct": round(float(item.get("live_pct") or 0.0), 2),
                "vol": float(item.get("live_vol") or 0.0),
                "rt_verified": True,
                "source": str(item.get("price_source") or "scanner_rt")
            }

    # 3. مساندة ثانوية فقط لما لم يظهر بعد (TradingView ثم yfinance 5m prepost)
    missing = [s for s in symbols if s not in snap]
    if missing:
        tv_q = fetch_tv_batch_extended_quotes(missing, session_code)
        for sym, q in tv_q.items():
            snap[sym] = q
        missing = [s for s in symbols if s not in snap]

    if missing:
        try:
            single_mode = len(missing) == 1
            df = yf.download(
                tickers=missing if not single_mode else missing[0],
                period="2d",
                interval="5m",
                group_by="ticker",
                prepost=True,
                threads=True,
                progress=False
            )
            if df is not None and not df.empty:
                today_reg_close = get_ny_market_schedule(ny_now)["reg_close_mins"]
                for sym in missing:
                    try:
                        sub = _extract_yf_ticker_subdf(df, sym, single_mode=single_mode, convert_ny_tz=True)
                        if sub is None or sub.empty:
                            continue
                        sub = sub.dropna(subset=["Close"])
                        if sub.empty:
                            continue
                        today_mask = sub.index.strftime("%Y-%m-%d") == today_ny_str
                        mins_arr = sub.index.hour * 60 + sub.index.minute

                        if session_code == "pre":
                            pre_df = sub[today_mask & (mins_arr < 570)]
                            prev_reg_closes = pd.Series([get_ny_market_schedule(ts)["reg_close_mins"] for ts in sub.index], index=sub.index)
                            prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= prev_reg_closes)]
                            ref_df = prev_reg if not prev_reg.empty else sub[~today_mask]
                            if pre_df.empty or ref_df.empty:
                                continue
                            last_price = float(pre_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(pre_df["Volume"].fillna(0).sum())
                        elif session_code == "after":
                            after_df = sub[today_mask & (mins_arr >= today_reg_close)]
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < today_reg_close)]
                            ref_df = reg_df if not reg_df.empty else sub[~today_mask]
                            if after_df.empty or ref_df.empty:
                                continue
                            last_price = float(after_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(after_df["Volume"].fillna(0).sum())
                        else:
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < today_reg_close)]
                            prev_reg_closes = pd.Series([get_ny_market_schedule(ts)["reg_close_mins"] for ts in sub.index], index=sub.index)
                            prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= prev_reg_closes)]
                            if reg_df.empty:
                                continue
                            last_price = float(reg_df["Close"].iloc[-1])
                            ref_close = float(prev_reg["Close"].iloc[-1]) if not prev_reg.empty else last_price
                            ext_vol = float(reg_df["Volume"].fillna(0).sum())

                        if last_price > 0:
                            if session_code == "pre":
                                last_bar_dt = pre_df.index[-1].to_pydatetime()
                            elif session_code == "after":
                                last_bar_dt = after_df.index[-1].to_pydatetime()
                            else:
                                last_bar_dt = reg_df.index[-1].to_pydatetime()
                            bar_age_m = max(0.0, (ny_now - last_bar_dt).total_seconds() / 60.0)
                            pct = ((last_price - ref_close) / ref_close * 100.0) if ref_close > 0 else 0.0
                            snap[sym] = {
                                "price": round_px(last_price),
                                "pct": round(pct, 2),
                                "vol": ext_vol,
                                "rt_verified": (bar_age_m <= 6.5),
                                "source": "yf_5m"
                            }
                    except Exception:
                        continue
        except Exception as e:
            print(f"[EXTENDED-5M] Error: {e}")

    print(f"[SNAPSHOT-{session_code.upper()}] Confirmed live prices for {len(snap)}/{len(symbols)} candidates")
    return snap


# ==================== IPOS, EARNINGS & NEWS ====================



# ==================== LIVE FINVIZ SIGNALS & S&P 500 HEATMAP STREAM ====================

SP500_HEATMAP_LEADERS = [
    # TECHNOLOGY
    ("NVDA", "TECHNOLOGY", 36), ("AAPL", "TECHNOLOGY", 35), ("MSFT", "TECHNOLOGY", 33),
    ("AVGO", "TECHNOLOGY", 17), ("ORCL", "TECHNOLOGY", 10), ("AMD", "TECHNOLOGY", 9),
    ("PLTR", "TECHNOLOGY", 8), ("CRM", "TECHNOLOGY", 8), ("CSCO", "TECHNOLOGY", 7),
    ("MU", "TECHNOLOGY", 6), ("IBM", "TECHNOLOGY", 6), ("INTC", "TECHNOLOGY", 5),
    # COMMUNICATION
    ("GOOGL", "COMMUNICATION", 23), ("META", "COMMUNICATION", 18), ("NFLX", "COMMUNICATION", 9),
    ("DIS", "COMMUNICATION", 6), ("TMUS", "COMMUNICATION", 6), ("VZ", "COMMUNICATION", 5),
    # CONSUMER CYCLICAL
    ("AMZN", "CONSUMER CYCLICAL", 23), ("TSLA", "CONSUMER CYCLICAL", 16),
    ("HD", "CONSUMER CYCLICAL", 9), ("MCD", "CONSUMER CYCLICAL", 6), ("BKNG", "CONSUMER CYCLICAL", 5),
    # FINANCIAL
    ("BRK.B", "FINANCIAL", 16), ("JPM", "FINANCIAL", 14), ("V", "FINANCIAL", 11),
    ("MA", "FINANCIAL", 10), ("BAC", "FINANCIAL", 8), ("GS", "FINANCIAL", 6), ("MS", "FINANCIAL", 6),
    # HEALTHCARE
    ("LLY", "HEALTHCARE", 15), ("UNH", "HEALTHCARE", 11), ("JNJ", "HEALTHCARE", 9),
    ("ABBV", "HEALTHCARE", 8), ("MRK", "HEALTHCARE", 7), ("PFE", "HEALTHCARE", 5),
    # INDUSTRIALS
    ("GE", "INDUSTRIALS", 8), ("CAT", "INDUSTRIALS", 7), ("RTX", "INDUSTRIALS", 6),
    ("BA", "INDUSTRIALS", 5), ("UBER", "INDUSTRIALS", 5),
    # CONSUMER DEFENSIVE
    ("WMT", "CONSUMER DEFENSIVE", 12), ("COST", "CONSUMER DEFENSIVE", 10),
    ("PG", "CONSUMER DEFENSIVE", 9), ("KO", "CONSUMER DEFENSIVE", 7),
    # ENERGY
    ("XOM", "ENERGY", 11), ("CVX", "ENERGY", 8), ("COP", "ENERGY", 5),
    # UTILITIES & REAL ESTATE
    ("NEE", "UTILITIES", 6), ("SO", "UTILITIES", 5),
    ("PLD", "REAL ESTATE", 6), ("AMT", "REAL ESTATE", 5),
]

SIGNAL_LABELS_AR = {
    "Top Gainers": "أعلى الرابحين",
    "New High": "قمة جديدة",
    "Unusual Volume": "سيولة شاذة",
    "Overbought": "تشبع شرائي",
    "Top Losers": "أكبر الخاسرين",
    "New Low": "قاع جديد",
    "Oversold": "تشبع بيعي",
}


def _fetch_finviz_signal_rows(sig_code, sig_name, max_rows=10):
    """سحب إشارات Finviz Elite الحية المباشرة (Top Gainers / New High / Overbought / Top Losers / New Low / Oversold)"""
    if not FINVIZ_KEY:
        return []
    sort_col = "change" if sig_code in ("ta_toplosers", "ta_newlow", "ta_oversold") else "-change"
    if sig_code == "ta_unusualvolume":
        sort_col = "-volume"
    rows = (finviz_fetch_csv({"v": "111", "s": sig_code, "ft": "4", "o": sort_col}, timeout=9) or [])[:max_rows]
    if rows:
        sig_syms = [_fv_pick(rx, "Ticker", "Symbol").strip().upper() for rx in rows]
        sig_mcaps = {
            _fv_pick(rx, "Ticker", "Symbol").strip().upper(): parse_finviz_large_num(_fv_pick(rx, "Market Cap"), default_mult=1e6)
            for rx in rows
        }
        sig_pxs = {
            _fv_pick(rx, "Ticker", "Symbol").strip().upper(): parse_num(_fv_pick(rx, "Price"))
            for rx in rows
        }
        prefetch_batch_floats(sig_syms, mcap_hints=sig_mcaps, price_hints=sig_pxs)
    out = []
    for r in rows:
        sym = _fv_pick(r, "Ticker", "Symbol").strip().upper()
        if not is_clean_common_ticker(sym):
            continue
        prc = parse_num(_fv_pick(r, "Price"))
        chg = parse_num(_fv_pick(r, "Change"))
        vol = parse_finviz_large_num(_fv_pick(r, "Volume"), default_mult=1) or 0.0
        mcap = parse_finviz_large_num(_fv_pick(r, "Market Cap"), default_mult=1e6)
        if prc is None or prc <= 0:
            continue
        flt = FLOAT_CACHE.get(sym)
        out.append({
            "symbol": sym,
            "exchange": EXCHANGE_CACHE.get(sym, ""),
            "company": _fv_pick(r, "Company") or sym,
            "sector": _fv_pick(r, "Sector") or "",
            "price": round_px(prc),
            "change_pct": round(float(chg or 0.0), 2),
            "volume": format_shares(vol),
            "vol_num": round(float(vol)),
            "float": format_shares(flt) if flt else "—",
            "mcap": format_shares(mcap) if mcap else "—",
            "signal": sig_name,
            "signal_ar": SIGNAL_LABELS_AR.get(sig_name, sig_name),
        })
    return out


def _fetch_tv_signal_fallback(scode):
    """بث إشارات لحظي (0-Delay) يغطي البري-ماركت والأفتر-آورز ويعمل كمساند فوري لـ Finviz في السوق الرسمي"""
    tv_h = dict(BROWSER_HEADERS)
    tv_h["Content-Type"] = "application/json"
    tv_h["Origin"] = "https://www.tradingview.com"
    cols = [
        "name", "description", "close", "change", "volume",
        "relative_volume_10d_calc", "RSI", "float_shares_outstanding",
        "premarket_close", "premarket_change", "premarket_volume",
        "postmarket_close", "postmarket_change", "postmarket_volume", "exchange"
    ]
    base_f = [
        {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
        {"left": "exchange", "operation": "in_range", "right": ["NASDAQ", "NYSE", "AMEX"]}
    ]

    if scode == "pre":
        p_col, c_col, v_col = "premarket_close", "premarket_change", "premarket_volume"
    elif scode == "after":
        p_col, c_col, v_col = "postmarket_close", "postmarket_change", "postmarket_volume"
    else:
        p_col, c_col, v_col = "close", "change", "volume"

    specs = [
        ("Top Gainers", "bull", base_f + [{"left": p_col, "operation": "greater", "right": 0.15}, {"left": v_col, "operation": "greater", "right": 25000}], c_col, "desc", 12),
        ("Unusual Volume", "bull", base_f + [{"left": p_col, "operation": "in_range", "right": [0.20, 15.0]}, {"left": c_col, "operation": "greater", "right": 2.0}, {"left": v_col, "operation": "greater", "right": 80000}], "relative_volume_10d_calc", "desc", 10),
        ("Overbought", "bull", base_f + [{"left": p_col, "operation": "greater", "right": 0.30}, {"left": "RSI", "operation": "greater", "right": 76}, {"left": v_col, "operation": "greater", "right": 50000}], "RSI", "desc", 8),
        ("Top Losers", "bear", base_f + [{"left": p_col, "operation": "greater", "right": 0.10}, {"left": v_col, "operation": "greater", "right": 25000}], c_col, "asc", 12),
        ("Oversold", "bear", base_f + [{"left": p_col, "operation": "in_range", "right": [0.25, 10.0]}, {"left": "RSI", "operation": "in_range", "right": [8, 27]}, {"left": v_col, "operation": "greater", "right": 50000}], "RSI", "asc", 10),
    ]

    bull_out, bear_out = [], []
    for sig_name, side, flt, s_col, s_dir, lim in specs:
        try:
            payload = {
                "filter": flt,
                "options": {"lang": "en"},
                "markets": ["america"],
                "symbols": {"query": {"types": ["stock", "dr"]}, "tickers": []},
                "columns": cols,
                "sort": {"sortBy": s_col, "sortOrder": s_dir},
                "range": [0, lim]
            }
            r = _tv_post(payload, headers=tv_h, timeout=7)
            if r.status_code != 200:
                continue
            for row in (r.json() or {}).get("data") or []:
                d = row.get("d") or []
                if len(d) < len(cols):
                    continue
                sym = str(d[0] or "").strip().upper()
                if not is_clean_common_ticker(sym):
                    continue
                if scode == "pre":
                    prc, chg, vol = parse_num(d[8]), parse_num(d[9]), parse_num(d[10])
                elif scode == "after":
                    prc, chg, vol = parse_num(d[11]), parse_num(d[12]), parse_num(d[13])
                else:
                    prc, chg, vol = parse_num(d[2]), parse_num(d[3]), parse_num(d[4])
                if not prc or prc <= 0:
                    continue
                flt_sh = parse_num(d[7]) or FLOAT_CACHE.get(sym)
                if flt_sh and flt_sh > 0:
                    cache_real_float(sym, flt_sh, is_confirmed_free_float=True)
                ex_sig = cache_exchange(sym, d[14]) if len(d) >= 15 and d[14] else EXCHANGE_CACHE.get(sym, "")
                entry = {
                    "symbol": sym,
                    "exchange": ex_sig,
                    "company": str(d[1] or sym),
                    "price": round_px(prc),
                    "change_pct": round(float(chg or 0.0), 2),
                    "volume": format_shares(vol or 0.0),
                    "vol_num": round(float(vol or 0.0)),
                    "rvol": round(float(parse_num(d[5]) or 1.0), 1),
                    "float": format_shares(flt_sh) if flt_sh else "—",
                    "signal": sig_name,
                    "signal_ar": SIGNAL_LABELS_AR.get(sig_name, sig_name),
                }
                if side == "bull":
                    bull_out.append(entry)
                else:
                    bear_out.append(entry)
        except Exception:
            continue
    return bull_out, bear_out


def fetch_sp500_live_heatmap(scode="regular"):
    """سحب خريطة سيولة وأداء S&P 500 اللحظية (1-Day Performance + Relative Volume) في طلب واحد سريع (< 0.3 ثانية)"""
    tv_h = dict(BROWSER_HEADERS)
    tv_h["Content-Type"] = "application/json"
    tv_h["Origin"] = "https://www.tradingview.com"

    prefixed = []
    meta_map = {}
    for sym, sec, wt in SP500_HEATMAP_LEADERS:
        meta_map[sym] = (sec, wt)
        for ex in ("NASDAQ", "NYSE"):
            prefixed.append(f"{ex}:{sym}")

    cols = [
        "name", "close", "change", "volume", "relative_volume_10d_calc",
        "premarket_close", "premarket_change", "postmarket_close", "postmarket_change", "exchange"
    ]
    tiles = []
    seen = set()
    try:
        payload = {
            "options": {"lang": "en"},
            "markets": ["america"],
            "symbols": {"tickers": prefixed, "query": {"types": []}},
            "columns": cols,
            "range": [0, 140]
        }
        r = _tv_post(payload, headers=tv_h, timeout=7)
        if r.status_code == 200:
            for item in (r.json() or {}).get("data") or []:
                d = item.get("d") or []
                if len(d) < len(cols):
                    continue
                sym = str(d[0] or "").strip().upper()
                if sym in seen or sym not in meta_map:
                    continue
                seen.add(sym)
                sec, wt = meta_map[sym]
                reg_c, reg_chg = parse_num(d[1]), parse_num(d[2]) or 0.0
                rv = parse_num(d[4]) or 1.0
                if scode == "pre" and parse_num(d[5]):
                    prc = parse_num(d[5])
                    chg = parse_num(d[6]) if parse_num(d[6]) is not None else reg_chg
                elif scode == "after" and parse_num(d[7]):
                    prc = parse_num(d[7])
                    chg = parse_num(d[8]) if parse_num(d[8]) is not None else reg_chg
                else:
                    prc, chg = reg_c, reg_chg
                if not prc:
                    continue
                ex_hm = cache_exchange(sym.replace(".", "-"), d[9]) if len(d) >= 10 and d[9] else ""
                cache_exchange(sym, d[9] if len(d) >= 10 else "")
                tiles.append({
                    "symbol": sym.replace(".", "-"),
                    "exchange": ex_hm,
                    "sector": sec,
                    "weight": wt,
                    "price": round(float(prc), 2),
                    "change_pct": round(float(chg or 0.0), 2),
                    "rvol": round(float(rv), 2),
                })
    except Exception as e:
        print(f"[HEATMAP] TV error: {e}")

    tiles.sort(key=lambda x: (x["sector"], -x["weight"]))
    return tiles


def fetch_live_market_pulse(session):
    """تجميع بث معايير Finviz Elite الحية (Top Gainers / New High / Overbought / Unusual Vol / Losers / New Low / Oversold) + خريطة S&P 500"""
    scode = session.get("code", "regular")
    bull_rows = []
    bear_rows = []

    if scode in ("regular", "closed") and FINVIZ_KEY:
        for s_code, s_lbl, cap_n in (
            ("ta_topgainers", "Top Gainers", 10),
            ("ta_newhigh", "New High", 9),
            ("ta_unusualvolume", "Unusual Volume", 8),
            ("ta_overbought", "Overbought", 6),
        ):
            bull_rows.extend(_fetch_finviz_signal_rows(s_code, s_lbl, max_rows=cap_n))
        for s_code, s_lbl, cap_n in (
            ("ta_toplosers", "Top Losers", 11),
            ("ta_newlow", "New Low", 9),
            ("ta_oversold", "Oversold", 8),
        ):
            bear_rows.extend(_fetch_finviz_signal_rows(s_code, s_lbl, max_rows=cap_n))

    if not bull_rows or not bear_rows:
        tv_bull, tv_bear = _fetch_tv_signal_fallback(scode)
        if not bull_rows:
            bull_rows = tv_bull
        if not bear_rows:
            bear_rows = tv_bear

    heatmap = fetch_sp500_live_heatmap(scode)
    return {
        "updated_at": now_ksa().strftime("%I:%M:%S %p"),
        "session_code": scode,
        "source": "Finviz Elite + TradingView Live" if (FINVIZ_KEY and scode in ("regular", "closed")) else "TradingView Extended Live",
        "bullish": bull_rows[:34],
        "bearish": bear_rows[:30],
        "heatmap": heatmap,
    }


def fetch_nasdaq_ipos():
    """سحب الاكتتابات والإدراجات الجديدة عبر Polygon / Massive IPOs API + Finviz Elite"""
    additions = []
    seen = set()

    if POLYGON_KEY:
        from_dt = (now_ksa() - timedelta(days=30)).strftime("%Y-%m-%d")
        for path in ("/vX/reference/ipos", "/v1/reference/ipos"):
            data = polygon_get(path, {"listing_date.gte": from_dt, "order": "desc", "sort": "listing_date", "limit": 30}, timeout=12)
            results = data.get("results") or []
            if not results:
                continue
            for item in results:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("ticker") or "").strip().upper()
                if not sym or sym in seen:
                    continue
                company = str(item.get("issuer_name") or sym).strip()
                if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
                    continue
                exch_mic = str(item.get("primary_exchange") or "").upper()
                if exch_mic and exch_mic not in ("XNAS", "XNYS", "XASE", "ARCX", "BATS", "XCBO", "NASDAQ", "NYSE", "AMEX"):
                    continue
                tv_ex_ipo = normalize_exchange(exch_mic, symbol=sym)

                final_p = parse_num(item.get("final_issue_price"))
                low_p = parse_num(item.get("lowest_offer_price"))
                high_p = parse_num(item.get("highest_offer_price"))
                if final_p:
                    p_range = f"سعر الطرح: ${final_p:.2f}"
                elif low_p and high_p:
                    p_range = f"النطاق: ${low_p:.2f} - ${high_p:.2f}"
                else:
                    p_range = "إدراج حديث / قادم"

                offered = parse_num(item.get("max_shares_offered") or item.get("shares_outstanding"))
                flt_str = format_shares(offered) if offered else get_float_shares(sym)
                seen.add(sym)
                additions.append({
                    "symbol": sym,
                    "company": company,
                    "date": str(item.get("listing_date") or item.get("announced_date") or ""),
                    "priceRange": p_range,
                    "exchange": "إدراج جديد",
                    "tv_exchange": tv_ex_ipo,
                    "float": flt_str
                })
            if additions:
                break

    if FINVIZ_KEY:
        ipo_ov = finviz_fetch_csv({"v": "111", "f": "ipo_prevmonth,exch_nasd", "ft": "4", "o": "-change"}, timeout=15)
        ipo_own = {
            _fv_pick(r, "Ticker").upper(): r
            for r in finviz_fetch_csv({"v": "131", "f": "ipo_prevmonth,exch_nasd", "ft": "4"}, timeout=15)
        }
        for row in ipo_ov[:18]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            if any(k in company.lower() for k in EXCLUDED_KEYWORDS):
                continue
            own_r = ipo_own.get(sym, {})
            flt_num = parse_finviz_large_num(_fv_pick(own_r, "Float", "Outstanding"), default_mult=1e6)
            prc = parse_num(_fv_pick(row, "Price"))
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": now_ksa().strftime("%Y-%m-%d"),
                "priceRange": f"السعر الحالي: ${prc:.2f}" if prc else "إدراج حديث في ناسداك",
                "exchange": "إدراج جديد",
                "tv_exchange": cache_exchange(sym, "NASDAQ"),
                "float": format_shares(flt_num) if flt_num else get_float_shares(sym)
            })

        n100_ov = finviz_fetch_csv({"v": "111", "f": "idx_ndx", "ft": "4", "o": "-change"}, timeout=15)
        for row in n100_ov[:8]:
            sym = _fv_pick(row, "Ticker").upper()
            if not sym or sym in seen:
                continue
            company = _fv_pick(row, "Company") or sym
            chg = _fv_pick(row, "Change")
            seen.add(sym)
            additions.append({
                "symbol": sym,
                "company": company,
                "date": now_ksa().strftime("%Y-%m-%d"),
                "priceRange": f"أبرز تحرك Nasdaq-100 ({chg})" if chg else "مؤشر Nasdaq-100",
                "exchange": "Nasdaq-100",
                "tv_exchange": cache_exchange(sym, "NASDAQ"),
                "float": get_float_shares(sym)
            })

    additions.sort(key=lambda x: x.get("date", ""), reverse=True)
    return additions[:25]


def fetch_earnings_calendar():
    headers = {
        "User-Agent": BROWSER_HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/"
    }
    earnings = []
    today = now_ksa()

    t_earn_start = time.time()
    for i in range(0, 8):
        if (time.time() - t_earn_start) > 14.0:
            break
        target_day = today + timedelta(days=i)
        if target_day.weekday() >= 5:
            continue
        date_str = target_day.strftime("%Y-%m-%d")
        try:
            r = http_request("GET", f"https://api.nasdaq.com/api/calendar/earnings?date={date_str}", headers=headers, timeout=7)
            rows = (r.json().get("data") or {}).get("rows") or []
            for item in rows[:10]:
                sym = item.get("symbol")
                if not sym or "." in sym:
                    continue
                t_raw = str(item.get("time", "")).lower()
                t_label = "قبل افتتاح السوق" if "pre" in t_raw else ("بعد إغلاق السوق" if "after" in t_raw else "غير محدد")
                eps_fc = item.get("epsForecast") or "—"
                ly_eps = item.get("lastYearEPS") or "—"
                earnings.append({
                    "symbol": sym,
                    "exchange": EXCHANGE_CACHE.get(str(sym).upper(), ""),
                    "date": date_str,
                    "time": t_label,
                    "eps": eps_fc,
                    "lastYearEps": ly_eps,
                    "revenue": item.get("marketCap") or "—",
                    "sentiment": evaluate_earnings_sentiment(eps_fc, ly_eps)
                })
        except Exception as e:
            print(f"Nasdaq earnings error for {date_str}: {e}")
            continue
    return earnings[:35]


def _extract_polygon_sentiment(article, symbol=None):
    for ins in (article.get("insights") or []):
        if not isinstance(ins, dict):
            continue
        if symbol and str(ins.get("ticker") or "").upper() != symbol.upper():
            continue
        s = str(ins.get("sentiment") or "").lower()
        if s in ("positive", "negative", "neutral"):
            return s
    return analyze_sentiment(str(article.get("title") or ""))


def fetch_stock_news(symbol, translate=False):
    sym_u = str(symbol or "").strip().upper()
    if not translate and sym_u in _NEWS_CYCLE_CACHE:
        return [dict(x) for x in _NEWS_CYCLE_CACHE[sym_u]]
    news_items = []
    seen = set()

    if POLYGON_KEY and symbol:
        data = polygon_get("/v2/reference/news", {
            "ticker": symbol,
            "limit": 3,
            "order": "desc",
            "sort": "published_utc"
        }, timeout=9)
        for art in (data.get("results") or [])[:3]:
            if not isinstance(art, dict):
                continue
            title = str(art.get("title") or "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            pub_obj = art.get("publisher") or {}
            item = {
                "title": translate_to_arabic(title) if translate else title,
                "title_en": title,
                "sentiment": _extract_polygon_sentiment(art, symbol=symbol),
                "publisher": pub_obj.get("name") or "Polygon News",
                "published_at": format_iso_or_ts_ksa(art.get("published_utc")),
                "link": art.get("article_url") or f"https://finance.yahoo.com/quote/{symbol}/news",
                "_translated": bool(translate)
            }
            if translate:
                item.pop("_translated", None)
            news_items.append(item)

    if len(news_items) < 2:
        try:
            for n in (yf.Ticker(symbol).news or [])[:3]:
                content = n.get("content", n)
                title = content.get("title") or n.get("title")
                if not title or title in seen:
                    continue
                seen.add(title)
                link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or f"https://finance.yahoo.com/quote/{symbol}/news"
                publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
                published_at = format_news_time(n, content)
                item = {
                    "title": translate_to_arabic(title) if translate else title,
                    "title_en": title,
                    "sentiment": analyze_sentiment(title),
                    "publisher": publisher,
                    "published_at": published_at,
                    "link": link,
                    "_translated": bool(translate)
                }
                if translate:
                    item.pop("_translated", None)
                news_items.append(item)
                if len(news_items) >= 3:
                    break
        except Exception:
            pass

    res_trimmed = news_items[:3]
    if sym_u and not translate:
        _NEWS_CYCLE_CACHE[sym_u] = [dict(x) for x in res_trimmed]
    return res_trimmed


def prefetch_news_and_sec_parallel(symbols, skip_sec_syms=None, max_wait_sec=12.0):
    """جلب متوازٍ عبر ThreadPoolExecutor للأخبار وفحوصات SEC EDGAR محكوم بسقف زمني يمنع تعليق دورة الـ 60 ثانية"""
    clean = list(dict.fromkeys([str(s).strip().upper() for s in (symbols or []) if is_clean_common_ticker(s)]))
    if not clean:
        return
    skip_sec = {str(x).upper() for x in (skip_sec_syms or ())}
    load_sec_cik_map()

    def _worker(sym_w):
        if sym_w not in _NEWS_CYCLE_CACHE:
            try:
                fetch_stock_news(sym_w, translate=False)
            except Exception:
                pass
        if sym_w not in skip_sec:
            try:
                check_sec_silent_dilution(sym_w, is_ipo_today=(sym_w in skip_sec))
            except Exception:
                pass

    pool_ex = ThreadPoolExecutor(max_workers=6)
    try:
        futs = [pool_ex.submit(_worker, sym_w) for sym_w in clean]
        futures_wait(futs, timeout=max_wait_sec)
    finally:
        pool_ex.shutdown(wait=False, cancel_futures=True)


def fetch_market_news():
    market_news = []
    seen = set()

    if POLYGON_KEY:
        data = polygon_get("/v2/reference/news", {
            "limit": 25,
            "order": "desc",
            "sort": "published_utc"
        }, timeout=14)
        for art in (data.get("results") or [])[:25]:
            if not isinstance(art, dict):
                continue
            title = str(art.get("title") or "").strip()
            if not title or title in seen:
                continue
            if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                continue
            seen.add(title)
            tickers = art.get("tickers") or []
            sym = tickers[0] if (isinstance(tickers, list) and tickers) else "السوق العام"
            pub_obj = art.get("publisher") or {}
            market_news.append({
                "symbol": sym,
                "exchange": EXCHANGE_CACHE.get(str(sym).upper(), ""),
                "title": title,
                "title_en": title,
                "sentiment": _extract_polygon_sentiment(art),
                "publisher": pub_obj.get("name") or "Market News",
                "published_at": format_iso_or_ts_ksa(art.get("published_utc")),
                "link": art.get("article_url") or "https://finance.yahoo.com/news/"
            })

    if len(market_news) < 10 and FINVIZ_KEY:
        fv_news = finviz_fetch_csv({"v": "3"}, url=FINVIZ_NEWS_EXPORT_URL, timeout=14)
        for row in fv_news[:20]:
            title = _fv_pick(row, "Title", "Headline")
            if not title or title in seen:
                continue
            if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                continue
            seen.add(title)
            sym = _fv_pick(row, "Ticker", "Tickers", "Symbol").split(",")[0].strip() or "السوق العام"
            market_news.append({
                "symbol": sym,
                "exchange": EXCHANGE_CACHE.get(str(sym).upper(), ""),
                "title": title,
                "title_en": title,
                "sentiment": analyze_sentiment(title),
                "publisher": _fv_pick(row, "Source", "Publisher") or "Finviz News",
                "published_at": format_iso_or_ts_ksa(_fv_pick(row, "Date", "Time")) or now_ksa().strftime("%Y-%m-%d | %I:%M %p"),
                "link": _fv_pick(row, "Url", "URL", "Link") or "https://finviz.com/news.ashx"
            })

    if len(market_news) < 8:
        for idx_sym in ("SPY", "QQQ", "IWM"):
            try:
                for n in (yf.Ticker(idx_sym).news or [])[:5]:
                    content = n.get("content", n)
                    title = content.get("title") or n.get("title")
                    if not title or title in seen:
                        continue
                    if any(k in title.lower() for k in EXCLUDED_KEYWORDS):
                        continue
                    seen.add(title)
                    link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or n.get("link") or "https://finance.yahoo.com/news/"
                    publisher = (content.get("provider") or {}).get("displayName") or n.get("publisher") or "Yahoo Finance"
                    published_at = format_news_time(n, content)
                    market_news.append({
                        "symbol": idx_sym,
                        "title": title,
                        "title_en": title,
                        "sentiment": analyze_sentiment(title),
                        "publisher": publisher,
                        "published_at": published_at,
                        "link": link
                    })
            except Exception:
                continue

    trimmed = market_news[:25]
    if trimmed:
        ar_titles = translate_batch_to_arabic([item["title_en"] for item in trimmed])
        for item, ar_t in zip(trimmed, ar_titles):
            if ar_t:
                item["title"] = ar_t
    return trimmed


def load_existing_data(filepath="data.json"):
    """قراءة آمنة لملف data.json مع استرداد تلقائي من النسخة الاحتياطية .bak ومنع الكتابة الفارغة فوق السجل التالف"""
    bak_path = f"{filepath}.bak"
    if not os.path.exists(filepath):
        if os.path.exists(bak_path):
            with open(bak_path, "r", encoding="utf-8") as fb:
                return json.load(fb)
        return {}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as primary_err:
        if os.path.exists(bak_path):
            with open(bak_path, "r", encoding="utf-8") as fb:
                print(f"[RECOVERY] Restored {filepath} from {bak_path} after read error: {primary_err}")
                return json.load(fb)
        raise RuntimeError(f"Refusing to overwrite corrupted {filepath} without valid backup: {primary_err}") from primary_err


def atomic_write_json(filepath, payload, make_backup=True):
    """كتابة ذرّية آمنة عبر العمليات والخيوط المتعددة (pid + tid) مع fsync ونسخة .bak وتنظيف مضمون"""
    parent = os.path.dirname(filepath)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{filepath}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        if make_backup and os.path.exists(filepath) and os.path.getsize(filepath) > 20:
            try:
                shutil.copy2(filepath, f"{filepath}.bak")
            except Exception:
                pass
        os.replace(tmp_path, filepath)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


# ==================== SCORING, FORECAST & SELECTION ====================

def _extract_stock_gain_pct(s):
    """قراءة نسبة الصعود الرقمية مباشرة من السهم مع مساندة نصية للسجلات القديمة فقط"""
    val = parse_num(s.get("day_change_pct"))
    if val is not None:
        return float(val)
    m_g = re.search(r"([+-]?\d+(?:\.\d+)?)%", str(s.get("status") or ""))
    return float(m_g.group(1)) if m_g else 0.0


def compute_quality_score(s):
    """نظام التقييم الذكي ذو المحاور الستة (Soft Scoring): يوازن المؤشرات والخبر والمساحة المفتوحة وديناميكية 5m والذاكرة"""
    score = 0.0
    sym = str(s.get("symbol") or "").upper()
    track = s.get("track", "")
    status = str(s.get("status", ""))
    session_code = s.get("session", "regular")
    price = float(s.get("price") or 0)
    vwap = float(s.get("vwap") or 0)
    raw_rsi = s.get("rsi")
    rsi = float(raw_rsi) if isinstance(raw_rsi, (int, float)) else (parse_num(raw_rsi) or 55.0)
    rvol = float(s.get("rvol") or 1.0)
    vol_num = parse_shares_str(s.get("volume")) or 0
    dollar_vol = float(s.get("dollar_vol") or (price * vol_num))

    # 1. الفلوت الحر (حد أقصى 14 نقطة — تدرج ناعم)
    f_num = parse_shares_str(s.get("float"))
    if f_num:
        if f_num <= 7_000_000:
            score += 14.0
        elif f_num <= 20_000_000:
            score += 10.0
        elif f_num <= 40_000_000:
            score += 7.0
        else:
            score += 4.0
    else:
        score += 8.0

    # 2. مسرّعات الحركة (Former Runner + الشورت — حد أقصى 10 نقاط)
    if s.get("former_runner"):
        score += 6.0
    fee = s.get("borrow_fee_num")
    short_avail = s.get("short_avail_num")
    if (fee is not None and fee >= 25.0) or (short_avail is not None and short_avail <= 60_000):
        score += 4.0
    elif fee is not None and fee >= 12.0:
        score += 2.0

    # 3. البنية الفنية الأساسية لكل مسار
    has_cat = bool(s.get("has_catalyst") or has_fresh_positive_catalyst(s.get("news")))
    s["has_catalyst"] = has_cat

    if track == "pivot":
        if vwap > 0 and price > 0:
            dist_pct = ((price - vwap) / vwap) * 100.0
            score += 8.0 if (-8.0 <= dist_pct <= 6.0) else 5.0
        else:
            score += 6.0

        if rsi < 24:
            score += 21.0
        elif rsi <= 31:
            score += 18.0
        elif (False and rsi <= 38):
            score += 14.0
        elif rsi <= 42.5:
            score += 11.0

        if "شمعة دوجي" in status or "ذيل سفلي" in status:
            score += 9.0
        elif "ارتداد أخضر" in status:
            score += 8.0
        if "جفاف بيع" in status or "جفاف سيولة" in status or rvol <= 1.15:
            score += 6.0
        if s.get("macd_bullish") or "MACD" in status:
            score += 7.0

        # المحور 5أ: أفضلية مرنة لقيعان الدولار فأعلى ($1.00+) الأكثر تماسكاً مؤسسياً (بدون حظر ما دونه)
        if price >= 1.00:
            score += 5.0
        if float(s.get("avg_dollar_vol10") or dollar_vol) >= 50_000:
            score += 2.0
        # المحور 1أ: محفز خبري إيجابي يدعم الارتداد من القاع
        if has_cat:
            score += 6.0
    elif track == "spark":
        is_ipo_td = bool(s.get("is_ipo_today"))
        if vwap > 0 and price > 0:
            dist_pct = ((price - vwap) / vwap) * 100.0
            if 0.0 <= dist_pct <= 7.0:
                score += 12.0
            elif 7.0 < dist_pct <= 14.0:
                score += 7.0
            elif -1.5 <= dist_pct < 0.0:
                score += 5.0

        if s.get("is_explosion_squeeze"):
            rot_e = float(s.get("float_rotation") or 0.0)
            score += 20.0
            if rot_e >= 0.75:
                score += 18.0
            elif rot_e >= 0.35:
                score += 14.0
            else:
                score += 10.0
            if rvol >= 4.0:
                score += 8.0
        elif is_ipo_td:
            # طرح اليوم: التقييم يعتمد على السيولة الحية والتمركز فوق الافتتاح/VWAP بدون الحاجة لمؤشرات تاريخية
            score += 22.0
            if vol_num >= 500_000:
                score += 16.0
            elif vol_num >= 150_000:
                score += 12.0
            elif vol_num >= 40_000:
                score += 8.0
            if dollar_vol >= 400_000:
                score += 5.0
        else:
            # شرارة السيولة المبكرة قبل الانفجار (فلوت مضغوط + سيولة شاذة أو شرارة 5 دقائق من قاعدة هادئة)
            if f_num and f_num <= 3_500_000:
                score += 6.0  # مكافأة إضافية للفلوت الشحيح جداً مثل OPTT
            if s.get("unusual_vol_signal"):
                score += 7.0
            if s.get("early_5m_ignition"):
                score += 9.0
            if rvol >= 5.0:
                score += 18.0
            elif rvol >= 3.0:
                score += 14.0
            elif rvol >= 2.0:
                score += 10.0
            elif s.get("early_5m_ignition"):
                score += 10.0

            sp_val = _extract_stock_gain_pct(s) or 5.0
            if 2.0 <= sp_val <= 10.0:
                score += 16.0
            elif 10.0 < sp_val <= 24.0:
                score += 12.0

            if vol_num >= 250_000:
                score += 9.0
            elif vol_num >= 60_000:
                score += 6.0

        if has_cat:
            score += 10.0
    else:
        if vwap > 0 and price > 0:
            dist_pct = ((price - vwap) / vwap) * 100.0
            if 0.0 <= dist_pct <= 8.0:
                score += 11.0
            elif 8.0 < dist_pct <= MAX_VWAP_EXTENSION_PCT:
                score += 7.0
            elif -1.5 <= dist_pct < 0.0:
                score += 5.0

        rot = float(s.get("float_rotation") or 0)
        rot_thresh = 0.10 if session_code in ("pre", "after") else 0.35
        if rot >= rot_thresh:
            score += 5.0

        spike = _extract_stock_gain_pct(s)
        if spike > 0:
            if 3.0 <= spike <= 16.0:
                score += 23.0
            elif 16.0 < spike <= 26.0:
                score += 18.0
            elif 26.0 < spike <= MAX_MOMENTUM_GAIN_PCT:
                score += 12.0
        elif "زخم" in status:
            score += 18.0

        if session_code in ("pre", "after"):
            if vol_num >= 200_000:
                score += 11.0
            elif vol_num >= 50_000:
                score += 8.0
            elif vol_num >= 12_000:
                score += 5.0
        else:
            if vol_num >= 1_500_000:
                score += 11.0
            elif vol_num >= 350_000:
                score += 8.0
            elif vol_num >= 80_000:
                score += 5.0

        if rvol >= 4.0:
            score += 9.0
        elif rvol >= 2.4:
            score += 6.0
        if s.get("early_5m_ignition"):
            score += 8.0

        # المحور 1أ: وزن المحفز الخبري الإيجابي الحديث في الزخم (+10 نقاط)
        if has_cat:
            score += 10.0

        # المحور 4: مكافأة السيولة الدولارية القوية
        dvol_strong = 250_000.0 if session_code in ("pre", "after") else 1_500_000.0
        if dollar_vol >= dvol_strong:
            score += 4.0

    # المحور 2: المساحة المفتوحة للهدف (Room-to-Run %) قبل أول مقاومة / رأس شمعة كسر
    room_pct = s.get("room_pct")
    if room_pct is None:
        room_pct = calc_overhead_room_pct(s.get("entry") or price, s.get("r1"), s.get("breakdown_head"), s.get("ma20"), track)
        s["room_pct"] = room_pct
    if room_pct >= 18.0:
        score += 7.0
    elif room_pct >= 11.0:
        score += 3.0
    elif room_pct < 7.0:
        score -= 6.0

    # المحور 2ب: مكافأة النطاق السعري الخفيف السريع ($0.35 - $3.50 مع فلوت <= 12M) وخصم الأسهم الثقيلة البطيئة (> $6 وفلوت > 15M)
    if 0.35 <= price <= 3.50 and (f_num is None or f_num <= 12_000_000):
        score += 7.0
    elif price > 6.0 and f_num and f_num > 15_000_000 and not (has_cat and rvol >= 3.5):
        score -= 9.0

    # المحور 3: ديناميكية شموع الـ 5 دقائق وزحام السيولة الفورية (آخر 5 دقائق)
    score += float(s.get("intraday_5m_bonus") or 0.0)
    dvol_5m_now = float(s.get("pulse_5m_dvol") or 0.0)
    if dvol_5m_now >= 300_000:
        score += 6.0
    elif dvol_5m_now >= 150_000:
        score += 3.5
    v1_sc = float(s.get("float_vel_1m_pct") or 0.0)
    v3_sc = float(s.get("float_vel_3m_pct") or 0.0)
    if v1_sc >= 1.5 or v3_sc >= 3.5:
        score += 6.5
    elif v1_sc >= 0.8 or v3_sc >= 2.0:
        score += 4.0

    # المحور 5ب: الذاكرة السلوكية للسهم من سجل مستوانا (+5 للنظيف / -5 أو -12 للمصائد المتكررة)
    score += float(s.get("memory_adj") if s.get("memory_adj") is not None else TICKER_MEMORY_MAP.get(sym, 0.0))

    # المحور 6: نبض سيولة السمول-كاب العام (IWM)
    score += float(s.get("iwm_adj") if s.get("iwm_adj") is not None else IWM_REGIME_SCORE)

    if s.get("red_flag") or "خطر تخفيف" in status or "طرح SEC" in status:
        score -= 35.0

    return round(max(0.0, min(score, 100.0)), 1)


def build_stock_forecast(s):
    score = float(s.get("score") or 0.0)
    track = s.get("track", "")
    status = str(s.get("status", ""))
    vwap = s.get("vwap")
    entry = s.get("entry")
    stop = s.get("stop")
    target20 = s.get("target20")
    r1 = s.get("r1")
    room_pct = s.get("room_pct")
    red_flag = bool(s.get("red_flag") or "خطر تخفيف" in status or "طرح SEC" in status)

    power_hour_note = " (⚡ ساعة Power Hour — التزم بجني الربح السريع أو الوقف)" if s.get("power_hour") else ""
    cat_note = " مدعوماً بمحفز خبري إيجابي" if s.get("has_catalyst") else ""
    room_note = f" (مساحة مفتوحة +{room_pct:.0f}% قبل أول مقاومة)" if (room_pct and room_pct >= 12.0) else ""

    if red_flag:
        grade = "C (حذر - خطر تخفيف/طرح SEC)"
        forecast = (
            f"توقع تذبذب حاد ومخاطرة مرتفعة لوجود إفصاح طرح أو تخفيف؛ "
            f"يُفضّل التجنب أو الاكتفاء بمضاربة لحظية بوقف صارم عند ${stop}."
        )
    elif track == "pivot":
        if score >= MIN_GRADE_A_PLUS_SCORE:
            grade = "A+ (ارتكاز مكتمل)"
        elif score >= MIN_GRADE_A_SCORE:
            grade = "A (ارتكاز قوي)"
        elif score >= 68:
            grade = "B (ارتكاز للمراقبة)"
        else:
            grade = "C (مراقبة القاع)"

        res_note = f" ومقاومة ${r1}" if r1 else ""
        vol_num = parse_shares_str(s.get("volume")) or 0
        dry_note = " (⚠️ سيولة جافة - استخدم أمر محدد Limit)" if vol_num < 15_000 else ""
        forecast = (
            f"ارتكاز وايكوف حي بعد استرجاع المشترين للـ VWAP{cat_note}؛ يستهدف ${s.get('target10')} (+20%) ثم ${target20} (+35%) و${s.get('target30')} (+60%){res_note}{room_note}، "
            f"بشرط تماسك الطلب قرب ${entry} وعدم كسر وقف ${stop}.{dry_note}"
        )
    elif track == "spark":
        is_ipo_td = bool(s.get("is_ipo_today"))
        if score >= MIN_GRADE_A_PLUS_SCORE:
            grade = "A+ (طرح قيادي نشط)" if is_ipo_td else "A+ (شرارة انفجارية)"
        elif score >= MIN_GRADE_A_SCORE:
            grade = "A (طرح جديد قوي)" if is_ipo_td else "A (شرارة سيولة قوية)"
        elif score >= 68:
            grade = "B (طرح جديد نشط)" if is_ipo_td else "B (شرارة مبكرة)"
        else:
            grade = "C (شرارة للمراقبة)"

        t1_p = s.get("target10")
        t2_p = s.get("target20")
        t3_p = s.get("target30")
        support_ref = f"VWAP (${vwap})" if vwap else f"دعم ${entry}"
        if is_ipo_td:
            forecast = (
                f"طرح جديد بسيولة حية{cat_note}؛ سُلّم أهداف مفتوح يبدأ من ${t1_p} (+20%) ثم ${t2_p} (+50%) وحتى ${t3_p} (+100%) بوقف متحرك، "
                f"بشرط الثبات أعلى {support_ref} ووقف مبدئي عند ${stop} (-6%)."
            )
        else:
            forecast = (
                f"شرارة سيولة شاذة على فلوت مضغوط{cat_note}{room_note}؛ تستهدف ${t1_p} (+20%) ثم تلاحق ${t2_p} (+50%) و${t3_p} (+100%) بوقف رابح متحرك، "
                f"مع التزام بوقف ${stop} (-6%) تحت {support_ref}.{power_hour_note}"
            )
    else:
        if score >= MIN_GRADE_A_PLUS_SCORE:
            grade = "A+ (زخم قيادي)"
        elif score >= MIN_GRADE_A_SCORE:
            grade = "A (زخم قوي)"
        elif score >= 68:
            grade = "B (زخم للمراقبة)"
        else:
            grade = "C (زخم ضعيف)"

        support_ref = f"VWAP (${vwap})" if vwap else f"دعم ${entry}"
        forecast = (
            f"بداية موجة زخم حية بنبض شريط متسارع{cat_note}؛ تستهدف ${s.get('target10')} (+20%) ثم تلاحق ${target20} (+35%) و${s.get('target30')} (+60%) بوقف رابح متحرك{room_note}، "
            f"بشرط الثبات أعلى {support_ref} بوقف رشيق عند ${stop} (-6%).{power_hour_note}"
        )

    grade_letter = "A+" if grade.startswith("A+") else ("A" if grade.startswith("A") else ("B" if grade.startswith("B") else "C"))
    s["grade"] = grade_letter
    s["confidence_grade"] = grade
    s["forecast"] = forecast
    return s


def pre_rank_pool(stock_list, max_mom=16, max_piv=12, max_spk=10, incumbent_syms=None):
    inc_set = set(incumbent_syms or ())
    pool = []
    for s in stock_list:
        s["score"] = compute_quality_score(s)
        status_str = str(s.get("status", ""))
        if s.get("red_flag") or "خطر تخفيف" in status_str:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            continue
        if float(s.get("score") or 0.0) < 52.0:
            continue
        pool.append(s)

    mom_all = sorted([s for s in pool if s.get("track") == "momentum"], key=lambda x: x["score"], reverse=True)
    piv_all = sorted([s for s in pool if s.get("track") == "pivot"], key=lambda x: x["score"], reverse=True)
    spk_all = sorted([s for s in pool if s.get("track") == "spark"], key=lambda x: x["score"], reverse=True)

    def _pick_with_incumbents(items, cap):
        picked = list(items[:cap])
        picked_syms = {x["symbol"] for x in picked}
        for x in items[cap:]:
            if x["symbol"] in inc_set and x["symbol"] not in picked_syms:
                picked.append(x)
                picked_syms.add(x["symbol"])
        return picked

    return (
        _pick_with_incumbents(mom_all, max_mom)
        + _pick_with_incumbents(piv_all, max_piv)
        + _pick_with_incumbents(spk_all, max_spk)
    )


def _apply_track_stability(track_items, max_slots, incumbent_syms=None, margin=STABILITY_MARGIN):
    """تطبيق قاعدة الاستقرار (+5 نقاط): ملء المقاعد الشاغرة فوراً، وعدم إزاحة سهم حالي سليم إلا ببديل يتفوق عليه بـ 5 نقاط فأكثر"""
    if not track_items or max_slots <= 0:
        return []
    inc_set = set(incumbent_syms or ())
    if not inc_set:
        return sorted(track_items, key=lambda x: x["score"], reverse=True)[:max_slots]

    incumbents = sorted(
        [s for s in track_items if s["symbol"] in inc_set],
        key=lambda x: x["score"],
        reverse=True
    )[:max_slots]
    challengers = sorted(
        [s for s in track_items if s["symbol"] not in inc_set],
        key=lambda x: x["score"],
        reverse=True
    )

    chosen = list(incumbents)

    # 1. ملء أي كرسي شاغر مباشرةً بدون اشتراط فارق الـ 5 نقاط
    while len(chosen) < max_slots and challengers:
        chosen.append(challengers.pop(0))

    # 2. إحلال البديل الجديد مكان أضعف سهم حالي فقط إذا تفوق عليه بـ margin (+5.0 نقاط) فأكثر
    while challengers:
        curr_incumbents = [s for s in chosen if s["symbol"] in inc_set]
        if not curr_incumbents:
            break
        weakest_inc = min(curr_incumbents, key=lambda x: float(x["score"]))
        best_chal = challengers[0]
        diff = round(float(best_chal["score"]) - float(weakest_inc["score"]), 2)
        if diff >= margin:
            print(
                f"[STABILITY] Replaced {weakest_inc['symbol']} ({weakest_inc['score']}) "
                f"with {best_chal['symbol']} ({best_chal['score']}, +{diff:.1f} pts)"
            )
            chosen.remove(weakest_inc)
            chosen.append(challengers.pop(0))
        else:
            break

    chosen.sort(key=lambda x: x["score"], reverse=True)
    return chosen[:max_slots]


def select_and_rank_stocks(stock_list, session, incumbent_syms=None):
    """انتقاء نخبوي مرن حسب الجلسة: تقليص البري-ماركت (حد أقصى 2 وتقييم >=80 بلا ارتكاز) وتوسيع السوق الرسمي (حتى 5 وتقييم >=75)"""
    sess_code = session.get("code", "regular")
    min_req_score = float(session.get("min_score") or get_session_min_score(sess_code))
    max_tot = int(session.get("max_total") or MAX_RADAR_TOTAL)
    max_mom = int(session.get("max_momentum", MAX_RADAR_MOMENTUM))
    max_piv = int(session.get("max_pivot", MAX_RADAR_PIVOT))
    max_spk = int(session.get("max_spark", MAX_RADAR_SPARK))

    qualified = []
    seen_syms = set()
    for s in stock_list:
        sym = s.get("symbol")
        if not sym or sym in seen_syms or sym in HARD_DISQUALIFIED_SYMS:
            continue
        if (
            s.get("dead_tape_15m")
            or s.get("overextended_or_broken")
            or s.get("last_5m_dump")
            or s.get("active_5m_knife")
            or s.get("thin_single_candle_fakeout")
            or s.get("watchlist_only")
        ):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        if s.get("track") == "pivot" and max_piv <= 0:
            continue
        status_str = str(s.get("status", ""))
        if any(bad in status_str for bad in ("خطر تخفيف", "طرح SEC", "ممتد", "راقب التراجع", "انتظر تراجع")):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        if s.get("red_flag"):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        if s.get("track") in ("momentum", "spark"):
            is_ipo_s = bool(s.get("is_ipo_today"))
            is_exp_s = bool(s.get("is_explosion_squeeze"))
            max_g = 130.0 if is_ipo_s else (MAX_EXPLOSION_GAIN_PCT if is_exp_s else MAX_MOMENTUM_GAIN_PCT)
            max_vw_ext = 14.0 if is_ipo_s else (MAX_EXPLOSION_VWAP_EXT_PCT if is_exp_s else MAX_VWAP_EXTENSION_PCT)
            if _extract_stock_gain_pct(s) > max_g:
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
            if s.get("vwap") and float(s["vwap"]) > 0:
                dist_v = ((float(s["price"]) - float(s["vwap"])) / float(s["vwap"])) * 100.0
                if dist_v > max_vw_ext or dist_v < -1.0:
                    HARD_DISQUALIFIED_SYMS.add(sym)
                    continue
        s["score"] = compute_quality_score(s)
        build_stock_forecast(s)
        is_inc_sel = bool(incumbent_syms and sym in incumbent_syms)
        if not is_inc_sel:
            if float(s.get("score") or 0.0) < max(min_req_score, MIN_GRADE_A_SCORE):
                continue
            if s.get("grade") not in ("A", "A+"):
                continue
            if sess_code != "closed" and s.get("track") in ("momentum", "spark") and not s.get("is_ipo_today"):
                if s.get("green_vol_dom_5m") is False:
                    continue
        else:
            if float(s.get("score") or 0.0) < 74.0:
                continue
        seen_syms.add(sym)
        qualified.append(s)

    global _LAST_USER_QUALIFIED_POOL
    _LAST_USER_QUALIFIED_POOL = sorted(list(qualified), key=lambda x: float(x.get("score") or 0.0), reverse=True)
    mom_all = [s for s in qualified if s.get("track") == "momentum"]
    piv_all = [s for s in qualified if s.get("track") == "pivot"]
    spk_all = [s for s in qualified if s.get("track") == "spark"]

    mom_selected = _apply_track_stability(mom_all, max_mom, incumbent_syms=incumbent_syms, margin=STABILITY_MARGIN)
    piv_selected = _apply_track_stability(piv_all, max_piv, incumbent_syms=incumbent_syms, margin=STABILITY_MARGIN)
    spk_selected = _apply_track_stability(spk_all, max_spk, incumbent_syms=incumbent_syms, margin=STABILITY_MARGIN)

    selected = mom_selected + piv_selected + spk_selected
    selected.sort(key=lambda x: x["score"], reverse=True)
    return selected[:max_tot]


def filter_dead_old_stocks(old_stocks, new_syms, session_code="regular"):
    """تحديث أسعار الأسهم النشطة السابقة وإبقاء أسهم الزخم الحية لنفس الجلسة ما دامت فوق الوقف والـ VWAP"""
    kept = []
    check_syms = [s["symbol"] for s in old_stocks if s["symbol"] not in new_syms]
    live_prices = {}

    if check_syms:
        if session_code in ("pre", "after"):
            tv_q = fetch_tv_batch_extended_quotes(check_syms, session_code, allow_reg_fallback=True)
            for sym, q in tv_q.items():
                if q.get("price"):
                    live_prices[sym] = float(q["price"])

        missing_syms = [sym for sym in check_syms if sym not in live_prices]
        if FINVIZ_KEY and missing_syms and session_code == "regular":
            fv_q = fetch_finviz_batch_quotes(missing_syms)
            for sym, q in fv_q.items():
                if q.get("price"):
                    live_prices[sym] = float(q["price"])

        missing_syms = [sym for sym in check_syms if sym not in live_prices]
        if missing_syms:
            try:
                single_mode = len(missing_syms) == 1
                df = yf.download(
                    tickers=missing_syms if not single_mode else missing_syms[0],
                    period="1d",
                    interval="5m",
                    group_by="ticker",
                    prepost=True,
                    threads=True,
                    progress=False
                )
                if df is not None and not df.empty:
                    for sym in missing_syms:
                        try:
                            sub = _extract_yf_ticker_subdf(df, sym, single_mode=single_mode, convert_ny_tz=False)
                            if sub is None or sub.empty:
                                continue
                            closes = _safe_series(sub, "Close")
                            if not closes.empty:
                                live_prices[sym] = float(closes.iloc[-1])
                        except Exception:
                            continue
            except Exception:
                pass

    for s in old_stocks:
        sym = s["symbol"]
        if sym in new_syms or sym in HARD_DISQUALIFIED_SYMS:
            continue
        st_old = str(s.get("status", ""))
        if s.get("watchlist_only") or any(w in st_old for w in ("ممتد", "راقب التراجع", "انتظر تراجع")):
            continue
        trk_old = s.get("track")
        if trk_old in ("momentum", "spark"):
            max_g_old = 130.0 if s.get("is_ipo_today") else (MAX_EXPLOSION_GAIN_PCT if s.get("is_explosion_squeeze") else MAX_MOMENTUM_GAIN_PCT)
            if _extract_stock_gain_pct(s) > max_g_old:
                continue
        if trk_old == "spark":
            min_allowed = MIN_PRICE_SPARK
            max_allowed = MAX_PRICE_SPARK_IPO if s.get("is_ipo_today") else MAX_PRICE_SPARK
        elif trk_old == "momentum":
            min_allowed = MIN_PRICE_MOMENTUM
            max_allowed = MAX_PRICE_MOMENTUM
        else:
            min_allowed = MIN_PRICE_PIVOT
            max_allowed = MAX_PRICE_PIVOT
        if (s.get("price") or 0) < min_allowed or (s.get("price") or 0) > max_allowed:
            continue
        curr = live_prices.get(sym)
        if curr is not None:
            stop = s.get("stop") or 0
            orig_prc = s.get("price") or curr
            entry_ref = s.get("entry") or orig_prc
            vwap_ref = s.get("vwap") or 0
            if curr <= stop or curr <= orig_prc * 0.91:
                print(f"[CLEANUP] Dropped stopped/weak stock {sym} (curr: {curr:.3f}, stop: {stop})")
                continue
            max_fly_mult = 1.65 if trk_old == "spark" else 1.40
            if entry_ref > 0 and curr >= entry_ref * max_fly_mult:
                print(f"[CLEANUP] Dropped already-flown stock {sym} (reached cap from entry)")
                continue
            if trk_old in ("momentum", "spark"):
                max_vw_ext_old = 16.0 if s.get("is_ipo_today") else MAX_VWAP_EXTENSION_PCT
                if vwap_ref > 0 and (curr < vwap_ref * 0.98 or curr > vwap_ref * (1.0 + max_vw_ext_old / 100.0)):
                    print(f"[CLEANUP] Dropped broken/overextended {trk_old} {sym} (curr: {curr:.3f}, vwap: {vwap_ref:.3f})")
                    continue
            s["price"] = round_px(curr)
        kept.append(s)
    return kept


def merge_daily_stocks(old_stocks, new_stocks, session, incumbent_syms=None):
    """دمج الأسهم لنفس الجلسة/اليوم مع تحديث الـ VWAP اللحظي للأسهم المحتفظ بها وتطبيق هامش الاستقرار (+5 نقاط)"""
    inc_set = set(incumbent_syms) if incumbent_syms is not None else {
        x["symbol"] for x in old_stocks
        if x.get("symbol") and (x.get("track") not in ("momentum", "spark") or x.get("session") == session["code"])
    }
    new_syms = {s["symbol"] for s in new_stocks}
    alive_old = filter_dead_old_stocks(old_stocks, new_syms, session_code=session["code"])
    if alive_old:
        for _x in alive_old:
            _x['is_incumbent'] = True
        alive_old = enrich_with_intraday_vwap(alive_old)

    merged = {}
    for s in alive_old:
        if s.get("track") in ("momentum", "spark") and s.get("session") != session["code"]:
            continue
        sym = s["symbol"]
        if (
            sym in HARD_DISQUALIFIED_SYMS
            or s.get("last_5m_dump")
            or s.get("active_5m_knife")
            or s.get("thin_single_candle_fakeout")
            or s.get("overextended_or_broken")
        ):
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        sec_form = check_sec_silent_dilution(sym, is_ipo_today=bool(s.get("is_ipo_today")))
        if sec_form:
            s["red_flag"] = True
            HARD_DISQUALIFIED_SYMS.add(sym)
            continue
        for _tmp_k in ("overextended_or_broken", "last_5m_dump", "active_5m_knife", "thin_single_candle_fakeout", "active_5m_bars", "is_incumbent"):
            s.pop(_tmp_k, None)
        f_num = parse_shares_str(s.get("float"))
        if f_num is None:
            f_num = get_float_num(sym)
            s["float"] = format_shares(f_num)
        if is_float_allowed(s.get("track"), f_num, sym, is_ipo_today=bool(s.get("is_ipo_today"))):
            if "news" not in s:
                s["news"] = fetch_stock_news(sym, translate=False)
            if has_recent_red_flag(s.get("news")) and "خطر تخفيف" not in str(s.get("status", "")):
                s["red_flag"] = True
                s["status"] = f"{s.get('status', '')} 🚨 خطر تخفيف/إفلاس".strip()
                HARD_DISQUALIFIED_SYMS.add(sym)
                continue
            s.update(get_short_info(sym, s.get("ce_exchange", "nasdaq")))
            merged[sym] = s

    for s in new_stocks:
        merged[s["symbol"]] = s

    ranked = select_and_rank_stocks(list(merged.values()), session, incumbent_syms=inc_set)
    return translate_stock_news(ranked)


# ==================== HISTORY & PERFORMANCE ("مستوانا") ====================

def _safe_series(df, col_name):
    col = df[col_name]
    if hasattr(col, "ndim") and col.ndim > 1:
        col = col.iloc[:, 0]
    return col.dropna()


def _parse_history_start_ny(h):
    ts = h.get("scanned_ts")
    if ts:
        try:
            return datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(NY_TZ)
        except Exception:
            pass
    d_str = str(h.get("date") or "").strip()
    t_str = str(h.get("scanned_at") or "").strip().upper()
    if d_str and t_str:
        try:
            dt_ksa = datetime.strptime(f"{d_str} {t_str}", "%Y-%m-%d %I:%M %p").replace(tzinfo=KSA_TZ)
            return dt_ksa.astimezone(NY_TZ)
        except Exception:
            pass
    return None


def _infer_session_from_ksa_time(scanned_at_str, date_str=None):
    """استنتاج فترة السوق (pre / regular / after) بتحويل توقيت السعودية مباشرة إلى نيويورك لمراعاة التوقيت الصيفي والشتوي والإغلاق المبكر"""
    s = str(scanned_at_str or "").strip().upper()
    if not s:
        return "regular"
    d_part = str(date_str or now_ksa().strftime("%Y-%m-%d")).strip()[:10]
    try:
        dt_ksa = datetime.strptime(f"{d_part} {s}", "%Y-%m-%d %I:%M %p").replace(tzinfo=KSA_TZ)
        dt_ny = dt_ksa.astimezone(NY_TZ)
        mins_ny = dt_ny.hour * 60 + dt_ny.minute
        reg_close = get_ny_market_schedule(dt_ny)["reg_close_mins"]
        if 240 <= mins_ny < 570:
            return "pre"
        if 570 <= mins_ny < reg_close:
            return "regular"
        return "after"
    except Exception:
        return "regular"


def _get_book_tier_params(track, base_price, book_mode="user", vcp_stop_pct=None):
    """إرجاع معاملات الوقف والأهداف وسلالم التأمين الموحدة لأي صفقة (مسارات المستخدم أو قناص جيميناي)"""
    if book_mode == "ai" or track == "gemini":
        t1_m, t2_m, t3_m = AI_TARGETS_MULT
        return {
            "is_intraday": True,
            "stop_mult": get_ai_stop_mult(base_price),
            "be_pct": AI_BREAKEVEN_PCT,
            "hw_trig_pct": AI_HALFWAY_TRIGGER_PCT,
            "hw_lock_pct": AI_HALFWAY_PROFIT_PCT,
            "t1_m": t1_m, "t2_m": t2_m, "t3_m": t3_m,
            "t1_floor_pct": AI_TRAIL_FLOOR_T1_PCT,
            "t2_floor_pct": AI_TRAIL_FLOOR_T2_PCT,
            "lbl_t1": "حقق هدف 15%",
            "lbl_t2": "حقق هدف 30%",
            "lbl_t3": "حقق هدف 60%",
        }
    is_spark = (track == "spark")
    is_intraday = track in ("momentum", "spark") or bool(vcp_stop_pct)
    stop_mult = SPARK_STOP_MULT if is_spark else (MOMENTUM_STOP_MULT if track == "momentum" else PIVOT_STOP_MULT)
    if vcp_stop_pct:   # ارتكاز VCP: لحظي بلا تبييت، بوقفه الهيكلي
        stop_mult = 1.0 - float(vcp_stop_pct) / 100.0
    t1_m, t2_m, t3_m = get_track_target_mults(track)
    return {
        "is_intraday": is_intraday,
        "stop_mult": stop_mult,
        "be_pct": BREAKEVEN_TRIGGER_PCT,
        "hw_trig_pct": HALFWAY_LOCK_TRIGGER_SPARK if is_spark else HALFWAY_LOCK_TRIGGER_STD,
        "hw_lock_pct": HALFWAY_LOCK_PROFIT_SPARK if is_spark else HALFWAY_LOCK_PROFIT_STD,
        "t1_m": t1_m, "t2_m": t2_m, "t3_m": t3_m,
        "t1_floor_pct": TRAIL_FLOOR_T1_SPARK_PCT if is_spark else TRAIL_FLOOR_T1_STD_PCT,
        "t2_floor_pct": TRAIL_FLOOR_T2_SPARK_PCT if is_spark else TRAIL_FLOOR_T2_STD_PCT,
        "lbl_t1": "حقق هدف 20%",
        "lbl_t2": "حقق هدف 50%" if is_spark else "حقق هدف 35%",
        "lbl_t3": "حقق هدف 100%" if is_spark else "حقق هدف 60%",
    }


def _resolve_realtime_entry_price(sym, cur_price, rt_flag, src_label, session_code, ny_now=None):
    """
    تأكيد سعر الدخول اللحظي الفعلي في جميع الجلسات (البري-ماركت + الرسمي + الأفتر-آورز):
    1) يعتمد فوراً أي سعر قادم من اشتراك Finviz Elite المدفوع (0-Delay 4AM-8PM ET) بغض النظر عن حالة TradingView.
    2) إن كان المصدر المتاح متأخراً، يحاول الترقية فوراً من Finviz Elite لنفس الجلسة، ثم من أحدث شمعة دقيقة حية (<= 120ث).
    """
    sym_u = str(sym or "").strip().upper()
    src_s = str(src_label or "")
    tv_m = _TV_CROWD_METRICS_CACHE.get(sym_u) or {}
    tv_delayed = "delayed" in str(tv_m.get("update_mode") or "").lower()

    if src_s.startswith("finviz_elite"):
        return True, round_px(cur_price), src_s
    if bool(rt_flag) and not tv_delayed:
        return True, round_px(cur_price), (src_s or "rt")

    if FINVIZ_KEY and session_code in ("pre", "regular", "after"):
        fv_q = fetch_finviz_batch_quotes([sym_u], session_code=session_code, allow_reg_fallback=False).get(sym_u)
        if fv_q and fv_q.get("price") and fv_q.get("rt_verified"):
            return True, round_px(fv_q["price"]), str(fv_q.get("source") or "finviz_elite")

    dt_ny = ny_now or datetime.now(NY_TZ)
    bars_1m = _filter_bars_for_session(_INTRADAY_1M_CACHE.get(sym_u) or [], session_code)
    act_1m = [b for b in bars_1m if float(b.get("volume") or 0.0) > 0]
    if act_1m:
        age_sec = (dt_ny - act_1m[-1]["dt_ny"]).total_seconds()
        if 0.0 <= age_sec <= 125.0 and float(act_1m[-1]["close"]) > 0:
            return True, round_px(act_1m[-1]["close"]), "yf_1m_fresh"

    return False, round_px(cur_price), "delayed_blocked"


def _active_stop_for_state(levels, st):
    """تحديد الوقف الفعال المسلّح مسبقاً قبل بداية الشمعة الحالية"""
    if st.get("hit_t2"):
        return levels["t2_floor"], "t2_floor"
    if st.get("hit_t1"):
        return levels["t1_floor"], "t1_floor"
    if st.get("hw_armed"):
        return levels["hw_floor"], "hw_floor"
    if st.get("be_armed"):
        return levels["base"], "be_floor"
    return levels["orig_stop"], "orig_stop"


def _step_price_bar(bo, bh, bl, bc, levels, st, allow_tier_arming=True):
    """
    محرك معالجة الشموع المتحفظ المعتمد بعد تدقيق Claude + Codex (v6.8):
    1) تنفيذ أوامر الوقف بواقعية الفجوات السعرية: exit_px = min(bar_open, active_stop).
    2) تسجيل أسوأ هبوط بعد الدخول (trough_price -> min_pct / MAE) بجانب أعلى قمة (peak_price -> max_pct / MFE).
    3) تسليح الوقف المتحرك للشموع التالية فقط، وعدم تلويث الحالة بالشمعة الجارية غير المكتملة.
    """
    active_stop, stop_reason = _active_stop_for_state(levels, st)
    cur_trough = float(st.get("trough_price") or levels["base"])

    # 1. فحص كسر الوقف الفعال المسلّح مسبقاً مع احتساب انزلاق الفجوة السعرية الحقيقي min(open, stop)
    if bl <= active_stop:
        exit_px = round_px(min(bo, active_stop))
        st["trough_price"] = round_px(min(cur_trough, exit_px))
        st["closed_reason"] = stop_reason
        st["exit_px"] = exit_px
        return True

    # 2. تحديث أدنى قاع (MAE) وأعلى قمة (MFE) بعد الدخول
    st["trough_price"] = round_px(min(cur_trough, bl, bo, bc))
    st["peak_price"] = round_px(max(st["peak_price"], bh))

    # 3. الهدف الأقصى الثالث (أمر بيع محدد معلق Limit Order عند T3 يتنفذ عند ملامسته أو افتتاح الفجوة الصاعدة فوقه)
    if bh >= levels["t3"]:
        if allow_tier_arming:
            st["hit_t3"] = st["hit_t2"] = st["hit_t1"] = st["hw_armed"] = st["be_armed"] = True
        st["closed_reason"] = "hit_t3"
        st["exit_px"] = round_px(max(bo, levels["t3"])) if bo > levels["t3"] else levels["t3"]
        return True

    # 4. تسليح سلالم الوقف المتحرك للشموع التالية فقط (لا نغلق بربح متحرك مفترض على نفس الشمعة التي لمسته!)
    if allow_tier_arming:
        if bh >= levels["t2"]:
            st["hit_t2"] = st["hit_t1"] = st["hw_armed"] = st["be_armed"] = True
        elif bh >= levels["t1"]:
            st["hit_t1"] = st["hw_armed"] = st["be_armed"] = True
        elif bh >= levels["hw_trigger"]:
            st["hw_armed"] = st["be_armed"] = True
        elif bh >= levels["be_trigger"]:
            st["be_armed"] = True

    return False


def register_book_signals(history, qualified_stocks, today_str, session_code="regular", book_mode="user", ny_now=None):
    """تسجيل الصفقات الجديدة بسعر لحظي مؤكد مع منع تكرار صفقات الارتكاز المفتوحة عبر الأيام"""
    dt_ny = ny_now or datetime.now(NY_TZ)
    ny_today = dt_ny.strftime("%Y-%m-%d")
    ny_mins = dt_ny.hour * 60 + dt_ny.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []
    if session_code == "closed" or is_opening_bell_chaos(session_code, ny_mins):
        return history

    dead_intraday_zone = is_dead_zone_for_new_intraday(session_code, ny_mins, ny_dt=dt_ny)
    if book_mode == "ai" and dead_intraday_zone:
        return history

    clean_hist = [
        h for h in (history or [])
        if (h.get("ny_date") or h.get("date") or "") >= PERF_START_DATE
        and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ]
    existing_keys = {(h["symbol"], h.get("ny_date") or h.get("date")) for h in clean_hist}
    # منع تكرار تسجيل أي سهم لا تزال له صفقة مفتوحة من يوم سابق (مثل ارتكاز وايكوف متعدد الأيام — Codex #5)
    open_any_date_syms = {h["symbol"] for h in clean_hist if not h.get("closed")}

    today_sess_entries = [
        h for h in clean_hist
        if (h.get("ny_date") or h.get("date")) == ny_today and h.get("session") == session_code
    ]
    open_now_count = sum(1 for h in clean_hist if not h.get("closed") and (h.get("session") == session_code or (_is_classic_pivot(h) and session_code == "regular")))
    stops_today_sess = sum(1 for h in today_sess_entries if "الوقف" in str(h.get("status") or ""))
    stop_limit_cb = 2 if book_mode == "ai" else CIRCUIT_BREAKER_STOPS
    req_min_grade_score = MIN_GRADE_A_PLUS_SCORE if stops_today_sess >= stop_limit_cb else MIN_GRADE_A_SCORE
    max_open_concurrent = get_max_concurrent_open(session_code, book_mode=book_mode)
    if open_now_count >= max_open_concurrent:
        return clean_hist
    if book_mode == "user" and _cap_shield is not None and _cap_shield.breaker_hit(clean_hist, ny_today):
        pnl_today = _cap_shield.realized_today_usd(clean_hist, ny_today)
        print(f"[DAILY BREAKER] No new user trades today: realized ${pnl_today}")
        _cap_shield.notify_breaker_once(ny_today, pnl_today)
        return clean_hist
    trades_left = user_trades_left_today(clean_hist, ny_today) if book_mode == "user" else MAX_HISTORY_ITEMS

    now_ts = int(dt_ny.astimezone(timezone.utc).timestamp())
    last_sig_ts = max([int(h.get("scanned_ts") or 0) for h in today_sess_entries], default=0)
    cooldown_sec = AI_SIGNAL_COOLDOWN_SEC if book_mode == "ai" else MIN_SIGNAL_COOLDOWN_SEC

    added_this_cycle = 0
    ranked_q = sorted(qualified_stocks or [], key=lambda x: float(x.get("score") or 0.0), reverse=True)
    for s in ranked_q:
        if open_now_count >= max_open_concurrent or added_this_cycle >= trades_left:
            break
        sym_sig = str(s.get("symbol") or "").strip().upper()
        if not sym_sig or sym_sig in open_any_date_syms:
            continue
        s_score = float(s.get("score") or 0.0)
        if s_score < req_min_grade_score:
            continue
        if book_mode == "user" and str(s.get("grade") or "A") not in ("A", "A+"):
            continue
        is_super_setup = bool(
            s.get("_bypass_cooldown_rotation")
            or s_score >= (88.0 if book_mode == "ai" else MIN_GRADE_A_PLUS_SCORE)
            or s.get("is_ipo_today")
            or s.get("is_explosion_squeeze")
        )
        if added_this_cycle >= 1 and not is_super_setup:
            break
        if last_sig_ts > 0 and (now_ts - last_sig_ts) < cooldown_sec and not is_super_setup:
            break
        if s.get("watchlist_only") or "راقب التراجع" in str(s.get("status", "")):
            continue

        trk_s = "gemini" if book_mode == "ai" else (s.get("track") or "momentum")
        if trk_s == "pivot" and (PIVOT_TRACK_FROZEN or session_code in ("pre", "after")):
            continue
        if dead_intraday_zone and trk_s in ("momentum", "spark", "gemini"):
            continue

        block = _v6_entry_block(s)
        if block:
            print(f"[V6.8 ENTRY BLOCK] {sym_sig} ({book_mode}): {block}")
            continue

        key = (sym_sig, ny_today)
        if key not in existing_keys:
            rt_ok, base, resolved_src = _resolve_realtime_entry_price(
                sym_sig,
                s.get("price"),
                s.get("rt_price_verified", True),
                s.get("price_source"),
                session_code,
                ny_now=dt_ny,
            )
            if not rt_ok or base <= 0:
                print(f"[RT-PRICE GUARD] Skipped registering {sym_sig}: delayed quote without Finviz Elite or fresh 1m print")
                continue
            s["price"] = base
            s["rt_price_verified"] = True
            s["price_source"] = resolved_src

            vcp_pct = _vcp_stop_pct(s, base) if book_mode == "user" else None
            trk_rec = "pivot" if vcp_pct else trk_s
            params = _get_book_tier_params(trk_rec, base, book_mode=book_mode, vcp_stop_pct=vcp_pct)
            sess_c = s.get("session") if s.get("session") in ("pre", "regular", "after") else session_code
            sess_lbl = SESSION_LABELS_AR.get(sess_c, "السوق الرسمي")
            rec = {
                "symbol": sym_sig,
                "engine_version": CURRENT_ACCT_VERSION,
                "exchange": normalize_exchange(s.get("exchange") or s.get("ce_exchange"), symbol=sym_sig),
                "track": trk_rec,
                "grade": "A+" if s_score >= MIN_GRADE_A_PLUS_SCORE else "A",
                "score": round(s_score, 1),
                "session": sess_c,
                "session_label": sess_lbl,
                "date": today_str,
                "ny_date": ny_today,
                "scanned_at": s.get("scanned_at") or now_ksa().strftime("%I:%M %p"),
                "scanned_ts": now_ts,
                "last_done_bar_ts": 0,
                "done_recent_ts": [],
                "done_sig_1m_ts": [],
                "signal_price": base,
                "entry": base,
                "ref_price": base,
                "peak_price": base,
                "done_peak_price": base,
                "trough_price": base,
                "done_trough_price": base,
                "filled_at_entry": True,
                "be_armed": False,
                "hw_armed": False,
                "hit_t1": False,
                "hit_t2": False,
                "hit_t3": False,
                "done_be_armed": False,
                "done_hw_armed": False,
                "done_hit_t1": False,
                "done_hit_t2": False,
                "done_hit_t3": False,
                "stop": round_px(base * params["stop_mult"]),
                "target10": round_px(base * params["t1_m"]),
                "target20": round_px(base * params["t2_m"]),
                "target30": round_px(base * params["t3_m"]),
                "current_price": base,
                "change_pct": 0.0,
                "max_pct": 0.0,
                "min_pct": 0.0,
                "status": "نشط",
                "closed": False,
            }
            if _cap_shield is not None:
                plan = _capital_plan(s, base, rec["stop"])
                rec.update(plan_shares=plan["shares"], plan_pos_usd=plan["pos_usd"], plan_risk_usd=plan["risk_usd"])
            rec["init_stop_pct"] = round((1.0 - params["stop_mult"]) * 100.0, 2)
            if book_mode == "user" and sess_c == "regular":
                rec["quiet_start"] = bool(s.get("quiet_start"))
                rec["gap_open_pct"] = s.get("gap_open_pct")
                if trk_rec in ("momentum", "spark") and s.get("wave_tag"):
                    rec["wave_tag"] = s["wave_tag"]
                    rec["wave_strict"] = bool(s["wave_tag"] == "2" and base >= STRICT_MIN_PRICE)
            if vcp_pct:
                rec.update(vcp_breakout=True, vcp_stop_pct=vcp_pct, vcp_base_track=trk_s)
            if book_mode == "ai":
                rec["trigger_mode"] = s.get("trigger_mode") or ("wave1" if s.get("early_5m_ignition") else "wave2")
            clean_hist.insert(0, rec)
            existing_keys.add(key)
            open_any_date_syms.add(sym_sig)
            open_now_count += 1
            added_this_cycle += 1
            last_sig_ts = now_ts

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    return [
        h for h in clean_hist
        if (h.get("ny_date") or h.get("date") or "") >= cutoff
        and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ][:MAX_HISTORY_ITEMS]


def update_trade_book(history, qualified_stocks, today_str, session_code="regular", book_mode="user", ny_now=None, live_quotes_override=None):
    """
    محرك المحاسبة التراكمية المتحفظ الموحد (v5.1 — Audited by Claude & Codex):
    - يغلق صفقات البري-ماركت والسوق الرسمي مع جرس نهاية السوق الرسمي (4:00 PM ET / 1:00 PM ET في الإغلاق المبكر) دون تعريضها للأفتر-آورز.
    - يمنع تسرب أسعار اليوم التالي إلى صفقات اليوم السابق نهائياً.
    - يفصل حالة الشموع المكتملة (done_*) عن الشمعة الجارية لمنع تكرار احتساب نفس الشمعة.
    - يفحص شموع الدقيقة (1m) داخل شمعة الإشارة فور الدخول، ويطبق انزلاق الفجوات الحقيقي min(open, stop)، ولا يفرض أي أرضية ربح وهمية عند الإغلاق الزمني.
    """
    dt_ny = ny_now or datetime.now(NY_TZ)
    ny_today = dt_ny.strftime("%Y-%m-%d")
    ny_mins = dt_ny.hour * 60 + dt_ny.minute
    now_utc_ts = int(dt_ny.astimezone(timezone.utc).timestamp())

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []

    history = [
        h for h in (history or [])
        if (h.get("ny_date") or h.get("date") or "") >= PERF_START_DATE
        and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ]

    if qualified_stocks:
        history = register_book_signals(history, qualified_stocks, today_str, session_code, book_mode=book_mode, ny_now=dt_ny)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    history = [
        h for h in history
        if (h.get("ny_date") or h.get("date") or "") >= cutoff
        and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ][:MAX_HISTORY_ITEMS]

    open_syms = list({h["symbol"] for h in history if not h.get("closed")})
    live_quotes = dict(live_quotes_override) if isinstance(live_quotes_override, dict) else {}
    if open_syms and session_code != "closed" and live_quotes_override is None:
        prefetch_batch_5m_bars(open_syms, yf_period="2d")
        fetch_batch_1m_crowd_bars(open_syms)
        if FINVIZ_KEY:
            live_quotes.update(fetch_finviz_batch_quotes(open_syms, session_code=session_code, allow_reg_fallback=(session_code == "regular")))
        missing_open = [s_o for s_o in open_syms if s_o not in live_quotes]
        if missing_open:
            live_quotes.update(fetch_tv_batch_extended_quotes(missing_open, session_code, allow_reg_fallback=False))

    for h in history:
        if book_mode == "ai":
            h["track"] = "gemini"
        trk_h = h.get("track") or ("gemini" if book_mode == "ai" else "momentum")
        if not h.get("session") or h.get("session") not in ("pre", "regular", "after"):
            h["session"] = _infer_session_from_ksa_time(h.get("scanned_at"), h.get("date"))
        if not h.get("session_label"):
            h["session_label"] = SESSION_LABELS_AR.get(h["session"], "السوق الرسمي")
        h["exchange"] = normalize_exchange(h.get("exchange"), symbol=h.get("symbol"))

        sig_date = h.get("date", today_str)
        sig_ny_date = h.get("ny_date") or sig_date
        h["ny_date"] = sig_ny_date

        base = round_px(float(h.get("ref_price") or h.get("signal_price") or h.get("entry") or 1.0))
        if base <= 0:
            base = 1.0
        params = _get_book_tier_params(trk_h, base, book_mode=book_mode, vcp_stop_pct=h.get("vcp_stop_pct"))
        is_intraday = params["is_intraday"]

        sig_sched = get_ny_market_schedule(sig_ny_date)
        # صفقات البري-ماركت والسوق الرسمي تُغلق عند جرس نهاية السوق الرسمي (4:00 PM ET / 1:00 PM ET)؛ وصفقات الأفتر عند نهاية الأفتر لنفس اليوم فقط
        trade_cutoff_mins = sig_sched["after_close_mins"] if h["session"] == "after" else sig_sched["reg_close_mins"]
        session_ended = (sig_ny_date < ny_today) or (sig_ny_date == ny_today and ny_mins >= trade_cutoff_mins)

        try:
            days_elapsed = (datetime.strptime(ny_today, "%Y-%m-%d") - datetime.strptime(sig_ny_date, "%Y-%m-%d")).days
        except Exception:
            days_elapsed = 0
        pivot_expired = (not is_intraday) and (days_elapsed >= PIVOT_MAX_HOLD_DAYS)

        if h.get("closed"):
            if h.get("status") == "نشط":
                h["status"] = "إغلاق بنهاية الجلسة" if is_intraday else "إغلاق بانتهاء المدة"
            continue

        # تكلفة التأخير: السعر بعد دقيقة تقريباً من التنبيه مقابل سعر الدخول المسجل (مرة واحدة لكل صفقة)
        sig_age = now_utc_ts - int(h.get("scanned_ts") or 0)
        q_px = parse_num((live_quotes.get(h.get("symbol")) or {}).get("price"))
        if "delay_cost_pct" not in h and 45 <= sig_age <= 240 and q_px:
            h["delay_cost_pct"] = round((q_px / base - 1.0) * 100.0, 2)
            h["delay_sec"] = sig_age

        levels = {
            "base": base,
            "be_trigger": round_px(base * (1.0 + params["be_pct"] / 100.0)),
            "hw_trigger": round_px(base * (1.0 + params["hw_trig_pct"] / 100.0)),
            "hw_floor": round_px(base * (1.0 + params["hw_lock_pct"] / 100.0)),
            "t1": round_px(base * params["t1_m"]),
            "t1_floor": round_px(base * (1.0 + params["t1_floor_pct"] / 100.0)),
            "t2": round_px(base * params["t2_m"]),
            "t2_floor": round_px(base * (1.0 + params["t2_floor_pct"] / 100.0)),
            "t3": round_px(base * params["t3_m"]),
            "orig_stop": round_px(base * params["stop_mult"]),
        }
        lbl_hw = f"حجز ربح (+{params['hw_lock_pct']:.1f}%)"

        # استرجاع حالة الشموع المكتملة فقط (done_*) لمنع تلوث أو ازدواجية الشموع الجارية
        done_peak_init = round_px(max(base, float(h.get("done_peak_price") or base)))
        raw_dt_init = float(h.get("done_trough_price") or h.get("trough_price") or 0.0)
        done_trough_init = round_px(min(base, raw_dt_init)) if raw_dt_init > 0 else base
        st_done = {
            "peak_price": done_peak_init,
            "trough_price": done_trough_init,
            "hit_t3": bool(h.get("done_hit_t3")),
            "hit_t2": bool(h.get("done_hit_t2")),
            "hit_t1": bool(h.get("done_hit_t1")),
            "hw_armed": bool(h.get("done_hw_armed")),
            "be_armed": bool(h.get("done_be_armed")),
            "closed_reason": None,
            "exit_px": None,
        }

        start_ny = _parse_history_start_ny(h)
        scanned_ts = int(h.get("scanned_ts") or (int(start_ny.timestamp()) if start_ny else 0))
        sig_5m_bucket_end_ts = ((scanned_ts // 300) + 1) * 300 if scanned_ts > 0 else 0
        last_done_bar_ts = int(h.get("last_done_bar_ts") or 0)
        done_recent_set = {int(ts_x) for ts_x in (h.get("done_recent_ts") or []) if ts_x}
        if last_done_bar_ts > 0:
            done_recent_set.add(last_done_bar_ts)
        done_sig_1m_set = {int(ts_x) for ts_x in (h.get("done_sig_1m_ts") or []) if ts_x}

        # حظر تام لتطبيق سعر حي من يوم لاحق أو بعد انتهاء جلسة الصفقة (Codex #2 & Claude #4)
        if is_intraday:
            allow_live_tick = (session_code != "closed") and (sig_ny_date == ny_today) and (ny_mins < trade_cutoff_mins)
        else:
            today_sched = get_ny_market_schedule(dt_ny)
            allow_live_tick = (session_code == "regular") and (not pivot_expired) and (570 <= ny_mins < today_sched["reg_close_mins"])

        try:
            live_tick = None
            if allow_live_tick and h["symbol"] in live_quotes:
                q_live = live_quotes[h["symbol"]]
                if q_live.get("price") and q_live.get("rt_verified", True):
                    live_tick = round_px(q_live["price"])

            curr = round_px(h.get("current_price") or base)
            closed_now = False

            # أ) فحص شموع الدقيقة (1m) المكتملة التي وقعت بعد لحظة الدخول مباشرة داخل نفس شمعة الـ 5 دقائق الأولى (Claude #5)
            bars_1m_sym = _INTRADAY_1M_CACHE.get(h["symbol"].upper()) or []
            sig_bucket_1m = []
            for b1 in bars_1m_sym:
                b1_dt = b1["dt_ny"]
                b1_day = b1_dt.strftime("%Y-%m-%d")
                b1_mins = b1_dt.hour * 60 + b1_dt.minute
                if is_intraday and (b1_day != sig_ny_date or b1_mins >= trade_cutoff_mins):
                    continue
                if (not is_intraday) and (b1_day < sig_ny_date or not (570 <= b1_mins < get_ny_market_schedule(b1_dt)["reg_close_mins"])):
                    continue
                b1_ts = int(b1_dt.timestamp())
                if scanned_ts > 0 and scanned_ts <= b1_ts < sig_5m_bucket_end_ts and (b1_ts + 60) <= now_utc_ts and b1_ts not in done_sig_1m_set:
                    sig_bucket_1m.append((b1_ts, b1))

            sig_bucket_1m.sort(key=lambda x: x[0])
            for b1_ts, b1 in sig_bucket_1m:
                bo1 = round_px(b1.get("open") or b1["close"])
                bh1 = round_px(b1["high"])
                bl1 = round_px(b1["low"])
                bc1 = round_px(b1["close"])
                curr = bc1
                closed_now = _step_price_bar(bo1, bh1, bl1, bc1, levels, st_done, allow_tier_arming=True)
                done_sig_1m_set.add(b1_ts)
                if closed_now:
                    curr = round_px(st_done["exit_px"])
                    break

            # ب) فحص شموع الـ 5 دقائق ضمن نافذة الجلسة المسموحة للصفقة فقط
            to_day_q = sig_ny_date if is_intraday else ny_today
            yf_per = "2d" if (sig_ny_date == ny_today) else "5d"
            merged_5m = fetch_merged_intraday_5m(h["symbol"], sig_ny_date, to_day_q, yf_period=yf_per) if not closed_now else []

            late_window_floor = (last_done_bar_ts - 2700) if last_done_bar_ts > 0 else 0
            completed_new_bars = []
            forming_bars = []
            for r in merged_5m:
                r_dt = r["dt_ny"]
                r_day = r_dt.strftime("%Y-%m-%d")
                r_mins = r_dt.hour * 60 + r_dt.minute
                if is_intraday:
                    if r_day != sig_ny_date or r_mins >= trade_cutoff_mins:
                        continue
                else:
                    r_reg_close = get_ny_market_schedule(r_dt)["reg_close_mins"]
                    if r_day < sig_ny_date or not (570 <= r_mins < r_reg_close):
                        continue
                bar_ts = int(r_dt.timestamp())
                if scanned_ts > 0 and bar_ts < scanned_ts:
                    continue
                if (bar_ts + 300) <= now_utc_ts:
                    if bar_ts < late_window_floor or bar_ts in done_recent_set:
                        continue
                    completed_new_bars.append((bar_ts, r))
                elif allow_live_tick:
                    forming_bars.append((bar_ts, r))

            completed_new_bars.sort(key=lambda x: x[0])
            for bar_ts, b in completed_new_bars:
                bo = round_px(b.get("open") or b["close"])
                bh = round_px(b["high"])
                bl = round_px(b["low"])
                bc = round_px(b["close"])
                curr = bc
                closed_now = _step_price_bar(bo, bh, bl, bc, levels, st_done, allow_tier_arming=True)
                done_recent_set.add(bar_ts)
                last_done_bar_ts = max(last_done_bar_ts, bar_ts)
                if closed_now:
                    curr = round_px(st_done["exit_px"])
                    break

            # تثبيت حالة الشموع المكتملة وحدها على القرص لمنع احتساب الشمعة الجارية مرتين (Codex #3)
            h["done_peak_price"] = st_done["peak_price"]
            h["done_trough_price"] = st_done["trough_price"]
            h["done_be_armed"] = bool(st_done["be_armed"])
            h["done_hw_armed"] = bool(st_done["hw_armed"])
            h["done_hit_t1"] = bool(st_done["hit_t1"])
            h["done_hit_t2"] = bool(st_done["hit_t2"])
            h["done_hit_t3"] = bool(st_done["hit_t3"])
            h["last_done_bar_ts"] = last_done_bar_ts
            h["done_recent_ts"] = sorted(ts_x for ts_x in done_recent_set if ts_x >= (last_done_bar_ts - 2700))[-16:]
            h["done_sig_1m_ts"] = sorted(done_sig_1m_set)[-10:]

            # ج) تقييم الشمعة الجارية والسعر اللحظي على نسخة مؤقتة (st_live) بدون تلويث done_*
            st_live = dict(st_done)
            if not closed_now and allow_live_tick:
                for _, fb in forming_bars:
                    fbo = round_px(fb.get("open") or fb["close"])
                    fbh = round_px(fb["high"])
                    fbl = round_px(fb["low"])
                    fbc = round_px(fb["close"])
                    curr = fbc
                    closed_now = _step_price_bar(fbo, fbh, fbl, fbc, levels, st_live, allow_tier_arming=False)
                    if closed_now:
                        curr = round_px(st_live["exit_px"])
                        break

                if (not closed_now) and live_tick and live_tick > 0:
                    curr = live_tick
                    closed_now = _step_price_bar(live_tick, live_tick, live_tick, live_tick, levels, st_live, allow_tier_arming=False)
                    if closed_now:
                        curr = round_px(st_live["exit_px"])

            h["filled_at_entry"] = True
            h["entry"] = base
            h["ref_price"] = base
            h["peak_price"] = round_px(max(st_done["peak_price"], st_live["peak_price"]))
            h["trough_price"] = round_px(min(st_done["trough_price"], st_live["trough_price"]))
            h["be_armed"] = bool(st_done["be_armed"])
            h["hw_armed"] = bool(st_done["hw_armed"])
            h["hit_t1"] = bool(st_done["hit_t1"])
            h["hit_t2"] = bool(st_done["hit_t2"])
            h["hit_t3"] = bool(st_done["hit_t3"] or st_live["closed_reason"] == "hit_t3")
            h["target10"] = levels["t1"]
            h["target20"] = levels["t2"]
            h["target30"] = levels["t3"]

            active_stop_now, _ = _active_stop_for_state(levels, st_done)
            h["stop"] = levels["t3"] if h["hit_t3"] else active_stop_now

            h["current_price"] = round_px(curr)
            h["change_pct"] = round(((h["current_price"] - base) / base) * 100.0, 2)
            computed_max_pct = round(((h["peak_price"] - base) / base) * 100.0, 1)
            h["max_pct"] = max(0.0, float(h.get("max_pct") or 0.0), computed_max_pct)
            computed_min_pct = round(((h["trough_price"] - base) / base) * 100.0, 1)
            h["min_pct"] = min(0.0, float(h.get("min_pct") or 0.0), computed_min_pct)

            should_expire = (session_ended if is_intraday else pivot_expired)
            elapsed_mins = ((dt_ny - start_ny).total_seconds() / 60.0) if (start_ny is not None and sig_ny_date == ny_today) else 0.0
            creason = st_done["closed_reason"] or st_live["closed_reason"]

            if creason == "hit_t3":
                exit_p = round_px(st_done["exit_px"] or st_live["exit_px"] or levels["t3"])
                h["current_price"] = exit_p
                h["change_pct"] = round(((exit_p - base) / base) * 100.0, 2)
                h["status"] = params["lbl_t3"]
                h["closed"] = True
            elif creason in ("orig_stop", "t2_floor", "t1_floor", "hw_floor", "be_floor"):
                exit_p = round_px(st_done["exit_px"] if st_done["exit_px"] is not None else st_live["exit_px"])
                h["current_price"] = exit_p
                real_pct = round(((exit_p - base) / base) * 100.0, 2)
                h["change_pct"] = real_pct
                if creason == "orig_stop":
                    h["status"] = "ضرب الوقف (فجوة)" if exit_p < levels["orig_stop"] * 0.995 else "ضرب الوقف"
                elif real_pct < 0:
                    # إذا فتحت الشمعة بفجوة هابطة تحت سعر الدخول رغم تسليح الوقف المتحرك، نسجل الخسارة الحقيقية بلا تجميل!
                    h["status"] = f"ضرب الوقف المتحرك بفجوة ({real_pct:+.1f}%)"
                elif creason == "t2_floor":
                    h["status"] = params["lbl_t2"]
                elif creason == "t1_floor":
                    h["status"] = params["lbl_t1"]
                elif creason == "hw_floor":
                    h["status"] = f"حجز ربح (+{real_pct:.1f}%)"
                else:
                    h["status"] = "تعادل (تأمين الدخول)"
                h["closed"] = True
            elif (
                book_mode == "ai"
                and allow_live_tick
                and session_code == "regular"
                and not st_done["be_armed"]
                and elapsed_mins >= AI_STALE_EVICT_MINS
                and h["max_pct"] < AI_STALE_MAX_PEAK_PCT
                and h["change_pct"] <= AI_STALE_EXIT_CHG_PCT
            ):
                h["status"] = f"إخلاء مقعد بارد ({h['change_pct']:+.1f}%)"
                h["closed"] = True
            elif should_expire:
                # إغلاق بالسعر الفعلي الحقيقي لنهاية الجلسة بدون فرض أي ربح أدنى +6.5% (Claude #6)
                real_end_pct = h["change_pct"]
                if st_done["hit_t2"] and real_end_pct > 0:
                    h["status"] = params["lbl_t2"]
                elif st_done["hit_t1"] and real_end_pct > 0:
                    h["status"] = params["lbl_t1"]
                elif st_done["hw_armed"] and real_end_pct > 0:
                    h["status"] = f"حجز ربح بنهاية الجلسة (+{real_end_pct:.1f}%)"
                else:
                    end_lbl = "إغلاق بنهاية الجلسة" if is_intraday else "إغلاق بانتهاء المدة"
                    h["status"] = f"{end_lbl} ({real_end_pct:+.1f}%)"
                h["closed"] = True
            else:
                if st_done["hit_t2"]:
                    h["status"] = f"نشط ({params['lbl_t2']})"
                elif st_done["hit_t1"]:
                    h["status"] = f"نشط ({params['lbl_t1']})"
                elif st_done["hw_armed"]:
                    h["status"] = f"نشط (ربح محجوز +{params['hw_lock_pct']:.1f}%)"
                elif st_done["be_armed"]:
                    h["status"] = "نشط (مؤمّن)"
                else:
                    h["status"] = "نشط"
        except Exception as e:
            print(f"[TRADE BOOK] Update error ({h.get('symbol')}): {e}")
            if should_expire:
                h["status"] = "إغلاق بنهاية الجلسة" if is_intraday else "إغلاق بانتهاء المدة"
                h["closed"] = True
            continue
    return history


def sync_cards_with_open_history(cards, history_list):
    """مزامنة مستويات الكروت النشطة في الرادار مع سجل الصفقات المفتوحة في مستوانا لمنع أي اختلاف في الدخول أو الوقف المتحرك"""
    if not cards or not history_list:
        return cards
    open_map = {}
    for h in history_list:
        sym_h = h.get("symbol")
        if sym_h and not h.get("closed") and sym_h not in open_map:
            open_map[sym_h] = h
    for s in cards:
        h = open_map.get(s.get("symbol"))
        if not h:
            continue
        s["entry"] = h.get("entry", s.get("entry"))
        s["stop"] = h.get("stop", s.get("stop"))
        s["target10"] = h.get("target10", s.get("target10"))
        s["target20"] = h.get("target20", s.get("target20"))
        s["target30"] = h.get("target30", s.get("target30"))
        s["be_armed"] = bool(h.get("be_armed"))
        s["hw_armed"] = bool(h.get("hw_armed"))
        if h.get("current_price"):
            s["price"] = round_px(h["current_price"])
    return cards


def is_stagnant_open_trade(h, dt_ny=None):
    """فحص ما إذا كانت الصفقة المفتوحة باردة راكدة بعد انقضاء فترة الحضانة (20د+) ودون تحقيق انطلاقة أو تأمين دخول"""
    if not h or h.get("closed"):
        return False, 0.0
    now_ny = dt_ny or datetime.now(NY_TZ)
    start_ny = _parse_history_start_ny(h)
    if start_ny is None:
        return False, 0.0
    elapsed_m = (now_ny - start_ny).total_seconds() / 60.0
    if elapsed_m < SEAT_INCUBATION_MINS:
        return False, round(elapsed_m, 1)
    if h.get("be_armed") or h.get("hw_armed") or h.get("hit_t1") or h.get("hit_t2") or h.get("hit_t3"):
        return False, round(elapsed_m, 1)
    if float(h.get("max_pct") or 0.0) >= ROTATION_STAGNANT_MAX_PEAK:
        return False, round(elapsed_m, 1)
    chg = float(h.get("change_pct") or 0.0)
    if not (ROTATION_STAGNANT_MIN_PCT <= chg <= ROTATION_STAGNANT_MAX_PCT):
        return False, round(elapsed_m, 1)
    return True, round(elapsed_m, 1)


def is_valid_aplus_rotation_challenger(cand, stag_eff_score):
    """التحقق من أن السهم البديل صفقة A+ صريحة (>=86) تتفوق بـ +12 نقطة وفي بداية حركتها قرب الـ VWAP (<=5.5%) وبسعر لحظي مؤكد"""
    if not cand:
        return False, 0.0, 0.0
    c_score = float(cand.get("score") or 0.0)
    if c_score < ROTATION_CHALLENGER_MIN_SCORE:
        return False, 0.0, 0.0
    if not bool(cand.get("rt_price_verified", True)):
        return False, 0.0, 0.0
    prc = float(cand.get("price") or 0.0)
    vw = float(cand.get("vwap") or 0.0)
    if prc <= 0 or vw <= 0:
        return False, 0.0, 0.0
    dist_vw = ((prc - vw) / vw) * 100.0
    if dist_vw < -0.5 or dist_vw > ROTATION_MAX_VWAP_DIST_PCT:
        return False, 0.0, round(dist_vw, 2)
    diff = round(c_score - float(stag_eff_score or 0.0), 1)
    if diff < ROTATION_MIN_SCORE_JUMP:
        return False, diff, round(dist_vw, 2)
    return True, diff, round(dist_vw, 2)


def _reconstruct_card_from_history(h):
    """بناء كرت عرض متكامل لصفقة مفتوحة في مستوانا إذا غابت مؤقتاً عن المسح اللحظي لضمان عدم اختفائها من الشاشة"""
    sym = h["symbol"]
    trk = h.get("vcp_base_track") or h.get("track") or "momentum"
    px = round_px(h.get("current_price") or h.get("entry") or h.get("signal_price") or 1.0)
    return {
        "symbol": sym,
        "exchange": normalize_exchange(h.get("exchange"), symbol=sym),
        "name": sym,
        "price": px,
        "track": trk,
        "grade": h.get("grade") or "A",
        "score": float(h.get("score") or 78.0),
        "status": f"🔒 صفقة مفتوحة في مستوانا ({h.get('status', 'نشط')} • {float(h.get('change_pct') or 0.0):+.1f}%)",
        "session": h.get("session") or "regular",
        "entry": h.get("entry") or px,
        "stop": h.get("stop") or round_px(px * 0.94),
        "target10": h.get("target10"),
        "target20": h.get("target20"),
        "target30": h.get("target30"),
        "be_armed": bool(h.get("be_armed")),
        "hw_armed": bool(h.get("hw_armed")),
        "locked_open_seat": True,
        "vwap": px,
        "rsi": "—",
        "rvol": "—",
        "float": format_shares(FLOAT_CACHE.get(sym)) if FLOAT_CACHE.get(sym) else "—",
        "volume": "—",
        "room_pct": "—",
        "short_avail": "—",
        "borrow_fee": "—",
        "sector": "صفقة نشطة",
        "scanned_at": h.get("scanned_at") or "",
        "news": []
    }


def pin_user_open_seats_and_fill(candidates, prev_stocks, history, session, ny_today_str):
    """
    الخيار الأول لمقاعد المستخدم:
    تثبيت 100% لجميع الصفقات المفتوحة حالياً في مستوانا على شاشة الرادار (ممنوع الإزاحة أو الاختفاء التلقائي)،
    وملء المقاعد الشاغرة فقط بأعلى الفرص الجديدة المتاحة.
    """
    scode = session.get("code", "regular")
    max_tot = int(session.get("max_total") or MAX_RADAR_TOTAL)
    max_mom = int(session.get("max_momentum", MAX_RADAR_MOMENTUM))
    max_piv = int(session.get("max_pivot", MAX_RADAR_PIVOT))
    max_spk = int(session.get("max_spark", MAX_RADAR_SPARK))

    if scode == "closed":
        return list(candidates or [])[:max_tot]

    closed_today = {
        h["symbol"] for h in (history or [])
        if h.get("closed") and h.get("ny_date") == ny_today_str
    }
    open_session_trades = []
    seen_open = set()
    for h in (history or []):
        sym_h = h.get("symbol")
        if not sym_h or h.get("closed") or sym_h in seen_open:
            continue
        trk_h = h.get("track") or "momentum"
        if _is_classic_pivot(h):
            if scode != "regular" or max_piv <= 0:
                continue
        else:
            if h.get("ny_date") != ny_today_str or h.get("session") != scode:
                continue
        seen_open.add(sym_h)
        open_session_trades.append(h)

    cand_map = {s["symbol"]: dict(s) for s in (candidates or []) if s.get("symbol")}
    pool_map = {s["symbol"]: dict(s) for s in (_LAST_USER_QUALIFIED_POOL or []) if s.get("symbol")}
    prev_map = {s["symbol"]: dict(s) for s in (prev_stocks or []) if s.get("symbol")}

    pinned = []
    trk_counts = {"momentum": 0, "pivot": 0, "spark": 0}
    for h in open_session_trades[:max(max_tot, MAX_RADAR_TOTAL)]:  # تخفيض المقاعد في السوق الضعيف لا يخفي صفقة مفتوحة
        sym_h = h["symbol"]
        card = cand_map.get(sym_h) or pool_map.get(sym_h) or prev_map.get(sym_h) or _reconstruct_card_from_history(h)
        card = dict(card)
        card["locked_open_seat"] = True
        card["exchange"] = normalize_exchange(card.get("exchange") or h.get("exchange"), symbol=sym_h)
        pinned.append(card)
        t_c = card.get("track") or "momentum"
        trk_counts[t_c] = trk_counts.get(t_c, 0) + 1

    remaining_slots = min(max(0, max_tot - len(pinned)), user_trades_left_today(history, ny_today_str))
    if remaining_slots <= 0:
        return sync_cards_with_open_history(pinned, history)

    pinned_syms = {x["symbol"] for x in pinned}
    trk_caps = {"momentum": max_mom, "pivot": max_piv, "spark": max_spk}
    ranked_new = sorted(
        [s for s in (candidates or []) if s.get("symbol") and s["symbol"] not in pinned_syms and s["symbol"] not in closed_today],
        key=lambda x: float(x.get("score") or 0.0),
        reverse=True
    )
    fillers = []
    for s in ranked_new:
        if len(fillers) >= remaining_slots:
            break
        t_s = s.get("track") or "momentum"
        if trk_counts.get(t_s, 0) >= trk_caps.get(t_s, max_tot):
            continue
        s_copy = dict(s)
        s_copy["locked_open_seat"] = False
        fillers.append(s_copy)
        trk_counts[t_s] = trk_counts.get(t_s, 0) + 1

    combined = pinned + fillers
    return sync_cards_with_open_history(combined, history)


def build_user_upgrade_bench_alerts(bench_pool, history, session, ny_today_str, ny_now=None):
    """
    بناء تنبيه فرصة الترقية (Upgrade Bench Alert) للمستخدم عند امتلاء مقاعده:
    لا يظهر إلا إذا مر على سهم مفتوح 20+ دقيقة وهو بارد راكد (-3.5%..+1.8%)، وظهر على دكة الاحتياط صاروخ A+ (>=86)
    يتفوق عليه بـ +12 نقطة على الأقل وفي بداية انطلاقته قرب الـ VWAP (<= +5.5%) — ويبقى القرار بيد المستخدم.
    """
    scode = session.get("code", "regular")
    if scode == "closed":
        return []
    dt_ny = ny_now or datetime.now(NY_TZ)
    ny_mins = dt_ny.hour * 60 + dt_ny.minute
    if is_dead_zone_for_new_intraday(scode, ny_mins, ny_dt=dt_ny) or user_trades_left_today(history, ny_today_str) <= 0:
        return []

    max_tot = int(session.get("max_total") or MAX_RADAR_TOTAL)
    open_sess = [
        h for h in (history or [])
        if not h.get("closed")
        and (
            (h.get("ny_date") == ny_today_str and h.get("session") == scode)
            or (_is_classic_pivot(h) and scode == "regular")
        )
    ]
    if len(open_sess) < max_tot:
        return []

    live_score_map = {s["symbol"]: float(s.get("score") or 0.0) for s in (bench_pool or []) if s.get("symbol")}
    stagnant_seats = []
    for h in open_sess:
        is_stag, mins_el = is_stagnant_open_trade(h, dt_ny=dt_ny)
        if not is_stag:
            continue
        sym_s = h["symbol"]
        eff_sc = live_score_map.get(sym_s)
        if eff_sc is None:
            eff_sc = min(float(h.get("score") or 75.0) - 6.0, 76.0)
        stagnant_seats.append((eff_sc, float(h.get("change_pct") or 0.0), mins_el, h))

    if not stagnant_seats:
        return []

    stagnant_seats.sort(key=lambda x: (x[0], x[1]))
    used_or_closed_today = {
        h["symbol"] for h in (history or [])
        if (not h.get("closed")) or (h.get("ny_date") == ny_today_str)
    }

    alerts = []
    used_bench = set()
    for eff_sc, chg_s, mins_el, h_stag in stagnant_seats:
        if len(alerts) >= 2:
            break
        for cand in (bench_pool or []):
            c_sym = cand.get("symbol")
            if not c_sym or c_sym in used_or_closed_today or c_sym in used_bench:
                continue
            ok_rot, diff_pts, dist_vw = is_valid_aplus_rotation_challenger(cand, eff_sc)
            if not ok_rot:
                continue
            used_bench.add(c_sym)
            alerts.append({
                "stagnant_symbol": h_stag["symbol"],
                "stagnant_exchange": normalize_exchange(h_stag.get("exchange"), symbol=h_stag["symbol"]),
                "stagnant_elapsed_mins": int(round(mins_el)),
                "stagnant_change_pct": round(chg_s, 1),
                "stagnant_max_pct": round(float(h_stag.get("max_pct") or 0.0), 1),
                "stagnant_score": round(eff_sc, 1),
                "challenger_symbol": c_sym,
                "challenger_exchange": normalize_exchange(cand.get("exchange"), symbol=c_sym),
                "challenger_track": cand.get("track") or "momentum",
                "challenger_price": cand.get("price"),
                "challenger_entry": cand.get("entry") or cand.get("price"),
                "challenger_stop": cand.get("stop"),
                "challenger_target10": cand.get("target10"),
                "challenger_score": round(float(cand.get("score") or 0.0), 1),
                "score_diff": diff_pts,
                "challenger_vwap_dist_pct": dist_vw,
                "challenger_status": cand.get("status") or "",
                "reason_ar": (
                    f"سهمك {h_stag['symbol']} راكد منذ {int(round(mins_el))}د ({chg_s:+.1f}%) بينما ظهر {c_sym} بدرجة A+ "
                    f"({cand.get('score')}) بفارق +{diff_pts:.1f} نقطة وقرب الـ VWAP (+{dist_vw:.1f}%) — القرار بيدك."
                ),
            })
            break
    return alerts


def register_new_signals(history, qualified_stocks, today_str, session_code="regular"):
    return register_book_signals(history, qualified_stocks, today_str, session_code, book_mode="user")


def update_history(history, qualified_stocks, today_str, session_code="regular"):
    return update_trade_book(history, qualified_stocks, today_str, session_code, book_mode="user")


def register_ai_signals(ai_history, ai_stocks, today_str, session_code="regular"):
    return register_book_signals(ai_history, ai_stocks, today_str, session_code, book_mode="ai")


def update_ai_history(ai_history, ai_stocks, today_str, session_code="regular"):
    return update_trade_book(ai_history, ai_stocks, today_str, session_code, book_mode="ai")


# ==================== MAIN CANDIDATE EVALUATION ====================

def fetch_candidates(session, incumbent_syms=None, history=None):
    _LAST_UNIVERSE_CTX.clear()
    HARD_DISQUALIFIED_SYMS.clear()
    IPO_TODAY_SYMS.clear()
    POLYGON_CONFIRMED_IPO_SYMS.clear()
    TODAY_IPO_META.clear()
    TODAY_IPO_WATCH_LIST.clear()
    inc_set = set(incumbent_syms or ())
    open_trade_syms = {h.get("symbol") for h in (history or []) if not h.get("closed")}
    build_ticker_memory(history or [])
    refresh_iwm_regime(session["code"])
    print(f"[SESSION] Active market session: {session['label']}")
    res = get_candidate_list(session)
    if not res:
        return []
    _update_small_cap_regime(res, session)

    valid_items = {}
    for item in res:
        if not isinstance(item, dict):
            continue
        sym = item.get("symbol")
        if sym:
            sec_cur = str(item.get("sector") or "").strip()
            ind_cur = str(item.get("industry") or "").strip()
            if sec_cur or (ind_cur and ind_cur != "غير محدد"):
                cache_sector_info(sym, sector=sec_cur, industry=ind_cur)
            else:
                cached_sec = get_cached_sector_info(sym)
                if cached_sec:
                    item["sector"] = cached_sec.get("sector") or sec_cur
                    item["industry"] = cached_sec.get("industry") or ind_cur or "غير محدد"
        desc = f"{item.get('sector','')} {item.get('industry','')} {item.get('companyName','')}".lower()
        if any(k in desc for k in EXCLUDED_KEYWORDS):
            continue
        if sym:
            valid_items[sym] = item

    symbols = list(valid_items.keys())
    if not symbols:
        return []

    load_ibkr_short_data()
    ext_snap = fetch_extended_hours_snapshot(valid_items, session["code"])
    mcap_hints_all = {s_k: it.get("marketCap") for s_k, it in valid_items.items() if it.get("marketCap")}
    price_hints_all = {
        s_k: (ext_snap[s_k]["price"] if s_k in ext_snap else it.get("live_price"))
        for s_k, it in valid_items.items()
    }
    prefetch_batch_floats(symbols, mcap_hints=mcap_hints_all, price_hints=price_hints_all)
    if session["code"] != "closed":
        fetch_tv_live_crowd_metrics(symbols[:110])

    batch_df = fetch_cached_daily_batch(symbols, ttl_sec=2700)
    single_mode = False

    _LAST_UNIVERSE_CTX.clear()
    _LAST_UNIVERSE_CTX.update({
        "valid_items": valid_items,
        "ext_snap": ext_snap,
        "batch_df": batch_df,
        "single_mode": single_mode
    })

    stocks = []
    scan_time = now_ksa().strftime("%I:%M %p")
    ny_now_scan = datetime.now(NY_TZ)
    ny_mins_scan = ny_now_scan.hour * 60 + ny_now_scan.minute
    reg_close_scan = get_ny_market_schedule(ny_now_scan)["reg_close_mins"]
    is_power_hour = (session["code"] == "regular" and ny_mins_scan >= (reg_close_scan - 60))
    scode = session["code"]

    for sym, item in valid_items.items():
        try:
            df = extract_symbol_df(batch_df, sym, single_mode=single_mode, min_bars=1)
            bars_count = len(df) if (df is not None and not df.empty) else 0
            is_recent_ipo = bars_count < 15

            close = _safe_series(df, "Close") if (bars_count > 0 and "Close" in df) else pd.Series(dtype=float)
            high_s = _safe_series(df, "High") if (bars_count > 0 and "High" in df) else pd.Series(dtype=float)
            low_s = _safe_series(df, "Low") if (bars_count > 0 and "Low" in df) else pd.Series(dtype=float)
            vol_s = _safe_series(df, "Volume") if (bars_count > 0 and "Volume" in df) else pd.Series(dtype=float)

            has_established_history = (bars_count >= 3) or (item.get("rsi_fv") is not None)
            is_ipo_today = (not has_established_history) and bool(
                sym in POLYGON_CONFIRMED_IPO_SYMS
                or item.get("fv_ipo_hint")
                or item.get("is_watched_debut")
                or (1 <= bars_count <= 2)
            )
            if is_ipo_today:
                IPO_TODAY_SYMS.add(sym)
            else:
                IPO_TODAY_SYMS.discard(sym)

            if scode in ("pre", "after") and sym not in ext_snap:
                if is_ipo_today or sym in TODAY_IPO_META:
                    meta_w = TODAY_IPO_META.get(sym) or {}
                    TODAY_IPO_WATCH_LIST.append({
                        "symbol": sym,
                        "company": meta_w.get("company") or item.get("companyName") or sym,
                        "issue_price": meta_w.get("issue_price") or item.get("issue_price"),
                        "float": format_shares(meta_w.get("float_num") or item.get("float_num")),
                        "status": "⏳ بانتظار فك مزاد الطرح / أول صفقة حية"
                    })
                continue

            hist_last = float(close.iloc[-1]) if not close.empty else float(item.get("live_price") or 0)
            _, prev_close, _, _, _, _ = extract_daily_context(
                df, 0.0, fallback_prev_close=(parse_num(item.get("prev_close")) or hist_last), ny_today_date=ny_now_scan.date()
            )

            if sym in ext_snap:
                price = round_px(ext_snap[sym]["price"])
                day_change_pct = float(ext_snap[sym]["pct"])
                curr_vol = float(ext_snap[sym]["vol"] or 0.0)
                rt_price_verified = bool(ext_snap[sym].get("rt_verified", True))
                price_source = str(ext_snap[sym].get("source") or "snap")
                if scode == "regular":
                    curr_vol = max(curr_vol, float(item.get("live_vol") or 0.0))
            else:
                live_prc = item.get("live_price")
                price = round_px(float(live_prc if live_prc else hist_last))
                live_pct = item.get("live_pct")
                day_change_pct = float(live_pct) if (live_pct is not None and live_pct != 0) else (((price - prev_close) / prev_close * 100) if prev_close > 0 else 0.0)
                live_vol = item.get("live_vol")
                hist_vol = float(vol_s.iloc[-1]) if not vol_s.empty else 0.0
                curr_vol = float(live_vol if (live_vol and live_vol > hist_vol) else hist_vol)
                rt_price_verified = bool(item.get("rt_confirmed")) or (scode == "closed")
                price_source = "item_rt" if item.get("rt_confirmed") else "fallback_unconfirmed"

            min_ipo_vol = 20_000 if scode in ("pre", "after") else 35_000
            if is_ipo_today and (price <= 0 or curr_vol < min_ipo_vol):
                meta_w = TODAY_IPO_META.get(sym) or {}
                TODAY_IPO_WATCH_LIST.append({
                    "symbol": sym,
                    "company": meta_w.get("company") or item.get("companyName") or sym,
                    "issue_price": meta_w.get("issue_price") or item.get("issue_price") or (price if price > 0 else None),
                    "float": format_shares(meta_w.get("float_num") or item.get("float_num")),
                    "status": f"⏳ في المزاد (تداول حتى الآن: {format_shares(curr_vol)}) — يترقى تلقائياً فور انطلاق السيولة"
                })
                continue

            is_uv_sig = bool(item.get("unusual_vol_signal") or item.get("tv_15m_burst"))
            max_price_gate = MAX_PRICE_SPARK_IPO if is_ipo_today else max(MAX_PRICE_MOMENTUM, MAX_PRICE_SPARK)
            if price < MIN_PRICE_SPARK or price > max_price_gate:
                continue
            price = round_px(price)

            avg_vol10 = float(vol_s.tail(10).mean()) if len(vol_s) >= 3 else 0.0
            rvol = calc_pace_adjusted_rvol(curr_vol, avg_vol10, item.get("rvol_fv"), scode)

            has_today_bar, prev_close, close_live, today_open, daily_high_now, runup_3d = extract_daily_context(
                df, price, fallback_prev_close=prev_close, ny_today_date=ny_now_scan.date()
            )
            above_open = (today_open <= 0) or (price >= today_open * 0.995)

            if not close_live.empty and len(close_live) >= 2:
                rsi = calc_rsi(close_live) or item.get("rsi_fv")
                macd_bull = calc_macd_bullish(close_live)
                ma20 = round_px(float(close_live.rolling(20).mean().iloc[-1])) if len(close_live) >= 20 else round_px(float(close_live.mean()))
            else:
                rsi = item.get("rsi_fv")
                macd_bull = False
                ma20 = round_px(float(item.get("sma20_hint") or price))

            vwap = item.get("vwap_hint") or calc_vwap(df) or price
            vwap = round_px(vwap)

            mcap_item = get_live_market_cap(sym, price, fallback_mcap=item.get("marketCap"))
            if mcap_item is not None and mcap_item > MAX_MARKET_CAP_SMALL and not is_ipo_today:
                continue

            hint_flt = item.get("float_num") or FLOAT_CACHE.get(sym)
            if (hint_flt is None or hint_flt <= 0) and mcap_item and 0 < mcap_item <= 80_000_000 and price > 0:
                hint_flt = mcap_item / price
                cache_real_float(sym, hint_flt, is_confirmed_free_float=False)

            vel_meta = record_and_calc_tape_velocity(
                sym, price, curr_vol, float_num=hint_flt,
                sess_code=scode, ny_today_str=ny_now_scan.strftime("%Y-%m-%d")
            )
            vel_1m_pct = float(vel_meta.get("vel_1m_pct") or 0.0)
            vel_3m_pct = float(vel_meta.get("vel_3m_pct") or 0.0)
            vel_ign_now = bool(vel_meta.get("is_velocity_ignition"))

            has_candle_confirm, candle_signals = analyze_candle_behavior(
                df, live_price=price, live_vol=curr_vol, float_num=hint_flt, has_today_bar=has_today_bar
            )
            daily_peak_spike = (((daily_high_now - prev_close) / prev_close) * 100.0) if prev_close > 0 else day_change_pct
            daily_drawdown = (((daily_high_now - price) / daily_high_now) * 100.0) if daily_high_now > 0 else 0.0

            est_rot = (curr_vol / hint_flt) if (hint_flt and hint_flt > 0) else 0.0
            min_exp_rot = 0.12 if scode in ("pre", "after") else 0.30
            # فصل نظيف بلا تداخل: الانفجار الفائق يختص بما فوق سقف الزخم العادي (> 36% حتى 85%) مع تدوير فلوت عالٍ وعلم ضيق قرب VWAP
            is_explosion_squeeze = bool(
                not is_ipo_today
                and MIN_PRICE_SPARK <= price <= MAX_PRICE_SPARK
                and hint_flt is not None and hint_flt <= MAX_FLOAT_SPARK
                and (MAX_MOMENTUM_GAIN_PCT < day_change_pct <= MAX_EXPLOSION_GAIN_PCT)
                and est_rot >= min_exp_rot
                and daily_drawdown <= 7.0
                and above_open
            )

            already_flew_std = (
                day_change_pct > MAX_MOMENTUM_GAIN_PCT
                or runup_3d > 55.0
                or (scode == "regular" and daily_peak_spike > 46.0)
                or (scode == "regular" and daily_drawdown > MAX_DRAWDOWN_FROM_HIGH_PCT)
                or (rsi is not None and float(rsi) > 76.0)
            )
            if sym in inc_set and ((already_flew_std and not is_ipo_today and not is_explosion_squeeze) or day_change_pct <= -10.0):
                HARD_DISQUALIFIED_SYMS.add(sym)

            track, status = None, ""
            needs_5m_confirm = False

            dollar_vol = round(price * curr_vol, 2)
            avg_dollar_vol10 = round(price * (avg_vol10 or curr_vol), 2)
            base_mom_dv = MIN_DOLLAR_VOL_MOM_EXT if scode in ("pre", "after") else (260_000.0 if ny_mins_scan < 605 else 380_000.0)
            min_mom_dvol = calc_float_scaled_min_dvol(base_mom_dv, hint_flt, price, scode, has_vel_ign=vel_ign_now)
            mom_dvol_ok = (dollar_vol >= min_mom_dvol)
            base_spk_dv = MIN_DOLLAR_VOL_SPARK_EXT if scode in ("pre", "after") else MIN_DOLLAR_VOL_SPARK_REG
            min_spk_dvol = calc_float_scaled_min_dvol(base_spk_dv, hint_flt, price, scode, has_vel_ign=vel_ign_now)
            spk_dvol_ok = (dollar_vol >= min_spk_dvol)

            # لا نستخدم calc_vwap(df) الخماسي القديم لإسقاط أسهم الزخم قبل حساب VWAP الجلسة الحقيقي على فاصل 5د
            intraday_vwap_hint = parse_num(item.get("vwap_hint"))
            vwap_precheck_ok = (intraday_vwap_hint is None) or (intraday_vwap_hint <= 0) or (price >= intraday_vwap_hint * 0.988)

            # 0أ. طرح اليوم المباشر (مثل SMJF فور فك المزاد)
            if (
                is_ipo_today
                and MIN_PRICE_MOMENTUM <= price <= MAX_PRICE_SPARK_IPO
                and curr_vol >= min_ipo_vol
                and spk_dvol_ok
                and day_change_pct <= 130.0
                and daily_drawdown <= 9.5
            ):
                track = "spark"
                chg_tag = f" (+{day_change_pct:.0f}%)" if day_change_pct >= 1.0 else ""
                status = f"🚀 طرح اليوم سيولة حية{chg_tag}"
                TODAY_IPO_WATCH_LIST.append({
                    "symbol": sym,
                    "company": item.get("companyName") or sym,
                    "issue_price": item.get("issue_price") or price,
                    "float": format_shares(hint_flt),
                    "status": f"🔥 بدأ التداول الحي الآن عند ${price} ({format_shares(curr_vol)})"
                })

            # 1. مسار الزخم الرئيسي أولاً (+3.0% حتى +36.0% بالكامل بدون أن يسرقه مسار الشرارة!)
            ipo_tag = " - إدراج حديث" if (is_recent_ipo and not is_ipo_today) else ""
            if (
                track is None
                and not is_ipo_today
                and not already_flew_std
                and MIN_PRICE_MOMENTUM <= price <= MAX_PRICE_MOMENTUM
                and mom_dvol_ok
                and above_open
                and vwap_precheck_ok
            ):
                if session["min_spike_pct"] <= day_change_pct <= MAX_MOMENTUM_GAIN_PCT and curr_vol >= session["min_spike_vol"] and rvol >= 1.8:
                    track = "momentum"
                    lbl_s = "بداية انطلاقة زخم" if day_change_pct <= 16.0 else "زخم صاعد"
                    status = f"{lbl_s}{ipo_tag} (+{day_change_pct:.0f}% • RVOL {rvol:.1f}x)"
                elif (
                    rvol >= session["min_rvol"]
                    and curr_vol >= session["min_reg_vol"]
                    and 3.0 <= day_change_pct < session["min_spike_pct"]
                ):
                    track = "momentum"
                    lbl_m = "بداية زخم مبكرة" if price < ma20 else "بداية اختراق زخم"
                    status = f"{lbl_m}{ipo_tag} (+{day_change_pct:.0f}% • RVOL {rvol:.1f}x)"

            # 2أ. انفجار التدوير الفائق (> +36% حتى +85% مع تدوير فلوت >= 30% وعلم ضيق قرب VWAP)
            if track is None and is_explosion_squeeze and spk_dvol_ok:
                track = "spark"
                status = f"💥 انفجار وتدوير فلوت {est_rot*100:.0f}% (+{day_change_pct:.0f}%)"

            # 2ب. ولادة الشرارة والزخم البادي (+1.5% إلى +12%) عبر تسارع دوران الفلوت كل 60 ثانية أو الفلوت الشحيح
            min_spk_vol = 22_000 if scode in ("pre", "after") else 45_000
            if (
                track is None
                and not already_flew_std
                and MIN_PRICE_SPARK <= price <= MAX_PRICE_SPARK
                and (
                    (1.8 <= day_change_pct < session["min_spike_pct"] and rvol >= 1.8 and hint_flt is not None and hint_flt <= 8_500_000)
                    or (vel_ign_now and 1.5 <= day_change_pct <= 16.0 and hint_flt is not None and hint_flt <= MAX_FLOAT_SPARK)
                )
                and curr_vol >= min_spk_vol
                and spk_dvol_ok
                and above_open
                and vwap_precheck_ok
            ):
                track = "spark"
                needs_5m_confirm = not vel_ign_now
                vel_lbl = f" • دوران 1د {vel_1m_pct:.1f}%" if vel_1m_pct >= 0.8 else (f" • دوران 3د {vel_3m_pct:.1f}%" if vel_3m_pct >= 2.0 else "")
                status = f"⚡ ولادة زخم مبكرة (+{day_change_pct:.0f}%{vel_lbl})"

            piv_liq_ok = (scode in ("regular", "closed")) and (curr_vol >= 75_000) and (dollar_vol >= 55_000) and (est_rot < 0.30)
            is_waterfall_knife = (day_change_pct <= -10.0 and "ارتداد أخضر" not in candle_signals and "ذيل سفلي / مطرقة" not in candle_signals)
            if (
                track is None
                and not is_recent_ipo
                and not is_waterfall_knife
                and piv_liq_ok
                and -10.0 <= day_change_pct <= 7.0
                and MIN_PRICE_PIVOT <= price <= MAX_PRICE_PIVOT
                and rsi is not None and 14.0 <= float(rsi) <= 37.0
                and price <= ma20 * 1.03
                and (has_candle_confirm or macd_bull)
            ):
                sigs = list(candle_signals)
                if macd_bull:
                    sigs.append("تباطؤ MACD")
                tag = f" ({' + '.join(sigs)})" if sigs else ""
                if float(rsi) < 23.0:
                    track = "pivot"
                    status = f"ارتكاز وايكوف — تطرف واسترجاع{tag}"
                elif float(rsi) <= 30.0:
                    track = "pivot"
                    status = f"ارتكاز وايكوف كلاسيكي{tag}"
                else:
                    track = "pivot"
                    status = f"ارتكاز LPS / إعادة اختبار{tag}"

            if track is None or (track == "pivot" and PIVOT_TRACK_FROZEN and sym not in open_trade_syms):
                continue

            float_num = get_float_num(sym, item.get("marketCap"), price)
            if not is_float_allowed(track, float_num, sym, is_ipo_today=is_ipo_today):
                continue

            float_rotation = round(curr_vol / float_num, 2) if (float_num and float_num > 0) else 0.0
            if track == "pivot" and float_rotation >= 0.30 and day_change_pct < 0:
                continue

            r1, breakdown_head = find_resistances_and_breakdown(df, price)
            is_runner, best_spike = check_former_runner(df)

            float_str = format_shares(float_num)
            vol_str = format_shares(curr_vol)
            entry = round_px(price)

            stop_mult = SPARK_STOP_MULT if track == "spark" else (MOMENTUM_STOP_MULT if track == "momentum" else PIVOT_STOP_MULT)
            t1_m, t2_m, t3_m = get_track_target_mults(track)
            stop = round_px(entry * stop_mult)
            t10 = round_px(entry * t1_m)
            t20 = round_px(entry * t2_m)
            t30 = round_px(entry * t3_m)
            room_pct = calc_overhead_room_pct(entry, r1, breakdown_head, ma20, track)
            exchange = str(item.get("exchangeShortName") or "nasdaq").lower()
            ce_exch = "nyseamerican" if ("amex" in exchange or "ase" in exchange) else "nasdaq"
            short_info = get_short_info(sym, ce_exch)

            stock_news = fetch_stock_news(sym, translate=False)
            red_flag = has_recent_red_flag(stock_news)
            has_cat = has_fresh_positive_catalyst(stock_news)
            if red_flag:
                status = f"{status} 🚨 خطر تخفيف/إفلاس"
                HARD_DISQUALIFIED_SYMS.add(sym)

            stock_obj = {
                "symbol": sym, "exchange": normalize_exchange(item.get("exchangeShortName"), symbol=sym), "rt_price_verified": rt_price_verified, "price_source": price_source, "day_change_pct": round(float(day_change_pct), 2), "name": item.get("companyName", ""), "price": price,
                "prev_close_ref": prev_close,
                "dollar_vol": dollar_vol, "avg_dollar_vol10": avg_dollar_vol10,
                "track": track, "status": status, "session": scode,
                "is_ipo_today": is_ipo_today, "is_explosion_squeeze": is_explosion_squeeze, "is_incumbent": bool(sym in inc_set),
                "unusual_vol_signal": is_uv_sig, "needs_5m_confirm": needs_5m_confirm,
                "power_hour": bool(is_power_hour and track in ("momentum", "spark")),
                "has_catalyst": has_cat, "room_pct": room_pct,
                "rsi": round(float(rsi), 1) if rsi is not None else "—",
                "ma20": ma20, "vwap": vwap, "rvol": round(float(rvol), 2),
                "macd_bullish": macd_bull, "red_flag": red_flag,
                "float": float_str, "volume": vol_str, "float_rotation": float_rotation,
                "float_vel_1m_pct": vel_1m_pct, "float_vel_3m_pct": vel_3m_pct, "velocity_ignition_1m": vel_ign_now,
                "r1": r1, "breakdown_head": breakdown_head,
                "former_runner": is_runner, "max_spike": best_spike,
                "ce_exchange": ce_exch,
                "entry": entry, "stop": stop, "target10": t10, "target20": t20, "target30": t30,
                "sector": item.get("industry", "غير محدد"), "scanned_at": scan_time,
                "news": stock_news
            }
            stock_obj.update(short_info)
            stocks.append(stock_obj)
        except Exception:
            continue

    pool = pre_rank_pool(stocks, max_mom=16, max_piv=10, max_spk=16, incumbent_syms=inc_set)
    prefetch_news_and_sec_parallel([x["symbol"] for x in pool], skip_sec_syms=IPO_TODAY_SYMS)
    pool = enrich_with_intraday_vwap(pool)

    filtered_pool = []
    for s in pool:
        if s.get("dead_tape_15m") is True:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            print(f"[CROWD TAPE SHIELD] Dropped {s['symbol']} -> {s.get('dead_reason', 'inactive_tape')}")
            continue
        if s.get("reject_reason_code") and s["symbol"] not in open_trade_syms:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            print(f"[V6.8 REJECT] {s['symbol']} -> {s['reject_reason_code']}: {s.get('reject_reason')}")
            continue
        if s.get("track") == "spark" and s.get("needs_5m_confirm") and not s.get("early_5m_ignition"):
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            continue

        sec_form = check_sec_silent_dilution(s["symbol"], is_ipo_today=bool(s.get("is_ipo_today")))
        if sec_form:
            s["red_flag"] = True
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            print(f"[SEC EDGAR SHIELD] Dropped {s['symbol']} due to recent SEC filing ({sec_form})")
            continue

        if s.get("track") in ("momentum", "spark"):
            trk_curr = s.get("track")
            if POLYGON_KEY:
                poly_ff = polygon_get("/stocks/vX/float", {"ticker": s["symbol"], "limit": 1}, timeout=6).get("results")
                if isinstance(poly_ff, list) and poly_ff and parse_num(poly_ff[0].get("free_float")):
                    exact_ff = float(parse_num(poly_ff[0]["free_float"]))
                    cache_real_float(s["symbol"], exact_ff, is_confirmed_free_float=True)
                    s["float"] = format_shares(exact_ff)
                    if not is_float_allowed(trk_curr, exact_ff, s["symbol"], is_ipo_today=bool(s.get("is_ipo_today"))):
                        HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                        continue
            if s.get("thin_single_candle_fakeout") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                continue
            if s.get("stalling_midrange") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                continue
            if s.get("last_5m_dump") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                continue
            if s.get("overextended_or_broken") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                continue
            if s.get("vwap") and float(s["vwap"]) > 0:
                max_vw_ext = 14.0 if s.get("is_ipo_today") else (MAX_EXPLOSION_VWAP_EXT_PCT if s.get("is_explosion_squeeze") else MAX_VWAP_EXTENSION_PCT)
                dist_v = ((float(s["price"]) - float(s["vwap"])) / float(s["vwap"])) * 100.0
                if dist_v > max_vw_ext or dist_v < -1.0:
                    HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                    continue
        elif s.get("track") == "pivot":
            if s.get("active_5m_knife") is True:
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                print(f"[WYCKOFF RECLAIM SHIELD] Dropped unconfirmed/below-VWAP pivot {s['symbol']}")
                continue

        s["room_pct"] = calc_overhead_room_pct(s.get("entry") or s["price"], s.get("r1"), s.get("breakdown_head"), s.get("ma20"), s["track"])
        if s.get("track") == "pivot" and float(s.get("room_pct") or 0) < 12.0:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            continue
        if s.get("track") == "momentum" and not s.get("is_ipo_today"):
            # في الزخم القوي (RVOL >= 3.0 أو شرارة 5د) يخترق السهم المقاومات اليومية القريبة؛ نحجب فقط المقاومات الخانقة (< 7.5%) للزخم العادي
            if float(s.get("room_pct") or 0) < 7.5 and not (s.get("early_5m_ignition") or float(s.get("rvol") or 0) >= 3.0):
                HARD_DISQUALIFIED_SYMS.add(s["symbol"])
                continue

        for _k in ("prev_close_ref", "overextended_or_broken", "last_5m_dump", "active_5m_knife", "thin_single_candle_fakeout", "active_5m_bars", "avg_dollar_vol10", "needs_5m_confirm", "stalling_midrange", "dead_tape_15m", "dead_reason", "is_incumbent"):
            s.pop(_k, None)
        if s.get("rsi") is None:
            s["rsi"] = "—"
        filtered_pool.append(s)

    # فلاتر v6 تمنع الدخول الجديد فقط؛ الصفقات المفتوحة تبقى حتى تُغلقها قواعد الخروج
    fresh_pool, v6_rejected = _filters_v6().apply_filters_v6([s for s in filtered_pool if s["symbol"] not in open_trade_syms], session)
    HARD_DISQUALIFIED_SYMS.update(x["symbol"] for x in v6_rejected)
    filtered_pool = [s for s in filtered_pool if s["symbol"] in open_trade_syms] + fresh_pool

    selected = select_and_rank_stocks(filtered_pool, session, incumbent_syms=inc_set)
    selected = translate_stock_news(selected)

    mom_c = sum(1 for s in selected if s["track"] == "momentum")
    piv_c = sum(1 for s in selected if s["track"] == "pivot")
    spk_c = sum(1 for s in selected if s["track"] == "spark")
    print(f"[SCANNER] Selected {len(selected)} elite stocks (Momentum: {mom_c}, Pivot: {piv_c}, Spark/Explosion/IPO: {spk_c})")
    return selected




# ==================== GEMINI CHALLENGER ENGINE v4.5 ("ولادة الموجة 1 + كمين الموجة 2 + علم تدوير الفلوت") ====================

def _record_ai_reject(audit_out, code, detail=""):
    if isinstance(audit_out, dict):
        audit_out["reason_code"] = code
        audit_out["reason_detail"] = detail or code
    return None


def evaluate_ai_second_wave_candidate(sym, item, price, prev_close, day_change_pct, curr_vol, rvol, df, session, audit_out=None):
    """محرك جيميناي الثلاثي v4.6 (مع سجل مرجعي تشخيصي كامل): (1) ولادة الموجة 1، (2) كمين الموجة 2، (3) علم تدوير الفلوت"""
    scode = session["code"]
    min_ai_req = MIN_SELECT_SCORE_PRE if scode == "pre" else (MIN_SELECT_SCORE_AFTER if scode == "after" else AI_MIN_SCORE)
    if scode != "closed":
        rt_ok_ai, resolved_px_ai, resolved_src_ai = _resolve_realtime_entry_price(
            sym, price, item.get("_rt_price_verified", True), item.get("_price_source"), scode
        )
        if not rt_ok_ai or resolved_px_ai <= 0:
            return _record_ai_reject(audit_out, "delayed_quote_blocked", "السعر المتاح متأخر بدون تأكيد فوري من Finviz Elite أو شمعة دقيقة حية")
        if prev_close and prev_close > 0 and abs(resolved_px_ai - price) > 1e-6:
            day_change_pct = round(((resolved_px_ai - prev_close) / prev_close) * 100.0, 2)
        price = resolved_px_ai
        item["_rt_price_verified"] = True
        item["_price_source"] = resolved_src_ai

    if price < AI_MIN_PRICE or price > AI_MAX_PRICE:
        return _record_ai_reject(audit_out, "price_out_of_range", f"السعر ${price} خارج النطاق (${AI_MIN_PRICE}-${AI_MAX_PRICE})")
    if day_change_pct < 2.2 or day_change_pct > MAX_EXPLOSION_GAIN_PCT:
        return _record_ai_reject(audit_out, "gain_out_of_range", f"التغير {day_change_pct:+.1f}% خارج نطاق الرصد (+2.2%..+{MAX_EXPLOSION_GAIN_PCT:.0f}%)")

    ny_now_chk = datetime.now(NY_TZ)
    ny_m_chk = ny_now_chk.hour * 60 + ny_now_chk.minute

    mcap_ai = get_live_market_cap(sym, price, fallback_mcap=item.get("marketCap"))
    if mcap_ai is not None and mcap_ai > MAX_MARKET_CAP_SMALL:
        return _record_ai_reject(audit_out, "mcap_too_large", f"القيمة السوقية {format_shares(mcap_ai)} تتجاوز السمول-كاب")

    float_num = get_float_num(sym, mcap_ai, price)
    if float_num is None or float_num <= 0:
        if mcap_ai and 0 < mcap_ai <= 80_000_000 and price > 0:
            float_num = mcap_ai / price
            cache_real_float(sym, float_num, is_confirmed_free_float=False)
        else:
            return _record_ai_reject(audit_out, "float_missing_or_high", "الفلوت غير متوفر والقيمة السوقية غير مؤكدة تحت $80M")
    if sym.upper() in REAL_FLOAT_CONFIRMED and float_num > AI_MAX_FLOAT:
        return _record_ai_reject(audit_out, "float_missing_or_high", f"الفلوت المؤكد {format_shares(float_num)} يتجاوز {format_shares(AI_MAX_FLOAT)}")
    if sym.upper() not in REAL_FLOAT_CONFIRMED and float_num > AI_MAX_FLOAT_UNCONFIRMED:
        return _record_ai_reject(audit_out, "float_missing_or_high", f"الأسهم المقدرة {format_shares(float_num)} تتجاوز {format_shares(AI_MAX_FLOAT_UNCONFIRMED)}")

    vel_ai = record_and_calc_tape_velocity(
        sym, price, curr_vol, float_num=float_num,
        sess_code=scode, ny_today_str=ny_now_chk.strftime("%Y-%m-%d")
    )
    vel_1m_ai = float(vel_ai.get("vel_1m_pct") or 0.0)
    vel_3m_ai = float(vel_ai.get("vel_3m_pct") or 0.0)
    vel_ign_ai = bool(vel_ai.get("is_velocity_ignition"))

    dollar_vol = round(price * curr_vol, 2)
    base_ai_dvol = (150_000.0 if ny_m_chk < 605 else 200_000.0) if scode in ("regular", "closed") else 110_000.0
    min_dvol = calc_float_scaled_min_dvol(base_ai_dvol, float_num, price, scode, has_vel_ign=vel_ign_ai)
    if dollar_vol < min_dvol:
        return _record_ai_reject(audit_out, "low_dollar_vol", f"السيولة الدولارية ${dollar_vol:,.0f} أقل من الحد الموزون بالفلوت ${min_dvol:,.0f}")

    min_rv = (1.6 if vel_ign_ai else 1.9) if scode in ("regular", "closed") else (1.5 if vel_ign_ai else 1.8)
    if rvol < min_rv:
        return _record_ai_reject(audit_out, "low_rvol", f"السيولة النسبية RVOL {rvol:.1f}x أقل من {min_rv}x")

    sec_hit = check_sec_silent_dilution(sym)
    if sec_hit is not None:
        return _record_ai_reject(audit_out, "sec_toxic_filing", f"إفصاح تخفيف/طرح حديث في SEC ({sec_hit})")

    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")
    bars = fetch_merged_intraday_5m(sym, from_str, today_ny_str, yf_period="2d")
    if not bars:
        return _record_ai_reject(audit_out, "no_intraday_5m_bars", "لا توجد شموع 5 دقائق متاحة")

    today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str]
    if scode != "closed" and not today_bars:
        return _record_ai_reject(audit_out, "no_intraday_5m_bars", "لا توجد تداولات 5 دقائق مسجلة لليوم")
    if not today_bars:
        last_day = bars[-1]["dt_ny"].strftime("%Y-%m-%d")
        today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == last_day]

    ny_mins_ai = ny_now.hour * 60 + ny_now.minute
    if scode == "regular" and is_opening_bell_chaos("regular", ny_mins_ai):
        return _record_ai_reject(audit_out, "opening_bell_shield", "حماية أول 10 دقائق من فوضى الافتتاح")
    sess_bars = _filter_bars_for_session(today_bars, scode) if scode in ("pre", "regular", "after") else today_bars

    active_sess_bars = [b for b in sess_bars if float(b.get("volume") or 0) > 0]
    active_bars = [b for b in today_bars if float(b.get("volume") or 0) > 0]
    if len(active_sess_bars) < 2 or len(today_bars) < 2:
        return _record_ai_reject(audit_out, "insufficient_session_bars", "أقل من شمعتي 5 دقائق نشطة في الجلسة الحالية")

    crowd_meta_ai = {}
    if scode != "closed":
        ai_crowd_ok, crowd_meta_ai, ai_crowd_reason = verify_live_crowd_orderflow(
            sym=sym,
            price=price,
            track="gemini",
            sess_code=scode,
            sess_5m_bars=active_sess_bars,
            float_num=float_num,
            curr_vol=curr_vol,
            is_ipo_today=False,
            ny_now=ny_now
        )
        if not ai_crowd_ok:
            print(f"[GEMINI CROWD SHIELD] Dropped {sym} -> {ai_crowd_reason}")
            return _record_ai_reject(audit_out, "crowd_tape_gate", f"بوابة نبض السيولة: {ai_crowd_reason}")

    tot_vol = sum(float(b["volume"]) for b in active_bars)
    if tot_vol <= 0:
        return _record_ai_reject(audit_out, "no_intraday_5m_bars", "إجمالي فوليوم الشموع اللحظية صفر")

    cum_tp_vol = 0.0
    cum_vol = 0.0
    vwap_series = []
    for b in today_bars:
        bv = float(b.get("volume") or 0)
        if bv > 0:
            bar_tp = b["vw"] if (b.get("vw") and b["vw"] > 0) else ((b["high"] + b["low"] + b["close"]) / 3.0)
            cum_tp_vol += bar_tp * bv
            cum_vol += bv
        vwap_series.append((cum_tp_vol / cum_vol) if cum_vol > 0 else float(b["close"]))

    true_vwap = round_px(cum_tp_vol / tot_vol)
    if true_vwap <= 0:
        return _record_ai_reject(audit_out, "vwap_or_ema9", "تعذر حساب VWAP الجلسة")

    closes_5m = [float(b["close"]) for b in today_bars[:-1]] + [float(price)]
    ema9_5m = round_px(float(pd.Series(closes_5m).ewm(span=9, adjust=False).mean().iloc[-1]))
    _, _, close_live_ai, _, _, _ = extract_daily_context(df, price, fallback_prev_close=prev_close, ny_today_date=ny_now.date())
    daily_rsi_val = calc_rsi(close_live_ai, 14) if len(close_live_ai) > 15 else item.get("rsi_fv")
    if daily_rsi_val is not None and float(daily_rsi_val) > 78.0 and day_change_pct < 35.0:
        return _record_ai_reject(audit_out, "daily_rsi_overbought", f"تشبع RSI يومي ({daily_rsi_val:.1f}) بدون تدوير انفجاري")
    rsi_val = daily_rsi_val if daily_rsi_val is not None else (calc_rsi(pd.Series(closes_5m), 14) if len(closes_5m) > 15 else None)

    vwap_prev = vwap_series[-4] if len(vwap_series) >= 4 else vwap_series[0]
    vwap_rising = (true_vwap >= vwap_prev * 0.996)
    dist_vwap_pct = ((price - true_vwap) / true_vwap) * 100.0
    dist_ema9_pct = ((price - ema9_5m) / max(ema9_5m, 1e-6)) * 100.0
    max_vwap_dist_ai = 18.5 if day_change_pct >= 28.0 else 10.5

    if dist_vwap_pct < -0.8:
        return _record_ai_reject(audit_out, "vwap_or_ema9", f"السعر تحت الـ VWAP ({dist_vwap_pct:+.1f}%)")
    if dist_vwap_pct > max_vwap_dist_ai and dist_ema9_pct > 5.5:
        return _record_ai_reject(audit_out, "vwap_or_ema9", f"ممتد بعيداً عن VWAP (+{dist_vwap_pct:.1f}%) وEMA9 (+{dist_ema9_pct:.1f}%)")
    if price < ema9_5m * 0.986 and price < true_vwap:
        return _record_ai_reject(audit_out, "vwap_or_ema9", "كسر EMA9 والـ VWAP لحظياً")
    if not vwap_rising and dist_vwap_pct < 0.5:
        return _record_ai_reject(audit_out, "vwap_or_ema9", "اتجاه VWAP هابط")

    boom_ai = explosive_candle_pct(today_bars, price, ny_now) if scode != "closed" else 0.0
    if boom_ai:
        return _record_ai_reject(audit_out, "explosive_candle", f"شمعة 5د صعدت {boom_ai:.1f}%، والدخول بعدها مطاردة")

    last_b = today_bars[-1]
    bar_age_sec = max(0.0, (ny_now - last_b["dt_ny"]).total_seconds()) if scode != "closed" else 300.0
    is_young_partial_bar = (scode != "closed" and bar_age_sec < 135.0 and len(today_bars) >= 3)

    b_open = float(last_b["open"] or last_b["close"])
    b_close = float(last_b["close"])
    b_high = max(float(last_b["high"] or b_close), price)
    b_low = min(float(last_b["low"] or b_close), price)
    b_rng = max(b_high - b_low, 1e-6)
    upper_wick = (b_high - max(b_open, price)) / b_rng
    close_pos = (price - b_low) / b_rng

    if is_young_partial_bar:
        prev_b = today_bars[-2]
        pb_open = float(prev_b["open"] or prev_b["close"])
        pb_close = float(prev_b["close"])
        pb_high = float(prev_b["high"] or pb_close)
        pb_low = float(prev_b["low"] or pb_close)
        pb_rng = max(pb_high - pb_low, 1e-6)
        pb_wick = (pb_high - max(pb_open, pb_close)) / pb_rng
        pb_pos = (pb_close - pb_low) / pb_rng
        live_bar_chg = ((price - b_open) / max(b_open, 1e-6)) * 100.0
        if scode != "closed":
            if live_bar_chg <= -1.4 or upper_wick >= 0.58:
                return _record_ai_reject(audit_out, "weak_5m_candle", f"رفض بيعي في الشمعة الجارية ({live_bar_chg:+.1f}%)")
            if not (price >= b_open * 0.997 and close_pos >= 0.50) and not (pb_close >= pb_open * 0.998 and pb_pos >= 0.52 and pb_wick < 0.52 and price >= pb_close * 0.99):
                return _record_ai_reject(audit_out, "weak_5m_candle", "إغلاق ضعيف في آخر شمعة 5 دقائق مكتملة")
        eff_close_pos = max(close_pos, pb_pos)
    else:
        if scode != "closed":
            if b_close < b_open * 0.995 or price < b_open * 0.995 or upper_wick >= 0.54 or close_pos < 0.50:
                return _record_ai_reject(audit_out, "weak_5m_candle", f"شمعة 5د سلبية أو ذيل علوي طويل (موقع الإغلاق {close_pos:.0%})")
        eff_close_pos = close_pos

    all_act = [b for b in bars if float(b.get("volume") or 0) > 0]
    ign_win = all_act[-3:] if (is_young_partial_bar and len(all_act) >= 3) else (all_act[-2:] if len(all_act) >= 2 else all_act)
    quiet_end = -3 if (is_young_partial_bar and len(all_act) >= 7) else -2
    # قياس القاعدة الهادئة على آخر 5-6 شموع (25-30 دقيقة) بدل 55 دقيقة
    quiet_b = all_act[-8:quiet_end] if len(all_act) >= 5 else all_act[:-1]
    g_ign = [float(b["volume"]) for b in ign_win if float(b["close"]) >= float(b["open"]) * 0.998]
    rolling_5m_v = float(crowd_meta_ai.get("vol_5m") or 0.0)
    pk_ign_v = max(max(g_ign) if g_ign else 0.0, rolling_5m_v if price >= b_open * 0.996 else 0.0)
    q_sorted = sorted(float(b["volume"]) for b in quiet_b) if quiet_b else []
    q_med_v = q_sorted[len(q_sorted) // 2] if q_sorted else 0.0
    v_surge_5m = (pk_ign_v / q_med_v) if q_med_v > 0 else 0.0
    q_hi = max(float(b["high"]) for b in quiet_b) if len(quiet_b) >= 3 else 0.0
    q_lo = min(float(b["low"]) for b in quiet_b) if len(quiet_b) >= 3 else 0.0
    q_rng = (((q_hi - q_lo) / max(q_lo, 1e-6)) * 100.0) if q_lo > 0 else 99.0

    last_two_completed = all_act[-3:-1] if (is_young_partial_bar and len(all_act) >= 3) else (all_act[-2:] if len(all_act) >= 2 else [])
    two_green_accel = False
    if len(last_two_completed) == 2 and q_med_v > 0:
        b1, b2 = last_two_completed[0], last_two_completed[1]
        if float(b1["close"]) >= float(b1["open"]) * 0.998 and float(b2["close"]) > float(b2["open"]):
            avg_2g = (float(b1["volume"]) + float(b2["volume"])) / 2.0
            if (avg_2g / q_med_v) >= 2.0 and avg_2g >= 15_000:
                two_green_accel = True
                v_surge_5m = max(v_surge_5m, round(avg_2g / q_med_v, 2))

    max_base_rng = 10.5 if price < 1.50 else 8.5
    tape_1m_breakout = bool(vel_ign_ai and (q_hi <= 0 or price >= q_hi * 0.995))
    is_wave1_birth = bool(
        2.2 <= day_change_pct <= 38.0
        and 0.0 <= dist_vwap_pct <= 9.5
        and eff_close_pos >= 0.55
        and (
            (((v_surge_5m >= 2.3 and pk_ign_v >= 15_000) or two_green_accel) and q_rng <= max_base_rng and price >= q_hi * 0.998)
            or tape_1m_breakout
        )
    )

    float_rot_now = (curr_vol / float_num) if (float_num and float_num > 0) else 0.0
    rot_15m_now = (float(crowd_meta_ai.get("vol_15m") or 0.0) / float_num) if (float_num and float_num > 0) else 0.0
    today_hod = max(max(float(b["high"]) for b in today_bars), price)
    hod_drawdown_pct = (((today_hod - price) / today_hod) * 100.0) if today_hod > 0 else 0.0

    is_wave2_trap = False
    is_squeeze_flag = False
    wave1_spike_pct = day_change_pct
    pullback_pct = 0.0
    vol_ratio = 0.55

    if not is_wave1_birth and len(today_bars) >= 4:
        cut_idx = -2 if (is_young_partial_bar and len(today_bars) >= 5) else -1
        prior_bars = today_bars[:cut_idx]
        search_bars = prior_bars[:-1] if (len(prior_bars) >= 3 and float(prior_bars[-1]["high"]) == max(float(x["high"]) for x in prior_bars)) else prior_bars
        if not search_bars:
            search_bars = prior_bars
        peak_idx = max(range(len(search_bars)), key=lambda idx: float(search_bars[idx]["high"]))
        wave1_high = float(search_bars[peak_idx]["high"])
        wave1_low = min(float(b["low"]) for b in today_bars[:peak_idx + 1])
        ref_prev = prev_close if (prev_close and prev_close > 0) else float(today_bars[0]["open"] or price)
        wave1_spike_pct = (((wave1_high - ref_prev) / ref_prev) * 100.0) if ref_prev > 0 else day_change_pct
        min_w1 = 6.5 if scode in ("regular", "closed") else 5.0
        post_peak_bars = today_bars[peak_idx + 1:]
        if min_w1 <= wave1_spike_pct <= 120.0 and post_peak_bars:
            pullback_low = min(float(b["low"]) for b in post_peak_bars)
            pullback_pct = (((wave1_high - pullback_low) / wave1_high) * 100.0) if wave1_high > 0 else 0.0
            wave1_mid = (wave1_low + wave1_high) * 0.50
            impulse_g_vols = [float(b["volume"]) for b in today_bars[:peak_idx + 1] if float(b["close"]) >= float(b["open"]) and float(b.get("volume") or 0) > 0]
            if not impulse_g_vols:
                impulse_g_vols = [float(b["volume"]) for b in active_bars if float(b["close"]) >= float(b["open"])]
            pullback_r_vols = [float(b["volume"]) for b in post_peak_bars if float(b["close"]) < float(b["open"]) and float(b.get("volume") or 0) > 0]
            avg_g = (sum(impulse_g_vols) / len(impulse_g_vols)) if impulse_g_vols else 1.0
            avg_r = (sum(pullback_r_vols) / len(pullback_r_vols)) if pullback_r_vols else (avg_g * 0.35)
            vol_ratio = (avg_r / avg_g) if avg_g > 0 else 1.0
            reclaim_bar_vol = max(
                float(last_b.get("volume") or 0.0),
                float(today_bars[-2].get("volume") or 0.0) if is_young_partial_bar else 0.0,
                rolling_5m_v
            )
            reclaim_vol_expanding = reclaim_bar_vol >= (avg_r * 1.05)
            rsi_5m_now = calc_rsi(pd.Series(closes_5m), 14) if len(closes_5m) > 15 else None
            if (
                (rsi_5m_now is None or float(rsi_5m_now) <= 82.0)
                and 1.5 <= pullback_pct <= 20.0
                and pullback_low >= wave1_mid * 0.94
                and pullback_low > wave1_low * 1.005
                and vol_ratio <= 0.85
                and reclaim_vol_expanding
            ):
                is_wave2_trap = True

    min_sq_rot = 0.22 if scode in ("regular", "closed") else 0.08
    if not is_wave1_birth and not is_wave2_trap:
        recent_8 = active_bars[-8:] if len(active_bars) >= 3 else active_bars
        g8 = [float(b["volume"]) for b in recent_8 if float(b["close"]) >= float(b["open"])]
        r8 = [float(b["volume"]) for b in recent_8 if float(b["close"]) < float(b["open"])]
        avg_g8 = (sum(g8) / len(g8)) if g8 else 0.0
        avg_r8 = (sum(r8) / len(r8)) if r8 else 0.0
        green_dom_8 = (avg_g8 >= avg_r8 * 1.18) if avg_r8 > 0 else (avg_g8 > 0)
        if (
            15.0 <= day_change_pct <= MAX_EXPLOSION_GAIN_PCT
            and float_num <= AI_MAX_FLOAT
            and (float_rot_now >= min_sq_rot or rot_15m_now >= 0.02)
            and (0.0 <= dist_vwap_pct <= 16.5 or -0.6 <= dist_ema9_pct <= 5.5)
            and hod_drawdown_pct <= 8.5
            and green_dom_8
            and eff_close_pos >= 0.55
        ):
            is_squeeze_flag = True

    if not (is_wave1_birth or is_wave2_trap or is_squeeze_flag):
        return _record_ai_reject(
            audit_out,
            "pattern_not_matched",
            f"لم يكتمل نموذج موجة1 (قفزة 5د {v_surge_5m:.1f}x) أو تهدئة موجة2 (تراجع {pullback_pct:.1f}%) أو علم تدوير ({float_rot_now*100:.0f}%)"
        )

    exchange = str(item.get("exchangeShortName") or "nasdaq").lower()
    ce_exch = "nyseamerican" if ("amex" in exchange or "ase" in exchange) else "nasdaq"
    short_info = get_short_info(sym, ce_exch)
    stock_news = fetch_stock_news(sym, translate=False)
    if has_recent_red_flag(stock_news):
        return _record_ai_reject(audit_out, "news_red_flag", "خبر سلبي / طرح أو تخفيف في الأخبار الحديثة")
    has_cat = has_fresh_positive_catalyst(stock_news)

    r1, breakdown_head = find_resistances_and_breakdown(df, price)
    is_runner, best_spike = check_former_runner(df)
    close_d = _safe_series(df, "Close") if (df is not None and not df.empty and "Close" in df) else pd.Series(dtype=float)
    ma20 = round_px(float(close_d.tail(20).mean())) if not close_d.empty else price

    entry = round_px(price)
    stop_m_ai = get_ai_stop_mult(entry)
    stop_pct_txt = "-6.0%" if stop_m_ai == AI_STOP_MULT_LOW_PX else "-4.5%"
    stop = round_px(entry * stop_m_ai)
    t1_m, t2_m, t3_m = AI_TARGETS_MULT
    t15 = round_px(entry * t1_m)
    t30 = round_px(entry * t2_m)
    t60 = round_px(entry * t3_m)
    room_pct = calc_overhead_room_pct(entry, r1, breakdown_head, ma20, "gemini")
    if room_pct < 10.0 and not (is_squeeze_flag or float_rot_now >= 0.30 or rvol >= 3.5):
        return _record_ai_reject(audit_out, "overhead_resistance", f"جدار مقاومة قريب ({room_pct:.1f}% فقط)")

    ai_score = AI_BASE_SCORE
    if is_wave1_birth:
        ai_score += 16.5 if (v_surge_5m >= 4.0 or vel_1m_ai >= 1.4 or vel_3m_ai >= 3.2) else 13.0
        if 0.0 <= dist_vwap_pct <= 4.5:
            ai_score += 5.5
    elif is_squeeze_flag:
        ai_score += 15.0 if float_rot_now >= 0.45 else 12.0
        if hod_drawdown_pct <= 4.0 and (-0.5 <= dist_ema9_pct <= 3.5 or 0.0 <= dist_vwap_pct <= 6.0):
            ai_score += 5.5
    else:
        ai_score += 14.5 if vol_ratio <= 0.55 else 11.0
        if 2.0 <= pullback_pct <= 12.0 and 0.0 <= dist_vwap_pct <= 5.5:
            ai_score += 5.5

    fee_num = short_info.get("borrow_fee_num")
    sav_num = short_info.get("short_avail_num")
    ibkr_tight = bool((fee_num is not None and fee_num >= 15.0) or (sav_num is not None and sav_num <= 150_000))
    ibkr_mod = bool((fee_num is not None and fee_num >= 8.0) or (sav_num is not None and sav_num <= 350_000))
    tape_squeeze_prime = bool(float_rot_now >= 0.45 or rot_15m_now >= 0.035)
    tape_squeeze_active = bool(float_rot_now >= 0.18 or rot_15m_now >= 0.018)
    short_squeezer = bool(ibkr_tight or tape_squeeze_prime)

    pressure_pts = 0.0
    if ibkr_tight:
        pressure_pts += 12.0
    elif ibkr_mod:
        pressure_pts += 7.0
    if tape_squeeze_prime:
        pressure_pts += 11.0
    elif tape_squeeze_active:
        pressure_pts += 7.0
    ai_score += min(17.0, pressure_pts)

    if float_num <= 3_500_000:
        ai_score += 13.0
    elif float_num <= 7_000_000:
        ai_score += 10.5
    elif float_num <= 12_000_000:
        ai_score += 8.0
    else:
        ai_score += 4.5

    dvol_5m_live = float(crowd_meta_ai.get("dvol_5m") or 0.0)
    if dollar_vol >= 1_000_000 or dvol_5m_live >= 180_000:
        ai_score += 8.5
    elif dollar_vol >= 300_000 or dvol_5m_live >= 80_000:
        ai_score += 6.0
    else:
        ai_score += 3.5

    if rvol >= 4.5:
        ai_score += 5.5
    elif rvol >= 2.5:
        ai_score += 3.5

    if has_cat:
        ai_score += 7.5
    if is_runner:
        ai_score += 3.5
    if room_pct >= 18.0:
        ai_score += 4.5
    if 0.35 <= price <= 1.50 and float_num <= 10_000_000:
        ai_score += 6.0
    elif 1.50 < price <= 3.50 and float_num <= 10_000_000:
        ai_score += 4.5

    ai_score += float(TICKER_MEMORY_MAP.get(sym.upper(), 0.0)) * 0.5
    ai_score += float(IWM_REGIME_SCORE)
    ai_score = round(max(0.0, min(ai_score, 100.0)), 1)
    if isinstance(audit_out, dict):
        audit_out["score"] = ai_score
    if ai_score < min_ai_req:
        return _record_ai_reject(audit_out, "score_below_min", f"التقييم {ai_score} أقل من عتبة الجلسة ({min_ai_req})")

    sq_tag = " + عصر شورت/فلوت" if short_squeezer else ""
    rot_txt = f"تدوير فلوت {float_rot_now * 100:.0f}%" if float_rot_now >= 0.12 else ""
    short_note = f" مع ضغط شورت ({short_info.get('short_avail')} متاح / فائدة {short_info.get('borrow_fee')})" if ibkr_tight else (f" مع {rot_txt}" if rot_txt else "")

    if is_wave1_birth:
        trigger_mode = "wave1"
        grade = "A+ (اقتناص ولادة الموجة 1)" if ai_score >= MIN_GRADE_A_PLUS_SCORE else "A (انطلاق مبكر من القاعدة)"
        status = f"🚀 ولادة الموجة 1 — فوليوم 5د {v_surge_5m:.1f}x (+{day_change_pct:.0f}%{sq_tag})"
        forecast = (
            f"انفجرت سيولة الـ 5 دقائق ({v_surge_5m:.1f}x فوق القاعدة الهادئة) مخترقة النطاق الضيق أعلى VWAP (${true_vwap}) وEMA9 (${ema9_5m}){short_note}؛ "
            f"اقتناص مبكر يستهدف ${t15} (+15%) ثم ${t30} (+30%) و${t60} (+60%) بوقف مرن عند ${stop} ({stop_pct_txt})."
        )
    elif is_squeeze_flag:
        trigger_mode = "squeeze_flag"
        grade = "A+ (علم انفجار وتدوير فلوت)" if ai_score >= MIN_GRADE_A_PLUS_SCORE else "A (عصر فلوت فوق المتوسطات)"
        status = f"💥 علم تدوير فلوت {float_rot_now * 100:.0f}% فوق المتوسطات (+{day_change_pct:.0f}%)"
        forecast = (
            f"يدور السهم فلوته الشحيح بسرعة عالية ({float_rot_now * 100:.0f}% اليوم) متماسكاً في علم ضيق قرب EMA9 (${ema9_5m}) وVWAP (${true_vwap}) وقرب قمة الجلسة؛ "
            f"يستهدف اختراق الموجة التالية نحو ${t15} (+15%) ثم ${t30} (+30%) و${t60} (+60%) بوقف ${stop} ({stop_pct_txt})."
        )
    else:
        trigger_mode = "wave2"
        grade = "A+ (كمين شورت مكتمل)" if ai_score >= MIN_GRADE_A_PLUS_SCORE else "A (كمين موجة ثانية حي)"
        dry_pct_txt = int(round((1.0 - min(vol_ratio, 0.95)) * 100))
        status = f"🎯 كمين الموجة 2 فوق VWAP (+{day_change_pct:.0f}%{sq_tag})"
        forecast = (
            f"أثبت السهم موجة أولى (+{wave1_spike_pct:.0f}%) ثم هدّأ -{pullback_pct:.1f}% نحو VWAP (${true_vwap}) "
            f"بجفاف بيع ({dry_pct_txt}% أقل){short_note} وعاد المشترون الآن؛ يستهدف ${t15} (+15%) ثم ${t30} (+30%) و${t60} (+60%) بوقف ${stop} ({stop_pct_txt})."
        )

    obj = {
        "symbol": sym,
        "exchange": normalize_exchange(item.get("exchangeShortName"), symbol=sym),
        "rt_price_verified": bool(item.get("_rt_price_verified", True)),
        "price_source": str(item.get("_price_source") or "rt"),
        "day_change_pct": round(float(day_change_pct), 2),
        "name": item.get("companyName", sym),
        "price": price,
        "track": "gemini",
        "trigger_mode": trigger_mode,
        "stop_pct_label": stop_pct_txt,
        "grade": "A+" if ai_score >= MIN_GRADE_A_PLUS_SCORE else "A",
        "status": status,
        "session": scode,
        "early_5m_ignition": is_wave1_birth,
        "vol_spike_5m": round(v_surge_5m, 1) if is_wave1_birth else None,
        "short_squeeze": short_squeezer,
        "has_catalyst": has_cat,
        "room_pct": room_pct,
        "r1": r1,
        "breakdown_head": breakdown_head,
        "rsi": round(float(rsi_val), 1) if rsi_val is not None else "—",
        "ma20": ma20,
        "vwap": true_vwap,
        "ema9_5m": ema9_5m,
        "rvol": round(float(rvol), 2),
        "float": format_shares(float_num),
        "volume": format_shares(curr_vol),
        "dollar_vol": dollar_vol,
        "float_rotation": round(float_rot_now, 2),
        "float_vel_1m_pct": vel_1m_ai,
        "float_vel_3m_pct": vel_3m_ai,
        "former_runner": is_runner,
        "max_spike": best_spike,
        "ce_exchange": ce_exch,
        "entry": entry,
        "stop": stop,
        "target10": t15,
        "target20": t30,
        "target30": t60,
        "score": ai_score,
        "confidence_grade": grade,
        "forecast": forecast,
        "sector": item.get("industry", "غير محدد"),
        "scanned_at": now_ksa().strftime("%I:%M %p"),
        "news": stock_news
    }
    obj.update(short_info)
    if isinstance(audit_out, dict):
        audit_out["reason_code"] = "QUALIFIED"
        audit_out["reason_detail"] = f"مؤهل ({trigger_mode} • درجة {ai_score})"
    return obj


def fetch_ai_challenger_picks(session, prev_ai_stocks, ai_history, ny_today_str, ny_now=None):
    """
    تشغيل قناص جيميناي v4.8:
    - تثبيت المقاعد النشطة المفتوحة في ai_history ومنع اختفائها العشوائي.
    - تقييم السوق دائماً لتغذية gemini_reference كل دقيقة حتى عند امتلاء المقاعد.
    - التدوير الذكي المشروط (Option 1): عند امتلاء المقاعد، لا يُستبدل سهم إلا إذا كان بارداً راكداً بعد 20+ دقيقة
      وظهر صاروخ A+ (>=86) يتفوق عليه بـ +12 نقطة وقرب الـ VWAP (<= +5.5%) بحد أقصى تبديلين للجلسة.
    """
    global _LAST_GEMINI_REFERENCE
    dt_ny = ny_now or datetime.now(NY_TZ)
    ny_mins_now = dt_ny.hour * 60 + dt_ny.minute
    scode = session["code"]
    today_entries = [
        h for h in (ai_history or [])
        if (h.get("ny_date") or h.get("date")) == ny_today_str
        and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ]
    closed_today_ai = {h["symbol"] for h in today_entries if h.get("closed")}
    open_today_ai = {h["symbol"]: h for h in today_entries if not h.get("closed") and h.get("session") == scode}
    rotations_done_sess = sum(1 for h in today_entries if h.get("session") == scode and h.get("rotated_out"))

    max_open_slots = 3 if scode in ("regular", "closed") else 1
    remaining_bullets = max(0, max_open_slots - len(open_today_ai))

    prev_card_map = {x["symbol"]: dict(x) for x in (prev_ai_stocks or []) if x.get("symbol")}
    kept_prev = []
    if scode != "closed" and open_today_ai:
        for sym_o, h_open in open_today_ai.items():
            card_o = prev_card_map.get(sym_o) or _reconstruct_card_from_history(h_open)
            card_o = dict(card_o)
            card_o["track"] = "gemini"
            card_o["locked_open_seat"] = True
            card_o["exchange"] = normalize_exchange(card_o.get("exchange") or h_open.get("exchange"), symbol=sym_o)
            card_o["price"] = round_px(h_open.get("current_price") or card_o.get("price") or h_open.get("entry"))
            card_o["entry"] = h_open.get("entry", card_o.get("entry"))
            card_o["stop"] = h_open.get("stop", card_o.get("stop"))
            kept_prev.append(card_o)

    valid_items = _LAST_UNIVERSE_CTX.get("valid_items") or {}
    ext_snap = _LAST_UNIVERSE_CTX.get("ext_snap") or {}
    batch_df = _LAST_UNIVERSE_CTX.get("batch_df")
    single_mode = bool(_LAST_UNIVERSE_CTX.get("single_mode"))

    funnel_counts = {
        "universe_total": len(valid_items),
        "in_price_and_gain_window": 0,
        "passed_liquidity_and_rvol": 0,
        "ai_shortlist_evaluated": 0,
        "qualified_count": 0,
        "selected_count": 0,
        "open_seats_before_scan": remaining_bullets,
        "rotations_used_session": rotations_done_sess,
        "rejected_by_reason": {}
    }
    decision_ledger = {}
    reason_code_ledger = {}
    score_ledger = {}
    universe_snapshot_rows = []
    near_misses = []

    def _bump_reject(r_code):
        funnel_counts["rejected_by_reason"][r_code] = funnel_counts["rejected_by_reason"].get(r_code, 0) + 1

    for sym_k in kept_prev:
        decision_ledger[sym_k["symbol"]] = f"✅ مقعد نشط مثبت (درجة {sym_k.get('score')})"
    for sym_c in closed_today_ai:
        decision_ledger[sym_c] = "⏹️ أُغلق سابقاً في سجل اليوم"

    if not valid_items:
        funnel_counts["selected_count"] = len(kept_prev[:max_open_slots])
        _LAST_GEMINI_REFERENCE = {
            "engine_version": "Gemini Triple-Sniper v6.8",
            "funnel": funnel_counts,
            "decision_ledger": decision_ledger,
            "universe_rows": [],
            "near_misses": []
        }
        return translate_stock_news(kept_prev[:max_open_slots])

    pre_shortlist = []
    kept_syms = {x["symbol"] for x in kept_prev}
    min_dv = (150_000.0 if ny_mins_now < 605 else 200_000.0) if scode in ("regular", "closed") else 110_000.0
    min_rv_gate = 1.9 if scode in ("regular", "closed") else 1.8

    for sym, item in valid_items.items():
        if scode in ("pre", "after") and sym not in ext_snap:
            decision_ledger.setdefault(sym, "❌ بلا تداول مؤكد في الجلسة الممتدة الحالية")
            reason_code_ledger.setdefault(sym, "no_extended_session_print")
            _bump_reject("no_extended_session_print")
            continue
        df = extract_symbol_df(batch_df, sym, single_mode=single_mode, min_bars=1)
        bars_count = len(df) if (df is not None and not df.empty) else 0
        close = _safe_series(df, "Close") if (bars_count > 0 and "Close" in df) else pd.Series(dtype=float)
        vol_s = _safe_series(df, "Volume") if (bars_count > 0 and "Volume" in df) else pd.Series(dtype=float)
        hist_last = float(close.iloc[-1]) if not close.empty else float(item.get("live_price") or 0)
        _, prev_close, _, _, _, _ = extract_daily_context(
            df, 0.0, fallback_prev_close=(parse_num(item.get("prev_close")) or hist_last), ny_today_date=dt_ny.date()
        )

        if sym in ext_snap:
            price = round_px(ext_snap[sym]["price"])
            day_chg = float(ext_snap[sym]["pct"])
            curr_vol = float(ext_snap[sym]["vol"] or 0.0)
            item["_rt_price_verified"] = bool(ext_snap[sym].get("rt_verified", True))
            item["_price_source"] = str(ext_snap[sym].get("source") or "snap")
            if scode == "regular":
                curr_vol = max(curr_vol, float(item.get("live_vol") or 0.0))
        else:
            live_prc = item.get("live_price")
            price = round_px(float(live_prc if live_prc else hist_last))
            live_pct = item.get("live_pct")
            day_chg = float(live_pct) if (live_pct is not None and live_pct != 0) else (((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0)
            live_vol = item.get("live_vol")
            hist_vol = float(vol_s.iloc[-1]) if not vol_s.empty else 0.0
            curr_vol = float(live_vol if (live_vol and live_vol > hist_vol) else hist_vol)
            item["_rt_price_verified"] = bool(item.get("rt_confirmed")) or (scode == "closed")
            item["_price_source"] = "item_rt" if item.get("rt_confirmed") else "fallback_unconfirmed"

        dvol = round(price * curr_vol, 2)
        avg_v10 = float(vol_s.tail(10).mean()) if len(vol_s) >= 3 else 0.0
        rv = calc_pace_adjusted_rvol(curr_vol, avg_v10, item.get("rvol_fv"), scode, ny_now=dt_ny)
        flt_hint = item.get("float_num") or FLOAT_CACHE.get(sym)
        mc_hint_ai = get_live_market_cap(sym, price, fallback_mcap=item.get("marketCap"))
        if (flt_hint is None or flt_hint <= 0) and mc_hint_ai and 0 < mc_hint_ai <= 80_000_000 and price > 0:
            flt_hint = mc_hint_ai / price
            cache_real_float(sym, flt_hint, is_confirmed_free_float=False)

        vel_row = record_and_calc_tape_velocity(
            sym, price, curr_vol, float_num=flt_hint,
            sess_code=scode, ny_today_str=ny_today_str
        )
        v1_row = float(vel_row.get("vel_1m_pct") or 0.0)
        v3_row = float(vel_row.get("vel_3m_pct") or 0.0)
        vign_row = bool(vel_row.get("is_velocity_ignition"))

        if AI_MIN_PRICE <= price <= AI_MAX_PRICE and day_chg >= 2.0:
            universe_snapshot_rows.append({
                "symbol": sym,
                "exchange": normalize_exchange(item.get("exchangeShortName"), symbol=sym),
                "price": price,
                "change_pct": round(day_chg, 2),
                "volume": format_shares(curr_vol),
                "dollar_vol": round(dvol),
                "rvol": round(rv, 2),
                "float": format_shares(flt_hint) if flt_hint else "—",
                "float_vel_1m_pct": v1_row,
                "float_vel_3m_pct": v3_row,
            })

        if sym in closed_today_ai or sym in kept_syms:
            continue
        if price < AI_MIN_PRICE or price > AI_MAX_PRICE:
            decision_ledger[sym] = f"❌ السعر ${price} خارج النطاق (${AI_MIN_PRICE}-${AI_MAX_PRICE})"
            reason_code_ledger[sym] = "price_out_of_range"
            _bump_reject("price_out_of_range")
            continue
        if day_chg < 2.2 or day_chg > MAX_EXPLOSION_GAIN_PCT:
            decision_ledger[sym] = f"❌ التغير {day_chg:+.1f}% خارج نطاق (+2.2%..+{MAX_EXPLOSION_GAIN_PCT:.0f}%)"
            reason_code_ledger[sym] = "gain_out_of_range"
            _bump_reject("gain_out_of_range")
            continue

        funnel_counts["in_price_and_gain_window"] += 1

        eff_min_dv = calc_float_scaled_min_dvol(min_dv, flt_hint, price, scode, has_vel_ign=vign_row)
        eff_min_rv = (1.6 if vign_row else min_rv_gate)
        if dvol < eff_min_dv:
            decision_ledger[sym] = f"❌ سيولة دولارية منخفضة (${dvol:,.0f} < ${eff_min_dv:,.0f})"
            reason_code_ledger[sym] = "low_dollar_vol"
            _bump_reject("low_dollar_vol")
            continue
        if rv < eff_min_rv:
            decision_ledger[sym] = f"❌ سيولة نسبية ضعيفة (RVOL {rv:.1f}x < {eff_min_rv}x)"
            reason_code_ledger[sym] = "low_rvol"
            _bump_reject("low_rvol")
            continue

        if flt_hint and sym.upper() in REAL_FLOAT_CONFIRMED and flt_hint > AI_MAX_FLOAT:
            decision_ledger[sym] = f"❌ فلوت مرتفع ({format_shares(flt_hint)} > {format_shares(AI_MAX_FLOAT)})"
            reason_code_ledger[sym] = "float_missing_or_high"
            _bump_reject("float_missing_or_high")
            continue

        funnel_counts["passed_liquidity_and_rvol"] += 1
        flt_boost = 18.0 if (flt_hint and flt_hint <= 4_500_000) else (12.0 if (flt_hint and flt_hint <= 12_000_000) else 4.0)
        rot_boost = min((curr_vol / flt_hint) * 16.0, 20.0) if (flt_hint and flt_hint > 0) else 0.0
        vel_boost = 16.0 if vign_row else min(v3_row * 5.0, 12.0)
        px_sweet_boost = 8.0 if (0.35 <= price <= 1.60) else 3.5
        early_pref = 12.0 if (3.0 <= day_chg <= 22.0) else (9.0 if day_chg <= 60.0 else 6.0)
        burst_15m_b = 10.0 if (item.get("tv_15m_burst") or item.get("unusual_vol_signal")) else 0.0
        rank_hint = flt_boost + rot_boost + vel_boost + px_sweet_boost + early_pref + burst_15m_b + min(rv, 15.0) * 2.8 + min(dvol / 250_000.0, 18.0)
        pre_shortlist.append((rank_hint, sym, item, price, prev_close, day_chg, curr_vol, rv, df))

    pre_shortlist.sort(key=lambda x: x[0], reverse=True)
    ai_top_slice = pre_shortlist[:42]
    for _, skipped_sym, *_ in pre_shortlist[42:]:
        decision_ledger[skipped_sym] = "⏳ خارج أفضل 42 مرشحاً في الترتيب الأولي للسيولة والفلوت"
        reason_code_ledger[skipped_sym] = "outside_top42_rank"
        _bump_reject("outside_top42_rank")

    funnel_counts["ai_shortlist_evaluated"] = len(ai_top_slice)
    if ai_top_slice:
        ai_syms_b = [x[1] for x in ai_top_slice]
        prefetch_batch_floats(ai_syms_b)
        prefetch_news_and_sec_parallel(ai_syms_b, skip_sec_syms=IPO_TODAY_SYMS)
        prefetch_batch_5m_bars(ai_syms_b, yf_period="2d")
        if scode != "closed":
            fetch_tv_live_crowd_metrics(ai_syms_b)
            fetch_batch_1m_crowd_bars(ai_syms_b)

    ai_qualified = []
    rejected_candidates_meta = []
    for rank_h, sym, item, price, prev_close, day_chg, curr_vol, rv, df in ai_top_slice:
        audit_info = {
            "symbol": sym,
            "exchange": normalize_exchange(item.get("exchangeShortName"), symbol=sym),
            "price": price,
            "change_pct": round(day_chg, 2),
            "rvol": round(rv, 2),
            "rank_hint": round(rank_h, 1)
        }
        try:
            cand = evaluate_ai_second_wave_candidate(sym, item, price, prev_close, day_chg, curr_vol, rv, df, session, audit_out=audit_info)
            if cand:
                cand["exchange"] = normalize_exchange(cand.get("exchange"), symbol=sym)
                ai_qualified.append(cand)
                reason_code_ledger[sym] = "QUALIFIED"
                score_ledger[sym] = float(cand.get("score") or 0.0)
                decision_ledger[sym] = f"✅ مؤهل ({cand.get('trigger_mode')} • درجة {cand.get('score')})"
            else:
                r_code = audit_info.get("reason_code") or "unqualified"
                r_det = audit_info.get("reason_detail") or r_code
                reason_code_ledger[sym] = r_code
                if audit_info.get("score") is not None:
                    score_ledger[sym] = float(audit_info["score"])
                _bump_reject(r_code)
                decision_ledger[sym] = f"❌ {r_det}"
                rejected_candidates_meta.append(audit_info)
        except Exception as e:
            print(f"[GEMINI SNIPER v6.8] Eval error ({sym}): {e}")
            _bump_reject("eval_exception")
            decision_ledger[sym] = f"⚠️ خطأ فحص فرعي: {e}"
            continue

    rejected_candidates_meta.sort(
        key=lambda x: (float(x.get("score") or 0.0), float(x.get("rank_hint") or 0.0)),
        reverse=True
    )
    for rm in rejected_candidates_meta[:5]:
        near_misses.append({
            "symbol": rm["symbol"],
            "exchange": normalize_exchange(rm.get("exchange"), symbol=rm["symbol"]),
            "price": rm["price"],
            "change_pct": rm["change_pct"],
            "rvol": rm["rvol"],
            "score": rm.get("score"),
            "reason_code": rm.get("reason_code"),
            "block_reason": rm.get("reason_detail")
        })

    ai_qualified.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
    funnel_counts["qualified_count"] = len(ai_qualified)

    # التدوير الذكي المشروط لقناص جيميناي (عند امتلاء المقاعد وتوفر سهم بارد >=20د وصاروخ A+ يتفوق بـ +12 نقطة وقرب الـ VWAP)
    if (
        scode in ("pre", "regular")
        and remaining_bullets <= 0
        and ai_qualified
        and rotations_done_sess < AI_MAX_ROTATIONS_PER_SESSION
        and not is_dead_zone_for_new_intraday(scode, ny_mins_now, ny_dt=dt_ny)
    ):
        stag_ai_list = []
        for sym_o, h_o in open_today_ai.items():
            ok_st, mins_st = is_stagnant_open_trade(h_o, dt_ny=dt_ny)
            if ok_st:
                eff_old_sc = min(float(h_o.get("score") or 75.0) - 6.0, 76.0)
                stag_ai_list.append((eff_old_sc, float(h_o.get("change_pct") or 0.0), mins_st, h_o))
        if stag_ai_list:
            stag_ai_list.sort(key=lambda x: (x[0], x[1]))
            weak_eff_sc, weak_chg, weak_mins, h_weak = stag_ai_list[0]
            best_chal = ai_qualified[0]
            ok_rot_ai, diff_ai, dist_vw_ai = is_valid_aplus_rotation_challenger(best_chal, weak_eff_sc)
            if ok_rot_ai:
                w_sym = h_weak["symbol"]
                h_weak["closed"] = True
                h_weak["rotated_out"] = True
                h_weak["status"] = f"تدوير مقعد بارد لفرصة A+ ({best_chal['symbol']} • {weak_chg:+.1f}%)"
                kept_prev = [x for x in kept_prev if x.get("symbol") != w_sym]
                remaining_bullets = 1
                rotations_done_sess += 1
                funnel_counts["rotations_used_session"] = rotations_done_sess
                best_chal["_bypass_cooldown_rotation"] = True
                decision_ledger[w_sym] = f"🔄 أُخلي كسهم بارد بعد {int(round(weak_mins))}د ({weak_chg:+.1f}%) لصالح {best_chal['symbol']} (+{diff_ai:.1f} نقطة)"
                print(f"[GEMINI SMART ROTATION] Evicted stagnant {w_sym} ({weak_mins:.0f}m, {weak_chg:+.1f}%) -> {best_chal['symbol']} (A+ {best_chal['score']}, +{diff_ai:.1f} pts)")

    cap_now = max_open_slots
    slots_for_new = cap_now if scode == "closed" else min(remaining_bullets, max(0, cap_now - len(kept_prev)))
    chosen_new = ai_qualified[:slots_for_new]
    chosen_new_syms = {x["symbol"] for x in chosen_new}
    for extra_q in ai_qualified[slots_for_new:]:
        decision_ledger[extra_q["symbol"]] = f"⏳ مؤهل بدرجة {extra_q.get('score')} (المقاعد مشغولة بصفقات حية)"

    combined_ai = kept_prev + chosen_new
    combined_ai.sort(key=lambda x: (1 if x.get("locked_open_seat") else 0, float(x.get("score") or 0.0)), reverse=True)
    final_ai = translate_stock_news(combined_ai[:cap_now])
    for s_f in final_ai:
        if s_f["symbol"] in chosen_new_syms:
            decision_ledger[s_f["symbol"]] = f"✅ مختار الآن ({s_f.get('trigger_mode')} • درجة {s_f.get('score')})"

    funnel_counts["selected_count"] = len(final_ai)
    _LAST_GEMINI_REFERENCE = {
        "engine_version": "Gemini Triple-Sniper v6.8",
        "funnel": funnel_counts,
        "decision_ledger": decision_ledger,
        "reason_code_ledger": reason_code_ledger,
        "score_ledger": score_ledger,
        "universe_rows": universe_snapshot_rows,
        "near_misses": near_misses
    }
    print(f"[GEMINI SNIPER v6.8] Selected {len(final_ai)} elite picks (Qualified: {len(ai_qualified)} | Shortlist: {len(ai_top_slice)} | Open seats before: {remaining_bullets})")
    return final_ai



def _append_jsonl_safe(filepath, record_obj):
    try:
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(json.dumps(record_obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    except Exception as e:
        print(f"[TELEMETRY JSONL] Write skipped ({filepath}): {e}")


def update_candidate_outcome_telemetry(session, user_stocks, ai_stocks, history, ai_history, ny_today_str, now_ts=None, price_lookup_override=None):
    """
    محرك القياس العلمي للميزة الحقيقية (v6.8 — Claude Point #1):
    1) يحفظ كل المرشحين (المختارين في مساراتك، المختارين في جيميناي، المرفوضين مع رمز الفلتر، ومرجع أعلى RVOL البسيط) في logs/candidates_YYYY-MM-DD.jsonl.
    2) يقيس عائد كل سهم بعد 15 و30 و60 دقيقة من لحظة رصده (بما في ذلك سحب أسعار الأسهم المرفوضة التي خرجت من قائمة الرابحين لمنع انحياز البقاء).
    3) يبني ملخص edge_telemetry الحي لعرضه في تبويب «مرجع جيميناي» ومقارنة فئات الدرجة (75-80 / 80-85 / 85+).
    """
    os.makedirs(LOGS_DIR, exist_ok=True)
    scode = session.get("code", "regular")
    t_now = int(now_ts if now_ts is not None else time.time())
    ksa_str = now_ksa().strftime("%I:%M:%S %p")

    outcomes_path = os.path.join(LOGS_DIR, f"outcomes_{ny_today_str}.json")
    jsonl_path = os.path.join(LOGS_DIR, f"candidates_{ny_today_str}.jsonl")

    state = {}
    if os.path.exists(outcomes_path):
        try:
            with open(outcomes_path, "r", encoding="utf-8") as f:
                loaded_st = json.load(f)
            if isinstance(loaded_st, dict):
                state = loaded_st
        except Exception:
            state = {}

    ref_raw = _LAST_GEMINI_REFERENCE or {}
    u_rows = list(ref_raw.get("universe_rows") or [])
    reason_map = ref_raw.get("reason_code_ledger") or {}
    ai_score_map = ref_raw.get("score_ledger") or {}
    dec_map = ref_raw.get("decision_ledger") or {}

    user_sel_map = {s["symbol"]: s for s in (user_stocks or []) if s.get("symbol")}
    ai_sel_map = {s["symbol"]: s for s in (ai_stocks or []) if s.get("symbol")}
    user_pool_map = {s["symbol"]: s for s in (_LAST_USER_QUALIFIED_POOL or []) if s.get("symbol")}

    live_px_map = {}
    if isinstance(price_lookup_override, dict):
        for k_p, v_p in price_lookup_override.items():
            pv = parse_num(v_p)
            if pv and pv > 0:
                live_px_map[str(k_p).upper()] = float(pv)
    else:
        ext_snap = _LAST_UNIVERSE_CTX.get("ext_snap") or {}
        valid_items = _LAST_UNIVERSE_CTX.get("valid_items") or {}
        for k_p, q_obj in ext_snap.items():
            if q_obj.get("price") and q_obj.get("rt_verified", True):
                live_px_map[k_p.upper()] = float(q_obj["price"])
        for row in u_rows:
            if row.get("symbol") and row.get("price") and row["symbol"].upper() not in live_px_map:
                live_px_map[row["symbol"].upper()] = float(row["price"])
        for s_obj in list(user_stocks or []) + list(ai_stocks or []):
            if s_obj.get("symbol") and s_obj.get("price"):
                live_px_map[s_obj["symbol"].upper()] = float(s_obj["price"])
        for k_p, it in valid_items.items():
            if k_p.upper() not in live_px_map and it.get("rt_confirmed") and it.get("live_price"):
                live_px_map[k_p.upper()] = float(it["live_price"])

    naive_top_sym = None
    if scode != "closed" and u_rows:
        eligible_naive = [r for r in u_rows if float(r.get("dollar_vol") or 0) >= 55_000 and float(r.get("change_pct") or 0) >= 2.2]
        if eligible_naive:
            eligible_naive.sort(key=lambda r: (float(r.get("rvol") or 0.0), float(r.get("dollar_vol") or 0.0)), reverse=True)
            naive_top_sym = eligible_naive[0]["symbol"]

    if scode != "closed":
        candidates_to_log = {}
        for r in u_rows:
            candidates_to_log[r["symbol"]] = dict(r)
        for sym_u, s_u in user_sel_map.items():
            candidates_to_log.setdefault(sym_u, {
                "symbol": sym_u, "price": s_u.get("price"), "change_pct": s_u.get("day_change_pct", 0.0),
                "rvol": parse_num(s_u.get("rvol")) or 1.0, "dollar_vol": s_u.get("dollar_vol", 0), "float": s_u.get("float", "—")
            })
        for sym_a, s_a in ai_sel_map.items():
            candidates_to_log.setdefault(sym_a, {
                "symbol": sym_a, "price": s_a.get("price"), "change_pct": s_a.get("day_change_pct", 0.0),
                "rvol": parse_num(s_a.get("rvol")) or 1.0, "dollar_vol": s_a.get("dollar_vol", 0), "float": s_a.get("float", "—")
            })

        for sym, info in candidates_to_log.items():
            px0 = parse_num(live_px_map.get(sym) or info.get("price"))
            if not px0 or px0 <= 0:
                continue
            rec_key = f"{sym}:{scode}"
            u_card = user_sel_map.get(sym) or user_pool_map.get(sym)
            a_card = ai_sel_map.get(sym)
            is_u_sel = sym in user_sel_map
            is_a_sel = sym in ai_sel_map
            is_naive = (sym == naive_top_sym)
            r_code = "QUALIFIED" if is_a_sel else (reason_map.get(sym) or "")
            best_sc = max(
                float((u_card or {}).get("score") or 0.0),
                float((a_card or {}).get("score") or 0.0),
                float(ai_score_map.get(sym) or 0.0),
            )

            if rec_key not in state:
                entry_rec = {
                    "key": rec_key,
                    "symbol": sym,
                    "ny_date": ny_today_str,
                    "session": scode,
                    "t0_ts": t_now,
                    "t0_ksa": ksa_str,
                    "t0_price": round_px(px0),
                    "t0_change_pct": round(float(info.get("change_pct") or 0.0), 2),
                    "t0_rvol": round(float(info.get("rvol") or 0.0), 2),
                    "t0_dollar_vol": round(float(info.get("dollar_vol") or 0.0)),
                    "float": info.get("float") or "—",
                    "user_selected": is_u_sel,
                    "user_track": (user_sel_map[sym].get("track") if is_u_sel else None),
                    "gemini_selected": is_a_sel,
                    "gemini_mode": (ai_sel_map[sym].get("trigger_mode") if is_a_sel else None),
                    "is_naive_top_rvol": is_naive,
                    "score": round(best_sc, 1) if best_sc > 0 else None,
                    "reject_reason": (None if (is_u_sel or is_a_sel) else (r_code or "not_selected")),
                    "decision_text": dec_map.get(sym) or ("✅ مختار مساراتك" if is_u_sel else "—"),
                    "ret_15m": None,
                    "ret_30m": None,
                    "ret_60m": None,
                    "max_fwd_pct": 0.0,
                    "min_fwd_pct": 0.0,
                }
                state[rec_key] = entry_rec
                _append_jsonl_safe(jsonl_path, dict(entry_rec, event="candidate_t0"))
            else:
                ex_r = state[rec_key]
                if is_u_sel and not ex_r.get("user_selected"):
                    ex_r["user_selected"] = True
                    ex_r["user_track"] = user_sel_map[sym].get("track")
                    ex_r["reject_reason"] = None
                if is_a_sel and not ex_r.get("gemini_selected"):
                    ex_r["gemini_selected"] = True
                    ex_r["gemini_mode"] = ai_sel_map[sym].get("trigger_mode")
                    ex_r["reject_reason"] = None
                if is_naive:
                    ex_r["is_naive_top_rvol"] = True
                if best_sc > float(ex_r.get("score") or 0.0):
                    ex_r["score"] = round(best_sc, 1)
                if not ex_r.get("user_selected") and not ex_r.get("gemini_selected") and r_code and ex_r.get("reject_reason") in (None, "not_selected", "outside_top42_rank"):
                    ex_r["reject_reason"] = r_code

    if scode != "closed" and price_lookup_override is None:
        due_missing_syms = []
        for rec in state.values():
            if rec.get("session") != scode:
                continue
            sym_m = rec["symbol"]
            if sym_m in live_px_map:
                continue
            el_s = t_now - int(rec.get("t0_ts") or t_now)
            if (
                (900 <= el_s <= 3300 and rec.get("ret_15m") is None)
                or (1800 <= el_s <= 4500 and rec.get("ret_30m") is None)
                or (3600 <= el_s <= 6600 and rec.get("ret_60m") is None)
            ):
                due_missing_syms.append(sym_m)
        if due_missing_syms:
            due_batch = list(dict.fromkeys(due_missing_syms))[:50]
            if FINVIZ_KEY:
                for k_q, v_q in fetch_finviz_batch_quotes(due_batch, session_code=scode, allow_reg_fallback=(scode == "regular")).items():
                    if v_q.get("price"):
                        live_px_map[k_q.upper()] = float(v_q["price"])
            still_miss = [s_d for s_d in due_batch if s_d not in live_px_map]
            if still_miss:
                for k_q, v_q in fetch_tv_batch_extended_quotes(still_miss, scode, allow_reg_fallback=False).items():
                    if v_q.get("price"):
                        live_px_map[k_q.upper()] = float(v_q["price"])

    for rec in state.values():
        sym_r = rec["symbol"]
        px_now = live_px_map.get(sym_r)
        t0_px = float(rec.get("t0_price") or 0.0)
        if not px_now or px_now <= 0 or t0_px <= 0:
            continue
        el_s = t_now - int(rec.get("t0_ts") or t_now)
        if el_s < 20:
            continue
        ret_now = round(((px_now - t0_px) / t0_px) * 100.0, 2)
        rec["max_fwd_pct"] = round(max(float(rec.get("max_fwd_pct") or 0.0), ret_now), 2)
        rec["min_fwd_pct"] = round(min(float(rec.get("min_fwd_pct") or 0.0), ret_now), 2)
        rec["latest_fwd_pct"] = ret_now

        for h_sec, field_k in ((900, "ret_15m"), (1800, "ret_30m"), (3600, "ret_60m")):
            if rec.get(field_k) is None and h_sec <= el_s <= (h_sec + 2700):
                rec[field_k] = ret_now
                _append_jsonl_safe(jsonl_path, {
                    "event": field_k,
                    "ts": t_now,
                    "ksa": ksa_str,
                    "symbol": sym_r,
                    "session": rec.get("session"),
                    "t0_price": t0_px,
                    "now_price": round_px(px_now),
                    "ret_pct": ret_now,
                    "user_selected": rec.get("user_selected"),
                    "gemini_selected": rec.get("gemini_selected"),
                    "reject_reason": rec.get("reject_reason"),
                })

    if state:
        try:
            atomic_write_json(outcomes_path, state, make_backup=False)
        except Exception as e:
            print(f"[TELEMETRY SAVE] Warning: {e}")

    def _summarize_cohort(label_ar, items):
        r15 = [float(x["ret_15m"]) for x in items if x.get("ret_15m") is not None]
        r30 = [float(x["ret_30m"]) for x in items if x.get("ret_30m") is not None]
        r60 = [float(x["ret_60m"]) for x in items if x.get("ret_60m") is not None]
        return {
            "cohort": label_ar,
            "count": len(items),
            "n_15m": len(r15),
            "avg_15m": round(sum(r15) / len(r15), 2) if r15 else None,
            "n_30m": len(r30),
            "avg_30m": round(sum(r30) / len(r30), 2) if r30 else None,
            "n_60m": len(r60),
            "avg_60m": round(sum(r60) / len(r60), 2) if r60 else None,
        }

    all_recs = list(state.values())
    u_sel_recs = [r for r in all_recs if r.get("user_selected")]
    a_sel_recs = [r for r in all_recs if r.get("gemini_selected")]
    naive_recs = [r for r in all_recs if r.get("is_naive_top_rvol")]
    rej_recs = [r for r in all_recs if not r.get("user_selected") and not r.get("gemini_selected")]

    cohorts_summary = [
        _summarize_cohort("🎯 مختارات مساراتك", u_sel_recs),
        _summarize_cohort("🤖 مختارات قناص جيميناي", a_sel_recs),
        _summarize_cohort("⚡ مرجع أعلى RVOL البسيط", naive_recs),
        _summarize_cohort("🛡️ المرفوضون بالفلاتر", rej_recs),
    ]

    all_closed_trades = [
        h for h in (list(history or []) + list(ai_history or []))
        if h.get("closed") and h.get("engine_version") in ACCEPTED_ACCT_VERSIONS
    ]
    score_buckets = []
    for b_lbl, lo_s, hi_s in (("75 – 79.9 (A أساسي)", 75.0, 80.0), ("80 – 84.9 (A قوي)", 80.0, 85.0), ("85+ (درجة النخبة A+)", 85.0, 101.0)):
        b_trades = [h for h in all_closed_trades if lo_s <= float(h.get("score") or 0.0) < hi_s]
        b_wins = sum(1 for h in b_trades if float(h.get("change_pct") or 0.0) > 0)
        b_avg_tr = round(sum(float(h.get("change_pct") or 0.0) for h in b_trades) / len(b_trades), 2) if b_trades else None
        b_win_rate = round((b_wins / len(b_trades)) * 100.0, 1) if b_trades else None

        b_fwd = [float(r["ret_30m"]) for r in all_recs if r.get("score") is not None and lo_s <= float(r["score"]) < hi_s and r.get("ret_30m") is not None]
        score_buckets.append({
            "bucket": b_lbl,
            "closed_trades": len(b_trades),
            "win_rate_pct": b_win_rate,
            "avg_trade_pct": b_avg_tr,
            "fwd_30m_n": len(b_fwd),
            "avg_30m_pct": round(sum(b_fwd) / len(b_fwd), 2) if b_fwd else None,
        })

    by_reason = {}
    for r in rej_recs:
        rc = r.get("reject_reason") or "not_selected"
        if rc in ("outside_top42_rank", "not_selected"):
            continue
        by_reason.setdefault(rc, []).append(r)

    filter_audit = []
    for rc, items_rc in sorted(by_reason.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]:
        r30 = [float(x["ret_30m"]) for x in items_rc if x.get("ret_30m") is not None]
        r60 = [float(x["ret_60m"]) for x in items_rc if x.get("ret_60m") is not None]
        eval_pool = r30 if r30 else [float(x["latest_fwd_pct"]) for x in items_rc if x.get("latest_fwd_pct") is not None]
        saved_n = sum(1 for v in eval_pool if v <= 0.0)
        filter_audit.append({
            "reason_code": rc,
            "rejected_count": len(items_rc),
            "n_30m": len(r30),
            "avg_30m_pct": round(sum(r30) / len(r30), 2) if r30 else None,
            "n_60m": len(r60),
            "avg_60m_pct": round(sum(r60) / len(r60), 2) if r60 else None,
            "saved_from_drop_pct": round((saved_n / len(eval_pool)) * 100.0, 1) if eval_pool else None,
        })

    return {
        "log_file": jsonl_path,
        "total_tracked_today": len(all_recs),
        "naive_top_rvol_now": naive_top_sym,
        "cohorts": cohorts_summary,
        "score_buckets": score_buckets,
        "filter_audit": filter_audit,
    }


def build_gemini_reference_report(session, user_stocks, ai_stocks, updated_str, edge_telemetry=None):
    """بناء سجل مرجعي وتشخيصي متكامل في data.json ليرجع له جيميناي والمستخدم لتقييم دقة الالتقاط مقابل السوق الفعلي"""
    ref_raw = _LAST_GEMINI_REFERENCE or {}
    ledger = ref_raw.get("decision_ledger") or {}
    u_rows = list(ref_raw.get("universe_rows") or [])
    u_rows.sort(key=lambda r: (float(r.get("change_pct") or 0.0), float(r.get("dollar_vol") or 0.0)), reverse=True)

    user_map = {s["symbol"]: f"✅ مختار ({s.get('track')} • {s.get('score')})" for s in (user_stocks or []) if s.get("symbol")}
    ai_map = {s["symbol"]: f"✅ مختار ({s.get('trigger_mode', 'gemini')} • {s.get('score')})" for s in (ai_stocks or []) if s.get("symbol")}

    market_benchmark = []
    for row in u_rows[:12]:
        sym = row["symbol"]
        market_benchmark.append({
            "symbol": sym,
            "exchange": normalize_exchange(row.get("exchange"), symbol=sym),
            "price": row["price"],
            "change_pct": row["change_pct"],
            "volume": row["volume"],
            "dollar_vol": row["dollar_vol"],
            "rvol": row["rvol"],
            "float": row["float"],
            "float_vel_1m_pct": row.get("float_vel_1m_pct", 0.0),
            "float_vel_3m_pct": row.get("float_vel_3m_pct", 0.0),
            "user_radar_decision": user_map.get(sym, "— غير مختار"),
            "gemini_decision": ai_map.get(sym) or ledger.get(sym, "— لم يمر بقائمة الفحص")
        })

    return {
        "engine_version": ref_raw.get("engine_version", "Gemini Triple-Sniper v6.8"),
        "updated_at": updated_str,
        "session_code": session.get("code", "regular"),
        "calibration_meta": {
            "price_window": f"${AI_MIN_PRICE:.2f} - ${AI_MAX_PRICE:.2f}",
            "confirmed_float_max": format_shares(AI_MAX_FLOAT),
            "unconfirmed_float_max": format_shares(AI_MAX_FLOAT_UNCONFIRMED),
            "ai_base_score": AI_BASE_SCORE,
            "ai_min_score_reg": AI_MIN_SCORE,
            "ai_min_score_pre": MIN_SELECT_SCORE_PRE,
            "crowd_5m_dvol_reg": MIN_5M_CROWD_DVOL_REG_MOM,
            "crowd_15m_dvol_reg": MIN_15M_PULSE_DVOL_REG_MOM,
            "batch_5m_prefetched_tickers": len(_YF_BATCH_5M_PREFETCH),
            "indexed_floats_count": len(FLOAT_CACHE),
            "confirmed_floats_count": len(REAL_FLOAT_CONFIRMED),
            "tape_ring_tracked_tickers": len(TAPE_RING_BUFFER),
            "daily_bars_cached_tickers": len(_DAILY_DF_MEM_CACHE),
            "feeds_configured": {
                "finviz_elite": bool(FINVIZ_KEY),
                "polygon_starter": bool(POLYGON_KEY),
                "tradingview_connected": bool(_TV_RUNTIME_STATUS.get("ok")),
                "tradingview_modes": sorted(_TV_RUNTIME_STATUS.get("modes") or [])
            }
        },
        "source_health": get_source_health_summary(),
        "edge_telemetry": edge_telemetry or {},
        "funnel": ref_raw.get("funnel") or {},
        "market_benchmark": market_benchmark,
        "near_misses": ref_raw.get("near_misses") or []
    }


def run_scan_cycle(include_slow_tabs=True, prev_data_override=None):
    """تشغيل دورة مسح كاملة وفق قواعد الحصص المرنة وسُلّم الأرقام الكبيرة ومراقبة الطروحات اللحظية"""
    _INTRADAY_5M_CACHE.clear()
    _YF_BATCH_5M_PREFETCH.clear()
    _INTRADAY_1M_CACHE.clear()
    _TV_CROWD_METRICS_CACHE.clear()
    _LAST_UNIVERSE_CTX.clear()
    _LAST_GEMINI_REFERENCE.clear()
    _LAST_USER_QUALIFIED_POOL.clear()
    _CYCLE_VELOCITY_CACHE.clear()
    _NEWS_CYCLE_CACHE.clear()
    _TV_RUNTIME_STATUS["ok"] = False
    _TV_RUNTIME_STATUS["modes"] = set()
    reset_source_health()
    load_daily_cache()
    prune_expired_caches()
    t_ksa = now_ksa()
    today_str = t_ksa.strftime("%Y-%m-%d")
    session = get_market_session()
    if session["code"] != "closed":
        # QQQ/IWM تحت SMA20 يرفع درجة القبول ويقلل المقاعد لمسارات المستخدم
        session = _filters_v6().apply_market_regime(session)
    live_tag = " • بث لحظي ⚡" if not include_slow_tabs else ""
    updated_str = f"{t_ksa.strftime('%Y-%m-%d | %I:%M:%S %p')} بتوقيت السعودية ({session['label']}{live_tag})"

    old_data = prev_data_override if isinstance(prev_data_override, dict) else load_existing_data()
    ny_today_str = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    old_ny_date = old_data.get("ny_date") or old_data.get("date")

    challenge_started_ts = old_data.get("challenge_started_ts")
    challenge_started_at = old_data.get("challenge_started_at")
    if not challenge_started_ts or old_data.get("acct_engine_version") not in ACCEPTED_ACCT_VERSIONS:
        challenge_started_ts = int(datetime.now(timezone.utc).timestamp()) - 10
        challenge_started_at = f"{t_ksa.strftime('%Y-%m-%d | %I:%M %p')} بتوقيت السعودية (بداية محاسبة {CURRENT_ACCT_VERSION} النظيفة)"

    ny_now_cycle = datetime.now(NY_TZ)
    ny_mins_cycle = ny_now_cycle.hour * 60 + ny_now_cycle.minute
    is_pre_launch_window = (ny_today_str < PERF_START_DATE) or (ny_today_str == PERF_START_DATE and ny_mins_cycle < 240)

    history = [] if is_pre_launch_window else update_history(old_data.get("history", []), [], today_str, session["code"])
    ai_history = [] if is_pre_launch_window else update_ai_history(old_data.get("ai_history", []), [], today_str, session["code"])

    if is_pre_launch_window or session["code"] == "closed":
        # السوق مغلق أو قبل انطلاقة الاثنين 2026-12-21 (12:00 ظهراً بتوقيت السعودية): عدم عرض أي أسهم قديمة من الأسبوع الماضي
        TODAY_IPO_WATCH_LIST.clear()
        stocks = []
        ai_stocks = []
        upgrade_alerts = []
        _LAST_GEMINI_REFERENCE.update({
            "engine_version": "Gemini Triple-Sniper v6.8",
            "funnel": {
                "universe_total": 0,
                "in_price_and_gain_window": 0,
                "passed_liquidity_and_rvol": 0,
                "ai_shortlist_evaluated": 0,
                "qualified_count": 0,
                "selected_count": 0,
                "open_seats_before_scan": 0,
                "rotations_used_session": 0,
                "rejected_by_reason": {}
            },
            "decision_ledger": {},
            "reason_code_ledger": {},
            "score_ledger": {},
            "universe_rows": [],
            "near_misses": []
        })
    else:
        closed_today_syms = {
            h["symbol"] for h in history
            if h.get("closed") and (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
        }

        prev_stocks = []
        incumbent_syms = set()
        if old_ny_date == ny_today_str:
            for x in old_data.get("stocks", []):
                sym = x.get("symbol")
                if not sym or sym in closed_today_syms:
                    continue
                if x.get("base_track"):   # بطاقة VCP: نعيدها لمسارها الداخلي
                    x = {**x, "track": x["base_track"]}
                    x.pop("base_track")
                    x.pop("track_label", None)
                if x.get("track") == "pivot" and session.get("max_pivot", 0) <= 0:
                    continue
                if x.get("track") in ("momentum", "spark") and x.get("session") != session["code"]:
                    continue
                prev_stocks.append(x)
                incumbent_syms.add(sym)
            for h_open in history:
                sym_o = h_open.get("symbol")
                if (
                    sym_o
                    and not h_open.get("closed")
                    and (h_open.get("ny_date") == ny_today_str or h_open.get("date") == today_str)
                    and sym_o not in incumbent_syms
                    and sym_o not in closed_today_syms
                ):
                    if h_open.get("track") == "pivot" and session.get("max_pivot", 0) <= 0:
                        continue
                    if not _is_classic_pivot(h_open) and h_open.get("session") != session["code"]:
                        continue
                    incumbent_syms.add(sym_o)

        new_stocks = [
            s for s in fetch_candidates(session, incumbent_syms=incumbent_syms, history=history)
            if s["symbol"] not in closed_today_syms
        ]

        if prev_stocks:
            stocks = merge_daily_stocks(prev_stocks, new_stocks, session, incumbent_syms=incumbent_syms)
        else:
            stocks = new_stocks

        valid_final = [s for s in stocks if s["symbol"] not in closed_today_syms]
        stocks = pin_user_open_seats_and_fill(valid_final, prev_stocks, history, session, ny_today_str)
        stocks = translate_stock_news(stocks)
        history = register_new_signals(history, stocks, today_str, session["code"])
        stocks = sync_cards_with_open_history(stocks, history)
        daily_ctx_df = _LAST_UNIVERSE_CTX.get("batch_df")
        stocks = enrich_final_cards_advisories(stocks, history, session, batch_df_daily=daily_ctx_df)
        upgrade_alerts = build_user_upgrade_bench_alerts(_LAST_USER_QUALIFIED_POOL, history, session, ny_today_str)

        prev_ai_stocks = old_data.get("ai_stocks", []) if old_ny_date == ny_today_str else []
        ai_stocks = fetch_ai_challenger_picks(session, prev_ai_stocks, ai_history, ny_today_str)
        ai_history = register_ai_signals(ai_history, ai_stocks, today_str, session["code"])
        ai_stocks = sync_cards_with_open_history(ai_stocks, ai_history)
        ai_stocks = enrich_final_cards_advisories(ai_stocks, ai_history, session, batch_df_daily=daily_ctx_df)
        attach_capital_plan(stocks)
        attach_capital_plan(ai_stocks)

    if is_pre_launch_window:
        market_pulse = {"updated_at": t_ksa.strftime("%I:%M:%S %p"), "session_code": "closed", "source": "بانتظار افتتاح الاثنين 2026-12-21", "bullish": [], "bearish": [], "heatmap": []}
    else:
        try:
            market_pulse = fetch_live_market_pulse(session)
        except Exception as e:
            print(f"[MARKET PULSE] Error: {e}")
            market_pulse = old_data.get("market_pulse") or {"bullish": [], "bearish": [], "heatmap": []}

    if include_slow_tabs or not old_data.get("news"):
        news = fetch_market_news()
        ipos = fetch_nasdaq_ipos()
        earnings = fetch_earnings_calendar()
    else:
        news = old_data.get("news", [])
        ipos = old_data.get("ipos", [])
        earnings = old_data.get("earnings", [])

    stops_today_u = sum(
        1 for h in history
        if (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
        and h.get("session") == session["code"]
        and "الوقف" in str(h.get("status") or "")
    )

    edge_telemetry = {}
    try:
        edge_telemetry = update_candidate_outcome_telemetry(
            session, stocks, ai_stocks, history, ai_history, ny_today_str
        )
    except Exception as e:
        print(f"[EDGE TELEMETRY] Warning: {e}")

    show_vcp_as_pivot(stocks, history)
    liquid_wave2 = {}
    if _liquid_wave2 is not None:
        try:
            _liquid_wave2.launch_if_due(get_ny_market_schedule, session["code"])
            liquid_wave2 = _liquid_wave2.snapshot()
        except Exception as e:
            print(f"[LIQUID WAVE2] skipped: {type(e).__name__}: {e}")
    now_epoch_ts = int(datetime.now(timezone.utc).timestamp())
    src_health_now = get_source_health_summary()
    output = {
        "acct_engine_version": CURRENT_ACCT_VERSION,
        "radar_build": RADAR_BUILD,
        "slippage_config": dict(SLIPPAGE_MODEL_CONFIG),
        "date": today_str,
        "ny_date": ny_today_str,
        "updated_at": updated_str,
        "updated_ts": now_epoch_ts,
        "stale_warn_after_sec": STALE_DATA_WARN_SEC,
        "session_code": session["code"],
        "session": session["label"],
        "source_health": src_health_now,
        "circuit_breaker_aplus": bool(stops_today_u >= CIRCUIT_BREAKER_STOPS),
        "capital_shield": {} if _cap_shield is None else {
            "realized_today_usd": _cap_shield.realized_today_usd(history, ny_today_str),
            "daily_max_loss_usd": _cap_shield.DAILY_MAX_LOSS,
            "breaker_hit": _cap_shield.breaker_hit(history, ny_today_str),
        },
        "liquid_wave2": liquid_wave2,
        "small_cap_regime": {} if _regime_v68 is None else _regime_v68.get_current_regime(),
        "market_pulse": market_pulse,
        "challenge_started_ts": challenge_started_ts,
        "challenge_started_at": challenge_started_at,
        "watched_tickers": sorted(_get_watched_debut_symbols()),
        "ipo_watch": list(TODAY_IPO_WATCH_LIST),
        "upgrade_alerts": upgrade_alerts,
        "stocks": stocks,
        "history": history,
        "ai_stocks": ai_stocks,
        "ai_history": ai_history,
        "gemini_reference": build_gemini_reference_report(session, stocks, ai_stocks, updated_str, edge_telemetry=edge_telemetry),
        "news": news,
        "ipos": ipos,
        "earnings": earnings
    }
    atomic_write_json("data.json", output, make_backup=True)
    save_daily_cache()

    global _LAST_DAILY_ARCHIVE_TS
    if include_slow_tabs or (now_epoch_ts - _LAST_DAILY_ARCHIVE_TS) >= 900:
        try:
            os.makedirs(LOGS_DIR, exist_ok=True)
            atomic_write_json(os.path.join(LOGS_DIR, f"archive_{ny_today_str}.json"), output, make_backup=False)
            _LAST_DAILY_ARCHIVE_TS = now_epoch_ts
        except Exception as e:
            print(f"[DAILY ARCHIVE] Skipped: {e}")

    print(
        f"Saved ({today_str} - {session['label']}): {len(stocks)} user stocks, "
        f"{len(ai_stocks)} Gemini stocks, {len(TODAY_IPO_WATCH_LIST)} IPO watch, "
        f"{len(history)} user history, {len(ai_history)} Gemini history."
    )
    return output


def run_builtin_self_tests():
    """اختبارات ذاتية حتمية مدمجة (`python scanner.py --self-test`) لضمان عدم انكسار المحاسبة أو الرصد في أي صيانة قادمة"""
    lv = {
        "base": 1.00, "orig_stop": 0.94, "be_trigger": 1.07, "hw_trigger": 1.12, "hw_floor": 1.065,
        "t1": 1.20, "t1_floor": 1.14, "t2": 1.35, "t2_floor": 1.26, "t3": 1.60
    }
    # 1. اختبار انزلاق الفجوة الهابطة + MAE (min_pct)
    st1 = {"peak_price": 1.00, "trough_price": 1.00, "hit_t3": False, "hit_t2": False, "hit_t1": False, "hw_armed": False, "be_armed": False, "closed_reason": None, "exit_px": None}
    assert _step_price_bar(1.02, 1.22, 0.96, 1.20, lv, st1, allow_tier_arming=True) is False
    assert st1["hit_t1"] is True and st1["trough_price"] == 0.96
    assert _step_price_bar(0.80, 0.81, 0.79, 0.80, lv, st1, allow_tier_arming=True) is True
    assert st1["exit_px"] == 0.80 and st1["trough_price"] == 0.80

    # 2. اختبار عدم افتراض رفع وتنفيذ الوقف المتحرك داخل نفس الشمعة (+21% ثم +3%)
    st2 = {"peak_price": 1.00, "trough_price": 1.00, "hit_t3": False, "hit_t2": False, "hit_t1": False, "hw_armed": False, "be_armed": False, "closed_reason": None, "exit_px": None}
    assert _step_price_bar(1.00, 1.21, 1.01, 1.03, lv, st2, allow_tier_arming=True) is False
    assert _step_price_bar(1.03, 1.04, 1.02, 1.025, lv, st2, allow_tier_arming=True) is True
    assert st2["exit_px"] == 1.03

    # 3. اختبار عدم تلويث الحالة بالشمعة الجارية غير المكتملة
    st3 = {"peak_price": 1.00, "trough_price": 1.00, "hit_t3": False, "hit_t2": False, "hit_t1": False, "hw_armed": False, "be_armed": False, "closed_reason": None, "exit_px": None}
    assert _step_price_bar(1.00, 1.08, 0.985, 1.08, lv, st3, allow_tier_arming=False) is False
    assert st3["be_armed"] is False and st3["trough_price"] == 0.985
    # 4. التحقق الآلي من نصف يوم الخميس 24 ديسمبر 2026 وعطلة الجمعة 25 ديسمبر 2026
    s_thu_reg = get_market_session(datetime(2026, 12, 24, 12, 30, tzinfo=NY_TZ))
    s_thu_ah = get_market_session(datetime(2026, 12, 24, 13, 5, tzinfo=NY_TZ))
    s_thu_closed = get_market_session(datetime(2026, 12, 24, 17, 5, tzinfo=NY_TZ))
    s_fri_hol = get_market_session(datetime(2026, 12, 25, 11, 0, tzinfo=NY_TZ))
    assert s_thu_reg["code"] == "regular" and s_thu_reg["schedule"]["reg_close_mins"] == 780
    assert is_dead_zone_for_new_intraday("regular", 12 * 60 + 40, ny_dt=datetime(2026, 12, 24, 12, 40, tzinfo=NY_TZ)) is True
    assert s_thu_ah["code"] == "after" and s_thu_closed["code"] == "closed" and s_fri_hol["code"] == "closed"

    # 5. اختبارات التحصين: تطهير الأسرار، القيمة السوقية اللحظية، صلاحية TTL الفلوت/القطاع، ومصدر السبريد الموحد
    sample_leak = "GET https://api.polygon.io/v2/aggs?apiKey=MY_SECRET_KEY_123&auth=FV_999 https://api.telegram.org/bot1234567:ABCDEF1234567890_xyz/sendMessage"
    scrubbed = redact_secrets(sample_leak)
    assert "MY_SECRET_KEY_123" not in scrubbed and "FV_999" not in scrubbed and "ABCDEF1234567890_xyz" not in scrubbed

    cache_shares_outstanding("__TEST_SYM", 10_000_000, ts=1000.0)
    assert get_live_market_cap("__TEST_SYM", 2.50, now_t=1050.0) == 25_000_000.0
    assert get_live_market_cap("__TEST_SYM", 3.10, now_t=1050.0) == 31_000_000.0
    cache_real_float("__TEST_SYM", 4_000_000, is_confirmed_free_float=True, ts=1000.0)
    cache_sector_info("__TEST_SYM", sector="Technology", industry="Software", ts=1000.0)
    prune_expired_caches(now_t=1000.0 + FLOAT_TTL_SEC + 10.0)
    assert "__TEST_SYM" not in FLOAT_CACHE and get_cached_sector_info("__TEST_SYM", now_t=1000.0 + FLOAT_TTL_SEC + 10.0) is not None
    cache_real_float("__TEST_SYM", 4_000_000, is_confirmed_free_float=True)
    invalidate_dilution_caches("__TEST_SYM")
    assert "__TEST_SYM" not in FLOAT_CACHE and "__TEST_SYM" not in SHARES_OUT_CACHE
    SECTOR_CACHE.pop("__TEST_SYM", None)

    assert estimate_roundtrip_slippage_pct(0.75) == 1.6
    assert estimate_roundtrip_slippage_pct(2.00) == 0.9
    assert estimate_roundtrip_slippage_pct(4.20) == 0.5
    print("✅ [SELF-TEST] All v6.8 accounting, gap-slippage, MAE, Dec 24/25 schedule & hardening tests passed!")
    return True


def build_clean_slate_payload():
    """بناء ملف data.json مصفّر بالكامل لبداية أسبوع التداول الجديد (2026-12-21) بدون أي بقايا من الأسبوع الماضي"""
    t_ksa = now_ksa()
    today_str = t_ksa.strftime("%Y-%m-%d")
    ny_now = datetime.now(NY_TZ)
    ny_today_str = ny_now.strftime("%Y-%m-%d")
    session = get_market_session(ny_now)
    now_epoch_ts = int(datetime.now(timezone.utc).timestamp())
    updated_str = f"{t_ksa.strftime('%Y-%m-%d | %I:%M:%S %p')} بتوقيت السعودية ({session['label']} • سجل مصفّر لبداية الأسبوع)"

    _LAST_GEMINI_REFERENCE.clear()
    _LAST_GEMINI_REFERENCE.update({
        "engine_version": "Gemini Triple-Sniper v6.8",
        "funnel": {
            "universe_total": 0,
            "in_price_and_gain_window": 0,
            "passed_liquidity_and_rvol": 0,
            "ai_shortlist_evaluated": 0,
            "qualified_count": 0,
            "selected_count": 0,
            "open_seats_before_scan": 0,
            "rotations_used_session": 0,
            "rejected_by_reason": {}
        },
        "decision_ledger": {},
        "reason_code_ledger": {},
        "score_ledger": {},
        "universe_rows": [],
        "near_misses": []
    })
    reset_source_health()
    empty_edge = {
        "log_file": f"logs/candidates_{PERF_START_DATE}.jsonl",
        "total_tracked_today": 0,
        "naive_top_rvol_now": None,
        "cohorts": [],
        "score_buckets": [],
        "filter_audit": []
    }
    return {
        "acct_engine_version": CURRENT_ACCT_VERSION,
        "slippage_config": dict(SLIPPAGE_MODEL_CONFIG),
        "clean_reset_id": f"week_{PERF_START_DATE}",
        "date": today_str,
        "ny_date": ny_today_str,
        "updated_at": updated_str,
        "updated_ts": now_epoch_ts,
        "stale_warn_after_sec": STALE_DATA_WARN_SEC,
        "session_code": session["code"],
        "session": session["label"],
        "source_health": get_source_health_summary(),
        "circuit_breaker_aplus": False,
        "market_pulse": {
            "updated_at": t_ksa.strftime("%I:%M:%S %p"),
            "session_code": session["code"],
            "source": f"تم تصفير السجل — يبدأ الرصد الحي الاثنين {PERF_START_DATE} (12:00 ظهراً بتوقيت السعودية)",
            "bullish": [],
            "bearish": [],
            "heatmap": []
        },
        "challenge_started_ts": now_epoch_ts,
        "challenge_started_at": f"الاثنين {PERF_START_DATE} | 12:00 PM بتوقيت السعودية (انطلاقة {CURRENT_ACCT_VERSION} النظيفة)",
        "watched_tickers": [],
        "ipo_watch": [],
        "upgrade_alerts": [],
        "stocks": [],
        "history": [],
        "ai_stocks": [],
        "ai_history": [],
        "gemini_reference": build_gemini_reference_report(session, [], [], updated_str, edge_telemetry=empty_edge),
        "news": [],
        "ipos": [],
        "earnings": []
    }


def reset_all_for_new_week(work_dir="."):
    """مسح شامل لنتائج وأسهم الأسبوع الماضي من data.json و daily_cache.json و logs/ وقاعدة بيانات السيرفر radar.db"""
    base_dir = os.path.abspath(work_dir or ".")
    # 1. مسح جداول SQLite في radar.db إن وجدت على السيرفر
    for db_name in ("radar.db", "state.db", "stock_radar.db"):
        db_path = os.path.join(base_dir, db_name)
        if os.path.exists(db_path):
            try:
                conn = sqlite3.connect(db_path, timeout=10)
                cur = conn.cursor()
                tables = [
                    r[0] for r in cur.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                ]
                for tbl in tables:
                    cur.execute(f'DELETE FROM "{tbl}"')
                conn.commit()
                cur.execute("VACUUM")
                conn.close()
                print(f"🧹 [RESET] Cleared SQLite database {db_name} tables: {tables}")
            except Exception as e:
                print(f"⚠️ [RESET] SQLite cleanup fallback on {db_name}: {e}")
                for ext in ("", "-wal", "-shm"):
                    try:
                        if os.path.exists(db_path + ext):
                            os.remove(db_path + ext)
                    except Exception:
                        pass

    # 2. مسح ملفات الكاش والنسخ الاحتياطية وسجلات الأسبوع الماضي
    for fname in ("data.json.bak", "data.json.tmp", DAILY_CACHE_FILE, f"{DAILY_CACHE_FILE}.tmp"):
        fpath = os.path.join(base_dir, fname)
        if os.path.exists(fpath):
            try:
                os.remove(fpath)
                print(f"🧹 [RESET] Removed {fname}")
            except Exception:
                pass

    logs_p = os.path.join(base_dir, LOGS_DIR)
    if os.path.isdir(logs_p):
        for lf in os.listdir(logs_p):
            try:
                os.remove(os.path.join(logs_p, lf))
            except Exception:
                pass
        print(f"🧹 [RESET] Cleared {LOGS_DIR}/ directory")

    # 3. كتابة ملف data.json النظيف المصفّر ذرياً
    clean_payload = build_clean_slate_payload()
    data_p = os.path.join(base_dir, "data.json")
    atomic_write_json(data_p, clean_payload, make_backup=False)
    print(f"✅ [RESET] Wrote 100% clean zeroed data.json (PERF_START_DATE={PERF_START_DATE}, Early-Close Thu 2026-12-24 @ 1:00 PM NY / 9:00 PM KSA verified!)")
    return clean_payload


if __name__ == "__main__":
    import sys as _sys
    if "--reset-clean" in _sys.argv:
        run_builtin_self_tests()
        reset_all_for_new_week(".")
    elif "--self-test" in _sys.argv:
        run_builtin_self_tests()
    else:
        run_scan_cycle(include_slow_tabs=True)