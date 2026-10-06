"""Database connectivity diagnostic."""

from fastapi import APIRouter, HTTPException
from psycopg import Error as PsycopgError, connect

from app.core.config import settings

router = APIRouter()


@router.get("/health/db", tags=["status"])
def database_health() -> dict[str, str]:
    if not settings.database_url:
        raise HTTPException(status_code=503, detail="DATABASE_URL is not configured.")
    try:
        psycopg_url = settings.database_url.replace("+psycopg", "", 1)
        with connect(psycopg_url, connect_timeout=5) as connection:
            connection.execute("SELECT 1")
    except PsycopgError as exc:
        raise HTTPException(status_code=503, detail="Database is unavailable.") from exc
    return {"status": "healthy", "database": "reachable"}
