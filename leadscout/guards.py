"""If a site asks whether we are a person, stop. Never solve or route around it."""
from __future__ import annotations

BLOCK_MARKERS = (
    "unusual traffic",
    "verify you are human",
    "verify you're human",
    "are you a robot",
    "captcha",
    "access denied",
    "too many requests",
)


class Blocked(Exception):
    pass


def check_blocked(driver) -> None:
    html = (driver.page_source or "").lower()
    title = (driver.title or "").lower()
    for marker in BLOCK_MARKERS:
        if marker in title or marker in html[:20000]:
            raise Blocked(f"site showed '{marker}'")
