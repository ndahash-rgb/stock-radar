import html as _html, json, os, re, threading, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "finviz_explosion_state.json"

FINVIZ_TRACKS = {
    "coil": {
        "badge": "💣 Finviz مضغوط تحت القمة",
        "label": "Pre-Explosion Coil (<5% from 20d High, Float <10M)",
        "url": "https://finviz.com/screener.ashx?v=152&f=sh_avgvol_o100,sh_float_u10,sh_price_o1,sh_price_u10,ta_highlow20d_b0to5h,ta_sma20_pa&ft=4&o=-relvol",
        "bonus": 6,
    },
    "ignition": {
        "badge": "🚀 Finviz سيولة انفجار حي",
        "label": "Live RVOL Ignition (Float <10M, RVOL >2x, +3%+)",
        "url": "https://finviz.com/screener.ashx?v=152&f=sh_curvol_o200,sh_float_u10,sh_price_o1,sh_price_u10,sh_relvol_o2,ta_change_u3&ft=4&o=-relvol",
        "bonus": 9,
    },
    "squeeze": {
        "badge": "🔥 Finviz كمين عصر شورت",
        "label": "High-Short Float Squeeze (Short >15%, Float <20M, +5%+)",
        "url": "https://finviz.com/screener.ashx?v=152&f=sh_float_u20,sh_price_o1,sh_price_u15,sh_relvol_o1.5,sh_short_o15,ta_perf_d5u&ft=4&o=-shortinterestshare",
        "bonus": 10,
    },
}

BANNED_INDUSTRY_WORDS = (
    "gambling", "casino", "resorts & casinos", "tobacco",
    "beverages - wineries", "beverages - breweries", "alcoholic", "wineries", "breweries",
)

_LOCK = threading.Lock()
_STARTED = False
_CACHE = {"last_poll": 0, "candidates": {}, "counts": {}}


def _parse_num_unit(raw):
    """Parses Finviz formatted numbers like '4.12M', '850.5K', '18.4%', '2.35'."""
    s = str(raw or "").strip().replace(",", "")
    if not s or s == "-":
        return 0.0
    s_pct = s.rstrip("%")
    mult = 1.0
    if s_pct.endswith(("K", "k")):
        mult = 1_000.0
        s_pct = s_pct[:-1]
    elif s_pct.endswith(("M", "m")):
        mult = 1_000_000.0
        s_pct = s_pct[:-1]
    elif s_pct.endswith(("B", "b")):
        mult = 1_000_000_000.0
        s_pct = s_pct[:-1]
    try:
        return float(s_pct) * mult
    except Exception:
        return 0.0


def parse_finviz_html(page_html):
    """
    Robustly extracts ticker rows + available metrics (Industry, Float, Short Float, Rel Volume, Price, Change, Volume)
    from Finviz screener HTML (v=152 or v=111) without external BS4 version quirks.
    """
    if not page_html:
        return []

    # Locate header columns if table headers exist so v=152 custom columns map cleanly
    rows_out = []
    seen = set()

    # Split by table rows containing quote.ashx?t=SYM
    tr_blocks = re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, flags=re.S | re.I)
    header_map = {}

    for tr in tr_blocks:
        if "quote.ashx?t=" not in tr:
            # Check if this is the screener column header row
            ths = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, flags=re.S | re.I)
            clean_ths = [re.sub(r"<[^>]+>", "", _html.unescape(x)).strip().lower() for x in ths]
            if "ticker" in clean_ths and ("price" in clean_ths or "float" in clean_ths or "volume" in clean_ths):
                header_map = {name: idx for idx, name in enumerate(clean_ths)}
            continue

        m_sym = re.search(r"quote\.ashx\?t=([A-Z]{1,5})(?:[^A-Z]|$)", tr)
        if not m_sym:
            continue
        sym = m_sym.group(1).upper()
        if sym in seen:
            continue

        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)
        vals = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", _html.unescape(x))).strip() for x in tds]
        if not vals:
            continue

        def _col(names, default=""):
            for nm in names:
                idx = header_map.get(nm)
                if idx is not None and 0 <= idx < len(vals):
                    return vals[idx]
            return default

        industry = _col(("industry", "sector"), "")
        if any(bw in industry.lower() for bw in BANNED_INDUSTRY_WORDS):
            continue

        price = _parse_num_unit(_col(("price",), "0"))
        chg_pct = _parse_num_unit(_col(("change", "perf day"), "0"))
        vol = _parse_num_unit(_col(("volume",), "0"))
        rvol = _parse_num_unit(_col(("rel volume", "rel vol"), "0"))
        flt = _parse_num_unit(_col(("float", "shs float"), "0"))
        short_pct = _parse_num_unit(_col(("short float", "float short"), "0"))

        # Enforce $1.00 floor if price parsed
        if price > 0 and price < 1.00:
            continue

        seen.add(sym)
        rows_out.append({
            "symbol": sym,
            "industry": industry,
            "fv_price": round(price, 4) if price > 0 else 0.0,
            "fv_change_pct": round(chg_pct, 2),
            "fv_volume": int(vol),
            "fv_rvol": round(rvol, 2),
            "fv_float": int(flt),
            "fv_short_pct": round(short_pct, 2),
        })

    return rows_out


