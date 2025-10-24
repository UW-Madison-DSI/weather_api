import xarray as xr
from datetime import datetime, timedelta

from weather_api.api.schema import Request
from weather_api.hrrr.data import fetch_data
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
    start_timestamp = datetime(
        year=request.year,
        month=request.month,
        day=request.day,
        hour=request.hour
    )
    end_timestamp = None
    if request.year_end and request.month_end and request.day_end and request.hour_end:
        end_timestamp = datetime(
            year=request.year_end,
            month=request.month_end,
            day=request.day_end,
            hour=request.hour_end
        )
    else:
        end_timestamp = start_timestamp + timedelta(hours=1)
    
    if start_timestamp > end_timestamp:
        end_timestamp, start_timestamp = start_timestamp, end_timestamp

    ds = fetch_data(
        var=request.var,
        timestamp=start_timestamp,
        end_timestamp=end_timestamp,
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
