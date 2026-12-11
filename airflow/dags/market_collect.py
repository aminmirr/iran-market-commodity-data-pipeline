"""Nightly collection: preflight -> collectors -> (publish | quality check -> backup)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pendulum  # noqa: E402
from airflow.exceptions import AirflowFailException  # noqa: E402
from airflow.providers.standard.operators.python import PythonOperator  # noqa: E402
from airflow.sdk import DAG  # noqa: E402

from _common import (  # noqa: E402
    BACKUP_DIR, DB_POOL, TGJU_ASSET, TGJU_DB, TIMEZONE, tehran_today,
)

SOURCES = ["tgju", "yahoo", "cot", "tsetmc"]


def run_preflight() -> None:
    from pipeline import checks

    checks.preflight(TGJU_DB)


def collect(source: str) -> int:
    from collectors import run_all

    result = run_all.run_source(source, TGJU_DB)
    if result.status == "blocked":
        raise AirflowFailException(f"{source} blocked: {result.message}")
    if result.status == "error":
        raise RuntimeError(f"{source} failed: {result.message}")
    return result.rows


def quality_check() -> None:
    import sqlite3

    from common.assets import load_assets
    from pipeline import checks

    checks.preflight(TGJU_DB)
    conn = sqlite3.connect(TGJU_DB)
    try:
        rows = checks.freshness(conn, load_assets(), tehran_today())
        checks.record_freshness(conn, rows, datetime.now().isoformat(timespec="seconds"))
    finally:
        conn.close()
    stale = [r["asset_id"] for r in rows if not r["ok"]]
    if stale:
        raise RuntimeError(f"{len(stale)} stale assets: {', '.join(stale)}")


def publish() -> None:
    """Announce a readable tgju.db to downstream DAGs; fails if preflight does."""
    from pipeline import checks

    checks.preflight(TGJU_DB)


def backup() -> list[str]:
    from pipeline import checks

    checks.preflight(TGJU_DB)
    written = checks.backup([TGJU_DB], BACKUP_DIR, tehran_today(), keep=7)
    return [str(p) for p in written]


with DAG(
    dag_id="market_collect",
    schedule="0 21 * * *",
    start_date=pendulum.datetime(2026, 11, 1, tz=TIMEZONE),
    catchup=False,
    max_active_runs=1,
    tags=["market"],
) as dag:
    preflight = PythonOperator(task_id="preflight", python_callable=run_preflight, pool=DB_POOL)

    collectors = [
        PythonOperator(
            task_id=f"collect_{source}",
            python_callable=collect,
            op_args=[source],
            pool=DB_POOL,
            retries=2,
            retry_delay=timedelta(minutes=10),
        )
        for source in SOURCES
    ]

    quality = PythonOperator(
        task_id="quality_check",
        python_callable=quality_check,
        pool=DB_POOL,
        trigger_rule="all_done",
    )

    publish_task = PythonOperator(
        task_id="publish",
        python_callable=publish,
        pool=DB_POOL,
        trigger_rule="all_done",
        outlets=[TGJU_ASSET],
    )

    backup_task = PythonOperator(
        task_id="backup",
        python_callable=backup,
        pool=DB_POOL,
        trigger_rule="all_done",
    )

    preflight >> collectors
collectors >> publish_task
collectors >> quality >> backup_task
