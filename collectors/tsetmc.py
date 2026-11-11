#!/usr/bin/env python3
"""
Download Tehran Stock Exchange / Fara Bourse data from TSETMC into the project SQLite database:
copper and zinc/lead producers, metal sector funds, and commodity (gold/silver) funds.

Tables:
  ts_instruments   ins_code, ticker, name, category
  ts_prices        daily OHLC, volume, value, trades (Rial, NOT adjusted for capital increases)
  ts_adjust        capital-increase / dividend adjustment points (adjusted vs unadjusted close)
  ts_client_type   daily buy/sell volume, value and count by real (individual) and legal traders
  ts_fund_nav      NAV snapshot of each fund at fetch time (TSETMC only serves the current NAV,
                   so history builds up one row per run)

Each run updates every instrument that has not been updated yet today, oldest first, and stops when
--max-seconds is used up, so it can be run repeatedly in short sessions. Needs an Iranian connection.

Usage:
    python -m collectors.tsetmc
    python -m collectors.tsetmc --categories copper_stock zinc_stock --max-seconds 38
    python -m collectors.tsetmc --list
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from collectors import Blocked, select_assets

API = "https://cdn.tsetmc.com/api"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://main.tsetmc.com/", "Origin": "https://main.tsetmc.com"}

FUND_CATEGORIES = {"metal_fund", "silver_fund", "commodity_fund"}
CLIENT_TYPE_CATEGORIES = {"copper_stock", "zinc_stock", "metal_fund"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ts_instruments (
    ins_code TEXT PRIMARY KEY, ticker TEXT, name TEXT, category TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ts_prices (
    ins_code TEXT NOT NULL, date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, last REAL, yesterday REAL,
    volume REAL, value REAL, trades REAL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (ins_code, date)
);
CREATE TABLE IF NOT EXISTS ts_adjust (
    ins_code TEXT NOT NULL, date TEXT NOT NULL, close_adjusted REAL, close_unadjusted REAL,
    PRIMARY KEY (ins_code, date)
);
CREATE TABLE IF NOT EXISTS ts_client_type (
    ins_code TEXT NOT NULL, date TEXT NOT NULL,
    real_buy_volume REAL, real_sell_volume REAL, legal_buy_volume REAL, legal_sell_volume REAL,
    real_buy_value REAL, real_sell_value REAL, legal_buy_value REAL, legal_sell_value REAL,
    real_buy_count REAL, real_sell_count REAL, legal_buy_count REAL, legal_sell_count REAL,
    PRIMARY KEY (ins_code, date)
);
CREATE TABLE IF NOT EXISTS ts_fund_nav (
    ins_code TEXT NOT NULL, date TEXT NOT NULL, time TEXT,
    nav_redemption REAL, nav_subscription REAL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (ins_code, date)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    run_at TEXT NOT NULL, symbol TEXT NOT NULL, mode TEXT, rows_saved INTEGER, status TEXT, message TEXT
);
"""

log = logging.getLogger("tsetmc")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get(path: str, retries: int = 3):
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(API + path, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise Blocked("HTTP 403 from TSETMC: use an Iranian connection (VPN off) and retry later")
            if exc.code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(10 * attempt)
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries:
                time.sleep(5 * attempt)
                continue
            raise


def pause() -> None:
    time.sleep(random.uniform(0.8, 1.6))


def iso(d: int) -> str:
    return f"{d // 10000:04d}-{d // 100 % 100:02d}-{d % 100:02d}"


def fa(text: str) -> str:
    return (text or "").replace("ي", "ی").replace("ك", "ک").strip()


def sync_instrument(conn: sqlite3.Connection, ins: str, ticker: str, category: str) -> int:
    fetched = now_iso()
    have = conn.execute("SELECT COUNT(*) FROM ts_prices WHERE ins_code = ?", (ins,)).fetchone()[0]
    days = 0 if have == 0 else 30  # 0 = full history
    rows = get(f"/ClosingPrice/GetClosingPriceDailyList/{ins}/{days}")["closingPriceDaily"]
    conn.executemany(
        "INSERT OR REPLACE INTO ts_prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(ins, iso(r["dEven"]), r["priceFirst"], r["priceMax"], r["priceMin"], r["pClosing"], r["pDrCotVal"],
          r["priceYesterday"], r["qTotTran5J"], r["qTotCap"], r["zTotTran"], fetched) for r in rows if r["dEven"]])
    pause()

    adj = get(f"/ClosingPrice/GetPriceAdjustList/{ins}")["priceAdjust"] or []
    conn.executemany("INSERT OR REPLACE INTO ts_adjust VALUES (?, ?, ?, ?)",
                     [(ins, iso(a["dEven"]), a["pClosing"], a["pClosingNotAdjusted"]) for a in adj])

    if category in CLIENT_TYPE_CATEGORIES:
        pause()
        ct = get(f"/ClientType/GetClientTypeHistory/{ins}")["clientType"] or []
        if have:
            cutoff = int(date.today().strftime("%Y%m%d")) - 10000  # keep re-saving only the last year
            ct = [c for c in ct if c["recDate"] >= cutoff]
        conn.executemany(
            "INSERT OR REPLACE INTO ts_client_type VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(ins, iso(c["recDate"]), c["buy_I_Volume"], c["sell_I_Volume"], c["buy_N_Volume"], c["sell_N_Volume"],
              c["buy_I_Value"], c["sell_I_Value"], c["buy_N_Value"], c["sell_N_Value"],
              c["buy_I_Count"], c["sell_I_Count"], c["buy_N_Count"], c["sell_N_Count"]) for c in ct])

    if category in FUND_CATEGORIES:
        pause()
        etf = (get(f"/Fund/GetETFByInsCode/{ins}") or {}).get("etf")
        if etf and etf.get("pRedTran"):
            conn.execute("INSERT OR REPLACE INTO ts_fund_nav VALUES (?, ?, ?, ?, ?, ?)",
                         (ins, iso(etf["deven"]), str(etf.get("hEven")), etf["pRedTran"], etf.get("pSubTran"), fetched))

    if have == 0:
        pause()
        info = get(f"/Instrument/GetInstrumentInfo/{ins}").get("instrumentInfo") or {}
        name = fa(info.get("lVal30", ""))
    else:
        name = conn.execute("SELECT name FROM ts_instruments WHERE ins_code = ?", (ins,)).fetchone()[0]
    conn.execute("INSERT OR REPLACE INTO ts_instruments VALUES (?, ?, ?, ?, ?)", (ins, ticker, name, category, fetched))
    conn.execute("INSERT INTO fetch_log VALUES (?, ?, ?, ?, ?, ?)",
                 (fetched, f"TS_{ticker}", "full" if have == 0 else "incremental", len(rows), "ok", ""))
    conn.commit()
    return len(rows)


