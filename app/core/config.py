"""Environment-backed application settings."""

from dataclasses import dataclass
import os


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
