"""
Unit tests for weather_api.s3 — S3 utility functions.

Only pure functions and env-var-driven helpers are tested here.
Methods that require a real boto3 client are left to integration tests.
"""
import os
import pytest
import numpy as np
import xarray as xr
from pathlib import Path
from datetime import datetime, timezone

from weather_api.s3 import (
    s3_object_name,
    s3_object_name_from_filename,
    full_s3_url,
    sanitize_data_for_serialization,
)
from weather_api.hrrr.schema import HRRRVar


# ---------------------------------------------------------------------------
# s3_object_name
# ---------------------------------------------------------------------------

class TestS3ObjectName:
    def test_basic_format(self):
        ts = datetime(2024, 6, 1, 12)
        name = s3_object_name(HRRRVar.TMP, ts)
        assert name == "2024/06/01/12/TMP_2024060112.tif"

    def test_zero_padded_month(self):
        ts = datetime(2024, 1, 15, 9)
        name = s3_object_name(HRRRVar.TMP, ts)
        assert name.startswith("2024/01/15/09/")

    def test_zero_padded_day(self):
        ts = datetime(2024, 6, 5, 0)
        name = s3_object_name(HRRRVar.TMP, ts)
        assert "/05/" in name

    def test_zero_padded_hour(self):
        ts = datetime(2024, 6, 1, 3)
        name = s3_object_name(HRRRVar.TMP, ts)
        assert "/03/" in name

    def test_ends_with_tif(self):
        ts = datetime(2024, 6, 1, 12)
        assert s3_object_name(HRRRVar.TMP, ts).endswith(".tif")

    @pytest.mark.parametrize("var", [v for v in HRRRVar if v != HRRRVar.ALL])
    def test_var_name_in_filename(self, var):
        ts = datetime(2024, 6, 1, 12)
        name = s3_object_name(var, ts)
        assert var.value in name

    def test_midnight_hour(self):
        ts = datetime(2024, 6, 1, 0)
        name = s3_object_name(HRRRVar.TMP, ts)
        assert "/00/" in name
        assert name.endswith("TMP_2024060100.tif")


# ---------------------------------------------------------------------------
# s3_object_name_from_filename (with explicit timestamp)
# ---------------------------------------------------------------------------

class TestS3ObjectNameFromFilename:
    """Covers both the explicit-timestamp path and the filename-inference path.

    The filename-inference branch (no timestamp) is what rollover_to_outdb uses;
    it previously crashed on a {:02d}-on-string format bug.
    """

    def test_inferred_from_filename_no_timestamp(self):
        # rollover_to_outdb calls this with no timestamp; must not crash and must
        # match the explicit-timestamp key for the same filename.
        path = Path("TMP_2024060112.tif")
        assert s3_object_name_from_filename(path) == "2024/06/01/12/TMP_2024060112.tif"

    def test_inferred_matches_explicit_timestamp(self):
        path = Path("PRES_2025070100.tif")
        ts = datetime(2025, 7, 1, 0)
        assert s3_object_name_from_filename(path) == s3_object_name_from_filename(
            path, timestamp=ts
        )

    def test_explicit_timestamp_format(self):
        path = Path("TMP_2024060112.tif")
        ts = datetime(2024, 6, 1, 12)
        name = s3_object_name_from_filename(path, timestamp=ts)
        assert name == "2024/06/01/12/TMP_2024060112.tif"

    def test_explicit_var_overrides_filename_stem(self):
        path = Path("TMP_2024060112.tif")
        ts = datetime(2024, 6, 1, 12)
        name = s3_object_name_from_filename(path, timestamp=ts, var="RH")
        assert name.endswith("RH_2024060112.tif")

    def test_var_inferred_from_filename_stem(self):
        path = Path("PRES_2024060112.tif")
        ts = datetime(2024, 6, 1, 12)
        name = s3_object_name_from_filename(path, timestamp=ts)
        assert "PRES_" in name

    def test_ends_with_tif(self):
        path = Path("TMP_2024060112.tif")
        ts = datetime(2024, 6, 1, 12)
        assert s3_object_name_from_filename(path, timestamp=ts).endswith(".tif")


# ---------------------------------------------------------------------------
# full_s3_url
# ---------------------------------------------------------------------------

