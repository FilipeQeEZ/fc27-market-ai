# Project Status

## Current milestone

**M2.2 — Automatic Market Context Collector**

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
- The capture endpoint validates URL, timezone-aware/fresh capture time, and HTML size; valid accepted market-list rows and capture quality telemetry are persisted to PostgreSQL.
- Added an unpacked Chrome MV3 extension auto-capture mode with configurable 60–86400 second interval (default 300), immediate first capture, start/stop controls, and browser alarm scheduling. Manual capture remains available.
- Extended the same capture path with explicit page selection for `/27/priceranges` and `/27/market`; capture only accepts the matching already-open page and does not navigate.
- Added `POST /api/collector/futbin/priceranges` and `POST /api/collector/futbin/market`, reusing the existing offline parsers and `ParseReport` quality contract. The M2.1 endpoint/request contract remains compatible.
- Added PostgreSQL capture-run telemetry plus normalized price-range event, platform market-index snapshot, intraday/daily point, and top-mover tables. Source `updated_on` dates and graph `point_at` times remain distinct from backend `observed_at`.
- Capture UUID uniqueness makes exact delivery retries idempotent without deduplicating later captures with unchanged values. Partial valid captures persist accepted rows with rejection diagnostics; invalid-quality captures persist telemetry only.
- Added capture-run and market-player-snapshot persistence, keyed by capture UUID and unique per player/platform within each capture. Retries of the same capture ID are idempotent; new capture IDs retain repeated prices as history.
- Invalid-quality and parser-error captures retain run status and diagnostics but do not store market rows. Backend receipt time is stored as `observed_at` separately from browser `captured_at`.
- Added capture status endpoint and PostgreSQL-only integration tests for valid, repeated, partial, invalid-quality, and duplicate capture scenarios.

## Verification status

- M2.1 end-to-end verification completed: `pytest` 74 passed, 0 skipped; Alembic revision `0003_market_player_capture`. Live Chrome capture returned 120 records and 0 rejected rows; PostgreSQL contained 240 `market_player_snapshots` across 2 runs.
- M2.2 PostgreSQL migration `0004_market_context_data` applied; current head is `0004_market_context_data`.
- Full suite with `TEST_DATABASE_URL` set to `DATABASE_URL`: 83 passed, 0 skipped. This includes PostgreSQL integration tests for price ranges, market-index platform/history series, partial and invalid quality reports, and capture retry idempotency.
- Mocked Chrome tests cover all three page types; no live FUTBIN network request is made by tests. `git diff --check` passes.

## Next milestone

**Next milestone — to be defined after M2.2 review.**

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
- The browser extension is a thin capture surface: a content script reads `document.documentElement.outerHTML`; the service worker sends the snapshot to the loopback API and never parses HTML. Parsing and quality decisions stay in Python.
- M2.1 automatic collection applies to the active, manually opened FUTBIN market player-list page; M2.2 extends explicit capture to the active price-ranges and market-index pages. Collection does not navigate, fetch FUTBIN from the backend, or bypass access controls. Browser alarms are best-effort, not exact-time scheduling.
- PostgreSQL stores capture run telemetry separately from normalized market-list rows. `captured_at` is client-reported context; server-generated `observed_at` anchors history. Capture UUID makes delivery retry safe without collapsing distinct captures with the same prices.
- Market-context parsing remains source-specific and outside persistence. `price_range_events` preserve the parser's player/rating/position/version and old/new bounds plus FUTBIN's `updated_on`; market-index snapshots keep platform summary values, and point rows retain series type, ordinal, timestamp, and value.
- The shared extension offers an explicit page type and sends captures only to the matching endpoint. It never changes page location; automatic mode observes whichever selected page is currently open.
- `scripts/run_api.py` starts Uvicorn with a selector event loop so async psycopg works on Windows without relying on deprecated global loop policies.

## Deliberately deferred

- FUT.GG and other external/community data sources, and automated multi-page collection.
- Player-page deep collection, sales history, server-side schedulers/workers, automatic multi-page navigation, retention policies, and database deployment/backup operations.
- External market data sources, market scanning, trading signals, AI analysis, and frontend dashboard.
