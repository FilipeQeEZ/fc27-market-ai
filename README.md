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

The M2.1–M2.3 market collector endpoints accept only their three listed FUTBIN URLs, HTML up to 15 million characters, and timezone-aware capture timestamps from the last 24 hours (with five minutes of future clock skew). Low-quality and parser-error captures are recorded for diagnostics, but their market rows are not persisted. Valid captures preserve accepted records and row rejection metrics. Each capture has a UUID; retrying the same capture ID is idempotent, while a new capture ID creates a new history point even when values match. The extension makes one bounded retry for network errors and HTTP 5xx responses using the same capture ID; it does not retry HTTP 429 or validation failures. A source failure is recorded before the queue moves on. Chrome alarms are browser-managed and may not fire at exact wall-clock intervals.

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

**Historical Backfill Foundation POC implemented after M4.2.** It adds an offline FUTBIN player-page graph parser and isolated persistence for aggregated historical points. M4.2 remains unchanged and does not consume this table. Signals are deterministic analytical outputs, not guarantees of profit. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for methodology, assumptions, known limitations, and verification.

## Backtesting and calibration (M4.2)

Read-only endpoints are `GET /api/backtest/signals`, `GET /api/backtest/signals/{signal_type}`, and `GET /api/backtest/summary`. Supply timezone-aware `start` and `end`; filters include signal type, player, platform, action, risk, minimum score/confidence, and outcome horizon. Replay spans are capped at 30 days, decision points and returned signal outcomes at 100 per request, and horizon choices are 5m, 15m, 30m, 1h, 3h, 6h, 12h, or 24h. Query cost is bounded; `truncated`/`partial` is explicit.

At each decision time, the M4.1 engine receives only persisted inputs observed at or before that time. Outcome simulation then uses later same-card quotes. The first quote at or after the configured execution delay (default 0) and no later than 30 minutes after the signal is treated as a hypothetical entry. A delay beyond that post-signal window produces `no_entry_data`. The result includes the configured rates and actual entry delay. Exit uses the latest quote at or before the horizon and is complete only within the 5-minute default exit tolerance. Default transfer tax is 5% of the slippage-adjusted exit value; default slippage is 0%. The 5% tax is a project assumption, not empirically verified by this backtest. Lowest listed quotes do not prove a human could obtain a fill. MFE/MAE are observed-path excursions from the simulated entry; missing outcomes remain explicitly incomplete.

Metrics include sample size, mean/median net return, win/loss rate, expectancy, worst/best outcome, MFE/MAE, population standard deviation, and market/excess/hold references where available. Only complete outcomes contribute to return metrics; `incomplete_sample_size` reports excluded outcomes. Sparse periods may therefore be underrepresented, and complete-only metrics can have selection bias. Excess return compares net card return after tax/slippage with the gross market-index return. The HOLD reference uses the same card, entry, exit, and fee path and is not independent. The market reference requires a fresh same-platform index and is contextual, not a matched control. Matched non-signal controls are omitted because the current selected capture history does not support reliable matching. Per-signal overlapping neighbor counts and summary overlapping-pair/affected-signal counts expose dependent samples; they are not statistically adjusted or deduplicated.

Threshold evaluation compares the fixed M4.1 cutoffs (score 75, confidence 60) with a caller-supplied candidate cutoff. It only filters replayed M4.1 outputs; it does not alter signal logic, choose a winner, or tune thresholds automatically. Signals are split chronologically by unique generated time (default 70% development / 30% out-of-sample); development observations whose maximum configured outcome plus execution-wait window reaches the split are purged and reported. No time-series shuffling is used. Summary statuses expose insufficient history/sample or bounded partial coverage; small samples are descriptive only. Backtest results are simulated historical outcomes and do not guarantee future profitability or execution.

Current local database has 240 player snapshots in two closely timed batches, no market-index snapshots, no price-range events, and two player capture runs. This is not enough history for meaningful calibration; expected summaries should remain `insufficient_sample` and market comparisons unavailable until collection accumulates broader time coverage. Backtesting is read-time only; it adds no signal/outcome persistence, migrations, trading, ML, or M4.3 strategy work.

## Historical player-page graph foundation

The historical POC parses structured chart arrays (`data-pc-data` / `data-ps-data`) from the saved FUTBIN FC27 Kika Nazareth player-page fixture. PC and PS are kept separate. It supports the page's `14 days` hourly-like view and daily view; these are persisted in the separate `historical_player_price_points` table with source point time (`observed_at`), collection time (`captured_at`), graph range, resolution, source, and source URL. The migration is `0005_historical_player_prices`.

The views overlap. A deterministic merge prefers the hourly-like point only when a daily point has the exact same player/platform/timestamp; distinct timestamps remain separate without interpolation. Repeated identical points within a series are reported and deduplicated. Zero, malformed, and invalid-timestamp points are rejected with row-level reasons, never persisted as ordinary prices. The page does not establish that the oldest point marks card creation or game launch, and the chart does not document its aggregation method or guarantee complete history.