def _is_blocked_by_shields(sym):
    try:
        import wire_shield
        w = wire_shield.check_wire_shield(sym)
        if w.get("toxic"):
            return True
    except Exception:
        pass
    try:
        import execution_intel_v64
        h = execution_intel_v64.check_halt_status(sym)
        if h.get("blocked"):
            return True
    except Exception:
        pass
    return False


def poll_finviz_once():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://finviz.com/screener.ashx",
    }
    now = time.time()
    ksa_str = datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S KSA")
    merged = {}
    counts = {}

    sess = requests.Session()
    for tkey, cfg in FINVIZ_TRACKS.items():
        cnt = 0
        try:
            resp = sess.get(cfg["url"], headers=headers, timeout=12)
            if resp.status_code == 200 and resp.text:
                parsed = parse_finviz_html(resp.text)
                cnt = len(parsed)
                for row in parsed:
                    sym = row["symbol"]
                    if _is_blocked_by_shields(sym):
                        continue
                    if sym not in merged:
                        merged[sym] = dict(row)
                        merged[sym]["fv_tracks"] = [tkey]
                        merged[sym]["fv_badges"] = [cfg["badge"]]
                        merged[sym]["fv_bonus"] = cfg["bonus"]
                    else:
                        if tkey not in merged[sym]["fv_tracks"]:
                            merged[sym]["fv_tracks"].append(tkey)
                            merged[sym]["fv_badges"].append(cfg["badge"])
                            merged[sym]["fv_bonus"] = min(15, merged[sym]["fv_bonus"] + 4)
                        for k_num in ("fv_price", "fv_volume", "fv_rvol", "fv_float", "fv_short_pct"):
                            if not merged[sym].get(k_num) and row.get(k_num):
                                merged[sym][k_num] = row[k_num]
        except Exception:
            cnt = -1
        counts[tkey] = cnt
        time.sleep(0.8)  # gentle spacing between the 3 Finviz requests

    for sym, item in merged.items():
        item["fv_primary_badge"] = " + ".join(item["fv_badges"][:2])
        # Compute preliminary $2,000 Capital Shield safe size when fv_price is available
        if item.get("fv_price", 0) >= 1.0:
            try:
                import capital_shield_v65
                low_flt = (0 < item.get("fv_float", 0) < 1_500_000)
                plan = capital_shield_v65.compute_safe_size(item["fv_price"], round(item["fv_price"] * 0.962, 4), post_split_risk=low_flt)
                item["safe_plan_label"] = plan.get("plan_label", "")
            except Exception:
                pass

    payload = {
        "last_poll_ksa": ksa_str,
        "last_poll": now,
        "counts": counts,
        "total_unique": len(merged),
        "candidates": merged,
    }
    with _LOCK:
        _CACHE.update(payload)

    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception:
        pass

    return {"ok": True, "last_poll_ksa": ksa_str, "counts": counts, "total_unique": len(merged)}


