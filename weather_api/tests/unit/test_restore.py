"""Unit tests for weather_api.restore (parse_s3_key + restore_from_s3 with mocks)."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from weather_api.hrrr.schema import HRRRVar
from weather_api.restore import parse_s3_key, restore_from_s3


class TestParseS3Key:
    def test_valid_key(self):
        assert parse_s3_key("2025/03/15/10/TMP_2025031510.tif") == (
            HRRRVar.TMP,
            datetime(2025, 3, 15, 10, tzinfo=UTC),
        )

    def test_bare_filename_no_dirs(self):
        assert parse_s3_key("TMP_2025031510.tif") == (HRRRVar.TMP, datetime(2025, 3, 15, 10, tzinfo=UTC))

    def test_calculated_var(self):
        var, ts = parse_s3_key("2025/03/15/10/WSPD_2025031510.tif")
        assert var == HRRRVar.WSPD

    def test_non_tif_extension_returns_none(self):
        assert parse_s3_key("2025/03/15/10/TMP_2025031510.txt") is None

    def test_unknown_var_returns_none(self):
        assert parse_s3_key("2025/03/15/10/XXX_2025031510.tif") is None

    def test_malformed_date_returns_none(self):
        assert parse_s3_key("TMP_2025.tif") is None


def _mock_deps(keys, registered=None):
    s3 = MagicMock()
    s3.list_objects.return_value = keys
    postgis = MagicMock()
    postgis.get_registered_pairs.return_value = registered or set()
    return postgis, s3


class TestRestoreFromS3:
    def test_dry_run_partitions_without_registering(self):
        keys = [
            "2025/03/15/10/TMP_2025031510.tif",  # new -> registered_outdb (retention 0)
            "bad.txt",  # parse_error
            "2025/03/15/10/RH_2025031510.tif",  # already registered -> skipped
        ]
        registered = {("RH", datetime(2025, 3, 15, 10, tzinfo=UTC))}
        postgis, s3 = _mock_deps(keys, registered)

        statuses = restore_from_s3(postgis, s3, retention_months=0, dry_run=True)

        assert statuses["2025/03/15/10/TMP_2025031510.tif"] == "registered_outdb"
        assert statuses["bad.txt"] == "parse_error"
        assert statuses["2025/03/15/10/RH_2025031510.tif"] == "skipped"
        postgis.register_raster.assert_not_called()

    @patch("weather_api.restore.full_s3_url", side_effect=lambda key, **kw: f"/vsis3/bucket/{key}")
    def test_live_registers_work_items(self, _full_url):
        keys = ["2025/03/15/10/TMP_2025031510.tif"]
        postgis, s3 = _mock_deps(keys)

        statuses = restore_from_s3(postgis, s3, retention_months=0, dry_run=False)

        assert statuses["2025/03/15/10/TMP_2025031510.tif"] == "registered_outdb"
        postgis.register_raster.assert_called_once()
        assert postgis.register_raster.call_args.kwargs["in_db"] is False

    @patch("weather_api.restore.full_s3_url", side_effect=lambda key, **kw: f"/vsis3/bucket/{key}")
    def test_live_register_error_recorded(self, _full_url):
        keys = ["2025/03/15/10/TMP_2025031510.tif"]
        postgis, s3 = _mock_deps(keys)
        postgis.register_raster.side_effect = RuntimeError("boom")

        statuses = restore_from_s3(postgis, s3, retention_months=0, dry_run=False)

        assert statuses["2025/03/15/10/TMP_2025031510.tif"] == "error"

    @patch("weather_api.restore.full_s3_url", side_effect=lambda key, **kw: f"/vsis3/bucket/{key}")
    @patch("weather_api.restore._should_store_indb", return_value=True)
    def test_in_db_when_within_retention(self, _indb, _full_url):
        keys = ["2025/03/15/10/TMP_2025031510.tif"]
        postgis, s3 = _mock_deps(keys)

        statuses = restore_from_s3(postgis, s3, retention_months=1, dry_run=False)

        assert statuses["2025/03/15/10/TMP_2025031510.tif"] == "registered_indb"
        assert postgis.register_raster.call_args.kwargs["in_db"] is True

    def test_skip_existing_false_skips_the_pairs_query(self):
        keys = ["2025/03/15/10/TMP_2025031510.tif"]
        postgis, s3 = _mock_deps(keys)

        restore_from_s3(postgis, s3, retention_months=0, skip_existing=False, dry_run=True)

        postgis.get_registered_pairs.assert_not_called()
