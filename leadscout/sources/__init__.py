from __future__ import annotations

from .base import Source
from .selector_source import SelectorSource

# Register a new source type here; config picks it with `type:`.
SOURCE_TYPES = {"selector": SelectorSource}

try:  # a site-specific source kept on my own machine, not in the public repo
    from .google_maps import GoogleMapsSource
    SOURCE_TYPES["google_maps"] = GoogleMapsSource
except ImportError:
    pass


def build_source(cfg: dict) -> Source:
    kind = cfg.get("type", "selector")
    if kind not in SOURCE_TYPES:
        raise ValueError(f"unknown source type '{kind}' (have: {', '.join(SOURCE_TYPES)})")
    return SOURCE_TYPES[kind](cfg)
