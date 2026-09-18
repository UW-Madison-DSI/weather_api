"""Pre-population engine: fetch a date range into S3 + PostGIS with retries and an
S3-present/PostGIS-absent repair pass. Used by ``cache_cli`` and the hourly refresh.
"""

import asyncio
import logging
import os
import time
from datetime import datetime, timedelta

from dask.distributed import Client

from weather_api.hrrr.data import _should_store_indb, upload_missing_data_to_s3_and_db
from weather_api.hrrr.schema import HRRRVar
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface, full_s3_url, s3_object_name

logger = logging.getLogger(__name__)


def _s3_file_exists(s3: S3Interface, object_key: str) -> bool:
    """Return True if object_key exists in the configured S3 bucket."""
    try:
        s3.s3_client.head_object(Bucket=s3.bucket, Key=object_key)
        return True
    except Exception:
        return False


def _cache_single_var(
    var: HRRRVar,
    timestamps: list[datetime],
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    dask_client: Client,
    retention_months: int,
    max_retries: int,
) -> dict[datetime, str]:
    """
    Ensure all timestamps for one var are downloaded, stored in S3, and registered
    in PostGIS.

    Failure handling per attempt:
      1. Run the download → S3 → PostGIS pipeline for any timestamps still missing.
      2. Repair pass: for timestamps still absent from PostGIS after the pipeline,
         check whether the GeoTIFF is already in S3.  If so, re-register directly
         (handles the case where S3 upload succeeded but PostGIS registration failed).
      3. Repeat up to max_retries times with exponential backoff.

    Returns {timestamp: 'ok' | 'not_in_archive'}.
    'not_in_archive' means the timestamp was unreachable after all retries — either the
    hour does not exist in HRRRZarr or all download/upload attempts failed.
    """

    for attempt in range(1, max_retries + 1):
        still_missing = postgis.get_missing_timestamps(var=var, timestamps=timestamps)
        if not still_missing:
            break

        logger.info(
            f"[{var.value}] attempt {attempt}/{max_retries}: "
            f"{len(still_missing)}/{len(timestamps)} timestamps missing"
        )

        # --- Download → S3 → PostGIS pipeline ---
        try:
            asyncio.run(
                upload_missing_data_to_s3_and_db(
                    var=var,
                    timestamps=still_missing,
                    postgis=postgis,
                    s3=s3,
                    dask_client=dask_client,
                    retention_months=retention_months,
                )
            )
        except Exception as e:
            logger.error(f"[{var.value}] pipeline error on attempt {attempt}: {e}")

        # --- Repair pass: S3-present but PostGIS-absent ---
        still_missing = postgis.get_missing_timestamps(var=var, timestamps=timestamps)
        for ts in list(still_missing):
            key = s3_object_name(var=var, timestamp=ts)
            if not _s3_file_exists(s3, key):
                continue
            s3_path = full_s3_url(
                key,
                for_postgis=True,
                s3_bucket_name=os.environ.get("MYS3_BUCKET_NAME"),
            )
            try:
                postgis.register_raster(
                    geotiff_path=s3_path,
                    data_var=var,
                    timepoint=ts,
                    in_db=_should_store_indb(ts, retention_months),
                )
                still_missing.remove(ts)
                logger.info(f"[{var.value}] {ts}: repaired from S3")
            except Exception as e:
                logger.warning(f"[{var.value}] {ts}: S3 repair failed: {e}")

        if not still_missing:
            break

        if attempt < max_retries:
            backoff = 2 ** (attempt - 1)
            logger.info(
                f"[{var.value}] {len(still_missing)} timestamps still missing — "
                f"retrying in {backoff}s"
            )
            time.sleep(backoff)

    final_missing = set(postgis.get_missing_timestamps(var=var, timestamps=timestamps))
    n_ok = len(timestamps) - len(final_missing)
    logger.info(
        f"[{var.value}] complete: {n_ok}/{len(timestamps)} registered, "
        f"{len(final_missing)} not in archive"
    )
    return {ts: "not_in_archive" if ts in final_missing else "ok" for ts in timestamps}


def cache_range(
    start: datetime,
    end: datetime,
    postgis: PostGISRasterInterface,
    dask_client: Client,
    retention_months: int = 0,
    max_retries: int = 3,
) -> dict[HRRRVar, dict[datetime, str]]:
    """
    Pre-populate all HRRR vars for the hourly timestamps in [start, end] from
    HRRRZarr into S3 and PostGIS.

    Vars are processed sequentially. Within each var, up to 10 timestamps are
    downloaded concurrently via the existing async pipeline. Processing vars one
    at a time keeps concurrent HRRRZarr connections bounded at ~10, avoiding
    connection pool exhaustion that causes silent download failures.

    For each (var, timestamp):
      1. Skips if already registered in PostGIS.
      2. Downloads from the public HRRRZarr S3 archive.
      3. Uploads the GeoTIFF to the configured private S3 bucket.
      4. Registers the GeoTIFF in PostGIS.
      5. On failure: retries up to max_retries times with exponential backoff.
      6. If S3 upload succeeded but PostGIS registration failed: re-registers from
         S3 without re-downloading.

    Args:
        start: inclusive start datetime (UTC)
        end: inclusive end datetime (UTC)
        postgis: PostGISRasterInterface instance
        dask_client: Dask client for parallel zarr downloads within each var
        retention_months: timepoints within this many months of now are registered as in-DB tiles; 0 = all out-DB
        max_retries: download+register attempts per var before marking as not_in_archive

    Returns:
        {HRRRVar: {datetime: 'ok' | 'not_in_archive'}}
        'not_in_archive' means the timestamp was not retrievable after all retries.
    """
    total_hours = int((end - start).total_seconds() / 3600)
    timestamps = [start + timedelta(hours=h) for h in range(total_hours + 1)]
    all_vars = [v for v in HRRRVar if v != "ALL"]

    logger.info(
        f"cache_range: {len(all_vars)} vars × {len(timestamps)} timestamps "
        f"({start.isoformat()} → {end.isoformat()})"
    )

    s3 = S3Interface()
    report: dict[HRRRVar, dict[datetime, str]] = {}

    for i, var in enumerate(all_vars, 1):
        logger.info(f"[{i}/{len(all_vars)}] starting {var.value}")
        try:
            report[var] = _cache_single_var(
                var=var,
                timestamps=timestamps,
                postgis=postgis,
                s3=s3,
                dask_client=dask_client,
                retention_months=retention_months,
                max_retries=max_retries,
            )
        except Exception as e:
            logger.error(f"cache_range: {var.value} failed entirely: {e}")
            report[var] = {ts: "not_in_archive" for ts in timestamps}

    counts: dict[str, int] = {}
    for var_results in report.values():
        for status in var_results.values():
            counts[status] = counts.get(status, 0) + 1

    total = len(all_vars) * len(timestamps)
    logger.info(
        f"cache_range complete — "
        f"{counts.get('ok', 0)}/{total} ok, "
        f"{counts.get('not_in_archive', 0)} not in archive"
    )
    return report
