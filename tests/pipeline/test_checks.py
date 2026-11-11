import sqlite3
from datetime import date

import pytest

from common.assets import Asset
from pipeline import checks


def _asset(aid, source, symbol=None, ins_code=None):
    return Asset(id=aid, name_fa=aid, source=source, symbol=symbol, ins_code=ins_code,
                 unit="", groups=())


def test_expected_last_day():
    assert checks.expected_last_day("tgju", date(2026, 11, 13)) == date(2026, 11, 12)
    assert checks.expected_last_day("tsetmc", date(2026, 11, 13)) == date(2026, 11, 11)
    assert checks.expected_last_day("yahoo", date(2026, 11, 10)) == date(2026, 11, 9)
    assert checks.expected_last_day("yahoo", date(2026, 11, 9)) == date(2026, 11, 6)
    assert checks.expected_last_day("cot", date(2026, 11, 12)) == date(2026, 11, 3)


def _db(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript("""
        CREATE TABLE prices(symbol TEXT, date TEXT);
        CREATE TABLE global_prices(symbol TEXT, date TEXT);
        CREATE TABLE ts_prices(ins_code TEXT, date TEXT);
        CREATE TABLE cot(market TEXT, report_date TEXT);
    """)
    return conn


def test_freshness_ok_and_stale(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO prices VALUES ('geram18', '2026-11-10')")
    conn.execute("INSERT INTO prices VALUES ('sekee', '2026-11-07')")
    conn.execute("INSERT INTO cot VALUES ('gold', '2026-11-03')")
    conn.execute("INSERT INTO ts_prices VALUES ('123', '2026-11-11')")
    conn.execute("INSERT INTO global_prices VALUES ('GC=F', '2026-11-09')")
    assets = {
        "a": _asset("a", "tgju", symbol="geram18"),
        "b": _asset("b", "tgju", symbol="sekee"),
        "c": _asset("c", "cot", symbol="x"),
        "cot_gold": _asset("cot_gold", "cot", symbol="x"),
        "d": _asset("d", "tsetmc", ins_code="123"),
        "e": _asset("e", "yahoo", symbol="GC=F"),
        "f": _asset("f", "tgju", symbol="none"),
        "m": _asset("m", "manual"),
    }
    rows = {r["asset_id"]: r for r in checks.freshness(conn, assets, date(2026, 11, 12))}
    assert "m" not in rows
    assert rows["a"]["lag_days"] == 2 and rows["a"]["ok"] is True
    assert rows["a"]["expected"] == "2026-11-12"
    assert rows["b"]["lag_days"] == 5 and rows["b"]["ok"] is False
    assert rows["cot_gold"]["last_date"] == "2026-11-03" and rows["cot_gold"]["ok"] is True
    assert rows["c"]["last_date"] is None and rows["c"]["ok"] is False
    assert rows["d"]["ok"] is True and rows["e"]["ok"] is True
    assert rows["f"]["last_date"] is None and rows["f"]["ok"] is False


def test_freshness_two_days_ok_five_not(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO prices VALUES ('x', '2026-11-09')")
    conn.execute("INSERT INTO prices VALUES ('y', '2026-11-06')")
    assets = {"x": _asset("x", "tgju", symbol="x"), "y": _asset("y", "tgju", symbol="y")}
    rows = {r["asset_id"]: r for r in checks.freshness(conn, assets, date(2026, 11, 11))}
    assert rows["x"]["lag_days"] == 2 and rows["x"]["ok"]
    assert rows["y"]["lag_days"] == 5 and not rows["y"]["ok"]


def test_record_freshness(tmp_path):
    conn = _db(tmp_path)
    row = {"asset_id": "a", "source": "tgju", "last_date": None, "expected": "2026-11-11",
           "lag_days": None, "ok": False}
    checks.record_freshness(conn, [row], "2026-11-12T08:00:00")
    checks.record_freshness(conn, [row], "2026-11-12T09:00:00")
    got = conn.execute("SELECT run_at, asset_id, ok FROM pipeline_freshness").fetchall()
    assert len(got) == 2 and got[0][1] == "a" and got[0][2] == 0


def test_preflight_low_disk(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("CREATE TABLE t(x)").connection.close()
    monkeypatch.setattr(checks, "disk_free_gb", lambda p: 1.5)
    with pytest.raises(RuntimeError, match="GB"):
        checks.preflight(db)


def test_preflight_ok_and_corrupt(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t(x)")
    conn.commit()
    conn.close()
    checks.preflight(db, min_free_gb=0.0)
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(RuntimeError):
        checks.preflight(bad, min_free_gb=0.0)


def test_backup_rotation_and_missing(tmp_path):
    src = tmp_path / "tgju.db"
    conn = sqlite3.connect(src)
    conn.execute("CREATE TABLE t(x)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    dest = tmp_path / "bk"
    dest.mkdir()
    for d in range(1, 10):
        (dest / f"tgju_202611{d:02d}.db").write_bytes(b"x")
    written = checks.backup([src, tmp_path / "missing.db"], dest, date(2026, 11, 12))
    assert written == [dest / "tgju_20261112.db"]
    names = sorted(p.name for p in dest.glob("tgju_*.db"))
    assert len(names) == 7 and names[-1] == "tgju_20261112.db" and "tgju_20261103.db" not in names
    assert not (dest / "missing_20261112.db").exists()
    assert sqlite3.connect(written[0]).execute("SELECT x FROM t").fetchone() == (1,)
