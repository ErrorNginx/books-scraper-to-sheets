"""Adapter for https://books.toscrape.com (a public scraping sandbox).

Crawl shape: listing pages (20 books each, "next" link for pagination)
-> one detail page per book. All output fields come from the detail page.
"""
from __future__ import annotations

from urllib.parse import urljoin

import pandas as pd
from bs4 import BeautifulSoup

from .. import cleaning
from ..storage import utc_now
from .base import ParseResult, SiteAdapter


class BooksAdapter(SiteAdapter):
    name = "books"
    base_url = "https://books.toscrape.com/"
    columns = [
        "title", "price_gbp", "rating", "in_stock", "stock_count",
        "category", "upc", "product_url", "image_url", "scraped_at",
    ]
    dedup_keys = [["upc"], ["product_url"]]

    def list_urls(self) -> list[tuple[str, str]]:
        return [(urljoin(self.base_url, "catalogue/page-1.html"), "list")]

    def parse(self, url: str, html: str, kind: str) -> ParseResult:
        soup = BeautifulSoup(html, "lxml")
        if kind == "list":
            return self._parse_listing(url, soup)
        return self._parse_detail(url, soup)

    def _parse_listing(self, url: str, soup: BeautifulSoup) -> ParseResult:
        links: list[tuple[str, str]] = []
        for a in soup.select("article.product_pod h3 a[href]"):
            links.append((urljoin(url, a["href"]), "detail"))
        nxt = soup.select_one("ul.pager li.next a[href]")
        if nxt:
            links.append((urljoin(url, nxt["href"]), "list"))
        return ParseResult(links=links)

    def _parse_detail(self, url: str, soup: BeautifulSoup) -> ParseResult:
        main = soup.select_one("div.product_main")
        if main is None:
            raise ValueError(f"not a product page: {url}")
        table = {
            th.get_text(strip=True): td.get_text(strip=True)
            for th, td in (
                (tr.find("th"), tr.find("td")) for tr in soup.select("table.table-striped tr")
            )
            if th and td
        }
        crumbs = soup.select("ul.breadcrumb li a")
        rating = main.select_one("p.star-rating")
        img = soup.select_one("#product_gallery img[src]") or soup.select_one("div.item.active img[src]")
        price = main.select_one("p.price_color")
        record = {
            "title": main.h1.get_text() if main.h1 else None,
            "price_raw": price.get_text() if price else table.get("Price (incl. tax)"),
            "rating_raw": " ".join(rating.get("class", [])) if rating else None,
            "availability_raw": table.get("Availability")
            or (main.select_one("p.availability").get_text() if main.select_one("p.availability") else None),
            # breadcrumb: Home > Books > <Category> > <title>
            "category": crumbs[-1].get_text() if len(crumbs) >= 3 else None,
            "upc": table.get("UPC"),
            "product_url": url,
            "image_url": urljoin(url, img["src"]) if img else None,
            "scraped_at": utc_now(),
        }
        return ParseResult(records=[record])

    def record_key(self, record: dict) -> str:
        return record.get("upc") or record["product_url"]

    def clean(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return pd.DataFrame(columns=self.columns)
        out = pd.DataFrame({
            "title": cleaning.squish(df["title"]),
            "price_gbp": cleaning.parse_price(df["price_raw"]),
            "rating": cleaning.parse_rating(df["rating_raw"]),
            "in_stock": cleaning.parse_in_stock(df["availability_raw"]),
            "stock_count": cleaning.parse_stock_count(df["availability_raw"]),
            "category": cleaning.squish(df["category"]),
            "upc": cleaning.squish(df["upc"]),
            "product_url": cleaning.squish(df["product_url"]),
            "image_url": cleaning.squish(df["image_url"]),
            "scraped_at": df["scraped_at"],
        })
        return cleaning.dedup(out, self.dedup_keys)[self.columns]
