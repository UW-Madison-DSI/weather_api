"""
Unit tests for weather_api.api.schema

Covers: EPSGBounds, shape_to_str, BaseRequest, PointRequest, BBoxRequest, StateRequest.
No network or database calls are made.
"""
import pytest
from datetime import datetime, timezone
from pydantic import ValidationError

from weather_api.api.schema import (
    EPSGBounds,
    CONUSPoint,
    CONUSBoundingBox,
    shape_to_str,
    BaseRequest,
    PointRequest,
    BBoxRequest,
    StateRequest,
    EPSG_BOUNDS,
)
from weather_api.hrrr.schema import HRRRVar, CONUSState


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

VALID_TS = datetime(2024, 6, 1, 12, tzinfo=timezone.utc)
VALID_TS_END = datetime(2024, 6, 1, 18, tzinfo=timezone.utc)
MADISON_LAT = 43.07  # WGS84 / EPSG:4326 
MADISON_LON = -89.40  # WGS84 / EPSG:4326 

BASE_REQUEST_KWARGS = dict(var=HRRRVar.TMP, timestamp=VALID_TS, epsg=4326)


# ---------------------------------------------------------------------------
# EPSGBounds
# ---------------------------------------------------------------------------

class TestEPSGBounds:
    def test_lookup_known_epsg_returns_bounds(self):
        bounds = EPSG_BOUNDS.lookup_epsg_code(4326)
        assert bounds["min_lon"] == pytest.approx(-124.8)
        assert bounds["min_lat"] == pytest.approx(24.4)
        assert bounds["max_lon"] == pytest.approx(-66.9)
        assert bounds["max_lat"] == pytest.approx(49.4)

    def test_lookup_unknown_epsg_raises_value_error(self):
        with pytest.raises(ValueError, match="unsupported projection"):
            EPSG_BOUNDS.lookup_epsg_code(999999999)

    def test_min_max_lon_lat_returns_correct_order(self):
        min_lon, max_lon, min_lat, max_lat = EPSG_BOUNDS.min_max_lon_lat(4326)
        assert min_lon < max_lon
        assert min_lat < max_lat
        assert min_lon == pytest.approx(-124.8)
        assert max_lon == pytest.approx(-66.9)
        assert min_lat == pytest.approx(24.4)
        assert max_lat == pytest.approx(49.4)


# ---------------------------------------------------------------------------
# shape_to_str
# ---------------------------------------------------------------------------

class TestShapeToStr:
    def test_conus_point(self):
        point = CONUSPoint(lat=43.07, lon=-89.40, crs=4326)
        assert shape_to_str(point) == "43.07_-89.4"

    def test_conus_bounding_box(self):
        bbox = CONUSBoundingBox(ll_lat=40.0, ll_lon=-95.0, ur_lat=45.0, ur_lon=-85.0, crs=4326)
        assert shape_to_str(bbox) == "40.0_-95.0_45.0_-85.0"

    def test_conus_state(self):
        state = CONUSState.WI
        assert shape_to_str(state) == "WI"


# ---------------------------------------------------------------------------
# BaseRequest (tested via StateRequest to avoid needing shape-specific fields)
# ---------------------------------------------------------------------------

class TestBaseRequest:
    def test_timestamp_end_defaults_to_timestamp_when_omitted(self):
        req = StateRequest(**BASE_REQUEST_KWARGS, state=CONUSState.WI)
        assert req.timestamp_end == VALID_TS

    def test_explicit_timestamp_end_is_preserved(self):
        req = StateRequest(
            **BASE_REQUEST_KWARGS,
            timestamp_end=VALID_TS_END,
            state=CONUSState.WI,
        )
        assert req.timestamp == VALID_TS
        assert req.timestamp_end == VALID_TS_END

    def test_reversed_timestamps_are_swapped(self):
        req = StateRequest(
            var=HRRRVar.TMP,
            timestamp=VALID_TS_END,   # later time passed as start
            timestamp_end=VALID_TS,   # earlier time passed as end
            epsg=4326,
            state=CONUSState.WI,
        )
        assert req.timestamp == VALID_TS
        assert req.timestamp_end == VALID_TS_END

    def test_timestamp_before_hrrrzarr_epoch_is_rejected(self):
        with pytest.raises(ValidationError):
            StateRequest(
                var=HRRRVar.TMP,
                timestamp=datetime(2010, 1, 1, tzinfo=timezone.utc),
                epsg=4326,
                state=CONUSState.WI,
            )

    def test_future_timestamp_is_rejected(self):
        with pytest.raises(ValidationError):
            StateRequest(
                var=HRRRVar.TMP,
                timestamp=datetime(2099, 1, 1, tzinfo=timezone.utc),
                epsg=4326,
                state=CONUSState.WI,
            )

    def test_all_hrrr_vars_accepted(self):
        for var in HRRRVar:
            req = StateRequest(var=var, timestamp=VALID_TS, epsg=4326, state=CONUSState.WI)
            assert req.var == var


