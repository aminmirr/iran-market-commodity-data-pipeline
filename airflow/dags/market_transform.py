"""Build the DuckDB warehouse after market_collect succeeds (triggered by the tgju_db asset).

load_warehouse copies the raw SQLite tables into DuckDB; dbt_build then runs every model and
data test. A failed dbt test fails the task, so a bad load never reaches the marts silently.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pendulum  # noqa: E402
from airflow.providers.standard.operators.python import PythonOperator  # noqa: E402
from airflow.sdk import DAG  # noqa: E402

from _common import DB_POOL, REPO_ROOT, TGJU_ASSET, TGJU_DB, TIMEZONE  # noqa: E402

WAREHOUSE_DB = REPO_ROOT / "data" / "warehouse.duckdb"
DBT_DIR = REPO_ROOT / "dbt"


def load_warehouse() -> dict:
    from pipeline import load_warehouse as lw

    return lw.load(TGJU_DB, WAREHOUSE_DB)


def dbt_build() -> None:
    dbt = Path(sys.executable).with_name("dbt")
    subprocess.run(
        [str(dbt), "build", "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)],
        cwd=DBT_DIR,
        env={"WAREHOUSE_PATH": str(WAREHOUSE_DB), "PATH": str(dbt.parent)},
        check=True,
    )


with DAG(
    dag_id="market_transform",
    schedule=[TGJU_ASSET],
    start_date=pendulum.datetime(2026, 11, 1, tz=TIMEZONE),
    catchup=False,
    max_active_runs=1,
    tags=["market", "dbt"],
) as dag:
    load = PythonOperator(task_id="load_warehouse", python_callable=load_warehouse, pool=DB_POOL)
    build = PythonOperator(task_id="dbt_build", python_callable=dbt_build)
    load >> build
