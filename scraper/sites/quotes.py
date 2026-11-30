"""Adapter for https://quotes.toscrape.com (a public scraping sandbox).

Crawl shape: listing pages only (10 quotes each, "Next" link).
"""
from __future__ import annotations

import hashlib
from urllib.parse import urljoin

import pandas as pd
from bs4 import BeautifulSoup

from .. import cleaning
from ..storage import utc_now
from .base import ParseResult, SiteAdapter


class QuotesAdapter(SiteAdapter):
    name = "quotes"
    base_url = "https://quotes.toscrape.com/"
    columns = ["text", "author", "tags", "page_url", "scraped_at"]
    dedup_keys = [["text", "author"]]

    def list_urls(self) -> list[tuple[str, str]]:
        return [(urljoin(self.base_url, "page/1/"), "list")]

    def parse(self, url: str, html: str, kind: str) -> ParseResult:
        soup = BeautifulSoup(html, "lxml")
        now = utc_now()
        records = []
        for q in soup.select("div.quote"):
            text = q.select_one("span.text")
            author = q.select_one("small.author")
            records.append({
                "text": text.get_text() if text else None,
                "author": author.get_text() if author else None,
                "tags": [t.get_text() for t in q.select("div.tags a.tag")],
                "page_url": url,
                "scraped_at": now,
            })
        links = []
        nxt = soup.select_one("ul.pager li.next a[href]")
        if nxt:
            links.append((urljoin(url, nxt["href"]), "list"))
        return ParseResult(records=records, links=links)

    def record_key(self, record: dict) -> str:
        raw = f"{record.get('author')}|{record.get('text')}".encode()
        return hashlib.sha1(raw).hexdigest()

    def clean(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return pd.DataFrame(columns=self.columns)
        out = pd.DataFrame({
            # strip the decorative curly quotes around each quote
            "text": cleaning.squish(df["text"]).str.strip("“”\""),
            "author": cleaning.squish(df["author"]),
            "tags": df["tags"].map(lambda t: ", ".join(x.strip() for x in t) if isinstance(t, list) else ""),
            "page_url": df["page_url"],
            "scraped_at": df["scraped_at"],
        })
        return cleaning.dedup(out, self.dedup_keys)[self.columns]
