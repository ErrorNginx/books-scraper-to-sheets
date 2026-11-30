"""Generic crawl loop: works for any SiteAdapter."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from .http import DisallowedByRobots, Fetcher, PermanentHTTPError
from .sites.base import SiteAdapter
from .storage import Store

log = logging.getLogger(__name__)


@dataclass
class CrawlStats:
    site: str
    pages_fetched: int = 0
    pages_failed: int = 0
    pages_blocked: int = 0
    records_found: int = 0
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    interrupted: bool = False

    @property
    def duration_s(self) -> float:
        return (self.finished or time.monotonic()) - self.started

    @property
    def pages_per_min(self) -> float:
        d = self.duration_s
        return self.pages_fetched / d * 60 if d > 0 else 0.0


def crawl(
    adapter: SiteAdapter,
    store: Store,
    fetcher: Fetcher,
    list_limit: int | None = None,
    progress_every: int = 25,
) -> CrawlStats:
    stats = CrawlStats(site=adapter.name)
    with store.conn:
        store.add_urls(adapter.name, adapter.list_urls())

    already_done = store.count(adapter.name, status="done")
    if already_done:
        log.info("[%s] resuming: %d URLs already done, %d pending",
                 adapter.name, already_done, store.count(adapter.name, status="pending"))

    try:
        while True:
            nxt = store.next_pending(adapter.name, list_limit)
            if nxt is None:
                break
            url, kind = nxt
            try:
                html = fetcher.get(url)
                result = adapter.parse(url, html, kind)
            except DisallowedByRobots:
                log.warning("[%s] blocked by robots.txt, skipping: %s", adapter.name, url)
                store.fail(adapter.name, url, "disallowed by robots.txt", status="blocked")
                stats.pages_blocked += 1
                continue
            except (PermanentHTTPError, ValueError) as exc:
                log.error("[%s] FAILED permanently: %s (%s)", adapter.name, url, exc)
                store.fail(adapter.name, url, str(exc))
                stats.pages_failed += 1
                continue

            keyed = [(adapter.record_key(r), r) for r in result.records]
            store.complete(adapter.name, url, keyed, result.links)
            stats.pages_fetched += 1
            stats.records_found += len(keyed)
            if stats.pages_fetched % progress_every == 0:
                log.info("[%s] %d pages fetched, %d pending, %.1f pages/min",
                         adapter.name, stats.pages_fetched,
                         store.count(adapter.name, status="pending"), stats.pages_per_min)
    except KeyboardInterrupt:
        stats.interrupted = True
        log.warning("[%s] interrupted - progress is saved, run the same command again to resume",
                    adapter.name)
    finally:
        stats.finished = time.monotonic()
    return stats
