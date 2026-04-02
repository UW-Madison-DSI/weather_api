"""
restore.py — Rebuild the PostGIS raster catalog from the contents of the private S3 bucket.

Scans all .tif objects in S3, parses each key to extract HRRRVar and timepoint, then
registers each GeoTIFF in PostGIS. Respects INDB_RETENTION_MONTHS: GeoTIFFs within the
retention window are registered as in-DB (pixel data copied); older ones are registered
as out-DB references (S3 path only). Uses a ThreadPoolExecutor to process registrations
concurrently.
"""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from weather_api.hrrr.data import _should_store_indb
from weather_api.hrrr.schema import HRRRVar
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface, full_s3_url


logger = logging.getLogger(__name__)


def parse_s3_key(key: str) -> tuple[HRRRVar, datetime] | None:
    """
    Parse an S3 object key into (HRRRVar, datetime).

    Expected format: {year}/{month}/{day}/{hour}/{VAR}_{YYYYMMDDHH}.tif
    Returns None for any key that doesn't match (wrong extension, unknown var, bad date).
    """
    path = Path(key)
    if path.suffix != ".tif":
        return None
    try:
        stem = path.stem  # e.g. "TMP_2025031510"
        var_str, datestr = stem.split("_", 1)
        var = HRRRVar(var_str)
        year = int(datestr[:4])
        month = int(datestr[4:6])
        day = int(datestr[6:8])
        hour = int(datestr[8:10])
        return var, datetime(year, month, day, hour, tzinfo=timezone.utc)
    except (ValueError, IndexError):
        return None


def restore_from_s3(
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    retention_months: int,
    skip_existing: bool = True,
    dry_run: bool = False,
    max_workers: int = 4,
) -> dict[str, str]:
    """
    Register all GeoTIFFs found in the S3 bucket into PostGIS.

    Returns a dict mapping each S3 key to one of:
      "registered_indb"  — registered with pixel data copied into PostGIS
      "registered_outdb" — registered as out-DB reference (S3 path only)
      "skipped"          — already registered and skip_existing=True
      "error"            — register_raster() raised an exception
      "parse_error"      — key could not be parsed as a valid (var, timepoint)
    """
    logger.info("Listing objects in S3 bucket...")
    keys = s3.list_objects()
    logger.info(f"Found {len(keys)} objects in S3")

    existing: set[tuple[str, datetime]] = set()
    if skip_existing:
        logger.info("Fetching registered (var, timepoint) pairs from PostGIS...")
        existing = postgis.get_registered_pairs()
        logger.info(f"PostGIS has {len(existing)} registered pairs")

    # Partition into skip set and work items
    statuses: dict[str, str] = {}
    work_items: list[tuple[str, HRRRVar, datetime, bool]] = []

    for key in keys:
        parsed = parse_s3_key(key)
        if parsed is None:
            statuses[key] = "parse_error"
            logger.debug(f"parse_error: {key}")
            continue

        var, timepoint = parsed
        if skip_existing and (var.value, timepoint) in existing:
            statuses[key] = "skipped"
            continue

        in_db = _should_store_indb(timepoint, retention_months)
        work_items.append((key, var, timepoint, in_db))

    n_indb = sum(1 for _, _, _, in_db in work_items if in_db)
    n_outdb = len(work_items) - n_indb
    logger.info(
        f"Work items: {len(work_items)} to register "
        f"({n_indb} in-DB, {n_outdb} out-DB), "
        f"{sum(1 for s in statuses.values() if s == 'skipped')} skipped, "
        f"{sum(1 for s in statuses.values() if s == 'parse_error')} parse errors"
    )

    if dry_run:
        for key, var, timepoint, in_db in work_items:
            status = "registered_indb" if in_db else "registered_outdb"
            statuses[key] = status
            logger.info(f"[dry-run] would register {key} as {status}")
        return statuses

    def _register_one(key: str, var: HRRRVar, timepoint: datetime, in_db: bool) -> tuple[str, str]:
        s3_path = full_s3_url(key, for_postgis=True)
        try:
            postgis.register_raster(s3_path, var, timepoint, in_db=in_db)
            status = "registered_indb" if in_db else "registered_outdb"
            logger.info(f"{status}: {key}")
            return key, status
        except Exception as e:
            logger.error(f"error registering {key}: {e}")
            return key, "error"

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_register_one, key, var, timepoint, in_db): key
            for key, var, timepoint, in_db in work_items
        }
        for future in as_completed(futures):
            key, status = future.result()
            statuses[key] = status

    return statuses
