import logging
import botocore
import xarray as xr
from datetime import datetime, timedelta

from weather_api.api.schema import Request
from weather_api.hrrr.data import fetch_data
from weather_api.hrrr.schema import Point, BoundingBox, CONUSState
from weather_api.postgis import PostGISRasterInterface


logger = logging.getLogger(__name__)


def start_and_end_of_request(request: Request) -> tuple[datetime, datetime]:
    """
    get start and end datetime of a request, start strictly earlier than end
    regardless of year/month/day/hour year_end/month_end/day_end/hour_end order
    parameters:
    request: Request object
    return: tuple of datetimes, start and end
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
        end_timestamp = start_timestamp
    
    if start_timestamp > end_timestamp:
        end_timestamp, start_timestamp = start_timestamp, end_timestamp
    
    return start_timestamp, end_timestamp


def get_data(
        request: Request, 
        shape: Point | BoundingBox | CONUSState, 
        postgis: PostGISRasterInterface,
        s3_client: botocore.client.BaseClient,
    ) -> xr.DataArray:
    """
    Fetch and subset HRRR data based on the request and shape.
    :param request: Request object containing parameters.
    :param shape: Point, BoundingBox, or CONUSState object to subset.
    :return: Subsetted xarray DataArray.
    """
    start_timestamp, end_timestamp = start_and_end_of_request(request)
    return fetch_data(
        var=request.var,
        shape=shape,
        start_timestamp=start_timestamp,
        end_timestamp=end_timestamp,
        postgis=postgis,
        s3_client=s3_client
    )
