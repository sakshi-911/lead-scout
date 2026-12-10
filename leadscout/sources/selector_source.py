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

# Read every card on the page in one WebDriver call. Asking for each field separately costs one round trip per
# field per card (about 40 per page), which is most of a page's time on a small server.
READ_CARDS_JS = """
const [cardCss, fields] = arguments;
return Array.from(document.querySelectorAll(cardCss), (card) => {
  const row = {};
  for (const [key, css, attr] of fields) {
    const el = card.querySelector(css);
    row[key] = !el ? "" : attr ? (el[attr] || el.getAttribute(attr) || "") : (el.innerText || "");
  }
  return row;
});
"""
FIELDS = (("name", None), ("category", None), ("address", None), ("city", None), ("phone", None), ("website", "href"))


class SelectorSource(Source):
    def __init__(self, cfg: dict):
        self.name = cfg["name"]
        self.url_template = cfg["url_template"]          # e.g. https://example.com/search?q={q}
        self.sel = cfg["selectors"]                      # card, name, and optional fields
        self.max_pages = int(cfg.get("max_pages", 3))

    def url_for(self, query: str) -> str:
        return self.url_template.format(q=quote_plus(query))

    def extract(self, driver, query: str) -> list[Lead]:
        fields = [[key, self.sel[key], attr] for key, attr in FIELDS if self.sel.get(key)]
        leads: list[Lead] = []
        for page in range(self.max_pages):
            url = driver.current_url
            for row in driver.execute_script(READ_CARDS_JS, self.sel["card"], fields):
                lead = self._lead(row, url)
                if lead:
                    leads.append(lead)
            if not self._next_page(driver):
                break
            time.sleep(random.uniform(2, 5))
        return leads

    def _lead(self, row: dict, url: str) -> Lead | None:
        name = (row.get("name") or "").strip()
        if not name:
            return None
        get = lambda key: (row.get(key) or "").strip()  # noqa: E731
        return Lead(name=name, category=get("category"), address=get("address"), city=get("city"),
                    phone=get("phone"), website=get("website"), source=self.name, source_url=url)

    def _next_page(self, driver) -> bool:
        css = self.sel.get("next_page")
        if not css:
            return False
        try:
            driver.find_element(By.CSS_SELECTOR, css).click()
            return True
        except NoSuchElementException:
            return False
