import sqlite3
from datetime import datetime, timezone

import pytest

from collectors import global_
from scripts import verify_global_dates as v


def _bar(y, m, d, close):
    return int(datetime(y, m, d, 14, tzinfo=timezone.utc).timestamp()), close


def _res(bars):
    ts = [b[0] for b in bars]
    closes = [b[1] for b in bars]
    return {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": ts,
            "indicators": {"quote": [{"close": closes}]}}


def test_classify_match():
    out = v.classify({"2026-12-03": 10.0}, {"2026-12-03": 10.0, "2026-12-04": 11.0}, exchange_today="2026-12-04")
    assert out == {"match": ["2026-12-03"], "wrong": [], "missing": []}


def test_classify_wrong_close_on_a_real_date():
    # The 12-04 close stored under 12-03: the date exists, the close does not.
    out = v.classify({"2026-12-03": 11.0}, {"2026-12-03": 10.0, "2026-12-04": 11.0}, exchange_today="2026-12-05")
    assert out["wrong"] == ["2026-12-03"]
    assert out["missing"] == ["2026-12-04"]


def test_classify_date_the_api_does_not_have():
    out = v.classify({"2026-12-02": 9.0}, {"2026-12-03": 10.0}, exchange_today="2026-12-05")
    assert out["wrong"] == ["2026-12-02"]
    assert out["missing"] == ["2026-12-03"]


def test_classify_todays_bar_is_not_missing():
    expected = {"2026-12-04": 11.0}
    assert v.classify({}, expected, exchange_today="2026-12-04")["missing"] == []
    assert v.classify({}, expected, exchange_today="2026-12-05")["missing"] == ["2026-12-04"]


def test_expected_rows_includes_today():
    res = _res([_bar(2026, 12, 4, 11.0)])
    assert v.expected_rows(res, "X", exchange_today="2026-12-04") == {"2026-12-04": 11.0}


def _db(tmp_path, date, close):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript(global_.SCHEMA)
    conn.execute("INSERT INTO global_prices VALUES ('X',?,?,?,?,?,?,?,?)",
                 (date, close, close, close, close, close, 1, "t"))
    conn.commit()
    conn.close()
    return tmp_path / "t.db"


def test_report_exit_zero_when_clean(tmp_path, monkeypatch):
    db = _db(tmp_path, "2026-12-03", 10.0)
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "fetch_history", lambda symbol: _res([_bar(2026, 12, 3, 10.0)]))
    assert v.main(["--db", str(db), "--symbol", "X"]) == 0


def test_report_exit_one_when_wrong(tmp_path, monkeypatch):
    db = _db(tmp_path, "2026-12-03", 11.0)
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "fetch_history", lambda symbol: _res([_bar(2026, 12, 3, 10.0)]))
    assert v.main(["--db", str(db), "--symbol", "X"]) == 1


def _res_for(dates, closes):
    ts = [int(datetime.fromisoformat(d).replace(hour=14, tzinfo=timezone.utc).timestamp()) for d in dates]
    return {"meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": ts,
            "indicators": {"quote": [{"open": closes, "high": closes, "low": closes,
                                      "close": closes, "volume": [5] * len(closes)}]}}


def _open_db(tmp_path, dates, closes):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript(global_.SCHEMA)
    conn.executemany("INSERT INTO global_prices VALUES (?,?,?,?,?,?,?,?,?)",
                     [("X", d, c, c, c, c, c, 5, "t") for d, c in zip(dates, closes)])
    conn.commit()
    return conn


def test_rebuild_rewrites_wrong_rows(tmp_path):
    conn = _open_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])  # both one day early
    res = _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0])
    written = v.rebuild(conn, "X", res, exchange_today="2026-12-05")
    rows = conn.execute("SELECT date, close FROM global_prices ORDER BY date").fetchall()
    assert written == 2
    assert rows == [("2026-12-03", 10.0), ("2026-12-04", 11.0)]


def test_rebuild_refuses_when_fetch_is_short(tmp_path):
    conn = _open_db(tmp_path, [f"2026-01-{d:02d}" for d in range(1, 11)], [1.0] * 10)
    res = _res_for(["2026-01-10"], [1.0])  # 1 of 10 bars: below the 90% guard
    with pytest.raises(RuntimeError):
        v.rebuild(conn, "X", res, exchange_today="2026-02-01")
    assert conn.execute("SELECT COUNT(*) FROM global_prices").fetchone()[0] == 10


def test_rebuild_leaves_no_row_for_today(tmp_path):
    conn = _open_db(tmp_path, ["2026-12-03"], [10.0])
    res = _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0])
    v.rebuild(conn, "X", res, exchange_today="2026-12-04")
    assert conn.execute("SELECT COUNT(*) FROM global_prices WHERE date='2026-12-04'").fetchone()[0] == 0


# --------------------------------------------------------------- fix round 1 guards

