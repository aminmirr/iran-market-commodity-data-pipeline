#!/usr/bin/env python3
"""
Download global market data with trading volume into the same SQLite database:

1. Yahoo Finance daily OHLCV (COMEX gold/silver futures, GLD/SLV ETFs, dollar index, US 10y yield)
   -> table `global_prices`
2. CFTC Commitments of Traders, disaggregated futures report (who holds gold and silver futures:
   managed money, producers, swap dealers) -> table `cot`

Re-runs only fetch what is missing: Yahoo from the last stored date, CFTC from the latest year stored.
Uses only the Python standard library.

Usage:
    python -m collectors.global_              # both sources
    python -m collectors.global_ --only yahoo
    python -m collectors.global_ --only cot --cot-from 2010
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import random
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from collectors import select_assets

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={p1}&period2={p2}&interval=1d"
COT_URL = "https://www.cftc.gov/files/dea/history/fut_disagg_txt_{year}.zip"

COT_COLUMNS = {
    "open_interest": "Open_Interest_All",
    "prod_long": "Prod_Merc_Positions_Long_All",
    "prod_short": "Prod_Merc_Positions_Short_All",
    "swap_long": "Swap_Positions_Long_All",
    "swap_short": "Swap__Positions_Short_All",
    "mm_long": "M_Money_Positions_Long_All",
    "mm_short": "M_Money_Positions_Short_All",
    "other_long": "Other_Rept_Positions_Long_All",
    "other_short": "Other_Rept_Positions_Short_All",
    "nonrept_long": "NonRept_Positions_Long_All",
    "nonrept_short": "NonRept_Positions_Short_All",
}

# Yahoo answers 429 to a full browser User-Agent sent without browser cookies; a short one works.
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS global_symbols (
    symbol      TEXT PRIMARY KEY,
    description TEXT
);
CREATE TABLE IF NOT EXISTS global_prices (
    symbol     TEXT NOT NULL,
    date       TEXT NOT NULL,     -- ISO YYYY-MM-DD (exchange date)
    open       REAL,
    high       REAL,
    low        REAL,
    close      REAL,
    adj_close  REAL,
    volume     INTEGER,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, date)
);
CREATE TABLE IF NOT EXISTS cot (
    market        TEXT NOT NULL,  -- gold / silver
    report_date   TEXT NOT NULL,  -- ISO, positions as of this Tuesday
    open_interest INTEGER,
    prod_long INTEGER, prod_short INTEGER,
    swap_long INTEGER, swap_short INTEGER,
    mm_long INTEGER, mm_short INTEGER,          -- managed money (funds)
    other_long INTEGER, other_short INTEGER,
    nonrept_long INTEGER, nonrept_short INTEGER,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (market, report_date)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    run_at      TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    mode        TEXT,
    rows_saved  INTEGER,
    status      TEXT,
    message     TEXT
);
"""

log = logging.getLogger("global")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def http_get(url: str, retries: int = 4) -> bytes:
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                wait = 10 * 2 ** (attempt - 1)
                log.warning("HTTP %s, retry in %ss", exc.code, wait)
                time.sleep(wait)
                continue
            raise
        except urllib.error.URLError as exc:
            if attempt < retries:
                wait = 5 * 2 ** (attempt - 1)
                log.warning("network error (%s), retry in %ss", exc.reason, wait)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError("unreachable")


def polite_sleep() -> None:
    time.sleep(random.uniform(1.5, 3.0))


def write_log(conn, symbol, mode, rows, status, message="") -> None:
    conn.execute("INSERT INTO fetch_log VALUES (?, ?, ?, ?, ?, ?)",
                 (now_iso(), symbol, mode, rows, status, message))
    conn.commit()


# ------------------------------------------------------------------------- Yahoo

def exchange_tz(meta: dict) -> tzinfo:
    """The exchange timezone from a Yahoo chart meta block, UTC when unknown."""
    try:
        return ZoneInfo(meta["exchangeTimezoneName"])
    except (ZoneInfoNotFoundError, KeyError, TypeError, ValueError):
        # `meta` may be None or a non-dict (the API can answer "meta": null), so the
        # name is read defensively: this handler must never raise.
        name = meta.get("exchangeTimezoneName") if isinstance(meta, dict) else None
        log.warning("exchangeTimezoneName missing or unknown (%r), falling back to UTC", name)
        return timezone.utc


