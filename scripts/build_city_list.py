"""Build reference/india_cities.csv: Indian cities and towns, to plan which to scrape next.

Usage:
    python3 scripts/build_city_list.py [output_csv] [min_population]

Two sources, merged:
  1. Wikipedia's "List of cities in India by population": every city with 100,000+ people, Census of India 2011
     (city / municipal-corporation population). These rows are the base and are never replaced.
  2. GeoNames (geonames.org, CC BY 4.0), populated places in India with min_population or more people
     (default 20,000). A GeoNames place is skipped when it is already in the base list (same name and state,
     or within 5 km of a base city) or when it is a neighbourhood of a very large city (within 20 km of a base
     city of 2,000,000+). Neighbourhood-type records (feature codes PPLX, PPLL and so on) are ignored.
Both are downloaded fresh each run; the downloaded files are only read as text, never executed.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
import unicodedata
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

URL = ("https://en.wikipedia.org/w/api.php?action=parse&page=List_of_cities_in_India_by_population"
       "&prop=text&format=json&formatversion=2&redirects=1")
GEONAMES = "https://download.geonames.org/export/dump/"
UA = {"User-Agent": "lead-scout-research/1.0 (personal project)"}
OUT = Path(__file__).resolve().parent.parent / "reference" / "india_cities.csv"
MIN_POP = 20_000
TOWN_CODES = {"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLC", "PPLG"}  # towns and cities, not neighbourhood sections
SAME_PLACE_KM = 5          # a GeoNames place this close to a base city is the same place or part of it
SUBURB_POP = 2_000_000     # a place near a city this big is treated as one of its neighbourhoods...
SUBURB_KM = (20, 30)       # ...within 20 km, or 30 km around the 5M+ metros
TWIN_KM, TWIN_POP = 25, 0.005  # the same population (within 0.5%) within 25 km is one place listed under two names
SKIP_STATES = {"Delhi"}    # every place here is part of the one Delhi city already in the base list

# The usual "Tier 1" metro set. Everything else is split by city population below.
METROS = {"Mumbai", "Delhi", "Kolkata", "Chennai", "Bengaluru", "Hyderabad", "Ahmedabad", "Pune"}

REGION = {
    "Andhra Pradesh": "South", "Karnataka": "South", "Kerala": "South", "Puducherry": "South",
    "Tamil Nadu": "South", "Telangana": "South",
    "Bihar": "East", "Jharkhand": "East", "Odisha": "East", "West Bengal": "East",
    "Chhattisgarh": "Central", "Madhya Pradesh": "Central",
    "Gujarat": "West", "Maharashtra": "West",
    "Assam": "North-East", "Manipur": "North-East", "Mizoram": "North-East", "Tripura": "North-East",
    "Chandigarh": "North", "Delhi": "North", "Haryana": "North", "Himachal Pradesh": "North",
    "Jammu and Kashmir": "North", "Punjab": "North", "Rajasthan": "North", "Uttar Pradesh": "North",
    "Uttarakhand": "North", "Ladakh": "North",
    "Sikkim": "North-East", "Meghalaya": "North-East", "Nagaland": "North-East", "Arunachal Pradesh": "North-East",
    "Goa": "West", "Dadra and Nagar Haveli and Daman and Diu": "West",
    "Andaman and Nicobar": "South", "Lakshadweep": "South",
}


class _Tables(HTMLParser):
    """Collects every table as a list of rows of cell text."""

    def __init__(self):
        super().__init__()
        self.tables, self.row, self.cell, self.depth, self.skip = [], None, None, 0, 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
            self.depth += 1
        elif tag == "tr" and self.depth:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag in ("sup", "style", "script") and self.cell is not None:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("sup", "style", "script") and self.skip:
            self.skip -= 1
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.tables[-1].append(self.row)
            self.row = None
        elif tag == "table":
            self.depth -= 1

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)


def size_band(pop: int) -> str:
    if pop >= 1_000_000:
        return "Very large city (1M+)"
    if pop >= 500_000:
        return "Large city (500k-1M)"
    if pop >= 250_000:
        return "Medium city (250k-500k)"
    if pop >= 100_000:
        return "Small city (100k-250k)"
    if pop >= 50_000:
        return "Town (50k-100k)"
    return "Small town (20k-50k)"


def tier(city: str, pop: int) -> int:
    if city in METROS:
        return 1
    if pop >= 500_000:
        return 2
    return 3 if pop >= 100_000 else 4


def norm(name: str) -> str:
    """'Hazāribāgh' and 'hazaribagh ' compare equal."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower())


def km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as resp:
        return resp.read()