**Historical graph observations are aggregated source data and should not automatically be treated as equivalent to executable live market observations.** Their observed cadence can support exploratory analysis at approximately 1h and longer only; this POC does not support reliable 5m/15m/30m execution outcomes. The existing M4.2 backtester remains unchanged and reads its current live collector snapshots only. There is no full-market backfill.

## Historical Backfill v1 (controlled 50–100 card run)

The explicit Chrome extension action **Start Historical Backfill** creates a durable run from the latest successful `/27/market-player-list` capture. It takes all PC cards when there are 50–100 candidates, including rows without a current price; for larger lists, it selects up to 60 deterministically across price deciles. If fewer than 50 are available, run creation fails clearly. The inspected local capture has 60 PC cards, 44 with a current price (350–15,000,000 coins), 46 with `ea_average`, and no persisted rating/version fields. Missing price and average fields do not drop a card or imply popularity. The run reports its exact selected IDs.

The extension visits only the backend-selected `https://www.futbin.com/27/player/{id}/...` pages sequentially in its existing tab, captures `document.documentElement.outerHTML`, and submits it to the existing historical parser. The per-card cadence is 60 seconds; navigation, parsing, persistence and failure isolation are visible in the run status. Existing M2.1–M2.3 source collection and manual capture remain separate. Stop is explicit. No server-side FUTBIN fetching, arbitrary navigation, CAPTCHA/Cloudflare bypass, proxy, or stealth behavior is used.

Before starting, apply migrations and run the local API as above, reload the unpacked extension in `chrome://extensions`, then from an open FUTBIN page choose **Start Historical Backfill**. Keep that Chrome tab open; 60 cards take about an hour at the configured one-minute cadence. The popup shows run/progress state. Poll `GET /api/historical-backfill/runs/{run_id}` for the full per-card and aggregate report, or use **Stop Historical Backfill** to close the run early.

Alembic revision `0006_historical_backfill_runs` stores the run and per-card outcome/quality telemetry in `historical_backfill_runs`; accepted graph points remain in `historical_player_price_points`. Reports include PC/PS and daily/14-day point counts, rejection/duplicate counts, earliest/latest timestamps, history span, median 14-day spacing, per-card duration/retries and failures grouped by reason. Re-ingesting the same historical graph remains idempotent under the existing point identity key.

The source exposes an approximately hourly-like 14-day series and an older daily series. This may provide descriptive data availability at 1h and longer, depending on actual per-card timestamps. **It does not give M4.2 execution support today:** M4.2 still reads `market_player_snapshots`, not `historical_player_price_points`. 5m/15m/30m are below the historical graph resolution. This run makes no strategy-performance or profitability claim and is not a full-market backfill.

## Deterministic signal outputs (M4.1)

Read-only endpoints are `GET /api/signals/players/{player_id}/{platform}`, `GET /api/signals/market`, and `GET /api/signals`. They accept timezone-aware `as_of`; market/list endpoints also support `minimum_score`, `signal_type`, `action`, `risk`, and `platform`. The list endpoint has deterministic score/type/identity ordering and `offset`/`limit` pagination. Per-player responses include per-type checks explaining absent signals. Results are generated on request and are not persisted.

Supported types are `UNDERVALUED_DIP`, `MOMENTUM_ENTRY`, `MARKET_PANIC`, `RANGE_CHANGE_OPPORTUNITY`, `MARKET_RECOVERY`, and `RELATIVE_STRENGTH`. Dip requires both a negative movement anomaly and a prior-only low-price anomaly plus fresh same-platform benchmark evidence; a broad bearish regime requires additional negative relative divergence. Momentum requires a qualifying positive move, six priced observations, supportive market context, independent confirmation from relative-market evidence or a separate positive move anomaly on another window, and two consecutive price increases across three distinct recent observations. A single M3.2 anomaly or one price spike cannot produce BUY. Panic requires bearish market-wide movement/shock and at least five distinct same-platform bearish card anomalies; it is WATCH-only and does not imply a rebound. Range opportunity requires a recent M3.2 threshold-crossing range event and supporting card movement; its platform remains unknown and the action is WATCH. Recovery requires prior bearish/shock conditions, current transition/bullish conditions and positive card movement; BUY additionally requires positive relative-market confirmation and the same two-step price persistence. Relative strength uses M3.2's aligned same-platform benchmark divergence and remains WATCH; it makes no forward-return claim.

Signal score is `clip(25 + max(movement, level) + context + independent confirmation − contradiction − quality penalty, 0, 100)`. Movement/level points use excess multiples of the relevant M3 trigger, with caps of 30/25; only the stronger correlated view of the same card-price series is counted. Context and independent confirmation cap at 25/20; contradiction and quality penalties cap at 30/25. No M3.2 `anomaly_score` is copied into the signal score. Confidence is `clip(20 + depth + freshness + independent evidence − quality penalty − conflict penalty, 0, 90)`: depth adds up to 20 after the six-observation minimum, freshness adds up to 20, independent evidence adds up to 16, and a known conflict subtracts 15. Confidence is not a probability of profit. Risk is HIGH for shallow, stale, poor-quality, conflicting, shock or high-volatility data; LOW is reserved for deep, fresh, clean, multi-source evidence under calm/bullish conditions; UNKNOWN is used when platform is not identified.

