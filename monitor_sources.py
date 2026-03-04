"""Data-source availability monitor for the CLIMERS course.

Periodically checks whether remote climate-data endpoints are reachable
and logs results to a local DuckDB database.  Run with ``--once`` for a
single check or leave running for continuous hourly monitoring.

Usage
-----
    uv run python monitor_sources.py --once
    uv run python monitor_sources.py --interval 1800 --db data/source_availability.duckdb
"""

from __future__ import annotations

import argparse
import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

import duckdb
import httpx

# ---------------------------------------------------------------------------
# Global paths — everything derives from DATA_DIR
# ---------------------------------------------------------------------------

DATA_DIR = Path("data")
DB_PATH = DATA_DIR / "source_availability.duckdb"

# ---------------------------------------------------------------------------
# Source definitions
# ---------------------------------------------------------------------------

SOURCES: list[dict[str, str]] = [
    {
        "name": "GISTEMP CSV",
        "url": "https://data.giss.nasa.gov/gistemp/tabledata_v4/ZonAnn.Ts+dSST.csv",
        "method": "HEAD",
    },
    {
        "name": "SOI text",
        "url": "https://www.bom.gov.au/clim_data/IDCKGSH000/soi_monthly.txt",
        "method": "GET",  # BOM blocks HEAD without a browser-like User-Agent
    },
    {
        "name": "OPeNDAP SST",
        "url": "https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.ersst.v5/sst.mnmean.nc.das",
        "method": "HEAD",
    },
]

TIMEOUT_SECONDS = 10
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

CREATE_TABLE_SQL = """\
CREATE TABLE IF NOT EXISTS checks (
    timestamp  TIMESTAMPTZ,
    source     TEXT,
    url        TEXT,
    reachable  BOOLEAN,
    status_code INTEGER,
    response_time_ms DOUBLE,
    error      TEXT
);
"""


def _ensure_db(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Open (or create) the DuckDB database and ensure the table exists."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(CREATE_TABLE_SQL)
    return con


# ---------------------------------------------------------------------------
# Check result
# ---------------------------------------------------------------------------


class CheckResult(NamedTuple):
    """Outcome of a single availability check."""

    source: str
    url: str
    reachable: bool
    status_code: int | None
    response_time_ms: float | None
    error: str | None


# ---------------------------------------------------------------------------
# Async checking logic
# ---------------------------------------------------------------------------


async def _check_source(
    client: httpx.AsyncClient,
    source: dict[str, str],
) -> CheckResult:
    """Check a single remote source and return a ``CheckResult``."""
    name = source["name"]
    url = source["url"]
    method = source["method"]

    start = time.monotonic()
    try:
        response = await client.request(method, url, follow_redirects=True)
        elapsed_ms = (time.monotonic() - start) * 1000
        reachable = response.status_code < 400
        return CheckResult(
            source=name,
            url=url,
            reachable=reachable,
            status_code=response.status_code,
            response_time_ms=round(elapsed_ms, 1),
            error=None if reachable else f"HTTP {response.status_code}",
        )
    except httpx.TimeoutException:
        elapsed_ms = (time.monotonic() - start) * 1000
        return CheckResult(
            source=name,
            url=url,
            reachable=False,
            status_code=None,
            response_time_ms=round(elapsed_ms, 1),
            error="timeout",
        )
    except httpx.HTTPError as exc:
        elapsed_ms = (time.monotonic() - start) * 1000
        return CheckResult(
            source=name,
            url=url,
            reachable=False,
            status_code=None,
            response_time_ms=round(elapsed_ms, 1),
            error=str(exc),
        )


async def check_all_sources() -> list[CheckResult]:
    """Check every source concurrently and return the results."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(TIMEOUT_SECONDS),
        headers={"User-Agent": USER_AGENT},
    ) as client:
        tasks = [_check_source(client, src) for src in SOURCES]
        return list(await asyncio.gather(*tasks))


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def store_results(
    con: duckdb.DuckDBPyConnection,
    results: list[CheckResult],
    ts: datetime,
) -> None:
    """Insert check results into the database."""
    for r in results:
        con.execute(
            "INSERT INTO checks VALUES (?, ?, ?, ?, ?, ?, ?)",
            [ts, r.source, r.url, r.reachable, r.status_code, r.response_time_ms, r.error],
        )


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def print_summary(results: list[CheckResult], ts: datetime) -> None:
    """Print a one-line-per-source summary to stdout."""
    print(f"\n[{ts:%Y-%m-%d %H:%M:%S %Z}]  Availability check")
    for r in results:
        status = "OK" if r.reachable else "DOWN"
        code = r.status_code if r.status_code is not None else "---"
        latency = f"{r.response_time_ms:.0f}ms" if r.response_time_ms is not None else "---"
        err = f"  ({r.error})" if r.error else ""
        print(f"  {status:4s}  {code:>3}  {latency:>7s}  {r.source}{err}")


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


async def run_once(db_path: Path) -> None:
    """Execute a single round of checks."""
    con = _ensure_db(db_path)
    try:
        results = await check_all_sources()
        ts = datetime.now(tz=timezone.utc)
        store_results(con, results, ts)
        print_summary(results, ts)
    finally:
        con.close()


async def run_loop(db_path: Path, interval: int) -> None:
    """Run checks in a loop with *interval* seconds between rounds."""
    con = _ensure_db(db_path)
    try:
        while True:
            results = await check_all_sources()
            ts = datetime.now(tz=timezone.utc)
            store_results(con, results, ts)
            print_summary(results, ts)
            await asyncio.sleep(interval)
    except KeyboardInterrupt:
        print("\nMonitor stopped.")
    finally:
        con.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Monitor availability of remote climate-data sources.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=3600,
        help="Seconds between checks (default: 3600).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DB_PATH,
        help="Path to the DuckDB database file.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single check and exit.",
    )
    return parser.parse_args()


def main() -> None:
    """Entry point."""
    args = parse_args()
    if args.once:
        asyncio.run(run_once(args.db))
    else:
        asyncio.run(run_loop(args.db, args.interval))


if __name__ == "__main__":
    main()
