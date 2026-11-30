"""SQLite checkpoint store: URL frontier, scraped records, failed URLs.

Every fetched page is committed together with the records and links it
produced, so stopping the process (Ctrl+C) at any point loses at most the
page that was in flight. On the next run only `pending` URLs are fetched.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS urls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    site        TEXT NOT NULL,
    url         TEXT NOT NULL,
    kind        TEXT NOT NULL,              -- 'list' or 'detail'
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | done | failed | blocked
    fetched_at  TEXT,
    UNIQUE (site, url)
);
CREATE INDEX IF NOT EXISTS idx_urls_site_status ON urls (site, status);

CREATE TABLE IF NOT EXISTS records (
    site        TEXT NOT NULL,
    record_key  TEXT NOT NULL,
    source_url  TEXT NOT NULL,
    data        TEXT NOT NULL,              -- JSON
    scraped_at  TEXT NOT NULL,
    PRIMARY KEY (site, record_key)
);

CREATE TABLE IF NOT EXISTS failed_urls (
    site        TEXT NOT NULL,
    url         TEXT NOT NULL,
    error       TEXT NOT NULL,
    failed_at   TEXT NOT NULL,
    PRIMARY KEY (site, url)
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- frontier -----------------------------------------------------------
    def add_urls(self, site: str, urls: Iterable[tuple[str, str]]) -> int:
        cur = self.conn.executemany(
            "INSERT OR IGNORE INTO urls (site, url, kind) VALUES (?, ?, ?)",
            [(site, u, kind) for u, kind in urls],
        )
        return cur.rowcount

    def next_pending(self, site: str, list_limit: int | None = None) -> tuple[str, str] | None:
        """Oldest pending URL. With `list_limit`, listing pages beyond the
        first N fetched are skipped (left pending for a later full run)."""
        if list_limit is not None and self.count(site, kind="list", status="done") >= list_limit:
            row = self.conn.execute(
                "SELECT url, kind FROM urls WHERE site=? AND status='pending' AND kind!='list' "
                "ORDER BY id LIMIT 1",
                (site,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT url, kind FROM urls WHERE site=? AND status='pending' ORDER BY id LIMIT 1",
                (site,),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def count(self, site: str, kind: str | None = None, status: str | None = None) -> int:
        sql, args = "SELECT COUNT(*) FROM urls WHERE site=?", [site]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if status:
            sql += " AND status=?"
            args.append(status)
        return self.conn.execute(sql, args).fetchone()[0]

    # -- results ------------------------------------------------------------
    def complete(
        self,
        site: str,
        url: str,
        records: list[tuple[str, dict]],
        new_urls: list[tuple[str, str]],
    ) -> None:
        """Atomically store a page's records + discovered links and mark it done."""
        now = utc_now()
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO records (site, record_key, source_url, data, scraped_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [(site, key, url, json.dumps(rec, ensure_ascii=False), rec.get("scraped_at", now))
                 for key, rec in records],
            )
            self.add_urls(site, new_urls)
            self.conn.execute(
                "UPDATE urls SET status='done', fetched_at=? WHERE site=? AND url=?",
                (now, site, url),
            )
            self.conn.execute("DELETE FROM failed_urls WHERE site=? AND url=?", (site, url))

    def fail(self, site: str, url: str, error: str, status: str = "failed") -> None:
        now = utc_now()
        with self.conn:
            self.conn.execute(
                "UPDATE urls SET status=?, fetched_at=? WHERE site=? AND url=?",
                (status, now, site, url),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO failed_urls (site, url, error, failed_at) VALUES (?, ?, ?, ?)",
                (site, url, error[:500], now),
            )

    def retry_failed(self, site: str) -> int:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE urls SET status='pending' WHERE site=? AND status='failed'", (site,)
            )
        return cur.rowcount

    def reset_site(self, site: str) -> None:
        with self.conn:
            for table in ("urls", "records", "failed_urls"):
                self.conn.execute(f"DELETE FROM {table} WHERE site=?", (site,))

    def records(self, site: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT data FROM records WHERE site=? ORDER BY rowid", (site,)
        ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def failed(self, site: str) -> list[tuple[str, str]]:
        return self.conn.execute(
            "SELECT url, error FROM failed_urls WHERE site=? ORDER BY url", (site,)
        ).fetchall()
