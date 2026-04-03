"""
jobs.py — Async batch job system for uncached API queries.

When a request requires data not yet in PostGIS, a BatchJob record is created and
the pipeline runs as a FastAPI background task. The formatted result is stored in S3
at jobs/{job_id}/{filename} and served via /api/v1/hrrr/jobs/{job_id}/result.
"""

import os
import json
import uuid
import logging
import asyncio
import concurrent.futures
import rioxarray   # noqa: F401 (required for .rio.to_raster GeoTIFF support)
import xarray as xr
from io import BytesIO
from datetime import datetime, timedelta, timezone
from typing import Literal

from dask.distributed import Client
from fastapi import Request

from weather_api.auth.database import authdb_session
from weather_api.auth.models import BatchJob
from weather_api.hrrr.data import fetch_data
from weather_api.hrrr.schema import HRRRVar
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface
from weather_api.api.engine import download_filename
from weather_api.api.schema import PointRequest, BBoxRequest, StateRequest


logger = logging.getLogger(__name__)


def build_job_response(job: BatchJob, http_request: Request) -> dict:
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


# Semaphore limiting simultaneous running batch jobs. Lazy-initialised on first use
# (must be created inside a running event loop).
_MAX_CONCURRENT_JOBS = int(os.environ.get("MAX_CONCURRENT_BATCH_JOBS", "2"))
_batch_job_semaphore: asyncio.Semaphore | None = None

# Registry of actively running tasks so they can be cancelled from a sync thread.
# Maps job_id → (Task, event loop). Populated before semaphore acquisition so that
# a job can be cancelled even while it is still waiting for a concurrency slot.
_running_tasks: dict[str, tuple[asyncio.Task, asyncio.AbstractEventLoop]] = {}


def _get_batch_semaphore() -> asyncio.Semaphore:
    global _batch_job_semaphore
    if _batch_job_semaphore is None:
        _batch_job_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_JOBS)
    return _batch_job_semaphore


# Fallback rate constants (seconds per effective missing timestamp) used when
# no job history exists for that job type.
_FALLBACK_RATE_SINGLE = 3   # ~30s per batch-of-10 (matches Semaphore(10) in upload pipeline)
_FALLBACK_RATE_ALL = 3      # same wall-clock rate; parallelism already captured in effective_n_missing
_MIN_ESTIMATE_SECONDS = 30


def count_missing_for_request(
    request: PointRequest | BBoxRequest | StateRequest,
    postgis: PostGISRasterInterface,
) -> tuple[bool, int]:
    """
    Check whether any requested (var, timestamp) pairs are absent from PostGIS.

    Returns (has_any_missing, effective_n_missing) where effective_n_missing is
    parallelism-adjusted:
    - Single-var: actual count of missing timestamps for that variable.
    - ALL: max(missing_per_var) because all vars run concurrently in a
      ThreadPoolExecutor, so wall-clock time is dominated by the slowest var.
    """
    from datetime import timedelta
    total_hours = int((request.timestamp_end - request.timestamp).total_seconds() / 3600)
    timestamps = [request.timestamp + timedelta(hours=h) for h in range(total_hours + 1)]

    if request.var == HRRRVar.ALL:
        vars_to_check = [v for v in HRRRVar if v != HRRRVar.ALL]
        missing_counts = [
            len(postgis.get_missing_timestamps(v, timestamps)) for v in vars_to_check
        ]
        has_missing = any(c > 0 for c in missing_counts)
        effective = max(missing_counts) if missing_counts else 0
    else:
        n = len(postgis.get_missing_timestamps(request.var, timestamps))
        has_missing = n > 0
        effective = n

    return has_missing, effective


