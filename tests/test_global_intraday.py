import json
import sqlite3
import time

import pytest

from collectors import global_intraday as intraday


def conn_count(path):
    """How many `global_bars` tables the database file holds (0 or 1)."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='global_bars'"
        ).fetchone()[0]
    finally:
        conn.close()


def test_open_db_creates_the_bars_table(tmp_path):
    conn = intraday.open_db(tmp_path / "t.db")
    cols = {r[1]: r[2] for r in conn.execute("PRAGMA table_info(global_bars)")}
    assert cols == {"symbol": "TEXT", "interval": "TEXT", "ts": "INTEGER", "open": "REAL",
                   "high": "REAL", "low": "REAL", "close": "REAL", "volume": "INTEGER",
                   "fetched_at": "INTEGER"}
    pk = [r[1] for r in conn.execute("PRAGMA table_info(global_bars)") if r[5]]
    assert pk == ["symbol", "interval", "ts"]


def test_open_db_is_idempotent(tmp_path):
    intraday.open_db(tmp_path / "t.db")
    intraday.open_db(tmp_path / "t.db")  # must not raise or duplicate the table
    n = conn_count(tmp_path / "t.db")
    assert n == 1


def capture_url(monkeypatch, interval, lookback=None):
    """Run `fetch_bars` with `http_get` mocked and return the URL it asked for."""
    seen = {}
    def fake_get(url, retries=4):
        seen["url"] = url
        return json.dumps({"chart": {"result": [{"meta": {"exchangeTimezoneName": "America/New_York"},
                                                 "timestamp": [], "indicators": {"quote": [{"close": []}]}}]}}).encode()
    monkeypatch.setattr(intraday.global_, "http_get", fake_get)
    intraday.fetch_bars("GC=F", interval, now=1_800_000_000, lookback=lookback)
    return seen["url"]


def window_width(url):
    """`period2 - period1` of a chart URL, in seconds."""
    p1 = int(url.split("period1=")[1].split("&")[0])
    p2 = int(url.split("period2=")[1].split("&")[0])
    return p2 - p1


def test_fetch_15m_window_is_inside_the_limit(monkeypatch):
    """Yahoo answers HTTP 422 to a 15m window that reaches the 60-day limit, so the
    window must sit strictly inside it. Asserting the property, not the literal, is what
    lets this test catch a window the live API rejects."""
    url = capture_url(monkeypatch, "15m")
    assert "interval=15m" in url
    assert "period2=1800000000" in url
    assert 0 < window_width(url) < 60 * 86400
    assert window_width(url) > 59 * 86400


def test_fetch_1h_window_is_inside_the_limit(monkeypatch):
    """Same property for 1h, against the 730-day limit."""
    url = capture_url(monkeypatch, "1h")
    assert "interval=1h" in url
    assert "period2=1800000000" in url
    assert 0 < window_width(url) < 730 * 86400
    assert window_width(url) > 729 * 86400


def test_fetch_bars_honours_an_explicit_lookback(monkeypatch):
    """A caller that asks for a short window gets exactly that width, and never a window
    that reaches Yahoo's limit: the frequent run must not pull the full 730 days."""
    url = capture_url(monkeypatch, "1h", lookback=2 * 86400)
    assert window_width(url) == 2 * 86400
    assert 0 < window_width(url) < 730 * 86400


def test_fetch_bars_clamps_a_lookback_beyond_the_limit(monkeypatch):
    """No explicit `lookback` may reach the limit exactly, however large it is."""
    url = capture_url(monkeypatch, "15m", lookback=10 * 60 * 86400)
    assert 0 < window_width(url) < 60 * 86400


def test_build_bars_skips_a_bar_that_is_still_forming():
    ts = 1_800_000_000
    res = {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": [ts, ts + 900],
           "indicators": {"quote": [{"open": [1.0, 2.0], "high": [1.5, 2.5], "low": [0.5, 1.5],
                                    "close": [1.2, 2.2], "volume": [10, 20]}]}}
    # `now` is 10 seconds after the second bar starts: it is still forming.
    rows = intraday.build_bars(res, "GC=F", "15m", now=ts + 910)
    assert [r[2] for r in rows] == [ts]


def test_build_bars_skips_null_close():
    ts = 1_800_000_000
    res = {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": [ts, ts + 900],
           "indicators": {"quote": [{"open": [1.0, None], "high": [1.5, None], "low": [0.5, None],
                                    "close": [1.2, None], "volume": [10, None]}]}}
    rows = intraday.build_bars(res, "GC=F", "15m", now=ts + 1800)
    assert len(rows) == 1 and rows[0][2] == ts


