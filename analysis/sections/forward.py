"""Historical forward returns on weekly closes, unconditional and after set-ups."""
from __future__ import annotations

from .. import studies
from ..data import OZ_GRAMS, align
from ..registry import Context, metric


@metric("forward_returns")
def forward_returns(ctx: Context, surge_weeks: int, surge_pct: float, high_weeks: int,
                    ons_below_high: list, silver_below_high: float) -> dict:
    """surge_*: 'rose more than surge_pct over surge_weeks'; *_below_high: drawdown from the high_weeks high."""
    weekly = {k: v.resample("W-FRI").last().dropna() for k, v in ctx.tg.items()}
    w_usd, w_ons, w_sil, w_g18 = weekly["price_dollar_rl"], weekly["ons"], weekly["silver"], weekly["geram18"]
    synthetic_silver_irr = (w_sil / OZ_GRAMS * align(w_usd, w_sil.index)).dropna()

    def surged(w):
        return w / w.shift(surge_weeks) - 1 > surge_pct

    def below_high(w):
        return w / w.rolling(high_weeks).max() - 1

    return {
        "usd_all": studies.forward_stats(w_usd),
        "usd_after_30pct_in_3m": studies.forward_stats(w_usd, surged(w_usd)),
        "geram18_all": studies.forward_stats(w_g18),
        "geram18_after_30pct_in_3m": studies.forward_stats(w_g18, surged(w_g18)),
        "silver_irr_synthetic_all": studies.forward_stats(synthetic_silver_irr),
        "ons_all": studies.forward_stats(w_ons),
        "ons_20_35pct_below_52w_high": studies.forward_stats(w_ons, below_high(w_ons).between(*ons_below_high)),
        "silver_all": studies.forward_stats(w_sil),
        "silver_45pct_below_52w_high": studies.forward_stats(w_sil, below_high(w_sil) < silver_below_high),
    }
