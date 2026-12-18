"""Load the collectors' SQLite tables into a DuckDB warehouse (schema `raw`) for dbt.

The collectors write to SQLite because it is a single file, safe for one writer and needs no
server. Analytical SQL (window functions over 200k+ rows, many joins) is faster in DuckDB, so
this step copies the raw tables across as-is; all cleaning happens later in dbt.

Each run is a full refresh of `raw`, inside one transaction, so dbt never sees a half-loaded
schema. The asset registry (config/assets.yaml) is loaded too, as `raw.assets`, so dbt and the
collectors share one list of assets.

Usage:
    python -m pipeline.load_warehouse [--sqlite data/tgju.db] [--duckdb data/warehouse.duckdb]
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import duckdb
import pandas as pd

from common.assets import load_assets

RAW_TABLES = (
    "symbols", "prices",                      # TGJU
    "global_symbols", "global_prices", "cot",  # Yahoo, CFTC
    "ts_instruments", "ts_prices", "ts_adjust", "ts_client_type", "ts_fund_nav",  # TSETMC
)


def assets_frame() -> pd.DataFrame:
    rows = [{
        "asset_id": a.id,
        "name_fa": a.name_fa,
        "source": a.source,
        "source_key": a.ins_code if a.source == "tsetmc" else a.symbol,
        "unit": a.unit,
        "asset_group": a.groups[0] if a.groups else None,
    } for a in load_assets().values()]
    return pd.DataFrame(rows)


def load(sqlite_path: Path, duckdb_path: Path) -> dict[str, int]:
    src = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    present = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = [t for t in RAW_TABLES if t not in present]
    if missing:
        raise RuntimeError(f"{sqlite_path} has no table(s): {', '.join(missing)}")

    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    dst = duckdb.connect(str(duckdb_path))
    counts: dict[str, int] = {}
    try:
        dst.execute("BEGIN")
        dst.execute("CREATE SCHEMA IF NOT EXISTS raw")
        frames = {t: pd.read_sql(f"SELECT * FROM {t}", src) for t in RAW_TABLES}
        frames["assets"] = assets_frame()
        for name, df in frames.items():
            dst.register("_frame", df)
            dst.execute(f"CREATE OR REPLACE TABLE raw.{name} AS SELECT * FROM _frame")
            dst.unregister("_frame")
            counts[name] = len(df)
        dst.execute("COMMIT")
    except Exception:
        dst.execute("ROLLBACK")
        raise
    finally:
        dst.close()
        src.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Copy raw SQLite tables into the DuckDB warehouse.")
    p.add_argument("--sqlite", type=Path, default=Path("data/tgju.db"))
    p.add_argument("--duckdb", type=Path, default=Path("data/warehouse.duckdb"))
    args = p.parse_args(argv)
    counts = load(args.sqlite, args.duckdb)
    for name, n in counts.items():
        print(f"raw.{name:<16} {n:>9,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
