from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Lead


class Source(ABC):
    """One website (or API) leads come from. The runner knows nothing about any site."""

    name: str

    @abstractmethod
    def url_for(self, query: str) -> str:
        """The first page to open for a query."""

    @abstractmethod
    def extract(self, driver, query: str) -> list[Lead]:
        """Called after the page loads. Scroll or paginate here, then return the leads."""
