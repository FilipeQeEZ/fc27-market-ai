# Project Status

## Current milestone

**M4.1 — Deterministic Signal Engine**

## Completed

- M4.1 adds pure deterministic signal calculations in `app/features/signals.py`, PostgreSQL-backed read orchestration in `app/services/signals.py`, typed contracts and read-only endpoints `/api/signals/players/{player_id}/{platform}`, `/api/signals/market`, and `/api/signals`. Signals are generated on request; no signal persistence or migration was added.
- Supported signal types are `UNDERVALUED_DIP`, `MOMENTUM_ENTRY`, `MARKET_PANIC`, `RANGE_CHANGE_OPPORTUNITY`, `MARKET_RECOVERY`, and `RELATIVE_STRENGTH`. They use M3.1 price/index features, M3.2 anomaly evidence, and M3.3 platform regimes/events. Unsupported leak/SBC/external-event investing is not inferred.
- Scoring does not use the M3.2 anomaly score. For a qualifying candidate: `clip(25 + max(movement_points, level_points) + context_points + independent_confirmation_points - contradiction_penalty - quality_penalty, 0, 100)`. Movement contributes `min(30, round(15 × max(0, normalized_move / trigger − 1)))`; level contributes `min(25, round(12.5 × max(0, normalized_level / trigger − 1)))`; only the stronger correlated view of the card-price series is counted. Context is capped at 25, independent confirmation at 20, contradiction penalty at 30, and quality penalty at 25.
- Confidence is independent of score: baseline 20, up to 20 for additional priced observations after six, up to 20 for freshness, up to 16 for independent confirmation, minus data-quality penalty and a 15-point known-conflict penalty; it caps at 90. At the six-observation minimum, confidence remains below the BUY threshold without deeper history or stronger independent evidence. Confidence is not a probability of profit. Risk is HIGH for shallow/stale/poor/conflicting or shock/high-volatility evidence; LOW requires at least 12 recent observations, freshness ≤5 minutes, clean quality, multiple confirmations and a calm/bullish regime. Unknown source platform yields UNKNOWN risk.
- BUY requires the signal-specific entry conditions plus score ≥75, confidence ≥60, and LOW/MEDIUM risk. WATCH is used for supported but non-actionable setups; AVOID is used for material contradiction. SELL is not generated because current data does not indicate user ownership. Time horizons reflect source windows only: 5m/15m→VERY_SHORT, 1h→SHORT, 3h/24h→MEDIUM; LONG is not inferred. Signals are deterministic analytical outputs, not guarantees of profit.
- Every signal includes entry and invalidation conditions, evidence, generated/as-of timestamps, current/reference price where available, direction, status and reason. Expected future return is left null because the history does not justify a forecast. Price-range signals retain `platform=null`; platform is never inferred. Market-wide panic requires a bearish broad-market event plus a same-platform cluster of at least five distinct card anomalies and is WATCH-only. Momentum BUY requires relative benchmark confirmation or a separate positive move anomaly on another window and two consecutive price increases across three distinct recent observations; one M3.2 anomaly or one isolated price spike is insufficient. Level and movement evidence from one card series are not treated as independent. Recovery BUY additionally requires positive relative-market confirmation and the same two-step price persistence.
- M4.1 keeps raw observations unchanged and excludes records after `as_of`. Market/player batch caps from M3.3 remain visible as partial coverage; BUY is downgraded to WATCH and signal risk is raised when relevant source coverage is truncated. No LLM, automatic trade execution, coin allocation, backtesting/calibration, or external intelligence is included.
- Different signal types are evaluated independently and may coexist; the engine does not net them into a single action. Equivalent same-type outputs for the same identity/as-of use the same deterministic ID and are deduplicated.

- M3.3 adds a pure deterministic event/regime layer in `app/features/events.py`, PostgreSQL-backed read orchestration in `app/services/events.py`, typed API contracts and read-only endpoints `/api/events/market`, `/api/events/anomalies`, `/api/events/price-ranges`, and `/api/regimes/market`. Derived events/regimes are calculated on demand; no migration or raw-table mutation was added.
- Supported event types: `MARKET_WIDE_MOVE` requires both PC and PS to move at least 5% in the same direction over 3h (magnitude is the smaller observed move); severity bands are low 5–<8%, moderate 8–<12%, high 12%+. `MARKET_SHOCK` requires a 3h move of at least `max(12%, historical median absolute 3h return + 3 × 1.4826 × MAD)` and six prior non-overlapping 3h baseline windows.
- `ANOMALY_CLUSTER` groups at least five distinct player cards with same-platform, same-direction M3.2 anomalies using their source timestamps within a 15m window; a card contributes at most once per direction and original anomaly IDs are preserved. `PRICE_RANGE_EVENT` retains unknown platform identity and uses the M3.2 25% OR 50,000 coin rule within three hours; individual severity is low below 2× trigger, moderate at 2× and high at 3×. Three or more changes inside 30m are grouped (moderate for 3–4, high for 5+). `POSSIBLE_EXTERNAL_EVENT` requires a market shock plus an aligned anomaly cluster and explicitly reports cause unknown / external confirmation required.
- Regime states are `CALM`, `BULLISH`, `BEARISH`, `HIGH_VOLATILITY`, `SHOCK`, `TRANSITION`, `INSUFFICIENT_HISTORY`, and `STALE_DATA`. Decision precedence is invalid/missing history, stale data, shock, aligned bull/bear, high volatility, calm, then transition. Bull/bear needs a 3h return at least 5%, a same-direction 1h return and 30m persistence confirmation. High volatility needs at least four hourly returns averaging 2.5% absolute movement; calm requires a 3h return within 2% and mean absolute hourly movement at most 1.5%. The documented threshold boundaries are inclusive. Regime confidence is 75/55/30 for high/moderate/low evidence coverage (unavailable if insufficient), not a probability. PC/PS remain separate; a global regime is classified only when both fresh platform states agree.
- Magnitude/severity and evidence confidence are separate. Event confidence is an evidence-coverage indicator or carries forward M3.2 confidence; it is not a probability. FUTBIN's 0–100 market-momentum gauge is not used to infer direction because its time/direction semantics are not validated. Stale, invalid-quality, conflicting-platform, and insufficient-history conditions remain explicit; no cause is inferred.
- M3.3 scans at most 20,000 player snapshots from the preceding 24h for cluster inputs, 10,000 market-index rows and 1,000 price-range rows. If a query exceeds its cap, event responses report `status=partial`, `input_coverage=truncated`, and the affected source limit; regime responses do the same for market-index history. Events and regimes are not persisted. Point-in-time rules exclude observations, anomalies and ranges after `as_of`.

