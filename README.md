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

## Deterministic anomaly screening (M3.2)

M3.2 adds read-only endpoints `GET /api/anomalies/players/{player_id}/{platform}` and `GET /api/anomalies/market`. Both accept timezone-aware `as_of`, `minimum_score` (0–100), `severity`, and `anomaly_type` filters. Responses include deterministic IDs, separate magnitude score and evidence confidence, check statuses, evidence thresholds, and timestamps used. They are screening results, not trade recommendations or statistical significance claims.

Initial conservative rule thresholds are explicit in `app/features/anomalies.py`: level deviation is 25% from the prior-only rolling median or an absolute prior-history z-score of 3; card moves use 8/12/20/35/60% for 5m/15m/1h/3h/24h; relative divergence is 15%, with a separate opposing-move rule requiring both sides to move at least 5%; market-index changes use 3/5/8/12/20% over those windows and absolute source momentum uses 5%; a price-range bound triggers at 25% or 50,000 coins. Relative comparisons require matching windows and baseline/current timestamps within 15 minutes. Level checks require six observations (one current plus five prior); movement/market-return checks require two usable observations; range checks require a recorded event observed within three hours.

Magnitude score is `min(100, round(25 × observed magnitude / trigger threshold))`: reaching a trigger scores 25, 2x scores 50, 3x scores 75, and 4x reaches 100. Severity follows magnitude (low below 50, medium 50–74, high 75+). Scores normalize against each rule's own trigger and are not calibrated probabilities or directly comparable cross-type significance measures; e.g. an 80 only means roughly 3.2× that rule's trigger. Confidence is separate: it starts at 25 for the minimum sample count and rises by five per additional observation, with explicit quality penalties and a 90 cap; range events start at 45 because a single event and unknown platform are weak context. Stale inputs suppress dependent checks; insufficient history or quality is returned explicitly. Thresholds are initial heuristics, not empirically calibrated percentiles. The engine does not estimate acceleration, historical move-tail percentiles, or price response after a range change because M3.1 does not yet expose adequate aligned history for those claims. No raw-table migration is part of M3.2.

## Project stage

**M3.3 — Event & Market Regime Detection implemented.** This adds deterministic events and point-in-time regimes above M3.1/M3.2 without trading recommendations or an LLM. M2.1–M2.3 collection and persisted raw tables remain unchanged. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for thresholds, known limitations, and verification.

## Deterministic market events and regimes (M3.3)

Read-only endpoints derive market events, anomaly clusters, price-range events, and market regimes without persisting derived state: `GET /api/events/market`, `/api/events/anomalies`, `/api/events/price-ranges`, and `/api/regimes/market`. Endpoints accept an aware `as_of`; event endpoints support lookback, platform (where known), type/severity and minimum-confidence filters. All calculations use persisted `observed_at` values at or before the requested cutoff. No migration or raw-table changes are required.

Supported events are `MARKET_WIDE_MOVE`, `MARKET_REGIME_CHANGE`, `ANOMALY_CLUSTER`, `PRICE_RANGE_EVENT`, `MARKET_SHOCK`, and `POSSIBLE_EXTERNAL_EVENT`. A broad move requires PC and PS to each move at least 5% in the same direction over 3h; magnitude is the smaller platform move, never an average. Severity bands are low 5–<8%, moderate 8–<12%, and high 12%+. A shock requires a 3h move at least `max(12%, historical median absolute 3h return + 3 × 1.4826 × MAD)` with six prior non-overlapping 3h return windows. A market anomaly/cluster conjunction on the same platform may produce `POSSIBLE_EXTERNAL_EVENT`; every such result explicitly marks cause unknown and requires outside confirmation.

Anomaly clusters group at least five distinct cards with same-platform, same-direction M3.2 price anomalies whose source observation times fit within 15 minutes. Each card contributes at most once per direction; original anomaly IDs remain in evidence. Price-range events use M3.2's 25% OR 50,000 coin threshold and a three-hour age limit; three or more within 30 minutes form a range cluster. Individual range-event magnitude is the strongest bound change as a multiple of its trigger; severity is low below 2×, moderate at 2×, and high at 3×. Cluster severity is moderate for 3–4 changes and high at 5+. Their platform remains unknown because the stored source contract does not identify it.

Regimes are `CALM`, `BULLISH`, `BEARISH`, `HIGH_VOLATILITY`, `SHOCK`, `TRANSITION`, `INSUFFICIENT_HISTORY`, or `STALE_DATA`. Precedence is deterministic: invalid/missing history, stale data, shock, aligned bull/bear, high volatility, calm, then transition. Bull/bear requires a 3h return of at least 5% with a same-direction 1h return and confirmation at the same state 30 minutes earlier; this aligned trend rule takes precedence over volatility. Volatility is high when at least four hourly returns average 2.5% absolute movement; calm requires a 3h move within 2% and average absolute hourly movement no more than 1.5%. All stated trigger boundaries are inclusive. Other supported but conflicting/unstable conditions are `TRANSITION`. Global regimes require both fresh PC and PS observations and their states to agree; missing/stale platforms remain explicit, evidence is kept separate, and values are never averaged. Regime confidence is a deterministic evidence-coverage band (75 high, 55 moderate, 30 low; unavailable if evidence is insufficient), not a probability. Event confidence follows available platform/history coverage or the source anomaly's confidence; event magnitude and severity describe observed movement and do not indicate cause or trading certainty.

Current limitations: this is a bounded deterministic screening layer, not a causal event detector. FUTBIN's market-momentum gauge is a 0–100 indicator with no validated direction/time semantics, so regimes rely on observed market-index changes instead. Player clustering reads at most 20,000 snapshots from the preceding 24 hours; market-index history is capped at 10,000 rows and price-range history at 1,000 rows. The event endpoints return `input_coverage=truncated`, name any reached limit in `truncated_sources`, and set `status=partial` whenever a cap is exceeded, so a bounded scan cannot silently appear complete. `/api/regimes/market` exposes the same coverage fields for market-index truncation. Within a complete query window, insufficient or stale history remains explicit rather than estimated. Derived events/regimes are not persisted, and no real-world cause is identified.
