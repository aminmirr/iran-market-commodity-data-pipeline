"""Pipeline health checks: preflight, data freshness and database backups."""
from __future__ import annotations

import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from common.assets import Asset

LAG_LIMIT_DAYS = {"tgju": 3, "tsetmc": 4, "yahoo": 4, "cot": 10}

# source -> (table, key column, date column)
_LAST_DATE_SQL = {
    "tgju": ("prices", "symbol", "date"),
    "yahoo": ("global_prices", "symbol", "date"),
    "tsetmc": ("ts_prices", "ins_code", "date"),
    "cot": ("cot", "market", "report_date"),
}

_FRIDAY, _TUESDAY = 4, 1


def disk_free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1024**3


def preflight(db: Path, min_free_gb: float = 2.0) -> None:
    db = Path(db)
    free = disk_free_gb(db.parent if db.parent.exists() else Path("."))
    if free < min_free_gb:
        raise RuntimeError(f"free disk space {free:.2f} GB is below the required {min_free_gb:.2f} GB")
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"{db} is not a usable database: {exc}") from exc
    if not result or result[0] != "ok":
        raise RuntimeError(f"{db} failed quick_check: {result[0] if result else 'no result'}")


def expected_last_day(source: str, today: date) -> date:
    if source == "cot":
        friday = today - timedelta(days=(today.weekday() - _FRIDAY) % 7)
        return friday - timedelta(days=(friday.weekday() - _TUESDAY) % 7)
    if source == "yahoo":
        day = today - timedelta(days=1)
        is_open = lambda d: d.weekday() <= 4  # Monday-Friday
    elif source == "tsetmc":
        day = today
        is_open = lambda d: d.weekday() != 3 and d.weekday() != 4  # Saturday-Wednesday
    elif source == "tgju":
        day = today
        is_open = lambda d: d.weekday() != _FRIDAY
    else:
        raise ValueError(f"unknown source '{source}'")
    while not is_open(day):
        day -= timedelta(days=1)
    return day


def _last_date(conn: sqlite3.Connection, asset: Asset) -> str | None:
    table, key_col, date_col = _LAST_DATE_SQL[asset.source]
    if asset.source == "tsetmc":
        key = asset.ins_code
    elif asset.source == "cot":
        key = asset.id[len("cot_"):] if asset.id.startswith("cot_") else asset.id
    else:
        key = asset.symbol
    row = conn.execute(f"SELECT MAX({date_col}) FROM {table} WHERE {key_col} = ?", (key,)).fetchone()
    return row[0] if row else None


def freshness(conn: sqlite3.Connection, assets: dict[str, Asset], today: date) -> list[dict]:
    rows = []
    for asset in assets.values():
        if asset.source == "manual":
            continue
        expected = expected_last_day(asset.source, today)
        last = _last_date(conn, asset)
        if last is None:
            lag, ok = None, False
        else:
            lag = (expected - date.fromisoformat(last[:10])).days
            ok = lag <= LAG_LIMIT_DAYS[asset.source]
        rows.append({
            "asset_id": asset.id,
            "source": asset.source,
            "last_date": last,
            "expected": expected.isoformat(),
            "lag_days": lag,
            "ok": ok,
        })
    return rows


def record_freshness(conn: sqlite3.Connection, rows: list[dict], run_at: str) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS pipeline_freshness ("
        "run_at TEXT, asset_id TEXT, source TEXT, last_date TEXT, expected TEXT, lag_days INTEGER, ok INTEGER)"
    )
    conn.executemany(
        "INSERT INTO pipeline_freshness VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(run_at, r["asset_id"], r["source"], r["last_date"], r["expected"], r["lag_days"], int(r["ok"]))
         for r in rows],
    )
    conn.commit()


def backup(dbs: list[Path], dest: Path, today: date, keep: int = 7) -> list[Path]:
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    written = []
    for db in dbs:
        db = Path(db)
        if not db.exists():
            continue
        target = dest / f"{db.stem}_{today:%Y%m%d}.db"
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        written.append(target)
        old = sorted(dest.glob(f"{db.stem}_????????.db"))
        for p in old[:-keep] if keep > 0 else old:
            p.unlink()
    return written
