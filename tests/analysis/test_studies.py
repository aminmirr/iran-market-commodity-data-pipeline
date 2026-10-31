"""Tests for analysis.studies.weekly_correlations: the weekly anchor must match the Iranian week."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from analysis import studies

SATURDAY = date(2026, 1, 3)


def _iranian_days(n_weeks: int) -> list[date]:
    """Trading days of `n_weeks` Iranian weeks (Saturday to Wednesday), starting on a Saturday."""
    assert SATURDAY.weekday() == 5
    out = []
    for k in range(n_weeks):
        out += [SATURDAY + timedelta(days=7 * k + i) for i in range(4)]
    return out


def _global_days(n_weeks: int) -> list[date]:
    """Trading days of `n_weeks` global weeks (Monday to Friday), aligned to the same calendar weeks."""
    monday = SATURDAY + timedelta(days=2)
    out = []
    for k in range(n_weeks):
        out += [monday + timedelta(days=7 * k + i) for i in range(5)]
    return out


def test_weekly_correlation_compares_the_same_week_on_both_legs():
    """Gold moves once per Iranian week, on Monday, by `m`. The ounce moves once per global week,
    on the same Monday, by the same `m`. The two series are identical in weekly terms, so the
    correlation must be 1.0.

    A Sunday-anchored week ends the Iranian leg on Sunday, before Monday's move, so that leg
    measures a different week than the global leg and the correlation collapses.
    """
    n = 80
    moves = np.random.default_rng(11).normal(0, 1, n)
    mondays = [SATURDAY + timedelta(days=7 * k + 2) for k in range(n)]

    dom = pd.Series(100.0, index=pd.to_datetime(_iranian_days(n)))
    for k, m in enumerate(moves):
        week_days = [d for d in _iranian_days(n) if d >= mondays[k]]
        for d in week_days[:3]:  # Monday, Tuesday, Wednesday of week k
            dom.loc[pd.Timestamp(d)] = 100.0 + m

    glb = pd.Series([100.0 + m for m in moves], index=pd.to_datetime(mondays))
    usd = pd.Series(100.0, index=dom.index)

    out = studies.weekly_correlations(dom, glb, usd)
    assert out["with_global"] > 0.99


def test_weekly_buckets_hold_a_whole_iranian_week():
    """Each weekly bucket must hold the four trading days of one Iranian week (Sat-Wed)."""
    n = 12
    dom = pd.Series(100.0, index=pd.to_datetime(_iranian_days(n)))
    glb = pd.Series(100.0, index=pd.to_datetime(_global_days(n)))
    usd = pd.Series(100.0, index=dom.index)

    frame = pd.DataFrame({"dom": np.log(dom), "oz": np.log(studies.align(glb, dom.index)),
                          "usd": np.log(studies.align(usd, dom.index))}).dropna()
    counts = frame.resample("W-WED").count()["dom"]
    # The first bucket starts mid-week (the calendar begins on a Saturday, the W-WED label on a
    # Wednesday), so it is partial; every full week after it holds all four trading days.
    assert (counts.iloc[1:] == 4).all()
