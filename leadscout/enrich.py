"""Read a lead's own website for a published email address.

Plain HTTP, no browser. Honors robots.txt and identifies itself. Not wired into the
dashboard yet.
"""
from __future__ import annotations

import re
import urllib.request
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

USER_AGENT = "lead-scout/0.1 (contact-page reader)"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
JUNK = ("example.", "sentry.", "wixpress.", "@2x", ".png", ".jpg", "your@", "name@")


def _allowed(url: str) -> bool:
    parts = urlparse(url)
    rp = RobotFileParser(f"{parts.scheme}://{parts.netloc}/robots.txt")
    try:
        rp.read()
    except Exception:
        return True  # no readable robots.txt means no stated restriction
    return rp.can_fetch(USER_AGENT, url)


def find_email(website: str) -> str:
    url = website if website.startswith("http") else f"https://{website}"
    if not _allowed(url):
        return ""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read(400_000).decode("utf-8", errors="ignore")
    except Exception:
        return ""
    for match in EMAIL_RE.findall(html):
        if not any(j in match.lower() for j in JUNK):
            return match.lower()
    return ""
