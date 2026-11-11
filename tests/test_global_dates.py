import json
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from collectors import global_

NY = ZoneInfo("America/New_York")


def test_bar_date_uses_exchange_timezone():
    # 04:00 UTC on 2026-07-15 is 00:00 EDT on the same date. The old code
    # (t + gmtoffset, then UTC) put this bar on 2026-07-14.
    ts = int(datetime(2026, 7, 15, 4, 0, tzinfo=timezone.utc).timestamp())
    assert global_.bar_date(ts, NY) == "2026-07-15"


def test_dst_boundary_november():
    # 2026-11-01 is the fall-back day. A 04:00 UTC bar is 00:00 EDT on 10-30
    # before the change and 23:00 EST on 11-01 after it; both are real sessions.
    before = int(datetime(2026, 10, 30, 4, 0, tzinfo=timezone.utc).timestamp())
    after = int(datetime(2026, 11, 2, 4, 0, tzinfo=timezone.utc).timestamp())
    assert global_.bar_date(before, NY) == "2026-10-30"
    assert global_.bar_date(after, NY) == "2026-11-01"


def test_exchange_tz_from_meta():
    assert global_.exchange_tz({"exchangeTimezoneName": "America/New_York"}) == NY


def test_exchange_tz_missing_falls_back_to_utc():
    assert global_.exchange_tz({}) == timezone.utc


def test_exchange_tz_blank_value_falls_back_to_utc():
    assert global_.exchange_tz({"exchangeTimezoneName": None}) == timezone.utc
    assert global_.exchange_tz({"exchangeTimezoneName": ""}) == timezone.utc


def _res(ts_list, closes, tz_name="America/New_York"):
    """One chart-API result element with the given bar timestamps and closes."""
    return {
        "meta": {"exchangeTimezoneName": tz_name},
        "timestamp": ts_list,
        "indicators": {"quote": [{"open": closes, "high": closes, "low": closes,
                                  "close": closes, "volume": [100] * len(closes)}]},
    }


def _ts(y, m, d, hour=14):
    return int(datetime(y, m, d, hour, tzinfo=timezone.utc).timestamp())


def test_build_rows_rejects_todays_bar():
    res = _res([_ts(2026, 12, 3), _ts(2026, 12, 4)], [10.0, 11.0])
    rows, incomplete, nulls = global_.build_rows(res, "X", exchange_today="2026-12-04")
    assert [r[1] for r in rows] == ["2026-12-03"]
    assert incomplete == 1 and nulls == 0


def test_build_rows_keeps_yesterday():
    res = _res([_ts(2026, 12, 3), _ts(2026, 12, 4)], [10.0, 11.0])
    rows, incomplete, nulls = global_.build_rows(res, "X", exchange_today="2026-12-05")
    assert [r[1] for r in rows] == ["2026-12-03", "2026-12-04"]
    assert incomplete == 0


def test_build_rows_skips_null_close():
    res = _res([_ts(2026, 12, 3), _ts(2026, 12, 4)], [10.0, None])
    rows, incomplete, nulls = global_.build_rows(res, "X", exchange_today="2026-12-05")
    assert [r[1] for r in rows] == ["2026-12-03"]
    assert nulls == 1


def test_sync_yahoo_uses_exchange_clock_not_machine_clock(tmp_path, monkeypatch):
    # 2026-12-04 02:00 UTC is still 2026-12-03 in New York. The machine's UTC
    # date is the 4th, so a UTC "today" would wrongly admit the 12-03 bar.
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript(global_.SCHEMA)
    res = _res([_ts(2026, 12, 2), _ts(2026, 12, 3)], [10.0, 11.0])
    monkeypatch.setattr(global_, "http_get", lambda url, retries=4: json.dumps({"chart": {"result": [res]}}))
    now = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)
    written = global_.sync_yahoo(conn, "X", now=now)
    dates = [r[0] for r in conn.execute("SELECT date FROM global_prices ORDER BY date")]
    assert written == 1 and dates == ["2026-12-02"]


def test_exchange_tz_non_dict_meta_falls_back_to_utc():
    assert global_.exchange_tz(None) == timezone.utc
    assert global_.exchange_tz("not a dict") == timezone.utc


def test_build_rows_survives_a_close_array_shorter_than_the_timestamps():
    # Yahoo does return arrays shorter than `timestamp`. The old code indexed by
    # position and raised IndexError, which aborted the whole symbol in sync().
    res = _res([_ts(2026, 12, 3), _ts(2026, 12, 4)], [10.0])
    rows, incomplete, nulls = global_.build_rows(res, "X", exchange_today="2026-12-05")
    assert [r[1] for r in rows] == ["2026-12-03"]
    assert rows[0][5] == 10.0
    assert nulls == 1 and incomplete == 0


def test_build_rows_keeps_a_none_ohlcv_value_for_a_present_bar():
    # A None inside a full-length array is a real hole in one field, not a missing bar:
    # the bar is stored with that field as None, exactly as before.
    res = _res([_ts(2026, 12, 3)], [10.0])
    res["indicators"]["quote"][0]["open"] = [None]
    rows, incomplete, nulls = global_.build_rows(res, "X", exchange_today="2026-12-05")
    assert len(rows) == 1 and rows[0][2] is None and rows[0][5] == 10.0
    assert nulls == 0 and incomplete == 0
