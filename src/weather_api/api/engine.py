import xarray as xr
from datetime import datetime

from weather_api.api.schema import Request
from weather_api.hrrr.data import conus_hrrr_zarr_var
from weather_api.hrrr.schema import Point, BoundingBox, CONUSState
from weather_api.hrrr.process import Subsetter


def get_data(request: Request, shape: Point | BoundingBox | CONUSState) -> xr.DataArray:
    """
    Fetch and subset HRRR data based on the request and shape.
    :param request: Request object containing parameters.
    :param shape: Point, BoundingBox, or CONUSState object to subset.
    :return: Subsetted xarray DataArray.
    """
    ds = conus_hrrr_zarr_var(
        var=request.var, 
        timestamp=datetime(
            year=request.year, 
            month=request.month, 
            day=request.day, 
            hour=request.hour
        ), 
    )
    subsetter = Subsetter(ds=ds)
    return subsetter.subset(var=request.var, shape=shape)
