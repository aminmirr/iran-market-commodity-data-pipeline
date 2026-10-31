"""Volume indicators of the gold and silver ETFs."""
from __future__ import annotations

from .. import indicators
from ..registry import Context, metric


@metric("volume")
def volume(ctx: Context, symbols: list) -> dict:
    return {k: indicators.volume_snapshot(ctx.gl[k]) for k in symbols}
