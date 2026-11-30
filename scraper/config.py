"""Settings loaded from environment variables / a local .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_USER_AGENT = (
    "books-scraper-to-sheets/0.1 (portfolio demo on public practice sites; "
    "respects robots.txt; 1 req/s)"
)


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


@dataclass(frozen=True)
class Settings:
    rate_limit_rps: float = 1.0
    max_retries: int = 4
    request_timeout: float = 20.0
    user_agent: str = DEFAULT_USER_AGENT
    db_path: Path = Path("state.sqlite")
    output_dir: Path = Path("output")
    log_dir: Path = Path("logs")
    google_credentials_path: Path | None = None
    spreadsheet_id: str | None = None

    @classmethod
    def from_env(cls, env_file: str | os.PathLike | None = ".env") -> "Settings":
        if env_file:
            load_dotenv(env_file, override=False)
        creds = _env("GOOGLE_CREDENTIALS_PATH")
        return cls(
            rate_limit_rps=float(_env("RATE_LIMIT_RPS", "1.0")),
            max_retries=int(_env("MAX_RETRIES", "4")),
            request_timeout=float(_env("REQUEST_TIMEOUT", "20")),
            user_agent=_env("USER_AGENT", DEFAULT_USER_AGENT),
            db_path=Path(_env("DB_PATH", "state.sqlite")),
            output_dir=Path(_env("OUTPUT_DIR", "output")),
            log_dir=Path(_env("LOG_DIR", "logs")),
            google_credentials_path=Path(creds) if creds else None,
            spreadsheet_id=_env("SPREADSHEET_ID"),
        )
