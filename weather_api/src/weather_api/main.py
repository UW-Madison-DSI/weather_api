import os
import queue                                                                                                                                                                                                                 
import asyncio
import logging
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from fastapi.security import APIKeyHeader
from fastapi.responses import FileResponse, JSONResponse
from typing import Annotated, Literal, Callable
from fastapi import (
    FastAPI, Query, Depends, APIRouter, Response, Request, BackgroundTasks, HTTPException
)
from logging.handlers import RotatingFileHandler, QueueHandler, QueueListener                                                                                                                                                

from weather_api.perf import monitor
from weather_api.s3 import S3Interface
from weather_api.api.engine import get_data
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.dask import get_new_or_existing_dask_client
from weather_api.api.schema import PointRequest, BBoxRequest, StateRequest

from pydantic import BaseModel as PydanticBaseModel

from weather_api.cache import cache_range
from weather_api.auth.database import init_auth_db
from weather_api.auth.models import APIKey, BatchJob
from weather_api.auth.security import verify_api_key
from weather_api.auth.routes_admin import key_admin_app
from weather_api.auth.usage import record_usage
from weather_api.jobs import (
    count_missing_for_request,
    create_batch_job,
    get_batch_job,
    run_batch_job,
)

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

logging.basicConfig(
    level=log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


_MAX_RANGE_DAYS = int(os.environ.get("MAX_TIME_RANGE_DAYS", "31"))

_ASYNC_202_DESCRIPTION = (
    "**Async batch job created.** "
    "The requested time range includes timestamps not yet cached in the database. "
    "A background job has been queued to fetch and process the data. "
    "Poll the `status_url` until `status` is `complete`, then download the result from `download_url`. "
    "Job status values: `pending` → `processing` → `complete` | `error`."
)


class JobResponse(PydanticBaseModel):
    """Returned with HTTP 202 when data must be fetched from the archive."""
    job_id: str
    status: str
    created_at: str
    estimated_seconds: int | None = None
    estimated_ready_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    status_url: str
    download_url: str
    error_message: str | None = None


dask_client = get_new_or_existing_dask_client(threads_per_worker=1, memory_limit="2GB")
postgis = PostGISRasterInterface()
s3 = S3Interface()


async def lifespan(app: FastAPI):
    queue_listener.start()

    init_auth_db()

    retention_months = int(os.environ.get("INDB_RETENTION_MONTHS", "0"))
    async def daily_rollover():
        while True:
            await asyncio.sleep(86400)
            if retention_months > 0:
                await asyncio.to_thread(postgis.rollover_to_outdb, retention_months)

    fetch_delay_minutes = int(os.environ.get("HRRR_FETCH_DELAY_MINUTES", "10"))
    lookback_hours = int(os.environ.get("HRRR_LOOKBACK_HOURS", "3"))

    async def hourly_cache_refresh():
        while True:
            now = datetime.now(timezone.utc)
            next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
            wake_at = next_hour + timedelta(minutes=fetch_delay_minutes)
            await asyncio.sleep((wake_at - now).total_seconds())
            target = next_hour - timedelta(hours=1)
            lookback_start = target - timedelta(hours=lookback_hours - 1)
            logger.info(f"hourly_cache_refresh: fetching {lookback_start.isoformat()} → {target.isoformat()} ({lookback_hours}h window)")
            try:
                await asyncio.to_thread(
                    cache_range,
                    start=lookback_start,
                    end=target,
                    postgis=postgis,
                    dask_client=dask_client,
                    retention_months=retention_months,
                )
            except Exception as e:
                logger.error(f"hourly_cache_refresh: {target.isoformat()} failed: {e}")

    rollover_task = asyncio.create_task(daily_rollover())
    hourly_task = asyncio.create_task(hourly_cache_refresh())
    yield
    rollover_task.cancel()
    hourly_task.cancel()
    queue_listener.stop()
    dask_client.close()


app = FastAPI(
    title="HRRR Data API",
    version="1.0.0",
    docs_url="/docs",
    lifespan=lifespan,
    description=(
        "API for accessing HRRR (High-Resolution Rapid Refresh) weather model data "
        "for the contiguous United States.\n\n"
        "## Async Batch Jobs\n\n"
        "Data routes (`/point/`, `/boundingbox/`, `/state/`) operate in two modes:\n\n"
        "- **200 OK** — all requested timestamps are cached in PostGIS. Data is returned inline.\n"
        "- **202 Accepted** — one or more timestamps are missing from the cache. "
        "A batch job is queued to fetch the data from the HRRRZarr archive. "
        "The response body contains `job_id`, `status_url`, `download_url`, and `estimated_seconds`.\n\n"
        "### Polling a job\n\n"
        "```\nGET /api/v1/hrrr/jobs/{job_id}          # poll status\n"
        "GET /api/v1/hrrr/jobs/{job_id}/result   # download result when status == complete\n```\n\n"
        "Job status values: `pending` → `processing` → `complete` | `error`\n\n"
        "## Consuming Batch Job Results\n\n"
        "The download URL returns raw bytes (`Content-Disposition: attachment`). "
        "Load the result as an `xarray.DataArray` based on the format requested:\n\n"
        "### NetCDF (recommended)\n\n"
        "```python\n"
        "import httpx, xarray as xr\n"
        "from io import BytesIO\n\n"
        "r = httpx.get(download_url, headers={'X-API-Key': 'wx_...'})\n"
        "r.raise_for_status()\n"
        "ds = xr.open_dataset(BytesIO(r.content), engine='scipy')  # or engine='netcdf4'\n"
        "da = ds.to_array().squeeze('variable')\n"
        "```\n\n"
        "### GeoTIFF\n\n"
        "NB: GeoTIFFs will have time represented by band. The value of band is an incrementing integer starting at 1, not timestamp values.\n\n"
        "`rioxarray` requires a file path (not a buffer) — write to a temp file first:\n\n"
        "```python\n"
        "import httpx, rioxarray, tempfile, os\n\n"
        "r = httpx.get(download_url, headers={'X-API-Key': 'wx_...'})\n"
        "r.raise_for_status()\n"
        "with tempfile.NamedTemporaryFile(suffix='.tif', delete=False) as f:\n"
        "    f.write(r.content)\n"
        "    tmp = f.name\n"
        "da = rioxarray.open_rasterio(tmp)\n"
        "os.unlink(tmp)\n"
        "```\n\n"
        "### JSON (point endpoint only)\n\n"
        "```python\n"
        "import httpx, xarray as xr\n\n"
        "r = httpx.get(download_url, headers={'X-API-Key': 'wx_...'})\n"
        "r.raise_for_status()\n"
        "da = xr.DataArray.from_dict(r.json())\n"
        "# Timestamps arrive as strings — convert if needed:\n"
        "# da['time'] = da['time'].astype('datetime64[ns]')\n"
        "```\n\n"
        "## Time Range Limit\n\n"
        f"All requests are limited to a maximum of **{_MAX_RANGE_DAYS} days** per request "
    ),
)

API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=True)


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


