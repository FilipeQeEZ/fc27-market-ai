from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.routes.health import router as health_router
from app.api.routes.database_health import router as database_health_router
from app.api.routes.collector import router as collector_router
from app.api.routes.features import router as features_router
from app.api.routes.anomalies import router as anomalies_router
from app.api.routes.events import router as events_router
from app.api.routes.signals import router as signals_router
from app.api.routes.backtesting import router as backtesting_router
from app.api.routes.historical_backfill import router as historical_backfill_router
from app.core.config import settings

app = FastAPI(
    title="FC27 Market AI",
    version="0.1.0",
    debug=settings.debug,
)
app.include_router(health_router)
app.include_router(database_health_router)
app.include_router(collector_router)
app.include_router(features_router)
app.include_router(anomalies_router)
app.include_router(events_router)
app.include_router(signals_router)
app.include_router(backtesting_router)
app.include_router(historical_backfill_router)


app.mount("/dashboard", StaticFiles(directory=Path(__file__).resolve().parent / "dashboard", html=True), name="dashboard")
