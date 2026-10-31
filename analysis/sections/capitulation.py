"""Capitulation-like days of the ETFs and what followed."""
from __future__ import annotations

from .. import studies
from ..registry import Context, metric


@metric("capitulation")
def capitulation(ctx: Context, drops: dict) -> dict:
    """drops: {ETF: one-day drop that counts, e.g. -0.025}."""
    return {k: studies.capitulation_days(ctx.gl[k], drop=d) for k, d in drops.items()}
