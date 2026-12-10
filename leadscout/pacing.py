"""Polite pacing: random gaps, a daily page cap, and backoff after errors.

This is rate limiting, not disguise. It keeps the tool from hammering a site.
"""
from __future__ import annotations

import random
import time


class Throttle:
    def __init__(self, min_s: float, max_s: float, daily_cap: int, pages_today: int = 0):
        self.min_s, self.max_s = min_s, max_s
        self.daily_cap = daily_cap
        self.pages = pages_today
        self._errors = 0

    def has_budget(self) -> bool:
        return self.pages < self.daily_cap

    def wait(self) -> float:
        delay = random.uniform(self.min_s, self.max_s) * (2 ** min(self._errors, 4))
        time.sleep(delay)
        return delay

    def page_loaded(self) -> None:
        self.pages += 1
        self._errors = 0

    def backoff(self) -> None:
        self._errors += 1
