"""Turn 'find me all retail shops in Patna' into a capped list of search queries, using Claude.

Calls the `claude` command headlessly, so it runs on your Claude subscription. Nothing is invented if Claude is unavailable: the dashboard shows
the error and you can type queries by hand.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PROMPT = """You write search queries that will be typed into map and business-directory sites to find local businesses.

What the user wants to find: {request}
Region: {region}

Return at most {n} distinct queries as a JSON array of strings, and nothing else.
- Each query is a business type plus a place, like "pharmacy Patna" or "kirana store Boring Road Patna".
- Cover the different kinds of business the request includes, using the names people in this region actually use
  (for example "kirana store", "provision store" and "general store" are all one thing).
- If there is room under the limit, spread queries across different neighbourhoods or towns of the region.
- No duplicates, no commentary, no markdown."""


class QueryGenError(Exception):
    pass


def find_claude() -> str:
    path = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
    if not Path(path).exists():
        raise QueryGenError("The claude command was not found. Install Claude Code and run 'claude login'.")
    return path


def parse_queries(text: str, n: int) -> list[str]:
    """Pull the JSON array out of Claude's reply; keep strings, drop repeats, cap at n."""
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        raise QueryGenError("Claude did not return a list of queries.")
    try:
        items = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise QueryGenError(f"Claude's list could not be read: {e}") from e
    seen, out = set(), []
    for item in items:
        if not isinstance(item, str):
            continue
        q = " ".join(item.split())
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    if not out:
        raise QueryGenError("Claude returned an empty list.")
    return out[:n]


DEMO_AREAS = ("", "Main Road", "Station Road", "Market", "Bus Stand", "Old City", "New Colony", "Civil Lines", "Bazaar", "Ring Road")


def template_queries(request: str, region: str, n: int) -> list[str]:
    """The public demo's stand-in for Claude: each business type in the request, times areas of the place.

    No network and no API key, so nobody can run up a bill through the demo.
    """
    text = " ".join(request.split())
    text = re.sub(r"^(please\s+)?(find|get|show|search|list)(\s+me)?(\s+all)?(\s+the)?\s+", "", text, flags=re.I)
    place = region.split(",")[0].strip()
    m = re.search(r"\s+(?:in|near|around)\s+(.+)$", text, flags=re.I)
    if m:
        place = place or m.group(1).split(",")[0].strip()
        text = text[: m.start()]
    kinds = [k.strip() for k in re.split(r",|&|/|\band\b|\bor\b", text, flags=re.I) if k.strip()] or ["shops"]
    place = place or "Mockpur"
    out = [" ".join(f"{kind} {area} {place}".split()) for area in DEMO_AREAS for kind in kinds]
    return parse_queries(json.dumps(out), n)


def generate(request: str, region: str, n: int, timeout: int = 180) -> list[str]:
    prompt = PROMPT.format(request=request.strip(), region=region.strip() or "not given", n=n)
    try:
        proc = subprocess.run(
            [find_claude(), "-p", "--output-format", "json"],
            input=prompt, capture_output=True, text=True, timeout=timeout, cwd=tempfile.gettempdir(),
        )
    except subprocess.TimeoutExpired as e:
        raise QueryGenError("Claude took too long to answer. Try again.") from e
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:200]
        raise QueryGenError(f"Claude failed (run 'claude login' if you are signed out): {detail}")
    try:
        reply = json.loads(proc.stdout).get("result", "")
    except json.JSONDecodeError:
        reply = proc.stdout
    return parse_queries(reply, n)
