"""The interface every site adapter implements.

To add a site: create `scraper/sites/<name>.py` with a subclass of
`SiteAdapter`, then register it in `scraper/sites/__init__.py`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import pandas as pd


@dataclass
class ParseResult:
    # Raw records found on the page (cleaned later, in clean()).
    records: list[dict] = field(default_factory=list)
    # Links to follow: (absolute_url, kind) where kind is 'list' or 'detail'.
    # Listing pages ('list') are what --limit counts.
    links: list[tuple[str, str]] = field(default_factory=list)


class SiteAdapter(ABC):
    name: str
    base_url: str
    columns: list[str]          # final column order for CSV / Sheets
    dedup_keys: list[list[str]]  # dedup passes, e.g. [["upc"], ["product_url"]]

    @abstractmethod
    def list_urls(self) -> list[tuple[str, str]]:
        """Seed URLs the crawl starts from, as (url, kind)."""

    @abstractmethod
    def parse(self, url: str, html: str, kind: str) -> ParseResult:
        """Extract raw records and follow-up links from one page."""

    @abstractmethod
    def record_key(self, record: dict) -> str:
        """Stable unique key for a raw record (used for checkpoint upserts)."""

    @abstractmethod
    def clean(self, df: pd.DataFrame) -> pd.DataFrame:
        """Turn raw records into the final typed table."""
