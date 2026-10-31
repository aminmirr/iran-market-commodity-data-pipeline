"""Dollar index, US 10y yield and their short-term correlation with gold."""
from __future__ import annotations

from ..registry import Context, metric


@metric("macro")
def macro(ctx: Context, lag_days: int, corr_days: int) -> dict:
    gl = ctx.gl
    dx, tnx, gld = gl["DX-Y.NYB"]["close"], gl["^TNX"]["close"], gl["GLD"]["close"]
    return {
        "dxy": float(dx.iloc[-1]), "dxy_1m_pct": float((dx.iloc[-1] / dx.iloc[-lag_days] - 1) * 100),
        "us10y_pct": float(tnx.iloc[-1]), "us10y_1m_bp": float((tnx.iloc[-1] - tnx.iloc[-lag_days]) * 100),
        "corr60d_gld_dxy": float(gld.pct_change().tail(corr_days).corr(
            dx.pct_change().reindex(gld.index).tail(corr_days))),
        "corr60d_gld_us10y_change": float(gld.pct_change().tail(corr_days).corr(
            tnx.diff().reindex(gld.index).tail(corr_days))),
    }