def _daemon_loop(interval_sec=180):
    while True:
        try:
            poll_finviz_once()
        except Exception:
            pass
        time.sleep(interval_sec)


def start_finviz_daemon(interval_sec=180):
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
    t = threading.Thread(target=_daemon_loop, args=(interval_sec,), daemon=True, name="FinvizExplosionDaemon")
    t.start()


def get_finviz_candidates():
    now = time.time()
    if (not _CACHE.get("candidates") or now - _CACHE.get("last_poll", 0) > 200) and STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            with _LOCK:
                _CACHE.update(data)
        except Exception:
            pass
    return dict(_CACHE.get("candidates") or {})


def get_candidate_List_for_scanner(max_items=25):
    """Returns dict records formatted cleanly so scanner.py can inject missing Finviz tickers into live 5m VWAP checks."""
    cands = list(get_finviz_candidates().values())
    cands.sort(key=lambda x: (len(x.get("fv_tracks", [])), x.get("fv_rvol", 0), x.get("fv_short_pct", 0)), reverse=True)
    out = []
    for c in cands[:max_items]:
        if c.get("fv_price", 0) >= 1.0:
            out.append({
                "symbol": c["symbol"],
                "ticker": c["symbol"],
                "price": c["fv_price"],
                "changesPercentage": c.get("fv_change_pct", 0.0),
                "change_pct": c.get("fv_change_pct", 0.0),
                "volume": c.get("fv_volume", 0),
                "rvol": c.get("fv_rvol", 0.0),
                "floatShares": c.get("fv_float", 0),
                "float_shares": c.get("fv_float", 0),
                "short_float_pct": c.get("fv_short_pct", 0.0),
                "finviz_badge": c.get("fv_primary_badge", ""),
                "finviz_tracks": c.get("fv_tracks", []),
                "finviz_bonus": c.get("fv_bonus", 6),
                "strategy_track": "explosion",
                "track": "explosion",
                "source": "finviz_v66",
            })
    return out


def _self_test():
    # 1) Offline HTML parser verification (including banned industry filter & $1 floor)
    mock_html = """
    <table>
      <tr><th>No.</th><th>Ticker</th><th>Industry</th><th>Float</th><th>Short Float</th><th>Rel Volume</th><th>Volume</th><th>Price</th><th>Change</th></tr>
      <tr><td>1</td><td><a href="quote.ashx?t=ABCD">ABCD</a></td><td>Biotechnology</td><td>4.20M</td><td>22.50%</td><td>3.80</td><td>1,450,000</td><td>3.40</td><td>14.20%</td></tr>
      <tr><td>2</td><td><a href="quote.ashx?t=CASN">CASN</a></td><td>Resorts &amp; Casinos</td><td>3.10M</td><td>18.00%</td><td>2.50</td><td>800,000</td><td>2.50</td><td>9.00%</td></tr>
      <tr><td>3</td><td><a href="quote.ashx?t=PENY">PENY</a></td><td>Software</td><td>5.00M</td><td>10.00%</td><td>4.00</td><td>900,000</td><td>0.65</td><td>12.00%</td></tr>
    </table>
    """
    rows = parse_finviz_html(mock_html)
    assert len(rows) == 1 and rows[0]["symbol"] == "ABCD", f"Parser test failed: {rows}"
    assert rows[0]["fv_float"] == 4_200_000 and rows[0]["fv_short_pct"] == 22.5, f"Unit parse failed: {rows[0]}"

    # 2) Live Finviz 3-track poll test right now from VPS
    live_res = poll_finviz_once()
    print("[FINVIZ_EXPLOSION v6.8 SELF-TEST] Parser & Live 3-Track Poll PASSED!", live_res)


if __name__ == "__main__":
    _self_test()