def _job_response(job: BatchJob, http_request: Request) -> dict:
    """Build the JSON body for a 202 Accepted or job status response."""
    data: dict = {
        "job_id": job.id,
        "status": job.status,
        "created_at": job.created_at.isoformat(),
        "estimated_seconds": job.estimated_seconds,
        "status_url": str(http_request.url_for("job_status", job_id=job.id)),
        "download_url": str(http_request.url_for("job_result", job_id=job.id)),
    }
    if job.estimated_seconds:
        data["estimated_ready_at"] = (
            job.created_at + timedelta(seconds=job.estimated_seconds)
        ).isoformat()
    if job.started_at:
        data["started_at"] = job.started_at.isoformat()
    if job.completed_at:
        data["completed_at"] = job.completed_at.isoformat()
    if job.error_message:
        data["error_message"] = job.error_message
    return data


protected_router = APIRouter(
    prefix="/api/v1/hrrr",
    dependencies=[Depends(verify_api_key)]
)

@protected_router.get(
    "/point/{output_format}/",
    responses={202: {"model": JobResponse, "description": _ASYNC_202_DESCRIPTION}},
)
def point(
    request: Annotated[PointRequest, Query()],
    output_format: Literal["json", "netcdf"],
    http_request: Request,
    background_tasks: BackgroundTasks,
    api_key_record: APIKey = Depends(verify_api_key),
) -> bytes | dict:
    f"""
    Fetch HRRR data for a defined point and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete. Maximum time range: **{_MAX_RANGE_DAYS} days**
    (set `MAX_TIME_RANGE_DAYS` env var to change).
    """
    has_missing, effective_n_missing = count_missing_for_request(request, postgis)
    if has_missing:
        job = create_batch_job(request, output_format, "point", api_key_record.id, effective_n_missing)
        background_tasks.add_task(run_batch_job, job.id, request, output_format, postgis, s3, dask_client)
        return JSONResponse(status_code=202, content=_job_response(job, http_request))
    result, byte_count = get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )
    background_tasks.add_task(record_usage, api_key_record.id, "point", output_format, byte_count)
    return result


