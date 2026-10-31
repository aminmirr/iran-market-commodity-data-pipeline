"""Base metals (copper, zinc) and Iranian metal equities and funds."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import advanced, indicators, studies
from .data import align, remove_spikes

BASE_METALS = {"basemetal-copper": "COMEX copper USD/lb", "basemetal-london-copper": "LME copper USD/t",
               "basemetal-zinc": "LME zinc USD/t"}


# ----------------------------------------------------------------------------- loading

def ts_table(conn, category: str | None = None) -> pd.DataFrame:
    q = "SELECT ins_code, ticker, name, category FROM ts_instruments"
    return pd.read_sql(q + (" WHERE category = ?" if category else ""), conn, params=[category] if category else [])


def ts_adjusted(conn, ins: str) -> pd.DataFrame:
    """Daily OHLC + volume/value, back-adjusted for capital increases and dividends with TSETMC's adjust points."""
    df = pd.read_sql("SELECT date, open, high, low, close, volume, value FROM ts_prices WHERE ins_code = ? ORDER BY date",
                     conn, params=[ins], parse_dates=["date"]).set_index("date")
    df = df[df["close"] > 0]
    adj = pd.read_sql("SELECT date, close_adjusted, close_unadjusted FROM ts_adjust WHERE ins_code = ?",
                      conn, params=[ins], parse_dates=["date"])
    factor = pd.Series(1.0, index=df.index)
    for _, a in adj.iterrows():
        if a.close_adjusted and a.close_unadjusted:
            factor[df.index < a.date] *= a.close_adjusted / a.close_unadjusted
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * factor
    # unit splits that TSETMC does not list as adjustments (seen in some funds): Iranian daily price limits are far
    # below these thresholds, so a jump this large is a corporate action, not a price move
    ratio = df["close"] / df["close"].shift(1)
    split = pd.Series(1.0, index=df.index)
    for d, r in ratio[(ratio < 0.4) | (ratio > 2.5)].items():
        split[df.index < d] *= r
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * split
    for col in ("open", "high", "low"):
        df[col] = df[col].where(df[col] > 0, df["close"])
    keep = remove_spikes(df["close"], threshold=0.35).index
    return df.loc[keep]


def ts_client(conn, ins: str) -> pd.DataFrame:
    return pd.read_sql("SELECT * FROM ts_client_type WHERE ins_code = ? ORDER BY date", conn,
                       params=[ins], parse_dates=["date"]).set_index("date")


# --------------------------------------------------------------------------- global

def copper_gold_ratio(copper_lb: pd.Series, gold_oz: pd.Series, us10y: pd.Series) -> dict:
    """Copper (USD/lb) / gold (USD/oz) x 1000: a growth-vs-safety gauge that usually moves with real yields."""
    w = pd.DataFrame({"cu": copper_lb, "au": gold_oz}).dropna().resample("W-FRI").last().dropna()
    r = w.cu / w.au * 1000
    since2000 = r["2000":]
    y = us10y.resample("W-FRI").last().reindex(r.index).ffill()
    j = pd.DataFrame({"r": r.pct_change(), "y": y.diff()}).dropna().tail(156)
    return {"now": float(r.iloc[-1]), "as_of": min(copper_lb.index[-1], gold_oz.index[-1]).date().isoformat(),
            "percentile_since_2000": float((since2000 < r.iloc[-1]).mean() * 100),
            "median_since_2000": float(since2000.median()),
            "change_3m_pct": float((r.iloc[-1] / r.iloc[-14] - 1) * 100),
            "change_1y_pct": float((r.iloc[-1] / r.iloc[-53] - 1) * 100),
            "corr_weekly_with_us10y_change_3y": float(j.r.corr(j.y))}


