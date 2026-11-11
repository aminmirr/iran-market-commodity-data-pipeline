#!/usr/bin/env python3
"""Compare the Yahoo bars stored in `global_prices` with the live Yahoo chart API.

For every registered Yahoo symbol it fetches the full history once, dates each bar
in the exchange's own timezone, and sorts the stored rows into three buckets:

    match    the date exists in the API and the stored close equals the API close
    wrong    every other stored row: a close that does not match, a date the API
             does not have at all (the symptom of the old gmtoffset bug), or a row
             dated today in the exchange's clock, which the rule forbids storing
    missing  a date the API has and the database does not, excluding the bar
             dated "today" in the exchange's clock (the collector deliberately
             never stores that unfinished bar)

Report mode (the default) opens the database read-only and never writes to it.
Exit code 0 means every symbol has zero `wrong` and zero `missing`; 1 otherwise.

Repair mode rebuilds each symbol's rows from a fresh full-history fetch:

    --dry-run  print, per symbol, how many rows `--fix` would write; writes nothing,
               and exits 1 for a symbol `--fix` would refuse
    --fix      back up the database, then rebuild every symbol, one transaction
               per symbol; refuses a symbol whose fresh fetch is below 90% of the
               rows stored for it, before anything is written

`--fix` with `--dry-run` exits 2. Neither flag is safe during the 21:00
Asia/Tehran `market_collect` window, when the scheduled collector writes to the
same database.

Usage:
    .venv/bin/python scripts/verify_global_dates.py
    .venv/bin/python scripts/verify_global_dates.py --symbol 'HG=F'
    .venv/bin/python scripts/verify_global_dates.py --db data/tgju.db
    .venv/bin/python scripts/verify_global_dates.py --dry-run
    .venv/bin/python scripts/verify_global_dates.py --fix
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    # running this file directly puts scripts/ on sys.path, not the repo root
    sys.path.insert(0, str(ROOT))

from collectors import global_, select_assets  # noqa: E402

log = logging.getLogger("verify_global_dates")

FULL_HISTORY_START = 946684800  # 2000-01-01, the collector's own full-history start
CLOSE_TOLERANCE = 1e-6          # a stored close must match the API to this precision
MIN_KEEP_RATIO = 0.90           # a rebuild must keep at least this share of the stored rows
BACKUP_STAMP = "%Y%m%d-%H%M%S"  # backup suffix, UTC
COLLECT_WINDOW_HOUR = 21        # the market_collect DAG runs at 21:00 Asia/Tehran


def registered_symbols() -> list[str]:
    """Every Yahoo ticker in the asset registry, in file order.

    Module-level and separate from `select_assets` so the tests can replace it: the
    tests use a made-up ticker `X` and must not depend on the real registry.
    """
    return [a.symbol for a in select_assets("yahoo", None)]


def unknown_symbols(names: list[str] | None) -> list[str]:
    """The names in `names` that are not registered Yahoo tickers, in the order given.

    Matching is exact: `gc=f` is not `GC=F`, and a ticker the registry does not know
    would find no stored rows, so the 90% guard would pass trivially and a repair would
    write a full history under a bogus symbol key while the real rows stayed broken.
    """
    if names is None:
        return []
    known = set(registered_symbols())
    return [name for name in names if name not in known]


def _in_collect_window(now: datetime | None = None) -> bool:
    """True during the 21:00-22:00 Asia/Tehran `market_collect` window.

    The zone is built here rather than at import time, so this module still imports on
    a host without timezone data; a host that cannot resolve Asia/Tehran cannot be in
    the window, so it returns False instead of raising.
    """
    try:
        tehran = ZoneInfo("Asia/Tehran")
    except (ZoneInfoNotFoundError, OSError):  # no tzdata: the window cannot be evaluated
        log.warning("Asia/Tehran is unavailable on this host: the collect window cannot be checked")
        return False
    return (now or datetime.now(timezone.utc)).astimezone(tehran).hour == COLLECT_WINDOW_HOUR


def fetch_history(symbol: str) -> dict:
    """One chart-API `result` element holding the full daily history of `symbol`.

    The request goes through `global_.http_get`, which already sends
    `global_.HEADERS`; the URL comes from `global_.YAHOO_URL`.
    """
    url = global_.YAHOO_URL.format(symbol=urllib.parse.quote(symbol),
                                   p1=FULL_HISTORY_START, p2=int(time.time()))
    body = json.loads(global_.http_get(url))
    result = (body.get("chart") or {}).get("result")
    if not result:
        raise RuntimeError(f"{symbol}: no data: {(body.get('chart') or {}).get('error')}")
    return result[0]


def expected_rows(res: dict, symbol: str, exchange_today: str) -> dict[str, float]:
    """`{iso_date: close}` for every bar with a non-null close, today's bar included.

    `symbol` and `exchange_today` are part of the interface for symmetry with
    `classify` and for callers that log per symbol; the bar dated today is kept
    here on purpose, and `classify` is what excludes it from `missing`.
    """
    ts = res.get("timestamp") or []
    closes = (res["indicators"]["quote"][0].get("close") or [])
    tz = global_.exchange_tz(res.get("meta") or {})
    out: dict[str, float] = {}
    for i, t in enumerate(ts):
        close = closes[i] if i < len(closes) else None
        if close is None:
            continue
        out[global_.bar_date(t, tz)] = close
    return out


def classify(db_rows: dict[str, float], expected: dict[str, float],
             exchange_today: str) -> dict[str, list[str]]:
    """Sort stored rows into `match`, `wrong` and `missing`, each a sorted date list.

    A stored row dated `exchange_today` is always `wrong`, whatever its close: the
    collector's rule forbids that row, and `--fix` deletes it. Reporting it as a
    match would call a run clean that a repair would change.
    """
    match: list[str] = []
    wrong: list[str] = []
    for day, close in db_rows.items():
        want = expected.get(day)
        if day == exchange_today:
            wrong.append(day)
        elif want is not None and close is not None and abs(close - want) < CLOSE_TOLERANCE:
            match.append(day)
        else:
            wrong.append(day)
    missing = [day for day in expected if day not in db_rows and day != exchange_today]
    return {"match": sorted(match), "wrong": sorted(wrong), "missing": sorted(missing)}


def _open_readonly(db: Path) -> sqlite3.Connection:
    """Open `db` through a `file:...?mode=ro` URI so nothing can be written to it."""
    uri = "file:" + urllib.parse.quote(str(Path(db).resolve())) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA busy_timeout = 30000")  # a concurrent collector may hold the writer slot
    return conn


def report(db: Path, symbols: list[str] | None, *, now: datetime | None = None) -> list[dict]:
    """One `{symbol, match, wrong, missing, detail}` dict per symbol, read-only."""
    names = symbols if symbols is not None else registered_symbols()
    conn = _open_readonly(db)
    try:
        results = []
        for symbol in names:
            res = fetch_history(symbol)
            tz = global_.exchange_tz(res.get("meta") or {})
            exchange_today = (now or datetime.now(timezone.utc)).astimezone(tz).date().isoformat()
            expected = expected_rows(res, symbol, exchange_today)
            db_rows = dict(conn.execute(
                "SELECT date, close FROM global_prices WHERE symbol = ?", (symbol,)).fetchall())
            detail = classify(db_rows, expected, exchange_today)
            results.append({"symbol": symbol, "match": len(detail["match"]),
                            "wrong": len(detail["wrong"]), "missing": len(detail["missing"]),
                            "detail": detail})
        return results
    finally:
        conn.close()


def print_table(results: list[dict]) -> None:
    width = max([len(r["symbol"]) for r in results] + [len("symbol")])
    print(f"{'symbol':<{width}}  {'match':>6}  {'wrong':>6}  {'missing':>7}")
    for r in results:
        print(f"{r['symbol']:<{width}}  {r['match']:>6}  {r['wrong']:>6}  {r['missing']:>7}")
    print(f"{'total':<{width}}  {sum(r['match'] for r in results):>6}  "
          f"{sum(r['wrong'] for r in results):>6}  {sum(r['missing'] for r in results):>7}")


# ------------------------------------------------------------------------ repair

def backup(db: Path) -> list[Path]:
    """Write a consistent snapshot of `db` to `<name>.bak-YYYYMMDD-HHMMSS` and return it.

    The copy goes through SQLite's online backup API (`Connection.backup`) on an opened
    connection, not through a filesystem copy. A raw copy of a live database can catch
    it mid-write, and copying `db`, `-wal` and `-shm` one after another can leave the
    three mutually inconsistent if a writer or a checkpoint lands between them. The
    backup API reads through SQLite, so the result is one complete, self-contained
    database file with no sidecars of its own: it opens and holds the same rows even
    while the collector is writing to the original.

    The source is opened read-only, so the original is never modified. Raises if the
    snapshot cannot be written; a failed attempt leaves no half-written file behind.
    """
    db = Path(db)
    if not db.exists():
        raise FileNotFoundError(f"cannot back up {db}: it does not exist")
    stamp = datetime.now(timezone.utc).strftime(BACKUP_STAMP)
    target = db.with_name(f"{db.name}.bak-{stamp}")
    source = _open_readonly(db)
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)  # one consistent snapshot, taken under SQLite's own lock
        finally:
            dest.close()
    except BaseException:
        source.close()
        target.unlink(missing_ok=True)  # never leave a truncated backup that looks usable
        raise
    source.close()
    return [target]


def rebuild(conn: sqlite3.Connection, symbol: str, res: dict, exchange_today: str) -> int:
    """Replace every stored row of `symbol` with the rows built from `res`.

    The rows come from `global_.build_rows`, which already drops today's unfinished
    bar and bars without a close; `fetched_at` is filled here. A fresh fetch that
    keeps less than `MIN_KEEP_RATIO` of the rows currently stored for the symbol
    raises `RuntimeError` *before* anything is written, so a truncated or partial
    API answer can never shrink the table. The `DELETE` and the `INSERT` then run in
    one explicit transaction, opened here rather than inherited from the caller's
    connection: either the symbol is fully rebuilt or it is left exactly as it was.
    """
    rows, _skipped_incomplete, _skipped_null = global_.build_rows(res, symbol, exchange_today)
    stored = conn.execute("SELECT COUNT(*) FROM global_prices WHERE symbol = ?",
                          (symbol,)).fetchone()[0]
    if len(rows) < MIN_KEEP_RATIO * stored:
        raise RuntimeError(f"{symbol}: fresh fetch has {len(rows)} rows, below "
                           f"{MIN_KEEP_RATIO:.0%} of the {stored} stored rows; nothing written")
    fetched = global_.now_iso()
    rows = [row[:-1] + (fetched,) for row in rows]
    # BEGIN explicitly instead of relying on `with conn:`. This function takes any
    # sqlite3.Connection, and on an `isolation_level=None` connection `with conn:` opens
    # no transaction at all: the DELETE would autocommit and a failing INSERT would leave
    # the symbol empty. The 90% guard above has already run, before any write.
    if conn.in_transaction:  # never join a caller's transaction: its commit is not ours
        raise RuntimeError(f"{symbol}: the connection already has an open transaction")
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM global_prices WHERE symbol = ?", (symbol,))
        conn.executemany("INSERT INTO global_prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    except BaseException:
        conn.rollback()  # the symbol keeps exactly the rows it had
        raise
    conn.commit()
    return len(rows)


def _open_for_write(db: Path) -> sqlite3.Connection:
    """Open `db` read-write for a repair, waiting for a concurrent collector's writer slot."""
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _exchange_today(res: dict, now: datetime | None = None) -> str:
    """The ISO date of "today" on the exchange's own clock, from the chart meta block."""
    tz = global_.exchange_tz(res.get("meta") or {})
    return (now or datetime.now(timezone.utc)).astimezone(tz).date().isoformat()


