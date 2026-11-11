#!/usr/bin/env python3
"""
Collect global intraday bars (15-minute and 1-hour) from Yahoo Finance into a SQLite
database, in a table of their own so the daily `global_prices` table is left alone.

Table `global_bars` is keyed by `(symbol, interval, ts)`, where `ts` is the bar start
time as UTC epoch seconds. Uses only the Python standard library.

This module holds the schema, the database opener, the fetch/build pair that turns one
Yahoo chart response into rows, and the writer that stores those rows: `sync_symbol` for
one symbol, `sync` for a list of symbols, and `main` as the command-line entry point.

Usage:
    .venv/bin/python -m collectors.global_intraday
    .venv/bin/python -m collectors.global_intraday --symbol 'GC=F' --interval 1h
    .venv/bin/python -m collectors.global_intraday --db data/tgju.db
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sqlite3
import sys
import time
import urllib.parse
from pathlib import Path

from collectors import global_, select_assets

log = logging.getLogger("global_intraday")

# interval name -> (Yahoo interval string, bar length in seconds)
INTERVALS = {"15m": ("15m", 900), "1h": ("1h", 3600)}

# How far back Yahoo serves each interval, in seconds. This is the documented maximum, not
# a window to request: the API answers HTTP 422 to a window that reaches the limit exactly,
# so `fetch_bars` pulls `period1` in by one bar length to stay strictly inside it.
MAX_LOOKBACK = {"15m": 60 * 86400, "1h": 730 * 86400}

# The window a frequent run asks for, in seconds: one day of 15m bars, two days of 1h bars.
# A run every 15 minutes only needs the bars that appeared since the previous run, and the
# full `MAX_LOOKBACK` window is ~13 MB of JSON per run for the nine registered symbols. The
# full window is kept for the catch-up run instead: see `sync_symbol`, which asks for the
# short window only when the newest stored bar is recent enough to be covered by it and the
# day's full pass has already run.
SHORT_LOOKBACK = {"15m": 86400, "1h": 2 * 86400}

SCHEMA = """
CREATE TABLE IF NOT EXISTS global_bars (
    symbol     TEXT NOT NULL,     -- Yahoo ticker, e.g. GC=F
    interval   TEXT NOT NULL,     -- 15m or 1h
    ts         INTEGER NOT NULL,  -- bar start time, UTC epoch seconds
    open       REAL,
    high       REAL,
    low        REAL,
    close      REAL,
    volume     INTEGER,
    fetched_at INTEGER NOT NULL,  -- fetch time, UTC epoch seconds
    PRIMARY KEY (symbol, interval, ts)
);

