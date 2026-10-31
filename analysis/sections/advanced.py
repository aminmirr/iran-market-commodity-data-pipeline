"""Advanced indicator snapshots (Bollinger, ATR, ADX, Ichimoku, Fibonacci, ...)."""
from __future__ import annotations

from .. import advanced as indicators_advanced
from ..registry import Context, metric


@metric("advanced")
def advanced(ctx: Context, tgju: list, global_etfs: list) -> dict:
    out = {sym: indicators_advanced.snapshot(ctx.tg_ohlc(sym)) for sym in tgju}
    out.update({sym: indicators_advanced.snapshot(ctx.gl[sym]) for sym in global_etfs})
    return out
