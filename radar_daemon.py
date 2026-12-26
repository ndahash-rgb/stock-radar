# Stock Radar Production VPS Engine — Elite v6.8
# Architecture: US-East Dedicated VPS + SQLite (WAL) + WebSockets + 15s Hot-Shortlist Pulse + 60s Full Discovery + Async GitHub Sync
import os
import sys
import time
import json
import queue
from collections import deque
import base64
import signal
import sqlite3
import logging
from logging.handlers import RotatingFileHandler
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import requests
from requests.adapters import HTTPAdapter

try:
    import websocket  # websocket-client for real-time Polygon/Massive or Twelve Data streams
except ImportError:
    websocket = None

import scanner

KSA_TZ = timezone(timedelta(hours=3))
NY_TZ = ZoneInfo("America/New_York")

# Configuration (via /opt/stock-radar/.env)
SCAN_INTERVAL_ACTIVE_SEC = int(os.getenv("SCAN_INTERVAL_SEC", "60"))       # مسح السوق الكامل كل 60 ثانية
HOT_PULSE_INTERVAL_SEC = int(os.getenv("HOT_PULSE_SEC", "15"))             # نبض فوري كل 15 ثانية للصفقات المفتوحة وطروحات اليوم (مثل SMJF)
SCAN_INTERVAL_CLOSED_SEC = int(os.getenv("CLOSED_INTERVAL_SEC", "900"))    # كل 15 دقيقة وقت إغلاق السوق
SLOW_TABS_REFRESH_SEC = int(os.getenv("SLOW_TABS_SEC", "1200"))            # تحديث الأخبار العامة والأرباح كل 20 دقيقة
GITHUB_SYNC_MIN_SEC = int(os.getenv("GITHUB_SYNC_SEC", "420"))             # مزامنة دورية مع Nginx Live VPS + GitHub Sync كل 7 دقائق (وفورية عند أي إشارة أو هدف ضمن السقف)
GITHUB_MAX_PUSHES_PER_HOUR = max(1, int(os.getenv("GITHUB_MAX_PUSHES_PER_HOUR", "9")))  # Nginx Live VPS + GitHub Sync: حد مرن 10 بناءات/ساعة

POLYGON_WS_KEY = (os.getenv("POLYGON_API_KEY") or os.getenv("MASSIVE_API_KEY") or "").strip()
POLYGON_WS_URL = (os.getenv("POLYGON_WS_URL") or "wss://socket.polygon.io/stocks").strip()
TWELVEDATA_KEY = (os.getenv("TWELVEDATA_API_KEY") or "").strip()
WEBSOCKET_ENABLED = os.getenv("WEBSOCKET_ENABLED", "1").strip() not in ("0", "false", "False", "no")

GITHUB_TOKEN = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_PAT") or "").strip()
GITHUB_REPO = (os.getenv("GITHUB_REPO") or "ndahash-rgb/stock-radar").strip()
GITHUB_BRANCH = (os.getenv("GITHUB_BRANCH") or "main").strip()

TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()

DB_PATH = os.getenv("RADAR_DB_PATH", "radar.db")
DATA_JSON_PATH = os.getenv("RADAR_JSON_PATH", "data.json")
LOG_DIR = os.getenv("RADAR_LOG_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(DB_PATH)) or ".", "logs"
)
SCAN_BUDGET_WARN_SEC = float(os.getenv("SCAN_BUDGET_WARN_SEC", "45.0"))
MAX_CONSECUTIVE_FAILS = int(os.getenv("MAX_CONSECUTIVE_FAILS", "3"))

STOP_EVENT = threading.Event()
PULSE_WAKE_EVENT = threading.Event()
STATE_LOCK = threading.RLock()
DB_LOCK = threading.Lock()
GH_SYNC_QUEUE = queue.Queue(maxsize=4)
_DAEMON_HTTP_LOCAL = threading.local()
RETRYABLE_HTTP_CODES = {429, 502, 503, 504}

LIVE_WS_PRICES = {}  # {symbol: {"price": float, "vol": float, "ts": float}}
HOT_SYMBOLS_SET = set()
EARLY_SCAN_TRIGGERS = {}  # {trade_key: ts} آخر مرة طلب فيها النبض مسحاً كاملاً مبكراً لهذه الصفقة
EARLY_SCAN_RETRIGGER_SEC = 120.0

WATCHDOG_STATE = {
    "hard_fails": 0,
    "silent_fails": 0,
    "over_budget_cycles": 0,
    "degraded_alert_active": False,
    "degraded_reason": "",
}

HEALTH_STATE = {
    "status": "starting",
    "engine": "us-east-vps-hybrid-v5.2",
    "started_at": datetime.now(KSA_TZ).strftime("%Y-%m-%d %I:%M:%S %p KSA"),
    "last_full_scan_at": None,
    "last_full_scan_sec": None,
    "last_hot_pulse_at": None,
    "scan_count": 0,
    "hot_pulse_count": 0,
    "ws_connected": False,
    "ws_provider": None,
    "ws_subscribed_count": 0,
    "session": None,
    "active_user_stocks": 0,
    "active_ai_stocks": 0,
    "ipo_watch_count": 0,
    "last_github_sync": None,
    "sqlite_db": DB_PATH,
    "log_file": os.path.join(LOG_DIR, "radar_daemon.log"),
    "watchdog": {"status": "starting", "streak": 0, "over_budget_cycles": 0},
    "telegram_enabled": bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID),
    "github_sync_enabled": bool(GITHUB_TOKEN and GITHUB_REPO),
}


def _redact_daemon(text):
    """تطهير مخرجات الدايمون وسجلات الأخطاء من جميع مفاتيح البيئة والتوكنات"""
    return scanner.redact_secrets(
        text,
        extra_secrets=(POLYGON_WS_KEY, TWELVEDATA_KEY, GITHUB_TOKEN, TELEGRAM_BOT_TOKEN),
    )


class _TeeStream:
    """تمرير السجلات لـ journalctl ولملف السجل الدوّار مع تجميع الأسطر وتطهير أي مفاتيح سرية"""
    def __init__(self, orig_stream, logger_inst, level):
        self._orig = orig_stream
        self._logger = logger_inst
        self._level = level
        self._buf = ""
        self._lock = threading.Lock()

    @property
    def encoding(self):
        return getattr(self._orig, "encoding", "utf-8") or "utf-8"

    def isatty(self):
        return False

    def write(self, data):
        if not data:
            return 0
        s = _redact_daemon(data)
        if self._orig:
            try:
                self._orig.write(s)
            except Exception:
                pass
        with self._lock:
            self._buf += s
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                clean = line.rstrip("\r").strip()
                if clean:
                    self._logger.log(self._level, clean)
        return len(str(data))

    def flush(self):
        if self._orig:
            try:
                self._orig.flush()
            except Exception:
                pass
        with self._lock:
            clean = self._buf.rstrip("\r").strip()
            self._buf = ""
            if clean:
                self._logger.log(self._level, _redact_daemon(clean))


def setup_rotating_logs():
    """تفعيل تدوير السجلات (5MB × 5 ملفات = سقف 25MB) لحماية قرص السيرفر"""
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, "radar_daemon.log")
    logger = logging.getLogger("stock_radar_daemon")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    logger.addHandler(handler)
    if not isinstance(sys.stdout, _TeeStream):
        sys.stdout = _TeeStream(sys.__stdout__, logger, logging.INFO)
    if not isinstance(sys.stderr, _TeeStream):
        sys.stderr = _TeeStream(sys.__stderr__, logger, logging.ERROR)
    return logger


