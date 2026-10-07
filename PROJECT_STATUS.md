# Project Status

## Current milestone

**M1.5 — Browser Collector POC**

## Completed

- M1.1 FastAPI foundation, environment-backed settings, normalized market observation model, provider contract, and baseline API tests.
- PostgreSQL persistence with SQLAlchemy 2.x and psycopg 3.
- Async SQLAlchemy engine and request-scoped session dependency, initialized lazily from `DATABASE_URL`.
- `PriceObservationRepository` save and filtered history query operations.
- Alembic initial migration and a Docker Compose PostgreSQL service.
- `/health/db` connectivity diagnostic; `/health` contract is unchanged.
- Unit and PostgreSQL integration test coverage; integration tests require `TEST_DATABASE_URL` and do not substitute SQLite.
- Provider-neutral raw observation contract and deterministic `TestMarketDataProvider` with four fixed PC observations.
- Batch ingestion service that validates and normalizes the full batch before repository persistence.
- PostgreSQL unique identity constraint and conflict-safe batch insert for source/card/platform/timestamp idempotency.
- Manual runner at `python -m app.services.run_test_ingestion`; no scheduler or public ingestion endpoint.
- Offline FUTBIN FC27 page parsers and parser-quality reports; source rows are retained/rejected with diagnostics, and low-quality snapshots are marked invalid.
- Local FastAPI capture endpoint for `/27/market-player-list` and a manual Chrome Manifest V3 extension that sends the currently open page's `outerHTML` through its service worker.
- The capture endpoint validates URL, timezone-aware/fresh capture time, and HTML size, then returns parsed rows and quality metrics without database writes.

## Verification status

- M1.5 full test suite: 65 passed, 3 skipped; `git diff --check` passes.
- A running Uvicorn instance on `127.0.0.1` accepted the saved market-player-list fixture: HTTP 200, valid quality, 116 parsed records, zero rejected rows.
- Chrome unpacked-extension installation and live page capture remain a manual verification step because no Chrome browser instance was available in the implementation environment. No live FUTBIN request was made by backend tests.

## Next milestone

**Next milestone — to be defined after M1.5 review.**

## Architecture decisions

- `PriceObservation` is the provider-independent domain object; its `card_id`, `platform`, `price`, `observed_at`, and `source` fields map directly to the database table. M1.1's `item_id`/`provider` input names and `MarketPriceSnapshot` type remain supported for compatibility.
- `PriceObservationRepository` is the database boundary: callers pass domain observations; SQLAlchemy records stay inside persistence code.
- `MarketDataProvider` returns source-neutral `RawMarketObservation` batches. `MarketDataIngestionService` attaches the provider source name, validates through `PriceObservation`, and sends normalized batches only to the repository.
- Idempotency is scoped to `(card_id, platform, observed_at, source)`. PostgreSQL's unique constraint and `ON CONFLICT DO NOTHING` make batch reruns safe while preserving observations from distinct providers.
- A validation error rejects the batch before the repository is called, so invalid input cannot partially persist a batch.
- Async sessions are created from `DATABASE_URL`; importing or starting the API does not require a live database connection.
- Alembic owns schema changes. The migration chain creates `price_observations` and its composite unique history/idempotency index.
- PostgreSQL integration tests use the explicitly configured `TEST_DATABASE_URL`; no SQLite approximation is used.
- Local `.env` is loaded by the central configuration module for both the API and Alembic; explicit process environment variables take precedence.
- The browser extension is a thin manual capture surface: it reads `document.documentElement.outerHTML` once, then sends captured HTML and page metadata to the loopback API. Parsing, URL checks, and quality decisions stay in Python.
- The collector API listens on loopback when run with the documented Uvicorn command, accepts one supported FUTBIN path, and does not persist captures.

## Deliberately deferred

- FUT.GG and other external/community data sources, and automated multi-page collection.
- Automated collection schedules, retention policies, and database deployment/backup operations.
- External market data sources, market scanning, trading signals, AI analysis, and frontend dashboard.
