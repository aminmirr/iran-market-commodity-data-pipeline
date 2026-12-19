# Iran market & commodity data pipeline

[![CI](https://github.com/aminmirr/iran-market-commodity-data-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/aminmirr/iran-market-commodity-data-pipeline/actions/workflows/ci.yml)

An ELT pipeline that collects daily prices for Iranian markets (gold, coins, currencies, Tehran Stock Exchange funds) and global commodities (gold, silver, copper, CFTC positioning), then models them with **dbt on DuckDB** into tested, documented marts. Orchestrated with **Airflow**.

![Architecture](docs/diagrams/architecture.png)

## Highlights

- **4 sources, 93 series** from one YAML asset registry ([`config/assets.yaml`](config/assets.yaml)); incremental, polite collectors using only the standard library.
- **dbt project** ([`dbt/`](dbt)): staging → intermediate → marts, 18 models, 52 data tests (grain, FKs, accepted values, custom generic + singular tests), one incremental fact table.
- **Airflow 3** DAGs: nightly collection with preflight, freshness checks and backups; a 15‑minute intraday feed; asset‑triggered transform and analysis.
- **CI** on every push: pytest, `dbt build` on sample data, Airflow DAG tests; dbt docs published to [GitHub Pages](https://aminmirr.github.io/iran-market-commodity-data-pipeline/).

![dbt layers](docs/diagrams/dbt-layers.png)

## Quickstart

Needs [uv](https://docs.astral.sh/uv/). Runs offline on synthetic data:

```bash
make setup      # install dependencies
make all        # sample data -> DuckDB -> dbt build -> pytest
```

Real data: `make collect` (TGJU and TSETMC answer only Iranian IPs), then `make warehouse dbt`.

## Marts

| model | grain | answers |
|---|---|---|
| `fct_daily_prices` | asset × day | close in IRR and USD, daily returns |
| `fct_domestic_premium` | asset × day | premium of Tehran gold/silver over world price |
| `fct_cot_positioning` | market × week | speculator net position and 3‑year z‑score |
| `fct_fund_nav_premium` | fund × day | ETF price vs NAV |
| `fct_retail_flows` | instrument × day | individual-investor net money flow |
| `mart_monthly_returns` | asset × month | monthly returns, native and USD |
| `dim_assets`, `dim_date` | | asset registry, calendar |

## Layout

```
collectors/   TGJU, Yahoo + CFTC, TSETMC, intraday     pipeline/  checks, SQLite -> DuckDB loader
dbt/          models, tests, macros                     airflow/   DAGs
analysis/     Python metrics report                     tests/     pytest suite
```

The sample data is generated (`scripts/make_sample_db.py`) and is not market data.
