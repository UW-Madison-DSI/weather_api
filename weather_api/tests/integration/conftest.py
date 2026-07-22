import os
from pathlib import Path

# Must be set before any weather_api import — EPSGBounds reads CSV at module level
os.environ.setdefault(
    "EPSG_DEFINITIONS_CSV_PATH",
    str(Path(__file__).parent.parent.parent / "data" / "conus_epsg_bounds_list.csv"),
)

# Stub S3 credentials so S3Interface() can construct during weather_api.main import.
# These are never used — S3Interface is mocked in the app fixture — but main.py
# instantiates S3Interface at module level, which runs before patches are active.
os.environ.setdefault("MYS3_S3_ENDPOINT", "test.invalid")
os.environ.setdefault("MYS3_ACCESS_KEY_ID", "test-key-id")
os.environ.setdefault("MYS3_SECRET_ACCESS_KEY", "test-secret-key")
os.environ.setdefault("MYS3_BUCKET_NAME", "test-bucket")

import numpy as np
import pytest
import rioxarray  # noqa: F401  (registers the .rio accessor for make_real_geotiff_da)
import xarray as xr
from unittest.mock import MagicMock, patch
from starlette.testclient import TestClient

VALID_API_KEY = "password"  # SHA-256 = 5e884898...
VALID_HEADERS = {"X-API-Key": VALID_API_KEY}

VALID_TIMESTAMP = "2024-06-01T12:00:00+00:00"
VALID_TIMESTAMP_END = "2024-06-01T14:00:00+00:00"

MADISON_LAT = 43.07
MADISON_LON = -89.40


def make_point_da(n_times=3):
    times = np.array(
        ["2024-06-01T12:00", "2024-06-01T13:00", "2024-06-01T14:00"],
        dtype="datetime64[ns]",
    )[:n_times]
    return xr.DataArray(
        data=np.linspace(273.15, 275.15, n_times),
        coords={"time": times},
        dims=["time"],
        name="TMP",
        attrs={"units": "K", "long_name": "Temperature"},
    )


def make_spatial_da(n_times=1):
    times = np.array(["2024-06-01T12:00"], dtype="datetime64[ns]")[:n_times]
    return xr.DataArray(
        data=np.zeros((n_times, 4, 4), dtype="float32"),
        coords={
            "time": times,
            "y": np.linspace(40.0, 44.0, 4),
            "x": np.linspace(-91.0, -87.0, 4),
        },
        dims=["time", "y", "x"],
        name="TMP",
        attrs={"units": "K"},
    )


def make_geotiff_da():
    """MagicMock DataArray whose .rio.to_raster() writes fake bytes to buffer."""
    da = MagicMock(spec=xr.DataArray)
    da.attrs = {"units": "K"}
    da.name = "TMP"

    def fake_to_raster(buf, **kwargs):
        buf.write(b"FAKE_TIFF_BYTES")

    da.rio.to_raster.side_effect = fake_to_raster
    return da


def make_real_geotiff_da():
    """Real CRS-bearing spatial DataArray so the geotiff path serializes a genuine
    GeoTIFF end-to-end (make_geotiff_da mocks .rio.to_raster; this does not)."""
    return make_spatial_da().rio.write_crs("EPSG:4326")


@pytest.fixture(scope="session")
def app():
    from fastapi import Security, HTTPException
    from fastapi.security import APIKeyHeader as _APIKeyHeader

    _test_key_header = _APIKeyHeader(name="X-API-Key", auto_error=True)

    with (
        patch("weather_api.dependencies.get_new_or_existing_dask_client", return_value=MagicMock()),
        patch("weather_api.dependencies.PostGISRasterInterface", return_value=MagicMock()),
        patch("weather_api.dependencies.S3Interface", return_value=MagicMock()),
        patch("weather_api.lifespan.init_auth_db"),
        patch("weather_api.api.routes.count_missing_for_request", return_value=(False, 0)),
        patch("weather_api.api.routes.record_usage"),
    ):
        from weather_api.main import app as _app
        from weather_api.auth.security import verify_api_key
        from weather_api.auth.models import APIKey

        def _stub_verify_api_key(x_api_key: str = Security(_test_key_header)):
            if x_api_key != VALID_API_KEY:
                raise HTTPException(status_code=403, detail="Unauthorized: Invalid API Key")
            mock_key = MagicMock(spec=APIKey)
            mock_key.id = 1
            return mock_key

        _app.dependency_overrides[verify_api_key] = _stub_verify_api_key
        yield _app
        _app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def client(app):
    return TestClient(app)
