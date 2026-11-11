"""Run every collector, one after another; a failure in one source never stops the others.

Usage:
    python -m collectors.run_all [--sources tgju yahoo cot tsetmc] [--db data/tgju.db]
Exit code is 0 only if every source finished ok.
"""
from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from pathlib import Path

from collectors import Blocked, global_, select_assets, tgju, tsetmc

SOURCES = ["tgju", "yahoo", "cot", "tsetmc"]

__all__ = ["Blocked", "SourceResult", "run_source", "run_all", "main"]

log = logging.getLogger("run_all")


@dataclass
class SourceResult:
    source: str
    status: str  # "ok" | "blocked" | "error"
    rows: int
    message: str


def _sync(source: str, db: Path, ids: list[str], max_seconds: float | None) -> int:
    if source == "tgju":
        return tgju.sync(db, ids)
    if source in ("yahoo", "cot"):
        return global_.sync(db, ids, only=source)
    if source == "tsetmc":
        opts = {} if max_seconds is None else {"max_seconds": max_seconds}
        return tsetmc.sync(db, ids, **opts)
    raise ValueError(f"unknown source '{source}' (expected one of {', '.join(SOURCES)})")


def run_source(source: str, db: Path, *, max_seconds: float | None = None) -> SourceResult:
    try:
        ids = [a.id for a in select_assets(source, None)] if source in SOURCES else []
        rows = _sync(source, Path(db), ids, max_seconds)
    except Blocked as exc:
        return SourceResult(source, "blocked", 0, str(exc))
    except Exception as exc:  # one source failing must not stop the others
        return SourceResult(source, "error", 0, f"{type(exc).__name__}: {exc}")
    return SourceResult(source, "ok", rows, "")


def run_all(sources: list[str], db: Path) -> list[SourceResult]:
    results = []
    for source in sources:
        result = run_source(source, db)
        log.info("%s %s rows=%d %s", result.source, result.status, result.rows, result.message)
        results.append(result)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run all market-data collectors.")
    parser.add_argument("--sources", nargs="+", choices=SOURCES, default=SOURCES)
    parser.add_argument("--db", type=Path, default=Path("data/tgju.db"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    results = run_all(args.sources, args.db)
    for r in results:
        print(f"{r.source} {r.status} rows={r.rows}" + (f" ({r.message})" if r.message else ""))
    return 0 if all(r.status == "ok" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