def bar_date(ts: int, tz: tzinfo) -> str:
    """The ISO YYYY-MM-DD date of a bar timestamp, in the exchange timezone."""
    return datetime.fromtimestamp(ts, tz=tz).date().isoformat()


def build_rows(res: dict, symbol: str, exchange_today: str) -> tuple[list[tuple], int, int]:
    """Turn one chart-API result element into `global_prices` rows.

    Returns `(rows, skipped_incomplete, skipped_null)`. Each row is the 9-tuple
    `(symbol, date, open, high, low, close, adj_close, volume, fetched_at)` with
    `fetched_at` left as `None` for the caller to fill. Bars dated today in the
    exchange's clock are still forming and are dropped; bars without a close are
    dropped too, and so is a bar whose price arrays do not reach its position.
    """
    ts = res.get("timestamp") or []
    quote = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
    tz = exchange_tz(res["meta"])

    rows = []
    skipped_incomplete = 0
    skipped_null = 0
    for i, t in enumerate(ts):
        # Yahoo does return price arrays shorter than `timestamp`. Indexing by position
        # without this check raised IndexError, which aborted the whole symbol in
        # `sync_yahoo`; a bar the arrays do not reach is a bar we do not have.
        if any(i >= len(quote.get(key) or [])
               for key in ("open", "high", "low", "close", "volume")):
            skipped_null += 1
            continue
        close = quote["close"][i]
        if close is None:
            skipped_null += 1
            continue
        day = bar_date(t, tz)
        if day >= exchange_today:
            skipped_incomplete += 1
            continue
        # A None inside a full-length array is a real hole in one field, not a missing
        # bar: the bar is still stored, with that field as None.
        rows.append((symbol, day, quote["open"][i], quote["high"][i], quote["low"][i], close,
                     adj[i] if i < len(adj) else None, quote["volume"][i], None))
    return rows, skipped_incomplete, skipped_null


def sync_yahoo(conn: sqlite3.Connection, symbol: str, *, now: datetime | None = None) -> int:
    last = conn.execute("SELECT MAX(date) FROM global_prices WHERE symbol = ?", (symbol,)).fetchone()[0]
    if last:
        # refetch the last 10 days: the latest bar is often partial and gets revised
        p1 = int(datetime.fromisoformat(last).replace(tzinfo=timezone.utc).timestamp()) - 10 * 86400
        mode = "incremental"
    else:
        p1 = 946684800  # 2000-01-01
        mode = "full"
    url = YAHOO_URL.format(symbol=urllib.parse.quote(symbol), p1=p1, p2=int(time.time()))
    body = json.loads(http_get(url))
    result = (body.get("chart") or {}).get("result")
    if not result:
        raise RuntimeError(f"no data: {body.get('chart', {}).get('error')}")
    res = result[0]
    tz = exchange_tz(res["meta"])
    exchange_today = (now or datetime.now(timezone.utc)).astimezone(tz).date().isoformat()

    rows, skipped_incomplete, skipped_null = build_rows(res, symbol, exchange_today)
    fetched = now_iso()
    rows = [row[:-1] + (fetched,) for row in rows]
    conn.executemany(
        "INSERT OR REPLACE INTO global_prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    log.info("%s: %s, %d rows saved, %d incomplete skipped, %d null skipped",
             symbol, mode, len(rows), skipped_incomplete, skipped_null)
    write_log(conn, symbol, mode, len(rows), "ok")
    return len(rows)


# --------------------------------------------------------------------------- CFTC

def to_int(text: str) -> int | None:
    text = (text or "").strip().replace(",", "")
    return int(float(text)) if text and text != "." else None


def cot_report_date(rec: dict) -> str | None:
    """The date column is named differently across yearly files; return ISO YYYY-MM-DD or None."""
    for col in ("Report_Date_as_YYYY-MM-DD", "Report_Date_as_MM_DD_YYYY"):
        text = (rec.get(col) or "").strip()[:10]
        if not text:
            continue
        for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
            try:
                return datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                pass
    text = (rec.get("As_of_Date_In_Form_YYMMDD") or "").strip()
    try:
        return datetime.strptime(text, "%y%m%d").date().isoformat()
    except ValueError:
        return None


