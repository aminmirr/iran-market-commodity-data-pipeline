import duckdb
import pytest

from pipeline import load_warehouse
from scripts.make_sample_db import build


@pytest.fixture(scope="module")
def sample_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("data") / "tgju.db"
    from datetime import date
    build(db, date(2026, 1, 1), date(2026, 3, 31), seed=1)
    return db


def test_loads_every_raw_table_and_the_registry(sample_db, tmp_path):
    wh = tmp_path / "wh.duckdb"
    counts = load_warehouse.load(sample_db, wh)
    assert set(load_warehouse.RAW_TABLES) | {"assets"} == set(counts)
    con = duckdb.connect(str(wh), read_only=True)
    assert con.execute("select count(*) from raw.prices").fetchone()[0] == counts["prices"] > 0
    assert con.execute("select count(distinct source) from raw.assets").fetchone()[0] == 4


def test_reload_replaces_instead_of_appending(sample_db, tmp_path):
    wh = tmp_path / "wh.duckdb"
    first = load_warehouse.load(sample_db, wh)
    second = load_warehouse.load(sample_db, wh)
    assert first == second


def test_missing_table_fails_before_touching_the_warehouse(tmp_path):
    import sqlite3
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    wh = tmp_path / "wh.duckdb"
    with pytest.raises(RuntimeError, match="has no table"):
        load_warehouse.load(empty, wh)
    assert not wh.exists()
