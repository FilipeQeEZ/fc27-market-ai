# Project Status

## Current milestone

**M1.2 — PostgreSQL persistence layer**

## Completed

- M1.1 FastAPI foundation, environment-backed settings, normalized market observation model, provider contract, and baseline API tests.
- PostgreSQL persistence with SQLAlchemy 2.x and psycopg 3.
- Async SQLAlchemy engine and request-scoped session dependency, initialized lazily from `DATABASE_URL`.
- `PriceObservationRepository` save and filtered history query operations.
- Alembic initial migration and a Docker Compose PostgreSQL service.
- `/health/db` connectivity diagnostic; `/health` contract is unchanged.
- Unit and PostgreSQL integration test coverage; integration tests require `TEST_DATABASE_URL` and do not substitute SQLite.

## Verification status

- `.env` loading test, API/model tests, and PostgreSQL integration tests: 9 passed.
- `alembic upgrade head` completed against the running Docker PostgreSQL container; a second run was idempotent.
- PostgreSQL reports revision `0001_price_observations` and the expected table, constraint, and history index.
- On Windows, the PostgreSQL integration test runner uses `SelectorEventLoop`, which psycopg async requires instead of the default Proactor loop.

## Next milestone

**M1.3 — To be defined.** Agree on scope before implementation.

## Architecture decisions

- `PriceObservation` is the provider-independent domain object; its `card_id`, `platform`, `price`, `observed_at`, and `source` fields map directly to the database table. M1.1's `item_id`/`provider` input names and `MarketPriceSnapshot` type remain supported for compatibility.
- `PriceObservationRepository` is the database boundary: callers pass domain observations; SQLAlchemy records stay inside persistence code.
- Async sessions are created from `DATABASE_URL`; importing or starting the API does not require a live database connection.
- Alembic owns schema changes. The initial revision creates `price_observations` and its history index.
- PostgreSQL integration tests use the explicitly configured `TEST_DATABASE_URL`; no SQLite approximation is used.
- Local `.env` is loaded by the central configuration module for both the API and Alembic; explicit process environment variables take precedence.

## Deliberately deferred

- FUTBIN/FUT.GG integrations, scraping, and other external/community data sources.
- Automated collection schedules, retention policies, and database deployment/backup operations.
- External market data sources, market scanning, trading signals, AI analysis, and frontend dashboard.
