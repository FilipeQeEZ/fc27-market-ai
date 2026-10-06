# Project Status

## Current milestone

**M1.1 — Backend Foundation**

## Completed

- Preserved the existing FastAPI root and health endpoints and organized them under an API router.
- Added environment-backed `DATABASE_URL`, `ENVIRONMENT`, and `DEBUG` settings, plus a secret-free `.env.example`.
- Added a normalized, validated market price snapshot and an asynchronous provider contract.
- Declared runtime and development dependencies, added backend tests, and ignored local environments and common generated files.
- Documented local startup and the current project scope in the README.

## Next milestone

**M1.2 — Not yet specified.** The implementation brief did not define its scope; agree on it before starting work.

## Architecture decisions

- Keep provider-specific fetching behind a small `MarketDataProvider` protocol; no provider integration exists yet.
- Treat market observations as normalized domain data with item ID, platform, coin price, timezone-aware observation time, and source name.
- Read configuration from process environment variables without adding a dotenv dependency. `.env.example` documents values but is not implicitly loaded.
- Keep database configuration ready for later persistence; no database client, schema, or migrations are included in this milestone.

## Deliberately deferred

- FUTBIN/FUT.GG integrations, scraping, and other external/community data sources.
- PostgreSQL persistence, migrations, and market history ingestion.
- SBC, rewards, event/supply analysis, trading signals, AI analysis, and frontend dashboard.
