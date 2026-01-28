import os
import logging
from fastapi import FastAPI, Query
from typing import Annotated, Literal

from weather_api.s3 import S3Interface
from weather_api.config import load_config
from weather_api.api.engine import get_data
from weather_api.postgis import PostGISRasterInterface
from weather_api.api.schema import PointRequest, BBoxRequest, StateRequest


app = FastAPI()

log_level = int(os.environ.get("LOG_LEVEL", logging.ERROR))  # log level defined in .env
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)
postgis = PostGISRasterInterface()
s3 = S3Interface()


@app.get("/")
def read_root():
    return {"HRRR_API": "Welcome, this is the HRRR API. Use /docs for documentation."}


@app.get("/api/v1/hrrr/point/{output_format}/")
def point(
    request: Annotated[PointRequest, Query()],
    output_format: Literal["json", "netcdf"],
) -> bytes | dict:
    """
    Fetch HRRR data for a given request type and output format.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )


@app.get("/api/v1/hrrr/boundingbox/{output_format}/")
def boundingbox(
    request: Annotated[BBoxRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
) -> bytes | dict:
    """
    Fetch HRRR data for a given request type and output format.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )


@app.get("/api/v1/hrrr/state/{output_format}/")
def state(
    request: Annotated[StateRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
) -> bytes | dict:
    """
    Fetch HRRR data for a given request type and output format.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )
