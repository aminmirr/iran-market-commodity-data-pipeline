"""Iranian metal stocks and sector funds; omitted without base-metal data or TSETMC tables."""
from __future__ import annotations

from .. import metals
from ..registry import Context, metric
from .base_metals import base_ohlc


def has_tsetmc(ctx: Context) -> bool:
    return ctx.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ts_prices'").fetchone() is not None


@metric("iran_equities")
def iran_equities(ctx: Context) -> dict | None:
    base = base_ohlc(ctx)
    if base is None or not has_tsetmc(ctx):
        return None
    drivers = {"copper_lme": base["basemetal-london-copper"]["close"],
               "zinc_lme": base["basemetal-zinc"]["close"], "usd": ctx.tg["price_dollar_rl"]}
    return metals.iran_equities(ctx.conn, drivers, ctx.tg["price_dollar_rl"])
