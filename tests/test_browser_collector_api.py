import asyncio
from datetime import datetime, timezone
from pathlib import Path

from httpx import ASGITransport, AsyncClient
import pytest

from app.api.routes import collector as collector_route
from app.main import app
from app.parsers._quality import ParseReport, ParseQuality, RowRejection
from app.repositories.market_player_snapshots import CapturePersistenceResult


FIXTURE = Path(__file__).parents[1] / "fixtures" / "market_player_list.html"
ENDPOINT = "/api/collector/futbin/market-player-list"


class _FakeCaptureService:
    async def persist_report(self, *, report, observed_at, **_kwargs):
        inserted = len(report.records) if report.quality.is_valid else 0
        return CapturePersistenceResult(inserted, inserted, False, observed_at)

    async def persist_parser_failure(self, *, observed_at, **_kwargs):
        return CapturePersistenceResult(0, 0, False, observed_at)

    async def monitoring_status(self):
        return None, None


@pytest.fixture(autouse=True)
def _override_capture_service():
    app.dependency_overrides[collector_route.get_market_player_capture_service] = _FakeCaptureService
    yield
    app.dependency_overrides.pop(collector_route.get_market_player_capture_service, None)


def _payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "url": "https://www.futbin.com/27/market-player-list?sort=pc_price&order=desc",
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "html": FIXTURE.read_text(encoding="utf-8"),
        "title": "FC 27 Market Player List",
    }
    payload.update(overrides)
    return payload


async def _post(payload: dict[str, object]):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(ENDPOINT, json=payload)


def test_market_player_list_capture_parses_fixture_and_returns_quality() -> None:
    response = asyncio.run(_post(_payload()))

    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "futbin"
    assert data["parser_status"] == "success"
    assert data["quality"]["is_valid"] is True
    assert data["quality"]["total_rows"] == 60
    assert data["quality"]["accepted_rows"] == 60
    assert data["quality"]["rejected_rows"] == 0
    assert len(data["records"]) == 116
    assert data["records"][0]["observed_at"] == data["observed_at"]
    assert data["observed_at"] != data["captured_at"]
    assert data["persisted"] is True
    assert data["stored_records"] == 116


def test_capture_rejects_empty_html() -> None:
    response = asyncio.run(_post(_payload(html="")))

    assert response.status_code == 422


def test_capture_rejects_unsupported_url() -> None:
    response = asyncio.run(_post(_payload(url="https://www.futbin.com/27/market")))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_page"


def test_capture_rejects_non_market_player_page_html() -> None:
    response = asyncio.run(_post(_payload(html="<html><body>not the market list</body></html>")))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_page"


def test_capture_reports_invalid_quality_without_discarding_parser_report(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        collector_route,
        "parse_market_player_list",
        lambda html, *, observed_at: ParseReport(
            records=(),
            quality=ParseQuality(
                total_rows=10,
                accepted_rows=4,
                rejected_rows=6,
                rejections=(RowRejection(row_number=3, reason="malformed price"),),
                is_valid=False,
            ),
        ),
    )

    response = asyncio.run(_post(_payload()))

    assert response.status_code == 200
    data = response.json()
    assert data["parser_status"] == "invalid_quality"
    assert data["quality"]["is_valid"] is False
    assert data["quality"]["accepted_rows"] == 4
    assert data["quality"]["rejections"] == [{"row_number": 3, "reason": "malformed price"}]


def test_capture_rejects_invalid_capture_timestamp() -> None:
    response = asyncio.run(_post(_payload(captured_at="2026-10-07T12:00:00")))

    assert response.status_code == 422
    assert "timezone" in response.text.casefold()
