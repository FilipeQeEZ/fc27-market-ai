"""Environment-backed application settings."""

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_environment(dotenv_path: Path | None = None) -> None:
    """Load local environment defaults without overriding process variables."""
    load_dotenv(dotenv_path or PROJECT_ROOT / ".env", override=False)


load_environment()


def _as_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError("DEBUG must be a boolean value (true/false).")


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings sourced from environment variables."""

    database_url: str | None = None
    environment: str = "development"
    debug: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        database_url = os.getenv("DATABASE_URL")
        return cls(
            database_url=database_url.strip() if database_url and database_url.strip() else None,
            environment=os.getenv("ENVIRONMENT", "development").strip() or "development",
            debug=_as_bool(os.getenv("DEBUG", "false")),
        )


settings = Settings.from_env()
