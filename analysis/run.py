"""
Compute every metric used in the investment analysis and save it in a structured form:

- reports/<run-date>/metrics.json   all numbers, nested by section
- reports/<run-date>/metrics.md     the same numbers as readable tables
- table `analysis_metrics` in data/tgju.db: one row per (run_date, section, asset, metric),
  so any metric can be tracked over time with SQL

Usage (from the repository root):
    python -m analysis.run                   # run date = today
    python -m analysis.run --run-date 2026-10-31
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from common.assets import load_assets

from . import data
from .registry import Context, load_config, run_metrics

SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_metrics (
    run_date   TEXT NOT NULL,
    section    TEXT NOT NULL,
    asset      TEXT NOT NULL,
    metric     TEXT NOT NULL,
    value      REAL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_date, section, asset, metric)
);
"""


def flatten(obj, prefix=""):
    """Yield (path, value) for every numeric leaf."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from flatten(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from flatten(v, f"{prefix}[{i}]")
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        yield prefix, float(obj)


def save_db(conn, run_date: str, m: dict) -> int:
    conn.executescript(SCHEMA)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for section in m:
        if section in ("generated_at", "units", "errors"):
            continue
        for path, value in flatten(m[section]):
            asset, _, metric = path.partition(".")
            rows.append((run_date, section, asset, metric or asset, value, now))
    conn.execute("DELETE FROM analysis_metrics WHERE run_date = ?", (run_date,))
    conn.executemany("INSERT OR REPLACE INTO analysis_metrics VALUES (?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def fmt(v, digits=1):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:,.{digits}f}"
    return str(v)


def to_markdown(m: dict) -> str:
    out = [f"# Metrics snapshot\n\nGenerated {m['generated_at']} from `data/tgju.db`.\n"]

    if "trend" in m:
        out.append("## Trend and momentum\n")
        out.append("| asset | last | as of | 1m % | 3m % | 1y % | vs SMA50 % | vs SMA200 % | RSI14 | MACD | vol30 % | from ATH % |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for k, t in m["trend"].items():
            r = t["return_pct"]
            out.append(f"| {k} | {fmt(t['last'], 2)} | {t['as_of']} | {fmt(r['1m'])} | {fmt(r['3m'])} | {fmt(r['1y'])} | "
                       f"{fmt(t['vs_sma50_pct'])} | {fmt(t['vs_sma200_pct'])} | {fmt(t['rsi14'], 0)} | {t['macd']} | "
                       f"{fmt(t['vol30_annual_pct'], 0)} | {fmt(t['from_ath_pct'])} |")

    if "domestic_premium" in m:
        out.append("\n## Domestic premium vs global price x free-market dollar (%)\n")
        out.append("| asset | last | 30d avg | 1y median | 1y p10 | 1y p90 | all-time median |")
        out.append("|---|---|---|---|---|---|---|")
        for k, p in m["domestic_premium"].items():
            out.append(f"| {k} | {fmt(p['last_pct'], 2)} | {fmt(p['avg30_pct'], 2)} | {fmt(p['median_1y_pct'], 2)} | "
                       f"{fmt(p['p10_1y_pct'])} | {fmt(p['p90_1y_pct'])} | {fmt(p['median_all_pct'], 2)} |")

    if "decomposition" in m:
        out.append("\n## Return decomposition (log %)\n")
        out.append("| asset | since | domestic | global | dollar | premium |")
        out.append("|---|---|---|---|---|---|")
        for k, rows in m["decomposition"].items():
            for d in rows:
                out.append(f"| {k} | {d['since']} | {fmt(d['domestic_log_pct'], 0)} | {fmt(d['global_log_pct'], 0)} | "
                           f"{fmt(d['dollar_log_pct'], 0)} | {fmt(d['premium_log_pct'], 0)} |")
    if "weekly_correlation" in m:
        out.append("\nWeekly correlations: " + "; ".join(
            f"{k}: with global {fmt(v['with_global'], 2)}, with dollar {fmt(v['with_dollar'], 2)}"
            for k, v in m["weekly_correlation"].items()))

    if "gold_silver_ratio" in m:
        g = m["gold_silver_ratio"]
        out.append(f"\n## Gold/silver ratio\n\nNow {fmt(g['now'])} ({g['as_of']}), percentile since 1982 "
                   f"{fmt(g['percentile_since_1982'], 0)}, median {fmt(g['median'])}, 8-week change {fmt(g['change_8w_pct'])}%, "
                   f"52-week range {fmt(g['min_52w'])}–{fmt(g['max_52w'])}.\n")
        out.append(f"After rule \"{g['rule_jump']}\" ({g['rule_jump_episodes']} episodes):\n")
        out.append("| horizon | weeks | silver beats gold % | gold median % | silver median % |")
        out.append("|---|---|---|---|---|")
        for h, v in g["forward_after_jump"].items():
            out.append(f"| {h} | {v['weeks']} | {fmt(v['silver_beats_gold_pct'], 0)} | {fmt(v['gold_median_pct'])} | {fmt(v['silver_median_pct'])} |")

    if "forward_returns" in m:
        out.append("\n## Historical forward returns (weekly closes)\n")
        out.append("| condition | horizon | weeks | episodes | up % | median % | p10 % | p90 % | worst % |")
        out.append("|---|---|---|---|---|---|---|---|---|")
        for cond, hs in m["forward_returns"].items():
            for h, v in hs.items():
                out.append(f"| {cond} | {h} | {v['weeks']} | {fmt(v['episodes'])} | {fmt(v['up_pct'], 0)} | "
                           f"{fmt(v['median_pct'])} | {fmt(v['p10_pct'])} | {fmt(v['p90_pct'])} | {fmt(v['worst_pct'])} |")

    if "drawdowns_over_15pct" in m:
        out.append("\n## Drawdowns deeper than 15% (IRR terms)\n")
        out.append("| asset | peak | trough | depth % | recovered | days peak→recovery |")
        out.append("|---|---|---|---|---|---|")
        for k, eps in m["drawdowns_over_15pct"].items():
            for e in eps:
                out.append(f"| {k} | {e['peak_date']} | {e['trough_date']} | {fmt(e['depth_pct'], 0)} | "
                           f"{e['recovered'] or 'not yet'} | {e['days_to_recover']} |")

    if "volume" in m:
        out.append("\n## Volume (ETFs)\n")
        out.append("| ETF | as of | last day change % | last day vol / avg50 | down/up vol 20d | CMF20 | MFI14 |")
        out.append("|---|---|---|---|---|---|---|")
        for k, v in m["volume"].items():
            ld = v["last_days"][-1]
            out.append(f"| {k} | {v['as_of']} | {fmt(ld['change_pct'], 2)} | {fmt(ld['volume_vs_avg50'], 2)} | "
                       f"{fmt(v['down_up_volume_ratio_20d'], 2)} | {fmt(v['cmf20'], 2)} | {fmt(v['mfi14'], 0)} |")

    if "capitulation" in m:
        out.append("\n## Capitulation-like days and what followed\n")
        for k, c in m["capitulation"].items():
            out.append(f"**{k}** — rule: {c['rule']}; {len(c['episodes'])} episodes. Summary: " + "; ".join(
                f"{h}: up {fmt(s['up_pct'], 0)}%, median {fmt(s['median'])}% (n={s['n']})" for h, s in c["summary"].items()) + "\n")

    if "cot" in m:
        out.append("## CFTC positioning (managed money)\n")
        out.append("| market | report date | net contracts | net % of OI | COT index 3y | OI | OI 1y avg | short pctile 3y |")
        out.append("|---|---|---|---|---|---|---|---|")
        for k, c in m["cot"].items():
            out.append(f"| {k} | {c['report_date']} | {c['managed_money_net']:,} | {fmt(c['managed_money_net_pct_oi'])} | "
                       f"{fmt(c['cot_index_3y'], 0)} | {c['open_interest']:,} | {fmt(c['open_interest_avg_1y'], 0)} | "
                       f"{fmt(c['mm_short_pctile_3y'], 0)} |")

    if "advanced" in m:
        out.append("\n## Advanced indicators\n")
        out.append("| asset | %B | BB width pctile 1y | ATR % | ADX | +DI/-DI | Stoch K/D | StochRSI | Ichimoku | weekly RSI | vs 40w MA % |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for k, a in m["advanced"].items():
            b, t, x, st, ic, wk = a["bollinger"], a["atr"], a["adx"], a["stochastic"], a["ichimoku"], a["weekly"]
            out.append(f"| {k} | {fmt(b['percent_b'], 2)} | {fmt(b['bandwidth_pctile_1y'], 0)} | {fmt(t['atr_pct'], 2)} | "
                       f"{fmt(x['adx'], 0)} | {fmt(x['plus_di'], 0)}/{fmt(x['minus_di'], 0)} | {fmt(st['k'], 0)}/{fmt(st['d'], 0)} | "
                       f"{fmt(st['stoch_rsi'], 0)} | {ic['price_vs_cloud']} cloud, tenkan{'>' if ic['tenkan_above_kijun'] else '<'}kijun, "
                       f"future {ic['future_cloud']} | {fmt(wk['weekly_rsi14'], 0)} | {fmt(wk['vs_40w_ma_pct'])} |")
        out.append("\n### Fibonacci (main swing of the last 12 months)\n")
        out.append("| asset | swing | high (date) | low (date) | 23.6 | 38.2 | 50 | 61.8 | retraced |")
        out.append("|---|---|---|---|---|---|---|---|---|")
        for k, a in m["advanced"].items():
            f = a["fibonacci"]; lv = f["levels"]
            out.append(f"| {k} | {f['swing']} | {fmt(f['high'], 2)} ({f['high_date']}) | {fmt(f['low'], 2)} ({f['low_date']}) | "
                       f"{fmt(lv['0.236'], 2)} | {fmt(lv['0.382'], 2)} | {fmt(lv['0.500'], 2)} | {fmt(lv['0.618'], 2)} | {fmt(f['retraced_fraction'] * 100, 0)}% |")
        out.append("\n### RSI divergence (last two swing lows/highs in 60 sessions)\n")
        for k, a in m["advanced"].items():
            d = a["rsi_divergence"]
            out.append(f"- {k}: bullish={d.get('bullish')}, bearish={d.get('bearish')}; lows "
                       + ", ".join(f"{p['date']} close {fmt(p['close'], 2)} RSI {fmt(p['rsi'], 0)}" for p in d.get("lows", [])))
        out.append("\n### Anchored VWAP and volume profile (ETFs)\n")
        for k in ("GLD", "SLV"):
            a = m["advanced"][k]
            av, vp = a["anchored_vwap"], a["volume_profile"]
            out.append(f"- {k}: close {fmt(a['close'], 2)}; " + "; ".join(
                f"AVWAP {n} ({v['anchor']}) {fmt(v['vwap'], 2)} ({fmt(v['price_vs_vwap_pct'])}%)" for n, v in av.items())
                + f"; 6m volume profile POC {fmt(vp['poc'], 2)}, value area {fmt(vp['value_area_low'], 2)}–{fmt(vp['value_area_high'], 2)}")

    if "base_metals" in m:
        bm = m["base_metals"]
        out.append("\n## Base metals\n")
        out.append("| metal | last | as of | 1m % | 3m % | 1y % | vs SMA200 % | RSI14 | from ATH % | ADX | Ichimoku |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for k, t in bm["trend"].items():
            a = bm["advanced"][k]
            r = t["return_pct"]
            out.append(f"| {k} | {fmt(t['last'], 2)} | {t['as_of']} | {fmt(r['1m'])} | {fmt(r['3m'])} | {fmt(r['1y'])} | "
                       f"{fmt(t['vs_sma200_pct'])} | {fmt(t['rsi14'], 0)} | {fmt(t['from_ath_pct'])} | {fmt(a['adx']['adx'], 0)} | "
                       f"{a['ichimoku']['price_vs_cloud']} |")
        cg = bm["copper_gold_ratio"]
        out.append(f"\nCopper/gold ratio (x1000) {fmt(cg['now'], 3)} ({cg['as_of']}), percentile since 2000 "
                   f"{fmt(cg['percentile_since_2000'], 0)}, 3m {fmt(cg['change_3m_pct'])}%, 1y {fmt(cg['change_1y_pct'])}%, "
                   f"weekly corr with US10y change {fmt(cg['corr_weekly_with_us10y_change_3y'], 2)}.")
        if "cot_copper" in bm:
            c = bm["cot_copper"]
            out.append(f"\nCOT copper {c['report_date']}: managed money net {c['managed_money_net']:,} "
                       f"({fmt(c['managed_money_net_pct_oi'])}% of OI), COT index 3y {fmt(c['cot_index_3y'], 0)}.")
        for k, v in bm.get("volume", {}).items():
            ld = v["last_days"][-1]
            out.append(f"\n{k}: last day {fmt(ld['change_pct'], 2)}% on {fmt(ld['volume_vs_avg50'], 2)}x volume, "
                       f"down/up vol 20d {fmt(v['down_up_volume_ratio_20d'], 2)}, MFI {fmt(v['mfi14'], 0)}.")
    if "iran_equities" in m:
        out.append("\n## Iranian metal stocks and sector funds (adjusted prices)\n")
        out.append("Beta and R2: monthly log returns over up to 5 years against the metal (copper, or zinc for zinc stocks) in rial at the free-market dollar.\n")
        out.append("| ticker | category | 1m % | 3m % | 1y % | 1y % in USD | vs SMA200 % | RSI14 | beta metal (IRR) | R2 | net real 20d (bn toman) | buyer power 20d | value 20d (bn toman) |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for k, e in m["iran_equities"].items():
            t, b, mf = e["trend"], e["beta_metal_irr_monthly_5y"], e.get("money_flow_20d", {})
            r = t["return_pct"]
            out.append(f"| {k} | {e['category']} | {fmt(r['1m'])} | {fmt(r['3m'])} | {fmt(r['1y'])} | "
                       f"{fmt(e['usd_terms_return_pct']['1y'])} | {fmt(t['vs_sma200_pct'])} | {fmt(t['rsi14'], 0)} | "
                       f"{fmt(b.get('beta_metal_irr'), 2)} | {fmt(b.get('r2'), 2)} | {fmt(mf.get('net_real_bn_toman'))} | {fmt(mf.get('buyer_power'), 2)} | "
                       f"{fmt(e['avg_value_20d_bn_toman'])} |")
    if "iran_funds" in m:
        out.append("\n## Iranian commodity and silver funds\n")
        out.append("| ticker | named as | tracks | beta gold18 | beta silver999 | R2 | since | 1m % | 3m % | 1y % | premium to NAV % | value 20d (bn toman) | flag |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for k, f in sorted(m["iran_funds"].items(), key=lambda kv: -kv[1]["avg_value_20d_bn_toman"]):
            b, r = f["regression_1y"], f["return_pct"]
            out.append(f"| {k} | {f['category_by_name']} | {f['tracks']} | {fmt(b.get('beta_gold18'), 2)} | "
                       f"{fmt(b.get('beta_silver999'), 2)} | {fmt(b.get('r2'), 2)} | {f['first_date']} | {fmt(r['1m'])} | "
                       f"{fmt(r['3m'])} | {fmt(r['1y'])} | {fmt(f['premium_to_nav_pct'], 2)} | {fmt(f['avg_value_20d_bn_toman'])} | "
                       f"{f['flag'] or ''} |")

    if "macro" in m:
        mc = m["macro"]
        out.append(f"\n## Macro\n\nDXY {fmt(mc['dxy'], 2)} (1m {fmt(mc['dxy_1m_pct'])}%), US 10y {fmt(mc['us10y_pct'], 2)}% "
                   f"(1m {fmt(mc['us10y_1m_bp'], 0)} bp). 60-day correlation GLD vs DXY {fmt(mc['corr60d_gld_dxy'], 2)}, "
                   f"GLD vs 10y change {fmt(mc['corr60d_gld_us10y_change'], 2)}.\n")
    if m.get("errors"):
        out.append("\n## Errors\n")
        out.append("| metric | error |")
        out.append("|---|---|")
        for name, err in m["errors"].items():
            out.append(f"| {name} | {str(err).replace('|', '/')} |")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compute and save analysis metrics.")
    parser.add_argument("--db", type=Path, default=data.DB_PATH)
    parser.add_argument("--run-date", default=date.today().isoformat())
    parser.add_argument("--reports", type=Path, default=Path("reports"))
    args = parser.parse_args()

    conn = data.connect(args.db)
    sections, errors = run_metrics(Context(conn, load_assets()), load_config())
    metrics = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "units": data.TGJU, **sections}
    if errors:
        metrics["errors"] = errors
    out_dir = args.reports / args.run_date
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "metrics.md").write_text(to_markdown(metrics), encoding="utf-8")
    n = save_db(conn, args.run_date, metrics)
    conn.close()
    print(f"saved {out_dir}/metrics.json, metrics.md and {n} rows in analysis_metrics")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
