"""CSV output: one file per query inside the run's folder, plus a deduped all_leads.csv."""
from __future__ import annotations

import csv
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path

from .models import clean_phone, clean_text
from .store import Store

COLS = ["name", "category", "phone", "address", "city", "website", "email", "rating", "reviews", "sources", "source_url"]


def slug(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit] or "query"


def combined_filename(run: dict) -> str:
    """'Patna, Bihar' -> 'patna-all-data.csv'; a run with no city falls back to its name."""
    city = (run["region"] or "").split(",")[0].strip() or run["name"]
    return f"{slug(city, 60)}-all-data.csv"


def query_filename(position: int, text: str) -> str:
    return f"{position:02d}_{slug(text)}.csv"


def _write(path: Path, header: list[str], rows: list[list]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, path)  # a download never sees a half-written file
    return path


def write_query_csv(store: Store, run: dict, query: dict) -> Path:
    rows = [[lead[c] for c in COLS] + [query["text"]] for lead in store.leads_for_query(query["id"])]
    return _write(Path(run["folder"]) / query_filename(query["position"], query["text"]), COLS + ["query"], rows)


def write_all_csv(store: Store, run: dict) -> Path:
    rows = [[lead[c] for c in COLS] + [lead["found_by_queries"]] for lead in store.all_leads_with_queries(run["id"])]
    return _write(Path(run["folder"]) / "all_leads.csv", COLS + ["found_by_queries"], rows)


def refresh_query_csvs(store: Store, run: dict) -> list[Path]:
    """Rewrite the CSV of every query that has leads, so a download is never stale."""
    return [write_query_csv(store, run, q) for q in store.queries(run["id"]) if store.leads_for_query(q["id"])]


def zip_query_csvs(paths: list[Path]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            z.write(p, p.name)
    return buf.getvalue()


def _phone_key(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)[-10:]
    return digits if len(digits) >= 8 else ""


def _split(value: str) -> list[str]:
    return [v for v in (value or "").split(",") if v]


def combine_csvs(paths: list[Path]) -> tuple[list[dict], int]:
    """Merge query CSVs into one list, dropping rows that share a phone number, sorted by name.

    Two rows are the same business when their phones match on the last 10 digits. The first row wins, blank
    fields are filled from later duplicates, and the queries that found it are unioned. Rows with no phone cannot
    be matched, so they are all kept. Returns (rows, rows read).
    """
    by_phone: dict[str, dict] = {}
    no_phone: list[dict] = []
    total = 0
    for path in paths:
        with Path(path).open(encoding="utf-8-sig", newline="") as fh:
            for raw in csv.DictReader(fh):
                total += 1
                row = {c: (raw.get(c) or "").strip() for c in COLS}
                row["phone"] = clean_phone(row["phone"])
                for c in ("name", "category", "address"):
                    row[c] = clean_text(row[c])
                query = (raw.get("query") or raw.get("found_by_queries") or "").strip()
                row["found_by_queries"] = query
                key = _phone_key(row["phone"])
                if not key:
                    no_phone.append(row)
                elif key not in by_phone:
                    by_phone[key] = row
                else:
                    into = by_phone[key]
                    for c in COLS:
                        if not into[c] and row[c]:
                            into[c] = row[c]
                    into["sources"] = ",".join(sorted(set(_split(into["sources"])) | set(_split(row["sources"]))))
                    into["found_by_queries"] = ",".join(dict.fromkeys(_split(into["found_by_queries"]) + _split(query)))
    rows = sorted(list(by_phone.values()) + no_phone, key=lambda r: (r["name"].casefold(), r["phone"]))
    return rows, total


def write_combined_csv(path: Path, rows: list[dict]) -> Path:
    return _write(path, COLS + ["found_by_queries"], [[r[c] for c in COLS + ["found_by_queries"]] for r in rows])