def base_metals(tg_ohlc: dict[str, pd.DataFrame], gl: dict[str, pd.DataFrame], ct: dict[str, pd.DataFrame],
                ons: pd.Series) -> dict:
    out = {"trend": {}, "advanced": {}}
    for sym, df in tg_ohlc.items():
        out["trend"][sym] = indicators.trend_snapshot(df["close"])
        out["advanced"][sym] = advanced.snapshot(df)
    out["volume"] = {k: indicators.volume_snapshot(gl[k]) for k in ("CPER", "COPX") if k in gl}
    if "copper" in ct:
        out["cot_copper"] = studies.cot_positioning(ct["copper"], gl["CPER"]["close"].resample("W-TUE").last())
    out["copper_gold_ratio"] = copper_gold_ratio(tg_ohlc["basemetal-copper"]["close"], ons, gl["^TNX"]["close"])
    cu = tg_ohlc["basemetal-copper"]["close"].resample("W-FRI").last().dropna()
    out["forward_returns"] = {
        "copper_all": studies.forward_stats(cu),
        "copper_15_30pct_below_52w_high": studies.forward_stats(cu, (cu / cu.rolling(52).max() - 1).between(-0.30, -0.15)),
    }
    return out


# ------------------------------------------------------------------------- Iran equities

def money_flow(ct: pd.DataFrame, days: int) -> dict:
    """Net real (individual) money flow: real buy value - real sell value, in billion toman."""
    t = ct.tail(days)
    net = (t.real_buy_value - t.real_sell_value).sum() / 1e10
    total = (t.real_buy_value + t.legal_buy_value).sum() / 1e10
    per_buyer = (t.real_buy_value / t.real_buy_count.replace(0, np.nan)).mean()
    per_seller = (t.real_sell_value / t.real_sell_count.replace(0, np.nan)).mean()
    return {"days": days, "net_real_bn_toman": float(net), "traded_bn_toman": float(total),
            "net_real_pct_of_traded": float(net / total * 100) if total else None,
            "buyer_power": float(per_buyer / per_seller) if per_seller else None}


def betas(price: pd.Series, drivers: dict[str, pd.Series], weeks: int = 104, freq: str = "W-WED",
          min_obs: int = 20) -> dict:
    """Log-return regression of an IRR price on log returns of its drivers (multivariate)."""
    df = pd.DataFrame({"y": np.log(price), **{k: np.log(align(v, price.index)) for k, v in drivers.items()}})
    df = df.resample(freq).last().diff().dropna().tail(weeks)
    if len(df) < min_obs:
        return {}
    X = np.c_[df[list(drivers)].values, np.ones(len(df))]
    b, *_ = np.linalg.lstsq(X, df.y.values, rcond=None)
    resid = df.y.values - X @ b
    r2 = 1 - (resid ** 2).sum() / ((df.y - df.y.mean()) ** 2).sum()
    return {**{f"beta_{k}": float(v) for k, v in zip(drivers, b)}, "r2": float(r2), "periods": int(len(df)),
            "frequency": freq}


def iran_equities(conn, drivers: dict[str, pd.Series], usd_irr: pd.Series) -> dict:
    """`drivers` must hold copper_lme and zinc_lme (USD/t). Each instrument is regressed, on monthly returns over
    up to 5 years, on its metal priced in rial at the free-market dollar."""
    metal_irr = {k: (drivers[k] * align(usd_irr, drivers[k].index)).dropna() for k in ("copper_lme", "zinc_lme")}
    out = {}
    for _, row in pd.concat([ts_table(conn, c) for c in ("copper_stock", "zinc_stock", "metal_fund")]).iterrows():
        df = ts_adjusted(conn, row.ins_code)
        if len(df) < 60:
            continue
        close = df["close"]
        in_usd = (close / align(usd_irr, close.index)).dropna()
        snap = {"ticker": row.ticker, "name": row["name"], "category": row.category,
                "trend": indicators.trend_snapshot(close),
                "usd_terms_return_pct": {k: indicators.period_return(in_usd, d) for k, d in
                                         {"3m": 91, "1y": 365}.items()},
                "rsi14_weekly": advanced.weekly(df)["weekly_rsi14"],
                "ichimoku": advanced.ichimoku(df)["price_vs_cloud"],
                "beta_metal_irr_monthly_5y": betas(
                    close, {"metal_irr": metal_irr["zinc_lme" if row.category == "zinc_stock" else "copper_lme"]},
                    weeks=60, freq="ME", min_obs=12),
                "avg_value_20d_bn_toman": float(df["value"].tail(20).mean() / 1e10)}
        ct = ts_client(conn, row.ins_code)
        if len(ct) >= 60:
            snap["money_flow_20d"] = money_flow(ct, 20)
            snap["money_flow_60d"] = money_flow(ct, 60)
        out[row.ticker] = snap
    return out


