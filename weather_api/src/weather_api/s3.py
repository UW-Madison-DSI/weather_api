import os
import boto3
import logging
import botocore
import rioxarray  # necessary for .rio.to_raster()
import xarray as xr
from io import BytesIO
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from rasterio.io import MemoryFile
from botocore.exceptions import ClientError

from weather_api.hrrr.schema import HRRRVar


load_dotenv()
logger = logging.getLogger(__name__)


def s3_endpoint_client(
    s3_access_key: str | None = None,
    s3_secret: str | None = None,
    s3_endpoint_url : str | None = None,
) -> botocore.client.BaseClient:
    """
    Get s3 client confirugred by environment varialbles AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_S3_ENDPOINT_URL
    """
    if not s3_access_key:
        s3_access_key = os.environ.get("AWS_ACCESS_KEY_ID")
    if not s3_secret:
        s3_secret = os.environ.get("AWS_SECRET_ACCESS_KEY")
    if not s3_endpoint_url:
        s3_endpoint_url = "https://" + os.environ.get("AWS_S3_ENDPOINT")
    session = boto3.Session(
        aws_access_key_id=s3_access_key,
        aws_secret_access_key=s3_secret,
    )
    return session.client(
        "s3",
        endpoint_url=s3_endpoint_url
    )


def s3_object_name(
    var: HRRRVar,
    timestamp: datetime,
) -> str:
    """
    geotiff_file_path: geotiff file to upload to s3 expect filename format: <var>_<year><month><day><hour>.tif
    geotiff_datetime: if not supplied will infer from filename
    geotiff_var: if not supplied will infer from filename
    """
    year = timestamp.year
    month = timestamp.month
    day = timestamp.day
    hour = timestamp.hour
    return f"{year}/{month:02d}/{day:02d}/{hour:02d}/{var.value}_{year}{month:02d}{day:02d}{hour:02d}.tif"


def s3_object_name_from_filename(
    filepath: Path, 
    timestamp: datetime | None = None,
    var: str | None = None,
) -> str:
    """
    filepath: geotiff file to upload to s3 expect filename format: <var>_<year><month><day><hour>.tif
    datetime: if not supplied will infer from filename
    var: if not supplied will infer from filename
    """
    if not var:
        var = filepath.stem.split("_")[0]

    if timestamp:
        year = timestamp.year
        month = timestamp.month
        day = timestamp.day
        hour = timestamp.hour

    else:
        filedate = filepath.stem.split("_")[1]
        year = filedate[:4]
        month = filedate[4:6]
        day = filedate[6:8]
        hour = filedate[8:10]

    return f"{year}/{month:02d}/{day:02d}/{hour:02d}/{var}_{year}{month:02d}{day:02d}{hour:02d}.tif"


def full_s3_url(file_key: str, for_postgis: bool = False) -> str:
    """
    Create full s3 path for object that can optionally be read by postGIS database in db container
    """
    endpoint_url = os.environ.get("S3_ENDPOINT_URL")
    if for_postgis:
        endpoint_url = "/vsis3"
    bucket = os.environ.get("S3_BUCKET_NAME")
    return endpoint_url + "/" + bucket + "/" + file_key


def upload_geotiff_path_to_s3( 
    geotiff_filepath: Path, 
    s3_client: botocore.client.BaseClient,
    geotiff_datetime: datetime | None = None,
    geotiff_var: str | None = None,
    bucket_name: str | None = None
) -> str | None:
    """
    geotiff_file_path: geotiff file to upload to s3 expect filename format: <var>_<year><month><day><hour>.tif
    s3_client: if not supplied will create
    geotiff_datetime: if not supplied will infer from filename
    geotiff_var: if not supplied will infer from filename
    """
    if not bucket_name:
        bucket_name = os.environ.get("S3_BUCKET_NAME")

    object_name = s3_object_name(
        geotiff_filepath=geotiff_filepath,
        timestamp=geotiff_datetime,
        geotiff_var=geotiff_var,
    )    

    try:
        response = s3_client.upload_file(
            str(geotiff_filepath.resolve()), 
            bucket_name, 
            object_name
        )
        return object_name
    
    except ClientError as e:
        logger.error(e)
        return None


def sanitize_data_for_serialization(ds) -> xr.Dataset:
    """
    move several scalar datasets to attrs
    "forecast_reference_time", "forecast_period", "height", "pressure"
    """
    ds_raster = ds.copy()
    nonserializable_data_vars = ["forecast_reference_time", "forecast_period", "height", "pressure"]
    for data_var in nonserializable_data_vars:
        try:
            ds_raster.attrs[data_var] = int(ds_raster[data_var].data)
            ds_raster = ds_raster.drop_vars(data_var)
        except (KeyError, IndexError):
            continue

    return ds_raster


def upload_dataset_to_s3(
        ds: xr.Dataset,  
        s3_client: botocore.client.BaseClient,
        var: HRRRVar | None = None, 
        timestamp: datetime | None = None,
        bucket_name: str | None = None,
    ) -> str | None:
    """upload dataset to s3 without writing to disk"""
    if not var:
        var = HRRRVar(ds.attrs["hrrr_var"])
    if not timestamp:
        year, month, day, hour = [
            int(x) for x in 
            (ds.attrs["hrrr_year"], ds.attrs["hrrr_month"], ds.attrs["hrrr_day"], ds.attrs["hrrr_hour"])
        ]
        timestamp = datetime(year, month, day, hour)
    if not bucket_name:
        bucket_name = os.environ.get("S3_BUCKET_NAME")

    ds_raster = sanitize_data_for_serialization(ds=ds)
    with BytesIO() as buffer:
        ds_raster.rio.to_raster(
            buffer, 
            driver="GTiff",
        )
        buffer.seek(0)
        try:
            object_name = s3_object_name(var=var, timestamp=timestamp)
            _ = s3_client.put_object(Bucket=bucket_name, Key=object_name, Body=buffer)
            return object_name
        
        except Exception as e:
            logger.warning(f"s3 data upload failed for {timestamp} {HRRRVar.value}: {e}")
            return None


def file_from_s3(
    var: HRRRVar, 
    timestamp: datetime, 
    s3_client: botocore.client.BaseClient,
    bucket_name: str | None = None,
) -> xr.Dataset | None:
    """fetch data from UW S3"""
    if not bucket_name:
        bucket_name = os.environ.get("S3_BUCKET_NAME")

    object_name = s3_object_name(var=var, timestamp=timestamp)
    try:
        response = s3_client.get_object(Bucket=bucket_name, Key=object_name)

    except Exception as e:
        logger.warning(f"couldn't fetch {object_name} from UW S3: {e}")
        return None
    
    try:
        with MemoryFile(response["Body"].read()) as memfile:
            with memfile.open() as dataset:
                ds = rioxarray.open_rasterio(dataset)
        return ds
    except Exception as e:
        logger.warning(f"couldn't extract data from S3 response: {response=} {e}")