- M3.2 adds a deterministic anomaly layer above M3.1 with pure rules in `app/features/anomalies.py`, orchestration in `app/services/anomalies.py`, typed API contracts, and read-only endpoints `/api/anomalies/players/{player_id}/{platform}` and `/api/anomalies/market`.
- Implemented `PRICE_LEVEL_ANOMALY` (rolling-median deviation or prior-history z-score), `PRICE_MOVE_ANOMALY` (strongest qualifying M3.1 time-window move), `RELATIVE_MARKET_ANOMALY` (same-window player/index divergence with baseline and current timestamps aligned within 15 minutes), `PRICE_RANGE_ANOMALY` (large recent bound changes), and `MARKET_ANOMALY` (market-index move or source momentum).
- Screening thresholds are explicit, documented heuristics, not calibrated statistical-significance claims. A score is `min(100, round(25 × magnitude / trigger))`; severity is low below 50, medium 50–74, high 75+. Confidence is separate, starts at 25 at the minimum sample count, increases with observations, subtracts capture/data-quality penalties, and caps at 90. Single-event range checks have confidence 45.
- Minimum data requirements: six priced observations in the last 24h for level checks (current plus five prior), two usable observations for movement and market-index changes, aligned PC/PS market data for relative checks, and a range event observed within three hours. Stale, insufficient-history, and insufficient-quality states are explicit.
- Anomaly IDs are UUIDv5 values based on anomaly kind and source identity/window timestamps. Responses include supporting metrics, thresholds, confidence status, sufficiency state, and feature timestamps. The engine rejects future feature timestamps and all upstream M3.1 queries are bounded by `observed_at <= as_of`.
- M3.2 adds no database tables/migrations and does not alter capture persistence. The player feature result now retains its 24h observation timestamps in memory so level-anomaly evidence can identify the inputs; no raw observation values are duplicated into the anomaly layer.
- Deliberately not inferred: historical percentile tails, move acceleration, or price response after a range change; current M3.1 history contracts do not provide sufficient calibrated/aligned evidence. The anomaly thresholds are heuristic screens, not trade recommendations.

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

- M3.3 verification: PostgreSQL-enabled full suite `136 passed, 0 skipped`; service-worker suite `11 passed, 0 failed`; `git diff --check` clean. PostgreSQL/API integration covers market shocks, anomaly/range events, regimes, and exclusion of future market/player/range rows. Pytest reports one non-blocking Starlette/httpx deprecation warning.

- M3.2 verification: PostgreSQL-enabled full suite `121 passed, 0 skipped`; browser service-worker tests `11 passed`; `git diff --check` clean. Pytest reports one non-blocking Starlette/httpx deprecation warning.

- M3.1 verification: full PostgreSQL-enabled suite `100 passed, 0 skipped`; browser service-worker tests `11 passed`; `git diff --check` clean. Pytest reports one non-blocking Starlette/httpx deprecation warning.

- M2.1 end-to-end verification completed: `pytest` 74 passed, 0 skipped; Alembic revision `0003_market_player_capture`. Live Chrome capture returned 120 records and 0 rejected rows; PostgreSQL contained 240 `market_player_snapshots` across 2 runs.
- M2.2 PostgreSQL migration `0004_market_context_data` applied; current head is `0004_market_context_data`.
- Full suite with `TEST_DATABASE_URL` set to `DATABASE_URL`: 83 passed, 0 skipped. This includes PostgreSQL integration tests for price ranges, market-index platform/history series, partial and invalid quality reports, and capture retry idempotency.
- M2.3 full PostgreSQL-enabled suite: 83 passed, 0 skipped. Extension tests cover scheduling, source rotation, start/stop, manual capture compatibility, exact URL allowlisting, one same-UUID retry for transient failure, 429 non-retry, failed-source isolation, and per-source status. PostgreSQL tests exercise persisted monitoring status.
- Mocked Chrome tests cover all three page types; no live FUTBIN network request is made by tests. `git diff --check` passes.

## Next milestone

**Next milestone — to be defined after M3.3 review. M4 has not started.**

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