def _daemon_http_request(method, url, *, timeout=10.0, max_retries=1, backoff_sec=0.6, **kwargs):
    """طبقة طلبات HTTP معزولة لكل خيط في الدايمون بمهلة صارمة وإعادة محاولة واحدة سريعة"""
    sess = getattr(_DAEMON_HTTP_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=12, max_retries=0)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _DAEMON_HTTP_LOCAL.session = sess
    read_t = max(3.0, min(float(timeout or 10.0), 16.0))
    t_pair = (min(3.5, read_t), read_t)
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            resp = sess.request(method, url, timeout=t_pair, **kwargs)
            if resp.status_code in RETRYABLE_HTTP_CODES and attempt < max_retries:
                time.sleep(backoff_sec)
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


# ==================== 1. ATOMIC FILE & SQLITE (WAL) STORAGE ====================

def atomic_write_json(filepath, payload):
    """كتابة ذرية آمنة لملف data.json مع ضمان تنظيف الملف المؤقت عند أي خطأ"""
    parent = os.path.dirname(filepath)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{filepath}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, filepath)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def get_db_conn():
    parent = os.path.dirname(os.path.abspath(DB_PATH))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    return conn


def init_sqlite_db():
    """
    تأسيس وترقية آمنة لقاعدة SQLite WAL:
    1) أخذ نسخة احتياطية متسقة تلقائياً قبل أي ALTER TABLE على قاعدة قائمة.
    2) فحص وجود الأعمدة (min_pct, score, grade) قبل إضافتها لضمان التكرار الآمن (Idempotent).
    3) تعبئة الأعمدة الجديدة تلقائياً للصفقات القديمة من payload_json لمنع أي فراغات في إحصائيات السبت.
    """
    required_new_cols = (
        ("min_pct", "REAL DEFAULT 0"),
        ("score", "REAL"),
        ("grade", "TEXT"),
    )
    with DB_LOCK:
        db_existed = os.path.exists(DB_PATH) and os.path.getsize(DB_PATH) > 0
        conn = get_db_conn()
        try:
            has_trades_tbl = bool(
                conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='trades'"
                ).fetchone()
            )
            missing_cols = []
            if has_trades_tbl:
                existing_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(trades)").fetchall()
                }
                missing_cols = [(c, d) for c, d in required_new_cols if c not in existing_cols]

            if db_existed and has_trades_tbl and missing_cols:
                ts_tag = datetime.now(KSA_TZ).strftime("%Y%m%d_%H%M%S")
                bak_path = f"{DB_PATH}.pre_v52_mig_{ts_tag}.bak"
                bck_conn = sqlite3.connect(bak_path)
                try:
                    conn.backup(bck_conn)
                finally:
                    bck_conn.close()
                print(f"[SQLITE MIGRATION] Created pre-migration backup: {bak_path}")

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    trade_key TEXT PRIMARY KEY,
                    side TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    ny_date TEXT NOT NULL,
                    track TEXT NOT NULL,
                    session TEXT,
                    grade TEXT,
                    score REAL,
                    signal_price REAL,
                    entry REAL,
                    stop REAL,
                    target10 REAL,
                    target20 REAL,
                    target30 REAL,
                    current_price REAL,
                    change_pct REAL,
                    max_pct REAL,
                    min_pct REAL DEFAULT 0,
                    status TEXT,
                    be_armed INTEGER DEFAULT 0,
                    hw_armed INTEGER DEFAULT 0,
                    closed INTEGER DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_trades_open ON trades(closed, side, ny_date);

                CREATE TABLE IF NOT EXISTS state_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alert_log (
                    alert_key TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    cycle_type TEXT NOT NULL,
                    duration_sec REAL,
                    session_code TEXT,
                    stocks_count INTEGER,
                    note TEXT
                );
                """
            )

            if missing_cols:
                cur_cols_after = {
                    row[1] for row in conn.execute("PRAGMA table_info(trades)").fetchall()
                }
                for col_name, col_def in missing_cols:
                    if col_name not in cur_cols_after:
                        conn.execute(f"ALTER TABLE trades ADD COLUMN {col_name} {col_def}")
                conn.commit()
                print(f"[SQLITE MIGRATION] Added columns to trades: {[c for c, _ in missing_cols]}")

            # تعبئة رجعية (Backfill) لأي صفوف قديمة ينقصها score أو grade أو min_pct من payload_json
            rows_to_check = conn.execute(
                "SELECT trade_key, min_pct, score, grade, payload_json FROM trades "
                "WHERE payload_json IS NOT NULL AND payload_json != '' "
                "AND (score IS NULL OR grade IS NULL OR grade = '' OR min_pct IS NULL OR min_pct = 0)"
            ).fetchall()
            updates = []
            for t_key, cur_min, cur_score, cur_grade, raw_json in rows_to_check:
                try:
                    p = json.loads(raw_json)
                except Exception:
                    continue
                if not isinstance(p, dict):
                    continue
                p_min_raw = scanner.parse_num(p.get("min_pct"))
                new_min = float(p_min_raw) if (p_min_raw is not None and (cur_min is None or cur_min == 0)) else float(cur_min or 0.0)
                p_sc_raw = scanner.parse_num(p.get("score"))
                new_score = float(p_sc_raw) if (cur_score is None and p_sc_raw is not None) else cur_score
                p_gr_raw = str(p.get("grade") or "").strip()
                new_grade = p_gr_raw if (not cur_grade and p_gr_raw) else (cur_grade or "")

                if (new_min != cur_min) or (new_score != cur_score) or (new_grade != (cur_grade or "")):
                    updates.append((new_min, new_score, new_grade, t_key))

            if updates:
                conn.executemany(
                    "UPDATE trades SET min_pct=?, score=?, grade=? WHERE trade_key=?",
                    updates,
                )
                print(f"[SQLITE MIGRATION] Backfilled {len(updates)} historical trade rows from payload_json")

            conn.commit()
        finally:
            conn.close()


def claim_alert_once(alert_key):
    """منع تكرار أي إشعار تليجرام حتى لو أعيد تشغيل السيرفر"""
    if not alert_key:
        return False
    with DB_LOCK:
        conn = None
        try:
            conn = get_db_conn()
            cur = conn.cursor()
            cur.execute(
                "INSERT OR IGNORE INTO alert_log (alert_key, created_at) VALUES (?, ?)",
                (str(alert_key), datetime.now(KSA_TZ).isoformat())
            )
            ok = (cur.rowcount == 1)
            conn.commit()
            return ok
        except Exception as e:
            print(f"[SQLITE] alert_log error: {e}")
            return True
        finally:
            if conn is not None:
                conn.close()


def persist_snapshot_to_sqlite(data_obj, cycle_type="full", duration_sec=0.0):
    """حفظ حالة الرادار وكل الصفقات المفتوحة والمغلقة شاملة MAE والتقييم والدرجة في SQLite"""
    if not isinstance(data_obj, dict):
        return
    now_iso = datetime.now(KSA_TZ).isoformat()
    with DB_LOCK:
        conn = None
        try:
            conn = get_db_conn()
            cur = conn.cursor()
            for side, key_name in (("USER", "history"), ("AI", "ai_history")):
                for h in (data_obj.get(key_name) or []):
                    sym = str(h.get("symbol") or "").upper().strip()
                    ny_d = str(h.get("ny_date") or h.get("date") or "")
                    if not sym or not ny_d:
                        continue
                    t_key = f"{side}:{ny_d}:{sym}"
                    sc_num = scanner.parse_num(h.get("score"))
                    min_num = scanner.parse_num(h.get("min_pct"))
                    cur.execute(
                        """
                        INSERT INTO trades (
                            trade_key, side, symbol, ny_date, track, session, grade, score,
                            signal_price, entry, stop, target10, target20, target30,
                            current_price, change_pct, max_pct, min_pct, status,
                            be_armed, hw_armed, closed, payload_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(trade_key) DO UPDATE SET
                            grade=COALESCE(NULLIF(excluded.grade, ''), trades.grade),
                            score=COALESCE(excluded.score, trades.score),
                            stop=excluded.stop,
                            target10=excluded.target10,
                            target20=excluded.target20,
                            target30=excluded.target30,
                            current_price=excluded.current_price,
                            change_pct=excluded.change_pct,
                            max_pct=excluded.max_pct,
                            min_pct=excluded.min_pct,
                            status=excluded.status,
                            be_armed=excluded.be_armed,
                            hw_armed=excluded.hw_armed,
                            closed=excluded.closed,
                            payload_json=excluded.payload_json,
                            updated_at=excluded.updated_at
                        """,
                        (
                            t_key, side, sym, ny_d, str(h.get("track") or ""), str(h.get("session") or ""),
                            str(h.get("grade") or ""), (float(sc_num) if sc_num is not None else None),
                            float(h.get("signal_price") or 0), float(h.get("entry") or 0), float(h.get("stop") or 0),
                            float(h.get("target10") or 0), float(h.get("target20") or 0), float(h.get("target30") or 0),
                            float(h.get("current_price") or 0), float(h.get("change_pct") or 0),
                            float(h.get("max_pct") or 0), (float(min_num) if min_num is not None else 0.0),
                            str(h.get("status") or ""), int(bool(h.get("be_armed"))), int(bool(h.get("hw_armed"))),
                            int(bool(h.get("closed"))), json.dumps(h, ensure_ascii=False), now_iso
                        )
                    )

            cur.execute(
                "INSERT INTO state_kv (k, v, updated_at) VALUES ('latest_snapshot', ?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at",
                (json.dumps(data_obj, ensure_ascii=False), now_iso)
            )
            cur.execute(
                "INSERT INTO scan_metrics (ts, cycle_type, duration_sec, session_code, stocks_count, note) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    now_iso, cycle_type, round(float(duration_sec), 3),
                    str(data_obj.get("session_code") or data_obj.get("session") or ""),
                    len(data_obj.get("stocks") or []),
                    f"ai={len(data_obj.get('ai_stocks') or [])},ipo_watch={len(data_obj.get('ipo_watch') or [])}"
                )
            )
            cur.execute("DELETE FROM scan_metrics WHERE id NOT IN (SELECT id FROM scan_metrics ORDER BY id DESC LIMIT 2000)")
            conn.commit()
        except Exception as e:
            print(f"[SQLITE] Persist error: {e}")
        finally:
            if conn is not None:
                conn.close()


def load_snapshot_from_sqlite():
    """استرجاع آخر حالة محفوظة من SQLite عند إقلاع السيرفر"""
    with DB_LOCK:
        conn = None
        try:
            conn = get_db_conn()
            cur = conn.cursor()
            cur.execute("SELECT v FROM state_kv WHERE k='latest_snapshot'")
            row = cur.fetchone()
            if row and row[0]:
                return json.loads(row[0])
        except Exception:
            pass
        finally:
            if conn is not None:
                conn.close()
    return None


# ==================== 2. TELEGRAM INSTANT ALERTS ====================

def _esc_tg(val):
    return (
        str(val if val is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def send_telegram_message(html_text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not html_text:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    try:
        r = _daemon_http_request("POST", url, json=payload, timeout=10)
        if r.status_code == 200:
            return True
        print(f"[TELEGRAM] HTTP {r.status_code}: {_redact_daemon(r.text)[:180]}")
    except Exception as e:
        print(f"[TELEGRAM] Error: {_redact_daemon(e)}")
    return False


def format_new_signal_alert(s, is_ai=False):
    sym = _esc_tg(s.get("symbol", ""))
    trk = s.get("track", "")
    if is_ai or trk == "gemini":
        t_mode = s.get("trigger_mode") or ("wave1" if s.get("early_5m_ignition") else "wave2")
        mode_lbl = "ولادة الموجة 1 🚀" if t_mode == "wave1" else ("علم تدوير الفلوت 💥" if t_mode == "squeeze_flag" else "كمين الموجة 2 🎯")
        header = f"🤖 <b>قناص جيميناي v4.5 ({mode_lbl}) — {sym}</b>"
        t_labels = ("+15%", "+30%", "+60%")
    elif trk == "spark":
        if s.get("is_ipo_today"):
            header = f"🚀 <b>فك مزاد طرح اليوم — {sym}</b>"
        elif s.get("is_explosion_squeeze"):
            header = f"💥 <b>انفجار وتدوير فلوت — {sym}</b>"
        else:
            ign_tag = " 🧨 <b>ولادة انفجار 5د!</b>" if s.get("early_5m_ignition") else ""
            header = f"🟣 <b>شرارة سيولة مبكرة — {sym}</b>{ign_tag}"
        t_labels = ("+20%", "+50%", "+100%")
    elif trk == "pivot":
        header = f"🟢 <b>اختراق ارتكاز VCP — {sym}</b>"
        t_labels = ("+20%", "+35%", "+60%")
    else:
        ign_tag = " 🚀 <b>بداية موجة!</b>" if s.get("early_5m_ignition") else ""
        header = f"🟠 <b>انطلاقة زخم رشيق — {sym}</b>{ign_tag}"
        t_labels = ("+20%", "+35%", "+60%")

    if s.get("quiet_start") and not is_ai:
        header += " 🌅 <b>بداية هادئة</b>"
    wave = s.get("wave_tag") if trk in ("momentum", "spark") and not is_ai else None
    if wave:
        header += " | " + ("1️⃣ <b>موجة أولى</b>" if wave == "1" else "2️⃣ <b>موجة ثانية</b>")
        if wave == "2" and (scanner.parse_num(s.get("entry")) or 0) >= scanner.STRICT_MIN_PRICE:
            header += " 🎯 <b>مشددة</b>"

    price = s.get("price", "—")
    entry = s.get("entry", "—")
    stop = s.get("stop", "—")
    t1, t2, t3 = s.get("target10", "—"), s.get("target20", "—"), s.get("target30", "—")
    flt = _esc_tg(s.get("float", "—"))
    vol = _esc_tg(s.get("volume", "—"))
    rvol = _esc_tg(s.get("rvol", "—"))
    vwap = s.get("vwap", "—")
    sh_av = _esc_tg(s.get("short_avail", "—"))
    sh_fee = _esc_tg(s.get("borrow_fee", "—"))
    conf = _esc_tg(s.get("confidence_pct", "—"))
    status = _esc_tg(s.get("status", ""))
    tv_url = f"https://www.tradingview.com/chart/?symbol={sym}"

    lines = [
        header,
        f"📌 الحالة: <b>{status}</b>",
        f"💵 السعر الآن: <b>${price}</b> | VWAP: <b>${vwap}</b> | الثقة: <b>{conf}%</b>",
        f"📊 الفلوت: <b>{flt}</b> | الفوليوم: <b>{vol}</b> | RVOL: <b>{rvol}x</b>",
        f"🩳 الشورت المتاح: <b>{sh_av}</b> | الفائدة: <b>{sh_fee}</b>",
        f"🎯 الدخول: <b>${entry}</b> | الوقف: <b>${stop}</b>",
        *([f"🛡️ {_esc_tg(s['safe_plan_label'])}"] if s.get("safe_plan_label") else []),
        f"🚀 الأهداف: {t_labels[0]} <b>${t1}</b> | {t_labels[1]} <b>${t2}</b> | {t_labels[2]} <b>${t3}</b>",
        f"📈 <a href=\"{tv_url}\">افتح شارت {sym} في TradingView</a>"
    ]
    return "\n".join(lines)


def format_status_milestone_alert(h, is_ai=False):
    sym = _esc_tg(h.get("symbol", ""))
    st = _esc_tg(h.get("status", ""))
    curr = h.get("current_price", "—")
    max_p = h.get("max_pct", 0)
    who = "🤖 جيميناي" if is_ai else "👤 رادارك"
    icon = "🏆" if "حقق هدف" in st else ("💰" if ("حجز ربح" in st or "ربح محجوز" in st) else ("⏱️" if "مقعد بارد" in st else "🛑"))
    return (
        f"{icon} <b>تحديث صفقة ({who}) — {sym}</b>\n"
        f"الحالة الجديدة: <b>{st}</b>\n"
        f"السعر الحالي: <b>${curr}</b> | أعلى قمة محققة: <b>+{max_p}%</b>"
    )


def diff_and_notify(prev_data, new_data):
    """مقارنة اللقطتين وإطلاق تنبيهات التليجرام الفورية مع توثيقها في SQLite"""
    changed = False
    ny_td = new_data.get("ny_date") or new_data.get("date")

    prev_u_keys = {(h.get("symbol"), h.get("ny_date") or h.get("date")) for h in (prev_data.get("history") or [])}
    prev_ai_keys = {(h.get("symbol"), h.get("ny_date") or h.get("date")) for h in (prev_data.get("ai_history") or [])}

    breaker_on = bool((new_data.get("capital_shield") or {}).get("breaker_hit"))
    for s in (new_data.get("stocks") or []):
        sym = s.get("symbol")
        if sym and (sym, ny_td) not in prev_u_keys:
            changed = True
            if breaker_on:
                continue   # قاطع -$60 مفعّل: لا تنبيه شراء جديد
            if claim_alert_once(f"NEW_USER:{ny_td}:{sym}"):
                send_telegram_message(format_new_signal_alert(s, is_ai=False))

    for s in (new_data.get("ai_stocks") or []):
        sym = s.get("symbol")
        if sym and (sym, ny_td) not in prev_ai_keys:
            changed = True
            if claim_alert_once(f"NEW_AI:{ny_td}:{sym}"):
                warn = "🛑 <b>قاطع الخسارة اليومي مفعّل في رادارك</b>\n" if breaker_on else ""
                send_telegram_message(warn + format_new_signal_alert(s, is_ai=True))

    for w in (new_data.get("ipo_watch") or []):
        w_sym = w.get("symbol")
        w_st = str(w.get("status") or "")
        if w_sym and "🔥 بدأ التداول الحي" in w_st:
            if claim_alert_once(f"IPO_LIVE:{ny_td}:{w_sym}"):
                changed = True
                send_telegram_message(
                    f"🚀 <b>فك مزاد طرح جديد الآن — {_esc_tg(w_sym)}</b>\n"
                    f"{_esc_tg(w_st)}\n"
                    f"📈 <a href=\"https://www.tradingview.com/chart/?symbol={_esc_tg(w_sym)}\">راقب الشارت في TradingView</a>"
                )

    def _check_milestones(old_hist, new_hist, is_ai_flag):
        nonlocal changed
        old_st_map = {(h.get("symbol"), h.get("ny_date") or h.get("date")): str(h.get("status") or "") for h in (old_hist or [])}
        tag_side = "AI" if is_ai_flag else "USER"
        for h in (new_hist or []):
            sym = h.get("symbol")
            d_k = h.get("ny_date") or h.get("date")
            if (sym, d_k) not in old_st_map:
                continue
            old_st = old_st_map[(sym, d_k)]
            new_st = str(h.get("status") or "")
            if new_st != old_st and any(tag in new_st for tag in ("حقق هدف", "حجز ربح", "ضرب الوقف", "مقعد بارد")):
                changed = True
                if claim_alert_once(f"MILE_{tag_side}:{d_k}:{sym}:{new_st}"):
                    send_telegram_message(format_status_milestone_alert(h, is_ai=is_ai_flag))

    _check_milestones(prev_data.get("history"), new_data.get("history"), False)
    _check_milestones(prev_data.get("ai_history"), new_data.get("ai_history"), True)

    old_syms = {s.get("symbol") for s in (prev_data.get("stocks") or [])}
    new_syms = {s.get("symbol") for s in (new_data.get("stocks") or [])}
    old_ai_syms = {s.get("symbol") for s in (prev_data.get("ai_stocks") or [])}
    new_ai_syms = {s.get("symbol") for s in (new_data.get("ai_stocks") or [])}
    if old_syms != new_syms or old_ai_syms != new_ai_syms:
        changed = True

    return changed


# ==================== 3. ASYNC GITHUB PAGES SYNC WORKER ====================

def pull_data_json_from_github():
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return None
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/data.json?ref={GITHUB_BRANCH}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }
    try:
        r = _daemon_http_request("GET", url, headers=headers, timeout=12)
        if r.status_code == 200:
            content_b64 = (r.json() or {}).get("content") or ""
            if content_b64:
                parsed = json.loads(base64.b64decode(content_b64).decode("utf-8"))
                atomic_write_json(DATA_JSON_PATH, parsed)
                print(f"[GITHUB SYNC] Pulled initial data.json ({len(parsed.get('history', []))} trades)")
                return parsed
    except Exception as e:
        print(f"[GITHUB SYNC] Initial pull skipped: {_redact_daemon(e)}")
    return None


def push_data_json_to_github(data_obj, commit_note="⚡ US-East VPS Live Sync"):
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return False
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/data.json"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }
    raw_bytes = json.dumps(data_obj, ensure_ascii=False, indent=2).encode("utf-8")
    b64_content = base64.b64encode(raw_bytes).decode("ascii")
    for attempt in range(2):
        try:
            sha = None
            get_r = _daemon_http_request("GET", f"{url}?ref={GITHUB_BRANCH}", headers=headers, timeout=10)
            if get_r.status_code == 200:
                sha = (get_r.json() or {}).get("sha")

            body = {
                "message": f"{commit_note} [skip ci]",
                "content": b64_content,
                "branch": GITHUB_BRANCH
            }
            if sha:
                body["sha"] = sha

            put_r = _daemon_http_request("PUT", url, headers=headers, json=body, timeout=14)
            if put_r.status_code in (200, 201):
                HEALTH_STATE["last_github_sync"] = datetime.now(KSA_TZ).strftime("%Y-%m-%d %I:%M:%S %p KSA")
                return True
            if put_r.status_code == 409 and attempt == 0:
                time.sleep(0.4)
                continue
            print(f"[GITHUB SYNC] Push HTTP {put_r.status_code}: {_redact_daemon(put_r.text)[:160]}")
            return False
        except Exception as e:
            print(f"[GITHUB SYNC] Push error: {_redact_daemon(e)}")
            return False
    return False


def enqueue_github_sync(data_obj):
    """إرسال التحديث إلى خيط المزامنة الخلفي دون إبطاء محرك الرصد اللحظي"""
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return
    snap = json.loads(json.dumps(data_obj))
    while not GH_SYNC_QUEUE.empty():
        try:
            GH_SYNC_QUEUE.get_nowait()
        except queue.Empty:
            break
    try:
        GH_SYNC_QUEUE.put_nowait(snap)
    except queue.Full:
        pass


def github_sync_worker():
    """
    دفع data.json ضمن سقف ثابت لعدد الدفعات في الساعة (نافذة منزلقة) لاحترام حد بناء Nginx Live VPS + GitHub Sync.
    أي لقطات تصل أثناء امتلاء النافذة تُدمج: تُحفظ أحدث لقطة فقط وتُدفع فور توفر مقعد.
    """
    push_times = deque()
    pending = None
    while not STOP_EVENT.is_set():
        try:
            pending = GH_SYNC_QUEUE.get(timeout=2.0)
            while True:  # دمج أي لقطات متراكمة والاحتفاظ بالأحدث
                try:
                    pending = GH_SYNC_QUEUE.get_nowait()
                except queue.Empty:
                    break
        except queue.Empty:
            pass
        if pending is None:
            continue
        now_m = time.monotonic()
        while push_times and (now_m - push_times[0]) >= 3600.0:
            push_times.popleft()
        if len(push_times) >= GITHUB_MAX_PUSHES_PER_HOUR:
            continue  # النافذة ممتلئة؛ نبقي اللقطة معلقة وندفعها عند أول مقعد متاح
        snap, pending = pending, None
        push_times.append(now_m)
        try:
            push_data_json_to_github(snap)
        except Exception as e:
            print(f"[GH WORKER] {_redact_daemon(e)}")


# ==================== 4. REAL-TIME WEBSOCKETS + 15-SECOND HOT-SHORTLIST PULSE ====================

def compute_hot_symbols(data_obj):
    """تحديد الرموز الساخنة (الصفقات المفتوحة + طروحات اليوم مثل SMJF + أسهم الرادار النشطة) للمتابعة اللحظية"""
    syms = set(scanner._get_watched_debut_symbols())
    if not isinstance(data_obj, dict):
        return syms
    for s in (data_obj.get("stocks") or []):
        if s.get("symbol"):
            syms.add(s["symbol"].upper())
    for s in (data_obj.get("ai_stocks") or []):
        if s.get("symbol"):
            syms.add(s["symbol"].upper())
    for w in (data_obj.get("ipo_watch") or []):
        if w.get("symbol"):
            syms.add(w["symbol"].upper())
    for h in (data_obj.get("history") or []):
        if not h.get("closed") and h.get("symbol"):
            syms.add(h["symbol"].upper())
    for h in (data_obj.get("ai_history") or []):
        if not h.get("closed") and h.get("symbol"):
            syms.add(h["symbol"].upper())
    return {x for x in syms if scanner.is_clean_common_ticker(x)}


def startup_message():
    ws_on = bool(WEBSOCKET_ENABLED and websocket is not None and (TWELVEDATA_KEY or POLYGON_WS_KEY))
    return (
        f"⚡ <b>اشتغل سيرفر الرادار — النسخة {scanner.RADAR_BUILD}</b>\n"
        f"• المسح الشامل: كل <b>{SCAN_INTERVAL_ACTIVE_SEC} ثانية</b> وقت السوق، وكل {SCAN_INTERVAL_CLOSED_SEC // 60} دقيقة وهو مغلق\n"
        f"• متابعة الصفقات المفتوحة: كل <b>{HOT_PULSE_INTERVAL_SEC} ثانية</b> وقت السوق\n"
        f"• البث اللحظي (WebSocket): {'مفعّل' if ws_on else 'غير مفعّل'}"
    )


def start_realtime_websocket_thread():
    """تشغيل بث WebSocket اللحظي تلقائياً (يدعم Twelve Data أو Polygon / Massive) مع إعادة اتصال تلقائي"""
    if not WEBSOCKET_ENABLED or websocket is None:
        return
    if not TWELVEDATA_KEY and not POLYGON_WS_KEY:
        return

    provider = "twelvedata" if TWELVEDATA_KEY else "polygon"
    HEALTH_STATE["ws_provider"] = provider

    def _ws_loop():
        while not STOP_EVENT.is_set():
            subscribed = set()
            ws_app = None
            try:
                if provider == "twelvedata":
                    url = f"wss://ws.twelvedata.com/v1/quotes/price?apikey={TWELVEDATA_KEY}"
                else:
                    url = POLYGON_WS_URL

                def on_open(ws):
                    HEALTH_STATE["ws_connected"] = True
                    if provider == "polygon":
                        ws.send(json.dumps({"action": "auth", "params": POLYGON_WS_KEY}))
                    syms_now = sorted(HOT_SYMBOLS_SET)[:80]
                    if syms_now:
                        if provider == "twelvedata":
                            ws.send(json.dumps({"action": "subscribe", "params": {"symbols": ",".join(syms_now)}}))
                        else:
                            params_str = ",".join([f"T.{s},AM.{s}" for s in syms_now])
                            ws.send(json.dumps({"action": "subscribe", "params": params_str}))
                        subscribed.update(syms_now)
                        HEALTH_STATE["ws_subscribed_count"] = len(subscribed)

                def on_message(ws, message):
                    try:
                        payload = json.loads(message)
                        events = payload if isinstance(payload, list) else [payload]
                        now_t = time.time()
                        for ev in events:
                            if not isinstance(ev, dict):
                                continue
                            if provider == "twelvedata" and ev.get("event") == "price":
                                sym = str(ev.get("symbol") or "").upper()
                                prc = scanner.parse_num(ev.get("price"))
                                vol = scanner.parse_num(ev.get("day_volume"))
                                if sym and prc and prc > 0:
                                    prev_p = (LIVE_WS_PRICES.get(sym) or {}).get("price") or prc
                                    LIVE_WS_PRICES[sym] = {"price": prc, "vol": vol or 0.0, "ts": now_t}
                                    if abs(prc - prev_p) / max(prev_p, 1e-6) >= 0.008:
                                        PULSE_WAKE_EVENT.set()
                            elif provider == "polygon":
                                ev_type = ev.get("ev")
                                sym = str(ev.get("sym") or "").upper()
                                prc = scanner.parse_num(ev.get("p") if ev_type == "T" else ev.get("c"))
                                vol = scanner.parse_num(ev.get("av") or ev.get("v"))
                                if sym and prc and prc > 0:
                                    prev_entry = LIVE_WS_PRICES.get(sym) or {}
                                    prev_p = prev_entry.get("price") or prc
                                    prev_v = prev_entry.get("vol") or 0.0
                                    new_v = max(prev_v, vol or 0.0)
                                    LIVE_WS_PRICES[sym] = {"price": prc, "vol": new_v, "ts": now_t}
                                    if abs(prc - prev_p) / max(prev_p, 1e-6) >= 0.008 or (prev_v == 0 and new_v >= 20_000):
                                        PULSE_WAKE_EVENT.set()
                    except Exception:
                        pass

                    # اشتراك ديناميكي في أي رمز جديد دخل القائمة الساخنة
                    diff_s = sorted(HOT_SYMBOLS_SET - subscribed)[:30]
                    if diff_s:
                        try:
                            if provider == "twelvedata":
                                ws.send(json.dumps({"action": "subscribe", "params": {"symbols": ",".join(diff_s)}}))
                            else:
                                p_str = ",".join([f"T.{s},AM.{s}" for s in diff_s])
                                ws.send(json.dumps({"action": "subscribe", "params": p_str}))
                            subscribed.update(diff_s)
                            HEALTH_STATE["ws_subscribed_count"] = len(subscribed)
                        except Exception:
                            pass

                def on_close(ws, close_status_code, close_msg):
                    HEALTH_STATE["ws_connected"] = False

                def on_error(ws, error):
                    HEALTH_STATE["ws_connected"] = False

                ws_app = websocket.WebSocketApp(
                    url, on_open=on_open, on_message=on_message, on_error=on_error, on_close=on_close
                )
                ws_app.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as e:
                HEALTH_STATE["ws_connected"] = False
                print(f"[WEBSOCKET] Reconnecting after error: {e}")
            STOP_EVENT.wait(timeout=5.0)

    t = threading.Thread(target=_ws_loop, daemon=True)
    t.start()
    print(f"[WEBSOCKET] Started real-time streaming thread ({provider})")


def run_fast_hot_pulse(curr_data, session):
    """فحص خاطف كل 15 ثانية للصفقات المفتوحة وطروحات المزاد (مثل SMJF) لالتقاط الأهداف وفك المزاد في أجزاء من الدقيقة"""
    scode = session["code"]
    if scode == "closed" or not isinstance(curr_data, dict):
        return curr_data, False, False

    hot_syms = sorted(compute_hot_symbols(curr_data))
    HOT_SYMBOLS_SET.clear()
    HOT_SYMBOLS_SET.update(hot_syms)
    if not hot_syms:
        return curr_data, False, False

    # 1. سحب أسعار فورية (0-Delay) للقائمة الساخنة عبر WebSocket + Finviz Batch / TradingView Batch
    quotes = {}
    if scode in ("pre", "after"):
        quotes.update(scanner.fetch_tv_batch_extended_quotes(hot_syms, scode, allow_reg_fallback=False))
    else:
        if scanner.FINVIZ_KEY:
            quotes.update(scanner.fetch_finviz_batch_quotes(hot_syms))
        missing_q = [s for s in hot_syms if s not in quotes]
        if missing_q:
            quotes.update(scanner.fetch_tv_batch_extended_quotes(missing_q, scode, allow_reg_fallback=False))

    now_t = time.time()
    for sym, ws_q in list(LIVE_WS_PRICES.items()):
        if (now_t - float(ws_q.get("ts") or 0)) <= 20.0 and ws_q.get("price"):
            prev_vol = float((quotes.get(sym) or {}).get("vol") or 0.0)
            quotes[sym] = {
                "price": scanner.round_px(ws_q["price"]),
                "pct": float((quotes.get(sym) or {}).get("pct") or 0.0),
                "vol": max(prev_vol, float(ws_q.get("vol") or 0.0))
            }

    if not quotes:
        return curr_data, False, False

    prev_snap = json.loads(json.dumps(curr_data))
    updated = json.loads(json.dumps(curr_data))
    important_change = False

    # أ) تحديث بطاقات الرادار النشطة لحظياً
    for key_list in ("stocks", "ai_stocks"):
        for s in (updated.get(key_list) or []):
            sym = s.get("symbol")
            if sym in quotes and quotes[sym].get("price"):
                s["price"] = scanner.round_px(quotes[sym]["price"])
                if quotes[sym].get("vol"):
                    s["volume"] = scanner.format_shares(quotes[sym]["vol"])

    # ب) فحص فك مزاد الطروحات المراقبة (مثل SMJF) خلال الـ 15 ثانية!
    min_ipo_v = 20_000 if scode in ("pre", "after") else 35_000
    for w in (updated.get("ipo_watch") or []):
        w_sym = str(w.get("symbol") or "").upper()
        q = quotes.get(w_sym)
        if q and q.get("price") and float(q.get("vol") or 0) >= min_ipo_v:
            old_st = str(w.get("status") or "")
            if "🔥 بدأ التداول الحي" not in old_st:
                w["status"] = f"🔥 بدأ التداول الحي الآن عند ${scanner.round_px(q['price'])} ({scanner.format_shares(q['vol'])})"
                important_change = True

    # ج) مراقبة لحظية للصفقات المفتوحة بدون أي محاسبة موازية:
    #    المحاسبة (الإقفال، تسليح الوقف المتحرك، الفجوات، MAE) تتم حصرياً في scanner.update_trade_book
    #    عبر _step_price_bar المتحفظ. النبض يحدّث السعر المعروض فقط، وإذا لمس السعر الوقف الفعّال
    #    المسلّح مسبقاً أو الهدف الثالث يطلب مسحاً كاملاً فورياً بدل انتظار نهاية الدقيقة.
    needs_full_scan = False

    def _watch_open_trade(h, is_ai=False):
        nonlocal needs_full_scan
        if h.get("closed"):
            return
        sym = h.get("symbol")
        q = quotes.get(sym)
        if not q or not q.get("price"):
            return
        # صفقات البري والرسمي تُغلق عند جرس الرسمي في المحرك؛ لا نلمسها بأسعار الأفتر
        if scode == "after" and h.get("session") in ("pre", "regular"):
            return
        tick = scanner.round_px(q["price"])
        base = scanner.round_px(float(h.get("ref_price") or h.get("signal_price") or h.get("entry") or 0.0))
        if base <= 0 or tick <= 0:
            return
        trk = "gemini" if is_ai else (h.get("track") or "momentum")
        params = scanner._get_book_tier_params(trk, base, book_mode=("ai" if is_ai else "user"), vcp_stop_pct=h.get("vcp_stop_pct"))
        levels = {
            "base": base,
            "be_trigger": scanner.round_px(base * (1.0 + params["be_pct"] / 100.0)),
            "hw_trigger": scanner.round_px(base * (1.0 + params["hw_trig_pct"] / 100.0)),
            "hw_floor": scanner.round_px(base * (1.0 + params["hw_lock_pct"] / 100.0)),
            "t1": scanner.round_px(base * params["t1_m"]),
            "t1_floor": scanner.round_px(base * (1.0 + params["t1_floor_pct"] / 100.0)),
            "t2": scanner.round_px(base * params["t2_m"]),
            "t2_floor": scanner.round_px(base * (1.0 + params["t2_floor_pct"] / 100.0)),
            "t3": scanner.round_px(base * params["t3_m"]),
            "orig_stop": scanner.round_px(base * params["stop_mult"]),
        }
        st_armed = {
            "hit_t2": bool(h.get("done_hit_t2")),
            "hit_t1": bool(h.get("done_hit_t1")),
            "hw_armed": bool(h.get("done_hw_armed")),
            "be_armed": bool(h.get("done_be_armed")),
        }
        active_stop, _ = scanner._active_stop_for_state(levels, st_armed)

        # عرض فقط: السعر ونسبة التغير الحالية (max_pct/min_pct/status/closed يملكها المحرك وحده)
        h["current_price"] = tick
        h["change_pct"] = round(((tick - base) / base) * 100.0, 2)

        if tick <= active_stop or tick >= levels["t3"]:
            trig_key = f"{'AI' if is_ai else 'USER'}:{h.get('ny_date') or h.get('date')}:{sym}"
            last_trig = EARLY_SCAN_TRIGGERS.get(trig_key, 0.0)
            if (now_t - last_trig) >= EARLY_SCAN_RETRIGGER_SEC:  # منع حلقة مسح متواصل إذا خالف المحرك النبض
                EARLY_SCAN_TRIGGERS[trig_key] = now_t
                needs_full_scan = True

    for h in (updated.get("history") or []):
        _watch_open_trade(h, is_ai=False)
    for h in (updated.get("ai_history") or []):
        _watch_open_trade(h, is_ai=True)

    HEALTH_STATE["hot_pulse_count"] += 1
    HEALTH_STATE["last_hot_pulse_at"] = datetime.now(KSA_TZ).strftime("%Y-%m-%d %I:%M:%S %p KSA")

    if needs_full_scan:
        print("[HOT PULSE] Stop/T3 touched on an open trade — requesting immediate full scan")

    if important_change:
        t_ksa = datetime.now(KSA_TZ)
        updated["updated_at"] = f"{t_ksa.strftime('%Y-%m-%d | %I:%M %p')} بتوقيت السعودية ({session['label']} • نبض لحظي ⚡)"
        updated["updated_ts"] = int(datetime.now(timezone.utc).timestamp())
        atomic_write_json(DATA_JSON_PATH, updated)
        persist_snapshot_to_sqlite(updated, cycle_type="hot_pulse", duration_sec=0.0)
        diff_and_notify(prev_snap, updated)
        enqueue_github_sync(updated)

    return updated, important_change, needs_full_scan


# ==================== 5. HEALTH SERVER & GRACEFUL DAEMON LOOP ====================

def _handle_shutdown(signum, frame):
    print(f"[SHUTDOWN] Signal {signum} received — saving state and exiting cleanly...")
    HEALTH_STATE["status"] = "stopping"
    STOP_EVENT.set()


signal.signal(signal.SIGTERM, _handle_shutdown)
signal.signal(signal.SIGINT, _handle_shutdown)


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(HEALTH_STATE, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def start_health_server():
    port_raw = os.getenv("PORT", "8080").strip()
    try:
        port = int(port_raw)
    except Exception:
        port = 8080
    try:
        srv = HTTPServer(("127.0.0.1", port), _HealthHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        print(f"[HEALTH] Local health endpoint active on http://127.0.0.1:{port}")
    except Exception as e:
        print(f"[HEALTH] Port bind skipped ({e})")


def evaluate_cycle_watchdog(prev_data, new_data, sess, dur_sec, ny_now=None):
    """مراقب النبض الواعي بالجلسات: يرصد بطء الدورة (>45ث) والفشل الصامت وقت السوق ويرسل تنبيه التعافي تلقائياً"""
    scode = sess.get("code", "closed")
    WATCHDOG_STATE["hard_fails"] = 0

    if dur_sec > SCAN_BUDGET_WARN_SEC:
        WATCHDOG_STATE["over_budget_cycles"] += 1
        print(f"[WATCHDOG] Cycle exceeded budget: {dur_sec:.2f}s > {SCAN_BUDGET_WARN_SEC:.0f}s")

    is_silent_fail = False
    silent_reason = ""
    dt_ny = ny_now or datetime.now(NY_TZ)
    ny_d = dt_ny.strftime("%Y-%m-%d")
    ny_mins = dt_ny.hour * 60 + dt_ny.minute
    perf_start = getattr(scanner, "PERF_START_DATE", "2026-12-21")
    in_active_window = (scode != "closed") and not (
        ny_d < perf_start or (ny_d == perf_start and ny_mins < 240)
    )

    if in_active_window and isinstance(new_data, dict):
        prev_ts = int((prev_data or {}).get("updated_ts") or 0)
        new_ts = int(new_data.get("updated_ts") or 0)
        now_epoch = int(dt_ny.astimezone(timezone.utc).timestamp())
        funnel = ((new_data.get("gemini_reference") or {}).get("funnel")) or {}
        u_tot = int(funnel.get("universe_total") or 0)
        sh = new_data.get("source_health") or {}
        fv_st = (sh.get("finviz_elite") or {}).get("status", "idle")
        tv_st = (sh.get("tradingview") or {}).get("status", "idle")
        pg_st = (sh.get("polygon") or {}).get("status", "idle")
        any_disc_err = any(
            int((sh.get(k) or {}).get("err") or 0) > 0
            for k in ("finviz_elite", "tradingview", "polygon")
        )

        if (prev_ts > 0 and new_ts < prev_ts) or (new_ts > 0 and (now_epoch - new_ts) > 180):
            is_silent_fail = True
            silent_reason = "تجمّد طابع التحديث الزمني للبيانات (updated_ts قديم)"
        elif fv_st in ("down", "idle") and tv_st in ("down", "idle") and pg_st in ("down", "idle"):
            is_silent_fail = True
            silent_reason = "تعطل جميع مصادر الرصد الأساسية (Finviz + TradingView + Polygon)"
        elif u_tot == 0 and (
            scode == "regular"
            or any_disc_err
            or (scode == "pre" and ny_mins >= 260)
        ):
            is_silent_fail = True
            silent_reason = f"رجوع صفر أسهم من المصدر الخام (universe_total=0) أثناء جلسة {scode}"

    if is_silent_fail:
        WATCHDOG_STATE["silent_fails"] += 1
        cnt = WATCHDOG_STATE["silent_fails"]
        HEALTH_STATE["watchdog"] = {
            "status": "silent_fail",
            "streak": cnt,
            "reason": silent_reason,
            "over_budget_cycles": WATCHDOG_STATE["over_budget_cycles"],
        }
        print(f"[WATCHDOG] Silent failure #{cnt}: {silent_reason}")
        if cnt >= MAX_CONSECUTIVE_FAILS and not WATCHDOG_STATE["degraded_alert_active"]:
            WATCHDOG_STATE["degraded_alert_active"] = True
            WATCHDOG_STATE["degraded_reason"] = silent_reason
            send_telegram_message(
                f"⚠️ <b>إنذار فشل صامت في الرادار ({cnt} دورات متتالية)</b>\n"
                f"• السبب: <b>{_esc_tg(_redact_daemon(silent_reason))}</b>\n"
                f"• الجلسة: <b>{_esc_tg(sess.get('label'))}</b>"
            )
    else:
        WATCHDOG_STATE["silent_fails"] = 0
        HEALTH_STATE["watchdog"] = {
            "status": "healthy",
            "streak": 0,
            "over_budget_cycles": WATCHDOG_STATE["over_budget_cycles"],
        }
        if WATCHDOG_STATE["degraded_alert_active"]:
            old_reason = WATCHDOG_STATE["degraded_reason"]
            WATCHDOG_STATE["degraded_alert_active"] = False
            WATCHDOG_STATE["degraded_reason"] = ""
            send_telegram_message(
                "✅ <b>تعافى سيرفر الرادار وعاد المسح للوضع الطبيعي</b>\n"
                f"• زال العطل السابق: <b>{_esc_tg(_redact_daemon(old_reason))}</b>\n"
                f"• زمن المسحة الأخيرة: <b>{dur_sec:.2f} ثانية</b>"
            )


def record_hard_scan_failure(err, sess):
    WATCHDOG_STATE["hard_fails"] += 1
    cnt = WATCHDOG_STATE["hard_fails"]
    err_short = _redact_daemon(err)[:150]
    HEALTH_STATE["watchdog"] = {
        "status": "hard_fail",
        "streak": cnt,
        "reason": err_short,
        "over_budget_cycles": WATCHDOG_STATE["over_budget_cycles"],
    }
    if cnt >= MAX_CONSECUTIVE_FAILS and not WATCHDOG_STATE["degraded_alert_active"]:
        WATCHDOG_STATE["degraded_alert_active"] = True
        WATCHDOG_STATE["degraded_reason"] = f"استثناء برمجي متكرر: {err_short}"
        send_telegram_message(
            f"🚨 <b>إنذار تعطل مسح الرادار ({cnt} فشلات متتالية)</b>\n"
            f"• الخطأ: <code>{_esc_tg(err_short)}</code>\n"
            f"• الجلسة: <b>{_esc_tg(sess.get('label'))}</b>"
        )


def run_forever():
    setup_rotating_logs()
    init_sqlite_db()
    start_health_server()

    gh_thread = threading.Thread(target=github_sync_worker, daemon=True)
    gh_thread.start()

    # الأولوية لقاعدة SQLite المحلية، ثم GitHub، ثم الملف المحلي
    curr_data = load_snapshot_from_sqlite() or pull_data_json_from_github() or scanner.load_existing_data() or {}
    if curr_data:
        atomic_write_json(DATA_JSON_PATH, curr_data)
        HOT_SYMBOLS_SET.update(compute_hot_symbols(curr_data))

    # توثيق الصفقات السابقة في alert_log لمنع إعادة إرسالها عند الإقلاع
    ny_boot = curr_data.get("ny_date") or curr_data.get("date") or ""
    for h in (curr_data.get("history") or []):
        if h.get("symbol"):
            claim_alert_once(f"NEW_USER:{h.get('ny_date') or ny_boot}:{h.get('symbol')}")
    for h in (curr_data.get("ai_history") or []):
        if h.get("symbol"):
            claim_alert_once(f"NEW_AI:{h.get('ny_date') or ny_boot}:{h.get('symbol')}")

    start_realtime_websocket_thread()

    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        send_telegram_message(startup_message())

    last_slow_ts = 0.0
    last_gh_push_ts = 0.0

    while not STOP_EVENT.is_set():
        t0 = time.time()
        sess = scanner.get_market_session()
        HEALTH_STATE["status"] = "running"
        HEALTH_STATE["session"] = sess["label"]

        try:
            need_slow = (t0 - last_slow_ts) >= SLOW_TABS_REFRESH_SEC or not curr_data.get("news")
            prev_snapshot = json.loads(json.dumps(curr_data)) if curr_data else {}
            new_data = scanner.run_scan_cycle(include_slow_tabs=need_slow, prev_data_override=curr_data)
            if need_slow:
                last_slow_ts = time.time()

            atomic_write_json(DATA_JSON_PATH, new_data)
            dur = round(time.time() - t0, 2)
            persist_snapshot_to_sqlite(new_data, cycle_type="full_scan", duration_sec=dur)

            has_signal_change = diff_and_notify(prev_snapshot, new_data) if prev_snapshot else True
            curr_data = new_data
            HOT_SYMBOLS_SET.clear()
            HOT_SYMBOLS_SET.update(compute_hot_symbols(curr_data))

            HEALTH_STATE["scan_count"] += 1
            HEALTH_STATE["last_full_scan_at"] = datetime.now(KSA_TZ).strftime("%Y-%m-%d %I:%M:%S %p KSA")
            HEALTH_STATE["last_full_scan_sec"] = dur
            HEALTH_STATE["active_user_stocks"] = len(new_data.get("stocks") or [])
            HEALTH_STATE["active_ai_stocks"] = len(new_data.get("ai_stocks") or [])
            HEALTH_STATE["ipo_watch_count"] = len(new_data.get("ipo_watch") or [])
            evaluate_cycle_watchdog(prev_snapshot, new_data, sess, dur)

            now_ts = time.time()
            if has_signal_change or (now_ts - last_gh_push_ts) >= GITHUB_SYNC_MIN_SEC:
                enqueue_github_sync(new_data)
                last_gh_push_ts = now_ts

        except Exception as e:
            clean_err = _redact_daemon(e)
            HEALTH_STATE["status"] = f"recovered_error: {clean_err[:160]}"
            print(f"[FULL SCAN ERROR] {clean_err}")
            traceback.print_exc()
            record_hard_scan_failure(clean_err, sess)

        if sess["code"] == "closed":
            STOP_EVENT.wait(timeout=SCAN_INTERVAL_CLOSED_SEC)
            continue

        # بين كل مسحة شاملة (60 ثانية)، يعمل النبض الساخن كل 15 ثانية لمراقبة الصفقات المفتوحة وفك مزاد الطروحات
        while not STOP_EVENT.is_set():
            elapsed = time.time() - t0
            remaining = SCAN_INTERVAL_ACTIVE_SEC - elapsed
            if remaining <= 4.0:
                break
            step_wait = min(HOT_PULSE_INTERVAL_SEC, max(2.0, remaining))
            PULSE_WAKE_EVENT.wait(timeout=step_wait)
            PULSE_WAKE_EVENT.clear()
            if STOP_EVENT.is_set():
                break
            if (SCAN_INTERVAL_ACTIVE_SEC - (time.time() - t0)) <= 2.0:
                break
            try:
                curr_data, _, need_full = run_fast_hot_pulse(curr_data, scanner.get_market_session())
                if need_full:
                    break  # مسح كامل فوري: المحرك المتحفظ يقرر الإقفال وسعر الخروج الحقيقي
            except Exception as e:
                print(f"[HOT PULSE ERROR] {e}")

    # حفظ نهائي فعلي للحالة قبل الخروج (حتى لا تضيع آخر تحديثات النبض)
    try:
        if curr_data:
            atomic_write_json(DATA_JSON_PATH, curr_data)
            persist_snapshot_to_sqlite(curr_data, cycle_type="shutdown", duration_sec=0.0)
            print("[SHUTDOWN] Final snapshot saved to data.json + SQLite.")
    except Exception as e:
        print(f"[SHUTDOWN] Final save failed: {_redact_daemon(e)}")
    print("[SHUTDOWN] Engine stopped cleanly.")


if __name__ == "__main__":
    run_forever()
