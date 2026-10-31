from __future__ import annotations

import sqlite3

import pytest

from analysis import registry
from analysis.registry import Context, load_config, metric, run_metrics
from common.assets import ConfigError


@pytest.fixture(autouse=True)
def clean_registry():
    import analysis.sections  # noqa: F401  register the real metrics before the snapshot, so they are restored
    saved = dict(registry.METRICS)
    registry.METRICS.clear()
    yield
    registry.METRICS.clear()
    registry.METRICS.update(saved)


@pytest.fixture
def ctx():
    return Context(sqlite3.connect(":memory:"), assets={})


def cfg(*names, **disabled):
    return [{"name": n, "enabled": n not in disabled, "params": {}} for n in names]


def test_order_respects_requires(ctx):
    calls = []

    @metric("a", requires=("b",))
    def a(ctx):
        calls.append("a")
        return ctx.results["b"] + 1

    @metric("b", requires=("c",))
    def b(ctx):
        calls.append("b")
        return ctx.results["c"] + 1

    @metric("c")
    def c(ctx):
        calls.append("c")
        return 1

    sections, errors = run_metrics(ctx, cfg("a", "b", "c"))
    assert calls == ["c", "b", "a"]
    assert sections == {"a": 3, "b": 2, "c": 1}
    assert errors == {}


def test_section_name_and_params(ctx):
    @metric("m", section="out")
    def m(ctx, k=0):
        return k * 2

    sections, _ = run_metrics(ctx, [{"name": "m", "enabled": True, "params": {"k": 21}}])
    assert sections == {"out": 42}
    assert ctx.results["m"] == 42
    assert registry.METRICS["m"].section == "out"


def test_raising_metric_is_reported_others_survive(ctx):
    @metric("bad")
    def bad(ctx):
        raise RuntimeError("boom")

    @metric("good")
    def good(ctx):
        return {"x": 1}

    sections, errors = run_metrics(ctx, cfg("bad", "good"))
    assert sections == {"good": {"x": 1}}
    assert list(errors) == ["bad"]
    assert "boom" in errors["bad"]


def test_dependent_of_failed_metric_is_error(ctx):
    @metric("base")
    def base(ctx):
        raise ValueError("no data")

    @metric("derived", requires=("base",))
    def derived(ctx):
        return 1

    @metric("deeper", requires=("derived",))
    def deeper(ctx):
        return 1

    sections, errors = run_metrics(ctx, cfg("derived", "deeper", "base"))
    assert sections == {}
    assert errors["derived"] == "requires base which failed"
    assert errors["deeper"] == "requires derived which failed"


def test_unknown_name_in_config_lists_names(ctx):
    @metric("known")
    def known(ctx):
        return 1

    with pytest.raises(ConfigError) as exc:
        run_metrics(ctx, cfg("known", "nope", "also_nope"))
    assert "nope" in str(exc.value) and "also_nope" in str(exc.value)


def test_cycle_raises_config_error(ctx):
    @metric("x", requires=("y",))
    def x(ctx):
        return 1

    @metric("y", requires=("x",))
    def y(ctx):
        return 1

    with pytest.raises(ConfigError, match="cycle"):
        run_metrics(ctx, cfg("x", "y"))


def test_metric_returning_none_leaves_no_section(ctx):
    @metric("maybe")
    def maybe(ctx):
        return None

    @metric("always")
    def always(ctx):
        return {"x": 1}

    sections, errors = run_metrics(ctx, cfg("maybe", "always"))
    assert sections == {"always": {"x": 1}}
    assert errors == {}
    assert "maybe" not in ctx.results


def test_disabled_metric_is_absent(ctx):
    @metric("on")
    def on(ctx):
        return 1

    @metric("off")
    def off(ctx):
        return 2

    sections, errors = run_metrics(ctx, cfg("on", "off", off=True))
    assert sections == {"on": 1}
    assert errors == {}
    assert "off" not in ctx.results


def test_requirement_not_enabled_is_config_error(ctx):
    @metric("p")
    def p(ctx):
        return 1

    @metric("q", requires=("p",))
    def q(ctx):
        return 1

    with pytest.raises(ConfigError, match="p"):
        run_metrics(ctx, cfg("p", "q", p=True))


def test_duplicate_registration_rejected():
    @metric("dup")
    def one(ctx):
        return 1

    with pytest.raises(ConfigError, match="dup"):
        metric("dup")(lambda ctx: 2)


def test_load_config_defaults_and_validation(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text("metrics:\n  - name: a\n  - name: b\n    enabled: false\n    params: {k: 2}\n", encoding="utf-8")
    assert load_config(p) == [
        {"name": "a", "enabled": True, "params": {}},
        {"name": "b", "enabled": False, "params": {"k": 2}},
    ]
    p.write_text("metrics:\n  - enabled: true\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)
    p.write_text("metrics:\n  - {name: a}\n  - {name: a}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="duplicate"):
        load_config(p)
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.yaml")


def test_default_config_loads():
    assert isinstance(load_config(), list)


def test_context_properties_are_lazy_and_cached():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE prices (symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL);"
        "INSERT INTO prices VALUES ('ons','2026-01-01',1,2,0.5,1.5),('ons','2026-01-02',1,2,0.5,1.6),"
        "('ons','2026-01-03',1,2,0.5,1.7);"
    )
    ctx = Context(conn, assets={})
    assert "tg" not in ctx.__dict__
    tg = ctx.tg
    assert ctx.tg is tg
    assert list(tg["ons"]) == [1.5, 1.6, 1.7]
    ohlc = ctx.tg_ohlc("ons")
    assert ctx.tg_ohlc("ons") is ohlc
    assert list(ohlc.columns) == ["open", "high", "low", "close"]
