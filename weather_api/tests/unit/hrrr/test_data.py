import pytest
import xarray as xr
from datetime import datetime

from weather_api.hrrr.data import conus_var, conus_hrrr_zarr_var
from weather_api.hrrr.schema import HRRRVar


def test_conus_hrrr_zarr_var():
    timestamp = datetime(2025, 7, 1, 12)
    var = HRRRVar("TMP")
    ds = conus_hrrr_zarr_var(
        var=var, timestamp=timestamp, 
    )
    assert isinstance(ds, xr.Dataset)
    assert var.value in ds.data_vars
    assert ds[var.value].values.any()


@pytest.mark.parametrize(
        "var, timestamp", 
        [
            (HRRRVar("WSPD"), datetime(2025, 7, 1, 12)),
            (HRRRVar("WDIR"), datetime(2025, 7, 1, 12)),
        ]
)
def test_conus_var(var, timestamp):
    ds = conus_var(
        var=var, timestamp=timestamp, 
    )
    assert isinstance(ds, xr.Dataset)
    assert var.value in ds.data_vars
    assert ds[var.value].values.any()

