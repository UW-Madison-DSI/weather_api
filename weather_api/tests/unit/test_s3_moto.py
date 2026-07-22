"""S3Interface tests against an in-process S3 (moto). No real network, no container.

moto's `mock_aws` patches botocore before any socket is opened, so the client's
hard-coded `https://` endpoint never actually connects.
"""

from datetime import UTC, datetime

import numpy as np
import pytest
import rioxarray  # noqa: F401  (registers the .rio accessor)
import xarray as xr
from moto import mock_aws

from weather_api.cache import _s3_file_exists
from weather_api.hrrr.schema import HRRRVar
from weather_api.s3 import S3Interface

BUCKET = "test-bucket"
TS = datetime(2025, 7, 1, 0, tzinfo=UTC)


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    # Tell moto to also intercept the client's custom (non-AWS) endpoint.
    monkeypatch.setenv("MOTO_S3_CUSTOM_ENDPOINTS", "https://test")
    with mock_aws():
        iface = S3Interface(
            s3_access_key="test",
            s3_secret="test",
            s3_endpoint_url="https://test",
            s3_bucket_name=BUCKET,
        )
        iface.s3_client.create_bucket(Bucket=BUCKET)
        yield iface


def _dataset(n=128):
    da = xr.DataArray(
        np.zeros((n, n), dtype="float32"),
        coords={"y": np.linspace(44.0, 40.0, n), "x": np.linspace(-91.0, -87.0, n)},
        dims=["y", "x"],
        name="TMP",
    )
    return da.to_dataset().rio.write_crs("EPSG:4326")


def test_buckets(s3):
    assert s3.buckets() == [BUCKET]


def test_list_objects_empty_then_populated(s3):
    assert s3.list_objects() == []
    s3.s3_client.put_object(Bucket=BUCKET, Key="a/b.tif", Body=b"x")
    assert s3.list_objects() == ["a/b.tif"]


def test_list_objects_prefix_filter(s3):
    s3.s3_client.put_object(Bucket=BUCKET, Key="jobs/1/r.json", Body=b"x")
    s3.s3_client.put_object(Bucket=BUCKET, Key="2025/07/01/00/TMP_2025070100.tif", Body=b"y")
    assert s3.list_objects(prefix="jobs/") == ["jobs/1/r.json"]


def test_put_get_roundtrip_jobs_pattern(s3):
    # Mirrors run_batch_job's put_object and job_result's get_object.
    key = "jobs/abc/result.json"
    s3.s3_client.put_object(Bucket=s3.bucket, Key=key, Body=b'{"ok": true}')
    body = s3.s3_client.get_object(Bucket=s3.bucket, Key=key)["Body"].read()
    assert body == b'{"ok": true}'


def test_cache_s3_file_exists(s3):
    key = "2025/07/01/00/TMP_2025070100.tif"
    assert _s3_file_exists(s3, key) is False
    s3.s3_client.put_object(Bucket=BUCKET, Key=key, Body=b"x")
    assert _s3_file_exists(s3, key) is True


def test_upload_download_roundtrip(s3):
    key = s3.upload(ds=_dataset(), var=HRRRVar.TMP, timestamp=TS, full_url=False)
    assert key.endswith("TMP_2025070100.tif")
    da = s3.download(HRRRVar.TMP, TS)
    assert da is not None
    assert da.rio.crs is not None


def test_download_missing_returns_none(s3):
    assert s3.download(HRRRVar.TMP, datetime(2020, 1, 1, 0, tzinfo=UTC)) is None
