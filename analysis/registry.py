"""Metric registry: metrics register themselves with @metric, config/metrics.yaml chooses which run."""
from __future__ import annotations

import importlib
import sqlite3
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import yaml

from common.assets import CONFIG_DIR, Asset, ConfigError, load_assets

from . import data


@dataclass
class MetricSpec:
    name: str
    section: str
    fn: Callable[..., Any]
    requires: tuple[str, ...]


METRICS: dict[str, MetricSpec] = {}


def metric(name: str, section: str | None = None, requires: tuple[str, ...] = ()) -> Callable:
    """Register `fn(ctx, **params)`; its return value becomes sections[section] (default: the metric name)."""

    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        if name in METRICS:
            raise ConfigError(f"metric '{name}' is registered twice")
        METRICS[name] = MetricSpec(name, section or name, fn, tuple(requires))
        return fn

    return register


class Context:
    """What metrics read from: the database and the asset registry, plus results of earlier metrics."""

    def __init__(self, conn: sqlite3.Connection, assets: dict[str, Asset] | None = None):
        self.conn = conn
        self.assets = load_assets() if assets is None else assets
        self.results: dict[str, Any] = {}
        self._ohlc: dict[str, pd.DataFrame] = {}

    @cached_property
    def tg(self) -> dict[str, pd.Series]:
        return data.tgju_closes(self.conn)

    @cached_property
    def gl(self) -> dict[str, pd.DataFrame]:
        return data.global_ohlcv(self.conn)

    @cached_property
    def ct(self) -> dict[str, pd.DataFrame]:
        return data.cot(self.conn)

    def tg_ohlc(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._ohlc:
            self._ohlc[symbol] = data.tgju_ohlc(self.conn, symbol)
        return self._ohlc[symbol]


def load_config(path: Path | None = None) -> list[dict]:
    """Read config/metrics.yaml into [{name, enabled, params}] in file order."""
    path = Path(path) if path is not None else CONFIG_DIR / "metrics.yaml"
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    entries = doc.get("metrics") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise ConfigError(f"{path}: top-level 'metrics' list is required")
    out: list[dict] = []
    seen: set[str] = set()
    for n, raw in enumerate(entries, start=1):
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"]:
            raise ConfigError(f"{path}: entry {n}: field 'name' is required")
        name = raw["name"]
        if name in seen:
            raise ConfigError(f"{path}: entry {n}: metric '{name}' is a duplicate")
        seen.add(name)
        enabled = raw.get("enabled", True)
        params = raw.get("params") or {}
        if not isinstance(enabled, bool):
            raise ConfigError(f"{path}: entry {n} ('{name}'): 'enabled' must be true or false")
        if not isinstance(params, dict):
            raise ConfigError(f"{path}: entry {n} ('{name}'): 'params' must be a mapping")
        out.append({"name": name, "enabled": enabled, "params": params})
    return out


def _order(names: list[str]) -> list[str]:
    """Dependencies first, otherwise config order. Raises ConfigError on a cycle."""
    done: list[str] = []
    visiting: list[str] = []

    def visit(name: str) -> None:
        if name in done:
            return
        if name in visiting:
            loop = visiting[visiting.index(name):] + [name]
            raise ConfigError("metric dependency cycle: " + " -> ".join(loop))
        visiting.append(name)
        for dep in METRICS[name].requires:
            visit(dep)
        visiting.pop()
        done.append(name)

    for name in names:
        visit(name)
    return done


def run_metrics(ctx: Context, config: list[dict]) -> tuple[dict, dict[str, str]]:
    """Run the enabled metrics in dependency order. Returns (sections, errors by metric name).

    A metric that returns None is skipped: no section is stored for it.
    """
    importlib.import_module("analysis.sections")  # registers the real metrics
    unknown = [c["name"] for c in config if c["name"] not in METRICS]
    if unknown:
        raise ConfigError(f"unknown metrics in config: {', '.join(unknown)} (known: {', '.join(sorted(METRICS)) or 'none'})")
    enabled = {c["name"]: c.get("params") or {} for c in config if c.get("enabled", True)}
    for name in enabled:
        for dep in METRICS[name].requires:
            if dep not in METRICS:
                raise ConfigError(f"metric '{name}' requires unknown metric '{dep}'")
            if dep not in enabled:
                raise ConfigError(f"metric '{name}' requires '{dep}', which is not enabled in the config")

    sections: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name in _order([c["name"] for c in config if c["name"] in enabled]):
        spec = METRICS[name]
        failed = [d for d in spec.requires if d in errors]
        if failed:
            errors[name] = f"requires {failed[0]} which failed"
            continue
        try:
            value = spec.fn(ctx, **enabled[name])
        except Exception as exc:  # one broken metric must not take down the rest
            errors[name] = f"{type(exc).__name__}: {exc}"
            continue
        if value is None:  # the metric does not apply to this data: leave the section out
            continue
        sections[spec.section] = value
        ctx.results[name] = value
    return sections, errors
