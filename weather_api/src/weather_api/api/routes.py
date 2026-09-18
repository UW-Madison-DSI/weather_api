"""The data/job HTTP endpoints and the synchronous-vs-async (200/202) dispatch."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from weather_api.api.engine import get_data
from weather_api.api.schema import BBoxRequest, JobResponse, PointRequest, StateRequest
from weather_api.auth.models import APIKey
from weather_api.auth.security import verify_api_key
from weather_api.auth.usage import record_usage
from weather_api.dependencies import dask_client, postgis, s3
from weather_api.jobs import (
    build_job_response,
    count_missing_for_request,
    create_batch_job,
    get_batch_job,
    run_batch_job,
)

logger = logging.getLogger(__name__)

_ASYNC_202_DESCRIPTION = (
    "**Async batch job created.** "
    "The requested time range includes timestamps not yet cached in the database. "
    "A background job has been queued to fetch and process the data. "
    "Poll the `status_url` until `status` is `complete`, then download the result from `download_url`. "
    "Job status values: `pending` → `processing` → `complete` | `error`."
)

protected_router = APIRouter(prefix="/api/v1/hrrr", dependencies=[Depends(verify_api_key)])


def _handle_data_request(
    request: PointRequest | BBoxRequest | StateRequest,
    endpoint_type: str,
    output_format: str,
    http_request: Request,
    background_tasks: BackgroundTasks,
    api_key_record: APIKey,
) -> bytes | dict:
    has_missing, n_missing = count_missing_for_request(request, postgis)
    if has_missing:
        job = create_batch_job(request, output_format, endpoint_type, api_key_record.id, n_missing)
        background_tasks.add_task(
            run_batch_job, job.id, request, output_format, postgis, s3, dask_client
        )
        return JSONResponse(status_code=202, content=build_job_response(job, http_request))
    result, byte_count = get_data(
        request=request,
        postgis=postgis,
        s3=s3,
        output_format=output_format,
        dask_client=dask_client,
        perf_collector=http_request.state.perf,
    )
    background_tasks.add_task(
        record_usage, api_key_record.id, endpoint_type, output_format, byte_count
    )
    return result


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
    """
    Fetch HRRR data for a defined point and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete.
    """
    return _handle_data_request(
        request, "point", output_format, http_request, background_tasks, api_key_record
    )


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
    """
    Fetch HRRR data for a specific bounding box and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete.
    """
    return _handle_data_request(
        request, "boundingbox", output_format, http_request, background_tasks, api_key_record
    )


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
    """
    Fetch HRRR data for a particular State and time-range in the contiguous US.

    Returns **200 OK** with inline data when all requested timestamps are cached in the database.

    Returns **202 Accepted** (see response schema below) when any timestamps are missing from
    the cache. A background job will fetch the data from the HRRRZarr archive. Poll `status_url`
    and download from `download_url` once complete.
    """
    return _handle_data_request(
        request, "state", output_format, http_request, background_tasks, api_key_record
    )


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
    return build_job_response(job, http_request)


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
