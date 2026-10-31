"""Iranian commodity and silver funds; omitted without base-metal data or TSETMC tables."""
from __future__ import annotations

from .. import metals
from ..registry import Context, metric
from .base_metals import base_ohlc
from .iran_equities import has_tsetmc


@metric("iran_funds")
def iran_funds(ctx: Context) -> dict | None:
    if base_ohlc(ctx) is None or not has_tsetmc(ctx):
        return None
    return metals.iran_funds(ctx.conn, ctx.tg["geram18"], ctx.tg["silver_999"])
