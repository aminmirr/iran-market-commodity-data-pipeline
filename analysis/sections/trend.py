"""Trend and momentum snapshot of every TGJU series."""
from __future__ import annotations

from .. import indicators
from ..registry import Context, metric


@metric("trend")
def trend(ctx: Context) -> dict:
    return {k: indicators.trend_snapshot(v) for k, v in ctx.tg.items()}
