# Stock Radar Scanner — Head-to-Head Challenge Edition (User 3-Track vs Gemini Second-Wave Short-Trap Sniper)
import os
import re
import io
import csv
import time
import json
import html
import ftplib
import requests
import pandas as pd
import yfinance as yf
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

PERF_START_DATE = "2026-12-17"  # تصفير مستوانا وبدء الرصد النظيف من بري-ماركت الخميس 2026-12-17 (12:00 ظهراً بتوقيت السعودية)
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
MIN_PRICE_MOMENTUM = 0.35
MAX_PRICE_MOMENTUM = 5.50            # حصر الزخم في النطاق السعري الخفيف ($0.35 - $5.50) الأسرع استجابة للتضاعف
MIN_PRICE_PIVOT = 0.40
MAX_PRICE_PIVOT = 4.80               # حصر الارتكاز في نطاق القيعان السريعة ($0.40 - $4.80)
MIN_PRICE_SPARK = 0.20
MAX_PRICE_SPARK = 5.50
MAX_PRICE_SPARK_IPO = 18.0           # سقف سعر طروحات اليوم الجديدة (يغطي طروحات $4-$15)

# الحصص الديناميكية حسب الجلسة: تقليص البري-ماركت (حد أقصى 2 بلا ارتكاز) ورفع السوق الرسمي (حتى 5 نخبوية مرنة)
MAX_RADAR_TOTAL = 5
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
MIN_5M_CROWD_VOL_EXT = 22_000.0
MIN_5M_CROWD_DVOL_EXT = 30_000.0
MIN_5M_CROWD_VOL_REG_MOM = 45_000.0
MIN_5M_CROWD_DVOL_REG_MOM = 75_000.0   # حد أدنى $75,000 تداول فعلي في آخر 5 دقائق وحدها ($15K/دقيقة على الأقل!)
MIN_5M_CROWD_VOL_REG_PIV = 22_000.0
MIN_5M_CROWD_DVOL_REG_PIV = 35_000.0   # حتى سهم الارتكاز يجب أن يشهد دخول سيولة حقيقية الآن ($35K في آخر 5د)

MIN_15M_PULSE_VOL_EXT = 60_000.0
MIN_15M_PULSE_DVOL_EXT = 90_000.0
MIN_15M_PULSE_VOL_REG_MOM = 120_000.0
MIN_15M_PULSE_DVOL_REG_MOM = 200_000.0 # حد أدنى $200,000 في آخر 15 دقيقة حقيقية (900 ثانية لا 22 دقيقة!)
MIN_15M_PULSE_VOL_REG_PIV = 60_000.0
MIN_15M_PULSE_DVOL_REG_PIV = 100_000.0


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

MIN_GRADE_A_SCORE = 82.0             # الحد الأدنى الصارم لدرجة (A) — يُحظر نزول أي صفقة أقل من A نهائياً
MIN_GRADE_A_PLUS_SCORE = 88.0        # الحد الأدنى لدرجة النخبة القيادية (A+)
MIN_SELECT_SCORE_PRE = 84.0          # عتبة البري-ماركت (84+ = A عالي / A+ فقط)
MIN_SELECT_SCORE_REG = 82.0          # عتبة السوق الرسمي (82+ = درجة A و A+ حصرياً بدون أي صفقات B)
MIN_SELECT_SCORE_AFTER = 85.0        # عتبة أول ساعة أفتر-آورز (85+ = A+ / A نخبوي)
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

SEC_TOXIC_FORMS = {"424B5", "424B3", "424B4", "S-1", "S-1/A", "F-1", "F-1/A", "EFFECT", "RW"}
SEC_HEADERS = {
    "User-Agent": "StockRadarScanner/2.0 (compliance@stockradar-terminal.io)",
    "Accept": "application/json"
}

# إعدادات محرك جيميناي الثلاثي v4.5: «ولادة الموجة 1 + كمين الموجة 2 + علم تدوير الفلوت»
AI_MAX_DAILY_TRADES = 999            # مقاعد دوّارة بلا سقف يومي جامد (التقييد بعدد الصفقات المفتوحة المتزامنة فقط + معيار A/A+)
AI_MAX_PRE_TRADES = 999
AI_MAX_REG_TRADES = 999
AI_MAX_AFTER_TRADES = 999
CIRCUIT_BREAKER_STOPS = 3            # بعد 3 وقوف خسارة في نفس الجلسة يرتفع المعيار تلقائياً إلى A+ فقط (>= 88) لحماية المحفظة
AI_SIGNAL_COOLDOWN_SEC = 600
AI_MIN_PRICE = 0.35                  # تغطية شريحة السنتات الانفجارية ($0.35 - $5.50)
AI_MAX_PRICE = 5.50                  # حصر قناص جيميناي في الأسهم السريعة الخفيفة القابلة للانفجار
AI_MAX_FLOAT = 10_000_000            # فلوت حر مؤكد <= 10M لسرعة عصر وتدوير الأسهم
AI_MAX_FLOAT_UNCONFIRMED = 15_000_000
AI_STOP_MULT_LOW_PX = 0.94           # وقف مرن (-6.0%) لما دون $1.50 لامتصاص السبريد ونفضات الـ VWAP
AI_STOP_MULT_STD = 0.955             # وقف هيكلي مشدود (-4.5%) من $1.50 إلى $5.50
AI_STOP_MULT = AI_STOP_MULT_STD
AI_BREAKEVEN_PCT = 6.5               # تأمين الدخول عند +6.5% لمنع الخنق المبكر
AI_TARGETS_MULT = (1.15, 1.30, 1.60)
AI_MIN_SCORE = 82.0                  # قناص جيميناي ملتزم بدرجة A و A+ فقط (82+)
AI_STALE_EVICT_MINS = 45             # طرد زمني للسهم البارد في السوق الرسمي بعد 45 دقيقة لتدوير المقعد
AI_STALE_MAX_PEAK_PCT = 4.5
AI_STALE_EXIT_CHG_PCT = -0.8


def get_ai_stop_mult(ref_price):
    """تحديد معامل الوقف المرن لقناص جيميناي v4.5 حسب الشريحة السعرية (-6.0% تحت $1.50 و-4.5% من $1.50 فأعلى)"""
    return AI_STOP_MULT_LOW_PX if (0 < float(ref_price or 0.0) < 1.50) else AI_STOP_MULT_STD

DEFAULT_WATCHED_DEBUTS = {"SMJF"}    # رموز الطروحات الجديدة تحت المراقبة المباشرة لفك المزاد

FLOAT_CACHE = {}
REAL_FLOAT_CONFIRMED = set()
_INTRADAY_5M_CACHE = {}
_INTRADAY_1M_CACHE = {}
_TV_CROWD_METRICS_CACHE = {}
_LAST_UNIVERSE_CTX = {}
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


def is_dead_zone_for_new_intraday(session_code, ny_mins):
    """منع فتح صفقات مضاربة لحظية جديدة (زخم / شرارة / جيميناي) في الأوقات الميتة آخر الجلسة التي تنتهي غالباً بمحايد"""
    if session_code == "regular" and ny_mins >= 935:
        # آخر 25 دقيقة قبل إغلاق السوق الرسمي (3:35 PM - 4:00 PM NY = 11:35 PM - 12:00 AM KSA)
        return True
    if session_code == "after" and ny_mins >= 1035:
        # بعد الساعة 5:15 PM NY (01:15 AM KSA) حيث تجف سيولة الأفتر-آورز وتتحول الصفقات إلى محايد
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


MAX_MARKET_CAP_SMALL = 300_000_000.0  # حظر الشركات المتوسطة/الكبيرة (> $300M مثل VSTS و CABO) نهائياً
MIN_SIGNAL_COOLDOWN_SEC = 600         # فاصل تأنٍّ (10 دقائق) بين كل صفقة جديدة وأخرى لمنع رش المحفظة دفعة واحدة


def is_opening_bell_chaos(session_code, ny_mins=None):
    """درع حماية أول 10 دقائق من جرس الافتتاح الرسمي (9:30 - 9:40 AM NY = 5:30 - 5:40 PM KSA) لمنع صفقات الدقيقة الأولى العشوائية مثل JEM"""
    if session_code != "regular":
        return False
    if ny_mins is None:
        ny_now = datetime.now(NY_TZ)
        ny_mins = ny_now.hour * 60 + ny_now.minute
    return 570 <= ny_mins < 580


def get_max_concurrent_open(session_code):
    """الحد الأقصى للمقاعد المفتوحة في اللحظة نفسها (مقاعد دوّارة: كل صفقة تُغلق تفتح مقعدها فوراً لفرصة A/A+ جديدة)"""
    if session_code == "pre":
        return 2
    if session_code == "regular":
        return 5
    if session_code == "after":
        return 1
    return 0


def get_session_trade_cap(session_code):
    """إلغاء السقف اليومي الإجمالي الجامد بعد اعتماد معيار النخبة (A و A+) والاكتفاء بالمقاعد المفتوحة الدوّارة"""
    return 999 if session_code in ("pre", "regular", "after") else 0


def get_ai_session_trade_cap(session_code):
    if session_code == "pre":
        return AI_MAX_PRE_TRADES
    if session_code == "regular":
        return AI_MAX_REG_TRADES
    if session_code == "after":
        return AI_MAX_AFTER_TRADES
    return 0


def get_session_min_score(session_code):
    if session_code == "pre":
        return MIN_SELECT_SCORE_PRE
    if session_code == "after":
        return MIN_SELECT_SCORE_AFTER
    return MIN_SELECT_SCORE_REG


def calc_pace_adjusted_rvol(curr_vol, avg_v10, rvol_hint=None, scode="regular"):
    """حساب السيولة النسبية الموزونة بوقت الجلسة مع سقف منطقي لبداية الافتتاح يمنع تضخيم فوليوم البري-ماركت 12.5x"""
    ny_now = datetime.now(NY_TZ)
    ny_mins = ny_now.hour * 60 + ny_now.minute
    if scode == "pre":
        day_frac = max(0.08, min(0.25, (ny_mins - 240) / 1320.0))
    elif scode == "after":
        day_frac = 0.18
    elif scode == "regular":
        # حد أدنى 0.18 في أول الجلسة لمنع تضخيم فوليوم البري-ماركت المتراكم عند دقة الجرس
        day_frac = max(0.18, min(1.0, (ny_mins - 570) / 390.0))
    else:
        day_frac = 1.0
    if avg_v10 and avg_v10 > 0:
        expected_vol = max(avg_v10 * day_frac, 12_000.0)
        pace_rv = curr_vol / expected_vol
        raw_rv = curr_vol / avg_v10
        return round(max(pace_rv, raw_rv, float(rvol_hint or 0.0)), 2)
    return round(float(rvol_hint or 1.5), 2)


def get_market_session():
    """تحديد جلسة السوق الأمريكي وضبط الحصص: تقليص البري-ماركت (1-2 بلا ارتكاز) وتوسيع السوق الرسمي (حتى 5 نخبوية)"""
    ny_now = datetime.now(NY_TZ)
    mins = ny_now.hour * 60 + ny_now.minute
    is_weekend = ny_now.weekday() >= 5

    if not is_weekend and 240 <= mins < 570:
        return {
            "code": "pre",
            "label": "بري-ماركت (Pre-Market)",
            "min_spike_pct": 4.5,
            "min_spike_vol": 45_000,
            "min_reg_vol": 65_000,
            "min_rvol": 2.2,
            "min_score": MIN_SELECT_SCORE_PRE,
            "max_total": 2,
            "max_momentum": 2,
            "max_pivot": 0,
            "max_spark": 2
        }
    elif not is_weekend and 570 <= mins < 960:
        return {
            "code": "regular",
            "label": "السوق الرسمي (Regular)",
            "min_spike_pct": 4.2,
            "min_spike_vol": 90_000,
            "min_reg_vol": 110_000,
            "min_rvol": 2.2,
            "min_score": MIN_SELECT_SCORE_REG,
            "max_total": 5,
            "max_momentum": 4,
            "max_pivot": 2,
            "max_spark": 3
        }
    elif not is_weekend and 960 <= mins < 1200:
        return {
            "code": "after",
            "label": "أفتر-آورز (After-Hours)",
            "min_spike_pct": 6.0,
            "min_spike_vol": 55_000,
            "min_reg_vol": 80_000,
            "min_rvol": 2.5,
            "min_score": MIN_SELECT_SCORE_AFTER,
            "max_total": 1,
            "max_momentum": 1,
            "max_pivot": 0,
            "max_spark": 1
        }
    else:
        return {
            "code": "closed",
            "label": "السوق مغلق (إعداد للجلسة القادمة)",
            "min_spike_pct": 5.5,
            "min_spike_vol": 110_000,
            "min_reg_vol": 140_000,
            "min_rvol": 2.3,
            "min_score": MIN_SELECT_SCORE_REG,
            "max_total": 5,
            "max_momentum": 3,
            "max_pivot": 2,
            "max_spark": 3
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


def polygon_get(path, params=None, timeout=14):
    """الاتصال بواجهة Polygon.io / Massive.com مع التبديل التلقائي بين النطاقين"""
    if not POLYGON_KEY:
        return {}
    q = dict(params or {})
    q["apiKey"] = POLYGON_KEY
    for base in POLYGON_BASES:
        try:
            r = requests.get(f"{base}{path}", params=q, headers=BROWSER_HEADERS, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    return data
            elif r.status_code in (401, 403, 404):
                return {}
        except Exception as e:
            print(f"[POLYGON] Error ({base}{path}): {e}")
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
        r = requests.get(url, params=q, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True)
        _LAST_FINVIZ_TS = time.time()
        if r.status_code != 200 or not r.content:
            print(f"[FINVIZ] HTTP {r.status_code} on export")
            return []
        text = r.content.decode("utf-8-sig", errors="ignore").strip()
        if not text or text.startswith("<!DOCTYPE") or text.startswith("<html"):
            return []
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for raw_row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items() if k}
            if clean:
                rows.append(clean)
        return rows
    except Exception as e:
        print(f"[FINVIZ] CSV error: {e}")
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


def cache_real_float(sym, float_val, is_confirmed_free_float=True):
    if not sym or not float_val or float_val <= 0:
        return
    s = sym.strip().upper()
    if is_confirmed_free_float or s not in REAL_FLOAT_CONFIRMED:
        FLOAT_CACHE[s] = float(float_val)
    if is_confirmed_free_float:
        REAL_FLOAT_CONFIRMED.add(s)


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
                print(f"[IBKR] Loaded short data for {len(parsed)} tickers")
                return
        except Exception as e:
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
        sh_out = parse_num(ov.get("share_class_shares_outstanding") or ov.get("weighted_shares_outstanding"))
        if sh_out and sh_out > 0:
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
                "columns": ["name", "float_shares_outstanding", "market_cap_basic", "close"],
                "range": [0, 6]
            }
            r_tv = requests.post(TV_SCAN_URL, json=p_tv, headers=tv_h, timeout=6)
            if r_tv.status_code == 200:
                for row_tv in (r_tv.json() or {}).get("data") or []:
                    d_tv = row_tv.get("d") or []
                    if len(d_tv) >= 4 and str(d_tv[0] or "").upper() == sym:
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