def test_build_bars_row_shape():
    ts = 1_800_000_000
    res = {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": [ts],
           "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                    "close": [1.2], "volume": [10]}]}}
    rows = intraday.build_bars(res, "GC=F", "15m", now=ts + 900)
    assert rows == [("GC=F", "15m", ts, 1.0, 1.5, 0.5, 1.2, 10, None)]


def test_build_bars_returns_empty_for_a_null_result():
    """`{"result": [null]}` reaches `build_bars` as None; it must not raise."""
    assert intraday.build_bars(None, "GC=F", "15m") == []


def test_build_bars_keeps_bars_when_volume_is_missing():
    """A missing `volume` array means unknown volume, not "drop every bar"."""
    ts = 1_800_000_000
    res = {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": [ts],
           "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                    "close": [1.2]}]}}
    rows = intraday.build_bars(res, "GC=F", "15m", now=ts + 900)
    assert rows == [("GC=F", "15m", ts, 1.0, 1.5, 0.5, 1.2, None, None)]


# ------------------------------------------------------- storing bars (Task 3)

def _one_bar_payload(ts=None, close=1.2):
    """A chart-API result element holding exactly one complete bar.

    `ts` defaults to two hours ago on the real clock, so a caller that leaves `now` at
    its default (as `main` does) still gets a bar whose close time has passed.
    """
    ts = int(time.time()) - 7200 if ts is None else ts
    return {"meta": {}, "timestamp": [ts],
            "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                      "close": [close], "volume": [10]}]}}


def test_sync_symbol_writes_both_intervals(tmp_path, monkeypatch):
    conn = intraday.open_db(tmp_path / "t.db")
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        ts = 1_800_000_000
        return {"meta": {}, "timestamp": [ts],
                "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                          "close": [1.2], "volume": [10]}]}}
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    out = intraday.sync_symbol(conn, "GC=F", now=1_800_000_000 + 3600)
    assert out == {"15m": 1, "1h": 1}
    assert conn.execute("SELECT COUNT(*) FROM global_bars").fetchone()[0] == 2


def test_sync_symbol_does_not_duplicate_on_rerun(tmp_path, monkeypatch):
    conn = intraday.open_db(tmp_path / "t.db")
    ts = 1_800_000_000
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        return {"meta": {}, "timestamp": [ts],
                "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                          "close": [1.2], "volume": [10]}]}}
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    intraday.sync_symbol(conn, "GC=F", now=ts + 3600)
    intraday.sync_symbol(conn, "GC=F", now=ts + 3600)
    assert conn.execute("SELECT COUNT(*) FROM global_bars").fetchone()[0] == 2


def test_sync_symbol_corrects_a_revised_bar(tmp_path, monkeypatch):
    conn = intraday.open_db(tmp_path / "t.db")
    ts = 1_800_000_000
    closes = [1.2]
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        return {"meta": {}, "timestamp": [ts],
                "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                          "close": list(closes), "volume": [10]}]}}
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    intraday.sync_symbol(conn, "GC=F", now=ts + 3600)
    closes[0] = 1.3  # Yahoo revised the bar
    intraday.sync_symbol(conn, "GC=F", now=ts + 3600)
    assert conn.execute("SELECT DISTINCT close FROM global_bars").fetchall() == [(1.3,)]


def test_one_failing_interval_does_not_stop_the_other(tmp_path, monkeypatch):
    conn = intraday.open_db(tmp_path / "t.db")
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        if interval == "1h":
            raise OSError("network down")
        ts = 1_800_000_000
        return {"meta": {}, "timestamp": [ts],
                "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                          "close": [1.2], "volume": [10]}]}}
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    out = intraday.sync_symbol(conn, "GC=F", now=1_800_000_000 + 3600)
    assert out == {"15m": 1, "1h": None}


def test_sync_keeps_going_when_one_symbol_fails(tmp_path, monkeypatch):
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        if symbol == "SI=F":
            raise OSError("network down")
        ts = 1_800_000_000
        return {"meta": {}, "timestamp": [ts],
                "indicators": {"quote": [{"open": [1.0], "high": [1.5], "low": [0.5],
                                          "close": [1.2], "volume": [10]}]}}
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    monkeypatch.setattr(intraday, "polite_sleep", lambda: None)
    out = intraday.sync(tmp_path / "t.db", ["GC=F", "SI=F"], now=1_800_000_000 + 3600)
    assert out["GC=F"] == {"15m": 1, "1h": 1}
    assert out["SI=F"] == {"15m": None, "1h": None}


def test_empty_timestamp_list_is_not_an_error(tmp_path, monkeypatch):
    conn = intraday.open_db(tmp_path / "t.db")
    monkeypatch.setattr(intraday, "fetch_bars",
                        lambda symbol, interval, *, now=None, lookback=None: {"meta": {}, "timestamp": [],
                                                               "indicators": {"quote": [{"close": []}]}})
    assert intraday.sync_symbol(conn, "GC=F", now=1_800_000_000) == {"15m": 0, "1h": 0}


# --------------------------------------------- controller rulings for Task 3

def test_open_db_sets_a_busy_timeout(tmp_path):
    """The DAG writes every 15 minutes against a file other readers hold open, so the
    writer must wait for the lock instead of failing on it."""
    conn = intraday.open_db(tmp_path / "t.db")
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000


def test_open_db_closes_the_connection_when_the_schema_fails(tmp_path, monkeypatch):
    """A connection left open on a database whose schema is not in place keeps a lock on
    the file; the failure must not leak it."""
    monkeypatch.setattr(intraday, "SCHEMA", "CREATE TABLE (")  # invalid SQL
    made = []
    real_connect = sqlite3.connect
    def fake_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        made.append(conn)
        return conn
    monkeypatch.setattr(intraday.sqlite3, "connect", fake_connect)
    with pytest.raises(sqlite3.Error):
        intraday.open_db(tmp_path / "t.db")
    assert made, "open_db never connected"
    with pytest.raises(sqlite3.ProgrammingError):
        made[0].execute("SELECT 1")  # a closed connection refuses to work


def test_sync_symbol_stores_an_integer_fetched_at(tmp_path, monkeypatch):
    """`fetched_at` is a UTC epoch second in an INTEGER column, not a formatted string."""
    conn = intraday.open_db(tmp_path / "t.db")
    ts = 1_800_000_000
    monkeypatch.setattr(intraday, "fetch_bars",
                        lambda symbol, interval, *, now=None, lookback=None: _one_bar_payload(ts))
    intraday.sync_symbol(conn, "GC=F", now=ts + 3600)
    rows = conn.execute(
        "SELECT interval, ts, fetched_at FROM global_bars ORDER BY interval").fetchall()
    assert [r[0] for r in rows] == ["15m", "1h"]
    assert [r[1] for r in rows] == [ts, ts]
    for _interval, _ts, fetched_at in rows:
        assert isinstance(fetched_at, int)
        assert abs(fetched_at - time.time()) < 300  # stored now, not on the simulated clock


def test_sync_closes_the_connection_when_a_symbol_raises(tmp_path, monkeypatch):
    """`sync` owns the connection, so it must close it on every path, including the one
    where a symbol raises something `sync_symbol` itself did not catch."""
    made = []
    real_open = intraday.open_db
    def fake_open(path):
        conn = real_open(path)
        made.append(conn)
        return conn
    def fake_sync_symbol(conn, symbol, *, now=None, intervals=None):
        if symbol == "SI=F":
            raise sqlite3.OperationalError("database is locked")
        return {"15m": 1, "1h": 1}
    monkeypatch.setattr(intraday, "open_db", fake_open)
    monkeypatch.setattr(intraday, "sync_symbol", fake_sync_symbol)
    monkeypatch.setattr(intraday, "polite_sleep", lambda: None)
    out = intraday.sync(tmp_path / "t.db", ["GC=F", "SI=F"])
    assert out == {"GC=F": {"15m": 1, "1h": 1}, "SI=F": {"15m": None, "1h": None}}
    assert len(made) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        made[0].execute("SELECT 1")  # the connection was closed even though a symbol raised


# ------------------------------------------- the short window for frequent runs

def _recording_fetch(monkeypatch, ts=None):
    """Replace `fetch_bars` with one that records the `lookback` it was asked for."""
    seen = {}
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        seen[interval] = lookback
        return _one_bar_payload(ts)
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    return seen


def test_sync_symbol_uses_the_full_window_when_the_table_is_empty(tmp_path, monkeypatch):
    """No stored bar for that symbol and interval means the first run: catch up fully."""
    conn = intraday.open_db(tmp_path / "t.db")
    seen = _recording_fetch(monkeypatch)
    intraday.sync_symbol(conn, "GC=F", now=1_800_000_000)
    assert seen == {"15m": None, "1h": None}


def test_sync_symbol_uses_the_short_window_when_the_newest_bar_is_recent(tmp_path, monkeypatch):
    """A frequent run only needs the new bars: one day for 15m, two days for 1h."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    for interval, ts in (("15m", now - 900), ("1h", now - 3600)):
        conn.execute("INSERT INTO global_bars (symbol, interval, ts, fetched_at) "
                     "VALUES (?, ?, ?, ?)", ("GC=F", interval, ts, now))
        # The day's full pass already ran, so today's runs stay on the short window.
        intraday.record_full_pass(conn, "GC=F", interval, now)
    conn.commit()
    seen = _recording_fetch(monkeypatch, ts=now - 900)
    intraday.sync_symbol(conn, "GC=F", now=now)
    assert seen == {"15m": 86400, "1h": 2 * 86400}


def test_sync_symbol_uses_the_full_window_when_the_newest_bar_is_stale(tmp_path, monkeypatch):
    """A gap wider than the short window must not lose the bars inside the gap."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    for interval, ts in (("15m", now - 3 * 86400), ("1h", now - 5 * 86400)):
        conn.execute("INSERT INTO global_bars (symbol, interval, ts, fetched_at) "
                     "VALUES (?, ?, ?, ?)", ("GC=F", interval, ts, now))
    conn.commit()
    seen = _recording_fetch(monkeypatch, ts=now - 900)
    intraday.sync_symbol(conn, "GC=F", now=now)
    assert seen == {"15m": None, "1h": None}


def test_sync_symbol_ignores_another_symbols_bars(tmp_path, monkeypatch):
    """The window is decided per symbol: SI=F's fresh bars and full pass must not shorten
    GC=F's window, which has nothing stored and so still needs the full one."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    conn.execute("INSERT INTO global_bars (symbol, interval, ts, fetched_at) "
                 "VALUES (?, ?, ?, ?)", ("SI=F", "15m", now - 900, now))
    intraday.record_full_pass(conn, "SI=F", "15m", now)
    conn.commit()
    seen = _recording_fetch(monkeypatch)
    intraday.sync_symbol(conn, "GC=F", now=now, intervals=["15m"])
    assert seen == {"15m": None}


def test_sync_does_not_create_a_database_for_an_empty_symbol_list(tmp_path):
    """An empty symbol list must return `{}` before opening, leaving no empty database."""
    db = tmp_path / "t.db"
    assert intraday.sync(db, []) == {}
    assert not db.exists()


# ------------------------------------------------ the daily full-window pass

def test_needs_full_window_when_there_are_no_rows():
    assert intraday._needs_full_window(None, 1_800_000_000, 86400) is True


def test_needs_full_window_after_a_real_gap():
    now = 1_800_000_000
    assert intraday._needs_full_window(now - 86401, now, 86400) is True


def test_needs_no_full_window_when_the_newest_bar_is_recent():
    now = 1_800_000_000
    assert intraday._needs_full_window(now - 900, now, 86400) is False


def test_day_pass_is_due_when_nothing_is_stored():
    assert intraday._day_pass_due(None, 1_800_000_000) is True


def test_day_pass_is_not_due_when_the_stored_day_is_today():
    now = 1_800_000_000
    assert intraday._day_pass_due(intraday.utc_day(now), now) is False


def test_day_pass_is_due_when_the_stored_day_is_yesterday():
    now = 1_800_000_000
    assert intraday._day_pass_due(intraday.utc_day(now - 86400), now) is True


def test_open_db_creates_the_full_pass_table(tmp_path):
    """The daily pass is capped from this table, so `open_db` must create it with one row
    per symbol and interval."""
    conn = intraday.open_db(tmp_path / "t.db")
    cols = {r[1]: r[2] for r in conn.execute("PRAGMA table_info(global_bars_full_pass)")}
    assert cols == {"symbol": "TEXT", "interval": "TEXT", "utc_day": "TEXT",
                    "fetched_at": "INTEGER"}
    pk = [r[1] for r in conn.execute("PRAGMA table_info(global_bars_full_pass)") if r[5]]
    assert pk == ["symbol", "interval"]


def test_sync_symbol_runs_the_full_pass_once_a_day_even_when_bars_do_not_advance(
        tmp_path, monkeypatch):
    """A weekend or holiday produces no new bars, so the newest bar's day never reaches
    today: the full pass must still run only once, not on every run of the day."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    stale = now - 3 * 3600  # the last bar before the market stopped
    conn.execute("INSERT INTO global_bars (symbol, interval, ts, fetched_at) "
                 "VALUES (?, ?, ?, ?)", ("GC=F", "15m", stale, stale))
    conn.commit()
    calls = []
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        calls.append(lookback)
        return _one_bar_payload(stale)  # the API answers, but no bar on today's day
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    for offset in (0, 900, 1800, 2700):
        intraday.sync_symbol(conn, "GC=F", now=now + offset, intervals=["15m"])
    assert calls == [None, 86400, 86400, 86400]  # one full pass, then the short window


def test_sync_symbol_runs_the_full_pass_on_the_first_run_of_a_new_utc_day(
        tmp_path, monkeypatch):
    """Yesterday's bar is recent enough for the short window, but yesterday's pass is not
    today's: the run must ask for the full window so revisions outside it are corrected."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    yesterday = now - 86400  # same clock time, previous UTC day
    assert intraday.utc_day(yesterday) != intraday.utc_day(now)
    conn.execute("INSERT INTO global_bars (symbol, interval, ts, fetched_at) "
                 "VALUES (?, ?, ?, ?)", ("GC=F", "15m", yesterday, yesterday))
    intraday.record_full_pass(conn, "GC=F", "15m", yesterday)
    conn.commit()
    seen = _recording_fetch(monkeypatch, ts=yesterday)
    intraday.sync_symbol(conn, "GC=F", now=now, intervals=["15m"])
    assert seen == {"15m": None}
    assert intraday.last_full_pass_day(conn, "GC=F", "15m") == intraday.utc_day(now)


def test_sync_symbol_does_not_record_a_full_pass_that_failed(tmp_path, monkeypatch):
    """A failed full-window fetch must be retried on the next run, not counted as done."""
    conn = intraday.open_db(tmp_path / "t.db")
    now = 1_800_000_000
    def boom(symbol, interval, *, now=None, lookback=None):
        raise OSError("network down")
    monkeypatch.setattr(intraday, "fetch_bars", boom)
    assert intraday.sync_symbol(conn, "GC=F", now=now, intervals=["15m"]) == {"15m": None}
    assert intraday.last_full_pass_day(conn, "GC=F", "15m") is None


def test_main_rejects_an_unknown_interval(tmp_path, capsys):
    """`INTERVALS` is interval-keyed, so an unknown interval would raise `KeyError` deep
    inside the run; `main` must refuse it before the database is opened."""
    db = tmp_path / "t.db"
    assert intraday.main(["--db", str(db), "--interval", "5m"]) == 2
    assert not db.exists()
    err = capsys.readouterr().err
    assert "5m" in err and "15m" in err and "1h" in err


def test_main_rejects_an_unknown_symbol(tmp_path, monkeypatch, capsys):
    db = tmp_path / "t.db"
    monkeypatch.setattr(intraday, "registered_symbols", lambda: ["GC=F"])
    assert intraday.main(["--db", str(db), "--symbol", "gc=f"]) == 2  # wrong case is not the ticker
    assert intraday.main(["--db", str(db), "--symbol", "GC=F", "--symbol", "NOPE"]) == 2
    assert not db.exists()
    assert "NOPE" in capsys.readouterr().err


def test_main_exits_0_when_every_interval_stored_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(intraday, "registered_symbols", lambda: ["GC=F"])
    monkeypatch.setattr(intraday, "fetch_bars",
                        lambda symbol, interval, *, now=None, lookback=None: _one_bar_payload())
    monkeypatch.setattr(intraday, "polite_sleep", lambda: None)
    assert intraday.main(["--db", str(tmp_path / "t.db"), "--symbol", "GC=F"]) == 0


def test_main_exits_1_when_an_interval_stored_nothing(tmp_path, monkeypatch):
    def fake_fetch(symbol, interval, *, now=None, lookback=None):
        if interval == "1h":
            raise OSError("network down")
        return _one_bar_payload()
    monkeypatch.setattr(intraday, "registered_symbols", lambda: ["GC=F"])
    monkeypatch.setattr(intraday, "fetch_bars", fake_fetch)
    monkeypatch.setattr(intraday, "polite_sleep", lambda: None)
    assert intraday.main(["--db", str(tmp_path / "t.db"), "--symbol", "GC=F"]) == 1


def test_main_narrows_the_run_to_the_requested_interval(tmp_path, monkeypatch):
    """`--interval 1h` must store 1h bars and leave 15m alone (Task 4 runs exactly this)."""
    monkeypatch.setattr(intraday, "registered_symbols", lambda: ["GC=F"])
    monkeypatch.setattr(intraday, "fetch_bars",
                        lambda symbol, interval, *, now=None, lookback=None: _one_bar_payload())
    monkeypatch.setattr(intraday, "polite_sleep", lambda: None)
    db = tmp_path / "t.db"
    assert intraday.main(["--db", str(db), "--symbol", "GC=F", "--interval", "1h"]) == 0
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT DISTINCT interval FROM global_bars").fetchall() == [("1h",)]
    finally:
        conn.close()
