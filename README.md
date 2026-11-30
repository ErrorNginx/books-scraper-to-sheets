# books-scraper-to-sheets

**Portfolio demo on public practice sites.** A small, polite web scraper that
crawls two sandbox sites built for scraping practice,
[books.toscrape.com](https://books.toscrape.com) and
[quotes.toscrape.com](https://quotes.toscrape.com), cleans the data with
pandas, writes CSV files and uploads each site to its own Google Sheets tab.

It is a small-scale version of a common job: "scrape several public websites
into Google Sheets, automatically, with little manual work, and follow each
site's access rules." No other sites are scraped.

## What it does

- **One adapter per site** (`scraper/sites/books.py`, `scraper/sites/quotes.py`)
  with the same interface. Adding a site means adding one file.
- **Crawls with pagination** until the last page (follows the "next" link).
- **Polite access**: checks `robots.txt` before every request, rate limit
  (default 1 request/second), honest User-Agent, honours `Crawl-delay`.
  No proxies, no login or captcha bypass.
- **Retry with exponential backoff** (tenacity) on network errors, 429 and
  5xx. URLs that still fail are logged and stored in the `failed_urls` table
  (and `output/<site>_failed_urls.csv`).
- **Checkpoint / resume** in SQLite. Stop it with Ctrl+C, run the same
  command again, and finished URLs are not fetched again.
- **Cleaning & dedup** with pandas: price text to float, rating words to
  1-5, stock text to count, whitespace trimmed, duplicates dropped by UPC
  and URL (books) or text + author (quotes).
- **Export**: `output/books.csv`, `output/quotes.csv`, then Google Sheets via
  `gspread` + service account: one tab per site, batch writes (5,000 rows
  per request, not row by row), frozen bold header row.
- **Logs** to the console and `logs/scraper.log`, with a summary at the end
  (pages, rows, failures, duration, pages/minute), also saved to
  `output/run_summary.json`.
- **Tests** (pytest) run offline against saved HTML fixtures.

## Sample output

The [`sample_output/`](sample_output/) folder holds the real output of the
benchmark run below, so you can look at the data without running anything:

| file | contents |
|---|---|
| `books_and_quotes.xlsx` | both tables in one workbook, one tab per site, frozen bold header (same layout the Google Sheets upload produces) |
| `books.csv` | 1,000 books |
| `quotes.csv` | 100 quotes |
| `run_summary.json` | the run summary written by the scraper |
| `benchmark_run.log` | the full console log of that run |

## Output columns

| tab | columns |
|---|---|
| `books` | `title, price_gbp, rating, in_stock, stock_count, category, upc, product_url, image_url, scraped_at` |
| `quotes` | `text, author, tags, page_url, scraped_at` |

`category`, `upc` and `stock_count` come from each book's detail page.
`scraped_at` is UTC, ISO 8601.

## Architecture

```
scraper/
  cli.py        python -m scraper run ...  (orchestration + summary)
  config.py     settings from .env
  http.py       Fetcher: robots.txt cache, rate limiter, retry/backoff
  crawler.py    generic crawl loop (works for any adapter)
  storage.py    SQLite: URL frontier, records, failed_urls  (checkpoint)
  cleaning.py   shared pandas helpers (price, rating, stock, dedup)
  export.py     records -> cleaned DataFrame -> CSV
  sheets.py     DataFrame -> Google Sheets tab (batched)
  sites/
    base.py     SiteAdapter interface
    books.py    books.toscrape.com
    quotes.py   quotes.toscrape.com
tests/          pytest + saved HTML fixtures
sample_output/  real output of the benchmark run (CSV, XLSX, log)
```

Flow for one site:

```
list_urls() --> [SQLite frontier] --> Fetcher.get() --> adapter.parse()
                      ^                                     |
                      +------ new links ----+-- records ----+
                                            v
                                 adapter.clean() (pandas) --> CSV --> Google Sheets tab
```

Each fetched page is saved in one SQLite transaction together with its
records and the links it found. That is what makes resume safe.

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then edit .env
```

For the Google Sheets upload:

1. Create a Google Cloud project and enable the **Google Sheets API**.
2. Create a **service account** and download its JSON key. Save it as
   `credentials/service-account.json` (ignored by git).
3. Create a spreadsheet and **share it with the service account email**
   (`...@....iam.gserviceaccount.com`) as Editor.
4. Put the path and the spreadsheet ID in `.env`.

## Run

```bash
python -m pytest                                   # offline tests
python -m scraper run --site books --limit 2 --no-upload   # quick test: 2 listing pages
python -m scraper run --site all                   # full run: both sites -> CSV -> Sheets
python -m scraper run --site quotes --no-upload    # one site, CSV only
```

Options:

| option | meaning |
|---|---|
| `--site books\|quotes\|all` | which adapter(s) to run |
| `--limit N` | stop after N listing pages per site (their detail pages are still fetched) |
| `--no-upload` | write CSV only |
| `--fresh` | forget saved progress for the site and start over |
| `--retry-failed` | re-queue URLs that failed permanently in an earlier run |
| `--rate R` | requests per second (overrides `RATE_LIMIT_RPS`) |

If a run is stopped (Ctrl+C, crash, reboot), run the same command again.
Running it again after a finished crawl fetches nothing new and only
re-exports and re-uploads, which is handy once the Google credentials are
ready.

## Adding a new site

1. Create `scraper/sites/mysite.py`:

```python
from .base import ParseResult, SiteAdapter

class MySiteAdapter(SiteAdapter):
    name = "mysite"                      # also the Sheets tab name
    base_url = "https://example.com/"
    columns = ["title", "url", "scraped_at"]
    dedup_keys = [["url"]]

    def list_urls(self):                 # where the crawl starts
        return [("https://example.com/list?page=1", "list")]

    def parse(self, url, html, kind):    # records + links to follow
        ...
        return ParseResult(records=[...], links=[(next_url, "list"), (item_url, "detail")])

    def record_key(self, record):
        return record["url"]

    def clean(self, df):                 # pandas: types, trimming, dedup
        ...
```

2. Register it in `scraper/sites/__init__.py`.
3. Save one or two pages under `tests/fixtures/` and add parser tests.

Rate limiting, robots.txt, retries, checkpointing, CSV and Sheets come for
free from the shared code.

## Scraping ethics

- Only the two practice sites above are scraped; they exist for this purpose.
- `robots.txt` is checked for every URL with `urllib.robotparser`, using
  this scraper's own User-Agent. A 401/403 or 5xx on robots.txt is treated
  as "disallow everything"; a 404 means no rules. (Both sites currently
  return 404 for robots.txt.) A `Crawl-delay` larger than the rate limit
  is honoured.
- One request per second by default, a single connection, no parallelism.
- The User-Agent says what the tool is. Set `USER_AGENT` in `.env` to add
  your contact details.
- No proxies, no IP rotation, no login, no captcha solving, no bypassing of
  any access control.
- On a real project you also need to read each site's terms of use and
  check whether the data is personal data before scraping it.

## Benchmark (real run)

All numbers below come from real runs on 2026-11-30 (Linux, home internet
connection, Python 3.12, `RATE_LIMIT_RPS=1.0`, CSV only).

### Full run, uninterrupted

`python -m scraper run --site all --fresh --no-upload`

| site | pages fetched | rows in CSV | failed URLs | retries | duration | pages/min |
|---|---:|---:|---:|---:|---:|---:|
| books | 1,050 (50 listing + 1,000 detail) | 1,000 | 0 | 0 | 1,051.4 s | 59.9 |
| quotes | 10 | 100 | 0 | 0 | 11.0 s | 54.7 |
| **total** | **1,060** | **1,100** | **0** | **0** | **1,062.4 s (~17.7 min)** | |

### Interrupt + resume test

The full crawl was started with `--fresh`, stopped with SIGINT (same as
Ctrl+C) after 150 seconds, then started again with the same command.

| step | pages fetched | duration | pages/min | notes |
|---|---:|---:|---:|---|
| run 1 (stopped) | 149 (8 listing + 141 detail) | 149.6 s | 59.7 | 141 books saved in SQLite |
| run 2 (resumed) | 901 | 911.3 s | 59.3 | "resuming: 149 URLs already done" |
| **total** | **1,050** = 50 listing + 1,000 detail | | | no URL fetched twice |

Result: `output/books.csv` with **1,000 rows** (1,000 unique UPCs, 50
categories, no empty cells) and `output/quotes.csv` with **100 rows**.
**0 failed URLs, 0 retries.**

Speed is set by the rate limit (1 request/second, about 60 pages/minute),
not by the machine. At this rate 70,000 pages would take about 19.5 hours.
Raise the rate only where a site's rules allow it.
