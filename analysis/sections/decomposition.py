"""Return decomposition into global price, dollar and premium since given dates."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("decomposition")
def decomposition(ctx: Context, assets: dict) -> dict:
    """assets: {domestic series: {world: global series, since: [dates]}}."""
    usd = ctx.tg["price_dollar_rl"]
    return {k: [studies.decomposition(ctx.tg[k], ctx.tg[spec["world"]], usd, s) for s in spec["since"]]
            for k, spec in assets.items()}
