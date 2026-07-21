"""Async fetch of HRRR variables from the public HRRRZarr archive, and the
download → S3 → PostGIS caching pipeline. ``fetch_data`` is the sync entry point.
"""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

import numpy as np
import s3fs
import xarray as xr
from dask.distributed import Client
from tqdm.asyncio import tqdm_asyncio

from weather_api.api.schema import CONUSBoundingBox, CONUSPoint
from weather_api.hrrr.calculated import calculate
from weather_api.hrrr.schema import CONUSState, HRRRVar
from weather_api.perf.monitor import RequestPerfCollector, async_timed_step, timed_step
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface

logger = logging.getLogger(__name__)


async def get_anon_async_fs():
    """
    Returns an anonymous, asynchronous s3fs instance.
    """
    fs = s3fs.S3FileSystem(anon=True)
    fs.asynchronous = True
    return fs


async def async_calculate_from_cached_deps(
    var: HRRRVar,
    timestamp: datetime,
    s3: S3Interface,
    postgis: PostGISRasterInterface,
) -> xr.Dataset | None:
    """
    If all dependencies of a calculated var are cached in PostGIS, download
    them from private S3 and compute the derived variable. Returns None if
    any dependency is missing (caller falls back to HRRRZarr).
    """
    try:
        dep_exists = await asyncio.gather(
            *[
                asyncio.to_thread(postgis.single_raster_data_exists, dep, timestamp)
                for dep in var.dependent_vars
            ]
        )
        if not all(dep_exists):
            return None

        dep_das = await asyncio.gather(
            *[asyncio.to_thread(s3.download, dep, timestamp) for dep in var.dependent_vars]
        )
        if any(d is None for d in dep_das):
            logger.warning(
                f"dep found in PostGIS but S3 download failed for {var.value} at {timestamp}; falling back to HRRRZarr"
            )
            return None

        dep_dses = []
        for dep, da in zip(var.dependent_vars, dep_das, strict=False):
            ds = da.sel(band=1).rename(dep.value).to_dataset()
            dep_dses.append(ds)

        return calculate(var=var, dependent_var_dses=dep_dses, timestamp=timestamp)

    except Exception as e:
        logger.warning(
            f"cached_dep_calculate failed for {var.value} at {timestamp}: {e}; falling back to HRRRZarr"
        )
        return None


async def async_conus_var(
    var: HRRRVar,
    timestamp: datetime,
    fs: s3fs.S3FileSystem,
) -> xr.Dataset | None:
    """
    Handles calculated vs direct variables asynchronously.
    """
    if not var.calculated:
        return await async_conus_hrrr_zarr_var(var, timestamp, fs)

    # Fetch dependencies in parallel
    tasks = [async_conus_hrrr_zarr_var(dv, timestamp, fs) for dv in var.dependent_vars]
    dep_dses = await tqdm_asyncio.gather(*tasks)

    if any(d is None for d in dep_dses):
        logging.error("failed to fetch dependent var for calculated HRRRVar")
        return None

    return calculate(var=var, dependent_var_dses=dep_dses, timestamp=timestamp)


async def async_conus_hrrr_zarr_var(
    var: HRRRVar,
    timestamp: datetime,
    fs: s3fs.S3FileSystem,
) -> xr.Dataset | None:
    """
    Fetch HRRR variable data using async s3fs maps.
    """
    date = timestamp.strftime("%Y%m%d")
    hour = timestamp.strftime("%H")

    # Construct URLs
    base_path = f"{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}"
    url_data = f"{base_path}/{var.level}"
    url_coords = base_path

    logger.debug(f"{url_data=}")
    logger.debug(f"{url_coords=}")

    try:
        # S3Map in s3fs supports async filesystems
        file1 = s3fs.S3Map(url_data, s3=fs)
        file2 = s3fs.S3Map(url_coords, s3=fs)

        # xr.open_mfdataset is still blocking (I/O happens in threads),
        # so we wrap the Zarr opening logic.
        def _open():
            return xr.open_mfdataset(
                [file1, file2],
                engine="zarr",
                chunks={},
                consolidated=False,  # HRRR Zarrs often aren't consolidated at this sub-level
            )

        loop = asyncio.get_running_loop()
        ds = await loop.run_in_executor(None, _open)
        hrrr_attrs = {
            "hrrr_var": var.name,
            "hrrr_var_level": var.level,
            "hrrr_year": timestamp.strftime("%Y"),
            "hrrr_month": timestamp.strftime("%m"),
            "hrrr_day": timestamp.strftime("%d"),
            "hrrr_hour": hour,
        }
        ds = ds.assign_coords(time=[np.datetime64(timestamp, "ns")])
        ds[var.name] = ds[var.name].astype("float32").assign_attrs(hrrr_attrs)
        return ds.assign_attrs(hrrr_attrs)

    except Exception as e:
        logger.error(f"Error fetching {var.name} at {timestamp}: {e}")
        return None