def sync_cot_year(conn: sqlite3.Connection, year: int, markets: dict[str, str]) -> int:
    raw = http_get(COT_URL.format(year=year))
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        # the archive may start with a directory entry: take the first text file
        name = next(n for n in zf.namelist() if n.lower().endswith(".txt"))
        text = zf.read(name).decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    fetched = now_iso()
    rows = []
    for rec in reader:
        rec = {k.strip(): v for k, v in rec.items() if k}
        code = (rec.get("CFTC_Contract_Market_Code") or "").strip()
        if code not in markets:
            continue
        report_date = cot_report_date(rec)
        if report_date is None:
            log.warning("COT %d: row without a readable date skipped", year)
            continue
        values = [to_int(rec.get(col)) for col in COT_COLUMNS.values()]
        rows.append((markets[code], report_date, *values, fetched))
    conn.executemany(
        f"INSERT OR REPLACE INTO cot VALUES ({', '.join('?' * (3 + len(COT_COLUMNS)))})", rows)
    conn.commit()
    log.info("COT %d: %d rows saved", year, len(rows))
    write_log(conn, f"COT_{year}", "year", len(rows), "ok")
    return len(rows)


def sync_cot(conn: sqlite3.Connection, start_year: int, markets: dict[str, str]) -> int:
    # resume from the earliest year in which some configured market is still missing
    firsts = []
    for market in markets.values():
        latest = conn.execute("SELECT MAX(report_date) FROM cot WHERE market = ?", (market,)).fetchone()[0]
        firsts.append(int(latest[:4]) if latest else start_year)
    first = min(firsts)
    total = 0
    for year in range(first, date.today().year + 1):
        try:
            total += sync_cot_year(conn, year, markets)
        except urllib.error.HTTPError as exc:
            log.warning("COT %d: HTTP %s (not published yet?)", year, exc.code)
            write_log(conn, f"COT_{year}", "year", 0, "error", f"HTTP {exc.code}")
        polite_sleep()
    return total


# --------------------------------------------------------------------------- main

def sync(db: Path, ids: list[str] | None = None, *, only: str | None = None, cot_from: int = 2010) -> int:
    """Update Yahoo and/or COT assets (registry ids; default all). Returns rows written.

    `only` limits the run to "yahoo" or "cot". Raises RuntimeError if some Yahoo symbols failed.
    """
    wanted = None if ids is None else set(ids)

    def chosen(source: str):
        return [a for a in select_assets(source, None) if wanted is None or a.id in wanted]

    yahoo_all = select_assets("yahoo", None)
    yahoo = chosen("yahoo") if only in (None, "yahoo") else []
    # market name stored in the cot table: the asset id without its "cot_" prefix
    cot = {a.symbol: a.id.removeprefix("cot_") for a in chosen("cot")} if only in (None, "cot") else {}

    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT OR REPLACE INTO global_symbols VALUES (?, ?)", [(a.symbol, a.name_fa) for a in yahoo_all])
    conn.commit()

    failed = []
    total = 0
    for i, asset in enumerate(yahoo):
        try:
            total += sync_yahoo(conn, asset.symbol)
        except Exception as exc:
            log.error("%s: %s", asset.symbol, exc)
            write_log(conn, asset.symbol, None, 0, "error", str(exc))
            failed.append(asset.symbol)
        if i < len(yahoo) - 1:
            polite_sleep()
    if cot:
        total += sync_cot(conn, cot_from, cot)
    conn.close()

    if failed:
        raise RuntimeError(f"not updated: {', '.join(failed)}")
    return total


def main(argv: list[str] | None = None) -> int:
    yahoo = {a.symbol: a.id for a in select_assets("yahoo", None)}
    parser = argparse.ArgumentParser(description="Save global OHLCV and CFTC COT data to SQLite.")
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"))
    parser.add_argument("--only", choices=["yahoo", "cot"])
    parser.add_argument("--symbols", nargs="+", default=list(yahoo), help="Yahoo tickers")
    parser.add_argument("--cot-from", type=int, default=2010, help="first COT year on a fresh database")
    args = parser.parse_args(argv)

    unknown = [s for s in args.symbols if s not in yahoo]
    if unknown:
        parser.error(f"unknown symbols: {', '.join(unknown)}. Valid symbols: {', '.join(yahoo)}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    ids = [yahoo[s] for s in args.symbols] + [a.id for a in select_assets("cot", None)]
    try:
        sync(args.db, ids, only=args.only, cot_from=args.cot_from)
    except RuntimeError as exc:
        log.error(str(exc))
        return 1
    log.info("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
