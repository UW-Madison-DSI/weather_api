import os
import boto3
import asyncio
import logging
import botocore
import traceback
import rioxarray  # necessary for .rio.to_raster()
import xarray as xr
from io import BytesIO
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from botocore.config import Config as BotoCoreConfig
from rasterio.io import MemoryFile
from botocore.exceptions import ClientError

from weather_api.hrrr.schema import HRRRVar


load_dotenv()
logger = logging.getLogger(__name__)


class S3Interface:
    def __init__(
        self,
        s3_access_key: str | None = None,
        s3_secret: str | None = None,
        s3_endpoint_url: str | None = None,
        s3_bucket_name: str | None = None,
        geotiff_tile: int = 128
    ) -> None:
        self.s3_client = s3_endpoint_client(s3_access_key=s3_access_key, s3_secret=s3_secret, s3_endpoint_url=s3_endpoint_url)
        if not s3_bucket_name:
            s3_bucket_name = os.environ.get("MYS3_BUCKET_NAME")
        self.bucket = s3_bucket_name
        self.geotiff_tile = geotiff_tile

    def upload(
        self, 
        ds: xr.Dataset, 
        var: HRRRVar | None = None, 
        timestamp: datetime | None = None, 
        bucket_name: str | None = None,
        full_url: bool = True,
        for_postgis: bool = True,
    ) -> str | None:
        """
        upload ds to s3, var and timestamp inferred from ds, else set explicitly.
        return path to s3 object if uploaded, None if not uploaded.
        """
        if not bucket_name:
            bucket_name = self.bucket

        return upload_dataset_to_s3(
            ds=ds,  
            s3_client=self.s3_client,
            var=var,
            timestamp=timestamp,
            bucket_name=bucket_name,
            full_url=full_url,
            for_postgis=for_postgis,
            geotiff_tile=self.geotiff_tile
        )
    
    async def async_upload(self, **kwargs) -> str | None:
        return await asyncio.to_thread(self.upload, **kwargs)
    
    def download(
        self, 
        var: HRRRVar, 
        timestamp: datetime, 
        bucket_name: str | None = None
    ) -> xr.DataArray | None:
        """
        fetch var at timestamp from s3 bucket
        return: ds with requested data if exists else None
        """
        if not bucket_name:
            bucket_name = self.bucket

        return file_from_s3(
            var=var, 
            timestamp=timestamp, 
            s3_client=self.s3_client, 
            bucket_name=bucket_name
        )
    
    def list_objects(self, prefix: str = "", bucket_name: str | None = None) -> list[str]:
        """Return all object keys in the bucket, optionally filtered by prefix."""
        bucket = bucket_name or self.bucket
        paginator = self.s3_client.get_paginator("list_objects_v2")
        keys = []
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                keys.append(obj["Key"])
        return keys

    def buckets(self) -> list[str]:
        response = self.s3_client.list_buckets()
        return [bucket["Name"] for bucket in response["Buckets"]]


def s3_endpoint_client(
    s3_access_key: str | None = None,
    s3_secret: str | None = None,
    s3_endpoint_url : str | None = None,
) -> botocore.client.BaseClient:
    """
    Get s3 client confirugred by environment varialbles AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_S3_ENDPOINT_URL
    """
    if not s3_access_key:
        s3_access_key = os.environ.get("MYS3_ACCESS_KEY_ID")
    if not s3_secret:
        s3_secret = os.environ.get("MYS3_SECRET_ACCESS_KEY")
    if not s3_endpoint_url:
        s3_endpoint_url = "https://" + os.environ.get("MYS3_S3_ENDPOINT")
    session = boto3.Session(
        aws_access_key_id=s3_access_key,
        aws_secret_access_key=s3_secret,
    )   
    
    # handle the string "FALSE" / "False" explicitly
    use_virtual_host = os.environ.get("MYS3_VIRTUAL_HOSTING", "False").upper() == "TRUE"
    
    # If virtual hosting is FALSE, we force 'path' style.
    s3_config = BotoCoreConfig(
        s3={'addressing_style': 'virtual' if use_virtual_host else 'path'},
        signature_version='s3v4' # Good practice for non-AWS S3
    )

    session = boto3.Session(
        aws_access_key_id=s3_access_key,
        aws_secret_access_key=s3_secret,
    )
    
    return session.client(
        "s3",
        endpoint_url=s3_endpoint_url,
        config=s3_config
    )


