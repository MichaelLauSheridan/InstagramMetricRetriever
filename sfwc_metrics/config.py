"""Where local data lives. Override with the SFWC_DATA_DIR environment variable."""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    d = Path(os.environ.get("SFWC_DATA_DIR") or PROJECT_DIR / "data")
    (d / "sources").mkdir(parents=True, exist_ok=True)
    (d / "exports").mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "sfwc_metrics.db"
