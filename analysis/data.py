"""Load price, volume and positioning data from the project SQLite database."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path("data/tgju.db")
OZ_GRAMS = 31.1035

# TGJU symbols used in the analysis, and their units as published
TGJU = {
    "ons": "USD/oz gold",
    "silver": "USD/oz silver",
    "price_dollar_rl": "IRR per USD (free market)",
    "crypto-tether-irr": "IRR per USDT",
    "geram18": "IRR per gram 18k gold",
    "silver_999": "IRR per gram 999 silver",
}


def connect(db: Path = DB_PATH) -> sqlite3.Connection:
    return sqlite3.connect(db)


def remove_spikes(x: pd.Series, window: int = 7, threshold: float = 0.25) -> pd.Series:
    """Drop isolated data errors: points more than `threshold` away from the centred rolling median.

    The newest point is never dropped. It has no later bars to be compared with, so the centred
    median around it only reflects the old level, and a genuine large move on the newest day would
    be deleted as an error. That would silently leave the report showing the previous day as the
    latest data. Whether the newest point is an error is left to the next run, once later bars
    exist to compare it with.
    """
    if len(x) == 0:
        return x
    med = x.rolling(window, center=True, min_periods=3).median()
    ok = (x / med - 1).abs() <= threshold
    ok.iloc[-1] = True  # the newest point is never dropped (see the docstring)
    ok |= med.isna()   # no median to compare with (fewer than `min_periods` bars): keep the point
    return x[ok]


def tgju_closes(conn: sqlite3.Connection, symbols=tuple(TGJU)) -> dict[str, pd.Series]:
    q = f"SELECT symbol, date, close FROM prices WHERE symbol IN ({','.join('?' * len(symbols))})"
    df = pd.read_sql(q, conn, params=list(symbols), parse_dates=["date"])
    out = {}
    for sym, g in df.groupby("symbol"):
        out[sym] = remove_spikes(g.set_index("date")["close"].sort_index().dropna())
    return out


def tgju_ohlc(conn: sqlite3.Connection, symbol: str) -> pd.DataFrame:
    """Daily OHLC for one TGJU symbol, without the bars whose close is an isolated data error."""
    df = pd.read_sql("SELECT date, open, high, low, close FROM prices WHERE symbol = ? ORDER BY date",
                     conn, params=[symbol], parse_dates=["date"]).set_index("date")
    keep = remove_spikes(df["close"].dropna()).index
    df = df.loc[keep]
    for col in ("open", "high", "low"):
        df[col] = df[col].fillna(df["close"])
    return df


def global_ohlcv(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    df = pd.read_sql("SELECT symbol, date, open, high, low, close, volume FROM global_prices",
                     conn, parse_dates=["date"])
    return {sym: g.set_index("date").sort_index().drop(columns="symbol") for sym, g in df.groupby("symbol")}


def cot(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    df = pd.read_sql("SELECT * FROM cot WHERE report_date <> ''", conn, parse_dates=["report_date"])
    return {m: g.set_index("report_date").sort_index() for m, g in df.groupby("market")}


def align(x: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    """Last known value of `x` on each date of `index` (forward fill across holidays)."""
    return x.reindex(index.union(x.index)).ffill().reindex(index)
