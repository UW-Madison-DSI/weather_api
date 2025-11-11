import os
import s3fs
import psycopg
import logging
import botocore
import numpy as np
import xarray as xr
import geopandas as gpd
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timedelta
from tenacity import (
    retry, stop_after_attempt, wait_fixed, retry_if_result, 
    retry_if_exception_type
)

from weather_api.hrrr.schema import HRRRVar, Point, BoundingBox, CONUSState
from weather_api.hrrr.calculated import calculate
from weather_api.postgis import (
    PostGISRasterInterface, 
    point_query, bbox_query, state_query, 
    floats_to_da, bytes_to_da 
)
from weather_api.s3 import full_s3_url, upload_dataset_to_s3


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


def conus_var(
    var: HRRRVar, 
    timestamp: datetime,
    fs: s3fs.S3FileSystem | None = None,
    write_to_disk: bool = True, 
    clobber: bool = False,
    local_hrrrzarr_cache_path: Path | None = None
) -> xr.Dataset:
    """
    Fetch variable analysis data for whole CONUS
    :param var: varname str
    :param timestamp: datetime (assume UTC)
    """
    if not var.calculated:
        return conus_hrrr_zarr_var(
            var=var, 
            timestamp=timestamp, 
            fs=fs, 
            write_to_disk=write_to_disk, 
            clobber=clobber,
            local_hrrrzarr_cache_path=local_hrrrzarr_cache_path
        )
    
    else:
        dependent_var_dses = []
        for dependent_var in var.dependent_vars:
            dependent_var_dses.append(
                conus_hrrr_zarr_var(
                    var=dependent_var, 
                    timestamp=timestamp, 
                    fs=fs, 
                    write_to_disk=write_to_disk, 
                    clobber=clobber,
                    local_hrrrzarr_cache_path=local_hrrrzarr_cache_path
                )
            )
        return calculate(var=var, dependent_var_dses=dependent_var_dses)
    

def download_is_none(value) -> bool:
    """True if value is None, False otherwise."""
    return value is None


@retry(
    retry=(retry_if_result(download_is_none) | retry_if_exception_type()),
    wait=wait_fixed(2),
    stop=stop_after_attempt(3), 
)
def conus_hrrr_zarr_var(
    var: HRRRVar, timestamp: datetime,
    fs: s3fs.S3FileSystem | None = None,
    write_to_disk: bool = True, clobber: bool = False,
    local_hrrrzarr_cache_path: Path | None = None
) -> xr.Dataset:
    """
    Fetch given HRRR variable analysis data for whole CONUS from Zarr store on S3.
    :param var: varname str
    :param timestamp: datetime (assume UTC)
    :param level: str (surface, 2m, etc.)
    """
    date = timestamp.strftime("%Y%m%d")
    year = timestamp.strftime("%Y")
    month = timestamp.strftime("%m")
    day = timestamp.strftime("%d")
    hour = timestamp.strftime("%H")

    hrrr_data_dir = local_hrrrzarr_cache_path.resolve() if local_hrrrzarr_cache_path else Path("./")
    output_dir = hrrr_data_dir / Path(f"{var}/{year}/{month}/{day}")
    filename = f"HRRR_{var}_{date}_{hour}z_anl.nc"
    filepath = output_dir / filename
    if filepath.exists() and not clobber:
        return xr.open_dataset(filepath, decode_coords="all")
    
    if not fs:
        with anonymous_s3fs_env():
            fs = s3fs.S3FileSystem(anon=True)
    
    url1 = f'{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}/{var.level}'  # data
    url2 = f'{var.s3_root}{date}/{date}_{hour}z_anl.zarr/{var.level}/{var}'  # coords
    file1 = s3fs.S3Map(url1, s3=fs)
    file2 = s3fs.S3Map(url2, s3=fs)
    try:
        ds = xr.open_mfdataset([file1, file2], engine='zarr', chunks={})
    except Exception as e:
        logger.error(f"Failure to extract data for HRRR variable={var.value}, time={year}-{month}-{day}:{hour}Z, S3 urls: {url1}, {url2}")
        raise e

    hrrr_attrs=dict(
        hrrr_var=var.name,
        hrrr_var_level=var.level,
        hrrr_var_units=var.units,
        hrrr_year=year,
        hrrr_month=month,
        hrrr_day=day,
        hrrr_hour=hour
    )
    ds = ds.assign_coords(time=[np.datetime64(timestamp, "ns")])
    ds[var] = ds[var].astype("float32").assign_attrs(hrrr_attrs)
    ds = ds.assign_attrs(hrrr_attrs)

    if write_to_disk:
        output_dir.mkdir(parents=True, exist_ok=True)
        if filepath.exists():
            filepath.unlink()
        ds.to_netcdf(filepath)
    
    return ds


def all_state_shapes(
        clobber: bool = False, 
        state_boundaries_url: str | None = None,
        shapefile_path: Path | None = None,
    ) -> gpd.GeoDataFrame:
    """
    Get all US state shapes from either a local shapefile or a URL.
    If the shapefile already exists and clobber is False, it will return the existing shapes.
    If the shapefile does not exist, it will download the shapes from the URL and save them to the specified path.
    if the shapefile env url is not set, it use "https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip".
    :param clobber: bool, optional
        If True, will overwrite the existing shapefile if it exists. Defaults to False.
    :return: gpd.GeoDataFrame
        A GeoDataFrame containing the shapes of all US states.
    """
    state_boundaries_url_str = str(state_boundaries_url if state_boundaries_url else "https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip")
    shapefile_path = shapefile_path.resolve() if shapefile_path else Path("./shapefiles").resolve()
    state_boundaries_file_name = Path(state_boundaries_url_str.split("/")[-1]).with_suffix(".shp")
    all_state_shapes_path = shapefile_path / state_boundaries_file_name.stem / state_boundaries_file_name
    if all_state_shapes_path.exists() and not clobber:
        all_states = gpd.read_file(all_state_shapes_path)
    else:
        all_states = gpd.read_file(state_boundaries_url_str)
    try:
        all_state_shapes_path.parent.mkdir(parents=True, exist_ok=True)
        all_states.to_file(all_state_shapes_path)
    except Exception as e:
        logger.warning(f"Failed to save all US states shapefile to {all_state_shapes_path}: {e}")

    return all_states


