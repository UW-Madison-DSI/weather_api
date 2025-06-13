import pytest
import cartopy.crs as ccrs
from weather_api.hrrr.schema import CONUSState, HRRRVar, Latitude, Longitude, Point, BoundingBox


def test_CONUSState_error_on_invalid_state():
    with pytest.raises(ValueError):
        CONUSState("XX")


def test_hrrr_variable_correct_level():
    hv = HRRRVar("TMP")
    assert hv.level == "2m_above_ground"


def test_longitude_with_precision():
    lon = Longitude(-97.123456, crs=ccrs.PlateCarree().proj4_init)
    lon_precise = lon.with_precision(2)
    assert lon_precise.value == -97.12
    assert lon_precise.crs == ccrs.PlateCarree().proj4_init
    

def test_point_with_precision():
    p = Point(lat=45.123456, lon=-97.123456, crs=ccrs.PlateCarree().proj4_init)
    p_precise = p.with_precision(3)
    assert p_precise.lat == Latitude(45.123, crs=ccrs.PlateCarree().proj4_init)
    assert p_precise.lon == Longitude(-97.123, crs=ccrs.PlateCarree().proj4_init)
    assert p_precise.crs == ccrs.PlateCarree().proj4_init


def test_bounding_box_with_precision():
    bbox = BoundingBox(
        bottom_left=Point(lat=45.123456, lon=-97.123456),
        top_right=Point(lat=46.123456, lon=-96.123456),
        crs=ccrs.PlateCarree().proj4_init
    )
    bbox_precise = bbox.with_precision(2)
    assert bbox_precise.bottom_left.lat.value == 45.12
    assert bbox_precise.top_right.lat.value == 46.12
    assert bbox_precise.bottom_left.lon.value == -97.12
    assert bbox_precise.top_right.lon.value == -96.12
    assert bbox_precise.crs == ccrs.PlateCarree().proj4_init


def test_bounding_box_from_total_bounds():
    bbox = BoundingBox.from_total_bounds((-97.123456, 45.123456, -96.123456, 46.123456))
    assert bbox.bottom_left.lat.value == 45.123456
    assert bbox.bottom_left.lon.value == -97.123456
    assert bbox.top_right.lat.value == 46.123456
    assert bbox.top_right.lon.value == -96.123456


def test_bounding_box_from_point_and_pad():
    point = Point(lat=45.0, lon=-97.0)
    bbox = BoundingBox.from_point_and_pad(point, pad=1.0)
    assert bbox.bottom_left.lat.value == 44.0
    assert bbox.bottom_left.lon.value == -98.0
    assert bbox.top_right.lat.value == 46.0
    assert bbox.top_right.lon.value == -96.0
