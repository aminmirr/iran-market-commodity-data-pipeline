"""Shared constants and task bodies for the market DAGs."""
from __future__ import annotations

import sys
from pathlib import Path

from airflow.sdk import Asset

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TGJU_DB = REPO_ROOT / "data" / "tgju.db"
BACKUP_DIR = REPO_ROOT / "backups"
DB_POOL = "tgju_db"
TIMEZONE = "Asia/Tehran"

TGJU_ASSET = Asset("tgju_db")


def tehran_today():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(TIMEZONE)).date()
