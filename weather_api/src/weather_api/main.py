import os
import logging
from typing import Annotated, Literal
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, Depends, APIRouter

from weather_api.s3 import S3Interface
from weather_api.postgis import PostGISRasterInterface

from weather_api.api.engine import get_data
from weather_api.api.schema import PointRequest, BBoxRequest, StateRequest

from weather_api.auth.database import init_auth_db
from weather_api.auth.security import verify_api_key
from weather_api.auth.routes_admin import key_admin_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    # This runs on container startup
    init_auth_db()
    yield


app = FastAPI(
    title="HRRR Data API",
    version="1.0.0",
    docs_url="/docs",
    lifespan=lifespan
)
log_level = int(os.environ.get("LOG_LEVEL", logging.ERROR))  # log level defined in .env
logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)
s3 = S3Interface()
postgis = PostGISRasterInterface()
protected_router = APIRouter(
    prefix="/api/v1/hrrr",
    dependencies=[Depends(verify_api_key)]
)

@protected_router.get("/point/{output_format}/")
def point(
    request: Annotated[PointRequest, Query()],
    output_format: Literal["json", "netcdf"],
) -> bytes | dict:
    """
    Fetch HRRR data for a defined point and time-range in the contiguous US.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )


@protected_router.get("/boundingbox/{output_format}/")
def boundingbox(
    request: Annotated[BBoxRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
) -> bytes | dict:
    """
    Fetch HRRR data for a specific bounding box and time-range in the contiguous US.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )


@protected_router.get("/state/{output_format}/")
def state(
    request: Annotated[StateRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
) -> bytes | dict:
    """
    Fetch HRRR data for a particular State and time-range in the contiguous US.
    """
    return get_data(
        request=request, 
        postgis=postgis,
        s3=s3,
        output_format=output_format
    )

app.include_router(protected_router)

@app.get("/")
def read_root():
    return {
        "status": "public access",
        "message": "Welcome to the HRRR API. See /docs for documentation."
    }

@app.get("/health", include_in_schema=False)
def health_check():
    return {"status": "healthy"}

app.mount("/admin", key_admin_app)
