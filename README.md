# FC27 Market AI

FC27 Market AI is a PC-focused Ultimate Team market intelligence project. The backend is being built around normalized market observations and a provider-independent data pipeline.

## Stack

- Python 3.11+, FastAPI, and Uvicorn
- SQLAlchemy 2.x with PostgreSQL through psycopg 3
- Alembic migrations
- Pytest; persistence integration tests use PostgreSQL directly

## Local setup

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
docker compose up -d db
```

Docker Compose reads the local `.env` file for `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. The application and Alembic also load `.env` from the repository root automatically. Process environment variables take precedence over values from the file. The example values are for local development only:

```powershell
python -m alembic upgrade head
python scripts/run_api.py
```

The API is at `http://127.0.0.1:8000/`; `/health` reports API process health and `/health/db` checks PostgreSQL connectivity. OpenAPI docs are at `/docs`.

## Automatic bulk market collector (M2.1)

The unpacked Chrome MV3 extension captures the current DOM only from the open FUTBIN FC27 market player list page. It reads `document.documentElement.outerHTML` and sends the HTML and capture metadata through its service worker to the local API. The backend validates the page URL and timestamp, parses with the existing parser, records capture quality/rejections, and persists accepted rows to PostgreSQL. The backend never requests FUTBIN.

Start the API on loopback (the collector expects this address):

```powershell
python scripts/run_api.py --host 127.0.0.1 --port 8000
```

Install the extension in Chrome:

1. Open `chrome://extensions` and enable **Developer mode**.
2. Choose **Load unpacked** and select the repository's `collector` directory.
3. Open `https://www.futbin.com/27/market-player-list` normally and wait for its market table to render.
4. Click the **FC27 Market AI — FUTBIN Capture** extension. Use **Capture FUTBIN** for one capture, or set an interval (minimum 60 seconds; default 300 seconds) and choose **Start auto capture**. Auto mode captures immediately, then uses Chrome alarms while the supported market-list tab is active. Choose **Stop auto capture** to disable it.
5. The popup reports the latest capture result and accepted/rejected row counts. `GET /api/collector/futbin/market-player-list/status` reports the latest successful and failed captures. The backend generates `observed_at`; browser `captured_at` is retained separately.

The backend accepts only the FUTBIN `/27/market-player-list` URL, HTML up to 15 million characters, and timezone-aware capture timestamps from the last 24 hours (with five minutes of future clock skew). Low-quality and parser-error captures are recorded for diagnostics, but their market rows are not persisted. Valid snapshots preserve accepted rows and row rejection metrics. Each capture has a UUID; retrying the same capture ID is idempotent, while a new capture ID creates a new history point even when the prices match. Chrome alarms are browser-managed and may not fire at exact wall-clock intervals.

Apply schema migrations before starting the collector API:

```powershell
python -m alembic upgrade head
```

The new `market_player_capture_runs` table stores capture metadata and quality, and `market_player_snapshots` stores accepted per-player/per-platform rows. Read recent data with SQL, for example:

```sql
SELECT player_id, platform, current_price, observed_at
FROM market_player_snapshots
ORDER BY observed_at DESC
LIMIT 20;
```

## Tests

The regular test suite includes fast unit tests and Node-based mocked extension tests (Node.js required for the extension test file). PostgreSQL integration tests are skipped unless `TEST_DATABASE_URL` points to a migrated PostgreSQL database using psycopg. Use a dedicated test database because tests write and remove test rows; SQLite is not used as a substitute.

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg://fc27:local_dev_password@127.0.0.1:5432/fc27_market_ai"
python -m pytest
```

To run against a separate test database, create it first, set `TEST_DATABASE_URL` to it, then run `python -m alembic upgrade head` with `DATABASE_URL` set to the same test database.

## Manual test ingestion

With PostgreSQL running and the schema migrated, run the deterministic provider once:

```powershell
python -m app.services.run_test_ingestion
```

The provider returns four fixed PC observations with stable UTC timestamps. The ingestion service validates and normalizes the entire batch before passing it to the repository. Repeating the command skips already stored source/card/platform/timestamp identities.

## Project stage

**M2.1 — Automatic Bulk Market Collector — complete.** Live end-to-end verification confirmed 120 parsed records with no rejected rows and 240 persisted market snapshots across two capture runs. Collection remains restricted to the manually opened market player list page and depends on the user's browser and local API. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for architecture and status.
