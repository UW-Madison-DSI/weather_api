import os
import s3fs
import asyncio
import logging
import numpy as np
import xarray as xr
from typing import Optional
from dask.distributed import Client
from contextlib import contextmanager
from datetime import datetime, timedelta

from weather_api.hrrr.schema import HRRRVar, Point, BoundingBox, CONUSState
from weather_api.hrrr.calculated import calculate
from weather_api.postgis import PostGISRasterInterface
from weather_api.s3 import S3Interface


logger = logging.getLogger(__name__)


@contextmanager
def anonymous_s3fs_env():
    """
    Clear AWS environment variables temporarily, then restore.
    """
    # List of environment variables to clear
    aws_vars = [
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_S3_ENDPOINT",
        "AWS_DEFAULT_REGION",
        "AWS_VIRTUAL_HOSTING",
        "S3_BUCKET_NAME"
    ]

    # Save current values
    original_env = {var: os.environ.get(var) for var in aws_vars}

    # Clear them
    for var in aws_vars:
        os.environ.pop(var, None)

    try:
        yield
    finally:
        # Restore original values
        for var, value in original_env.items():
            if value is not None:
                os.environ[var] = value


async def get_anon_async_fs():
    """
    Returns an anonymous, asynchronous s3fs instance.
    """
    fs = s3fs.S3FileSystem(
        anon=True,
        client_kwargs={
            # 'endpoint_url': 'https://noaa-hrrr-bdp-pds.s3.amazonaws.com', # 'https://s3.amazonaws.com',  # s3://noaa-hrrr-bdp-pds/
            # 'region_name' 'us-east-1',
            'endpoint_url': 'https://hrrrzarr.s3.amazonaws.com',
            'region_name': 'us-west-1', 
        },
        config_kwargs={
            #'s3': {'addressing_style': 'path'}
            's3': {'addressing_style': 'virtual'}
        }
    )
    fs.asynchronous=True
    return fs


# async def async_conus_var(
#     var: HRRRVar, 
#     timestamp: datetime,
#     fs: s3fs.S3FileSystem | None = None,
# ) -> xr.Dataset | None:
#     """
#     Fetch variable analysis data for whole CONUS
#     :param var: varname str
#     :param timestamp: datetime (assume UTC)
#     """
#     if not var.calculated:
#         try:
#             ds = await async_conus_hrrr_zarr_var(
#                 var=var, 
#                 timestamp=timestamp, 
#                 fs=fs, 
#             )
#         except Exception as e:
#             logger.error(f"Error fetching {var} : {e}")
#             ds = None
    
#     else:
#         dependent_var_dses = []
#         for dependent_var in var.dependent_vars:
#             dependent_var_ds = await async_conus_hrrr_zarr_var(
#                     var=dependent_var, 
#                     timestamp=timestamp, 
#                     fs=fs, 
#                 )
#             dependent_var_dses.append(dependent_var_ds)
#         ds = calculate(var=var, dependent_var_dses=dependent_var_dses)

#     return ds

async def async_conus_var(
    var: HRRRVar, 
    timestamp: datetime,
    fs: s3fs.S3FileSystem,
) -> Optional[xr.Dataset]:
    """
    Handles calculated vs direct variables asynchronously.
    """
    if not var.calculated:
        return await async_conus_hrrr_zarr_var(var, timestamp, fs)
    
    # Fetch dependencies in parallel
    tasks = [async_conus_hrrr_zarr_var(dv, timestamp, fs) for dv in var.dependent_vars]
    dep_dses = await asyncio.gather(*tasks)
    
    if any(d is None for d in dep_dses):
        return None
        
    return calculate(var=var, dependent_var_dses=dep_dses)
    

