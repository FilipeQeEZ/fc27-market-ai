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

**M1.3 — Provider-neutral market data ingestion pipeline** is in place. The application has a deterministic test provider, batch normalization/validation, PostgreSQL persistence through the repository, and idempotent inserts. No real market data provider is connected. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for architecture and status.