-- One row per symbol and interval: the UTC day of the last full-window fetch. The full
-- pass is capped at once per UTC day from this table rather than from the newest bar's
-- date, because a market that produces no bars (weekend, holiday, or the hour before the
-- first 1h bar closes) never advances the newest bar's day.
CREATE TABLE IF NOT EXISTS global_bars_full_pass (
    symbol      TEXT NOT NULL,
    interval    TEXT NOT NULL,
    utc_day     TEXT NOT NULL,   -- YYYY-MM-DD of the last full-window fetch
    fetched_at  INTEGER NOT NULL,
    PRIMARY KEY (symbol, interval)
);
"""


def open_db(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database at `path` with the intraday tables in place.

    The busy timeout is what lets this writer coexist with the readers that hold the same
    file open: the DAG writes every 15 minutes, and a lock held for a moment by another
    process must make this connection wait rather than fail with "database is locked".

    A connection is closed before the exception propagates if the schema cannot be
    created, so a failed open never leaves a lock on the file behind it.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        conn.executescript(SCHEMA)
    except BaseException:
        conn.close()  # never leak a connection whose schema is not in place
        raise
    return conn


# ------------------------------------------------------------------------- Yahoo

def fetch_bars(symbol: str, interval: str, *, now: int | None = None,
               lookback: int | None = None) -> dict:
    """Fetch one interval for one symbol and return the chart-API `result` element.

    `now` is UTC epoch seconds and defaults to the current time. `lookback` is how many
    seconds back to request and defaults to the full window: `MAX_LOOKBACK[interval]` less
    one bar length, because a window that reaches `MAX_LOOKBACK` exactly is rejected with
    HTTP 422 and the margin is what makes the call succeed. A caller that passes a shorter
    `lookback` (a frequent run that only needs the new bars) gets exactly that width, still
    clamped to the same limit so no window can ever reach it.
    """
    now = int(time.time()) if now is None else int(now)
    bar_seconds = INTERVALS[interval][1]
    widest = MAX_LOOKBACK[interval] - bar_seconds  # strictly inside Yahoo's limit
    width = widest if lookback is None else min(int(lookback), widest)
    p1 = now - width
    url = global_.YAHOO_URL.format(symbol=urllib.parse.quote(symbol), p1=p1, p2=now)
    # YAHOO_URL is the daily URL; the intraday interval is the only part that differs.
    url = url.replace("interval=1d", f"interval={INTERVALS[interval][0]}")
    body = json.loads(global_.http_get(url))
    result = (body.get("chart") or {}).get("result")
    if not result:
        raise RuntimeError(f"no data: {(body.get('chart') or {}).get('error')}")
    return result[0]


def build_bars(res: dict, symbol: str, interval: str, *, now: int | None = None) -> list[tuple]:
    """Turn one chart-API result element into `global_bars` rows.

    Each row is the 9-tuple `(symbol, interval, ts, open, high, low, close, volume,
    fetched_at)` with `fetched_at` left as `None` for the caller to fill. A bar is
    included only once its close time has passed (`ts + bar_seconds <= now`), so a bar
    that is still forming is never stored. Bars with a null close are skipped, and so is
    a bar whose price arrays do not reach its position. A missing `volume` array leaves
    `volume` as `None` rather than dropping the bar; a null `res` yields no rows.
    """
    if not isinstance(res, dict):
        return []  # the API can answer {"result": [null]}; that is no bars, not an error
    now = int(time.time()) if now is None else int(now)
    bar_seconds = INTERVALS[interval][1]
    ts_list = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    # A wholly missing or null `volume` array means unknown volume for every bar, the way
    # `adjclose` is handled in the daily collector. It is not a reason to drop the bars.
    volume = quote.get("volume") or [None] * len(ts_list)

    rows = []
    for i, ts in enumerate(ts_list):
        # Yahoo does return price arrays shorter than `timestamp`; indexing by position
        # without this check raises IndexError and loses the whole symbol.
        if any(i >= len(quote.get(key) or [])
               for key in ("open", "high", "low", "close")):
            continue
        if i >= len(volume):
            continue  # a short volume array is a genuinely incomplete bar
        close = quote["close"][i]
        if close is None:
            continue
        if ts + bar_seconds > now:
            continue  # still forming
        rows.append((symbol, interval, ts, quote["open"][i], quote["high"][i],
                     quote["low"][i], close, volume[i], None))
    return rows


# ------------------------------------------------------------------------ store
def polite_sleep() -> None:
    """Pause between symbols, the same 1.5-3.0 s range the daily collector uses."""
    time.sleep(random.uniform(1.5, 3.0))


def registered_symbols() -> list[str]:
    """Every Yahoo ticker in the asset registry, in file order.

    Module-level and separate from `select_assets` so the tests can replace it: the
    tests use a made-up ticker and must not depend on the real registry.
    """
    return [a.symbol for a in select_assets("yahoo", None)]


def unknown_symbols(names: list[str] | None) -> list[str]:
    """The names in `names` that are not registered Yahoo tickers, in the order given.

    Matching is exact: `gc=f` is not `GC=F`, and a ticker the registry does not know
    would be stored under a symbol key nothing else reads.
    """
    if names is None:
        return []
    known = set(registered_symbols())
    return [name for name in names if name not in known]


def newest_bar_ts(conn: sqlite3.Connection, symbol: str, interval: str) -> int | None:
    """The start time of the newest stored bar for `symbol`/`interval`, or `None`.

    `None` means the table holds no bar for that pair, which is what `sync_symbol` reads as
    "this is the first run, ask for the full window".
    """
    row = conn.execute(
        "SELECT MAX(ts) FROM global_bars WHERE symbol = ? AND interval = ?",
        (symbol, interval)).fetchone()
    return None if row is None else row[0]


def utc_day(ts: int) -> str:
    """The UTC calendar day `ts` falls on, as `YYYY-MM-DD`.

    A string, because it is what the `global_bars_full_pass.utc_day` column stores and
    compares; `time.gmtime` keeps this to the standard library.
    """
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


def _needs_full_window(last: int | None, now_ts: int, short: int) -> bool:
    """True when a short window would miss bars: no rows yet, or a gap wider than `short`.

    These are the two reasons read off the bars themselves. The daily revision pass is a
    third reason, but it is decided from `global_bars_full_pass` by `_day_pass_due`, not
    from bar dates: a market that produces no bars never advances the newest bar's day.
    """
    if last is None:
        return True  # nothing stored for this symbol and interval yet
    return now_ts - last > short  # a gap wider than the short window: catch up


def _day_pass_due(stored_day: str | None, now_ts: int) -> bool:
    """True when no full-window pass has run yet on the UTC day `now_ts` falls on.

    This caps the full pass at once per UTC day per symbol and interval, which is what
    keeps correcting a bar Yahoo revised outside the short window without re-requesting
    the full 730-day window on every run of the day.
    """
    return stored_day != utc_day(now_ts)


def last_full_pass_day(conn: sqlite3.Connection, symbol: str, interval: str) -> str | None:
    """The UTC day of the last full-window fetch for `symbol`/`interval`, or `None`."""
    row = conn.execute(
        "SELECT utc_day FROM global_bars_full_pass WHERE symbol = ? AND interval = ?",
        (symbol, interval)).fetchone()
    return None if row is None else row[0]


def record_full_pass(conn: sqlite3.Connection, symbol: str, interval: str, now_ts: int) -> None:
    """Remember that a full-window fetch for `symbol`/`interval` ran on `now_ts`'s UTC day."""
    conn.execute(
        "INSERT OR REPLACE INTO global_bars_full_pass (symbol, interval, utc_day, fetched_at) "
        "VALUES (?, ?, ?, ?)", (symbol, interval, utc_day(now_ts), int(time.time())))