def _closed_db(tmp_path, dates, closes, symbol="X"):
    """A committed, closed database holding `symbol` rows, for the CLI-level tests."""
    path = tmp_path / "t.db"
    conn = sqlite3.connect(path)
    conn.executescript(global_.SCHEMA)
    conn.executemany("INSERT INTO global_prices VALUES (?,?,?,?,?,?,?,?,?)",
                     [(symbol, d, c, c, c, c, c, 5, "t") for d, c in zip(dates, closes)])
    conn.commit()
    conn.close()
    return path


def _rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT symbol, date, close FROM global_prices ORDER BY symbol, date").fetchall()
    finally:
        conn.close()


def test_backup_writes_one_openable_database_with_the_same_rows(tmp_path):
    db = _closed_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    written = v.backup(db)
    assert len(written) == 1
    assert written[0].name.startswith("t.db") and ".bak-" in written[0].name
    assert written[0] != db
    # the backup is a complete database on its own, not a file that needs a -wal beside it
    assert _rows(written[0]) == _rows(db) == [("X", "2026-12-02", 10.0), ("X", "2026-12-03", 11.0)]
    assert not list(tmp_path.glob("*.bak-*-wal"))


def test_backup_of_a_live_wal_database_keeps_the_uncheckpointed_rows(tmp_path):
    # The case a raw file copy gets wrong: the newest rows live only in the -wal, so
    # copying `db` alone yields a file with no table in it at all. The online backup
    # API reads through SQLite and must see every committed row.
    db = tmp_path / "live.db"
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.executescript(global_.SCHEMA)
    writer.executemany("INSERT INTO global_prices VALUES (?,?,?,?,?,?,?,?,?)",
                       [("X", f"2026-12-0{i}", 1.0, 1.0, 1.0, 1.0, 1.0, 5, "t") for i in range(1, 6)])
    writer.commit()
    try:
        assert (tmp_path / "live.db-wal").exists()  # a writer is still holding the WAL
        written = v.backup(db)
        copy = sqlite3.connect(written[0])
        try:
            assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert copy.execute("SELECT COUNT(*) FROM global_prices").fetchone()[0] == 5
        finally:
            copy.close()
    finally:
        writer.close()


def test_backup_raises_when_the_main_file_is_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        v.backup(tmp_path / "nope.db")


def test_rebuild_is_atomic_on_an_autocommit_connection(tmp_path):
    # isolation_level=None means the caller's connection never opens a transaction by
    # itself: without an explicit BEGIN the DELETE would autocommit and a failing
    # INSERT would leave the symbol empty.
    conn = _open_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    conn.isolation_level = None
    res = _res_for(["2026-12-03", "2026-12-03"], [10.0, 11.0])  # duplicate date: INSERT must fail
    with pytest.raises(sqlite3.IntegrityError):
        v.rebuild(conn, "X", res, exchange_today="2026-12-05")
    rows = conn.execute("SELECT date, close FROM global_prices ORDER BY date").fetchall()
    assert rows == [("2026-12-02", 10.0), ("2026-12-03", 11.0)]


def test_rebuild_commits_on_an_autocommit_connection(tmp_path):
    conn = _open_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    conn.isolation_level = None
    res = _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0])
    assert v.rebuild(conn, "X", res, exchange_today="2026-12-05") == 2
    other = sqlite3.connect(tmp_path / "t.db")  # a second connection sees the commit
    try:
        assert [r[0] for r in other.execute("SELECT date FROM global_prices ORDER BY date")] == \
            ["2026-12-03", "2026-12-04"]
    finally:
        other.close()


def test_rebuild_refuses_to_join_a_callers_open_transaction(tmp_path):
    # A caller's transaction is not ours to commit: joining it silently would make
    # rebuild's own commit someone else's decision.
    conn = _open_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    conn.execute("BEGIN")
    res = _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0])
    with pytest.raises(RuntimeError):
        v.rebuild(conn, "X", res, exchange_today="2026-12-05")
    conn.rollback()


def test_unknown_symbols_matches_exactly(monkeypatch):
    monkeypatch.setattr(v, "registered_symbols", lambda: ["GC=F", "GLD"])
    assert v.unknown_symbols(None) == []
    assert v.unknown_symbols(["GC=F", "GLD"]) == []
    assert v.unknown_symbols(["gc=f"]) == ["gc=f"]   # case matters
    assert v.unknown_symbols(["GC=F", "NOPE", "x"]) == ["NOPE", "x"]


def test_collect_window_is_the_2100_hour_in_tehran():
    # 17:30 UTC is 21:00 Asia/Tehran; 16:00 UTC is 19:30 there.
    assert v._in_collect_window(datetime(2026, 12, 10, 17, 30, tzinfo=timezone.utc)) is True
    assert v._in_collect_window(datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)) is False


def test_fix_refuses_during_the_tehran_collect_window(tmp_path, monkeypatch):
    db = _closed_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    before = db.read_bytes()
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "_in_collect_window", lambda now=None: True)
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0]))
    assert v.main(["--db", str(db), "--symbol", "X", "--fix"]) != 0
    assert db.read_bytes() == before
    assert not list(tmp_path.glob("*.bak-*"))


