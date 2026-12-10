from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse


def clean_phone(raw: str) -> str:
    """Indian numbers become +91XXXXXXXXXX; anything else is kept as digits with its own prefix."""
    s = (raw or "").strip()
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    if s.startswith("+"):
        return "+" + digits
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "+91" + digits[1:]
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    return digits


def clean_text(raw: str) -> str:
    """Google Maps draws its little icons with private-use characters; they copy out as boxes. Drop them."""
    s = "".join(ch for ch in (raw or "") if unicodedata.category(ch) != "Co")
    return " ".join(s.split()).strip(" ·")


@dataclass
class Lead:
    name: str
    category: str = ""
    address: str = ""
    city: str = ""
    phone: str = ""
    website: str = ""
    email: str = ""
    rating: float | None = None
    reviews: int | None = None
    source: str = ""
    source_url: str = ""

    def cleaned(self) -> "Lead":
        self.name = clean_text(self.name)
        self.category = clean_text(self.category)
        self.address = clean_text(self.address)
        self.phone = clean_phone(self.phone)
        self.website = self.website.strip()
        return self

    def has_contact(self) -> bool:
        return bool(self.phone or self.website or self.email)

    def dedupe_key(self) -> str:
        """The same business found by two queries or two sites must collapse to one row."""
        domain = urlparse(self.website if "//" in self.website else f"//{self.website}").netloc
        domain = domain.lower().removeprefix("www.")
        if domain:
            return f"d:{domain}"
        digits = re.sub(r"\D", "", self.phone)[-10:]
        if len(digits) >= 8:
            return f"p:{digits}"
        return f"n:{self.name.strip().lower()}|{self.city.strip().lower()}"
