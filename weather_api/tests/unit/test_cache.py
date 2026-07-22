"""Unit tests for weather_api.cache (retry/repair/backoff, aggregation) and cache_cli."""

import argparse
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from weather_api.cache import _cache_single_var, cache_range
from weather_api.cache_cli import parse_timestamp, print_report
from weather_api.hrrr.schema import HRRRVar

TS = datetime(2025, 7, 1, 0, tzinfo=UTC)


class TestCacheSingleVar:
    @patch("weather_api.cache.upload_missing_data_to_s3_and_db")
    def test_pipeline_success_marks_ok(self, mock_upload):
        postgis = MagicMock()
        # L52 missing -> pipeline -> L77 none missing -> L110 none missing
        postgis.get_missing_timestamps.side_effect = [[TS], [], []]
        s3 = MagicMock()

        result = _cache_single_var(
            HRRRVar.TMP, [TS], postgis, s3, MagicMock(), retention_months=0, max_retries=3
        )

        assert result == {TS: "ok"}
        mock_upload.assert_called_once()

    @patch("weather_api.cache.full_s3_url", side_effect=lambda key, **kw: f"/vsis3/b/{key}")
    @patch("weather_api.cache._s3_file_exists", return_value=True)
    @patch("weather_api.cache.upload_missing_data_to_s3_and_db")
    def test_repair_pass_reregisters_from_s3(self, _up, _exists, _url):
        postgis = MagicMock()
        # L52 missing -> pipeline -> L77 still missing -> repair removes it -> L110 none
        postgis.get_missing_timestamps.side_effect = [[TS], [TS], []]
        s3 = MagicMock()

        result = _cache_single_var(
            HRRRVar.TMP, [TS], postgis, s3, MagicMock(), retention_months=0, max_retries=3
        )

        assert result == {TS: "ok"}
        postgis.register_raster.assert_called_once()

    @patch("weather_api.cache.time.sleep")
    @patch("weather_api.cache._s3_file_exists", return_value=False)
    @patch("weather_api.cache.upload_missing_data_to_s3_and_db")
    def test_not_in_archive_after_retries_with_backoff(self, _up, _exists, mock_sleep):
        postgis = MagicMock()
        postgis.get_missing_timestamps.return_value = [TS]  # never resolves

        result = _cache_single_var(
            HRRRVar.TMP, [TS], postgis, s3=MagicMock(), dask_client=MagicMock(),
            retention_months=0, max_retries=2,
        )

        assert result == {TS: "not_in_archive"}
        mock_sleep.assert_called_once_with(1)  # backoff 2**(1-1) after attempt 1
        postgis.register_raster.assert_not_called()

    @patch("weather_api.cache.upload_missing_data_to_s3_and_db")
    def test_no_missing_short_circuits(self, mock_upload):
        postgis = MagicMock()
        postgis.get_missing_timestamps.side_effect = [[], []]  # nothing missing, then final check

        result = _cache_single_var(
            HRRRVar.TMP, [TS], postgis, MagicMock(), MagicMock(), retention_months=0, max_retries=3
        )

        assert result == {TS: "ok"}
        mock_upload.assert_not_called()


class TestCacheRange:
    @patch("weather_api.cache.S3Interface")
    @patch("weather_api.cache._cache_single_var", return_value={TS: "ok"})
    def test_processes_all_non_all_vars(self, mock_single, _s3):
        report = cache_range(TS, TS, postgis=MagicMock(), dask_client=MagicMock())

        expected_vars = {v for v in HRRRVar if v != HRRRVar.ALL}
        assert set(report.keys()) == expected_vars
        assert mock_single.call_count == len(expected_vars)

    @patch("weather_api.cache.S3Interface")
    @patch("weather_api.cache._cache_single_var", side_effect=RuntimeError("boom"))
    def test_var_failure_downgraded_to_not_in_archive(self, _single, _s3):
        report = cache_range(TS, TS, postgis=MagicMock(), dask_client=MagicMock())
        assert all(v == "not_in_archive" for results in report.values() for v in results.values())


class TestCacheCli:
    @pytest.mark.parametrize(
        "value,expected",
        [
            ("2025-07-01T00", datetime(2025, 7, 1, 0, tzinfo=UTC)),
            ("2025-07-01T00:30", datetime(2025, 7, 1, 0, 30, tzinfo=UTC)),
            ("2025-07-01T00:30:45", datetime(2025, 7, 1, 0, 30, 45, tzinfo=UTC)),
        ],
    )
    def test_parse_timestamp_valid(self, value, expected):
        assert parse_timestamp(value) == expected

    def test_parse_timestamp_invalid_raises(self):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_timestamp("garbage")

    def test_print_report(self, capsys):
        report = {HRRRVar.TMP: {TS: "ok"}, HRRRVar.RH: {TS: "not_in_archive"}}
        print_report(report, [TS])
        out = capsys.readouterr().out
        assert "Cache Report" in out
        assert "TMP" in out and "RH" in out
        assert "TOTAL" in out
