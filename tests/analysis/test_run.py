from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from analysis import registry, run


@pytest.fixture
def temp_metric():
    names = []

    def add(name, fn, **kw):
        registry.metric(name, **kw)(fn)
        names.append(name)

    yield add
    for n in names:
        registry.METRICS.pop(n, None)


def run_main(monkeypatch, tmp_path, yaml_text):
    cfg = tmp_path / "metrics.yaml"
    cfg.write_text(yaml_text, encoding="utf-8")
    db = tmp_path / "t.db"
    sqlite3.connect(db).close()
    monkeypatch.setattr(run, "load_config", lambda: registry.load_config(cfg))
    monkeypatch.setattr(sys, "argv", ["run", "--db", str(db), "--run-date", "2026-01-02", "--reports", str(tmp_path / "r")])
    assert run.main() == 0
    return db, tmp_path / "r" / "2026-01-02"


def test_new_metric_needs_no_runner_change(temp_metric, monkeypatch, tmp_path):
    temp_metric("brand_new", lambda ctx, k: {"asset_a": {"score": k * 2.0}})
    db, out = run_main(monkeypatch, tmp_path, "metrics:\n  - name: brand_new\n    params: {k: 21}\n")
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT run_date, section, asset, metric, value FROM analysis_metrics").fetchall()
    conn.close()
    assert rows == [("2026-01-02", "brand_new", "asset_a", "score", 42.0)]
    doc = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert doc["brand_new"] == {"asset_a": {"score": 42.0}}
    assert "units" in doc and "generated_at" in doc and "errors" not in doc


def test_errors_are_reported_in_json_and_markdown(temp_metric, monkeypatch, tmp_path):
    def boom(ctx):
        raise RuntimeError("no data | here")

    temp_metric("boom", boom)
    _, out = run_main(monkeypatch, tmp_path, "metrics:\n  - name: boom\n")
    doc = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert doc["errors"] == {"boom": "RuntimeError: no data | here"}
    md = (out / "metrics.md").read_text(encoding="utf-8")
    assert "## Errors" in md and "| boom | RuntimeError: no data / here |" in md


def test_markdown_without_errors_has_no_error_table():
    assert "خطاها" not in run.to_markdown({"generated_at": "x", "units": {}})
