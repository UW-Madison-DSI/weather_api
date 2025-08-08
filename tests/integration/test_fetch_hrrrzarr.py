import pytest
import xarray as xr

from weather_api.api.engine import get_data
from weather_api.api.schema import Request
from weather_api.hrrr.schema import HRRRVar, Point, BoundingBox, CONUSState
from weather_api.config import load_config


def test_get_data_point():
    config = load_config()
    api_request = Request(
        var=HRRRVar.TMP,
        year=2023,
        month=10,
        day=1,
        hour=0,
        lat=38.0,
        lon=-104.0
    )
    shape = Point(lat=38.0, lon=-104.0)
    da = get_data(request=api_request, shape=shape, config=config)
    assert da is not None, "DataArray should not be None"
    assert isinstance(da, xr.DataArray), "Returned data should be an xarray DataArray"
    assert da.name == api_request.var.value, f"DataArray variable name should match api_request var {api_request.var.value}"

    
@pytest.mark.parametrize(
    ("api_request", "shape"),[
        (
            Request(
                var=HRRRVar.TMP,
                year=2023,
                month=10,
                day=1,
                hour=0,
                ll_lon=-105.0,
                ll_lat=37.0,
                ur_lon=-103.0,
                ur_lat=39.0
            ),
            BoundingBox.from_total_bounds((-105.0, 37.0, -103.0, 39.0))
        ),
        (
            Request(
                var=HRRRVar.TMP,
                year=2023,
                month=10,
                day=1,
                hour=0,
                state="CO"
            ),
            CONUSState("CO")
        )
    ]
)
def test_get_data_bbox_or_state(api_request, shape):
    config = load_config()
    da = get_data(request=api_request, shape=shape, config=config)
    assert da is not None, "DataArray should not be None"
    assert isinstance(da, xr.DataArray), "Returned data should be an xarray DataArray"
    assert da.name == api_request.var.value, f"DataArray variable name should match api_request var {api_request.var.value}"
    assert da.latitude.size > 0, "DataArray should have latitude dimension"
    assert da.longitude.size > 0, "DataArray should have longitude dimension"
