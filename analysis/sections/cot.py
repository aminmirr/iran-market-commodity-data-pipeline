"""CFTC managed-money positioning against the weekly ETF close."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("cot")
def cot(ctx: Context, markets: dict) -> dict:
    """markets: {COT market: ETF symbol used as the price series}."""
    return {k: studies.cot_positioning(ctx.ct[k], ctx.gl[etf]["close"].resample("W-TUE").last())
            for k, etf in markets.items()}
