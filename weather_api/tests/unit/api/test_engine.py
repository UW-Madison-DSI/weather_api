"""
Unit tests for weather_api.api.engine

Covers: download_filename, format_result_da, and get_data (with mocked dependencies).
No network, S3, or database calls are made.
"""
import pytest
import numpy as np
import rioxarray  # noqa: F401  (registers the .rio accessor used below)
import xarray as xr
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from fastapi.responses import Response

from weather_api.api.engine import download_filename, format_result_da, get_data
from weather_api.api.schema import CONUSPoint, CONUSBoundingBox
from weather_api.hrrr.schema import HRRRVar, CONUSState


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

TS_START = datetime(2024, 6, 1, 12, tzinfo=timezone.utc)
TS_END = datetime(2024, 6, 1, 15, tzinfo=timezone.utc)


def make_point_request(var=HRRRVar.TMP, ts_start=TS_START, ts_end=TS_END):
    """Return a MagicMock that satisfies the download_filename interface."""
    req = MagicMock()
    req.var.value = var.value
    req.var = var
    req.timestamp = ts_start
    req.timestamp_end = ts_end
    req.epsg = 4326
    req.shape.return_value = CONUSPoint(lat=43.07, lon=-89.40, crs=4326)
    return req


def make_bbox_request(var=HRRRVar.TMP, ts_start=TS_START, ts_end=TS_END):
    req = MagicMock()
    req.var.value = var.value
    req.var = var
    req.timestamp = ts_start
    req.timestamp_end = ts_end
    req.epsg = 4326
    req.shape.return_value = CONUSBoundingBox(
        ll_lat=42.0, ll_lon=-91.0, ur_lat=44.0, ur_lon=-87.0, crs=4326
    )
    return req


def make_state_request(state=CONUSState.WI, var=HRRRVar.TMP, ts_start=TS_START, ts_end=TS_END):
    req = MagicMock()
    req.var.value = var.value
    req.var = var
    req.timestamp = ts_start
    req.timestamp_end = ts_end
    req.epsg = 4326
    req.shape.return_value = CONUSState.WI
    return req


def simple_da(name="TMP") -> xr.DataArray:
    """Minimal 1-D DataArray for format_result_da tests that don't need geo info.

    Uses np.datetime64 timestamps so xarray can serialize to netCDF without error.
    """
    times = np.array(
        ["2024-06-01T12:00", "2024-06-01T13:00", "2024-06-01T14:00"],
        dtype="datetime64[ns]",
    )
    return xr.DataArray(
        data=[273.15, 274.15, 275.15],
        coords={"time": times},
        dims=["time"],
        name=name,
        attrs={"units": "K", "long_name": "Temperature"},
    )


def spatial_da_with_crs() -> xr.DataArray:
    """Real CRS-bearing spatial DataArray so the geotiff path serializes for real."""
    times = np.array(["2024-06-01T12:00"], dtype="datetime64[ns]")
    da = xr.DataArray(
        data=np.zeros((1, 4, 4), dtype="float32"),
        coords={
            "time": times,
            "y": np.linspace(44.0, 40.0, 4),
            "x": np.linspace(-91.0, -87.0, 4),
        },
        dims=["time", "y", "x"],
        name="TMP",
        attrs={"units": "K"},
    )
    return da.rio.write_crs("EPSG:4326")


# ---------------------------------------------------------------------------
# download_filename
# ---------------------------------------------------------------------------

