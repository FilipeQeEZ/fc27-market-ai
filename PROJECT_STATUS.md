# Project Status

## Current milestone

**M3.1 — Market Feature Engine**

## Completed

- M3.1 adds a deterministic, read-only feature layer over existing M2.1/M2.2 capture tables; raw capture schemas and migrations are unchanged.
- Player/platform features include latest observed price, point-in-time window changes (5m/15m/1h/3h/24h), percentage/rate changes, 24h rolling high/low/mean/median and guarded z-score, freshness, missing-interval counts, duplicate/conflict handling, and capture-quality metrics. Insufficient history and unavailable price-range position are explicit statuses/null values.
- Market features include per-platform current market index/momentum and window changes, one-hour rising/falling/flat breadth, data freshness, capture quality, duplicate/conflict and missing-interval metrics. No regime is inferred without validated thresholds.
- Price-range features preserve each stored event's source date separately from server `observed_at`, calculate old/new bound deltas and direction, and report platform as unknown because the existing event contract has no platform field.
- All analytical inputs are ordered and filtered by server `observed_at`; future observations are excluded at the requested point in time. Calculations are pure functions in `app/features/market.py`; repository/service/API concerns are separate.
- Added read-only endpoints: `/api/features/players/{player_id}/{platform}`, `/api/features/market`, and `/api/features/price-ranges`.
- Current database history inspected for M3.1 is sparse: player snapshots are limited to two close captures, while market-index and price-range tables have no captures. Longer-window feature results therefore correctly report insufficient history until collection accumulates it.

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
- M2.1 first added an unpacked Chrome MV3 extension auto-capture mode with configurable 60–86400 second interval (default 300), start/stop controls, and browser alarm scheduling. M2.3 replaced the single-source timer with the three-source queue below; its first scheduled capture occurs after the configured interval. Manual capture remains available.
- M2.2 extended the capture path with explicit page selection for `/27/priceranges` and `/27/market`; manual capture still requires a matching open page. M2.3 adds scheduled navigation among only those supported URLs.
- Added `POST /api/collector/futbin/priceranges` and `POST /api/collector/futbin/market`, reusing the existing offline parsers and `ParseReport` quality contract. The M2.1 endpoint/request contract remains compatible.
- Added PostgreSQL capture-run telemetry plus normalized price-range event, platform market-index snapshot, intraday/daily point, and top-mover tables. Source `updated_on` dates and graph `point_at` times remain distinct from backend `observed_at`.
- Capture UUID uniqueness makes exact delivery retries idempotent without deduplicating later captures with unchanged values. Partial valid captures persist accepted rows with rejection diagnostics; invalid-quality captures persist telemetry only.
- Added an extension-owned fixed source queue for `/27/market-player-list`, `/27/priceranges`, and `/27/market`, with an interval of at least 60 seconds between attempts. It navigates only between those exact FUTBIN URLs and continues to the next source after an isolated failure.
- Automatic collection retries network failures and HTTP 5xx responses once using the same capture UUID. HTTP 429 and validation/parser failures are not retried. Existing manual capture remains available and the M2.1 request contract is unchanged.
- Extension status includes running/stopped, current and next source/time, per-source last success/failure, duration, accepted/rejected counts, quality validity, and errors. Added `/api/collector/futbin/monitoring/status` to read last successful/failed persisted run details per source from existing capture telemetry.
- No database schema migration was needed; collection schedule/runtime and capture duration are extension-local, while persisted quality/run state uses the existing M2.1/M2.2 capture tables.
- Added capture-run and market-player-snapshot persistence, keyed by capture UUID and unique per player/platform within each capture. Retries of the same capture ID are idempotent; new capture IDs retain repeated prices as history.
- Invalid-quality and parser-error captures retain run status and diagnostics but do not store market rows. Backend receipt time is stored as `observed_at` separately from browser `captured_at`.
- Added capture status endpoint and PostgreSQL-only integration tests for valid, repeated, partial, invalid-quality, and duplicate capture scenarios.

## Verification status

- M3.1 verification: full PostgreSQL-enabled suite `100 passed, 0 skipped`; browser service-worker tests `11 passed`; `git diff --check` clean. Pytest reports one non-blocking Starlette/httpx deprecation warning.

- M2.1 end-to-end verification completed: `pytest` 74 passed, 0 skipped; Alembic revision `0003_market_player_capture`. Live Chrome capture returned 120 records and 0 rejected rows; PostgreSQL contained 240 `market_player_snapshots` across 2 runs.
- M2.2 PostgreSQL migration `0004_market_context_data` applied; current head is `0004_market_context_data`.
- Full suite with `TEST_DATABASE_URL` set to `DATABASE_URL`: 83 passed, 0 skipped. This includes PostgreSQL integration tests for price ranges, market-index platform/history series, partial and invalid quality reports, and capture retry idempotency.
- M2.3 full PostgreSQL-enabled suite: 83 passed, 0 skipped. Extension tests cover scheduling, source rotation, start/stop, manual capture compatibility, exact URL allowlisting, one same-UUID retry for transient failure, 429 non-retry, failed-source isolation, and per-source status. PostgreSQL tests exercise persisted monitoring status.
- Mocked Chrome tests cover all three page types; no live FUTBIN network request is made by tests. `git diff --check` passes.

## Next milestone

**Next milestone — M3.2 to be defined after M3.1 review.**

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
- Automatic collection begins only from a supported FUTBIN tab, then rotates the fixed source list in that tab. It navigates only to the three hardcoded supported URLs, never fetches FUTBIN from the backend, and does not bypass access controls. Browser alarms are best-effort, not exact-time scheduling.
- PostgreSQL stores capture run telemetry separately from normalized market-list rows. `captured_at` is client-reported context; server-generated `observed_at` anchors history. Capture UUID makes delivery retry safe without collapsing distinct captures with the same prices.
- Market-context parsing remains source-specific and outside persistence. `price_range_events` preserve the parser's player/rating/position/version and old/new bounds plus FUTBIN's `updated_on`; market-index snapshots keep platform summary values, and point rows retain series type, ordinal, timestamp, and value.
- Manual extension capture uses an explicit page type and only posts from the matching whitelisted page. Scheduled mode navigates its selected tab among the three hardcoded FUTBIN source URLs; it never navigates to arbitrary URLs.
- `scripts/run_api.py` starts Uvicorn with a selector event loop so async psycopg works on Windows without relying on deprecated global loop policies.

## Deliberately deferred

- FUT.GG and other external/community data sources, and automated multi-page collection.
- Player-page deep collection, sales history, server-side schedulers/workers, automatic multi-page navigation, retention policies, and database deployment/backup operations.
- External market data sources, market scanning, trading signals, AI analysis, and frontend dashboard.
