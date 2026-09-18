"""Unit tests for weather_api.jobs.

Phase 1 (this section): pure functions — build_job_response, count_missing_for_request,
format_result_to_bytes. DB-backed functions (estimate/create/get/update/run_batch_job)
are covered in the SQLite section below.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import rioxarray  # noqa: F401  (registers the .rio accessor)
import xarray as xr
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

import weather_api.auth.database as _authdb
import weather_api.jobs as _jobs
from weather_api.auth.database import authdb_session
from weather_api.auth.models import BatchJob, Base
from weather_api.hrrr.schema import HRRRVar
from weather_api.jobs import (
    _update_job,
    build_job_response,
    count_missing_for_request,
    create_batch_job,
    estimate_job_seconds,
    format_result_to_bytes,
    get_batch_job,
    run_batch_job,
)


def _http_request():
    req = MagicMock()
    req.url_for.side_effect = lambda name, job_id: f"http://test/{name}?job_id={job_id}"
    return req


def _spatial_da_with_crs():
    times = np.array(["2024-06-01T12:00"], dtype="datetime64[ns]")
    da = xr.DataArray(
        data=np.zeros((1, 4, 4), dtype="float32"),
        coords={"time": times, "y": np.linspace(44.0, 40.0, 4), "x": np.linspace(-91.0, -87.0, 4)},
        dims=["time", "y", "x"],
        name="TMP",
        attrs={"units": "K"},
    )
    return da.rio.write_crs("EPSG:4326")


def _point_da():
    times = np.array(["2024-06-01T12:00", "2024-06-01T13:00"], dtype="datetime64[ns]")
    return xr.DataArray(
        data=[273.0, 274.0], coords={"time": times}, dims=["time"], name="TMP", attrs={"units": "K"}
    )


class TestBuildJobResponse:
    def _job(self, **overrides):
        base = dict(
            id="job-abc",
            status="pending",
            created_at=datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC),
            estimated_seconds=30,
            started_at=None,
            completed_at=None,
            error_message=None,
        )
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_pending_shape(self):
        data = build_job_response(self._job(), _http_request())
        assert data["job_id"] == "job-abc"
        assert data["status"] == "pending"
        assert data["created_at"] == "2026-01-01T12:00:00+00:00"
        assert "job-abc" in data["status_url"] and "job-abc" in data["download_url"]
        assert data["estimated_ready_at"] == "2026-01-01T12:00:30+00:00"
        # Not present while pending
        assert "started_at" not in data and "completed_at" not in data
        assert "error_message" not in data

    def test_complete_includes_timestamps(self):
        job = self._job(
            status="complete",
            started_at=datetime(2026, 1, 1, 12, 0, 5, tzinfo=UTC),
            completed_at=datetime(2026, 1, 1, 12, 0, 20, tzinfo=UTC),
        )
        data = build_job_response(job, _http_request())
        assert data["started_at"] == "2026-01-01T12:00:05+00:00"
        assert data["completed_at"] == "2026-01-01T12:00:20+00:00"

    def test_error_includes_message(self):
        data = build_job_response(self._job(status="error", error_message="boom"), _http_request())
        assert data["error_message"] == "boom"

    def test_no_estimate_omits_ready_at(self):
        data = build_job_response(self._job(estimated_seconds=None), _http_request())
        assert "estimated_ready_at" not in data


class TestCountMissingForRequest:
    def _req(self, var):
        return SimpleNamespace(
            var=var,
            timestamp=datetime(2025, 7, 1, 0, tzinfo=UTC),
            timestamp_end=datetime(2025, 7, 1, 2, tzinfo=UTC),  # 3 hourly timestamps
        )

    def test_single_var_missing(self):
        postgis = MagicMock()
        postgis.get_missing_timestamps.return_value = [object(), object()]
        has_missing, effective = count_missing_for_request(self._req(HRRRVar.TMP), postgis)
        assert has_missing is True and effective == 2

    def test_single_var_none_missing(self):
        postgis = MagicMock()
        postgis.get_missing_timestamps.return_value = []
        assert count_missing_for_request(self._req(HRRRVar.TMP), postgis) == (False, 0)

    def test_all_uses_max_across_vars(self):
        postgis = MagicMock()
        # Different missing counts per var; effective should be the max (slowest var).
        postgis.get_missing_timestamps.side_effect = [[1], [1, 2, 3], []] + [[] for _ in range(20)]
        has_missing, effective = count_missing_for_request(self._req(HRRRVar.ALL), postgis)
        assert has_missing is True and effective == 3


class TestFormatResultToBytes:
    def test_netcdf(self):
        data, ext = format_result_to_bytes(_point_da(), "netcdf")
        assert ext == "nc" and isinstance(data, bytes) and len(data) > 0

    def test_json(self):
        data, ext = format_result_to_bytes(_point_da(), "json")
        assert ext == "json"
        assert json.loads(data)["name"] == "TMP"

    def test_geotiff_is_real_tiff(self):
        data, ext = format_result_to_bytes(_spatial_da_with_crs(), "geotiff")
        assert ext == "tif"
        assert data[:4] in (b"II*\x00", b"MM\x00*")

    def test_unsupported_raises(self):
        with pytest.raises(ValueError):
            format_result_to_bytes(_point_da(), "csv")


# ---------------------------------------------------------------------------
# DB-backed jobs (in-memory SQLite; authdb_session redirected to it)
# ---------------------------------------------------------------------------


@pytest.fixture
def sqlite_authdb(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(_authdb, "_engine", engine)
    monkeypatch.setattr(_jobs, "_batch_job_semaphore", None)
    _jobs._running_tasks.clear()
    yield engine
    _jobs._running_tasks.clear()


def _request(var=HRRRVar.TMP):
    return SimpleNamespace(
        var=var,
        timestamp=datetime(2025, 7, 1, 0, tzinfo=UTC),
        timestamp_end=datetime(2025, 7, 1, 2, tzinfo=UTC),
        model_dump_json=lambda: "{}",
    )


def _insert_job(db, *, status, is_all=False, n_missing=1, started=None, completed=None):
    job = BatchJob(
        id=str(uuid.uuid4()),
        api_key_id=1,
        status=status,
        endpoint_type="point",
        output_format="json",
        request_params="{}",
        n_missing=n_missing,
        is_all_vars=is_all,
        started_at=started,
        completed_at=completed,
    )
    db.add(job)
    db.commit()
    return job


class TestEstimateJobSeconds:
    def test_fallback_when_no_history(self, sqlite_authdb):
        with authdb_session()() as db:
            assert estimate_job_seconds(1, is_all_vars=False, db=db) == 30  # max(30, 1*3)

    def test_uses_recent_completion_rate(self, sqlite_authdb):
        t0 = datetime(2025, 7, 1, 0, tzinfo=UTC)
        with authdb_session()() as db:
            _insert_job(
                db, status="complete", n_missing=10, started=t0, completed=t0 + timedelta(seconds=100)
            )  # 10 s/unit
            assert estimate_job_seconds(5, is_all_vars=False, db=db) == 50  # max(30, 5*10)

    def test_includes_queued_work(self, sqlite_authdb):
        with authdb_session()() as db:
            _insert_job(db, status="pending", n_missing=10)  # queued; fallback rate 3
            assert estimate_job_seconds(5, is_all_vars=False, db=db) == 45  # max(30, (10+5)*3)


class TestCreateGetUpdate:
    def test_create_and_get(self, sqlite_authdb):
        job = create_batch_job(_request(), "json", "point", api_key_id=1, effective_n_missing=2)
        assert job.status == "pending" and job.n_missing == 2 and job.is_all_vars is False
        assert job.estimated_seconds >= 30
        assert get_batch_job(job.id).id == job.id

    def test_get_unknown_returns_none(self, sqlite_authdb):
        assert get_batch_job("does-not-exist") is None

    def test_update_job(self, sqlite_authdb):
        job = create_batch_job(_request(), "json", "point", api_key_id=1, effective_n_missing=1)
        _update_job(job.id, status="processing")
        assert get_batch_job(job.id).status == "processing"


class TestRunBatchJob:
    def test_success(self, sqlite_authdb, monkeypatch):
        job = create_batch_job(_request(), "json", "point", api_key_id=1, effective_n_missing=1)
        monkeypatch.setattr(_jobs, "_fetch_da_for_job", lambda *a, **k: _point_da())
        monkeypatch.setattr(_jobs, "download_filename", lambda **k: "r.json")
        s3 = MagicMock()

        asyncio.run(run_batch_job(job.id, _request(), "json", MagicMock(), s3, MagicMock()))

        done = get_batch_job(job.id)
        assert done.status == "complete"
        assert done.result_s3_key == f"jobs/{job.id}/r.json"
        s3.s3_client.put_object.assert_called_once()

    def test_no_data_sets_error(self, sqlite_authdb, monkeypatch):
        job = create_batch_job(_request(), "json", "point", api_key_id=1, effective_n_missing=1)
        monkeypatch.setattr(_jobs, "_fetch_da_for_job", lambda *a, **k: None)
        s3 = MagicMock()

        asyncio.run(run_batch_job(job.id, _request(), "json", MagicMock(), s3, MagicMock()))

        done = get_batch_job(job.id)
        assert done.status == "error" and done.error_message
        s3.s3_client.put_object.assert_not_called()

    def test_cancelled_while_pending_skips(self, sqlite_authdb, monkeypatch):
        job = create_batch_job(_request(), "json", "point", api_key_id=1, effective_n_missing=1)
        _update_job(job.id, status="cancelled")
        fetch = MagicMock()
        monkeypatch.setattr(_jobs, "_fetch_da_for_job", fetch)
        s3 = MagicMock()

        asyncio.run(run_batch_job(job.id, _request(), "json", MagicMock(), s3, MagicMock()))

        assert get_batch_job(job.id).status == "cancelled"
        fetch.assert_not_called()
        s3.s3_client.put_object.assert_not_called()