class TestDownloadFilename:
    def test_point_request_json_format(self):
        req = make_point_request()
        name = download_filename(req, "json")
        assert name.endswith(".json")
        assert "TMP" in name
        # shape string for a point is "lat_lon"
        assert "43.07" in name
        assert "-89.4" in name

    def test_bbox_request_netcdf_format(self):
        req = make_bbox_request()
        name = download_filename(req, "netcdf")
        assert name.endswith(".nc")
        assert "TMP" in name

    def test_state_request_geotiff_format(self):
        req = make_state_request()
        name = download_filename(req, "geotiff")
        assert name.endswith(".tif")
        assert "TMP" in name
        assert "WI" in name

    def test_filename_contains_start_and_end_timestamps(self):
        req = make_point_request(ts_start=TS_START, ts_end=TS_END)
        name = download_filename(req, "json")
        assert "20240601T1200" in name
        assert "20240601T1500" in name

    def test_single_timestamp_produces_identical_start_end(self):
        req = make_point_request(ts_start=TS_START, ts_end=TS_START)
        name = download_filename(req, "json")
        # Both halves of the timestamp range should be the same string
        ts_str = "20240601T1200"
        assert name.count(ts_str) == 2

    @pytest.mark.parametrize("fmt,ext", [
        ("json", ".json"),
        ("netcdf", ".nc"),
        ("geotiff", ".tif"),
    ])
    def test_all_output_formats_produce_correct_extension(self, fmt, ext):
        req = make_point_request()
        name = download_filename(req, fmt)
        assert name.endswith(ext)


# ---------------------------------------------------------------------------
# format_result_da
# ---------------------------------------------------------------------------

class TestFormatResultDa:
    def test_none_input_returns_empty_204(self):
        result, byte_count = format_result_da(None, "json")
        assert isinstance(result, Response)
        assert result.status_code == 204
        assert result.body == b""
        assert byte_count == 0

    def test_json_output_returns_dict(self):
        result, _ = format_result_da(simple_da(), "json")
        assert isinstance(result, dict)

    def test_json_dict_contains_data_key(self):
        result, _ = format_result_da(simple_da(), "json")
        assert "data" in result

    def test_netcdf_output_returns_response(self):
        result, _ = format_result_da(simple_da(), "netcdf")
        assert isinstance(result, Response)

    def test_netcdf_response_has_bytes_content(self):
        result, _ = format_result_da(simple_da(), "netcdf")
        assert isinstance(result.body, bytes)
        assert len(result.body) > 0

    def test_netcdf_response_media_type(self):
        result, _ = format_result_da(simple_da(), "netcdf")
        assert result.media_type == "application/octet-stream"

    def test_geotiff_output_returns_response(self):
        da = MagicMock(spec=xr.DataArray)
        da.rio.to_raster.side_effect = lambda buf, **kw: buf.write(b"GIF89a_fake_tiff")
        result, _ = format_result_da(da, "geotiff")
        assert isinstance(result, Response)

    def test_geotiff_response_media_type(self):
        da = MagicMock(spec=xr.DataArray)
        da.rio.to_raster.side_effect = lambda buf, **kw: buf.write(b"fake_tiff_bytes")
        result, _ = format_result_da(da, "geotiff")
        assert result.media_type == "application/octet-stream"

    def test_geotiff_calls_rio_to_raster_with_gtiff_driver(self):
        da = MagicMock(spec=xr.DataArray)
        da.rio.to_raster.side_effect = lambda buf, **kw: buf.write(b"x")
        format_result_da(da, "geotiff")
        call_kwargs = da.rio.to_raster.call_args[1]
        assert call_kwargs.get("driver") == "GTiff"

    def test_geotiff_output_is_real_tiff(self):
        # Exercises real rioxarray serialization (the rest of the suite mocks it).
        # A GeoTIFF starts with the little- or big-endian TIFF magic number.
        result, nbytes = format_result_da(spatial_da_with_crs(), "geotiff")
        assert isinstance(result, Response)
        assert result.body[:4] in (b"II*\x00", b"MM\x00*")
        assert nbytes == len(result.body) > 0

    def test_headers_are_attached_to_netcdf_response(self):
        headers = {"Content-Disposition": 'attachment; filename="test.nc"'}
        result, _ = format_result_da(simple_da(), "netcdf", headers=headers)
        assert result.headers.get("content-disposition") == 'attachment; filename="test.nc"'

    def test_headers_are_attached_to_geotiff_response(self):
        headers = {"Content-Disposition": 'attachment; filename="test.tif"'}
        da = MagicMock(spec=xr.DataArray)
        da.rio.to_raster.side_effect = lambda buf, **kw: buf.write(b"x")
        result, _ = format_result_da(da, "geotiff", headers=headers)
        assert result.headers.get("content-disposition") == 'attachment; filename="test.tif"'

    def test_format_result_da_no_headers_does_not_raise(self):
        result, _ = format_result_da(simple_da(), "json", headers=None)
        assert isinstance(result, dict)


