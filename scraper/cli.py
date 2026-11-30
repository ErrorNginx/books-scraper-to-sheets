"""Command line entry point: python -m scraper run --site books|quotes|all"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .crawler import CrawlStats, crawl
from .export import build_table, write_csv, write_failed_csv
from .http import Fetcher
from .sites import SITES
from .storage import Store

log = logging.getLogger("scraper")


def setup_logging(log_dir: Path, verbose: bool = False) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "scraper.log"
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in (logging.StreamHandler(sys.stderr), logging.FileHandler(log_file, encoding="utf-8")):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    for noisy in ("urllib3", "google", "gspread"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return log_file


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scraper", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="crawl, clean, export CSV and upload to Google Sheets")
    run.add_argument("--site", required=True, choices=[*SITES, "all"])
    run.add_argument("--limit", type=int, default=None,
                     help="max listing pages per site (quick test); details of those pages are still fetched")
    run.add_argument("--no-upload", action="store_true", help="skip the Google Sheets upload")
    run.add_argument("--fresh", action="store_true", help="forget saved progress for the site(s) and start over")
    run.add_argument("--retry-failed", action="store_true", help="re-queue URLs that failed permanently last time")
    run.add_argument("--rate", type=float, default=None, help="requests per second (overrides RATE_LIMIT_RPS)")
    run.add_argument("-v", "--verbose", action="store_true")
    return p


def summarize(stats: CrawlStats, rows: int, failed_total: int, csv_path: Path | None) -> dict:
    return {
        "site": stats.site,
        "finished_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "interrupted": stats.interrupted,
        "pages_fetched_this_run": stats.pages_fetched,
        "pages_failed_this_run": stats.pages_failed,
        "pages_blocked_by_robots": stats.pages_blocked,
        "rows_in_output": rows,
        "failed_urls_total": failed_total,
        "duration_s": round(stats.duration_s, 1),
        "pages_per_min": round(stats.pages_per_min, 1),
        "csv": str(csv_path) if csv_path else None,
    }


def cmd_run(args: argparse.Namespace, settings: Settings) -> int:
    sites = list(SITES) if args.site == "all" else [args.site]
    rate = args.rate if args.rate is not None else settings.rate_limit_rps
    store = Store(settings.db_path)
    fetcher = Fetcher(settings.user_agent, rate, settings.max_retries, settings.request_timeout)
    log.info("start: sites=%s limit=%s rate=%.2f req/s upload=%s", sites, args.limit, rate, not args.no_upload)

    uploader = None
    summaries = []
    exit_code = 0
    for name in sites:
        adapter = SITES[name]()
        if args.fresh:
            store.reset_site(name)
            log.info("[%s] --fresh: saved progress cleared", name)
        if args.retry_failed:
            log.info("[%s] re-queued %d failed URLs", name, store.retry_failed(name))

        stats = crawl(adapter, store, fetcher, list_limit=args.limit)
        df = build_table(adapter, store)
        failed_total = len(store.failed(name))

        if stats.interrupted:
            summaries.append(summarize(stats, len(df), failed_total, None))
            exit_code = 130
            break

        csv_path = write_csv(df, settings.output_dir, name)
        write_failed_csv(store, settings.output_dir, name)
        log.info("[%s] wrote %d rows -> %s", name, len(df), csv_path)
        summary = summarize(stats, len(df), failed_total, csv_path)

        if not args.no_upload:
            try:
                if uploader is None:
                    from .sheets import SheetsUploader
                    uploader = SheetsUploader(settings.google_credentials_path, settings.spreadsheet_id)
                summary["sheet_url"] = uploader.upload(df, tab=name)
            except Exception as exc:  # report, keep CSV, continue with other sites
                log.error("[%s] Google Sheets upload failed: %s", name, exc)
                summary["sheet_error"] = str(exc)
                exit_code = 1
        summaries.append(summary)

    store.close()
    settings.output_dir.mkdir(parents=True, exist_ok=True)
    (settings.output_dir / "run_summary.json").write_text(json.dumps(summaries, indent=2))
    print_summary(summaries, fetcher)
    return exit_code


def print_summary(summaries: list[dict], fetcher: Fetcher) -> None:
    log.info("=" * 72)
    log.info("%-8s %8s %8s %8s %10s %10s", "site", "pages", "rows", "failed", "duration", "pages/min")
    for s in summaries:
        log.info("%-8s %8d %8d %8d %9.1fs %10.1f%s", s["site"], s["pages_fetched_this_run"],
                 s["rows_in_output"], s["failed_urls_total"], s["duration_s"], s["pages_per_min"],
                 "  (interrupted)" if s["interrupted"] else "")
    log.info("HTTP requests: %d (retries: %d)", fetcher.requests_made, fetcher.retries)
    for s in summaries:
        if s.get("sheet_url"):
            log.info("[%s] Google Sheet tab: %s", s["site"], s["sheet_url"])
    log.info("=" * 72)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env()
    log_file = setup_logging(settings.log_dir, getattr(args, "verbose", False))
    log.debug("logging to %s", log_file)
    if args.command == "run":
        return cmd_run(args, settings)
    return 2
