"""
Unit tests for weather_api.hrrr.data — async download pipeline.

All external I/O (s3fs, S3Interface, PostGISRasterInterface) is mocked.
Async functions are exercised via asyncio.run() since there is no running event loop
in a standard pytest session and pytest-asyncio is not in the test dependencies.
"""
import asyncio
import pytest
import numpy as np
import xarray as xr
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, AsyncMock, patch

from weather_api.hrrr.data import (
    store_and_register_single_file,
    upload_missing_data_to_s3_and_db,
    fetch_data,
)
from weather_api.hrrr.schema import HRRRVar


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TS = datetime(2024, 6, 1, 12, tzinfo=timezone.utc)
THREE_HOURS = [TS + timedelta(hours=h) for h in range(3)]


def minimal_ds(var=HRRRVar.TMP, ts=TS) -> xr.Dataset:
    """Tiny xr.Dataset that resembles what async_conus_hrrr_zarr_var returns."""
    da = xr.DataArray(
        np.ones((3, 3), dtype="float32"),
        dims=["y", "x"],
        name=var.value,
        attrs={
            "hrrr_var": var.value,
            "hrrr_year": str(ts.year),
            "hrrr_month": f"{ts.month:02d}",
            "hrrr_day": f"{ts.day:02d}",
            "hrrr_hour": f"{ts.hour:02d}",
        },
    )
    return da.to_dataset()


def mock_postgis(missing=None):
    """Return a MagicMock PostGISRasterInterface."""
    pg = MagicMock()
    pg.get_missing_timestamps.return_value = missing if missing is not None else []
    return pg


def mock_s3(upload_url="/vsis3/bucket/TMP_2024060112.tif"):
    s3 = MagicMock()
    s3.async_upload = AsyncMock(return_value=upload_url)
    return s3


# ---------------------------------------------------------------------------
# store_and_register_single_file
# ---------------------------------------------------------------------------

class TestStoreAndRegisterSingleFile:
    def test_returns_timestamp_on_success(self):
        s3 = mock_s3()
        postgis = mock_postgis()
        result = asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        assert result == TS

    def test_calls_s3_async_upload(self):
        s3 = mock_s3()
        postgis = mock_postgis()
        asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        s3.async_upload.assert_called_once()

    def test_calls_postgis_register_raster(self):
        s3 = mock_s3()
        postgis = mock_postgis()
        asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        postgis.register_raster.assert_called_once()

    def test_register_raster_receives_correct_args(self):
        s3_url = "/vsis3/mybucket/key.tif"
        s3 = mock_s3(upload_url=s3_url)
        postgis = mock_postgis()
        asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        call_kwargs = postgis.register_raster.call_args[1]
        assert call_kwargs["geotiff_path"] == s3_url
        assert call_kwargs["data_var"] == HRRRVar.TMP
        assert call_kwargs["timepoint"] == TS

    def test_returns_none_when_s3_upload_fails(self):
        s3 = mock_s3(upload_url=None)  # upload failed
        postgis = mock_postgis()
        result = asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        assert result is None

    def test_returns_none_on_unexpected_exception(self):
        s3 = MagicMock()
        s3.async_upload = AsyncMock(side_effect=RuntimeError("network error"))
        postgis = mock_postgis()
        result = asyncio.run(
            store_and_register_single_file(
                timestamp=TS, ds=minimal_ds(), var=HRRRVar.TMP,
                s3=s3, postgis=postgis,
            )
        )
        assert result is None


# ---------------------------------------------------------------------------
# upload_missing_data_to_s3_and_db
# ---------------------------------------------------------------------------

