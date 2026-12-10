"""A source described entirely in config: a URL template and CSS selectors.

Pointing the tool at a new directory means editing config.yaml, not code.
"""
from __future__ import annotations

import random
import time
from urllib.parse import quote_plus

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By

from ..models import Lead
from .base import Source


class SelectorSource(Source):
    def __init__(self, cfg: dict):
        self.name = cfg["name"]
        self.url_template = cfg["url_template"]          # e.g. https://example.com/search?q={q}
        self.sel = cfg["selectors"]                      # card, name, and optional fields
        self.max_pages = int(cfg.get("max_pages", 3))

    def url_for(self, query: str) -> str:
        return self.url_template.format(q=quote_plus(query))

    def extract(self, driver, query: str) -> list[Lead]:
        leads: list[Lead] = []
        for page in range(self.max_pages):
            for card in driver.find_elements(By.CSS_SELECTOR, self.sel["card"]):
                lead = self._parse_card(card, query, driver.current_url)
                if lead:
                    leads.append(lead)
            if not self._next_page(driver):
                break
            time.sleep(random.uniform(2, 5))
        return leads

    def _parse_card(self, card, query: str, url: str) -> Lead | None:
        name = self._text(card, "name")
        if not name:
            return None
        return Lead(
            name=name,
            category=self._text(card, "category"),
            address=self._text(card, "address"),
            city=self._text(card, "city"),
            phone=self._text(card, "phone"),
            website=self._attr(card, "website", "href"),
            source=self.name,
            source_url=url,
        )

    def _text(self, root, field: str) -> str:
        css = self.sel.get(field)
        if not css:
            return ""
        try:
            return root.find_element(By.CSS_SELECTOR, css).text.strip()
        except NoSuchElementException:
            return ""

    def _attr(self, root, field: str, attr: str) -> str:
        css = self.sel.get(field)
        if not css:
            return ""
        try:
            return (root.find_element(By.CSS_SELECTOR, css).get_attribute(attr) or "").strip()
        except NoSuchElementException:
            return ""

    def _next_page(self, driver) -> bool:
        css = self.sel.get("next_page")
        if not css:
            return False
        try:
            driver.find_element(By.CSS_SELECTOR, css).click()
            return True
        except NoSuchElementException:
            return False