def sync_symbol(conn: sqlite3.Connection, symbol: str, *, now: int | None = None,
                intervals: list[str] | None = None) -> dict:
    """Fetch, build and store every requested interval for one symbol.

    Returns `{interval: rows written}`. `intervals` defaults to every key of `INTERVALS`
    (both), and is the hook `--interval` uses to narrow a run.

    The request window is the short one (`SHORT_LOOKBACK[interval]`) unless a full window
    is due: no stored rows yet, a newest bar older than the short window (a real gap), or
    no full pass recorded for today's UTC day. The last one is the daily revision pass that
    keeps correcting a bar Yahoo revised outside the short window; it is capped at once per
    UTC day per symbol and interval by `global_bars_full_pass`, so a market that produces no
    bars (weekend, holiday, or the hour before the first 1h bar closes) cannot make every
    run of the day request the full 730-day window. A run every 15 minutes only needs the
    new bars, and asking for the full window on every one of them is what makes a throttled
    run outlast its timeout.

    `fetched_at` is filled here, as the UTC epoch second of the fetch, because
    `build_bars` deliberately leaves it `None`. The write is `INSERT OR REPLACE` on the
    `(symbol, interval, ts)` primary key, so a re-run corrects a bar Yahoo revised and
    never duplicates a bar it already had.

    An exception for one interval is logged and does not stop the other interval; that
    interval's count is then `None`, which is what tells the caller it stored nothing.
    """
    wanted = list(INTERVALS) if intervals is None else list(intervals)
    now_ts = int(time.time()) if now is None else int(now)
    counts: dict[str, int | None] = {}
    for interval in wanted:
        try:
            short = SHORT_LOOKBACK[interval]
            last = newest_bar_ts(conn, symbol, interval)
            # Three reasons to ask for the full window: no rows yet, a gap wider than the
            # short window, or no full pass yet on today's UTC day (the daily revision pass,
            # capped at once a day by the `global_bars_full_pass` row below).
            full = (_needs_full_window(last, now_ts, short)
                    or _day_pass_due(last_full_pass_day(conn, symbol, interval), now_ts))
            lookback = None if full else short
            res = fetch_bars(symbol, interval, now=now, lookback=lookback)
            rows = build_bars(res, symbol, interval, now=now)
            fetched_at = int(time.time())
            # The column list is spelled out so the row order written is the one this
            # module builds, not whatever order the table happens to have.
            conn.executemany(
                "INSERT OR REPLACE INTO global_bars "
                "(symbol, interval, ts, open, high, low, close, volume, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [row[:-1] + (fetched_at,) for row in rows])
            if full:
                # Only a fetch that came back records the pass, so a failed full window is
                # retried on the next run instead of being counted as done for the day.
                record_full_pass(conn, symbol, interval, now_ts)
            conn.commit()
            counts[interval] = len(rows)
        except Exception as exc:  # one bad interval must not stop the other
            log.error("%s %s: %s", symbol, interval, exc)
            # A failed `executemany` leaves its transaction open on a shared connection;
            # rolling back keeps the connection usable for the next interval. Committed
            # intervals are untouched.
            conn.rollback()
            counts[interval] = None
    return counts


def sync(db: Path, symbols: list[str] | None = None, *, now: int | None = None,
         intervals: list[str] | None = None) -> dict:
    """Store both intervals for each symbol; returns `{symbol: {interval: rows}}`.

    `symbols` defaults to every registered Yahoo ticker. The connection is opened once
    and closed in a `finally`, so a symbol that raises cannot leak it. A symbol that
    raises is logged, recorded with every count `None`, and does not stop the others;
    `polite_sleep` runs between symbols, not after the last one.

    An empty symbol list returns `{}` before the database is opened: opening it would
    create an empty `data/tgju.db` for a run that has nothing to store.
    """
    names = registered_symbols() if symbols is None else list(symbols)
    wanted = list(INTERVALS) if intervals is None else list(intervals)
    out: dict[str, dict] = {}
    if not names:
        return out  # nothing to store: do not create a database for it
    conn = open_db(Path(db))
    try:
        for i, symbol in enumerate(names):
            try:
                out[symbol] = sync_symbol(conn, symbol, now=now, intervals=wanted)
            except Exception as exc:  # one bad symbol must not stop the others
                log.error("%s: %s", symbol, exc)
                out[symbol] = {interval: None for interval in wanted}
            if i < len(names) - 1:
                polite_sleep()
    finally:
        conn.close()
    return out


# ------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    """Command-line entry point; returns the process exit code.

    Exit 0 means every requested symbol and interval stored at least one row; 1 means
    some symbol or interval stored nothing (or the database could not be used at all).
    An unknown `--interval` or `--symbol` exits 2 before the database is opened: the
    interval would otherwise raise `KeyError` deep inside the run, and a mistyped ticker
    would store rows under a key nothing else reads.
    """
    parser = argparse.ArgumentParser(
        description="Store Yahoo intraday bars (15m and 1h) in SQLite.")
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"))
    parser.add_argument("--symbol", action="append", default=None,
                        help="Yahoo ticker to store; repeatable (default: every Yahoo asset)")
    parser.add_argument("--interval", action="append", default=None,
                        help="interval to store; repeatable (default: both)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")

    bad_intervals = [i for i in (args.interval or []) if i not in INTERVALS]
    if bad_intervals:
        print(f"unknown interval(s): {', '.join(bad_intervals)}. "
              f"Valid intervals: {', '.join(INTERVALS)}", file=sys.stderr)
        return 2
    unknown = unknown_symbols(args.symbol)
    if unknown:
        print(f"unknown Yahoo symbol(s): {', '.join(unknown)}. "
              f"Registered: {', '.join(registered_symbols()) or 'none'}", file=sys.stderr)
        return 2

    wanted = list(INTERVALS) if args.interval is None else list(args.interval)
    try:
        results = sync(args.db, args.symbol, intervals=args.interval)
    except Exception as exc:  # a database that cannot be opened is not a clean run
        log.error("%s", exc)
        return 1
    if not results:  # nothing stored is not a clean run
        log.error("no symbols to store")
        return 1

    failed = 0
    for symbol, counts in results.items():
        parts = []
        for interval in wanted:
            n = counts.get(interval)
            parts.append(f"{interval} failed" if n is None else f"{interval} {n} rows")
            if not n:
                failed += 1
        print(f"{symbol}: {', '.join(parts)}")
    stored = sum(n for counts in results.values() for n in counts.values() if n)
    print(f"total: {stored} rows stored in {args.db}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