async def run_async_conus_var(
    var: HRRRVar, missing_timestamps: list[datetime], concurrency_limit: int = 10
) -> dict[datetime, xr.Dataset]:
    """
    Executes multiple downloads with a semaphore to prevent crashing.
    returns dictionary of timestamps and retrieved datasets - if a fetch fails, that timestamp and dataset are not included.
    that might happen if the dataset is not present in the hrrrzarr s3 archive for example.
    """
    fs = await get_anon_async_fs()
    semaphore = asyncio.Semaphore(concurrency_limit)

    async def sem_task(timestamp: datetime) -> xr.Dataset | None:
        async with semaphore:
            return await async_conus_var(var=var, timestamp=timestamp, fs=fs)

    tasks = [sem_task(timestamp) for timestamp in missing_timestamps]
    results = await asyncio.gather(*tasks)
    return {ts: ds for ts, ds in zip(missing_timestamps, results, strict=False) if ds is not None}


def _should_store_indb(timestamp: datetime, retention_months: int) -> bool:
    """Return True if timestamp is recent enough to warrant in-DB storage."""
    if retention_months <= 0:
        return False
    cutoff = datetime.now(UTC) - timedelta(days=retention_months * 30)
    return timestamp >= cutoff


async def store_and_register_single_file(
    timestamp: datetime,
    ds: xr.Dataset,
    var: HRRRVar,
    s3: S3Interface,
    postgis: PostGISRasterInterface,
    in_db: bool = False,
    perf_collector: RequestPerfCollector | None = None,
) -> datetime:
    """
    Pipeline for a single HRRRVar ds: Upload to S3 then register in postGIS.
    """
    try:
        async with async_timed_step(
            perf_collector, "s3_upload", var=var.value, timestamp=str(timestamp)
        ):
            s3_url = await s3.async_upload(ds=ds, var=var, timestamp=timestamp)
        if not s3_url:
            logger.error(f"Failed S3 upload for {timestamp}")
            return None

        # to_thread because subprocess run raster2pgsql is a blocking OS call
        async with async_timed_step(
            perf_collector, "register_raster", var=var.value, timestamp=str(timestamp)
        ):
            await asyncio.to_thread(
                postgis.register_raster,
                geotiff_path=s3_url,
                data_var=var,
                timepoint=timestamp,
                in_db=in_db,
            )
        return timestamp

    except Exception as e:
        logger.error(f"Error processing {timestamp}: {e}")
        return None


async def pipeline_single_timestamp(
    ts: datetime,
    var: HRRRVar,
    fs: s3fs.S3FileSystem,
    s3: S3Interface,
    postgis: PostGISRasterInterface,
    semaphore: asyncio.Semaphore,
    retention_months: int = 0,
    perf_collector: RequestPerfCollector | None = None,
) -> datetime:
    async with semaphore:
        ds = None
        if var.calculated:
            async with async_timed_step(
                perf_collector, "cached_dep_calculate", var=var.value, timestamp=str(ts)
            ):
                ds = await async_calculate_from_cached_deps(
                    var=var, timestamp=ts, s3=s3, postgis=postgis
                )

        if ds is None:
            async with async_timed_step(
                perf_collector, "hrrrzarr_download", var=var.value, timestamp=str(ts)
            ):
                ds = await async_conus_var(var=var, timestamp=ts, fs=fs)
        if not ds:
            return None

        in_db = _should_store_indb(ts, retention_months)
        # store data in local s3, register in postgis
        result = await store_and_register_single_file(
            timestamp=ts,
            ds=ds,
            var=var,
            s3=s3,
            postgis=postgis,
            in_db=in_db,
            perf_collector=perf_collector,
        )
        return result


