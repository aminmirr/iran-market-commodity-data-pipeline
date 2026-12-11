"""Every 15 minutes: preflight -> global intraday bars (15m and 1h) into tgju.db.

The global intraday feed has its own DAG because it runs on a different clock from the
nightly Iranian collection: Yahoo bars are wanted every 15 minutes, while `market_collect`
runs once at 21:00 Tehran. Keeping them apart means a slow or blocked Yahoo run cannot
delay the nightly sources, and a failed nightly run does not leave the intraday table
empty for a day.
"""
from __future__ import annotations

import logging
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pendulum  # noqa: E402
from airflow.exceptions import AirflowFailException  # noqa: E402
from airflow.providers.standard.operators.python import PythonOperator  # noqa: E402
from airflow.sdk import DAG  # noqa: E402

from _common import DB_POOL, TGJU_DB, TIMEZONE  # noqa: E402

log = logging.getLogger(__name__)


def collect_intraday() -> dict:
    """Store both intraday intervals for every registered Yahoo symbol.

    Returns `{symbol: {interval: rows}}` as `global_intraday.sync` reports it.

    A count of `None` means the fetch raised; a count of `0` means the API answered and
    every bar was filtered out (still forming, or a null close). The two are not the same:
    `0` is logged as a warning and never fails the run, because an interval with no closed
    bars yet is normal right after the market opens.

    This task runs 96 times a day, so a single delisted or renamed ticker must not fail
    every run and hide a real outage. Each symbol whose intervals all came back `None` is
    logged with `log.error` and the run continues; `AirflowFailException` is raised only
    when every symbol failed, or when no Yahoo symbol is registered at all.
    """
    from collectors import global_intraday
    from pipeline import checks

    checks.preflight(TGJU_DB)
    results = global_intraday.sync(TGJU_DB)
    # No `Blocked` branch here, unlike `market_collect.collect`: `global_intraday` returns no
    # `SourceResult` and cannot report `blocked`, and `sync` already turns a per-symbol
    # exception into `None` counts, so there is nothing left for this task to catch.

    if not results:  # nothing was even attempted; that is an empty registry, not a failure
        raise AirflowFailException("no Yahoo symbols registered")

    failed = []
    for symbol, counts in results.items():
        for interval, n in counts.items():
            if n is None:
                log.error("%s %s: fetch failed, nothing stored", symbol, interval)
            elif n == 0:
                log.warning("%s %s: no bars to store", symbol, interval)
        if all(n is None for n in counts.values()):
            failed.append(symbol)

    if failed:
        log.error("%d of %d symbols failed: %s", len(failed), len(results), ", ".join(failed))
    if len(failed) == len(results):
        raise AirflowFailException(
            f"no intraday bars stored: every symbol failed ({len(results)} symbol(s) tried)")

    # `INSERT OR REPLACE` rewrites the whole requested window on every run, so this is rows
    # written, not rows new to the table. The window is the short one on a frequent run and
    # the full one on the catch-up run (`global_intraday.sync_symbol` picks it).
    written = sum(n for counts in results.values() for n in counts.values() if n)
    log.info("%d rows written for %d symbols", written, len(results))
    return results


# `market_collect_global` and `market_collect` both write data/tgju.db. They share the
# `tgju_db` pool, which has one slot, so the pool is what serialises the two writers: a run
# of this DAG waits for a `market_collect` task holding the slot, and vice versa. That is
# why the pool must not be widened.
with DAG(
    dag_id="market_collect_global",
    schedule="*/15 * * * *",
    start_date=pendulum.datetime(2026, 12, 11, tz=TIMEZONE),
    catchup=False,
    max_active_runs=1,
    tags=["market"],
) as dag:
    # No retries: the next run is 15 minutes away, so a retry would only delay a fresh
    # fetch with a stale one. The timeout is what bounds how long this task can hold the
    # pool's only slot: `global_.http_get` (collectors/global_.py:106-128) retries 4 times
    # with a 60 s timeout and up to 10/20/40 s of backoff, so one interval can take ~310 s,
    # and a total Yahoo outage across every symbol would run for over an hour and push
    # `market_collect` off 21:00. Five minutes is a third of the 15-minute cadence, so even
    # a sustained outage leaves the single `tgju_db` slot free two thirds of the time and a
    # `market_collect` task at 21:00 waits at most 5 minutes rather than 10.
    PythonOperator(
        task_id="collect_intraday",
        python_callable=collect_intraday,
        pool=DB_POOL,
        execution_timeout=timedelta(minutes=5),
    )
