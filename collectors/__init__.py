"""Collectors: download price history for the assets listed in config/assets.yaml."""
from __future__ import annotations

from common.assets import Asset, load_assets


class Blocked(RuntimeError):
    """The data source refused the request (HTTP 403): stop and try again later."""


def select_assets(source: str, ids: list[str] | None) -> list[Asset]:
    """Registry assets of one source, in file order; `ids` (asset ids) narrows the set."""
    assets = load_assets()
    chosen = [a for a in assets.values() if a.source == source]
    if ids is None:
        return chosen
    wanted = set(ids)
    chosen = [a for a in chosen if a.id in wanted]
    missing = wanted - {a.id for a in chosen}
    if missing:
        raise ValueError(f"not {source} assets: {', '.join(sorted(missing))}")
    return chosen
