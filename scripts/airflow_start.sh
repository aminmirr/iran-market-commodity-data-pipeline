#!/usr/bin/env bash
# Start Airflow standalone (UI at http://localhost:8080).
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"

export AIRFLOW_HOME="${AIRFLOW_HOME:-$HOME/airflow}"
export AIRFLOW__CORE__DAGS_FOLDER="$REPO/airflow/dags"
export AIRFLOW__CORE__LOAD_EXAMPLES=False
export AIRFLOW__CORE__DEFAULT_TIMEZONE=Asia/Tehran
export PYTHONPATH="$REPO"
export PATH="$REPO/.venv-airflow/bin:$PATH"

cd "$REPO"
exec airflow standalone