# ---------------------------------------------------------------------------
# get_data (integration of engine logic, dependencies fully mocked)
# ---------------------------------------------------------------------------

class TestGetData:
    def _make_deps(self, return_da=None):
        """Build mocked postgis, s3, and dask_client; return_da is what fetch_data returns."""
        postgis = MagicMock()
        s3 = MagicMock()
        dask_client = MagicMock()
        if return_da is None:
            return_da = simple_da()
        return postgis, s3, dask_client, return_da

    def test_single_var_returns_json_dict(self):
        postgis, s3, dask_client, da = self._make_deps()
        req = make_point_request(var=HRRRVar.TMP)

        with patch("weather_api.api.engine.fetch_data", return_value=da):
            result, _ = get_data(req, postgis=postgis, s3=s3, output_format="json", dask_client=dask_client)

        assert isinstance(result, dict)

    def test_single_var_returns_netcdf_response(self):
        postgis, s3, dask_client, da = self._make_deps()
        req = make_point_request(var=HRRRVar.TMP)

        with patch("weather_api.api.engine.fetch_data", return_value=da):
            result, _ = get_data(req, postgis=postgis, s3=s3, output_format="netcdf", dask_client=dask_client)

        assert isinstance(result, Response)

    def test_none_fetch_result_returns_empty_204(self):
        postgis, s3, dask_client, _ = self._make_deps()
        req = make_point_request(var=HRRRVar.TMP)

        with patch("weather_api.api.engine.fetch_data", return_value=None):
            result, byte_count = get_data(
                req, postgis=postgis, s3=s3, output_format="json", dask_client=dask_client
            )
        assert isinstance(result, Response)
        assert result.status_code == 204
        assert result.body == b""
        assert byte_count == 0

    def test_fetch_data_called_with_correct_var_and_shape(self):
        postgis, s3, dask_client, da = self._make_deps()
        req = make_point_request(var=HRRRVar.RH)

        with patch("weather_api.api.engine.fetch_data", return_value=da) as mock_fetch:
            get_data(req, postgis=postgis, s3=s3, output_format="json", dask_client=dask_client)

        mock_fetch.assert_called_once()
        call_kwargs = mock_fetch.call_args[1]
        assert call_kwargs["var"] == HRRRVar.RH
        assert call_kwargs["shape"] == req.shape()

    def test_all_var_calls_fetch_data_for_each_non_all_var(self):
        postgis, s3, dask_client, da = self._make_deps()
        req = make_point_request(var=HRRRVar.ALL)

        # ALL requires concatenating all non-ALL vars; each must be a compatible DataArray
        non_all_vars = [v for v in HRRRVar if v != HRRRVar.ALL]
        per_var_da = {
            v: xr.DataArray(
                data=np.array([1.0, 2.0, 3.0]),
                coords={"time": [TS_START, TS_END, TS_END]},
                dims=["time"],
                name=v.value,
                attrs={"units": "K"},
            )
            for v in non_all_vars
        }
        call_count = 0

        def fake_fetch(var, **kwargs):
            nonlocal call_count
            call_count += 1
            return per_var_da[var]

        with patch("weather_api.api.engine.fetch_data", side_effect=fake_fetch):
            result, _ = get_data(req, postgis=postgis, s3=s3, output_format="json", dask_client=dask_client)

        assert call_count == len(non_all_vars)
        assert isinstance(result, dict)

    def test_response_content_disposition_header_set(self):
        postgis, s3, dask_client, da = self._make_deps()
        req = make_point_request(var=HRRRVar.TMP)

        with patch("weather_api.api.engine.fetch_data", return_value=da):
            result, _ = get_data(req, postgis=postgis, s3=s3, output_format="netcdf", dask_client=dask_client)

        assert "content-disposition" in result.headers
        assert "attachment" in result.headers["content-disposition"]
        assert ".nc" in result.headers["content-disposition"]
