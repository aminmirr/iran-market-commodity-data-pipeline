#!/usr/bin/env python3
"""
Download daily price history from TGJU (tgju.org) into a local SQLite database.

First run downloads the full history of each symbol; later runs only fetch the
newest rows (with a small overlap, so late corrections are picked up).
Requests are spaced out and retried gently to stay well under any rate limit.

Values are stored exactly as TGJU publishes them:
  - Iranian market symbols (dollar, gold gram, coins, ...) are in RIAL
  - Global symbols (ons, silver, oil_brent, crypto-bitcoin) are in USD
See the `symbols` table for each symbol's unit.

Usage:
    python -m collectors.tgju                      # default symbol set
    python -m collectors.tgju --symbols geram18 ons
    python -m collectors.tgju --full               # re-download everything
    python -m collectors.tgju --csv-dir ./csv      # also export one CSV per symbol
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from collectors import Blocked, select_assets

API_URL = "https://api.tgju.org/v1/market/indicator/summary-table-data/{symbol}"
PAGE_SIZE = 1000
OVERLAP_ROWS = 7
DELAY_RANGE = (2.0, 4.0)
MAX_RETRIES = 4

HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Origin": "https://www.tgju.org",
    "Referer": "https://www.tgju.org/",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS symbols (
    symbol   TEXT PRIMARY KEY,
    name_fa  TEXT,
    unit     TEXT,
    market   TEXT
);
CREATE TABLE IF NOT EXISTS prices (
    symbol      TEXT NOT NULL,
    date        TEXT NOT NULL,      -- Gregorian, ISO YYYY-MM-DD
    date_jalali TEXT,               -- YYYY/MM/DD
    open        REAL,
    low         REAL,
    high        REAL,
    close       REAL,
    change      REAL,               -- signed, vs previous close
    change_pct  REAL,               -- signed percent
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (symbol, date)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    run_at      TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    mode        TEXT,               -- full / incremental
    rows_saved  INTEGER,
    status      TEXT,
    message     TEXT
);
"""

log = logging.getLogger("tgju")


# --------------------------------------------------------------------------- HTTP

class _Response:
    def __init__(self, status_code: int, body: bytes):
        self.status_code = status_code
        self._body = body

    def json(self):
        return json.loads(self._body)


