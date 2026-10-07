import json
from pathlib import Path


COLLECTOR = Path(__file__).parents[1] / "collector"


def test_extension_manifest_references_existing_mv3_assets() -> None:
    manifest = json.loads((COLLECTOR / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["action"]["default_popup"] == "popup.html"
    assert manifest["background"]["service_worker"] == "service_worker.js"
    assert "activeTab" in manifest["permissions"]
    assert "scripting" in manifest["permissions"]
    assert all((COLLECTOR / asset).is_file() for asset in (
        manifest["action"]["default_popup"],
        manifest["background"]["service_worker"],
        "popup.js",
    ))


def test_extension_captures_live_document_dom_and_posts_only_to_loopback() -> None:
    popup = (COLLECTOR / "popup.js").read_text(encoding="utf-8")
    worker = (COLLECTOR / "service_worker.js").read_text(encoding="utf-8")

    assert "document.documentElement.outerHTML" in popup
    assert "window.location.href" in popup
    assert "new Date().toISOString()" in popup
    assert "http://127.0.0.1:8000/api/collector/futbin/market-player-list" in worker
    assert "futbin.com" not in worker
