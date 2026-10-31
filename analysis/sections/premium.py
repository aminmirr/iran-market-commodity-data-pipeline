"""Domestic premium over global price x free-market dollar."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("domestic_premium")
def domestic_premium(ctx: Context, purity: dict) -> dict:
    """purity: {domestic series: [global series, fineness]}, e.g. geram18: [ons, 0.75]."""
    usd = ctx.tg["price_dollar_rl"]
    return {k: studies.premium_stats(studies.premium(ctx.tg[k], ctx.tg[world], usd, fineness))
            for k, (world, fineness) in purity.items()}
