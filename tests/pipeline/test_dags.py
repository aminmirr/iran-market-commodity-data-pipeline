from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("airflow.sdk")  # bare "airflow" would match the repo-level airflow/ directory

from airflow.exceptions import AirflowFailException  # noqa: E402
from airflow.models import DagBag  # noqa: E402

DAG_FOLDER = Path(__file__).resolve().parents[2] / "airflow" / "dags"
COLLECTORS = ["collect_tgju", "collect_yahoo", "collect_cot", "collect_tsetmc"]


@pytest.fixture(scope="module")
def dagbag():
    return DagBag(dag_folder=str(DAG_FOLDER), include_examples=False)


def test_no_import_errors(dagbag):
    assert dagbag.import_errors == {}


def test_market_collect_settings(dagbag):
    dag = dagbag.dags["market_collect"]
    assert dag.catchup is False
    assert dag.max_active_runs == 1
    assert str(dag.timezone) == "Asia/Tehran"
    assert set(dag.task_ids) == {"preflight", *COLLECTORS, "quality_check", "publish", "backup"}


def test_market_collect_collectors(dagbag):
    dag = dagbag.dags["market_collect"]
    for tid in COLLECTORS:
        task = dag.get_task(tid)
        assert task.pool == "tgju_db"
        assert task.retries == 2
        assert task.upstream_task_ids == {"preflight"}
    for tid in ("preflight", "quality_check", "publish", "backup"):
        assert dag.get_task(tid).pool == "tgju_db"


def test_market_collect_downstream(dagbag):
    dag = dagbag.dags["market_collect"]
    quality = dag.get_task("quality_check")
    assert quality.upstream_task_ids == set(COLLECTORS)
    assert quality.trigger_rule == "all_done"
    assert list(quality.outlets) == []
    publish = dag.get_task("publish")
    assert publish.upstream_task_ids == set(COLLECTORS)
    assert publish.trigger_rule == "all_done"
    assert publish.pool == "tgju_db"
    assert [o.name for o in publish.outlets] == ["tgju_db"]
    backup = dag.get_task("backup")
    assert backup.upstream_task_ids == {"quality_check"}
    assert backup.trigger_rule == "all_done"


def test_market_analysis_triggered_by_asset(dagbag):
    dag = dagbag.dags["market_analysis"]
    assert "tgju_db" in repr(dag.timetable.asset_condition)
    assert set(dag.task_ids) == {"run_analysis"}


def test_market_transform_loads_then_builds(dagbag):
    dag = dagbag.dags["market_transform"]
    assert "tgju_db" in repr(dag.timetable.asset_condition)
    assert dag.get_task("load_warehouse").downstream_task_ids == {"dbt_build"}


def test_blocked_source_fails_without_retry(dagbag):
    from collectors.run_all import SourceResult
    task = dagbag.dags["market_collect"].get_task("collect_tgju")
    with mock.patch("collectors.run_all.run_source",
                    return_value=SourceResult("tgju", "blocked", 0, "403")):
        with pytest.raises(AirflowFailException):
            task.python_callable(*task.op_args)


def test_error_source_raises_runtime_error(dagbag):
    from collectors.run_all import SourceResult
    task = dagbag.dags["market_collect"].get_task("collect_yahoo")
    with mock.patch("collectors.run_all.run_source",
                    return_value=SourceResult("yahoo", "error", 0, "boom")):
        with pytest.raises(RuntimeError):
            task.python_callable(*task.op_args)


def test_ok_source_returns_rows(dagbag):
    from collectors.run_all import SourceResult
    task = dagbag.dags["market_collect"].get_task("collect_cot")
    with mock.patch("collectors.run_all.run_source",
                    return_value=SourceResult("cot", "ok", 5, "")):
        assert task.python_callable(*task.op_args) == 5


@pytest.mark.parametrize("tid", ["quality_check", "publish", "backup"])
def test_preflight_failure_stops_task(dagbag, tid):
    task = dagbag.dags["market_collect"].get_task(tid)
    with mock.patch("pipeline.checks.preflight", side_effect=RuntimeError("disk full")):
        with pytest.raises(RuntimeError, match="disk full"):
            task.python_callable(*task.op_args)


def test_publish_succeeds_when_preflight_passes(dagbag):
    task = dagbag.dags["market_collect"].get_task("publish")
    with mock.patch("pipeline.checks.preflight") as pre:
        task.python_callable(*task.op_args)
    pre.assert_called_once()


def test_backup_copies_the_market_db(dagbag):
    from _common import TGJU_DB

    task = dagbag.dags["market_collect"].get_task("backup")
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("pipeline.checks.backup", return_value=[]) as bk:
        task.python_callable(*task.op_args)
    assert bk.call_args.args[0] == [TGJU_DB]


