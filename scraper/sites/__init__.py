"""Site registry. Adding a site = one new adapter file + one line here."""
from __future__ import annotations

from .base import ParseResult, SiteAdapter
from .books import BooksAdapter
from .quotes import QuotesAdapter

SITES: dict[str, type[SiteAdapter]] = {
    BooksAdapter.name: BooksAdapter,
    QuotesAdapter.name: QuotesAdapter,
}

__all__ = ["SITES", "SiteAdapter", "ParseResult"]
