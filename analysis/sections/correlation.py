"""Weekly correlation of domestic prices with the global price and the dollar."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("weekly_correlation")
def weekly_correlation(ctx: Context, world: dict) -> dict:
    """world: {domestic series: global series}."""
    usd = ctx.tg["price_dollar_rl"]
    return {k: studies.weekly_correlations(ctx.tg[k], ctx.tg[w], usd) for k, w in world.items()}