def test_global_intraday_dag_is_separate_and_frequent(dagbag):
    dag = dagbag.dags["market_collect_global"]
    assert str(dag.timezone) == "Asia/Tehran"
    assert dag.catchup is False
    assert dag.max_active_runs == 1
    assert set(dag.task_ids) == {"collect_intraday"}
    assert dag.timetable.summary == "*/15 * * * *"
    assert dag.get_task("collect_intraday").pool == "tgju_db"


def test_global_intraday_dag_starts_on_the_planned_day(dagbag):
    dag = dagbag.dags["market_collect_global"]
    # Airflow keeps start_date in UTC; the planned day is the Tehran one.
    assert dag.start_date.in_timezone("Asia/Tehran").date().isoformat() == "2026-12-11"


def test_global_intraday_runs_preflight_before_sync(dagbag):
    from _common import TGJU_DB

    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    calls = []

    def record(name):
        return lambda *a, **k: calls.append((name, a[0])) or {"GC=F": {"15m": 3, "1h": 2}}

    with mock.patch("pipeline.checks.preflight", side_effect=record("preflight")), \
            mock.patch("collectors.global_intraday.sync", side_effect=record("sync")):
        task.python_callable()
    assert [c[0] for c in calls] == ["preflight", "sync"]
    # Both must act on the very database the other DAG writes, not merely the same path.
    assert calls[0][1] == TGJU_DB
    assert calls[1][1] == TGJU_DB


def test_global_intraday_task_is_bounded_by_a_timeout(dagbag):
    """The pool serialises writers but does not bound them: the timeout does.

    Five minutes is a third of the 15-minute cadence, so in a sustained outage the single
    `tgju_db` slot is free two thirds of the time and a `market_collect` task at 21:00
    waits at most 5 minutes.
    """
    from datetime import timedelta

    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    assert task.execution_timeout == timedelta(minutes=5)


def test_global_intraday_preflight_failure_stops_task(dagbag):
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    with mock.patch("pipeline.checks.preflight", side_effect=RuntimeError("disk full")), \
            mock.patch("collectors.global_intraday.sync") as sync:
        with pytest.raises(RuntimeError, match="disk full"):
            task.python_callable()
    sync.assert_not_called()


def test_global_intraday_one_broken_symbol_does_not_fail_the_run(dagbag, caplog):
    """A delisted or renamed ticker must not fail a run that happens 96 times a day."""
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    results = {"GC=F": {"15m": 4, "1h": 2}, "DELISTED=F": {"15m": None, "1h": None}}
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value=results), \
            caplog.at_level("ERROR"):
        assert task.python_callable() == results
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert any("DELISTED=F" in m for m in errors)
    assert not any("GC=F" in m for m in errors)


def test_global_intraday_every_symbol_failing_fails_the_run(dagbag):
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    results = {"GC=F": {"15m": None, "1h": None}, "SI=F": {"15m": None, "1h": None}}
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value=results):
        with pytest.raises(AirflowFailException):
            task.python_callable()


def test_global_intraday_no_symbols_fails_the_run(dagbag):
    """An empty Yahoo registry is not "every symbol failed": it is nothing to try."""
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value={}):
        with pytest.raises(AirflowFailException, match="no Yahoo symbols registered"):
            task.python_callable()


def test_global_intraday_all_zero_rows_still_passes(dagbag, caplog):
    """Every symbol answering with `0` stores nothing yet passes: only `None` is a failure.

    This is the one shape of "nothing was stored" that succeeds, so it is pinned on purpose:
    a `0` means the API answered and every bar was still forming or had a null close.
    """
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    results = {"GC=F": {"15m": 0, "1h": 0}, "SI=F": {"15m": 0, "1h": 0}}
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value=results), \
            caplog.at_level("WARNING"):
        assert task.python_callable() == results
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 4


def test_global_intraday_zero_rows_for_one_interval_only_warns(dagbag, caplog):
    """`0` means the API answered and every bar was filtered out: a warning, not a failure."""
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    results = {"GC=F": {"15m": 0, "1h": 5}}
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value=results), \
            caplog.at_level("WARNING"):
        assert task.python_callable() == results
    assert any(r.levelname == "WARNING" and "GC=F" in r.getMessage() and "15m" in r.getMessage()
               for r in caplog.records)
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_global_intraday_partial_interval_failure_does_not_fail_the_run(dagbag, caplog):
    """One interval of one symbol failing is logged, not fatal: the other interval stored."""
    task = dagbag.dags["market_collect_global"].get_task("collect_intraday")
    results = {"GC=F": {"15m": None, "1h": 3}}
    with mock.patch("pipeline.checks.preflight"), \
            mock.patch("collectors.global_intraday.sync", return_value=results), \
            caplog.at_level("ERROR"):
        assert task.python_callable() == results
    assert any(r.levelname == "ERROR" and "GC=F" in r.getMessage() and "15m" in r.getMessage()
               for r in caplog.records)
