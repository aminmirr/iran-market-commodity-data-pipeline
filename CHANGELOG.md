# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.9.0] - 2026-12-19

First public release.

### Added
- Collectors for TGJU, TSETMC, Yahoo Finance (daily and 15m/1h intraday) and CFTC Commitments of Traders, driven by the asset registry in `config/assets.yaml`.
- SQLite landing database with freshness checks and rotating backups.
- Loader that copies the raw tables into DuckDB.
- dbt project: staging, intermediate and marts layers, with generic and singular data tests and an incremental daily price fact.
- Airflow DAGs for nightly collection, intraday collection, warehouse builds and analysis.
- Python metrics report (`python -m analysis.run`).
- Synthetic sample database for running without network access.
- CI: pytest, dbt build and Airflow DAG tests; dbt docs published to GitHub Pages.

[Unreleased]: https://github.com/aminmirr/iran-market-commodity-data-pipeline/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/aminmirr/iran-market-commodity-data-pipeline/releases/tag/v0.9.0
