from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.api.routes import collector as collector_route
from app.main import app
from app.repositories.market_context import MarketContextPersistenceResult


FIXTURES = Path(__file__).parents[1] / "fixtures"


class _FakeMarketContextService:
    def __init__(self) -> None:
        self.saved: list[tuple[str, object]] = []
        self.failures: list[dict[str, object]] = []

    async def persist_price_ranges(self, *, report, observed_at, **_kwargs):
        self.saved.append(("priceranges", report))
        return MarketContextPersistenceResult(len(report.records), False, observed_at)

    async def persist_market_index(self, *, report, observed_at, **_kwargs):
        self.saved.append(("market", report))
        return MarketContextPersistenceResult(1, False, observed_at)

    async def persist_parser_failure(self, **kwargs):
        self.failures.append(kwargs)
        return MarketContextPersistenceResult(0, False, kwargs["observed_at"])


@pytest.fixture
def fake_service():
    service = _FakeMarketContextService()
    app.dependency_overrides[collector_route.get_market_context_capture_service] = lambda: service
    yield service
    app.dependency_overrides.pop(collector_route.get_market_context_capture_service, None)


def _payload(page_type: str, html: str, **overrides) -> dict[str, object]:
    path = "priceranges" if page_type == "priceranges" else "market"
    return {
        "page_type": page_type,
        "url": f"https://www.futbin.com/27/{path}",
        "capture_id": str(uuid4()),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "title": f"FUTBIN {page_type}",
        "html": html,
        **overrides,
    }


def test_price_range_capture_returns_row_quality_and_uses_backend_time(fake_service) -> None:
    payload = _payload("priceranges", (FIXTURES / "priceranges.html").read_text(encoding="utf-8"))
    with TestClient(app) as client:
        response = client.post("/api/collector/futbin/priceranges", json=payload)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["page_type"] == "priceranges"
    assert data["success"] and data["persisted"]
    assert data["quality"]["is_valid"]
    assert data["quality"]["accepted_rows"] == 60
    assert data["parsed_records"] == 38
    assert data["quality"]["rejected_rows"] == 0
    assert data["observed_at"] != data["captured_at"]
    assert fake_service.saved[0][0] == "priceranges"


def test_market_index_capture_preserves_platform_quality_and_counts(fake_service) -> None:
    payload = _payload("market", (FIXTURES / "market_index.html").read_text(encoding="utf-8"))
    with TestClient(app) as client:
        response = client.post("/api/collector/futbin/market", json=payload)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["page_type"] == "market"
    assert data["success"] and data["persisted"]
    assert data["parsed_records"] == 1
    assert data["quality"]["rejected_rows"] == 0
    snapshot = fake_service.saved[0][1].records[0]
    assert snapshot.current_index == {"pc": 108.20, "ps": 115.48}
    assert len(snapshot.intraday_series["pc"]) == len(snapshot.intraday_series["ps"]) == 2880


def test_partial_rows_are_reported_and_retained_for_service(fake_service) -> None:
    html = (FIXTURES / "priceranges.html").read_text(encoding="utf-8")
    damaged = html.replace('class="pr-new-min"', 'class="broken-new-min"', 1)
    assert damaged != html
    payload = _payload("priceranges", damaged)

    with TestClient(app) as client:
        response = client.post("/api/collector/futbin/priceranges", json=payload)

    data = response.json()
    assert response.status_code == 200
    assert data["success"] and data["quality"]["rejected_rows"] == 1
    assert data["quality"]["rejections"][0]["reason"]
    report = fake_service.saved[0][1]
    assert report.records
    assert report.quality.rejected_rows == 1


def test_endpoint_rejects_mismatched_explicit_page_type(fake_service) -> None:
    payload = _payload("market", (FIXTURES / "market_index.html").read_text(encoding="utf-8"))
    with TestClient(app) as client:
        response = client.post("/api/collector/futbin/priceranges", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "page_type_mismatch"
    assert fake_service.saved == []


def test_structural_parser_failure_is_reported_and_not_saved_as_market_data(fake_service) -> None:
    payload = _payload("priceranges", "<html><body>different page</body></html>")
    with TestClient(app) as client:
        response = client.post("/api/collector/futbin/priceranges", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "parser_error"
    assert len(fake_service.failures) == 1
    assert fake_service.saved == []