CATEGORIES = ("copper_stock", "zinc_stock", "metal_fund", "silver_fund", "commodity_fund")


def instruments(categories: list[str] | None = None, ids: list[str] | None = None) -> list[tuple[str, str, str]]:
    """(ins_code, ticker, category) for tsetmc assets in the registry, optionally filtered by groups."""
    out = []
    for a in select_assets("tsetmc", ids):
        category = next((g for g in a.groups if g in CATEGORIES), None)
        if category is None:
            log.warning("%s: no tsetmc category in groups %s, skipped", a.id, list(a.groups))
            continue
        if categories and category not in categories:
            continue
        out.append((a.ins_code, a.name_fa, category))
    return out


def update(conn: sqlite3.Connection, todo: list[tuple[str, str, str]], max_seconds: float | None):
    """Update instruments in order until the time budget is used up.

    Returns (rows, failed tickers, left): `left` instruments were not started.
    """
    start = time.monotonic()
    rows = 0
    failed = []
    for k, (ins, ticker, cat) in enumerate(todo):
        if max_seconds and time.monotonic() - start > max_seconds:
            log.info("time budget used: %d left for the next run", len(todo) - k)
            return rows, failed, todo[k:]
        try:
            n = sync_instrument(conn, ins, ticker, cat)
            rows += n
            log.info("%s (%s): %d price rows", ticker, cat, n)
        except Blocked:
            raise
        except Exception as exc:  # keep going with the next instrument
            log.error("%s: %s", ticker, exc)
            failed.append(ticker)
            conn.execute("INSERT INTO fetch_log VALUES (?, ?, ?, ?, ?, ?)",
                         (now_iso(), f"TS_{ticker}", None, 0, "error", str(exc)))
            conn.commit()
        pause()
    return rows, failed, []


def open_todo(db: Path, wanted: list[tuple[str, str, str]]):
    """Open the database; return (connection, instruments not yet updated today)."""
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    today = date.today().isoformat()
    done = {r[0] for r in conn.execute(
        "SELECT ins_code FROM ts_instruments WHERE substr(updated_at, 1, 10) = ?", (today,))}
    todo = [i for i in wanted if i[0] not in done]
    log.info("%d instruments to update", len(todo))
    return conn, todo


def sync(db: Path, ids: list[str] | None = None, *, categories: list[str] | None = None,
         max_seconds: float | None = None) -> int:
    """Update tsetmc assets (registry ids; default all) until none is left. Returns price rows written.

    With max_seconds the work runs in chunks of that length. An instrument that fails is tried
    once per call. Raises Blocked on HTTP 403, RuntimeError if some instruments failed.
    """
    conn, todo = open_todo(db, instruments(categories, ids))
    total = 0
    failed = []
    try:
        while todo:
            rows, bad, todo = update(conn, todo, max_seconds)
            total += rows
            failed += bad
    finally:
        conn.close()
    if failed:
        raise RuntimeError(f"not updated: {', '.join(failed)}")
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save TSETMC metal stocks and funds to SQLite.")
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"))
    parser.add_argument("--categories", nargs="+", choices=CATEGORIES, help="limit to these categories (groups)")
    parser.add_argument("--max-seconds", type=float, default=None,
                        help="stop starting new instruments after this many seconds")
    parser.add_argument("--list", action="store_true", help="print the instrument list and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    wanted = instruments(args.categories)
    if args.list:
        for ins, t, c in wanted:
            print(f"{c:15} {t:10} {ins}")
        return 0

    conn, todo = open_todo(args.db, wanted)
    try:
        update(conn, todo, args.max_seconds)
    except Blocked as exc:
        log.error(str(exc))
        return 1
    finally:
        conn.close()
    log.info("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
