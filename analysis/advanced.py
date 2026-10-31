"""Advanced indicators on OHLC(V) frames: Bollinger, ATR, ADX/DMI, Stochastic, Ichimoku, Fibonacci,
RSI divergence, weekly timeframe, and for frames with volume: anchored VWAP and volume profile."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import rsi


def _f(x) -> float | None:
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)


def true_range(df: pd.DataFrame) -> pd.Series:
    prev = df["close"].shift(1)
    return pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)


def bollinger(df: pd.DataFrame, n: int = 20, k: float = 2.0) -> dict:
    c = df["close"]
    mid = c.rolling(n).mean()
    sd = c.rolling(n).std()
    upper, lower = mid + k * sd, mid - k * sd
    width = (upper - lower) / mid * 100
    last_year = width.tail(252).dropna()
    return {"upper": _f(upper.iloc[-1]), "middle": _f(mid.iloc[-1]), "lower": _f(lower.iloc[-1]),
            "percent_b": _f((c.iloc[-1] - lower.iloc[-1]) / (upper.iloc[-1] - lower.iloc[-1])),
            "bandwidth_pct": _f(width.iloc[-1]),
            "bandwidth_pctile_1y": _f((last_year < width.iloc[-1]).mean() * 100)}


def atr(df: pd.DataFrame, n: int = 14) -> dict:
    a = true_range(df).ewm(alpha=1 / n).mean()
    c = df["close"].iloc[-1]
    return {"atr": _f(a.iloc[-1]), "atr_pct": _f(a.iloc[-1] / c * 100),
            "atr_pct_pctile_1y": _f((a / df["close"]).tail(252).lt(a.iloc[-1] / c).mean() * 100),
            "stop_2atr": _f(c - 2 * a.iloc[-1]), "stop_3atr": _f(c - 3 * a.iloc[-1])}


def adx(df: pd.DataFrame, n: int = 14) -> dict:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = true_range(df).ewm(alpha=1 / n).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / n).mean() / tr
    minus_di = 100 * minus_dm.ewm(alpha=1 / n).mean() / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
    a = dx.ewm(alpha=1 / n).mean()
    return {"adx": _f(a.iloc[-1]), "plus_di": _f(plus_di.iloc[-1]), "minus_di": _f(minus_di.iloc[-1]),
            "adx_5d_ago": _f(a.iloc[-6])}


def stochastic(df: pd.DataFrame, n: int = 14, d: int = 3) -> dict:
    lo, hi = df["low"].rolling(n).min(), df["high"].rolling(n).max()
    k = (df["close"] - lo) / (hi - lo) * 100
    k_s = k.rolling(d).mean()
    d_s = k_s.rolling(d).mean()
    r = rsi(df["close"])
    srsi = (r - r.rolling(14).min()) / (r.rolling(14).max() - r.rolling(14).min()) * 100
    return {"k": _f(k_s.iloc[-1]), "d": _f(d_s.iloc[-1]), "stoch_rsi": _f(srsi.iloc[-1])}


def ichimoku(df: pd.DataFrame) -> dict:
    h, l, c = df["high"], df["low"], df["close"]
    tenkan = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kijun = (h.rolling(26).max() + l.rolling(26).min()) / 2
    span_a = ((tenkan + kijun) / 2)
    span_b = (h.rolling(52).max() + l.rolling(52).min()) / 2
    # the cloud under today's price was computed 26 sessions ago
    cloud_top = max(span_a.iloc[-27], span_b.iloc[-27])
    cloud_bottom = min(span_a.iloc[-27], span_b.iloc[-27])
    price = c.iloc[-1]
    position = "above" if price > cloud_top else "below" if price < cloud_bottom else "inside"
    return {"tenkan": _f(tenkan.iloc[-1]), "kijun": _f(kijun.iloc[-1]),
            "tenkan_above_kijun": bool(tenkan.iloc[-1] > kijun.iloc[-1]),
            "cloud_top": _f(cloud_top), "cloud_bottom": _f(cloud_bottom), "price_vs_cloud": position,
            "future_cloud": "bullish" if span_a.iloc[-1] > span_b.iloc[-1] else "bearish",
            "chikou_above_price_26_ago": bool(price > c.iloc[-27])}


def fibonacci(df: pd.DataFrame, lookback_days: int = 365) -> dict:
    """Retracements of the main swing in the lookback window, in the direction of that swing."""
    w = df[df.index >= df.index[-1] - pd.Timedelta(days=lookback_days)]
    hi_d, lo_d = w["high"].idxmax(), w["low"].idxmin()
    hi, lo = w["high"].max(), w["low"].min()
    ratios = (0.236, 0.382, 0.5, 0.618, 0.786)
    if hi_d < lo_d:   # fell from the high to the low: levels are bounce targets above the low
        direction = "down"
        levels = {f"{r:.3f}": float(lo + (hi - lo) * r) for r in ratios}
    else:             # rose from the low to the high: levels are pullback supports below the high
        direction = "up"
        levels = {f"{r:.3f}": float(hi - (hi - lo) * r) for r in ratios}
    price = df["close"].iloc[-1]
    retraced = (price - lo) / (hi - lo) if direction == "down" else (hi - price) / (hi - lo)
    return {"swing": direction, "high": float(hi), "high_date": hi_d.date().isoformat(),
            "low": float(lo), "low_date": lo_d.date().isoformat(), "levels": levels,
            "retraced_fraction": float(retraced)}


def rsi_divergence(df: pd.DataFrame, window: int = 60, order: int = 5) -> dict:
    """Compare the two most recent swing lows (and highs) of price and RSI in the window."""
    c = df["close"].tail(window + 2 * order)
    r = rsi(df["close"]).reindex(c.index)

    def swings(s, lows=True):
        pts = []
        for i in range(order, len(s) - order):
            seg = s.iloc[i - order:i + order + 1]
            if (lows and s.iloc[i] == seg.min()) or (not lows and s.iloc[i] == seg.max()):
                pts.append(s.index[i])
        return pts

    def with_latest(pts, lows=True):
        """Add the newest bar as an unconfirmed swing when it is the extreme of the last `order` bars."""
        tail = c.tail(order + 1)
        is_ext = c.iloc[-1] == (tail.min() if lows else tail.max())
        return (pts + [c.index[-1]], True) if is_ext and (not pts or pts[-1] != c.index[-1]) else (pts, False)

    out = {}
    lows, tentative_low = with_latest(swings(c, True), True)
    out["latest_low_unconfirmed"] = tentative_low
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        out["bullish"] = bool(c[b] < c[a] and r[b] > r[a])
        out["lows"] = [{"date": d.date().isoformat(), "close": float(c[d]), "rsi": float(r[d])} for d in (a, b)]
    highs, tentative_high = with_latest(swings(c, False), False)
    out["latest_high_unconfirmed"] = tentative_high
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        out["bearish"] = bool(c[b] > c[a] and r[b] < r[a])
        out["highs"] = [{"date": d.date().isoformat(), "close": float(c[d]), "rsi": float(r[d])} for d in (a, b)]
    out["note"] = "swings need %d sessions on each side; the newest bar counts as an unconfirmed swing when it is the extreme of the last %d" % (order, order + 1)
    return out


def weekly(df: pd.DataFrame) -> dict:
    w = df["close"].resample("W-FRI").last().dropna()
    ma40 = w.rolling(40).mean()
    return {"weekly_rsi14": _f(rsi(w).iloc[-1]), "vs_40w_ma_pct": _f((w.iloc[-1] / ma40.iloc[-1] - 1) * 100),
            "ma40_rising": bool(ma40.iloc[-1] > ma40.iloc[-5])}


def anchored_vwap(df: pd.DataFrame, anchor: pd.Timestamp) -> float:
    w = df[df.index >= anchor]
    tp = (w["high"] + w["low"] + w["close"]) / 3
    return float((tp * w["volume"]).sum() / w["volume"].sum())


def volume_profile(df: pd.DataFrame, days: int = 126, bins: int = 40) -> dict:
    """Volume per price level over the window: point of control and the 70% value area."""
    w = df.tail(days)
    tp = (w["high"] + w["low"] + w["close"]) / 3
    edges = np.linspace(w["low"].min(), w["high"].max(), bins + 1)
    vol = np.histogram(tp, bins=edges, weights=w["volume"])[0]
    mids = (edges[:-1] + edges[1:]) / 2
    poc = int(vol.argmax())
    order = np.argsort(vol)[::-1]
    picked, total = [], 0.0
    for i in order:
        picked.append(i)
        total += vol[i]
        if total >= 0.7 * vol.sum():
            break
    nodes = sorted(order[:5])
    return {"window_days": days, "poc": float(mids[poc]),
            "value_area_low": float(edges[min(picked)]), "value_area_high": float(edges[max(picked) + 1]),
            "top_volume_levels": [float(mids[i]) for i in nodes]}


def snapshot(df: pd.DataFrame) -> dict:
    df = df.dropna(subset=["close"]).copy()
    # repair impossible bars from source errors
    df["high"] = df[["high", "open", "close"]].max(axis=1)
    df["low"] = df[["low", "open", "close"]].min(axis=1)
    out = {"as_of": df.index[-1].date().isoformat(), "close": float(df["close"].iloc[-1]),
           "bollinger": bollinger(df), "atr": atr(df), "adx": adx(df), "stochastic": stochastic(df),
           "ichimoku": ichimoku(df), "fibonacci": fibonacci(df), "rsi_divergence": rsi_divergence(df),
           "weekly": weekly(df)}
    if "volume" in df and df["volume"].fillna(0).sum() > 0:
        price = df["close"].iloc[-1]
        ath = df["high"].idxmax()
        out["anchored_vwap"] = {
            "from_ath": {"anchor": ath.date().isoformat(), "vwap": anchored_vwap(df, ath)},
            "from_3m_high": {"anchor": df["high"].tail(63).idxmax().date().isoformat(),
                             "vwap": anchored_vwap(df, df["high"].tail(63).idxmax())},
            "ytd": {"anchor": f"{df.index[-1].year}-01-01", "vwap": anchored_vwap(df, pd.Timestamp(f"{df.index[-1].year}-01-01"))},
        }
        for v in out["anchored_vwap"].values():
            v["price_vs_vwap_pct"] = float((price / v["vwap"] - 1) * 100)
        out["volume_profile"] = volume_profile(df)
    return out