async def async_conus_hrrr_zarr_var(
    var: HRRRVar, 
    timestamp: datetime,
    fs: s3fs.S3FileSystem,
) -> Optional[xr.Dataset]:
    """
    Fetch HRRR variable data using async s3fs maps.
    """
    date = timestamp.strftime("%Y%m%d")
    hour = timestamp.strftime("%H")
    
    # Construct URLs
    base_path = f'{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}'
    url_data = f'{base_path}/{var.level}'
    url_coords = base_path

    logger.critical(f"{url_data=}")
    logger.critical(f"{url_coords=}")

    try:
        # S3Map in s3fs supports async filesystems
        file1 = s3fs.S3Map(url_data, s3=fs)
        file2 = s3fs.S3Map(url_coords, s3=fs)

        # xr.open_mfdataset is still blocking (I/O happens in threads), 
        # so we wrap the Zarr opening logic.
        def _open():
            return xr.open_mfdataset(
                [file1, file2], 
                engine='zarr', 
                chunks={}, 
                consolidated=False # HRRR Zarrs often aren't consolidated at this sub-level
            )

        loop = asyncio.get_running_loop()
        ds = await loop.run_in_executor(None, _open)

        logger.critical(f"{ds=}")

        # Metadata Attachment
        hrrr_attrs = {
            "hrrr_var": var.name,
            "hrrr_var_level": var.level,
            "hrrr_hour": hour
        }
        ds = ds.assign_coords(time=[np.datetime64(timestamp, "ns")])
        ds[var.name] = ds[var.name].astype("float32").assign_attrs(hrrr_attrs)
        return ds.assign_attrs(hrrr_attrs)

    except Exception as e:
        logger.error(f"Error fetching {var.name} at {timestamp}: {e}")
        return None
    

# async def async_conus_hrrr_zarr_var(
#     var: HRRRVar, 
#     timestamp: datetime,
#     fs: s3fs.S3FileSystem | None = None,
# ) -> xr.Dataset | None:
#     """
#     Fetch given HRRR variable analysis data for whole CONUS from Zarr store on S3.
#     :param var: varname str
#     :param timestamp: datetime (assume UTC)
#     :param fs: specific s3fs filesystem object to use, specifying None (the default) uses anonymous s3 access
#     """
#     if not fs:
#         with anonymous_s3fs_env():
#             fs = s3fs.S3FileSystem(
#                 anon=True,
#                 client_kwargs={
#                     'endpoint_url': 'https://s3.amazonaws.com',
#                     'region_name': 'us-east-1' # HRRR is typically here
#                 },
#                 config_kwargs={
#                     's3': {'addressing_style': 'path'}
#                 }
#             )

#     date = timestamp.strftime("%Y%m%d")
#     year = timestamp.strftime("%Y")
#     month = timestamp.strftime("%m")
#     day = timestamp.strftime("%d")
#     hour = timestamp.strftime("%H")
#     url1 = f'{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}/{var.level}'  # data
#     url2 = f'{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}'  # coords
#     file1 = s3fs.S3Map(url1, s3=fs)
#     file2 = s3fs.S3Map(url2, s3=fs)

#     def load_zarr_from_s3():
#         return xr.open_mfdataset(
#             [file1, file2], 
#             engine='zarr', 
#             chunks={},
#             )
    
#     try:
#         loop = asyncio.get_running_loop()
#         ds = await loop.run_in_executor(None, load_zarr_from_s3)

#     except Exception as e:
#         logger.error(f"Failure to extract data for HRRR variable={var.value}, time={year}-{month}-{day}:{hour}Z, S3 urls: {url1}, {url2}")
#         return None

#     hrrr_attrs=dict(
#         hrrr_var=var.name,
#         hrrr_var_level=var.level,
#         hrrr_var_units=var.units,
#         hrrr_year=year,
#         hrrr_month=month,
#         hrrr_day=day,
#         hrrr_hour=hour
#     )
#     ds = ds.assign_coords(time=[np.datetime64(timestamp, "ns")])
#     ds[var] = ds[var].astype("float32").assign_attrs(hrrr_attrs)
#     return ds.assign_attrs(hrrr_attrs)