def test_fix_refuses_when_the_backup_fails(tmp_path, monkeypatch):
    db = _closed_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    before = db.read_bytes()

    def boom(path):
        raise OSError("disk full")

    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "backup", boom)
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0]))
    assert v.main(["--db", str(db), "--symbol", "X", "--fix"]) != 0
    assert db.read_bytes() == before


def test_fix_refuses_when_the_backup_raises_a_sqlite_error(tmp_path, monkeypatch):
    # A locked or full database raises sqlite3.Error, which is not an OSError: it must
    # still stop the repair cleanly instead of escaping as a traceback.
    db = _closed_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    before = db.read_bytes()

    def boom(path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "backup", boom)
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0]))
    assert v.main(["--db", str(db), "--symbol", "X", "--fix"]) == 1
    assert db.read_bytes() == before


def test_fix_and_dry_run_together_exit_2(tmp_path, monkeypatch):
    db = _closed_db(tmp_path, ["2026-12-02"], [10.0])
    before = db.read_bytes()
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    with pytest.raises(SystemExit) as exc:
        v.main(["--db", str(db), "--symbol", "X", "--fix", "--dry-run"])
    assert exc.value.code == 2
    assert db.read_bytes() == before


def test_dry_run_leaves_the_database_unchanged(tmp_path, monkeypatch, capsys):
    db = _closed_db(tmp_path, ["2026-12-02", "2026-12-03"], [10.0, 11.0])
    before = db.read_bytes()
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0]))
    assert v.main(["--db", str(db), "--symbol", "X", "--dry-run"]) == 0
    assert db.read_bytes() == before
    assert not list(tmp_path.glob("*.bak-*"))
    assert "X: would write 2 rows" in capsys.readouterr().out


def test_empty_symbol_list_exits_1(tmp_path, monkeypatch):
    db = _closed_db(tmp_path, ["2026-12-02"], [10.0])
    monkeypatch.setattr(v, "registered_symbols", lambda: [])
    assert v.main(["--db", str(db)]) == 1
    assert v.repair(db, [], fix=False) == 1


def test_unknown_symbol_exits_2_and_leaves_the_database_unchanged(tmp_path, monkeypatch, capsys):
    db = _closed_db(tmp_path, ["2026-12-02"], [10.0])
    before = db.read_bytes()
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-12-02"], [10.0]))
    assert v.main(["--db", str(db), "--symbol", "x"]) == 2  # wrong case is not the ticker
    assert v.main(["--db", str(db), "--symbol", "X", "--symbol", "NOPE"]) == 2
    assert v.main(["--db", str(db), "--symbol", "NOPE", "--fix"]) == 2
    assert db.read_bytes() == before
    assert "NOPE" in capsys.readouterr().err


# --------------------------------------------------------------- fix round 2 guards

def test_classify_puts_a_stored_today_bar_in_wrong_even_when_the_close_matches():
    # The rule forbids storing a bar dated today in the exchange's clock. A leftover
    # today-bar from the old collector must never be reported clean just because its
    # close happens to agree: --fix would delete it, so the report must flag it.
    out = v.classify({"2026-12-04": 11.0}, {"2026-12-04": 11.0}, exchange_today="2026-12-04")
    assert out["wrong"] == ["2026-12-04"]
    assert out["match"] == []
    assert out["missing"] == []


def test_dry_run_exits_1_when_a_fresh_fetch_is_below_the_guard(tmp_path, monkeypatch, capsys):
    # --fix would refuse this symbol, so the dry run must not report success for it.
    db = _closed_db(tmp_path, [f"2026-01-{d:02d}" for d in range(1, 11)], [1.0] * 10)
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X"])
    monkeypatch.setattr(v, "fetch_history", lambda s: _res_for(["2026-01-10"], [1.0]))
    assert v.main(["--db", str(db), "--symbol", "X", "--dry-run"]) == 1
    out = capsys.readouterr().out
    assert "X: would write 1 rows" in out and "--fix would refuse" in out


def test_dry_run_exits_0_when_every_symbol_is_above_the_guard(tmp_path, monkeypatch, capsys):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.executescript(global_.SCHEMA)
    conn.executemany("INSERT INTO global_prices VALUES (?,?,?,?,?,?,?,?,?)",
                     [(s, d, c, c, c, c, c, 5, "t")
                      for s in ("X", "Y")
                      for d, c in (("2026-12-02", 10.0), ("2026-12-03", 11.0))])
    conn.commit()
    conn.close()
    monkeypatch.setattr(v, "registered_symbols", lambda: ["X", "Y"])
    monkeypatch.setattr(v, "fetch_history",
                        lambda s: _res_for(["2026-12-03", "2026-12-04"], [10.0, 11.0]))
    assert v.main(["--db", str(db), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "X: would write 2 rows" in out and "Y: would write 2 rows" in out
