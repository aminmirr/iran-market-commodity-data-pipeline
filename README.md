# Iran market & commodity data pipeline

[![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Airflow](https://img.shields.io/badge/Airflow-017CEE?style=flat-square&logo=apacheairflow&logoColor=white)](https://airflow.apache.org/)
[![dbt](https://img.shields.io/badge/dbt-FF694B?style=flat-square&logo=data:image/svg%2bxml;base64,PHN2ZyBmaWxsPSJ3aGl0ZSIgcm9sZT0iaW1nIiB2aWV3Qm94PSIwIDAgMjQgMjQiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+PHRpdGxlPmRidDwvdGl0bGU+PHBhdGggZD0iTTE3LjkwMDQgOS4zNzYzYTguMTQ4OCA4LjE0ODggMCAwIDAtMy4wNDIxLTMuMTIwNmwxLjc3MDguODM4NWExMC4yODc0IDEwLjI4NzQgMCAwIDEgMy43NCAzLjAwMDdsMy4yMzQtNS45Mjk1YTIuODU0NiAyLjg1NDYgMCAwIDAtLjA2MTEtMi45NjA0QzIyLjc1NjYuMDM3MSAyMS4yMTEyLS4zNDA5IDE5Ljk3NTQuMzMyN2wtNS44NzQ5IDMuMjEwMWE0LjM2MTIgNC4zNjEyIDAgMCAxLTQuMTc2MSAwTDQuMTc2OS40MDhhMi44NTQ1IDIuODU0NSAwIDAgMC0yLjk1OTIuMDYzMmMtMS4xNjczLjc4NTMtMS41NDUyIDIuMzMtLjg3MjMgMy41NjU1TDMuNTUgOS45MTA2YTQuMzYxMiA0LjM2MTIgMCAwIDEgMCA0LjE3NzJsLTMuMTI3MiA1Ljc0M2EyLjg2IDIuODYgMCAwIDAgLjA4NSAyLjk5NzRjLjc5NCAxLjE0MzggMi4zMjI1IDEuNTA1NCAzLjU0NDguODM4NWw2LjA1ODEtMy4zMDQ5YTEwLjI4NzcgMTAuMjg3NyAwIDAgMS0zLjAwNTEtMy43NDU0bC0uODM3NC0xLjc3MDhhOC4xNDggOC4xNDggMCAwIDAgMy4xMjA2IDMuMDQyMWwxMC41ODMyIDUuNzc5YzEuMjIxMy42NjYgMi43NDgxLjMwNTUgMy41NDI2LS44MzYzYTIuODY5OSAyLjg2OTkgMCAwIDAgLjA3OTYtMy4wMDE4TDE3LjkwMDQgOS4zNzYzem0zLjM4MDEtNy43MzUxYy42MDIyIDAgMS4wOTA0LjQ4ODIgMS4wOTA0IDEuMDkwNHMtLjQ4ODIgMS4wOTA0LTEuMDkwNCAxLjA5MDQtMS4wOTA0LS40ODgyLTEuMDkwNC0xLjA5MDQuNDg4Mi0xLjA5MDQgMS4wOTA0LTEuMDkwNHpNMi43NDQyIDMuODIyYy0uNjAyMiAwLTEuMDkwNC0uNDg4Mi0xLjA5MDQtMS4wOTA0cy40ODgyLTEuMDkwNCAxLjA5MDQtMS4wOTA0IDEuMDkwNC40ODgyIDEuMDkwNCAxLjA5MDRTMy4zNDY0IDMuODIyIDIuNzQ0MiAzLjgyMnptMCAxOC41MzYzYy0uNjAyMiAwLTEuMDkwNC0uNDg4Mi0xLjA5MDQtMS4wOTA0IDAtLjYwMjIuNDg4Mi0xLjA5MDQgMS4wOTA0LTEuMDkwNHMxLjA5MDQuNDg4MiAxLjA5MDQgMS4wOTA0YzAgLjYwMjItLjQ4ODIgMS4wOTA0LTEuMDkwNCAxLjA5MDR6bTEwLjM1ODUtMTEuNDQ4OWMtMS4yMDA4LS4wMDM1LTIuMTc3Ljk2NzItMi4xODA1IDIuMTY3OWEyLjE3MzggMi4xNzM4IDAgMCAwIC43MDUyIDEuNjA5MWMtMS40ODcyLS4yMDkxLTIuNTIzNC0xLjU4NDMtMi4zMTQyLTMuMDcxNi4yMDkxLTEuNDg3MiAxLjU4NDMtMi41MjM0IDMuMDcxNi0yLjMxNDJhMi43MTk0IDIuNzE5NCAwIDAgMSAyLjMxNDIgMi4zMTQyIDIuMTYyMyAyLjE2MjMgMCAwIDAtMS41OTYzLS43MDU0em04LjE3NzggMTEuNDQ4OWMtLjYwMjIgMC0xLjA5MDQtLjQ4ODItMS4wOTA0LTEuMDkwNCAwLS42MDIyLjQ4ODItMS4wOTA0IDEuMDkwNC0xLjA5MDRzMS4wOTA0LjQ4ODIgMS4wOTA0IDEuMDkwNGMwIC42MDIyLS40ODgyIDEuMDkwNC0xLjA5MDQgMS4wOTA0eiIvPjwvc3ZnPg==)](https://www.getdbt.com/)
[![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?style=flat-square&logo=duckdb&logoColor=black)](https://duckdb.org/)
[![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://sqlite.org/)
[![pandas](https://img.shields.io/badge/pandas-150458?style=flat-square&logo=pandas&logoColor=white)](https://pandas.pydata.org/)
[![uv](https://img.shields.io/badge/uv-DE5FE9?style=flat-square&logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?style=flat-square&logo=githubactions&logoColor=white)](https://github.com/features/actions)

[![CI](https://github.com/aminmirr/iran-market-commodity-data-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/aminmirr/iran-market-commodity-data-pipeline/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/aminmirr/iran-market-commodity-data-pipeline?label=release&style=flat-square)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

Daily and intraday price history for Iranian markets (free-market currencies, gold and coins, Tehran Stock Exchange funds and metal stocks) and global commodities (gold, silver, copper, the dollar index, CFTC positioning), collected into one database and modelled into analysis-ready tables.

![Architecture](docs/diagrams/architecture.png)

## Features

- **Sources:** TGJU, TSETMC, Yahoo Finance and CFTC Commitments of Traders: 93 series, all declared in one registry, [`config/assets.yaml`](config/assets.yaml).
- **Incremental collection:** only missing bars are fetched, requests are spaced out, and a bar is stored only after its session has closed.
- **Warehouse:** dbt models on DuckDB turn the raw tables into facts and dimensions, with Rial prices converted to USD at the free-market rate. Every build runs the data tests.
- **Scheduling:** Airflow DAGs collect nightly and every 15 minutes, check freshness, back up the database and rebuild the warehouse.
- **Offline mode:** a synthetic sample database lets everything run without network access.

## Getting started

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/aminmirr/iran-market-commodity-data-pipeline.git
cd iran-market-commodity-data-pipeline
make setup        # install dependencies
make all          # sample data -> DuckDB -> dbt build -> tests
```

With real data:

```bash
make collect      # fetch every source (TGJU and TSETMC respond only to Iranian IP addresses)
make warehouse    # copy the raw tables into data/warehouse.duckdb
make dbt          # build and test the models
make analysis     # write a metrics report to reports/<date>/
```

To schedule it, install Airflow with `scripts/airflow_setup.sh` and start it with `scripts/airflow_start.sh`.

## Data model

![dbt layers](docs/diagrams/dbt-layers.png)

| table | grain | contents |
|---|---|---|
| `fct_daily_prices` | asset × day | OHLC in native currency and USD, daily returns |
| `fct_domestic_premium` | asset × day | premium of Tehran gold and silver over the converted world price |
| `fct_cot_positioning` | market × week | managed-money net position, weekly change, 3-year z-score |
| `fct_fund_nav_premium` | fund × day | exchange price vs. NAV |
| `fct_retail_flows` | instrument × day | individual-investor net money flow and buyer power |
| `mart_monthly_returns` | asset × month | month-end close and monthly return |
| `dim_assets`, `dim_date` | | asset registry, calendar |

Model and column documentation: [dbt docs](https://aminmirr.github.io/iran-market-commodity-data-pipeline/).

## Adding an asset

Add an entry to `config/assets.yaml`:

```yaml
- id: price_cad
  name_fa: دلار کانادا
  source: tgju          # tgju | yahoo | tsetmc | cot
  symbol: 'price_cad'
  unit: IRR
  groups: [domestic]
```

The next collector run backfills its history, and the warehouse picks it up on the next build.

## Project layout

```
collectors/   one module per source, plus run_all
pipeline/     freshness checks, backups, SQLite -> DuckDB loader
dbt/          staging, intermediate and marts models, tests, macros
airflow/      DAGs
analysis/     metrics report
config/       asset registry, metric settings
scripts/      sample data, Airflow setup, diagnostics
```

## Development

```bash
make test                                   # pytest
cd dbt && uv run dbt build --profiles-dir . # models and data tests
```

Changes are listed in [CHANGELOG.md](CHANGELOG.md). Versions follow [Semantic Versioning](https://semver.org/).

## License

[MIT](LICENSE). Market data belongs to its providers. The sample database is synthetic.