# async def run_async_conus_var(
#     var: HRRRVar, 
#     missing_timestamps: list[datetime]
# ) -> dict[str, xr.DataArray]:
#     """download multiple zarr files simulatenously"""
#     results = await asyncio.gather(
#         *[asyncio.create_task(async_conus_var(var=var, timestamp=timestamp)) for timestamp in missing_timestamps]
#     )
#     missing_files_downloaded_from_hrrrzarr = {k: v for k, v in dict(zip(missing_timestamps, results)).items() if v is not None}
#     logger.critical(f"{list(missing_files_downloaded_from_hrrrzarr.keys())=}")
#     return missing_files_downloaded_from_hrrrzarr


async def run_async_conus_var(
    var: HRRRVar, 
    missing_timestamps: list[datetime],
    concurrency_limit: int = 10
) -> dict[datetime, xr.Dataset]:
    """
    Executes multiple downloads with a semaphore to prevent crashing.
    """
    fs = await get_anon_async_fs()
    semaphore = asyncio.Semaphore(concurrency_limit)

    async def sem_task(ts):
        async with semaphore:
            return await async_conus_var(var, ts, fs)

    tasks = [sem_task(ts) for ts in missing_timestamps]
    results = await asyncio.gather(*tasks)
    
    return {
        ts: ds for ts, ds in zip(missing_timestamps, results) if ds is not None
    }


def upload_missing_data_to_s3_and_db(
    var: HRRRVar,
    timestamps: list[datetime],
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    client: Client | None = None,
    max_workers: int | None = None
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
    :return: list of timestamps of files for var successfully (downloaded from HRRR, uploaded to S3, and) registered in the raster DB
    """
    # config dask
    if not client:
        client = Client(threads_per_worker=1, memory_limit="2GB")
    
    if not max_workers:
        max_workers = max(1, os.cpu_count())

    missing_timestamps = [
        timestamp for timestamp in timestamps
        if not postgis.raster_data_exists(var=var, timestamp=timestamp)
    ]
    missing_files_downloaded_from_hrrrzarr = asyncio.run(
        run_async_conus_var(
            var=var, 
            missing_timestamps=missing_timestamps
        )
    )
   
    missing_files_uploaded_to_s3 = {}
    for timestamp, ds in missing_files_downloaded_from_hrrrzarr.items():
        s3_url = s3.upload(ds=ds) 
        if s3_url:
            missing_files_uploaded_to_s3[timestamp] = s3_url

        else:
            logger.error(f"skipping, failed s3 data upload for: {var=} {timestamp=}")
            continue

    for timestamp, s3_url in missing_files_uploaded_to_s3.items():
        # register data on s3 in postgis
        postgis.register_raster(
            geotiff_path=s3_url, 
            data_var=var, 
            timepoint=timestamp,
        )
    return [timestamp for timestamp in missing_files_uploaded_to_s3]


def fetch_data(
    var: HRRRVar, 
    start_timestamp: datetime, 
    end_timestamp: datetime,
    shape: CONUSState| BoundingBox | Point, 
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    export_epsg: int = 4236
) -> xr.DataArray | None:
    """
    fetch specific data from the database
    params:
        var: HRRR variable to fetch
        timestamp: year, month, day and hour of data to fetch
        shape: state, boundingbox or point to fetch
        epsg: projection to return the data in 

    """
    total_hours = int((end_timestamp - start_timestamp).total_seconds() / 3600)
    timestamps = [start_timestamp + timedelta(hours=h) for h in range(total_hours + 1)] # add one here to match sql query BETWEEN logic
    registered_timestamps = upload_missing_data_to_s3_and_db( 
        var=var, 
        timestamps=timestamps, 
        postgis=postgis, 
        s3=s3
    )
    if not registered_timestamps:
        return None
    
    return postgis.fetch(
        var=var,
        timestamps=registered_timestamps,
        shape=shape, 
        export_epsg=export_epsg
    )
