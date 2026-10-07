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

## Automatic market collector (M2.1–M2.3)

The unpacked Chrome MV3 extension captures the current DOM from the supported FUTBIN FC27 pages. It reads `document.documentElement.outerHTML` and sends the HTML and capture metadata through its service worker to the local API. The backend validates the exact supported URL and timestamp, parses with the existing parser, records capture quality/rejections, and persists accepted records to PostgreSQL. The backend never requests FUTBIN.

Start the API on loopback (the collector expects this address):

```powershell
python scripts/run_api.py --host 127.0.0.1 --port 8000
```

Install the extension in Chrome:

1. Open `chrome://extensions` and enable **Developer mode**.
2. Choose **Load unpacked** and select the repository's `collector` directory.
3. Open the FUTBIN FC27 page you intend to capture normally and wait for its content to render.
4. In the extension popup, **Capture FUTBIN** manually captures the selected page type from the currently open matching page. To start autonomous collection, open any one of the three supported pages and choose **Start auto capture**. The extension cycles through `/27/market-player-list`, `/27/priceranges`, and `/27/market` in that fixed order, navigating only among these exact URLs. The configured interval (minimum 60 seconds; default 300 seconds) is the gap between capture attempts, so each source is visited once per three steps. Choose **Stop auto capture** to stop the queue. Manual capture remains available independently.
5. The popup reports running/stopped state, current/next source, next scheduled time, per-source last success/failure, duration, accepted/rejected rows, quality validity, and errors. `GET /api/collector/futbin/monitoring/status` reports persisted last-success/last-failure quality details per source; the legacy `GET /api/collector/futbin/market-player-list/status` remains available. The backend generates `observed_at`; browser `captured_at` is retained separately.

The backend accepts only the three listed FUTBIN URLs, HTML up to 15 million characters, and timezone-aware capture timestamps from the last 24 hours (with five minutes of future clock skew). Low-quality and parser-error captures are recorded for diagnostics, but their market rows are not persisted. Valid captures preserve accepted records and row rejection metrics. Each capture has a UUID; retrying the same capture ID is idempotent, while a new capture ID creates a new history point even when values match. The extension makes one bounded retry for network errors and HTTP 5xx responses using the same capture ID; it does not retry HTTP 429 or validation failures. A source failure is recorded before the queue moves on. Chrome alarms are browser-managed and may not fire at exact wall-clock intervals.

Capture requests go to the corresponding local endpoint:

- `POST /api/collector/futbin/market-player-list` for player-list snapshots (M2.1).
- `POST /api/collector/futbin/priceranges` for player price-range events.
- `POST /api/collector/futbin/market` for market-index context.

Apply schema migrations before starting the collector API:

```powershell
python -m alembic upgrade head
```

The `market_player_capture_runs` and `market_player_snapshots` tables store M2.1 capture metadata and accepted player-list rows. M2.2 adds `market_context_capture_runs`, `price_range_events`, `market_index_snapshots`, `market_index_points`, and `market_index_top_movers`. These preserve source dates separately from backend observation times, PC/PS index series, and per-capture movers. Read recent data with SQL, for example:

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

## Deterministic market features (M3.1)

The read-only feature API derives player price history, platform market-index changes/breadth, price-range change events, and data-quality metrics from persisted M2.x observations. Endpoints are `GET /api/features/players/{player_id}/{platform}`, `GET /api/features/market`, and `GET /api/features/price-ranges`. Each accepts an optional timezone-aware `as_of` query parameter for point-in-time calculations. Insufficient history and missing intervals are represented by explicit statuses and null values. Calculations use backend `observed_at`, exclude future observations, and do not generate trading recommendations.

Player price-range position is reported as unavailable because current player snapshots do not contain platform-specific current bounds. Price-range events have no platform in their source contract, so their platform remains unknown. The repository currently contains only a small player snapshot history and no market-index or price-range captures; longer-window features will remain unavailable until collection builds history. No raw-table migration is part of M3.1.

## Project stage

**M3.1 — Market Feature Engine implemented.** This adds deterministic read-only feature calculations and API queries without LLM analysis or trading signals. M2.1–M2.3 collection remains unchanged. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for architecture, current data limitations, and the next milestone.
