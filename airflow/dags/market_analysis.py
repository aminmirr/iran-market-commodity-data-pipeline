"""Run the analysis after market_collect succeeds (triggered by the tgju_db asset)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pendulum  # noqa: E402
from airflow.providers.standard.operators.python import PythonOperator  # noqa: E402
from airflow.sdk import DAG  # noqa: E402

from _common import DB_POOL, REPO_ROOT, TGJU_ASSET, TGJU_DB, TIMEZONE, tehran_today  # noqa: E402


def run_analysis() -> None:
    import subprocess

    # Asset-triggered runs have no logical date, so the run date is computed here.
    run_date = tehran_today().isoformat()
    subprocess.run(
        [sys.executable, "-m", "analysis.run", "--db", str(TGJU_DB), "--run-date", run_date],
        cwd=REPO_ROOT,
        check=True,
    )


with DAG(
    dag_id="market_analysis",
    schedule=[TGJU_ASSET],
    start_date=pendulum.datetime(2026, 11, 1, tz=TIMEZONE),
    catchup=False,
    max_active_runs=1,
    tags=["market"],
) as dag:
    PythonOperator(task_id="run_analysis", python_callable=run_analysis, pool=DB_POOL)
