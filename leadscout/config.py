from __future__ import annotations

import os
from pathlib import Path

import yaml


def config_path() -> Path:
    return Path(os.environ.get("LEADSCOUT_CONFIG", "config.yaml"))


def load(path: str | Path | None = None) -> dict:
    with open(path or config_path(), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for key in ("sources", "pacing", "browser", "storage"):
        if key not in cfg:
            raise ValueError(f"config is missing the '{key}' section")
    if not cfg["sources"]:
        raise ValueError("config 'sources' is empty: add at least one site")
    return cfg
