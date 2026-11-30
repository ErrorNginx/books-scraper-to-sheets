"""Polite HTTP fetching: robots.txt check, rate limit, retry with backoff."""
from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class DisallowedByRobots(Exception):
    """The URL is disallowed for our User-Agent by robots.txt."""


class PermanentHTTPError(Exception):
    """A non-retryable HTTP error (e.g. 404) or retries exhausted."""


class RetryableHTTPError(Exception):
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(
        exc,
        (requests.ConnectionError, requests.Timeout, RetryableHTTPError),
    )


class RateLimiter:
    """Minimum interval between requests (per process)."""

    def __init__(self, requests_per_second: float):
        self.min_interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._last = 0.0
        self._lock = threading.Lock()

    def set_min_interval(self, seconds: float) -> None:
        self.min_interval = max(self.min_interval, seconds)

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            sleep_for = self._last + self.min_interval - now
            if sleep_for > 0:
                time.sleep(sleep_for)
            self._last = time.monotonic()


class RobotsCache:
    """Fetch and cache robots.txt per host, using our own User-Agent.

    Status handling follows urllib.robotparser / RFC 9309:
      * 401/403          -> disallow everything
      * other 4xx (404)  -> allow everything (no robots.txt)
      * 5xx / network    -> disallow everything (be conservative)
    """

    def __init__(self, session: requests.Session, user_agent: str, timeout: float):
        self.session = session
        self.user_agent = user_agent
        self.timeout = timeout
        self._parsers: dict[str, RobotFileParser] = {}

    def _load(self, base: str) -> RobotFileParser:
        robots_url = f"{base}/robots.txt"
        rp = RobotFileParser(robots_url)
        try:
            resp = self.session.get(robots_url, timeout=self.timeout)
        except requests.RequestException as exc:
            log.warning("robots.txt unreachable (%s): %s -> treating as disallow-all", robots_url, exc)
            rp.disallow_all = True
            return rp
        if resp.status_code in (401, 403):
            log.warning("robots.txt %s returned %s -> disallow-all", robots_url, resp.status_code)
            rp.disallow_all = True
        elif 400 <= resp.status_code < 500:
            log.info("robots.txt %s returned %s -> no rules, allow-all", robots_url, resp.status_code)
            rp.allow_all = True
        elif resp.status_code >= 500:
            log.warning("robots.txt %s returned %s -> disallow-all", robots_url, resp.status_code)
            rp.disallow_all = True
        else:
            rp.parse(resp.text.splitlines())
            log.info("robots.txt %s loaded (%d bytes)", robots_url, len(resp.text))
        rp.modified()  # mark as read so can_fetch() works
        return rp

    def parser_for(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._parsers:
            self._parsers[base] = self._load(base)
        return self._parsers[base]

    def allowed(self, url: str) -> bool:
        return self.parser_for(url).can_fetch(self.user_agent, url)

    def crawl_delay(self, url: str) -> float | None:
        delay = self.parser_for(url).crawl_delay(self.user_agent)
        return float(delay) if delay is not None else None


class Fetcher:
    def __init__(
        self,
        user_agent: str,
        rate_limit_rps: float = 1.0,
        max_retries: int = 4,
        timeout: float = 20.0,
        session: requests.Session | None = None,
        backoff_seconds: float = 1.0,
    ):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "text/html"})
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.backoff_seconds = backoff_seconds
        self.limiter = RateLimiter(rate_limit_rps)
        self.robots = RobotsCache(self.session, user_agent, timeout)
        self.requests_made = 0
        self.retries = 0

    def _get_once(self, url: str) -> str:
        self.limiter.wait()
        self.requests_made += 1
        resp = self.session.get(url, timeout=self.timeout)
        if resp.status_code in RETRY_STATUS:
            raise RetryableHTTPError(resp.status_code, url)
        if resp.status_code >= 400:
            raise PermanentHTTPError(f"HTTP {resp.status_code} for {url}")
        # The sandbox sites send no charset header; let requests detect UTF-8
        # instead of defaulting to ISO-8859-1 (which turns "£" into "Â£").
        if "charset" not in resp.headers.get("Content-Type", "").lower():
            resp.encoding = resp.apparent_encoding
        return resp.text

    def get(self, url: str) -> str:
        if not self.robots.allowed(url):
            raise DisallowedByRobots(url)
        delay = self.robots.crawl_delay(url)
        if delay:
            self.limiter.set_min_interval(delay)

        def _count_retry(retry_state) -> None:
            self.retries += 1
            before_sleep_log(log, logging.WARNING)(retry_state)

        fetch = retry(
            retry=retry_if_exception(_is_retryable),
            stop=stop_after_attempt(self.max_retries),
            wait=wait_exponential(
                multiplier=self.backoff_seconds, min=self.backoff_seconds, max=30 * self.backoff_seconds
            ),
            before_sleep=_count_retry,
            reraise=True,
        )(self._get_once)
        try:
            return fetch(url)
        except (requests.RequestException, RetryableHTTPError) as exc:
            raise PermanentHTTPError(f"{type(exc).__name__}: {exc}") from exc
