"""Real-PostGIS tests for the raster catalog data layer (marked `integration`)."""

from datetime import UTC, datetime

import numpy as np
import pytest

from weather_api.api.schema import CONUSBoundingBox, CONUSPoint
from weather_api.hrrr.schema import CONUSState, HRRRVar

pytestmark = pytest.mark.integration

TS = datetime(2025, 7, 1, 0, tzinfo=UTC)


def test_register_indb_missing_exists_pairs(postgis, make_geotiff):
    assert postgis.get_missing_timestamps(HRRRVar.TMP, [TS]) == [TS]
    assert postgis.single_raster_data_exists(HRRRVar.TMP, TS) is False

    postgis.register_raster(
        geotiff_path=make_geotiff(), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )

    assert postgis.get_missing_timestamps(HRRRVar.TMP, [TS]) == []
    assert postgis.single_raster_data_exists(HRRRVar.TMP, TS) is True
    assert any(dv == "TMP" for dv, _tp in postgis.get_registered_pairs())


def test_fetch_point_returns_pixel_value(postgis, make_geotiff):
    postgis.register_raster(
        geotiff_path=make_geotiff(fill=42.0), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )
    da = postgis.fetch(HRRRVar.TMP, [TS], CONUSPoint(lat=43.07, lon=-89.40, crs=4326), export_epsg=4326)
    assert da is not None
    assert float(np.asarray(da.values).flatten()[0]) == pytest.approx(42.0)


def test_fetch_bbox_returns_data(postgis, make_geotiff):
    postgis.register_raster(
        geotiff_path=make_geotiff(), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )
    bbox = CONUSBoundingBox(ll_lat=42.0, ll_lon=-91.0, ur_lat=44.0, ur_lon=-87.0, crs=4326)
    assert postgis.fetch(HRRRVar.TMP, [TS], bbox, export_epsg=4326) is not None


def test_fetch_state_returns_data(postgis, make_geotiff):
    postgis.register_raster(
        geotiff_path=make_geotiff(), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )
    assert postgis.fetch(HRRRVar.TMP, [TS], CONUSState.WI, export_epsg=4326) is not None


def test_run_maintenance(postgis, make_geotiff):
    postgis.register_raster(
        geotiff_path=make_geotiff(), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )
    postgis.run_maintenance()  # spatial index + ANALYZE; must not raise
