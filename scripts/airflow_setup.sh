#!/usr/bin/env bash
# One-time Airflow install for this repo (macOS/Linux, bash 3.2 compatible).
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

AIRFLOW_VERSION="${AIRFLOW_VERSION:-3.1.8}"
PYTHON_VERSION="3.12"
MIN_FREE_GB=5
export AIRFLOW_HOME="${AIRFLOW_HOME:-$HOME/airflow}"

command -v uv >/dev/null 2>&1 || { echo "ERROR: uv not found. Install it first (https://docs.astral.sh/uv/)." >&2; exit 1; }
command -v sqlite3 >/dev/null 2>&1 || { echo "ERROR: sqlite3 not found. Install it first ." >&2; exit 1; }

free_kb="$(df -k "$REPO" | awk 'NR==2 {print $4}')"
free_gb=$((free_kb / 1024 / 1024))
if [ "$free_gb" -lt "$MIN_FREE_GB" ]; then
  echo "ERROR: only ${free_gb} GB free, need at least ${MIN_FREE_GB} GB. Free some disk space first." >&2
  exit 1
fi

uv venv --allow-existing .venv-airflow --python "$PYTHON_VERSION"
uv pip install --python .venv-airflow/bin/python \
  "apache-airflow==${AIRFLOW_VERSION}" \
  --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt" \
  -r pyproject.toml --extra analysis

export PATH="$REPO/.venv-airflow/bin:$PATH"
export AIRFLOW__CORE__DAGS_FOLDER="$REPO/airflow/dags"
export AIRFLOW__CORE__LOAD_EXAMPLES=False
export AIRFLOW__CORE__DEFAULT_TIMEZONE=Asia/Tehran
export PYTHONPATH="$REPO"

mkdir -p "$AIRFLOW_HOME/logs" "$REPO/data"
airflow db migrate
airflow pools set tgju_db 1 "tgju.db writer"
sqlite3 data/tgju.db "PRAGMA journal_mode=WAL;"

echo "Airflow $(airflow version) installed. Start it with scripts/airflow_start.sh"
