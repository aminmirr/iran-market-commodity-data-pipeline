"""Asset registry: loads config/assets.yaml into validated Asset records."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

SOURCES = ("tgju", "yahoo", "tsetmc", "cot", "manual")
_SYMBOL_SOURCES = ("tgju", "yahoo", "cot")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Asset:
    id: str
    name_fa: str
    source: str  # tgju|yahoo|tsetmc|cot|manual
    symbol: str | None
    ins_code: str | None
    unit: str
    groups: tuple[str, ...]


def _parse_entry(n: int, raw: object, seen: set[str]) -> Asset:
    if not isinstance(raw, dict):
        raise ConfigError(f"entry {n}: must be a mapping")
    aid = raw.get("id")
    if not isinstance(aid, str) or not aid:
        raise ConfigError(f"entry {n}: field 'id' is required")
    if aid in seen:
        raise ConfigError(f"entry {n}: id '{aid}' is a duplicate")
    name_fa = raw.get("name_fa")
    if not isinstance(name_fa, str) or not name_fa:
        raise ConfigError(f"entry {n} (id '{aid}'): field 'name_fa' is required")
    source = raw.get("source")
    if source not in SOURCES:
        raise ConfigError(
            f"entry {n} (id '{aid}'): source '{source}' is unknown (expected one of {', '.join(SOURCES)})"
        )
    symbol = raw.get("symbol")
    ins_code = raw.get("ins_code")
    if source in _SYMBOL_SOURCES and not symbol:
        raise ConfigError(f"entry {n} (id '{aid}'): field 'symbol' is required for source '{source}'")
    if source == "tsetmc" and not ins_code:
        raise ConfigError(f"entry {n} (id '{aid}'): field 'ins_code' is required for source 'tsetmc'")
    groups = raw.get("groups") or []
    if not isinstance(groups, (list, tuple)):
        raise ConfigError(f"entry {n} (id '{aid}'): 'groups' must be a list")
    return Asset(
        id=aid,
        name_fa=name_fa,
        source=source,
        symbol=None if symbol is None else str(symbol),
        ins_code=None if ins_code is None else str(ins_code),
        unit=str(raw.get("unit") or ""),
        groups=tuple(str(g) for g in groups),
    )


def load_assets(path: Path | None = None) -> dict[str, Asset]:
    path = Path(path) if path is not None else CONFIG_DIR / "assets.yaml"
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    entries = doc.get("assets") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise ConfigError(f"{path}: top-level 'assets' list is required")
    assets: dict[str, Asset] = {}
    for n, raw in enumerate(entries, start=1):
        asset = _parse_entry(n, raw, set(assets))
        assets[asset.id] = asset
    return assets


def by_source(assets: dict[str, Asset], source: str) -> list[Asset]:
    return [a for a in assets.values() if a.source == source]


def in_groups(assets: dict[str, Asset], groups: Iterable[str]) -> list[Asset]:
    wanted = set(groups)
    return [a for a in assets.values() if wanted.intersection(a.groups)]