class TestFullS3Url:
    S3_ENDPOINT = "s3.example.com"
    BUCKET = "weatherapi"
    KEY = "2024/06/01/12/TMP_2024060112.tif"

    def test_postgis_url_uses_vsis3_prefix(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", self.S3_ENDPOINT)
        monkeypatch.setenv("MYS3_BUCKET_NAME", self.BUCKET)
        url = full_s3_url(self.KEY, for_postgis=True)
        assert url.startswith("/vsis3/")

    def test_postgis_url_contains_bucket_and_key(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", self.S3_ENDPOINT)
        monkeypatch.setenv("MYS3_BUCKET_NAME", self.BUCKET)
        url = full_s3_url(self.KEY, for_postgis=True)
        assert self.BUCKET in url
        assert self.KEY in url

    def test_http_url_uses_https_prefix(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", self.S3_ENDPOINT)
        monkeypatch.setenv("MYS3_BUCKET_NAME", self.BUCKET)
        url = full_s3_url(self.KEY, for_postgis=False)
        assert url.startswith("https://")

    def test_http_url_contains_endpoint(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", self.S3_ENDPOINT)
        monkeypatch.setenv("MYS3_BUCKET_NAME", self.BUCKET)
        url = full_s3_url(self.KEY, for_postgis=False)
        assert self.S3_ENDPOINT in url

    def test_explicit_bucket_overrides_env(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", self.S3_ENDPOINT)
        monkeypatch.setenv("MYS3_BUCKET_NAME", "wrong-bucket")
        url = full_s3_url(self.KEY, for_postgis=True, s3_bucket_name="correct-bucket")
        assert "correct-bucket" in url
        assert "wrong-bucket" not in url

    def test_postgis_url_structure(self, monkeypatch):
        monkeypatch.setenv("MYS3_S3_ENDPOINT", "my.s3.host.com")
        monkeypatch.setenv("MYS3_BUCKET_NAME", "mybucket")
        key = "2024/06/01/12/TMP_2024060112.tif"
        url = full_s3_url(key, for_postgis=True)
        assert url == f"/vsis3/mybucket/{key}"


# ---------------------------------------------------------------------------
# sanitize_data_for_serialization
# ---------------------------------------------------------------------------

def _make_ds_with_scalars(**scalar_vars) -> xr.Dataset:
    """Build a dataset that contains a spatial var plus scalar auxiliary vars."""
    data = {"TMP": xr.DataArray(np.array([[1.0, 2.0]]), dims=["y", "x"])}
    for name, value in scalar_vars.items():
        data[name] = xr.DataArray(int(value))
    return xr.Dataset(data)


class TestSanitizeDataForSerialization:
    @pytest.mark.parametrize("scalar_var", [
        "forecast_reference_time", "forecast_period", "height", "pressure"
    ])
    def test_scalar_var_removed_from_data_vars(self, scalar_var):
        ds = _make_ds_with_scalars(**{scalar_var: 42})
        result = sanitize_data_for_serialization(ds)
        assert scalar_var not in result.data_vars

    @pytest.mark.parametrize("scalar_var", [
        "forecast_reference_time", "forecast_period", "height", "pressure"
    ])
    def test_scalar_var_promoted_to_attrs(self, scalar_var):
        ds = _make_ds_with_scalars(**{scalar_var: 42})
        result = sanitize_data_for_serialization(ds)
        assert scalar_var in result.attrs
        assert result.attrs[scalar_var] == 42

    def test_spatial_var_not_removed(self):
        ds = _make_ds_with_scalars(forecast_reference_time=0)
        result = sanitize_data_for_serialization(ds)
        assert "TMP" in result.data_vars

    def test_ds_without_scalar_vars_unchanged(self):
        ds = xr.Dataset({"TMP": xr.DataArray([1.0, 2.0], dims=["x"])})
        result = sanitize_data_for_serialization(ds)
        assert list(result.data_vars) == ["TMP"]
        assert not result.attrs

    def test_multiple_scalar_vars_all_promoted(self):
        ds = _make_ds_with_scalars(
            forecast_reference_time=100,
            forecast_period=1,
            height=10,
            pressure=101325,
        )
        result = sanitize_data_for_serialization(ds)
        for var in ["forecast_reference_time", "forecast_period", "height", "pressure"]:
            assert var not in result.data_vars
            assert var in result.attrs

    def test_original_dataset_not_mutated(self):
        ds = _make_ds_with_scalars(height=10)
        original_vars = list(ds.data_vars)
        sanitize_data_for_serialization(ds)
        assert list(ds.data_vars) == original_vars
