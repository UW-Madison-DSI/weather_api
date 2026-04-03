import asyncio
import logging
import os
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse

from weather_api.api.routes import protected_router
from weather_api.auth.routes_admin import key_admin_app
from weather_api.dependencies import dask_client, postgis, s3
from weather_api.lifespan import make_lifespan
from weather_api.logging_setup import configure_logging
from weather_api.perf import monitor

LOG_PATH = Path(os.environ.get("LOG_PATH", "./logs"))
LOG_PATH.mkdir(exist_ok=True)

queue_listener = configure_logging(LOG_PATH)
logger = logging.getLogger(__name__)

_MAX_RANGE_DAYS = int(os.environ.get("MAX_TIME_RANGE_DAYS", "31"))

_API_DESCRIPTION = (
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
)

app = FastAPI(
    title="HRRR Data API",
    version="1.0.0",
    docs_url="/docs",
    lifespan=make_lifespan(postgis, dask_client, s3, queue_listener),
    description=_API_DESCRIPTION,
)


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

    collector = monitor.RequestPerfCollector.create(shape_type=shape_type, var=var)
    request.state.perf = collector

    try:
        response = await call_next(request)
    finally:
        asyncio.create_task(
            asyncio.to_thread(monitor.flush_to_jsonl, collector, LOG_PATH / "perf_log.jsonl")
        )

    return response


app.include_router(protected_router)
app.mount("/admin", key_admin_app)


@app.get("/")
def read_root():
    return {
        "status": "public access",
        "message": "Welcome to the HRRR API. See /docs for documentation.",
    }


@app.get("/health", include_in_schema=False)
def health_check():
    return {"status": "healthy"}


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    icon_path = Path(__file__).parent.absolute().parent.parent
    logger.info(f"{icon_path=}")
    icon_filepath = icon_path / "favicon.ico"
    return FileResponse(icon_filepath)
