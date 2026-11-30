"""Crawler, robots.txt, retry and resume tests using a fake HTTP session."""
import pytest
import requests

from scraper.crawler import crawl
from scraper.http import Fetcher, PermanentHTTPError
from scraper.sites.base import ParseResult, SiteAdapter
from scraper.storage import Store

import pandas as pd


class FakeResponse:
    def __init__(self, status=200, text=""):
        self.status_code = status
        self.text = text
        self.headers = {"Content-Type": "text/html; charset=utf-8"}
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"


class FakeSession:
    """Maps URL -> list of responses (served in order, last one repeats)."""

    def __init__(self, routes):
        self.routes = {u: list(r) if isinstance(r, list) else [r] for u, r in routes.items()}
        self.headers = {}
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        queue = self.routes.get(url)
        if queue is None:
            return FakeResponse(404)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, BaseException):
            raise item
        return item


class TinySite(SiteAdapter):
    """3 listing pages, each listing 2 detail pages."""
    name = "tiny"
    base_url = "https://example.test/"
    columns = ["id", "url"]
    dedup_keys = [["id"]]

    def list_urls(self):
        return [("https://example.test/list/1", "list")]

    def parse(self, url, html, kind):
        if kind == "list":
            n = int(url.rsplit("/", 1)[1])
            links = [(f"https://example.test/item/{n}{i}", "detail") for i in (1, 2)]
            if n < 3:
                links.append((f"https://example.test/list/{n + 1}", "list"))
            return ParseResult(links=links)
        return ParseResult(records=[{"id": url.rsplit("/", 1)[1], "url": url}])

    def record_key(self, record):
        return record["id"]

    def clean(self, df):
        return df[self.columns]


def tiny_routes(robots=FakeResponse(404)):
    routes = {"https://example.test/robots.txt": robots}
    for n in (1, 2, 3):
        routes[f"https://example.test/list/{n}"] = FakeResponse(200, "list")
        for i in (1, 2):
            routes[f"https://example.test/item/{n}{i}"] = FakeResponse(200, "item")
    return routes


def make_fetcher(session, retries=3):
    return Fetcher("test-agent", rate_limit_rps=0, max_retries=retries, session=session,
                   backoff_seconds=0)


def test_full_crawl_follows_pagination(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    stats = crawl(TinySite(), store, make_fetcher(FakeSession(tiny_routes())))
    assert stats.pages_fetched == 9  # 3 listing + 6 detail
    assert len(store.records("tiny")) == 6
    assert stats.pages_failed == 0


def test_limit_then_resume_full(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    site = TinySite()
    s1 = crawl(site, store, make_fetcher(FakeSession(tiny_routes())), list_limit=1)
    assert s1.pages_fetched == 3  # list/1 + its 2 items
    session = FakeSession(tiny_routes())
    s2 = crawl(site, store, make_fetcher(session))
    assert s2.pages_fetched == 6
    assert "https://example.test/list/1" not in session.calls  # not refetched
    assert len(store.records("tiny")) == 6


def test_interrupt_and_resume_does_not_refetch(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    site = TinySite()
    routes = tiny_routes()
    routes["https://example.test/item/21"] = KeyboardInterrupt()  # simulated Ctrl+C
    s1 = crawl(site, store, make_fetcher(FakeSession(routes)))
    assert s1.interrupted
    done_before = store.count("tiny", status="done")
    assert done_before == 4  # list/1, item/11, item/12, list/2

    session = FakeSession(tiny_routes())
    s2 = crawl(site, store, make_fetcher(session))
    assert not s2.interrupted
    assert s2.pages_fetched == 9 - done_before
    refetched = set(session.calls) & {
        "https://example.test/list/1", "https://example.test/item/11",
        "https://example.test/item/12", "https://example.test/list/2",
    }
    assert refetched == set()
    assert len(store.records("tiny")) == 6


def test_retry_then_success_on_5xx_and_network_error(tmp_path):
    routes = tiny_routes()
    routes["https://example.test/item/11"] = [
        FakeResponse(503), requests.ConnectionError("boom"), FakeResponse(200, "item"),
    ]
    fetcher = make_fetcher(FakeSession(routes), retries=3)
    store = Store(tmp_path / "s.sqlite")
    stats = crawl(TinySite(), store, fetcher)
    assert stats.pages_failed == 0
    assert fetcher.retries == 2
    assert len(store.records("tiny")) == 6


def test_permanent_failure_recorded(tmp_path):
    routes = tiny_routes()
    routes["https://example.test/item/12"] = FakeResponse(500)
    routes["https://example.test/item/22"] = FakeResponse(404)
    store = Store(tmp_path / "s.sqlite")
    stats = crawl(TinySite(), store, make_fetcher(FakeSession(routes), retries=2))
    assert stats.pages_failed == 2
    failed = dict(store.failed("tiny"))
    assert set(failed) == {"https://example.test/item/12", "https://example.test/item/22"}
    assert "500" in failed["https://example.test/item/12"]
    # --retry-failed puts them back in the queue
    assert store.retry_failed("tiny") == 2


def test_404_is_not_retried():
    session = FakeSession({"https://example.test/robots.txt": FakeResponse(404)})
    fetcher = make_fetcher(session, retries=4)
    with pytest.raises(PermanentHTTPError):
        fetcher.get("https://example.test/missing")
    assert session.calls.count("https://example.test/missing") == 1


def test_robots_disallow_blocks_urls(tmp_path):
    robots = FakeResponse(200, "User-agent: *\nDisallow: /item/2\n")
    session = FakeSession(tiny_routes(robots))
    store = Store(tmp_path / "s.sqlite")
    stats = crawl(TinySite(), store, make_fetcher(session))
    assert stats.pages_blocked == 2
    assert not any(u.startswith("https://example.test/item/2") for u in session.calls)
    assert len(store.records("tiny")) == 4


def test_robots_403_means_disallow_all():
    session = FakeSession({"https://example.test/robots.txt": FakeResponse(403)})
    fetcher = make_fetcher(session)
    assert fetcher.robots.allowed("https://example.test/list/1") is False


def test_sheets_values_are_json_safe():
    from scraper.sheets import to_values
    df = pd.DataFrame({"a": pd.array([1, None], dtype="Int64"), "b": [True, False],
                       "c": [1.5, float("nan")]})
    assert to_values(df) == [["a", "b", "c"], [1, True, 1.5], ["", False, ""]]
