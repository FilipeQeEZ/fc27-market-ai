# FC27 Market AI

FC27 Market AI is a PC-focused Ultimate Team market intelligence project. It is being built as a data-first backend: normalized source data and price history will be the foundation for future analysis and investment signals.

## Current stack

- Python 3.11+
- FastAPI and Uvicorn
- Pydantic domain validation
- PostgreSQL is planned; the database connection setting is reserved, but persistence is not implemented yet
- Pytest for backend tests

## Run locally

Create and activate a virtual environment, then install dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

Copy `.env.example` to `.env` and set the variables in your shell or run configuration. The application reads process environment variables directly; `.env` files are examples and are not loaded automatically.

Start the API from the repository root:

```powershell
uvicorn app.main:app --reload
```

The root endpoint is at `http://127.0.0.1:8000/`, the health endpoint at `http://127.0.0.1:8000/health`, and the OpenAPI UI at `http://127.0.0.1:8000/docs`.

## Tests

```powershell
python -m pytest
```

## Project stage

The project is at **M1.1 — Backend Foundation**. It has a small FastAPI application, environment-backed settings, a normalized market observation model, and a provider contract. No external market data, database persistence, trading logic, AI analysis, or frontend has been implemented. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for the current milestone and next steps.
