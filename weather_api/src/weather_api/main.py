import os
import queue                                                                                                                                                                                                                 
import asyncio
import hashlib
import logging
from pathlib import Path
from fastapi.security import APIKeyHeader
from fastapi.responses import FileResponse
from typing import Annotated, Literal, Callable
from fastapi import (
    FastAPI, Query, Security, HTTPException, Depends, APIRouter, Response, Request
)
from logging.handlers import RotatingFileHandler, QueueHandler, QueueListener                                                                                                                                                

from weather_api.perf import monitor
from weather_api.s3 import S3Interface
from weather_api.api.engine import get_data
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.dask import get_new_or_existing_dask_client
from weather_api.api.schema import PointRequest, BBoxRequest, StateRequest


LOG_PATH = Path(os.environ.get("LOG_PATH", "./logs"))                                                                                                                                                                        
LOG_PATH.mkdir(exist_ok=True)                             
log_level = int(os.environ.get("LOG_LEVEL", logging.ERROR))                                                                                                                                                                  
                                                        
log_formatter = logging.Formatter("%(asctime)s - %(name)s - [%(threadName)-12.12s] - %(levelname)s - %(message)s")                                                                                                           
file_handler = RotatingFileHandler(filename=LOG_PATH / "weatherapi.log", maxBytes=1e8, backupCount=5)
file_handler.setFormatter(log_formatter)                                                                                                                                                                                     
stream_handler = logging.StreamHandler()                  
stream_handler.setFormatter(log_formatter)                                                                                                                                                                                   
                                                        
log_queue = queue.SimpleQueue()
queue_listener = QueueListener(log_queue, file_handler, stream_handler, respect_handler_level=True)
                                                                                                                                                                                               
logging.root.setLevel(log_level)                                                                                                                                                                                             
logging.root.addHandler(QueueHandler(log_queue))                                                                                                                                                                            
logger = logging.getLogger(__name__)    


dask_client = get_new_or_existing_dask_client(threads_per_worker=1, memory_limit="2GB")
postgis = PostGISRasterInterface()
s3 = S3Interface()


async def lifespan(app: FastAPI):
    queue_listener.start()

    retention_months = int(os.environ.get("INDB_RETENTION_MONTHS", "0"))

    async def daily_rollover():
        while True:
            await asyncio.sleep(86400)
            if retention_months > 0:
                await asyncio.to_thread(postgis.rollover_to_outdb, retention_months)

    rollover_task = asyncio.create_task(daily_rollover())
    yield
    rollover_task.cancel()
    queue_listener.stop()
    dask_client.close()


app = FastAPI(lifespan=lifespan)

API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=True)


def verify_hashed_key(provided_key: str) -> bool:
    """
    Check if SHA-256 hash of provided key exists in "DB"
    """
    provided_hash = hashlib.sha256(provided_key.encode()).hexdigest()
    authorized_hashes = ["5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8"]
    return provided_hash in authorized_hashes


def get_api_key(api_key: str = Security(api_key_header)) -> str | None:
    """api_key is valid and returned, or raise HTTPException"""
    if verify_hashed_key(api_key):
        return api_key
    raise HTTPException(status_code=403, detail="Unauthorized: Invalid API Key")


@app.middleware("http")
async def perf_middleware(request: Request, call_next: Callable[[Request], Response]) -> Response:
    var = request.query_params.get("var", "")
    logger.info(f"begin processing {request.url=}")
    if "point" in request.url.path:
            shape_type = "point"
    elif "boundingbox" in request.url.path:
            shape_type = "boundingbox"
    elif "state" in request.url.path:
            shape_type = "state"
    else:
        shape_type = "other"

    collector = monitor.RequestPerfCollector.create(
        shape_type=shape_type,
        var=var,
    )
    request.state.perf = collector

    try:
        response = await call_next(request)
    finally:
        asyncio.create_task(asyncio.to_thread(monitor.flush_to_jsonl, collector, LOG_PATH / "perf_log.jsonl"))

    return response


protected_router = APIRouter(
    prefix="/api/v1/hrrr",
    dependencies=[Depends(get_api_key)]
)


@protected_router.get("/point/{output_format}/")
def point(
    request: Annotated[PointRequest, Query()],
    output_format: Literal["json", "netcdf"],
    http_request: Request,
) -> bytes | dict:
    """
    Fetch HRRR data for a defined point and time-range in the contiguous US.
    """
    return get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )


@protected_router.get("/boundingbox/{output_format}/")
def boundingbox(
    request: Annotated[BBoxRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
    http_request: Request,
) -> bytes | dict:
    """
    Fetch HRRR data for a specific bounding box and time-range in the contiguous US.
    """
    return get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )


@protected_router.get("/state/{output_format}/")
def state(
    request: Annotated[StateRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
    http_request: Request,
) -> bytes | dict:
    """
    Fetch HRRR data for a particular State and time-range in the contiguous US.
    """
    return get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )

app.include_router(protected_router)

@app.get("/")
def read_root():
    return {
        "status": "public access",
        "message": "Welcome to the HRRR API. See /docs for documentation."
    }

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    icon_path = Path(__file__).parent.absolute().parent.parent
    logger.info(f"{icon_path=}")
    icon_name = "favicon.ico"
    icon_filepath = icon_path / icon_name
    return FileResponse(icon_filepath)
