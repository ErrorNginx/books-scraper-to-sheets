import pandas as pd

from scraper.sites.books import BooksAdapter
from scraper.sites.quotes import QuotesAdapter

BOOKS_P1 = "https://books.toscrape.com/catalogue/page-1.html"
BOOKS_P50 = "https://books.toscrape.com/catalogue/page-50.html"
BOOK_URL = "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"


def test_books_listing_links_and_pagination(fixture_html):
    res = BooksAdapter().parse(BOOKS_P1, fixture_html("books_list_page1.html"), "list")
    details = [u for u, k in res.links if k == "detail"]
    lists = [u for u, k in res.links if k == "list"]
    assert len(details) == 20
    assert details[0] == BOOK_URL
    assert lists == ["https://books.toscrape.com/catalogue/page-2.html"]
    assert res.records == []


def test_books_last_page_has_no_next(fixture_html):
    res = BooksAdapter().parse(BOOKS_P50, fixture_html("books_list_page50.html"), "list")
    assert [u for u, k in res.links if k == "list"] == []
    assert len([u for u, k in res.links if k == "detail"]) == 20


def test_books_detail_parse_and_clean(fixture_html):
    adapter = BooksAdapter()
    res = adapter.parse(BOOK_URL, fixture_html("books_detail.html"), "detail")
    assert len(res.records) == 1
    df = adapter.clean(pd.DataFrame(res.records))
    row = df.iloc[0]
    assert list(df.columns) == adapter.columns
    assert row.title == "A Light in the Attic"
    assert row.price_gbp == 51.77
    assert row.rating == 3
    assert bool(row.in_stock) is True
    assert row.stock_count == 22
    assert row.category == "Poetry"
    assert row.upc == "a897fe39b1053632"
    assert row.product_url == BOOK_URL
    assert row.image_url == (
        "https://books.toscrape.com/media/cache/fe/72/fe72f0532301ec28892ae79a629a293c.jpg"
    )
    assert adapter.record_key(res.records[0]) == "a897fe39b1053632"


def test_books_detail_rejects_non_product_page(fixture_html):
    import pytest
    with pytest.raises(ValueError):
        BooksAdapter().parse(BOOKS_P1, fixture_html("books_list_page1.html"), "detail")


def test_quotes_page_parse_and_clean(fixture_html):
    adapter = QuotesAdapter()
    url = "https://quotes.toscrape.com/page/1/"
    res = adapter.parse(url, fixture_html("quotes_page1.html"), "list")
    assert len(res.records) == 10
    assert res.links == [("https://quotes.toscrape.com/page/2/", "list")]
    df = adapter.clean(pd.DataFrame(res.records))
    first = df.iloc[0]
    assert first.author == "Albert Einstein"
    assert first.text.startswith("The world as we have created it")
    assert not first.text.startswith("“")
    assert first.tags == "change, deep-thoughts, thinking, world"
    assert first.page_url == url


def test_quotes_last_page_has_no_next(fixture_html):
    res = QuotesAdapter().parse("https://quotes.toscrape.com/page/10/",
                                fixture_html("quotes_page10.html"), "list")
    assert res.links == []
    assert len(res.records) == 10
