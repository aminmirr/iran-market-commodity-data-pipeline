"""Gold/silver ratio."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("gold_silver_ratio")
def gold_silver_ratio(ctx: Context) -> dict:
    return studies.gold_silver_ratio(ctx.tg["ons"], ctx.tg["silver"])