class UrllibSession:
    """Standard-library HTTP client, so the script runs with no dependencies."""

    def __init__(self):
        self.headers = dict(HEADERS)

    def get(self, url: str, params: dict | None = None, timeout: int = 30) -> _Response:
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _Response(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return _Response(exc.code, exc.read() or b"")


def make_session():
    """Use curl_cffi (browser-like TLS fingerprint) if installed, else the standard library."""
    try:
        from curl_cffi import requests as cffi_requests
    except ImportError:
        log.debug("HTTP client: urllib")
        return UrllibSession()
    session = cffi_requests.Session(impersonate="chrome")
    session.headers.update(HEADERS)
    log.debug("HTTP client: curl_cffi")
    return session


def polite_sleep() -> None:
    time.sleep(random.uniform(*DELAY_RANGE))


def fetch_page(session, symbol: str, start: int, length: int, order: str) -> dict:
    params = {
        "start": start,
        "length": length,
        "lang": "fa",
        "order_dir": order,
        "convert_to_ad": 1,
        "from": "1300/01/01",
        "to": "1500/01/01",
    }
    url = API_URL.format(symbol=symbol)
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = session.get(url, params=params, timeout=30)
        except Exception as exc:  # network error
            wait = 5 * 2 ** (attempt - 1)
            log.warning("%s: network error (%s), retry in %ss", symbol, exc, wait)
            time.sleep(wait)
            continue

        if resp.status_code == 200:
            return resp.json()
        if resp.status_code == 403:
            raise Blocked(
                "HTTP 403 from TGJU. Stop for now and try again later "
                "(and check you are on an Iranian connection, VPN off)."
            )
        if resp.status_code in (429, 500, 502, 503, 504):
            wait = 10 * 2 ** (attempt - 1)
            log.warning("%s: HTTP %s, retry in %ss", symbol, resp.status_code, wait)
            time.sleep(wait)
            continue
        raise RuntimeError(f"{symbol}: unexpected HTTP {resp.status_code}")
    raise RuntimeError(f"{symbol}: giving up after {MAX_RETRIES} attempts")


# ------------------------------------------------------------------------ parsing

TAG_RE = re.compile(r"<[^>]+>")
CLASS_RE = re.compile(r'class="([^"]*)"')


def to_number(text: str) -> float | None:
    text = TAG_RE.sub("", text or "").replace(",", "").replace("%", "").strip()
    if text in ("", "-"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def signed(cell: str) -> float | None:
    """Change cells carry no sign; TGJU marks direction with class high/low."""
    value = to_number(cell)
    if value is None:
        return None
    match = CLASS_RE.search(cell or "")
    if match and "low" in match.group(1).split():
        return -abs(value)
    return abs(value)


def parse_row(row: list[str]) -> dict | None:
    """Row order: open, low, high, close, change, change_pct, date_ad, date_jalali."""
    if len(row) < 8:
        return None
    try:
        date = datetime.strptime(row[6].strip(), "%Y/%m/%d").date().isoformat()
    except ValueError:
        return None
    close = to_number(row[3])
    if close is None:
        return None
    return {
        "date": date,
        "date_jalali": row[7].strip(),
        "open": to_number(row[0]),
        "low": to_number(row[1]),
        "high": to_number(row[2]),
        "close": close,
        "change": signed(row[4]),
        "change_pct": signed(row[5]),
    }


# ----------------------------------------------------------------------- database

def open_db(path: Path, assets) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany(
        "INSERT OR REPLACE INTO symbols (symbol, name_fa, unit, market) VALUES (?, ?, ?, ?)",
        [(a.symbol, a.name_fa, a.unit, "global" if "global" in a.groups else "domestic") for a in assets],
    )
    conn.commit()
    return conn


def save_rows(conn: sqlite3.Connection, symbol: str, rows: list[dict]) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.executemany(
        """INSERT OR REPLACE INTO prices
           (symbol, date, date_jalali, open, low, high, close, change, change_pct, fetched_at)
           VALUES (:symbol, :date, :date_jalali, :open, :low, :high, :close,
                   :change, :change_pct, :fetched_at)""",
        [{**r, "symbol": symbol, "fetched_at": now} for r in rows],
    )
    conn.commit()
    return len(rows)


def stored_count(conn: sqlite3.Connection, symbol: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM prices WHERE symbol = ?", (symbol,)).fetchone()[0]


def write_log(conn, symbol, mode, rows, status, message="") -> None:
    conn.execute(
        "INSERT INTO fetch_log VALUES (?, ?, ?, ?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), symbol, mode, rows, status, message),
    )
    conn.commit()


# -------------------------------------------------------------------------- logic

def sync_symbol(session, conn, symbol: str, full: bool) -> int:
    head = fetch_page(session, symbol, 0, 1, "desc")
    total = int(head.get("recordsFiltered") or 0)
    have = stored_count(conn, symbol)
    polite_sleep()

    if full or have == 0:
        mode, order, wanted = "full", "asc", total
    else:
        mode, order = "incremental", "desc"
        wanted = min(total, max(total - have, 0) + OVERLAP_ROWS)

    log.info("%s: %d rows at TGJU, %d stored -> %s (%d rows)", symbol, total, have, mode, wanted)

    saved = 0
    start = 0
    bad = 0
    while start < wanted:
        length = min(PAGE_SIZE, wanted - start)
        page = fetch_page(session, symbol, start, length, order)
        data = page.get("data") or []
        rows = []
        for raw in data:
            parsed = parse_row(raw)
            if parsed is None:
                bad += 1
            else:
                rows.append(parsed)
        saved += save_rows(conn, symbol, rows)
        log.info("%s: saved %d/%d", symbol, saved, wanted)
        if len(data) < length:
            break
        start += length
        polite_sleep()

    if bad:
        log.warning("%s: skipped %d unparsable rows", symbol, bad)
    write_log(conn, symbol, mode, saved, "ok", f"skipped={bad}")
    return saved


def check_quality(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        """SELECT symbol, COUNT(*) FROM prices
           WHERE low IS NOT NULL AND high IS NOT NULL
             AND (low > high OR close > high * 1.0001 OR close < low * 0.9999)
           GROUP BY symbol"""
    ).fetchall()
    for symbol, n in rows:
        log.warning("%s: %d rows where close is outside the low-high range", symbol, n)


def export_csv(conn: sqlite3.Connection, symbols: list[str], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = ["date", "date_jalali", "open", "low", "high", "close", "change", "change_pct"]
    for symbol in symbols:
        cur = conn.execute(
            f"SELECT {', '.join(cols)} FROM prices WHERE symbol = ? ORDER BY date", (symbol,)
        )
        path = out_dir / f"{symbol}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(cols)
            writer.writerows(cur)
        log.info("exported %s", path)


def sync(db: Path, ids: list[str] | None = None, *, full: bool = False, csv_dir: Path | None = None) -> int:
    """Update the given TGJU assets (registry ids; default all). Returns rows written.

    Raises Blocked on HTTP 403 and RuntimeError if some symbols failed; the others are still saved.
    """
    all_assets = select_assets("tgju", None)
    assets = select_assets("tgju", ids)
    symbols = [a.symbol for a in assets]
    conn = open_db(Path(db), all_assets)
    session = make_session()
    failed = []
    blocked = None
    total = 0

    for i, symbol in enumerate(symbols):
        try:
            total += sync_symbol(session, conn, symbol, full)
        except Blocked as exc:
            log.error(str(exc))
            write_log(conn, symbol, None, 0, "blocked", str(exc))
            failed.extend(symbols[i:])
            blocked = exc
            break
        except Exception as exc:
            log.error("%s: %s", symbol, exc)
            write_log(conn, symbol, None, 0, "error", str(exc))
            failed.append(symbol)
        if i < len(symbols) - 1:
            polite_sleep()

    check_quality(conn)
    if csv_dir:
        export_csv(conn, [s for s in symbols if s not in failed], csv_dir)
    conn.close()

    if blocked is not None:
        raise blocked
    if failed:
        raise RuntimeError(f"not updated: {', '.join(failed)}")
    return total


def main(argv: list[str] | None = None) -> int:
    by_slug = {a.symbol: a.id for a in select_assets("tgju", None)}
    parser = argparse.ArgumentParser(description="Save TGJU daily price history to SQLite.")
    parser.add_argument("--symbols", nargs="+", default=list(by_slug),
                        help="TGJU symbol slugs (default: every tgju asset in config/assets.yaml)")
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"),
                        help="SQLite file (default: data/tgju.db)")
    parser.add_argument("--full", action="store_true", help="re-download full history")
    parser.add_argument("--csv-dir", type=Path, help="also export one CSV per symbol here")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    unknown = [s for s in args.symbols if s not in by_slug]
    if unknown:
        parser.error(f"unknown symbols: {', '.join(unknown)}. Valid symbols: {', '.join(by_slug)}")

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        sync(args.db, [by_slug[s] for s in args.symbols], full=args.full, csv_dir=args.csv_dir)
    except Blocked:
        return 3
    except RuntimeError as exc:
        log.error(str(exc))
        return 1
    log.info("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
