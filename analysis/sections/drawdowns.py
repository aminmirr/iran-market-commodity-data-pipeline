"""Drawdown episodes deeper than a threshold, in IRR terms."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("drawdowns_over_15pct")
def drawdowns_over_15pct(ctx: Context, symbols: list, depth: float) -> dict:
    return {s: studies.drawdown_episodes(ctx.tg[s], depth) for s in symbols}