@protected_router.get(
    "/boundingbox/{output_format}/",
    responses={202: {"model": JobResponse, "description": _ASYNC_202_DESCRIPTION}},
)
def boundingbox(
    request: Annotated[BBoxRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
    http_request: Request,
    background_tasks: BackgroundTasks,
    api_key_record: APIKey = Depends(verify_api_key),
) -> bytes | dict:
    f"""
    Fetch HRRR data for a specific bounding box and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete. Maximum time range: **{_MAX_RANGE_DAYS} days**
    (set `MAX_TIME_RANGE_DAYS` env var to change).
    """
    has_missing, effective_n_missing = count_missing_for_request(request, postgis)
    if has_missing:
        job = create_batch_job(request, output_format, "boundingbox", api_key_record.id, effective_n_missing)
        background_tasks.add_task(run_batch_job, job.id, request, output_format, postgis, s3, dask_client)
        return JSONResponse(status_code=202, content=_job_response(job, http_request))
    result, byte_count = get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )
    background_tasks.add_task(record_usage, api_key_record.id, "boundingbox", output_format, byte_count)
    return result


@protected_router.get(
    "/state/{output_format}/",
    responses={202: {"model": JobResponse, "description": _ASYNC_202_DESCRIPTION}},
)
def state(
    request: Annotated[StateRequest, Query()],
    output_format: Literal["netcdf", "geotiff"],
    http_request: Request,
    background_tasks: BackgroundTasks,
    api_key_record: APIKey = Depends(verify_api_key),
) -> bytes | dict:
    f"""
    Fetch HRRR data for a particular State and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete. Maximum time range: **{_MAX_RANGE_DAYS} days**
    (set `MAX_TIME_RANGE_DAYS` env var to change).
    """
    has_missing, effective_n_missing = count_missing_for_request(request, postgis)
    if has_missing:
        job = create_batch_job(request, output_format, "state", api_key_record.id, effective_n_missing)
        background_tasks.add_task(run_batch_job, job.id, request, output_format, postgis, s3, dask_client)
        return JSONResponse(status_code=202, content=_job_response(job, http_request))
    result, byte_count = get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )
    background_tasks.add_task(record_usage, api_key_record.id, "state", output_format, byte_count)
    return result


@protected_router.get("/jobs/{job_id}", name="job_status")
def job_status(
    job_id: str,
    http_request: Request,
    api_key_record: APIKey = Depends(verify_api_key),
) -> dict:
    """Poll the status of a batch job. Only accessible to the key that created it."""
    job = get_batch_job(job_id)
    if not job or job.api_key_id != api_key_record.id:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_response(job, http_request)


@protected_router.get("/jobs/{job_id}/result", name="job_result")
def job_result(
    job_id: str,
    background_tasks: BackgroundTasks,
    api_key_record: APIKey = Depends(verify_api_key),
) -> Response:
    """Download the result of a completed batch job."""
    job = get_batch_job(job_id)
    if not job or job.api_key_id != api_key_record.id:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "complete":
        raise HTTPException(status_code=404, detail=f"Job not ready (status: {job.status})")
    data = s3.s3_client.get_object(Bucket=s3.bucket, Key=job.result_s3_key)["Body"].read()
    background_tasks.add_task(
        record_usage,
        api_key_record.id,
        job.endpoint_type,
        job.output_format,
        len(data),
    )
    ext = job.result_s3_key.rsplit(".", 1)[-1]
    content_type = "application/json" if ext == "json" else "application/octet-stream"
    filename = job.result_s3_key.rsplit("/", 1)[-1]
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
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

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    icon_path = Path(__file__).parent.absolute().parent.parent
    logger.info(f"{icon_path=}")
    icon_name = "favicon.ico"
    icon_filepath = icon_path / icon_name
    return FileResponse(icon_filepath)
