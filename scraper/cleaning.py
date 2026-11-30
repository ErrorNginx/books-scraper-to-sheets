"""Shared pandas cleaning helpers used by the site adapters."""
from __future__ import annotations

import re

import pandas as pd

RATING_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def squish(series: pd.Series) -> pd.Series:
    """Trim and collapse internal whitespace; keep missing values as NA."""
    return series.astype("string").str.replace(r"\s+", " ", regex=True).str.strip()


def parse_price(series: pd.Series) -> pd.Series:
    """'£51.77' / 'Â£51.77' / '1,234.50' -> 51.77 (float)."""
    cleaned = squish(series).str.replace(r"[^0-9.\-]", "", regex=True)
    return pd.to_numeric(cleaned, errors="coerce").astype("float64")


def parse_rating(series: pd.Series) -> pd.Series:
    """'Three' / 'star-rating Three' -> 3 (nullable int)."""
    def one(value):
        if value is None or pd.isna(value):
            return pd.NA
        for token in str(value).lower().split():
            if token in RATING_WORDS:
                return RATING_WORDS[token]
        return pd.NA

    return series.map(one).astype("Int64")


_STOCK_RE = re.compile(r"\((\d+)\s+available\)", re.I)


def parse_stock_count(series: pd.Series) -> pd.Series:
    """'In stock (22 available)' -> 22; 'Out of stock' -> 0."""
    def one(value):
        if value is None or pd.isna(value):
            return pd.NA
        m = _STOCK_RE.search(str(value))
        if m:
            return int(m.group(1))
        return 0 if "out of stock" in str(value).lower() else pd.NA

    return series.map(one).astype("Int64")


def parse_in_stock(series: pd.Series) -> pd.Series:
    s = squish(series).str.lower()
    return s.str.startswith("in stock").fillna(False).astype(bool)


def dedup(df: pd.DataFrame, key_sets: list[list[str]]) -> pd.DataFrame:
    """Drop duplicates for each key set in turn, ignoring rows whose key is empty."""
    for keys in key_sets:
        has_key = df[keys].notna().all(axis=1)
        df = pd.concat(
            [df[has_key].drop_duplicates(subset=keys, keep="first"), df[~has_key]]
        ).sort_index()
    return df.reset_index(drop=True)
