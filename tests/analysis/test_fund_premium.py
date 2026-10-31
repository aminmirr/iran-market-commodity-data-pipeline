"""Tests for the premium of an Iranian fund's price to its NAV (analysis.metals)."""
from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

from analysis import metals
from collectors.tsetmc import SCHEMA as TS_SCHEMA

INS = "12345678901234567"


def _db(tmp_path, price_dates, price_closes, nav_dates, nav_values):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript(TS_SCHEMA)
    conn.execute("INSERT INTO ts_instruments VALUES (?, ?, ?, ?, ?)",
                 (INS, "طلا", "صندوق طلای آزمایشی", "commodity_fund", "2026-01-01T00:00:00+00:00"))
    conn.executemany("INSERT INTO ts_prices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(INS, d, c, c, c, c, c, c, 1000, c * 1000, 10, "2026-01-01T00:00:00+00:00")
                      for d, c in zip(price_dates, price_closes)])
    conn.executemany("INSERT INTO ts_fund_nav VALUES (?,?,?,?,?,?)",
                     [(INS, d, "103000", v, v, "2026-01-01T00:00:00+00:00") for d, v in zip(nav_dates, nav_values)])
    conn.commit()
    return conn


def _dates(n, start="2026-01-03"):
    """n trading days: Saturday to Wednesday weeks, as the Iranian market trades."""
    days, d = [], pd.Timestamp(start)
    while len(days) < n:
        if d.weekday() not in (3, 4):  # Thursday, Friday closed
            days.append(d.date().isoformat())
        d += pd.Timedelta(days=1)
    return days


def test_premium_uses_price_and_nav_of_the_same_day(tmp_path):
    """Price and NAV exist for the same last day: the premium is that day's price over that day's NAV."""
    days = _dates(30)
    conn = _db(tmp_path, days, [1050.0] * 30, days, [1000.0] * 30)
    out = metals.premium_to_nav(conn, INS)
    assert out["premium_to_nav_pct"] == pytest.approx(5.0)
    assert out["nav_date"] == days[-1]
    assert out["price_date"] == days[-1]


def test_premium_is_none_when_price_and_nav_have_no_common_day(tmp_path):
    """NAV exists only on days where the fund has no price (a half-finished update on each side).
    The old code divided the newest price by the newest NAV anyway, mixing two days. Now the
    premium is None and both dates are still reported, instead of a number that mixes days."""
    days = _dates(30)
    other = _dates(30, start="2025-06-03")  # a different year: no date in common with `days`
    assert not set(days) & set(other)
    conn = _db(tmp_path, days, [1050.0] * 30, other, [1000.0] * 30)
    out = metals.premium_to_nav(conn, INS)
    assert out["premium_to_nav_pct"] is None
    assert out["premium_date"] is None
    assert out["price_date"] == days[-1]
    assert out["nav_date"] == other[-1]


def test_premium_uses_the_latest_common_day_not_the_latest_price(tmp_path):
    """Price has a newer day than NAV. The premium must come from the last day both have."""
    days = _dates(30)
    closes = [1000.0] * 29 + [1100.0]  # a 10% move on the newest day, which NAV does not have yet
    conn = _db(tmp_path, days, closes, days[:-1], [1000.0] * 29)
    out = metals.premium_to_nav(conn, INS)
    assert out["premium_to_nav_pct"] == pytest.approx(0.0)
    assert out["premium_date"] == days[-2]  # the last day both series have
    assert out["price_date"] == days[-1]    # the price series itself ends one day later
    assert out["nav_date"] == days[-2]


def test_premium_is_none_without_any_nav(tmp_path):
    days = _dates(30)
    conn = _db(tmp_path, days, [1050.0] * 30, [], [])
    out = metals.premium_to_nav(conn, INS)
    assert out["premium_to_nav_pct"] is None
    assert out["nav_date"] is None