def estimate_job_seconds(effective_n_missing: int, is_all_vars: bool, db) -> int:
    """
    Estimate how long a new job will take, including time spent waiting for
    already-queued jobs of the same type.

    Uses historical completion data (avg seconds per effective_n_missing unit) for
    jobs of the same type (ALL vs single-var). Falls back to a static heuristic
    when no history exists.
    """
    fallback = _FALLBACK_RATE_ALL if is_all_vars else _FALLBACK_RATE_SINGLE

    # 1. Derive avg processing rate from recent completed jobs of this type.
    recent = (
        db.query(BatchJob)
        .filter(
            BatchJob.status == "complete",
            BatchJob.is_all_vars == is_all_vars,
            BatchJob.n_missing > 0,
            BatchJob.started_at.isnot(None),
            BatchJob.completed_at.isnot(None),
        )
        .order_by(BatchJob.completed_at.desc())
        .limit(20)
        .all()
    )
    if recent:
        rates = [
            (j.completed_at - j.started_at).total_seconds() / j.n_missing
            for j in recent
        ]
        avg_rate = sum(rates) / len(rates)
    else:
        avg_rate = fallback

    # 2. Sum effective_n_missing across queued/running jobs of the same type.
    active = (
        db.query(BatchJob)
        .filter(
            BatchJob.status.in_(["pending", "processing"]),
            BatchJob.is_all_vars == is_all_vars,
            BatchJob.n_missing.isnot(None),
        )
        .all()
    )
    queued_missing = sum(j.n_missing for j in active)

    # 3. Conservative total (assumes serial execution within each job type).
    return max(_MIN_ESTIMATE_SECONDS, int((queued_missing + effective_n_missing) * avg_rate))


