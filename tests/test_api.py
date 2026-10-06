import asyncio

from httpx import ASGITransport, AsyncClient

from app.main import app


async def _get(path: str):
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        return await client.get(path)


def test_root_returns_project_status() -> None:
    response = asyncio.run(_get("/"))

    assert response.status_code == 200
    assert response.json() == {
        "status": "online",
        "project": "FC27 Market AI",
        "version": "0.1.0",
    }


def test_health_returns_healthy() -> None:
    response = asyncio.run(_get("/health"))

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}
