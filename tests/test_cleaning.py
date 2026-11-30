import pandas as pd

from scraper import cleaning
from scraper.sites.books import BooksAdapter


def test_parse_price_handles_currency_and_mojibake():
    s = pd.Series(["£51.77", "Â£13.99", "  £1,234.50 ", None])
    out = cleaning.parse_price(s).tolist()
    assert out[:3] == [51.77, 13.99, 1234.5]
    assert pd.isna(out[3])


def test_parse_rating_words():
    s = pd.Series(["star-rating One", "Five", "star-rating", None])
    out = cleaning.parse_rating(s)
    assert out.iloc[0] == 1 and out.iloc[1] == 5
    assert pd.isna(out.iloc[2]) and pd.isna(out.iloc[3])


def test_stock_parsing():
    s = pd.Series(["In stock (22 available)", "Out of stock", "  In stock (1 available) "])
    assert cleaning.parse_stock_count(s).tolist() == [22, 0, 1]
    assert cleaning.parse_in_stock(s).tolist() == [True, False, True]


def test_squish_trims_and_collapses():
    assert cleaning.squish(pd.Series(["  a \n  b  "])).tolist() == ["a b"]


def test_books_clean_dedups_by_upc_and_url():
    base = {
        "title": " T ", "price_raw": "£1.00", "rating_raw": "star-rating Two",
        "availability_raw": "In stock (3 available)", "category": "X",
        "image_url": "i", "scraped_at": "2026-01-01T00:00:00+00:00",
    }
    raw = pd.DataFrame([
        {**base, "upc": "A", "product_url": "u1"},
        {**base, "upc": "A", "product_url": "u2"},   # same UPC -> dropped
        {**base, "upc": None, "product_url": "u1"},  # same URL -> dropped
        {**base, "upc": "B", "product_url": "u3"},
    ])
    df = BooksAdapter().clean(raw)
    assert df["product_url"].tolist() == ["u1", "u3"]
    assert df["title"].tolist() == ["T", "T"]