def upload_dataset_to_s3(
    ds: xr.Dataset,  
    s3_client: botocore.client.BaseClient,
    var: HRRRVar | None = None, 
    timestamp: datetime | None = None,
    bucket_name: str | None = None,
    full_url: bool = True,
    for_postgis: bool = True,
    geotiff_tile: int = 128,
) -> str | None:
    """
    upload dataset to s3 without writing to disk locally
    ds: data to upload
    s3_client: botocore s3 client
    var: inferred from ds attrs, but optional to specify HRRR Var of data being uploaded
    timestamp: inferred from ds attrs, but optional to specify timestamp
    bucket_name: optionally specified bucket name otherwise uses envrionment variable S3_BUCKET_NAME
    full_url: return full url (https) to uploaded s3 file, default True, else return only object_key
    for_postgis: returned url has "/vsis/" instead of "https://" default True
    """
    if not var:
        var = HRRRVar(ds.attrs["hrrr_var"])
    if not timestamp:
        year, month, day, hour = [
            int(x) for x in 
            (ds.attrs["hrrr_year"], ds.attrs["hrrr_month"], ds.attrs["hrrr_day"], ds.attrs["hrrr_hour"])
        ]
        logger.info(f"determining s3 timestamp from hrrr metadata: {year=}, {month=}, {day=}, {hour=}")
        timestamp = datetime(year=year, month=month, day=day, hour=hour)
    if not bucket_name:
        bucket_name = os.environ.get("MYS3_BUCKET_NAME")

    logger.info(f"sanitizing: {var=} {timestamp=}")
    ds_raster = sanitize_data_for_serialization(ds=ds)

    logger.info(f"uploading to s3: {var=} {timestamp=} {bucket_name=}")
    with BytesIO() as buffer:
        ds_raster.rio.to_raster(
            buffer, 
            driver="GTiff",
            tiled=True,              # allow openin just a tile of data, not whole file
            blockxsize=geotiff_tile, # Match PostGIS raster2pgsql tile (-t) size
            blockysize=geotiff_tile,
            compress="LZW",          # Standard, lossless, and fast
            predictor=3              # optimize compression for float32
        )
        buffer.seek(0)
        try:
            object_name = s3_object_name(var=var, timestamp=timestamp)
            logger.info(f"{object_name=}")
            
            buckets_response = s3_client.list_buckets()
            buckets_list = [bucket["Name"] for bucket in buckets_response["Buckets"]]
            logger.info(f"{buckets_list=}")
            
            _ = s3_client.upload_fileobj(buffer, bucket_name, object_name)
            if full_url:
                return full_s3_url(object_name, for_postgis=for_postgis)
            else:
                return object_name
        
        except Exception as e:
            logger.warning(f"s3 data upload failed for {timestamp} {var.value}: {e} {traceback.format_exc()}")
            return None


def file_from_s3(
    var: HRRRVar, 
    timestamp: datetime, 
    s3_client: botocore.client.BaseClient,
    bucket_name: str | None = None,
) -> xr.DataArray | None:
    """fetch data from UW S3"""
    if not bucket_name:
        bucket_name = os.environ.get("S3_BUCKET_NAME")

    object_name = s3_object_name(var=var, timestamp=timestamp)
    try:
        response = s3_client.get_object(Bucket=bucket_name, Key=object_name)

    except Exception as e:
        logger.critical(f"couldn't fetch {object_name} from UW S3: {e}")
        return None
    
    try:
        with MemoryFile(response["Body"].read()) as memfile:
            with memfile.open() as dataset:
                da = rioxarray.open_rasterio(dataset)
        return da
    except Exception as e:
        logger.critical(f"couldn't extract data from S3 response: {response=} {e}")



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


def full_s3_url(
    file_key: str, 
    for_postgis: bool = False, 
    s3_bucket_name: str | None = None
) -> str:
    """
    Create full s3 path for object that can optionally be read by postGIS database in db container
    i.e. https://<s3_endpoint>/<bucket>/<key> or for postgis: /vsis3/<bucket>/<key>
    """
    if not s3_bucket_name:
        s3_bucket_name = os.environ.get("MYS3_BUCKET_NAME")

    # endpoint_url = os.environ.get("S3_ENDPOINT_URL")
    # if for_postgis:
    #     endpoint_url = "/vsis3"
    endpoint_url = os.environ.get("MYS3_S3_ENDPOINT")
    if for_postgis:
        endpoint_url = "/vsis3"
    
    else:
        endpoint_url = "https://" + endpoint_url
    
    return endpoint_url + "/" + s3_bucket_name + "/" + file_key


def upload_geotiff_path_to_s3( 
    geotiff_filepath: Path, 
    s3_client: botocore.client.BaseClient,
    geotiff_datetime: datetime | None = None,
    geotiff_var: str | None = None,
    bucket_name: str | None = None
) -> str | None:
    """
    geotiff_file_path: geotiff file to upload to s3 expect filename format: <var>_<year><month><day><hour>.tif
    s3_client: s3 client from s3_endpoint_client()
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
    nonserializable_and_present_data_vars = [data_var for data_var in ds.data_vars if data_var in nonserializable_data_vars]
    for data_var in nonserializable_and_present_data_vars:
        try:
            ds_raster.attrs[data_var] = int(ds_raster[data_var].data)
            ds_raster = ds_raster.drop_vars(data_var)
        except (KeyError, IndexError):
            continue

    return ds_raster
    