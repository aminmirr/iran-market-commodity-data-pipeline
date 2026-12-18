"""Build a synthetic sample database with the same schema the collectors write.

The real sources (TGJU, TSETMC) answer only Iranian IP addresses, so this script lets anyone
run the whole downstream stack (analysis, dbt, tests) without network access.

Every number is generated: correlated random walks for world gold, silver and copper, a
fast-drifting free-market dollar, and domestic prices derived from them with a noisy
premium. The shapes are realistic enough to exercise every model; the values are not market data.

Usage:
    python scripts/make_sample_db.py                 # writes data/tgju.db
    python scripts/make_sample_db.py --db /tmp/x.db --start 2023-01-01
"""
from __future__ import annotations

import argparse
import math
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from collectors import global_, tgju, tsetmc  # noqa: E402
from common.assets import load_assets  # noqa: E402

OZ_GRAMS = 31.1035
FRIDAY, THURSDAY = 4, 3


def days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def walk(rng: random.Random, n: int, start: float, drift: float, vol: float, shocks=None) -> list[float]:
    """Geometric random walk; `shocks` is an optional list of shared N(0,1) draws."""
    out, x = [], start
    for i in range(n):
        z = shocks[i] if shocks is not None else rng.gauss(0, 1)
        x *= math.exp(drift - 0.5 * vol * vol + vol * z)
        out.append(x)
    return out


def mixed(rng: random.Random, base: list[float], rho: float) -> list[float]:
    return [rho * z + math.sqrt(1 - rho * rho) * rng.gauss(0, 1) for z in base]