# ---------------------------------------------------------------------------- Iran funds

def premium_to_nav(conn, ins: str) -> dict:
    """Premium of a fund's closing price to its NAV, in percent, on the last day both exist.

    TSETMC publishes the NAV separately from the price, and the two series can end on different
    days when an update is half-finished. Dividing the newest price by the newest NAV would then
    mix two days, and one day's move in these funds is as large as the premium itself. When the
    two have no day in common the premium is `None` and the two dates are still reported.
    """
    price = pd.read_sql("SELECT date, close FROM ts_prices WHERE ins_code = ? AND close > 0 ORDER BY date",
                        conn, params=[ins], parse_dates=["date"])
    nav = pd.read_sql("SELECT date, nav_redemption FROM ts_fund_nav WHERE ins_code = ? AND nav_redemption > 0 "
                      "ORDER BY date", conn, params=[ins], parse_dates=["date"])
    price_date = price.date.iloc[-1].date().isoformat() if len(price) else None
    nav_date = nav.date.iloc[-1].date().isoformat() if len(nav) else None
    common = pd.merge(price, nav, on="date")
    if common.empty:
        return {"premium_to_nav_pct": None, "price_date": price_date, "nav_date": nav_date,
                "premium_date": None}
    last = common.iloc[-1]
    return {"premium_to_nav_pct": float((last.close / last.nav_redemption - 1) * 100),
            "price_date": price_date, "nav_date": nav_date,
            "premium_date": last.date.date().isoformat()}


def iran_funds(conn, geram18: pd.Series, silver999: pd.Series) -> dict:
    """Commodity and silver funds: what they track (regression on 18k gold and 999 silver), premium to NAV,
    liquidity and returns."""
    nav = pd.read_sql("SELECT ins_code, date, nav_redemption FROM ts_fund_nav", conn, parse_dates=["date"])
    out = {}
    for cat in ("silver_fund", "commodity_fund"):
        for _, row in ts_table(conn, cat).iterrows():
            df = ts_adjusted(conn, row.ins_code)
            if len(df) < 20:
                continue
            close = df["close"]
            b = betas(close, {"gold18": geram18, "silver999": silver999}, weeks=52)
            n = nav[nav.ins_code == row.ins_code].sort_values("date")
            prem = premium_to_nav(conn, row.ins_code)
            g, s = b.get("beta_gold18", np.nan), b.get("beta_silver999", np.nan)
            if cat == "silver_fund":
                tracks = "silver (by name/prospectus)"
            elif not b or b["r2"] < 0.3:
                tracks = "unclear"
            elif s > g:
                tracks = "silver"
            elif s > 0.15:
                tracks = "gold+silver"
            else:
                tracks = "gold"
            ret1y = indicators.period_return(close, 365)
            g1y = indicators.period_return(geram18, 365)
            flag = None
            if ret1y is not None and g1y is not None and tracks == "unclear" and abs(ret1y - g1y) > 50:
                flag = "price series likely unadjusted (unit split?) or not a gold/silver fund"
            out[row.ticker] = {
                "name": row["name"], "category_by_name": cat, "tracks": tracks, "regression_1y": b,
                "first_date": df.index[0].date().isoformat(), "trading_days": int(len(df)),
                "return_pct": {"1m": indicators.period_return(close, 30), "3m": indicators.period_return(close, 91),
                               "1y": ret1y},
                "premium_to_nav_pct": prem["premium_to_nav_pct"],
                "premium_date": prem["premium_date"],
                "price_date": prem["price_date"],
                "nav_date": prem["nav_date"],
                "avg_value_20d_bn_toman": float(df["value"].tail(20).mean() / 1e10),
                "flag": flag,
            }
    return out
