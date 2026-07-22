"""
cache_cli.py — CLI entrypoint for pre-populating HRRRZarr data into S3 and PostGIS.

Usage (inside the API container):
    python -m weather_api.cache_cli --start 2025-07-01T00 --end 2025-07-31T23

Via docker exec (fire and forget):
    docker exec -d <container> python -m weather_api.cache_cli --start ... --end ...

Via pixi (local dev):
    pixi run cache --start 2025-07-01T00 --end 2025-07-31T23
"""

import argparse
import logging
import os
import sys
from datetime import UTC, datetime, timedelta

from weather_api.cache import cache_range
from weather_api.dask import get_new_or_existing_dask_client, shutdown_dask_client
from weather_api.hrrr.schema import HRRRVar
from weather_api.postgis.interface import PostGISRasterInterface

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


def parse_timestamp(value: str) -> datetime:
    """
    Accept ISO-8601 datetime strings with or without minutes/seconds.
    Examples: 2025-07-01T00, 2025-07-01T00:00, 2025-07-01T00:00:00
    Always returns a timezone-aware UTC datetime.
    """
    for fmt in ("%Y-%m-%dT%H", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(
        f"Cannot parse timestamp '{value}'. Expected format: YYYY-MM-DDTHH, e.g. 2025-07-01T00"
    )


def print_report(
    report: dict[HRRRVar, dict[datetime, str]],
    timestamps: list[datetime],
) -> None:
    """Print a per-var summary table to stdout."""
    print("\n── Cache Report ──────────────────────────────────────")
    print(f"{'Var':<8}  {'ok':>6}  {'not_in_archive':>16}  {'total':>7}")
    print("─" * 46)
    grand_ok = grand_missing = 0
    for var, results in sorted(report.items(), key=lambda x: x[0].value):
        n_ok = sum(1 for s in results.values() if s == "ok")
        n_missing = sum(1 for s in results.values() if s == "not_in_archive")
        grand_ok += n_ok
        grand_missing += n_missing
        print(f"{var.value:<8}  {n_ok:>6}  {n_missing:>16}  {len(timestamps):>7}")
    print("─" * 46)
    total = len(report) * len(timestamps)
    print(f"{'TOTAL':<8}  {grand_ok:>6}  {grand_missing:>16}  {total:>7}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pre-populate HRRRZarr data into S3 and PostGIS for a date range.",
    )
    parser.add_argument(
        "--start",
        required=True,
        type=parse_timestamp,
        metavar="YYYY-MM-DDTHH",
        help="Inclusive start datetime in UTC, e.g. 2025-07-01T00",
    )
    parser.add_argument(
        "--end",
        required=True,
        type=parse_timestamp,
        metavar="YYYY-MM-DDTHH",
        help="Inclusive end datetime in UTC, e.g. 2025-07-31T23",
    )
    parser.add_argument(
        "--retention-months",
        type=int,
        default=int(os.environ.get("INDB_RETENTION_MONTHS", "0")),
        metavar="N",
        help="Timepoints within N months of now are registered as in-DB tiles. "
        "Defaults to INDB_RETENTION_MONTHS env var (0 = all out-DB)",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        metavar="N",
        help="Download+register attempts per var before marking a timestamp as "
        "not_in_archive (default: 3)",
    )
    parser.add_argument(
        "--postgres-host",
        default="postgis",
        choices=["postgis", "localhost"],
        help="PostGIS hostname (default: postgis)",
    )

    args = parser.parse_args()

    if args.end <= args.start:
        parser.error("--end must be after --start")

    total_hours = int((args.end - args.start).total_seconds() / 3600) + 1
    all_vars = [v for v in HRRRVar if v != "ALL"]
    logger.info(
        f"Starting cache: {args.start.isoformat()} → {args.end.isoformat()} "
        f"({total_hours} timestamps × {len(all_vars)} vars = "
        f"{total_hours * len(all_vars)} total)"
    )

    postgis = PostGISRasterInterface(postgres_host=args.postgres_host)
    dask_client = get_new_or_existing_dask_client(threads_per_worker=1, memory_limit="2GB")

    try:
        timestamps = [args.start + timedelta(hours=h) for h in range(total_hours)]

        report = cache_range(
            start=args.start,
            end=args.end,
            postgis=postgis,
            dask_client=dask_client,
            retention_months=args.retention_months,
            max_retries=args.max_retries,
        )

        print_report(report, timestamps)

        n_failed = sum(
            1
            for var_results in report.values()
            for s in var_results.values()
            if s == "not_in_archive"
        )
        sys.exit(1 if n_failed else 0)

    finally:
        shutdown_dask_client(dask_client)


if __name__ == "__main__":
    main()