class TestUploadMissingDataToS3AndDb:
    def test_returns_all_timestamps_when_none_missing(self):
        postgis = mock_postgis(missing=[])  # nothing missing
        s3 = mock_s3()
        result = asyncio.run(
            upload_missing_data_to_s3_and_db(
                var=HRRRVar.TMP,
                timestamps=THREE_HOURS,
                postgis=postgis,
                s3=s3,
                dask_client=MagicMock(),
            )
        )
        assert result == THREE_HOURS

    def test_no_pipeline_calls_when_nothing_is_missing(self):
        postgis = mock_postgis(missing=[])
        s3 = mock_s3()
        asyncio.run(
            upload_missing_data_to_s3_and_db(
                var=HRRRVar.TMP,
                timestamps=THREE_HOURS,
                postgis=postgis,
                s3=s3,
                dask_client=MagicMock(),
            )
        )
        s3.async_upload.assert_not_called()

    def test_missing_timestamps_are_downloaded_and_returned(self):
        missing = THREE_HOURS[:]  # all missing
        postgis = mock_postgis(missing=missing)
        s3 = mock_s3()

        async def fake_pipeline(ts, var, fs, s3, postgis, semaphore, retention_months=0, perf_collector=None):
            return ts  # pretend every download succeeds

        with (
            patch("weather_api.hrrr.data.get_anon_async_fs", new_callable=AsyncMock),
            patch("weather_api.hrrr.data.pipeline_single_timestamp", side_effect=fake_pipeline),
        ):
            result = asyncio.run(
                upload_missing_data_to_s3_and_db(
                    var=HRRRVar.TMP,
                    timestamps=THREE_HOURS,
                    postgis=postgis,
                    s3=s3,
                    dask_client=MagicMock(),
                )
            )

        assert sorted(result) == sorted(THREE_HOURS)

    def test_result_is_sorted(self):
        # Provide timestamps out of order; result must be sorted
        missing = list(reversed(THREE_HOURS))
        postgis = mock_postgis(missing=missing)
        s3 = mock_s3()

        async def fake_pipeline(ts, var, fs, s3, postgis, semaphore, retention_months=0, perf_collector=None):
            return ts

        with (
            patch("weather_api.hrrr.data.get_anon_async_fs", new_callable=AsyncMock),
            patch("weather_api.hrrr.data.pipeline_single_timestamp", side_effect=fake_pipeline),
        ):
            result = asyncio.run(
                upload_missing_data_to_s3_and_db(
                    var=HRRRVar.TMP,
                    timestamps=THREE_HOURS,
                    postgis=postgis,
                    s3=s3,
                    dask_client=MagicMock(),
                )
            )

        assert result == sorted(result)

    def test_failed_downloads_excluded_from_result(self):
        missing = THREE_HOURS[:]
        postgis = mock_postgis(missing=missing)
        s3 = mock_s3()
        # Only the first timestamp succeeds; rest return None
        call_count = 0

        async def fake_pipeline(ts, var, fs, s3, postgis, semaphore, retention_months=0, perf_collector=None):
            nonlocal call_count
            call_count += 1
            return ts if call_count == 1 else None

        with (
            patch("weather_api.hrrr.data.get_anon_async_fs", new_callable=AsyncMock),
            patch("weather_api.hrrr.data.pipeline_single_timestamp", side_effect=fake_pipeline),
        ):
            result = asyncio.run(
                upload_missing_data_to_s3_and_db(
                    var=HRRRVar.TMP,
                    timestamps=THREE_HOURS,
                    postgis=postgis,
                    s3=s3,
                    dask_client=MagicMock(),
                )
            )

        assert len(result) == 1


# ---------------------------------------------------------------------------
# fetch_data
# ---------------------------------------------------------------------------

class TestFetchData:
    def _run(self, available_ts=None, fetch_return=None):
        if available_ts is None:
            available_ts = THREE_HOURS
        if fetch_return is None:
            fetch_return = xr.DataArray([1.0, 2.0, 3.0], dims=["time"], name="TMP")

        postgis = mock_postgis()
        postgis.fetch.return_value = fetch_return
        s3 = mock_s3()

        with patch(
            "weather_api.hrrr.data.upload_missing_data_to_s3_and_db",
            new_callable=AsyncMock,
            return_value=available_ts,
        ):
            result = fetch_data(
                var=HRRRVar.TMP,
                start_timestamp=THREE_HOURS[0],
                end_timestamp=THREE_HOURS[-1],
                shape=MagicMock(),
                postgis=postgis,
                s3=s3,
                dask_client=MagicMock(),
            )
        return result, postgis

    def test_returns_data_array(self):
        result, _ = self._run()
        assert isinstance(result, xr.DataArray)

    def test_calls_postgis_fetch(self):
        _, postgis = self._run()
        postgis.fetch.assert_called_once()

    def test_postgis_fetch_receives_correct_var(self):
        _, postgis = self._run()
        call_kwargs = postgis.fetch.call_args[1]
        assert call_kwargs["var"] == HRRRVar.TMP

    def test_postgis_fetch_receives_available_timestamps(self):
        _, postgis = self._run(available_ts=THREE_HOURS)
        call_kwargs = postgis.fetch.call_args[1]
        assert call_kwargs["timestamps"] == THREE_HOURS

    def test_hourly_timestamps_generated_between_start_and_end(self):
        """fetch_data should enumerate every hour from start to end inclusive."""
        start = datetime(2024, 6, 1, 10, tzinfo=timezone.utc)
        end   = datetime(2024, 6, 1, 13, tzinfo=timezone.utc)
        expected_count = 4  # 10, 11, 12, 13

        postgis = mock_postgis()
        postgis.fetch.return_value = MagicMock()
        s3 = mock_s3()

        captured = {}

        async def capture_upload(var, timestamps, postgis, s3, dask_client=None, max_workers=None, retention_months=0, perf_collector=None):
            captured["timestamps"] = timestamps
            return timestamps

        with patch("weather_api.hrrr.data.upload_missing_data_to_s3_and_db", side_effect=capture_upload):
            fetch_data(
                var=HRRRVar.TMP,
                start_timestamp=start,
                end_timestamp=end,
                shape=MagicMock(),
                postgis=postgis,
                s3=s3,
                dask_client=MagicMock(),
            )

        assert len(captured["timestamps"]) == expected_count
        assert captured["timestamps"][0] == start
        assert captured["timestamps"][-1] == end