# ---------------------------------------------------------------------------
# PointRequest
# ---------------------------------------------------------------------------

class TestPointRequest:
    def _valid(self, **overrides):
        kwargs = dict(
            var=HRRRVar.TMP,
            timestamp=VALID_TS,
            epsg=4326,
            lat=MADISON_LAT,
            lon=MADISON_LON,
        )
        kwargs.update(overrides)
        return PointRequest(**kwargs)

    def test_valid_point_is_accepted(self):
        req = self._valid()
        assert req.lat == MADISON_LAT
        assert req.lon == MADISON_LON

    def test_longitude_east_of_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(lon=0.0)  # 0° E – far outside CONUS

    def test_longitude_west_of_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(lon=-130.0)  # west of CONUS western edge

    def test_latitude_south_of_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(lat=20.0)  # south of CONUS southern edge

    def test_latitude_north_of_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(lat=55.0)  # north of CONUS northern edge

    def test_shape_returns_conus_point(self):
        req = self._valid()
        shape = req.shape()
        assert isinstance(shape, CONUSPoint)
        assert shape.lat == MADISON_LAT
        assert shape.lon == MADISON_LON
        assert shape.crs == 4326

    def test_shape_crs_matches_request_epsg(self):
        req = self._valid()
        assert req.shape().crs == req.epsg


# ---------------------------------------------------------------------------
# BBoxRequest
# ---------------------------------------------------------------------------

class TestBBoxRequest:
    # A bbox covering south-central Wisconsin
    VALID_BBOX = dict(ll_lat=42.0, ll_lon=-91.0, ur_lat=44.0, ur_lon=-87.0)

    def _valid(self, **overrides):
        kwargs = dict(
            var=HRRRVar.TMP,
            timestamp=VALID_TS,
            epsg=4326,
            **self.VALID_BBOX,
        )
        kwargs.update(overrides)
        return BBoxRequest(**kwargs)

    def test_valid_bbox_is_accepted(self):
        req = self._valid()
        assert req.ll_lat == 42.0
        assert req.ur_lon == -87.0

    def test_ll_lon_outside_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(ll_lon=-130.0)

    def test_ur_lon_outside_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(ur_lon=0.0)

    def test_ll_lat_outside_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(ll_lat=20.0)

    def test_ur_lat_outside_conus_is_rejected(self):
        with pytest.raises(ValidationError, match="outside EPSG"):
            self._valid(ur_lat=55.0)

    def test_shape_returns_conus_bounding_box(self):
        req = self._valid()
        shape = req.shape()
        assert isinstance(shape, CONUSBoundingBox)
        assert shape.ll_lat == 42.0
        assert shape.ll_lon == -91.0
        assert shape.ur_lat == 44.0
        assert shape.ur_lon == -87.0
        assert shape.crs == 4326


# ---------------------------------------------------------------------------
# StateRequest
# ---------------------------------------------------------------------------

class TestStateRequest:
    def test_valid_state_is_accepted(self):
        req = StateRequest(**BASE_REQUEST_KWARGS, state=CONUSState.WI)
        assert req.state == CONUSState.WI

    def test_invalid_state_code_is_rejected(self):
        with pytest.raises(ValidationError):
            StateRequest(**BASE_REQUEST_KWARGS, state="XX")

    def test_shape_returns_conus_state(self):
        req = StateRequest(**BASE_REQUEST_KWARGS, state=CONUSState.WI)
        shape = req.shape()
        assert isinstance(shape, CONUSState)
        assert shape == CONUSState.WI

    @pytest.mark.parametrize("state", list(CONUSState))
    def test_all_conus_states_accepted(self, state):
        req = StateRequest(**BASE_REQUEST_KWARGS, state=state)
        assert req.state == state