def build(db: Path, start: date, end: date, seed: int) -> dict[str, int]:
    rng = random.Random(seed)
    cal = list(days(start, end))
    n = len(cal)
    fetched = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Daily drivers (one value per calendar day).
    z_gold = [rng.gauss(0, 1) for _ in range(n)]
    ons = walk(rng, n, 1800.0, 0.0004, 0.010, z_gold)
    silver = walk(rng, n, 23.0, 0.0004, 0.018, mixed(rng, z_gold, 0.75))
    copper = walk(rng, n, 3.8, 0.0002, 0.014, mixed(rng, z_gold, 0.30))
    zinc = walk(rng, n, 2900.0, 0.0001, 0.013, mixed(rng, z_gold, 0.25))
    brent = walk(rng, n, 80.0, 0.0, 0.020)
    btc = walk(rng, n, 30000.0, 0.0008, 0.035)
    dollar = walk(rng, n, 450_000.0, 0.0009, 0.012)          # IRR per USD, ~35%/year drift
    dxy = walk(rng, n, 102.0, 0.0, 0.004)
    tnx = [max(0.5, 4.0 + 0.8 * math.sin(i / 300) + rng.gauss(0, 0.05)) for i in range(n)]
    premium = [0.03 + 0.02 * math.sin(i / 90) for i in range(n)]

    def prem(i: int) -> float:
        return 1 + premium[i] + rng.gauss(0, 0.005)

    gram24 = [ons[i] / OZ_GRAMS * dollar[i] for i in range(n)]
    tgju_series = {
        "price_dollar_rl": dollar,
        "price_eur": [d * 1.08 * (1 + rng.gauss(0, 0.003)) for d in dollar],
        "price_aed": [d / 3.6725 for d in dollar],
        "price_gbp": [d * 1.26 * (1 + rng.gauss(0, 0.003)) for d in dollar],
        "price_try": [d / (28 + i * 0.01) for i, d in enumerate(dollar)],
        "crypto-tether-irr": [d * (1 + rng.gauss(0.01, 0.004)) for d in dollar],
        "geram18": [g * 0.75 * prem(i) for i, g in enumerate(gram24)],
        "geram24": [g * prem(i) for i, g in enumerate(gram24)],
        "mesghal": [g * 0.705 * 4.6083 * prem(i) for i, g in enumerate(gram24)],
        "sekee": [g * 7.3224 * prem(i) * 1.08 for i, g in enumerate(gram24)],
        "sekeb": [g * 7.3224 * prem(i) * 1.06 for i, g in enumerate(gram24)],
        "nim": [g * 3.6612 * prem(i) * 1.10 for i, g in enumerate(gram24)],
        "rob": [g * 1.8306 * prem(i) * 1.15 for i, g in enumerate(gram24)],
        "gerami": [g * 0.9 * prem(i) * 1.20 for i, g in enumerate(gram24)],
        "silver_999": [silver[i] / OZ_GRAMS * dollar[i] * 0.999 * (prem(i) + 0.05) for i in range(n)],
        "ons": ons,
        "silver": silver,
        "oil_brent": brent,
        "crypto-bitcoin": btc,
        "basemetal-copper": [c * 2204.62 for c in copper],
        "basemetal-london-copper": [c * 2204.62 * 1.002 for c in copper],
        "basemetal-zinc": zinc,
    }
    yahoo_series = {
        "GC=F": [o * 1.004 for o in ons],
        "SI=F": [s * 1.003 for s in silver],
        "GLD": [o / 10.88 for o in ons],
        "SLV": [s * 0.915 for s in silver],
        "HG=F": copper,
        "CPER": [c * 7.0 for c in copper],
        "COPX": walk(rng, n, 38.0, 0.0002, 0.020, mixed(rng, z_gold, 0.4)),
        "DX-Y.NYB": dxy,
        "^TNX": tnx,
    }

    assets = load_assets()
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    conn = sqlite3.connect(db)
    conn.executescript(tgju.SCHEMA + global_.SCHEMA + tsetmc.SCHEMA)
    counts: dict[str, int] = {}

    # TGJU: closed on Fridays.
    for a in (a for a in assets.values() if a.source == "tgju"):
        conn.execute("INSERT INTO symbols VALUES (?, ?, ?, ?)",
                     (a.symbol, a.name_fa, a.unit, "domestic" if "domestic" in a.groups else "global"))
        series, rows, prev = tgju_series[a.symbol], [], None
        for i, d in enumerate(cal):
            if d.weekday() == FRIDAY:
                continue
            c = round(series[i], 2)
            hi, lo = c * (1 + abs(rng.gauss(0, 0.004))), c * (1 - abs(rng.gauss(0, 0.004)))
            o = rng.uniform(lo, hi)
            chg = None if prev is None else c - prev
            pct = None if prev is None else 100 * chg / prev
            rows.append((a.symbol, d.isoformat(), None, o, lo, hi, c, chg, pct, fetched))
            prev = c
        conn.executemany("INSERT INTO prices VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        counts[f"tgju:{a.symbol}"] = len(rows)

    # Yahoo: Monday-Friday, never the last day (today's bar is still forming).
    for a in (a for a in assets.values() if a.source == "yahoo"):
        conn.execute("INSERT INTO global_symbols VALUES (?, ?)", (a.symbol, a.name_fa))
        series, rows = yahoo_series[a.symbol], []
        for i, d in enumerate(cal[:-1]):
            if d.weekday() > FRIDAY:
                continue
            c = series[i]
            hi, lo = c * (1 + abs(rng.gauss(0, 0.006))), c * (1 - abs(rng.gauss(0, 0.006)))
            vol = int(rng.lognormvariate(16, 0.5)) if a.symbol not in ("DX-Y.NYB", "^TNX") else 0
            rows.append((a.symbol, d.isoformat(), rng.uniform(lo, hi), hi, lo, c, c, vol, fetched))
        conn.executemany("INSERT INTO global_prices VALUES (?,?,?,?,?,?,?,?,?)", rows)
        counts[f"yahoo:{a.symbol}"] = len(rows)

    # CFTC COT: weekly, positions as of Tuesday.
    for a in (a for a in assets.values() if a.source == "cot"):
        market = a.id.removeprefix("cot_")
        rows, oi = [], 500_000
        for d in cal:
            if d.weekday() != 1:
                continue
            oi = int(oi * (1 + rng.gauss(0, 0.02)))
            mm_long = int(oi * rng.uniform(0.15, 0.35))
            mm_short = int(oi * rng.uniform(0.03, 0.15))
            rows.append((market, d.isoformat(), oi,
                         int(oi * 0.10), int(oi * 0.30), int(oi * 0.05), int(oi * 0.35),
                         mm_long, mm_short, int(oi * 0.08), int(oi * 0.05),
                         int(oi * 0.07), int(oi * 0.05), fetched))
        conn.executemany("INSERT INTO cot VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        counts[f"cot:{market}"] = len(rows)

    # TSETMC: Saturday-Wednesday; funds also get a NAV that trades at a small premium/discount.
    for a in (a for a in assets.values() if a.source == "tsetmc"):
        category = a.groups[0] if a.groups else ""
        conn.execute("INSERT INTO ts_instruments VALUES (?, ?, ?, ?, ?)",
                     (a.ins_code, a.symbol or a.id, a.name_fa, category, fetched))
        is_fund = category.endswith("_fund")
        base = gram24 if category in ("commodity_fund",) else None
        px = walk(rng, n, rng.uniform(5_000, 60_000), 0.0008, 0.018,
                  mixed(rng, z_gold, 0.6) if base else None)
        prices, flows, navs, prev = [], [], [], None
        for i, d in enumerate(cal):
            if d.weekday() in (THURSDAY, FRIDAY):
                continue
            c = round(px[i])
            y = prev if prev is not None else c
            vol = float(int(rng.lognormvariate(14, 0.8)))
            prices.append((a.ins_code, d.isoformat(), y, max(c, y) * 1.01, min(c, y) * 0.99, c, c, y,
                           vol, vol * c, float(rng.randint(50, 3000)), fetched))
            rb, rs = vol * rng.uniform(0.3, 0.9), vol * rng.uniform(0.3, 0.9)
            flows.append((a.ins_code, d.isoformat(), rb, rs, vol - rb, vol - rs,
                          rb * c, rs * c, (vol - rb) * c, (vol - rs) * c,
                          float(rng.randint(20, 900)), float(rng.randint(20, 900)),
                          float(rng.randint(1, 20)), float(rng.randint(1, 20))))
            if is_fund and i > n - 120:
                nav = c * (1 + rng.gauss(0, 0.02))
                navs.append((a.ins_code, d.isoformat(), "12:30:00", nav, nav * 1.005, fetched))
            prev = c
        conn.executemany("INSERT INTO ts_prices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", prices)
        conn.executemany("INSERT INTO ts_client_type VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", flows)
        conn.executemany("INSERT INTO ts_fund_nav VALUES (?,?,?,?,?,?)", navs)
        counts[f"tsetmc:{a.id}"] = len(prices)

    conn.execute("INSERT INTO fetch_log VALUES (?, 'sample', 'synthetic', ?, 'ok', 'make_sample_db.py')",
                 (fetched, sum(counts.values())))
    conn.commit()
    conn.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", type=Path, default=ROOT / "data" / "tgju.db")
    p.add_argument("--start", type=date.fromisoformat, default=date(2019, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=date(2026, 11, 30))
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args(argv)
    counts = build(args.db, args.start, args.end, args.seed)
    print(f"wrote {args.db}: {sum(counts.values()):,} rows across {len(counts)} series")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
