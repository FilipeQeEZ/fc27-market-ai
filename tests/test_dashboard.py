from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_dashboard_static_assets_are_served() -> None:
    client = TestClient(app)

    page = client.get("/dashboard/")
    script = client.get("/dashboard/app.js")
    styles = client.get("/dashboard/styles.css")

    assert page.status_code == 200
    assert "FC27 Market AI" in page.text
    assert script.status_code == 200
    assert "loadDashboard" in script.text
    assert styles.status_code == 200
    assert "--bg:" in styles.text


def _dashboard_js() -> str:
    return (Path(__file__).resolve().parents[1] / "app" / "dashboard" / "app.js"   ).read_text(encoding="utf-8")


def test_dashboard_renders_futbin_momentum_as_a_0_to_100_score() -> None:
    script = _dashboard_js()

    assert 'const momentumScore = (value) => value == null ? "—" : `${Number(value).toFixed(1)}/100`;' in script
    assert 'Momentum: ${momentumScore(pc?.current_momentum_percent)}' in script
    assert 'Momentum: ${momentumScore(ps?.current_momentum_percent)}' in script
    assert 'momentumScore(pc?.current_momentum_percent)}${pc?.is_stale' in script
    assert 'Momentum: ${pct(pc?.current_momentum_percent)}' not in script


def test_dashboard_handles_missing_player_id_without_inventing_a_name() -> None:
    script = _dashboard_js()

    assert 'const playerLabel = a.player_id == null ? "Player/card ID unavailable" : String(a.player_id);' in script
    assert 'escapeHtml(playerLabel)' in script
    assert 'a.player_id || "Market"' not in script
    assert 'const platformLabel = a.platform == null ? "Platform: unknown"' in script


def test_dashboard_displays_anomaly_severity_and_confidence_separately() -> None:
    script = _dashboard_js()
    styles = (Path(__file__).resolve().parents[1] / "app" / "dashboard" / "styles.css").read_text()

    assert 'Severity: ${pretty(a.severity)}' in script
    assert 'Confidence: ${confidence}' in script
    assert 'const confidenceClass = a.confidence != null && a.confidence < 60 ? "confidence-low"' in script
    assert 'Severity and trading confidence are separate signals.' in script
    assert '.confidence-low{' in styles
    assert '.severity-high{' in styles
