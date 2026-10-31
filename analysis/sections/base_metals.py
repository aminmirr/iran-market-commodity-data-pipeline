"""Base metals (copper, zinc); omitted when any of their series is missing."""
from __future__ import annotations

from .. import metals
from ..registry import Context, metric


def base_ohlc(ctx: Context) -> dict | None:
    base = {sym: ctx.tg_ohlc(sym) for sym in metals.BASE_METALS}
    return base if all(len(v) for v in base.values()) else None


@metric("base_metals")
def base_metals(ctx: Context) -> dict | None:
    base = base_ohlc(ctx)
    if base is None:
        return None
    return metals.base_metals(base, ctx.gl, ctx.ct, ctx.tg["ons"])
