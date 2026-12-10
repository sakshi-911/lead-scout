"""Combine scraped lead CSVs into one file, removing rows that share a phone number, sorted by name.

Usage:
    python3 scripts/merge_dedupe_phone.py [input_dir] [output_csv]

Defaults: input_dir=~/Downloads, output_csv=<input_dir>/combined_leads.csv.
Only files named like "NN_*.csv" are read, so all_leads.csv and earlier outputs are never re-ingested.
The matching rules live in leadscout/exporter.py (combine_csvs), the same code the dashboard's "Combine" button uses.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from leadscout import exporter  # noqa: E402


def main() -> None:
    in_dir = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "Downloads"
    out = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else in_dir / "combined_leads.csv"
    files = sorted(in_dir.glob("[0-9][0-9]_*.csv"))
    rows, total = exporter.combine_csvs(files)
    exporter.write_combined_csv(out, rows)
    no_phone = sum(1 for r in rows if not r["phone"])
    print(f"files read:            {len(files)}")
    print(f"rows in:               {total}")
    print(f"duplicates removed:    {total - len(rows)}")
    print(f"rows out:              {len(rows)}  ({len(rows) - no_phone} unique phones + {no_phone} with no phone)")
    print(f"written to:            {out}")


if __name__ == "__main__":
    main()
