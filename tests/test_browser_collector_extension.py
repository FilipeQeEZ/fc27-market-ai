import json
from pathlib import Path
import shutil
import subprocess

import pytest


COLLECTOR = Path(__file__).parents[1] / "collector"


def test_extension_manifest_references_existing_mv3_assets() -> None:
    manifest = json.loads((COLLECTOR / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == 3
    assert manifest["action"]["default_popup"] == "popup.html"
    assert manifest["background"]["service_worker"] == "service_worker.js"
    assert "activeTab" in manifest["permissions"]
    assert "scripting" in manifest["permissions"]
    assert "alarms" in manifest["permissions"]
    assert "storage" in manifest["permissions"]
    assert all((COLLECTOR / asset).is_file() for asset in (
        manifest["action"]["default_popup"],
        manifest["background"]["service_worker"],
        manifest["content_scripts"][0]["js"][0],
        "popup.js",
    ))


def test_extension_captures_live_document_dom_and_posts_only_to_loopback() -> None:
    content = (COLLECTOR / "content.js").read_text(encoding="utf-8")
    worker = (COLLECTOR / "service_worker.js").read_text(encoding="utf-8")

    assert "document.documentElement.outerHTML" in content
    assert "window.location.href" in content
    assert 'priceranges: "/27/priceranges"' in content
    assert 'market: "/27/market"' in content
    assert "new Date().toISOString()" in content
    assert "chrome.alarms.onAlarm" in worker
    assert "MIN_INTERVAL_SECONDS = 60" in worker
    assert "http://127.0.0.1:8000/api/collector/futbin/market-player-list" in worker
    assert "http://127.0.0.1:8000/api/collector/futbin/priceranges" in worker
    assert "http://127.0.0.1:8000/api/collector/futbin/market" in worker
    assert "fetch(API_URLS[captureType]" in worker
    assert 'fetch("https://www.futbin.com' not in worker


def test_extension_worker_auto_capture_flow_with_mocked_chrome_apis() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to run the dependency-free Chrome API mock tests.")
    result = subprocess.run(
        [node, "--test", str(COLLECTOR / "tests" / "service_worker.test.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
