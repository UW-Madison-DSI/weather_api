import xarray as xr
from datetime import datetime

from weather_api.api.schema import Request
from weather_api.hrrr.data import conus_var
from weather_api.hrrr.schema import Point, BoundingBox, CONUSState
from weather_api.hrrr.process import Subsetter
from weather_api.config import Config


def get_data(request: Request, shape: Point | BoundingBox | CONUSState, config: Config) -> xr.DataArray:
    """
    Fetch and subset HRRR data based on the request and shape.
    :param request: Request object containing parameters.
    :param shape: Point, BoundingBox, or CONUSState object to subset.
    :return: Subsetted xarray DataArray.
    """
    ds = conus_var(
        var=request.var,
        timestamp=datetime(
            year=request.year,
            month=request.month,
            day=request.day,
            hour=request.hour
        ),
        local_hrrrzarr_cache_path=config.local_hrrrzarr_cache_path
    )
    subsetter = Subsetter(
        ds=ds, 
        hrrr_proj_params_json_path=config.hrrr_proj_params_json_path, 
        hrrr_proj_params_url=config.hrrr_proj_params_url
    )
    return subsetter.subset(
        var=request.var,
        shape=shape,
        state_shapefile_path=config.state_shapefile_path,
        state_boundaries_url=config.state_boundaries_url,
    )
