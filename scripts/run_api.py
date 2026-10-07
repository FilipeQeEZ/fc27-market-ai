"""Run the local API with an event loop supported by async psycopg on Windows."""

import argparse
import asyncio
from pathlib import Path
import sys

import uvicorn

# Make direct `python scripts/run_api.py` invocation independent of PYTHONPATH.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the FC27 Market AI API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()

    config = uvicorn.Config(
        "app.main:app",
        host=args.host,
        port=args.port,
        loop="none",
    )
    server = uvicorn.Server(config)
    # psycopg's async driver requires a selector loop on Windows. Supplying
    # the loop factory avoids ProactorEventLoop and deprecated global policies.
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(server.serve())


if __name__ == "__main__":
    main()
