"""Tests for analysis.data.remove_spikes: isolated data errors are dropped, the newest bar never is."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from analysis import data


def _flat(n: int = 30, level: float = 100.0, start: str = "2026-01-01") -> pd.Series:
    return pd.Series(level, index=pd.date_range(start, periods=n, freq="D"))


def test_an_isolated_error_in_the_middle_is_dropped():
    """One bar printed as 8,000 between prices near 200,000 (a real TGJU glitch on silver_999)."""
    s = _flat(level=200_000.0)
    s.iloc[15] = 8_000.0
    out = data.remove_spikes(s)
    assert s.index[15] not in out.index
    assert len(out) == len(s) - 1


def test_the_newest_bar_is_never_dropped():
    """A genuine 30% move on the newest bar. There are no later bars to compare it with, so the
    centred median only sees the old level and would delete the bar. The report would then show
    yesterday's date and price as the latest, with no warning."""
    s = _flat()
    s.iloc[-1] = 130.0
    out = data.remove_spikes(s)
    assert out.index[-1] == s.index[-1]
    assert out.iloc[-1] == 130.0


def test_a_move_that_holds_is_not_a_spike():
    """Price steps up 30% and stays there: a real regime change, not a data error."""
    s = pd.Series([100.0] * 30 + [130.0] * 5, index=pd.date_range("2026-01-01", periods=35, freq="D"))
    out = data.remove_spikes(s)
    assert len(out) == len(s)


def test_the_newest_bar_is_kept_even_when_it_looks_like_an_error():
    """The newest bar is kept whatever its value. Deciding whether it is a data error is left to
    the next run, once later bars exist to compare it with."""
    s = _flat(level=200_000.0)
    s.iloc[-1] = 8_000.0
    out = data.remove_spikes(s)
    assert out.index[-1] == s.index[-1]


def test_an_error_one_bar_before_the_end_is_still_dropped():
    """Only the newest bar is protected; an isolated error just before it is still removed."""
    s = _flat(level=200_000.0)
    s.iloc[-2] = 8_000.0
    out = data.remove_spikes(s)
    assert s.index[-2] not in out.index
    assert out.index[-1] == s.index[-1]


def test_empty_and_short_series_are_returned_unchanged():
    assert data.remove_spikes(pd.Series(dtype=float)).empty
    s = pd.Series([1.0, 2.0], index=pd.date_range("2026-01-01", periods=2, freq="D"))
    assert len(data.remove_spikes(s)) == 2


@pytest.mark.parametrize("threshold", [0.25, 0.35])
def test_threshold_is_respected_in_the_middle(threshold):
    s = _flat()
    s.iloc[10] = 100.0 * (1 + threshold + 0.05)
    assert s.index[10] not in data.remove_spikes(s, threshold=threshold).index