BUY is emitted only when type-specific entry evidence is present, score ≥75, confidence ≥60 and risk is LOW/MEDIUM. The confidence baseline is 20, so a just-minimum six-observation history does not meet the BUY confidence threshold by itself. WATCH represents supported but non-actionable conditions; AVOID marks contradictory evidence. SELL is not generated because the system does not know whether a user owns a card. Different signal types are evaluated independently and may coexist; they are not summed into one net action, so consumers should inspect each type and its evidence. Equivalent outputs of the same type and identity are deterministic and deduplicated. Horizons map source windows to VERY_SHORT (5m/15m), SHORT (1h), MEDIUM (3h/24h), or UNKNOWN; no long horizon or expected future return is invented. Every output contains explicit invalidation conditions, supporting timestamps/evidence and a reason. There are no leak/SBC signals, external intelligence, user coin allocation, backtesting, LLM analysis, or automatic trades in M4.1.

## Deterministic market events and regimes (M3.3)

Read-only endpoints derive market events, anomaly clusters, price-range events, and market regimes without persisting derived state: `GET /api/events/market`, `/api/events/anomalies`, `/api/events/price-ranges`, and `/api/regimes/market`. Endpoints accept an aware `as_of`; event endpoints support lookback, platform (where known), type/severity and minimum-confidence filters. All calculations use persisted `observed_at` values at or before the requested cutoff. No migration or raw-table changes are required.

Supported events are `MARKET_WIDE_MOVE`, `MARKET_REGIME_CHANGE`, `ANOMALY_CLUSTER`, `PRICE_RANGE_EVENT`, `MARKET_SHOCK`, and `POSSIBLE_EXTERNAL_EVENT`. A broad move requires PC and PS to each move at least 5% in the same direction over 3h; magnitude is the smaller platform move, never an average. Severity bands are low 5–<8%, moderate 8–<12%, and high 12%+. A shock requires a 3h move at least `max(12%, historical median absolute 3h return + 3 × 1.4826 × MAD)` with six prior non-overlapping 3h return windows. A market anomaly/cluster conjunction on the same platform may produce `POSSIBLE_EXTERNAL_EVENT`; every such result explicitly marks cause unknown and requires outside confirmation.

Anomaly clusters group at least five distinct cards with same-platform, same-direction M3.2 price anomalies whose source observation times fit within 15 minutes. Each card contributes at most once per direction; original anomaly IDs remain in evidence. Price-range events use M3.2's 25% OR 50,000 coin threshold and a three-hour age limit; three or more within 30 minutes form a range cluster. Individual range-event magnitude is the strongest bound change as a multiple of its trigger; severity is low below 2×, moderate at 2×, and high at 3×. Cluster severity is moderate for 3–4 changes and high at 5+. Their platform remains unknown because the stored source contract does not identify it.

Regimes are `CALM`, `BULLISH`, `BEARISH`, `HIGH_VOLATILITY`, `SHOCK`, `TRANSITION`, `INSUFFICIENT_HISTORY`, or `STALE_DATA`. Precedence is deterministic: invalid/missing history, stale data, shock, aligned bull/bear, high volatility, calm, then transition. Bull/bear requires a 3h return of at least 5% with a same-direction 1h return and confirmation at the same state 30 minutes earlier; this aligned trend rule takes precedence over volatility. Volatility is high when at least four hourly returns average 2.5% absolute movement; calm requires a 3h move within 2% and average absolute hourly movement no more than 1.5%. All stated trigger boundaries are inclusive. Other supported but conflicting/unstable conditions are `TRANSITION`. Global regimes require both fresh PC and PS observations and their states to agree; missing/stale platforms remain explicit, evidence is kept separate, and values are never averaged. Regime confidence is a deterministic evidence-coverage band (75 high, 55 moderate, 30 low; unavailable if evidence is insufficient), not a probability. Event confidence follows available platform/history coverage or the source anomaly's confidence; event magnitude and severity describe observed movement and do not indicate cause or trading certainty.

Current limitations: this is a bounded deterministic screening layer, not a causal event detector. FUTBIN's market-momentum gauge is a 0–100 indicator with no validated direction/time semantics, so regimes rely on observed market-index changes instead. Player clustering reads at most 20,000 snapshots from the preceding 24 hours; market-index history is capped at 10,000 rows and price-range history at 1,000 rows. The event endpoints return `input_coverage=truncated`, name any reached limit in `truncated_sources`, and set `status=partial` whenever a cap is exceeded, so a bounded scan cannot silently appear complete. `/api/regimes/market` exposes the same coverage fields for market-index truncation. Within a complete query window, insufficient or stale history remains explicit rather than estimated. Derived events/regimes are not persisted, and no real-world cause is identified.