def census_cities() -> list[dict]:
    """The base list: every city with 100,000+ people, Census 2011."""
    html = json.loads(fetch(URL))["parse"]["text"]
    parser = _Tables()
    parser.feed(html)
    table = max(parser.tables, key=len)  # the city table is by far the longest on the page
    out = []
    for r in table:
        if len(r) != 6 or not re.fullmatch(r"[\d,]+", r[2]):
            continue
        name, state, pop, _pop2001, _chg, loc = r
        lat_lon = re.search(r"(-?\d+\.\d+); (-?\d+\.\d+)\s*$", loc)
        if not lat_lon:
            continue
        out.append({"city": re.sub(r"\s*\(town\)", "", name.replace("\u2021", "")).strip(), "state": state,
                    "population": int(pop.replace(",", "")), "lat": float(lat_lon.group(1)), "lon": float(lat_lon.group(2)),
                    "source": "Census 2011"})
    return out


def geonames_towns(min_pop: int) -> list[dict]:
    """Populated places in India with min_pop or more people, from GeoNames."""
    states = {}
    for line in fetch(GEONAMES + "admin1CodesASCII.txt").decode("utf-8").splitlines():
        code, name, *_ = line.split("\t")
        if code.startswith("IN."):
            states[code[3:]] = name
    out = []
    with zipfile.ZipFile(io.BytesIO(fetch(GEONAMES + "IN.zip"))) as z, z.open("IN.txt") as fh:
        for raw in io.TextIOWrapper(fh, encoding="utf-8"):
            f = raw.rstrip("\n").split("\t")
            if len(f) < 15 or f[6] != "P" or f[7] not in TOWN_CODES or not f[14].isdigit() or int(f[14]) < min_pop:
                continue
            state = states.get(f[10], "")
            if state:
                out.append({"city": f[2].strip() or f[1].strip(), "state": state, "population": int(f[14]),
                            "lat": float(f[4]), "lon": float(f[5]), "source": "GeoNames"})
    return out


def merge(base: list[dict], towns: list[dict]) -> tuple[list[dict], dict]:
    """Add towns to the base list, leaving out ones the base already covers."""
    known = {(norm(c["city"]), c["state"]) for c in base}
    big = [c for c in base if c["population"] >= SUBURB_POP]
    skipped = {"duplicate": 0, "same place": 0, "metro neighbourhood": 0}
    added: dict[tuple[str, str], dict] = {}

    def near(t, c, radius):
        return km(t["lat"], t["lon"], c["lat"], c["lon"]) < radius

    def twin(t, c):  # same people counted under two names, close together
        return abs(t["population"] - c["population"]) <= TWIN_POP * c["population"] and near(t, c, TWIN_KM)

    for t in sorted(towns, key=lambda t: -t["population"]):
        key = (norm(t["city"]), t["state"])
        if key in known or key in added:
            skipped["duplicate"] += 1
        elif t["state"] in SKIP_STATES:
            skipped["metro neighbourhood"] += 1
        elif any(near(t, c, SAME_PLACE_KM) or twin(t, c) for c in base) or any(twin(t, c) for c in added.values()):
            skipped["same place"] += 1
        elif any(near(t, c, SUBURB_KM[c["population"] >= 5_000_000]) for c in big):
            skipped["metro neighbourhood"] += 1
        else:
            added[key] = t
    return base + list(added.values()), skipped


def main() -> None:
    out = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else OUT
    min_pop = int(sys.argv[2]) if len(sys.argv) > 2 else MIN_POP
    base = census_cities()
    cities, skipped = merge(base, geonames_towns(min_pop))
    missing = {c["state"] for c in cities} - set(REGION)
    if missing:
        raise SystemExit(f"No region set for: {sorted(missing)}. Add them to REGION.")
    cities.sort(key=lambda c: -c["population"])
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["rank", "city", "state", "region", "population", "population_source", "size_band", "tier",
                    "search_region", "latitude", "longitude"])
        for i, c in enumerate(cities, 1):
            p = c["population"]
            w.writerow([i, c["city"], c["state"], REGION[c["state"]], p, c["source"], size_band(p), tier(c["city"], p),
                        f'{c["city"]}, {c["state"]}', f'{c["lat"]:.4f}', f'{c["lon"]:.4f}'])
    print(f"{len(cities)} cities and towns written to {out}")
    print(f"  {len(base)} from the Census (100k+), {len(cities) - len(base)} added from GeoNames ({min_pop:,}+ people)")
    print("  GeoNames places left out:", ", ".join(f"{n} {why}" for why, n in skipped.items()))


if __name__ == "__main__":
    main()