async def upload_missing_data_to_s3_and_db(
    var: HRRRVar,
    timestamps: list[datetime],
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    dask_client: Client | None = None,
    max_workers: int | None = None,
    retention_months: int = 0,
    perf_collector: "RequestPerfCollector | None" = None,
) -> list[datetime]:
    """
    Asynchronously download data from HRRR Zarr archive
    For var and list timestamps check if var is present in postGIS, if not:
        1. download var
        2. store in S3
        3. register in postGIS

    :param var: HRRR var to download
    :param timestamps: list of time stamps
    :param postgis: PostGISRasterInterface
    :param s3: S3Interface
    :param client: dask.distributed.Client, default None - sets up dask for parallel execution
    :return: list of timestamps of files for var available in DB either pre-existing or successfully (downloaded from HRRR, uploaded to S3, and) registered in the raster DB
    """
    # config dask
    if not dask_client:
        dask_client = Client(threads_per_worker=1, memory_limit="2GB")

    if not max_workers:
        max_workers = max(1, os.cpu_count())

    with timed_step(
        perf_collector, "get_missing_timestamps", var=var.value, n_requested=len(timestamps)
    ):
        missing_timestamps = postgis.get_missing_timestamps(var=var, timestamps=timestamps)
    if not missing_timestamps:
        logger.info(f"all {len(timestamps)} request {var.value} time stamps in postGIS!")
        return timestamps

    existing_timestamps = [ts for ts in timestamps if ts not in missing_timestamps]
    logger.info(f"{len(timestamps)} {var.value} time stamps requested")
    logger.info(f"{len(missing_timestamps)} missing {var.value} time stamps: {missing_timestamps}")
    logger.info(
        f"{len(existing_timestamps)} existing {var.value} time stamps: {existing_timestamps}"
    )

    logger.info("Beginning HRRRzarr S3 download...")
    fs = await get_anon_async_fs()
    semaphore = asyncio.Semaphore(
        10
    )  # number of concurrent download, upload, and registration, tasks
    tasks = [
        pipeline_single_timestamp(
            ts=ts,
            var=var,
            fs=fs,
            s3=s3,
            postgis=postgis,
            semaphore=semaphore,
            retention_months=retention_months,
            perf_collector=perf_collector,
        )
        for ts in missing_timestamps
    ]
    successful_timestamps = []
    for coro in asyncio.as_completed(tasks):
        ts = await coro
        if ts:
            successful_timestamps.append(ts)

    return sorted(existing_timestamps + successful_timestamps)


def fetch_data(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSState | CONUSBoundingBox | CONUSPoint,
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    dask_client: Client,
    export_epsg: int = 4236,
    perf_collector: "RequestPerfCollector | None" = None,
) -> xr.DataArray | None:
    """
    fetch specific data from the database
    params:
        var: HRRR variable to fetch
        timestamp: year, month, day and hour of data to fetch
        shape: state, boundingbox or point to fetch
        epsg: projection to return the data in

    """
    retention_months = int(os.environ.get("INDB_RETENTION_MONTHS", "0"))
    total_hours = int((end_timestamp - start_timestamp).total_seconds() / 3600)
    timestamps = [
        start_timestamp + timedelta(hours=h) for h in range(total_hours + 1)
    ]  # add one here to match sql query BETWEEN logic

    with timed_step(
        perf_collector, "upload_pipeline_total", var=var.value, n_timestamps=len(timestamps)
    ):
        available_timestamps = asyncio.run(
            upload_missing_data_to_s3_and_db(
                var=var,
                timestamps=timestamps,
                postgis=postgis,
                s3=s3,
                dask_client=dask_client,
                retention_months=retention_months,
                perf_collector=perf_collector,
            )
        )
    if not available_timestamps:
        logger.warning(
            f"No {var} data could be retrieved for the requested time range — skipping postgis fetch"
        )
        return None

    logger.info(f"{var} data available in postgis for {available_timestamps}")
    with timed_step(
        perf_collector, "postgis_fetch", var=var.value, shape_type=type(shape).__name__
    ):
        result = postgis.fetch(
            var=var, timestamps=available_timestamps, shape=shape, export_epsg=export_epsg
        )
    return result