def repair(db: Path, symbols: list[str] | None, *, fix: bool, now: datetime | None = None) -> int:
    """Dry-run or apply the rebuild of every symbol; returns the process exit code.

    `fix=False` is the dry run: it fetches and builds the same rows `--fix` would
    write, reports the count per symbol, and writes nothing at all. `fix=True`
    backs the database up first and then rebuilds each symbol in turn, and refuses
    outright during the 21:00 Asia/Tehran `market_collect` window. A symbol that
    fails (short fetch, network error) is logged and the run continues, but the
    exit code becomes 1 so a partial repair never looks clean.
    """
    unknown = unknown_symbols(symbols)
    if unknown:
        print(f"unknown Yahoo symbol(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    names = symbols if symbols is not None else registered_symbols()
    if not names:
        log.error("no symbols to check")
        return 1
    if not Path(db).exists():
        log.error("%s does not exist", db)
        return 1
    if fix and _in_collect_window(now):
        log.error("refusing to repair: it is the %02d:00 Asia/Tehran market_collect window and "
                  "the scheduled collector may be writing to %s", COLLECT_WINDOW_HOUR, db)
        return 1
    if fix:
        try:
            written = backup(db)
        except Exception as exc:  # no backup means no repair: the run must stop here.
            # Broad on purpose: a missing file is OSError, a locked or full database is
            # sqlite3.Error, and every one of them means the same thing here.
            log.error("backup of %s failed, refusing to repair: %s", db, exc)
            return 1
        for path in written:
            print(f"backup: {path}")

    try:
        conn = _open_for_write(db) if fix else _open_readonly(db)
    except sqlite3.Error as exc:  # a locked or unreadable database is not a clean run
        log.error("cannot open %s: %s", db, exc)
        return 1
    failed = 0
    try:
        for symbol in names:
            try:
                res = fetch_history(symbol)
                exchange_today = _exchange_today(res, now)
                if fix:
                    count = rebuild(conn, symbol, res, exchange_today)
                    log.info("%s: %d rows written", symbol, count)
                else:
                    rows, _incomplete, _nulls = global_.build_rows(res, symbol, exchange_today)
                    count = len(rows)
                    stored = conn.execute("SELECT COUNT(*) FROM global_prices WHERE symbol = ?",
                                          (symbol,)).fetchone()[0]
                    if count < MIN_KEEP_RATIO * stored:
                        print(f"{symbol}: would write {count} rows "
                              f"(below {MIN_KEEP_RATIO:.0%} of the {stored} stored; --fix would refuse)")
                        # --fix would refuse this symbol, so the dry run must not exit 0
                        # for it: the exit code has to predict the real outcome.
                        failed += 1
                    else:
                        print(f"{symbol}: would write {count} rows")
            except Exception as exc:  # one bad symbol must not stop the others
                log.error("%s: %s", symbol, exc)
                failed += 1
    finally:
        conn.close()
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare stored Yahoo bars with the live API; --fix rebuilds them.")
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"))
    parser.add_argument("--symbol", action="append", default=None,
                        help="Yahoo ticker to check; repeatable (default: every Yahoo asset)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the rows --fix would write, and write nothing")
    parser.add_argument("--fix", action="store_true",
                        help="back the database up, then rebuild every symbol from the API")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")
    if args.fix and args.dry_run:
        parser.error("--fix and --dry-run are mutually exclusive")  # argparse exits 2

    # Validate --symbol before any work, in both modes. A mistyped or differently-cased
    # ticker would otherwise find no stored rows, pass the 90% guard trivially, and let
    # --fix write a full history under a bogus symbol key while the real one stays broken.
    unknown = unknown_symbols(args.symbol)
    if unknown:
        print(f"unknown Yahoo symbol(s): {', '.join(unknown)}. "
              f"Registered: {', '.join(registered_symbols()) or 'none'}", file=sys.stderr)
        return 2

    if args.fix or args.dry_run:
        return repair(args.db, args.symbol, fix=args.fix)

    try:
        results = report(args.db, args.symbol)
    except Exception as exc:  # a failed fetch must not look like a clean report
        log.error("%s", exc)
        return 1
    if not results:  # nothing checked is not a clean report
        log.error("no symbols to check")
        return 1
    print_table(results)
    return 0 if all(r["wrong"] == 0 and r["missing"] == 0 for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
