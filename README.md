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
uvicorn app.main:app --reload
```

The API is at `http://127.0.0.1:8000/`; `/health` reports API process health and `/health/db` checks PostgreSQL connectivity. OpenAPI docs are at `/docs`.

## Browser collector POC

The unpacked Chrome MV3 extension captures the current DOM only for the open FUTBIN FC27 market player list page. It reads `document.documentElement.outerHTML` and sends the HTML and capture metadata through its service worker to the local API. The backend validates the page URL and timestamp, parses with the existing offline parser, and returns its quality report and normalized records. It does not fetch FUTBIN itself and does not write captures to PostgreSQL.

Start the API on loopback (the collector expects this address):

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Install the extension in Chrome:

1. Open `chrome://extensions` and enable **Developer mode**.
2. Choose **Load unpacked** and select the repository's `collector` directory.
3. Open `https://www.futbin.com/27/market-player-list` normally and wait for its market table to render.
4. Click the **FC27 Market AI — FUTBIN Capture** extension, then **Capture FUTBIN**.
5. The popup reports parsed record and rejected row counts. The response is also available in the request made to `POST /api/collector/futbin/market-player-list` in the local API; no external FUTBIN request is made by the backend.

The backend accepts only the FUTBIN `/27/market-player-list` URL, HTML up to 15 million characters, and timezone-aware capture timestamps from the last 24 hours (with five minutes of future clock skew). Invalid-quality reports are returned visibly. Captures stay in memory for the response; persistence and automated collection are out of scope.

## Tests

The regular test suite includes fast unit tests. PostgreSQL integration tests are skipped unless `TEST_DATABASE_URL` points to a migrated PostgreSQL database using psycopg. Use a dedicated test database because the tests write and remove uniquely named test rows; SQLite is not used as a substitute.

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

**M1.5 — Browser Collector POC** connects a manually opened FUTBIN market player list page to the local parser API. M1.1–M1.4 provide the backend, persistence, ingestion contracts, and offline FUTBIN parsing foundation. The collector is manual and limited to one page; it does not persist captures or scan automatically. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for architecture and status.
