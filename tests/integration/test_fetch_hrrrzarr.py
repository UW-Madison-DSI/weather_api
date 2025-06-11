import pytest
import xarray as xr
from datetime import datetime


from weather_api.api.engine import get_data
from weather_api.api.schema import Request
from weather_api.hrrr.schema import HRRRVar, Point, BoundingBox, CONUSState

@pytest.mark.parametrize(
    ("request", "shape"),[
        (
            Request(
                var=HRRRVar.TMP,
                year=2023,
                month=10,
                day=1,
                hour=0,
                lat=38.0,
                lon=-104.0
            ),
            Point(lat=38.0, lon=-104.0)
        ),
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
def test_get_data(request, shape):
    da = get_data(request=request, shape=shape)
    assert da is not None, "DataArray should not be None"
    assert isinstance(da, xr.DataArray), "Returned data should be an xarray DataArray"
    assert da.name == request.var.value, f"DataArray variable name should match request var {request.var.value}"
    assert da.lat.size > 0, "DataArray should have latitude dimension"
    assert da.lon.size > 0, "DataArray should have longitude dimension"
