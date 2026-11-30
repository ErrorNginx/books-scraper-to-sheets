"""Upload a DataFrame to one Google Sheets tab using a service account.

Writes are batched (one API call per CHUNK_ROWS rows), never row by row.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import gspread
import pandas as pd
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

log = logging.getLogger(__name__)

CHUNK_ROWS = 5000  # rows per API request; keeps payloads small for 10k+ row tabs


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, gspread.exceptions.APIError):
        code = getattr(exc.response, "status_code", None)
        return code in (429, 500, 502, 503, 504)
    return False


_api_retry = retry(
    retry=retry_if_exception(_retryable),
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2, min=2, max=60),
    reraise=True,
)


def to_values(df: pd.DataFrame) -> list[list]:
    """Header + rows as plain JSON types (NaN/NA -> empty cell)."""
    rows = json.loads(df.to_json(orient="values", date_format="iso"))
    rows = [["" if v is None else v for v in row] for row in rows]
    return [list(df.columns)] + rows


class SheetsUploader:
    def __init__(self, credentials_path: Path, spreadsheet_id: str):
        if not credentials_path or not Path(credentials_path).is_file():
            raise FileNotFoundError(
                f"Google credential file not found: {credentials_path!s} "
                "(set GOOGLE_CREDENTIALS_PATH in .env)"
            )
        if not spreadsheet_id:
            raise ValueError("SPREADSHEET_ID is not set in .env")
        self.client = gspread.service_account(filename=str(credentials_path))
        self.spreadsheet = _api_retry(self.client.open_by_key)(spreadsheet_id)

    @_api_retry
    def _worksheet(self, title: str, rows: int, cols: int) -> gspread.Worksheet:
        try:
            ws = self.spreadsheet.worksheet(title)
        except gspread.WorksheetNotFound:
            return self.spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)
        ws.clear()
        ws.resize(rows=rows, cols=cols)
        return ws

    def upload(self, df: pd.DataFrame, tab: str) -> str:
        values = to_values(df)
        n_rows, n_cols = len(values), max(1, len(df.columns))
        ws = self._worksheet(tab, rows=max(n_rows, 2), cols=n_cols)
        requests = 0
        for start in range(0, n_rows, CHUNK_ROWS):
            chunk = values[start:start + CHUNK_ROWS]
            _api_retry(ws.update)(values=chunk, range_name=f"A{start + 1}",
                                  value_input_option="RAW")
            requests += 1
        _api_retry(ws.freeze)(rows=1)
        _api_retry(ws.format)("1:1", {"textFormat": {"bold": True}})
        log.info("[sheets] tab '%s': %d rows x %d cols written in %d batch request(s)",
                 tab, n_rows - 1, n_cols, requests)
        return f"https://docs.google.com/spreadsheets/d/{self.spreadsheet.id}/edit#gid={ws.id}"
