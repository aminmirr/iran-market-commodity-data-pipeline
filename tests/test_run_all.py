from __future__ import annotations

import sys
from pathlib import Path

import pytest

from collectors import global_, run_all, tgju, tsetmc

SOURCES = ["tgju", "yahoo", "cot", "tsetmc"]


def ok_sync(db, ids=None, **opts):
    return 5


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(tgju, "sync", ok_sync)
    monkeypatch.setattr(global_, "sync", ok_sync)
    monkeypatch.setattr(tsetmc, "sync", ok_sync)


def test_one_failure_does_not_stop_others(monkeypatch, patched, tmp_path):
    def fake_global(db, ids=None, **opts):
        if opts.get("only") == "yahoo":
            raise OSError("boom")
        return 5

    monkeypatch.setattr(global_, "sync", fake_global)
    results = run_all.run_all(SOURCES, tmp_path / "t.db")
    assert [r.status for r in results] == ["ok", "error", "ok", "ok"]
    assert [r.source for r in results] == SOURCES
    assert "boom" in results[1].message
    assert results[0].rows == 5
    assert run_all.main(["--db", str(tmp_path / "t.db")]) == 1


def test_all_ok_exit_zero(patched, tmp_path):
    assert run_all.main(["--db", str(tmp_path / "t.db")]) == 0


def test_tgju_403_is_blocked(monkeypatch, patched, tmp_path):
    def blocked(db, ids=None, **opts):
        raise run_all.Blocked("403")

    monkeypatch.setattr(tgju, "sync", blocked)
    result = run_all.run_source("tgju", tmp_path / "t.db")
    assert result.status == "blocked"
    assert "403" in result.message


def test_unknown_symbol_lists_valid(capsys):
    with pytest.raises(SystemExit) as exc:
        tgju.main(["--symbols", "nope"])
    assert exc.value.code == 2
    assert "geram18" in capsys.readouterr().err


def test_max_seconds_reaches_tsetmc_only(monkeypatch, patched, tmp_path):
    seen = {}

    def fake(db, ids=None, **opts):
        seen.update(opts)
        return 1

    monkeypatch.setattr(tsetmc, "sync", fake)
    run_all.run_source("tsetmc", tmp_path / "t.db", max_seconds=30)
    assert seen == {"max_seconds": 30}


def test_tsetmc_categories_filter_by_groups():
    assets = tsetmc.instruments(["copper_stock"])
    assert assets and all(c == "copper_stock" for _, _, c in assets)


def test_tgju_main_blocked_returns_3(monkeypatch, tmp_path):
    def fake(db, ids=None, **opts):
        raise tgju.Blocked("403")

    monkeypatch.setattr(tgju, "sync", fake)
    assert tgju.main(["--symbols", "geram18", "--db", str(tmp_path / "t.db")]) == 3


def test_tgju_sync_stops_on_403_without_network(monkeypatch, tmp_path):
    def fake_fetch(session, symbol, start, length, order):
        raise tgju.Blocked("HTTP 403")

    monkeypatch.setattr(tgju, "make_session", lambda: object())
    monkeypatch.setattr(tgju, "fetch_page", fake_fetch)
    monkeypatch.setattr(tgju, "polite_sleep", lambda: None)
    with pytest.raises(tgju.Blocked):
        tgju.sync(tmp_path / "t.db", ["geram18", "ons"])


def test_tsetmc_sync_chunks_until_nothing_left(monkeypatch, tmp_path):
    done = []

    def fake_instrument(conn, ins, ticker, category):
        done.append(ins)
        conn.execute("INSERT OR REPLACE INTO ts_instruments VALUES (?, ?, ?, ?, ?)",
                     (ins, ticker, "", category, tsetmc.now_iso()))
        return 2

    clock = iter(range(0, 10_000, 10))  # every call advances 10 s, so each chunk holds one instrument
    monkeypatch.setattr(tsetmc.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(tsetmc, "sync_instrument", fake_instrument)
    monkeypatch.setattr(tsetmc, "pause", lambda: None)
    rows = tsetmc.sync(tmp_path / "t.db", None, categories=["copper_stock"], max_seconds=15)
    assert rows == 8 and len(done) == 4


def test_cot_market_names_unchanged(monkeypatch, tmp_path):
    seen = {}

    def fake_cot(conn, start_year, markets):
        seen.update(markets)
        return 0

    monkeypatch.setattr(global_, "sync_cot", fake_cot)
    global_.sync(tmp_path / "t.db", only="cot")
    assert seen == {"088691": "gold", "084691": "silver", "085692": "copper"}