def create_batch_job(
    request: PointRequest | BBoxRequest | StateRequest,
    output_format: str,
    endpoint_type: str,
    api_key_id: int,
    effective_n_missing: int,
) -> BatchJob:
    """
    Persist a new BatchJob with status='pending'. Computes estimated_seconds
    using historical data and current queue depth.
    """
    is_all = request.var == HRRRVar.ALL
    session = authdb_session()
    with session() as db:
        estimated = estimate_job_seconds(effective_n_missing, is_all, db)
        job = BatchJob(
            id=str(uuid.uuid4()),
            api_key_id=api_key_id,
            status="pending",
            endpoint_type=endpoint_type,
            output_format=output_format,
            request_params=request.model_dump_json(),
            n_missing=effective_n_missing,
            is_all_vars=is_all,
            estimated_seconds=estimated,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        db.expunge(job)
    return job


def get_batch_job(job_id: str) -> BatchJob | None:
    """Fetch a BatchJob by primary key. Returns None if not found."""
    session = authdb_session()
    with session() as db:
        job = db.get(BatchJob, job_id)
        if job:
            db.expunge(job)
        return job


def _update_job(job_id: str, **kwargs) -> None:
    """Update fields on a BatchJob record."""
    session = authdb_session()
    with session() as db:
        job = db.get(BatchJob, job_id)
        if job:
            for key, value in kwargs.items():
                setattr(job, key, value)
            db.commit()


def format_result_to_bytes(
    result_da: xr.DataArray,
    output_format: Literal["json", "netcdf", "geotiff"],
) -> tuple[bytes, str]:
    """
    Convert a DataArray to raw bytes for S3 storage.
    Returns (bytes, file_extension).
    """
    match output_format:
        case "netcdf":
            return result_da.to_netcdf(), "nc"
        case "geotiff":
            buf = BytesIO()
            result_da.rio.to_raster(buf, driver="GTiff", compression="lzw")
            buf.seek(0)
            return buf.getvalue(), "tif"
        case "json":
            return json.dumps(result_da.to_dict(), default=str).encode(), "json"
        case _:
            raise ValueError(f"Unsupported output format: {output_format}")


def _fetch_da_for_job(
    request: PointRequest | BBoxRequest | StateRequest,
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    dask_client: Client,
) -> xr.DataArray | None:
    """
    Synchronous helper that fetches data (without formatting) for a batch job.
    For ALL requests, mirrors the ThreadPoolExecutor pattern in engine.py::get_data.
    Safe to call from asyncio.to_thread() since fetch_data uses asyncio.run() internally.
    """
    if request.var == HRRRVar.ALL:
        all_vars = [v for v in HRRRVar if v != HRRRVar.ALL]
        var_das: dict[HRRRVar, xr.DataArray] = {}

        def _fetch_var(var: HRRRVar) -> xr.DataArray | None:
            thread_s3 = S3Interface()
            return fetch_data(
                var=var,
                shape=request.shape(),
                export_epsg=request.epsg,
                start_timestamp=request.timestamp,
                end_timestamp=request.timestamp_end,
                postgis=postgis,
                s3=thread_s3,
                dask_client=dask_client,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(all_vars)) as executor:
            futures = {executor.submit(_fetch_var, var): var for var in all_vars}
            for future in concurrent.futures.as_completed(futures):
                var = futures[future]
                var_das[var] = future.result()

        attrs = {"hrrr_vars": json.dumps({k.value: v.attrs for k, v in var_das.items()})}
        result_da = (
            xr.concat(var_das.values(), dim=[k.value for k in var_das.keys()])
            .rename({"concat_dim": "HRRRVar"})
            .rename("ALL")
        )
        result_da.attrs = attrs
        return result_da

    else:
        return fetch_data(
            var=request.var,
            shape=request.shape(),
            export_epsg=request.epsg,
            start_timestamp=request.timestamp,
            end_timestamp=request.timestamp_end,
            postgis=postgis,
            s3=s3,
            dask_client=dask_client,
        )


async def run_batch_job(
    job_id: str,
    request: PointRequest | BBoxRequest | StateRequest,
    output_format: str,
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    dask_client: Client,
) -> None:
    """
    Background task: fetch data, format it, upload to S3, update job status.

    Acquires a global semaphore (MAX_CONCURRENT_BATCH_JOBS) before starting work so that
    resource usage (threads, DB connections, memory) stays bounded when multiple jobs queue
    up. Jobs wait with status='pending' until a slot is available.

    Uses asyncio.to_thread() so that fetch_data's internal asyncio.run() call
    runs safely in a thread with no existing event loop.

    Cancellation: registered in _running_tasks before semaphore acquisition so that
    cancel_batch_job() can call loop.call_soon_threadsafe(task.cancel) at any point.
    CancelledError is caught explicitly (it is BaseException, not Exception) and the
    job status is updated to 'cancelled'. The underlying thread continues until its
    current operation finishes, but its result is discarded.
    """
    _running_tasks[job_id] = (asyncio.current_task(), asyncio.get_running_loop())
    try:
        async with _get_batch_semaphore():
            # Re-check: job may have been cancelled while waiting for the semaphore
            current = get_batch_job(job_id)
            if current and current.status == "cancelled":
                logger.info(f"batch job {job_id} was cancelled while pending — skipping")
                return
            _update_job(job_id, status="processing", started_at=datetime.now(timezone.utc))
            try:
                result_da = await asyncio.to_thread(_fetch_da_for_job, request, postgis, s3, dask_client)

                if result_da is None:
                    _update_job(
                        job_id,
                        status="error",
                        error_message="No data available for the requested parameters",
                    )
                    return

                result_bytes, ext = format_result_to_bytes(result_da, output_format)
                filename = download_filename(request=request, output_format=output_format)
                key = f"jobs/{job_id}/{filename}"
                s3.s3_client.put_object(Bucket=s3.bucket, Key=key, Body=result_bytes)

                _update_job(
                    job_id,
                    status="complete",
                    completed_at=datetime.now(timezone.utc),
                    result_s3_key=key,
                )
                logger.info(f"batch job {job_id} complete: {key}")

            except asyncio.CancelledError:
                logger.info(f"batch job {job_id} cancelled while processing")
                _update_job(job_id, status="cancelled", error_message="Cancelled by admin")
                raise
            except Exception as e:
                logger.error(f"batch job {job_id} failed: {e}", exc_info=True)
                _update_job(job_id, status="error", error_message=str(e))

    except asyncio.CancelledError:
        # Cancelled while waiting for the semaphore (job was still pending).
        current = get_batch_job(job_id)
        if current and current.status not in ("cancelled", "error", "complete"):
            _update_job(job_id, status="cancelled", error_message="Cancelled by admin")
        raise
    finally:
        _running_tasks.pop(job_id, None)