def fetch_merged_intraday_5m(symbol, from_date, to_date, yf_period="2d"):
    """دمج شموع Polygon الدقيقة مع ذيل آخر 15 دقيقة من yfinance لتغطية تأخير باقة Starter بالكامل"""
    cache_key = (str(symbol or "").upper(), str(from_date), str(to_date))
    if cache_key in _INTRADAY_5M_CACHE:
        return _INTRADAY_5M_CACHE[cache_key]
    by_bucket = {}
    poly_bars = fetch_polygon_intraday_5m(symbol, from_date, to_date)
    for b in poly_bars:
        bucket = b["dt_ny"].strftime("%Y-%m-%d %H:%M")
        by_bucket[bucket] = b

    try:
        idf = yf.download(symbol, period=yf_period, interval="5m", prepost=True, progress=False)
        if idf is not None and not idf.empty:
            idx_ny = idf.index
            if idx_ny.tz is None:
                idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
            else:
                idx_ny = idx_ny.tz_convert(NY_TZ)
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
                    "high|5", "low|5"
                ],
                "range": [0, 200]
            }
            try:
                r = requests.post(TV_SCAN_URL, json=payload, headers=tv_h, timeout=8)
                if r.status_code == 200:
                    for row in (r.json() or {}).get("data") or []:
                        d = row.get("d") or []
                        if len(d) < 12:
                            continue
                        sym_u = str(d[0] or "").upper()
                        if not sym_u:
                            continue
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
                for sym in missing:
                    try:
                        if single_m:
                            sub = df1
                        elif hasattr(df1.columns, "levels") and sym in df1.columns.get_level_values(0):
                            sub = df1[sym]
                        elif hasattr(df1.columns, "levels") and sym_in_level(df1, sym, 1):
                            sub = df1.xs(sym, axis=1, level=1)
                        else:
                            _INTRADAY_1M_CACHE[sym] = []
                            continue
                        sub = _flatten_ohlcv_df(sub)
                        if sub is None or sub.empty:
                            _INTRADAY_1M_CACHE[sym] = []
                            continue
                        idx_ny = sub.index
                        if idx_ny.tz is None:
                            idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
                        else:
                            idx_ny = idx_ny.tz_convert(NY_TZ)
                        sub = sub.copy()
                        sub.index = idx_ny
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
    بوابة الزحام وتدافع المشترين والبائعين (5-Gate Live Crowd Verification):
    تضمن أن السهم يشهد تداولاً حقيقياً متصلاً كل دقيقة الآن (لا شمعة بلوك قديمة قبل 15 دقيقة ولا باركود صانع سوق متجمد).
    تُرجع (passed: bool, metrics: dict, reject_reason: str).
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

    # فلترة شموع الدقيقة الواحدة لنفس الجلسة الحالية فقط
    if sess_code == "pre":
        bars_1m = [b for b in bars_1m_all if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 570]
    elif sess_code == "after":
        bars_1m = [b for b in bars_1m_all if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) >= 960]
    else:
        bars_1m = [b for b in bars_1m_all if 570 <= (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 960]

    # نوافذ زمنية حقيقية صارمة: 5 دقائق (<= 330 ثانية) و15 دقيقة حقيقية (<= 930 ثانية — إلغاء نافذة الـ 22 دقيقة القديمة!)
    # ملاحظة: طابع بداية شمعة الـ 5 دقائق المكتملة للتو أو الجارية يقع ضمن 0..900 ثانية لآخر 3 شموع
    true_5m_bars_from_5m = [b for b in (sess_5m_bars or []) if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 390]
    if not true_5m_bars_from_5m and sess_5m_bars:
        if (ny_now - sess_5m_bars[-1]["dt_ny"]).total_seconds() <= 450:
            true_5m_bars_from_5m = sess_5m_bars[-1:]

    true_15m_bars_from_5m = [b for b in (sess_5m_bars or []) if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 960]
    if not true_15m_bars_from_5m and sess_5m_bars:
        if (ny_now - sess_5m_bars[-1]["dt_ny"]).total_seconds() <= 960:
            true_15m_bars_from_5m = sess_5m_bars[-3:]

    bars_1m_last5 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 330]
    bars_1m_last10 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 630]
    bars_1m_last15 = [b for b in bars_1m if 0 <= (ny_now - b["dt_ny"]).total_seconds() <= 930]

    vol_5m_1m = sum(float(b.get("volume") or 0.0) for b in bars_1m_last5)
    vol_15m_1m = sum(float(b.get("volume") or 0.0) for b in bars_1m_last15)
    vol_5m_5m = sum(float(b.get("volume") or 0.0) for b in true_5m_bars_from_5m)
    vol_15m_5m = sum(float(b.get("volume") or 0.0) for b in true_15m_bars_from_5m)

    # المزج الذكي: نأخذ القراءة الحية الأحدث بين شموع 1m اللحظية و TradingView 0-Delay (لتجنب تضخيم شمعة 5m واحدة قديمة)
    tv_v5 = float(tv_m.get("vol_5m") or 0.0) if sess_code == "regular" else 0.0
    tv_v15 = float(tv_m.get("vol_15m") or 0.0) if sess_code == "regular" else 0.0

    vol_5m = max(vol_5m_1m, tv_v5) if (bars_1m or tv_v5 > 0) else vol_5m_5m
    vol_15m = max(vol_15m_1m, tv_v15, vol_15m_5m)
    dvol_5m = vol_5m * prc
    dvol_15m = vol_15m * prc

    if is_ipo_today:
        ok_ipo = (dvol_5m >= 40_000.0 or dvol_15m >= 100_000.0)
        return ok_ipo, {"vol_5m": round(vol_5m), "dvol_5m": round(dvol_5m), "vol_15m": round(vol_15m), "dvol_15m": round(dvol_15m)}, ("" if ok_ipo else "ipo_thin_crowd")

    # 1. بوابة منع التجمّد اللحظي (Zero Freeze Tolerance: ممنوع أي سهم توقف تداوله لأكثر من 2.5 دقيقة!)
    max_idle_mins = 3.5 if sess_code in ("pre", "after") else 2.6
    active_1m_any = [b for b in bars_1m if float(b.get("volume") or 0.0) >= 300]
    if active_1m_any:
        mins_idle = (ny_now - active_1m_any[-1]["dt_ny"]).total_seconds() / 60.0
        # طابع بداية شمعة الدقيقة (مثلاً 10:42:00 والوقت 10:43:20 -> الفارق 1.33 دقيقة = حي تماماً)
        if mins_idle > (max_idle_mins + 1.0):
            return False, {}, f"frozen_1m_tape({mins_idle:.1f}m_idle)"
    else:
        active_5m_any = [b for b in (sess_5m_bars or []) if float(b.get("volume") or 0.0) > 0]
        if not active_5m_any:
            return False, {}, "no_intraday_bars"
        mins_idle_5m = (ny_now - active_5m_any[-1]["dt_ny"]).total_seconds() / 60.0
        if mins_idle_5m > 7.5:
            return False, {}, f"frozen_5m_tape({mins_idle_5m:.1f}m_idle)"

    # 2. بوابة السيولة الدولارية الحية الآن (في آخر 5 دقائق + آخر 15 دقيقة + إجمالي الجلسة)
    ny_mins = ny_now.hour * 60 + ny_now.minute
    if sess_code in ("pre", "after"):
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_EXT, MIN_5M_CROWD_DVOL_EXT
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_EXT, MIN_15M_PULSE_DVOL_EXT
        req_sess_dv = 180_000.0
    elif track == "pivot":
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_REG_PIV, MIN_5M_CROWD_DVOL_REG_PIV
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_REG_PIV, MIN_15M_PULSE_DVOL_REG_PIV
        req_sess_dv = 250_000.0
    else:
        req_5m_v, req_5m_dv = MIN_5M_CROWD_VOL_REG_MOM, MIN_5M_CROWD_DVOL_REG_MOM
        req_15m_v, req_15m_dv = MIN_15M_PULSE_VOL_REG_MOM, MIN_15M_PULSE_DVOL_REG_MOM
        req_sess_dv = 300_000.0 if ny_mins < 605 else 450_000.0

    sess_dvol = max(float(curr_vol or 0.0) * prc, float(tv_m.get("val_traded") or 0.0), dvol_15m)
    is_explosive_5m_burst = (dvol_5m >= req_5m_dv * 1.8 and vol_5m >= req_5m_v * 1.8)

    if vol_5m < req_5m_v or dvol_5m < req_5m_dv:
        return False, {}, f"weak_5m_crowd(${dvol_5m:,.0f}<${req_5m_dv:,.0f})"
    if not is_explosive_5m_burst and (vol_15m < req_15m_v or dvol_15m < req_15m_dv):
        return False, {}, f"weak_15m_crowd(${dvol_15m:,.0f}<${req_15m_dv:,.0f})"
    if not is_explosive_5m_burst and sess_dvol < req_sess_dv:
        return False, {}, f"low_session_dvol(${sess_dvol:,.0f}<${req_sess_dv:,.0f})"

    # 3. بوابة استمرارية الدقائق وطرد صفقة البلوك اليتيمة والباركود (1m Continuity & Anti-Barcode Gate)
    active_ratio_10m = 1.0
    barcode_ratio = 0.0
    med_1m_dvol = dvol_5m / 5.0
    if len(bars_1m_last10) >= 5:
        min_1m_dvol_bar = 1_200.0 if (sess_code in ("pre", "after") or track == "pivot") else 2_500.0
        act_10 = [b for b in bars_1m_last10 if (float(b.get("volume") or 0.0) * prc) >= min_1m_dvol_bar]
        act_5 = [b for b in bars_1m_last5 if (float(b.get("volume") or 0.0) * prc) >= min_1m_dvol_bar]
        last_3 = bars_1m[-3:] if len(bars_1m) >= 3 else bars_1m

        # السماح لصاروخ القاعدة الهادئة الجديد إذا انفجرت آخر 3 دقائق متتالية بسيولة ضخمة (>= $18K لكل دقيقة!)
        fresh_3m_rocket = (
            len(last_3) == 3
            and all((float(b.get("volume") or 0.0) * prc) >= (10_000.0 if sess_code in ("pre", "after") else 18_000.0) for b in last_3)
        )
        min_req_10 = 5 if (sess_code in ("pre", "after") or track == "pivot") else 7
        min_req_5 = 3 if (sess_code in ("pre", "after") or track == "pivot") else 4

        if not fresh_3m_rocket:
            if len(act_5) < min_req_5 or (len(bars_1m_last10) >= 8 and len(act_10) < min_req_10):
                return False, {}, f"choppy_empty_minutes(5m:{len(act_5)}/5,10m:{len(act_10)}/{len(bars_1m_last10)})"

        # فحص وسيط السيولة للدقيقة الواحدة في آخر 5 دقائق لكشف صفقة البلوك العابرة التي تليها دقائق ميتة
        dvols_5 = sorted([float(b.get("volume") or 0.0) * prc for b in bars_1m_last5]) if bars_1m_last5 else []
        if dvols_5:
            med_1m_dvol = dvols_5[len(dvols_5) // 2]
            req_med_1m = 3_000.0 if (sess_code in ("pre", "after") or track == "pivot") else 7_500.0
            if not fresh_3m_rocket and med_1m_dvol < req_med_1m:
                return False, {}, f"single_block_illusion(med_1m=${med_1m_dvol:,.0f})"

        # درع الباركود (Anti-Barcode): رفض الأسهم التي تطبع شرطات مسطحة (High == Low) بلا حركة سعرية حقيقية
        sample_1m = last_3 if fresh_3m_rocket else act_10
        if len(sample_1m) >= 3:
            flat_bars = sum(
                1 for b in sample_1m
                if ((float(b["high"]) - float(b["low"])) / max(float(b["low"]), 1e-6)) < 0.0016
            )
            barcode_ratio = flat_bars / len(sample_1m)
            if barcode_ratio > 0.42:
                return False, {}, f"barcode_dead_spread(flat={barcode_ratio:.0%})"
        active_ratio_10m = round(len(act_10) / max(len(bars_1m_last10), 1), 2)

    # 4. فحص عدد الصفقات الفعلي من Polygon (`trades` / `n`) متى توفر لضمان وجود عشرات المتداولين لا صفقتين فقط
    trades_5m_vals = [int(b["trades"]) for b in true_5m_bars_from_5m if b.get("trades") is not None]
    if trades_5m_vals:
        max_tr_5m = max(trades_5m_vals)
        min_tr_req = 28 if (sess_code in ("pre", "after") or track == "pivot") else 60
        if max_tr_5m < min_tr_req:
            return False, {}, f"low_trade_count({max_tr_5m}_trades_in_5m)"

    # 5. بوابة تسارع الزحام ودوران الفلوت (منع الدخول بعد مغادرة الجمهور للسهم!)
    pace_ratio_5_vs_15 = (dvol_5m / max(dvol_15m / 3.0, 1.0)) if dvol_15m > 0 else 1.0
    if track in ("momentum", "spark", "gemini"):
        if dvol_15m > 0 and pace_ratio_5_vs_15 < 0.68:
            return False, {}, f"fading_crowd_5m(pace={pace_ratio_5_vs_15:.2f}x)"
        if float_num and float_num > 0 and sess_code == "regular":
            sess_rot = float(curr_vol or 0.0) / float_num
            rot_15m = vol_15m / float_num
            if sess_rot < 0.07 and rot_15m < 0.015:
                return False, {}, f"sluggish_float_turnover(day={sess_rot:.1%},15m={rot_15m:.2%})"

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
    new_entry = round_px(min(price, max(true_vwap, price * 0.988))) if dist_pct <= 4.0 else round_px(price * 0.982)
    stop_mult = SPARK_STOP_MULT if trk == "spark" else MOMENTUM_STOP_MULT
    t1_m, t2_m, t3_m = get_track_target_mults(trk)
    s["entry"] = new_entry
    s["stop"] = round_px(new_entry * stop_mult)
    s["target10"] = round_px(new_entry * t1_m)
    s["target20"] = round_px(new_entry * t2_m)
    s["target30"] = round_px(new_entry * t3_m)


def enrich_with_intraday_vwap(stocks):
    """فحص نبض الشريط اللحظي (آخر 15 دقيقة) لحظر الأسهم الميتة نهائياً + كاشف ولادة الزخم من أول شمعة 5 دقائق"""
    if not stocks:
        return stocks

    ny_now = datetime.now(NY_TZ)
    ny_mins_now = ny_now.hour * 60 + ny_now.minute
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")
    cand_syms_batch = [s["symbol"] for s in stocks if s.get("symbol")]
    fetch_tv_live_crowd_metrics(cand_syms_batch)
    fetch_batch_1m_crowd_bars(cand_syms_batch)

    for s in stocks:
        sym = s["symbol"]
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

            if sess_c == "pre":
                sess_bars = [b for b in today_bars if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 570]
            elif sess_c == "after":
                sess_bars = [b for b in today_bars if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) >= 960]
            elif sess_c == "regular":
                sess_bars = [b for b in today_bars if 570 <= (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 960]
            else:
                sess_bars = today_bars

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

                    has_5m_ignition = bool(
                        not s["last_5m_dump"]
                        and 0.0 <= dist_vwap_now <= 7.0
                        and close_pos_in_bar >= 0.60
                        and (
                            (vol_spike_5m >= 3.2 and peak_ign_vol >= 18_000)
                            or (boring_base_breakout and vol_spike_5m >= 2.2 and peak_ign_vol >= 15_000)
                            or (rot_15m_pct >= 1.8 and green_vol_dom and peak_ign_vol >= 20_000)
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

                        m_chg = re.search(r"\+(\d+)%", str(s.get("status") or ""))
                        chg_str = f"+{m_chg.group(1)}%" if m_chg else ""
                        tags_5m = [f"فوليوم 5د {s['vol_spike_5m']}x"]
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

                    s["intraday_5m_bonus"] = bonus_5m
                    _recalc_momentum_levels_after_vwap(s, true_vwap)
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


def analyze_candle_behavior(df, live_price=None, live_vol=None, float_num=None):
    """فحص سلوك شموع وايكوف عند القاع مع التمييز الصارم بين جفاف البيع الحقيقي والتفريغ العنيف (درس ZYN)"""
    if df is None or df.empty or len(df) < 2:
        return False, []
    try:
        df = _flatten_ohlcv_df(df)
        o = float(_safe_series(df, "Open").iloc[-1])
        h = float(_safe_series(df, "High").iloc[-1])
        l = float(_safe_series(df, "Low").iloc[-1])
        close_ser = _safe_series(df, "Close")
        c = float(live_price) if (live_price and live_price > 0) else float(close_ser.iloc[-1])
        h = max(h, c)
        l = min(l, c)
        prev_c = float(close_ser.iloc[-2])

        vol_series = _safe_series(df, "Volume")
        curr_vol = float(live_vol) if (live_vol is not None and live_vol > 0) else float(vol_series.iloc[-1])
        med_vol10 = float(vol_series.tail(10).median()) if len(vol_series) >= 5 else curr_vol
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
    """استخراج وتسطيح الشموع اليومية بأمان تام مع السماح للإدراجات الحديثة (مثل SMJF) بالمرور"""
    if batch_df is not None and not batch_df.empty:
        try:
            if single_mode:
                sub = _flatten_ohlcv_df(batch_df)
            elif hasattr(batch_df.columns, "levels") and symbol in batch_df.columns.get_level_values(0):
                sub = _flatten_ohlcv_df(batch_df[symbol])
            elif hasattr(batch_df.columns, "levels") and sym_in_level(batch_df, symbol, 1):
                sub = _flatten_ohlcv_df(batch_df.xs(symbol, axis=1, level=1))
            else:
                sub = None
            if sub is not None and not sub.empty:
                sub = sub.dropna(how="all")
                if len(sub) >= min_bars:
                    return sub
        except Exception:
            pass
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


def load_sec_cik_map():
    """تحميل خريطة الرموز إلى أرقام CIK الرسمية من هيئة الأوراق المالية SEC EDGAR مرة واحدة لكل مسحة"""
    global SEC_CIK_MAP, SEC_CIK_LOADED
    if SEC_CIK_LOADED:
        return
    SEC_CIK_LOADED = True
    try:
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=SEC_HEADERS, timeout=6)
        if r.status_code == 200:
            payload = r.json() or {}
            rows = payload.values() if isinstance(payload, dict) else payload
            mapping = {}
            for entry in rows:
                if isinstance(entry, dict) and entry.get("ticker") and entry.get("cik_str"):
                    t_sym = str(entry["ticker"]).strip().upper()
                    mapping[t_sym] = str(entry["cik_str"]).strip().zfill(10)
            if mapping:
                SEC_CIK_MAP = mapping
                print(f"[SEC EDGAR] Loaded CIK directory for {len(SEC_CIK_MAP)} tickers")
    except Exception as e:
        print(f"[SEC EDGAR] Directory load skipped: {e}")


def check_sec_silent_dilution(symbol, days=5, is_ipo_today=False):
    """فحص إفصاحات SEC EDGAR المباشرة لآخر 5 أيام لكشف طروحات ATM/Shelf الصامتة (مع إعفاء طرح اليوم من ملفات تسجيل الاكتتاب نفسه)"""
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None
    if is_ipo_today or sym in IPO_TODAY_SYMS:
        return None
    if sym in SEC_FILING_CACHE:
        return SEC_FILING_CACHE[sym]

    if not SEC_CIK_LOADED:
        load_sec_cik_map()

    cik10 = SEC_CIK_MAP.get(sym)
    if not cik10:
        SEC_FILING_CACHE[sym] = None
        return None

    cutoff_str = (datetime.now(NY_TZ) - timedelta(days=days)).strftime("%Y-%m-%d")
    detected_form = None
    try:
        time.sleep(0.12)  # احترام سقف طلبات SEC الرسمي (أقل من 10 طلبات في الثانية)
        url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
        r = requests.get(url, headers=SEC_HEADERS, timeout=5)
        if r.status_code == 200:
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
    except Exception:
        detected_form = None

    SEC_FILING_CACHE[sym] = detected_form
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
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": src},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, list) and payload and isinstance(payload[0], list):
                translated = "".join(str(p[0]) for p in payload[0] if isinstance(p, list) and p and p[0]).strip()
                if translated and _has_arabic(translated):
                    _TRANSLATE_CACHE[src] = translated
                    return translated
    except Exception:
        pass

    # المسار 2: Google Chrome Extension Translate Endpoint (clients5)
    try:
        r = requests.get(
            "https://clients5.google.com/translate_a/t",
            params={"client": "dict-chrome-ex", "sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=8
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
        r = requests.get(
            "https://translate.google.com/m",
            params={"sl": "en", "tl": "ar", "q": src},
            headers=headers,
            timeout=8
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
        r = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": src[:480], "langpair": "en|ar"},
            headers=headers,
            timeout=8
        )
        if r.status_code == 200:
            cand = str(((r.json() or {}).get("responseData") or {}).get("translatedText") or "").strip()
            if cand and _has_arabic(cand):
                _TRANSLATE_CACHE[src] = html.unescape(cand)
                return _TRANSLATE_CACHE[src]
    except Exception:
        pass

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
            r = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "en", "tl": "ar", "dt": "t", "q": joined},
                headers=headers,
                timeout=10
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
        "sector", "gap"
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
            r = requests.post(TV_SCAN_URL, json=payload, headers=tv_headers, timeout=12)
            if r.status_code != 200:
                continue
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

                if scode == "pre":
                    if not (pm_c and pm_c > 0 and pm_vol and pm_vol >= 15000):
                        continue
                    live_p = pm_c
                    live_pct = pm_chg if pm_chg is not None else (((pm_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                    live_v = pm_vol
                    rt_ok = True
                elif scode == "after":
                    if not (ah_c and ah_c > 0 and ah_vol and ah_vol >= 20000):
                        continue
                    live_p = ah_c
                    live_pct = ah_chg if ah_chg is not None else (((ah_c - reg_c) / reg_c * 100.0) if reg_c else 0.0)
                    live_v = ah_vol
                    rt_ok = True
                else:
                    live_p = reg_c
                    live_pct = reg_chg
                    live_v = reg_vol
                    rt_ok = (scode == "regular")

                if not live_p or live_p < MIN_PRICE_SPARK or live_p > MAX_PRICE_SPARK_IPO:
                    continue

                is_15m_burst = ("15" in sort_col)
                if sym not in discovered or (rt_ok and not discovered[sym].get("rt_confirmed")) or is_15m_burst:
                    prev_burst = bool((discovered.get(sym) or {}).get("tv_15m_burst"))
                    discovered[sym] = {
                        "symbol": sym,
                        "companyName": str(d[1] or sym),
                        "exchangeShortName": str(d[2] or "NASDAQ"),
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


def fetch_finviz_elite_candidates(session):
    """سحب مرشحي الزخم والارتكاز والفلوت الفوري من Finviz Elite عبر العروض القياسية الثابتة (v=111/131/141/171)"""
    if not FINVIZ_KEY:
        return []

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
        by_sym[sym] = {
            "symbol": sym,
            "companyName": _fv_pick(row, "Company") or sym,
            "sector": _fv_pick(row, "Sector"),
            "industry": _fv_pick(row, "Industry") or _fv_pick(row, "Sector") or "غير محدد",
            "marketCap": parse_finviz_large_num(_fv_pick(row, "Market Cap"), default_mult=1e6),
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
        mcap = d.get("marketCap")
        if mcap is not None and mcap > MAX_MARKET_CAP_SMALL and not is_ipo_td:
            continue

        pct = d.get("chg") if d.get("chg") is not None else 0.0
        gap = d.get("gap_fv")
        if session["code"] == "pre" and gap is not None and abs(gap) > abs(pct):
            pct = gap
        vol = float(d.get("vol") or 0.0)
        flt = d.get("float_num")
        rvol = d.get("rvol_fv") or (3.2 if is_uv_sig else 0.0)

        item = {
            "symbol": sym,
            "companyName": d.get("companyName") or sym,
            "sector": d.get("sector") or "",
            "industry": d.get("industry") or "غير محدد",
            "exchangeShortName": "NASDAQ",
            "marketCap": mcap,
            "float_num": flt,
            "live_price": round_px(prc),
            "live_pct": round(float(pct), 2),
            "live_vol": vol,
            "rvol_fv": rvol if rvol > 0 else None,
            "rsi_fv": rsi_hint,
            "is_ipo_today": is_ipo_td,
            "fv_ipo_hint": bool(d.get("fv_ipo_hint")),
            "unusual_vol_signal": is_uv_sig,
            "rt_confirmed": session["code"] == "regular"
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

        # ج) مرشحو مسار ارتكاز وايكوف الحي (السوق الرسمي فقط + استبعاد التسييل العنيف والأسهم الميتة)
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
            "exchangeShortName": "NASDAQ",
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
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=11)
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
                        "exchangeShortName": q.get("exchange") or "NASDAQ",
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
        r = requests.get(f"https://api.nasdaq.com/api/ipo/calendar?date={month_param}", headers=headers, timeout=10)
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
                    if dt_raw and dt_raw not in valid_dates and sym not in DEFAULT_WATCHED_DEBUTS:
                        continue
                    exch = str(row.get("proposedExchange") or "NASDAQ").upper()
                    if any(bad in exch for bad in ("OTC", "PINK")):
                        continue
                    raw_p = str(row.get("proposedSharePrice") or "").split("-")[0].strip()
                    issue_p = parse_num(raw_p)
                    offered = parse_num(row.get("sharesOffered"))
                    comp = str(row.get("companyName") or sym).strip()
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
                        "exchangeShortName": "NASDAQ",
                        "industry": "طرح جديد (IPO)",
                        "marketCap": None,
                        "float_num": offered,
                        "issue_price": issue_p,
                        "live_price": round_px(issue_p) if (issue_p and issue_p <= MAX_PRICE_SPARK_IPO) else None,
                        "live_pct": 0.0,
                        "live_vol": 0.0,
                        "is_ipo_today": True,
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
                if exch_mic and exch_mic not in ("XNAS", "XNYS", "XASE", "NASDAQ", "NYSE", "AMEX"):
                    continue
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
                    "exchangeShortName": "NASDAQ",
                    "industry": "طرح جديد (IPO)",
                    "marketCap": None,
                    "float_num": offered,
                    "issue_price": issue_p,
                    "live_price": round_px(issue_p) if (issue_p and issue_p <= MAX_PRICE_SPARK_IPO) else None,
                    "live_pct": 0.0,
                    "live_vol": 0.0,
                    "is_ipo_today": True,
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
                "exchangeShortName": "NASDAQ",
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

    # 2. Finviz Elite Real-Time Screener (يكمل الفلوت والقطاع وإشارة Unusual Volume وطرح اليوم)
    for item in fetch_finviz_elite_candidates(session):
        sym = item["symbol"]
        if sym not in combined:
            combined[sym] = item
        else:
            existing = combined[sym]
            for k in ("companyName", "sector", "industry", "marketCap", "float_num", "rvol_fv", "rsi_fv", "is_ipo_today", "fv_ipo_hint", "unusual_vol_signal"):
                if item.get(k) and (not existing.get(k) or existing.get(k) == "غير محدد" or existing.get(k) == sym):
                    existing[k] = item[k]
            if session["code"] == "regular" and item.get("live_price"):
                existing["live_price"] = item["live_price"]
                existing["live_pct"] = item["live_pct"]
                existing["live_vol"] = max(float(existing.get("live_vol") or 0), float(item.get("live_vol") or 0))
                existing["rt_confirmed"] = True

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
        elif item.get("rt_confirmed") and not combined[sym].get("rt_confirmed"):
            combined[sym]["live_price"] = item["live_price"]
            combined[sym]["live_pct"] = item["live_pct"]
            combined[sym]["rt_confirmed"] = True

    return list(combined.values())[:260]


def fetch_finviz_batch_quotes(symbols):
    """سحب أسعار فورية (0-Delay Real-Time) لمجموعة رموز دفعة واحدة عبر العرض القياسي v=111 في Finviz Elite"""
    quotes_map = {}
    if not FINVIZ_KEY or not symbols:
        return quotes_map
    clean_syms = [str(s).strip().upper() for s in symbols if s]
    for i in range(0, len(clean_syms), 80):
        chunk = ",".join(clean_syms[i:i + 80])
        rows = finviz_fetch_csv({"v": "111", "t": chunk}, timeout=15)
        for row in rows:
            sym = _fv_pick(row, "Ticker", "Symbol").upper().strip()
            prc = parse_num(_fv_pick(row, "Price"))
            chg = parse_num(_fv_pick(row, "Change"))
            vol = parse_finviz_large_num(_fv_pick(row, "Volume"), default_mult=1) or 0.0
            if sym and prc and prc > 0:
                quotes_map[sym] = {
                    "price": round(float(prc), 3),
                    "pct": round(float(chg or 0.0), 2),
                    "vol": float(vol)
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
            prefixed.extend([f"NASDAQ:{s_item}", f"NYSE:{s_item}", f"AMEX:{s_item}"])
        payload = {
            "options": {"lang": "en"},
            "markets": ["america"],
            "symbols": {"tickers": prefixed, "query": {"types": []}},
            "columns": [
                "name", "close", "change", "volume",
                "premarket_close", "premarket_change", "premarket_volume",
                "postmarket_close", "postmarket_change", "postmarket_volume"
            ],
            "range": [0, 200]
        }
        r = requests.post(TV_SCAN_URL, json=payload, headers=tv_headers, timeout=10)
        if r.status_code == 200:
            for item in (r.json() or {}).get("data") or []:
                d = item.get("d") or []
                if len(d) < 10:
                    continue
                sym = str(d[0] or "").upper()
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
                    quotes_map[sym] = {"price": round_px(p), "pct": round(float(pct or 0.0), 2), "vol": float(v or 0.0)}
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

    # 1. الأسعار المؤكدة لحظياً بالفعل من TradingView / Yahoo Extended
    for sym, item in valid_items.items():
        if item.get("rt_confirmed") and item.get("live_price"):
            snap[sym] = {
                "price": round(float(item["live_price"]), 3),
                "pct": round(float(item.get("live_pct") or 0.0), 2),
                "vol": float(item.get("live_vol") or 0.0)
            }

    # 2. في الجلسة الرسمية: Finviz Elite v=111 يغطي أي رمز غير مؤكد فوراً
    missing = [s for s in symbols if s not in snap]
    if session_code == "regular" and FINVIZ_KEY and missing:
        fv_q = fetch_finviz_batch_quotes(missing)
        for sym, q in fv_q.items():
            snap[sym] = q
        missing = [s for s in symbols if s not in snap]

    # 3. في البري-ماركت والأفتر-آورز: استكمال أي رموز ناقصة عبر TradingView Batch ثم شموع yfinance 5m prepost=True
    if session_code in ("pre", "after") and missing:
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
                for sym in missing:
                    try:
                        if single_mode:
                            sub = df
                        elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                            sub = df[sym]
                        elif hasattr(df.columns, "levels") and sym_in_level(df, sym, 1):
                            sub = df.xs(sym, axis=1, level=1)
                        else:
                            continue
                        sub = _flatten_ohlcv_df(sub)
                        sub = sub.dropna(subset=["Close"])
                        if sub.empty:
                            continue
                        idx_ny = sub.index
                        if idx_ny.tz is None:
                            idx_ny = idx_ny.tz_localize("UTC").tz_convert(NY_TZ)
                        else:
                            idx_ny = idx_ny.tz_convert(NY_TZ)
                        sub = sub.copy()
                        sub.index = idx_ny
                        today_mask = sub.index.strftime("%Y-%m-%d") == today_ny_str
                        mins_arr = sub.index.hour * 60 + sub.index.minute

                        if session_code == "pre":
                            pre_df = sub[today_mask & (mins_arr < 570)]
                            prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= 960)]
                            ref_df = prev_reg if not prev_reg.empty else sub[~today_mask]
                            if pre_df.empty or ref_df.empty:
                                continue
                            last_price = float(pre_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(pre_df["Volume"].fillna(0).sum())
                        elif session_code == "after":
                            after_df = sub[today_mask & (mins_arr >= 960)]
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                            ref_df = reg_df if not reg_df.empty else sub[~today_mask]
                            if after_df.empty or ref_df.empty:
                                continue
                            last_price = float(after_df["Close"].iloc[-1])
                            ref_close = float(ref_df["Close"].iloc[-1])
                            ext_vol = float(after_df["Volume"].fillna(0).sum())
                        else:
                            reg_df = sub[today_mask & (mins_arr >= 570) & (mins_arr < 960)]
                            prev_reg = sub[(~today_mask) & (mins_arr >= 570) & (mins_arr <= 960)]
                            if reg_df.empty:
                                continue
                            last_price = float(reg_df["Close"].iloc[-1])
                            ref_close = float(prev_reg["Close"].iloc[-1]) if not prev_reg.empty else last_price
                            ext_vol = float(reg_df["Volume"].fillna(0).sum())

                        if last_price > 0:
                            pct = ((last_price - ref_close) / ref_close * 100.0) if ref_close > 0 else 0.0
                            snap[sym] = {"price": round(last_price, 3), "pct": round(pct, 2), "vol": ext_vol}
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
    rows = finviz_fetch_csv({"v": "111", "s": sig_code, "ft": "4", "o": sort_col}, timeout=9)
    out = []
    for r in (rows or [])[:max_rows]:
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
        "postmarket_close", "postmarket_change", "postmarket_volume"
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
            r = requests.post(TV_SCAN_URL, json=payload, headers=tv_h, timeout=7)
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
                entry = {
                    "symbol": sym,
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
        "premarket_close", "premarket_change", "postmarket_close", "postmarket_change"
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
        r = requests.post(TV_SCAN_URL, json=payload, headers=tv_h, timeout=7)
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
                tiles.append({
                    "symbol": sym.replace(".", "-"),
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
                if exch_mic and exch_mic not in ("XNAS", "XNYS", "XASE", "NASDAQ", "NYSE", "AMEX"):
                    continue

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

    for i in range(0, 8):
        target_day = today + timedelta(days=i)
        if target_day.weekday() >= 5:
            continue
        date_str = target_day.strftime("%Y-%m-%d")
        try:
            r = requests.get(f"https://api.nasdaq.com/api/calendar/earnings?date={date_str}", headers=headers, timeout=15)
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

    return news_items[:3]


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


def load_existing_data():
    if not os.path.exists("data.json"):
        return {}
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ==================== SCORING, FORECAST & SELECTION ====================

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
        elif rsi <= 38:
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

            m_sp = re.search(r"\+(\d+)%", status)
            sp_val = float(m_sp.group(1)) if m_sp else 5.0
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

        m = re.search(r"\+(\d+)%", status)
        if m:
            spike = float(m.group(1))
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

    conf_pct = int(round(48 + (min(max(score, 0.0), 100.0) * 0.42)))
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
    s["confidence_pct"] = conf_pct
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
            m_sp = re.search(r"\+(\d+)%", status_str)
            if m_sp and float(m_sp.group(1)) > max_g:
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
                            if single_mode:
                                sub = df
                            elif hasattr(df.columns, "levels") and sym in df.columns.get_level_values(0):
                                sub = df[sym]
                            elif hasattr(df.columns, "levels") and sym_in_level(df, sym, 1):
                                sub = df.xs(sym, axis=1, level=1)
                            else:
                                continue
                            sub = _flatten_ohlcv_df(sub)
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
            m_old = re.search(r"\+(\d+)%", st_old)
            max_g_old = 130.0 if s.get("is_ipo_today") else (MAX_EXPLOSION_GAIN_PCT if s.get("is_explosion_squeeze") else MAX_MOMENTUM_GAIN_PCT)
            if m_old and float(m_old.group(1)) > max_g_old:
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


def _infer_session_from_ksa_time(scanned_at_str):
    """استنتاج فترة السوق (pre / regular / after) من وقت الرصد بتوقيت السعودية عند غياب الحقل"""
    s = str(scanned_at_str or "").strip().upper()
    if not s:
        return "regular"
    try:
        dt_t = datetime.strptime(s, "%I:%M %p")
        mins_ksa = dt_t.hour * 60 + dt_t.minute
        # بتوقيت السعودية: البري-ماركت 12:00 ظهراً (720) -> 05:29 م (1049) | الرسمي 05:30 م (1050) -> 11:59 م (1439) | الأفتر 12:00 ص (0) -> 04:15 ص (255)
        if 705 <= mins_ksa < 1050:
            return "pre"
        if mins_ksa >= 1050:
            return "regular"
        if mins_ksa <= 255:
            return "after"
    except Exception:
        pass
    return "regular"


def register_new_signals(history, qualified_stocks, today_str, session_code="regular"):
    """تسجيل صفقات النخبة فقط مع احترام سقف الجلسة اليومي (حد أقصى 2 بري-ماركت، 5 السوق الرسمي، 1 أول الأفتر-آورز)"""
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []
    if session_code == "closed":
        return history

    if is_opening_bell_chaos(session_code, ny_mins):
        return history

    existing_keys = {(h["symbol"], h.get("ny_date") or h.get("date")) for h in history}
    today_sess_entries = [
        h for h in history
        if (h.get("ny_date") or h.get("date")) == ny_today and h.get("session") == session_code
    ]
    sess_used = len(today_sess_entries)
    open_now_count = sum(1 for h in today_sess_entries if not h.get("closed"))
    stops_today_sess = sum(1 for h in today_sess_entries if "الوقف" in str(h.get("status") or ""))
    circuit_breaker_aplus = (stops_today_sess >= CIRCUIT_BREAKER_STOPS)
    req_min_grade_score = MIN_GRADE_A_PLUS_SCORE if circuit_breaker_aplus else MIN_GRADE_A_SCORE
    max_open_concurrent = get_max_concurrent_open(session_code)
    sess_cap = get_session_trade_cap(session_code)
    now_ts = int(datetime.now(timezone.utc).timestamp())
    last_sig_ts = max([int(h.get("scanned_ts") or 0) for h in today_sess_entries], default=0)
    dead_intraday_zone = is_dead_zone_for_new_intraday(session_code, ny_mins)

    added_this_cycle = 0
    ranked_q = sorted(qualified_stocks or [], key=lambda x: float(x.get("score") or 0.0), reverse=True)
    for s in ranked_q:
        if sess_used >= sess_cap or open_now_count >= max_open_concurrent:
            break
        s_score = float(s.get("score") or 0.0)
        if s_score < req_min_grade_score or str(s.get("grade") or "A") not in ("A", "A+"):
            continue
        is_super_setup = bool(s_score >= MIN_GRADE_A_PLUS_SCORE or s.get("is_ipo_today") or s.get("is_explosion_squeeze"))
        # توزيع الرصاصات بذكاء عبر ساعات السوق بدل تفريغها في أول ثلث ساعة
        if added_this_cycle >= 1 and not is_super_setup:
            break
        if last_sig_ts > 0 and (now_ts - last_sig_ts) < MIN_SIGNAL_COOLDOWN_SEC and not is_super_setup:
            break
        if s.get("watchlist_only") or "راقب التراجع" in str(s.get("status", "")):
            continue
        if session_code in ("pre", "after") and s.get("track") == "pivot":
            continue
        if dead_intraday_zone and s.get("track") in ("momentum", "spark"):
            continue
        key = (s["symbol"], ny_today)
        if key not in existing_keys:
            base = round_px(s["price"])
            lim_entry = round_px(min(float(s.get("entry") or base), base))
            trk_s = s.get("track")
            stop_mult = SPARK_STOP_MULT if trk_s == "spark" else (MOMENTUM_STOP_MULT if trk_s == "momentum" else PIVOT_STOP_MULT)
            t1_m, t2_m, t3_m = get_track_target_mults(trk_s)
            sess_c = s.get("session") if s.get("session") in ("pre", "regular", "after") else session_code
            sess_lbl = SESSION_LABELS_AR.get(sess_c, "السوق الرسمي")
            history.insert(0, {
                "symbol": s["symbol"],
                "track": s["track"],
                "grade": s.get("grade") or ("A+" if s_score >= MIN_GRADE_A_PLUS_SCORE else "A"),
                "score": round(s_score, 1),
                "session": sess_c,
                "session_label": sess_lbl,
                "date": today_str,
                "ny_date": ny_today,
                "scanned_at": s.get("scanned_at") or now_ksa().strftime("%I:%M %p"),
                "scanned_ts": now_ts,
                "signal_price": base,
                "entry": lim_entry,
                "ref_price": base,
                "filled_at_entry": (lim_entry >= base),
                "be_armed": False,
                "hw_armed": False,
                "stop": round_px(base * stop_mult),
                "target10": round_px(base * t1_m),
                "target20": round_px(base * t2_m),
                "target30": round_px(base * t3_m),
                "current_price": base,
                "change_pct": 0.0,
                "max_pct": 0.0,
                "status": "نشط",
                "closed": False
            })
            existing_keys.add(key)
            sess_used += 1
            open_now_count += 1
            added_this_cycle += 1
            last_sig_ts = now_ts

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    return [h for h in history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]


def update_history(history, qualified_stocks, today_str, session_code="regular"):
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []

    history = [
        h for h in history
        if (h.get("ny_date") or h.get("date") or "") >= PERF_START_DATE
    ]

    if qualified_stocks:
        history = register_new_signals(history, qualified_stocks, today_str, session_code)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    history = [h for h in history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]

    open_syms = list({h["symbol"] for h in history if not h.get("closed")})
    live_quotes = {}
    if open_syms and session_code != "closed":
        if session_code in ("pre", "after"):
            live_quotes.update(fetch_tv_batch_extended_quotes(open_syms, session_code, allow_reg_fallback=True))
        else:
            if FINVIZ_KEY:
                live_quotes.update(fetch_finviz_batch_quotes(open_syms))
            missing_open = [s_o for s_o in open_syms if s_o not in live_quotes]
            if missing_open:
                live_quotes.update(fetch_tv_batch_extended_quotes(missing_open, session_code, allow_reg_fallback=True))

    for h in history:
        if not h.get("session") or h.get("session") not in ("pre", "regular", "after"):
            h["session"] = _infer_session_from_ksa_time(h.get("scanned_at"))
        if not h.get("session_label"):
            h["session_label"] = SESSION_LABELS_AR.get(h["session"], "السوق الرسمي")
        trk_h = h.get("track")
        is_momentum = trk_h in ("momentum", "spark")
        stop_mult = SPARK_STOP_MULT if trk_h == "spark" else (MOMENTUM_STOP_MULT if trk_h == "momentum" else PIVOT_STOP_MULT)
        stop_pct_limit = -6.0 if is_momentum else -8.0

        sig_base = float(h.get("signal_price") or h.get("entry") or 1.0)
        if sig_base <= 0:
            sig_base = 1.0
        lim_entry = float(h.get("entry") or sig_base)
        if lim_entry <= 0 or lim_entry > sig_base:
            lim_entry = sig_base

        if h.get("status") == "حقق الهدف":
            h["status"] = "حقق هدف 30%" if (h.get("max_pct") or 0) >= 30.0 else "حقق هدف 20%"

        sig_date = h.get("date", today_str)
        sig_ny_date = h.get("ny_date") or sig_date
        h["ny_date"] = sig_ny_date

        session_ended = (sig_ny_date < ny_today) or (sig_ny_date == ny_today and ny_mins >= 1200)
        try:
            days_elapsed = (datetime.strptime(ny_today, "%Y-%m-%d") - datetime.strptime(sig_ny_date, "%Y-%m-%d")).days
        except Exception:
            days_elapsed = 0
        pivot_expired = (not is_momentum) and (days_elapsed >= PIVOT_MAX_HOLD_DAYS)

        # الحفاظ التام على الصفقات المغلقة مسبقاً دون المساس بأرقامها التاريخية
        if h.get("closed"):
            if h.get("status") == "نشط":
                h["status"] = "محايد (انتهى اليوم)" if is_momentum else "محايد (انتهت المدة)"
            continue

        is_spark = (trk_h == "spark")
        t1_m, t2_m, t3_m = get_track_target_mults(trk_h)
        t1_pct = round((t1_m - 1.0) * 100.0, 1)  # 20.0 للكل
        t2_pct = round((t2_m - 1.0) * 100.0, 1)  # 50.0 للانفجار/الطرح | 35.0 للزخم والارتكاز
        t3_pct = round((t3_m - 1.0) * 100.0, 1)  # 100.0 للانفجار/الطرح | 60.0 للزخم والارتكاز

        lbl_t1 = "حقق هدف 20%"
        lbl_t2 = "حقق هدف 50%" if is_spark else "حقق هدف 35%"
        lbl_t3 = "حقق هدف 100%" if is_spark else "حقق هدف 60%"

        filled_entry = bool(h.get("filled_at_entry") or (lim_entry >= sig_base))
        base = lim_entry if filled_entry else sig_base

        hw_trig_pct = HALFWAY_LOCK_TRIGGER_SPARK if is_spark else HALFWAY_LOCK_TRIGGER_STD
        hw_lock_pct = HALFWAY_LOCK_PROFIT_SPARK if is_spark else HALFWAY_LOCK_PROFIT_STD
        t1_floor_pct = TRAIL_FLOOR_T1_SPARK_PCT if is_spark else TRAIL_FLOOR_T1_STD_PCT
        t2_floor_pct = TRAIL_FLOOR_T2_SPARK_PCT if is_spark else TRAIL_FLOOR_T2_STD_PCT
        lbl_hw = f"حجز ربح (+{hw_lock_pct:.1f}%)"

        def _levels_for(b_ref):
            return (
                round_px(b_ref * (1.0 + BREAKEVEN_TRIGGER_PCT / 100.0)),
                round_px(b_ref * (1.0 + hw_trig_pct / 100.0)),
                round_px(b_ref * (1.0 + hw_lock_pct / 100.0)),
                round_px(b_ref * t1_m),
                round_px(b_ref * (1.0 + t1_floor_pct / 100.0)),
                round_px(b_ref * t2_m),
                round_px(b_ref * (1.0 + t2_floor_pct / 100.0)),
                round_px(b_ref * t3_m),
                round_px(b_ref * stop_mult)
            )

        be_trigger, hw_trigger, hw_floor, t1, t1_floor, t2, t2_floor, t3, orig_stop = _levels_for(base)
        prev_status = str(h.get("status") or "نشط")
        prev_max = float(h.get("max_pct") or 0.0)

        if is_spark:
            prev_hit_t3 = ("100%" in prev_status) or (prev_max >= 100.0)
            prev_hit_t2 = prev_hit_t3 or ("50%" in prev_status) or (prev_max >= 50.0)
            prev_hit_t1 = prev_hit_t2 or ("20%" in prev_status) or ("30%" in prev_status) or (prev_max >= 20.0)
        else:
            prev_hit_t3 = ("60%" in prev_status) or (prev_max >= 60.0)
            prev_hit_t2 = prev_hit_t3 or ("35%" in prev_status) or (prev_max >= 35.0)
            prev_hit_t1 = prev_hit_t2 or ("20%" in prev_status) or (prev_max >= 20.0)

        prev_hw_armed = bool(h.get("hw_armed") or "حجز ربح" in prev_status or prev_hit_t1 or (prev_max >= hw_trig_pct))
        prev_be_armed = bool(h.get("be_armed") or prev_hw_armed or (prev_max >= BREAKEVEN_TRIGGER_PCT))

        hit_t1 = False
        hit_t2 = False
        hit_t3 = False
        hw_armed = False
        be_armed = False
        hit_stop = False
        locked_t2_profit = False
        locked_t1_profit = False
        locked_hw_profit = False
        locked_early_breakeven = False

        start_ny = _parse_history_start_ny(h)

        try:
            live_tick = None
            if session_code != "closed" and h["symbol"] in live_quotes and live_quotes[h["symbol"]].get("price"):
                live_tick = round_px(live_quotes[h["symbol"]]["price"])

            curr = live_tick if live_tick else round_px(h.get("current_price") or base)
            to_day_q = sig_ny_date if is_momentum else ny_today
            merged_5m = fetch_merged_intraday_5m(h["symbol"], sig_ny_date, to_day_q, yf_period="5d")

            post_bars = []
            for r in merged_5m:
                r_dt = r["dt_ny"]
                r_day = r_dt.strftime("%Y-%m-%d")
                if is_momentum and r_day != sig_ny_date:
                    continue
                if not is_momentum and r_day < sig_ny_date:
                    continue
                if start_ny is not None and r_dt < start_ny:
                    continue
                post_bars.append(r)

            if live_tick and live_tick > 0:
                post_bars.append({
                    "open": live_tick,
                    "high": live_tick,
                    "low": live_tick,
                    "close": live_tick
                })

            walk_entry = bool(lim_entry >= sig_base)
            if walk_entry != filled_entry:
                base = lim_entry if walk_entry else sig_base
                be_trigger, hw_trigger, hw_floor, t1, t1_floor, t2, t2_floor, t3, orig_stop = _levels_for(base)
            high_win = base if post_bars else max(base, curr)

            if post_bars:
                curr = round_px(post_bars[-1]["close"])
                for b in post_bars:
                    bo = round_px(b.get("open") or b["close"])
                    bh = round_px(b["high"])
                    bl = round_px(b["low"])
                    bc = round_px(b["close"])

                    if (not walk_entry) and (not hit_t1) and bl <= lim_entry:
                        walk_entry = True
                        base = lim_entry
                        be_trigger, hw_trigger, hw_floor, t1, t1_floor, t2, t2_floor, t3, orig_stop = _levels_for(base)

                    high_win = max(high_win, bh)

                    if hit_t2:
                        if bl <= t2_floor:
                            locked_t2_profit = True
                            curr = t2_floor
                            break
                        if bh >= t3:
                            hit_t3 = True
                            break
                    elif hit_t1:
                        if bl <= t1_floor:
                            locked_t1_profit = True
                            curr = t1_floor
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = True
                            break
                        if bh >= t2:
                            hit_t2 = True
                            if bc <= t2_floor:
                                locked_t2_profit = True
                                curr = t2_floor
                                break
                    elif hw_armed:
                        if bl <= hw_floor:
                            locked_hw_profit = True
                            curr = hw_floor
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = True
                            if bc <= t2_floor:
                                locked_t2_profit = True
                                curr = t2_floor
                                break
                        elif bh >= t1:
                            hit_t1 = True
                            if bc <= t1_floor:
                                locked_t1_profit = True
                                curr = t1_floor
                                break
                    elif be_armed:
                        if bl <= base:
                            locked_early_breakeven = True
                            curr = base
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = hw_armed = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = hw_armed = True
                            if bc <= t2_floor:
                                locked_t2_profit = True
                                curr = t2_floor
                                break
                        elif bh >= t1:
                            hit_t1 = hw_armed = True
                            if bc <= t1_floor:
                                locked_t1_profit = True
                                curr = t1_floor
                                break
                        elif bh >= hw_trigger:
                            hw_armed = True
                            if bc <= hw_floor:
                                locked_hw_profit = True
                                curr = hw_floor
                                break
                    else:
                        if bl <= orig_stop:
                            hit_stop = True
                            curr = orig_stop
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = hw_armed = be_armed = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = hw_armed = be_armed = True
                            if bc <= t2_floor:
                                locked_t2_profit = True
                                curr = t2_floor
                                break
                        elif bh >= t1:
                            hit_t1 = hw_armed = be_armed = True
                            if bc <= t1_floor:
                                locked_t1_profit = True
                                curr = t1_floor
                                break
                        elif bh >= hw_trigger:
                            hw_armed = be_armed = True
                            if bc <= hw_floor:
                                locked_hw_profit = True
                                curr = hw_floor
                                break
                        elif bh >= be_trigger:
                            be_armed = True
                            if bc <= base:
                                locked_early_breakeven = True
                                curr = base
                                break

            filled_entry = bool(walk_entry or filled_entry)
            if filled_entry and base != lim_entry:
                base = lim_entry
                be_trigger, hw_trigger, hw_floor, t1, t1_floor, t2, t2_floor, t3, orig_stop = _levels_for(base)

            if not hit_stop:
                hit_t3 = bool(hit_t3 or prev_hit_t3)
                hit_t2 = bool(hit_t2 or prev_hit_t2 or hit_t3)
                hit_t1 = bool(hit_t1 or prev_hit_t1 or hit_t2)
                hw_armed = bool(hw_armed or prev_hw_armed or hit_t1)
                be_armed = bool(be_armed or prev_be_armed or hw_armed)
                if not hit_t3:
                    if hit_t2 and curr <= t2_floor:
                        locked_t2_profit = True
                        curr = t2_floor
                    elif hit_t1 and (not hit_t2) and curr <= t1_floor:
                        locked_t1_profit = True
                        curr = t1_floor
                    elif hw_armed and (not hit_t1) and curr <= hw_floor:
                        locked_hw_profit = True
                        curr = hw_floor
                    elif be_armed and (not hw_armed) and curr <= base:
                        locked_early_breakeven = True
                        curr = base

            h["filled_at_entry"] = bool(filled_entry)
            h["ref_price"] = round_px(base)
            h["be_armed"] = bool(be_armed)
            h["hw_armed"] = bool(hw_armed)
            h["target10"] = t1
            h["target20"] = t2
            h["target30"] = t3

            if hit_t3:
                h["stop"] = t3
            elif hit_t2:
                h["stop"] = t2_floor
            elif hit_t1:
                h["stop"] = t1_floor
            elif hw_armed:
                h["stop"] = hw_floor
            elif be_armed:
                h["stop"] = round_px(base)
            else:
                h["stop"] = orig_stop

            h["current_price"] = curr
            h["change_pct"] = round(((curr - base) / base) * 100, 1)
            win_max_pct = round(((high_win - base) / base) * 100, 1)
            if not hit_stop:
                h["max_pct"] = max(prev_max, win_max_pct)
            else:
                h["max_pct"] = max(prev_max, 0.0)

            should_expire = (session_ended if is_momentum else pivot_expired)
            if hit_t3 or (not hit_stop and h["max_pct"] >= t3_pct):
                h["status"] = lbl_t3
                h["closed"] = True
            elif hit_stop:
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            elif hit_t2 or h["max_pct"] >= t2_pct:
                h["status"] = lbl_t2
                if locked_t2_profit or should_expire:
                    h["closed"] = True
            elif hit_t1 or h["max_pct"] >= t1_pct:
                h["status"] = lbl_t1
                if locked_t1_profit or should_expire:
                    h["closed"] = True
            elif locked_hw_profit or (hw_armed and should_expire):
                h["current_price"] = round_px(max(curr, hw_floor)) if (should_expire and not locked_hw_profit) else hw_floor
                h["change_pct"] = round(max(h["change_pct"], hw_lock_pct), 1) if (should_expire and not locked_hw_profit) else hw_lock_pct
                h["status"] = lbl_hw
                h["closed"] = True
            elif locked_early_breakeven or (be_armed and (not hw_armed) and curr <= base):
                h["current_price"] = round_px(base)
                h["change_pct"] = 0.0
                h["status"] = "محايد (تأمين الدخول)"
                h["closed"] = True
            elif (not be_armed) and (curr <= orig_stop or h["change_pct"] <= stop_pct_limit):
                h["current_price"] = orig_stop
                h["change_pct"] = round(((orig_stop - base) / base) * 100, 1)
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            else:
                if is_momentum and session_ended:
                    h["status"] = "محايد (انتهى اليوم)"
                    h["closed"] = True
                elif pivot_expired:
                    h["status"] = "محايد (انتهت المدة)"
                    h["closed"] = True
                else:
                    h["status"] = f"نشط (ربح محجوز +{hw_lock_pct:.1f}%)" if hw_armed else ("نشط (مؤمّن)" if be_armed else "نشط")
        except Exception:
            if is_momentum and session_ended and not prev_hit_t1:
                h["status"] = "محايد (انتهى اليوم)"
                h["closed"] = True
            elif pivot_expired and not prev_hit_t1:
                h["status"] = "محايد (انتهت المدة)"
                h["closed"] = True
            continue
    return history


# ==================== MAIN CANDIDATE EVALUATION ====================

def fetch_candidates(session, incumbent_syms=None, history=None):
    HARD_DISQUALIFIED_SYMS.clear()
    IPO_TODAY_SYMS.clear()
    POLYGON_CONFIRMED_IPO_SYMS.clear()
    TODAY_IPO_META.clear()
    TODAY_IPO_WATCH_LIST.clear()
    inc_set = set(incumbent_syms or ())
    build_ticker_memory(history or [])
    refresh_iwm_regime(session["code"])
    print(f"[SESSION] Active market session: {session['label']}")
    res = get_candidate_list(session)
    if not res:
        return []

    valid_items = {}
    for item in res:
        if not isinstance(item, dict):
            continue
        desc = f"{item.get('sector','')} {item.get('industry','')} {item.get('companyName','')}".lower()
        if any(k in desc for k in EXCLUDED_KEYWORDS):
            continue
        sym = item.get("symbol")
        if sym:
            valid_items[sym] = item

    symbols = list(valid_items.keys())
    if not symbols:
        return []

    load_ibkr_short_data()
    ext_snap = fetch_extended_hours_snapshot(valid_items, session["code"])

    batch_df = None
    single_mode = len(symbols) == 1
    try:
        batch_df = yf.download(
            tickers=symbols if not single_mode else symbols[0],
            period="6mo",
            interval="1d",
            group_by="ticker",
            prepost=False,
            threads=True,
            progress=False
        )
    except Exception as e:
        print(f"[YF] Batch download error: {e}")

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
    is_power_hour = (session["code"] == "regular" and ny_mins_scan >= 900)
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
            prev_close = float(close.iloc[-2]) if len(close) >= 2 else (parse_num(item.get("prev_close")) or hist_last)

            if sym in ext_snap:
                price = round_px(ext_snap[sym]["price"])
                day_change_pct = float(ext_snap[sym]["pct"])
                curr_vol = float(ext_snap[sym]["vol"] or 0.0)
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

            today_open = float(_safe_series(df, "Open").iloc[-1]) if (bars_count > 0 and "Open" in df and not _safe_series(df, "Open").empty) else prev_close
            above_open = (today_open <= 0) or (price >= today_open * 0.995)

            if not close.empty:
                close_live = close.copy()
                close_live.iloc[-1] = price
                rsi = calc_rsi(close_live) or item.get("rsi_fv")
                macd_bull = calc_macd_bullish(close_live)
                ma20 = round_px(float(close_live.rolling(20).mean().iloc[-1])) if len(close_live) >= 20 else round_px(float(close_live.mean()))
            else:
                rsi = item.get("rsi_fv")
                macd_bull = False
                ma20 = round_px(float(item.get("sma20_hint") or price))

            vwap = item.get("vwap_hint") or calc_vwap(df) or price
            vwap = round_px(vwap)

            hint_flt = item.get("float_num") or FLOAT_CACHE.get(sym)
            has_candle_confirm, candle_signals = analyze_candle_behavior(df, live_price=price, live_vol=curr_vol, float_num=hint_flt)

            runup_3d = 0.0
            if len(close) >= 4 and float(close.iloc[-4]) > 0:
                runup_3d = ((price - float(close.iloc[-4])) / float(close.iloc[-4])) * 100.0
            daily_high_now = max(float(high_s.iloc[-1]), price) if not high_s.empty else price
            daily_peak_spike = (((daily_high_now - prev_close) / prev_close) * 100.0) if prev_close > 0 else day_change_pct
            daily_drawdown = (((daily_high_now - price) / daily_high_now) * 100.0) if daily_high_now > 0 else 0.0

            mcap_item = parse_num(item.get("marketCap"))
            if mcap_item is not None and mcap_item > MAX_MARKET_CAP_SMALL and not is_ipo_today:
                continue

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
            min_mom_dvol = MIN_DOLLAR_VOL_MOM_EXT if scode in ("pre", "after") else (260_000.0 if ny_mins_scan < 605 else 380_000.0)
            mom_dvol_ok = (dollar_vol >= min_mom_dvol)
            min_spk_dvol = MIN_DOLLAR_VOL_SPARK_EXT if scode in ("pre", "after") else MIN_DOLLAR_VOL_SPARK_REG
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

            # 2ب. شرارة القاعدة الهادئة المبكرة جداً (+1.8% إلى < +4.2% قبل عتبة الزخم) على فلوت شحيح (<= 6.5M) وبشرط انفجار شمعة 5د إلزامياً
            min_spk_vol = 30_000 if scode in ("pre", "after") else 65_000
            if (
                track is None
                and not already_flew_std
                and MIN_PRICE_SPARK <= price <= MAX_PRICE_SPARK
                and 1.8 <= day_change_pct < session["min_spike_pct"]
                and curr_vol >= min_spk_vol
                and spk_dvol_ok
                and above_open
                and vwap_precheck_ok
                and (hint_flt is not None and hint_flt <= 6_500_000)
                and rvol >= 1.8
            ):
                track = "spark"
                needs_5m_confirm = True
                status = f"⚡ مرشح ولادة انفجار (+{day_change_pct:.0f}%)"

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

            if track is None:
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
            recent_low = float(low_s.tail(2).min()) if not low_s.empty else price * 0.96
            if track == "pivot":
                entry = round_px(min(price, max(recent_low * 0.995, price * 0.965)))
            else:
                entry = round_px(price * 0.988)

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
                "symbol": sym, "name": item.get("companyName", ""), "price": price,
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
    pool = enrich_with_intraday_vwap(pool)

    filtered_pool = []
    for s in pool:
        if s.get("dead_tape_15m") is True:
            HARD_DISQUALIFIED_SYMS.add(s["symbol"])
            print(f"[CROWD TAPE SHIELD] Dropped {s['symbol']} -> {s.get('dead_reason', 'inactive_tape')}")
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

    selected = select_and_rank_stocks(filtered_pool, session, incumbent_syms=inc_set)
    selected = translate_stock_news(selected)

    mom_c = sum(1 for s in selected if s["track"] == "momentum")
    piv_c = sum(1 for s in selected if s["track"] == "pivot")
    spk_c = sum(1 for s in selected if s["track"] == "spark")
    print(f"[SCANNER] Selected {len(selected)} elite stocks (Momentum: {mom_c}, Pivot: {piv_c}, Spark/Explosion/IPO: {spk_c})")
    return selected




# ==================== GEMINI CHALLENGER ENGINE v4.5 ("ولادة الموجة 1 + كمين الموجة 2 + علم تدوير الفلوت") ====================

def register_ai_signals(ai_history, ai_stocks, today_str, session_code="regular"):
    """تسجيل صفقات قناص جيميناي v4.5: مقاعد دوّارة (3 رسمي / 1 ممتد)، وقف مرن (-6% تحت $1.50 / -4.5% فوقه)، وسُلّم +15%/+30%/+60%"""
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []
    if session_code == "closed" or is_dead_zone_for_new_intraday(session_code, ny_mins) or is_opening_bell_chaos(session_code, ny_mins):
        return ai_history

    existing_keys = {(h["symbol"], h.get("ny_date") or h.get("date")) for h in (ai_history or [])}
    today_ai_entries = [h for h in (ai_history or []) if (h.get("ny_date") or h.get("date")) == ny_today]
    today_count = len(today_ai_entries)
    sess_ai_entries = [h for h in today_ai_entries if h.get("session") == session_code]
    sess_ai_count = len(sess_ai_entries)
    open_ai_now = sum(1 for h in sess_ai_entries if not h.get("closed"))
    ai_stops_sess = sum(1 for h in sess_ai_entries if "الوقف" in str(h.get("status") or ""))
    req_ai_score = MIN_GRADE_A_PLUS_SCORE if ai_stops_sess >= 2 else MIN_GRADE_A_SCORE
    max_open_ai = 3 if session_code == "regular" else 1
    sess_ai_cap = get_ai_session_trade_cap(session_code)
    if today_count >= AI_MAX_DAILY_TRADES or sess_ai_count >= sess_ai_cap or open_ai_now >= max_open_ai:
        return ai_history

    now_ts = int(datetime.now(timezone.utc).timestamp())
    last_ai_ts = max([int(h.get("scanned_ts") or 0) for h in sess_ai_entries], default=0)
    t1_m, t2_m, t3_m = AI_TARGETS_MULT

    added_ai_this_cycle = 0
    ranked_ai = sorted(ai_stocks or [], key=lambda x: float(x.get("score") or 0.0), reverse=True)
    for s in ranked_ai:
        if today_count >= AI_MAX_DAILY_TRADES or sess_ai_count >= sess_ai_cap or open_ai_now >= max_open_ai:
            break
        ai_sc_val = float(s.get("score") or 0.0)
        if ai_sc_val < req_ai_score:
            continue
        if added_ai_this_cycle >= 1 and ai_sc_val < 88.0:
            break
        if last_ai_ts > 0 and (now_ts - last_ai_ts) < AI_SIGNAL_COOLDOWN_SEC and ai_sc_val < 88.0:
            break
        key = (s["symbol"], ny_today)
        if key not in existing_keys:
            base = round_px(s["price"])
            lim_entry = round_px(min(float(s.get("entry") or base), base))
            stop_m_ai = get_ai_stop_mult(base)
            sess_c = s.get("session") if s.get("session") in ("pre", "regular", "after") else session_code
            sess_lbl = SESSION_LABELS_AR.get(sess_c, "السوق الرسمي")
            ai_history.insert(0, {
                "symbol": s["symbol"],
                "track": "gemini",
                "trigger_mode": s.get("trigger_mode") or ("wave1" if s.get("early_5m_ignition") else "wave2"),
                "grade": "A+" if ai_sc_val >= MIN_GRADE_A_PLUS_SCORE else "A",
                "score": round(ai_sc_val, 1),
                "session": sess_c,
                "session_label": sess_lbl,
                "date": today_str,
                "ny_date": ny_today,
                "scanned_at": s.get("scanned_at") or now_ksa().strftime("%I:%M %p"),
                "scanned_ts": now_ts,
                "signal_price": base,
                "entry": lim_entry,
                "ref_price": base,
                "filled_at_entry": (lim_entry >= base),
                "be_armed": False,
                "hw_armed": False,
                "stop": round_px(base * stop_m_ai),
                "target10": round_px(base * t1_m),
                "target20": round_px(base * t2_m),
                "target30": round_px(base * t3_m),
                "current_price": base,
                "change_pct": 0.0,
                "max_pct": 0.0,
                "status": "نشط",
                "closed": False
            })
            existing_keys.add(key)
            today_count += 1
            sess_ai_count += 1
            open_ai_now += 1
            added_ai_this_cycle += 1
            last_ai_ts = now_ts

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    return [h for h in ai_history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]


def update_ai_history(ai_history, ai_stocks, today_str, session_code="regular"):
    """تحديث سجل صفقات جيميناي v4.5: وقف مرن (-6%/-4.5%)، تأمين عند +6.5%، أرضية تنفس حقيقية (+10.5% ثم +22%)، وإخلاء المقعد البارد بعد 45د"""
    ny_now = datetime.now(NY_TZ)
    ny_today = ny_now.strftime("%Y-%m-%d")
    ny_mins = ny_now.hour * 60 + ny_now.minute

    if ny_today < PERF_START_DATE or (ny_today == PERF_START_DATE and ny_mins < 240):
        return []

    ai_history = [
        h for h in (ai_history or [])
        if (h.get("ny_date") or h.get("date") or "") >= PERF_START_DATE
    ]

    if ai_stocks:
        ai_history = register_ai_signals(ai_history, ai_stocks, today_str, session_code)

    cutoff = max(PERF_START_DATE, (now_ksa() - timedelta(days=HISTORY_RETENTION_DAYS)).strftime("%Y-%m-%d"))
    ai_history = [h for h in ai_history if (h.get("ny_date") or h.get("date") or "") >= cutoff][:MAX_HISTORY_ITEMS]

    open_syms = list({h["symbol"] for h in ai_history if not h.get("closed")})
    live_quotes = {}
    if open_syms and session_code != "closed":
        if session_code in ("pre", "after"):
            live_quotes.update(fetch_tv_batch_extended_quotes(open_syms, session_code, allow_reg_fallback=True))
        else:
            if FINVIZ_KEY:
                live_quotes.update(fetch_finviz_batch_quotes(open_syms))
            missing_open = [s_o for s_o in open_syms if s_o not in live_quotes]
            if missing_open:
                live_quotes.update(fetch_tv_batch_extended_quotes(missing_open, session_code, allow_reg_fallback=True))

    t1_m, t2_m, t3_m = AI_TARGETS_MULT
    for h in ai_history:
        h["track"] = "gemini"
        if not h.get("session") or h.get("session") not in ("pre", "regular", "after"):
            h["session"] = _infer_session_from_ksa_time(h.get("scanned_at"))
        if not h.get("session_label"):
            h["session_label"] = SESSION_LABELS_AR.get(h["session"], "السوق الرسمي")

        sig_base = float(h.get("signal_price") or h.get("entry") or 1.0)
        if sig_base <= 0:
            sig_base = 1.0
        lim_entry = float(h.get("entry") or sig_base)
        if lim_entry <= 0 or lim_entry > sig_base:
            lim_entry = sig_base

        sig_date = h.get("date", today_str)
        sig_ny_date = h.get("ny_date") or sig_date
        h["ny_date"] = sig_ny_date
        session_ended = (sig_ny_date < ny_today) or (sig_ny_date == ny_today and ny_mins >= 1200)

        if h.get("closed"):
            if h.get("status") == "نشط":
                h["status"] = "محايد (انتهى اليوم)"
            continue

        filled_entry = bool(h.get("filled_at_entry") or (lim_entry >= sig_base))
        base = lim_entry if filled_entry else sig_base

        def _ai_levels(b_ref):
            stop_m_dyn = get_ai_stop_mult(b_ref)
            return (
                round_px(b_ref * (1.0 + AI_BREAKEVEN_PCT / 100.0)),
                round_px(b_ref * (1.0 + AI_HALFWAY_TRIGGER_PCT / 100.0)),
                round_px(b_ref * (1.0 + AI_HALFWAY_PROFIT_PCT / 100.0)),
                round_px(b_ref * t1_m),
                round_px(b_ref * (1.0 + AI_TRAIL_FLOOR_T1_PCT / 100.0)),
                round_px(b_ref * t2_m),
                round_px(b_ref * (1.0 + AI_TRAIL_FLOOR_T2_PCT / 100.0)),
                round_px(b_ref * t3_m),
                round_px(b_ref * stop_m_dyn)
            )

        be_trigger, hw_trigger, hw_floor, t1, t1_floor_ai, t2, t2_floor_ai, t3, orig_stop = _ai_levels(base)
        prev_status = str(h.get("status") or "نشط")
        prev_max = float(h.get("max_pct") or 0.0)

        prev_hit_t3 = ("60%" in prev_status) or (prev_max >= 60.0)
        prev_hit_t2 = prev_hit_t3 or ("30%" in prev_status) or (prev_max >= 30.0)
        prev_hit_t1 = prev_hit_t2 or ("15%" in prev_status) or (prev_max >= 15.0)
        prev_hw_armed = bool(h.get("hw_armed") or "حجز ربح" in prev_status or prev_hit_t1 or (prev_max >= AI_HALFWAY_TRIGGER_PCT))
        prev_be_armed = bool(h.get("be_armed") or prev_hw_armed or (prev_max >= AI_BREAKEVEN_PCT))

        hit_t1 = hit_t2 = hit_t3 = hw_armed = be_armed = hit_stop = False
        locked_t2 = locked_t1 = locked_hw = locked_be = False
        start_ny = _parse_history_start_ny(h)

        try:
            live_tick = None
            if session_code != "closed" and h["symbol"] in live_quotes and live_quotes[h["symbol"]].get("price"):
                live_tick = round_px(live_quotes[h["symbol"]]["price"])

            curr = live_tick if live_tick else round_px(h.get("current_price") or base)
            merged_5m = fetch_merged_intraday_5m(h["symbol"], sig_ny_date, sig_ny_date, yf_period="5d")

            post_bars = []
            for r in merged_5m:
                r_dt = r["dt_ny"]
                if r_dt.strftime("%Y-%m-%d") != sig_ny_date:
                    continue
                if start_ny is not None and r_dt < start_ny:
                    continue
                post_bars.append(r)

            if live_tick and live_tick > 0:
                post_bars.append({"open": live_tick, "high": live_tick, "low": live_tick, "close": live_tick})

            walk_entry = bool(lim_entry >= sig_base)
            if walk_entry != filled_entry:
                base = lim_entry if walk_entry else sig_base
                be_trigger, hw_trigger, hw_floor, t1, t1_floor_ai, t2, t2_floor_ai, t3, orig_stop = _ai_levels(base)
            high_win = base if post_bars else max(base, curr)

            if post_bars:
                curr = round_px(post_bars[-1]["close"])
                for b in post_bars:
                    bo = round_px(b.get("open") or b["close"])
                    bh = round_px(b["high"])
                    bl = round_px(b["low"])
                    bc = round_px(b["close"])

                    if (not walk_entry) and (not hit_t1) and bl <= lim_entry:
                        walk_entry = True
                        base = lim_entry
                        be_trigger, hw_trigger, hw_floor, t1, t1_floor_ai, t2, t2_floor_ai, t3, orig_stop = _ai_levels(base)

                    high_win = max(high_win, bh)

                    if hit_t2:
                        if bl <= t2_floor_ai:
                            locked_t2 = True
                            curr = t2_floor_ai
                            break
                        if bh >= t3:
                            hit_t3 = True
                            break
                    elif hit_t1:
                        if bl <= t1_floor_ai:
                            locked_t1 = True
                            curr = t1_floor_ai
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = True
                            break
                        if bh >= t2:
                            hit_t2 = True
                            if bc <= t2_floor_ai:
                                locked_t2 = True
                                curr = t2_floor_ai
                                break
                    elif hw_armed:
                        if bl <= hw_floor:
                            locked_hw = True
                            curr = hw_floor
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = True
                            if bc <= t2_floor_ai:
                                locked_t2 = True
                                curr = t2_floor_ai
                                break
                        elif bh >= t1:
                            hit_t1 = True
                            if bc <= t1_floor_ai:
                                locked_t1 = True
                                curr = t1_floor_ai
                                break
                    elif be_armed:
                        if bl <= base:
                            locked_be = True
                            curr = base
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = hw_armed = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = hw_armed = True
                            if bc <= t2_floor_ai:
                                locked_t2 = True
                                curr = t2_floor_ai
                                break
                        elif bh >= t1:
                            hit_t1 = hw_armed = True
                            if bc <= t1_floor_ai:
                                locked_t1 = True
                                curr = t1_floor_ai
                                break
                        elif bh >= hw_trigger:
                            hw_armed = True
                            if bc <= hw_floor:
                                locked_hw = True
                                curr = hw_floor
                                break
                    else:
                        if bl <= orig_stop:
                            hit_stop = True
                            curr = orig_stop
                            break
                        if bh >= t3:
                            hit_t3 = hit_t2 = hit_t1 = hw_armed = be_armed = True
                            break
                        if bh >= t2:
                            hit_t2 = hit_t1 = hw_armed = be_armed = True
                            if bc <= t2_floor_ai:
                                locked_t2 = True
                                curr = t2_floor_ai
                                break
                        elif bh >= t1:
                            hit_t1 = hw_armed = be_armed = True
                            if bc <= t1_floor_ai:
                                locked_t1 = True
                                curr = t1_floor_ai
                                break
                        elif bh >= hw_trigger:
                            hw_armed = be_armed = True
                            if bc <= hw_floor:
                                locked_hw = True
                                curr = hw_floor
                                break
                        elif bh >= be_trigger:
                            be_armed = True
                            if bc <= base:
                                locked_be = True
                                curr = base
                                break

            filled_entry = bool(walk_entry or filled_entry)
            if filled_entry and base != lim_entry:
                base = lim_entry
                be_trigger, hw_trigger, hw_floor, t1, t1_floor_ai, t2, t2_floor_ai, t3, orig_stop = _ai_levels(base)

            if not hit_stop:
                hit_t3 = bool(hit_t3 or prev_hit_t3)
                hit_t2 = bool(hit_t2 or prev_hit_t2 or hit_t3)
                hit_t1 = bool(hit_t1 or prev_hit_t1 or hit_t2)
                hw_armed = bool(hw_armed or prev_hw_armed or hit_t1)
                be_armed = bool(be_armed or prev_be_armed or hw_armed)
                if not hit_t3:
                    if hit_t2 and curr <= t2_floor_ai:
                        locked_t2 = True
                        curr = t2_floor_ai
                    elif hit_t1 and (not hit_t2) and curr <= t1_floor_ai:
                        locked_t1 = True
                        curr = t1_floor_ai
                    elif hw_armed and (not hit_t1) and curr <= hw_floor:
                        locked_hw = True
                        curr = hw_floor
                    elif be_armed and (not hw_armed) and curr <= base:
                        locked_be = True
                        curr = base

            h["filled_at_entry"] = bool(filled_entry)
            h["ref_price"] = round_px(base)
            h["be_armed"] = bool(be_armed)
            h["hw_armed"] = bool(hw_armed)
            h["target10"] = t1
            h["target20"] = t2
            h["target30"] = t3

            if hit_t3:
                h["stop"] = t3
            elif hit_t2:
                h["stop"] = t2_floor_ai
            elif hit_t1:
                h["stop"] = t1_floor_ai
            elif hw_armed:
                h["stop"] = hw_floor
            elif be_armed:
                h["stop"] = round_px(base)
            else:
                h["stop"] = orig_stop

            h["current_price"] = curr
            h["change_pct"] = round(((curr - base) / base) * 100, 1)
            win_max_pct = round(((high_win - base) / base) * 100, 1)
            h["max_pct"] = max(prev_max, win_max_pct) if not hit_stop else max(prev_max, 0.0)
            stop_pct_lim = round((get_ai_stop_mult(base) - 1.0) * 100.0, 1)
            elapsed_mins = ((ny_now - start_ny).total_seconds() / 60.0) if (start_ny is not None and sig_ny_date == ny_today) else 0.0

            if hit_t3 or (not hit_stop and h["max_pct"] >= 60.0):
                h["status"] = "حقق هدف 60%"
                h["closed"] = True
            elif hit_stop:
                h["current_price"] = orig_stop
                h["change_pct"] = round(((orig_stop - base) / base) * 100, 1)
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            elif hit_t2 or h["max_pct"] >= 30.0:
                h["status"] = "حقق هدف 30%"
                if locked_t2:
                    h["current_price"] = t2_floor_ai
                    h["change_pct"] = AI_TRAIL_FLOOR_T2_PCT
                    h["closed"] = True
                elif session_ended:
                    h["closed"] = True
            elif hit_t1 or h["max_pct"] >= 15.0:
                h["status"] = "حقق هدف 15%"
                if locked_t1:
                    h["current_price"] = t1_floor_ai
                    h["change_pct"] = AI_TRAIL_FLOOR_T1_PCT
                    h["closed"] = True
                elif session_ended:
                    h["closed"] = True
            elif locked_hw or (hw_armed and session_ended):
                h["current_price"] = round_px(max(curr, hw_floor)) if (session_ended and not locked_hw) else hw_floor
                h["change_pct"] = round(max(h["change_pct"], AI_HALFWAY_PROFIT_PCT), 1) if (session_ended and not locked_hw) else AI_HALFWAY_PROFIT_PCT
                h["status"] = f"حجز ربح (+{AI_HALFWAY_PROFIT_PCT:.1f}%)"
                h["closed"] = True
            elif locked_be or (be_armed and (not hw_armed) and curr <= base):
                h["current_price"] = round_px(base)
                h["change_pct"] = 0.0
                h["status"] = "محايد (تأمين الدخول)"
                h["closed"] = True
            elif (not be_armed) and (curr <= orig_stop or h["change_pct"] <= stop_pct_lim):
                h["current_price"] = orig_stop
                h["change_pct"] = round(((orig_stop - base) / base) * 100, 1)
                h["status"] = "ضرب الوقف"
                h["closed"] = True
            elif (
                session_code == "regular"
                and not session_ended
                and not be_armed
                and elapsed_mins >= AI_STALE_EVICT_MINS
                and h["max_pct"] < AI_STALE_MAX_PEAK_PCT
                and h["change_pct"] <= AI_STALE_EXIT_CHG_PCT
            ):
                h["status"] = f"محايد (إخلاء مقعد بارد {h['change_pct']:+.1f}%)"
                h["closed"] = True
            else:
                if session_ended:
                    h["status"] = "محايد (انتهى اليوم)"
                    h["closed"] = True
                else:
                    h["status"] = f"نشط (ربح محجوز +{AI_HALFWAY_PROFIT_PCT:.1f}%)" if hw_armed else ("نشط (مؤمّن)" if be_armed else "نشط")
        except Exception:
            if session_ended and not prev_hit_t1:
                h["status"] = "محايد (انتهى اليوم)"
                h["closed"] = True
            continue
    return ai_history


def _calc_session_pace_rvol(curr_vol, avg_v10, rvol_hint, scode):
    """معايرة السيولة النسبية (Pace-Adjusted RVOL) حسب وقت الجلسة حتى لا يُظلم البري-ماركت وأول ساعة من السوق"""
    ny_now = datetime.now(NY_TZ)
    ny_mins = ny_now.hour * 60 + ny_now.minute
    if scode == "pre":
        day_frac = max(0.08, min(0.25, (ny_mins - 240) / 1320.0))
    elif scode == "after":
        day_frac = 0.18
    elif scode == "regular":
        day_frac = max(0.18, min(1.0, (ny_mins - 570) / 390.0))
    else:
        day_frac = 1.0
    expected_vol = max((avg_v10 or 0.0) * day_frac, 1.0)
    pace_rv = (curr_vol / expected_vol) if avg_v10 and avg_v10 > 0 else float(rvol_hint or 1.8)
    raw_rv = (curr_vol / avg_v10) if avg_v10 and avg_v10 > 0 else 0.0
    return max(pace_rv, raw_rv, float(rvol_hint or 0.0))


def evaluate_ai_second_wave_candidate(sym, item, price, prev_close, day_change_pct, curr_vol, rvol, df, session):
    """محرك جيميناي الثلاثي v4.5: (1) ولادة الموجة 1 بمرونة السنتات، (2) كمين الموجة 2 فوق VWAP، (3) علم عصر وتدوير الفلوت — مع معالجة الشمعة الجزئية"""
    scode = session["code"]
    min_ai_req = MIN_SELECT_SCORE_PRE if scode == "pre" else (MIN_SELECT_SCORE_AFTER if scode == "after" else AI_MIN_SCORE)
    if price < AI_MIN_PRICE or price > AI_MAX_PRICE:
        return None
    if day_change_pct < 2.5 or day_change_pct > 95.0:
        return None

    ny_now_chk = datetime.now(NY_TZ)
    ny_m_chk = ny_now_chk.hour * 60 + ny_now_chk.minute
    dollar_vol = round(price * curr_vol, 2)
    min_dvol = (150_000.0 if ny_m_chk < 605 else 200_000.0) if scode in ("regular", "closed") else 120_000.0
    if dollar_vol < min_dvol:
        return None

    min_rv = 2.0 if scode in ("regular", "closed") else 1.9
    if rvol < min_rv:
        return None

    mcap_ai = parse_num(item.get("marketCap"))
    if mcap_ai is not None and mcap_ai > MAX_MARKET_CAP_SMALL:
        return None
    float_num = get_float_num(sym, item.get("marketCap"), price)
    if float_num is None or float_num <= 0:
        return None
    if sym.upper() in REAL_FLOAT_CONFIRMED and float_num > AI_MAX_FLOAT:
        return None
    if sym.upper() not in REAL_FLOAT_CONFIRMED and float_num > AI_MAX_FLOAT_UNCONFIRMED:
        return None

    if check_sec_silent_dilution(sym) is not None:
        return None

    ny_now = datetime.now(NY_TZ)
    today_ny_str = ny_now.strftime("%Y-%m-%d")
    from_str = (ny_now - timedelta(days=3)).strftime("%Y-%m-%d")
    bars = fetch_merged_intraday_5m(sym, from_str, today_ny_str, yf_period="2d")
    if not bars:
        return None

    today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == today_ny_str]
    if scode != "closed" and not today_bars:
        return None
    if not today_bars:
        last_day = bars[-1]["dt_ny"].strftime("%Y-%m-%d")
        today_bars = [b for b in bars if b["dt_ny"].strftime("%Y-%m-%d") == last_day]

    ny_mins_ai = ny_now.hour * 60 + ny_now.minute
    if scode == "regular" and is_opening_bell_chaos("regular", ny_mins_ai):
        return None
    if scode == "pre":
        sess_bars = [b for b in today_bars if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 570]
    elif scode == "after":
        sess_bars = [b for b in today_bars if (b["dt_ny"].hour * 60 + b["dt_ny"].minute) >= 960]
    elif scode == "regular":
        sess_bars = [b for b in today_bars if 570 <= (b["dt_ny"].hour * 60 + b["dt_ny"].minute) < 960]
    else:
        sess_bars = today_bars

    active_sess_bars = [b for b in sess_bars if float(b.get("volume") or 0) > 0]
    active_bars = [b for b in today_bars if float(b.get("volume") or 0) > 0]
    if len(active_sess_bars) < 2 or len(today_bars) < 2:
        return None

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
            return None

    tot_vol = sum(float(b["volume"]) for b in active_bars)
    if tot_vol <= 0:
        return None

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
        return None

    closes_5m = [float(b["close"]) for b in today_bars[:-1]] + [float(price)]
    ema9_5m = round_px(float(pd.Series(closes_5m).ewm(span=9, adjust=False).mean().iloc[-1]))
    close_d_pre = _safe_series(df, "Close") if (df is not None and not df.empty and "Close" in df) else pd.Series(dtype=float)
    daily_rsi_val = calc_rsi(pd.concat([close_d_pre.iloc[:-1], pd.Series([float(price)])], ignore_index=True), 14) if len(close_d_pre) > 15 else item.get("rsi_fv")
    if daily_rsi_val is not None and float(daily_rsi_val) > 76.0:
        return None
    rsi_val = daily_rsi_val if daily_rsi_val is not None else (calc_rsi(pd.Series(closes_5m), 14) if len(closes_5m) > 15 else None)

    vwap_prev = vwap_series[-4] if len(vwap_series) >= 4 else vwap_series[0]
    vwap_rising = (true_vwap >= vwap_prev * 0.998)
    dist_vwap_pct = ((price - true_vwap) / true_vwap) * 100.0
    if dist_vwap_pct < -0.4 or dist_vwap_pct > 7.5 or price < ema9_5m * 0.994 or not vwap_rising:
        return None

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
            if live_bar_chg <= -1.1 or upper_wick >= 0.54:
                return None
            if not (price >= b_open and close_pos >= 0.58) and not (pb_close >= pb_open and pb_pos >= 0.60 and pb_wick < 0.48 and price >= pb_close * 0.994):
                return None
        eff_close_pos = max(close_pos, pb_pos)
    else:
        if scode != "closed":
            if b_close < b_open * 0.998 or price < b_open * 0.998 or upper_wick >= 0.48 or close_pos < 0.58:
                return None
        eff_close_pos = close_pos

    all_act = [b for b in bars if float(b.get("volume") or 0) > 0]
    ign_win = all_act[-3:] if (is_young_partial_bar and len(all_act) >= 3) else (all_act[-2:] if len(all_act) >= 2 else all_act)
    quiet_end = -3 if (is_young_partial_bar and len(all_act) >= 7) else -2
    quiet_b = all_act[-13:quiet_end] if len(all_act) >= 6 else all_act[:-1]
    g_ign = [float(b["volume"]) for b in ign_win if float(b["close"]) >= float(b["open"]) * 0.999]
    rolling_5m_v = float(crowd_meta_ai.get("vol_5m") or 0.0)
    pk_ign_v = max(max(g_ign) if g_ign else 0.0, rolling_5m_v if price >= b_open * 0.998 else 0.0)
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
        if float(b1["close"]) >= float(b1["open"]) and float(b2["close"]) > float(b2["open"]):
            avg_2g = (float(b1["volume"]) + float(b2["volume"])) / 2.0
            if (avg_2g / q_med_v) >= 2.2 and avg_2g >= 18_000:
                two_green_accel = True
                v_surge_5m = max(v_surge_5m, round(avg_2g / q_med_v, 2))

    max_base_rng = 8.0 if price < 1.50 else 6.2
    is_wave1_birth = bool(
        2.5 <= day_change_pct <= 20.0
        and 0.0 <= dist_vwap_pct <= 6.2
        and ((v_surge_5m >= 2.8 and pk_ign_v >= 20_000) or two_green_accel)
        and q_rng <= max_base_rng
        and price >= q_hi * 1.001
        and eff_close_pos >= 0.62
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
        min_w1 = 7.5 if scode in ("regular", "closed") else 5.5
        post_peak_bars = today_bars[peak_idx + 1:]
        if min_w1 <= wave1_spike_pct <= 90.0 and post_peak_bars:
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
            reclaim_vol_expanding = reclaim_bar_vol >= (avg_r * 1.20)
            rsi_5m_now = calc_rsi(pd.Series(closes_5m), 14) if len(closes_5m) > 15 else None
            if (
                (rsi_5m_now is None or float(rsi_5m_now) <= 79.0)
                and 1.5 <= pullback_pct <= 13.0
                and pullback_low >= wave1_mid * 0.97
                and pullback_low > wave1_low * 1.01
                and vol_ratio <= 0.75
                and reclaim_vol_expanding
            ):
                is_wave2_trap = True

    min_sq_rot = 0.25 if scode in ("regular", "closed") else 0.10
    if not is_wave1_birth and not is_wave2_trap:
        recent_8 = active_bars[-8:] if len(active_bars) >= 3 else active_bars
        g8 = [float(b["volume"]) for b in recent_8 if float(b["close"]) >= float(b["open"])]
        r8 = [float(b["volume"]) for b in recent_8 if float(b["close"]) < float(b["open"])]
        avg_g8 = (sum(g8) / len(g8)) if g8 else 0.0
        avg_r8 = (sum(r8) / len(r8)) if r8 else 0.0
        green_dom_8 = (avg_g8 >= avg_r8 * 1.28) if avg_r8 > 0 else (avg_g8 > 0)
        if (
            16.0 <= day_change_pct <= 95.0
            and float_num <= AI_MAX_FLOAT
            and (float_rot_now >= min_sq_rot or rot_15m_now >= 0.025)
            and 0.0 <= dist_vwap_pct <= 5.8
            and hod_drawdown_pct <= 6.2
            and green_dom_8
            and eff_close_pos >= 0.62
        ):
            is_squeeze_flag = True

    if not (is_wave1_birth or is_wave2_trap or is_squeeze_flag):
        return None

    exchange = str(item.get("exchangeShortName") or "nasdaq").lower()
    ce_exch = "nyseamerican" if ("amex" in exchange or "ase" in exchange) else "nasdaq"
    short_info = get_short_info(sym, ce_exch)
    stock_news = fetch_stock_news(sym, translate=False)
    if has_recent_red_flag(stock_news):
        return None
    has_cat = has_fresh_positive_catalyst(stock_news)

    r1, breakdown_head = find_resistances_and_breakdown(df, price)
    is_runner, best_spike = check_former_runner(df)
    close_d = _safe_series(df, "Close") if (df is not None and not df.empty and "Close" in df) else pd.Series(dtype=float)
    ma20 = round_px(float(close_d.tail(20).mean())) if not close_d.empty else price

    entry = round_px(min(price, max(true_vwap, price * 0.99)))
    stop_m_ai = get_ai_stop_mult(entry)
    stop_pct_txt = "-6.0%" if stop_m_ai == AI_STOP_MULT_LOW_PX else "-4.5%"
    stop = round_px(entry * stop_m_ai)
    t1_m, t2_m, t3_m = AI_TARGETS_MULT
    t15 = round_px(entry * t1_m)
    t30 = round_px(entry * t2_m)
    t60 = round_px(entry * t3_m)
    room_pct = calc_overhead_room_pct(entry, r1, breakdown_head, ma20, "gemini")
    if room_pct < 11.0 and not (is_squeeze_flag or float_rot_now >= 0.35):
        return None

    ai_score = 33.0
    if is_wave1_birth:
        ai_score += 16.0 if v_surge_5m >= 4.5 else 12.5
        if 0.0 <= dist_vwap_pct <= 4.0:
            ai_score += 6.0
    elif is_squeeze_flag:
        ai_score += 15.0 if float_rot_now >= 0.45 else 12.0
        if hod_drawdown_pct <= 3.0 and 0.0 <= dist_vwap_pct <= 4.2:
            ai_score += 6.0
    else:
        ai_score += 14.5 if vol_ratio <= 0.50 else 10.5
        if 2.0 <= pullback_pct <= 9.0 and 0.0 <= dist_vwap_pct <= 4.5:
            ai_score += 6.0

    fee_num = short_info.get("borrow_fee_num")
    sav_num = short_info.get("short_avail_num")
    ibkr_tight = bool((fee_num is not None and fee_num >= 15.0) or (sav_num is not None and sav_num <= 150_000))
    ibkr_mod = bool((fee_num is not None and fee_num >= 8.0) or (sav_num is not None and sav_num <= 350_000))
    tape_squeeze_prime = bool(float_rot_now >= 0.45 or rot_15m_now >= 0.035)
    tape_squeeze_active = bool(float_rot_now >= 0.18 or rot_15m_now >= 0.018)
    short_squeezer = bool(ibkr_tight or tape_squeeze_prime)

    pressure_pts = 0.0
    if ibkr_tight:
        pressure_pts += 13.0
    elif ibkr_mod:
        pressure_pts += 7.5
    if tape_squeeze_prime:
        pressure_pts += 12.0
    elif tape_squeeze_active:
        pressure_pts += 7.5
    ai_score += min(18.0, pressure_pts)

    if float_num <= 3_500_000:
        ai_score += 15.0
    elif float_num <= 7_000_000:
        ai_score += 12.5
    elif float_num <= 10_000_000:
        ai_score += 9.5
    else:
        ai_score += 5.0

    dvol_5m_live = float(crowd_meta_ai.get("dvol_5m") or 0.0)
    if dollar_vol >= 1_000_000 or dvol_5m_live >= 220_000:
        ai_score += 9.0
    elif dollar_vol >= 300_000 or dvol_5m_live >= 110_000:
        ai_score += 6.5
    else:
        ai_score += 3.5

    if rvol >= 4.5:
        ai_score += 6.0
    elif rvol >= 2.6:
        ai_score += 4.0

    if has_cat:
        ai_score += 8.0
    if is_runner:
        ai_score += 4.0
    if room_pct >= 18.0:
        ai_score += 5.0
    if 0.35 <= price <= 1.50 and float_num <= 8_000_000:
        ai_score += 7.0
    elif 1.50 < price <= 3.50 and float_num <= 8_000_000:
        ai_score += 5.5

    ai_score += float(TICKER_MEMORY_MAP.get(sym.upper(), 0.0)) * 0.5
    ai_score += float(IWM_REGIME_SCORE)
    ai_score = round(max(0.0, min(ai_score, 100.0)), 1)
    if ai_score < min_ai_req:
        return None

    conf_pct = int(round(52 + ai_score * 0.42))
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
        grade = "A+ (علم انفجار وتدوير فلوت)" if ai_score >= MIN_GRADE_A_PLUS_SCORE else "A (عصر فلوت فوق VWAP)"
        status = f"💥 علم تدوير فلوت {float_rot_now * 100:.0f}% فوق VWAP (+{day_change_pct:.0f}%)"
        forecast = (
            f"يدور السهم فلوته الشحيح بسرعة عالية ({float_rot_now * 100:.0f}% اليوم) متماسكاً في علم ضيق ملاصق للـ VWAP الصاعد (${true_vwap}) وقرب قمة الجلسة؛ "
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
        "rsi": round(float(rsi_val), 1) if rsi_val is not None else "—",
        "ma20": ma20,
        "vwap": true_vwap,
        "ema9_5m": ema9_5m,
        "rvol": round(float(rvol), 2),
        "float": format_shares(float_num),
        "volume": format_shares(curr_vol),
        "dollar_vol": dollar_vol,
        "float_rotation": round(float_rot_now, 2),
        "former_runner": is_runner,
        "max_spike": best_spike,
        "ce_exchange": ce_exch,
        "entry": entry,
        "stop": stop,
        "target10": t15,
        "target20": t30,
        "target30": t60,
        "score": ai_score,
        "confidence_pct": conf_pct,
        "confidence_grade": grade,
        "forecast": forecast,
        "sector": item.get("industry", "غير محدد"),
        "scanned_at": now_ksa().strftime("%I:%M %p"),
        "news": stock_news
    }
    obj.update(short_info)
    return obj


def fetch_ai_challenger_picks(session, prev_ai_stocks, ai_history, ny_today_str):
    """تشغيل قناص جيميناي v4.5 بوعاء رصد مستقل تماماً، أولوية للفلوت الخفيف، و3 مقاعد دوّارة في السوق الرسمي"""
    scode = session["code"]
    today_entries = [h for h in (ai_history or []) if (h.get("ny_date") or h.get("date")) == ny_today_str]
    closed_today_ai = {h["symbol"] for h in today_entries if h.get("closed")}
    open_today_ai = {h["symbol"]: h for h in today_entries if not h.get("closed")}

    max_open_slots = 3 if scode in ("regular", "closed") else 1
    remaining_bullets = max(0, max_open_slots - len(open_today_ai))

    kept_prev = []
    if prev_ai_stocks and scode != "closed":
        prev_syms = [x["symbol"] for x in prev_ai_stocks if x.get("symbol") and x["symbol"] not in closed_today_ai and x.get("session") == scode]
        live_q = {}
        if prev_syms:
            if scode in ("pre", "after"):
                live_q.update(fetch_tv_batch_extended_quotes(prev_syms, scode, allow_reg_fallback=True))
            elif FINVIZ_KEY:
                live_q.update(fetch_finviz_batch_quotes(prev_syms))
        for x in prev_ai_stocks:
            sym = x.get("symbol")
            if not sym or sym in closed_today_ai or x.get("session") != scode:
                continue
            curr_p = parse_num((live_q.get(sym) or {}).get("price")) or float(x.get("price") or 0)
            stop_p = float(x.get("stop") or 0)
            vwap_p = float(x.get("vwap") or 0)
            if curr_p > 0 and (curr_p <= stop_p or (vwap_p > 0 and curr_p < vwap_p * 0.982)):
                continue
            x["price"] = round_px(curr_p)
            x["track"] = "gemini"
            if sym in open_today_ai:
                x["stop"] = open_today_ai[sym].get("stop", x["stop"])
            kept_prev.append(x)

    if scode != "closed" and remaining_bullets <= 0:
        print(f"[GEMINI SNIPER v4.5] Open seats full for {scode} ({ny_today_str}). Holding active picks.")
        return translate_stock_news(kept_prev[:max_open_slots])

    valid_items = _LAST_UNIVERSE_CTX.get("valid_items") or {}
    ext_snap = _LAST_UNIVERSE_CTX.get("ext_snap") or {}
    batch_df = _LAST_UNIVERSE_CTX.get("batch_df")
    single_mode = bool(_LAST_UNIVERSE_CTX.get("single_mode"))

    if not valid_items:
        return translate_stock_news(kept_prev[:max_open_slots])

    pre_shortlist = []
    kept_syms = {x["symbol"] for x in kept_prev}
    ny_m_p = datetime.now(NY_TZ).hour * 60 + datetime.now(NY_TZ).minute
    min_dv = (150_000.0 if ny_m_p < 605 else 200_000.0) if scode in ("regular", "closed") else 120_000.0
    min_rv_gate = 2.0 if scode in ("regular", "closed") else 1.9

    for sym, item in valid_items.items():
        if sym in closed_today_ai or sym in kept_syms:
            continue
        if scode in ("pre", "after") and sym not in ext_snap:
            continue
        df = extract_symbol_df(batch_df, sym, single_mode=single_mode, min_bars=1)
        bars_count = len(df) if (df is not None and not df.empty) else 0
        close = _safe_series(df, "Close") if (bars_count > 0 and "Close" in df) else pd.Series(dtype=float)
        vol_s = _safe_series(df, "Volume") if (bars_count > 0 and "Volume" in df) else pd.Series(dtype=float)
        hist_last = float(close.iloc[-1]) if not close.empty else float(item.get("live_price") or 0)
        prev_close = float(close.iloc[-2]) if len(close) >= 2 else (parse_num(item.get("prev_close")) or hist_last)

        if sym in ext_snap:
            price = round_px(ext_snap[sym]["price"])
            day_chg = float(ext_snap[sym]["pct"])
            curr_vol = float(ext_snap[sym]["vol"] or 0.0)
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

        if price < AI_MIN_PRICE or price > AI_MAX_PRICE:
            continue
        if day_chg < 2.5 or day_chg > 95.0:
            continue
        dvol = price * curr_vol
        if dvol < min_dv:
            continue
        avg_v10 = float(vol_s.tail(10).mean()) if len(vol_s) >= 3 else 0.0
        rv = calc_pace_adjusted_rvol(curr_vol, avg_v10, item.get("rvol_fv"), scode)
        if rv < min_rv_gate:
            continue

        flt_hint = item.get("float_num") or FLOAT_CACHE.get(sym)
        if flt_hint and sym.upper() in REAL_FLOAT_CONFIRMED and flt_hint > AI_MAX_FLOAT:
            continue
        flt_boost = 18.0 if (flt_hint and flt_hint <= 4_500_000) else (12.0 if (flt_hint and flt_hint <= 10_000_000) else 2.0)
        rot_boost = min((curr_vol / flt_hint) * 16.0, 20.0) if (flt_hint and flt_hint > 0) else 0.0
        px_sweet_boost = 8.0 if (0.35 <= price <= 1.60) else 3.0
        early_pref = 12.0 if (3.0 <= day_chg <= 18.0) else (8.0 if day_chg <= 45.0 else 5.0)
        burst_15m_b = 10.0 if (item.get("tv_15m_burst") or item.get("unusual_vol_signal")) else 0.0
        rank_hint = flt_boost + rot_boost + px_sweet_boost + early_pref + burst_15m_b + min(rv, 15.0) * 2.8 + min(dvol / 250_000.0, 18.0)
        pre_shortlist.append((rank_hint, sym, item, price, prev_close, day_chg, curr_vol, rv, df))

    pre_shortlist.sort(key=lambda x: x[0], reverse=True)
    ai_top_slice = pre_shortlist[:38]
    if scode != "closed" and ai_top_slice:
        ai_syms_b = [x[1] for x in ai_top_slice]
        fetch_tv_live_crowd_metrics(ai_syms_b)
        fetch_batch_1m_crowd_bars(ai_syms_b)
    ai_qualified = []
    for _, sym, item, price, prev_close, day_chg, curr_vol, rv, df in ai_top_slice:
        try:
            cand = evaluate_ai_second_wave_candidate(sym, item, price, prev_close, day_chg, curr_vol, rv, df, session)
            if cand:
                ai_qualified.append(cand)
        except Exception as e:
            print(f"[GEMINI SNIPER v4.5] Eval error ({sym}): {e}")
            continue

    ai_qualified.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
    cap_now = max_open_slots
    slots_for_new = cap_now if scode == "closed" else min(remaining_bullets, max(0, cap_now - len(kept_prev)))
    combined_ai = kept_prev + ai_qualified[:slots_for_new]
    combined_ai.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
    final_ai = translate_stock_news(combined_ai[:cap_now])
    print(f"[GEMINI SNIPER v4.5] Selected {len(final_ai)} elite picks (Remaining open seats before scan: {remaining_bullets})")
    return final_ai


def run_scan_cycle(include_slow_tabs=True, prev_data_override=None):
    """تشغيل دورة مسح كاملة وفق قواعد الحصص المرنة وسُلّم الأرقام الكبيرة ومراقبة الطروحات اللحظية"""
    _INTRADAY_5M_CACHE.clear()
    _INTRADAY_1M_CACHE.clear()
    _TV_CROWD_METRICS_CACHE.clear()
    t_ksa = now_ksa()
    today_str = t_ksa.strftime("%Y-%m-%d")
    session = get_market_session()
    live_tag = " • بث لحظي ⚡" if not include_slow_tabs else ""
    updated_str = f"{t_ksa.strftime('%Y-%m-%d | %I:%M:%S %p')} بتوقيت السعودية ({session['label']}{live_tag})"

    old_data = prev_data_override if isinstance(prev_data_override, dict) else load_existing_data()
    ny_today_str = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    old_ny_date = old_data.get("ny_date") or old_data.get("date")

    challenge_started_ts = old_data.get("challenge_started_ts")
    challenge_started_at = old_data.get("challenge_started_at")
    if not challenge_started_ts:
        challenge_started_ts = int(datetime.now(timezone.utc).timestamp()) - 10
        challenge_started_at = f"{t_ksa.strftime('%Y-%m-%d | %I:%M %p')} بتوقيت السعودية"

    history = update_history(old_data.get("history", []), [], today_str, session["code"])
    ai_history = update_ai_history(old_data.get("ai_history", []), [], today_str, session["code"])

    closed_today_syms = {
        h["symbol"] for h in history
        if h.get("closed") and (h.get("ny_date") == ny_today_str or h.get("date") == today_str)
    }

    prev_stocks = []
    incumbent_syms = set()
    if old_ny_date == ny_today_str and session["code"] != "closed":
        for x in old_data.get("stocks", []):
            sym = x.get("symbol")
            if not sym or sym in closed_today_syms:
                continue
            if x.get("track") == "pivot" and session.get("max_pivot", 0) <= 0:
                continue
            if x.get("track") in ("momentum", "spark") and x.get("session") != session["code"]:
                continue
            prev_stocks.append(x)
            incumbent_syms.add(sym)
        # ضمان عدم اختفاء الصفقات المفتوحة حالياً في مستوانا من شاشة الرادار بسبب رمشة مسحة واحدة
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
                if h_open.get("track") in ("momentum", "spark") and h_open.get("session") != session["code"]:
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
    max_tot_s = int(session.get("max_total") or MAX_RADAR_TOTAL)
    final_mom = [s for s in valid_final if s.get("track") == "momentum"][:int(session.get("max_momentum", MAX_RADAR_MOMENTUM))]
    final_piv = [s for s in valid_final if s.get("track") == "pivot"][:int(session.get("max_pivot", MAX_RADAR_PIVOT))]
    final_spk = [s for s in valid_final if s.get("track") == "spark"][:int(session.get("max_spark", MAX_RADAR_SPARK))]
    stocks = sorted(final_mom + final_piv + final_spk, key=lambda x: float(x.get("score") or 0), reverse=True)[:max_tot_s]
    stocks = translate_stock_news(stocks)
    history = register_new_signals(history, stocks, today_str, session["code"])

    prev_ai_stocks = old_data.get("ai_stocks", []) if (old_ny_date == ny_today_str and session["code"] != "closed") else []
    ai_stocks = fetch_ai_challenger_picks(session, prev_ai_stocks, ai_history, ny_today_str)
    ai_history = register_ai_signals(ai_history, ai_stocks, today_str, session["code"])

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

    output = {
        "date": today_str,
        "ny_date": ny_today_str,
        "updated_at": updated_str,
        "session": session["label"],
        "circuit_breaker_aplus": bool(stops_today_u >= CIRCUIT_BREAKER_STOPS),
        "market_pulse": market_pulse,
        "challenge_started_ts": challenge_started_ts,
        "challenge_started_at": challenge_started_at,
        "watched_tickers": sorted(_get_watched_debut_symbols()),
        "ipo_watch": list(TODAY_IPO_WATCH_LIST),
        "stocks": stocks,
        "history": history,
        "ai_stocks": ai_stocks,
        "ai_history": ai_history,
        "news": news,
        "ipos": ipos,
        "earnings": earnings
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(
        f"Saved ({today_str} - {session['label']}): {len(stocks)} user stocks, "
        f"{len(ai_stocks)} Gemini stocks, {len(TODAY_IPO_WATCH_LIST)} IPO watch, "
        f"{len(history)} user history, {len(ai_history)} Gemini history."
    )
    return output


if __name__ == "__main__":
    run_scan_cycle(include_slow_tabs=True)
