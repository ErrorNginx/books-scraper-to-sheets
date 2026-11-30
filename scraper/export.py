"""Build the cleaned DataFrame from the checkpoint store and write CSV."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .sites.base import SiteAdapter
from .storage import Store


def build_table(adapter: SiteAdapter, store: Store) -> pd.DataFrame:
    raw = pd.DataFrame(store.records(adapter.name))
    return adapter.clean(raw)


def write_csv(df: pd.DataFrame, output_dir: Path, site: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{site}.csv"
    df.to_csv(path, index=False, encoding="utf-8")
    return path


def write_failed_csv(store: Store, output_dir: Path, site: str) -> Path | None:
    rows = store.failed(site)
    path = output_dir / f"{site}_failed_urls.csv"
    if not rows:
        path.unlink(missing_ok=True)
        return None
    pd.DataFrame(rows, columns=["url", "error"]).to_csv(path, index=False)
    return path
