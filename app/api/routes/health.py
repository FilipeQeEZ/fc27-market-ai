"""Basic service status endpoints."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/", tags=["status"])
def root() -> dict[str, str]:
    return {
        "status": "online",
        "project": "FC27 Market AI",
        "version": "0.1.0",
    }


@router.get("/health", tags=["status"])
def health() -> dict[str, str]:
    return {"status": "healthy"}
