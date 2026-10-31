"""Technical and volume indicators on daily series."""

from __future__ import annotations

import numpy as np
import pandas as pd


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n).mean()
    return 100 - 100 / (1 + up / down)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series]:
    line = close.ewm(span=fast).mean() - close.ewm(span=slow).mean()
    return line, line.ewm(span=signal).mean()


def realized_vol(close: pd.Series, days: int = 30) -> float:
    return float(np.log(close).diff().tail(days).std() * np.sqrt(252) * 100)


def period_return(close: pd.Series, days: int) -> float | None:
    t = close.index[-1]
    prev = close[: t - pd.Timedelta(days=days)]
    return float((close.iloc[-1] / prev.iloc[-1] - 1) * 100) if len(prev) else None


def trend_snapshot(close: pd.Series) -> dict:
    """Trend, momentum and volatility for one series."""
    t = close.index[-1]
    line, sig = macd(close)
    high52 = close[t - pd.Timedelta(days=365):].max()
    return {
        "last": float(close.iloc[-1]),
        "as_of": t.date().isoformat(),
        "return_pct": {k: period_return(close, d) for k, d in
                       {"1w": 7, "1m": 30, "3m": 91, "6m": 182, "1y": 365}.items()},
        "vs_sma50_pct": float((close.iloc[-1] / close.tail(50).mean() - 1) * 100),
        "vs_sma200_pct": float((close.iloc[-1] / close.tail(200).mean() - 1) * 100),
        "rsi14": float(rsi(close).iloc[-1]),
        "macd": "bullish" if line.iloc[-1] > sig.iloc[-1] else "bearish",
        "vol30_annual_pct": realized_vol(close),
        "from_52w_high_pct": float((close.iloc[-1] / high52 - 1) * 100),
        "from_ath_pct": float((close.iloc[-1] / close.max() - 1) * 100),
        "ath_date": close.idxmax().date().isoformat(),
    }


def volume_snapshot(df: pd.DataFrame) -> dict:
    """Volume-based indicators on an OHLCV frame (use ETFs: futures volume from Yahoo is unreliable)."""
    close, vol = df["close"], df["volume"].astype(float)
    avg50 = vol.rolling(50).mean().shift(1)
    chg = close.diff()
    up_vol = vol.where(chg > 0, 0).tail(20).sum()
    down_vol = vol.where(chg < 0, 0).tail(20).sum()
    obv = (np.sign(chg).fillna(0) * vol).cumsum()
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    mfm = ((df["close"] - df["low"]) - (df["high"] - df["close"])) / rng
    cmf = (mfm * vol).rolling(20).sum() / vol.rolling(20).sum()
    tp = (df["high"] + df["low"] + df["close"]) / 3
    mf = tp * vol
    pos = mf.where(tp.diff() > 0, 0).rolling(14).sum()
    neg = mf.where(tp.diff() < 0, 0).rolling(14).sum()
    mfi = 100 - 100 / (1 + pos / neg)
    last_days = [
        {"date": d.date().isoformat(), "close": float(close[d]),
         "change_pct": float((close[d] / close.shift(1)[d] - 1) * 100),
         "volume_vs_avg50": float(vol[d] / avg50[d])}
        for d in df.index[-6:]
    ]
    return {
        "as_of": df.index[-1].date().isoformat(),
        "last_days": last_days,
        "down_up_volume_ratio_20d": float(down_vol / up_vol) if up_vol else None,
        "cmf20": float(cmf.iloc[-1]),
        "mfi14": float(mfi.iloc[-1]),
        "obv_change_50d_in_avg_days": float((obv.iloc[-1] - obv.iloc[-51]) / avg50.iloc[-1]),
        "price_change_50d_pct": float((close.iloc[-1] / close.iloc[-51] - 1) * 100),
    }
