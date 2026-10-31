"""Cross-asset and historical studies: domestic premium, gold/silver ratio, conditional forward returns,
drawdown episodes, capitulation days and CFTC positioning."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .data import OZ_GRAMS, align

HORIZONS_WEEKS = {"3m": 13, "6m": 26, "1y": 52}


def episodes(mask: pd.Series, gap_days: int) -> list[pd.Timestamp]:
    """First date of each run of True values, runs separated by more than `gap_days`."""
    out, last = [], None
    for d in mask[mask].index:
        if last is None or (d - last).days > gap_days:
            out.append(d)
        last = d
    return out


def forward_stats(weekly: pd.Series, mask: pd.Series | None = None) -> dict:
    """Distribution of forward returns from weekly closes, optionally only where `mask` is True."""
    res = {}
    for name, h in HORIZONS_WEEKS.items():
        f = weekly.shift(-h) / weekly - 1
        if mask is not None:
            f = f[mask.reindex(f.index, fill_value=False)]
        f = f.dropna()
        if f.empty:
            continue
        res[name] = {
            "weeks": int(len(f)),
            "episodes": len(episodes(f.notna(), h * 7)) if mask is not None else None,
            "up_pct": float((f > 0).mean() * 100),
            "median_pct": float(f.median() * 100),
            "p10_pct": float(f.quantile(0.1) * 100),
            "p90_pct": float(f.quantile(0.9) * 100),
            "worst_pct": float(f.min() * 100),
        }
    return res


def premium(domestic: pd.Series, oz_usd: pd.Series, usd_irr: pd.Series, purity: float) -> pd.Series:
    """Domestic price vs its intrinsic value (global price x free-market dollar), in percent."""
    idx = domestic.index
    implied = align(oz_usd, idx) / OZ_GRAMS * purity * align(usd_irr, idx)
    return ((domestic / implied - 1) * 100).dropna()


def premium_stats(p: pd.Series) -> dict:
    last_year = p[p.index >= p.index[-1] - pd.Timedelta(days=365)]
    return {
        "last_pct": float(p.iloc[-1]),
        "avg30_pct": float(p.tail(30).mean()),
        "median_1y_pct": float(last_year.median()),
        "p10_1y_pct": float(last_year.quantile(0.1)),
        "p90_1y_pct": float(last_year.quantile(0.9)),
        "median_all_pct": float(p.median()),
    }


def decomposition(domestic: pd.Series, oz_usd: pd.Series, usd_irr: pd.Series, since: str) -> dict:
    """Split the log return of a domestic price into global price, dollar and premium parts."""
    idx = domestic.index
    logs = pd.DataFrame({"dom": np.log(domestic), "oz": np.log(align(oz_usd, idx)),
                         "usd": np.log(align(usd_irr, idx))}).dropna()[since:]
    tot = (logs.iloc[-1] - logs.iloc[0]) * 100
    return {"since": since, "domestic_log_pct": float(tot.dom), "global_log_pct": float(tot.oz),
            "dollar_log_pct": float(tot.usd), "premium_log_pct": float(tot.dom - tot.oz - tot.usd)}


def weekly_correlations(domestic: pd.Series, oz_usd: pd.Series, usd_irr: pd.Series) -> dict:
    """Weekly returns of a domestic series against the global price and the dollar.

    The week is anchored on Wednesday (`W-WED`): the Iranian market trades Saturday to
    Wednesday, so that bucket holds one whole Iranian week. The default `W` anchor ends the
    week on Sunday, which cuts the Iranian week in two and compares it with a different
    global week.
    """
    idx = domestic.index
    w = pd.DataFrame({"dom": np.log(domestic), "oz": np.log(align(oz_usd, idx)),
                      "usd": np.log(align(usd_irr, idx))}).dropna().resample("W-WED").last().diff().dropna()
    return {"with_global": float(w.dom.corr(w.oz)), "with_dollar": float(w.dom.corr(w.usd)),
            "global_with_dollar": float(w.oz.corr(w.usd))}


def gold_silver_ratio(gold: pd.Series, silver: pd.Series) -> dict:
    df = pd.DataFrame({"g": gold, "s": silver}).dropna().resample("W-FRI").last().dropna()
    r = df.g / df.s
    now = r.iloc[-1]
    by_level = {}
    bins = pd.cut(r, [0, 50, 65, 75, 85, 1000])
    for name, h in HORIZONS_WEEKS.items():
        fg = df.g.shift(-h) / df.g - 1
        fs = df.s.shift(-h) / df.s - 1
        t = pd.DataFrame({"bin": bins, "fg": fg, "fs": fs}).dropna()
        by_level[name] = {
            str(b): {"weeks": int(len(g)), "gold_median_pct": float(g.fg.median() * 100),
                     "silver_median_pct": float(g.fs.median() * 100),
                     "silver_beats_gold_pct": float((g.fs > g.fg).mean() * 100)}
            for b, g in t.groupby("bin", observed=True)
        }
    jump = (r / r.shift(8) - 1 > 0.10) & r.between(70, 90)
    after_jump = {}
    for name, h in HORIZONS_WEEKS.items():
        fg = (df.g.shift(-h) / df.g - 1)[jump].dropna()
        fs = (df.s.shift(-h) / df.s - 1)[jump].dropna()
        both = pd.DataFrame({"fg": fg, "fs": fs}).dropna()
        after_jump[name] = {"weeks": int(len(both)),
                            "silver_beats_gold_pct": float((both.fs > both.fg).mean() * 100),
                            "gold_median_pct": float(both.fg.median() * 100),
                            "silver_median_pct": float(both.fs.median() * 100)}
    return {
        # weekly bars are labelled by the week's Friday; report the last real observation instead
        "now": float(now), "as_of": min(gold.index[-1], silver.index[-1]).date().isoformat(),
        "percentile_since_1982": float((r < now).mean() * 100),
        "median": float(r.median()), "p10": float(r.quantile(0.1)), "p90": float(r.quantile(0.9)),
        "change_8w_pct": float((now / r.iloc[-9] - 1) * 100),
        "min_52w": float(r.iloc[-52:].min()), "max_52w": float(r.iloc[-52:].max()),
        "forward_by_level": by_level,
        "rule_jump": "ratio up >10% in 8 weeks and between 70 and 90",
        "rule_jump_episodes": len(episodes(jump, 91)),
        "forward_after_jump": after_jump,
    }


def drawdown_episodes(x: pd.Series, depth: float = 0.15) -> list[dict]:
    """Falls deeper than `depth` from a running peak, with trough and recovery dates."""
    peak = x.cummax()
    dd = x / peak - 1
    out, current = [], None
    for d, v in x.items():
        if current is None and dd[d] < -depth:
            p = peak[d]
            current = {"peak_date": x[:d][x[:d] == p].index[-1], "peak": p, "trough_date": d, "trough_dd": dd[d]}
        if current is not None:
            if dd[d] < current["trough_dd"]:
                current["trough_date"], current["trough_dd"] = d, dd[d]
            if v >= current["peak"]:
                out.append({**current, "recovered": d})
                current = None
    if current is not None:
        out.append({**current, "recovered": None})
    return [{"peak_date": e["peak_date"].date().isoformat(), "trough_date": e["trough_date"].date().isoformat(),
             "depth_pct": float(e["trough_dd"] * 100),
             "recovered": e["recovered"].date().isoformat() if e["recovered"] is not None else None,
             "days_to_recover": int(((e["recovered"] or x.index[-1]) - e["peak_date"]).days)} for e in out]


def capitulation_days(df: pd.DataFrame, drop: float, vol_mult: float = 1.5, below_high: float = 0.15) -> dict:
    """Days with a sharp fall on heavy volume while well below the 52-week high, and what followed."""
    close, vol = df["close"], df["volume"].astype(float)
    avg50 = vol.rolling(50).mean().shift(1)
    dd = close / close.rolling(252).max() - 1
    mask = (close.pct_change() < drop) & (vol > vol_mult * avg50) & (dd < -below_high)
    rows = []
    for d in episodes(mask, 30):
        i = close.index.get_loc(d)

        def fwd(h, i=i):
            return float((close.iloc[i + h] / close.iloc[i] - 1) * 100) if i + h < len(close) else None
        rows.append({"date": d.date().isoformat(), "below_52w_high_pct": float(dd[d] * 100),
                     "fwd_1m_pct": fwd(21), "fwd_3m_pct": fwd(63), "fwd_6m_pct": fwd(126),
                     "worst_next_3m_pct": float((close.iloc[i:i + 63].min() / close.iloc[i] - 1) * 100)})
    summary = {}
    for k in ("fwd_1m_pct", "fwd_3m_pct", "fwd_6m_pct", "worst_next_3m_pct"):
        vals = [r[k] for r in rows if r[k] is not None]
        if vals:
            summary[k] = {"n": len(vals), "up_pct": float(np.mean([v > 0 for v in vals]) * 100),
                          "median": float(np.median(vals))}
    rule = f"close change < {drop * 100:.1f}%, volume > {vol_mult}x 50d avg, > {below_high * 100:.0f}% below 52w high"
    return {"rule": rule, "episodes": rows, "summary": summary}


def cot_positioning(c: pd.DataFrame, weekly_price: pd.Series) -> dict:
    net = c.mm_long - c.mm_short
    rng = net.rolling(156)
    index3y = (net - rng.min()) / (rng.max() - rng.min()) * 100
    w = weekly_price.reindex(c.index, method="ffill")
    after_low = {}
    for name, h in {"1m": 4, "3m": 13, "6m": 26}.items():
        f = (w.shift(-h) / w - 1)[index3y < 15].dropna()
        if len(f):
            after_low[name] = {"weeks": int(len(f)), "up_pct": float((f > 0).mean() * 100),
                               "median_pct": float(f.median() * 100)}
    return {
        "report_date": c.index[-1].date().isoformat(),
        "managed_money_net": int(net.iloc[-1]),
        "managed_money_net_pct_oi": float(net.iloc[-1] / c.open_interest.iloc[-1] * 100),
        "cot_index_3y": float(index3y.iloc[-1]),
        "net_last_6_weeks": [int(v) for v in net.tail(6)],
        "open_interest": int(c.open_interest.iloc[-1]),
        "open_interest_avg_1y": float(c.open_interest.tail(52).mean()),
        "mm_short_pctile_3y": float((c.mm_short.tail(156) < c.mm_short.iloc[-1]).mean() * 100),
        "forward_after_index_below_15": after_low,
        "episodes_index_below_15": len(episodes(index3y < 15, 90)),
    }