def get_state_shape(
    state: CONUSState, 
    path_only: bool = False, 
    output_dir: Path | None = None,
    clobber: bool = False,
    shapefile_path: Path | None = None,
    state_boundaries_url: str | None = None,
) -> gpd.GeoDataFrame:
    """
    Get the shape of a specific US state from either a local shapefile or a URL.
    If the shapefile already exists and clobber is False, it will return the existing shape.
    If the shapefile does not exist, it will download the shapes from the URL and save them to the specified path.
    :param state: CONUSState
    :param path_only: bool, optional
        If True, will return the path to the shapefile instead of the GeoDataFrame. Defaults to False.
    :param output_dir: Path, optional
        The directory to save the shapefile. If None, will use the SHAPEFILE_PATH environment variable, if that doesn't exist, defaults to: "./weather_api_data/state_shapefiles"
    :param clobber: bool, optional
        If True, will overwrite the existing shapefile if it exists. Defaults to False.
    :return: gpd.GeoDataFrame or Path
        A GeoDataFrame containing the shape of the specified state, or the path to the shapefile if path_only is True.
    """
    if not output_dir:
        basepath = shapefile_path.resolve() if shapefile_path else Path("./weather_api_data/state_shapefiles")
        output_dir = basepath / f"{state.value}"
    filename = f"cb_2018_us_state_{state.value}.shp"
    filepath = output_dir / filename
    filepath.parent.mkdir(parents=True, exist_ok=True)
    if filepath.exists() and not clobber:
        if path_only:
            return filepath
        return gpd.read_file(filepath)

    # create shape file if it doesn't exist
    us_states = all_state_shapes(shapefile_path=shapefile_path, state_boundaries_url=state_boundaries_url)
    state_shape = us_states[us_states["STUSPS"] == state.value]
    filepath.parent.mkdir(exist_ok=True, parents=True)
    state_shape = state_shape.to_crs(epsg=4326)
    try:
        state_shape.to_file(filepath)
    except Exception as e:
        logger.warning(f"Failed to save state shape for {state.value} to {filepath}: {e}")
    
    if path_only:
        return filepath
    return state_shape


def upload_missing_data_to_s3_and_db(
    var: HRRRVar,
    timestamps: list[datetime],
    postgis: PostGISRasterInterface,
    s3_client: botocore.client.BaseClient,
) -> None:
    """
    For every timestamp var is not present in postGIS, download var, store in S3, register in postGIS
    """
    missing_timestamps = [
        timestamp for timestamp in timestamps
        if not postgis.check_raster_data_exists(var=var, timestamp=timestamp)
    ]
    for timestamp in missing_timestamps:
        # fetch missing data from hrrr archive and calculate if necessary
        ds = conus_var(
            var=var, timestamp=timestamp, write_to_disk=False
        )
        # upload geotiff to UW s3
        s3_file_key = upload_dataset_to_s3(ds=ds, s3_client=s3_client)
        s3_url = full_s3_url(file_key=s3_file_key, for_postgis=True)
        logger.info(f"{s3_url=}")
        # register postGIS outDB geotiff
        postgis.upload(
            geotiff_path=s3_url, 
            data_var=var, 
            timepoint=timestamp,
        )
    

def fetch_data(
    var: HRRRVar, 
    start_timestamp: datetime, 
    end_timestamp: datetime,
    shape: CONUSState| BoundingBox | Point, 
    postgis: PostGISRasterInterface,
    s3_client: botocore.client.BaseClient,
    export_epsg: int = 4236
) -> xr.DataArray:
    """
    fetch specific data from the database
    params:
        var: HRRR variable to fetch
        timestamp: year, month, day and hour of data to fetch
        shape: state, boundingbox or point to fetch
        epsg: projection to return the data in 

    """
    query_params = dict(
        var=var,
        start_timestamp=start_timestamp, 
        end_timestamp=end_timestamp, 
        shape=shape, 
        export_epsg=export_epsg 
    )
    logger.info(f"{query_params=}")
    match shape:
        case BoundingBox():
            logger.info("BBox query selected")
            sql = bbox_query(**query_params)
            
        case Point():
            logger.info("Point query selected")
            sql = point_query(**query_params)
        
        case CONUSState():
            logger.info("State query selected")
            sql = state_query(**query_params)
    
    total_hours = int((end_timestamp - start_timestamp).total_seconds() / 3600)
    timestamps = [start_timestamp + timedelta(hours=h) for h in range(total_hours + 1)] # add one here to match sql query BETWEEN logic
    upload_missing_data_to_s3_and_db(
        var=var, timestamps=timestamps, postgis=postgis, s3_client=s3_client
    )
    with postgis.conn.cursor() as cur:
        cur.execute(sql)
        results: list[tuple[float]] | list[tuple[bytes]] = cur.fetchall()
        logger.info(f"pulled {len(results)} postgis query results")

    match shape:
        case Point():
            da = floats_to_da(
                results=results,
                var=var,
                point=shape,
                timestamps=timestamps,
            )
        case _:
            da = bytes_to_da(
                results=results,
                var=var,
                timestamps=timestamps,
            )
    return da
