"""
restore_cli.py — CLI entrypoint for restoring the PostGIS raster catalog from S3.

Scans the entire S3 bucket, parses each GeoTIFF key, and registers all found rasters
in PostGIS. Recent rasters (within INDB_RETENTION_MONTHS) are registered as in-DB;
older ones as out-DB references.

Must be run inside the API container where POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB,
MYS3_*, and INDB_RETENTION_MONTHS are already set.

Usage:
    python -m weather_api.restore_cli
    python -m weather_api.restore_cli --dry-run
    python -m weather_api.restore_cli --force --retention-months 1 --workers 8

Via pixi (local dev):
    pixi run restore
    pixi run restore --dry-run
"""

import os
import sys
import logging
import argparse

from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.restore import restore_from_s3
from weather_api.s3 import S3Interface


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


def print_report(statuses: dict[str, str]) -> None:
    """Print a summary table of restore results grouped by status."""
    counts: dict[str, int] = {}
    for status in statuses.values():
        counts[status] = counts.get(status, 0) + 1

    print("\n── Restore Report ────────────────────────────────────")
    print(f"{'Status':<20}  {'Count':>8}")
    print("─" * 32)
    for status in sorted(counts):
        print(f"{status:<20}  {counts[status]:>8}")
    print("─" * 32)
    print(f"{'TOTAL':<20}  {len(statuses):>8}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Restore the PostGIS raster catalog from GeoTIFFs stored in S3. "
            "Reads POSTGRES_USER/PASSWORD/DB and MYS3_* from environment variables."
        ),
    )
    parser.add_argument(
        "--retention-months",
        type=int,
        default=int(os.environ.get("INDB_RETENTION_MONTHS", "0")),
        metavar="N",
        help=(
            "Timepoints within N months of now are registered as in-DB tiles. "
            "Defaults to INDB_RETENTION_MONTHS env var (0 = all out-DB)"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        metavar="N",
        help="Number of concurrent registration threads (default: 4)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-register GeoTIFFs even if already present in PostGIS",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be registered without making any changes",
    )

    args = parser.parse_args()

    logger.info(
        f"Starting restore: retention_months={args.retention_months}, "
        f"workers={args.workers}, force={args.force}, dry_run={args.dry_run}"
    )

    postgis = PostGISRasterInterface()
    s3 = S3Interface()

    statuses = restore_from_s3(
        postgis=postgis,
        s3=s3,
        retention_months=args.retention_months,
        skip_existing=not args.force,
        dry_run=args.dry_run,
        max_workers=args.workers,
    )

    print_report(statuses)

    n_errors = sum(1 for s in statuses.values() if s == "error")
    sys.exit(1 if n_errors else 0)


if __name__ == "__main__":
    main()
